"""Integration tests for the MiniMax ACP adapter."""

import json
import sqlite3
from types import SimpleNamespace

import pytest
from acp import RequestPermissionResponse
from acp.schema import AllowedOutcome

from mini_agent.acp import MiniMaxACPAgent
from mini_agent.observability import real_trace_paths
from mini_agent.persistence import CheckpointStore
from mini_agent.settings import AgentConfig, Config, LLMConfig, ToolsConfig
from mini_agent.core import RuntimeEventKind, new_runtime_event
from mini_agent.schema import FunctionCall, LLMResponse, ToolCall
from mini_agent.schema import Message
from mini_agent.tools.base import Tool, ToolResult


class DummyConn:
    def __init__(self):
        self.updates = []
        self.permission_requests = []

    async def sessionUpdate(self, payload):
        self.updates.append(payload)

    async def requestPermission(self, payload):
        self.permission_requests.append(payload)
        return RequestPermissionResponse(outcome=AllowedOutcome(outcome="selected", optionId="allow_once"))


class DummyLLM:
    def __init__(self):
        self.calls = 0

    async def generate(self, messages, tools):
        self.calls += 1
        if self.calls == 1:
            return LLMResponse(
                content="",
                thinking="calling echo",
                tool_calls=[
                    ToolCall(
                        id="schema1",
                        type="function",
                        function=FunctionCall(name="get_tool_schema", arguments={"tool_name": "echo"}),
                    )
                ],
                finish_reason="tool",
            )
        if self.calls == 2:
            return LLMResponse(
                content="",
                thinking="calling echo",
                tool_calls=[
                    ToolCall(
                        id="tool1",
                        type="function",
                        function=FunctionCall(name="echo", arguments={"text": "ping"}),
                    )
                ],
                finish_reason="tool",
            )
        return LLMResponse(content="done", thinking=None, tool_calls=None, finish_reason="stop")


class BashPermissionLLM:
    def __init__(self):
        self.calls = 0

    async def generate(self, messages, tools):
        self.calls += 1
        if self.calls == 1:
            return LLMResponse(
                content="",
                tool_calls=[
                    ToolCall(
                        id="schema1",
                        type="function",
                        function=FunctionCall(name="get_tool_schema", arguments={"tool_name": "bash"}),
                    )
                ],
                finish_reason="tool",
            )
        if self.calls == 2:
            return LLMResponse(
                content="",
                tool_calls=[
                    ToolCall(
                        id="bash1",
                        type="function",
                        function=FunctionCall(
                            name="bash",
                            arguments={"command": "echo approved", "run_in_background": True},
                        ),
                    )
                ],
                finish_reason="tool",
            )
        return LLMResponse(content="done", tool_calls=None, finish_reason="stop")


class EchoTool(Tool):
    @property
    def name(self):
        return "echo"

    @property
    def description(self):
        return "Echo helper"

    @property
    def parameters(self):
        return {"type": "object", "properties": {"text": {"type": "string"}}}

    async def execute(self, text: str):
        return ToolResult(success=True, content=f"tool:{text}")


@pytest.fixture
def acp_agent(tmp_path):
    config = Config(
        llm=LLMConfig(api_key="test-key"),
        agent=AgentConfig(max_steps=3, workspace_dir=str(tmp_path)),
        tools=ToolsConfig(),
    )
    conn = DummyConn()
    agent = MiniMaxACPAgent(conn, config, DummyLLM(), [EchoTool()], "system")
    return agent, conn


@pytest.mark.asyncio
async def test_acp_prompt_consumes_agent_run_stream(acp_agent):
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


@pytest.mark.asyncio
async def test_acp_session_uses_shared_agent_runtime_wiring(tmp_path):
    config = Config(
        llm=LLMConfig(api_key="test-key"),
        agent=AgentConfig(
            max_steps=3,
            workspace_dir=str(tmp_path),
            token_limit=2345,
            request_context_limit=4,
        ),
        tools=ToolsConfig(
            enable_bash=False,
            enable_file_tools=False,
            enable_note=False,
            enable_task_memory=True,
        ),
    )
    agent = MiniMaxACPAgent(DummyConn(), config, DummyLLM(), [EchoTool()], "system")

    session = await agent.newSession(SimpleNamespace(cwd=None))
    runtime_agent = agent._sessions[session.sessionId].agent

    assert runtime_agent.token_limit == 2345
    assert runtime_agent.request_context_builder.max_recent_messages == 4
    assert runtime_agent.request_context_builder.layer_budgets == config.agent.context_layer_budgets.to_prompt_layer_budgets()
    assert runtime_agent.checkpoint_store is not None
    assert runtime_agent.task_memory_hook is not None


@pytest.mark.asyncio
async def test_acp_prompt_persists_ide_trace_with_session_metadata(tmp_path):
    config = Config(
        llm=LLMConfig(api_key="test-key"),
        agent=AgentConfig(max_steps=3, workspace_dir=str(tmp_path)),
        tools=ToolsConfig(
            enable_bash=False,
            enable_file_tools=False,
            enable_note=False,
            enable_task_memory=False,
        ),
    )
    agent = MiniMaxACPAgent(DummyConn(), config, DummyLLM(), [EchoTool()], "system")
    session = await agent.newSession(SimpleNamespace(cwd=None))

    response = await agent.prompt(SimpleNamespace(sessionId=session.sessionId, prompt=[{"text": "hello"}]))

    assert response.stopReason == "end_turn"
    trace_paths = real_trace_paths(tmp_path, "acp")
    trace_db = trace_paths.db_path
    with sqlite3.connect(trace_db) as connection:
        row = connection.execute(
            "SELECT status, metadata_json FROM agent_runs"
        ).fetchone()
        event_count = connection.execute("SELECT count(*) FROM run_events").fetchone()[0]

    assert row[0] == "completed"
    metadata = json.loads(row[1])
    assert metadata["source"] == "acp"
    assert metadata["acp_session_id"] == session.sessionId
    assert metadata["client"] == "jetbrains-acp"
    assert event_count > 0
    assert (trace_paths.runs_dir).exists()
    assert any(path.name == "manifest.json" for path in trace_paths.runs_dir.glob("*/manifest.json"))


@pytest.mark.asyncio
async def test_acp_bash_confirmation_uses_permission_request(tmp_path):
    config = Config(
        llm=LLMConfig(api_key="test-key"),
        agent=AgentConfig(max_steps=3, workspace_dir=str(tmp_path)),
        tools=ToolsConfig(
            enable_bash=True,
            enable_file_tools=False,
            enable_note=False,
            enable_task_memory=False,
            enable_bash_confirmation=True,
        ),
    )
    conn = DummyConn()
    agent = MiniMaxACPAgent(conn, config, BashPermissionLLM(), [], "system")
    session = await agent.newSession(SimpleNamespace(cwd=None))

    response = await agent.prompt(SimpleNamespace(sessionId=session.sessionId, prompt=[{"text": "run bash"}]))

    assert response.stopReason == "end_turn"
    assert len(conn.permission_requests) == 1
    request = conn.permission_requests[0]
    assert request.sessionId == session.sessionId
    assert request.toolCall.toolCallId == "bash"
    assert request.toolCall.kind == "execute"
    assert {option.optionId for option in request.options} == {"allow_once", "reject_once"}


@pytest.mark.asyncio
async def test_acp_load_session_restores_workspace_checkpoint(tmp_path):
    config = Config(
        llm=LLMConfig(api_key="test-key"),
        agent=AgentConfig(max_steps=3, workspace_dir=str(tmp_path)),
        tools=ToolsConfig(
            enable_bash=False,
            enable_file_tools=False,
            enable_note=False,
            enable_task_memory=False,
        ),
    )
    CheckpointStore(tmp_path / ".mini_agent" / "checkpoints").save(
        step=1,
        reason="completed",
        messages=[
            Message(role="system", content="system"),
            Message(role="user", content="restore me"),
            Message(role="assistant", content="restored answer"),
        ],
        workspace_dir=tmp_path,
        available_tools=["echo"],
    )
    agent = MiniMaxACPAgent(DummyConn(), config, DummyLLM(), [EchoTool()], "system")

    response = await agent.loadSession(SimpleNamespace(cwd=str(tmp_path), sessionId="restore-1", mcpServers=[]))

    assert response is not None
    assert "restore-1" in agent._sessions
    assert [message.content for message in agent._sessions["restore-1"].agent.messages[-2:]] == [
        "restore me",
        "restored answer",
    ]


@pytest.mark.asyncio
async def test_acp_turn_executes_tool(acp_agent, capsys):
    agent, conn = acp_agent
    session = await agent.newSession(SimpleNamespace(cwd=None))
    capsys.readouterr()
    prompt = SimpleNamespace(sessionId=session.sessionId, prompt=[{"text": "hello"}])
    response = await agent.prompt(prompt)
    assert response.stopReason == "end_turn"
    assert any("tool:ping" in str(update) for update in conn.updates)
    assert not any("calling echo" in str(update) for update in conn.updates)
    assert agent._sessions[session.sessionId].agent.messages[2].thinking is None
    captured = capsys.readouterr()
    assert "Tool Call" not in captured.out
    assert "Step 1/3" not in captured.out
    await agent.cancel(SimpleNamespace(sessionId=session.sessionId))
    assert agent._sessions[session.sessionId].cancelled


@pytest.mark.asyncio
async def test_acp_invalid_session(acp_agent):
    agent, _ = acp_agent
    prompt = SimpleNamespace(sessionId="missing", prompt=[{"text": "?"}])
    response = await agent.prompt(prompt)
    assert response.stopReason == "end_turn"
    assert len(agent._sessions) == 1


@pytest.mark.asyncio
async def test_acp_cancel_sets_runtime_cancel_event(acp_agent):
    agent, _ = acp_agent
    session = await agent.newSession(SimpleNamespace(cwd=None))
    state = agent._sessions[session.sessionId]

    await agent.cancel(SimpleNamespace(sessionId=session.sessionId))

    assert state.cancelled
    assert state.cancel_event.is_set()


@pytest.mark.asyncio
async def test_acp_run_cancelled_event_returns_cancelled(acp_agent):
    agent, _ = acp_agent
    session = await agent.newSession(SimpleNamespace(cwd=None))
    state = agent._sessions[session.sessionId]

    async def fake_run_stream(cancel_event=None):
        yield new_runtime_event(
            run_id="run-test",
            kind=RuntimeEventKind.RUN_CANCELLED,
            payload={"final_output": "Task cancelled by user."},
        )

    state.agent.run_stream = fake_run_stream

    response = await agent.prompt(SimpleNamespace(sessionId=session.sessionId, prompt=[{"text": "hello"}]))

    assert response.stopReason == "cancelled"
