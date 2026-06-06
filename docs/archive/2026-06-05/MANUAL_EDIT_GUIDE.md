# 人工修改指南 - agent.py

## 位置
文件: mini_agent/agent.py
行数: 515-593

## 要删除的代码（从第515行开始）

```python
            # Execute tool calls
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
```

## 替换为以下代码

```python
        # Execute tool calls (with optional concurrency)
            if (self.use_concurrent_tools and 
         self.concurrent_executor and 
              should_use_concurrent_execution(response.tool_calls)):
                
                # CONCURRENT PATH
                tool_call_results = await self.concurrent_executor.execute_concurrent(
                    response.tool_calls, step_index
              )
                
                for tool_call_result in tool_call_results:
                    tool_call_id = tool_call_result.tool_call_id
                  function_name = tool_call_result.function_name
                 result = tool_call_result.result
                    
                    yield self._runtime_event(
                  RuntimeEventKind.TOOL_CALL_STARTED,
                step_index=step_index,
               payload={
                   "tool_call_id": tool_call_id,
                          "tool_name": function_name,
                        "arguments": {},
                        },
                )
                    
             for runtime_event in tool_call_result.runtime_events:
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
            
           tool_msg = Message(
              role="tool",
            content=result.content if result.success else f"Error: {result.error}",
             tool_call_id=tool_call_id,
                 name=function_name,
       )
            self.messages.append(tool_msg)
                    for checkpoint_event in await self._checkpoint_events(step, "tool_result"):
                      yield checkpoint_event
                
       else:
             # SERIAL PATH (original logic)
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
```

## 修改后执行

```bash
# 格式化代码
black mini_agent/agent.py

# 验证语法
python -m py_compile mini_agent/agent.py

# 测试
python test_concurrent.py
```

## 注意事项

1. **保持缩进一致** - 使用4个空格
2. **if/else对齐** - if和else在同一缩进级别
3. **保存前检查** - 确保没有混用tab和空格
