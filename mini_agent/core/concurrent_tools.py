"""Concurrent tool execution for independent tool calls."""
import asyncio
import logging
from dataclasses import dataclass
from .runtime import RunContext, ToolRuntime
from .runtime_events import RuntimeEvent
from ..schema.schema import ToolCall
from ..tools.base import ToolResult

logger = logging.getLogger(__name__)
READONLY_TOOLS = {
    "read_file",
    "list_files",
    "list_directory",
    "glob",
    "grep",
    "find_files",
    "get_file_info",
    "bash_output",
    "recall_notes",
    "get_skill",
}
MUTATING_TOOLS = {
    "write_file",
    "edit_file",
    "delete_file",
    "create_directory",
    "move_file",
    "copy_file",
    "bash",
    "bash_kill",
    "record_note",
}


@dataclass
class ToolCallResult:
    tool_call_id: str
    function_name: str
    result: ToolResult
    runtime_events: list[RuntimeEvent]


def should_use_concurrent_execution(tool_calls: list[ToolCall]) -> bool:
    if len(tool_calls) < 2:
        return False
    return sum(1 for tc in tool_calls if tc.function.name in READONLY_TOOLS) >= 2


def _group_by_dependencies(tool_calls: list[ToolCall]) -> list[list[ToolCall]]:
    if not tool_calls:
        return []
    groups, current_group, current_is_readonly = [], [], None
    for tc in tool_calls:
        is_readonly = tc.function.name in READONLY_TOOLS
        if current_is_readonly is None:
            current_group, current_is_readonly = [tc], is_readonly
        elif is_readonly == current_is_readonly and is_readonly:
            current_group.append(tc)
        else:
            groups.append(current_group)
            current_group, current_is_readonly = [tc], is_readonly
    if current_group:
        groups.append(current_group)
    return groups


class ConcurrentToolExecutor:
    def __init__(
        self, tool_runtime: ToolRuntime, context: RunContext, max_concurrent: int = 5
    ):
        self.tool_runtime = tool_runtime
        self.context = context
        self.max_concurrent = max_concurrent
        self._semaphore = asyncio.Semaphore(max_concurrent)

    async def execute_concurrent(
        self, tool_calls: list[ToolCall], step_index: int
    ) -> list[ToolCallResult]:
        if not tool_calls:
            return []
        groups = _group_by_dependencies(tool_calls)
        if logger.isEnabledFor(logging.DEBUG):
            logger.debug(
                f"Grouping {len(tool_calls)} tool calls into {len(groups)} groups"
            )
        all_results = []
        for group_idx, group in enumerate(groups):
            is_concurrent = len(group) > 1 and group[0].function.name in READONLY_TOOLS
            if logger.isEnabledFor(logging.DEBUG):
                mode = "concurrent" if is_concurrent else "sequential"
                tools_str = ", ".join(tc.function.name for tc in group)
                logger.debug(f"Group {group_idx+1}: [{tools_str}] ({mode})")
            if is_concurrent:
                batch_results = await self._execute_batch(group, step_index)
            else:
                batch_results = []
                [
                    batch_results.append(await self._execute_single(tc, step_index))
                    for tc in group
                ]
            all_results.extend(batch_results)
        return all_results

    async def _execute_batch(
        self, tool_calls: list[ToolCall], step_index: int
    ) -> list[ToolCallResult]:
        async def ex_idx(idx, tc):
            return idx, await self._execute_with_semaphore(tc, step_index)

        indexed_results = await asyncio.gather(
            *[ex_idx(i, tc) for i, tc in enumerate(tool_calls)], return_exceptions=True
        )
        results = [None] * len(tool_calls)
        for item in indexed_results:
            if isinstance(item, Exception):
                logger.error(f"Tool execution failed: {item}")
            else:
                results[item[0]] = item[1]
        return [r for r in results if r]

    async def _execute_with_semaphore(
        self, tool_call: ToolCall, step_index: int
    ) -> ToolCallResult:
        async with self._semaphore:
            return await self._execute_single(tool_call, step_index)

    async def _execute_single(
        self, tool_call: ToolCall, step_index: int
    ) -> ToolCallResult:
        original_step = self.context.step_index
        self.context.step_index = step_index
        try:
            result = await self.tool_runtime.execute(
                tool_name=tool_call.function.name,
                arguments=tool_call.function.arguments,
            )
            return ToolCallResult(
                tool_call_id=tool_call.id,
                function_name=tool_call.function.name,
                result=result,
                runtime_events=self.context.drain_runtime_events(),
            )
        finally:
            self.context.step_index = original_step
