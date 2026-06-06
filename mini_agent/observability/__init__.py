from .events import (
    LLMCallRecord,
    RunRecord,
    RunStatus,
    StepRecord,
    ToolCallRecord,
    TraceEvent,
    TraceEventKind,
)
from .recorder import MetadataTraceRecorder, NullTraceRecorder, StoreTraceRecorder, TraceRecorder
from .redaction import redact_data, redact_text, redact_tool_result
from .sqlite_store import SQLiteTraceStore
from .store import TraceStore

__all__ = [
    "LLMCallRecord",
    "MetadataTraceRecorder",
    "NullTraceRecorder",
    "RunRecord",
    "RunStatus",
    "RealTraceExportConsumer",
    "RealTracePaths",
    "SQLiteTraceStore",
    "StepRecord",
    "StoreTraceRecorder",
    "ToolCallRecord",
    "TraceEvent",
    "TraceEventKind",
    "TraceRecorder",
    "TraceStore",
    "backfill_real_trace_badcases",
    "create_real_trace_recorder",
    "real_trace_paths",
    "redact_data",
    "redact_text",
    "redact_tool_result",
]


def __getattr__(name: str):
    if name in {
        "RealTraceExportConsumer",
        "RealTracePaths",
        "backfill_real_trace_badcases",
        "create_real_trace_recorder",
        "real_trace_paths",
    }:
        from .real_trace import (
            RealTraceExportConsumer,
            RealTracePaths,
            backfill_real_trace_badcases,
            create_real_trace_recorder,
            real_trace_paths,
        )

        exports = {
            "RealTraceExportConsumer": RealTraceExportConsumer,
            "RealTracePaths": RealTracePaths,
            "backfill_real_trace_badcases": backfill_real_trace_badcases,
            "create_real_trace_recorder": create_real_trace_recorder,
            "real_trace_paths": real_trace_paths,
        }
        return exports[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
