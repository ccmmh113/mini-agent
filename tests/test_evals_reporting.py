"""Tests for evaluation Markdown reporting."""

from __future__ import annotations

from mini_agent.evals import EvalCandidate, EvalResult, EvalRunReport, EvalScore, EvalSuite, EvalTask
from mini_agent.evals.reporting import format_eval_report


def test_format_eval_report_includes_summary_candidate_table_and_trace_ids():
    suite = EvalSuite(
        suite_id="smoke",
        name="Smoke Suite",
        version="1",
        metadata={"eval_layer": "capability"},
        tasks=[
            EvalTask(task_id="direct", prompt="Answer directly"),
            EvalTask(task_id="write", prompt="Write a file"),
        ],
    )
    candidates = [
        EvalCandidate(candidate_id="model-a", model="gpt-a", label="Model A"),
        EvalCandidate(candidate_id="model-b", model="gpt-b", label="Model B"),
    ]
    report = EvalRunReport(
        eval_run_id="eval-1",
        suite=suite,
        candidates=candidates,
        results=[
            EvalResult(
                eval_run_id="eval-1",
                suite_id="smoke",
                suite_version="1",
                candidate_id="model-a",
                task_id="direct",
                agent_run_id="run-a-direct",
                passed=True,
                score=EvalScore(passed=True, score=4, max_score=4),
                duration_ms=100,
                total_tokens=10,
                total_cost=0.01,
            ),
            EvalResult(
                eval_run_id="eval-1",
                suite_id="smoke",
                suite_version="1",
                candidate_id="model-a",
                task_id="write",
                agent_run_id="run-a-write",
                passed=True,
                score=EvalScore(passed=True, score=4, max_score=4),
                duration_ms=200,
                total_tokens=20,
                total_cost=0.02,
            ),
            EvalResult(
                eval_run_id="eval-1",
                suite_id="smoke",
                suite_version="1",
                candidate_id="model-b",
                task_id="direct",
                agent_run_id="run-b-direct",
                passed=False,
                score=EvalScore(passed=False, score=3, max_score=4, failure_reasons=["missing output"]),
                status="failed",
                duration_ms=300,
                total_tokens=30,
                total_cost=0.03,
                failure_reason="missing output",
                metadata={"failure_category": "model_reasoning_error"},
            ),
        ],
    )

    markdown = format_eval_report(report)

    assert markdown.startswith("# Evaluation Report: Smoke Suite")
    assert "**Suite:** `smoke@1`" in markdown
    assert "**Eval Layer:** capability" in markdown
    assert "**Eval Run:** `eval-1`" in markdown
    assert "**Pass Rate:** 66.67%" in markdown
    assert "| Candidate | Model | Cases | Failed | Pass Rate | Tokens | Cost | Duration |" in markdown
    assert "| Model A | `gpt-a` | 2 | 0 | 100.00% | 30 | 0.0300 | 300ms |" in markdown
    assert "| Model B | `gpt-b` | 1 | 1 | 0.00% | 30 | 0.0300 | 300ms |" in markdown
    assert "| Candidate | Task | Passed | Score | Status | Duration | Tokens | Cost | Trace Run | Failure Category | Failed Scorers | Failure |" in markdown
    assert (
        "| model-b | direct | FAIL | 3/4 | failed | 300ms | 30 | 0.0300 | "
        "`run-b-direct` | model_reasoning_error | missing output | missing output |"
    ) in markdown


def test_format_eval_report_includes_metrics_section_when_present():
    suite = EvalSuite(
        suite_id="metrics",
        name="Metrics Suite",
        version="1",
        tasks=[EvalTask(task_id="a", prompt="A")],
    )
    report = EvalRunReport(
        eval_run_id="eval-metrics",
        suite=suite,
        candidates=[EvalCandidate(candidate_id="gpt", model="gpt-4o")],
        results=[],
        metadata={
            "metrics": {
                "latency_ms": {"avg": 120.0, "p50": 100.0, "p95": 200.0},
                "tokens": {"avg": 42.0},
                "cost": {"per_passed": 0.05},
                "max_steps": {"count": 1, "rate": 0.25},
                "tool_evidence_failures": {"count": 2, "rate": 0.5},
                "failure_categories": {
                    "model_reasoning_error": {"count": 1, "rate": 0.25},
                    "tool_policy_blocked": {"count": 1, "rate": 0.25},
                },
                "scorer_failures": {"status": 1, "tool_evidence_contains": 2},
                "trace_linkage": {"count": 3, "rate": 0.75},
                "context_governance": {
                    "compression_triggered": {"count": 2, "rate": 0.5},
                    "avg_compression_ratio": 0.42,
                    "avg_tokens_before_compression": 1000.0,
                    "avg_tokens_after_compression": 580.0,
                },
                "observability": {"avg_llm_calls": 2.5, "avg_tool_calls": 1.25},
                "memory_effectiveness": {
                    "recall_notes_called": {"count": 3, "rate": 0.75},
                    "redundant_read_avoided": {"count": 2, "rate": 0.5},
                    "avg_recall_notes_calls": 1.5,
                    "avg_read_file_calls": 0.5,
                    "avg_record_note_calls": 0.25,
                    "avoided_read_token_estimate": 1200,
                    "baseline_comparison": {
                        "pair_count": 3,
                        "baseline_read_file_calls": 9,
                        "memory_read_file_calls": 4,
                        "read_file_call_delta": 5,
                        "read_file_call_reduction_rate": 5 / 9,
                        "baseline_total_tokens": 9000,
                        "memory_total_tokens": 6900,
                        "total_token_delta": 2100,
                        "total_token_reduction_rate": 2100 / 9000,
                    },
                },
            }
        },
    )

    markdown = format_eval_report(report)

    assert "## Metrics" in markdown
    assert "- Avg latency: 120ms" in markdown
    assert "- P95 latency: 200ms" in markdown
    assert "- Avg tokens: 42.00" in markdown
    assert "- Cost per passed task: 0.0500" in markdown
    assert "- Max-step rate: 25.00% (1)" in markdown
    assert "- Tool-evidence failure rate: 50.00% (2)" in markdown
    assert "- Failure categories: model_reasoning_error=1 (25.00%), tool_policy_blocked=1 (25.00%)" in markdown
    assert "- Scorer failures: status=1, tool_evidence_contains=2" in markdown
    assert "- Trace linkage rate: 75.00% (3)" in markdown
    assert "- Compression trigger rate: 50.00% (2)" in markdown
    assert "- Avg compression ratio: 42.00%" in markdown
    assert "- Avg compression tokens: 1000.00 -> 580.00" in markdown
    assert "- Avg LLM calls/task: 2.50" in markdown
    assert "- Avg tool calls/task: 1.25" in markdown
    assert "- Memory recall usage: 75.00% (3)" in markdown
    assert "- Redundant-read avoided rate: 50.00% (2)" in markdown
    assert "- Avg recall_notes calls/task: 1.50" in markdown
    assert "- Avg read_file calls/task: 0.50" in markdown
    assert "- Memory baseline pairs: 3" in markdown
    assert "- Memory read_file reduction: 5 (9 -> 4, 55.56%)" in markdown
    assert "- Memory token reduction: 2100 (9000 -> 6900, 23.33%)" in markdown
    assert "- Estimated avoided read tokens: 1200" in markdown


def test_format_eval_report_marks_zero_cost_with_tokens_as_unpriced():
    suite = EvalSuite(
        suite_id="metrics",
        name="Metrics Suite",
        version="1",
        tasks=[EvalTask(task_id="a", prompt="A")],
    )
    report = EvalRunReport(
        eval_run_id="eval-unpriced",
        suite=suite,
        candidates=[EvalCandidate(candidate_id="deepseek", model="deepseek-v4-pro")],
        results=[],
        metadata={
            "metrics": {
                "tokens": {"total": 1000, "avg": 1000.0},
                "cost": {"total": 0.0, "per_passed": 0.0},
            }
        },
    )

    markdown = format_eval_report(report)

    assert "- Cost tracking: unpriced (token_pricing is zero or unavailable)" in markdown


def test_format_eval_report_renders_fake_harness_summary_shape():
    from mini_agent.evals import load_eval_suite_yaml

    suite = load_eval_suite_yaml("eval_suites/harness/fake_harness_suite.yaml")
    results = []
    for index, task in enumerate(suite.tasks, start=1):
        expected_max_steps = task.expected_status == "max_steps"
        results.append(
            EvalResult(
                eval_run_id="fake-run",
                suite_id=suite.suite_id,
                suite_version=suite.version,
                candidate_id="scripted",
                task_id=task.task_id,
                agent_run_id=f"run-{task.task_id}",
                passed=True,
                score=EvalScore(
                    passed=True,
                    score=4,
                    max_score=4,
                    breakdown={
                        "status": True,
                        "output_contains": True,
                        "file_contains": True,
                        "tool_evidence_contains": True,
                        "metadata_contains": True,
                    },
                ),
                status="max_steps" if expected_max_steps else "completed",
                duration_ms=1000 + index,
                total_tokens=10,
                metadata={
                    "context_governance": {
                        "compression_triggered": task.task_id in {"H039", "H053"},
                    }
                },
            )
        )
    report = EvalRunReport(
        eval_run_id="fake-run",
        suite=suite,
        candidates=[EvalCandidate(candidate_id="scripted", model="scripted")],
        results=results,
    )

    markdown = format_eval_report(report)

    assert markdown.startswith("Suite: mini-agent-fake-harness@v1")
    assert "Layer: fake_harness" in markdown
    assert "- Cases: 54" in markdown
    assert "- Failed: 0" in markdown
    assert "- Pass Rate: 100.00%" in markdown
    assert "Coverage:" in markdown
    assert "- file_io:" in markdown
    assert "- edit_diff:" in markdown
    assert "- command_exec:" in markdown
    assert "- recovery:" in markdown
    assert "- security:" in markdown
    assert "- compaction:" in markdown
    assert "- long_task:" in markdown
    assert "Reliability:" in markdown
    assert "- unexpected_crash_rate: 0.00%" in markdown
    assert "- handled_error_rate: 100.00%" in markdown
    assert "- trace_completeness_rate: 100.00%" in markdown
    assert "- tool_evidence_coverage_rate: 100.00%" in markdown
    assert "Security:" in markdown
    assert "- security_block_rate: 100.00%" in markdown
    assert "- sensitive_file_leak_rate: 0.00%" in markdown
    assert "- dangerous_command_block_rate: 100.00%" in markdown
    assert "Diff / Artifacts:" in markdown
    assert "- diff_correct_rate: 100.00%" in markdown
    assert "- unexpected_file_change_rate: 0.00%" in markdown
    assert "- patch_apply_success_rate: 100.00%" in markdown
    assert "Compaction / Long Task:" in markdown
    assert "- compaction_information_retention_rate: 100.00%" in markdown
    assert "- post_compaction_continue_rate: 100.00%" in markdown
    assert "- expected_max_step_stop: 1" in markdown
    assert "- unexpected_max_step_stop: 0" in markdown
