"""Theme primitives for ANSI terminal rendering."""

from __future__ import annotations

import os
import platform
import shutil
from dataclasses import dataclass


class AnsiColors:
    """ANSI color definitions."""

    RESET = "\033[0m"
    BOLD = "\033[1m"
    DIM = "\033[2m"

    BLACK = "\033[30m"
    RED = "\033[31m"
    GREEN = "\033[32m"
    YELLOW = "\033[33m"
    BLUE = "\033[34m"
    MAGENTA = "\033[35m"
    CYAN = "\033[36m"
    WHITE = "\033[37m"

    BRIGHT_BLACK = "\033[90m"
    BRIGHT_RED = "\033[91m"
    BRIGHT_GREEN = "\033[92m"
    BRIGHT_YELLOW = "\033[93m"
    BRIGHT_BLUE = "\033[94m"
    BRIGHT_MAGENTA = "\033[95m"
    BRIGHT_CYAN = "\033[96m"
    BRIGHT_WHITE = "\033[97m"


@dataclass
class ColorScheme:
    primary: str = AnsiColors.BRIGHT_CYAN
    success: str = AnsiColors.BRIGHT_GREEN
    warning: str = AnsiColors.BRIGHT_YELLOW
    error: str = AnsiColors.BRIGHT_RED
    info: str = AnsiColors.BRIGHT_BLUE
    accent: str = AnsiColors.BRIGHT_MAGENTA
    muted: str = AnsiColors.DIM
    text: str = AnsiColors.RESET
    bold: str = AnsiColors.BOLD
    red: str = AnsiColors.RED
    yellow: str = AnsiColors.YELLOW
    green: str = AnsiColors.GREEN
    cyan: str = AnsiColors.CYAN
    magenta: str = AnsiColors.MAGENTA
    bright_white: str = AnsiColors.BRIGHT_WHITE


@dataclass
class IconSet:
    success: str = "✓"
    error: str = "✗"
    warning: str = "⚠"
    info: str = "ℹ"
    thinking: str = "🧠"
    assistant: str = "🤖"
    tool: str = "🔧"
    log: str = "📝"
    stats: str = "📊"
    compact: str = "🔄"
    step: str = "💭"
    time: str = "⏱️"
    stop: str = "⏹"


@dataclass
class Theme:
    name: str = "default"
    colors: ColorScheme | None = None
    icons: IconSet | None = None
    panel_width: int = 76
    max_panel_width: int = 96

    def __post_init__(self) -> None:
        self.colors = self.colors or ColorScheme()
        self.icons = self.icons or self._detect_icons()

    def terminal_panel_width(self) -> int:
        columns = shutil.get_terminal_size((self.panel_width, 20)).columns
        return max(64, min(self.max_panel_width, columns - 4))

    def style_color(self, style: str) -> str:
        colors = self.colors or ColorScheme()
        style_map = {
            "success": colors.success,
            "warning": colors.warning,
            "error": colors.error,
            "info": colors.primary,
            "accent": colors.accent,
            "muted": colors.muted,
        }
        return style_map.get(style, colors.primary)

    @staticmethod
    def _detect_icons() -> IconSet:
        if platform.system() == "Windows" and "WT_SESSION" not in os.environ:
            return IconSet(
                success="[OK]",
                error="[ERR]",
                warning="[!]",
                info="[i]",
                thinking="[think]",
                assistant="[assistant]",
                tool="[tool]",
                log="[log]",
                stats="[stats]",
                compact="[compact]",
                step="[step]",
                time="[time]",
                stop="[stop]",
            )
        return IconSet()


_theme: Theme | None = None


def get_theme() -> Theme:
    global _theme
    if _theme is None:
        _theme = Theme()
    return _theme
