import json
import sqlite3
from pathlib import Path

import pytest

from mini_agent.observability import MetadataTraceRecorder, RunRecord, SQLiteTraceStore, StoreTraceRecorder
from mini_agent.observability import (
    RealTraceExportConsumer,
    backfill_real_trace_badcases,
    create_real_trace_recorder,
    real_trace_paths,
)
from mini_agent.core import RuntimeEventKind, TraceRuntimeEventConsumer, consume_runtime_events, new_runtime_event


async def _event_stream(events):
    for event in events:
        yield event


def test_real_trace_paths_are_source_scoped(tmp_path):
    paths = real_trace_paths(tmp_path, "cli")

    assert paths.root == tmp_path / ".mini_agent" / "traces" / "real" / "cli"
    assert paths.db_path == paths.root / "traces.sqlite3"
    assert paths.runs_dir == paths.root / "runs"
    assert paths.badcases_dir == paths.root / "badcases"


def test_create_real_trace_recorder_writes_source_scoped_sqlite(tmp_path):
    recorder = create_real_trace_recorder(tmp_path, source="cli", metadata={"mode": "test"})
    assert isinstance(recorder, MetadataTraceRecorder)

    paths = real_trace_paths(tmp_path, "cli")
    store = SQLiteTraceStore(paths.db_path)
    StoreTraceRecorder(store).record_run(
        RunRecord(
            run_id="run-direct",
            workspace_dir=str(tmp_path),
            started_at="2026-06-02T00:00:00",
        )
    )

    assert paths.db_path.exists()


@pytest.mark.asyncio
async def test_real_trace_export_consumer_writes_manifest_events_and_badcase(tmp_path):
    consumer = RealTraceExportConsumer(workspace_dir=tmp_path, source="cli")
    run_started = new_runtime_event(
        run_id="run-failed",
        kind=RuntimeEventKind.RUN_STARTED,
        payload={"workspace_dir": str(tmp_path), "model": "model-x", "metadata": {"goal": "do work"}},
    )
    tool_failed = new_runtime_event(
        run_id="run-failed",
        kind=RuntimeEventKind.TOOL_CALL_FAILED,
        step_index=1,
        payload={"tool_name": "read_file", "error": "File not found: missing.txt"},
    )
    run_failed = new_runtime_event(
        run_id="run-failed",
        kind=RuntimeEventKind.RUN_FAILED,
        step_index=1,
        payload={"reason": "tool failed", "final_output": "File not found: missing.txt"},
    )

    await consume_runtime_events(_event_stream([run_started, tool_failed, run_failed]), [consumer])

    paths = real_trace_paths(tmp_path, "cli")
    run_dir = paths.runs_dir / "run-failed"
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    events = [json.loads(line) for line in (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()]
    badcase = json.loads((run_dir / "badcase.json").read_text(encoding="utf-8"))

    assert manifest["run_id"] == "run-failed"
    assert manifest["source"] == "cli"
    assert manifest["status"] == "failed"
    assert manifest["failure_category"] == "tool_execution_error"
    assert len(events) == 3
    assert badcase["failure_category"] == "tool_execution_error"
    assert (paths.badcases_dir / "run-failed.json").exists()


@pytest.mark.asyncio
async def test_real_trace_export_consumer_collects_recovered_tool_failures_as_badcases(tmp_path):
    consumer = RealTraceExportConsumer(workspace_dir=tmp_path, source="cli")
    run_started = new_runtime_event(
        run_id="run-recovered",
        kind=RuntimeEventKind.RUN_STARTED,
        payload={"workspace_dir": str(tmp_path), "model": "model-x", "metadata": {"goal": "validate tool args"}},
    )
    tool_failed = new_runtime_event(
        run_id="run-recovered",
        kind=RuntimeEventKind.TOOL_CALL_FAILED,
        step_index=1,
        payload={
            "tool_name": "bash",
            "error": "Tool argument validation failed: command expected string",
            "policy_outcome": "validation_failed",
        },
    )
    run_completed = new_runtime_event(
        run_id="run-recovered",
        kind=RuntimeEventKind.RUN_COMPLETED,
        step_index=2,
        payload={"steps": 2, "final_output": "validation was blocked"},
    )

    await consume_runtime_events(_event_stream([run_started, tool_failed, run_completed]), [consumer])

    paths = real_trace_paths(tmp_path, "cli")
    run_dir = paths.runs_dir / "run-recovered"
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    badcase = json.loads((run_dir / "badcase.json").read_text(encoding="utf-8"))

    assert manifest["status"] == "completed"
    assert manifest["failure_category"] == "tool_call_schema_error"
    assert "Tool argument validation failed" in manifest["failure_reason"]
    assert badcase["status"] == "completed"
    assert (paths.badcases_dir / "run-recovered.json").exists()


@pytest.mark.asyncio
async def test_backfill_real_trace_badcases_recomputes_existing_completed_tool_failure(tmp_path):
    paths = real_trace_paths(tmp_path, "cli")
    run_dir = paths.runs_dir / "run-existing"
    run_dir.mkdir(parents=True)
    events = [
        new_runtime_event(
            run_id="run-existing",
            kind=RuntimeEventKind.RUN_STARTED,
            payload={"workspace_dir": str(tmp_path), "model": "model-x"},
        ),
        new_runtime_event(
            run_id="run-existing",
            kind=RuntimeEventKind.TOOL_CALL_FAILED,
            payload={
                "tool_name": "bash",
                "error": "Tool argument validation failed: command expected string",
                "policy_outcome": "validation_failed",
            },
        ),
        new_runtime_event(
            run_id="run-existing",
            kind=RuntimeEventKind.RUN_COMPLETED,
            payload={"steps": 2, "final_output": "validation was blocked"},
        ),
    ]
    (run_dir / "events.jsonl").write_text(
        "\n".join(json.dumps(event.model_dump(mode="json"), ensure_ascii=False) for event in events),
        encoding="utf-8",
    )
    (run_dir / "manifest.json").write_text(
        json.dumps({"run_id": "run-existing", "status": "completed", "failure_category": None}),
        encoding="utf-8",
    )

    written = backfill_real_trace_badcases(tmp_path, source="cli")

    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    assert run_dir / "badcase.json" in written
    assert manifest["failure_category"] == "tool_call_schema_error"
    assert (paths.badcases_dir / "run-existing.json").exists()


@pytest.mark.asyncio
async def test_real_trace_sqlite_and_export_share_real_trace_directory(tmp_path):
    paths = real_trace_paths(tmp_path, "acp")
    recorder = create_real_trace_recorder(tmp_path, source="acp", metadata={"acp_session_id": "sess-1"})
    trace_consumer = TraceRuntimeEventConsumer(recorder)
    export_consumer = RealTraceExportConsumer(workspace_dir=tmp_path, source="acp")
    events = [
        new_runtime_event(
            run_id="run-ok",
            kind=RuntimeEventKind.RUN_STARTED,
            payload={"workspace_dir": str(tmp_path), "metadata": {"goal": "hello"}},
        ),
        new_runtime_event(
            run_id="run-ok",
            kind=RuntimeEventKind.RUN_COMPLETED,
            step_index=1,
            payload={"steps": 1, "final_output": "done"},
        ),
    ]

    await consume_runtime_events(_event_stream(events), [trace_consumer, export_consumer])

    assert paths.db_path.exists()
    with sqlite3.connect(paths.db_path) as connection:
        row = connection.execute("SELECT status, metadata_json FROM agent_runs WHERE run_id = 'run-ok'").fetchone()
    assert row[0] == "completed"
    assert json.loads(row[1])["source"] == "acp"
    assert (paths.runs_dir / "run-ok" / "manifest.json").exists()
    assert not (paths.runs_dir / "run-ok" / "badcase.json").exists()
