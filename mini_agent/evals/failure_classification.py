"""Standard failure classification for eval results."""

from __future__ import annotations

from .spec import EvalResult, EvalScore

FAILURE_CATEGORIES = {
    "model_reasoning_error",
    "tool_call_schema_error",
    "tool_execution_error",
    "tool_policy_blocked",
    "context_lost",
    "memory_wrong_or_stale",
    "checkpoint_mismatch",
    "acp_protocol_error",
    "environment_error",
    "test_oracle_error",
    "max_steps",
    "unknown_failure",
}


def classify_failure(
    *,
    status: str,
    failure_reason: str | None,
    score: EvalScore | None = None,
    metadata: dict | None = None,
) -> str | None:
    """Return a standard category for a failed eval result."""

    metadata = metadata or {}
    explicit = metadata.get("failure_category")
    if isinstance(explicit, str) and explicit in FAILURE_CATEGORIES:
        return explicit

    if status == "completed" and not failure_reason and (score is None or score.passed):
        return None

    text = " ".join(
        item
        for item in [
            status,
            failure_reason or "",
            " ".join(score.failure_reasons) if score is not None else "",
        ]
        if item
    ).lower()

    if status == "max_steps" or "max_steps" in text or "max steps" in text:
        return "max_steps"
    if "command blocked by security policy" in text or "policy" in text and "blocked" in text:
        return "tool_policy_blocked"
    if "tool execution failed" in text or "unknown tool" in text or "file not found" in text:
        return "tool_execution_error"
    if "argument validation" in text or "validation_failed" in text:
        return "tool_call_schema_error"
    if "json" in text and ("schema" in text or "invalid" in text):
        return "tool_call_schema_error"
    if "context" in text and ("missing" in text or "lost" in text or "compacted" in text):
        return "context_lost"
    if "memory" in text and ("stale" in text or "wrong" in text or "incorrect" in text):
        return "memory_wrong_or_stale"
    if "checkpoint" in text or "workspace mismatch" in text:
        return "checkpoint_mismatch"
    if "acp" in text or "protocol" in text:
        return "acp_protocol_error"
    if any(marker in text for marker in ("runtimeerror", "provider unavailable", "timeout", "connection", "environment")):
        return "environment_error"
    if "unknown scorer" in text or "test oracle" in text or "judge" in text:
        return "test_oracle_error"
    if score is not None and not score.passed:
        return "model_reasoning_error"
    return "unknown_failure"


def classify_eval_result(result: EvalResult) -> str | None:
    """Classify a scored eval result when it failed."""

    if result.passed:
        return None
    return classify_failure(
        status=result.status,
        failure_reason=result.failure_reason,
        score=result.score,
        metadata=result.metadata,
    )
