from mini_agent.evals import export_trace_eval_suite, load_eval_suite_yaml
from mini_agent.observability import RunRecord, RunStatus, SQLiteTraceStore, TraceEvent, TraceEventKind


def test_export_trace_eval_suite_writes_loadable_regression_suite(tmp_path):
    db_path = tmp_path / "traces.sqlite3"
    store = SQLiteTraceStore(db_path)
    store.save_run(
        RunRecord(
            run_id="run-abc",
            workspace_dir=str(tmp_path),
            started_at="2026-06-01T00:00:00Z",
            status=RunStatus.COMPLETED,
            terminal_reason="completed",
            total_steps=1,
            metadata={"goal": "write a note", "source": "acp", "client": "jetbrains-acp"},
        )
    )
    store.save_event(
        TraceEvent(
            event_id="event-1",
            run_id="run-abc",
            kind=TraceEventKind.RUN_COMPLETED,
            created_at="2026-06-01T00:00:01Z",
            payload={"final_output": "note written successfully", "steps": 1},
        )
    )

    output_path = tmp_path / "suite.yaml"
    exported = export_trace_eval_suite(db_path=db_path, output_path=output_path)

    suite = load_eval_suite_yaml(output_path)
    assert exported == 1
    assert suite.suite_id == "trace-regression"
    assert suite.tasks[0].task_id == "trace-run-abc"
    assert suite.tasks[0].prompt == "write a note"
    assert suite.tasks[0].expected_output_contains == ["note written successfully"]
    assert suite.tasks[0].metadata["source_agent_run_id"] == "run-abc"
