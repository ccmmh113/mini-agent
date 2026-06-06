"""Protocol-neutral Agent runtime events."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field, NonNegativeInt


class RuntimeEventKind(str, Enum):
    RUN_STARTED = "run_started"
    STEP_STARTED = "step_started"
    STEP_COMPLETED = "step_completed"
    LLM_STARTED = "llm_started"
    LLM_COMPLETED = "llm_completed"
    LLM_FAILED = "llm_failed"
    TOKEN_USAGE_REPORTED = "token_usage_reported"
    ASSISTANT_MESSAGE = "assistant_message"
    ASSISTANT_THOUGHT = "assistant_thought"
    TOOL_CALL_STARTED = "tool_call_started"
    TOOL_PERMISSION_REQUESTED = "tool_permission_requested"
    TOOL_PERMISSION_DECIDED = "tool_permission_decided"
    TOOL_CALL_COMPLETED = "tool_call_completed"
    TOOL_CALL_FAILED = "tool_call_failed"
    TOOL_CALL_BLOCKED = "tool_call_blocked"
    CONTEXT_COMPACTED = "context_compacted"
    CHECKPOINT_REQUESTED = "checkpoint_requested"
    CHECKPOINT_SAVED = "checkpoint_saved"
    RUN_COMPLETED = "run_completed"
    RUN_FAILED = "run_failed"
    RUN_CANCELLED = "run_cancelled"
    RUN_MAX_STEPS = "run_max_steps"


class RuntimeEvent(BaseModel):
    event_id: str
    run_id: str
    step_index: NonNegativeInt = 0
    kind: RuntimeEventKind
    created_at: str
    payload: dict[str, Any] = Field(default_factory=dict)


def new_runtime_event(
    *,
    run_id: str,
    kind: RuntimeEventKind,
    step_index: int = 0,
    payload: dict[str, Any] | None = None,
) -> RuntimeEvent:
    return RuntimeEvent(
        event_id=f"event-{uuid4().hex}",
        run_id=run_id,
        step_index=step_index,
        kind=kind,
        created_at=datetime.now(timezone.utc).isoformat(),
        payload=payload or {},
    )
