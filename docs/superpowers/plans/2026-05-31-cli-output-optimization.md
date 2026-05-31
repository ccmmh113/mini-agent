# CLI Output Optimization Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make Mini Agent runtime CLI output clearer without changing agent behavior.

**Architecture:** Keep the existing `AgentConsoleRenderer` as the only runtime output boundary. Add small formatting helpers inside `mini_agent/console.py` so renderer methods can explain context checks, compression skips, tool calls, and truncated results more clearly. Tests exercise renderer output through stdout capture.

**Tech Stack:** Python, pytest, existing ANSI color rendering, existing `ToolResult` schema.

---

## File Structure

- Modify `mini_agent/console.py`: update renderer wording and add private helpers for compact argument/result previews.
- Modify `tests/test_console.py`: add focused renderer tests for context/compression messages and result truncation.
- Do not modify `mini_agent/agent.py`, `mini_agent/summarizer.py`, or compression decision logic.

---

### Task 1: Clarify Context And Compression Messages

**Files:**
- Modify: `mini_agent/console.py`
- Test: `tests/test_console.py`

- [ ] **Step 1: Write failing tests**

Add these tests to `tests/test_console.py`:

```python
def test_summary_triggered_distinguishes_next_request_from_last_api(capsys):
    renderer = AgentConsoleRenderer()

    renderer.summary_triggered(estimated_tokens=16562, api_total_tokens=9859, token_limit=10000)

    output = capsys.readouterr().out
    assert "Context check:" in output
    assert "next request estimate=16,562" in output
    assert "last API total=9,859" in output
    assert "limit=10,000" in output
    assert "Compression needed: next request estimate exceeds limit" in output


def test_summary_insufficient_messages_explains_protected_context(capsys):
    renderer = AgentConsoleRenderer()

    renderer.summary_insufficient_messages()

    output = capsys.readouterr().out
    assert "Compression skipped:" in output
    assert "no older history can be summarized" in output
    assert "current tool chain is preserved" in output
```

- [ ] **Step 2: Run tests to verify they fail**

Run:

```powershell
uv run pytest tests/test_console.py -q
```

Expected: the two new tests fail because existing output uses `Token usage`, `API reported`, `L5 Auto-Compact`, and `no compressible historical context`.

- [ ] **Step 3: Implement minimal renderer wording changes**

Change `AgentConsoleRenderer.summary_triggered()` in `mini_agent/console.py` to:

```python
    def summary_triggered(self, estimated_tokens: int, api_total_tokens: int, token_limit: int) -> None:
        _safe_print(
            f"\n{Colors.BRIGHT_YELLOW}Context check:{Colors.RESET} "
            f"{Colors.DIM}next request estimate={estimated_tokens:,}, "
            f"last API total={api_total_tokens:,}, limit={token_limit:,}{Colors.RESET}"
        )
        _safe_print(
            f"{Colors.BRIGHT_YELLOW}Compression needed:{Colors.RESET} "
            "next request estimate exceeds limit"
        )
```

Change `AgentConsoleRenderer.summary_insufficient_messages()` to:

```python
    def summary_insufficient_messages(self) -> None:
        _safe_print(
            f"{Colors.BRIGHT_YELLOW}Compression skipped:{Colors.RESET} "
            "no older history can be summarized; current tool chain is preserved"
        )
```

- [ ] **Step 4: Run tests to verify they pass**

Run:

```powershell
uv run pytest tests/test_console.py -q
```

Expected: all tests in `tests/test_console.py` pass.

---

### Task 2: Make Tool Calls And Truncated Results Easier To Read

**Files:**
- Modify: `mini_agent/console.py`
- Test: `tests/test_console.py`

- [ ] **Step 1: Write failing tests**

Add these tests to `tests/test_console.py`:

```python
from mini_agent.tools.base import ToolResult


def test_tool_call_renders_simple_arguments_as_key_value_lines(capsys):
    renderer = AgentConsoleRenderer()

    renderer.tool_call("read_file", {"path": "mini_agent/request_context.py"})

    output = capsys.readouterr().out
    assert "Tool:" in output
    assert "read_file" in output
    assert "path: mini_agent/request_context.py" in output
    assert "Arguments:" not in output


def test_tool_result_marks_truncated_success_output(capsys):
    renderer = AgentConsoleRenderer()
    content = "x" * 350

    renderer.tool_result(ToolResult(success=True, content=content))

    output = capsys.readouterr().out
    assert "Result:" in output
    assert "ok, showing first 300 of 350 chars" in output
```

- [ ] **Step 2: Run tests to verify they fail**

Run:

```powershell
uv run pytest tests/test_console.py -q
```

Expected: the key-value test fails because current output prints `Tool Call` and `Arguments:` JSON; the truncation test fails because current result output does not show displayed/original character counts.

- [ ] **Step 3: Add compact formatting helpers**

Add private helpers near `_safe_print()` in `mini_agent/console.py`:

```python
def _shorten_value(value: Any, limit: int = 200) -> str:
    text = str(value)
    if len(text) <= limit:
        return text
    return text[:limit] + f"... [truncated, {len(text)} chars]"


def _simple_arguments(arguments: dict[str, Any]) -> bool:
    return all(not isinstance(value, (dict, list, tuple, set)) for value in arguments.values())
```

- [ ] **Step 4: Update tool call rendering**

Replace `AgentConsoleRenderer.tool_call()` with:

```python
    def tool_call(self, function_name: str, arguments: dict[str, Any]) -> None:
        _safe_print(f"\n{Colors.BRIGHT_YELLOW}Tool:{Colors.RESET} {Colors.BOLD}{Colors.CYAN}{function_name}{Colors.RESET}")

        if _simple_arguments(arguments):
            for key, value in arguments.items():
                _safe_print(f"  {Colors.DIM}{key}:{Colors.RESET} {_shorten_value(value)}")
            return

        _safe_print(f"{Colors.DIM}  arguments:{Colors.RESET}")
        truncated_args: dict[str, Any] = {}
        for key, value in arguments.items():
            if isinstance(value, (dict, list, tuple, set)):
                truncated_args[key] = value
            else:
                truncated_args[key] = _shorten_value(value)

        args_json = json.dumps(truncated_args, indent=2, ensure_ascii=False)
        for line in args_json.split("\n"):
            _safe_print(f"  {Colors.DIM}{line}{Colors.RESET}")
```

- [ ] **Step 5: Update successful tool result rendering**

Change the success branch of `AgentConsoleRenderer.tool_result()` to:

```python
        if result.success:
            result_text = result.content
            original_length = len(result_text)
            if original_length > 300:
                result_text = result_text[:300] + f"{Colors.DIM}...{Colors.RESET}"
                _safe_print(
                    f"{Colors.BRIGHT_GREEN}Result:{Colors.RESET} "
                    f"ok, showing first 300 of {original_length:,} chars"
                )
                _safe_print(result_text)
                return
            _safe_print(f"{Colors.BRIGHT_GREEN}Result:{Colors.RESET} {result_text}")
```

Keep the error branch unchanged.

- [ ] **Step 6: Run tests to verify they pass**

Run:

```powershell
uv run pytest tests/test_console.py -q
```

Expected: all `tests/test_console.py` tests pass.

---

### Task 3: Final Verification

**Files:**
- Verify: `mini_agent/console.py`
- Verify: `tests/test_console.py`

- [ ] **Step 1: Run targeted console tests**

Run:

```powershell
uv run pytest tests/test_console.py -q
```

Expected: all console renderer tests pass.

- [ ] **Step 2: Run CLI runtime smoke tests**

Run:

```powershell
uv run pytest tests/test_console.py tests/test_cli_runtime.py -q
```

Expected: both test files pass. If unrelated CLI runtime tests fail because of existing worktree changes, record the failing test names and output instead of changing unrelated files.

- [ ] **Step 3: Check diff scope**

Run:

```powershell
git diff -- mini_agent/console.py tests/test_console.py docs/superpowers/plans/2026-05-31-cli-output-optimization.md
```

Expected: diff only includes renderer wording/helpers, console tests, and this plan.

- [ ] **Step 4: Commit implementation**

If verification passes, stage only the implementation files:

```powershell
git add mini_agent/console.py tests/test_console.py docs/superpowers/plans/2026-05-31-cli-output-optimization.md
git commit -m "fix: clarify cli runtime output"
```
