# ACP Runtime Event Stream Design

## Goal

Build ACP support for long-term IDE usage without creating a second Agent runtime path. IDE sessions, CLI runs, and offline evals should share one observable Agent loop so real traces collected from IDE usage can be replayed, debugged, and converted into regression tests.

## Current State

`mini_agent.acp.MiniMaxACPAgent` currently implements its own turn loop. It appends user messages, calls `agent.llm.generate()`, sends ACP message/tool updates, executes tools through `agent.tool_runtime`, and appends tool results back to message history.

This works for basic IDE interaction, but it duplicates part of `Agent.run()` behavior. Over time, checkpointing, compression, trace recording, cancellation, memory, and tool idempotency can diverge between ACP and non-ACP runs.

## Design Principle

The Agent runtime owns reasoning, tool execution, checkpointing, context management, memory, and observability. Protocol adapters own transport and presentation.

ACP should not be a second Agent implementation. It should translate runtime events into ACP updates.

## Target Architecture

```mermaid
flowchart TD
    IDE["IDE / ACP Client"] --> ACP["ACP Adapter"]
    CLI["CLI"] --> CLIAdapter["CLI Adapter"]
    Eval["Eval Runner"] --> EvalAdapter["Eval Adapter"]

    ACP --> Stream["Agent.run_stream()"]
    CLIAdapter --> Stream
    EvalAdapter --> Stream

    Stream --> LLM["LLM Client"]
    Stream --> Tools["Tool Runtime"]
    Stream --> Context["Context / Compression"]
    Stream --> Memory["Memory"]
    Stream --> Checkpoint["Checkpoint"]
    Stream --> Trace["Trace Recorder"]

    Trace --> SQLite["SQLite Trace DB"]
    Trace --> Artifacts["JSONL / Artifact Files"]
    SQLite --> Regression["Trace Replay / Eval Regression"]
```

## Runtime Events

Add a protocol-neutral runtime event model. Events are emitted by the Agent core and consumed by adapters.

Required common fields:

- `event_id`
- `run_id`
- `step_index`
- `kind`
- `created_at`
- `payload`

Initial event kinds:

- `run_started`
- `step_started`
- `llm_started`
- `llm_completed`
- `llm_failed`
- `assistant_message`
- `assistant_thought`
- `tool_call_started`
- `tool_call_completed`
- `tool_call_failed`
- `tool_call_blocked`
- `context_compacted`
- `checkpoint_saved`
- `run_completed`
- `run_failed`
- `run_cancelled`
- `run_max_steps`

## Agent API

Add a streaming runtime API:

```python
async def run_stream(self, user_input: str | None = None) -> AsyncIterator[RuntimeEvent]:
    ...
```

Keep the existing `Agent.run()` API for compatibility, but implement it as a consumer of `run_stream()`:

```python
async def run(self, user_input: str | None = None):
    async for event in self.run_stream(user_input):
        ...
    return final_result
```

This keeps existing CLI and eval behavior stable while creating one canonical runtime loop.

## ACP Adapter

Refactor `MiniMaxACPAgent._run_turn()` into a thin adapter:

- Receive ACP prompt input.
- Pass user text to `agent.run_stream(user_text)`.
- Translate runtime events into ACP updates:
  - `assistant_message` -> `update_agent_message`
  - `assistant_thought` -> `update_agent_thought`
  - `tool_call_started` -> `start_tool_call`
  - `tool_call_completed` / `tool_call_failed` -> `update_tool_call`
  - terminal events -> ACP `stopReason`
- Forward cancellation into the Agent runtime cancellation signal.

ACP keeps session management and protocol translation only.

## Trace Collection

All runtime events should be recordable through the existing observability layer. SQLite remains the queryable source for metrics and debugging. JSONL/artifact files remain useful for large payloads and operational recovery.

For IDE usage, every ACP prompt should produce or continue an `agent_run_id` that can be linked to:

- workspace path
- model
- session id
- prompt summary
- LLM calls
- tool calls
- context compaction events
- checkpoint events
- final status
- terminal error, if any

## Trace-to-Eval Flow

Add a later import/export path that turns production or IDE badcases into offline regression cases.

Minimum useful flow:

```text
ACP IDE run -> SQLite trace -> select badcase by agent_run_id -> generate eval YAML case -> run offline eval -> compare trace and final answer
```

The generated eval case should preserve:

- user prompt
- workspace fixture reference or setup instructions
- expected output constraints
- required or forbidden tool evidence
- relevant error text
- original `agent_run_id`

## Phases

### Phase 1: Runtime Event Model

Add `RuntimeEvent` and event kind definitions. Add adapter-free tests that validate event serialization and required fields.

No ACP behavior changes in this phase.

### Phase 2: Agent `run_stream()`

Extract the existing Agent loop into `run_stream()`. Keep `Agent.run()` as a compatibility wrapper. Existing tests for trace, checkpoint, compression, memory, and tool execution should continue to pass.

Success criteria:

- Existing `Agent.run()` callers still work.
- Runtime events are emitted for LLM calls, assistant messages, tool calls, and terminal states.
- Trace records remain linked by the same `run_id`.

### Phase 3: ACP Thin Adapter

Change ACP to consume `run_stream()` instead of owning its own model/tool loop.

Success criteria:

- ACP tests still pass.
- ACP updates are generated from runtime events.
- Tool idempotency still uses model tool call ids.
- Cancellation stops the shared runtime loop.

### Phase 4: IDE Trace Persistence

Ensure ACP-created Agents receive the same trace recorder configuration as CLI/eval runs. Persist ACP run metadata so IDE sessions can be queried by `agent_run_id` and `session_id`.

Success criteria:

- An ACP prompt creates SQLite records in `agent_runs`, `llm_calls`, `tool_calls`, and `run_events`.
- Failed ACP runs are inspectable without reading raw logs.

### Phase 5: Trace Replay and Regression Import

Add tooling to select an `agent_run_id` and produce an eval case or replay artifact.

Success criteria:

- A real IDE badcase can be converted into a YAML eval case.
- The eval result links back to the original trace.
- Process-level assertions can check required tools, forbidden tools, and error handling.

## Error Handling

LLM errors, tool failures, blocked tools, invalid tool arguments, cancellation, max-step termination, and trace write failures must all emit runtime events. Trace write failures should not crash the user-facing run, but they should be visible in logs.

## Compatibility

Existing public behavior should remain stable during the migration:

- `Agent.run()` remains available.
- CLI behavior remains unchanged until the CLI adapter is explicitly moved to event consumption.
- Eval runner can keep using the existing API until `run_stream()` is stable.
- ACP protocol messages remain client-compatible.

## Non-Goals

This design does not add a new UI, replace the existing SQLite trace schema, change LLM provider abstraction, or redesign the entire eval framework. Those can build on top of the event stream after the runtime boundary is stable.

## Risks

- Event payloads can become too large if they include raw tool output. Large outputs should keep using artifact spillover with references in the event payload.
- If `run_stream()` is extracted too aggressively, existing `Agent.run()` behavior may regress. The migration should be covered by compatibility tests before ACP is switched.
- ACP cancellation must be wired into the same runtime cancellation path as CLI interruption, not implemented as adapter-only state.

## Review Checklist

- The design keeps one canonical Agent runtime loop.
- ACP is a protocol adapter, not a duplicate executor.
- IDE traces can become offline eval cases.
- Existing APIs remain compatible during migration.
- Large payloads and side effects are handled through existing trace artifacts and tool ledger concepts.
