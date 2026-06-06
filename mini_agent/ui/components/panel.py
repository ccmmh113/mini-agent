"""Panel component for terminal output."""

from __future__ import annotations

from typing import Iterable

from mini_agent.ui.terminal import safe_print
from mini_agent.ui.theme import AnsiColors, Theme, get_theme
from mini_agent.utils import calculate_display_width, pad_to_width, truncate_with_ellipsis


class Panel:
    """Configurable terminal panel."""

    def __init__(
        self,
        title: str = "",
        *,
        style: str = "default",
        width: int | None = None,
        theme: Theme | None = None,
    ):
        self.title = title
        self.style = style
        self.theme = theme or get_theme()
        self.width = width
        self.lines: list[str] = []

    def add_line(self, text: object = "") -> "Panel":
        self.lines.append(str(text))
        return self

    def add_lines(self, lines: Iterable[object]) -> "Panel":
        for line in lines:
            self.add_line(line)
        return self

    def add_key_value(self, key: str, value: object, key_width: int = 16) -> "Panel":
        colors = self.theme.colors
        assert colors is not None

        key_text = f"{colors.muted}{pad_to_width(key, key_width)}{AnsiColors.RESET}"
        self.lines.append(f"{key_text} {value}")
        return self

    def render(self) -> str:
        colors = self.theme.colors
        assert colors is not None

        color = self.theme.style_color(self.style)
        inner_width = self.width or self.theme.terminal_panel_width()
        title_text = f" {self.title} "
        title_width = calculate_display_width(title_text)
        right_rule = max(1, inner_width - title_width)

        output = [f"\n{color}╭{title_text}{'─' * right_rule}╮{AnsiColors.RESET}"]
        for raw_line in self.lines:
            line = truncate_with_ellipsis(raw_line, inner_width - 2)
            padding = max(0, inner_width - 2 - calculate_display_width(line))
            output.append(f"{color}│{AnsiColors.RESET} {line}{' ' * padding} {color}│{AnsiColors.RESET}")
        output.append(f"{color}╰{'─' * inner_width}╯{AnsiColors.RESET}\n")
        return "\n".join(output)

    def print(self) -> None:
        safe_print(self.render())
