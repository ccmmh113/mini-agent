"""Shared Agent session construction for CLI and protocol adapters."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable

from .agent import Agent
from .checkpoint import CheckpointStore
from .config import Config
from .llm import LLMClient
from .observability import TraceRecorder
from .prompt_builder import SystemPromptBuilder
from .tool_registry import StatusCallback, ToolRegistry
from .tools.base import Tool
from .tools.security import CommandSecurityDecision
from .tools.task_memory_tool import TaskMemoryHook

ToolConfirmationCallback = Callable[[str, dict[str, Any], CommandSecurityDecision], Awaitable[bool]]


@dataclass
class AgentSession:
    """Runtime objects created together for one workspace session."""

    agent: Agent
    workspace_dir: Path
    tools: list[Tool]
    system_prompt: str
    core_system_prompt: str
    checkpoint_store: CheckpointStore
    task_memory_hook: TaskMemoryHook | None


class AgentSessionFactory:
    """Build fully wired Agent sessions for CLI, ACP, and future entrypoints."""

    def __init__(
        self,
        *,
        config: Config,
        llm_client: LLMClient,
        base_tools: list[Tool],
        core_system_prompt: str,
        skill_loader: Any | None = None,
        tool_status_callback: StatusCallback | None = None,
    ):
        self.config = config
        self.llm_client = llm_client
        self.base_tools = list(base_tools)
        self.core_system_prompt = core_system_prompt
        self.skill_loader = skill_loader
        self.tool_status_callback = tool_status_callback

    def create(
        self,
        *,
        workspace_dir: str | Path | None = None,
        tool_confirmation_callback: ToolConfirmationCallback | None = None,
        task_memory_hook: TaskMemoryHook | None = None,
        checkpoint_store: CheckpointStore | None = None,
        trace_recorder: TraceRecorder | None = None,
    ) -> AgentSession:
        workspace = self._resolve_workspace(workspace_dir)
        tools = list(self.base_tools)
        ToolRegistry(self.config, self.tool_status_callback).add_workspace_tools(
            tools,
            workspace,
            llm_client=self.llm_client,
        )

        checkpoint_store = checkpoint_store or CheckpointStore(workspace / ".mini_agent" / "checkpoints")
        if task_memory_hook is None and self.config.tools.enable_task_memory:
            task_memory_hook = self._create_task_memory_hook(workspace)

        system_prompt = SystemPromptBuilder(
            core_prompt=self.core_system_prompt,
            workspace_dir=workspace,
            skill_loader=self.skill_loader,
        ).build()

        agent = Agent(
            llm_client=self.llm_client,
            system_prompt=system_prompt,
            tools=tools,
            max_steps=self.config.agent.max_steps,
            workspace_dir=str(workspace),
            token_limit=self.config.agent.token_limit,
            core_system_prompt=self.core_system_prompt,
            skill_loader=self.skill_loader,
            request_context_limit=self.config.agent.request_context_limit,
            context_layer_budgets=self.config.agent.context_layer_budgets.to_prompt_layer_budgets(),
            tool_confirmation_callback=tool_confirmation_callback,
            task_memory_hook=task_memory_hook,
            checkpoint_store=checkpoint_store,
            token_pricing=self.config.llm.token_pricing,
            preserve_thinking=self.config.llm.preserve_thinking,
            show_thinking=self.config.llm.show_thinking,
            log_thinking=self.config.llm.log_thinking,
            trace_recorder=trace_recorder,
        )

        return AgentSession(
            agent=agent,
            workspace_dir=workspace,
            tools=tools,
            system_prompt=system_prompt,
            core_system_prompt=self.core_system_prompt,
            checkpoint_store=checkpoint_store,
            task_memory_hook=task_memory_hook,
        )

    def _resolve_workspace(self, workspace_dir: str | Path | None) -> Path:
        workspace = Path(workspace_dir or self.config.agent.workspace_dir).expanduser()
        if not workspace.is_absolute():
            workspace = workspace.resolve()
        return workspace

    def _create_task_memory_hook(self, workspace: Path) -> TaskMemoryHook:
        return TaskMemoryHook(
            memory_file=str(workspace / ".mini_agent" / "task_memory.json"),
            workspace_dir=str(workspace),
            episode_memory_file=str(workspace / ".mini_agent" / "episodes.jsonl"),
            auto_start=True,
            auto_finish=True,
        )
