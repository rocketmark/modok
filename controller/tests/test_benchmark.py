"""Tests for modok_controller.benchmark (M4.6). Fakes the worker call
(deterministic, CI-safe) but exercises real git/apply/pytest, same
discipline as test_m4_fixture.py. The real-model run is a separate,
deliberate, manually-invoked exercise (see docs/llds/ctrl-benchmark.md),
not a CI-gated test."""

from __future__ import annotations

import json

import pytest

from modok_controller.benchmark import DEFAULT_CONTEXT_SIZES_TOKENS, format_report, run_benchmark
from modok_controller.worker_adapter import WorkerInvocation

CORRECT_DIFF = (
    "--- a/widget.py\n"
    "+++ b/widget.py\n"
    "@@ -1,2 +1,4 @@\n"
    " def validate(value):\n"
    "+    if not value:\n"
    "+        raise ValueError('empty input')\n"
    "     return value\n"
)


def _fake_invoke_correct(packet, **kwargs):
    return WorkerInvocation(
        raw_content=json.dumps(
            {
                "base_revision": packet.pinned_commit,
                "completion_status": "complete",
                "diff": CORRECT_DIFF,
                "explanation": "added check",
            }
        ),
        model="fake-model",
        backend_name="fake",
        finish_reason="stop",
        usage={"prompt_tokens": packet.token_estimate, "completion_tokens": 20, "generation_tokens_per_second": 5.0},
    )


def _fake_invoke_blocked(packet, **kwargs):
    return WorkerInvocation(
        raw_content=json.dumps(
            {
                "base_revision": packet.pinned_commit,
                "completion_status": "blocked",
                "diff": "",
                "explanation": "could not find the file",
            }
        ),
        model="fake-model", backend_name="fake", finish_reason="stop", usage={},
    )


def _fake_invoke_network_error(packet, **kwargs):
    raise ConnectionError("backend unreachable")


# @spec CTRL-BENCH-001, CTRL-BENCH-004
def test_run_benchmark_reports_pass_for_each_context_size_with_correct_response():
    report = run_benchmark((500, 1000), invoke_worker_fn=_fake_invoke_correct)

    assert len(report.results) == 2
    assert all(r.passed for r in report.results)
    assert {r.target_tokens for r in report.results} == {500, 1000}


# @spec CTRL-BENCH-004
def test_run_benchmark_reports_failure_reason_when_model_blocks():
    report = run_benchmark((500,), invoke_worker_fn=_fake_invoke_blocked)

    assert report.results[0].passed is False
    assert "blocked" in report.results[0].failure_reason


# @spec CTRL-BENCH-005
def test_run_benchmark_handles_unreachable_backend_without_raising():
    report = run_benchmark((500,), invoke_worker_fn=_fake_invoke_network_error)

    assert report.results[0].passed is False
    assert "worker call failed" in report.results[0].failure_reason


# @spec CTRL-BENCH-003
def test_larger_target_tokens_produces_larger_reported_prompt_tokens():
    report = run_benchmark((500, 4000), invoke_worker_fn=_fake_invoke_correct)
    small, large = report.results
    assert large.prompt_tokens > small.prompt_tokens


# @spec CTRL-BENCH-006
def test_format_report_includes_pass_fail_and_memory():
    report = run_benchmark((500,), invoke_worker_fn=_fake_invoke_correct)
    text = format_report(report)
    assert "target=" in text
    assert "GB" in text


def test_default_context_sizes_match_evolution_plan_suggestion():
    assert DEFAULT_CONTEXT_SIZES_TOKENS == (2_000, 4_000, 8_000)
