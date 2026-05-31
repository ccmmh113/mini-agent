# CLI Output Optimization Design

## Goal

Improve the Mini Agent CLI output without changing runtime behavior. The first pass focuses on display clarity for the interactive and non-interactive CLI, especially agent step output, tool calls, tool results, token/context checks, compression status, and common command panels.

## Scope

In scope:

- Update `mini_agent/console.py` rendering copy and layout for runtime events.
- Make context and compression messages distinguish local next-request estimates from the last API response usage.
- Make skipped compression messages explain why no safe compaction happened.
- Improve tool call and tool result summaries so common short arguments are readable and long payloads are clearly truncated.
- Lightly polish `mini_agent/cli.py` panels only where wording is noisy or inconsistent.
- Add focused tests for the renderer text and truncation behavior.

Out of scope:

- No changes to `Agent.run()`, tool execution, checkpoint recovery, task memory, trace persistence, request context selection, or compression decisions.
- No new UI framework or dependency such as Rich/Textual.
- No restructuring of the existing CLI command set.

## Current Problem

The renderer currently emits several raw event lines in sequence. This is technically accurate but can be misleading. For example, it can show:

```text
Token usage - Local estimate: 16562, API reported: 9859, Limit: 10000
L5 Auto-Compact: summarizing full historical context...
L5 Auto-Compact skipped: no compressible historical context
```

The actual behavior is that the next request estimate exceeded the limit, while the API value came from the previous response. The summarizer then skipped because there was no older history safe to summarize. The CLI should make that cause-and-effect explicit.

## Design

### Runtime Event Language

Use short labels that describe state, not implementation internals:

- `Context check` for token estimation.
- `Compression needed` when the next request estimate exceeds the configured limit.
- `Compression skipped` when the pipeline cannot safely summarize anything.
- `Step completed` for timing.
- `Tool` and `Result` for tool execution.

The output should show both token values with different names:

```text
Context check: next request estimate=16,562, last API total=9,859, limit=10,000
Compression needed: next request estimate exceeds limit
Compression skipped: no older history can be summarized; current tool chain is preserved
```

### Tool Calls

Render simple arguments as compact key-value lines. Keep JSON formatting as a fallback for nested or long arguments. Long values should be clipped and marked as truncated.

Example:

```text
Tool: read_file
  path: mini_agent/request_context.py
```

### Tool Results

Show success/error clearly and mark truncation. Preserve existing behavior that only previews long results in the terminal.

Example:

```text
Result: ok, showing first 300 of 8,124 chars
```

### CLI Panels

Keep existing panel utilities and CJK width handling. Update wording only where it improves comprehension. Avoid broad UI refactors in this pass.

## Compatibility

This change must preserve:

- CLI arguments and commands.
- Prompt-toolkit key bindings.
- Esc cancellation behavior.
- Agent message history.
- Compression pipeline decisions and stats.
- Trace/report persistence.

## Tests

Add or update tests in `tests/test_console.py` for:

- Context check output includes `next request estimate`, `last API total`, and `limit`.
- Skipped compression output explains that no older history can be summarized.
- Tool result truncation says how much is shown.
- Existing narrow terminal encoding degradation still passes.

If `mini_agent/cli.py` text changes are made, add small output assertions only for stable strings.
