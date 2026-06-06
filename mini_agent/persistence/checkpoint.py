"""Checkpoint storage for lightweight agent recovery."""

import json
import hashlib
from datetime import datetime
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..schema import Message


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


@dataclass(frozen=True)
class RestoreIssue:
    category: str
    message: str
    path: str | None = None


@dataclass(frozen=True)
class RestoreStatus:
    mode: str
    issues: list[RestoreIssue]
    checkpoint: dict[str, Any] | None = None


def _stable_hash(data: Any) -> str:
    serialized = json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def _file_evidence(path: Path) -> dict[str, Any] | None:
    if not path.exists() or not path.is_file():
        return None
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    stat = path.stat()
    return {
        "size_bytes": stat.st_size,
        "mtime_ns": stat.st_mtime_ns,
        "sha256": digest.hexdigest(),
    }


def _normalize_relative_paths(paths: list[str] | None) -> list[str]:
    normalized: list[str] = []
    for path in paths or []:
        if not isinstance(path, str) or not path.strip():
            continue
        normalized.append(Path(path).as_posix())
    return sorted(set(normalized))


class CheckpointStore:
    """Persist lightweight conversation checkpoints to the workspace."""

    def __init__(self, checkpoint_dir: str | Path, max_history: int = 20):
        self.checkpoint_dir = Path(checkpoint_dir)
        self.history_dir = self.checkpoint_dir / "history"
        self.latest_file = self.checkpoint_dir / "latest.json"
        self.max_history = max_history

    def save(
        self,
        *,
        step: int,
        reason: str,
        messages: list[Message],
        workspace_dir: str | Path,
        available_tools: list[str],
        tool_schemas: dict[str, Any] | None = None,
        disclosed_tool_names: list[str] | None = None,
        disclosure_order: list[str] | None = None,
        affected_paths: list[str] | None = None,
        completed_tool_call_ids: list[str] | None = None,
        idempotency_keys: list[str] | None = None,
    ) -> dict[str, Any]:
        workspace = Path(workspace_dir).resolve()
        tracked_paths = _normalize_relative_paths(affected_paths)
        files: dict[str, dict[str, Any]] = {}
        for relative_path in tracked_paths:
            evidence = _file_evidence(workspace / relative_path)
            files[relative_path] = evidence or {"missing": True}

        tool_schema_hashes = {
            name: _stable_hash(schema)
            for name, schema in (tool_schemas or {}).items()
            if isinstance(name, str)
        }
        payload = {
            "version": 1,
            "created_at": _now(),
            "step": step,
            "reason": reason,
            "workspace_dir": str(workspace),
            "messages": [message.model_dump(mode="json") for message in messages],
            "run_state": {
                "last_completed_step": step if reason in {"tool_result", "completed"} else max(0, step - 1),
                "last_safe_point": reason if reason in {"tool_result", "completed"} else "conversation_only",
                "completed_tool_call_ids": sorted(set(completed_tool_call_ids or [])),
                "idempotency_keys": sorted(set(idempotency_keys or [])),
            },
            "workspace_manifest": {
                "files": files,
            },
            "tool_state": {
                "available_tools": available_tools,
                "tool_schema_hashes": tool_schema_hashes,
                "disclosed_tool_names": [name for name in (disclosed_tool_names or []) if isinstance(name, str)],
                "disclosure_order": [name for name in (disclosure_order or []) if isinstance(name, str)],
            },
        }

        self.checkpoint_dir.mkdir(parents=True, exist_ok=True)
        self.history_dir.mkdir(parents=True, exist_ok=True)

        serialized = json.dumps(payload, indent=2, ensure_ascii=False)
        tmp_file = self.latest_file.with_suffix(".tmp")
        tmp_file.write_text(serialized, encoding="utf-8")
        tmp_file.replace(self.latest_file)

        timestamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        history_file = self.history_dir / f"{timestamp}-step{step + 1}-{reason}.json"
        history_tmp = history_file.with_suffix(".tmp")
        history_tmp.write_text(serialized, encoding="utf-8")
        history_tmp.replace(history_file)
        self._trim_history()
        return payload

    def load_latest(self) -> dict[str, Any] | None:
        if not self.latest_file.exists():
            return None
        try:
            data = json.loads(self.latest_file.read_text(encoding="utf-8"))
        except Exception:
            return None
        return data if isinstance(data, dict) else None

    def load_latest_messages(self) -> list[Message]:
        validation = self.validate_messages()
        return validation["valid_messages"]

    def validate_messages(self) -> dict[str, Any]:
        data = self.load_latest()
        if not data:
            return {
                "total": 0,
                "valid": 0,
                "dropped": 0,
                "drop_ratio": 0.0,
                "valid_messages": [],
            }

        raw_messages = data.get("messages", [])
        if not isinstance(raw_messages, list):
            return {
                "total": 0,
                "valid": 0,
                "dropped": 0,
                "drop_ratio": 0.0,
                "valid_messages": [],
            }

        messages: list[Message] = []
        for item in raw_messages:
            if not isinstance(item, dict):
                continue
            try:
                messages.append(Message.model_validate(item))
            except Exception:
                continue
        total = len(raw_messages)
        valid = len(messages)
        dropped = total - valid
        drop_ratio = (dropped / total) if total else 0.0
        return {
            "total": total,
            "valid": valid,
            "dropped": dropped,
            "drop_ratio": drop_ratio,
            "valid_messages": messages,
        }

    def get_resume_summary(self) -> str | None:
        data = self.load_latest()
        if not data:
            return None

        messages = data.get("messages", [])
        user_goal = "unknown"
        if isinstance(messages, list):
            for message in reversed(messages):
                if isinstance(message, dict) and message.get("role") == "user":
                    content = message.get("content", "")
                    if isinstance(content, str):
                        first_line = content.strip().split("\n")[0].strip()
                        if first_line:
                            user_goal = first_line[:120]
                    break

        reason = data.get("reason", "unknown")
        step = data.get("step", 0)
        created_at = data.get("created_at", "unknown")
        message_count = len(messages) if isinstance(messages, list) else 0
        return (
            f"Checkpoint ({reason})\n"
            f"  Goal: {user_goal}\n"
            f"  Step: {step + 1}\n"
            f"  Messages: {message_count}\n"
            f"  Saved: {created_at}"
        )

    def get_restore_status(self) -> str | None:
        data = self.load_latest()
        if not data:
            return None
        reason = data.get("reason", "unknown")
        step = data.get("step", 0)
        created_at = data.get("created_at", "unknown")
        return f"Restored to step {step + 1} from checkpoint reason '{reason}' saved at {created_at}."

    def validate_for_workspace(self, workspace_dir: str | Path) -> list[str]:
        data = self.load_latest()
        if not data:
            return ["Checkpoint file is missing or invalid."]

        issues: list[str] = []
        if data.get("version") != 1:
            issues.append(f"Unsupported checkpoint version: {data.get('version')}")

        checkpoint_workspace = str(data.get("workspace_dir", ""))
        current_workspace = str(Path(workspace_dir).resolve())
        if checkpoint_workspace and checkpoint_workspace != current_workspace:
            issues.append(f"Checkpoint workspace mismatch: {checkpoint_workspace} != {current_workspace}")

        messages = data.get("messages")
        if not isinstance(messages, list) or not messages:
            issues.append("Checkpoint does not contain valid messages.")
            return issues

        validation = self.validate_messages()
        if validation["valid"] == 0:
            issues.append("Checkpoint does not contain any schema-valid messages.")
            return issues

        if validation["dropped"] > 0:
            issues.append(
                "Checkpoint contains invalid messages: "
                f"total={validation['total']}, valid={validation['valid']}, dropped={validation['dropped']}"
            )

        first_message = validation["valid_messages"][0]
        if first_message.role != "system":
            issues.append("Checkpoint restore rejected: first valid message is not a system message.")

        if validation["drop_ratio"] > 0.2:
            issues.append(
                "Checkpoint restore rejected: invalid message drop ratio is too high "
                f"({validation['drop_ratio']:.0%})."
            )

        return issues

    def evaluate_restore(
        self,
        *,
        workspace_dir: str | Path,
        current_tools: dict[str, Any] | None = None,
    ) -> RestoreStatus:
        data = self.load_latest()
        if not data:
            return RestoreStatus(
                mode="restore_rejected",
                issues=[RestoreIssue(category="checkpoint_missing", message="Checkpoint file is missing or invalid.")],
                checkpoint=None,
            )

        issues = [
            RestoreIssue(category="checkpoint_validation", message=issue)
            for issue in self.validate_for_workspace(workspace_dir)
        ]
        workspace = Path(workspace_dir).resolve()

        tool_hashes = data.get("tool_state", {}).get("tool_schema_hashes", {})
        if isinstance(tool_hashes, dict) and current_tools is not None:
            current_hashes = {
                name: _stable_hash(schema)
                for name, schema in current_tools.items()
                if isinstance(name, str)
            }
            for name, expected_hash in tool_hashes.items():
                if not isinstance(name, str):
                    continue
                current_hash = current_hashes.get(name)
                if current_hash is None:
                    issues.append(
                        RestoreIssue(
                            category="tool_schema_mismatch",
                            path=name,
                            message=f"Tool is not available during restore: {name}",
                        )
                    )
                elif current_hash != expected_hash:
                    issues.append(
                        RestoreIssue(
                            category="tool_schema_mismatch",
                            path=name,
                            message=f"Tool schema changed since checkpoint: {name}",
                        )
                    )

        files = data.get("workspace_manifest", {}).get("files", {})
        if isinstance(files, dict):
            for relative_path, expected in files.items():
                if not isinstance(relative_path, str) or not isinstance(expected, dict):
                    continue
                current = _file_evidence(workspace / relative_path)
                if current is None:
                    issues.append(
                        RestoreIssue(
                            category="workspace_drift",
                            path=relative_path,
                            message=f"Tracked file is missing during restore: {relative_path}",
                        )
                    )
                elif expected.get("sha256") != current.get("sha256"):
                    issues.append(
                        RestoreIssue(
                            category="workspace_drift",
                            path=relative_path,
                            message=f"Tracked file changed since checkpoint: {relative_path}",
                        )
                    )

        if any(issue.category in {"checkpoint_validation", "tool_schema_mismatch"} for issue in issues):
            mode = "restore_rejected"
        elif any(issue.category == "workspace_drift" for issue in issues):
            mode = "dirty_resume"
        else:
            reason = str(data.get("reason") or "")
            mode = "clean_resume" if reason in {"tool_result", "completed"} else "conversation_only_resume"
        return RestoreStatus(mode=mode, issues=issues, checkpoint=data)

    def _trim_history(self) -> None:
        files = sorted(self.history_dir.glob("*.json"), key=lambda item: item.stat().st_mtime, reverse=True)
        for file_path in files[self.max_history :]:
            try:
                file_path.unlink()
            except OSError:
                continue
