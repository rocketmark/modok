"""Tests for modok_controller.orchestrator -- the M1.4 deterministic no-op
cycle, proven against synthetic fixture data. Written before implementation
(Phase 5). Each test cites its EARS spec via @spec."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from modok_controller import draft_pr as draft_pr_module
from modok_controller.candidate_events import content_hash as compute_content_hash
from modok_controller.execution import StepResult
from modok_controller.policy import ActorType, ProjectPolicy
from modok_controller.run_ledger import LiveIssueState, get_run, load_context_retrievals
from modok_controller.orchestrator import run_cycle as _real_run_cycle

_ENTRY_CONTENT_HASH = compute_content_hash(
    {"summary": "s", "raw_text": "body", "labels": ["modok:ready"], "status": "open"}
)

#: This module tests the CYCLE's own resumability/idempotency logic
#: (CTRL-ORCH-*) -- what EXECUTING/VERIFYING/the draft-PR step actually do
#: is modok_controller.execution's/draft_pr's own concern, covered by
#: test_execution.py/test_draft_pr.py. These trivial-success fakes stand
#: in for them here, reinstating the exact "always succeeds" semantics
#: these tests were written against before M4.4/M4.5 gave those steps
#: real work. Flipping PRODUCTION_EXECUTION_ENABLED here is scoped to
#: this test module only (monkeypatch, auto-restored) and is paired with
#: a fake GitHubPrApi that never makes a real network call -- this is
#: "isolated fixtures," not production enablement.
_ALWAYS_ADVANCE = StepResult(outcome="advance", reason="fake success")


class _FakeGitHubPrApi:
    def list_pull_requests(self, repo, head_branch):
        return []

    def create_pull_request(self, repo, head_branch, base_branch, title, body, *, draft):
        return "https://example.invalid/pr/1"


@pytest.fixture(autouse=True)
def _production_gate_open_for_fake_api_only(monkeypatch):
    monkeypatch.setattr(draft_pr_module, "PRODUCTION_EXECUTION_ENABLED", True)


def run_cycle(*args, **kwargs):
    kwargs.setdefault("run_executing_step_fn", lambda *a, **k: _ALWAYS_ADVANCE)
    kwargs.setdefault("run_verifying_step_fn", lambda *a, **k: _ALWAYS_ADVANCE)
    kwargs.setdefault("github_api_fn", lambda: _FakeGitHubPrApi())
    return _real_run_cycle(*args, **kwargs)


def _policy(approved=("alice",)):
    return ProjectPolicy(
        project_slug="stagehand",
        repo="rocketmark/stagehand",
        approved_operators=frozenset(approved),
        local_repo_path=Path("/fake/repo"),
    )


def _entry(journal_seq, ticket_id="1", labels=("modok:ready",), author_login="carol"):
    return {
        "journal_seq": journal_seq,
        "kind": "customer_issue",
        "data": {
            "ticket_id": ticket_id,
            "summary": "s",
            "raw_text": "body",
            "status": "open",
            "source_system": "github",
            "ticket_kind": None,
            "labels": list(labels),
            "author_login": author_login,
        },
        "created_at": "2026-12-30T00:00:00Z",
    }


def _journal_payload(entries, next_cursor=None):
    return {
        "schema_version": 1,
        "project": "stagehand",
        "entries": entries,
        "next_cursor": next_cursor if next_cursor is not None else (entries[-1]["journal_seq"] if entries else 0),
        "gap_detected": False,
        "invalid_cursor": False,
        "earliest_available_cursor": None,
    }


def _clean_live(actor_login="alice", content_hash=_ENTRY_CONTENT_HASH):
    return LiveIssueState(
        actor_login=actor_login, actor_type=ActorType.HUMAN, content_hash=content_hash, label_present=True
    )


# @spec CTRL-ORCH-002, CTRL-ORCH-004
def test_full_cycle_completes_a_clean_candidate(tmp_path):
    path = tmp_path / "run_state.db"
    payload = _journal_payload([_entry(1)])

    result = run_cycle(
        "stagehand",
        _policy(),
        path=path,
        modok_call=lambda args: payload,
        live_state_fetch=lambda run: _clean_live(),
    )

    assert len(result.completed) == 1
    assert result.blocked == []
    assert result.rejected == []


# @spec CTRL-ORCH-007
def test_unauthorized_actor_ends_up_rejected_not_completed(tmp_path):
    path = tmp_path / "run_state.db"
    payload = _journal_payload([_entry(1)])

    result = run_cycle(
        "stagehand",
        _policy(approved=("someone-else",)),
        path=path,
        modok_call=lambda args: payload,
        live_state_fetch=lambda run: _clean_live(actor_login="alice"),
    )

    assert result.completed == []
    assert len(result.rejected) == 1


# @spec CTRL-ORCH-003, CTRL-ORCH-005
def test_second_cycle_does_not_change_or_duplicate_completed_runs(tmp_path):
    path = tmp_path / "run_state.db"
    payload = _journal_payload([_entry(1)])

    run_cycle(
        "stagehand", _policy(), path=path, modok_call=lambda args: payload,
        live_state_fetch=lambda run: _clean_live(),
    )
    result2 = run_cycle(
        "stagehand", _policy(), path=path, modok_call=lambda args: payload,
        live_state_fetch=lambda run: _clean_live(),
    )

    assert result2.completed == []  # nothing new to complete -- already done
    conn = sqlite3.connect(str(path))
    transition_count = conn.execute(
        "SELECT COUNT(*) FROM run_transitions WHERE to_state = 'COMPLETED'"
    ).fetchone()[0]
    conn.close()
    assert transition_count == 1  # not duplicated


# @spec CTRL-ORCH-006
def test_crash_after_authorized_resumes_to_completed(tmp_path):
    path = tmp_path / "run_state.db"
    payload = _journal_payload([_entry(1)])

    # First cycle, but simulate a crash right after AUTHORIZED by manually
    # stopping the run there (standing in for "the process died before the
    # next capability call").
    from modok_controller.candidate_events import candidates_for_project
    from modok_controller.run_ledger import authorize, create_run_from_candidate

    # Prime the candidate row the same way consume_once would, without
    # running the rest of the cycle.
    from modok_controller.candidate_events import consume_once

    consume_once("stagehand", _policy(), path=path, modok_call=lambda args: payload)
    row = candidates_for_project("stagehand", path=path)[0]
    run_id = create_run_from_candidate(
        admission_key=row["admission_key"],
        project_slug="stagehand",
        repo="rocketmark/stagehand",
        ticket_id=row["ticket_id"],
        pinned_content_hash=row["content_hash"],
        issue_author=row["author_login"],
        path=path,
    )
    authorize(run_id, _policy(), _clean_live(content_hash=row["content_hash"]), path=path)
    assert get_run(run_id, path=path)["state"] == "AUTHORIZED"

    # Resume via a normal cycle -- must not re-authorize from RECEIVED,
    # must reach COMPLETED.
    result = run_cycle(
        "stagehand", _policy(), path=path, modok_call=lambda args: payload,
        live_state_fetch=lambda run: _clean_live(content_hash=run["pinned_content_hash"]),
    )

    assert run_id in result.completed
    conn = sqlite3.connect(str(path))
    reauthorized = conn.execute(
        "SELECT COUNT(*) FROM run_transitions WHERE run_id = ? AND to_state = 'AUTHORIZED'", (run_id,)
    ).fetchone()[0]
    conn.close()
    assert reauthorized == 1  # authorized exactly once, not re-run


# ---------------------------------------------------------------------------
# CTRL-ORCH-008 -- live-fetch failure isolation (resolves CTRL-GHAPI-008)
# ---------------------------------------------------------------------------


# @spec CTRL-ORCH-008
def test_live_fetch_failure_does_not_abort_other_candidates(tmp_path):
    path = tmp_path / "run_state.db"
    payload = _journal_payload([_entry(1, ticket_id="1"), _entry(2, ticket_id="2")])

    def flaky_fetch(run):
        if run["ticket_id"] == "1":
            raise RuntimeError("GitHub unreachable")
        return _clean_live()

    result = run_cycle(
        "stagehand", _policy(), path=path, modok_call=lambda args: payload,
        live_state_fetch=flaky_fetch,
    )

    assert len(result.errored) == 1
    assert len(result.completed) == 1  # ticket 2 still processed normally


# @spec CTRL-ORCH-008
def test_live_fetch_failure_leaves_run_state_untouched(tmp_path):
    path = tmp_path / "run_state.db"
    payload = _journal_payload([_entry(1, ticket_id="1")])

    def always_fails(run):
        raise RuntimeError("GitHub unreachable")

    result = run_cycle(
        "stagehand", _policy(), path=path, modok_call=lambda args: payload,
        live_state_fetch=always_fails,
    )

    run_id = result.errored[0]
    assert get_run(run_id, path=path)["state"] == "RECEIVED"  # never touched


# @spec CTRL-ORCH-008
def test_live_fetch_failure_then_recovery_resumes_normally(tmp_path):
    path = tmp_path / "run_state.db"
    payload = _journal_payload([_entry(1, ticket_id="1")])

    calls = {"n": 0}

    def fails_once_then_succeeds(run):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("transient failure")
        return _clean_live()

    result1 = run_cycle(
        "stagehand", _policy(), path=path, modok_call=lambda args: payload,
        live_state_fetch=fails_once_then_succeeds,
    )
    assert len(result1.errored) == 1

    result2 = run_cycle(
        "stagehand", _policy(), path=path, modok_call=lambda args: payload,
        live_state_fetch=fails_once_then_succeeds,
    )
    assert len(result2.completed) == 1
    assert result2.errored == []


# ---------------------------------------------------------------------------
# M4.4 -- real EXECUTING/VERIFYING wiring (CTRL-EXEC-009, CTRL-EXEC-010)
# ---------------------------------------------------------------------------


# @spec CTRL-EXEC-009
def test_no_local_repo_path_blocks_at_executing(tmp_path):
    path = tmp_path / "run_state.db"
    payload = _journal_payload([_entry(1)])
    policy = ProjectPolicy(
        project_slug="stagehand", repo="rocketmark/stagehand", approved_operators=frozenset(("alice",))
    )  # no local_repo_path

    result = run_cycle(
        "stagehand", policy, path=path, modok_call=lambda args: payload,
        live_state_fetch=lambda run: _clean_live(),
    )

    assert result.completed == []
    assert len(result.blocked) == 1
    run_id = result.blocked[0]
    assert get_run(run_id, path=path)["blocked_reason"] == "no local_repo_path configured for this project"


# @spec CTRL-EXEC-010
def test_executing_retry_outcome_goes_to_retry_wait_then_resumes_next_cycle(tmp_path):
    path = tmp_path / "run_state.db"
    payload = _journal_payload([_entry(1)])
    attempts = {"n": 0}

    def flaky_executing_step(*a, **k):
        attempts["n"] += 1
        if attempts["n"] == 1:
            return StepResult(outcome="retry", reason="model response invalid")
        return _ALWAYS_ADVANCE

    kwargs = dict(
        path=path,
        modok_call=lambda args: payload,
        live_state_fetch=lambda run: _clean_live(),
        run_executing_step_fn=flaky_executing_step,
        run_verifying_step_fn=lambda *a, **k: _ALWAYS_ADVANCE,
    )

    result1 = run_cycle("stagehand", _policy(), **kwargs)
    assert result1.completed == []
    assert result1.blocked == []  # RETRY_WAIT is not terminal, not reported as blocked

    # RETRY_WAIT->EXECUTING happens on its own cycle (a deliberate pause,
    # not an in-call loop); the retried EXECUTING attempt is the cycle
    # after that.
    run_cycle("stagehand", _policy(), **kwargs)
    result3 = run_cycle("stagehand", _policy(), **kwargs)

    assert len(result3.completed) == 1
    run_id = result3.completed[0]
    assert get_run(run_id, path=path)["retry_count"] == 1


# @spec CTRL-EXEC-010
def test_executing_retry_exhausted_fails_run(tmp_path):
    path = tmp_path / "run_state.db"
    payload = _journal_payload([_entry(1)])

    kwargs = dict(
        path=path,
        modok_call=lambda args: payload,
        live_state_fetch=lambda run: _clean_live(),
        run_executing_step_fn=lambda *a, **k: StepResult(outcome="retry", reason="model response invalid"),
        run_verifying_step_fn=lambda *a, **k: _ALWAYS_ADVANCE,
    )

    from modok_controller.execution import MAX_REPAIR_ATTEMPTS

    result = None
    for _ in range((MAX_REPAIR_ATTEMPTS + 2) * 2):
        result = run_cycle("stagehand", _policy(), **kwargs)
        if result.completed or result.blocked:
            break

    run_id_rows = sqlite3.connect(str(path)).execute("SELECT run_id, state FROM runs").fetchall()
    assert any(state == "FAILED" for _, state in run_id_rows)


# @spec CTRL-ORCH-010
def test_context_retrieval_retry_does_not_increment_repair_retry_count(tmp_path):
    """A needs_more_context retry (StepResult.counts_as_repair_attempt=
    False) resumes through RETRY_WAIT exactly like a repair retry, but
    must never consume retry_count/MAX_REPAIR_ATTEMPTS -- that budget is
    for repair attempts only (ADR-0015)."""
    path = tmp_path / "run_state.db"
    payload = _journal_payload([_entry(1)])
    attempts = {"n": 0}

    def context_retrieval_then_advance(*a, **k):
        attempts["n"] += 1
        if attempts["n"] == 1:
            return StepResult(
                outcome="retry", reason="requested additional context: helper.py (resolved)",
                counts_as_repair_attempt=False,
            )
        return _ALWAYS_ADVANCE

    kwargs = dict(
        path=path,
        modok_call=lambda args: payload,
        live_state_fetch=lambda run: _clean_live(),
        run_executing_step_fn=context_retrieval_then_advance,
        run_verifying_step_fn=lambda *a, **k: _ALWAYS_ADVANCE,
    )

    run_cycle("stagehand", _policy(), **kwargs)  # EXECUTING -> RETRY_WAIT (context retrieval)
    run_cycle("stagehand", _policy(), **kwargs)  # RETRY_WAIT -> EXECUTING (the pause)
    result3 = run_cycle("stagehand", _policy(), **kwargs)  # EXECUTING -> ... -> COMPLETED

    assert len(result3.completed) == 1
    run_id = result3.completed[0]
    assert get_run(run_id, path=path)["retry_count"] == 0


# @spec CTRL-ORCH-011
def test_crash_between_context_retrieval_and_resumption_does_not_lose_or_duplicate_it(tmp_path):
    """Simulates a crash/restart by simply calling run_cycle again from a
    fresh process's perspective -- no in-memory state survives between
    calls in this test harness already, which is exactly the property
    being exercised: everything needed to resume lives in run_state.db."""
    path = tmp_path / "run_state.db"
    payload = _journal_payload([_entry(1)])
    attempts = {"n": 0}

    def context_retrieval_then_advance(run, repo_path, **k):
        attempts["n"] += 1
        if attempts["n"] == 1:
            from modok_controller.run_ledger import increment_context_retrieval_count, record_context_retrieval

            record_context_retrieval(
                run["run_id"], "helper.py", "read_file", "resolved", byte_size=10, path=path
            )
            increment_context_retrieval_count(run["run_id"], path=path)
            return StepResult(
                outcome="retry", reason="requested additional context: helper.py (resolved)",
                counts_as_repair_attempt=False,
            )
        return _ALWAYS_ADVANCE

    kwargs = dict(
        path=path,
        modok_call=lambda args: payload,
        live_state_fetch=lambda run: _clean_live(),
        run_executing_step_fn=context_retrieval_then_advance,
        run_verifying_step_fn=lambda *a, **k: _ALWAYS_ADVANCE,
    )

    run_cycle("stagehand", _policy(), **kwargs)  # records the retrieval, -> RETRY_WAIT
    run_id = sqlite3.connect(str(path)).execute("SELECT run_id FROM runs").fetchone()[0]
    assert len(load_context_retrievals(run_id, path=path)) == 1  # recorded, durable, before any resumption

    # "Crash and restart": subsequent run_cycle calls are the only thing
    # that happens next -- nothing in-process carries over.
    run_cycle("stagehand", _policy(), **kwargs)  # RETRY_WAIT -> EXECUTING (the pause)
    result3 = run_cycle("stagehand", _policy(), **kwargs)

    assert len(result3.completed) == 1
    assert len(load_context_retrievals(run_id, path=path)) == 1  # neither lost nor duplicated
    assert get_run(run_id, path=path)["context_retrieval_count"] == 1


# @spec CTRL-ORCH-009 (via draft_pr's own gate)
def test_review_ready_stays_pending_when_production_gate_closed(tmp_path, monkeypatch):
    monkeypatch.setattr(draft_pr_module, "PRODUCTION_EXECUTION_ENABLED", False)  # the real default
    path = tmp_path / "run_state.db"
    payload = _journal_payload([_entry(1)])

    result = run_cycle(
        "stagehand", _policy(), path=path, modok_call=lambda args: payload,
        live_state_fetch=lambda run: _clean_live(),
    )

    assert result.completed == []
    assert result.blocked == []
    run_id_rows = sqlite3.connect(str(path)).execute("SELECT run_id, state FROM runs").fetchall()
    assert any(state == "REVIEW_READY" for _, state in run_id_rows)
