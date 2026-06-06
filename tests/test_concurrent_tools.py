"""Unit tests for concurrent_tools module."""

import asyncio
import time
from pathlib import Path

import pytest

from mini_agent.core.concurrent_tools import (
    MUTATING_TOOLS,
    READONLY_TOOLS,
    ConcurrentToolExecutor,
    _group_by_dependencies,
    should_use_concurrent_execution,
)
from mini_agent.core import RunContext, ToolRuntime
from mini_agent.schema.schema import FunctionCall, ToolCall
from mini_agent.tools.base import ToolResult


def create_tool_call(tool_id: str, tool_name: str, **args) -> ToolCall:
    """Helper to create a ToolCall."""
    return ToolCall(
        id=tool_id,
        type="function",
        function=FunctionCall(name=tool_name, arguments=args),
    )


class TestShouldUseConcurrentExecution:
    def test_with_two_readonly_tools(self):
        tool_calls = [
            create_tool_call("1", "read_file", path="a.txt"),
            create_tool_call("2", "read_file", path="b.txt"),
        ]
        assert should_use_concurrent_execution(tool_calls) is True

    def test_with_single_tool(self):
        tool_calls = [create_tool_call("1", "read_file", path="a.txt")]
        assert should_use_concurrent_execution(tool_calls) is False

    def test_with_no_readonly_tools(self):
        tool_calls = [
            create_tool_call("1", "write_file", path="a.txt"),
            create_tool_call("2", "write_file", path="b.txt"),
        ]
        assert should_use_concurrent_execution(tool_calls) is False

    def test_with_one_readonly_one_mutating(self):
        tool_calls = [
            create_tool_call("1", "read_file", path="a.txt"),
            create_tool_call("2", "write_file", path="b.txt"),
        ]
        assert should_use_concurrent_execution(tool_calls) is False

    def test_with_three_readonly_tools(self):
        tool_calls = [
            create_tool_call("1", "list_files", path="."),
            create_tool_call("2", "grep", pattern="test"),
            create_tool_call("3", "read_file", path="c.txt"),
        ]
        assert should_use_concurrent_execution(tool_calls) is True


class TestGroupByDependencies:
    def test_empty_list(self):
        assert _group_by_dependencies([]) == []

    def test_single_tool(self):
        tool_calls = [create_tool_call("1", "read_file", path="a.txt")]
        groups = _group_by_dependencies(tool_calls)
        assert len(groups) == 1
        assert len(groups[0]) == 1

    def test_two_readonly_tools(self):
        tool_calls = [
            create_tool_call("1", "read_file", path="a.txt"),
            create_tool_call("2", "read_file", path="b.txt"),
        ]
        groups = _group_by_dependencies(tool_calls)
        assert len(groups) == 1
        assert len(groups[0]) == 2

    def test_readonly_then_mutating(self):
        tool_calls = [
            create_tool_call("1", "read_file", path="a.txt"),
            create_tool_call("2", "write_file", path="b.txt"),
        ]
        groups = _group_by_dependencies(tool_calls)
        assert len(groups) == 2
        assert len(groups[0]) == 1
        assert len(groups[1]) == 1

    def test_complex_pattern(self):
        tool_calls = [
            create_tool_call("1", "read_file", path="a.txt"),
            create_tool_call("2", "read_file", path="b.txt"),
            create_tool_call("3", "write_file", path="c.txt"),
            create_tool_call("4", "read_file", path="d.txt"),
            create_tool_call("5", "read_file", path="e.txt"),
            create_tool_call("6", "write_file", path="f.txt"),
        ]
        groups = _group_by_dependencies(tool_calls)
        assert len(groups) == 4
        assert [len(group) for group in groups] == [2, 1, 2, 1]

    def test_all_mutating_tools(self):
        tool_calls = [
            create_tool_call("1", "write_file", path="a.txt"),
            create_tool_call("2", "edit_file", path="b.txt"),
            create_tool_call("3", "delete_file", path="c.txt"),
        ]
        groups = _group_by_dependencies(tool_calls)
        assert len(groups) == 3
        assert all(len(group) == 1 for group in groups)


class TestToolSets:
    def test_readonly_tools_set(self):
        expected = {
            "read_file",
            "list_files",
            "glob",
            "grep",
            "bash_output",
            "recall_notes",
        }
        assert expected.issubset(READONLY_TOOLS)

    def test_mutating_tools_set(self):
        expected = {
            "write_file",
            "edit_file",
            "delete_file",
            "bash",
        }
        assert expected.issubset(MUTATING_TOOLS)

    def test_no_overlap(self):
        assert READONLY_TOOLS.isdisjoint(MUTATING_TOOLS)


@pytest.mark.asyncio
class TestConcurrentToolExecutor:
    @pytest.fixture
    def mock_context(self, tmp_path: Path):
        return RunContext(workspace_dir=tmp_path)

    @pytest.fixture
    def mock_tool_runtime(self, mock_context):
        runtime = ToolRuntime({}, mock_context)

        async def mock_execute(tool_name, arguments):
            return ToolResult(success=True, content=f"Result from {tool_name}")

        runtime.execute = mock_execute
        return runtime

    @pytest.fixture
    def executor(self, mock_tool_runtime, mock_context):
        return ConcurrentToolExecutor(mock_tool_runtime, mock_context, max_concurrent=3)

    async def test_execute_concurrent_empty(self, executor):
        results = await executor.execute_concurrent([], step_index=1)
        assert results == []

    async def test_execute_concurrent_single_tool(self, executor):
        tool_calls = [create_tool_call("1", "read_file", path="a.txt")]
        results = await executor.execute_concurrent(tool_calls, step_index=1)
        assert len(results) == 1
        assert results[0].tool_call_id == "1"
        assert results[0].function_name == "read_file"
        assert results[0].result.success is True

    async def test_execute_concurrent_preserves_order(self, executor):
        tool_calls = [
            create_tool_call("1", "read_file", path="a.txt"),
            create_tool_call("2", "read_file", path="b.txt"),
            create_tool_call("3", "read_file", path="c.txt"),
        ]
        results = await executor.execute_concurrent(tool_calls, step_index=1)
        assert [result.tool_call_id for result in results] == ["1", "2", "3"]

    async def test_semaphore_limits_concurrency(self, mock_tool_runtime, mock_context):
        executor = ConcurrentToolExecutor(mock_tool_runtime, mock_context, max_concurrent=2)
        assert executor._semaphore._value == 2

    async def test_concurrent_with_mixed_tools(self, executor):
        tool_calls = [
            create_tool_call("1", "read_file", path="a.txt"),
            create_tool_call("2", "read_file", path="b.txt"),
            create_tool_call("3", "write_file", path="c.txt"),
            create_tool_call("4", "read_file", path="d.txt"),
        ]
        results = await executor.execute_concurrent(tool_calls, step_index=1)
        assert [result.tool_call_id for result in results] == ["1", "2", "3", "4"]


@pytest.mark.asyncio
class TestConcurrentPerformance:
    @pytest.fixture
    def slow_tool_runtime(self, tmp_path):
        context = RunContext(workspace_dir=tmp_path)
        runtime = ToolRuntime({}, context)

        async def slow_execute(tool_name, arguments):
            await asyncio.sleep(0.1)
            return ToolResult(success=True, content=f"Result from {tool_name}")

        runtime.execute = slow_execute
        return runtime

    async def test_concurrent_faster_than_serial(self, slow_tool_runtime, tmp_path):
        context = RunContext(workspace_dir=tmp_path)
        executor = ConcurrentToolExecutor(slow_tool_runtime, context, max_concurrent=5)
        tool_calls = [create_tool_call(str(i), "read_file", path=f"file{i}.txt") for i in range(5)]

        start = time.time()
        await executor.execute_concurrent(tool_calls, step_index=1)
        concurrent_time = time.time() - start

        assert concurrent_time < 0.3

    async def test_partial_concurrency(self, slow_tool_runtime, tmp_path):
        context = RunContext(workspace_dir=tmp_path)
        executor = ConcurrentToolExecutor(slow_tool_runtime, context, max_concurrent=5)
        tool_calls = [
            create_tool_call("1", "read_file", path="a.txt"),
            create_tool_call("2", "read_file", path="b.txt"),
            create_tool_call("3", "write_file", path="c.txt"),
            create_tool_call("4", "read_file", path="d.txt"),
            create_tool_call("5", "read_file", path="e.txt"),
        ]

        start = time.time()
        await executor.execute_concurrent(tool_calls, step_index=1)
        mixed_time = time.time() - start

        assert mixed_time < 0.45
