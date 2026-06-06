"""Memory renderers for the CLI."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from mini_agent.ui.components import Panel, dim_text, key_label
from mini_agent.ui.theme import AnsiColors, Theme, get_theme


class MemoryRenderer:
    """Render task and long-term memory status."""

    def __init__(self, theme: Theme | None = None):
        self.theme = theme or get_theme()

    def render_task_header(self, memory_file: Path) -> None:
        Panel("任务进度", style="info", theme=self.theme).add_key_value("工作记忆", memory_file).print()

    def render_artifact_verification(self, artifact_verification: dict[str, int]) -> None:
        Panel("产物校验", style="warning", theme=self.theme).add_lines(
            [
                f"{key_label('matched', theme=self.theme)} {artifact_verification['matched']}",
                f"{key_label('changed', theme=self.theme)} {artifact_verification['changed']}",
                f"{key_label('missing', theme=self.theme)} {artifact_verification['missing']}",
                f"{key_label('outside', theme=self.theme)} {artifact_verification['outside_workspace']}",
                f"{key_label('not verified', theme=self.theme)} {artifact_verification['not_verifiable']}",
            ]
        ).print()

    def render_memory_status(self, *, workspace_dir: Path, memories: list[Any], episodes: list[Any]) -> None:
        memory_dir = workspace_dir / ".memory"
        by_type: dict[str, int] = {}
        for memory in memories:
            memory_type = getattr(memory, "type", "unknown")
            by_type[memory_type] = by_type.get(memory_type, 0) + 1

        lines = [
            f"{key_label('长期记忆', theme=self.theme)} {len(memories)} 条",
            f"{key_label('记忆目录', theme=self.theme)} {memory_dir}",
            f"{key_label('Episodes', theme=self.theme)} {len(episodes)} 条可复盘记录",
        ]
        if by_type:
            lines.append(f"{key_label('类型', theme=self.theme)} {', '.join(f'{key}={value}' for key, value in sorted(by_type.items()))}")
        Panel("长期记忆", style="info", theme=self.theme).add_lines(lines).print()

    def render_memory_review(self, rows: list[dict[str, object]]) -> None:
        colors = self.theme.colors
        assert colors is not None

        if not rows:
            Panel("记忆浏览", style="warning", theme=self.theme).add_line("暂无长期记忆文件。").print()
            return

        lines = []
        for index, row in enumerate(rows, 1):
            updated = row["updated_at"] or "unknown"
            memory_type = row["type"]
            lines.append(
                f"{colors.success}{index:2d}.{AnsiColors.RESET} "
                f"{colors.bright_white}{row['name']}{AnsiColors.RESET} "
                f"{dim_text(f'[{memory_type}] updated={updated}', self.theme)}"
            )
            if row["description"]:
                lines.append(f"    {row['description']}")
            lines.append(f"    {dim_text(row['path'], self.theme)}")
        Panel("记忆浏览", style="info", theme=self.theme).add_lines(lines).print()

    def render_delete_memory(self, memory_id: str, deleted: bool) -> None:
        if deleted:
            Panel("长期记忆", style="success", theme=self.theme).add_key_value("已删除", memory_id).print()
        else:
            Panel("长期记忆", style="warning", theme=self.theme).add_key_value("未找到", memory_id).print()
