# Mini Agent UI 重新设计方案

## 一、设计目标

### 1.1 核心原则
- **分离关注点**：UI组件 vs 业务逻辑
- **可复用性**：组件化设计
- **可配置性**：主题系统支持
- **一致性**：统一的视觉语言
- **可扩展性**：易于添加新组件

### 1.2 保持不变
- ✅ CLI为主的交互模式
- ✅ 中文为主的UI文本
- ✅ ANSI终端渲染（不引入Rich等重度库）
- ✅ 现有功能完整性

## 二、新架构设计

### 2.1 目录结构

```
mini_agent/
├── ui/                     # 新增：UI模块
│   ├── __init__.py
│   ├── theme.py          # 主题系统（颜色、图标、样式）
│   ├── components/            # UI组件库
│   │   ├── __init__.py
│   │   ├── panel.py       # Panel组件
│   │   ├── table.py          # Table组件
│   │   ├── progress.py         # Progress组件
│   │   ├── badge.py         # Badge组件
│   │   ├── tree.py             # Tree组件
│   │   └── spinner.py          # Spinner组件
│   ├── layouts/            # 布局管理器
│   │   ├── __init__.py
│   │   ├── grid.py             # 网格布局
│   │   └── stack.py            # 垂直堆叠布局
│   └── renderers/               # 专用渲染器
│       ├── __init__.py
│       ├── agent_renderer.py    # Agent运行时渲染
│       ├── stats_renderer.py    # 统计信息渲染
│       └── log_renderer.py      # 日志渲染
├── console.py              # 简化：只保留基础渲染逻辑
├── cli.py                 # 简化：移除UI代码，保留业务逻辑
└── runtime_consumers.py     # 不变
```

### 2.2 模块职责

#### `ui/theme.py` - 主题系统
```python
class Theme:
    """主题配置"""
    - 颜色方案（primary, success, warning, error, muted等）
    - 图标集（emoji/unicode/ascii三档）
    - 边框样式（rounded/square/double）
    - 间距配置

class ThemeManager:
    """主题管理器"""
    - 加载/切换主题
    - 根据终端能力自适应降级
    - 主题配置文件支持（YAML）
```

#### `ui/components/panel.py` - Panel组件
```python
class Panel:
    """可配置的面板组件"""
    - title: 标题
    - content: 内容（支持字符串列表）
    - style: 样式（success/warning/error/info）
    - width: 宽度（auto/fixed）
    - border: 边框样式
    
class PanelBuilder:
    """流式API构建Panel"""
    .with_title()
    .add_line()
    .add_key_value()
    .with_style()
    .render()
```

#### `ui/components/table.py` - Table组件
```python
class Table:
    """表格组件"""
    - headers: 列头
    - rows: 数据行
    - column_widths: 列宽配置
    - alignment: 对齐方式
    - compact: 紧凑模式
```

#### `ui/components/badge.py` - Badge组件
```python
def badge(text, style="default"):
    """徽章标签"""
    return f"[{text}]" with styling
    
def status_badge(text, status="success"):
    """状态徽章"""
    ✓, ✗, ⚠, ℹ 图标 + 颜色
```

#### `ui/renderers/agent_renderer.py` - Agent专用渲染器
```python
class AgentRenderer:
    """重构后的Agent运行时渲染器"""
    - step_header()
    - thinking()
    - tool_call()
    - tool_result()
    - token_usage()
    
    内部使用Panel/Badge等组件
```

#### `ui/renderers/stats_renderer.py` - 统计渲染器
```python
class StatsRenderer:
    """会话统计渲染器"""
    - render_session_info()
    - render_stats()
    - render_memory_status()
    - render_task_progress()
```

## 三、重构策略（渐进式迁移 + 删除旧代码）

**核心原则**：
- ✅ 渐进式迁移：每个阶段可独立测试
- ✅ 完成后删除旧代码：不保留无用代码
- ✅ 高优先级cli.py重构
- ✅ 主题系统只实现基础颜色方案

### 3.1 第一阶段：基础设施（1-2天）

**Step 1: 创建主题系统**
- [ ] 实现 `ui/theme.py`（只实现基础颜色方案）
- [ ] 定义默认主题（primary/success/warning/error/muted）
- [ ] 终端能力检测（emoji支持）

**Step 2: 实现基础组件**
- [ ] Panel组件（替代cli.py中的print_panel）
- [ ] Badge组件（替代status_badge、command_badge）
- [ ] Table组件（用于统计展示）

**Step 3: 重构console.py**
- [ ] 重构 `AgentConsoleRenderer` 使用新组件
- [ ] **删除旧的手工绘制代码**
- [ ] 单元测试验证

### 3.2 第二阶段：cli.py重构（2-3天）

**Step 4: 创建专用Renderer**
- [ ] 实现 `ui/renderers/stats_renderer.py`（会话统计、token统计）
- [ ] 实现 `ui/renderers/log_renderer.py`（日志目录、日志文件）
- [ ] 实现 `ui/renderers/memory_renderer.py`（任务记忆、长期记忆）

**Step 5: cli.py全面重构**
- [ ] 替换所有 `print_panel()` 调用为 `Panel(...).print()`
- [ ] 替换所有 `Colors.*` 硬编码为主题颜色
- [ ] 替换所有渲染函数为专用Render
- [ ] **删除cli.py中的Colors类定义**
- [ ] **删除print_panel、label、status_badge等函数**
- [ ] 集成测试：所有CLI命令回归测试

### 3.3 第三阶段：清理与优化（1天）

**Step 6: 代码清理**
- [ ] 删除未使用的辅助函数
- [ ] 统一import路径
- [ ] 代码review和重构优化

**Step 7: 文档更新**
- [ ] 更新README：UI组件使用说明
- [ ] 添加CONTRIBUTING: UI开发指南

## 四、设计细节

### 4.1 主题系统示例

```python
# ui/theme.py
@dataclass
class ColorScheme:
    primary: str = Colors.BRIGHT_CYAN
    success: str = Colors.BRIGHT_GREEN
    warning: str = Colors.BRIGHT_YELLOW
    error: str = Colors.BRIGHT_RED
    muted: str = Colors.DIM
    text: str = Colors.RESET

@dataclass
class IconSet:
    success: str = "✓"
    error: str = "✗"
    warning: str = "⚠"
    info: str = "ℹ"
    thinking: str = "🧠"
    tool: str = "🔧"
    
class Theme:
    def __init__(self, name: str = "default"):
        self.name = name
        self.colors = ColorScheme()
        self.icons = IconSet()
      self.border_style = "rounded"  # rounded/square/double
    self.panel_width = 76
        
    @classmethod
    def load_from_file(cls, path: Path) -> "Theme":
        """从YAML加载主题"""
        ...
    
    def adapt_to_terminal(self) -> None:
        """根据终端能力降级"""
        # 如果不支持emoji，用ASCII代替
        if not supports_emoji():
          self.icons.success = "[OK]"
         self.icons.error = "[ERR]"
```
### 4.2 Panel组件示例

```python
# ui/components/panel.py
class Panel:
    def __init__(
        self,
        title: str = "",
        style: str = "default",
        width: int | None = None,
        theme: Theme | None = None
    ):
        self.title = title
        self.style = style
        self.width = width or (theme or get_default_theme()).panel_width
        self.theme = theme or get_default_theme()
        self.lines: list[str] = []
    
    def add_line(self, text: str) -> "Panel":
        ""添加一行文本"""
        self.lines.append(text)
        return self
    
    def add_key_value(self, key: str, value: str, key_width: int = 16) -> "Panel":
        """添加键值对"""
        label = pad_to_width(key, key_width)
        self.lines.append(f"{self.theme.colors.muted}{label}{Colors.RESET} {value}")
      return self
  
    def render(self) -> str:
        """渲染成字符串"""
        color = self._get_style_color()
        inner_width = self.width
      
        # Title bar
        title_text = f" {self.title} "
        title_width = calculate_display_width(title_text)
        right_rule = max(1, inner_width - title_width)
        
        output = [f"\n{color}╭{title_text}{'─' * right_rule}╮{Colors.RESET}"]
     
        # Content lines
     for line in self.lines:
        line = truncate_with_ellipsis(line, inner_width - 2)
            padding = max(0, inner_width - 2 - calculate_display_width(line))
            output.append(f"{color}│{Colors.RESET} {line}{' ' * padding} {color}│{Colors.RESET}")
        
        # Bottom border
        output.append(f"{color}╰{'─' * inner_width}╯{Colors.RESET}\n")
        
        return "\n".join(output)
    
    def _get_style_color(self) -> str:
        style_map = {
            "success": self.theme.colors.success,
            "warning": self.theme.colors.warning,
            "error": self.theme.colors.error,
            "info": self.theme.colors.primary,
        }
        return style_map.get(self.style, self.theme.colors.primary)
    
    def print(self) -> None:
        """直接打印"""
      _safe_print(self.render())
```

### 4.3 使用示例对比

**旧代码（cli.py）：**
```python
print_panel(
    "当前会话",
    [
        f"{label('模型')} {Colors.BRIGHT_WHITE}{model}{Colors.RESET}",
        f"{label('工作区')} {workspace_dir}",
        f"{label('消息')} {len(agent.messages)} 条",
    ],
    accent=Colors.BRIGHT_BLUE,
)
```

**新代码（使用组件）：**
```python
from mini_agent.ui.components import Panel

Panel("当前会话", style="info")
    .add_key_value("模型", model)
    .add_key_value("工作区", str(workspace_dir))
    .add_key_value("消息", f"{len(agent.messages)} 条")
    .print()
```

**更简洁的封装：**
```python
from mini_agent.ui.renderers import StatsRenderer

renderer = StatsRenderer()
renderer.render_session_info(agent, workspace_dir, model)
```

### 4.4 Badge组件示例

```python
# ui/components/badge.py
def status_badge(text: str, status: str = "success", theme: Theme | None = None) -> str:
    """生成状态徽章"""
    theme = theme or get_default_theme()
    
    status_map = {
        "success": (theme.icons.success, theme.colors.success),
        "error": (theme.icons.error, theme.colors.error),
        "warning": (theme.icons.warning, theme.colors.warning),
        "info": (theme.icons.info, theme.colors.primary),
    }
    
    icon, color = status_map.get(status, ("", theme.colors.text))
    return f"{color}{icon} {text}{Colors.RESET}"

def command_badge(command: str, theme: Theme | None = None) -> str:
    """生成命令徽章"""
    theme = theme or get_default_theme()
    return f"{theme.colors.success}/{command}{Colors.RESET}"
```

## 五、实现优先级（调整版）

### P0 - 第一阶段（1-2天）
1. ✅ 主题系统（只实现基础颜色和图标）
2. ✅ Panel组件
3. ✅ Badge组件
4. ✅ Table组件
5. ✅ 重构 AgentConsoleRenderer
6. ✅ 删除console.py中的旧代码

### P1 - 第二阶段（2-3天）
7. ✅ StatsRenderer
8. ✅ LogRenderer
9. ✅ MemoryRenderer
10. ✅ cli.py全面重构（替换所有渲染代码）
11. ✅ 删除cli.py中旧的Colors/print_panel/label等
12. ✅ 集成测试

### P2 - 第三阶段（1天）
13. ✅ 代码清理
14. ✅ 文档更新
15. ✅ 完成发布

### ❌ 不实现的功能
- ❌ 主题配置文件支持
- ❌ 多套主题预设
- ❌ 边框样式切换
- ❌ Progress/Spinner/Tree高级组件
- ❌ 国际化支持

## 六、兼容性保证（简化版）

### 6.1 向后兼容
- ✅ 保持 `cli.py` 的所有命令不变
- ✅ 保持 `AgentConsoleRenderer` 的公共方法签名不变
- ✅ 保持 `runtime_consumers.py` 不变

### 6.2 删除策略
- ❌ 不保留旧的颜色定义类
- ❌ 不保留旧的面板绘制函数
- ❌ 不保留兼容层（直接替换）

### 6.3 测试覆盖
- 单元测试：Panel/Badge/Table组件
- 集成测试：所有CLI命令功能验证
- 手动测试：终端emoji降级验证

## 七、性能考虑

- Panel渲染优化：预计算宽度
- 主题对象复用：单例模式
- 终端能力检测：启动时一次性检测
- 无额外依赖：继续使用ANSI escape codes

## 八、国际化支持（未来）

虽然当前以中文为主，但架构支持未来i18n：

```python
# ui/i18n.py
class I18n:
    def t(self, key: str) -> str:
        """翻译函数"""
        return self.translations.get(key, key)

# 使用
i18n.t("session.model")  # → "模型" or "Model"
```

## 九、文档计划

- [ ] README: UI组件使用指南
- [ ] 主题开发文档
- [ ] 迁移指南（给贡献者）
- [ ] API参考文档

## 十、成功标准

✅ **完成标志**：
1. `cli.py` 中不再有硬编码的 `Colors.*`
2. 所有面板通过 `Panel` 组件渲染
3. 至少3个Renderer投入使用
4. 支持切换至少2套主题
5. 所有现有功能正常工作
6. 测试覆盖率 > 80%

---

## 附录：设计模式

### A1. 组件模式
- **Builder模式**：Panel/Table的流式API
- **Strategy模式**：主题切换
- **Singleton模式**：ThemeManager
- **Facade模式**：Renderers封装复杂逻辑

### A2. 代码示例

#### 完整的Panel使用
```python
# 创建复杂面板
Panel("会话统计", style="info")
  .add_key_value("运行时长", format_duration(start_time))
    .add_key_value("消息数", f"{len(messages)} 条")
    .add_line("")  # 空行分隔
    .add_line(f"{status_badge('已完成', 'success')} 任务执行成功")
    .print()
```

#### 自定义主题
```yaml
# ~/.mini-agent/theme.yaml
name: my_theme
colors:
  primary: "\033[94m"
  success: "\033[92m"
  warning: "\033[93m"
  error: "\033[91m"
icons:
  success: "[OK]"
  error: "[FAIL]"
  warning: "[WARN]"
border_style: square
panel_width: 80
```

#### Table使用
```python
from mini_agent.ui.components import Table

Table(
    headers=["Name", "Status", "Time"],
    rows=[
        ["Task 1", status_badge("Done", "success"), "1.2s"],
        ["Task 2", status_badge("Failed", "error"), "0.8s"],
    ]
).print()
```

---

**这份方案确保了渐进式迁移、向后兼容，并提供清晰的实现路径。**
