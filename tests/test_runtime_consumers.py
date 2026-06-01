from mini_agent.checkpoint import CheckpointStore
from mini_agent.runtime_consumers import (
    CheckpointRuntimeEventConsumer,
    ConsoleRuntimeEventConsumer,
    FinalOutputConsumer,
    consume_runtime_events,
)
from mini_agent.runtime_events import RuntimeEventKind, new_runtime_event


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

    def tool_call(self, name, arguments):
        self.calls.append(("tool_call", name, arguments))

    def tool_result(self, result):
        self.calls.append(("tool_result", result.success, result.content, result.error))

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
        payload={"tool_name": "echo", "arguments": {"text": "ping"}},
    )
    yield new_runtime_event(
        run_id="run-1",
        kind=RuntimeEventKind.TOOL_CALL_COMPLETED,
        step_index=2,
        payload={"success": True, "content": "pong"},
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

    assert renderer.calls == [
        ("step_header", 2, 5),
        ("assistant_response", "hello"),
        ("tool_call", "echo", {"text": "ping"}),
        ("tool_result", True, "pong", None),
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
