# Security Enhancements

This document describes the enhanced security features added to Mini-Agent.

## Overview

Two new modules have been added to strengthen the security posture:

1. **security_enhanced.py** - Enhanced command validation with whitelist support and argument injection detection
2. **redaction_enhanced.py** - Improved sensitive information detection and redaction

## Enhanced Command Security

### Location
`mini_agent/tools/security_enhanced.py`

### Key Features

#### 1. Safe Command Whitelist
Instead of relying solely on blocklists (which can be bypassed), the system now includes comprehensive whitelists:

- **SAFE_COMMANDS_READONLY**: Read-only commands (ls, cat, grep, git-status, etc.)
- **SAFE_COMMANDS_WRITE**: Write operations that are generally safe (mkdir, touch, cp, mv, etc.)

#### 2. Argument Validation
Validates command arguments to detect:
- Shell metacharacter injection (`;`, `|`, `&`, `` ` ``, `$`)
- Dangerous argument combinations (e.g., `rm -rf`, `chmod 777`, `git push --force`)
- Paths outside workspace boundaries

#### 3. Command-Specific Rules
Dangerous patterns per command:
```python
- rm: force_recursive (-rf), force_root (-f /)
- git: force_push (--force), hard_reset (--hard), force_clean (-f)
- chmod: recursive_777 (-R 777), world_writable (666/777)
- chown: recursive_root (-R root)
```

### Usage

```python
from mini_agent.tools.security_enhanced import check_command_security_enhanced

# Enable whitelist mode (recommended)
result = check_command_security_enhanced(
    command="ls -la",
    workspace_dir="/path/to/workspace",
    policy=BashSecurityPolicy(enabled=True),
    enable_whitelist=True  # Blocks commands not in safe whitelist
)

if not result.allowed:
    print(f"Blocked: {result.reason}")
    print(f"Risk level: {result.risk_level}")
    print(f"Matched rules: {result.matched_rules}")
```

### Integration

To use enhanced security in bash_tool.py:

```python
from mini_agent.tools.security_enhanced import check_command_security_enhanced

# In BashTool.execute():
decision = check_command_security_enhanced(
    command,
   workspace_dir=self.workspace_dir,
    policy=self.security_policy,
    enable_whitelist=True
)
```

## Enhanced Redaction

### Location
`mini_agent/redaction_enhanced.py`

### Key Features

#### 1. Expanded Secret Detection
Detects additional patterns:
- OpenAI API keys: `sk-...`, `sk-proj-...`
- Anthropic API keys: `sk-ant-...`
- GitHub tokens: `ghp_...`, `github_pat_...`
- AWS credentials: `AKIA...`, `ASIA...`
- JWT tokens: `eyJ...`
- SSH private keys (full PEM blocks)
- Database connection strings (postgres://, mysql://, mongodb://)
- Environment variables with sensitive names
- Credit card numbers
- IP addresses in database contexts

#### 2. Context-Aware File Redaction
Different redaction strategies by file type:

```python
# Sensitive files (.env, credentials.json) - fully redacted
redact_file_content(content, ".env")  # Returns: "[SENSITIVE_FILE_CONTENT_REDACTED]"

# Source code - redacts secrets, preserves structure
redact_file_content(code, "app.py")  # Redacts API keys but keeps code

# Config files - aggressive pattern matching
redact_file_content(config, "config.yaml")  # Redacts all sensitive patterns
```

#### 3. Sensitive Filename Detection
```python
is_sensitive_filename(".env")  # True
is_sensitive_filename("id_rsa")  # True
is_sensitive_filename("secrets.yaml")  # True
is_sensitive_filename("README.md")  # False
```

#### 4. Redaction Reporting
```python
report = create_redaction_report(original, redacted)
# {
#     "redaction_count": 2,
#     "original_length": 150,
#     "redacted_length": 120,
#     "bytes_redacted": 30,
#     "redaction_applied": True
# }
```

#### 5. Max Depth Protection
Prevents infinite recursion on deeply nested structures:

```python
redacted = redact_data(deeply_nested_data, max_depth=10)
```

### Usage

```python
from mini_agent.redaction_enhanced import (
    redact_text,
    redact_data,
  redact_file_content,
    is_sensitive_filename
)

# Redact text
command = "curl -H 'Authorization: Bearer sk-1234567890' https://api.com"
safe_command = redact_text(command)
# "curl -H 'Authorization: Bearer [REDACTED]' https://api.com"

# Redact nested data
data = {
    "user": "alice",
    "api_key": "sk-secret123",
    "config": {"database_password": "dbpass456"}
}
safe_data = redact_data(data)
# {"user": "alice", "api_key": "[REDACTED]", "config": {"database_password": "[REDACTED]"}}

# Context-aware file redaction
content = file.read()
safe_content = redact_file_content(content, file.name)
```

### Integration
To use enhanced redaction in runtime.py:

```python
from mini_agent.redaction_enhanced import redact_tool_result, redact_file_content

# When storing tool results
tool_result_for_storage = redact_tool_result(tool_result)

# When logging file contents
if is_sensitive_filename(file_path):
    content = redact_file_content(content, file_path)
```

## Testing

Tests are provided in:
- `tests/test_security_enhanced.py` - Command validation tests
- `tests/test_redaction_enhanced.py` - Redaction tests

Run tests:
```bash
uv run pytest tests/test_security_enhanced.py -v
uv run pytest tests/test_redaction_enhanced.py -v
```

## Configuration

Add to `config.yaml`:

```yaml
tools:
  enable_bash_security: true
  enable_bash_enhanced_security: true  # New: enable whitelist mode
  bash_security_whitelist_mode: true
  bash_blocked_commands: []  # Can still be used alongside whitelist
  
  # Redaction settings
  enable_enhanced_redaction: true
  redaction_max_depth: 10
```

## Security Best Practices

1. **Enable Whitelist Mode**: Use `enable_whitelist=True` to only allow known-safe commands
2. **Regular Audits**: Review `bash_audit.jsonl` for suspicious patterns
3. **Sensitive File Protection**: Automatically detects .env, credentials files
4. **Defense in Depth**: Combines blocklist, whitelist, and argument validation
5. **Fail Secure**: Default deny for unknown patterns

## Migration Path

1. **Phase 1** (Current): New modules available as opt-in
2. **Phase 2**: Integrate into bash_tool.py and runtime.py
3. **Phase 3**: Enable by default with backward compatibility flags
4. **Phase 4**: Deprecate old security module

## Performance Impact

- Command validation: ~0.1-0.5ms per command
- Redaction: ~1-5ms per text/data structure
- Minimal overhead for typical workloads

## Known Limitations

1. Context-dependent commands may be blocked (e.g., legitimate use of `rm -rf` on temp dirs)
2. Some false positives in redaction (e.g., innocent strings matching patterns)
3. Whitelist maintenance required as safe commands evolve
4. Cannot detect logic-level security issues (only syntax-level)

## Future Enhancements

- [ ] ML-based anomaly detection for command patterns
- [ ] User-configurable whitelist extensions
- [ ] Sandboxed command execution (containers/VMs)
- [ ] Real-time secret scanning in file writes
- [ ] Integration with secret management services (Vault, AWS Secrets Manager)
- [ ] Audit log analysis and alerting

## References

- OWASP Command Injection Prevention
- CWE-78: OS Command Injection
- CWE-319: Cleartext Transmission of Sensitive Information
