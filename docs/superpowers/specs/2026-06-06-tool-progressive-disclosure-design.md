# Tool Progressive Disclosure Design

## Summary

This design changes the main agent from full tool-schema exposure to a two-stage disclosure model.

At the start of a session, the model only sees:

- a lightweight tool directory
- one meta tool: `get_tool_schema`

To use any real tool, the model must first call `get_tool_schema(tool_name)`. After disclosure, that tool becomes callable in the session, but only a controlled subset of disclosed tools is replayed into each request to keep token usage bounded.

This design applies to all tools exposed to the main agent. It does not introduce exceptions for read-only tools, write tools, MCP tools, or subagent tools.

## Goals

- Reduce request token cost from full tool-schema replay
- Make tool access more deliberate and observable
- Keep repeated use of the same tool efficient inside one session
- Preserve the current tool runtime, tool execution, and concurrent execution model as much as possible
- Keep checkpoint restore behavior stable across interrupted sessions

## Non-Goals

- Changing tool execution semantics
- Changing tool security policy behavior
- Replacing the current concurrent tool executor
- Adding tool recommendation or automatic schema disclosure heuristics in v1
- Building provider-specific tool routing behavior

## Current State

Today the agent builds a full `tool_list` from `self.tools.values()` and sends all enabled tools to the model on every request. Real tools are exposed directly through provider-specific schema conversion.

This has three drawbacks:

1. Tool-schema token cost grows with enabled tool count
2. The model can jump directly to high-impact tools without an explicit schema fetch step
3. There is no session-level notion of "tool disclosed" versus "tool available in runtime but not yet visible to the model"

## Proposed Architecture

The system will be split into three logical layers:

1. Runtime tool inventory
2. Disclosure state
3. Request-visible tools

### 1. Runtime Tool Inventory

The existing runtime inventory remains the source of truth:

- `Agent.tools`
- `ToolRegistry`
- `ToolRuntime`

All real tools continue to be instantiated at session creation time and remain executable by runtime code. This layer does not depend on disclosure status.

### 2. Disclosure State

Each agent session will maintain disclosure state separate from runtime tool instances.

Recommended shape:

```python
@dataclass
class ToolDisclosureState:
    disclosed_tools: set[str]
    disclosure_order: list[str]
    recent_tools: list[str]
```

Rules:

- `disclosed_tools` records which real tools have been revealed to the model
- `disclosure_order` preserves recency for bounded replay
- `recent_tools` tracks actual use to support future request shaping

The state stores tool names only. Real schemas continue to come from the authoritative `Tool` objects already held by the agent.

### 3. Request-Visible Tools

Each LLM request will expose:

- the meta tool `get_tool_schema`
- a controlled subset of disclosed real tools

The initial implementation will replay:

- `get_tool_schema`
- up to the 6 most recently disclosed real tools

This is a session-level cache with request-level bounded replay.

## Meta Tool Contract

### Tool Name

`get_tool_schema`

### Purpose

Reveal the full callable schema for a real tool by name.

### Input

```json
{
  "type": "object",
  "properties": {
    "tool_name": {
      "type": "string",
      "description": "Exact tool name to disclose."
    }
  },
  "required": ["tool_name"],
  "additionalProperties": false
}
```

### Output

The tool returns structured text containing:

- tool name
- short description
- read-only or mutating classification
- full JSON schema
- confirmation that the tool is now disclosed for the current session

Example shape:

```text
Tool: grep
Description: Search file contents by pattern in workspace.
Mode: read_only
Parameters:
{ ...full JSON schema... }

This tool is now disclosed for the current session.
```

The output format should remain human-readable and model-readable. It should not return an opaque internal object.

## Tool Directory Exposure

Before any real tool is disclosed, the model still needs awareness of what exists.

The system prompt or tool description for `get_tool_schema` will include a compact directory of available tools. Each entry should include:

- tool name
- one-line purpose
- coarse risk class: `read_only`, `mutating`, or `delegating`

Example directory entry:

```text
- grep: Search file contents by pattern. [read_only]
- write_file: Write or overwrite a file in the workspace. [mutating]
- task: Delegate a bounded task to a subagent. [delegating]
```

The directory is metadata only. It is not a callable tool schema list.

## State Machine

### Initial Request

The model sees:

- the tool directory
- `get_tool_schema`

The model does not see any real tool schema yet.

### Disclosure Step

The model calls:

`get_tool_schema(tool_name="...")`

Runtime behavior:

1. Validate that the tool exists in runtime inventory
2. Reject attempts to disclose `get_tool_schema` itself
3. Add the tool name to `disclosed_tools`
4. Move it to the tail of `disclosure_order`
5. Return the full schema payload

### Post-Disclosure Request

On the next LLM request, request-visible tools are rebuilt. The disclosed tool can now appear in the provider `tools` payload and becomes callable like any normal tool.

### Real Tool Call

The model calls the disclosed tool using its full schema. Execution continues through the existing runtime path:

- tool call parsing
- policy checks
- serial or concurrent execution
- tool result message append
- next-turn re-request

### Reuse

Previously disclosed tools remain disclosed for the session. The model does not need to call `get_tool_schema` again unless the session is restarted or restored into a state where that disclosure was lost.

## Enforcement Rules

Runtime must reject direct calls to undisclosed real tools.

Required behavior:

- do not execute the tool
- return a clear tool error
- preserve the conversation so the model can recover by calling `get_tool_schema`

Recommended error text:

```text
Tool 'write_file' is not disclosed yet. Call get_tool_schema first.
```

This enforcement must happen in runtime, not only in prompting, so that protocol violations are deterministic.

## Request Construction Changes

The current request path sends all enabled real tools each round. That will change.

New request construction logic:

1. Build a synthetic meta-tool list containing `get_tool_schema`
2. Select the replayable disclosed real tools
3. Convert only those tools to provider schemas
4. Send that bounded set to the provider

In v1, replayable disclosed tools are:

- the 6 most recently disclosed tools

Selection should be deterministic and independent of provider.

## Checkpoint and Restore

Disclosure state must be checkpointed.

Checkpoint payload additions:

- `disclosed_tool_names`
- `disclosure_order`

On restore:

1. Keep disclosed tools whose names still exist in the current runtime inventory
2. Drop tools that no longer exist
3. In v1, do not perform extra schema-compatibility filtering for disclosure restore; runtime inventory name match is sufficient
4. Record restore issues for dropped disclosures without failing the full restore unless broader checkpoint validation already requires rejection

This keeps restored behavior predictable without treating disclosure drift as a fatal error by itself.

## Observability

The new behavior should be visible in runtime traces and logs.

At minimum:

- record when `get_tool_schema` is called
- record which tool was disclosed
- record request-visible tool names per step
- distinguish schema-fetch tool calls from real tool calls in logs

This supports debugging and interview/demo clarity.

## Error Handling

### Unknown Tool Name

If `tool_name` does not match a runtime tool:

- return a normal tool error
- do not mutate disclosure state

### Directory Drift

If the tool directory names and runtime inventory drift apart, runtime inventory is authoritative. The meta tool must fail cleanly rather than guessing.

### Repeated Disclosure

If the model requests schema for an already disclosed tool:

- return the schema again
- refresh its recency in `disclosure_order`
- do not create duplicate state entries

This keeps the system idempotent and easy for the model to recover with.

## Concurrency Impact

No concurrency redesign is needed.

The current concurrent executor still operates on the `tool_calls` returned by the model. The only difference is that fewer tools are visible to the model until disclosed.

As a result:

- dependency grouping stays unchanged
- read-only parallel execution stays unchanged
- policy enforcement stays unchanged

## Testing Plan

Minimum required coverage:

1. `get_tool_schema` returns schema for known tools
2. `get_tool_schema` rejects unknown tools
3. direct call to undisclosed tool is rejected
4. disclosed tool becomes callable on subsequent request
5. request-visible tool replay is bounded to the most recent 6 disclosed tools
6. repeated disclosure is idempotent and refreshes recency
7. checkpoint save and restore preserve disclosure state
8. restore drops invalid disclosures without corrupting the session

Recommended targeted files:

- agent loop tests
- request construction tests
- checkpoint restore tests
- observability/logging tests

## Rollout Plan

### Phase 1

- add disclosure state
- add `get_tool_schema`
- enforce undisclosed-tool rejection
- bound replay to 6 disclosed tools

### Phase 2

- persist disclosure state in checkpoints
- add observability fields and trace output

### Phase 3

- optional heuristics using `recent_tools`
- optional directory compaction improvements

## Tradeoffs

### Benefits

- lower average request token load
- more explicit tool access path
- easier tool-use demos and traces
- preserves existing runtime execution architecture

### Costs

- one extra round-trip before first use of a tool
- more session state to maintain
- more complicated request construction than today's direct full exposure

## Chosen Defaults

- Disclosure applies to all real tools
- Schema access is explicit through `get_tool_schema`
- Disclosure is session-level, not step-level
- Request replay is bounded to the 6 most recently disclosed tools
- Undisclosed direct tool calls are rejected in runtime
- Disclosure state is persisted in checkpoints

## Implementation Boundary

This document defines design only. It does not prescribe the exact class names or file layout of the implementation, as long as the following invariants hold:

- runtime inventory remains authoritative
- disclosure state is session-scoped
- the model must use `get_tool_schema` before first real-tool use
- request-visible real tools are bounded
- restore behavior is deterministic
