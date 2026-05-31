"""Tests for console rendering."""

from __future__ import annotations

import io
import sys

from mini_agent.console import AgentConsoleRenderer
from mini_agent.tools.base import ToolResult


def test_console_renderer_degrades_unencodable_symbols(monkeypatch, tmp_path):
    """Console output should not crash on terminals with narrow encodings."""

    raw_output = io.BytesIO()
    gbk_stdout = io.TextIOWrapper(raw_output, encoding="gbk", errors="strict")
    monkeypatch.setattr(sys, "stdout", gbk_stdout)

    AgentConsoleRenderer().log_file(tmp_path / "agent.log")

    gbk_stdout.flush()
    output = raw_output.getvalue().decode("gbk")
    assert "Log file:" in output


def test_summary_triggered_distinguishes_next_request_from_last_api(capsys):
    renderer = AgentConsoleRenderer()

    renderer.summary_triggered(estimated_tokens=16562, api_total_tokens=9859, token_limit=10000)

    output = capsys.readouterr().out
    assert "Context check:" in output
    assert "next request estimate=16,562" in output
    assert "last API total=9,859" in output
    assert "limit=10,000" in output
    assert "Compression needed: next request estimate exceeds limit" in output


def test_summary_insufficient_messages_explains_protected_context(capsys):
    renderer = AgentConsoleRenderer()

    renderer.summary_insufficient_messages()

    output = capsys.readouterr().out
    assert "Compression skipped:" in output
    assert "no older history can be summarized" in output
    assert "current tool chain is preserved" in output


def test_tool_call_renders_simple_arguments_as_key_value_lines(capsys):
    renderer = AgentConsoleRenderer()

    renderer.tool_call("read_file", {"path": "mini_agent/request_context.py"})

    output = capsys.readouterr().out
    assert "Tool:" in output
    assert "read_file" in output
    assert "path: mini_agent/request_context.py" in output
    assert "Arguments:" not in output


def test_tool_result_marks_truncated_success_output(capsys):
    renderer = AgentConsoleRenderer()
    content = "x" * 350

    renderer.tool_result(ToolResult(success=True, content=content))

    output = capsys.readouterr().out
    assert "Result:" in output
    assert "ok, showing first 300 of 350 chars" in output
