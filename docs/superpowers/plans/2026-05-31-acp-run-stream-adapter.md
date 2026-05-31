# ACP Run Stream Adapter Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Refactor the ACP adapter so IDE prompts consume `Agent.run_stream()` instead of duplicating the Agent model/tool loop.

**Architecture:** Keep ACP responsible for sessions, prompt extraction, cancellation requests, and translating runtime events into ACP updates. Keep Agent responsible for LLM calls, tool execution, message mutation, checkpointing, compression, trace, and terminal state.

**Tech Stack:** Python async, pytest, Mini-Agent `RuntimeEventKind`, ACP helper constructors.

---

## File Structure

- Modify `mini_agent/acp/__init__.py`
  - `SessionState` stores one cancel event per session.
  - `prompt()` appends the user message and calls `_run_turn()`.
  - `_run_turn()` consumes `agent.run_stream(cancel_event=state.cancel_event)`.
  - New small helpers translate runtime events into ACP updates and stop reasons.
  - A no-op renderer suppresses Agent console output so ACP stdio is not polluted.
- Modify `tests/test_acp.py`
  - Existing tests stay.
  - Add tests that prove ACP consumes `run_stream()` and forwards cancellation.

## Task 1: Prove ACP Uses `Agent.run_stream()`

**Files:**
- Modify: `tests/test_acp.py`

- [ ] **Step 1: Write the failing test**

Add imports:

```python
from mini_agent.runtime_events import RuntimeEventKind, new_runtime_event
```

Add this test:

```python
@pytest.mark.asyncio
async def test_acp_prompt_consumes_agent_run_stream(monkeypatch, acp_agent):
    agent, conn = acp_agent
    session = await agent.newSession(SimpleNamespace(cwd=None))
    state = agent._sessions[session.sessionId]
    state.agent.llm.generate = None
    consumed = []

    async def fake_run_stream(cancel_event=None):
        consumed.append(cancel_event)
        yield new_runtime_event(
            run_id="run-test",
            kind=RuntimeEventKind.ASSISTANT_MESSAGE,
            step_index=1,
            payload={"text": "streamed"},
        )
        yield new_runtime_event(
            run_id="run-test",
            kind=RuntimeEventKind.RUN_COMPLETED,
            step_index=1,
            payload={"final_output": "streamed", "steps": 1},
        )

    state.agent.run_stream = fake_run_stream

    response = await agent.prompt(SimpleNamespace(sessionId=session.sessionId, prompt=[{"text": "hello"}]))

    assert response.stopReason == "end_turn"
    assert consumed == [state.cancel_event]
    assert any("streamed" in str(update) for update in conn.updates)
```

- [ ] **Step 2: Run test to verify RED**

Run:

```bash
uv run pytest tests/test_acp.py::test_acp_prompt_consumes_agent_run_stream -q
```

Expected: fails because current ACP `_run_turn()` directly calls `agent.llm.generate` instead of `run_stream()`.

- [ ] **Step 3: Implement minimal event consumption**

Modify `mini_agent/acp/__init__.py`:

```python
from mini_agent.runtime_events import RuntimeEvent, RuntimeEventKind
```

Change `SessionState`:

```python
@dataclass
class SessionState:
    agent: Agent
    cancelled: bool = False
    cancel_event: asyncio.Event = field(default_factory=asyncio.Event)
```

Change `prompt()` before `_run_turn()`:

```python
state.cancelled = False
state.cancel_event.clear()
```

Change `cancel()`:

```python
state.cancelled = True
state.cancel_event.set()
```

Replace `_run_turn()` with:

```python
    async def _run_turn(self, state: SessionState, session_id: str) -> str:
        stop_reason = "end_turn"
        async for event in state.agent.run_stream(cancel_event=state.cancel_event):
            update = self._runtime_event_to_acp_update(event)
            if update is not None:
                await self._send(session_id, update)
            terminal = self._runtime_event_stop_reason(event)
            if terminal is not None:
                stop_reason = terminal
        return stop_reason
```

Add helpers:

```python
    def _runtime_event_to_acp_update(self, event: RuntimeEvent) -> Any | None:
        if event.kind is RuntimeEventKind.ASSISTANT_MESSAGE:
            text = event.payload.get("text") or ""
            return update_agent_message(text_block(str(text))) if text else None
        if event.kind is RuntimeEventKind.ASSISTANT_THOUGHT:
            text = event.payload.get("text") or ""
            return update_agent_thought(text_block(str(text))) if text else None
        if event.kind is RuntimeEventKind.TOOL_CALL_STARTED:
            tool_call_id = str(event.payload.get("tool_call_id", ""))
            tool_name = str(event.payload.get("tool_name", "tool"))
            arguments = event.payload.get("arguments", {})
            return start_tool_call(tool_call_id, self._tool_label(tool_name, arguments), kind="execute", raw_input=arguments)
        if event.kind in {
            RuntimeEventKind.TOOL_CALL_COMPLETED,
            RuntimeEventKind.TOOL_CALL_FAILED,
            RuntimeEventKind.TOOL_CALL_BLOCKED,
        }:
            tool_call_id = str(event.payload.get("tool_call_id", ""))
            success = bool(event.payload.get("success"))
            status = "completed" if success else "failed"
            text = self._tool_result_text(event)
            return update_tool_call(tool_call_id, status=status, content=[tool_content(text_block(text))], raw_output=text)
        return None
```

```python
    def _runtime_event_stop_reason(self, event: RuntimeEvent) -> str | None:
        if event.kind is RuntimeEventKind.RUN_COMPLETED:
            return "end_turn"
        if event.kind is RuntimeEventKind.RUN_CANCELLED:
            return "cancelled"
        if event.kind is RuntimeEventKind.RUN_FAILED:
            return "refusal"
        if event.kind is RuntimeEventKind.RUN_MAX_STEPS:
            return "max_turn_requests"
        return None
```

```python
    def _tool_label(self, name: str, arguments: Any) -> str:
        args_preview = ""
        if isinstance(arguments, dict):
            args_preview = ", ".join(f"{key}={repr(value)[:50]}" for key, value in list(arguments.items())[:2])
        return f"🔧 {name}({args_preview})" if args_preview else f"🔧 {name}()"

    def _tool_result_text(self, event: RuntimeEvent) -> str:
        if event.payload.get("success"):
            text = event.payload.get("result") or event.payload.get("content") or ""
            return f"[OK] {text}"
        return f"[ERROR] {event.payload.get('error') or 'Tool execution failed'}"
```

- [ ] **Step 4: Run test to verify GREEN**

Run:

```bash
uv run pytest tests/test_acp.py::test_acp_prompt_consumes_agent_run_stream -q
```

Expected: passes.

## Task 2: Preserve Real ACP Tool Turn Behavior

**Files:**
- Modify: `mini_agent/agent.py`
- Modify: `tests/test_acp.py`

- [ ] **Step 1: Write failing assertion for tool output**

Run existing test:

```bash
uv run pytest tests/test_acp.py::test_acp_turn_executes_tool -q
```

Expected before final fix: it may fail because `TOOL_CALL_COMPLETED` currently does not include tool result content in the runtime event payload.

- [ ] **Step 2: Add result content to runtime tool events**

Modify `mini_agent/agent.py` tool event payloads:

```python
payload={
    "tool_call_id": tool_call_id,
    "tool_name": function_name,
    "success": True,
    "content": result.content,
}
```

For blocked/failed:

```python
payload={
    "tool_call_id": tool_call_id,
    "tool_name": function_name,
    "success": False,
    "error": result.error,
}
```

The failed shape already has `error`; keep it.

- [ ] **Step 3: Run existing ACP tool test**

Run:

```bash
uv run pytest tests/test_acp.py::test_acp_turn_executes_tool -q
```

Expected: passes and `conn.updates` contains `tool:ping`.

## Task 3: Cancellation Uses Shared Runtime Cancellation

**Files:**
- Modify: `tests/test_acp.py`

- [ ] **Step 1: Write cancellation test**

Add:

```python
@pytest.mark.asyncio
async def test_acp_cancel_sets_runtime_cancel_event(acp_agent):
    agent, _ = acp_agent
    session = await agent.newSession(SimpleNamespace(cwd=None))
    state = agent._sessions[session.sessionId]

    await agent.cancel(SimpleNamespace(sessionId=session.sessionId))

    assert state.cancelled
    assert state.cancel_event.is_set()
```

- [ ] **Step 2: Run cancellation test**

Run:

```bash
uv run pytest tests/test_acp.py::test_acp_cancel_sets_runtime_cancel_event -q
```

Expected: passes after Task 1 implementation.

## Task 4: Suppress Agent Console Output Behind ACP

**Files:**
- Modify: `mini_agent/acp/__init__.py`
- Modify: `tests/test_acp.py`

- [ ] **Step 1: Add stdout protection assertion**

In `test_acp_turn_executes_tool`, accept `capsys`, clear output after `newSession()`, and assert runtime output does not contain console renderer strings:

```python
session = await agent.newSession(SimpleNamespace(cwd=None))
capsys.readouterr()
...
captured = capsys.readouterr()
assert "Tool Call" not in captured.out
assert "Step 1/3" not in captured.out
```

- [ ] **Step 2: Run test to verify RED**

Run:

```bash
uv run pytest tests/test_acp.py::test_acp_turn_executes_tool -q
```

Expected: fails before the renderer is suppressed because `Agent.run_stream()` renders console output.

- [ ] **Step 3: Install no-op renderer for ACP-created Agents**

Add a tiny no-op renderer and apply it in `newSession()` after creating the Agent:

```python
class NoOpRenderer:
    """Suppress console rendering when Agent runs behind ACP stdio."""

    def __getattr__(self, name: str):
        def _noop(*args, **kwargs):
            return None

        return _noop
```

```python
    def _suppress_agent_console(self, agent: Agent) -> None:
        renderer = NoOpRenderer()
        agent.renderer = renderer
        agent.message_summarizer.renderer = renderer
        agent.compression_pipeline.renderer = renderer
```

- [ ] **Step 4: Run test to verify GREEN**

Run:

```bash
uv run pytest tests/test_acp.py::test_acp_turn_executes_tool -q
```

Expected: passes.

## Task 5: Regression Verification and Commit

**Files:**
- Verify only.

- [ ] **Step 1: Run ACP tests**

Run:

```bash
uv run pytest tests/test_acp.py -q
```

Expected: all ACP tests pass.

- [ ] **Step 2: Run runtime event and agent regressions**

Run:

```bash
uv run pytest tests/test_runtime_events.py tests/test_agent.py tests/test_runtime.py tests/test_acp.py -q
```

Expected: all selected tests pass.

- [ ] **Step 3: Run diff check**

Run:

```bash
git -c safe.directory=F:/Mini-Agent-main/Mini-Agent-main/.worktrees/runtime-event-model diff --check
```

Expected: exit 0, no whitespace errors.

- [ ] **Step 4: Commit**

Run:

```bash
git -c safe.directory=F:/Mini-Agent-main/Mini-Agent-main/.worktrees/runtime-event-model add mini_agent/acp/__init__.py mini_agent/agent.py tests/test_acp.py docs/superpowers/plans/2026-05-31-acp-run-stream-adapter.md
git -c safe.directory=F:/Mini-Agent-main/Mini-Agent-main/.worktrees/runtime-event-model commit -m "feat: route acp through runtime event stream"
```

Expected: commit succeeds.
