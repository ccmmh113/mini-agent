"""Tests for terminal UI components."""

from mini_agent.ui.components import Panel, Table, command_badge, status_badge
from mini_agent.ui.theme import AnsiColors, Theme, get_theme


def test_default_theme_exposes_basic_colors_and_icons():
    theme = get_theme()

    assert theme.colors.primary == AnsiColors.BRIGHT_CYAN
    assert theme.colors.success == AnsiColors.BRIGHT_GREEN
    assert theme.icons.success
    assert theme.panel_width >= 64


def test_panel_renders_title_key_values_and_cjk_text():
    panel = (
        Panel("当前会话", style="info", width=32)
        .add_key_value("模型", "MiniMax")
        .add_line("状态 正常")
    )

    rendered = panel.render()

    assert "当前会话" in rendered
    assert "模型" in rendered
    assert "MiniMax" in rendered
    assert "状态 正常" in rendered
    assert rendered.startswith("\n" + AnsiColors.BRIGHT_CYAN + "╭")
    assert rendered.endswith(AnsiColors.RESET + "\n")


def test_badges_render_status_and_commands_with_theme_colors():
    theme = Theme()

    assert status_badge("完成", "success", theme=theme) == (
        f"{theme.colors.success}{theme.icons.success} 完成{AnsiColors.RESET}"
    )
    assert command_badge("help", theme=theme) == f"{theme.colors.success}/help{AnsiColors.RESET}"


def test_table_renders_headers_and_rows():
    table = Table(
        headers=["Name", "Status"],
        rows=[["Task", status_badge("Done", "success")]],
        width=40,
    )

    rendered = table.render()

    assert "Name" in rendered
    assert "Status" in rendered
    assert "Task" in rendered
    assert "Done" in rendered
