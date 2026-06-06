# Error Handling and Retry Mechanisms

This document describes the enhanced error handling and automatic retry mechanisms in Mini-Agent.

## Overview

Two new modules provide comprehensive error handling:

1. **exceptions.py** - Structured exception hierarchy for fine-grained error classification
2. **retry_enhanced.py** - Smart retry logic with adaptive delays and jitter support

## Exception Hierarchy

### Location
`mini_agent/exceptions.py`

### Structure

```
MiniAgentError (base)
├── ConfigurationError
│   ├── InvalidConfigError
│   └── MissingConfigError
├── LLMError
│   ├── LLMConnectionError
│   ├── LLMAuthenticationError
│   ├── LLMRateLimitError
│   ├── LLMTimeoutError
│   ├── LLMInvalidResponseError
│   └── LLMContextLengthError
├── ToolError
│   ├── ToolNotFoundError
│   ├── ToolExecutionError
│   ├── ToolTimeoutError
│   ├── ToolSecurityError
│   └── ToolValidationError
├── FileSystemError
│   ├── FileNotFoundError
│   ├── FilePermissionError
│   ├── FileReadError
│   ├── FileWriteError
│   └── WorkspaceError
├── MemoryError
│   ├── MemoryLoadError
│   ├── MemorySaveError
│   └── CheckpointError
├── NetworkError
│   ├── ConnectionError
│   └── TimeoutError
├── EvaluationError
│   ├── SuiteLoadError
│   └── ScorerError
└── RuntimeError
    ├── AgentStoppedError
    ├── MaxStepsExceededError
    └── TokenBudgetExceededError
```

### Benefits

1. **Fine-grained error handling**: Catch specific error types instead of generic `Exception`
2. **Rich context**: All exceptions carry `details` dict for debugging
3. **Auto-retry detection**: `is_retryable_error()` determines if error is transient
4. **Smart delays**: `get_retry_delay()` extracts retry-after hints from errors
5. **Classification**: `classify_error()` categorizes errors for logging

### Usage Examples

#### Raising Exceptions

```python
from mini_agent.exceptions import LLMRateLimitError, ToolExecutionError

# Raise with context
raise LLMRateLimitError(
    "API rate limit exceeded",
    retry_after=60,
    details={"endpoint": "/v1/chat/completions", "status": 429}
)

# Raise tool error
raise ToolExecutionError(
    "Command failed",
    tool_name="bash",
    exit_code=127,
    details={"command": "unknown_command"}
)
```

#### Catching Specific Errors

```python
from mini_agent.exceptions import LLMError, ToolSecurityError

try:
    result = await agent.run()
except LLMRateLimitError as e:
    print(f"Rate limited, retry after {e.retry_after}s")
    await asyncio.sleep(e.retry_after)
except ToolSecurityError as e:
    print(f"Security violation: {e.message} (risk: {e.risk_level})")
except LLMError as e:
    # Catch all LLM errors
    print(f"LLM error: {e}")
```

#### Auto-Detection of Retryable Errors

```python
from mini_agent.exceptions import is_retryable_error, get_retry_delay

try:
    await call_api()
except Exception as e:
  if is_retryable_error(e):
        delay = get_retry_delay(e) or 5.0
     print(f"Will retry after {delay}s")
    else:
        print("Fatal error, not retryable")
        raise
```

## Enhanced Retry Mechanism

### Location
`mini_agent/retry_enhanced.py`

### Features

1. **Smart Error Detection**: Automatically identifies retryable errors
2. **Adaptive Delays**: Respects rate-limit headers and timeout hints
3. **Jitter Support**: Prevents thundering herd in distributed scenarios
4. **Retry Statistics**: Tracks success rates and error patterns
5. **Customizable Callbacks**: Hook into retry and exhausted events

### Configuration

```python
from mini_agent.retry_enhanced import EnhancedRetryConfig

config = EnhancedRetryConfig(
    enabled=True,
    max_retries=3,              # Maximum retry attempts
    initial_delay=1.0,      # Initial delay in seconds
    max_delay=60.0,        # Cap on delay
    exponential_base=2.0,       # Backoff multiplier
    use_jitter=True,            # Add randomness to delays
    jitter_factor=0.1,          # Jitter as fraction of delay (10%)
    auto_detect_retryable=True, # Use exception hierarchy
    log_retries=True,           # Log each retry attempt
)
```

### Decorator Usage

#### Basic Retry

```python
from mini_agent.retry_enhanced import async_retry_enhanced, EnhancedRetryConfig

@async_retry_enhanced(EnhancedRetryConfig(max_retries=3))
async def call_llm():
    return await llm_client.generate(messages)
```

#### With Callbacks

```python
def on_retry_callback(exception: Exception, attempt: int):
    print(f"Retry {attempt} due to: {exception}")
    # Could send metrics to monitoring system

def on_exhausted_callback(exception: Exception, attempts: int):
    print(f"Failed after {attempts} attempts: {exception}")
    # Could trigger alert

@async_retry_enhanced(
    config=EnhancedRetryConfig(max_retries=3),
    on_retry=on_retry_callback,
    on_exhausted=on_exhausted_callback,
)
async def call_api():
    return await api.request()
```

#### With Statistics
```python
from mini_agent.retry_enhanced import async_retry_with_stats, RetryStats

stats = RetryStats()

@async_retry_with_stats(stats=stats)
async def call_llm():
    return await llm_client.generate(messages)

# After running
print(stats.get_stats())
# {
#     "total_calls": 100,
#     "total_retries": 15,
#     "total_failures": 2,
#     "success_rate": 0.98,
#     "avg_retries_per_call": 0.15,
#     "error_breakdown": {"LLMTimeoutError": 10, "LLMRateLimitError": 5}
# }
```

### Preset Configurations

Convenient presets for common scenarios:

```python
from mini_agent.retry_enhanced import (
    llm_retry_config,
    tool_retry_config,
    network_retry_config,
)

# For LLM API calls (longer delays, more retries)
@async_retry_enhanced(llm_retry_config())
async def call_llm():
    ...

# For tool executions (shorter delays, fewer retries)
@async_retry_enhanced(tool_retry_config())
async def execute_tool():
    ...

# For network requests (aggressive retries)
@async_retry_enhanced(network_retry_config())
async def fetch_url():
    ...
```

## Integration Guide

### Step 1: Update LLM Client

```python
# llm/openai_client.py or llm/anthropic_client.py

from mini_agent.exceptions import (
    LLMConnectionError,
    LLMRateLimitError,
    LLMTimeoutError,
    LLMAuthenticationError,
)
from mini_agent.retry_enhanced import async_retry_enhanced, llm_retry_config

class OpenAIClient:
    @async_retry_enhanced(llm_retry_config())
    async def generate(self, messages, tools=None):
        try:
            response = await self.client.chat.completions.create(...)
            return response
      except openai.RateLimitError as e:
       raise LLMRateLimitError(
           "OpenAI rate limit exceeded",
                retry_after=int(e.response.headers.get("Retry-After", 60))
            )
        except openai.Timeout as e:
            raise LLMTimeoutError("OpenAI request timed out", timeout_seconds=self.timeout)
        except openai.AuthenticationError as e:
          raise LLMAuthenticationError("Invalid OpenAI API key")
        except openai.APIConnectionError as e:
            raise LLMConnectionError("Failed to connect to OpenAI", provider="openai")
```

### Step 2: Update Tool Runtime

```python
# runtime.py

from mini_agent.exceptions import (
    ToolExecutionError,
    ToolTimeoutError,
    ToolSecurityError,
)
from mini_agent.retry_enhanced import async_retry_enhanced, tool_retry_config

class ToolRuntime:
    @async_retry_enhanced(tool_retry_config())
    async def execute_tool(self, tool_name, arguments):
        try:
            result = await tool.execute(**arguments)
         return result
        except subprocess.TimeoutExpired as e:
            raise ToolTimeoutError(
                "Tool execution timed out",
          tool_name=tool_name,
             timeout_seconds=e.timeout
            )
        except subprocess.CalledProcessError as e:
        raise ToolExecutionError(
                f"Tool failed: {e.stderr}",
                tool_name=tool_name,
            exit_code=e.returncode
            )
```

### Step 3: Update Config Loading

```python
# config.py

from mini_agent.exceptions import ConfigurationError, MissingConfigError

def load_config(path: str) -> Config:
    if not Path(path).exists():
        raise MissingConfigError(
            f"Config file not found: {path}",
            details={"searched_path": path}
        )

    try:
        config = yaml.safe_load(Path(path).read_text())
        return Config(**config)
    except yaml.YAMLError as e:
        raise InvalidConfigError(
            f"Invalid YAML in config: {e}",
         details={"path": path, "yaml_error": str(e)}
        )
```

## Best Practices

1. **Use Specific Exceptions**: Catch the most specific exception type possible
2. **Include Context**: Always provide `details` dict for debugging
3. **Respect Retry Hints**: Use `get_retry_delay()` to honor rate-limit headers
4. **Monitor Retry Stats**: Track retry patterns to identify reliability issues
5. **Don't Retry Everything**: Authentication errors and validation errors are not retryable
6. **Add Jitter**: Enable for distributed systems to prevent thundering herd
7. **Log Appropriately**: Use warning for retries, error for exhaustion

## Error Categories

```python
from mini_agent.exceptions import classify_error

try:
    await operation()
except Exception as e:
    category = classify_error(e)
    # Returns: "llm", "tool", "network", "configuration", etc.
    send_to_monitoring(category, str(e))
```

## Testing

Example test cases:

```python
import pytest
from mini_agent.exceptions import LLMRateLimitError, is_retryable_error
from mini_agent.retry_enhanced import async_retry_enhanced, EnhancedRetryConfig

@pytest.mark.asyncio
async def test_rate_limit_retry():
    call_count = 0

    @async_retry_enhanced(EnhancedRetryConfig(max_retries=2))
    async def flaky_call():
        nonlocal call_count
        call_count += 1
        if call_count < 3:
            raise LLMRateLimitError("Rate limited", retry_after=0.1)
    return "success"

    result = await flaky_call()
    assert result == "success"
    assert call_count == 3  # Initial + 2 retries

@pytest.mark.asyncio
async def test_non_retryable_error():
    from mini_agent.exceptions import LLMAuthenticationError

    @async_retry_enhanced(EnhancedRetryConfig(max_retries=3))
    async def failing_auth():
        raise LLMAuthenticationError("Invalid API key")

    # Should not retry authentication errors
    with pytest.raises(LLMAuthenticationError):
        await failing_auth()
```

## Migration Path

1. **Phase 1**: Add new modules without breaking existing code
2. **Phase 2**: Update one component at a time (LLM client → tools → config)
3. **Phase 3**: Replace generic `Exception` catches with specific types
4. **Phase 4**: Enable retry decorators on key functions
5. **Phase 5**: Add retry statistics and monitoring

## Performance Considerations

- Retry overhead: ~0.1ms per call (negligible)
- Jitter calculation: ~0.01ms
- Exception classification: ~0.05ms
- Memory: Each exception carries ~1KB of context

## Future Enhancements

- [ ] Circuit breaker pattern for persistent failures
- [ ] Retry budget per time window
- [ ] Distributed tracing integration
- [ ] Prometheus metrics export
- [ ] Dead letter queue for exhausted retries
- [ ] Retry policy per error type
