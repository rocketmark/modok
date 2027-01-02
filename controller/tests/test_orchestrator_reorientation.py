"""Orchestrator-level integration tests for M4F.2 contradiction-triggered
re-orientation: the real orchestrator, the real run ledger (temp SQLite),
and the real handle_verification_failure_reorientation/
pending_reorientation_resume/record_target_criterion_outcome functions
-- only context_compiler/resolve_retrieval_request are faked (the same
way test_execution.py fakes them for run_executing_step), since they'd
otherwise need a real git repository. This is the integration layer
test_reorientation.py's own unit tests don't cover: does the real
orchestrator state machine actually reach, call, and act on these
functions' real return values. Each test cites its EARS spec via @spec."""

from __future__ import annotations

from functools import partial
from pathlib import Path

import pytest

from modok_controller import draft_pr as draft_pr_module
from modok_controller.candidate_events import content_hash as compute_content_hash
from modok_controller.context_compiler import CompiledContext, ContextReference, RetrievalOutcome
from modok_controller.execution import StepResult, handle_verification_failure_reorientation
from modok_controller.orchestrator import run_cycle as _real_run_cycle
from modok_controller.policy import ActorType, ProjectPolicy
from modok_controller.run_ledger import LiveIssueState, get_run, load_ooda_decisions

_ENTRY_CONTENT_HASH = compute_content_hash(
    {"summary": "s", "raw_text": "body", "labels": ["modok:ready"], "status": "open"}
)

_JUNIT_ONE_FAILURE = (
    '<?xml version="1.0" encoding="utf-8"?><testsuites name="pytest tests">'
    '<testsuite name="pytest" errors="0" failures="1" skipped="0" tests="1">'
    '<testcase classname="test_x" name="test_a" time="0.000">'
    '<failure message="f">f</failure></testcase>'
    "</testsuite></testsuites>"
)

_JUNIT_PASSED = (
    '<?xml version="1.0" encoding="utf-8"?><testsuites name="pytest tests">'
    '<testsuite name="pytest" errors="0" failures="0" skipped="0" tests="1">'
    '<testcase classname="test_x" name="test_a" time="0.000" />'
    "</testsuite></testsuites>"
)

_STDOUT_DEEP = """F                                                                        [100%]
=================================== FAILURES ===================================
____________________________________ test_a _____________________________________

    def test_a():
>       assert helper() == 1

test_x.py:4:
_ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _

    def helper():
>       return 1 / 0
E       ZeroDivisionError: division by zero

helper.py:2: ZeroDivisionError
=========================== short test summary info ============================
FAILED test_x.py::test_a - ZeroDivisionError: division by zero
1 failed in 0.01s
"""

_STDOUT_OUTSIDE = """F                                                                        [100%]
=================================== FAILURES ===================================
____________________________________ test_a _____________________________________

    def test_a():
>       json.loads(bad)
E       json.decoder.JSONDecodeError: Expecting value

/opt/homebrew/lib/python3.15/json/decoder.py:374: JSONDecodeError
=========================== short test summary info ============================
FAILED test_x.py::test_a - json.decoder.JSONDecodeError: Expecting value
1 failed in 0.01s
"""

_ALWAYS_ADVANCE = StepResult(outcome="advance", reason="fake success")


class _FakeGitHubPrApi:
    def list_pull_requests(self, repo, head_branch):
        return []

    def create_pull_request(self, repo, head_branch, base_branch, title, body, *, draft):
        return "https://example.invalid/pr/1"


@pytest.fixture(autouse=True)
def _production_gate_open_for_fake_api_only(monkeypatch):
    monkeypatch.setattr(draft_pr_module, "PRODUCTION_EXECUTION_ENABLED", True)


def _compiled(references=()):
    return CompiledContext(
        project_slug="stagehand", ticket_id="1", pinned_commit=_ENTRY_CONTENT_HASH,
        affected_features=(), references=tuple(references),
    )


def run_cycle(*args, reorientation_fn=None, target_outcome_fn=None, **kwargs):
    kwargs.setdefault("run_executing_step_fn", lambda *a, **k: _ALWAYS_ADVANCE)
    kwargs.setdefault("github_api_fn", lambda: _FakeGitHubPrApi())
    kwargs.setdefault(
        "current_worktree_diff_fn", lambda run: "--- a/real_fix.py\n+++ b/real_fix.py\n@@ -1 +1 @@\n-x\n+y\n"
    )
    if reorientation_fn is not None:
        kwargs.setdefault("handle_verification_failure_reorientation_fn", reorientation_fn)
    if target_outcome_fn is not None:
        kwargs.setdefault("record_target_criterion_outcome_fn", target_outcome_fn)
    return _real_run_cycle(*args, **kwargs)


def _policy(approved=("alice",)):
    return ProjectPolicy(
        project_slug="stagehand", repo="rocketmark/stagehand",
        approved_operators=frozenset(approved), local_repo_path=Path("/fake/repo"),
    )


def _entry(journal_seq, ticket_id="1"):
    return {
        "journal_seq": journal_seq,
        "kind": "customer_issue",
        "data": {
            "ticket_id": ticket_id, "summary": "s", "raw_text": "body", "status": "open",
            "source_system": "github", "ticket_kind": None, "labels": ["modok:ready"],
            "author_login": "carol",
        },
        "created_at": "2026-12-30T00:00:00Z",
    }


def _journal_payload(entries):
    return {
        "schema_version": 1, "project": "stagehand", "entries": entries,
        "next_cursor": entries[-1]["journal_seq"] if entries else 0,
        "gap_detected": False, "invalid_cursor": False, "earliest_available_cursor": None,
    }


def _clean_live():
    return LiveIssueState(
        actor_login="alice", actor_type=ActorType.HUMAN, content_hash=_ENTRY_CONTENT_HASH, label_present=True
    )


def _real_reorientation_with_fakes(compile_context_fn, resolve_retrieval_request_fn):
    """The REAL handle_verification_failure_reorientation, with only its
    own context_compiler dependencies faked (no real git repo available
    in this test) -- record_ooda_decision/check_retrieval_limits are the
    real functions, exercised against the real temp run ledger."""
    return partial(
        handle_verification_failure_reorientation,
        compile_context_fn=compile_context_fn,
        load_context_retrievals_fn=lambda *a, **k: [],
        resolve_retrieval_request_fn=resolve_retrieval_request_fn,
    )


# @spec CTRL-DECIDE-010 (orchestrator integration)
def test_verifying_failure_with_new_evidence_resumes_via_retry_wait(tmp_path):
    path = tmp_path / "run_state.db"
    payload = _journal_payload([_entry(1)])
    attempts = {"n": 0}

    def flaky_verifying_step(run):
        attempts["n"] += 1
        if attempts["n"] == 1:
            return StepResult(
                outcome="retry", reason="tests failed", verification_stdout=_STDOUT_DEEP,
                junit_report=_JUNIT_ONE_FAILURE,
            )
        return _ALWAYS_ADVANCE

    new_ref = ContextReference(kind="code", path="helper.py", status="resolved", excerpt="def helper(): ...")
    reorientation_fn = _real_reorientation_with_fakes(
        compile_context_fn=lambda *a, **k: _compiled(references=()),
        resolve_retrieval_request_fn=lambda *a, **k: RetrievalOutcome(
            reference=new_ref, capability_used="read_file", outcome="resolved"
        ),
    )

    kwargs = dict(
        path=path, modok_call=lambda args: payload, live_state_fetch=lambda run: _clean_live(),
        run_verifying_step_fn=flaky_verifying_step,
    )

    result1 = run_cycle("stagehand", _policy(), reorientation_fn=reorientation_fn, **kwargs)
    assert result1.completed == []
    assert result1.blocked == []

    run_cycle("stagehand", _policy(), reorientation_fn=reorientation_fn, **kwargs)  # RETRY_WAIT -> EXECUTING
    result3 = run_cycle("stagehand", _policy(), reorientation_fn=reorientation_fn, **kwargs)  # EXECUTING -> VERIFYING -> advance

    assert len(result3.completed) == 1
    run_id = result3.completed[0]
    assert get_run(run_id, path=path)["retry_count"] == 1  # still consumed, unchanged from ordinary retry
    assert get_run(run_id, path=path)["context_retrieval_count"] == 1

    decisions = load_ooda_decisions(run_id, path=path)
    assert decisions[0]["classification"] == "evidence_beyond_compiled_context"


# @spec CTRL-DECIDE-009 (orchestrator integration: genuinely out-of-scope blocks)
def test_verifying_failure_outside_authorized_scope_blocks(tmp_path):
    path = tmp_path / "run_state.db"
    payload = _journal_payload([_entry(1)])

    def always_fails_outside_scope(run):
        return StepResult(
            outcome="retry", reason="tests failed", verification_stdout=_STDOUT_OUTSIDE,
            junit_report=_JUNIT_ONE_FAILURE,
        )

    reorientation_fn = _real_reorientation_with_fakes(
        compile_context_fn=lambda *a, **k: _compiled(references=()),
        resolve_retrieval_request_fn=lambda *a, **k: (_ for _ in ()).throw(AssertionError()),
    )

    result = run_cycle(
        "stagehand", _policy(), path=path, modok_call=lambda args: payload,
        live_state_fetch=lambda run: _clean_live(), run_verifying_step_fn=always_fails_outside_scope,
        reorientation_fn=reorientation_fn,
    )

    assert result.completed == []
    assert len(result.blocked) == 1
    run_id = result.blocked[0]
    run = get_run(run_id, path=path)
    assert run["state"] == "BLOCKED"
    assert "evidence_outside_authorized_scope" in run["blocked_reason"]
    decisions = load_ooda_decisions(run_id, path=path)
    assert decisions[0]["classification"] == "evidence_outside_authorized_scope"


# @spec CTRL-DECIDE-034 fix (orchestrator integration: crash-then-resume)
def test_crash_between_reorientation_commit_and_retry_wait_resumes_without_reverifying(tmp_path):
    path = tmp_path / "run_state.db"
    payload = _journal_payload([_entry(1)])
    verifying_calls = {"n": 0}

    def counting_verifying_step(run):
        verifying_calls["n"] += 1
        if verifying_calls["n"] == 1:
            return StepResult(
                outcome="retry", reason="tests failed", verification_stdout=_STDOUT_DEEP,
                junit_report=_JUNIT_ONE_FAILURE,
            )
        return _ALWAYS_ADVANCE

    new_ref = ContextReference(kind="code", path="helper.py", status="resolved", excerpt="def helper(): ...")
    reorientation_fn = _real_reorientation_with_fakes(
        compile_context_fn=lambda *a, **k: _compiled(references=()),
        resolve_retrieval_request_fn=lambda *a, **k: RetrievalOutcome(
            reference=new_ref, capability_used="read_file", outcome="resolved"
        ),
    )

    kwargs = dict(
        path=path, modok_call=lambda args: payload, live_state_fetch=lambda run: _clean_live(),
        run_verifying_step_fn=counting_verifying_step, reorientation_fn=reorientation_fn,
    )

    run_cycle("stagehand", _policy(), **kwargs)  # RECEIVED -> ... -> VERIFYING(fail) -> reorientation -> RETRY_WAIT

    # Simulate the crash precisely: a real crash between the
    # reorientation transaction committing and the RETRY_WAIT transition
    # committing means that LATTER transition never happened at all --
    # not merely that `state` shows something else. Rewinding only the
    # `state` column (leaving the real RETRY_WAIT run_transitions row in
    # place) would NOT reproduce this: transitions_count_at_recording
    # would then legitimately differ from the current count, and
    # pending_reorientation_resume would correctly (but, for this test,
    # unhelpfully) say "not pending". Remove that one row too, so both
    # `state` and `transitions_count` match what a genuine crash at that
    # exact point would have left behind.
    import sqlite3

    conn = sqlite3.connect(path)
    run_id = conn.execute("SELECT run_id FROM runs LIMIT 1").fetchone()[0]
    # Also rewind retry_count: in the real sequence, increment_retry_count
    # commits AFTER the reorientation transaction but BEFORE the
    # RETRY_WAIT transition -- a crash at this exact point means neither
    # of those later commits happened either. Leaving retry_count
    # incremented would make the resume path's own (separate)
    # increment_retry_count call double-count it -- precisely the
    # "additional repair attempt" the fix must not introduce.
    conn.execute(
        "UPDATE runs SET state = 'VERIFYING', retry_count = retry_count - 1 WHERE run_id = ?", (run_id,)
    )
    conn.execute(
        "DELETE FROM run_transitions WHERE rowid = ("
        "SELECT MAX(rowid) FROM run_transitions WHERE run_id = ? AND to_state = 'RETRY_WAIT')",
        (run_id,),
    )
    conn.commit()
    conn.close()

    verifying_calls_before_resume = verifying_calls["n"]
    run_cycle("stagehand", _policy(), **kwargs)  # should resume directly, NOT call run_verifying_step_fn again

    assert verifying_calls["n"] == verifying_calls_before_resume  # re-verification never happened
    assert get_run(run_id, path=path)["state"] == "RETRY_WAIT"
    assert get_run(run_id, path=path)["retry_count"] == 1  # consumed exactly once, not twice
    assert len(load_ooda_decisions(run_id, path=path)) == 1  # no artificial second decision


# @spec CTRL-DECIDE-013 (orchestrator integration)
def test_verifying_success_records_target_criterion_verified(tmp_path):
    path = tmp_path / "run_state.db"
    payload = _journal_payload([_entry(1)])
    attempts = {"n": 0}

    def flaky_verifying_step(run):
        attempts["n"] += 1
        if attempts["n"] == 1:
            return StepResult(
                outcome="retry", reason="tests failed", verification_stdout=_STDOUT_DEEP,
                junit_report=_JUNIT_ONE_FAILURE,
            )
        return StepResult(outcome="advance", reason="tests passed", junit_report=_JUNIT_PASSED)

    reorientation_fn = _real_reorientation_with_fakes(
        compile_context_fn=lambda *a, **k: _compiled(references=()),
        resolve_retrieval_request_fn=lambda *a, **k: RetrievalOutcome(
            reference=None, capability_used="read_file", outcome="unresolved"
        ),
    )

    kwargs = dict(
        path=path, modok_call=lambda args: payload, live_state_fetch=lambda run: _clean_live(),
        run_verifying_step_fn=flaky_verifying_step, reorientation_fn=reorientation_fn,
    )
    run_cycle("stagehand", _policy(), **kwargs)
    run_cycle("stagehand", _policy(), **kwargs)
    result3 = run_cycle("stagehand", _policy(), **kwargs)

    assert len(result3.completed) == 1
    run_id = result3.completed[0]
    decisions = load_ooda_decisions(run_id, path=path)
    assert decisions[-1]["classification"] == "target_criterion_verified"
