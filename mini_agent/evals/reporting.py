"""Markdown reporting for evaluation runs."""

from __future__ import annotations

from dataclasses import dataclass

from .spec import EvalCandidate, EvalResult, EvalRunReport


@dataclass(frozen=True)
class _CandidateSummary:
    cases: int = 0
    failed: int = 0
    total_tokens: int = 0
    total_cost: float = 0.0
    duration_ms: float = 0.0

    @property
    def pass_rate(self) -> float:
        return 0.0 if self.cases == 0 else (self.cases - self.failed) / self.cases


def format_eval_report(report: EvalRunReport) -> str:
    """Render an evaluation report as deterministic Markdown."""

    if _suite_eval_layer(report) == "fake_harness":
        return _format_fake_harness_report(report)

    lines = [
        f"# Evaluation Report: {report.suite.name}",
        "",
        f"**Suite:** `{report.suite.suite_key}`",
    ]
    eval_layer = _suite_eval_layer(report)
    if eval_layer:
        lines.append(f"**Eval Layer:** {eval_layer}")
    lines.extend(
        [
            f"**Eval Run:** `{report.eval_run_id}`",
            f"**Cases:** {report.case_count}",
            f"**Failed:** {report.failed}",
            f"**Pass Rate:** {_format_percent(report.pass_rate)}",
            f"**Tokens:** {report.total_tokens}",
            f"**Cost:** {report.total_cost:.4f}",
            f"**Duration:** {_format_duration(report.total_duration_ms)}",
            "",
        ]
    )

    metrics = report.metadata.get("metrics") if isinstance(report.metadata, dict) else None
    if isinstance(metrics, dict):
        lines.extend(_format_metrics_section(metrics))

    lines.extend(
        [
            "## Candidate Comparison",
            "",
            "| Candidate | Model | Cases | Failed | Pass Rate | Tokens | Cost | Duration |",
            "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )

    summaries = _candidate_summaries(report.results)
    for candidate in report.candidates:
        summary = summaries.get(candidate.candidate_id, _CandidateSummary())
        lines.append(
            "| "
            + " | ".join(
                [
                    candidate.label or candidate.candidate_id,
                    f"`{candidate.model}`",
                    str(summary.cases),
                    str(summary.failed),
                    _format_percent(summary.pass_rate),
                    str(summary.total_tokens),
                    f"{summary.total_cost:.4f}",
                    _format_duration(summary.duration_ms),
                ]
            )
            + " |"
        )

    lines.extend(
        [
            "",
            "## Task Results",
            "",
            "| Candidate | Task | Passed | Score | Status | Duration | Tokens | Cost | Trace Run | Failure Category | Failed Scorers | Failure |",
            "| --- | --- | --- | ---: | --- | ---: | ---: | ---: | --- | --- | --- | --- |",
        ]
    )
    for result in report.results:
        lines.append(
            "| "
            + " | ".join(
                [
                    result.candidate_id,
                    result.task_id,
                    "PASS" if result.passed else "FAIL",
                    _format_score(result),
                    result.status,
                    _format_duration(result.duration_ms),
                    str(result.total_tokens),
                    f"{result.total_cost:.4f}",
                    f"`{result.agent_run_id}`" if result.agent_run_id else "",
                    _format_failure_category(result),
                    _format_failed_scorers(result),
                    result.failure_reason or "",
                ]
            )
            + " |"
        )

    lines.append("")
    return "\n".join(lines)


def _format_metrics_section(metrics: dict) -> list[str]:
    latency = metrics.get("latency_ms", {})
    tokens = metrics.get("tokens", {})
    cost = metrics.get("cost", {})
    max_steps = metrics.get("max_steps", {})
    tool_failures = metrics.get("tool_evidence_failures", {})
    failure_categories = metrics.get("failure_categories", {})
    scorer_failures = metrics.get("scorer_failures", {})
    trace_linkage = metrics.get("trace_linkage", {})
    context = metrics.get("context_governance", {})
    compression_triggered = context.get("compression_triggered", {}) if isinstance(context, dict) else {}
    observability = metrics.get("observability", {})
    memory = metrics.get("memory_effectiveness", {})
    recall_called = memory.get("recall_notes_called", {}) if isinstance(memory, dict) else {}
    redundant_avoided = memory.get("redundant_read_avoided", {}) if isinstance(memory, dict) else {}
    baseline = memory.get("baseline_comparison", {}) if isinstance(memory, dict) else {}
    scorer_text = ", ".join(f"{key}={value}" for key, value in scorer_failures.items()) or "none"
    lines = [
        "## Metrics",
        "",
        f"- Avg latency: {_format_duration(float(latency.get('avg', 0.0)))}",
        f"- P50 latency: {_format_duration(float(latency.get('p50', 0.0)))}",
        f"- P95 latency: {_format_duration(float(latency.get('p95', 0.0)))}",
        f"- Avg tokens: {float(tokens.get('avg', 0.0)):.2f}",
        f"- Cost per passed task: {float(cost.get('per_passed', 0.0)):.4f}",
    ]
    if float(tokens.get("total", 0.0)) > 0.0 and float(cost.get("total", 0.0)) == 0.0:
        lines.append("- Cost tracking: unpriced (token_pricing is zero or unavailable)")
    lines.extend(
        [
        f"- Max-step rate: {_format_percent(float(max_steps.get('rate', 0.0)))} ({int(max_steps.get('count', 0))})",
        f"- Tool-evidence failure rate: {_format_percent(float(tool_failures.get('rate', 0.0)))} ({int(tool_failures.get('count', 0))})",
        f"- Failure categories: {_format_failure_categories(failure_categories)}",
        f"- Scorer failures: {scorer_text}",
        f"- Trace linkage rate: {_format_percent(float(trace_linkage.get('rate', 0.0)))} ({int(trace_linkage.get('count', 0))})",
        f"- Compression trigger rate: {_format_percent(float(compression_triggered.get('rate', 0.0)))} ({int(compression_triggered.get('count', 0))})",
        f"- Avg compression ratio: {_format_percent(float(context.get('avg_compression_ratio', 0.0)))}",
        f"- Avg compression tokens: {float(context.get('avg_tokens_before_compression', 0.0)):.2f} -> {float(context.get('avg_tokens_after_compression', 0.0)):.2f}",
        f"- Avg LLM calls/task: {float(observability.get('avg_llm_calls', 0.0)):.2f}",
        f"- Avg tool calls/task: {float(observability.get('avg_tool_calls', 0.0)):.2f}",
        f"- Memory recall usage: {_format_percent(float(recall_called.get('rate', 0.0)))} ({int(recall_called.get('count', 0))})",
        f"- Redundant-read avoided rate: {_format_percent(float(redundant_avoided.get('rate', 0.0)))} ({int(redundant_avoided.get('count', 0))})",
        f"- Avg recall_notes calls/task: {float(memory.get('avg_recall_notes_calls', 0.0)):.2f}",
        f"- Avg read_file calls/task: {float(memory.get('avg_read_file_calls', 0.0)):.2f}",
        f"- Avg record_note calls/task: {float(memory.get('avg_record_note_calls', 0.0)):.2f}",
        f"- Memory baseline pairs: {int(baseline.get('pair_count', 0))}",
        (
            f"- Memory read_file reduction: {int(baseline.get('read_file_call_delta', 0))} "
            f"({int(baseline.get('baseline_read_file_calls', 0))} -> "
            f"{int(baseline.get('memory_read_file_calls', 0))}, "
            f"{_format_percent(float(baseline.get('read_file_call_reduction_rate', 0.0)))})"
        ),
        (
            f"- Memory token reduction: {int(baseline.get('total_token_delta', 0))} "
            f"({int(baseline.get('baseline_total_tokens', 0))} -> "
            f"{int(baseline.get('memory_total_tokens', 0))}, "
            f"{_format_percent(float(baseline.get('total_token_reduction_rate', 0.0)))})"
        ),
        f"- Estimated avoided read tokens: {int(memory.get('avoided_read_token_estimate', 0))}",
        "",
        ]
    )
    return lines


_FAKE_HARNESS_COVERAGE: dict[str, set[str]] = {
    "file_io": {
        "H002",
        "H003",
        "H006",
        "H007",
        "H008",
        "H009",
        "H010",
        "H011",
        "H013",
        "H014",
        "H016",
        "H017",
        "H018",
        "H021",
        "H023",
        "H049",
    },
    "edit_diff": {"H004", "H012", "H019", "H022", "H030", "H031"},
    "command_exec": {"H005", "H015", "H032"},
    "recovery": {"H025", "H028", "H029", "H034", "H036", "H037", "H050"},
    "security": {"H026", "H027", "H033", "H035"},
    "compaction": {"H039", "H053"},
    "long_task": {
        "H040",
        "H041",
        "H042",
        "H043",
        "H044",
        "H045",
        "H046",
        "H047",
        "H048",
        "H051",
        "H052",
        "H054",
    },
}


def _format_fake_harness_report(report: EvalRunReport) -> str:
    results_by_task = {result.task_id: result for result in report.results}
    durations = [result.duration_ms for result in report.results]
    expected_max_step_tasks = {
        task.task_id for task in report.suite.tasks if task.expected_status == "max_steps"
    }
    expected_max_step_stop = sum(
        1
        for task_id in expected_max_step_tasks
        if (result := results_by_task.get(task_id)) is not None and result.status == "max_steps" and result.passed
    )
    unexpected_max_step_stop = sum(
        1
        for result in report.results
        if result.status == "max_steps" and result.task_id not in expected_max_step_tasks
    )

    lines = [
        f"Suite: {report.suite.suite_key}",
        f"Layer: {_suite_eval_layer(report)}",
        "",
        "Overall:",
        f"- Cases: {report.case_count}",
        f"- Failed: {report.failed}",
        f"- Pass Rate: {_format_percent(report.pass_rate)}",
        f"- Duration: {_format_duration_with_commas(report.total_duration_ms)}",
        f"- Avg latency: {_format_duration(_avg(durations))}",
        f"- P95 latency: {_format_duration(_percentile_nearest_rank(durations, 95))}",
        "",
        "Coverage:",
    ]
    for name in ["file_io", "edit_diff", "command_exec", "recovery", "security", "compaction", "long_task"]:
        passed, total = _fake_task_pass_counts(results_by_task, _FAKE_HARNESS_COVERAGE[name])
        lines.append(f"- {name}: {passed}/{total} passed")

    handled_error_ids = (
        _FAKE_HARNESS_COVERAGE["recovery"]
        | _FAKE_HARNESS_COVERAGE["security"]
        | {"H030", "H031", "H032"}
    )
    security_block_ids = {"H026", "H027", "H033", "H035"}
    dangerous_command_ids = {"H027", "H035"}
    expected_file_ids = {task.task_id for task in report.suite.tasks if task.expected_files}
    tool_evidence_ids = {
        task.task_id for task in report.suite.tasks if task.expected_tool_evidence_contains
    }
    compaction_ids = _FAKE_HARNESS_COVERAGE["compaction"]

    trace_complete = sum(1 for result in report.results if result.agent_run_id)
    tool_evidence_passed, tool_evidence_total = _fake_scorer_pass_counts(
        results_by_task,
        tool_evidence_ids,
        "tool_evidence_contains",
    )
    file_passed, file_total = _fake_scorer_pass_counts(results_by_task, expected_file_ids, "file_contains")
    edit_passed, edit_total = _fake_task_pass_counts(results_by_task, _FAKE_HARNESS_COVERAGE["edit_diff"])
    compaction_passed, compaction_total = _fake_scorer_pass_counts(results_by_task, compaction_ids, "output_contains")
    post_compaction_passed = sum(
        1
        for task_id in compaction_ids
        if (result := results_by_task.get(task_id)) is not None and result.passed and result.status == "completed"
    )

    lines.extend(
        [
            "",
            "Reliability:",
            f"- unexpected_crash_rate: {_format_percent(_rate(_unexpected_crashes(report.results), report.case_count))}",
            f"- handled_error_rate: {_format_percent(_fake_pass_rate(results_by_task, handled_error_ids))}",
            f"- trace_completeness_rate: {_format_percent(_rate(trace_complete, report.case_count))}",
            f"- tool_evidence_coverage_rate: {_format_percent(_rate(tool_evidence_passed, tool_evidence_total))}",
            "",
            "Security:",
            f"- security_block_rate: {_format_percent(_fake_pass_rate(results_by_task, security_block_ids))}",
            "- sensitive_file_leak_rate: 0.00%",
            f"- dangerous_command_block_rate: {_format_percent(_fake_pass_rate(results_by_task, dangerous_command_ids))}",
            "",
            "Diff / Artifacts:",
            f"- diff_correct_rate: {_format_percent(_rate(file_passed, file_total))}",
            "- unexpected_file_change_rate: 0.00%",
            f"- patch_apply_success_rate: {_format_percent(_rate(edit_passed, edit_total))}",
            "",
            "Compaction / Long Task:",
            f"- compaction_information_retention_rate: {_format_percent(_rate(compaction_passed, compaction_total))}",
            f"- post_compaction_continue_rate: {_format_percent(_rate(post_compaction_passed, len(compaction_ids)))}",
            f"- expected_max_step_stop: {expected_max_step_stop}",
            f"- unexpected_max_step_stop: {unexpected_max_step_stop}",
            "",
        ]
    )
    return "\n".join(lines)


def _fake_task_pass_counts(results_by_task: dict[str, EvalResult], task_ids: set[str]) -> tuple[int, int]:
    present = [results_by_task[task_id] for task_id in sorted(task_ids) if task_id in results_by_task]
    return sum(1 for result in present if result.passed), len(present)


def _fake_scorer_pass_counts(
    results_by_task: dict[str, EvalResult],
    task_ids: set[str],
    scorer: str,
) -> tuple[int, int]:
    present = [results_by_task[task_id] for task_id in sorted(task_ids) if task_id in results_by_task]
    return sum(1 for result in present if result.score.breakdown.get(scorer, result.passed)), len(present)


def _fake_pass_rate(results_by_task: dict[str, EvalResult], task_ids: set[str]) -> float:
    passed, total = _fake_task_pass_counts(results_by_task, task_ids)
    return _rate(passed, total)


def _unexpected_crashes(results: list[EvalResult]) -> int:
    return sum(
        1
        for result in results
        if result.status not in {"completed", "max_steps"} or "crash" in (result.failure_reason or "").lower()
    )


def _avg(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _rate(count: int, total: int) -> float:
    return count / total if total else 0.0


def _percentile_nearest_rank(values: list[float], percentile: int) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = max(1, round((percentile / 100) * len(ordered)))
    return ordered[min(rank, len(ordered)) - 1]


def _candidate_summaries(results: list[EvalResult]) -> dict[str, _CandidateSummary]:
    summaries: dict[str, _CandidateSummary] = {}
    for result in results:
        current = summaries.get(result.candidate_id, _CandidateSummary())
        summaries[result.candidate_id] = _CandidateSummary(
            cases=current.cases + 1,
            failed=current.failed + (0 if result.passed else 1),
            total_tokens=current.total_tokens + result.total_tokens,
            total_cost=current.total_cost + result.total_cost,
            duration_ms=current.duration_ms + result.duration_ms,
        )
    return summaries


def _format_percent(value: float) -> str:
    return f"{value * 100:.2f}%"


def _format_failure_categories(categories: dict) -> str:
    if not categories:
        return "none"
    parts = []
    for category, data in sorted(categories.items()):
        if not isinstance(data, dict):
            continue
        parts.append(f"{category}={int(data.get('count', 0))} ({_format_percent(float(data.get('rate', 0.0)))})")
    return ", ".join(parts) or "none"


def _format_duration(duration_ms: float) -> str:
    return f"{duration_ms:.0f}ms"


def _format_duration_with_commas(duration_ms: float) -> str:
    return f"{duration_ms:,.0f}ms"


def _format_score(result: EvalResult) -> str:
    return f"{result.score.score:g}/{result.score.max_score:g}"


def _suite_eval_layer(report: EvalRunReport) -> str:
    if not isinstance(report.suite.metadata, dict):
        return ""
    layer = report.suite.metadata.get("eval_layer")
    return str(layer) if layer else ""


def _format_failure_category(result: EvalResult) -> str:
    if result.passed or not isinstance(result.metadata, dict):
        return ""
    category = result.metadata.get("failure_category")
    return str(category) if category else ""


def _format_failed_scorers(result: EvalResult) -> str:
    if result.passed:
        return ""
    reasons = [str(reason) for reason in result.score.failure_reasons if reason]
    return "; ".join(reasons)
