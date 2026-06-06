"""Real runtime trace export for CLI and ACP runs."""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mini_agent.evals.failure_classification import classify_failure
from mini_agent.core import RuntimeEvent, RuntimeEventKind
from mini_agent.observability.recorder import MetadataTraceRecorder, StoreTraceRecorder, TraceRecorder
from mini_agent.observability.sqlite_store import SQLiteTraceStore


@dataclass(frozen=True)
class RealTracePaths:
    root: Path
    db_path: Path
    runs_dir: Path
    badcases_dir: Path


def real_trace_paths(workspace_dir: str | Path, source: str) -> RealTracePaths:
    """Return source-scoped trace paths for real CLI/ACP runs."""

    root = Path(workspace_dir).resolve() / ".mini_agent" / "traces" / "real" / source
    return RealTracePaths(
        root=root,
        db_path=root / "traces.sqlite3",
        runs_dir=root / "runs",
        badcases_dir=root / "badcases",
    )


def create_real_trace_recorder(
    workspace_dir: str | Path,
    *,
    source: str,
    metadata: dict[str, Any] | None = None,
) -> TraceRecorder:
    """Create a SQLite trace recorder under the real trace directory."""

    paths = real_trace_paths(workspace_dir, source)
    paths.root.mkdir(parents=True, exist_ok=True)
    trace_metadata = {
        "source": source,
        "trace_root": str(paths.root),
        **(metadata or {}),
    }
    return MetadataTraceRecorder(StoreTraceRecorder(SQLiteTraceStore(paths.db_path)), trace_metadata)


def backfill_real_trace_badcases(workspace_dir: str | Path, *, source: str) -> list[Path]:
    """Recompute manifests and missing badcases from exported run events."""

    paths = real_trace_paths(workspace_dir, source)
    if not paths.runs_dir.exists():
        return []

    written: list[Path] = []
    consumer = RealTraceExportConsumer(workspace_dir=workspace_dir, source=source)
    for run_dir in paths.runs_dir.iterdir():
        if not run_dir.is_dir():
            continue
        events_path = run_dir / "events.jsonl"
        if not events_path.exists():
            continue

        run_events = _read_events_jsonl(events_path)
        terminal_event = _last_terminal_event(run_events)
        if terminal_event is None:
            continue

        consumer._events[terminal_event.run_id] = run_events
        for run_event in run_events:
            if run_event.kind is RuntimeEventKind.RUN_STARTED:
                consumer._started[run_event.run_id] = run_event
                break
        consumer._write_run(terminal_event)
        badcase_path = run_dir / "badcase.json"
        if badcase_path.exists():
            written.append(badcase_path)
        consumer._events.pop(terminal_event.run_id, None)
        consumer._started.pop(terminal_event.run_id, None)
    return written


class RealTraceExportConsumer:
    """Write per-run raw events, manifests, and badcase records."""

    _terminal_kinds = {
        RuntimeEventKind.RUN_COMPLETED,
        RuntimeEventKind.RUN_FAILED,
        RuntimeEventKind.RUN_CANCELLED,
        RuntimeEventKind.RUN_MAX_STEPS,
    }

    def __init__(
        self,
        *,
        workspace_dir: str | Path,
        source: str,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        self.paths = real_trace_paths(workspace_dir, source)
        self.source = source
        self.metadata = dict(metadata or {})
        self._events: dict[str, list[RuntimeEvent]] = {}
        self._started: dict[str, RuntimeEvent] = {}
        self.paths.runs_dir.mkdir(parents=True, exist_ok=True)
        self.paths.badcases_dir.mkdir(parents=True, exist_ok=True)

    async def handle(self, event: RuntimeEvent) -> list[RuntimeEvent] | None:
        if not isinstance(event, RuntimeEvent):
            return None

        self._events.setdefault(event.run_id, []).append(event)
        if event.kind is RuntimeEventKind.RUN_STARTED:
            self._started[event.run_id] = event

        if event.kind in self._terminal_kinds:
            self._write_run(event)
            self._events.pop(event.run_id, None)
            self._started.pop(event.run_id, None)

        return None

    def _write_run(self, terminal_event: RuntimeEvent) -> None:
        run_events = self._events.get(terminal_event.run_id, [])
        started = self._started.get(terminal_event.run_id)
        run_dir = self.paths.runs_dir / terminal_event.run_id
        run_dir.mkdir(parents=True, exist_ok=True)

        events_path = run_dir / "events.jsonl"
        with events_path.open("w", encoding="utf-8") as file:
            for event in run_events:
                file.write(json.dumps(event.model_dump(mode="json"), ensure_ascii=False, sort_keys=True) + "\n")

        manifest = self._manifest(terminal_event, started, run_events)
        manifest_path = run_dir / "manifest.json"
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True),
            encoding="utf-8",
        )

        if manifest["failure_category"] is not None:
            badcase = {
                **manifest,
                "events_path": str(events_path),
                "manifest_path": str(manifest_path),
            }
            badcase_path = run_dir / "badcase.json"
            badcase_path.write_text(
                json.dumps(badcase, ensure_ascii=False, indent=2, sort_keys=True),
                encoding="utf-8",
            )
            shutil.copyfile(badcase_path, self.paths.badcases_dir / f"{terminal_event.run_id}.json")

    def _manifest(
        self,
        terminal_event: RuntimeEvent,
        started: RuntimeEvent | None,
        run_events: list[RuntimeEvent],
    ) -> dict[str, Any]:
        status = _status_from_terminal(terminal_event)
        failure_reason = _failure_reason(terminal_event, run_events)
        failure_category = classify_failure(status=status, failure_reason=failure_reason)
        started_payload = started.payload if started is not None else {}
        run_metadata = started_payload.get("metadata") if isinstance(started_payload.get("metadata"), dict) else {}
        return {
            "run_id": terminal_event.run_id,
            "source": self.source,
            "status": status,
            "terminal_reason": _terminal_reason(terminal_event),
            "failure_category": failure_category,
            "failure_reason": failure_reason,
            "workspace_dir": str(started_payload.get("workspace_dir") or ""),
            "model": started_payload.get("model") if isinstance(started_payload.get("model"), str) else None,
            "started_at": started.created_at if started is not None else None,
            "ended_at": terminal_event.created_at,
            "steps": int(terminal_event.payload.get("steps") or terminal_event.step_index or 0),
            "final_output": str(terminal_event.payload.get("final_output") or ""),
            "event_count": len(run_events),
            "trace_db": str(self.paths.db_path),
            "metadata": {
                **self.metadata,
                **run_metadata,
            },
        }


def _status_from_terminal(event: RuntimeEvent) -> str:
    if event.kind is RuntimeEventKind.RUN_COMPLETED:
        return "completed"
    if event.kind is RuntimeEventKind.RUN_CANCELLED:
        return "cancelled"
    if event.kind is RuntimeEventKind.RUN_MAX_STEPS:
        return "max_steps"
    return "failed"


def _terminal_reason(event: RuntimeEvent) -> str:
    if event.kind is RuntimeEventKind.RUN_COMPLETED:
        return "completed"
    if event.kind is RuntimeEventKind.RUN_CANCELLED:
        return "cancelled"
    if event.kind is RuntimeEventKind.RUN_MAX_STEPS:
        return "max_steps"
    return str(event.payload.get("reason") or "failed")


def _failure_reason(event: RuntimeEvent, run_events: list[RuntimeEvent]) -> str | None:
    last_failure = _last_failure_event(run_events)
    if event.kind is RuntimeEventKind.RUN_COMPLETED and last_failure is None:
        return None

    parts = [
        str(event.payload.get("reason") or ""),
        str(event.payload.get("final_output") or ""),
    ]
    if last_failure is not None:
        parts.extend(
            [
                str(last_failure.payload.get("policy_outcome") or ""),
                str(last_failure.payload.get("error") or ""),
            ]
        )
    text = " ".join(part for part in parts if part).strip()
    return text or _terminal_reason(event)


def _last_failure_event(run_events: list[RuntimeEvent]) -> RuntimeEvent | None:
    for run_event in reversed(run_events):
        if run_event.kind in {
            RuntimeEventKind.LLM_FAILED,
            RuntimeEventKind.TOOL_CALL_FAILED,
            RuntimeEventKind.TOOL_CALL_BLOCKED,
        }:
            return run_event
    return None


def _last_terminal_event(run_events: list[RuntimeEvent]) -> RuntimeEvent | None:
    for run_event in reversed(run_events):
        if run_event.kind in RealTraceExportConsumer._terminal_kinds:
            return run_event
    return None


def _read_events_jsonl(events_path: Path) -> list[RuntimeEvent]:
    events: list[RuntimeEvent] = []
    for line in events_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            events.append(RuntimeEvent.model_validate(json.loads(line)))
    return events
