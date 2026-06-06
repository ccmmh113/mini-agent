import importlib.util
from pathlib import Path

import mini_agent
from mini_agent.context import RequestContextBuilder
from mini_agent.context import estimate_token_cost
from mini_agent.context import PromptLayerBudgets
from mini_agent.core import Agent
from mini_agent.core import RuntimeEventKind
from mini_agent.core import AgentSessionFactory
from mini_agent.core import ToolRuntime
from mini_agent.tools import ToolRegistry


LEGACY_ROOT_MODULES = [
    "mini_agent.agent",
    "mini_agent.concurrent_tools",
    "mini_agent.context_budget",
    "mini_agent.request_context",
    "mini_agent.runtime",
    "mini_agent.runtime_consumers",
    "mini_agent.runtime_events",
    "mini_agent.summarizer",
    "mini_agent.token_accounting",
    "mini_agent.checkpoint",
    "mini_agent.config",
    "mini_agent.console",
    "mini_agent.logger",
    "mini_agent.prompt_builder",
    "mini_agent.real_trace",
    "mini_agent.redaction",
    "mini_agent.retry",
    "mini_agent.session_factory",
    "mini_agent.subagent",
    "mini_agent.tool_registry",
]


def test_core_package_exports_agent_runtime_and_events():
    assert ToolRuntime.__name__ == "ToolRuntime"
    assert RuntimeEventKind.RUN_STARTED.value == "run_started"
    assert AgentSessionFactory.__name__ == "AgentSessionFactory"


def test_context_package_exports_context_helpers():
    assert RequestContextBuilder.__name__ == "RequestContextBuilder"
    assert PromptLayerBudgets.__name__ == "PromptLayerBudgets"
    assert callable(estimate_token_cost)


def test_tools_package_exports_registry():
    assert ToolRegistry.__name__ == "ToolRegistry"


def test_legacy_root_modules_are_removed_after_package_refactor():
    package_dir = Path(mini_agent.__file__).resolve().parent
    for module_name in LEGACY_ROOT_MODULES:
        module_file = package_dir / f"{module_name.rsplit('.', 1)[-1]}.py"
        assert not module_file.exists()
        spec = importlib.util.find_spec(module_name)
        assert spec is None or spec.origin is None
