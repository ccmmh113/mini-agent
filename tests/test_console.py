"""Tests for console rendering."""

from __future__ import annotations

import io
import sys

import mini_agent.ui.console as console
from mini_agent.ui.console import AgentConsoleRenderer
from mini_agent.tools.base import ToolResult
from mini_agent.ui.renderers import AgentRenderer


def test_console_renderer_degrades_unencodable_symbols(monkeypatch, tmp_path):
    """Console output should not crash on terminals with narrow encodings."""

    raw_output = io.BytesIO()
    gbk_stdout = io.TextIOWrapper(raw_output, encoding="gbk", errors="strict")
    monkeypatch.setattr(sys, "stdout", gbk_stdout)

    AgentConsoleRenderer().log_file(tmp_path / "agent.log")

    gbk_stdout.flush()
    output = raw_output.getvalue().decode("gbk")
    assert "Log file:" in output


def test_console_no_longer_defines_legacy_colors_class():
    assert not hasattr(console, "Colors")


def test_console_renderer_is_ui_agent_renderer_compatibility_alias():
    assert AgentConsoleRenderer is AgentRenderer


def test_agent_renderer_prints_detailed_tool_call(capsys):
    AgentConsoleRenderer().tool_call(
        "read_file",
        {"path": "README.md"},
        tool_call_id="call-1",
        step=3,
    )

    output = capsys.readouterr().out

    assert "Tool Call" in output
    assert "read_file" in output
    assert "call-1" in output
    assert "Step 3" in output
    assert "README.md" in output


def test_agent_renderer_prints_detailed_tool_result(capsys):
    AgentConsoleRenderer().tool_result(
        ToolResult(success=True, content="read ok"),
        tool_call_id="call-1",
        tool_name="read_file",
        duration_ms=123,
        metadata={"affected_paths": ["README.md"], "policy_outcome": "allowed"},
        policy_outcome="allowed",
    )

    output = capsys.readouterr().out

    assert "Result" in output
    assert "read_file" in output
    assert "call-1" in output
    assert "123ms" in output
    assert "README.md" in output
    assert "allowed" in output
