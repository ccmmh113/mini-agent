"""Core Agent implementation."""

import asyncio
from pathlib import Path
from typing import Any, AsyncIterator, Awaitable, Callable, Optional
from uuid import uuid4

from ..persistence import CheckpointStore
from .concurrent_tools import ConcurrentToolExecutor, should_use_concurrent_execution
from ..ui.console import AgentConsoleRenderer
from ..context import PromptLayerBudgets, RequestContextBuilder
from ..llm import LLMClient
from ..observability import NullTraceRecorder, TraceRecorder
from .runtime import RunContext, ToolRuntime
from .runtime_consumers import (
    CheckpointRuntimeEventConsumer,
    FinalOutputConsumer,
    NoOpRuntimeRenderer,
    TraceRuntimeEventConsumer,
    consume_runtime_events,
)
from .runtime_events import RuntimeEvent, RuntimeEventKind, new_runtime_event
from ..schema import Message, TokenCost, TokenPricing
from ..context import CompressionPipeline, ContextCollapser, MessageCompactor, MessageSummarizer, estimate_token_cost
from ..tools.base import Tool, ToolResult
from ..tools.disclosure import GetToolSchemaTool
from ..tools.security import CommandSecurityDecision
from ..tools.task_memory_tool import TaskMemoryHook


class Agent:
    """Single agent with basic tools and MCP support."""

    def __init__(
        self,
        llm_client: LLMClient,
        system_prompt: str,
        tools: list[Tool],
        max_steps: int = 50,
        workspace_dir: str = "./workspace",
        token_limit: int = 10000,  # Summary triggered when tokens exceed this value
        core_system_prompt: str | None = None,
        skill_loader: Any | None = None,
        request_context_limit: int = 12,
        context_layer_budgets: PromptLayerBudgets | None = None,
        tool_confirmation_callback: Callable[[str, dict[str, Any], CommandSecurityDecision], Awaitable[bool]]
        | None = None,
        task_memory_hook: TaskMemoryHook | None = None,
        checkpoint_store: CheckpointStore | None = None,
        token_pricing: TokenPricing | None = None,
        preserve_thinking: bool = False,
        show_thinking: bool = False,
        log_thinking: bool = False,
        trace_recorder: TraceRecorder | None = None,
        use_concurrent_tools: bool = True,
        max_concurrent_tools: int = 5,
    ):
        self.llm = llm_client
        self.tools = {tool.name: tool for tool in tools}
        self.max_steps = max_steps
        self.token_limit = token_limit
        self.trace_recorder = trace_recorder or NullTraceRecorder()
        self.run_id: str | None = None
        self.run_metadata: dict[str, Any] = {}
        self.runtime_context = RunContext(
            workspace_dir=Path(workspace_dir),
            checkpoint_store=checkpoint_store,
            task_memory_hook=task_memory_hook,
            tool_confirmation_callback=tool_confirmation_callback,
            trace_recorder=self.trace_recorder,
        )
        self.runtime_context.tool_disclosure_required = True
        self.schema_tool = GetToolSchemaTool(self.tools, self.runtime_context)
        self.runtime_context.schema_tool_name = self.schema_tool.name
        self.tool_runtime = ToolRuntime({**self.tools, self.schema_tool.name: self.schema_tool}, self.runtime_context)
        self.use_concurrent_tools = use_concurrent_tools
        self.concurrent_executor = (
            ConcurrentToolExecutor(
                self.tool_runtime,
                self.runtime_context,
                max_concurrent=max_concurrent_tools,
            )
            if use_concurrent_tools
            else None
        )
        self.workspace_dir = self.runtime_context.workspace_dir
        self.tool_confirmation_callback = self.runtime_context.tool_confirmation_callback
        self.task_memory_hook = self.runtime_context.task_memory_hook
        self.checkpoint_store = self.runtime_context.checkpoint_store
        self.renderer = AgentConsoleRenderer()
        self.message_summarizer = MessageSummarizer(
            llm_client=self.llm,
            token_limit=self.token_limit,
            renderer=self.renderer,
            runtime_event_callback=lambda kind, payload: self.runtime_context.emit_runtime_event(kind, payload=payload),
        )
        self.preserve_thinking = preserve_thinking
        self.show_thinking = show_thinking
        self.log_thinking = log_thinking
        # Cancellation event for interrupting agent execution (set externally, e.g., by Esc key)
        self.cancel_event: Optional[asyncio.Event] = None

        # Compatibility fallback for direct Agent construction without SystemPromptBuilder.
        if "Current Workspace" not in system_prompt and "Current workspace" not in system_prompt:
            workspace_info = f"\n\n## Current Workspace\nYou are currently working in: `{self.workspace_dir.absolute()}`\nAll relative paths will be resolved relative to this directory."
            system_prompt = system_prompt + workspace_info

        self.system_prompt = system_prompt
        self.core_system_prompt = core_system_prompt or system_prompt
        self.request_context_builder = RequestContextBuilder(
            core_prompt=self.core_system_prompt,
            workspace_dir=self.workspace_dir,
            skill_loader=skill_loader,
            max_recent_messages=request_context_limit,
            token_budget=self.token_limit,
            layer_budgets=context_layer_budgets,
        )
        self.compression_pipeline = CompressionPipeline(
            compactor=MessageCompactor(token_limit=self.token_limit, workspace_dir=self.workspace_dir),
            context_collapser=ContextCollapser(token_limit=self.token_limit),
            summarizer=self.message_summarizer,
            request_context_builder=self.request_context_builder,
            token_limit=self.token_limit,
            renderer=self.renderer,
        )

        # Initialize message history
        self.messages: list[Message] = [Message(role="system", content=system_prompt)]

        # Initialize logger
        self.logger = self.runtime_context.logger

        # Token usage from last API response (updated after each LLM call)
        self.api_total_tokens: int = 0
        self.api_prompt_tokens: int = 0
        self.api_completion_tokens: int = 0
        self.api_cached_tokens: int = 0
        self.api_cache_write_tokens: int = 0
        self.cumulative_prompt_tokens: int = 0
        self.cumulative_completion_tokens: int = 0
        self.cumulative_total_tokens: int = 0
        self.cumulative_cached_tokens: int = 0
        self.cumulative_cache_write_tokens: int = 0
        self.token_pricing = token_pricing
        self.last_token_cost: TokenCost | None = None
        self.cumulative_token_cost = TokenCost(
            currency=(token_pricing.currency if token_pricing else "USD"),
        )
        self.last_run_completed: bool = False

    def add_user_message(self, content: str):
        """Add a user message to history."""
        self.messages.append(Message(role="user", content=content))

    def restore_messages(self, messages: list[Message]) -> None:
        """Restore message history from a checkpoint snapshot."""
        if not messages:
            return
        self.messages = messages.copy()
        self._rebuild_tool_result_cache()
        self._restore_disclosure_state_from_checkpoint()

    def truncate_messages(self, length: int) -> None:
        """Truncate message history to a previous length."""
        if length < 1:
            length = 1
        self.messages = self.messages[:length]

    def _rebuild_tool_result_cache(self) -> None:
        self.runtime_context.tool_result_cache.clear()
        tool_names_by_call_id: dict[str, str] = {}

        for message in self.messages:
            for tool_call in message.tool_calls or []:
                tool_names_by_call_id[tool_call.id] = tool_call.function.name

            if message.role != "tool" or not message.tool_call_id:
                continue

            tool_name = message.name or tool_names_by_call_id.get(message.tool_call_id)
            if not tool_name:
                continue

            content = message.content if isinstance(message.content, str) else str(message.content)
            self.runtime_context.tool_result_cache[f"{tool_name}:{message.tool_call_id}"] = ToolResult(
                success=True,
                content=content,
                metadata={
                    "idempotency_key": message.tool_call_id,
                    "idempotency_replayed": False,
                    "restored_from_messages": True,
                },
            )

    def _extract_last_user_goal(self) -> str:
        """Extract the last user message content as the task goal.

        Used by TaskMemoryHook to name the task on auto-start/resume.
        """
        for msg in reversed(self.messages):
            if msg.role == "user":
                content = msg.content
                if isinstance(content, str):
                    # Use first line or first 120 chars as goal summary
                    first_line = content.strip().split("\n")[0].strip()
                    return first_line[:120] if first_line else "general task"
                return "general task"
        return "general task"

    def _restore_disclosure_state_from_checkpoint(self) -> None:
        self.runtime_context.disclosed_tool_names.clear()
        self.runtime_context.disclosure_order.clear()
        if self.checkpoint_store is None:
            return
        checkpoint = self.checkpoint_store.load_latest()
        if not isinstance(checkpoint, dict):
            return
        tool_state = checkpoint.get("tool_state")
        if not isinstance(tool_state, dict):
            return

        saved_order = tool_state.get("disclosure_order", [])
        if isinstance(saved_order, list):
            for name in saved_order:
                if isinstance(name, str) and name in self.tools and name not in self.runtime_context.disclosure_order:
                    self.runtime_context.disclosure_order.append(name)
                    self.runtime_context.disclosed_tool_names.add(name)

        saved_names = tool_state.get("disclosed_tool_names", [])
        if isinstance(saved_names, list):
            for name in saved_names:
                if isinstance(name, str) and name in self.tools:
                    self.runtime_context.disclosed_tool_names.add(name)
                    if name not in self.runtime_context.disclosure_order:
                        self.runtime_context.disclosure_order.append(name)

    def _request_visible_tools(self) -> list[Tool]:
        visible: list[Tool] = [self.schema_tool]
        seen = {self.schema_tool.name}
        for name in self.runtime_context.disclosure_order[-6:]:
            tool = self.tools.get(name)
            if tool is None or name in seen:
                continue
            visible.append(tool)
            seen.add(name)
        return visible

    def _tool_schemas(self) -> dict[str, Any]:
        return {name: tool.parameters for name, tool in self.tools.items()}

    def _check_cancelled(self) -> bool:
        """Check if agent execution has been cancelled.

        Returns:
            True if cancelled, False otherwise.
        """
        active_cancel_event = self.runtime_context.cancel_event or self.cancel_event
        if active_cancel_event is not None and active_cancel_event.is_set():
            return True
        return False

    async def _checkpoint_events(self, step: int, reason: str) -> list[RuntimeEvent]:
        """Emit checkpoint request events; entrypoint consumers persist them."""
        request = self._runtime_event(
            RuntimeEventKind.CHECKPOINT_REQUESTED,
            step_index=max(0, step),
            payload={
                "step": step,
                "reason": reason,
                "workspace_dir": str(self.workspace_dir),
                "available_tools": list(self.tools.keys()),
                "tool_schemas": self._tool_schemas(),
                "disclosed_tool_names": sorted(self.runtime_context.disclosed_tool_names),
                "disclosure_order": list(self.runtime_context.disclosure_order),
                "messages": [message.model_dump(mode="json") for message in self.messages],
            },
        )
        return [request]

    def _compression_runtime_event(self, start_index: int, step_index: int) -> RuntimeEvent | None:
        stats = getattr(self.compression_pipeline, "stats", None)
        if not isinstance(stats, list) or len(stats) <= start_index:
            return None

        latest = stats[-1]
        if not isinstance(latest, dict) or not latest.get("compression_triggered"):
            return None

        payload = {
            key: latest[key]
            for key in (
                "stage",
                "before_tokens",
                "after_tokens",
                "compression_ratio",
                "before_message_count",
                "after_message_count",
            )
            if key in latest
        }
        return self._runtime_event(
            RuntimeEventKind.CONTEXT_COMPACTED,
            step_index=step_index,
            payload=payload,
        )

    def _cleanup_incomplete_messages(self):
        """Remove the incomplete assistant message and its partial tool results.

        This ensures message consistency after cancellation by removing
        only the current step's incomplete messages, preserving completed steps.
        """
        # Find the index of the last assistant message
        last_assistant_idx = -1
        for i in range(len(self.messages) - 1, -1, -1):
            if self.messages[i].role == "assistant":
                last_assistant_idx = i
                break

        if last_assistant_idx == -1:
            # No assistant message found, nothing to clean
            return

        # Remove the last assistant message and all tool results after it
        removed_count = len(self.messages) - last_assistant_idx
        if removed_count > 0:
            self.messages = self.messages[:last_assistant_idx]

    def _runtime_event(
        self,
        kind: RuntimeEventKind,
        step_index: int = 0,
        payload: dict[str, Any] | None = None,
    ) -> RuntimeEvent:
        return new_runtime_event(
            run_id=self.run_id or "",
            kind=kind,
            step_index=step_index,
            payload=payload,
        )

    async def run(self, cancel_event: Optional[asyncio.Event] = None) -> str:
        """Execute agent loop and return the final output string."""
        consumer = FinalOutputConsumer()
        await consume_runtime_events(
            self.run_stream(cancel_event=cancel_event),
            [
                TraceRuntimeEventConsumer(self.trace_recorder),
                CheckpointRuntimeEventConsumer(self.checkpoint_store),
                consumer,
            ],
        )
        return consumer.final_output

    async def run_stream(self, cancel_event: Optional[asyncio.Event] = None) -> AsyncIterator[RuntimeEvent]:
        """Execute agent loop and yield protocol-neutral runtime events.

        Args:
            cancel_event: Optional asyncio.Event that can be set to cancel execution.
                          When set, the agent will stop at the next safe checkpoint
                          (after completing the current step to keep messages consistent).

        Returns:
            RuntimeEvent objects until a terminal event is yielded.
        """
        # Set cancellation event (can also be set via self.cancel_event before calling run())
        self.last_run_completed = False
        runtime_noop_renderer = NoOpRuntimeRenderer()
        self.message_summarizer.renderer = runtime_noop_renderer
        self.compression_pipeline.renderer = runtime_noop_renderer
        if cancel_event is not None:
            self.cancel_event = cancel_event
        self.runtime_context.cancel_event = self.cancel_event
        self.run_id = f"run-{uuid4().hex}"
        self.runtime_context.run_id = self.run_id
        self.run_metadata = {"goal": self._extract_last_user_goal()}
        yield self._runtime_event(
            RuntimeEventKind.RUN_STARTED,
            payload={
                "workspace_dir": str(self.workspace_dir),
                "model": getattr(self.llm, "model", None),
                "metadata": self.run_metadata,
            },
        )

        # Auto-start/resume task memory if hook is configured
        if self.task_memory_hook is not None:
            goal = self._extract_last_user_goal()
            self.task_memory_hook.start_or_resume_task(goal=goal)
        for checkpoint_event in await self._checkpoint_events(step=0, reason="run_started"):
            yield checkpoint_event

        # Start new run, initialize log file
        self.logger.start_new_run()

        step = 0

        while step < self.max_steps:
            # Check for cancellation at start of each step
            if self._check_cancelled():
                self._cleanup_incomplete_messages()
                for checkpoint_event in await self._checkpoint_events(step, "cancelled"):
                    yield checkpoint_event
                cancel_msg = "Task cancelled by user."
                yield self._runtime_event(
                    RuntimeEventKind.RUN_CANCELLED,
                    payload={"final_output": cancel_msg},
                )
                return

            step_index = step + 1
            step_id = f"step-{uuid4().hex}"
            self.runtime_context.step_index = step_index
            yield self._runtime_event(
                RuntimeEventKind.STEP_STARTED,
                step_index=step_index,
                payload={"step_id": step_id, "step_index": step_index, "max_steps": self.max_steps},
            )
            # Get tool list for LLM call
            tool_list = self._request_visible_tools()

            compression_start_index = len(getattr(self.compression_pipeline, "stats", []))
            self.messages = await self.compression_pipeline.compress_before_request(
                messages=self.messages,
                api_total_tokens=self.api_total_tokens,
                tools=tool_list,
            )
            for runtime_event in self.runtime_context.drain_runtime_events():
                yield runtime_event
            compression_event = self._compression_runtime_event(compression_start_index, step_index)
            if compression_event is not None:
                yield compression_event

            request_messages = self.request_context_builder.build(
                self.messages,
                tools=tool_list,
                token_budget=self.token_limit,
            )

            # Log LLM request and call LLM with Tool objects directly
            self.logger.log_request(messages=request_messages, tools=tool_list)

            llm_call_id = f"llm-{uuid4().hex}"
            request_tool_names = [tool.name for tool in tool_list]
            yield self._runtime_event(
                RuntimeEventKind.LLM_STARTED,
                step_index=step_index,
                payload={
                    "call_id": llm_call_id,
                    "step_index": step_index,
                    "message_count": len(request_messages),
                    "request_tool_names": request_tool_names,
                },
            )

            try:
                response = await self.llm.generate(messages=request_messages, tools=tool_list)
            except Exception as e:
                # Check if it's a retry exhausted error
                from ..utils.retry import RetryExhaustedError

                if isinstance(e, RetryExhaustedError):
                    error_msg = f"LLM call failed after {e.attempts} retries\nLast error: {str(e.last_exception)}"
                else:
                    error_msg = f"LLM call failed: {str(e)}"
                yield self._runtime_event(
                    RuntimeEventKind.LLM_FAILED,
                    step_index=step_index,
                    payload={
                        "call_id": llm_call_id,
                        "step_index": step_index,
                        "error": f"{type(e).__name__}: {str(e)}",
                    },
                )
                yield self._runtime_event(
                    RuntimeEventKind.STEP_COMPLETED,
                    step_index=step_index,
                    payload={"step_id": step_id, "stop_reason": "llm_failed"},
                )
                for checkpoint_event in await self._checkpoint_events(step, "failed"):
                    yield checkpoint_event
                yield self._runtime_event(
                    RuntimeEventKind.RUN_FAILED,
                    step_index=step_index,
                    payload={"reason": "llm_failed", "final_output": error_msg},
                )
                return

            # Accumulate API reported token usage
            if response.usage:
                token_cost = estimate_token_cost(response.usage, self.token_pricing)
                self.api_prompt_tokens = response.usage.prompt_tokens
                self.api_completion_tokens = response.usage.completion_tokens
                self.api_total_tokens = response.usage.total_tokens
                self.api_cached_tokens = response.usage.cached_tokens
                self.api_cache_write_tokens = response.usage.cache_write_tokens
                self.last_token_cost = token_cost
                self.cumulative_prompt_tokens += response.usage.prompt_tokens
                self.cumulative_completion_tokens += response.usage.completion_tokens
                self.cumulative_total_tokens += response.usage.total_tokens
                self.cumulative_cached_tokens += response.usage.cached_tokens
                self.cumulative_cache_write_tokens += response.usage.cache_write_tokens
                if token_cost is not None:
                    self.cumulative_token_cost.input_cost += token_cost.input_cost
                    self.cumulative_token_cost.output_cost += token_cost.output_cost
                    self.cumulative_token_cost.cache_read_cost += token_cost.cache_read_cost
                    self.cumulative_token_cost.cache_write_cost += token_cost.cache_write_cost
                    self.cumulative_token_cost.total_cost += token_cost.total_cost
                yield self._runtime_event(
                    RuntimeEventKind.TOKEN_USAGE_REPORTED,
                    step_index=step_index,
                    payload={
                        "step_index": step_index,
                        "call_id": llm_call_id,
                        "prompt_tokens": self.api_prompt_tokens,
                        "completion_tokens": self.api_completion_tokens,
                        "total_tokens": self.api_total_tokens,
                        "cached_tokens": self.api_cached_tokens,
                        "cache_write_tokens": self.api_cache_write_tokens,
                        "cost": token_cost.model_dump(mode="json") if token_cost is not None else None,
                    },
                )

            yield self._runtime_event(
                RuntimeEventKind.LLM_COMPLETED,
                step_index=step_index,
                payload={"call_id": llm_call_id, "step_index": step_index, "finish_reason": response.finish_reason},
            )

            # Log LLM response
            self.logger.log_response(
                content=response.content,
                thinking=response.thinking if self.log_thinking else None,
                tool_calls=response.tool_calls,
                finish_reason=response.finish_reason,
                usage=response.usage,
            )

            # Add assistant message
            thinking_for_history = response.thinking if self.preserve_thinking else None
            assistant_msg = Message(
                role="assistant",
                content=response.content,
                thinking=thinking_for_history,
                tool_calls=response.tool_calls,
            )
            self.messages.append(assistant_msg)
            for checkpoint_event in await self._checkpoint_events(step, "assistant_response"):
                yield checkpoint_event
            yield self._runtime_event(
                RuntimeEventKind.ASSISTANT_MESSAGE,
                step_index=step_index,
                payload={"text": response.content or ""},
            )

            # Print thinking if present
            if self.show_thinking and response.thinking:
                yield self._runtime_event(
                    RuntimeEventKind.ASSISTANT_THOUGHT,
                    step_index=step_index,
                    payload={"text": response.thinking},
                )

            # Check if task is complete (no tool calls)
            if not response.tool_calls:
                yield self._runtime_event(
                    RuntimeEventKind.STEP_COMPLETED,
                    step_index=step_index,
                    payload={"step_id": step_id, "stop_reason": "completed"},
                )
                if self.task_memory_hook is not None:
                    self.task_memory_hook.finish_task(summary=response.content)
                for checkpoint_event in await self._checkpoint_events(step, "completed"):
                    yield checkpoint_event
                self.last_run_completed = True
                yield self._runtime_event(
                    RuntimeEventKind.RUN_COMPLETED,
                    step_index=step_index,
                    payload={"steps": step_index, "final_output": response.content},
                )
                return

            # Check for cancellation before executing tools
            if self._check_cancelled():
                self._cleanup_incomplete_messages()
                for checkpoint_event in await self._checkpoint_events(step, "cancelled"):
                    yield checkpoint_event
                cancel_msg = "Task cancelled by user."
                yield self._runtime_event(
                    RuntimeEventKind.STEP_COMPLETED,
                    step_index=step_index,
                    payload={"step_id": step_id, "stop_reason": "cancelled"},
                )
                yield self._runtime_event(
                    RuntimeEventKind.RUN_CANCELLED,
                    step_index=step_index,
                    payload={"final_output": cancel_msg},
                )
                return

            # Execute tool calls
            if (
                self.use_concurrent_tools
                and self.concurrent_executor is not None
                and should_use_concurrent_execution(response.tool_calls)
            ):
                for tool_call in response.tool_calls:
                    yield self._runtime_event(
                        RuntimeEventKind.TOOL_CALL_STARTED,
                        step_index=step_index,
                        payload={
                            "tool_call_id": tool_call.id,
                            "tool_name": tool_call.function.name,
                            "arguments": tool_call.function.arguments,
                        },
                    )

                tool_results = await self.concurrent_executor.execute_concurrent(response.tool_calls, step_index)

                for tool_result in tool_results:
                    for runtime_event in tool_result.runtime_events:
                        yield runtime_event

                    result = tool_result.result
                    if result.success:
                        yield self._runtime_event(
                            RuntimeEventKind.TOOL_CALL_COMPLETED,
                            step_index=step_index,
                            payload={
                                "tool_call_id": tool_result.tool_call_id,
                                "tool_name": tool_result.function_name,
                                "success": True,
                                "content": result.content,
                                "metadata": result.metadata,
                                "policy_outcome": result.metadata.get("policy_outcome"),
                            },
                        )
                    else:
                        event_kind = (
                            RuntimeEventKind.TOOL_CALL_BLOCKED
                            if result.metadata.get("policy_outcome") == "blocked"
                            else RuntimeEventKind.TOOL_CALL_FAILED
                        )
                        yield self._runtime_event(
                            event_kind,
                            step_index=step_index,
                            payload={
                                "tool_call_id": tool_result.tool_call_id,
                                "tool_name": tool_result.function_name,
                                "success": False,
                                "error": result.error,
                                "metadata": result.metadata,
                                "policy_outcome": result.metadata.get("policy_outcome"),
                            },
                        )

                    tool_msg = Message(
                        role="tool",
                        content=result.content if result.success else f"Error: {result.error}",
                        tool_call_id=tool_result.tool_call_id,
                        name=tool_result.function_name,
                    )
                    self.messages.append(tool_msg)
                    for checkpoint_event in await self._checkpoint_events(step, "tool_result"):
                        yield checkpoint_event

                if self._check_cancelled():
                    self._cleanup_incomplete_messages()
                    for checkpoint_event in await self._checkpoint_events(step, "cancelled"):
                        yield checkpoint_event
                    cancel_msg = "Task cancelled by user."
                    yield self._runtime_event(
                        RuntimeEventKind.STEP_COMPLETED,
                        step_index=step_index,
                        payload={"step_id": step_id, "stop_reason": "cancelled"},
                    )
                    yield self._runtime_event(
                        RuntimeEventKind.RUN_CANCELLED,
                        step_index=step_index,
                        payload={"final_output": cancel_msg},
                    )
                    return
            else:
                for tool_call in response.tool_calls:
                    tool_call_id = tool_call.id
                    function_name = tool_call.function.name
                    arguments = tool_call.function.arguments

                    yield self._runtime_event(
                        RuntimeEventKind.TOOL_CALL_STARTED,
                        step_index=step_index,
                        payload={
                            "tool_call_id": tool_call_id,
                            "tool_name": function_name,
                            "arguments": arguments,
                        },
                    )

                    result = await self.tool_runtime.execute(function_name, arguments)
                    for runtime_event in self.runtime_context.drain_runtime_events():
                        yield runtime_event

                    if result.success:
                        yield self._runtime_event(
                            RuntimeEventKind.TOOL_CALL_COMPLETED,
                            step_index=step_index,
                            payload={
                                "tool_call_id": tool_call_id,
                                "tool_name": function_name,
                                "success": True,
                                "content": result.content,
                                "metadata": result.metadata,
                                "policy_outcome": result.metadata.get("policy_outcome"),
                            },
                        )
                    else:
                        event_kind = (
                            RuntimeEventKind.TOOL_CALL_BLOCKED
                            if result.metadata.get("policy_outcome") == "blocked"
                            else RuntimeEventKind.TOOL_CALL_FAILED
                        )
                        yield self._runtime_event(
                            event_kind,
                            step_index=step_index,
                            payload={
                                "tool_call_id": tool_call_id,
                                "tool_name": function_name,
                                "success": False,
                                "error": result.error,
                                "metadata": result.metadata,
                                "policy_outcome": result.metadata.get("policy_outcome"),
                            },
                        )

                    # Add tool result message
                    tool_msg = Message(
                        role="tool",
                        content=result.content if result.success else f"Error: {result.error}",
                        tool_call_id=tool_call_id,
                        name=function_name,
                    )
                    self.messages.append(tool_msg)
                    for checkpoint_event in await self._checkpoint_events(step, "tool_result"):
                        yield checkpoint_event

                    # Check for cancellation after each tool execution
                    if self._check_cancelled():
                        self._cleanup_incomplete_messages()
                        for checkpoint_event in await self._checkpoint_events(step, "cancelled"):
                            yield checkpoint_event
                        cancel_msg = "Task cancelled by user."
                        yield self._runtime_event(
                            RuntimeEventKind.STEP_COMPLETED,
                            step_index=step_index,
                            payload={"step_id": step_id, "stop_reason": "cancelled"},
                        )
                        yield self._runtime_event(
                            RuntimeEventKind.RUN_CANCELLED,
                            step_index=step_index,
                            payload={"final_output": cancel_msg},
                        )
                        return

            yield self._runtime_event(
                RuntimeEventKind.STEP_COMPLETED,
                step_index=step_index,
                payload={"step_id": step_id, "stop_reason": "tool_calls"},
            )

            step += 1

        # Max steps reached
        error_msg = f"Task couldn't be completed after {self.max_steps} steps."
        for checkpoint_event in await self._checkpoint_events(step, "max_steps"):
            yield checkpoint_event
        yield self._runtime_event(
            RuntimeEventKind.RUN_MAX_STEPS,
            payload={"steps": step, "final_output": error_msg},
        )
        return

    def get_history(self) -> list[Message]:
        """Get message history."""
        return self.messages.copy()
