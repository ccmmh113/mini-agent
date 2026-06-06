"""Stats and session renderers for the CLI."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from mini_agent.ui.components import Panel, dim_text, key_label
from mini_agent.ui.theme import AnsiColors, Theme, get_theme


def format_duration(started_at: datetime) -> str:
    duration = datetime.now() - started_at
    hours, remainder = divmod(int(duration.total_seconds()), 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


class StatsRenderer:
    """Render session and token statistics."""

    def __init__(self, theme: Theme | None = None):
        self.theme = theme or get_theme()

    def render_session_info(self, agent: Any, workspace_dir: Path, model: str) -> None:
        colors = self.theme.colors
        assert colors is not None

        tools = getattr(agent, "tools", {})
        tool_name_list = list(tools.keys()) if isinstance(tools, dict) else [tool.name for tool in tools]
        tool_names = ", ".join(tool_name_list[:8])
        if len(tool_name_list) > 8:
            tool_names += f", +{len(tool_name_list) - 8}"
        Panel("当前会话", style="info", theme=self.theme).add_lines(
            [
                f"{key_label('模型', theme=self.theme)} {colors.bright_white}{model}{AnsiColors.RESET}",
                f"{key_label('工作区', theme=self.theme)} {workspace_dir}",
                f"{key_label('消息', theme=self.theme)} {len(getattr(agent, 'messages', []))} 条",
                f"{key_label('工具', theme=self.theme)} {len(tool_name_list)} 个 {dim_text(tool_names, self.theme)}",
                "",
                dim_text("提示：输入 /help 查看命令，输入 /exit 退出。", self.theme),
            ]
        ).print()

    def render_stats(self, agent: Any, session_start: datetime) -> None:
        colors = self.theme.colors
        assert colors is not None

        messages = getattr(agent, "messages", [])
        user_msgs = sum(1 for message in messages if message.role == "user")
        assistant_msgs = sum(1 for message in messages if message.role == "assistant")
        tool_msgs = sum(1 for message in messages if message.role == "tool")

        lines = [
            f"{key_label('运行时长', theme=self.theme)} {format_duration(session_start)}",
            f"{key_label('消息', theme=self.theme)} 总计 {len(messages)} 条 "
            f"{dim_text(f'user={user_msgs}, assistant={assistant_msgs}, tool={tool_msgs}', self.theme)}",
            f"{key_label('可用工具', theme=self.theme)} {len(getattr(agent, 'tools', {}))} 个",
        ]

        if getattr(agent, "cumulative_total_tokens", 0) > 0:
            lines.append(
                f"{key_label('Token', theme=self.theme)} {colors.accent}{agent.cumulative_total_tokens:,}{AnsiColors.RESET} "
                f"{dim_text(f'prompt={agent.cumulative_prompt_tokens:,}, completion={agent.cumulative_completion_tokens:,}', self.theme)}"
            )
            if getattr(agent, "cumulative_cached_tokens", 0) or getattr(agent, "cumulative_cache_write_tokens", 0):
                lines.append(
                    f"{key_label('Cache', theme=self.theme)} read={agent.cumulative_cached_tokens:,}, "
                    f"write={agent.cumulative_cache_write_tokens:,}"
                )
            cost = getattr(agent, "cumulative_token_cost", None)
            if cost is not None and cost.total_cost > 0:
                lines.append(
                    f"{key_label('成本估算', theme=self.theme)} {colors.accent}{cost.total_cost:.6f} {cost.currency}{AnsiColors.RESET}"
                )
                lines.append(
                    f"{key_label('成本明细', theme=self.theme)} "
                    f"{dim_text(f'input={cost.input_cost:.6f}, output={cost.output_cost:.6f}, cache_read={cost.cache_read_cost:.6f}, cache_write={cost.cache_write_cost:.6f}', self.theme)}"
                )
        else:
            lines.append(f"{key_label('Token', theme=self.theme)} 尚未产生 API token 统计")
        Panel("会话统计", style="accent", theme=self.theme).add_lines(lines).print()
