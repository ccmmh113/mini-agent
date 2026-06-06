# Mini Agent UI 重构方案总结

> 基于用户反馈优化后的精简版方案

## 核心决策

1. **重构策略**：渐进式迁移，完成后删除所有旧代码
2. **主题功能**：只实现基础颜色方案，不支持配置文件
3. **cli.py重构**：高优先级，全面替换所有渲染代码
4. **时间目标**：4-6天完成

## 实现计划

### 第一阶段：基础组件（1-2天）

**创建UI模块结构**
```
mini_agent/ui/
├── __init__.py
├── theme.py            # 主题系统（颜色+图标）
├── components/
│   ├── __init__.py
│   ├── panel.py         # Panel组件
│   ├── badge.py         # Badge组件
│   └── table.py         # Table组件
└── renderers/
    ├── __init__.py
    ├── agent_renderer.py   # Agent运行时
    ├── stats_renderer.py   # 统计信息
    ├── log_renderer.py     # 日志管理
    └── memory_renderer.py  # 记忆管理
```

**任务清单**
- [ ] 实现 `ui/theme.py`（精简版，只支持默认主题）
- [ ] 实现 `ui/components/panel.py`（带Builder模式）
- [ ] 实现 `ui/components/badge.py`
- [ ] 实现 `ui/components/table.py`
- [ ] 重构 `console.py` 中的 `AgentConsoleRenderer`
- [ ] **删除** `console.py` 中旧的颜色定义

### 第二阶段：cli.py重构（2-3天）

**创建专用Renderers**
- [ ] 实现 `StatsRenderer`（会话信息、token统计）
- [ ] 实现 `LogRenderer`（日志目录、文件读取）
- [ ] 实现 `MemoryRenderer`（任务记忆、长期记忆）

**cli.py全面重构**
- [ ] 替换所有 `print_panel()` 为 `Panel(...).print()`
- [ ] 替换所有 `Colors.*` 为主题颜色
- [ ] 替换所有渲染函数为专用Renderer
- [ ] **删除** cli.py 中的：
  - `class Colors`
  - `terminal_panel_width()`
  - `color()`, `dim()`, `label()`, `status_badge()`
  - `print_panel()`, `print_rule()`
- [ ] 集成测试：验证所有CLI命令

### 第三阶段：清理与文档（1天）

- [ ] 删除所有未使用的旧代码
- [ ] 代码review和优化
- [ ] 更新README（UI组件使用说明）
- [ ] 编写CONTRIBUTING（UI开发规范）

## 核心实现示例

### 主题系统（精简版）

```python
# ui/theme.py
import os
import platform
from dataclasses import dataclass

@dataclass
class ColorScheme:
    primary: str = "\033[96m"     # BRIGHT_CYAN
    success: str = "\033[92m"     # BRIGHT_GREEN
    warning: str = "\033[93m"     # BRIGHT_YELLOW
    error: str = "\033[91m"       # BRIGHT_RED
    muted: str = "\033[2m"     # DIM
    text: str = "\033[0m"         # RESET
class Theme:
    def __init__(self):
        self.colors = ColorScheme()
        self.panel_width = 76
        self.icons = self._detect_icons()
    
  def _detect_icons(self):
        # Windows CMD不支持emoji
        if platform.system() == "Windows" and "WT_SESSION" not in os.environ:
         return {"success": "[OK]", "error": "[ERR]", "warning": "[!]", "info": "[i]"}
        return {"success": "✓", "error": "✗", "warning": "⚠", "info": "ℹ"}

# 全局单例
_theme = None
def get_theme():
    global _theme
    if _theme is None:
        _theme = Theme()
    return _theme
```

### Panel组件（核心）

```python
# ui/components/panel.py
class Panel:
    def __init__(self, title: str = "", style: str = "default"):
     self.title = title
        self.style = style
        self.theme = get_theme()
        self.lines = []
    
    def add_line(self, text: str):
        self.lines.append(text)
        return self
    
    def add_key_value(self, key: str, value: str, key_width: int = 16):
        label = pad_to_width(key, key_width)
        self.lines.append(f"{self.theme.colors.muted}{label}{self.theme.colors.text} {value}")
        return self
    
    def print(self):
        color = self._get_style_color()
        # ... 渲染逻辑（与旧print_panel类似）
        _safe_print(output)
    
    def _get_style_color(self):
        return {
            "success": self.theme.colors.success,
            "warning": self.theme.colors.warning,
            "error": self.theme.colors.error,
            "info": self.theme.colors.primary,
        }.get(self.style, self.theme.colors.primary)
```

### 使用对比

**旧代码（cli.py）：**
```python
print_panel(
    "当前会话",
    [
      f"{label('模型')} {Colors.BRIGHT_WHITE}{model}{Colors.RESET}",
        f"{label('工作区')} {workspace_dir}",
    ],
    accent=Colors.BRIGHT_BLUE,
)
```

**新代码（使用Panel）：**
```python
from mini_agent.ui.components import Panel

Panel("当前会话", style="info")
    .add_key_value("模型", model)
    .add_key_value("工作区", str(workspace_dir))
    .print()
```

**更好的封装（使用Renderer）：**
```python
from mini_agent.ui.renderers import StatsRenderer

StatsRenderer().render_session_info(agent, workspace_dir, model)
```

## 不实现的功能

为保持简洁，以下功能不纳入此次重构：

- ❌ 主题配置文件（`~/.mini-agent/theme.yaml`）
- ❌ 多套主题预设（dark/light/minimal）
- ❌ 边框样式切换（rounded/square/double）
- ❌ Progress/Spinner/Tree高级组件
- ❌ 国际化支持

## 测试策略

1. **单元测试**：Panel/Badge/Table组件核心功能
2. **集成测试**：所有CLI命令功能验证（/help, /stats, /log等）
3. **手动测试**：
   - Windows CMD终端（emoji降级）
   - Windows Terminal（emoji支持）
   - 各种中英文混排场景

## 成功标准

✅ **重构完成标志**：

1. `cli.py` 不再有 `class Colors` 定义
2. `cli.py` 不再有硬编码的 `\033[xxm` 颜色代码
3. 所有面板通过 `Panel` 组件渲染
4. 至少3个Renderer投入使用（Agent/Stats/Log）
5. 所有CLI命令功能正常
6. **所有旧代码已删除**

## 风险与缓解

| 风险 | 影响 | 缓解措施 |
|------|------|------|
| 重构破坏现有功能 | 高 | 每阶段完成后运行集成测试 |
| 终端兼容性问题 | 中 | 提前在Windows CMD/Terminal测试 |
| 中文显示宽度计算错误 | 中 | 复用现有 `calculate_display_width()` |
| 开发时间超期 | 低 | 拆分成3个独立阶段，可逐步交付 |

## 下一步行动

1. 创建 `mini_agent/ui/` 目录结构
2. 实现 `theme.py` 和基础组件
3. 编写单元测试验证组件功能
4. 开始重构 `console.py`

---

**预计工作量：4-6个工作日**  
**预计完成时间：2026年6月9-11日**
