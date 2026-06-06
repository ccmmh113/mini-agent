"""Small text helpers for terminal UI rendering."""

from __future__ import annotations

from mini_agent.ui.terminal import safe_print
from mini_agent.ui.theme import AnsiColors, Theme, get_theme
from mini_agent.utils import pad_to_width


def color_text(text: object, color: str) -> str:
    return f"{color}{text}{AnsiColors.RESET}"


def dim_text(text: object, theme: Theme | None = None) -> str:
    theme = theme or get_theme()
    colors = theme.colors
    assert colors is not None
    return color_text(text, colors.muted)


def key_label(text: str, width: int = 16, theme: Theme | None = None) -> str:
    theme = theme or get_theme()
    colors = theme.colors
    assert colors is not None
    return f"{colors.muted}{pad_to_width(text, width)}{AnsiColors.RESET}"


def print_rule(width: int | None = None, theme: Theme | None = None) -> None:
    theme = theme or get_theme()
    colors = theme.colors
    assert colors is not None
    safe_print(f"{colors.muted}{'─' * (width or theme.terminal_panel_width())}{AnsiColors.RESET}")
