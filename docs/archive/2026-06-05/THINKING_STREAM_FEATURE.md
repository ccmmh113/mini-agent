# 思考过程流式输出功能交付文档

## 修改日期
2026-06-05

## 问题描述
Agent 执行时只显示"正在思考，按 Esc 可中断"，但用户看不到具体的思考过程，导致体验不佳。

## 根本原因
1. 配置文件中 `disable_thinking: true` 禁用了模型的思考内容生成
2. 缺少 `show_thinking: true` 配置来启用思考内容的显示
3. `ConsoleRuntimeEventConsumer` 没有处理 `ASSISTANT_THOUGHT` 事件
4. `AgentRenderer` 缺少 `assistant_thought()` 方法

## 解决方案

### 1. 修改配置文件
**文件**: `configs/deepseek.yaml`

**修改内容**:
```yaml
disable_thinking: false    # 从 true 改为 false
show_thinking: true        # 新增：启用思考内容显示
log_thinking: true         # 新增：在日志中记录思考内容
```

### 2. 添加事件处理
**文件**: `mini_agent/runtime_consumers.py`

**位置**: 第 71-75 行（在 `ASSISTANT_MESSAGE` 处理之后）

**新增代码**:
```python
if event.kind is RuntimeEventKind.ASSISTANT_THOUGHT:
    text = str(event.payload.get("text") or "")
    if text:
        self.renderer.assistant_thought(text)
    return None
```

### 3. 添加渲染方法
**文件**: `mini_agent/ui/renderers/agent_renderer.py`

**位置**: 第 122-124 行（在 `thinking()` 方法之后）

**新增代码**:
```python
def assistant_thought(self, text: str) -> None:
    """Render assistant's thinking process (alias for thinking method)."""
    self.thinking(text)
```

## 修改后的效果

启动 Agent 后，执行任务时会显示：

```
Agent › 正在思考，按 Esc 可中断

💭 Thinking:
用户要求检查 agent.py 文件是否有 bug。我需要：
1. 读取 agent.py 文件的内容
2. 分析代码逻辑，查找潜在问题
3. 检查常见的 Python 错误模式
...

[开始执行工具调用]
```

用户可以实时看到：
- Agent 的思考过程
- 决策逻辑
- 计划执行的步骤

## 使用方法

1. 重启 mini-agent CLI
2. 输入任务，例如："帮我检查 agent.py 文件是否有 bug"
3. 观察思考过程的实时输出

## 验证方法

```bash
# 1. 验证配置
grep -E "^(disable_thinking|show_thinking|log_thinking):" configs/deepseek.yaml

# 2. 验证语法
python -m py_compile mini_agent/runtime_consumers.py
python -m py_compile mini_agent/ui/renderers/agent_renderer.py

# 3. 启动 Agent 测试
mini-agent
```

## 相关文件清单
1. `configs/deepseek.yaml` - 配置文件
2. `mini_agent/runtime_consumers.py` - 事件消费者
3. `mini_agent/ui/renderers/agent_renderer.py` - 渲染器

## 注意事项
- 思考内容会增加终端输出量，但提升了透明度
- 思考内容不会保存在对话历史中（`preserve_thinking: false`）
- 可通过日志文件查看完整的思考记录（`log_thinking: true`）
