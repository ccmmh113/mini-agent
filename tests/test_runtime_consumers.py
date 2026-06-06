from mini_agent.persistence import CheckpointStore
from mini_agent.core import (
    CheckpointRuntimeEventConsumer,
    ConsoleRuntimeEventConsumer,
    FinalOutputConsumer,
    consume_runtime_events,
)
from mini_agent.core import RuntimeEventKind, new_runtime_event


async def _events():
    yield new_runtime_event(run_id="run-1", kind=RuntimeEventKind.RUN_STARTED)
    yield new_runtime_event(
        run_id="run-1",
        kind=RuntimeEventKind.ASSISTANT_MESSAGE,
        payload={"text": "intermediate"},
    )
    yield new_runtime_event(
        run_id="run-1",
        kind=RuntimeEventKind.RUN_COMPLETED,
        payload={"final_output": "done"},
    )


async def test_final_output_consumer_returns_terminal_output():
    consumer = FinalOutputConsumer()

    await consume_runtime_events(_events(), [consumer])

    assert consumer.final_output == "done"


class RecordingRenderer:
    def __init__(self):
        self.calls = []

    def step_header(self, step, max_steps):
        self.calls.append(("step_header", step, max_steps))

    def assistant_response(self, text):
        self.calls.append(("assistant_response", text))

    def tool_call(self, name, arguments, **kwargs):
        self.calls.append(("tool_call", name, arguments, kwargs))

    def tool_result(self, result, **kwargs):
        self.calls.append(("tool_result", result.success, result.content, result.error, kwargs))

    def token_usage(self, **kwargs):
        self.calls.append(("token_usage", kwargs))

    def cancellation(self, message):
        self.calls.append(("cancellation", message))

    def max_steps_reached(self, message):
        self.calls.append(("max_steps_reached", message))

    def llm_error(self, message):
        self.calls.append(("llm_error", message))


async def _console_events():
    yield new_runtime_event(
        run_id="run-1",
        kind=RuntimeEventKind.STEP_STARTED,
        step_index=2,
        payload={"step_index": 2, "max_steps": 5},
    )
    yield new_runtime_event(
        run_id="run-1",
        kind=RuntimeEventKind.ASSISTANT_MESSAGE,
        step_index=2,
        payload={"text": "hello"},
    )
    yield new_runtime_event(
        run_id="run-1",
        kind=RuntimeEventKind.TOOL_CALL_STARTED,
        step_index=2,
        payload={"tool_call_id": "call-1", "tool_name": "echo", "arguments": {"text": "ping"}},
    )
    yield new_runtime_event(
        run_id="run-1",
        kind=RuntimeEventKind.TOOL_CALL_COMPLETED,
        step_index=2,
        payload={
            "tool_call_id": "call-1",
            "tool_name": "echo",
            "success": True,
            "content": "pong",
            "metadata": {"affected_paths": ["out.txt"], "policy_outcome": "allowed"},
            "policy_outcome": "allowed",
        },
    )
    yield new_runtime_event(
        run_id="run-1",
        kind=RuntimeEventKind.TOKEN_USAGE_REPORTED,
        step_index=2,
        payload={
            "step_index": 2,
            "prompt_tokens": 10,
            "completion_tokens": 2,
            "total_tokens": 12,
            "cached_tokens": 3,
            "cache_write_tokens": 1,
            "cost": None,
        },
    )


async def test_console_runtime_event_consumer_renders_visible_events():
    renderer = RecordingRenderer()

    await consume_runtime_events(_console_events(), [ConsoleRuntimeEventConsumer(renderer)])

    assert renderer.calls[:3] == [
        ("step_header", 2, 5),
        ("assistant_response", "hello"),
        (
            "tool_call",
            "echo",
            {"text": "ping"},
            {"tool_call_id": "call-1", "step": 2},
        ),
    ]
    assert renderer.calls[3][:4] == ("tool_result", True, "pong", None)
    tool_result_kwargs = renderer.calls[3][4]
    assert tool_result_kwargs.items() >= {
        "tool_call_id": "call-1",
        "tool_name": "echo",
        "metadata": {"affected_paths": ["out.txt"], "policy_outcome": "allowed"},
        "policy_outcome": "allowed",
    }.items()
    assert isinstance(tool_result_kwargs["duration_ms"], int)
    assert tool_result_kwargs["duration_ms"] >= 0
    assert renderer.calls[4:] == [
        (
            "token_usage",
            {
                "step": 2,
                "prompt_tokens": 10,
                "completion_tokens": 2,
                "total_tokens": 12,
                "cached_tokens": 3,
                "cache_write_tokens": 1,
                "cost": None,
            },
        ),
    ]


async def test_checkpoint_runtime_event_consumer_saves_snapshot_and_emits_saved_event(tmp_path):
    checkpoint_store = CheckpointStore(tmp_path / ".mini_agent" / "checkpoints")
    consumer = CheckpointRuntimeEventConsumer(checkpoint_store)
    requested = new_runtime_event(
        run_id="run-1",
        kind=RuntimeEventKind.CHECKPOINT_REQUESTED,
        step_index=3,
        payload={
            "step": 2,
            "reason": "tool_result",
            "workspace_dir": str(tmp_path),
            "available_tools": ["read_file"],
            "messages": [
                {"role": "system", "content": "System"},
                {"role": "user", "content": "Do work"},
            ],
        },
    )

    emitted = await consumer.handle(requested)

    latest = checkpoint_store.load_latest()
    assert latest is not None
    assert latest["reason"] == "tool_result"
    assert latest["messages"][-1]["content"] == "Do work"
    assert len(emitted) == 1
    assert emitted[0].kind is RuntimeEventKind.CHECKPOINT_SAVED
    assert emitted[0].payload == {
        "step": 2,
        "reason": "tool_result",
        "message_count": 2,
        "version": 1,
    }


async def test_checkpoint_runtime_event_consumer_records_tool_evidence(tmp_path):
    artifact = tmp_path / "artifact.txt"
    artifact.write_text("created by tool\n", encoding="utf-8")
    checkpoint_store = CheckpointStore(tmp_path / ".mini_agent" / "checkpoints")
    consumer = CheckpointRuntimeEventConsumer(checkpoint_store)
    tool_event = new_runtime_event(
        run_id="run-1",
        kind=RuntimeEventKind.TOOL_CALL_COMPLETED,
        step_index=1,
        payload={
            "tool_call_id": "call-1",
            "tool_name": "write_file",
            "metadata": {
                "idempotency_key": "call-1",
                "workspace_diff": {"created": ["artifact.txt"], "modified": [], "deleted": []},
                "affected_paths": ["artifact.txt"],
            },
        },
    )
    requested = new_runtime_event(
        run_id="run-1",
        kind=RuntimeEventKind.CHECKPOINT_REQUESTED,
        step_index=1,
        payload={
            "step": 0,
            "reason": "tool_result",
            "workspace_dir": str(tmp_path),
            "available_tools": ["write_file"],
            "tool_schemas": {"write_file": {"type": "object"}},
            "messages": [
                {"role": "system", "content": "System"},
                {"role": "user", "content": "Do work"},
            ],
        },
    )

    await consumer.handle(tool_event)
    await consumer.handle(requested)

    latest = checkpoint_store.load_latest()
    assert latest is not None
    assert latest["run_state"]["completed_tool_call_ids"] == ["call-1"]
    assert latest["run_state"]["idempotency_keys"] == ["call-1"]
    assert latest["workspace_manifest"]["files"]["artifact.txt"]["sha256"]
    assert latest["tool_state"]["tool_schema_hashes"]["write_file"]


async def test_checkpoint_runtime_event_consumer_persists_disclosure_state(tmp_path):
    checkpoint_store = CheckpointStore(tmp_path / ".mini_agent" / "checkpoints")
    consumer = CheckpointRuntimeEventConsumer(checkpoint_store)
    requested = new_runtime_event(
        run_id="run-1",
        kind=RuntimeEventKind.CHECKPOINT_REQUESTED,
        step_index=1,
        payload={
            "step": 0,
            "reason": "tool_result",
            "workspace_dir": str(tmp_path),
            "available_tools": ["dummy_tool"],
            "tool_schemas": {"dummy_tool": {"type": "object"}},
            "disclosed_tool_names": ["dummy_tool"],
            "disclosure_order": ["dummy_tool"],
            "messages": [
                {"role": "system", "content": "System"},
                {"role": "user", "content": "Do work"},
            ],
        },
    )

    await consumer.handle(requested)

    latest = checkpoint_store.load_latest()
    assert latest is not None
    assert latest["tool_state"]["disclosed_tool_names"] == ["dummy_tool"]
    assert latest["tool_state"]["disclosure_order"] == ["dummy_tool"]
