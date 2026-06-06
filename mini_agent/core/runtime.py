"""Runtime context and tool execution harness."""

from __future__ import annotations

import asyncio
import hashlib
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, Protocol

from ..observability.logger import AgentLogger
from ..persistence import CheckpointStore
from ..observability import NullTraceRecorder, TraceRecorder
from ..observability import redact_data, redact_tool_result
from .runtime_events import RuntimeEvent, RuntimeEventKind, new_runtime_event
from ..tools.base import Tool, ToolResult
from ..tools.file_tools import resolve_workspace_path
from ..tools.security import CommandSecurityDecision, check_command_security, requires_bash_confirmation, write_bash_audit_event
from ..tools.task_memory_tool import TaskMemoryHook

ToolConfirmationCallback = Callable[[str, dict[str, Any], CommandSecurityDecision], Awaitable[bool]]


@dataclass(frozen=True)
class FileFingerprint:
    """Stable evidence that a file was read at a specific content version."""

    path: str
    size_bytes: int
    mtime_ns: int
    sha256: str


@dataclass(frozen=True)
class WorkspaceFileState:
    """Lightweight file state used for before/after workspace diffs."""

    size_bytes: int
    mtime_ns: int
    sha256: str


@dataclass
class RunContext:
    """Shared harness state for one agent runtime."""

    workspace_dir: Path
    logger: AgentLogger = field(default_factory=AgentLogger)
    checkpoint_store: CheckpointStore | None = None
    task_memory_hook: TaskMemoryHook | None = None
    tool_confirmation_callback: ToolConfirmationCallback | None = None
    cancel_event: asyncio.Event | None = None
    read_snapshots: dict[str, FileFingerprint] = field(default_factory=dict)
    tool_result_cache: dict[str, ToolResult] = field(default_factory=dict)
    run_id: str | None = None
    step_index: int | None = None
    trace_recorder: TraceRecorder = field(default_factory=NullTraceRecorder)
    pending_runtime_events: list[RuntimeEvent] = field(default_factory=list)
    tool_disclosure_required: bool = False
    disclosed_tool_names: set[str] = field(default_factory=set)
    disclosure_order: list[str] = field(default_factory=list)
    schema_tool_name: str = "get_tool_schema"

    def __post_init__(self) -> None:
        self.workspace_dir = Path(self.workspace_dir)
        self.workspace_dir.mkdir(parents=True, exist_ok=True)

    def emit_runtime_event(
        self,
        kind: RuntimeEventKind,
        *,
        step_index: int | None = None,
        payload: dict[str, Any] | None = None,
    ) -> None:
        if self.run_id is None:
            return
        self.pending_runtime_events.append(
            new_runtime_event(
                run_id=self.run_id,
                kind=kind,
                step_index=step_index if step_index is not None else self.step_index or 0,
                payload=payload,
            )
        )

    def drain_runtime_events(self) -> list[RuntimeEvent]:
        events = list(self.pending_runtime_events)
        self.pending_runtime_events.clear()
        return events


@dataclass
class ToolExecutionRequest:
    """A model-requested tool call after runtime resolution."""

    tool_name: str
    arguments: dict[str, Any]
    tool: Tool | None
    context: RunContext


class ToolPolicy(Protocol):
    """Pre-execution hook that may allow, block, or short-circuit a tool call."""

    async def before_execute(self, request: ToolExecutionRequest) -> ToolResult | None:
        """Return a ToolResult to stop execution, or None to continue."""


class ToolObserver(Protocol):
    """Observer for tool execution results and side effects."""

    def on_tool_result(self, request: ToolExecutionRequest, result: ToolResult) -> None:
        """Record side effects after a tool result is available."""


def _fingerprint_file(path: Path) -> FileFingerprint:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)

    stat = path.stat()
    return FileFingerprint(
        path=str(path),
        size_bytes=stat.st_size,
        mtime_ns=stat.st_mtime_ns,
        sha256=digest.hexdigest(),
    )


def _tool_workspace_dir(request: ToolExecutionRequest) -> Path:
    tool_workspace = getattr(request.tool, "workspace_dir", None) if request.tool is not None else None
    return Path(tool_workspace) if tool_workspace else request.context.workspace_dir


def _resolve_tool_path(request: ToolExecutionRequest) -> Path:
    path = request.arguments.get("path")
    if not isinstance(path, str) or not path.strip():
        raise ValueError("Missing required file path")
    return resolve_workspace_path(path, _tool_workspace_dir(request))


def _workspace_snapshot(workspace_dir: Path) -> dict[str, WorkspaceFileState]:
    workspace = workspace_dir.resolve(strict=False)
    ignored_dirs = {".git", ".mini_agent", "__pycache__", ".pytest_cache"}
    snapshot: dict[str, WorkspaceFileState] = {}

    if not workspace.exists():
        return snapshot

    for path in workspace.rglob("*"):
        try:
            relative = path.relative_to(workspace)
        except ValueError:
            continue
        if any(part in ignored_dirs for part in relative.parts):
            continue
        if not path.is_file():
            continue

        try:
            stat = path.stat()
        except OSError:
            continue
        try:
            sha256 = _fingerprint_file(path).sha256
        except OSError:
            continue
        snapshot[relative.as_posix()] = WorkspaceFileState(
            size_bytes=stat.st_size,
            mtime_ns=stat.st_mtime_ns,
            sha256=sha256,
        )

    return snapshot


def _workspace_diff(
    before: dict[str, WorkspaceFileState],
    after: dict[str, WorkspaceFileState],
) -> dict[str, list[str]]:
    before_paths = set(before)
    after_paths = set(after)
    shared_paths = before_paths & after_paths
    return {
        "created": sorted(after_paths - before_paths),
        "modified": sorted(path for path in shared_paths if before[path] != after[path]),
        "deleted": sorted(before_paths - after_paths),
    }


def _affected_paths(diff: dict[str, list[str]]) -> list[str]:
    return sorted({path for paths in diff.values() for path in paths})


def _format_workspace_diff(diff: dict[str, list[str]]) -> str:
    lines = ["[workspace_diff]"]
    for key in ("created", "modified", "deleted"):
        values = diff.get(key, [])
        if values:
            lines.append(f"{key}: {', '.join(values)}")
    return "\n".join(lines) if len(lines) > 1 else ""


def _attach_workspace_diff(result: ToolResult, diff: dict[str, list[str]]) -> ToolResult:
    affected = _affected_paths(diff)
    if not affected:
        return result

    metadata = {
        **result.metadata,
        "workspace_diff": diff,
        "affected_paths": affected,
    }
    diff_summary = _format_workspace_diff(diff)
    updates: dict[str, Any] = {"metadata": metadata}

    if result.success:
        content = result.content or ""
        updates["content"] = f"{content}\n\n{diff_summary}" if content else diff_summary
    else:
        error = result.error or "Tool failed"
        updates["error"] = f"{error}\n\n{diff_summary}"

    return result.model_copy(update=updates)


def _json_type_matches(value: Any, expected_type: str) -> bool:
    if expected_type == "string":
        return isinstance(value, str)
    if expected_type == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected_type == "number":
        return (isinstance(value, int) or isinstance(value, float)) and not isinstance(value, bool)
    if expected_type == "boolean":
        return isinstance(value, bool)
    if expected_type == "array":
        return isinstance(value, list)
    if expected_type == "object":
        return isinstance(value, dict)
    return True


def _validate_tool_arguments(tool: Tool, arguments: dict[str, Any]) -> ToolResult | None:
    schema = tool.parameters or {}
    required = schema.get("required") if isinstance(schema, dict) else None
    properties = schema.get("properties") if isinstance(schema, dict) else None
    errors: list[str] = []

    if isinstance(required, list):
        for name in required:
            if isinstance(name, str) and name not in arguments:
                errors.append(f"missing required argument: {name}")

    if isinstance(properties, dict):
        for name, value in arguments.items():
            property_schema = properties.get(name)
            if not isinstance(property_schema, dict):
                continue
            expected_type = property_schema.get("type")
            if isinstance(expected_type, list):
                if not any(isinstance(item, str) and _json_type_matches(value, item) for item in expected_type):
                    errors.append(f"{name} expected {'/'.join(str(item) for item in expected_type)}")
            elif isinstance(expected_type, str) and not _json_type_matches(value, expected_type):
                errors.append(f"{name} expected {expected_type}")

    if not errors:
        return None

    return ToolResult(
        success=False,
        content="",
        error=f"Tool argument validation failed: {'; '.join(errors)}",
        metadata={"policy_outcome": "validation_failed"},
    )


class FreshReadPolicy:
    """Require a current read_file snapshot before modifying existing files."""

    MUTATING_FILE_TOOLS = {"write_file", "edit_file"}

    async def before_execute(self, request: ToolExecutionRequest) -> ToolResult | None:
        if request.tool_name not in self.MUTATING_FILE_TOOLS:
            return None

        try:
            file_path = _resolve_tool_path(request)
        except ValueError as exc:
            return ToolResult(success=False, content="", error=str(exc))

        if not file_path.exists():
            return None
        if not file_path.is_file():
            return ToolResult(success=False, content="", error=f"Path is not a file: {file_path}")

        current = _fingerprint_file(file_path)
        previous = request.context.read_snapshots.get(str(file_path))
        if previous is None:
            return ToolResult(
                success=False,
                content="",
                error=f"Fresh read required before modifying existing file: {file_path}",
            )

        if previous.sha256 != current.sha256:
            return ToolResult(
                success=False,
                content="",
                error=f"File changed since last read; read_file must be called again before modifying: {file_path}",
            )

        return None


class BashToolPolicy:
    """Bash-specific safety and confirmation policy for the generic tool runtime."""

    async def before_execute(self, request: ToolExecutionRequest) -> ToolResult | None:
        tool = request.tool
        if tool is None or tool.name != "bash":
            return None

        decision = self._preflight(request)
        if decision and not decision.allowed:
            self._record_blocked(request, decision)
            return ToolResult(
                success=False,
                content="",
                error=f"Command blocked by security policy: {decision.reason}",
                metadata={"policy_outcome": "blocked"},
            )

        if decision and decision.requires_confirmation:
            request.context.emit_runtime_event(
                RuntimeEventKind.TOOL_PERMISSION_REQUESTED,
                payload={
                    "tool_name": request.tool_name,
                    "arguments": redact_data(request.arguments),
                    "risk_level": decision.risk_level,
                    "matched_rules": decision.matched_rules,
                    "reason": decision.reason,
                },
            )
            approved = False
            if request.context.tool_confirmation_callback is not None:
                approved = await request.context.tool_confirmation_callback(
                    request.tool_name,
                    request.arguments,
                    decision,
                )

            if not approved:
                request.context.emit_runtime_event(
                    RuntimeEventKind.TOOL_PERMISSION_DECIDED,
                    payload={
                        "tool_name": request.tool_name,
                        "approved": False,
                        "outcome": "confirmation_denied",
                    },
                )
                self._record_confirmation_denied(request, decision)
                return ToolResult(
                    success=False,
                    content="",
                    error="Command execution denied by user confirmation policy.",
                    metadata={"policy_outcome": "confirmation_denied"},
                )

            request.context.emit_runtime_event(
                RuntimeEventKind.TOOL_PERMISSION_DECIDED,
                payload={
                    "tool_name": request.tool_name,
                    "approved": True,
                    "outcome": "allowed",
                },
            )

        if decision:
            self._write_audit_event(request, decision, "allowed")

        return None

    def _preflight(self, request: ToolExecutionRequest) -> CommandSecurityDecision | None:
        tool = request.tool
        if tool is None:
            return None

        policy = getattr(tool, "security_policy", None)
        if policy is not None and not getattr(policy, "enabled", True):
            return None

        command = str(request.arguments.get("command", ""))
        run_in_background = bool(request.arguments.get("run_in_background", False))
        workspace_dir = getattr(tool, "workspace_dir", str(request.context.workspace_dir))

        security_decision = check_command_security(command, workspace_dir, policy)
        if not security_decision.allowed:
            return security_decision

        confirmation_decision = requires_bash_confirmation(command, run_in_background)
        if confirmation_decision.requires_confirmation:
            return confirmation_decision

        return confirmation_decision

    def _record_confirmation_denied(
        self,
        request: ToolExecutionRequest,
        decision: CommandSecurityDecision,
    ) -> None:
        self._write_audit_event(request, decision, "confirmation_denied")

    def _record_blocked(
        self,
        request: ToolExecutionRequest,
        decision: CommandSecurityDecision,
    ) -> None:
        self._write_audit_event(request, decision, "blocked")

    def _write_audit_event(
        self,
        request: ToolExecutionRequest,
        decision: CommandSecurityDecision,
        outcome: str,
    ) -> None:
        tool = request.tool
        if tool is None:
            return

        policy = getattr(tool, "security_policy", None)
        workspace_dir = getattr(tool, "workspace_dir", str(request.context.workspace_dir))
        write_bash_audit_event(
            {
                "tool": tool.name,
                "command": str(request.arguments.get("command", "")),
                "run_in_background": bool(request.arguments.get("run_in_background", False)),
                "decision": outcome,
                "risk_level": decision.risk_level,
                "matched_rules": decision.matched_rules,
                "reason": decision.reason,
            },
            workspace_dir,
            policy,
        )


class RuntimeToolObserver:
    """Persist standard runtime side effects after each tool call."""

    def on_tool_result(self, request: ToolExecutionRequest, result: ToolResult) -> None:
        if request.tool_name == "read_file" and result.success:
            self._record_read_snapshot(request)

        request.context.logger.log_tool_result(
            tool_name=request.tool_name,
            arguments=redact_data(request.arguments),
            result_success=result.success,
            result_content=result.content if result.success else None,
            result_error=result.error if not result.success else None,
            metadata=result.metadata,
        )

        if request.context.task_memory_hook is not None:
            request.context.task_memory_hook.record_tool_result(
                request.tool_name,
                redact_data(request.arguments),
                result,
            )

    def _record_read_snapshot(self, request: ToolExecutionRequest) -> None:
        try:
            file_path = _resolve_tool_path(request)
        except ValueError:
            return
        if file_path.exists() and file_path.is_file():
            request.context.read_snapshots[str(file_path)] = _fingerprint_file(file_path)


class ToolRuntime:
    """Resolve, preflight, execute, and observe model-requested tools."""

    def __init__(
        self,
        tools: dict[str, Tool],
        context: RunContext,
        policies: list[ToolPolicy] | None = None,
        observers: list[ToolObserver] | None = None,
    ):
        self.tools = tools
        self.context = context
        self.policies = policies if policies is not None else [FreshReadPolicy(), BashToolPolicy()]
        self.observers = observers if observers is not None else [RuntimeToolObserver()]

    async def execute(self, tool_name: str, arguments: dict[str, Any], call_id: str | None = None) -> ToolResult:
        """Execute a tool call through the harness boundary."""

        tool = self.tools.get(tool_name)
        request = ToolExecutionRequest(tool_name=tool_name, arguments=arguments, tool=tool, context=self.context)
        if tool is None:
            result = ToolResult(success=False, content="", error=f"Unknown tool: {tool_name}")
            self._notify_observers(request, result)
            return result

        if (
            self.context.tool_disclosure_required
            and tool_name != self.context.schema_tool_name
            and tool_name not in self.context.disclosed_tool_names
        ):
            result = ToolResult(
                success=False,
                content="",
                error=f"Tool '{tool_name}' is not disclosed yet. Call {self.context.schema_tool_name} first.",
            )
            self._notify_observers(request, result)
            return result

        cache_key = f"{tool_name}:{call_id}" if call_id else None
        if cache_key and cache_key in self.context.tool_result_cache:
            cached = self.context.tool_result_cache[cache_key]
            return cached.model_copy(
                update={
                    "metadata": {
                        **cached.metadata,
                        "idempotency_key": call_id,
                        "idempotency_replayed": True,
                    }
                }
            )

        before_snapshot: dict[str, WorkspaceFileState] | None = None
        try:
            validation_error = _validate_tool_arguments(tool, arguments)
            if validation_error is not None:
                result = validation_error
            else:
                result = await self._run_policies(request)
            if result is None:
                before_snapshot = _workspace_snapshot(self.context.workspace_dir)
                execute_arguments = dict(arguments)
                if tool_name == "bash":
                    execute_arguments["_runtime_policy_approved"] = True
                result = await tool.execute(**execute_arguments)
                after_snapshot = _workspace_snapshot(self.context.workspace_dir)
                result = _attach_workspace_diff(result, _workspace_diff(before_snapshot, after_snapshot))
        except Exception as exc:
            error_detail = f"{type(exc).__name__}: {str(exc)}"
            error_trace = traceback.format_exc()
            result = ToolResult(
                success=False,
                content="",
                error=f"Tool execution failed: {error_detail}\n\nTraceback:\n{error_trace}",
            )
            if before_snapshot is not None:
                after_snapshot = _workspace_snapshot(self.context.workspace_dir)
                result = _attach_workspace_diff(result, _workspace_diff(before_snapshot, after_snapshot))

        result = redact_tool_result(result)
        if cache_key:
            result = result.model_copy(
                update={
                    "metadata": {
                        **result.metadata,
                        "idempotency_key": call_id,
                        "idempotency_replayed": False,
                    }
                }
            )
            self.context.tool_result_cache[cache_key] = result
        self._notify_observers(request, result)
        return result

    async def _run_policies(self, request: ToolExecutionRequest) -> ToolResult | None:
        for policy in self.policies:
            result = await policy.before_execute(request)
            if result is not None:
                return result
        return None

    def _notify_observers(self, request: ToolExecutionRequest, result: ToolResult) -> None:
        for observer in self.observers:
            observer.on_tool_result(request, result)
