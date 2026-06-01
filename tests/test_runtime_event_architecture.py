"""Architecture guards for the runtime event integration."""

import inspect
from pathlib import Path

import mini_agent
import mini_agent.agent as agent_module
import mini_agent.runtime as runtime_module
from mini_agent.agent import Agent
from mini_agent.runtime import ToolRuntime


def test_agent_has_no_direct_trace_recording_helpers():
    agent_source = inspect.getsource(Agent)
    module_source = inspect.getsource(agent_module)

    assert "_trace_event" not in agent_source
    assert "_trace_run_record" not in agent_source
    assert "_trace_step_record" not in agent_source
    assert "_trace_llm_call" not in agent_source
    assert "TraceEventKind" not in module_source
    assert "RunRecord" not in module_source
    assert "StepRecord" not in module_source
    assert "LLMCallRecord" not in module_source


def test_tool_runtime_has_no_direct_trace_recording_helpers():
    runtime_source = inspect.getsource(runtime_module)
    tool_runtime_source = inspect.getsource(ToolRuntime)

    assert "_start_trace" not in tool_runtime_source
    assert "_finish_trace" not in tool_runtime_source
    assert "_record_trace_event" not in tool_runtime_source
    assert "TraceEventKind" not in runtime_source
    assert "ToolCallRecord" not in runtime_source


def test_legacy_checkpoint_coordinator_module_is_removed():
    package_dir = Path(mini_agent.__file__).resolve().parent
    assert not (package_dir / "checkpointing.py").exists()
