"""Log renderers for the CLI."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from mini_agent.ui.components import Panel, dim_text, key_label
from mini_agent.ui.terminal import safe_print
from mini_agent.ui.theme import AnsiColors, Theme, get_theme


def format_size(size: int) -> str:
    if size < 1024:
        return f"{size:,} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size / 1024 / 1024:.1f} MB"


class LogRenderer:
    """Render log directory and log file status."""

    def __init__(self, theme: Theme | None = None):
        self.theme = theme or get_theme()

    def render_log_directory(self, log_dir: Path, log_files: list[Path] | None = None) -> None:
        colors = self.theme.colors
        assert colors is not None

        if log_files is None:
            if not log_dir.exists() or not log_dir.is_dir():
                Panel("日志目录", style="error", theme=self.theme).add_key_value("路径", log_dir).add_key_value("状态", "不存在").print()
                return
            log_files = list(log_dir.glob("*.log"))

        if not log_files:
            Panel("日志目录", style="warning", theme=self.theme).add_key_value("路径", log_dir).add_key_value("状态", "暂无日志").print()
            return

        log_files.sort(key=lambda path: path.stat().st_mtime, reverse=True)
        lines = [
            f"{key_label('路径', theme=self.theme)} {log_dir}",
            f"{key_label('最近文件', theme=self.theme)} {len(log_files)} 个日志文件，按更新时间排序",
            "",
        ]
        for index, log_file in enumerate(log_files[:10], 1):
            mtime = datetime.fromtimestamp(log_file.stat().st_mtime)
            lines.append(
                f"{colors.success}{index:2d}.{AnsiColors.RESET} "
                f"{colors.bright_white}{log_file.name}{AnsiColors.RESET} "
                f"{dim_text(mtime.strftime('%Y-%m-%d %H:%M:%S'), self.theme)} {dim_text(format_size(log_file.stat().st_size), self.theme)}"
            )
        if len(log_files) > 10:
            lines.append(dim_text(f"... 还有 {len(log_files) - 10} 个文件", self.theme))
        Panel("日志目录", style="info", theme=self.theme).add_lines(lines).print()

    def render_log_file_start(self, log_file: Path) -> None:
        Panel("读取日志", style="info", theme=self.theme).add_key_value("文件", log_file).add_key_value("状态", "开始输出").print()

    def render_log_file_missing(self, log_file: Path) -> None:
        Panel("读取日志", style="error", theme=self.theme).add_key_value("文件", log_file).add_key_value("状态", "未找到").print()

    def render_log_file_end(self) -> None:
        Panel("读取日志", style="success", theme=self.theme).add_key_value("状态", "已到达文件末尾").print()

    def render_log_file_error(self, error: Exception) -> None:
        Panel("读取日志", style="error", theme=self.theme).add_key_value("错误", error).print()

    def print_content(self, content: str) -> None:
        safe_print(content)
