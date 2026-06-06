"""Tests for CLI UI renderer migration."""

from __future__ import annotations

import inspect
from datetime import datetime
from types import SimpleNamespace

import mini_agent.cli as cli
from mini_agent.schema import TokenCost
from mini_agent.ui.renderers import LogRenderer, MemoryRenderer, StatsRenderer


def test_cli_no_longer_defines_legacy_ui_helpers():
    source = inspect.getsource(cli)

    assert not hasattr(cli, "Colors")
    for name in ("print_panel", "terminal_panel_width", "color", "dim", "label", "print_rule"):
        assert not hasattr(cli, name)
    assert "Colors." not in source
    assert "def print_panel" not in source


def test_stats_renderer_prints_session_and_token_stats(capsys, tmp_path):
    cost = TokenCost(input_cost=0.1, output_cost=0.2, total_cost=0.3)
    agent = SimpleNamespace(
        tools={"read_file": object(), "bash": object()},
        messages=[
            SimpleNamespace(role="system"),
            SimpleNamespace(role="user"),
            SimpleNamespace(role="assistant"),
            SimpleNamespace(role="tool"),
        ],
        cumulative_total_tokens=12,
        cumulative_prompt_tokens=7,
        cumulative_completion_tokens=5,
        cumulative_cached_tokens=2,
        cumulative_cache_write_tokens=1,
        cumulative_token_cost=cost,
    )

    renderer = StatsRenderer()
    renderer.render_session_info(agent, tmp_path, "model-x")
    renderer.render_stats(agent, datetime.now())

    output = capsys.readouterr().out
    assert "当前会话" in output
    assert "model-x" in output
    assert "会话统计" in output
    assert "12" in output


def test_log_renderer_prints_missing_directory(capsys, tmp_path):
    LogRenderer().render_log_directory(tmp_path / "missing")

    output = capsys.readouterr().out
    assert "日志目录" in output
    assert "不存在" in output


def test_memory_renderer_prints_status(capsys, tmp_path):
    MemoryRenderer().render_memory_status(workspace_dir=tmp_path, memories=[], episodes=[])

    output = capsys.readouterr().out
    assert "长期记忆" in output
    assert "0 条" in output
