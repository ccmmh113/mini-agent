import pytest
from pydantic import ValidationError

from mini_agent.runtime_events import RuntimeEvent, RuntimeEventKind, new_runtime_event


def test_runtime_event_serializes_common_fields():
    event = RuntimeEvent(
        event_id="evt-1",
        run_id="run-1",
        step_index=2,
        kind=RuntimeEventKind.TOOL_CALL_STARTED,
        created_at="2026-05-30T00:00:00+00:00",
        payload={
            "tool_name": "read_file",
            "arguments": {"path": "README.md"},
        },
    )

    assert event.model_dump(mode="json") == {
        "event_id": "evt-1",
        "run_id": "run-1",
        "step_index": 2,
        "kind": "tool_call_started",
        "created_at": "2026-05-30T00:00:00+00:00",
        "payload": {
            "tool_name": "read_file",
            "arguments": {"path": "README.md"},
        },
    }


def test_runtime_event_requires_non_negative_step_index():
    with pytest.raises(ValidationError) as exc_info:
        RuntimeEvent(
            event_id="evt-1",
            run_id="run-1",
            step_index=-1,
            kind=RuntimeEventKind.RUN_STARTED,
            created_at="2026-05-30T00:00:00+00:00",
        )

    assert "step_index" in str(exc_info.value)


def test_new_runtime_event_sets_id_timestamp_and_default_payload():
    event = new_runtime_event(
        run_id="run-1",
        step_index=0,
        kind=RuntimeEventKind.RUN_STARTED,
    )

    assert event.event_id.startswith("event-")
    assert event.run_id == "run-1"
    assert event.step_index == 0
    assert event.kind == RuntimeEventKind.RUN_STARTED
    assert event.created_at.endswith("+00:00")
    assert event.payload == {}
