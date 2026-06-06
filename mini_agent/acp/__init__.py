"""ACP (Agent Client Protocol) bridge for Mini-Agent."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

from acp import (
    PROTOCOL_VERSION,
    AgentSideConnection,
    CancelNotification,
    InitializeRequest,
    InitializeResponse,
    LoadSessionRequest,
    LoadSessionResponse,
    NewSessionRequest,
    NewSessionResponse,
    PromptRequest,
    PromptResponse,
    RequestPermissionRequest,
    session_notification,
    start_tool_call,
    stdio_streams,
    text_block,
    tool_content,
    update_agent_message,
    update_agent_thought,
    update_tool_call,
)
from pydantic import field_validator
from acp.schema import AgentCapabilities, Implementation, McpCapabilities, PermissionOption, ToolCall as ACPToolCall

from mini_agent.core import Agent
from mini_agent.settings import Config
from mini_agent.llm import LLMClient
from mini_agent.observability import RealTraceExportConsumer, create_real_trace_recorder
from mini_agent.utils.retry import RetryConfig as RetryConfigBase
from mini_agent.core import (
    CheckpointRuntimeEventConsumer,
    RuntimeEventConsumer,
    TraceRuntimeEventConsumer,
    consume_runtime_events,
)
from mini_agent.core import RuntimeEvent, RuntimeEventKind
from mini_agent.schema import Message
from mini_agent.core import AgentSessionFactory
from mini_agent.tools import ToolRegistry
from mini_agent.tools.security import CommandSecurityDecision

logger = logging.getLogger(__name__)


try:
    class InitializeRequestPatch(InitializeRequest):
        @field_validator("protocolVersion", mode="before")
        @classmethod
        def normalize_protocol_version(cls, value: Any) -> int:
            if isinstance(value, str):
                try:
                    return int(value.split(".")[0])
                except Exception:
                    return 1
            if isinstance(value, (int, float)):
                return int(value)
            return 1

    InitializeRequest = InitializeRequestPatch
    InitializeRequest.model_rebuild(force=True)
except Exception:  # pragma: no cover - defensive
    logger.debug("ACP schema patch skipped")


@dataclass
class SessionState:
    agent: Agent
    cancelled: bool = False
    cancel_event: asyncio.Event = field(default_factory=asyncio.Event)


class NoOpRenderer:
    """Suppress console rendering when Agent runs behind ACP stdio."""

    def __getattr__(self, name: str):
        def _noop(*args, **kwargs):
            return None

        return _noop


class MiniMaxACPAgent:
    """Minimal ACP adapter wrapping the existing Agent runtime."""

    def __init__(
        self,
        conn: AgentSideConnection,
        config: Config,
        llm: LLMClient,
        base_tools: list,
        system_prompt: str,
        skill_loader=None,
    ):
        self._conn = conn
        self._config = config
        self._llm = llm
        self._session_factory = AgentSessionFactory(
            config=config,
            llm_client=llm,
            base_tools=base_tools,
            core_system_prompt=system_prompt,
            skill_loader=skill_loader,
        )
        self._sessions: dict[str, SessionState] = {}

    async def initialize(self, params: InitializeRequest) -> InitializeResponse:  # noqa: ARG002
        return InitializeResponse(
            protocolVersion=PROTOCOL_VERSION,
            agentCapabilities=AgentCapabilities(loadSession=True),
            agentInfo=Implementation(name="mini-agent", title="Mini-Agent", version="0.1.0"),
        )

    async def newSession(self, params: NewSessionRequest) -> NewSessionResponse:
        session_id = f"sess-{len(self._sessions)}-{uuid4().hex[:8]}"
        agent = self._create_agent_for_session(session_id, params.cwd)
        self._sessions[session_id] = SessionState(agent=agent)
        return NewSessionResponse(sessionId=session_id)

    async def loadSession(self, params: LoadSessionRequest) -> LoadSessionResponse:
        agent = self._create_agent_for_session(params.sessionId, params.cwd)
        restore_status = agent.checkpoint_store.evaluate_restore(
            workspace_dir=agent.workspace_dir,
            current_tools={name: tool.parameters for name, tool in agent.tools.items()},
        )
        if restore_status.mode == "restore_rejected":
            raise ValueError("; ".join(issue.message for issue in restore_status.issues))
        restored_messages = agent.checkpoint_store.load_latest_messages()
        restore_context = Message(
            role="system",
            content=(
                "Checkpoint restore state:\n"
                f"- mode: {restore_status.mode}\n"
                "- Treat checkpoint messages as restored context, but prefer the latest user request."
            ),
        )
        if restored_messages and restored_messages[0].role == "system":
            restored_messages = [restored_messages[0], restore_context, *restored_messages[1:]]
        else:
            restored_messages = [restore_context, *restored_messages]
        agent.restore_messages(restored_messages)
        self._sessions[params.sessionId] = SessionState(agent=agent)
        return LoadSessionResponse()

    def _create_agent_for_session(self, session_id: str, cwd: str | None) -> Agent:
        workspace = Path(cwd or self._config.agent.workspace_dir).expanduser()
        if not workspace.is_absolute():
            workspace = workspace.resolve()
        trace_metadata = {
            "client": "jetbrains-acp",
            "acp_session_id": session_id,
        }
        trace_recorder = create_real_trace_recorder(
            workspace,
            source="acp",
            metadata=trace_metadata,
        )
        session = self._session_factory.create(
            workspace_dir=workspace,
            tool_confirmation_callback=(
                (lambda tool_name, arguments, decision: self._confirm_tool_call(session_id, tool_name, arguments, decision))
                if self._config.tools.enable_bash_confirmation
                else None
            ),
            trace_recorder=trace_recorder,
        )
        agent = session.agent
        self._suppress_agent_console(agent)
        return agent

    async def prompt(self, params: PromptRequest) -> PromptResponse:
        state = self._sessions.get(params.sessionId)
        if not state:
            # Auto-create session if not found (compatibility with clients that skip newSession)
            logger.warning(f"Session '{params.sessionId}' not found, auto-creating new session")
            new_session = await self.newSession(SimpleNamespace(cwd=None))
            state = self._sessions.get(new_session.sessionId)
            if not state:
                logger.error("Failed to auto-create session")
                return PromptResponse(stopReason="refusal")
        state.cancelled = False
        state.cancel_event.clear()
        user_text = "\n".join(block.get("text", "") if isinstance(block, dict) else getattr(block, "text", "") for block in params.prompt)
        state.agent.messages.append(Message(role="user", content=user_text))
        stop_reason = await self._run_turn(state, params.sessionId)
        return PromptResponse(stopReason=stop_reason)

    async def cancel(self, params: CancelNotification) -> None:
        state = self._sessions.get(params.sessionId)
        if state:
            state.cancelled = True
            state.cancel_event.set()

    async def _run_turn(self, state: SessionState, session_id: str) -> str:
        consumer = ACPRuntimeEventConsumer(self, session_id)
        await consume_runtime_events(
            state.agent.run_stream(cancel_event=state.cancel_event),
            [
                TraceRuntimeEventConsumer(state.agent.trace_recorder),
                CheckpointRuntimeEventConsumer(state.agent.checkpoint_store),
                RealTraceExportConsumer(
                    workspace_dir=state.agent.workspace_dir,
                    source="acp",
                    metadata={"client": "jetbrains-acp", "acp_session_id": session_id},
                ),
                consumer,
            ],
        )
        return consumer.stop_reason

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
            return start_tool_call(
                tool_call_id,
                self._tool_label(tool_name, arguments),
                kind="execute",
                raw_input=arguments,
            )

        if event.kind in {
            RuntimeEventKind.TOOL_CALL_COMPLETED,
            RuntimeEventKind.TOOL_CALL_FAILED,
            RuntimeEventKind.TOOL_CALL_BLOCKED,
        }:
            tool_call_id = str(event.payload.get("tool_call_id", ""))
            success = bool(event.payload.get("success"))
            status = "completed" if success else "failed"
            text = self._tool_result_text(event)
            return update_tool_call(
                tool_call_id,
                status=status,
                content=[tool_content(text_block(text))],
                raw_output=text,
            )

        return None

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

    def _tool_label(self, name: str, arguments: Any) -> str:
        args_preview = ""
        if isinstance(arguments, dict):
            args_preview = ", ".join(f"{key}={repr(value)[:50]}" for key, value in list(arguments.items())[:2])
        return f"🔧 {name}({args_preview})" if args_preview else f"🔧 {name}()"

    def _tool_result_text(self, event: RuntimeEvent) -> str:
        if event.payload.get("success"):
            text = event.payload.get("content") or event.payload.get("result") or ""
            return f"[OK] {text}"
        return f"[ERROR] {event.payload.get('error') or 'Tool execution failed'}"

    def _suppress_agent_console(self, agent: Agent) -> None:
        renderer = NoOpRenderer()
        agent.renderer = renderer
        agent.message_summarizer.renderer = renderer
        agent.compression_pipeline.renderer = renderer

    async def _send(self, session_id: str, update: Any) -> None:
        await self._conn.sessionUpdate(session_notification(session_id, update))

    async def _confirm_tool_call(
        self,
        session_id: str,
        tool_name: str,
        arguments: dict[str, Any],
        decision: CommandSecurityDecision,
    ) -> bool:
        request_permission = getattr(self._conn, "requestPermission", None)
        if request_permission is None:
            return False

        command = str(arguments.get("command", ""))
        run_in_background = bool(arguments.get("run_in_background", False))
        response = await request_permission(
            RequestPermissionRequest(
                sessionId=session_id,
                toolCall=ACPToolCall(
                    toolCallId=tool_name,
                    title=self._tool_label(tool_name, arguments),
                    kind="execute",
                    rawInput={
                        "command": command,
                        "run_in_background": run_in_background,
                        "risk_level": decision.risk_level,
                        "matched_rules": decision.matched_rules,
                        "reason": decision.reason,
                    },
                    status="pending",
                ),
                options=[
                    PermissionOption(kind="allow_once", name="Allow once", optionId="allow_once"),
                    PermissionOption(kind="reject_once", name="Reject once", optionId="reject_once"),
                ],
            )
        )
        outcome = getattr(response, "outcome", None)
        option_id = getattr(outcome, "optionId", None)
        return option_id in {"allow_once", "allow_always"}


class ACPRuntimeEventConsumer(RuntimeEventConsumer):
    """Translate runtime events into ACP session updates."""

    def __init__(self, adapter: MiniMaxACPAgent, session_id: str) -> None:
        self._adapter = adapter
        self._session_id = session_id
        self.stop_reason = "end_turn"

    async def handle(self, event: RuntimeEvent) -> None:
        update = self._adapter._runtime_event_to_acp_update(event)
        if update is not None:
            await self._adapter._send(self._session_id, update)
        terminal = self._adapter._runtime_event_stop_reason(event)
        if terminal is not None:
            self.stop_reason = terminal


async def run_acp_server(config: Config | None = None) -> None:
    """Run Mini-Agent as an ACP-compatible stdio server."""
    config = config or Config.load()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    result = await ToolRegistry(config).build_base_tools()
    base_tools, skill_loader = result.tools, result.skill_loader
    prompt_path = Config.find_config_file(config.agent.system_prompt_path)
    if prompt_path and prompt_path.exists():
        system_prompt = prompt_path.read_text(encoding="utf-8")
    else:
        system_prompt = "You are a helpful AI assistant."
    rcfg = config.llm.retry
    provider = config.llm.provider.lower()
    llm = LLMClient(
        api_key=config.llm.api_key,
        provider=provider,
        api_base=config.llm.api_base,
        model=config.llm.model,
        retry_config=RetryConfigBase(
            enabled=rcfg.enabled,
            max_retries=rcfg.max_retries,
            initial_delay=rcfg.initial_delay,
            max_delay=rcfg.max_delay,
            exponential_base=rcfg.exponential_base,
        ),
        openai_prompt_cache_key=config.llm.openai_prompt_cache_key,
        openai_prompt_cache_retention=config.llm.openai_prompt_cache_retention,
        disable_thinking=config.llm.disable_thinking,
        enable_reasoning_split=config.llm.enable_reasoning_split,
        preserve_thinking=config.llm.preserve_thinking,
    )
    reader, writer = await stdio_streams()
    AgentSideConnection(lambda conn: MiniMaxACPAgent(conn, config, llm, base_tools, system_prompt, skill_loader=skill_loader), writer, reader)
    logger.info("Mini-Agent ACP server running")
    await asyncio.Event().wait()


def main() -> None:
    asyncio.run(run_acp_server())


__all__ = ["MiniMaxACPAgent", "run_acp_server", "main"]
