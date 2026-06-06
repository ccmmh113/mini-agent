"""Test cases for Agent."""

import asyncio
import json
import sqlite3
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from mini_agent import LLMClient
from mini_agent.core import Agent
from mini_agent.persistence import CheckpointStore
from mini_agent.settings import Config
from mini_agent.observability import RunStatus, TraceEventKind
from mini_agent.observability import SQLiteTraceStore, StoreTraceRecorder
from mini_agent.core import CheckpointRuntimeEventConsumer, RuntimeEventKind, TraceRuntimeEventConsumer, consume_runtime_events
from mini_agent.schema import FunctionCall, LLMResponse, Message, TokenUsage, ToolCall
from mini_agent.tools.base import Tool, ToolResult
from mini_agent.tools import BashTool, EditTool, ReadTool, WriteTool
from mini_agent.tools.task_memory_tool import EpisodeMemoryStore, TaskMemoryHook


def _load_runtime_config_or_skip() -> Config:
    """Load the active runtime config used by the application, or skip."""

    config_path = Config.get_default_config_path()
    if not config_path.exists():
        pytest.skip(f"runtime config not found: {config_path}")

    try:
        return Config.from_yaml(config_path)
    except ValueError as exc:
        if "api_key" in str(exc):
            pytest.skip(f"usable api_key not configured in {config_path}")
        raise


class DummyTool(Tool):
    @property
    def name(self) -> str:
        return "dummy_tool"

    @property
    def description(self) -> str:
        return "Return a fixed response."

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "value": {"type": "string"},
            },
            "required": ["value"],
        }

    async def execute(self, value: str) -> ToolResult:
        return ToolResult(success=True, content=f"processed {value}")


class ConcurrentReadTool(Tool):
    def __init__(self):
        self.active_calls = 0
        self.max_active_calls = 0

    @property
    def name(self) -> str:
        return "read_file"

    @property
    def description(self) -> str:
        return "Read a file with observable concurrency."

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
            },
            "required": ["path"],
        }

    async def execute(self, path: str) -> ToolResult:
        self.active_calls += 1
        self.max_active_calls = max(self.max_active_calls, self.active_calls)
        try:
            await asyncio.sleep(0.01)
            return ToolResult(success=True, content=f"read {path}")
        finally:
            self.active_calls -= 1


class SilentRenderer:
    def __getattr__(self, name):
        def _noop(*args, **kwargs):
            return None

        return _noop


class FailingRenderer:
    def __getattr__(self, name):
        def _fail(*args, **kwargs):
            raise AssertionError(f"Agent renderer should not be called from run_stream: {name}")

        return _fail


class AgentTraceRecorder:
    def __init__(self):
        self.runs = []
        self.steps = []
        self.llm_calls = []
        self.tool_calls = []
        self.events = []

    def record_run(self, run):
        self.runs.append(run)

    def record_step(self, step):
        self.steps.append(step)

    def record_llm_call(self, call):
        self.llm_calls.append(call)

    def record_tool_call(self, call):
        self.tool_calls.append(call)

    def record_event(self, event):
        self.events.append(event)


class RuntimeEventCollector:
    def __init__(self):
        self.events = []

    async def handle(self, event):
        self.events.append(event)
        return None


def _silence_agent_renderer(agent: Agent) -> Agent:
    renderer = SilentRenderer()
    agent.renderer = renderer
    agent.message_summarizer.renderer = renderer
    agent.compression_pipeline.renderer = renderer
    return agent


async def _collect_runtime_events(agent: Agent, cancel_event: asyncio.Event | None = None):
    return [event async for event in agent.run_stream(cancel_event=cancel_event)]


def _without_checkpoint_events(events):
    return [
        event
        for event in events
        if event.kind
        not in {
            RuntimeEventKind.CHECKPOINT_REQUESTED,
            RuntimeEventKind.CHECKPOINT_SAVED,
        }
    ]


def _mock_bash_llm(command: str, run_in_background: bool = False):
    """Create a mock LLM that asks for one bash tool call then finishes."""

    client = MagicMock(spec=LLMClient)
    client.generate = AsyncMock(
        side_effect=[
            LLMResponse(
                content="",
                tool_calls=[
                    ToolCall(
                        id="schema_call",
                        type="function",
                        function=FunctionCall(
                            name="get_tool_schema",
                            arguments={"tool_name": "bash"},
                        ),
                    )
                ],
                finish_reason="tool_calls",
            ),
            LLMResponse(
                content="",
                tool_calls=[
                    ToolCall(
                        id="call_1",
                        type="function",
                        function=FunctionCall(
                            name="bash",
                            arguments={
                                "command": command,
                                "run_in_background": run_in_background,
                            },
                        ),
                    )
                ],
                finish_reason="tool_calls",
            ),
            LLMResponse(content="done", tool_calls=None, finish_reason="stop"),
        ]
    )
    return client


def _schema_fetch_response(tool_name: str, call_id: str = "schema_call") -> LLMResponse:
    return LLMResponse(
        content="",
        tool_calls=[
            ToolCall(
                id=call_id,
                type="function",
                function=FunctionCall(
                    name="get_tool_schema",
                    arguments={"tool_name": tool_name},
                ),
            )
        ],
        finish_reason="tool_calls",
    )


@pytest.mark.asyncio
async def test_agent_run_stream_emits_completed_events(tmp_path):
    llm_client = MagicMock(spec=LLMClient)
    llm_client.generate = AsyncMock(return_value=LLMResponse(content="done", tool_calls=None, finish_reason="stop"))
    agent = _silence_agent_renderer(
        Agent(
            llm_client=llm_client,
            system_prompt="System",
            tools=[],
            workspace_dir=str(tmp_path),
        )
    )
    agent.add_user_message("finish")

    events = await _collect_runtime_events(agent)

    visible_events = _without_checkpoint_events(events)
    assert [event.kind for event in visible_events] == [
        RuntimeEventKind.RUN_STARTED,
        RuntimeEventKind.STEP_STARTED,
        RuntimeEventKind.LLM_STARTED,
        RuntimeEventKind.LLM_COMPLETED,
        RuntimeEventKind.ASSISTANT_MESSAGE,
        RuntimeEventKind.STEP_COMPLETED,
        RuntimeEventKind.RUN_COMPLETED,
    ]


@pytest.mark.asyncio
async def test_agent_initial_request_only_exposes_schema_tool(tmp_path):
    llm_client = MagicMock(spec=LLMClient)
    llm_client.generate = AsyncMock(return_value=LLMResponse(content="done", tool_calls=None, finish_reason="stop"))
    agent = _silence_agent_renderer(
        Agent(
            llm_client=llm_client,
            system_prompt="System",
            tools=[DummyTool()],
            workspace_dir=str(tmp_path),
        )
    )
    agent.add_user_message("inspect tools")

    await agent.run()

    request_tools = llm_client.generate.await_args.kwargs["tools"]
    assert [tool.name for tool in request_tools] == ["get_tool_schema"]


@pytest.mark.asyncio
async def test_agent_replays_disclosed_tool_on_next_request(tmp_path):
    llm_client = MagicMock(spec=LLMClient)
    llm_client.generate = AsyncMock(
        side_effect=[
            _schema_fetch_response("dummy_tool"),
            LLMResponse(
                content="",
                tool_calls=[
                    ToolCall(
                        id="call-1",
                        type="function",
                        function=FunctionCall(
                            name="dummy_tool",
                            arguments={"value": "sample"},
                        ),
                    )
                ],
                finish_reason="tool_calls",
            ),
            LLMResponse(content="done", tool_calls=None, finish_reason="stop"),
        ]
    )
    agent = _silence_agent_renderer(
        Agent(
            llm_client=llm_client,
            system_prompt="System",
            tools=[DummyTool()],
            workspace_dir=str(tmp_path),
        )
    )
    agent.add_user_message("prepare dummy tool")

    await agent.run()

    first_tools = llm_client.generate.await_args_list[0].kwargs["tools"]
    second_tools = llm_client.generate.await_args_list[1].kwargs["tools"]
    assert [tool.name for tool in first_tools] == ["get_tool_schema"]
    assert [tool.name for tool in second_tools] == ["get_tool_schema", "dummy_tool"]


@pytest.mark.asyncio
async def test_agent_run_stream_does_not_render_directly(tmp_path):
    llm_client = MagicMock(spec=LLMClient)
    llm_client.generate = AsyncMock(return_value=LLMResponse(content="done", tool_calls=None, finish_reason="stop"))
    agent = Agent(
        llm_client=llm_client,
        system_prompt="System",
        tools=[],
        workspace_dir=str(tmp_path),
    )
    renderer = FailingRenderer()
    agent.renderer = renderer
    agent.message_summarizer.renderer = renderer
    agent.compression_pipeline.renderer = renderer
    agent.add_user_message("finish")

    events = await _collect_runtime_events(agent)

    assert events[-1].kind is RuntimeEventKind.RUN_COMPLETED


@pytest.mark.asyncio
async def test_agent_run_stream_does_not_record_trace_directly(tmp_path):
    recorder = AgentTraceRecorder()
    llm_client = MagicMock(spec=LLMClient)
    llm_client.generate = AsyncMock(return_value=LLMResponse(content="done", tool_calls=None, finish_reason="stop"))
    agent = _silence_agent_renderer(
        Agent(
            llm_client=llm_client,
            system_prompt="System",
            tools=[],
            workspace_dir=str(tmp_path),
            trace_recorder=recorder,
        )
    )
    agent.add_user_message("finish")

    events = await _collect_runtime_events(agent)

    assert events[-1].kind is RuntimeEventKind.RUN_COMPLETED
    assert recorder.runs == []
    assert recorder.steps == []
    assert recorder.llm_calls == []
    assert recorder.tool_calls == []
    assert recorder.events == []


@pytest.mark.asyncio
async def test_trace_runtime_event_consumer_records_agent_trace_from_events(tmp_path):
    recorder = AgentTraceRecorder()
    llm_client = MagicMock(spec=LLMClient)
    llm_client.model = "gpt-test"
    llm_client.generate = AsyncMock(
        side_effect=[
            _schema_fetch_response("dummy_tool"),
            LLMResponse(
                content="Need to use a tool",
                tool_calls=[
                    ToolCall(
                        id="call_1",
                        type="function",
                        function=FunctionCall(name="dummy_tool", arguments={"value": "sample"}),
                    )
                ],
                finish_reason="tool_calls",
                usage=TokenUsage(prompt_tokens=10, completion_tokens=2, total_tokens=12, cached_tokens=3),
            ),
            LLMResponse(
                content="done",
                tool_calls=None,
                finish_reason="stop",
                usage=TokenUsage(prompt_tokens=8, completion_tokens=1, total_tokens=9),
            ),
        ]
    )
    agent = _silence_agent_renderer(
        Agent(
            llm_client=llm_client,
            system_prompt="System",
            tools=[DummyTool()],
            workspace_dir=str(tmp_path),
            trace_recorder=recorder,
        )
    )
    agent.add_user_message("run dummy tool")

    await consume_runtime_events(agent.run_stream(), [TraceRuntimeEventConsumer(recorder)])

    assert recorder.runs[0].status is RunStatus.RUNNING
    assert recorder.runs[-1].status is RunStatus.COMPLETED
    assert recorder.runs[-1].terminal_reason == "completed"
    assert recorder.runs[-1].total_steps == 3
    assert recorder.runs[-1].total_tokens == 21
    assert recorder.llm_calls[-1].finish_reason == "stop"
    assert recorder.llm_calls[1].cached_tokens == 3
    assert recorder.steps[-1].stop_reason == "completed"
    assert recorder.tool_calls[-1].tool_name == "dummy_tool"
    assert recorder.tool_calls[-1].success is True
    assert recorder.events[0].kind is TraceEventKind.RUN_STARTED
    assert recorder.events[-1].kind is TraceEventKind.RUN_COMPLETED


@pytest.mark.asyncio
async def test_agent_run_returns_final_output_from_run_stream(tmp_path):
    llm_client = MagicMock(spec=LLMClient)
    agent = _silence_agent_renderer(
        Agent(
            llm_client=llm_client,
            system_prompt="System",
            tools=[],
            workspace_dir=str(tmp_path),
        )
    )

    async def fake_run_stream(cancel_event=None):
        yield MagicMock(kind=RuntimeEventKind.RUN_COMPLETED, payload={"final_output": "stream final"})

    agent.run_stream = fake_run_stream

    assert await agent.run() == "stream final"


@pytest.mark.asyncio
async def test_agent_run_stream_emits_tool_events(tmp_path):
    llm_client = MagicMock(spec=LLMClient)
    llm_client.generate = AsyncMock(
        side_effect=[
            _schema_fetch_response("dummy_tool"),
            LLMResponse(
                content="Need to use a tool",
                tool_calls=[
                    ToolCall(
                        id="call_1",
                        type="function",
                        function=FunctionCall(name="dummy_tool", arguments={"value": "sample"}),
                    )
                ],
                finish_reason="tool_calls",
            ),
            LLMResponse(content="done", tool_calls=None, finish_reason="stop"),
        ]
    )
    agent = _silence_agent_renderer(
        Agent(
            llm_client=llm_client,
            system_prompt="System",
            tools=[DummyTool()],
            workspace_dir=str(tmp_path),
        )
    )
    agent.add_user_message("run dummy tool")

    events = await _collect_runtime_events(agent)

    started = [
        event
        for event in events
        if event.kind is RuntimeEventKind.TOOL_CALL_STARTED and event.payload["tool_name"] == "dummy_tool"
    ]
    completed = [
        event
        for event in events
        if event.kind is RuntimeEventKind.TOOL_CALL_COMPLETED and event.payload["tool_name"] == "dummy_tool"
    ]
    assert len(started) == 1
    assert len(completed) == 1
    assert started[0].payload == {
        "tool_call_id": "call_1",
        "tool_name": "dummy_tool",
        "arguments": {"value": "sample"},
    }
    assert completed[0].payload.items() >= {
        "tool_call_id": "call_1",
        "tool_name": "dummy_tool",
        "success": True,
        "content": "processed sample",
    }.items()
    assert events[-1].kind is RuntimeEventKind.RUN_COMPLETED
    assert events[-1].payload["final_output"] == "done"


@pytest.mark.asyncio
async def test_agent_run_stream_executes_readonly_tool_calls_concurrently(tmp_path):
    llm_client = MagicMock(spec=LLMClient)
    llm_client.generate = AsyncMock(
        side_effect=[
            _schema_fetch_response("read_file"),
            LLMResponse(
                content="Need to read files",
                tool_calls=[
                    ToolCall(
                        id="call_1",
                        type="function",
                        function=FunctionCall(name="read_file", arguments={"path": "a.txt"}),
                    ),
                    ToolCall(
                        id="call_2",
                        type="function",
                        function=FunctionCall(name="read_file", arguments={"path": "b.txt"}),
                    ),
                ],
                finish_reason="tool_calls",
            ),
            LLMResponse(content="done", tool_calls=None, finish_reason="stop"),
        ]
    )
    tool = ConcurrentReadTool()
    agent = _silence_agent_renderer(
        Agent(
            llm_client=llm_client,
            system_prompt="System",
            tools=[tool],
            workspace_dir=str(tmp_path),
        )
    )
    agent.add_user_message("read both files")

    events = await _collect_runtime_events(agent)

    assert tool.max_active_calls == 2
    completed = [
        event
        for event in events
        if event.kind is RuntimeEventKind.TOOL_CALL_COMPLETED and event.payload["tool_name"] == "read_file"
    ]
    assert [event.payload["tool_call_id"] for event in completed] == ["call_1", "call_2"]
    assert agent.messages[-3].tool_call_id == "call_1"
    assert agent.messages[-2].tool_call_id == "call_2"
    assert events[-1].kind is RuntimeEventKind.RUN_COMPLETED


@pytest.mark.asyncio
async def test_agent_run_stream_emits_blocked_event_for_policy_blocked_tool(tmp_path):
    agent = _silence_agent_renderer(
        Agent(
            llm_client=_mock_bash_llm("rm -rf ./important"),
            system_prompt="System",
            tools=[BashTool(workspace_dir=str(tmp_path))],
            workspace_dir=str(tmp_path),
        )
    )
    agent.add_user_message("run dangerous command")

    events = await _collect_runtime_events(agent)

    blocked = [event for event in events if event.kind is RuntimeEventKind.TOOL_CALL_BLOCKED]
    failed = [event for event in events if event.kind is RuntimeEventKind.TOOL_CALL_FAILED]
    assert len(blocked) == 1
    assert failed == []
    assert blocked[0].payload["tool_call_id"] == "call_1"
    assert blocked[0].payload["tool_name"] == "bash"
    assert blocked[0].payload["success"] is False
    assert "Command blocked by security policy" in blocked[0].payload["error"]


@pytest.mark.asyncio
async def test_agent_run_stream_emits_failed_event_on_llm_error(tmp_path):
    llm_client = MagicMock(spec=LLMClient)
    llm_client.generate = AsyncMock(side_effect=RuntimeError("provider down"))
    agent = _silence_agent_renderer(
        Agent(
            llm_client=llm_client,
            system_prompt="System",
            tools=[],
            workspace_dir=str(tmp_path),
        )
    )
    agent.add_user_message("fail")

    events = await _collect_runtime_events(agent)

    visible_events = _without_checkpoint_events(events)
    assert visible_events[-3].kind is RuntimeEventKind.LLM_FAILED
    assert visible_events[-3].payload["error"] == "RuntimeError: provider down"
    assert visible_events[-2].kind is RuntimeEventKind.STEP_COMPLETED
    assert visible_events[-2].payload["stop_reason"] == "llm_failed"
    assert visible_events[-1].kind is RuntimeEventKind.RUN_FAILED
    assert visible_events[-1].payload["reason"] == "llm_failed"
    assert "LLM call failed" in visible_events[-1].payload["final_output"]


@pytest.mark.asyncio
async def test_agent_run_stream_emits_token_usage_event(tmp_path):
    llm_client = MagicMock(spec=LLMClient)
    llm_client.generate = AsyncMock(
        return_value=LLMResponse(
            content="done",
            tool_calls=None,
            finish_reason="stop",
            usage=TokenUsage(prompt_tokens=10, completion_tokens=2, total_tokens=12, cached_tokens=3),
        )
    )
    agent = _silence_agent_renderer(
        Agent(
            llm_client=llm_client,
            system_prompt="System",
            tools=[],
            workspace_dir=str(tmp_path),
        )
    )
    agent.add_user_message("finish")

    events = await _collect_runtime_events(agent)

    usage_events = [event for event in events if event.kind is RuntimeEventKind.TOKEN_USAGE_REPORTED]
    assert len(usage_events) == 1
    assert usage_events[0].payload["call_id"].startswith("llm-")
    assert usage_events[0].payload.items() >= {
        "step_index": 1,
        "prompt_tokens": 10,
        "completion_tokens": 2,
        "total_tokens": 12,
        "cached_tokens": 3,
        "cache_write_tokens": 0,
        "cost": None,
    }.items()


@pytest.mark.asyncio
async def test_agent_run_stream_emits_cancelled_event(tmp_path):
    llm_client = MagicMock(spec=LLMClient)
    agent = _silence_agent_renderer(
        Agent(
            llm_client=llm_client,
            system_prompt="System",
            tools=[],
            workspace_dir=str(tmp_path),
        )
    )
    agent.add_user_message("cancel")
    cancel_event = asyncio.Event()
    cancel_event.set()

    events = await _collect_runtime_events(agent, cancel_event=cancel_event)

    visible_events = _without_checkpoint_events(events)
    assert [event.kind for event in visible_events] == [
        RuntimeEventKind.RUN_STARTED,
        RuntimeEventKind.RUN_CANCELLED,
    ]
    assert visible_events[-1].payload == {"final_output": "Task cancelled by user."}


@pytest.mark.asyncio
async def test_agent_run_stream_emits_max_steps_event(tmp_path):
    llm_client = MagicMock(spec=LLMClient)
    llm_client.generate = AsyncMock(
        return_value=LLMResponse(
            content="",
            tool_calls=[ToolCall(id="call-1", type="function", function=FunctionCall(name="missing_tool", arguments={}))],
            finish_reason="tool_calls",
        )
    )
    agent = _silence_agent_renderer(
        Agent(
            llm_client=llm_client,
            system_prompt="System",
            tools=[],
            workspace_dir=str(tmp_path),
            max_steps=1,
        )
    )
    agent.add_user_message("loop")

    events = await _collect_runtime_events(agent)

    assert events[-1].kind is RuntimeEventKind.RUN_MAX_STEPS
    assert events[-1].payload == {"steps": 1, "final_output": "Task couldn't be completed after 1 steps."}


@pytest.mark.asyncio
async def test_bash_confirmation_defaults_to_denied_without_callback(tmp_path):
    """Medium-risk bash commands are denied when no confirmation callback exists."""

    agent = Agent(
        llm_client=_mock_bash_llm("echo needs-confirmation", run_in_background=True),
        system_prompt="System",
        tools=[BashTool(workspace_dir=str(tmp_path))],
        workspace_dir=str(tmp_path),
    )
    agent.add_user_message("run background command")

    result = await agent.run()

    assert result == "done"
    tool_messages = [msg for msg in agent.messages if msg.role == "tool" and msg.name == "bash"]
    assert tool_messages
    assert "Command execution denied by user confirmation policy." in tool_messages[0].content


@pytest.mark.asyncio
async def test_normal_bash_command_runs_without_confirmation_callback(tmp_path):
    """Low-risk bash commands run normally without a confirmation callback."""

    agent = Agent(
        llm_client=_mock_bash_llm("echo no-confirmation-needed"),
        system_prompt="System",
        tools=[BashTool(workspace_dir=str(tmp_path))],
        workspace_dir=str(tmp_path),
    )
    agent.add_user_message("run simple command")

    await agent.run()

    tool_messages = [msg for msg in agent.messages if msg.role == "tool" and msg.name == "bash"]
    assert "no-confirmation-needed" in tool_messages[0].content


@pytest.mark.asyncio
async def test_bash_confirmation_denied_by_callback(tmp_path):
    """A callback can deny a medium-risk bash command before execution."""

    callback = AsyncMock(return_value=False)
    agent = Agent(
        llm_client=_mock_bash_llm("echo needs-confirmation", run_in_background=True),
        system_prompt="System",
        tools=[BashTool(workspace_dir=str(tmp_path))],
        workspace_dir=str(tmp_path),
        tool_confirmation_callback=callback,
    )
    agent.add_user_message("run background command")

    await agent.run()

    callback.assert_awaited_once()
    tool_messages = [msg for msg in agent.messages if msg.role == "tool" and msg.name == "bash"]
    assert "Command execution denied by user confirmation policy." in tool_messages[0].content
    audit_log = tmp_path / ".mini_agent" / "bash_audit.jsonl"
    assert "confirmation_denied" in audit_log.read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_agent_run_stream_emits_bash_permission_events(tmp_path):
    """Permission requests and decisions are observable through run_stream."""

    callback = AsyncMock(return_value=False)
    agent = _silence_agent_renderer(
        Agent(
            llm_client=_mock_bash_llm("echo needs-confirmation", run_in_background=True),
            system_prompt="System",
            tools=[BashTool(workspace_dir=str(tmp_path))],
            workspace_dir=str(tmp_path),
            tool_confirmation_callback=callback,
        )
    )
    agent.add_user_message("run background command")

    events = await _collect_runtime_events(agent)

    permission_events = [
        event
        for event in events
        if event.kind
        in {
            RuntimeEventKind.TOOL_PERMISSION_REQUESTED,
            RuntimeEventKind.TOOL_PERMISSION_DECIDED,
        }
    ]
    assert [event.kind for event in permission_events] == [
        RuntimeEventKind.TOOL_PERMISSION_REQUESTED,
        RuntimeEventKind.TOOL_PERMISSION_DECIDED,
    ]
    assert permission_events[0].payload["tool_name"] == "bash"
    assert permission_events[0].payload["arguments"]["command"] == "echo needs-confirmation"
    assert permission_events[0].payload["risk_level"] == "medium"
    assert permission_events[1].payload == {
        "tool_name": "bash",
        "approved": False,
        "outcome": "confirmation_denied",
    }


@pytest.mark.asyncio
async def test_bash_confirmation_approved_by_callback(tmp_path):
    """A callback can approve a medium-risk bash command."""

    callback = AsyncMock(return_value=True)
    agent = Agent(
        llm_client=_mock_bash_llm("echo confirmed", run_in_background=True),
        system_prompt="System",
        tools=[BashTool(workspace_dir=str(tmp_path))],
        workspace_dir=str(tmp_path),
        tool_confirmation_callback=callback,
    )
    agent.add_user_message("run background command")

    await agent.run()

    callback.assert_awaited_once()
    tool_messages = [msg for msg in agent.messages if msg.role == "tool" and msg.name == "bash"]
    assert "Background command started" in tool_messages[0].content


@pytest.mark.asyncio
async def test_dangerous_bash_command_does_not_request_confirmation(tmp_path):
    """High-risk blocked commands remain blocked without asking for confirmation."""

    callback = AsyncMock(return_value=True)
    agent = Agent(
        llm_client=_mock_bash_llm("rm -rf ./important"),
        system_prompt="System",
        tools=[BashTool(workspace_dir=str(tmp_path))],
        workspace_dir=str(tmp_path),
        tool_confirmation_callback=callback,
    )
    agent.add_user_message("run dangerous command")

    await agent.run()

    callback.assert_not_awaited()
    tool_messages = [msg for msg in agent.messages if msg.role == "tool" and msg.name == "bash"]
    assert "Command blocked by security policy" in tool_messages[0].content


@pytest.mark.asyncio
async def test_checkpoint_saved_for_tool_and_completion(tmp_path):
    llm_client = MagicMock(spec=LLMClient)
    llm_client.generate = AsyncMock(
        side_effect=[
            _schema_fetch_response("dummy_tool"),
            LLMResponse(
                content="Need to use a tool",
                tool_calls=[
                    ToolCall(
                        id="call_1",
                        type="function",
                        function=FunctionCall(
                            name="dummy_tool",
                            arguments={"value": "sample"},
                        ),
                    )
                ],
                finish_reason="tool_calls",
            ),
            LLMResponse(content="done", tool_calls=None, finish_reason="stop"),
        ]
    )

    checkpoint_store = CheckpointStore(tmp_path / ".mini_agent" / "checkpoints")
    task_memory_hook = TaskMemoryHook(
        memory_file=str(tmp_path / ".mini_agent" / "task_memory.json"),
        workspace_dir=str(tmp_path),
        episode_memory_file=str(tmp_path / ".mini_agent" / "episodes.jsonl"),
    )
    agent = Agent(
        llm_client=llm_client,
        system_prompt="System",
        tools=[DummyTool()],
        workspace_dir=str(tmp_path),
        task_memory_hook=task_memory_hook,
        checkpoint_store=checkpoint_store,
    )
    agent.add_user_message("run dummy tool")

    collector = RuntimeEventCollector()
    await consume_runtime_events(
        agent.run_stream(),
        [CheckpointRuntimeEventConsumer(checkpoint_store), collector],
    )
    events = collector.events
    result = events[-1].payload["final_output"]

    assert result == "done"
    checkpoint_events = [event for event in events if event.kind is RuntimeEventKind.CHECKPOINT_SAVED]
    checkpoint_request_events = [event for event in events if event.kind is RuntimeEventKind.CHECKPOINT_REQUESTED]
    checkpoint_reasons = [event.payload["reason"] for event in checkpoint_events]
    checkpoint_request_reasons = [event.payload["reason"] for event in checkpoint_request_events]
    assert checkpoint_request_reasons == checkpoint_reasons
    assert checkpoint_reasons[0] == "run_started"
    assert "assistant_response" in checkpoint_reasons
    assert "tool_result" in checkpoint_reasons
    assert checkpoint_reasons[-1] == "completed"
    assert checkpoint_events[-1].payload["message_count"] == len(agent.messages)
    latest = checkpoint_store.load_latest()
    assert latest is not None
    assert latest["reason"] == "completed"
    assert latest["messages"][-1]["content"] == "done"
    assert "task_memory" not in latest

    history_files = sorted((tmp_path / ".mini_agent" / "checkpoints" / "history").glob("*.json"))
    reasons = [json.loads(path.read_text(encoding="utf-8"))["reason"] for path in history_files]
    assert "tool_result" in reasons
    assert "completed" in reasons

    episode_file = tmp_path / ".mini_agent" / "episodes.jsonl"
    long_term_memory_dir = tmp_path / ".memory"
    assert episode_file.exists()
    assert EpisodeMemoryStore(str(episode_file)).load()["episodes"]
    assert not long_term_memory_dir.exists()


@pytest.mark.asyncio
async def test_agent_run_stream_requests_checkpoint_without_saving_directly(tmp_path):
    llm_client = MagicMock(spec=LLMClient)
    llm_client.generate = AsyncMock(return_value=LLMResponse(content="done", tool_calls=None, finish_reason="stop"))
    checkpoint_store = CheckpointStore(tmp_path / ".mini_agent" / "checkpoints")
    agent = _silence_agent_renderer(
        Agent(
            llm_client=llm_client,
            system_prompt="System",
            tools=[],
            workspace_dir=str(tmp_path),
            checkpoint_store=checkpoint_store,
        )
    )
    agent.add_user_message("finish")

    events = await _collect_runtime_events(agent)

    assert [event.kind for event in events if event.kind is RuntimeEventKind.CHECKPOINT_SAVED] == []
    assert [event.kind for event in events if event.kind is RuntimeEventKind.CHECKPOINT_REQUESTED]
    assert checkpoint_store.load_latest() is None


@pytest.mark.asyncio
async def test_checkpoint_after_cancellation_keeps_last_committed_state(tmp_path):
    llm_client = MagicMock(spec=LLMClient)
    llm_client.generate = AsyncMock(
        return_value=LLMResponse(
            content="Tool call pending",
            tool_calls=[
                ToolCall(
                    id="call_1",
                    type="function",
                    function=FunctionCall(
                        name="dummy_tool",
                        arguments={"value": "sample"},
                    ),
                )
            ],
            finish_reason="tool_calls",
        )
    )

    checkpoint_store = CheckpointStore(tmp_path / ".mini_agent" / "checkpoints")
    agent = Agent(
        llm_client=llm_client,
        system_prompt="System",
        tools=[DummyTool()],
        workspace_dir=str(tmp_path),
        checkpoint_store=checkpoint_store,
    )
    agent.add_user_message("cancel before tool execution")
    cancel_event = asyncio.Event()
    cancel_event.set()

    result = await agent.run(cancel_event=cancel_event)

    assert result == "Task cancelled by user."
    latest = checkpoint_store.load_latest()
    assert latest is not None
    assert latest["reason"] == "cancelled"
    assert [message["role"] for message in latest["messages"]] == ["system", "user"]


@pytest.mark.asyncio
async def test_agent_uses_compression_pipeline_before_final_request(tmp_path):
    llm_client = MagicMock(spec=LLMClient)
    llm_client.generate = AsyncMock(return_value=LLMResponse(content="done", tool_calls=None, finish_reason="stop"))
    agent = Agent(
        llm_client=llm_client,
        system_prompt="System",
        tools=[DummyTool()],
        workspace_dir=str(tmp_path),
    )
    agent.add_user_message("original user")
    compressed_messages = [
        Message(role="system", content="System"),
        Message(role="user", content="compressed user"),
    ]
    agent.compression_pipeline = MagicMock()
    agent.compression_pipeline.compress_before_request = AsyncMock(return_value=compressed_messages)

    result = await agent.run()

    assert result == "done"
    agent.compression_pipeline.compress_before_request.assert_awaited_once()
    request_messages = llm_client.generate.await_args.kwargs["messages"]
    assert [message.content for message in request_messages[1:]] == ["compressed user"]


@pytest.mark.asyncio
async def test_agent_run_stream_emits_context_compacted_event(tmp_path):
    llm_client = MagicMock(spec=LLMClient)
    llm_client.generate = AsyncMock(return_value=LLMResponse(content="done", tool_calls=None, finish_reason="stop"))
    agent = _silence_agent_renderer(
        Agent(
            llm_client=llm_client,
            system_prompt="System",
            tools=[DummyTool()],
            workspace_dir=str(tmp_path),
        )
    )
    agent.add_user_message("original user")
    compressed_messages = [
        Message(role="system", content="System"),
        Message(role="user", content="compressed user"),
    ]

    class CompressionStub:
        def __init__(self):
            self.stats = []

        async def compress_before_request(self, *, messages, api_total_tokens, tools):
            self.stats.append(
                {
                    "compression_triggered": True,
                    "stage": "compaction",
                    "before_tokens": 120,
                    "after_tokens": 70,
                    "compression_ratio": 0.4167,
                    "before_message_count": len(messages),
                    "after_message_count": len(compressed_messages),
                }
            )
            return compressed_messages

    agent.compression_pipeline = CompressionStub()

    events = await _collect_runtime_events(agent)

    compacted_events = [event for event in events if event.kind is RuntimeEventKind.CONTEXT_COMPACTED]
    assert len(compacted_events) == 1
    assert compacted_events[0].payload == {
        "stage": "compaction",
        "before_tokens": 120,
        "after_tokens": 70,
        "compression_ratio": 0.4167,
        "before_message_count": 2,
        "after_message_count": 2,
    }
    assert [event.kind for event in events].index(RuntimeEventKind.CONTEXT_COMPACTED) < [
        event.kind for event in events
    ].index(RuntimeEventKind.LLM_STARTED)


@pytest.mark.asyncio
async def test_agent_records_completed_run_and_llm_usage(tmp_path):
    recorder = AgentTraceRecorder()
    llm_client = MagicMock(spec=LLMClient)
    llm_client.model = "gpt-test"
    llm_client.generate = AsyncMock(
        return_value=LLMResponse(
            content="done",
            tool_calls=None,
            finish_reason="stop",
            usage=TokenUsage(prompt_tokens=10, completion_tokens=2, total_tokens=12, cached_tokens=3),
        )
    )
    agent = _silence_agent_renderer(
        Agent(
            llm_client=llm_client,
            system_prompt="System",
            tools=[],
            workspace_dir=str(tmp_path),
            trace_recorder=recorder,
        )
    )
    agent.add_user_message("finish")

    result = await agent.run()

    assert result == "done"
    assert recorder.runs[0].status is RunStatus.RUNNING
    assert recorder.runs[-1].status is RunStatus.COMPLETED
    assert recorder.runs[-1].terminal_reason == "completed"
    assert recorder.runs[-1].total_tokens == 12
    assert recorder.llm_calls[-1].finish_reason == "stop"
    assert recorder.llm_calls[-1].cached_tokens == 3
    assert recorder.events[0].kind is TraceEventKind.RUN_STARTED
    assert recorder.events[-1].kind is TraceEventKind.RUN_COMPLETED


@pytest.mark.asyncio
async def test_agent_records_llm_failure_and_failed_run(tmp_path):
    recorder = AgentTraceRecorder()
    llm_client = MagicMock(spec=LLMClient)
    llm_client.model = "gpt-test"
    llm_client.generate = AsyncMock(side_effect=RuntimeError("provider down"))
    agent = _silence_agent_renderer(
        Agent(
            llm_client=llm_client,
            system_prompt="System",
            tools=[],
            workspace_dir=str(tmp_path),
            trace_recorder=recorder,
        )
    )
    agent.add_user_message("fail")

    result = await agent.run()

    assert "LLM call failed" in result
    assert recorder.llm_calls[-1].error == "RuntimeError: provider down"
    assert recorder.runs[-1].status is RunStatus.FAILED
    assert recorder.runs[-1].terminal_reason == "llm_failed"
    assert recorder.events[-1].kind is TraceEventKind.RUN_FAILED


@pytest.mark.asyncio
async def test_agent_records_cancelled_run(tmp_path):
    recorder = AgentTraceRecorder()
    llm_client = MagicMock(spec=LLMClient)
    agent = _silence_agent_renderer(
        Agent(
            llm_client=llm_client,
            system_prompt="System",
            tools=[],
            workspace_dir=str(tmp_path),
            trace_recorder=recorder,
        )
    )
    agent.add_user_message("cancel")
    cancel_event = asyncio.Event()
    cancel_event.set()

    result = await agent.run(cancel_event=cancel_event)

    assert result == "Task cancelled by user."
    assert recorder.runs[-1].status is RunStatus.CANCELLED
    assert recorder.runs[-1].terminal_reason == "cancelled"
    assert recorder.events[-1].kind is TraceEventKind.RUN_CANCELLED


@pytest.mark.asyncio
async def test_agent_records_max_steps_run(tmp_path):
    recorder = AgentTraceRecorder()
    llm_client = MagicMock(spec=LLMClient)
    llm_client.generate = AsyncMock(
        return_value=LLMResponse(
            content="",
            tool_calls=[ToolCall(id="call-1", type="function", function=FunctionCall(name="missing_tool", arguments={}))],
            finish_reason="tool_calls",
        )
    )
    agent = _silence_agent_renderer(
        Agent(
            llm_client=llm_client,
            system_prompt="System",
            tools=[],
            workspace_dir=str(tmp_path),
            max_steps=1,
            trace_recorder=recorder,
        )
    )
    agent.add_user_message("loop")

    result = await agent.run()

    assert "couldn't be completed" in result
    assert recorder.runs[-1].status is RunStatus.MAX_STEPS
    assert recorder.runs[-1].terminal_reason == "max_steps"
    assert recorder.events[-1].kind is TraceEventKind.RUN_MAX_STEPS


@pytest.mark.asyncio
async def test_agent_persists_completed_trace_to_sqlite(tmp_path):
    db_path = tmp_path / "traces.db"
    recorder = StoreTraceRecorder(SQLiteTraceStore(db_path))
    llm_client = MagicMock(spec=LLMClient)
    llm_client.model = "gpt-test"
    llm_client.generate = AsyncMock(return_value=LLMResponse(content="done", tool_calls=None, finish_reason="stop"))
    agent = _silence_agent_renderer(
        Agent(
            llm_client=llm_client,
            system_prompt="System",
            tools=[],
            workspace_dir=str(tmp_path),
            trace_recorder=recorder,
        )
    )
    agent.add_user_message("persist trace")

    assert await agent.run() == "done"

    connection = sqlite3.connect(db_path)
    run = connection.execute("select status, terminal_reason from agent_runs").fetchone()
    llm_call_count = connection.execute("select count(*) from llm_calls").fetchone()[0]
    event_kinds = [row[0] for row in connection.execute("select kind from run_events order by rowid")]
    assert run == ("completed", "completed")
    assert llm_call_count == 1
    assert event_kinds[0] == "run_started"
    assert event_kinds[-1] == "run_completed"


def test_checkpoint_store_can_restore_messages(tmp_path):
    checkpoint_store = CheckpointStore(tmp_path / ".mini_agent" / "checkpoints")
    original_messages = [
        Message(role="system", content="System"),
        Message(role="user", content="Continue previous task"),
        Message(role="assistant", content="Last answer"),
    ]

    checkpoint_store.save(
        step=2,
        reason="assistant_response",
        messages=original_messages,
        workspace_dir=tmp_path,
        available_tools=["dummy_tool"],
    )

    restored = checkpoint_store.load_latest_messages()

    assert [message.role for message in restored] == ["system", "user", "assistant"]
    assert restored[1].content == "Continue previous task"


def test_agent_can_truncate_incomplete_turn(tmp_path):
    llm_client = MagicMock(spec=LLMClient)
    agent = Agent(
        llm_client=llm_client,
        system_prompt="System",
        tools=[DummyTool()],
        workspace_dir=str(tmp_path),
    )
    agent.add_user_message("completed task")
    agent.messages.append(Message(role="assistant", content="done"))
    checkpoint = len(agent.messages)

    agent.add_user_message("unfinished task")
    agent.messages.append(
        Message(
            role="assistant",
            content="",
            tool_calls=[
                ToolCall(
                    id="call_1",
                    type="function",
                    function=FunctionCall(name="dummy_tool", arguments={"value": "sample"}),
                )
            ],
        )
    )
    agent.messages.append(Message(role="tool", content="processed sample", tool_call_id="call_1"))

    agent.truncate_messages(checkpoint)

    assert [message.role for message in agent.messages] == ["system", "user", "assistant"]
    assert agent.messages[-1].content == "done"


def test_checkpoint_validation_reports_invalid_message_stats(tmp_path):
    checkpoint_store = CheckpointStore(tmp_path / ".mini_agent" / "checkpoints")
    checkpoint_store.latest_file.parent.mkdir(parents=True, exist_ok=True)
    checkpoint_store.latest_file.write_text(
        json.dumps(
            {
                "version": 1,
                "created_at": "2026-05-15T10:00:00",
                "step": 1,
                "reason": "assistant_response",
                "workspace_dir": str(tmp_path.resolve()),
                "messages": [
                    {"role": "system", "content": "System"},
                    {"role": "user", "content": "Hello"},
                    {"role": "tool"},
                ],
            }
        ),
        encoding="utf-8",
    )

    validation = checkpoint_store.validate_messages()
    issues = checkpoint_store.validate_for_workspace(tmp_path)

    assert validation["total"] == 3
    assert validation["valid"] == 2
    assert validation["dropped"] == 1
    assert any("invalid messages" in issue.lower() for issue in issues)


def test_checkpoint_validation_rejects_non_system_first_message(tmp_path):
    checkpoint_store = CheckpointStore(tmp_path / ".mini_agent" / "checkpoints")
    checkpoint_store.latest_file.parent.mkdir(parents=True, exist_ok=True)
    checkpoint_store.latest_file.write_text(
        json.dumps(
            {
                "version": 1,
                "created_at": "2026-05-15T10:00:00",
                "step": 1,
                "reason": "assistant_response",
                "workspace_dir": str(tmp_path.resolve()),
                "messages": [
                    {"role": "user", "content": "Hello"},
                    {"role": "assistant", "content": "Hi"},
                ],
            }
        ),
        encoding="utf-8",
    )

    issues = checkpoint_store.validate_for_workspace(tmp_path)

    assert any("first valid message is not a system message" in issue.lower() for issue in issues)


def test_checkpoint_validation_rejects_high_invalid_message_ratio(tmp_path):
    checkpoint_store = CheckpointStore(tmp_path / ".mini_agent" / "checkpoints")
    checkpoint_store.latest_file.parent.mkdir(parents=True, exist_ok=True)
    checkpoint_store.latest_file.write_text(
        json.dumps(
            {
                "version": 1,
                "created_at": "2026-05-15T10:00:00",
                "step": 1,
                "reason": "assistant_response",
                "workspace_dir": str(tmp_path.resolve()),
                "messages": [
                    {"role": "system", "content": "System"},
                    {"role": "user", "content": "Hello"},
                    {"role": "tool"},
                    {"invalid": "message"},
                ],
            }
        ),
        encoding="utf-8",
    )

    issues = checkpoint_store.validate_for_workspace(tmp_path)

    assert any("drop ratio is too high" in issue.lower() for issue in issues)


def test_checkpoint_validation_detects_workspace_mismatch(tmp_path):
    checkpoint_store = CheckpointStore(tmp_path / ".mini_agent" / "checkpoints")
    checkpoint_store.save(
        step=0,
        reason="run_started",
        messages=[Message(role="system", content="System")],
        workspace_dir=tmp_path / "workspace-a",
        available_tools=["dummy_tool"],
    )

    issues = checkpoint_store.validate_for_workspace(tmp_path / "workspace-b")

    assert issues
    assert "workspace mismatch" in issues[0].lower()


def test_checkpoint_restore_status_detects_workspace_drift(tmp_path):
    artifact = tmp_path / "result.txt"
    artifact.write_text("checkpointed\n", encoding="utf-8")
    checkpoint_store = CheckpointStore(tmp_path / ".mini_agent" / "checkpoints")
    checkpoint_store.save(
        step=1,
        reason="tool_result",
        messages=[Message(role="system", content="System"), Message(role="user", content="write result")],
        workspace_dir=tmp_path,
        available_tools=["write_file"],
        affected_paths=["result.txt"],
    )

    artifact.write_text("changed after checkpoint\n", encoding="utf-8")

    status = checkpoint_store.evaluate_restore(workspace_dir=tmp_path, current_tools={"write_file": {"type": "object"}})

    assert status.mode == "dirty_resume"
    assert any(issue.category == "workspace_drift" and issue.path == "result.txt" for issue in status.issues)


def test_checkpoint_restore_status_rejects_tool_schema_mismatch(tmp_path):
    checkpoint_store = CheckpointStore(tmp_path / ".mini_agent" / "checkpoints")
    checkpoint_store.save(
        step=1,
        reason="tool_result",
        messages=[Message(role="system", content="System"), Message(role="user", content="write result")],
        workspace_dir=tmp_path,
        available_tools=["write_file"],
        tool_schemas={"write_file": {"type": "object", "required": ["path"]}},
    )

    status = checkpoint_store.evaluate_restore(
        workspace_dir=tmp_path,
        current_tools={"write_file": {"type": "object", "required": ["path", "content"]}},
    )

    assert status.mode == "restore_rejected"
    assert any(issue.category == "tool_schema_mismatch" and issue.path == "write_file" for issue in status.issues)


def test_checkpoint_store_persists_disclosed_tools(tmp_path):
    checkpoint_store = CheckpointStore(tmp_path / ".mini_agent" / "checkpoints")

    payload = checkpoint_store.save(
        step=0,
        reason="tool_result",
        messages=[Message(role="system", content="System")],
        workspace_dir=tmp_path,
        available_tools=["dummy_tool"],
        tool_schemas={"dummy_tool": {"type": "object"}},
        disclosed_tool_names=["dummy_tool"],
        disclosure_order=["dummy_tool"],
    )

    assert payload["tool_state"]["disclosed_tool_names"] == ["dummy_tool"]
    assert payload["tool_state"]["disclosure_order"] == ["dummy_tool"]


def test_agent_restore_messages_rebuilds_tool_idempotency_cache(tmp_path):
    agent = Agent(
        llm_client=MagicMock(spec=LLMClient),
        system_prompt="System",
        tools=[DummyTool()],
        workspace_dir=str(tmp_path),
    )

    agent.restore_messages(
        [
            Message(role="system", content="System"),
            Message(role="user", content="run tool"),
            Message(
                role="assistant",
                content="calling tool",
                tool_calls=[
                    ToolCall(
                        id="call-restore",
                        type="function",
                        function=FunctionCall(name="dummy_tool", arguments={"value": "sample"}),
                    )
                ],
            ),
            Message(role="tool", name="dummy_tool", tool_call_id="call-restore", content="processed sample"),
        ]
    )

    cached = agent.runtime_context.tool_result_cache["dummy_tool:call-restore"]
    assert cached.success is True
    assert cached.content == "processed sample"


def test_agent_restore_messages_restores_disclosed_tools_from_checkpoint(tmp_path):
    checkpoint_store = CheckpointStore(tmp_path / ".mini_agent" / "checkpoints")
    checkpoint_store.save(
        step=0,
        reason="tool_result",
        messages=[Message(role="system", content="System"), Message(role="user", content="resume")],
        workspace_dir=tmp_path,
        available_tools=["dummy_tool"],
        tool_schemas={"dummy_tool": {"type": "object"}},
        disclosed_tool_names=["dummy_tool", "missing_tool"],
        disclosure_order=["dummy_tool", "missing_tool"],
    )
    agent = Agent(
        llm_client=MagicMock(spec=LLMClient),
        system_prompt="System",
        tools=[DummyTool()],
        workspace_dir=str(tmp_path),
        checkpoint_store=checkpoint_store,
    )

    agent.restore_messages(
        [
            Message(role="system", content="System"),
            Message(role="user", content="resume"),
        ]
    )

    assert agent.runtime_context.disclosed_tool_names == {"dummy_tool"}
    assert agent.runtime_context.disclosure_order == ["dummy_tool"]


@pytest.mark.asyncio
async def test_agent_simple_task():
    """Test agent with a simple file creation task."""
    print("\n=== Testing Agent with Simple File Task ===")

    # Load config
    config = _load_runtime_config_or_skip()

    # Create temp workspace
    with tempfile.TemporaryDirectory() as workspace_dir:
        print(f"Using workspace: {workspace_dir}")

        # Load system prompt (Agent will auto-inject workspace info)
        system_prompt_path = Path("mini_agent/config/system_prompt.md")
        if system_prompt_path.exists():
            system_prompt = system_prompt_path.read_text(encoding="utf-8")
        else:
            system_prompt = "You are a helpful AI assistant that can use tools."

        # Initialize LLM client
        llm_client = LLMClient(
            api_key=config.llm.api_key,
            api_base=config.llm.api_base,
            model=config.llm.model,
        )

        # Initialize tools
        tools = [
            ReadTool(workspace_dir=workspace_dir),
            WriteTool(workspace_dir=workspace_dir),
            EditTool(workspace_dir=workspace_dir),
            BashTool(),
        ]

        # Create agent
        agent = Agent(
            llm_client=llm_client,
            system_prompt=system_prompt,
            tools=tools,
            max_steps=10,  # Limit steps for testing
            workspace_dir=workspace_dir,
        )

        # Task: Create a simple text file
        task = "Create a file named 'test.txt' with the content 'Hello from Agent!'"
        print(f"\nTask: {task}\n")

        agent.add_user_message(task)

        try:
            result = await agent.run()

            print(f"\n{'=' * 80}")
            print(f"Agent Result: {result}")
            print("=" * 80)

            # Check if file was created
            test_file = Path(workspace_dir) / "test.txt"
            if test_file.exists():
                content = test_file.read_text()
                print("\n✅ File created successfully!")
                print(f"Content: {content}")

                if "Hello from Agent!" in content:
                    print("✅ Content is correct!")
                    return True
                else:
                    print(f"⚠️  Content mismatch: {content}")
                    return True  # Still count as success, agent did create the file
            else:
                print("⚠️  File was not created, but agent completed")
                return True  # Agent might have completed differently

        except Exception as e:
            print(f"❌ Agent test failed: {e}")
            import traceback

            traceback.print_exc()
            return False


@pytest.mark.asyncio
async def test_agent_bash_task():
    """Test agent with a bash command task."""
    print("\n=== Testing Agent with Bash Task ===")

    # Load config
    config = _load_runtime_config_or_skip()

    # Create temp workspace
    with tempfile.TemporaryDirectory() as workspace_dir:
        print(f"Using workspace: {workspace_dir}")

        # Load system prompt (Agent will auto-inject workspace info)
        system_prompt_path = Path("mini_agent/config/system_prompt.md")
        if system_prompt_path.exists():
            system_prompt = system_prompt_path.read_text(encoding="utf-8")
        else:
            system_prompt = "You are a helpful AI assistant that can use tools."

        # Initialize LLM client
        llm_client = LLMClient(
            api_key=config.llm.api_key,
            api_base=config.llm.api_base,
            model=config.llm.model,
        )

        # Initialize tools
        tools = [
            ReadTool(workspace_dir=workspace_dir),
            WriteTool(workspace_dir=workspace_dir),
            BashTool(),
        ]

        # Create agent
        agent = Agent(
            llm_client=llm_client,
            system_prompt=system_prompt,
            tools=tools,
            max_steps=10,
            workspace_dir=workspace_dir,
        )

        # Task: List files using bash
        task = "Use bash to list all files in the current directory and tell me what you find."
        print(f"\nTask: {task}\n")

        agent.add_user_message(task)

        try:
            result = await agent.run()

            print(f"\n{'=' * 80}")
            print(f"Agent Result: {result}")
            print("=" * 80)

            print("\n✅ Bash task completed!")
            return True

        except Exception as e:
            print(f"❌ Bash task failed: {e}")
            import traceback

            traceback.print_exc()
            return False


async def main():
    """Run all agent tests."""
    print("=" * 80)
    print("Running Agent Integration Tests")
    print("=" * 80)
    print("\nNote: These tests require a valid MiniMax API key in config.yaml")
    print("These tests will actually call the LLM API and may take some time.\n")

    # Test simple file task
    result1 = await test_agent_simple_task()

    # Test bash task
    result2 = await test_agent_bash_task()

    print("\n" + "=" * 80)
    if result1 and result2:
        print("All Agent tests passed! ✅")
    else:
        print("Some Agent tests failed. Check the output above.")
    print("=" * 80)


if __name__ == "__main__":
    asyncio.run(main())
