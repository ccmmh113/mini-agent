"""
Mini Agent - Interactive Runtime Example

Usage:
    mini-agent [--workspace DIR] [--task TASK]

Examples:
    mini-agent                              # Use current directory as workspace (interactive mode)
    mini-agent --workspace /path/to/dir     # Use specific workspace directory (interactive mode)
    mini-agent --task "create a file"       # Execute a task non-interactively
"""

import argparse
import asyncio
import hashlib
import platform
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path
from typing import List, Sequence

from prompt_toolkit import PromptSession
from prompt_toolkit.auto_suggest import AutoSuggestFromHistory
from prompt_toolkit.completion import WordCompleter
from prompt_toolkit.history import FileHistory
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.styles import Style

from mini_agent import LLMClient
from mini_agent.core import Agent
from mini_agent.persistence import CheckpointStore
from mini_agent.settings import Config
from mini_agent.memory.markdown_store import MarkdownMemoryStore
from mini_agent.observability import RealTraceExportConsumer, create_real_trace_recorder
from mini_agent.core import (
    CheckpointRuntimeEventConsumer,
    ConsoleRuntimeEventConsumer,
    FinalOutputConsumer,
    TraceRuntimeEventConsumer,
    consume_runtime_events,
    suppress_agent_renderers,
)
from mini_agent.schema import LLMProvider, Message
from mini_agent.core import AgentSessionFactory
from mini_agent.tools import ToolRegistry
from mini_agent.tools.base import Tool
from mini_agent.tools.security import CommandSecurityDecision
from mini_agent.tools.task_memory_tool import (
    EpisodeMemoryStore,
    TaskMemoryHook,
    TaskMemoryStore,
    format_task_memory,
    verify_task_artifacts,
)
from mini_agent.ui.components import Panel, color_text, dim_text, key_label, print_rule as _ui_print_rule
from mini_agent.ui.renderers import LogRenderer, MemoryRenderer, StatsRenderer
from mini_agent.ui.theme import get_theme

def _c():
    colors = get_theme().colors
    assert colors is not None
    return colors


def _panel(title: str, lines: Sequence[str], *, style: str = "info", accent: str | None = None) -> None:
    if accent is not None:
        colors = _c()
        style = {
            colors.success: "success",
            colors.warning: "warning",
            colors.error: "error",
            colors.info: "info",
            colors.accent: "accent",
            colors.primary: "info",
        }.get(accent, style)
    Panel(title, style=style).add_lines(lines).print()


def _color(text: object, value: str) -> str:
    return color_text(text, value)


def _dim(text: object) -> str:
    return dim_text(text)


def _label(text: str, width: int = 16) -> str:
    return key_label(text, width)


def _status_badge(text: str, style: str = "success") -> str:
    if style.startswith("\033["):
        return color_text(text, style)
    return color_text(text, get_theme().style_color(style))


def _print_rule() -> None:
    _ui_print_rule()


def configure_output_encoding() -> None:
    """Keep Windows terminals from crashing on Unicode status output."""

    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            encoding = (getattr(stream, "encoding", None) or "").lower()
            if "utf" in encoding:
                reconfigure(errors="replace")
            else:
                reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def get_log_directory() -> Path:
    """Get the log directory path."""
    return Path.home() / ".mini-agent" / "log"


def show_log_directory(open_file_manager: bool = True) -> None:
    """Show log directory contents and optionally open file manager.

    Args:
        open_file_manager: Whether to open the system file manager
    """
    log_dir = get_log_directory()
    LogRenderer().render_log_directory(log_dir)

    # Open file manager
    if open_file_manager:
        _open_directory_in_file_manager(log_dir)

    print()


def _open_directory_in_file_manager(directory: Path) -> None:
    """Open directory in system file manager (cross-platform)."""
    system = platform.system()

    try:
        if system == "Darwin":
            subprocess.run(["open", str(directory)], check=False)
        elif system == "Windows":
            subprocess.run(["explorer", str(directory)], check=False)
        elif system == "Linux":
            subprocess.run(["xdg-open", str(directory)], check=False)
    except FileNotFoundError:
        print(f"{_c().yellow}Could not open file manager. Please navigate manually.{_c().text}")
    except Exception as e:
        print(f"{_c().yellow}Error opening file manager: {e}{_c().text}")


def read_log_file(filename: str) -> None:
    """Read and display a specific log file.

    Args:
        filename: The log filename to read
    """
    log_dir = get_log_directory()
    log_file = log_dir / filename

    if not log_file.exists() or not log_file.is_file():
        LogRenderer().render_log_file_missing(log_file)
        return

    renderer = LogRenderer()
    renderer.render_log_file_start(log_file)

    try:
        with open(log_file, "r", encoding="utf-8") as f:
            content = f.read()
        renderer.print_content(content)
        renderer.render_log_file_end()
    except Exception as e:
        renderer.render_log_file_error(e)


def print_banner():
    """Print welcome banner with proper alignment"""
    _panel(
        "Mini Agent",
        [
            f"{_c().bold}{_c().primary}本地 Agent Harness · CLI 工作台{_c().text}",
            f"{_dim('输入任务直接执行；输入 /help 查看命令；Esc 可中断正在运行的 Agent。')}",
        ],
        accent=_c().primary,
    )


def print_help():
    """Print help information"""
    _panel(
        "命令",
        [
            f"{_status_badge('/help', _c().success)}              显示帮助",
            f"{_status_badge('/clear', _c().success)}             清空当前会话历史，保留 system prompt",
            f"{_status_badge('/history', _c().success)}           查看当前会话消息数量",
            f"{_status_badge('/resume', _c().success)}            从最新 checkpoint 恢复上下文",
            f"{_status_badge('/task', _c().success)}              查看当前任务记忆与产物校验",
            f"{_status_badge('/memory', _c().success)}            查看长期记忆状态",
            f"{_status_badge('/memory review', _c().success)}     浏览长期记忆文件",
            f"{_status_badge('/memory delete <name>', _c().success)} 删除长期记忆文件",
            f"{_status_badge('/stats', _c().success)}             查看消息、token、cache、成本统计",
            f"{_status_badge('/log', _c().success)}               查看日志目录",
            f"{_status_badge('/log <file>', _c().success)}        读取指定日志",
            f"{_status_badge('/exit', _c().success)}              退出程序，也可用 exit/quit/q",
        ],
        accent=_c().warning,
    )
    _panel(
        "快捷键",
        [
            f"{_status_badge('Esc', _c().primary)}       中断当前 Agent 执行",
            f"{_status_badge('Ctrl+C', _c().primary)}    退出程序",
            f"{_status_badge('Ctrl+U', _c().primary)}    清空当前输入行",
            f"{_status_badge('Ctrl+L', _c().primary)}    清屏",
            f"{_status_badge('Ctrl+J', _c().primary)}    输入换行",
            f"{_status_badge('Tab', _c().primary)}       命令补全",
            f"{_status_badge('↑/↓', _c().primary)}       浏览历史输入",
            f"{_status_badge('→', _c().primary)}         接受自动建议",
        ],
        accent=_c().primary,
    )


def print_session_info(agent: Agent, workspace_dir: Path, model: str):
    """Print session information with proper alignment"""
    StatsRenderer().render_session_info(agent, workspace_dir, model)


def print_stats(agent: Agent, session_start: datetime):
    """Print session statistics"""
    StatsRenderer().render_stats(agent, session_start)


def print_current_task(workspace_dir: Path) -> None:
    """Print the active structured task memory."""

    memory_file = workspace_dir / ".mini_agent" / "task_memory.json"
    store = TaskMemoryStore(str(memory_file))
    data = store.load()
    artifact_verification = verify_task_artifacts(data, workspace_dir)
    memory_renderer = MemoryRenderer()
    memory_renderer.render_task_header(memory_file)
    print(format_task_memory(data, artifact_verification=artifact_verification))
    if artifact_verification["total"]:
        memory_renderer.render_artifact_verification(artifact_verification)


def print_memory_status(workspace_dir: Path) -> None:
    """Print lightweight long-term memory status."""

    memory_dir = workspace_dir / ".memory"
    episode_file = workspace_dir / ".mini_agent" / "episodes.jsonl"
    memories = MarkdownMemoryStore(memory_dir).load()
    episodes = EpisodeMemoryStore(str(episode_file)).load().get("episodes", [])

    MemoryRenderer().render_memory_status(workspace_dir=workspace_dir, memories=memories, episodes=episodes)


def build_memory_review_rows(workspace_dir: Path, limit: int = 20) -> list[dict[str, object]]:
    """Build read-only lightweight memory review rows for CLI display."""

    rows: list[dict[str, object]] = []
    for memory in MarkdownMemoryStore(workspace_dir / ".memory").search(limit=limit):
        rows.append(
            {
                "name": memory.name,
                "type": memory.type,
                "description": memory.description,
                "created_at": memory.created_at,
                "updated_at": memory.updated_at,
                "path": str(memory.path),
                "content": memory.content,
            }
        )
    return rows


def print_memory_review(workspace_dir: Path, limit: int = 20) -> None:
    """Print lightweight long-term memory documents."""

    rows = build_memory_review_rows(workspace_dir, limit=limit)
    MemoryRenderer().render_memory_review(rows)


def delete_memory(workspace_dir: Path, memory_id: str) -> None:
    """Delete a lightweight long-term memory document by file stem."""

    deleted = MarkdownMemoryStore(workspace_dir / ".memory").delete(memory_id)
    MemoryRenderer().render_delete_memory(memory_id, deleted)


def print_resume_checkpoint_summary(summary: str) -> None:
    """Print the latest checkpoint summary."""
    _panel("Checkpoint", [_dim(line) for line in summary.splitlines()], accent=_c().warning)


def print_checkpoint_validation(issues: list[str]) -> None:
    """Print checkpoint validation warnings."""
    if not issues:
        _panel("Checkpoint 校验", [f"{_label('状态')} {_status_badge('通过', _c().success)}"], accent=_c().success)
        return
    _panel("Checkpoint 校验", [_dim(f"- {issue}") for issue in issues], accent=_c().warning)


def _agent_tool_schemas(agent: Agent) -> dict[str, object]:
    return {name: tool.parameters for name, tool in agent.tools.items()}


def _restore_context_message(mode: str, issues: list[object]) -> Message:
    lines = [
        "Checkpoint restore state:",
        f"- mode: {mode}",
        "- Treat checkpoint messages as restored context, but prefer the latest user request.",
    ]
    for issue in issues[:10]:
        category = getattr(issue, "category", "unknown")
        path = getattr(issue, "path", None)
        message = getattr(issue, "message", "")
        location = f" path={path}" if path else ""
        lines.append(f"- issue: {category}{location} {message}".strip())
    return Message(role="system", content="\n".join(lines))


def _with_restore_context(messages: list[Message], context_message: Message) -> list[Message]:
    if messages and messages[0].role == "system":
        return [messages[0], context_message, *messages[1:]]
    return [context_message, *messages]


def print_checkpoint_message_stats(total: int, valid: int, dropped: int) -> None:
    """Print checkpoint message validation statistics."""
    _panel(
        "Checkpoint 消息",
        [f"{_label('total')} {total}", f"{_label('valid')} {valid}", f"{_label('dropped')} {dropped}"],
        accent=_c().primary,
    )
    if dropped > 0:
        print(f"{_c().yellow}⚠️  部分非法消息会在恢复时丢弃{_c().text}")


def try_restore_checkpoint(agent: Agent, checkpoint_store: CheckpointStore, workspace_dir: Path) -> bool:
    """Restore latest checkpoint into the current agent if validation passes."""
    validation = checkpoint_store.validate_messages()
    print_checkpoint_message_stats(
        validation["total"],
        validation["valid"],
        validation["dropped"],
    )
    restore_status = checkpoint_store.evaluate_restore(
        workspace_dir=workspace_dir,
        current_tools=_agent_tool_schemas(agent),
    )
    print_checkpoint_validation([issue.message for issue in restore_status.issues])
    if restore_status.mode == "restore_rejected":
        return False
    if restore_status.mode == "dirty_resume":
        _panel(
            "Checkpoint 漂移",
            [
                f"{_label('模式')} dirty_resume",
                *[
                    _dim(f"- {issue.category}: {issue.path or '-'} {issue.message}")
                    for issue in restore_status.issues[:8]
                ],
            ],
            accent=_c().warning,
        )
    elif restore_status.mode == "conversation_only_resume":
        _panel(
            "Checkpoint 恢复",
            [
                f"{_label('模式')} conversation_only_resume",
                _dim("该 checkpoint 不是完成 tool_result/completed 后的一致点，只恢复对话上下文。"),
            ],
            accent=_c().warning,
        )

    task_memory_file = workspace_dir / ".mini_agent" / "task_memory.json"
    artifact_verification = verify_task_artifacts(TaskMemoryStore(str(task_memory_file)).load(), workspace_dir)
    drift_count = (
        artifact_verification["changed"]
        + artifact_verification["missing"]
        + artifact_verification["outside_workspace"]
    )
    if drift_count:
        _panel(
            "工作记忆漂移",
            [
                f"{_label('changed')} {artifact_verification['changed']}",
                f"{_label('missing')} {artifact_verification['missing']}",
                f"{_label('outside')} {artifact_verification['outside_workspace']}",
                _dim("恢复会继续；记录的 hash 用于审计，不代表当前文件状态。"),
            ],
            accent=_c().warning,
        )

    restored_messages = validation["valid_messages"]
    if not restored_messages:
        _panel("Checkpoint", ["最新 checkpoint 无法恢复。"], accent=_c().warning)
        return False

    agent.restore_messages(
        _with_restore_context(
            restored_messages,
            _restore_context_message(restore_status.mode, restore_status.issues),
        )
    )
    restore_summary = checkpoint_store.get_restore_status()
    lines = [f"{_label('状态')} {_status_badge('已恢复最新 checkpoint', _c().success)}"]
    lines.append(f"{_label('恢复模式')} {restore_status.mode}")
    if restore_summary:
        lines.append(_dim(restore_summary))
    _panel("Checkpoint", lines, accent=_c().success)
    return True


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse command line arguments

    Returns:
        Parsed arguments
    """
    parser = argparse.ArgumentParser(
        description="Mini Agent - AI assistant with file tools and MCP support",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  mini-agent                              # Use current directory as workspace
  mini-agent --workspace /path/to/dir     # Use specific workspace directory
  mini-agent log                          # Show log directory and recent files
  mini-agent log agent_run_xxx.log        # Read a specific log file
  mini-agent eval run --db evals.sqlite3  # Run deterministic eval and persist results
  mini-agent eval run --real --candidate gpt=./configs/gpt.yaml --db evals.sqlite3
  mini-agent eval run --real --suite eval_suites/capability/comprehensive_agent_suite.yaml --candidate gpt=./configs/gpt.yaml
  mini-agent eval export-trace --db .mini_agent/traces.sqlite3 --output eval_suites/regression/from_trace.yaml
  mini-agent eval report --db evals.sqlite3
        """,
    )
    parser.add_argument(
        "--config",
        type=str,
        default=None,
        help="Model config path (default: MINI_AGENT_CONFIG or configs/deepseek.yaml)",
    )
    parser.add_argument(
        "--workspace",
        "-w",
        type=str,
        default=None,
        help="Workspace directory (default: current directory)",
    )
    parser.add_argument(
        "--task",
        "-t",
        type=str,
        default=None,
        help="Execute a task non-interactively and exit",
    )
    parser.add_argument(
        "--version",
        "-v",
        action="version",
        version="mini-agent 0.1.0",
    )

    # Subcommands
    subparsers = parser.add_subparsers(dest="command", help="Available commands")

    # log subcommand
    log_parser = subparsers.add_parser("log", help="Show log directory or read log files")
    log_parser.add_argument(
        "filename",
        nargs="?",
        default=None,
        help="Log filename to read (optional, shows directory if omitted)",
    )

    # eval subcommand group
    eval_parser = subparsers.add_parser("eval", help="Run and report local evaluations")
    eval_subparsers = eval_parser.add_subparsers(dest="eval_command", required=True)

    eval_run_parser = eval_subparsers.add_parser("run", help="Run deterministic benchmark evaluation")
    eval_run_parser.add_argument(
        "--db",
        type=str,
        default="evals.sqlite3",
        help="SQLite database path for eval and trace records",
    )
    eval_run_parser.add_argument(
        "--real",
        action="store_true",
        help="Run the real-model benchmark suite instead of the deterministic harness suite",
    )
    eval_run_parser.add_argument(
        "--candidate",
        action="append",
        default=[],
        help="Real-model candidate in name=config.yaml format. Repeat for GPT, DeepSeek, Claude, etc.",
    )
    eval_run_parser.add_argument(
        "--output-root",
        type=str,
        default=None,
        help="Directory for real-model benchmark workspaces and artifacts",
    )
    eval_run_parser.add_argument(
        "--suite",
        type=str,
        default=None,
        help="YAML eval suite path. Without --real, the suite must define metadata.fake scripted harness tasks.",
    )
    eval_run_parser.add_argument(
        "--memory-baseline",
        action="store_true",
        help="For real evals, also run each candidate with memory tools disabled for A/B memory metrics.",
    )

    eval_report_parser = eval_subparsers.add_parser("report", help="Print the latest evaluation report")
    eval_report_parser.add_argument(
        "--db",
        type=str,
        default="evals.sqlite3",
        help="SQLite database path containing evaluation records",
    )

    eval_export_trace_parser = eval_subparsers.add_parser("export-trace", help="Export trace runs to a YAML eval suite")
    eval_export_trace_parser.add_argument(
        "--db",
        type=str,
        default=".mini_agent/traces.sqlite3",
        help="SQLite trace database path",
    )
    eval_export_trace_parser.add_argument(
        "--output",
        type=str,
        required=True,
        help="YAML suite output path",
    )
    eval_export_trace_parser.add_argument(
        "--run-id",
        action="append",
        default=[],
        help="Trace run id to export. Repeat to export selected runs.",
    )

    return parser.parse_args(argv)


def handle_eval_command(args: argparse.Namespace) -> int:
    """Handle eval subcommands."""

    db_path = Path(args.db).expanduser().absolute()
    if args.eval_command == "run":
        suite = None
        if args.suite:
            from mini_agent.evals import load_eval_suite_yaml

            suite = load_eval_suite_yaml(args.suite)
        if args.real:
            from benchmarks.agent_benchmark import RealEvalCandidate, load_real_eval_candidates, run_real_eval_benchmark

            candidates = load_real_eval_candidates(args.candidate)
            if not candidates:
                config_path = Config.get_default_config_path()
                candidates = [
                    RealEvalCandidate(
                        candidate_id="default",
                        config=Config.load(),
                        config_path=config_path,
                        label="default",
                    )
                ]
            output_root = (
                Path(args.output_root).expanduser().absolute()
                if args.output_root
                else Path("outputs") / "evals" / datetime.now().strftime("%Y%m%d-%H%M%S")
            )
            report = asyncio.run(
                run_real_eval_benchmark(
                    candidates,
                    output_root=output_root,
                    db_path=db_path,
                    suite=suite,
                    enable_memory_baseline=args.memory_baseline,
                )
            )
        else:
            from benchmarks.agent_benchmark import run_eval_benchmark

            try:
                report = asyncio.run(run_eval_benchmark(db_path=db_path, suite=suite))
            except ValueError as exc:
                _panel(
                    "Eval Run",
                    [
                        f"{_label('suite')} {args.suite or 'built-in harness'}",
                        f"{_label('status')} {exc}",
                    ],
                    accent=_c().error,
                )
                return 2
        _panel(
            "Eval Run",
            [
                f"{_label('eval_run_id')} {report.eval_run_id}",
                f"{_label('suite')} {report.suite.suite_key}",
                f"{_label('candidates')} {len(report.candidates)}",
                f"{_label('passed')} {report.case_count - report.failed}/{report.case_count}",
                f"{_label('pass rate')} {report.pass_rate * 100:.2f}%",
                f"{_label('database')} {db_path}",
            ],
            accent=_c().success if report.failed == 0 else _c().warning,
        )
        return 0 if report.failed == 0 else 1

    if args.eval_command == "report":
        from mini_agent.evals import EvalSQLiteStore, format_eval_report

        report = EvalSQLiteStore(db_path).load_latest_report()
        if report is None:
            _panel(
                "Eval Report",
                [f"{_label('database')} {db_path}", f"{_label('status')} no eval runs found"],
                accent=_c().warning,
            )
            return 0
        print(format_eval_report(report))
        return 0

    if args.eval_command == "export-trace":
        from mini_agent.evals import export_trace_eval_suite

        output_path = Path(args.output).expanduser().absolute()
        try:
            exported = export_trace_eval_suite(
                db_path=db_path,
                output_path=output_path,
                run_ids=args.run_id or None,
            )
        except ValueError as exc:
            _panel(
                "Eval Trace Export",
                [f"{_label('database')} {db_path}", f"{_label('status')} {exc}"],
                accent=_c().error,
            )
            return 1
        _panel(
            "Eval Trace Export",
            [
                f"{_label('database')} {db_path}",
                f"{_label('output')} {output_path}",
                f"{_label('tasks')} {exported}",
            ],
            accent=_c().success,
        )
        return 0

    _panel("Eval", [f"{_label('unknown')} {args.eval_command}"], accent=_c().error)
    return 2


def notify_tool_status(level: str, message: str) -> None:
    """Render tool registry status messages for the CLI."""

    if level == "success":
        print(f"{_c().green}✓ {message}{_c().text}")
    elif level == "warning":
        print(f"{_c().yellow}⚠ {message}{_c().text}")
    elif level == "detail":
        print(f"{_c().muted}  {message}{_c().text}")
    else:
        print(f"{_c().primary}{message}{_c().text}")


async def initialize_base_tools(config: Config):
    """Initialize base tools (independent of workspace)

    These tools are loaded from package configuration and don't depend on workspace.
    Note: File tools are now workspace-dependent and initialized in add_workspace_tools()

    Args:
        config: Configuration object

    Returns:
        Tuple of (list of tools, skill loader if skills enabled)
    """

    result = await ToolRegistry(config, notify_tool_status).build_base_tools()
    print()  # Empty line separator
    return result.tools, result.skill_loader


def add_workspace_tools(tools: List[Tool], config: Config, workspace_dir: Path, llm_client: LLMClient):
    """Add workspace-dependent tools

    These tools need to know the workspace directory.

    Args:
        tools: Existing tools list to add to
        config: Configuration object
        workspace_dir: Workspace directory path
    """
    ToolRegistry(config, notify_tool_status).add_workspace_tools(tools, workspace_dir, llm_client=llm_client)


async def _quiet_cleanup():
    """Clean up runtime resources, suppressing noisy async teardown tracebacks."""
    # Silence the asyncgen finalization noise that anyio/mcp emits when
    # stdio_client's task group is torn down across tasks.  The handler is
    # intentionally NOT restored: asyncgen finalization happens during
    # asyncio.run() shutdown (after run_agent returns), so restoring the
    # handler here would still let the noise through.  Since this runs
    # right before process exit, swallowing late exceptions is safe.
    loop = asyncio.get_event_loop()
    loop.set_exception_handler(lambda _loop, _ctx: None)
    try:
        from mini_agent.tools.bash_tool import BackgroundShellManager

        await BackgroundShellManager.terminate_all()
    except Exception:
        pass
    try:
        from mini_agent.tools.mcp_loader import cleanup_mcp_connections

        await cleanup_mcp_connections()
    except Exception:
        pass


async def run_agent(workspace_dir: Path, task: str = None, config_path: str | Path | None = None):
    """Run Agent in interactive or non-interactive mode.

    Args:
        workspace_dir: Workspace directory path
        task: If provided, execute this task and exit (non-interactive mode)
    """
    session_start = datetime.now()

    # 1. Load configuration from package directory
    config_path = Path(config_path).expanduser() if config_path else Config.get_default_config_path()

    if not config_path.exists():
        user_config_dir = Path.home() / ".mini-agent" / "config"
        _panel(
            "配置文件缺失",
            [
                f"{_label('搜索路径')} mini_agent/config/config.yaml",
                f"{_label('')} ~/.mini-agent/config/config.yaml",
                f"{_label('')} <package>/config/config.yaml",
                "",
                f"{_label('手动创建')} {user_config_dir / 'config.yaml'}",
                _dim("字段示例请参考 README_CN.md，然后填入 API Key 与模型配置。"),
            ],
            accent=_c().error,
        )
        return

    try:
        config = Config.from_yaml(config_path)
    except FileNotFoundError:
        _panel("配置错误", [f"{_label('未找到')} {config_path}"], accent=_c().error)
        return
    except ValueError as e:
        _panel("配置错误", [f"{_label('错误')} {e}", _dim("请检查 YAML 格式与字段。")], accent=_c().error)
        return
    except Exception as e:
        _panel("配置错误", [f"{_label('加载失败')} {e}"], accent=_c().error)
        return

    # 2. Initialize LLM client
    from mini_agent.utils.retry import RetryConfig as RetryConfigBase

    # Convert configuration format
    retry_config = RetryConfigBase(
        enabled=config.llm.retry.enabled,
        max_retries=config.llm.retry.max_retries,
        initial_delay=config.llm.retry.initial_delay,
        max_delay=config.llm.retry.max_delay,
        exponential_base=config.llm.retry.exponential_base,
        retryable_exceptions=(Exception,),
    )

    # Create retry callback function to display retry information in terminal
    def on_retry(exception: Exception, attempt: int):
        """Retry callback function to display retry information"""
        next_delay = retry_config.calculate_delay(attempt - 1)
        _panel(
            "LLM 重试",
            [
                f"{_label('第几次')} {attempt}",
                f"{_label('错误')} {exception}",
                f"{_label('等待')} {next_delay:.1f}s 后进入第 {attempt + 1} 次尝试",
            ],
            accent=_c().warning,
        )

    # Convert provider string to LLMProvider enum
    provider = LLMProvider.ANTHROPIC if config.llm.provider.lower() == "anthropic" else LLMProvider.OPENAI
    openai_prompt_cache_key = config.llm.openai_prompt_cache_key
    openai_prompt_cache_retention = config.llm.openai_prompt_cache_retention
    if provider == LLMProvider.OPENAI:
        if not openai_prompt_cache_key:
            workspace_digest = hashlib.sha256(str(workspace_dir.resolve()).encode("utf-8")).hexdigest()[:16]
            openai_prompt_cache_key = f"mini-agent:{config.llm.model}:{workspace_digest}"
        if not openai_prompt_cache_retention:
            openai_prompt_cache_retention = "24h"

    llm_client = LLMClient(
        api_key=config.llm.api_key,
        provider=provider,
        api_base=config.llm.api_base,
        model=config.llm.model,
        retry_config=retry_config if config.llm.retry.enabled else None,
        openai_prompt_cache_key=openai_prompt_cache_key,
        openai_prompt_cache_retention=openai_prompt_cache_retention,
        disable_thinking=config.llm.disable_thinking,
        enable_reasoning_split=config.llm.enable_reasoning_split,
        preserve_thinking=config.llm.preserve_thinking,
    )
    if provider == LLMProvider.OPENAI:
        _panel(
            "OpenAI Prompt Cache",
            [
                f"{_label('状态')} {_status_badge('已启用', _c().success)}",
                f"{_label('key')} {openai_prompt_cache_key}",
                f"{_label('retention')} {openai_prompt_cache_retention}",
            ],
            accent=_c().success,
        )

    # Set retry callback
    if config.llm.retry.enabled:
        llm_client.retry_callback = on_retry
        print(f"{_c().green}✓ LLM retry enabled: max {config.llm.retry.max_retries} retries{_c().text}")

    # 3. Initialize base tools (independent of workspace)
    tools, skill_loader = await initialize_base_tools(config)

    # 4.5 Create task memory hook for automatic recording (independent of model tool calls)
    task_memory_hook = None
    task_memory_resume_accepted = False
    checkpoint_store = CheckpointStore(workspace_dir / ".mini_agent" / "checkpoints")
    if config.tools.enable_task_memory:
        task_memory_file = workspace_dir / ".mini_agent" / "task_memory.json"
        episode_memory_file = workspace_dir / ".mini_agent" / "episodes.jsonl"
        task_memory_hook = TaskMemoryHook(
            memory_file=str(task_memory_file),
            workspace_dir=str(workspace_dir),
            episode_memory_file=str(episode_memory_file),
            auto_start=True,
            auto_finish=True,
        )
        # Show resume info on startup if an active task exists
        resume_summary = task_memory_hook.get_resume_summary()
        if resume_summary and not task:
            _panel(
                "上次任务记忆",
                [_dim(line) for line in resume_summary.splitlines()],
                accent=_c().warning,
            )
            answer = (await asyncio.to_thread(input, "是否恢复任务记忆？[y/N]: ")).strip().lower()
            if answer in {"y", "yes"}:
                task_memory_resume_accepted = True
            else:
                task_memory_hook.abandon_task(reason="User declined active task memory resume on startup")

    confirmation_prompt_active = threading.Event()

    async def confirm_bash_tool_call(
        tool_name: str,
        arguments: dict,
        decision: CommandSecurityDecision,
    ) -> bool:
        """Ask the user to approve a medium-risk bash command."""

        command = str(arguments.get("command", ""))
        run_in_background = bool(arguments.get("run_in_background", False))

        _panel(
            "Bash 执行确认",
            [
                f"{_label('工具')} {tool_name}",
                f"{_label('命令')} {command}",
                f"{_label('后台运行')} {run_in_background}",
                f"{_label('风险等级')} {decision.risk_level}",
                f"{_label('命中规则')} {', '.join(decision.matched_rules) or 'none'}",
            ],
            accent=_c().warning,
        )

        confirmation_prompt_active.set()
        try:
            answer = await asyncio.to_thread(input, "允许执行这条命令？[y/N]: ")
        finally:
            confirmation_prompt_active.clear()

        return answer.strip().lower() in {"y", "yes"}

    # 5. Load System Prompt (with priority search)
    system_prompt_path = Config.find_config_file(config.agent.system_prompt_path)
    if system_prompt_path and system_prompt_path.exists():
        core_system_prompt = system_prompt_path.read_text(encoding="utf-8")
        system_prompt = core_system_prompt
        print(f"{_c().green}✓ System prompt loaded: {system_prompt_path}{_c().text}")
    else:
        core_system_prompt = "You are Mini-Agent, an intelligent assistant that can help users complete various tasks."
        system_prompt = core_system_prompt
        print(f"{_c().yellow}⚠ System prompt not found, using default{_c().text}")

    if skill_loader and getattr(skill_loader, "loaded_skills", None):
        print(f"{_c().green}✓ Added {len(skill_loader.loaded_skills)} skills metadata to system prompt{_c().text}")
    if MarkdownMemoryStore(workspace_dir / ".memory").load():
        print(f"{_c().green}✓ Added long-term memory layer to system prompt{_c().text}")

    # 7. Create Agent
    runtime_session = AgentSessionFactory(
        config=config,
        llm_client=llm_client,
        base_tools=tools,
        core_system_prompt=core_system_prompt,
        skill_loader=skill_loader,
        tool_status_callback=notify_tool_status,
    ).create(
        workspace_dir=workspace_dir,
        tool_confirmation_callback=(
            confirm_bash_tool_call if config.tools.enable_bash_confirmation and not task else None
        ),
        task_memory_hook=task_memory_hook,
        checkpoint_store=checkpoint_store,
        trace_recorder=create_real_trace_recorder(workspace_dir, source="cli"),
    )
    agent = runtime_session.agent

    if not task:
        checkpoint_summary = checkpoint_store.get_resume_summary()
        if checkpoint_summary:
            print_resume_checkpoint_summary(checkpoint_summary)
            answer = (await asyncio.to_thread(input, "是否恢复最新 checkpoint？[y/N]: ")).strip().lower()
            if answer in {"y", "yes"}:
                try_restore_checkpoint(agent, checkpoint_store, workspace_dir)
            elif task_memory_hook is not None and not task_memory_resume_accepted:
                task_memory_hook.abandon_task(reason="User declined checkpoint resume on startup")

    # 8. Display welcome information
    if not task:
        print_banner()
        print_session_info(agent, workspace_dir, config.llm.model)

    # 8.5 Non-interactive mode: execute task and exit
    if task:
        _panel("任务执行", [f"{_label('模式')} 非交互", f"{_label('状态')} Agent 开始执行"], accent=_c().info)
        agent.add_user_message(task)
        try:
            await consume_agent_stream(agent)
        except Exception as e:
            _panel("执行错误", [f"{_label('错误')} {e}"], accent=_c().error)
        finally:
            print_stats(agent, session_start)

        # Cleanup MCP connections
        await _quiet_cleanup()
        return

    # 9. Setup prompt_toolkit session
    # Command completer
    command_completer = WordCompleter(
        [
            "/help",
            "/clear",
            "/history",
            "/resume",
            "/task",
            "/memory",
            "/memory review",
            "/memory delete",
            "/stats",
            "/log",
            "/exit",
            "/quit",
            "/q",
        ],
        ignore_case=True,
        sentence=True,
    )

    # Custom style for prompt
    prompt_style = Style.from_dict(
        {
            "prompt": "#00d7ff bold",
            "separator": "#666666",
            "hint": "#888888",
        }
    )

    # Custom key bindings
    kb = KeyBindings()

    @kb.add("c-u")  # Ctrl+U: Clear current line
    def _(event):
        """Clear the current input line"""
        event.current_buffer.reset()

    @kb.add("c-l")  # Ctrl+L: Clear screen (optional bonus)
    def _(event):
        """Clear the screen"""
        event.app.renderer.clear()

    @kb.add("c-j")  # Ctrl+J (对应 Ctrl+Enter)
    def _(event):
        """Insert a newline"""
        event.current_buffer.insert_text("\n")

    # Create prompt session with history and auto-suggest
    # Use FileHistory for persistent history across sessions (stored in user's home directory)
    history_file = Path.home() / ".mini-agent" / ".history"
    history_file.parent.mkdir(parents=True, exist_ok=True)
    session = PromptSession(
        history=FileHistory(str(history_file)),
        auto_suggest=AutoSuggestFromHistory(),
        completer=command_completer,
        style=prompt_style,
        key_bindings=kb,
    )

    # 10. Interactive loop
    while True:
        try:
            # Get user input using prompt_toolkit
            user_input = await session.prompt_async(
                [
                    ("class:prompt", "你"),
                    ("", " › "),
                ],
                multiline=False,
                enable_history_search=True,
            )
            user_input = user_input.strip()

            if not user_input:
                continue

            # Handle commands
            if user_input.startswith("/"):
                command = user_input.lower()

                if command in ["/exit", "/quit", "/q"]:
                    _panel("退出", ["会话结束，下面是本次统计。"], accent=_c().warning)
                    print_stats(agent, session_start)
                    break

                elif command == "/help":
                    print_help()
                    continue

                elif command == "/clear":
                    # Clear message history but keep system prompt
                    old_count = len(agent.messages)
                    agent.messages = [agent.messages[0]]  # Keep only system message
                    _panel(
                        "清空会话",
                        [
                            f"{_label('已清理')} {old_count - 1} 条消息",
                            f"{_label('保留')} system prompt",
                        ],
                        accent=_c().success,
                    )
                    continue

                elif command == "/history":
                    _panel(
                        "历史消息",
                        [f"{_label('当前数量')} {len(agent.messages)} 条"],
                        accent=_c().primary,
                    )
                    continue

                elif command == "/resume":
                    summary = checkpoint_store.get_resume_summary()
                    if not summary:
                        _panel("Checkpoint", ["当前没有可恢复的 checkpoint。"], accent=_c().warning)
                        continue
                    print_resume_checkpoint_summary(summary)
                    try_restore_checkpoint(agent, checkpoint_store, workspace_dir)
                    continue

                elif command == "/task":
                    print_current_task(workspace_dir)
                    continue

                elif command == "/memory":
                    print_memory_status(workspace_dir)
                    continue

                elif command == "/memory review":
                    print_memory_review(workspace_dir)
                    continue

                elif command.startswith("/memory delete "):
                    memory_id = user_input.split(maxsplit=2)[2].strip()
                    delete_memory(workspace_dir, memory_id)
                    continue

                elif command == "/stats":
                    print_stats(agent, session_start)
                    continue

                elif command == "/log" or command.startswith("/log "):
                    # Parse /log command
                    parts = user_input.split(maxsplit=1)
                    if len(parts) == 1:
                        # /log - show log directory
                        show_log_directory(open_file_manager=True)
                    else:
                        # /log <filename> - read specific log file
                        filename = parts[1].strip("\"'")
                        read_log_file(filename)
                    continue

                else:
                    _panel(
                        "未知命令",
                        [f"{_label('输入')} {user_input}", _dim("输入 /help 查看可用命令。")],
                        accent=_c().error,
                    )
                    continue

            # Normal conversation - exit check
            if user_input.lower() in ["exit", "quit", "q"]:
                _panel("退出", ["会话结束，下面是本次统计。"], accent=_c().warning)
                print_stats(agent, session_start)
                break

            # Run Agent with Esc cancellation support
            print(f"\n{_c().info}Agent{_c().text} {_c().muted}› 正在思考，按 Esc 可中断{_c().text}\n")
            message_checkpoint = len(agent.messages)
            agent.add_user_message(user_input)

            # Create cancellation event
            cancel_event = asyncio.Event()
            agent.cancel_event = cancel_event

            # Esc key listener thread
            esc_listener_stop = threading.Event()
            esc_cancelled = [False]  # Mutable container for thread access

            def esc_key_listener():
                """Listen for Esc key in a separate thread."""
                if platform.system() == "Windows":
                    try:
                        import msvcrt

                        while not esc_listener_stop.is_set():
                            if confirmation_prompt_active.is_set():
                                esc_listener_stop.wait(0.05)
                                continue
                            if msvcrt.kbhit():
                                char = msvcrt.getch()
                                if char == b"\x1b":  # Esc
                                    print(f"\n{_c().warning}⏹ 已收到 Esc，正在中断...{_c().text}")
                                    esc_cancelled[0] = True
                                    cancel_event.set()
                                    break
                            esc_listener_stop.wait(0.05)
                    except Exception:
                        pass
                    return

                # Unix/macOS
                try:
                    import select
                    import termios
                    import tty

                    fd = sys.stdin.fileno()
                    old_settings = termios.tcgetattr(fd)

                    try:
                        tty.setcbreak(fd)
                        while not esc_listener_stop.is_set():
                            if confirmation_prompt_active.is_set():
                                esc_listener_stop.wait(0.05)
                                continue
                            rlist, _, _ = select.select([sys.stdin], [], [], 0.05)
                            if rlist:
                                char = sys.stdin.read(1)
                                if char == "\x1b":  # Esc
                                    print(f"\n{_c().warning}⏹ 已收到 Esc，正在中断...{_c().text}")
                                    esc_cancelled[0] = True
                                    cancel_event.set()
                                    break
                    finally:
                        termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)
                except Exception:
                    pass

            # Start Esc listener thread
            esc_thread = threading.Thread(target=esc_key_listener, daemon=True)
            esc_thread.start()

            # Run agent with periodic cancellation check
            try:
                agent_task = asyncio.create_task(consume_agent_stream(agent))

                # Poll for cancellation while agent runs
                while not agent_task.done():
                    if esc_cancelled[0]:
                        cancel_event.set()
                    await asyncio.sleep(0.1)

                # Get result
                agent_task.result()
                if not agent.last_run_completed:
                    agent.truncate_messages(message_checkpoint)
                    print(f"{_c().muted}   已回滚未完成轮次；下一轮会从上一个完整上下文继续。{_c().text}")

            except asyncio.CancelledError:
                _panel("执行中断", ["Agent 执行已取消。"], accent=_c().warning)
                agent.truncate_messages(message_checkpoint)
            finally:
                agent.cancel_event = None
                esc_listener_stop.set()
                esc_thread.join(timeout=0.2)

            # Visual separation
            print()
            _print_rule()
            print()

        except KeyboardInterrupt:
            _panel("退出", ["收到 Ctrl+C，正在结束会话。"], accent=_c().warning)
            print_stats(agent, session_start)
            break

        except Exception as e:
            _panel("运行错误", [f"{_label('错误')} {e}"], accent=_c().error)
            _print_rule()

    # 11. Cleanup MCP connections
    await _quiet_cleanup()


async def consume_agent_stream(agent: Agent) -> str:
    """Run an Agent through the shared runtime event consumer path."""

    renderer = agent.renderer
    suppress_agent_renderers(agent)
    consumer = FinalOutputConsumer()
    await consume_runtime_events(
        agent.run_stream(),
        [
            TraceRuntimeEventConsumer(agent.trace_recorder),
            CheckpointRuntimeEventConsumer(agent.checkpoint_store),
            RealTraceExportConsumer(workspace_dir=agent.workspace_dir, source="cli"),
            consumer,
            ConsoleRuntimeEventConsumer(renderer),
        ],
    )
    return consumer.final_output


def main():
    """Main entry point for CLI"""
    configure_output_encoding()

    # Parse command line arguments
    args = parse_args()

    # Handle log subcommand
    if args.command == "log":
        if args.filename:
            read_log_file(args.filename)
        else:
            show_log_directory(open_file_manager=True)
        return

    if args.command == "eval":
        raise SystemExit(handle_eval_command(args))

    # Determine workspace directory
    # Expand ~ to user home directory for portability
    if args.workspace:
        workspace_dir = Path(args.workspace).expanduser().absolute()
    else:
        # Use current working directory
        workspace_dir = Path.cwd()

    # Ensure workspace directory exists
    workspace_dir.mkdir(parents=True, exist_ok=True)

    # Run the agent (config always loaded from package directory)
    asyncio.run(run_agent(workspace_dir, task=args.task, config_path=args.config))


if __name__ == "__main__":
    main()
