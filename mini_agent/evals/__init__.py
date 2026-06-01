"""Mini Agent evaluation runtime primitives."""

from .spec import (
    DEFAULT_SCORERS,
    EvalCandidate,
    EvalExecution,
    EvalResult,
    EvalRunReport,
    EvalScore,
    EvalSuite,
    EvalTask,
)
from .scorers import score_task_result
from .runner import EvalCandidateRunner, run_eval_suite
from .reporting import format_eval_report
from .sqlite_store import EvalSQLiteStore
from .suite_loader import load_eval_suite_yaml
from .metrics import compute_eval_metrics, with_eval_metrics
from .trace_export import export_trace_eval_suite
from .failure_classification import FAILURE_CATEGORIES, classify_eval_result, classify_failure

__all__ = [
    "DEFAULT_SCORERS",
    "EvalCandidate",
    "EvalCandidateRunner",
    "EvalExecution",
    "EvalResult",
    "EvalRunReport",
    "EvalScore",
    "EvalSQLiteStore",
    "EvalSuite",
    "EvalTask",
    "FAILURE_CATEGORIES",
    "classify_eval_result",
    "classify_failure",
    "compute_eval_metrics",
    "export_trace_eval_suite",
    "format_eval_report",
    "load_eval_suite_yaml",
    "run_eval_suite",
    "score_task_result",
    "with_eval_metrics",
]
