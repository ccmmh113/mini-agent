# Agent 可靠性改进方案

## 背景

通过分析实际运行日志，发现 Agent 在工具使用和结论可信度方面存在以下问题：

1. **工具证据链断裂**：声称完成操作但实际工具调用失败
2. **路径定位延迟**：先使用错误路径，事后才发现
3. **截断检测缺失**：读取被截断的文件但未意识到
4. **测试执行缺失**：分析代码质量时未运行测试
5. **结论置信度不当**：基于不完整信息给出强结论

---

## 现有机制分析

### 已实现：工具结果落盘（Tool Result Spill）

**位置**: `mini_agent/summarizer.py` (MessageCompactor)

**机制**:
```python
# Line 30-31
TOOL_RESULT_SPILL_HEADER = "[Tool result stored on disk:"
MICRO_COMPACT_HEADER = "[Old tool result content shortened:"

# Line 333-373: _spill_tool_result() 和 _format_spill_marker()
# 当工具结果超过 64KB 时，自动落盘到:
# .mini_agent/tool-results/step-{idx}-{call_id}-{tool_name}.txt
```

**Spill Marker 格式**:
```
[Tool result stored on disk: tool=read_file, tool_call_id=call_123, 
original_bytes=128000, path=.mini_agent/tool-results/step-5-call_123-read_file.txt. 
Use read_file(path, offset, limit) to inspect specific ranges.]

[Preview head]
<前 350 字符>

[Preview tail]
<后 350 字符>
```

**优点**:
- ✅ 自动触发，无需 Agent 手动判断
- ✅ 提供 preview 和完整文件路径
- ✅ 明确告知如何检索完整内容

**不足**:
- ⚠️ Agent 可能忽略 marker 中的指引
- ⚠️ 没有强制要求 Agent 承认信息不完整

---

## 改进方案

### 1. 工具失败强提示（Tool Failure Awareness）

#### 问题
```
Tool call: read_file("nonexistent.py")
Tool result: success=False, error="File not found"
Agent response: "根据文件内容分析..." ❌ 基于失败工具继续推理
```

#### 解决方案 A: 增强失败消息格式

**位置**: `mini_agent/agent.py` Line 583-589

**当前代码**:
```python
tool_msg = Message(
    role="tool",
    content=result.content if result.success else f"Error: {result.error}",
    tool_call_id=tool_result.tool_call_id,
    name=tool_result.function_name,
)
```

**改进后**:
```python
if result.success:
    content = result.content
else:
    # 强化错误提示
    content = (
        f"⚠️ TOOL EXECUTION FAILED ⚠️\n"
        f"Tool: {tool_result.function_name}\n"
        f"Error: {result.error}\n\n"
        f"❌ This tool call did NOT succeed.\n"
        f"❌ You do NOT have the data this tool was supposed to provide.\n"
        f"❌ Any conclusions based on this result would be INVALID.\n\n"
        f"Next steps:\n"
        f"  1. Acknowledge this failure explicitly\n"
        f"  2. Diagnose why it failed (wrong path? permission? file doesn't exist?)\n"
        f"  3. Retry with corrected parameters OR use an alternative approach\n"
    )

tool_msg = Message(
    role="tool",
    content=content,
    tool_call_id=tool_result.tool_call_id,
    name=tool_result.function_name,
)
```

#### 解决方案 B: System Prompt 增强

**位置**: `mini_agent/agent.py` 或配置文件

**添加到 System Prompt**:
```markdown
## Tool Failure Handling

When a tool call fails (you see "⚠️ TOOL EXECUTION FAILED"):
1. STOP immediately - do NOT continue analysis as if the tool succeeded
2. State explicitly: "The tool call failed: [reason]"
3. Do NOT make assumptions about what the tool would have returned
4. Either retry with corrected parameters, or pivot to a different approach

Example:
❌ Bad: "根据 agent.py 的内容，我发现..." (when read_file failed)
✅ Good: "read_file 失败，因为路径错误。我需要先找到正确的文件路径。"
```

---

### 2. 路径验证工具（Path Verification Tool）

#### 问题
```
read_file("agent_render.py") → FileNotFoundError
read_file("agent_renderer.py") → Success
```
浪费了一次 LLM 调用和用户时间。

#### 解决方案：新增 verify_path 工具

**位置**: `mini_agent/tools/file_tools.py`

**新增工具**:
