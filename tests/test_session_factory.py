from pathlib import Path

from mini_agent.config import AgentConfig, Config, LLMConfig, ToolsConfig
from mini_agent.schema import LLMResponse
from mini_agent.session_factory import AgentSessionFactory
from mini_agent.tools.base import Tool, ToolResult


class DummyLLM:
    async def generate(self, messages, tools):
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


def test_agent_session_factory_applies_configured_runtime_wiring(tmp_path):
    config = Config(
        llm=LLMConfig(api_key="test-key"),
        agent=AgentConfig(
            max_steps=7,
            workspace_dir=str(tmp_path),
            token_limit=4321,
            request_context_limit=5,
        ),
        tools=ToolsConfig(
            enable_bash=False,
            enable_file_tools=False,
            enable_note=False,
            enable_task_memory=True,
        ),
    )

    session = AgentSessionFactory(
        config=config,
        llm_client=DummyLLM(),
        base_tools=[EchoTool()],
        core_system_prompt="core prompt",
    ).create(workspace_dir=tmp_path)

    assert session.workspace_dir == Path(tmp_path).resolve()
    assert session.agent.max_steps == 7
    assert session.agent.token_limit == 4321
    assert session.agent.request_context_builder.max_recent_messages == 5
    assert session.agent.request_context_builder.layer_budgets == config.agent.context_layer_budgets.to_prompt_layer_budgets()
    assert session.agent.checkpoint_store is not None
    assert session.agent.task_memory_hook is not None
    assert "echo" in session.agent.tools
