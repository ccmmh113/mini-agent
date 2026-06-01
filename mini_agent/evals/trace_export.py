"""Convert recorded Agent traces into offline eval suites."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import yaml


def export_trace_eval_suite(
    *,
    db_path: str | Path,
    output_path: str | Path,
    suite_id: str = "trace-regression",
    name: str = "Trace Regression",
    version: str = "1",
    run_ids: list[str] | None = None,
) -> int:
    """Write a YAML eval suite from completed trace runs."""

    tasks = _load_trace_tasks(Path(db_path), run_ids=run_ids)
    if not tasks:
        raise ValueError("No completed trace runs with prompt metadata and final output were found.")

    suite = {
        "suite_id": suite_id,
        "name": name,
        "version": version,
        "description": "Offline regression suite exported from recorded Agent traces.",
        "metadata": {"source": "trace_export", "trace_db": str(Path(db_path))},
        "tasks": tasks,
    }
    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(yaml.safe_dump(suite, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return len(tasks)


def _load_trace_tasks(db_path: Path, *, run_ids: list[str] | None) -> list[dict[str, Any]]:
    with sqlite3.connect(db_path) as connection:
        connection.row_factory = sqlite3.Row
        query = """
            SELECT run_id, metadata_json
            FROM agent_runs
            WHERE status = 'completed'
        """
        params: list[Any] = []
        if run_ids:
            query += f" AND run_id IN ({','.join('?' for _ in run_ids)})"
            params.extend(run_ids)
        rows = connection.execute(query, params).fetchall()

        tasks: list[dict[str, Any]] = []
        for row in rows:
            metadata = _loads(row["metadata_json"])
            prompt = str(metadata.get("goal") or metadata.get("prompt") or "").strip()
            final_output = _final_output_for_run(connection, row["run_id"])
            if not prompt or not final_output:
                continue
            tasks.append(
                {
                    "task_id": _task_id(row["run_id"]),
                    "description": f"Regression exported from trace run {row['run_id']}",
                    "prompt": prompt,
                    "expected_status": "completed",
                    "expected_output_contains": [_expectation_fragment(final_output)],
                    "scorers": ["status", "output_contains"],
                    "metadata": {
                        "source_agent_run_id": row["run_id"],
                        "source": metadata.get("source"),
                        "client": metadata.get("client"),
                    },
                }
            )
    return tasks


def _final_output_for_run(connection: sqlite3.Connection, run_id: str) -> str:
    rows = connection.execute(
        """
        SELECT payload_json
        FROM run_events
        WHERE run_id = ? AND kind = 'run_completed'
        ORDER BY created_at DESC
        """,
        (run_id,),
    ).fetchall()
    for row in rows:
        payload = _loads(row["payload_json"])
        final_output = str(payload.get("final_output") or "").strip()
        if final_output:
            return final_output
    return ""


def _expectation_fragment(output: str) -> str:
    return " ".join(output.split())[:500]


def _task_id(run_id: str) -> str:
    safe = "".join(char if char.isalnum() or char in {"-", "_"} else "-" for char in run_id.lower())
    return f"trace-{safe}"


def _loads(value: str | None) -> dict[str, Any]:
    if not value:
        return {}
    try:
        loaded = json.loads(value)
    except json.JSONDecodeError:
        return {}
    return loaded if isinstance(loaded, dict) else {}
