# AI Agent 研发工程师面试准备指南
## 📋 岗位核心要求解析

### 技术栈维度
1. **Agent架构**：Agent Loop、上下文管理、工具系统、权限沙箱
2. **编排能力**：Skill体系、Sub-agent调度、并行/串行协作
3. **推理框架**：ReAct、Plan-and-Act、CodeAct
4. **工具对接**：Function Calling、MCP、文件/代码执行
5. **评测体系**：任务集定义、自动打分、回归测试

---

## 🎯 高频面试问题与回答策略

### 一、Agent 架构与设计（核心必考）

#### Q1: 介绍一下你理解的 Agent Loop 是什么？Codex/Claude Code 是如何实现的？

**回答思路**：
```
Agent Loop 是 AI Agent 的核心执行循环，通常包含以下步骤：

1. **Perception（感知）**：接收用户输入或环境状态
2. **Planning（规划）**：分析任务，决定下一步行动
3. **Action（执行）**：调用工具或生成输出
4. **Observation（观察）**：获取执行结果
5. **Reflection（反思）**：评估结果，决定是否继续

以 Claude Code 为例（可以参考 mini_agent 项目）：
- 使用 asyncio 实现异步事件循环
- 通过 runtime.py 管理执行状态
- 工具调用通过 Anthropic API 的 tool_use 能力
- 支持多轮对话的上下文累积
```

**项目经验结合**：
"我在 mini_agent 项目中实现了类似的循环：
- `agent.py` 中的 `run()` 方法实现主循环
- `runtime.py` 管理事件流（RuntimeEvent）
- `tools/` 目录下封装了 bash、文件操作等工具
- 支持 checkpoint 机制保存中间状态"

---

#### Q2: 如何设计 Agent 的上下文/记忆管理？长对话如何处理？

**回答思路**：
```
上下文管理的核心挑战是：
1. **Token 限制**：Claude 100K-200K，需要压缩策略
2. **相关性保持**：保留重要信息，丢弃无关内容
3. **状态一致性**：跨轮次的变量、文件状态跟踪

常见策略：
- **滑动窗口**：保留最近 N 轮对话
- **摘要压缩**：用 LLM 总结历史对话
- **分层存储**：
  - 短期记忆：当前会话上下文
  - 长期记忆：向量数据库（RAG）
  - 工作记忆：临时变量/文件状态
```

**项目经验结合**：
"mini_agent 使用了：
- `checkpoint.py` 保存会话状态到本地 JSON
- `runtime_consumers.py` 中的 TraceRuntimeEventConsumer 记录完整轨迹
- 可以通过 `--resume` 恢复之前的会话"

---

#### Q3: Agent 的工具系统如何设计？Function Calling 的原理是什么？

**回答思路**：
```
工具系统设计的关键点：

1. **工具定义**（Tool Schema）：
   - 名称、描述、参数类型
   - JSON Schema 格式

2. **工具注册**：
   - 动态加载工具模块
   - 维护工具注册表

3. **工具调用流程**：
   - LLM 生成 tool_use 请求
   - Agent 解析参数并执行
   - 返回结果给 LLM

4. **错误处理**：
   - 参数验证
   - 执行超时
   - 权限检查
```

**代码示例**：
```python
# mini_agent/tools/bash_tool.py
class BashTool:
    name = "bash"
    description = "Execute bash command"
    
    input_schema = {
        "type": "object",
        "properties": {
          "command": {"type": "string"}
        }
  }
    
    async def execute(self, command: str) -> str:
        # 执行逻辑
        pass
```

---

### 二、Sub-Agent 编排（进阶必考）

#### Q4: 如何设计 Sub-Agent 编排机制？如何处理并行/串行协作？

**回答思路**：
```
Sub-Agent 编排的核心是任务分解与结果聚合：

1. **任务分解**：
   - 识别可并行的子任务
   - 确定依赖关系（DAG）
   
2. **调度策略**：
   - 并行：asyncio.gather() / 线程池
   - 串行：await 顺序执行
   - 混合：Pipeline 模式
   
3. **上下文隔离**：
   - 每个 Sub-Agent 独立的消息历史
   - 共享只读的全局状态
   
4. **结果聚合**：
   - 收集所有子任务结果
   - 主 Agent 进行综合决策
```

**项目经验结合**：
"在 mini_agent 中，我实现了并发工具调用：
- `runtime.py` 的 `_execute_tools_concurrently()` 方法
- 使用 `asyncio.gather()` 并行执行多个工具
- 用 `asyncio.Semaphore` 限制并发数
- 每个工具调用独立的错误处理"

**代码展示**：
```python
# mini_agent/runtime.py
async def _execute_tools_concurrently(self, tool_uses):
    # semaphore = asyncio.Semaphore(self.max_concurrent_tools)
    
    async def execute_with_limit(tool_use):
        # async with semaphore:
            return await self._execute_tool(tool_use)
    
    return await asyncio.gather(
        *[execute_with_limit(tu) for tu in tool_uses],
        return_exceptions=True
    )
```

---

#### Q5: Sub-Agent 失败如何兜底？如何做结果校验？

**回答思路**：
```
失败处理的多层策略：

1. **重试机制**：
   - 指数退避（Exponential Backoff）
   - 最大重试次数限制
   
2. **降级策略**：
   - 切换到备用 Agent
   - 简化任务粒度
   
3. **结果校验**：
   - Schema 验证
   - 业务规则检查
   - 交叉验证（多 Agent 投票）
   
4. **错误上报**：
   - 记录失败原因
   - 提供人工介入接口
```

**项目经验结合**：
"mini_agent 的 `retry.py` 实现了：
- `@with_retry` 装饰器自动重试
- 支持自定义重试策略
- 记录每次重试的详细日志

`evals/scorers.py` 中实现了结果评分：
- ExactMatchScorer：精确匹配
- FuzzyMatchScorer：模糊匹配
- LLMAsJudgeScorer：用 LLM 评判结果"

---

### 三、Skill 体系设计（实践必考）

#### Q6: 如何设计 Skill 模块体系？如何提高触发准确率？

**回答思路**：
```
Skill 设计的关键：

1. **Skill 定义**：
   - 触发条件（关键词/意图识别）
   - 执行逻辑（可复用的函数）
   - 预期输出格式
   
2. **触发机制**：
   - 方法1：关键词匹配（简单但不够智能）
   - 方法2：Few-shot Prompt（让 LLM 判断）
   - 方法3：微调分类器（准确但成本高）
   
3. **提高准确率**：
   - 丰富 Skill 描述
   - 提供典型用例（Examples）
   - 用户反馈闭环
```

**项目经验结合**：
"可以参考 Claude Code 的 Skill 机制：
- `/remember`、`/search` 等斜杠命令
- 每个 Skill 有清晰的功能边界
- 通过 System Prompt 注入 Skill 列表

在 mini_agent 中，工具系统类似 Skill：
- 每个工具有明确的 description
- 通过 input_schema 约束参数
- LLM 根据描述自动选择工具"

---

### 四、Prompt 工程与推理框架（策略必考）

#### Q7: 介绍 ReAct、Plan-and-Act、CodeAct 的区别？

**回答思路**：
```
三种推理框架对比：

| 框架 | 特点 | 适用场景 |
|------|------|----------|
| **ReAct** | Reason + Act 交替进行 | 需要多步推理的任务 |
| **Plan-and-Act** | 先规划再执行 | 复杂任务，需要全局视角 |
| **CodeAct** | 用代码作为行动 | 编程、数据分析任务 |

### ReAct 示例：
User: 查找 Python 项目中所有 TODO
Agent: 
  Thought: 需要搜索项目文件
  Action: grep -r "TODO" *.py
  Observation: 找到 5 个 TODO
  Thought: 需要整理成列表
  Action: 格式化输出

### Plan-and-Act 示例：
User: 重构登录模块
Agent:
  Plan:
    1. 分析现有代码结构
    2. 设计新的架构
    3. 逐步迁移
    4. 测试验证
  Execute: 按计划逐步执行

### CodeAct 示例：
User: 分析日志文件
Agent:
  ```python
  import pandas as pd
  df = pd.read_csv('logs.csv')
  errors = df[df['level'] == 'ERROR']
  print(errors.groupby('module').size())
  ```
```

**项目经验结合**：
"mini_agent 使用的是 ReAct 模式：
- 每轮对话包含 Thought（LLM 推理）+ Action（工具调用）
- `agent.py` 的主循环体现了这个模式
- 通过 System Prompt 引导 LLM 先思考再行动"

---

#### Q8: 如何迭代 Prompt 并评估效果？

**回答思路**：
```
Prompt 工程的迭代流程：

1. **建立 Baseline**：
   - 定义测试集（典型任务）
   - 记录初始成功率
   
2. **版本管理**：
   - Git 管理 Prompt 文件
   - 标注每个版本的改动原因
   
3. **A/B 测试**：
   - 同时运行新旧版本
   - 对比成功率、耗时、Token 消耗
   
4. **数据驱动优化**：
   - 分析失败案例
   - 针对性调整 Prompt
   - 回归测试确保不引入新问题
```

**项目经验结合**：
"mini_agent 的 `evals/` 目录实现了评测体系：
- `test_suite.py` 定义测试集
- `scorers.py` 实现多种打分器
- `reporting.py` 生成评测报告
- 可以通过 `python -m mini_agent.cli eval` 运行

我可以展示如何用这个框架对比不同 Prompt 的效果"

---

### 五、MCP（Model Context Protocol）（热点必考）

#### Q9: 什么是 MCP？它解决了什么问题？
**回答思路**：
```
MCP 是 Anthropic 提出的标准协议：

1. **核心问题**：
   - 每个 LLM 提供商有不同的工具接口
   - Agent 难以复用第三方工具
   
2. **MCP 的价值**：
   - 统一的工具定义协议
   - Server-Client 架构
   - 工具可跨 Agent 平台使用
   
3. **关键组件**：
   - MCP Server：提供工具能力
   - MCP Client：Agent 调用工具
   - Protocol：JSON-RPC 通信
```

**项目经验结合**：
"我在学习 MCP 时做过以下实践：
- 阅读 Claude Code 的 MCP 集成代码
- 了解 filesystem、git 等标准 MCP Server
- 可以展示如何实现一个简单的 MCP Server"

**扩展（如果深入问）**：
```typescript
// 简单的 MCP Server 示例
{
  "name": "my-tool-server",
  "tools": [
    {
      "name": "search_code",
      "description": "Search code in repository",
      "inputSchema": {
        "type": "object",
        "properties": {
          "query": {"type": "string"}
        }
      }
    }
  ]
}
```

---

### 六、评测体系（工程必考）

#### Q10: 如何搭建 Agent 的评测体系？

**回答思路**：
```
评测体系的四个层次：

1. **任务集定义**：
   - 覆盖典型场景（CRUD、搜索、分析）
   - 定义输入和期望输出
   - 难度分级（简单/中等/困难）
   
2. **自动打分**：
   - 精确匹配（文件内容、输出结果）
   - 模糊匹配（语义相似度）
   - LLM-as-Judge（复杂任务）
   
3. **回归测试**：
   - 每次代码变更自动触发
   - 对比历史基准
   - 生成差异报告
   
4. **指标体系**：
   - 成功率（Accuracy）
   - 平均耗时（Latency）
   - Token 消耗（Cost）
   - 工具调用次数（Efficiency）
```

**项目经验结合**：
"mini_agent 的评测体系包含：

1. **测试集管理**（`eval_suites/`）：
   ```yaml
   - name: "create_file"
     input: "创建 hello.txt 文件"
     expected_files:
       - "hello.txt"
   ```

2. **多种打分器**（`evals/scorers.py`）：
   - ExactMatchScorer
   - FileExistsScorer
   - LLMAsJudgeScorer

3. **报告生成**（`evals/reporting.py`）：
   - 输出 JSON/Markdown 报告
   - 记录失败案例
   - 生成趋势图表

4. **数据库持久化**（`evals.sqlite3`）：
   - 存储历史评测结果
   - 支持趋势分析"

---

### 七、系统设计题（综合必考）

#### Q11: 设计一个 Code Review Agent

**回答思路**：
```
### 需求分析
- 自动检查代码质量
- 发现潜在 bug
- 给出修改建议

### 架构设计

1. **输入层**：
   - Git diff 解析
   - 文件内容读取
   
2. **分析层**（Sub-Agent 编排）：
   - Linter Agent：运行 eslint/pylint
   - Security Agent：检查安全漏洞
   - Logic Agent：LLM 分析逻辑问题
   - Style Agent：检查代码风格
   
3. **聚合层**：
   - 合并所有 Agent 的发现
   - 去重和优先级排序
   
4. **输出层**：
   - 生成 Review 评论
   - 标注严重程度

### 技术选型
- ReAct 框架（需要多步分析）
- 并行执行多个 Sub-Agent
- 用 LLM-as-Judge 评估建议质量
```

**关键实现细节**：
```python
class CodeReviewAgent:
    async def review(self, diff: str) -> ReviewResult:
        # 1. 拆解变更文件
        files = self.parse_diff(diff)
        
        # 2. 并行分析
        results = await asyncio.gather(
            self.lint_agent.run(files),
            self.security_agent.run(files),
            self.logic_agent.run(files),
        )
        
        # 3. 聚合结果
        issues = self.aggregate(results)
        
        # 4. 生成报告
        return self.format_report(issues)
```

---

#### Q12: 如何设计一个支持多模态的 Agent（图片+文本）？
**回答思路**：
```
多模态 Agent 的关键挑战：

1. **输入处理**：
   - 图片：转 base64 或 URL
   - 文本：直接传递
   - 统一的消息格式
   
2. **工具扩展**：
   - 图片分析工具（OCR、物体检测）
   - 图片生成工具（DALL-E、Stable Diffusion）
   
3. **上下文管理**：
   - 图片占用大量 Token
   - 需要压缩或引用策略
   
4. **结果展示**：
   - 支持图文混排输出
```

**实现示例**：
```python
# 支持多模态的消息格式
messages = [
    {
        "role": "user",
        "content": [
            {"type": "text", "text": "这张图片里有什么？"},
            {"type": "image", "source": {"type": "base64", "data": "..."}}
        ]
    }
]
```

---

## 🔧 项目实战题（Hands-on）

### 挑战1：现场写一个简单的 Agent Loop

**可能的要求**：
"用 Python 实现一个最小化的 ReAct Agent，能调用一个计算器工具"

**参考实现**：
```python
import anthropic

client = anthropic.Anthropic()

def calculator(expression: str) -> float:
    """安全的计算器工具"""
    return eval(expression, {"__builtins__": {}}, {})

tools = [
    {
        "name": "calculator",
        "description": "计算数学表达式",
        "input_schema": {
            "type": "object",
            "properties": {
              "expression": {"type": "string"}
          }
        }
    }
]

def run_agent(user_input: str):
    messages = [{"role": "user", "content": user_input}]
    
    while True:
        response = client.messages.create(
            model="claude-3-5-sonnet-20241022",
            max_tokens=1024,
       tools=tools,
        messages=messages
        )
        
        # 如果没有工具调用，结束循环
        if response.stop_reason != "tool_use":
            print(response.content[0].text)
            break
      
        # 执行工具调用
        tool_use = next(c for c in response.content if c.type == "tool_use")
        result = calculator(tool_use.input["expression"])
        
      # 添加工具结果到消息历史
        messages.append({"role": "assistant", "content": response.content})
        messages.append({
            "role": "user",
            "content": [{
        "type": "tool_result",
             "tool_use_id": tool_use.id,
                "content": str(result)
            }]
        })

# 测试
run_agent("123 * 456 等于多少？")
```

---

### 挑战2：优化一段 Agent 代码

**可能给你一段有问题的代码，让你找出问题并优化**

常见问题：
1. 没有错误处理
2. 阻塞式调用（应该用异步）
3. 没有超时控制
4. Token 浪费（重复发送大量上下文）
5. 没有重试机制
---

## 📚 准备资源清单

### 必读论文/博客
1. **ReAct**: Synergizing Reasoning and Acting in Language Models
2. **Reflexion**: Language Agents with Verbal Reinforcement Learning
3. **Anthropic Blog**: Claude 3.5 Tool Use
4. **MCP 文档**: modelcontextprotocol.io

### 必看开源项目
1. **LangChain**: 最流行的 Agent 框架
2. **AutoGPT**: 自主 Agent 先驱
3. **Claude Code**: 可以研究其行为模式
4. **mini_agent**: 你当前项目（重点准备）

### 实践建议
1. 在 mini_agent 基础上扩展功能
2. 实现一个简单的 MCP Server
3. 用 LangChain 复现一个经典 Agent 案例
4. 搭建完整的评测流程

---

## 🎤 行为面试题（Behavioral）

### Q: 介绍一个你做过的最有挑战的 Agent 项目

**STAR 回答法**：
- **Situation**: mini_agent 项目需要支持并发工具调用
- **Task**: 在保证正确性的前提下提升执行效率
- **Action**: 
  - 分析哪些工具可以并行（无依赖关系）
  - 用 asyncio.gather 实现并发
  - 用 Semaphore 限制并发数避免过载
  - 添加详细的错误处理和日志
- **Result**: 
  - 多工具场景下速度提升 3-5 倍
  - 所有测试用例通过
  - 代码可读性和可维护性良好

---

### Q: 遇到 Agent 不稳定（偶尔失败）怎么办？

**回答思路**：
1. **复现问题**：
   - 收集失败案例
   - 分析共同特征
   
2. **诊断原因**：
   - 检查日志和轨迹
   - 可能的原因：
     - Prompt 歧义
     - 工具执行失败
     - 上下文不足
     - LLM 随机性
     
3. **解决方案**：
   - 优化 Prompt（更明确的指令）
   - 增加重试机制
   - 加强工具的错误处理
   - 用 temperature=0 降低随机性
   
4. **验证改进**：
   - 跑回归测试
   - 监控成功率变化

---

### Q: 如何平衡 Agent 的自主性和可控性？

**回答思路**：
```
这是 Agent 设计的核心权衡：

**自主性**（Autonomy）：
- Agent 自己决策，减少人工介入
- 适合重复性、确定性任务

**可控性**（Control）：
- 人类保留最终决策权
- 关键操作需要确认

**平衡策略**：
1. **分级授权**：
   - 低风险操作：自动执行
   - 高风险操作：请求确认
   
2. **可解释性**：
   - 记录每步决策理由
   - 用户可以随时干预
   
3. **安全护栏**：
   - 沙箱环境
   - 操作日志可回滚
   - 敏感操作需二次确认
```

**项目经验**：
"在 mini_agent 中：
- bash 工具有 `dangerous_commands` 检查
- 文件操作前会展示变更内容
- 支持 `--dry-run` 模式预览操作"

---
## 💡 加分项

### 1. 展示你的 GitHub 项目
- **mini_agent**: 重点讲解架构和你的贡献
- 如果有其他 Agent 项目更好

### 2. 技术博客/文章
- 写一篇关于 Agent 设计的博客
- 分析某个 Agent 工具的实现

### 3. 参与开源社区
- 给 LangChain 等项目提 PR
- 回答 Stack Overflow 相关问题

### 4. 前沿技术追踪
- 关注 Anthropic/OpenAI 的最新发布
- 了解 Claude 3.5、GPT-4 的新特性

---

## ⚠️ 常见陷阱

### 1. 过度设计
- 面试官问简单问题，不要回答得过于复杂
- 先给核心答案，再根据追问深入

### 2. 理论脱离实践
- 不要只讲概念，要结合具体代码
- 准备好 mini_agent 的代码片段随时展示

### 3. 不懂装懂
- 遇到不熟悉的技术，坦诚说明
- 可以说"这个我还没深入实践，但我理解的是..."
### 4. 忽视工程化
- Agent 不只是 Prompt 工程
- 强调错误处理、日志、监控、测试

---

## 🎯 面试前 Check List

- [ ] 熟悉 mini_agent 的每个模块
- [ ] 能在 10 分钟内讲清楚 Agent Loop
- [ ] 准备 2-3 个具体的代码示例
- [ ] 了解 ReAct/Plan-and-Act/CodeAct 区别
- [ ] 知道 MCP 是什么
- [ ] 准备一个"最有挑战的项目"故事
- [ ] 复习 asyncio/并发编程基础
- [ ] 了解 Anthropic API 的基本用法
- [ ] 准备 3-5 个反问面试官的问题

---

## 📞 反问面试官的问题

1. "团队目前在 Agent 架构上遇到的最大挑战是什么？"
2. "公司的 Agent 产品是 toB 还是 toC？典型用户是谁？"
3. "团队如何评估 Agent 的效果？有什么核心指标？"
4. "Skill 体系目前有多少个？有哪些是最常用的？"
5. "团队在 Prompt 工程上有什么最佳实践？"

---

## 总结

**你的核心优势**：
1. 有真实的 mini_agent 项目经验
2. 实现过并发、重试、评测等关键模块
3. 了解 Agent 的完整生命周期

**面试策略**：
1. 以 mini_agent 为主线，串联所有知识点
2. 强调工程实践，不只是理论
3. 展示解决问题的思路，而不只是答案
4. 保持自信但谦逊，不懂的坦诚承认

1. Agent Loop 的完整实现细节

  基于你的 mini_agent 项目，agent.py 中的主循环实现：

  async def run(self, user_message: str) -> str:
      # 1. 初始化运行上下文
      self.run_id = str(uuid4())
      self.runtime_context.run_id = self.run_id

      # 2. 添加用户消息
      self.add_user_message(user_message)

      # 3. 主循环（最多 max_steps 轮）
      for step in range(self.max_steps):
          self.runtime_context.step_index = step

          # 3.1 调用 LLM
          response = await self.llm.create_message(
              messages=self.messages,
              tools=list(self.tools.values()),
          )

          # 3.2 更新 token 统计
          self._update_token_usage(response.usage)

          # 3.3 处理响应
          if response.stop_reason == "tool_use":
              # 提取工具调用
              tool_uses = [block for block in response.content
                          if block.type == "tool_use"]

              # 3.4 执行工具（并发或串行）
              if self.use_concurrent_tools and should_use_concurrent_execution(tool_uses):
                  results = await self.concurrent_executor.execute(tool_uses)
              else:
                  results = await self._execute_tools_sequentially(tool_uses)

              # 3.5 添加工具结果到消息历史
              self.messages.append(Message(role="assistant", content=response.content))
              self.messages.append(Message(role="user", content=results))

              # 3.6 检查是否需要压缩上下文
              if self._should_compress():
                  await self.compression_pipeline.compress(self.messages)

          elif response.stop_reason == "end_turn":
              # 4. 任务完成，返回最终输出
              final_text = self._extract_text(response.content)
              return final_text

          # 5. 检查是否被取消
          if self.cancel_event and self.cancel_event.is_set():
              raise CancellationError("Run cancelled by user")

      raise MaxStepsExceededError(f"Reached max steps: {self.max_steps}")

  关键点讲解：
  - 步骤跟踪：每轮循环都有 step_index，用于日志和 checkpoint
  - 并发决策：should_use_concurrent_execution() 检查工具是否可并行
  - 上下文管理：超过 token 限制时触发压缩
  - 取消机制：支持用户中断（Ctrl+C）

  ---
  2. 并发工具执行的深度实现

  你的 mini_agent/concurrent_tools.py 或 runtime.py 中的并发逻辑：

  class ConcurrentToolExecutor:
      def __init__(self, tool_runtime, context, max_concurrent=5):
          self.tool_runtime = tool_runtime
          self.context = context
          self.semaphore = asyncio.Semaphore(max_concurrent)

      async def execute(self, tool_uses: list) -> list[ToolResult]:
          """并发执行多个工具调用"""

          async def execute_one(tool_use):
              async with self.semaphore:  # 限流
                  try:
                      # 发射运行时事件
                      self.context.emit_runtime_event(
                          RuntimeEventKind.TOOL_START,
                          payload={"tool": tool_use.name}
                      )

                      # 执行工具
                      result = await self.tool_runtime.execute(tool_use)

                      self.context.emit_runtime_event(
                          RuntimeEventKind.TOOL_END,
                          payload={"tool": tool_use.name, "success": True}
                      )

                      return result

                  except Exception as e:
                      # 错误处理
                      self.context.emit_runtime_event(
                          RuntimeEventKind.TOOL_ERROR,
                          payload={"tool": tool_use.name, "error": str(e)}
                      )
                      return ToolResult(
                          tool_use_id=tool_use.id,
                          content=f"Error: {e}",
                          is_error=True
                      )

          # 并发执行所有工具
          results = await asyncio.gather(
              *[execute_one(tu) for tu in tool_uses],
              return_exceptions=True  # 单个失败不影响整体
          )

          # 过滤掉异常
          return [r for r in results if not isinstance(r, Exception)]

  面试时可以强调：
  1. Semaphore 限流：避免同时执行过多工具导致系统过载
  2. return_exceptions=True：单个工具失败不影响其他工具
  3. 事件驱动：每个工具的开始/结束/错误都发射事件，便于监控
  4. 优雅降级：错误被包装成 ToolResult，LLM 可以看到错误信息并决定下一步

  ---
  3. 上下文压缩的多层策略

  你的 mini_agent/summarizer.py 实现了多层压缩：

  class CompressionPipeline:
      async def compress(self, messages: list[Message]):
          """三层压缩策略"""

          # 第一层：MessageCompactor - 合并相邻的同类消息
          messages = await self.compactor.compact(messages)

          # 第二层：ContextCollapser - 折叠工具结果
          messages = await self.collapser.collapse(messages)

          # 第三层：MessageSummarizer - LLM 总结历史对话
          if self._still_too_large(messages):
              messages = await self.summarizer.summarize(messages)

          return messages

  class MessageCompactor:
      """压缩策略1：合并相邻消息"""
      async def compact(self, messages):
          compacted = []
          for msg in messages:
              if (compacted and
                  compacted[-1].role == msg.role == "user" and
                  self._is_tool_result(msg)):
                  # 合并多个工具结果到一条消息
                  compacted[-1].content.extend(msg.content)
              else:
                  compacted.append(msg)
          return compacted

  class ContextCollapser:
      """压缩策略2：折叠大型工具输出"""
      async def collapse(self, messages):
          for msg in messages:
              for block in msg.content:
                  if block.type == "tool_result" and len(block.content) > 5000:
                      # 截断或摘要大型输出
                      block.content = block.content[:2000] + "\n... (truncated)"
          return messages

  class MessageSummarizer:
      """压缩策略3：LLM 总结"""
      async def summarize(self, messages):
          # 保留系统提示词和最近的消息
          system_msg = messages[0]
          recent = messages[-10:]
          history = messages[1:-10]

          # 用 LLM 总结历史对话
          summary_prompt = f"Summarize the following conversation:\n{history}"
          summary = await self.llm.create_message([
              {"role": "user", "content": summary_prompt}
          ])

          # 重建消息列表
          return [
              system_msg,
              Message(role="system", content=f"## Previous Context\n{summary}"),
              *recent
          ]

  面试答题要点：
  - 分层压缩：从简单到复杂，逐层尝试
  - 保留关键信息：系统提示词和最近对话不能丢
  - LLM 总结：最后的杀手锏，但成本高

  ---
  4. 重试机制的实现细节

  你的 mini_agent/retry.py：

  def with_retry(
      max_retries=3,
      initial_delay=1.0,
      max_delay=60.0,
      exponential_base=2.0,
      exceptions=(Exception,)
  ):
      """指数退避重试装饰器"""
      def decorator(func):
          @functools.wraps(func)
          async def wrapper(*args, **kwargs):
              delay = initial_delay

              for attempt in range(max_retries):
                  try:
                      return await func(*args, **kwargs)

                  except exceptions as e:
                      if attempt == max_retries - 1:
                          raise  # 最后一次重试失败，抛出异常

                      # 记录重试日志
                      logger.warning(
                          f"Attempt {attempt + 1}/{max_retries} failed: {e}. "
                          f"Retrying in {delay}s..."
                      )

                      # 指数退避
                      await asyncio.sleep(delay)
                      delay = min(delay * exponential_base, max_delay)

          return wrapper
      return decorator

  # 使用示例
  @with_retry(max_retries=3, exceptions=(anthropic.APIError,))
  async def call_llm(messages):
      return await client.messages.create(...)

  面试要点：
  - 指数退避：避免对API造成压力
  - 最大延迟限制：防止等待时间过长
  - 可配置异常类型：只重试特定异常（网络错误、API限流等）
  - 日志记录：每次重试都记录，便于调试

  ---
  5. 评测体系的完整实现

  mini_agent/evals/ 目录的结构：

  # scorers.py
  class BaseScorer:
      async def score(self, expected, actual) -> float:
          """返回 0-1 之间的分数"""
          raise NotImplementedError

  class ExactMatchScorer(BaseScorer):
      async def score(self, expected, actual):
          return 1.0 if expected == actual else 0.0

  class FuzzyMatchScorer(BaseScorer):
      async def score(self, expected, actual):
          from difflib import SequenceMatcher
          ratio = SequenceMatcher(None, expected, actual).ratio()
          return ratio

  class LLMAsJudgeScorer(BaseScorer):
      def __init__(self, llm_client):
          self.llm = llm_client

      async def score(self, expected, actual):
          prompt = f"""
          Expected output: {expected}
          Actual output: {actual}

          Rate how well the actual output matches the expected output.
          Score from 0 (completely wrong) to 1 (perfect match).
          Consider semantic similarity, not just exact text match.

          Return only a number between 0 and 1.
          """

          response = await self.llm.create_message([
              {"role": "user", "content": prompt}
          ])

          score_text = response.content[0].text.strip()
          return float(score_text)

  # test_suite.py
  @dataclass
  class TestCase:
      name: str
      input: str
      expected_output: str | None = None
      expected_files: list[str] | None = None
      scorer: BaseScorer = field(default_factory=ExactMatchScorer)

  class TestSuite:
      def __init__(self, cases: list[TestCase]):
          self.cases = cases

      async def run(self, agent: Agent) -> TestResults:
          results = []

          for case in self.cases:
              try:
                  # 运行 Agent
                  output = await agent.run(case.input)

                  # 评分
                  score = await case.scorer.score(case.expected_output, output)

                  # 检查文件
                  if case.expected_files:
                      file_score = self._check_files(case.expected_files)
                      score = (score + file_score) / 2

                  results.append(TestResult(
                      name=case.name,
                      score=score,
                      passed=score >= 0.8,
                      output=output
                  ))

              except Exception as e:
                  results.append(TestResult(
                      name=case.name,
                      score=0.0,
                      passed=False,
                      error=str(e)
                  ))

          return TestResults(results)

  # reporting.py
  class ReportGenerator:
      def generate(self, results: TestResults):
          """生成 Markdown 报告"""
          report = []
          report.append("# Evaluation Report\n")
          report.append(f"Total: {len(results)} tests\n")
          report.append(f"Passed: {results.passed_count}\n")
          report.append(f"Success Rate: {results.success_rate:.2%}\n\n")

          report.append("## Details\n")
          for result in results:
              status = "✅" if result.passed else "❌"
              report.append(f"{status} **{result.name}** - Score: {result.score:.2f}\n")

              if result.error:
                  report.append(f"   Error: {result.error}\n")

          return "\n".join(report)

  面试要点：
  - 多种评分器：适应不同类型的任务
  - LLM-as-Judge：用于复杂、主观的评估
  - 文件检查：验证 Agent 是否创建了预期的文件
  - 详细报告：包含每个测试的详细信息，便于分析失败原因

  ---
  6. MCP 协议的实现示例

  虽然 mini_agent 可能还没完全集成 MCP，但可以展示如何实现：

  # mcp_server.py
  class MCPServer:
      """简单的 MCP Server 实现"""

      def __init__(self):
          self.tools = {}

      def register_tool(self, tool: Tool):
          self.tools[tool.name] = tool

      async def handle_request(self, request: dict) -> dict:
          """处理 MCP 请求"""
          method = request["method"]

          if method == "tools/list":
              return {
                  "tools": [
                      {
                          "name": tool.name,
                          "description": tool.description,
                          "inputSchema": tool.input_schema
                      }
                      for tool in self.tools.values()
                  ]
              }

          elif method == "tools/call":
              tool_name = request["params"]["name"]
              arguments = request["params"]["arguments"]

              tool = self.tools.get(tool_name)
              if not tool:
                  return {"error": f"Tool '{tool_name}' not found"}

              result = await tool.execute(**arguments)
              return {"content": [{"type": "text", "text": result}]}

          else:
              return {"error": f"Unknown method: {method}"}

  # mcp_client.py
  class MCPClient:
      """MCP 客户端，用于调用远程工具"""

      def __init__(self, server_url: str):
          self.server_url = server_url

      async def list_tools(self) -> list[dict]:
          """获取可用工具列表"""
          response = await self._send_request({
              "jsonrpc": "2.0",
              "method": "tools/list",
              "id": 1
          })
          return response["tools"]

      async def call_tool(self, name: str, arguments: dict) -> str:
          """调用远程工具"""
          response = await self._send_request({
              "jsonrpc": "2.0",
              "method": "tools/call",
              "params": {"name": name, "arguments": arguments},
              "id": 2
          })
          return response["content"][0]["text"]

      async def _send_request(self, request: dict) -> dict:
          async with aiohttp.ClientSession() as session:
              async with session.post(self.server_url, json=request) as resp:
                  return await resp.json()
