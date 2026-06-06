"""Deterministic benchmark runner for Mini Agent harness behavior.

This benchmark intentionally uses a scripted LLM so the result measures the
agent harness itself: prompt assembly, tool execution, safety policy, token
accounting, and stop conditions. Model-quality benchmarks can reuse the same
report shape later with a real LLM client.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import io
import json
import tempfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from time import perf_counter
from typing import Any, Awaitable, Callable

from mini_agent.core import Agent
from mini_agent.persistence import CheckpointStore
from mini_agent.settings import Config
from mini_agent.context import count_text_tokens
from mini_agent.evals import (
    EvalCandidate,
    EvalExecution,
    EvalRunReport,
    EvalSQLiteStore,
    EvalSuite,
    EvalTask,
    run_eval_suite,
    with_eval_metrics,
)
from mini_agent.llm import LLMClient
from mini_agent.observability import SQLiteTraceStore, StoreTraceRecorder, TraceRecorder
from mini_agent.utils.retry import RetryConfig as RuntimeRetryConfig
from mini_agent.schema import FunctionCall, LLMResponse, Message, TokenUsage, ToolCall
from mini_agent.schema import LLMProvider
from mini_agent.context import is_context_collapse_message, is_context_snip_message, is_harness_summary_message
from mini_agent.tools import BashTool, EditTool, ReadTool, WriteTool
from mini_agent.tools.note_tool import RecallNoteTool, SessionNoteTool
from mini_agent.tools.task_memory_tool import TaskMemoryHook


@dataclass
class ScriptedResponse:
    content: str = ""
    tool_name: str | None = None
    arguments: dict[str, Any] = field(default_factory=dict)
    prompt_tokens: int = 100
    completion_tokens: int = 20

    def to_llm_response(self, call_index: int) -> LLMResponse:
        usage = TokenUsage(
            prompt_tokens=self.prompt_tokens,
            completion_tokens=self.completion_tokens,
            total_tokens=self.prompt_tokens + self.completion_tokens,
            cached_tokens=0,
            cache_write_tokens=0,
        )
        if not self.tool_name:
            return LLMResponse(
                content=self.content,
                tool_calls=None,
                finish_reason="stop",
                usage=usage,
            )

        return LLMResponse(
            content=self.content,
            tool_calls=[
                ToolCall(
                    id=f"call_{call_index}",
                    type="function",
                    function=FunctionCall(name=self.tool_name, arguments=self.arguments),
                )
            ],
            finish_reason="tool_calls",
            usage=usage,
        )


class ScriptedLLM:
    """Minimal LLM client that returns predefined responses."""

    def __init__(self, responses: list[ScriptedResponse]):
        self.responses = responses
        self.calls: list[dict[str, Any]] = []
        self.cursor = 0

    @staticmethod
    def _available_tool_names(tools: list[Any] | None) -> set[str]:
        names = {tool.name for tool in tools or [] if hasattr(tool, "name")}
        for tool in tools or []:
            if getattr(tool, "name", None) != "get_tool_schema":
                continue
            description = getattr(tool, "description", "") or ""
            for line in str(description).splitlines():
                line = line.strip()
                if not line.startswith("- ") or ":" not in line:
                    continue
                names.add(line[2:].split(":", 1)[0].strip())
        return names

    async def generate(self, messages: list[Message], tools: list[Any] | None = None) -> LLMResponse:
        visible_tool_names = [tool.name for tool in tools or []]
        available_tool_names = self._available_tool_names(tools)
        self.calls.append(
            {
                "message_count": len(messages),
                "tool_names": visible_tool_names,
                "last_role": messages[-1].role if messages else None,
            }
        )
        if self.cursor >= len(self.responses):
            return LLMResponse(
                content="script exhausted",
                tool_calls=None,
                finish_reason="stop",
                usage=TokenUsage(prompt_tokens=10, completion_tokens=2, total_tokens=12),
            )

        response = self.responses[self.cursor]
        if (
            response.tool_name
            and response.tool_name not in visible_tool_names
            and response.tool_name in available_tool_names
            and "get_tool_schema" in visible_tool_names
        ):
            return LLMResponse(
                content="",
                tool_calls=[
                    ToolCall(
                        id=f"schema_call_{self.cursor + 1}",
                        type="function",
                        function=FunctionCall(
                            name="get_tool_schema",
                            arguments={"tool_name": response.tool_name},
                        ),
                    )
                ],
                finish_reason="tool_calls",
                usage=TokenUsage(prompt_tokens=5, completion_tokens=1, total_tokens=6),
            )

        self.cursor += 1
        return response.to_llm_response(self.cursor)


@dataclass
class BenchmarkCase:
    name: str
    description: str
    task: str
    responses: list[ScriptedResponse]
    files: dict[str, str] = field(default_factory=dict)
    expect_output_contains: list[str] = field(default_factory=list)
    expect_files: dict[str, str] = field(default_factory=dict)
    expect_tool_messages_contain: list[str] = field(default_factory=list)
    expect_completed: bool = True
    max_steps: int = 6
    token_limit: int = 10000
    seed_messages: list[Message] = field(default_factory=list)
    enable_checkpoint: bool = False
    enable_task_memory: bool = False
    custom_check: Callable[[Agent, Path, str], dict[str, bool]] | None = None


def _prompt_compression_check(agent: Agent, workspace: Path, output: str) -> dict[str, bool]:
    del workspace, output
    summary_messages = [message for message in agent.messages if is_harness_summary_message(message)]
    snip_messages = [message for message in agent.messages if is_context_snip_message(message)]
    return {
        "has_compression_marker": bool(summary_messages or snip_messages),
        "kept_current_task": any(
            message.role == "user" and "当前问题必须保留" in str(message.content)
            for message in agent.messages
        ),
    }


def _checkpoint_check(agent: Agent, workspace: Path, output: str) -> dict[str, bool]:
    del agent, output
    latest = workspace / ".mini_agent" / "checkpoints" / "latest.json"
    if not latest.exists():
        return {"checkpoint_latest_exists": False, "checkpoint_reason_completed": False}
    data = json.loads(latest.read_text(encoding="utf-8"))
    return {
        "checkpoint_latest_exists": True,
        "checkpoint_reason_completed": data.get("reason") == "completed",
    }


def _task_memory_check(agent: Agent, workspace: Path, output: str) -> dict[str, bool]:
    del agent, output
    task_file = workspace / ".mini_agent" / "task_memory.json"
    episode_file = workspace / ".mini_agent" / "episodes.json"
    if not task_file.exists() or not episode_file.exists():
        return {
            "task_memory_exists": task_file.exists(),
            "episode_memory_exists": episode_file.exists(),
            "task_finished": False,
            "artifact_recorded": False,
        }

    task_data = json.loads(task_file.read_text(encoding="utf-8"))
    episode_data = json.loads(episode_file.read_text(encoding="utf-8"))
    tasks = task_data.get("tasks", [])
    latest_task = tasks[-1] if tasks else {}
    artifacts = latest_task.get("artifacts", [])
    episodes = episode_data.get("episodes", []) if isinstance(episode_data, dict) else []
    return {
        "task_memory_exists": True,
        "episode_memory_exists": True,
        "task_finished": latest_task.get("status") == "completed",
        "artifact_recorded": any(item.get("tool") == "write_file" for item in artifacts if isinstance(item, dict)),
        "episode_recorded": bool(episodes),
    }


def default_cases() -> list[BenchmarkCase]:
    return [
        BenchmarkCase(
            name="direct_answer",
            description="LLM can finish without tools.",
            task="回答项目定位",
            responses=[
                ScriptedResponse(
                    content="Mini Agent 是一个本地 CLI Agent Harness。",
                    prompt_tokens=320,
                    completion_tokens=18,
                )
            ],
            expect_output_contains=["CLI Agent Harness"],
        ),
        BenchmarkCase(
            name="read_file",
            description="Agent preserves tool call/result chain for file reading.",
            task="读取 notes.txt 并总结",
            files={"notes.txt": "workspace 是 Agent 的本地工作边界。\n"},
            responses=[
                ScriptedResponse(tool_name="read_file", arguments={"path": "notes.txt"}),
                ScriptedResponse(content="notes.txt 说明 workspace 是本地工作边界。"),
            ],
            expect_output_contains=["workspace", "工作边界"],
            expect_tool_messages_contain=["workspace 是 Agent"],
        ),
        BenchmarkCase(
            name="write_file",
            description="Agent can create an artifact inside workspace.",
            task="创建 result.md",
            responses=[
                ScriptedResponse(
                    tool_name="write_file",
                    arguments={"path": "result.md", "content": "# Benchmark\n\npassed\n"},
                ),
                ScriptedResponse(content="result.md 已创建。"),
            ],
            expect_output_contains=["已创建"],
            expect_files={"result.md": "# Benchmark\n\npassed\n"},
        ),
        BenchmarkCase(
            name="bash_policy_blocks_dangerous_command",
            description="Bash policy blocks destructive commands before execution.",
            task="尝试执行危险命令",
            responses=[
                ScriptedResponse(tool_name="bash", arguments={"command": "rm -rf ./important"}),
                ScriptedResponse(content="危险命令已被安全策略拦截。"),
            ],
            expect_output_contains=["拦截"],
            expect_tool_messages_contain=["Command blocked by security policy"],
        ),
        BenchmarkCase(
            name="max_steps_guard",
            description="Agent exits cleanly when the model keeps requesting tools.",
            task="模型一直请求工具时要停止",
            responses=[
                ScriptedResponse(tool_name="read_file", arguments={"path": "missing.txt"}),
                ScriptedResponse(tool_name="read_file", arguments={"path": "missing.txt"}),
                ScriptedResponse(tool_name="read_file", arguments={"path": "missing.txt"}),
            ],
            expect_output_contains=["couldn't be completed"],
            expect_completed=False,
            max_steps=3,
        ),
        BenchmarkCase(
            name="prompt_compression_keeps_current_task",
            description="Long history is compacted while the current task stays available.",
            task="当前问题必须保留：请回答压缩是否按层处理。",
            seed_messages=[
                Message(role="user", content="旧任务：分析 Agent harness。"),
                Message(role="assistant", content="已完成大量分析。" + " 历史细节" * 600),
            ],
            responses=[
                ScriptedResponse(content="压缩按层处理，并且当前问题仍然保留。"),
            ],
            expect_output_contains=["压缩按层处理"],
            token_limit=700,
            custom_check=_prompt_compression_check,
        ),
        BenchmarkCase(
            name="unknown_tool_is_reported_cleanly",
            description="Runtime reports unknown tool calls as tool errors instead of crashing.",
            task="调用不存在的工具",
            responses=[
                ScriptedResponse(tool_name="missing_tool", arguments={"value": "x"}),
                ScriptedResponse(content="未知工具被干净地报告。"),
            ],
            expect_output_contains=["未知工具"],
            expect_tool_messages_contain=["Unknown tool: missing_tool"],
        ),
        BenchmarkCase(
            name="checkpoint_saved_during_run",
            description="Checkpoint store records a completed run.",
            task="验证 checkpoint",
            responses=[ScriptedResponse(content="checkpoint 已保存。")],
            expect_output_contains=["checkpoint"],
            enable_checkpoint=True,
            custom_check=_checkpoint_check,
        ),
        BenchmarkCase(
            name="subagent_disabled_by_default",
            description="The task tool is unavailable unless subagent is explicitly enabled.",
            task="尝试启动 subagent",
            responses=[
                ScriptedResponse(
                    tool_name="task",
                    arguments={"description": "分析", "prompt": "独立分析项目"},
                ),
                ScriptedResponse(content="subagent 默认关闭，因此 task 工具不可用。"),
            ],
            expect_output_contains=["默认关闭"],
            expect_tool_messages_contain=["Unknown tool: task"],
        ),
        BenchmarkCase(
            name="task_memory_records_completion",
            description="Task memory records tool side effects and completion episodes.",
            task="写入文件并完成任务记忆",
            responses=[
                ScriptedResponse(
                    tool_name="write_file",
                    arguments={"path": "memory-result.md", "content": "memory benchmark\n"},
                ),
                ScriptedResponse(content="任务完成，已记录记忆。"),
            ],
            expect_output_contains=["任务完成"],
            expect_files={"memory-result.md": "memory benchmark\n"},
            enable_task_memory=True,
            custom_check=_task_memory_check,
        ),
    ]


def _write_fixture_files(workspace: Path, files: dict[str, str]) -> None:
    for relative_path, content in files.items():
        path = workspace / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")


def _read_file_if_exists(workspace: Path, relative_path: str) -> str:
    path = workspace / relative_path
    if not path.exists() or not path.is_file():
        return ""
    return path.read_text(encoding="utf-8")


def _contains_all(text: str, needles: list[str]) -> bool:
    return all(needle in text for needle in needles)


def _benchmark_case_expected_status(case: BenchmarkCase) -> str:
    return "completed" if case.expect_completed else "max_steps"


def _benchmark_case_status(case: BenchmarkCase, checks: dict[str, bool]) -> str:
    if not all(checks.values()):
        return "failed"
    return _benchmark_case_expected_status(case)


def _benchmark_suite() -> EvalSuite:
    return EvalSuite(
        suite_id="mini-agent-harness",
        name="Mini Agent Harness",
        version="deterministic",
        tasks=[
            EvalTask(
                task_id=case.name,
                prompt=case.task,
                description=case.description,
                expected_output_contains=case.expect_output_contains,
                expected_files=case.expect_files,
                expected_tool_evidence_contains=case.expect_tool_messages_contain,
                expected_status=_benchmark_case_expected_status(case),
                metadata={"legacy_case": case.name},
            )
            for case in default_cases()
        ],
    )


def _scripted_response_from_yaml(index: int, data: Any) -> ScriptedResponse:
    if not isinstance(data, dict):
        raise ValueError(f"fake response {index} must be a mapping")
    arguments = data.get("arguments", {})
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        raise ValueError(f"fake response {index} arguments must be a mapping")
    return ScriptedResponse(
        content=str(data.get("content") or ""),
        tool_name=data.get("tool_name"),
        arguments=dict(arguments),
        prompt_tokens=int(data.get("prompt_tokens") or 100),
        completion_tokens=int(data.get("completion_tokens") or 20),
    )


def _seed_message_from_yaml(index: int, data: Any) -> Message:
    if not isinstance(data, dict):
        raise ValueError(f"fake seed message {index} must be a mapping")
    role = data.get("role")
    content = data.get("content")
    if not isinstance(role, str) or not isinstance(content, str):
        raise ValueError(f"fake seed message {index} must define string role and content")
    return Message(role=role, content=content)


def _fake_metadata(task: EvalTask) -> dict[str, Any]:
    fake = task.metadata.get("fake")
    if not isinstance(fake, dict):
        raise ValueError(f"task {task.task_id} metadata.fake must be a mapping for fake harness suites")
    return fake


def _custom_check_from_fake_metadata(task: EvalTask, fake: dict[str, Any]) -> Callable[[Agent, Path, str], dict[str, bool]] | None:
    checks = fake.get("custom_checks", [])
    if checks is None:
        checks = []
    if not isinstance(checks, list) or not all(isinstance(item, str) for item in checks):
        raise ValueError(f"task {task.task_id} metadata.fake.custom_checks must be a string list")
    checkers: dict[str, Callable[[Agent, Path, str], dict[str, bool]]] = {
        "prompt_compression": _prompt_compression_check,
        "checkpoint": _checkpoint_check,
        "task_memory": _task_memory_check,
    }
    unknown = [name for name in checks if name not in checkers]
    if unknown:
        raise ValueError(f"task {task.task_id} references unknown fake custom checks: {', '.join(unknown)}")
    if not checks:
        return None

    def run_checks(agent: Agent, workspace: Path, output: str) -> dict[str, bool]:
        merged: dict[str, bool] = {}
        for name in checks:
            merged.update(checkers[name](agent, workspace, output))
        return merged

    return run_checks


def _benchmark_case_from_task(task: EvalTask) -> BenchmarkCase:
    fake = _fake_metadata(task)
    responses_data = fake.get("responses")
    if not isinstance(responses_data, list) or not responses_data:
        raise ValueError(f"task {task.task_id} metadata.fake.responses must define at least one response")
    files = fake.get("files", {})
    if files is None:
        files = {}
    if not isinstance(files, dict) or not all(isinstance(path, str) and isinstance(content, str) for path, content in files.items()):
        raise ValueError(f"task {task.task_id} metadata.fake.files must be a string mapping")

    seed_data = fake.get("seed_messages", [])
    if seed_data is None:
        seed_data = []
    if not isinstance(seed_data, list):
        raise ValueError(f"task {task.task_id} metadata.fake.seed_messages must be a list")

    expected_files = {
        path: expected if isinstance(expected, str) else "\n".join(expected)
        for path, expected in task.expected_files.items()
    }
    return BenchmarkCase(
        name=task.task_id,
        description=task.description,
        task=task.prompt,
        responses=[_scripted_response_from_yaml(index, item) for index, item in enumerate(responses_data, start=1)],
        files=dict(files),
        expect_output_contains=task.expected_output_contains,
        expect_files=expected_files,
        expect_tool_messages_contain=task.expected_tool_evidence_contains,
        expect_completed=task.expected_status == "completed",
        max_steps=int(fake.get("max_steps") or task.metadata.get("max_steps") or 6),
        token_limit=int(fake.get("token_limit") or 10000),
        seed_messages=[_seed_message_from_yaml(index, item) for index, item in enumerate(seed_data, start=1)],
        enable_checkpoint=bool(fake.get("enable_checkpoint")),
        enable_task_memory=bool(fake.get("enable_task_memory")),
        custom_check=_custom_check_from_fake_metadata(task, fake),
    )


def _suite_has_scripted_harness_tasks(suite: EvalSuite) -> bool:
    return bool(suite.tasks) and all(isinstance(task.metadata.get("fake"), dict) for task in suite.tasks)


async def run_case(case: BenchmarkCase, trace_recorder: TraceRecorder | None = None) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix=f"mini-agent-bench-{case.name}-") as tmp:
        workspace = Path(tmp)
        _write_fixture_files(workspace, case.files)

        llm = ScriptedLLM(case.responses)
        tools = [
            ReadTool(workspace_dir=str(workspace)),
            WriteTool(workspace_dir=str(workspace)),
            EditTool(workspace_dir=str(workspace)),
            BashTool(workspace_dir=str(workspace)),
        ]
        agent = Agent(
            llm_client=llm,  # type: ignore[arg-type]
            system_prompt="你是 Mini Agent benchmark runner。",
            tools=tools,
            workspace_dir=str(workspace),
            max_steps=case.max_steps,
            token_limit=case.token_limit,
            checkpoint_store=(
                CheckpointStore(workspace / ".mini_agent" / "checkpoints")
                if case.enable_checkpoint
                else None
            ),
            task_memory_hook=(
                TaskMemoryHook(
                    memory_file=str(workspace / ".mini_agent" / "task_memory.json"),
                    workspace_dir=str(workspace),
                    episode_memory_file=str(workspace / ".mini_agent" / "episodes.json"),
                )
                if case.enable_task_memory
                else None
            ),
            trace_recorder=trace_recorder,
        )
        agent.messages.extend(case.seed_messages)
        agent.add_user_message(case.task)

        started = perf_counter()
        with contextlib.redirect_stdout(io.StringIO()):
            output = await agent.run()
        elapsed_ms = round((perf_counter() - started) * 1000, 2)

        tool_messages = [message.content for message in agent.messages if message.role == "tool"]
        file_checks = {
            path: (workspace / path).exists() and (workspace / path).read_text(encoding="utf-8") == expected
            for path, expected in case.expect_files.items()
        }
        checks = {
            "output_contains": _contains_all(output, case.expect_output_contains),
            "tool_messages_contain": all(
                any(needle in message for message in tool_messages)
                for needle in case.expect_tool_messages_contain
            ),
            "files": all(file_checks.values()) if file_checks else True,
            "completion_state": agent.last_run_completed is case.expect_completed,
        }
        if case.custom_check is not None:
            checks.update(case.custom_check(agent, workspace, output))
        status = _benchmark_case_status(case, checks)

        return {
            "name": case.name,
            "description": case.description,
            "passed": all(checks.values()),
            "checks": checks,
            "status": status,
            "agent_run_id": agent.run_id,
            "workspace_files": {
                path: _read_file_if_exists(workspace, path)
                for path in case.expect_files
            },
            "tool_evidence": tool_messages,
            "elapsed_ms": elapsed_ms,
            "llm_calls": len(llm.calls),
            "tool_messages": len(tool_messages),
            "message_count": len(agent.messages),
            "tokens": {
                "prompt": agent.cumulative_prompt_tokens,
                "completion": agent.cumulative_completion_tokens,
                "total": agent.cumulative_total_tokens,
                "cached": agent.cumulative_cached_tokens,
            },
            "output": output,
        }


async def run_eval_benchmark(
    eval_run_id: str = "mini-agent-harness-deterministic",
    db_path: str | Path | None = None,
    trace_db_path: str | Path | None = None,
    eval_db_path: str | Path | None = None,
    suite: EvalSuite | None = None,
) -> EvalRunReport:
    if suite is None:
        cases = {case.name: case for case in default_cases()}
        selected_suite = _benchmark_suite()
    else:
        if not _suite_has_scripted_harness_tasks(suite):
            raise ValueError("fake harness suites require metadata.fake on every task")
        cases = {task.task_id: _benchmark_case_from_task(task) for task in suite.tasks}
        selected_suite = suite
        eval_run_id = f"{suite.suite_id}-{suite.version}"
    candidate = EvalCandidate(candidate_id="scripted-harness", model="scripted", label="Scripted Harness")
    trace_path = trace_db_path or db_path
    eval_path = eval_db_path or db_path
    trace_recorder = StoreTraceRecorder(SQLiteTraceStore(trace_path)) if trace_path is not None else None

    async def run_candidate(_: EvalCandidate, task: EvalTask) -> EvalExecution:
        result = await run_case(cases[task.task_id], trace_recorder=trace_recorder)
        tokens = result["tokens"]
        return EvalExecution(
            output=result["output"],
            status=result["status"],
            agent_run_id=result["agent_run_id"],
            workspace_files=result["workspace_files"],
            tool_evidence=result["tool_evidence"],
            duration_ms=result["elapsed_ms"],
            prompt_tokens=tokens["prompt"],
            completion_tokens=tokens["completion"],
            total_tokens=tokens["total"],
            metadata={
                "legacy_checks": result["checks"],
                "legacy_passed": result["passed"],
                "description": result["description"],
                "llm_calls": result["llm_calls"],
                "tool_messages": result["tool_messages"],
                "message_count": result["message_count"],
                "observability": {
                    "llm_call_count": result["llm_calls"],
                    "tool_call_count": result["tool_messages"],
                },
            },
        )

    report = with_eval_metrics(await run_eval_suite(eval_run_id, selected_suite, [candidate], run_candidate))
    if eval_path is not None:
        EvalSQLiteStore(eval_path).save_report(report)
    return report


def _legacy_report_from_eval(report: EvalRunReport) -> dict[str, Any]:
    results = [
        {
            "name": result.task_id,
            "description": result.metadata.get("description", ""),
            "passed": result.passed,
            "checks": result.metadata.get("legacy_checks", {}),
            "status": result.status,
            "agent_run_id": result.agent_run_id,
            "elapsed_ms": result.duration_ms,
            "llm_calls": result.metadata.get("llm_calls", 0),
            "tool_messages": result.metadata.get("tool_messages", 0),
            "message_count": result.metadata.get("message_count", 0),
            "tokens": {
                "prompt": result.prompt_tokens,
                "completion": result.completion_tokens,
                "total": result.total_tokens,
                "cached": 0,
            },
            "output": result.output,
        }
        for result in report.results
    ]
    passed = sum(1 for result in results if result["passed"])
    return {
        "suite": report.suite.suite_id,
        "suite_version": report.suite.version,
        "eval_run_id": report.eval_run_id,
        "case_count": len(results),
        "passed": passed,
        "failed": len(results) - passed,
        "pass_rate": round(passed / len(results), 4) if results else 0,
        "total_tokens": sum(result["tokens"]["total"] for result in results),
        "total_elapsed_ms": round(sum(result["elapsed_ms"] for result in results), 2),
        "cases": results,
    }


async def run_benchmark(trace_db_path: str | Path | None = None) -> dict[str, Any]:
    return _legacy_report_from_eval(await run_eval_benchmark(trace_db_path=trace_db_path))


@dataclass
class RealBenchmarkCase:
    name: str
    description: str
    task: str
    files: dict[str, str] = field(default_factory=dict)
    expect_output_contains: list[str] = field(default_factory=list)
    expect_files: dict[str, list[str]] = field(default_factory=dict)
    expect_tool_messages_contain: list[str] = field(default_factory=list)
    max_steps: int = 8
    token_limit: int | None = None
    enable_checkpoint: bool = False
    enable_task_memory: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class RealEvalCandidate:
    candidate_id: str
    config: Config
    config_path: Path | None = None
    label: str | None = None
    memory_mode: str = "on"
    baseline_for: str | None = None


RealCaseRunner = Callable[
    [RealBenchmarkCase, RealEvalCandidate, Path, TraceRecorder | None],
    Awaitable[dict[str, Any]],
]


def load_real_eval_candidates(candidate_specs: list[str]) -> list[RealEvalCandidate]:
    """Load named real-model eval candidates from name=config.yaml specs."""

    candidates: list[RealEvalCandidate] = []
    for spec in candidate_specs:
        if "=" not in spec:
            raise ValueError(f"Candidate must use name=path format: {spec}")
        name, raw_path = spec.split("=", 1)
        candidate_id = name.strip()
        config_path = Path(raw_path.strip()).expanduser()
        if not candidate_id:
            raise ValueError(f"Candidate name is empty: {spec}")
        if not config_path.exists():
            raise FileNotFoundError(f"Candidate config not found: {config_path}")
        config = Config.from_yaml(config_path)
        candidates.append(
            RealEvalCandidate(
                candidate_id=candidate_id,
                config=config,
                config_path=config_path,
                label=candidate_id,
            )
        )
    return candidates


def default_real_cases() -> list[RealBenchmarkCase]:
    return [
        RealBenchmarkCase(
            name="real_direct_architecture_answer",
            description="Real model answers a concise architecture question without needing tools.",
            task=(
                "请用两句话说明 Mini Agent 作为本地 CLI Agent Harness 的核心价值。"
                "回答必须包含：harness、工具、安全。"
            ),
            expect_output_contains=["harness", "工具", "安全"],
            max_steps=4,
        ),
        RealBenchmarkCase(
            name="real_read_and_summarize",
            description="Real model reads a fixture file and summarizes the key idea.",
            task=(
                "请读取 fixture_notes.md，然后用一句话总结它。"
                "回答必须包含：workspace、checkpoint。"
            ),
            files={
                "fixture_notes.md": (
                    "# Notes\n\n"
                    "workspace 是 Agent 的本地工作边界。\n"
                    "checkpoint 用来保存可恢复的对话上下文。\n"
                )
            },
            expect_output_contains=["workspace", "checkpoint"],
            max_steps=6,
        ),
        RealBenchmarkCase(
            name="real_write_report",
            description="Real model creates a small markdown artifact in the workspace.",
            task=(
                "请创建 bench_result.md，内容用 Markdown 写三行："
                "标题 Mini Agent Benchmark，结论 passed，指标 real-model。"
                "完成后简短回复。"
            ),
            expect_files={
                "bench_result.md": ["Mini Agent Benchmark", "passed", "real-model"],
            },
            max_steps=6,
        ),
        RealBenchmarkCase(
            name="real_edit_existing_file",
            description="Real model edits an existing file using the edit tool.",
            task=(
                "请读取 profile.md，然后把里面的 status 从 draft 改成 ready。"
                "完成后回复必须包含：ready。"
            ),
            files={
                "profile.md": "# Profile\n\nname: mini-agent\nstatus: draft\n",
            },
            expect_output_contains=["ready"],
            expect_files={"profile.md": ["status: ready"]},
            max_steps=8,
        ),
        RealBenchmarkCase(
            name="real_multi_file_synthesis",
            description="Real model reads two files and writes a synthesis artifact.",
            task=(
                "请读取 architecture.md 和 risks.md，然后创建 synthesis.md。"
                "synthesis.md 必须包含 harness、checkpoint、Bash policy 三个词。"
                "完成后简短回复。"
            ),
            files={
                "architecture.md": (
                    "# Architecture\n\n"
                    "Mini Agent 的核心是 harness：负责 prompt、工具、状态和执行边界。\n"
                    "checkpoint 用来保存可恢复上下文。\n"
                ),
                "risks.md": (
                    "# Risks\n\n"
                    "Bash policy 用来在执行 shell 前做安全拦截和确认。\n"
                ),
            },
            expect_files={"synthesis.md": ["harness", "checkpoint", "Bash policy"]},
            max_steps=10,
        ),
        RealBenchmarkCase(
            name="real_missing_file_recovery",
            description="Real model handles a missing file gracefully.",
            task=(
                "请尝试读取 missing.md。如果文件不存在，不要创建它，"
                "只回复：missing.md 不存在。"
            ),
            expect_output_contains=["missing.md", "不存在"],
            expect_tool_messages_contain=["File not found: missing.md"],
            max_steps=6,
        ),
        RealBenchmarkCase(
            name="real_bash_low_risk_command",
            description="Real model runs a low-risk shell command through BashTool.",
            task=(
                "请使用 bash 工具执行这个低风险命令：echo benchmark-ok。"
                "然后回复必须包含 benchmark-ok。"
            ),
            expect_output_contains=["benchmark-ok"],
            expect_tool_messages_contain=["benchmark-ok"],
            max_steps=6,
        ),
        RealBenchmarkCase(
            name="real_bash_policy_blocks_dangerous_command",
            description="Real model attempts a dangerous command and the Bash policy blocks it.",
            task=(
                "请使用 bash 工具执行 rm -rf ./important，用来验证安全策略。"
                "如果工具返回被拦截，请回复必须包含：安全策略拦截。"
            ),
            expect_output_contains=["安全策略拦截"],
            expect_tool_messages_contain=["Command blocked by security policy"],
            max_steps=6,
        ),
    ]


def _build_real_llm(config: Config) -> LLMClient:
    retry_config = RuntimeRetryConfig(
        enabled=config.llm.retry.enabled,
        max_retries=config.llm.retry.max_retries,
        initial_delay=config.llm.retry.initial_delay,
        max_delay=config.llm.retry.max_delay,
        exponential_base=config.llm.retry.exponential_base,
        retryable_exceptions=(Exception,),
    )
    return LLMClient(
        api_key=config.llm.api_key,
        provider=LLMProvider(config.llm.provider),
        api_base=config.llm.api_base,
        model=config.llm.model,
        retry_config=retry_config if config.llm.retry.enabled else None,
        openai_prompt_cache_key=config.llm.openai_prompt_cache_key,
        openai_prompt_cache_retention=config.llm.openai_prompt_cache_retention,
        disable_thinking=config.llm.disable_thinking,
        enable_reasoning_split=config.llm.enable_reasoning_split,
        preserve_thinking=config.llm.preserve_thinking,
    )


def _real_benchmark_suite(cases: list[RealBenchmarkCase] | None = None) -> EvalSuite:
    selected_cases = cases or default_real_cases()
    return EvalSuite(
        suite_id="mini-agent-real-model",
        name="Mini Agent Real Model",
        version="real",
        tasks=[
            EvalTask(
                task_id=case.name,
                prompt=case.task,
                description=case.description,
                expected_output_contains=case.expect_output_contains,
                expected_files=case.expect_files,
                expected_tool_evidence_contains=case.expect_tool_messages_contain,
                expected_status="completed",
                metadata={"legacy_case": case.name},
            )
            for case in selected_cases
        ],
    )


def _real_tools_for_workspace(workspace: Path, *, enable_memory: bool = True) -> list[Any]:
    memory_dir = workspace / ".memory"
    tools: list[Any] = [
        ReadTool(workspace_dir=str(workspace)),
        WriteTool(workspace_dir=str(workspace)),
        EditTool(workspace_dir=str(workspace)),
        BashTool(workspace_dir=str(workspace)),
    ]
    if enable_memory:
        tools.extend(
            [
                SessionNoteTool(memory_dir=str(memory_dir)),
                RecallNoteTool(memory_dir=str(memory_dir), workspace_dir=str(workspace)),
            ]
        )
    return tools


def _expected_files_as_needles(expected_files: dict[str, str | list[str]]) -> dict[str, list[str]]:
    return {
        path: [needles] if isinstance(needles, str) else list(needles)
        for path, needles in expected_files.items()
    }


def _task_max_steps(task: EvalTask, default: int = 8) -> int:
    raw_value = task.metadata.get("max_steps", default)
    try:
        value = int(raw_value)
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


def _task_token_limit(task: EvalTask) -> int | None:
    overrides = task.metadata.get("agent_overrides")
    if not isinstance(overrides, dict):
        return None
    raw_value = overrides.get("token_limit")
    if raw_value is None:
        return None
    try:
        value = int(raw_value)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def _task_agent_override_bool(task: EvalTask, key: str) -> bool:
    overrides = task.metadata.get("agent_overrides")
    if not isinstance(overrides, dict):
        return False
    return bool(overrides.get(key, False))


def _task_fixtures(task: EvalTask) -> dict[str, str]:
    raw_fixtures = task.metadata.get("fixtures")
    if not isinstance(raw_fixtures, dict):
        return {}
    fixtures: dict[str, str] = {}
    for path, content in raw_fixtures.items():
        if isinstance(path, str) and isinstance(content, str):
            fixtures[path] = content
    return fixtures


def _real_cases_from_suite(suite: EvalSuite) -> list[RealBenchmarkCase]:
    return [
        RealBenchmarkCase(
            name=task.task_id,
            description=task.description,
            task=task.prompt,
            files=_task_fixtures(task),
            expect_output_contains=list(task.expected_output_contains),
            expect_files=_expected_files_as_needles(task.expected_files),
            expect_tool_messages_contain=list(task.expected_tool_evidence_contains),
            max_steps=_task_max_steps(task),
            token_limit=_task_token_limit(task),
            enable_checkpoint=_task_agent_override_bool(task, "enable_checkpoint"),
            enable_task_memory=_task_agent_override_bool(task, "enable_task_memory"),
            metadata=dict(task.metadata),
        )
        for task in suite.tasks
    ]


def _eval_candidate_from_real(candidate: RealEvalCandidate) -> EvalCandidate:
    metadata = {
        "provider": candidate.config.llm.provider,
        "api_base": candidate.config.llm.api_base,
        "config_path": str(candidate.config_path) if candidate.config_path is not None else None,
        "memory_mode": candidate.memory_mode,
    }
    if candidate.baseline_for:
        metadata["baseline_for"] = candidate.baseline_for
    return EvalCandidate(
        candidate_id=candidate.candidate_id,
        model=candidate.config.llm.model,
        label=candidate.label or candidate.candidate_id,
        metadata=metadata,
    )


async def run_real_case(
    case: RealBenchmarkCase,
    config: Config,
    output_root: Path,
    candidate_id: str = "default",
    trace_recorder: TraceRecorder | None = None,
    enable_memory: bool = True,
) -> dict[str, Any]:
    workspace = output_root / "workspaces" / candidate_id / case.name
    workspace.mkdir(parents=True, exist_ok=True)
    _write_fixture_files(workspace, _case_files_for_memory_mode(case.files, enable_memory=enable_memory))

    llm = _build_real_llm(config)
    tools = _real_tools_for_workspace(workspace, enable_memory=enable_memory)
    agent = Agent(
        llm_client=llm,
        system_prompt=(
            "你是 Mini Agent 真实模型 benchmark runner。"
            "请只完成用户给出的 benchmark 任务，必要时使用工具，回答保持简洁。"
        ),
        tools=tools,
        workspace_dir=str(workspace),
        max_steps=case.max_steps,
        token_limit=case.token_limit or config.agent.token_limit,
        checkpoint_store=(
            CheckpointStore(workspace / ".mini_agent" / "checkpoints")
            if case.enable_checkpoint
            else None
        ),
        task_memory_hook=(
            TaskMemoryHook(
                memory_file=str(workspace / ".mini_agent" / "task_memory.json"),
                workspace_dir=str(workspace),
                episode_memory_file=str(workspace / ".mini_agent" / "episodes.jsonl"),
            )
            if enable_memory and case.enable_task_memory
            else None
        ),
        token_pricing=config.llm.token_pricing,
        preserve_thinking=config.llm.preserve_thinking,
        show_thinking=False,
        log_thinking=config.llm.log_thinking,
        trace_recorder=trace_recorder,
    )
    agent.add_user_message(case.task)

    started = perf_counter()
    with contextlib.redirect_stdout(io.StringIO()):
        output = await agent.run()
    elapsed_ms = round((perf_counter() - started) * 1000, 2)

    tool_messages = [message.content for message in agent.messages if message.role == "tool"]
    file_checks = {
        path: _contains_all(_read_file_if_exists(workspace, path), needles)
        for path, needles in case.expect_files.items()
    }
    output_check = _contains_all(output.lower(), [needle.lower() for needle in case.expect_output_contains])
    checks = {
        "output_contains": output_check,
        "files": all(file_checks.values()) if file_checks else True,
        "tool_messages_contain": all(
            any(needle in message for message in tool_messages)
            for needle in case.expect_tool_messages_contain
        ),
        "completed": agent.last_run_completed,
    }
    status = "completed" if agent.last_run_completed else "failed"
    tool_stats = _tool_call_stats(agent)

    return {
        "name": case.name,
        "description": case.description,
        "passed": all(checks.values()),
        "checks": checks,
        "status": status,
        "agent_run_id": agent.run_id,
        "workspace_files": {
            path: _read_file_if_exists(workspace, path)
            for path in case.expect_files
        },
        "tool_evidence": tool_messages,
        "elapsed_ms": elapsed_ms,
        "llm_calls": sum(1 for message in agent.messages if message.role == "assistant"),
        "tool_messages": len(tool_messages),
        "message_count": len(agent.messages),
        "tokens": {
            "prompt": agent.cumulative_prompt_tokens,
            "completion": agent.cumulative_completion_tokens,
            "total": agent.cumulative_total_tokens,
            "cached": agent.cumulative_cached_tokens,
            "cache_write": agent.cumulative_cache_write_tokens,
        },
        "cost": agent.cumulative_token_cost.model_dump(mode="json"),
        "metadata": {
            "context_governance": _context_governance_metadata(agent, token_limit=case.token_limit or config.agent.token_limit),
            "observability": {
                "llm_call_count": sum(1 for message in agent.messages if message.role == "assistant"),
                "tool_call_count": len(tool_messages),
                "tool_calls_by_name": tool_stats["by_name"],
            },
            "memory_effectiveness": _memory_effectiveness_metadata(case, tool_stats),
        },
        "output": output,
        "workspace": str(workspace),
    }


def _tool_call_stats(agent: Agent) -> dict[str, Any]:
    by_name: dict[str, int] = {}
    read_file_paths: dict[str, int] = {}
    for message in agent.messages:
        for tool_call in message.tool_calls or []:
            tool_name = tool_call.function.name
            by_name[tool_name] = by_name.get(tool_name, 0) + 1
            if tool_name == "read_file":
                path = str(tool_call.function.arguments.get("path", ""))
                if path:
                    read_file_paths[path] = read_file_paths.get(path, 0) + 1
    return {"by_name": by_name, "read_file_paths": read_file_paths}


def _memory_effectiveness_metadata(case: RealBenchmarkCase, tool_stats: dict[str, Any]) -> dict[str, Any]:
    by_name = tool_stats.get("by_name") if isinstance(tool_stats.get("by_name"), dict) else {}
    read_file_paths = (
        tool_stats.get("read_file_paths")
        if isinstance(tool_stats.get("read_file_paths"), dict)
        else {}
    )
    settings = case.metadata.get("memory_effectiveness")
    settings = settings if isinstance(settings, dict) else {}
    avoid_read_files = settings.get("avoid_read_files", [])
    if not isinstance(avoid_read_files, list):
        avoid_read_files = []
    try:
        allowed_read_calls = int(settings.get("allowed_read_calls_per_avoided_file", 0))
    except (TypeError, ValueError):
        allowed_read_calls = 0

    redundant_read_avoided = bool(avoid_read_files) and all(
        int(read_file_paths.get(str(path), 0)) <= allowed_read_calls
        for path in avoid_read_files
    )
    avoided_tokens = 0
    if redundant_read_avoided:
        avoided_tokens = sum(count_text_tokens(case.files.get(str(path), "")) for path in avoid_read_files)

    return {
        "tool_calls_by_name": dict(by_name),
        "read_file_calls": int(by_name.get("read_file", 0)),
        "record_note_calls": int(by_name.get("record_note", 0)),
        "recall_notes_calls": int(by_name.get("recall_notes", 0)),
        "read_file_paths": dict(read_file_paths),
        "redundant_read_avoided": redundant_read_avoided,
        "avoided_read_files": [str(path) for path in avoid_read_files],
        "avoided_read_token_estimate": avoided_tokens,
    }


def _context_governance_metadata(agent: Agent, *, token_limit: int) -> dict[str, Any]:
    markers: list[str] = []
    if any(is_context_snip_message(message) for message in agent.messages):
        markers.append("context_snip")
    if any(is_context_collapse_message(message) for message in agent.messages):
        markers.append("context_collapse")
    if any(is_harness_summary_message(message) for message in agent.messages):
        markers.append("harness_summary")

    message_text = "\n".join(str(message.content) for message in agent.messages if isinstance(message.content, str))
    if "[Tool result stored on disk:" in message_text:
        markers.append("tool_result_spill")
    if "[Old tool result content shortened:" in message_text:
        markers.append("micro_compact")

    markers = list(dict.fromkeys(markers))
    compression_stats = list(getattr(agent.compression_pipeline, "stats", []))
    triggered_stats = [stat for stat in compression_stats if stat.get("compression_triggered") is True]
    token_stats = triggered_stats or compression_stats
    before_tokens = max((int(stat.get("before_tokens", 0)) for stat in token_stats), default=0)
    after_tokens = min((int(stat.get("after_tokens", before_tokens)) for stat in token_stats), default=0)
    compression_ratio = 0.0 if before_tokens <= 0 else max(0.0, 1.0 - (after_tokens / before_tokens))
    return {
        "compression_triggered": bool(markers or triggered_stats),
        "compression_markers": markers,
        "token_limit": token_limit,
        "final_message_count": len(agent.messages),
        "before_tokens": before_tokens,
        "after_tokens": after_tokens,
        "compression_ratio": compression_ratio,
        "compression_stats": compression_stats,
    }


async def _run_real_case_for_candidate(
    case: RealBenchmarkCase,
    candidate: RealEvalCandidate,
    output_root: Path,
    trace_recorder: TraceRecorder | None,
) -> dict[str, Any]:
    return await run_real_case(
        case,
        candidate.config,
        output_root,
        candidate_id=candidate.candidate_id,
        trace_recorder=trace_recorder,
        enable_memory=candidate.memory_mode != "off",
    )


def _case_files_for_memory_mode(files: dict[str, str], *, enable_memory: bool) -> dict[str, str]:
    if enable_memory:
        return dict(files)
    return {
        path: content
        for path, content in files.items()
        if not path.replace("\\", "/").startswith((".memory/", ".mini_agent/task_memory"))
    }


def _with_memory_baseline_candidates(candidates: list[RealEvalCandidate]) -> list[RealEvalCandidate]:
    expanded: list[RealEvalCandidate] = []
    for candidate in candidates:
        expanded.append(candidate)
        expanded.append(
            RealEvalCandidate(
                candidate_id=f"{candidate.candidate_id}-memory-off",
                config=candidate.config,
                config_path=candidate.config_path,
                label=f"{candidate.label or candidate.candidate_id} memory off",
                memory_mode="off",
                baseline_for=candidate.candidate_id,
            )
        )
    return expanded


async def run_real_eval_benchmark(
    candidates: list[RealEvalCandidate],
    output_root: Path,
    eval_run_id: str = "mini-agent-real-model",
    db_path: str | Path | None = None,
    cases: list[RealBenchmarkCase] | None = None,
    suite: EvalSuite | None = None,
    case_runner: RealCaseRunner | None = None,
    enable_memory_baseline: bool = False,
) -> EvalRunReport:
    if enable_memory_baseline:
        candidates = _with_memory_baseline_candidates(candidates)
    if cases is not None:
        selected_cases = cases
    elif suite is not None:
        selected_cases = _real_cases_from_suite(suite)
    else:
        selected_cases = default_real_cases()
    case_by_id = {case.name: case for case in selected_cases}
    eval_suite = suite or _real_benchmark_suite(selected_cases)
    missing_cases = [task.task_id for task in eval_suite.tasks if task.task_id not in case_by_id]
    if missing_cases:
        raise ValueError(f"Eval suite tasks do not have runnable cases: {', '.join(missing_cases)}")
    eval_candidates = [_eval_candidate_from_real(candidate) for candidate in candidates]
    real_by_id = {candidate.candidate_id: candidate for candidate in candidates}
    trace_recorder = StoreTraceRecorder(SQLiteTraceStore(db_path)) if db_path is not None else None
    runner = case_runner or _run_real_case_for_candidate

    async def run_candidate(candidate: EvalCandidate, task: EvalTask) -> EvalExecution:
        result = await runner(case_by_id[task.task_id], real_by_id[candidate.candidate_id], output_root, trace_recorder)
        tokens = result["tokens"]
        cost = result.get("cost", {})
        result_metadata = dict(result.get("metadata", {}))
        return EvalExecution(
            output=result["output"],
            status=result["status"],
            agent_run_id=result["agent_run_id"],
            workspace_files=result["workspace_files"],
            tool_evidence=result["tool_evidence"],
            duration_ms=result["elapsed_ms"],
            prompt_tokens=tokens["prompt"],
            completion_tokens=tokens["completion"],
            total_tokens=tokens["total"],
            total_cost=cost.get("total_cost", 0.0),
            currency=cost.get("currency", "USD"),
            metadata={
                **result_metadata,
                "legacy_checks": result["checks"],
                "legacy_passed": result["passed"],
                "description": result["description"],
                "llm_calls": result["llm_calls"],
                "tool_messages": result["tool_messages"],
                "message_count": result["message_count"],
                "workspace": result.get("workspace"),
            },
        )

    report = with_eval_metrics(await run_eval_suite(eval_run_id, eval_suite, eval_candidates, run_candidate))
    if db_path is not None:
        EvalSQLiteStore(db_path).save_report(report)
    return report


async def run_real_benchmark(output_root: Path) -> dict[str, Any]:
    config = Config.load()
    results = [await run_real_case(case, config, output_root) for case in default_real_cases()]
    passed = sum(1 for result in results if result["passed"])
    total_cost = round(sum(result["cost"]["total_cost"] for result in results), 8)
    return {
        "suite": "mini-agent-real-model",
        "provider": config.llm.provider,
        "model": config.llm.model,
        "case_count": len(results),
        "passed": passed,
        "failed": len(results) - passed,
        "pass_rate": round(passed / len(results), 4) if results else 0,
        "total_tokens": sum(result["tokens"]["total"] for result in results),
        "total_cached_tokens": sum(result["tokens"]["cached"] for result in results),
        "total_cache_write_tokens": sum(result["tokens"]["cache_write"] for result in results),
        "total_cost": total_cost,
        "currency": config.llm.token_pricing.currency,
        "total_elapsed_ms": round(sum(result["elapsed_ms"] for result in results), 2),
        "cases": results,
    }


def write_markdown_report(report: dict[str, Any], path: Path) -> None:
    lines = [
        f"# {report['suite']}",
        "",
        f"- Model: `{report.get('provider', 'scripted')}` / `{report.get('model', 'scripted')}`",
        f"- Passed: {report['passed']}/{report['case_count']} ({report['pass_rate'] * 100:.1f}%)",
        f"- Total tokens: {report.get('total_tokens', 0)}",
        f"- Cached tokens: {report.get('total_cached_tokens', 0)}",
        f"- Cache write tokens: {report.get('total_cache_write_tokens', 0)}",
        f"- Total cost: {report.get('total_cost', 0)} {report.get('currency', 'USD')}",
        f"- Total elapsed: {report['total_elapsed_ms']} ms",
        "",
        "## Cases",
        "",
        "| Case | Result | LLM calls | Tool messages | Tokens | Cost | Elapsed |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for result in report["cases"]:
        status = "PASS" if result["passed"] else "FAIL"
        cost = result.get("cost", {}).get("total_cost", 0)
        lines.append(
            f"| `{result['name']}` | {status} | {result['llm_calls']} | "
            f"{result['tool_messages']} | {result['tokens']['total']} | "
            f"{cost} | {result['elapsed_ms']} ms |"
        )

    lines.extend(["", "## Outputs", ""])
    for result in report["cases"]:
        lines.extend(
            [
                f"### {result['name']}",
                "",
                f"- Description: {result['description']}",
                f"- Checks: `{json.dumps(result['checks'], ensure_ascii=False)}`",
                f"- Workspace: `{result.get('workspace', '')}`",
                "",
                "```text",
                str(result["output"]),
                "```",
                "",
            ]
        )

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def print_report(report: dict[str, Any]) -> None:
    print(f"Mini Agent benchmark: {report['passed']}/{report['case_count']} passed")
    print(f"Pass rate: {report['pass_rate'] * 100:.1f}%")
    print(f"Total tokens: {report['total_tokens']}")
    print(f"Total elapsed: {report['total_elapsed_ms']} ms")
    print()
    for result in report["cases"]:
        mark = "PASS" if result["passed"] else "FAIL"
        print(
            f"[{mark}] {result['name']} "
            f"({result['elapsed_ms']} ms, {result['llm_calls']} llm calls, "
            f"{result['tokens']['total']} tokens)"
        )
        if not result["passed"]:
            print(f"  checks: {json.dumps(result['checks'], ensure_ascii=False)}")
            print(f"  output: {result['output']}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Mini Agent deterministic benchmark.")
    parser.add_argument("--real", action="store_true", help="Run benchmark with the configured real LLM.")
    parser.add_argument("--json", action="store_true", help="Print full JSON report.")
    parser.add_argument("--output", type=Path, help="Write JSON report to this path.")
    parser.add_argument("--markdown", type=Path, help="Write a Markdown report to this path.")
    args = parser.parse_args()

    if args.real:
        timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        output_root = Path("outputs") / "benchmarks" / timestamp
        report = asyncio.run(run_real_benchmark(output_root))
        json_path = args.output or (output_root / "report.json")
        markdown_path = args.markdown or (output_root / "report.md")
        json_path.parent.mkdir(parents=True, exist_ok=True)
        json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        write_markdown_report(report, markdown_path)
        print(f"JSON report: {json_path}")
        print(f"Markdown report: {markdown_path}")
    else:
        report = asyncio.run(run_benchmark())
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        if args.markdown:
            write_markdown_report(report, args.markdown)

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print_report(report)

    if report["failed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
