# 优化功能快速启动指南

本文档帮助您快速上手 Mini-Agent 的新增安全和错误处理功能。

## 目录
- [安全增强](#安全增强)
- [错误处理](#错误处理)
- [常见问题](#常见问题)

---

## 安全增强

### 1. 启用增强的命令安全检查

**配置方式** (`config.yaml`):

```yaml
tools:
  enable_bash: true
  enable_bash_security: true
  enable_bash_enhanced_security: true  # 新增
  bash_security_whitelist_mode: true   # 新增:启用白名单模式
```

**代码集成** (`bash_tool.py`):

```python
from mini_agent.tools.security_enhanced import check_command_security_enhanced

class BashTool:
    async def execute(self, command: str, **kwargs):
        # 使用增强安全检查
        decision = check_command_security_enhanced(
            command=command,
            workspace_dir=self.workspace_dir,
            policy=self.security_policy,
            enable_whitelist=True  # 推荐开启
       )

        if not decision.allowed:
            logger.warning(f"Blocked: {decision.reason} (risk: {decision.risk_level})")
            return ToolResult(
                success=False,
                output=f"Security: {decision.reason}"
         )

        # 原有执行逻辑
        ...
```

### 2. 启用增强的敏感信息脱敏

**在工具结果记录时** (`runtime.py`):

```python
from mini_agent.redaction_enhanced import redact_tool_result, is_sensitive_filename

class ToolRuntime:
    async def log_tool_result(self, result: ToolResult):
        # 自动脱敏工具结果
        safe_result = redact_tool_result(result)

      # 记录到日志/trace
     self.trace_recorder.record_tool_call(
            tool_name=tool_name,
           result=safe_result  # 已脱敏
     )
```

**在文件读取时** (`file_tools.py`):

```python
from mini_agent.redaction_enhanced import redact_file_content, is_sensitive_filename

class ReadTool:
    async def execute(self, path: str, **kwargs):
        content = file.read()

        # 如果是敏感文件,自动脱敏
        if is_sensitive_filename(path):
      content = redact_file_content(content, path)

        return ToolResult(success=True, output=content)
```

### 3. 测试安全功能

```bash
# 测试命令白名单
uv run python -c "
from mini_agent.tools.security_enhanced import check_command_security_enhanced
from mini_agent.tools.security import BashSecurityPolicy

policy = BashSecurityPolicy(enabled=True)

# 安全命令
result = check_command_security_enhanced('ls -la', '/workspace', policy, enable_whitelist=True)
print(f'ls: {result.allowed}')  # True

# 危险命令
result = check_command_security_enhanced('rm -rf /', '/workspace', policy)
print(f'rm -rf: {result.allowed}')  # False
"

# 测试脱敏
uv run python -c "
from mini_agent.redaction_enhanced import redact_text

text = 'API key is sk-1234567890abcdefghij'
print(redact_text(text))  # API key is [REDACTED]
"
```

---

## 错误处理

### 1. 在 LLM 客户端使用异常层次

**OpenAI 客户端** (`llm/openai_client.py`):

```python
from mini_agent.exceptions import (
    LLMConnectionError,
    LLMRateLimitError,
    LLMTimeoutError,
    LLMAuthenticationError,
    LLMContextLengthError,
)

class OpenAIClient:
    async def generate(self, messages, tools=None):
        try:
      response = await self.client.chat.completions.create(...)
            return response

        except openai.RateLimitError as e:
            # 提取 retry-after 头
          retry_after = int(e.response.headers.get("Retry-After", 60))
            raise LLMRateLimitError(
                "Rate limit exceeded",
             retry_after=retry_after,
                details={"endpoint": "/v1/chat/completions"}
            )

        except openai.Timeout as e:
            raise LLMTimeoutError(
          "Request timed out",
                timeout_seconds=self.timeout
            )

        except openai.AuthenticationError as e:
            raise LLMAuthenticationError("Invalid API key")

        except openai.APIConnectionError as e:
            raise LLMConnectionError(
              "Failed to connect",
                provider="openai",
          details={"url": self.api_base}
            )

        except openai.BadRequestError as e:
           if "context_length_exceeded" in str(e):
          raise LLMContextLengthError(
                    "Context length exceeded",
                    requested=self._estimate_tokens(messages),
                    max_allowed=self.model_max_tokens
              )
        raise
```

### 2. 添加智能重试

**带重试装饰器的 LLM 调用**:

```python
from mini_agent.retry_enhanced import async_retry_enhanced, llm_retry_config

class OpenAIClient:
    @async_retry_enhanced(llm_retry_config())
    async def generate(self, messages, tools=None):
        # LLM 调用逻辑
     # 瞬态错误会自动重试
    ...
```

**自定义重试配置**:

```python
from mini_agent.retry_enhanced import EnhancedRetryConfig, async_retry_enhanced

custom_config = EnhancedRetryConfig(
    max_retries=5,              # 最多重试5次
    initial_delay=2.0,          # 初始延迟2秒
    max_delay=30.0,        # 最大延迟30秒
    use_jitter=True,       # 添加随机抖动
    auto_detect_retryable=True  # 智能检测可重试错误
)

@async_retry_enhanced(custom_config)
async def call_external_api():
    ...
```

**带统计的重试**:

```python
from mini_agent.retry_enhanced import async_retry_with_stats, RetryStats, llm_retry_config

# 创建统计对象
llm_stats = RetryStats()

class LLMClient:
    @async_retry_with_stats(config=llm_retry_config(), stats=llm_stats)
    async def generate(self, messages, tools=None):
        ...

# 在 CLI 中显示统计
def show_llm_stats():
    stats = llm_stats.get_stats()
    print(f"LLM Success Rate: {stats['success_rate']:.1%}")
    print(f"Avg Retries: {stats['avg_retries_per_call']:.2f}")
    print(f"Error Breakdown: {stats['error_breakdown']}")
```
### 3. 细粒度错误捕获

**在 Agent 运行时**:

```python
from mini_agent.exceptions import (
   LLMRateLimitError,
    ToolSecurityError,
    MaxStepsExceededError,
    classify_error,
)

try:
    result = await agent.run()

except LLMRateLimitError as e:
    # 处理速率限制
    print(f"Rate limited, wait {e.retry_after}s")
  await asyncio.sleep(e.retry_after)
    # 可选:重试

except ToolSecurityError as e:
    # 处理安全违规
    print(f"Security violation: {e.message}")
    print(f"Tool: {e.tool_name}, Risk: {e.risk_level}")
    # 记录审计日志

except MaxStepsExceededError as e:
    # 处理步数超限
    print(f"Agent stopped after {e.max_steps} steps")
    # 保存 checkpoint

except Exception as e:
    # 通用错误处理
    category = classify_error(e)
    print(f"Error category: {category}")
    # 发送到监控系统
```

### 4. 测试错误处理

```bash
# 测试异常层次
uv run python -c "
from mini_agent.exceptions import (
    LLMRateLimitError,
    is_retryable_error,
    get_retry_delay,
)

# 创建异常
error = LLMRateLimitError(
    'Rate limit exceeded',
    retry_after=60,
    details={'endpoint': '/v1/chat'}
)

print(f'Retryable: {is_retryable_error(error)}')  # True
print(f'Retry after: {get_retry_delay(error)}s')  # 60
"

# 测试重试机制
uv run python -c "
import asyncio
from mini_agent.retry_enhanced import async_retry_enhanced, EnhancedRetryConfig
from mini_agent.exceptions import LLMTimeoutError

call_count = 0

@async_retry_enhanced(EnhancedRetryConfig(max_retries=3))
async def flaky_function():
    global call_count
    call_count += 1
    if call_count < 3:
        raise LLMTimeoutError('Timeout')
    return 'success'
result = asyncio.run(flaky_function())
print(f'Result: {result}, Calls: {call_count}')  # success, 3
"
```

---

## 常见问题

### Q1: 白名单模式会不会太严格,阻止合法命令?

**A**: 白名单包含了 60+ 常用命令。如果需要特定命令:

```yaml
# config.yaml
tools:
  bash_allowed_commands:
    - custom_tool  # 添加到白名单
    - another_command
```

或者关闭白名单模式:

```yaml
tools:
  bash_security_whitelist_mode: false  # 回退到黑名单模式
```

### Q2: 脱敏会不会误伤正常数据?

**A**: 脱敏算法针对明确的模式 (如 `sk-`, `ghp_`)。如果误报:

```python
from mini_agent.redaction_enhanced import redact_text

# 如果某些字符串被误伤,可以先处理
text = text.replace("sk-my-legit-string", "[SAFE]")
safe_text = redact_text(text)
```

### Q3: 重试会不会导致成本飙升?

**A**: 只有瞬态错误才重试 (网络、超时、速率限制)。认证错误、验证错误不重试。

配置合理的最大重试次数:

```python
EnhancedRetryConfig(
    max_retries=3,      # 最多重试3次
    max_delay=30.0,     # 单次最长等待30秒
)
```

### Q4: 如何查看哪些错误触发了重试?

**A**: 启用重试日志:

```python
EnhancedRetryConfig(
    log_retries=True  # 每次重试都会记录 warning 日志
)
```

日志会显示:
```
WARNING: call_llm: Attempt 1 failed (llm: LLMTimeoutError), retrying in 2.0s (attempt 2/4)
```

### Q5: 现有代码需要大量修改吗?

**A**: 不需要。所有优化都是**可选的、增量的**:

- ✅ 不修改现有代码也能运行
- ✅ 逐步集成 (先 LLM,再工具,最后配置)
- ✅ 向后兼容

---

## 最佳实践

### 1. 分阶段启用

**第1周**: 测试环境启用,观察日志
```yaml
tools:
  enable_bash_enhanced_security: true
  bash_security_whitelist_mode: false  # 先不开白名单
```

**第2周**: 白名单模式试运行
```yaml
tools:
  bash_security_whitelist_mode: true
```

**第3周**: 生产环境全量启用

### 2. 监控重试统计

在 CLI 添加统计显示:

```python
# cli.py
from mini_agent.retry_enhanced import RetryStats

llm_stats = RetryStats()
# 在退出时显示
print(f"\n--- Retry Statistics ---")
print(f"Success Rate: {llm_stats.get_stats()['success_rate']:.1%}")
```

### 3. 定期审计安全日志

```bash
# 查看被阻止的命令
cat .mini_agent/bash_audit.jsonl | jq 'select(.blocked==true)'

# 统计最常见的安全违规
cat .mini_agent/bash_audit.jsonl | jq -r '.matched_rules[]' | sort | uniq -c | sort -rn
```

### 4. 渐进式异常迁移

```python
# 第1阶段:捕获但不处理
try:
    await llm_client.generate()
except Exception as e:
    if isinstance(e, LLMRateLimitError):
      logger.info(f"New exception caught: {e}")
    raise  # 仍然抛出,观察影响

# 第2阶段:开始处理
except LLMRateLimitError as e:
    await asyncio.sleep(e.retry_after)
    # 重试逻辑
```

---

## 性能检查清单

启用新功能后,检查以下指标:

- [ ] 命令执行延迟增加 <1ms
- [ ] 内存占用增加 <50MB
- [ ] 日志大小增加 <20%
- [ ] LLM 重试次数 <10% 的调用
- [ ] 安全阻止率 <1% (如果更高,检查白名单配置)

---

## 获取帮助

- 📖 完整文档: `docs/SECURITY_ENHANCEMENTS.md`, `docs/ERROR_HANDLING.md`
- 📊 优化总结: `docs/OPTIMIZATION_SUMMARY.md`
- 🐛 Issue: 在项目 GitHub 提交 issue
- 💬 讨论: 查看项目 Discussions

---

## 下一步

1. ✅ 阅读本文档
2. ✅ 在测试项目试用安全增强
3. ✅ 集成到一个 LLM 客户端
4. ✅ 观察日志和重试统计
5. ✅ 逐步推广到其他模块

Happy coding! 🚀
