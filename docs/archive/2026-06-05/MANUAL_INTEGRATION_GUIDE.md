# 并发工具执行集成指南

## 文件：mini_agent/agent.py

### 修改1：添加Import（第8行之后）

在 `from .checkpoint import CheckpointStore` 之后添加：

```python
from .concurrent_tools import ConcurrentToolExecutor, should_use_concurrent_execution
```

**位置**：第8-9行之间

---

### 修改2：添加__init__参数（第52行附近）

在 `__init__` 方法的参数列表中，`trace_recorder: TraceRecorder | None = None,` 之后添加：

```python
use_concurrent_tools: bool = True,
max_concurrent_tools: int = 5,
```

**位置**：找到 `trace_recorder: TraceRecorder | None = None,`，在它下面添加两行

---

### 修改3：初始化执行器（第70行附近）

在 `self.tool_runtime = ToolRuntime(self.tools, self.runtime_context)` 之后，  
`self.workspace_dir = self.runtime_context.workspace_dir` 之前，添加：

```python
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
```
**位置**：找到 `self.tool_runtime = ToolRuntime(...)`，在它和 `self.workspace_dir` 之间插入

**注意**：缩进是8个空格（两层缩进）

---

### 修改4：工具执行循环（第514行附近）

找到这段代码：
```python
# Execute tool calls
for tool_call in response.tool_calls:
```

**改成**：

```python
# Execute tool calls
if self.use_concurrent_tools and should_use_concurrent_execution(response.tool_calls):
    # Concurrent execution
    tool_results = await self.concurrent_executor.execute_concurrent(response.tool_calls, step_index)
    
    # Process results
    for tool_result in tool_results:
        for runtime_event in tool_result.runtime_events:
            yield runtime_event
        
        result = tool_result.result
        tool_msg = Message(
            role="tool",
            content=result.content if result.success else f"Error: {result.error}",
            tool_call_id=tool_result.tool_call_id,
            name=tool_result.function_name,
        )
        self.messages.append(tool_msg)
      for checkpoint_event in await self._checkpoint_events(step, "tool_result"):
         yield checkpoint_event
else:
    # Sequential execution (original code)
    for tool_call in response.tool_calls:
```

**然后**：把原来 `for tool_call in response.tool_calls:` 下面的所有代码（约70行）向右缩进4个空格（因为它们现在在else块里）

**注意**：
- `# Execute tool calls` 这行保持12个空格
- `if ...` 这行是12个空格
- `# Concurrent execution` 这行是16个空格（if块内）
- `for tool_call in response.tool_calls:` 这行是16个空格（else块内）
- 原来for循环体的代码要从16空格变成20空格

---

## 验证

修改完成后运行：

```bash
python -c "import ast; ast.parse(open('mini_agent/agent.py', encoding='utf-8').read()); print('✓ Syntax OK')"
```

如果没有输出错误，说明语法正确。
---

## 缩进参考

如果你的IDE支持显示空格，确保：
- 类的方法定义：4空格
- 方法体内的代码：8空格
- 方法内的if/for：12空格
- if/for块内的代码：16空格
- 嵌套if/for块内的代码：20空格

**重要**：这个项目使用空格缩进，不要用Tab！
