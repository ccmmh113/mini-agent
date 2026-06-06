"""Simple terminal table component."""

from __future__ import annotations

from mini_agent.ui.terminal import safe_print
from mini_agent.ui.theme import AnsiColors, Theme, get_theme
from mini_agent.utils import calculate_display_width, pad_to_width, truncate_with_ellipsis


class Table:
    """Compact table renderer."""

    def __init__(
        self,
        *,
        headers: list[str],
        rows: list[list[object]],
        width: int | None = None,
        theme: Theme | None = None,
    ):
        self.headers = headers
        self.rows = rows
        self.width = width
        self.theme = theme or get_theme()

    def render(self) -> str:
        colors = self.theme.colors
        assert colors is not None

        if not self.headers:
            return ""

        column_count = len(self.headers)
        string_rows = [[str(value) for value in row[:column_count]] for row in self.rows]
        widths = [calculate_display_width(header) for header in self.headers]
        for row in string_rows:
            for index, value in enumerate(row):
                widths[index] = max(widths[index], calculate_display_width(value))

        max_width = self.width or self.theme.terminal_panel_width()
        separator_space = 3 * (column_count - 1)
        available = max(1, max_width - separator_space)
        total = sum(widths)
        if total > available:
            widths = [max(4, int(width * available / total)) for width in widths]

        def format_row(values: list[str]) -> str:
            cells = []
            for index, value in enumerate(values):
                clipped = truncate_with_ellipsis(value, widths[index])
                cells.append(pad_to_width(clipped, widths[index]))
            return "   ".join(cells)

        header = format_row(self.headers)
        rule = "   ".join("─" * width for width in widths)
        lines = [
            f"{colors.bold}{header}{AnsiColors.RESET}",
            f"{colors.muted}{rule}{AnsiColors.RESET}",
        ]
        lines.extend(format_row(row + [""] * (column_count - len(row))) for row in string_rows)
        return "\n".join(lines)

    def print(self) -> None:
        safe_print(self.render())
