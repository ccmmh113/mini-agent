"""Badge helpers."""

from __future__ import annotations

from mini_agent.ui.theme import AnsiColors, Theme, get_theme


def status_badge(text: str, status: str = "success", theme: Theme | None = None) -> str:
    theme = theme or get_theme()
    icons = theme.icons
    colors = theme.colors
    assert icons is not None
    assert colors is not None

    status_map = {
        "success": (icons.success, colors.success),
        "error": (icons.error, colors.error),
        "warning": (icons.warning, colors.warning),
        "info": (icons.info, colors.primary),
    }
    icon, color = status_map.get(status, ("", colors.text))
    prefix = f"{icon} " if icon else ""
    return f"{color}{prefix}{text}{AnsiColors.RESET}"


def command_badge(command: str, theme: Theme | None = None) -> str:
    theme = theme or get_theme()
    colors = theme.colors
    assert colors is not None

    command = command if command.startswith("/") else f"/{command}"
    return f"{colors.success}{command}{AnsiColors.RESET}"
