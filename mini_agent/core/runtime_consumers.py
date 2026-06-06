"""Helpers for consuming protocol-neutral runtime event streams."""

from __future__ import annotations

from collections.abc import AsyncIterable
from pathlib import Path
from datetime import datetime
from typing import Protocol

from ..persistence import CheckpointStore
from ..ui.console import AgentConsoleRenderer
from ..observability import (
    LLMCallRecord,
    RunRecord,
    RunStatus,
    StepRecord,
    ToolCallRecord,
    TraceEvent,
    TraceEventKind,
    TraceRecorder,
)
from .runtime_events import RuntimeEvent, RuntimeEventKind, new_runtime_event
from ..schema import Message, TokenCost
from ..tools.base import ToolResult


class RuntimeEventConsumer(Protocol):
    async def handle(self, event: RuntimeEvent) -> list[RuntimeEvent] | None:
        """Consume one runtime event."""


class FinalOutputConsumer:
    """Collect final output from terminal runtime events."""

    _terminal_kinds = {
        RuntimeEventKind.RUN_COMPLETED,
        RuntimeEventKind.RUN_CANCELLED,
        RuntimeEventKind.RUN_FAILED,
        RuntimeEventKind.RUN_MAX_STEPS,
    }

    def __init__(self) -> None:
        self.final_output = ""

    async def handle(self, event: RuntimeEvent) -> list[RuntimeEvent] | None:
        if event.kind in self._terminal_kinds:
            self.final_output = str(event.payload.get("final_output", ""))
        return None


class ConsoleRuntimeEventConsumer:
    """Render runtime events to the CLI console."""

    def __init__(self, renderer: AgentConsoleRenderer | None = None) -> None:
        self.renderer = renderer or AgentConsoleRenderer()
        self._tool_started: dict[str, RuntimeEvent] = {}

    async def handle(self, event: RuntimeEvent) -> list[RuntimeEvent] | None:
        if event.kind is RuntimeEventKind.STEP_STARTED:
            step = int(event.payload.get("step_index") or event.step_index)
            max_steps = int(event.payload.get("max_steps") or 0)
            self.renderer.step_header(step, max_steps)
            return None

        if event.kind is RuntimeEventKind.ASSISTANT_MESSAGE:
            text = str(event.payload.get("text") or "")
            if text:
                self.renderer.assistant_response(text)
            return None

        if event.kind is RuntimeEventKind.ASSISTANT_THOUGHT:
            text = str(event.payload.get("text") or "")
            if text:
                self.renderer.assistant_thought(text)
            return None

        if event.kind is RuntimeEventKind.TOOL_CALL_STARTED:
            tool_call_id = event.payload.get("tool_call_id")
            if isinstance(tool_call_id, str):
                self._tool_started[tool_call_id] = event
            self.renderer.tool_call(
                str(event.payload.get("tool_name") or "tool"),
                event.payload.get("arguments") if isinstance(event.payload.get("arguments"), dict) else {},
                tool_call_id=tool_call_id if isinstance(tool_call_id, str) else None,
                step=int(event.payload.get("step_index") or event.step_index),
            )
            return None

        if event.kind in {
            RuntimeEventKind.TOOL_CALL_COMPLETED,
            RuntimeEventKind.TOOL_CALL_FAILED,
            RuntimeEventKind.TOOL_CALL_BLOCKED,
        }:
            tool_call_id = event.payload.get("tool_call_id")
            started = self._tool_started.get(tool_call_id) if isinstance(tool_call_id, str) else None
            metadata = event.payload.get("metadata") if isinstance(event.payload.get("metadata"), dict) else {}
            self.renderer.tool_result(
                ToolResult(
                    success=bool(event.payload.get("success")),
                    content=str(event.payload.get("content") or ""),
                    error=event.payload.get("error"),
                ),
                tool_call_id=tool_call_id if isinstance(tool_call_id, str) else None,
                tool_name=str(event.payload.get("tool_name") or ""),
                duration_ms=_duration_ms(started.created_at, event.created_at) if started else None,
                metadata=metadata,
                policy_outcome=event.payload.get("policy_outcome"),
            )
            return None

        if event.kind is RuntimeEventKind.TOKEN_USAGE_REPORTED:
            cost_payload = event.payload.get("cost")
            cost = TokenCost.model_validate(cost_payload) if isinstance(cost_payload, dict) else None
            self.renderer.token_usage(
                step=int(event.payload.get("step_index") or event.step_index),
                prompt_tokens=int(event.payload.get("prompt_tokens") or 0),
                completion_tokens=int(event.payload.get("completion_tokens") or 0),
                total_tokens=int(event.payload.get("total_tokens") or 0),
                cached_tokens=int(event.payload.get("cached_tokens") or 0),
                cache_write_tokens=int(event.payload.get("cache_write_tokens") or 0),
                cost=cost,
            )
            return None

        if event.kind is RuntimeEventKind.RUN_CANCELLED:
            self.renderer.cancellation(str(event.payload.get("final_output") or "Task cancelled by user."))
            return None

        if event.kind is RuntimeEventKind.RUN_FAILED:
            self.renderer.llm_error(str(event.payload.get("final_output") or event.payload.get("reason") or "Agent run failed."))
            return None

        if event.kind is RuntimeEventKind.RUN_MAX_STEPS:
            self.renderer.max_steps_reached(str(event.payload.get("final_output") or "Max steps reached."))
        return None


class CheckpointRuntimeEventConsumer:
    """Persist checkpoint snapshots from runtime events."""

    def __init__(self, checkpoint_store: CheckpointStore | None) -> None:
        self.checkpoint_store = checkpoint_store
        self._affected_paths_by_run: dict[str, set[str]] = {}
        self._completed_tool_call_ids_by_run: dict[str, list[str]] = {}
        self._idempotency_keys_by_run: dict[str, set[str]] = {}

    async def handle(self, event: RuntimeEvent) -> list[RuntimeEvent] | None:
        if event.kind in {
            RuntimeEventKind.TOOL_CALL_COMPLETED,
            RuntimeEventKind.TOOL_CALL_FAILED,
            RuntimeEventKind.TOOL_CALL_BLOCKED,
        }:
            self._record_tool_evidence(event)
            return None

        if event.kind is not RuntimeEventKind.CHECKPOINT_REQUESTED or self.checkpoint_store is None:
            return None

        messages = [
            Message.model_validate(message)
            for message in event.payload.get("messages", [])
            if isinstance(message, dict)
        ]
        payload = self.checkpoint_store.save(
            step=int(event.payload.get("step") or 0),
            reason=str(event.payload.get("reason") or "unknown"),
            messages=messages,
            workspace_dir=Path(str(event.payload.get("workspace_dir") or ".")),
            available_tools=[
                str(tool_name)
                for tool_name in event.payload.get("available_tools", [])
                if isinstance(tool_name, str)
            ],
            tool_schemas=event.payload.get("tool_schemas") if isinstance(event.payload.get("tool_schemas"), dict) else None,
            disclosed_tool_names=[
                str(tool_name)
                for tool_name in event.payload.get("disclosed_tool_names", [])
                if isinstance(tool_name, str)
            ],
            disclosure_order=[
                str(tool_name)
                for tool_name in event.payload.get("disclosure_order", [])
                if isinstance(tool_name, str)
            ],
            affected_paths=sorted(self._affected_paths_by_run.get(event.run_id, set())),
            completed_tool_call_ids=list(self._completed_tool_call_ids_by_run.get(event.run_id, [])),
            idempotency_keys=sorted(self._idempotency_keys_by_run.get(event.run_id, set())),
        )
        return [
            new_runtime_event(
                run_id=event.run_id,
                step_index=event.step_index,
                kind=RuntimeEventKind.CHECKPOINT_SAVED,
                payload={
                    "step": payload.get("step"),
                    "reason": payload.get("reason"),
                    "message_count": len(payload.get("messages", [])),
                    "version": payload.get("version"),
                },
            )
        ]

    def _record_tool_evidence(self, event: RuntimeEvent) -> None:
        metadata = event.payload.get("metadata")
        if not isinstance(metadata, dict):
            return

        affected_paths = metadata.get("affected_paths")
        if isinstance(affected_paths, list):
            run_paths = self._affected_paths_by_run.setdefault(event.run_id, set())
            for path in affected_paths:
                if isinstance(path, str):
                    run_paths.add(path)

        tool_call_id = event.payload.get("tool_call_id")
        if isinstance(tool_call_id, str) and event.kind is RuntimeEventKind.TOOL_CALL_COMPLETED:
            completed = self._completed_tool_call_ids_by_run.setdefault(event.run_id, [])
            if tool_call_id not in completed:
                completed.append(tool_call_id)

        idempotency_key = metadata.get("idempotency_key")
        if isinstance(idempotency_key, str):
            self._idempotency_keys_by_run.setdefault(event.run_id, set()).add(idempotency_key)


class TraceRuntimeEventConsumer:
    """Record observability trace data derived from runtime events."""

    _event_kind_map = {
        RuntimeEventKind.RUN_STARTED: TraceEventKind.RUN_STARTED,
        RuntimeEventKind.STEP_STARTED: TraceEventKind.STEP_STARTED,
        RuntimeEventKind.LLM_STARTED: TraceEventKind.LLM_STARTED,
        RuntimeEventKind.LLM_COMPLETED: TraceEventKind.LLM_COMPLETED,
        RuntimeEventKind.LLM_FAILED: TraceEventKind.LLM_FAILED,
        RuntimeEventKind.TOOL_CALL_STARTED: TraceEventKind.TOOL_STARTED,
        RuntimeEventKind.TOOL_CALL_COMPLETED: TraceEventKind.TOOL_COMPLETED,
        RuntimeEventKind.TOOL_CALL_FAILED: TraceEventKind.TOOL_FAILED,
        RuntimeEventKind.TOOL_CALL_BLOCKED: TraceEventKind.TOOL_BLOCKED,
        RuntimeEventKind.RUN_COMPLETED: TraceEventKind.RUN_COMPLETED,
        RuntimeEventKind.RUN_FAILED: TraceEventKind.RUN_FAILED,
        RuntimeEventKind.RUN_CANCELLED: TraceEventKind.RUN_CANCELLED,
        RuntimeEventKind.RUN_MAX_STEPS: TraceEventKind.RUN_MAX_STEPS,
    }

    def __init__(self, recorder: TraceRecorder) -> None:
        self.recorder = recorder
        self._runs: dict[str, RuntimeEvent] = {}
        self._steps: dict[tuple[str, int], RuntimeEvent] = {}
        self._llm_started: dict[str, RuntimeEvent] = {}
        self._llm_usage: dict[str, dict] = {}
        self._tool_started: dict[str, RuntimeEvent] = {}
        self._run_tokens: dict[str, dict[str, int | float | str]] = {}

    async def handle(self, event: RuntimeEvent) -> list[RuntimeEvent] | None:
        if not isinstance(event, RuntimeEvent):
            return None

        self._record_trace_event(event)

        if event.kind is RuntimeEventKind.RUN_STARTED:
            self._runs[event.run_id] = event
            self._run_tokens[event.run_id] = {
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "total_tokens": 0,
                "cached_tokens": 0,
                "cache_write_tokens": 0,
                "total_cost": 0.0,
                "currency": "USD",
            }
            self.recorder.record_run(
                RunRecord(
                    run_id=event.run_id,
                    workspace_dir=str(event.payload.get("workspace_dir") or ""),
                    model=event.payload.get("model") if isinstance(event.payload.get("model"), str) else None,
                    started_at=event.created_at,
                    status=RunStatus.RUNNING,
                    total_steps=0,
                    metadata=event.payload.get("metadata") if isinstance(event.payload.get("metadata"), dict) else {},
                )
            )
            return None

        if event.kind is RuntimeEventKind.STEP_STARTED:
            self._steps[(event.run_id, event.step_index)] = event
            self.recorder.record_step(
                StepRecord(
                    step_id=str(event.payload.get("step_id") or f"step-{event.step_index}"),
                    run_id=event.run_id,
                    step_index=event.step_index,
                    started_at=event.created_at,
                )
            )
            return None

        if event.kind is RuntimeEventKind.STEP_COMPLETED:
            started = self._steps.get((event.run_id, event.step_index))
            self.recorder.record_step(
                StepRecord(
                    step_id=str(event.payload.get("step_id") or (started.payload.get("step_id") if started else f"step-{event.step_index}")),
                    run_id=event.run_id,
                    step_index=event.step_index,
                    started_at=started.created_at if started else event.created_at,
                    ended_at=event.created_at,
                    duration_ms=_duration_ms(started.created_at, event.created_at) if started else None,
                    stop_reason=event.payload.get("stop_reason") if isinstance(event.payload.get("stop_reason"), str) else None,
                )
            )
            return None

        if event.kind is RuntimeEventKind.LLM_STARTED:
            call_id = _payload_str(event, "call_id")
            if call_id:
                self._llm_started[call_id] = event
            return None

        if event.kind is RuntimeEventKind.TOKEN_USAGE_REPORTED:
            call_id = _payload_str(event, "call_id")
            usage = {
                "prompt_tokens": int(event.payload.get("prompt_tokens") or 0),
                "completion_tokens": int(event.payload.get("completion_tokens") or 0),
                "total_tokens": int(event.payload.get("total_tokens") or 0),
                "cached_tokens": int(event.payload.get("cached_tokens") or 0),
                "cache_write_tokens": int(event.payload.get("cache_write_tokens") or 0),
            }
            cost_payload = event.payload.get("cost")
            if isinstance(cost_payload, dict):
                cost = TokenCost.model_validate(cost_payload)
                usage.update({"total_cost": cost.total_cost, "currency": cost.currency})
            if call_id:
                self._llm_usage[call_id] = usage
            run_tokens = self._run_tokens.setdefault(
                event.run_id,
                {
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "total_tokens": 0,
                    "cached_tokens": 0,
                    "cache_write_tokens": 0,
                    "total_cost": 0.0,
                    "currency": "USD",
                },
            )
            for key in ("prompt_tokens", "completion_tokens", "total_tokens", "cached_tokens", "cache_write_tokens"):
                run_tokens[key] = int(run_tokens.get(key, 0)) + int(usage[key])
            if "total_cost" in usage:
                run_tokens["total_cost"] = float(run_tokens.get("total_cost", 0.0)) + float(usage["total_cost"])
                run_tokens["currency"] = str(usage["currency"])
            return None

        if event.kind in {RuntimeEventKind.LLM_COMPLETED, RuntimeEventKind.LLM_FAILED}:
            call_id = _payload_str(event, "call_id")
            started = self._llm_started.get(call_id) if call_id else None
            usage = self._llm_usage.get(call_id or "", {})
            self.recorder.record_llm_call(
                LLMCallRecord(
                    call_id=call_id or f"llm-{event.event_id}",
                    run_id=event.run_id,
                    step_index=event.step_index,
                    started_at=started.created_at if started else event.created_at,
                    ended_at=event.created_at,
                    duration_ms=_duration_ms(started.created_at, event.created_at) if started else None,
                    finish_reason=_payload_str(event, "finish_reason") if event.kind is RuntimeEventKind.LLM_COMPLETED else None,
                    request_message_count=int((started or event).payload.get("message_count") or 0),
                    request_tool_names=_payload_str_list((started or event).payload.get("request_tool_names")),
                    error=_payload_str(event, "error") if event.kind is RuntimeEventKind.LLM_FAILED else None,
                    **usage,
                )
            )
            return None

        if event.kind is RuntimeEventKind.TOOL_CALL_STARTED:
            tool_call_id = _payload_str(event, "tool_call_id")
            if tool_call_id:
                self._tool_started[tool_call_id] = event
            return None

        if event.kind in {
            RuntimeEventKind.TOOL_CALL_COMPLETED,
            RuntimeEventKind.TOOL_CALL_FAILED,
            RuntimeEventKind.TOOL_CALL_BLOCKED,
        }:
            tool_call_id = _payload_str(event, "tool_call_id") or f"tool-{event.event_id}"
            started = self._tool_started.get(tool_call_id)
            metadata = event.payload.get("metadata") if isinstance(event.payload.get("metadata"), dict) else {}
            affected_paths = metadata.get("affected_paths") if isinstance(metadata, dict) else []
            self.recorder.record_tool_call(
                ToolCallRecord(
                    call_id=tool_call_id,
                    run_id=event.run_id,
                    step_index=event.step_index,
                    tool_name=_payload_str(event, "tool_name")
                    or (_payload_str(started, "tool_name") if started else "tool"),
                    arguments=started.payload.get("arguments") if started and isinstance(started.payload.get("arguments"), dict) else {},
                    started_at=started.created_at if started else event.created_at,
                    ended_at=event.created_at,
                    duration_ms=_duration_ms(started.created_at, event.created_at) if started else None,
                    success=bool(event.payload.get("success")),
                    policy_outcome=_payload_str(event, "policy_outcome"),
                    error=_payload_str(event, "error"),
                    result_summary=_payload_str(event, "content") if bool(event.payload.get("success")) else None,
                    affected_paths=[path for path in affected_paths if isinstance(path, str)] if isinstance(affected_paths, list) else [],
                )
            )
            return None

        if event.kind in {
            RuntimeEventKind.RUN_COMPLETED,
            RuntimeEventKind.RUN_FAILED,
            RuntimeEventKind.RUN_CANCELLED,
            RuntimeEventKind.RUN_MAX_STEPS,
        }:
            started = self._runs.get(event.run_id)
            tokens = self._run_tokens.get(event.run_id, {})
            status, terminal_reason = _terminal_run_status(event)
            self.recorder.record_run(
                RunRecord(
                    run_id=event.run_id,
                    workspace_dir=str(started.payload.get("workspace_dir") if started else ""),
                    model=started.payload.get("model") if started and isinstance(started.payload.get("model"), str) else None,
                    started_at=started.created_at if started else event.created_at,
                    ended_at=event.created_at,
                    duration_ms=_duration_ms(started.created_at, event.created_at) if started else None,
                    status=status,
                    terminal_reason=terminal_reason,
                    total_steps=int(event.payload.get("steps") or event.step_index or 0),
                    prompt_tokens=int(tokens.get("prompt_tokens", 0)),
                    completion_tokens=int(tokens.get("completion_tokens", 0)),
                    total_tokens=int(tokens.get("total_tokens", 0)),
                    cached_tokens=int(tokens.get("cached_tokens", 0)),
                    cache_write_tokens=int(tokens.get("cache_write_tokens", 0)),
                    total_cost=float(tokens.get("total_cost", 0.0)),
                    currency=str(tokens.get("currency", "USD")),
                    metadata=started.payload.get("metadata") if started and isinstance(started.payload.get("metadata"), dict) else {},
                )
            )
            return None

        return None

    def _record_trace_event(self, event: RuntimeEvent) -> None:
        kind = self._event_kind_map.get(event.kind)
        if kind is None:
            return
        self.recorder.record_event(
            TraceEvent(
                event_id=event.event_id,
                run_id=event.run_id,
                kind=kind,
                created_at=event.created_at,
                payload=event.payload,
            )
        )


class NoOpRuntimeRenderer:
    """Renderer object that intentionally ignores all render calls."""

    def __getattr__(self, name: str):
        def _noop(*args, **kwargs):
            return None

        return _noop


def suppress_agent_renderers(agent) -> None:
    """Disable Agent-owned console rendering so entrypoints can render from events."""

    renderer = NoOpRuntimeRenderer()
    agent.renderer = renderer
    agent.message_summarizer.renderer = renderer
    agent.compression_pipeline.renderer = renderer


async def consume_runtime_events(
    events: AsyncIterable[RuntimeEvent],
    consumers: list[RuntimeEventConsumer],
) -> None:
    """Fan out runtime events to consumers in order."""

    async for event in events:
        pending = [event]
        while pending:
            current = pending.pop(0)
            for consumer in consumers:
                emitted = await consumer.handle(current)
                if emitted:
                    pending.extend(emitted)


def _payload_str(event: RuntimeEvent | None, key: str) -> str | None:
    if event is None:
        return None
    value = event.payload.get(key)
    return value if isinstance(value, str) else None


def _payload_str_list(value: object) -> list[str]:
    return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []


def _duration_ms(started_at: str, ended_at: str) -> int:
    try:
        started = datetime.fromisoformat(started_at)
        ended = datetime.fromisoformat(ended_at)
    except ValueError:
        return 0
    return max(0, int((ended - started).total_seconds() * 1000))


def _terminal_run_status(event: RuntimeEvent) -> tuple[RunStatus, str]:
    if event.kind is RuntimeEventKind.RUN_COMPLETED:
        return RunStatus.COMPLETED, "completed"
    if event.kind is RuntimeEventKind.RUN_CANCELLED:
        return RunStatus.CANCELLED, "cancelled"
    if event.kind is RuntimeEventKind.RUN_MAX_STEPS:
        return RunStatus.MAX_STEPS, "max_steps"
    return RunStatus.FAILED, str(event.payload.get("reason") or "failed")
