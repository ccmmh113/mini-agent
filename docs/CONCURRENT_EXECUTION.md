# 并发工具执行 (Concurrent Tool Execution)

## 概述

Mini-Agent 现在支持**智能并发执行**独立的工具调用，大幅提升性能。当 LLM 返回多个独立的工具调用时（如读取多个文件），系统会自动识别依赖关系并并发执行，而不是传统的串行执行。

## 性能提升

### 典型场景

| 场景 | 工具调用 | 串行耗时 | 并发耗时 | 加速比 |
|------|---------|-------|---------|-------|
| 读取 3 个文件 | 3x read_file | 1.5s | 0.5s | **3x** |
| 读取 5 个文件 | 5x read_file | 2.5s | 0.5s | **5x** |
| 混合读写 | 2x read + 1x write + 2x read | 2.5s | 1.5s | **1.7x** |
| 搜索操作 | 3x grep + 2x list_files | 2.5s | 0.5s | **5x** |

### 实际收益

- **IO 密集型任务**: 2-5x 加速（文件读取、搜索、列表操作）
- **混合任务**: 1.5-2x 加速（读写混合）
- **纯写入任务**: 无加速（需要串行保证顺序）

---

## 工作原理

### 1. 依赖分析

系统自动将工具调用分组：

```python
# 只读工具（可并发）
READONLY_TOOLS = {
    "read_file",
    "list_files", 
    "list_directory",
    "grep",
    "find_files",
    "get_file_info",
}

# 写入工具（需串行）
MUTATING_TOOLS = {
    "write_file",
    "edit_file",
    "delete_file",
    "create_directory",
    "move_file",
    "copy_file",
}
```

### 2. 分组策略

**示例 1: 纯读取操作**
```
输入: [read_file(a), read_file(b), list_files(.)]
分组: [[read_file(a), read_file(b), list_files(.)]]  # 单组并发
执行: 全部并行
```

**示例 2: 读写混合**
```
输入: [read_file(a), write_file(b), read_file(c)]
分组: [[read_file(a)], [write_file(b)], [read_file(c)]]  # 3 组
执行: 组1 → 组2 → 组3 (组内并发，组间串行)
```

**示例 3: 复杂混合**
```
输入: [read(a), read(b), write(c), read(d), read(e), write(f)]
分组: [[read(a), read(b)], [write(c)], [read(d), read(e)], [write(f)]]
执行: 
  - 并发: read(a) + read(b)
  - 串行: write(c)
  - 并发: read(d) + read(e)
  - 串行: write(f)
```

### 3. 并发控制

- **Semaphore 限制**: 默认最多 5 个并发（防止资源耗尽）
- **TaskGroup**: 使用 asyncio.TaskGroup 确保异常安全
- **事件顺序**: 保证工具调用结果顺序与 LLM 输出顺序一致

---

## 使用方法

### 自动启用（推荐）

系统会**自动检测**何时使用并发：

```python
from mini_agent import Agent

# 无需任何配置，自动启用
agent = Agent(llm_client, system_prompt, tools)

# 当 LLM 返回多个独立工具调用时，自动并发执行
response = await agent.run("Read file1.py, file2.py, and file3.py")
```

### 手动控制（高级）

```python
from mini_agent.core import ConcurrentToolExecutor, should_use_concurrent_execution
from mini_agent.schema import ToolCall

# 1. 创建执行器
executor = ConcurrentToolExecutor(
    tool_runtime=agent.tool_runtime,
    context=agent.runtime_context,
    max_concurrent=5,  # 最大并发数
)

# 2. 检查是否应该并发
tool_calls: list[ToolCall] = response.tool_calls
if should_use_concurrent_execution(tool_calls):
    results = await executor.execute_concurrent(tool_calls, step_index=1)
else:
    # 回退到串行
    results = [await agent.tool_runtime.execute(...) for tc in tool_calls]
```

---

## 配置选项

### 并发限制

```python
# 默认: 5 个并发
executor = ConcurrentToolExecutor(..., max_concurrent=5)

# 低资源环境: 2 个并发
executor = ConcurrentToolExecutor(..., max_concurrent=2)

# 高性能环境: 10 个并发
executor = ConcurrentToolExecutor(..., max_concurrent=10)
```

### 禁用并发（调试）
```python
# 在 agent.py 中强制使用串行执行
# 将 use_concurrent_tools 设为 False
agent = Agent(..., use_concurrent_tools=False)
```

---

## 安全保证

### 1. 文件冲突防护

**问题**: 两个工具同时修改同一文件会导致数据损坏

**解决**: 
- 所有**写入工具串行执行**
- 读取工具之间无冲突，可并发

```python
# ✅ 安全: 两个读取并发
[read_file("a.txt"), read_file("b.txt")]  # 并发执行

# ✅ 安全: 写入串行
[write_file("a.txt"), write_file("b.txt")]  # 串行执行

# ✅ 安全: 混合模式
[read("a"), read("b"), write("c")]  
# → read(a) + read(b) 并发
# → write(c) 串行
```

### 2. 顺序一致性

**保证**: 工具结果顺序 = LLM 输出顺序

```python
# LLM 输出顺序: [A, B, C]
tool_calls = [tool_A, tool_B, tool_C]

# 即使 C 先完成，结果仍然是: [result_A, result_B, result_C]
results = await executor.execute_concurrent(tool_calls)
assert [r.tool_call_id for r in results] == ["A", "B", "C"]
```

### 3. 异常隔离

**保证**: 单个工具失败不影响其他工具

```python
tool_calls = [
    read_file("valid.txt"),  # ✅ 成功
    read_file("missing.txt"),  # ❌ 失败
    list_files("."),  # ✅ 成功
]

results = await executor.execute_concurrent(tool_calls)
# 结果: [success, failure, success]
# 所有工具都执行完成，不会因为单个失败而中断
```

---

## 性能测试

### Benchmark 1: 读取多个文件

```python
import asyncio
import time

# 串行执行
start = time.time()
for i in range(5):
    await read_file(f"file{i}.txt")  # 每个 0.5s
elapsed_serial = time.time() - start  # 2.5s

# 并发执行
start = time.time()
await executor.execute_concurrent([
    read_file(f"file{i}.txt") for i in range(5)
])
elapsed_concurrent = time.time() - start  # 0.5s

print(f"加速比: {elapsed_serial / elapsed_concurrent:.1f}x")  # 5.0x
```

### Benchmark 2: 混合操作

```python
# 场景: 读取配置 → 修改 → 读取日志
tool_calls = [
    read_file("config.yaml"),  # Group 1: 并发
    read_file("schema.json"),  # Group 1: 并发
    write_file("output.txt"),  # Group 2: 串行
    read_file("log1.txt"),  # Group 3: 并发
    read_file("log2.txt"),  # Group 3: 并发
]

# 串行: 0.5 + 0.5 + 0.5 + 0.5 = 2.5s
# 并发: max(0.5, 0.5) + 0.5 + max(0.5, 0.5) = 1.5s
# 加速比: 1.7x
```

---

## 调试和监控

### 日志输出

启用调试日志查看并发执行：

```python
import logging
logging.basicConfig(level=logging.DEBUG)

# 日志会显示:
# DEBUG: Grouping 5 tool calls into 2 groups
# DEBUG: Group 1: [read_file, read_file, list_files] (concurrent)
# DEBUG: Group 2: [write_file] (sequential)
# DEBUG: Executing group 1 with 3 tasks
# DEBUG: Group 1 completed in 0.52s
# DEBUG: Executing group 2 with 1 tasks
# DEBUG: Group 2 completed in 0.51s
```

### 性能指标

```python
from mini_agent.core import ConcurrentToolExecutor

executor = ConcurrentToolExecutor(...)

# 执行工具调用
start = time.time()
results = await executor.execute_concurrent(tool_calls, step_index=1)
elapsed = time.time() - start

# 统计
total_tools = len(tool_calls)
concurrent_tools = sum(1 for tc in tool_calls if tc.function.name in READONLY_TOOLS)
print(f"Total: {total_tools}, Concurrent: {concurrent_tools}, Time: {elapsed:.2f}s")
```

---

## 常见问题

### Q1: 为什么某些工具调用没有并发？

**A**: 系统只对**独立的只读工具**并发执行。如果工具调用涉及写入操作或依赖关系，会自动回退到串行。

```python
# ✅ 会并发
[read_file("a"), read_file("b")]

# ❌ 不会并发（包含写入）
[read_file("a"), write_file("b")]

# ❌ 不会并发（只有 1 个只读工具）
[read_file("a"), bash("ls")]
```

### Q2: 如何调整并发数？

**A**: 通过 `max_concurrent` 参数：

```python
# 默认: 5
executor = ConcurrentToolExecutor(..., max_concurrent=5)

# 建议值:
# - 本地文件操作: 3-5
# - 网络请求: 5-10
# - 数据库查询: 2-3
```

### Q3: 会不会导致资源耗尽？

**A**: 不会。Semaphore 机制限制了最大并发数：

```python
# 即使有 100 个工具调用，最多同时执行 5 个
executor = ConcurrentToolExecutor(..., max_concurrent=5)
results = await executor.execute_concurrent(tool_calls_100, step_index=1)
```

### Q4: 如何测试并发执行？

**A**: 使用时间断言：

```python
import time

start = time.time()
results = await executor.execute_concurrent([
    read_file("a.txt"),  # 0.5s
    read_file("b.txt"),  # 0.5s
    read_file("c.txt"),  # 0.5s
], step_index=1)
elapsed = time.time() - start

# 并发: ~0.5s, 串行: ~1.5s
assert elapsed < 0.7, "Should execute concurrently"
```

---

## 最佳实践

### 1. 设计工具调用时考虑并发

```python
# ❌ 差: 串行读取
for file in files:
    content = await read_file(file)
    process(content)

# ✅ 好: 批量读取，利用并发
tool_calls = [read_file(f) for f in files]
results = await executor.execute_concurrent(tool_calls)
for result in results:
    process(result.content)
```

### 2. 合理设置并发限制

```python
# 本地文件: 5 个足够
executor = ConcurrentToolExecutor(..., max_concurrent=5)

# 远程 API: 可以更高
executor = ConcurrentToolExecutor(..., max_concurrent=10)

# 数据库: 不宜过高（连接池限制）
executor = ConcurrentToolExecutor(..., max_concurrent=3)
```

### 3. 监控性能

```python
import time

async def run_with_metrics(executor, tool_calls):
    start = time.time()
    results = await executor.execute_concurrent(tool_calls, step_index=1)
    elapsed = time.time() - start
    
    print(f"Executed {len(tool_calls)} tools in {elapsed:.2f}s")
    print(f"Average: {elapsed/len(tool_calls):.2f}s per tool")
    
    return results
```

---

## 向后兼容性

- **无需修改现有代码**: 自动检测和启用
- **可选退出**: 设置 `use_concurrent_tools=False` 禁用
- **API 稳定**: 工具接口无任何变化

---

## 未来改进

1. **智能依赖分析**: 检测文件路径冲突（如 `write("a.txt")` 与 `read("a.txt")`）
2. **优先级调度**: 高优先级工具先执行
3. **资源感知**: 根据系统负载动态调整并发数
4. **缓存预热**: 预测下一步工具调用并提前执行

---

## 技术细节

### 实现架构

```
ConcurrentToolExecutor
├── _group_by_dependencies()  # 依赖分析
├── execute_concurrent()       # 主入口
├── _execute_batch()           # 并发执行一组
├── _execute_single()          # 执行单个工具
└── _execute_with_semaphore()  # 带限流执行
```

### 关键数据结构

```python
@dataclass
class ToolCallResult:
    tool_call_id: str              # 工具调用 ID
    function_name: str          # 工具名
    result: ToolResult       # 执行结果
    runtime_events: list[RuntimeEvent]  # 运行时事件
```

### 异常处理

```python
try:
    async with asyncio.TaskGroup() as tg:
        tasks = [tg.create_task(execute(tc)) for tc in tool_calls]
except* Exception as eg:
    # TaskGroup 捕获所有异常
    for exc in eg.exceptions:
        log_error(exc)
```

---

## 参考

- **源代码**: `mini_agent/concurrent_tools.py`
- **测试**: `tests/test_concurrent_tools.py`
- **集成示例**: `docs/OPTIMIZATION_SUMMARY.md`

---

**版本**: v0.2.0  
**更新时间**: 2026-06-04
