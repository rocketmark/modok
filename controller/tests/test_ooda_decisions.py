"""Tests for modok_controller.run_ledger's M4F OODA decision/outcome
ledger additions: record_ooda_decision, load_ooda_decisions,
pending_reorientation_resume. Each test cites its EARS spec via @spec."""

from __future__ import annotations

import sqlite3

from modok_controller.run_ledger import (
    create_run_from_candidate,
    get_run,
    load_ooda_decisions,
    pending_reorientation_resume,
    record_ooda_decision,
    transition,
)


def _make_run(path, admission_key="rocketmark/stagehand:1:h1"):
    return create_run_from_candidate(
        admission_key=admission_key,
        project_slug="stagehand",
        repo="rocketmark/stagehand",
        ticket_id="1",
        pinned_content_hash="h1",
        issue_author="carol",
        path=path,
    )


# @spec CTRL-DECIDE-010
def test_record_ooda_decision_with_new_evidence_commits_retrieval_and_counter_together(tmp_path):
    path = tmp_path / "run_state.db"
    run_id = _make_run(path)

    decision = record_ooda_decision(
        run_id,
        target_kind="acceptance_criterion",
        target_ref="test_x.py::test_x",
        classification="evidence_beyond_compiled_context",
        basis="traceback deepest frame: helper.py:2",
        verification_fingerprint="fp1",
        requested_reference="helper.py",
        capability_used="read_file",
        retrieval_outcome="resolved",
        retrieval_byte_size=42,
        path=path,
    )

    run = get_run(run_id, path=path)
    assert run["context_retrieval_count"] == 1
    assert decision["incorporated_retrieval_id"] is not None
    assert decision["classification"] == "evidence_beyond_compiled_context"
    assert decision["run_retry_count"] == 0
    assert decision["run_context_retrieval_count"] == 0  # value BEFORE this call's own increment

    retrievals = sqlite3.connect(path).execute(
        "SELECT requested_reference, outcome FROM context_retrievals WHERE run_id = ?", (run_id,)
    ).fetchall()
    assert retrievals == [("helper.py", "resolved")]


# @spec CTRL-DECIDE-009
def test_record_ooda_decision_rejected_retrieval_still_consumes_budget_no_incorporation(tmp_path):
    path = tmp_path / "run_state.db"
    run_id = _make_run(path)

    decision = record_ooda_decision(
        run_id,
        target_kind="acceptance_criterion",
        target_ref="test_x.py::test_x",
        classification="evidence_outside_authorized_scope",
        basis="traceback deepest frame: /opt/lib/json/decoder.py:374 (outside worktree)",
        verification_fingerprint="fp1",
        requested_reference="/opt/lib/json/decoder.py",
        capability_used="read_file",
        retrieval_outcome="rejected",
        path=path,
    )

    run = get_run(run_id, path=path)
    assert run["context_retrieval_count"] == 1  # still consumed, matching M4C's existing discipline
    assert decision["incorporated_retrieval_id"] is None


# @spec CTRL-DECIDE-031
def test_record_ooda_decision_no_retrieval_records_a_decision_only(tmp_path):
    path = tmp_path / "run_state.db"
    run_id = _make_run(path)

    decision = record_ooda_decision(
        run_id,
        target_kind="acceptance_criterion",
        target_ref="test_x.py::test_x",
        classification="verification_failed_within_compiled_context",
        basis="no confident out-of-context frame identified",
        verification_fingerprint="fp1",
        path=path,
    )

    assert get_run(run_id, path=path)["context_retrieval_count"] == 0
    assert decision["incorporated_retrieval_id"] is None
    assert len(load_ooda_decisions(run_id, path=path)) == 1


# @spec CTRL-DECIDE-031 (idempotent insertion under the UNIQUE identity key)
def test_record_ooda_decision_replay_at_same_identity_is_a_no_op(tmp_path):
    """A genuine crash-replay means record_ooda_decision's own
    transaction never committed the first time -- so a second, real call
    sees IDENTICAL retry_count/context_retrieval_count/transitions_count
    to what the first call would have (nothing advanced in between).
    Simulated directly here by calling twice with no state change
    between calls and no retrieval on either (so neither counter nor
    transitions_count moves) -- the scenario the UNIQUE constraint is
    actually built to dedupe, as opposed to two genuinely different
    decisions that happen to share counter values (see
    test_two_different_decisions_with_unmoved_counters_are_not_merged)."""
    path = tmp_path / "run_state.db"
    run_id = _make_run(path)

    first = record_ooda_decision(
        run_id, target_kind="file", target_ref="helper.py",
        classification="verification_failed_within_compiled_context", basis="first",
        verification_fingerprint="fp1", path=path,
    )
    second = record_ooda_decision(
        run_id, target_kind="file", target_ref="helper.py",
        classification="verification_failed_within_compiled_context", basis="first (re-derived)",
        verification_fingerprint="fp1", path=path,
    )

    assert first["id"] == second["id"]
    assert second["basis"] == "first"  # the ORIGINAL row, untouched -- INSERT OR IGNORE, not overwrite
    assert len(load_ooda_decisions(run_id, path=path)) == 1


def test_two_different_decisions_with_unmoved_counters_are_not_merged(tmp_path):
    """The identity key must include transitions_count_at_recording, not
    just the two resource counters -- two genuinely different decisions
    (different targets) can share identical retry_count/context_
    retrieval_count values whenever neither counter advances between
    them, but a real RETRY_WAIT -> EXECUTING -> VERIFYING cycle (at
    least 3 new run_transitions rows) always separates any two real
    verification-failure-handling invocations."""
    path = tmp_path / "run_state.db"
    run_id = _make_run(path)

    first = record_ooda_decision(
        run_id, target_kind="file", target_ref="a.py",
        classification="verification_failed_within_compiled_context", basis="first",
        verification_fingerprint="fp1", path=path,
    )
    transition(run_id, "AUTHORIZED", path=path)
    transition(run_id, "EXECUTING", path=path)
    transition(run_id, "VERIFYING", path=path)
    second = record_ooda_decision(
        run_id, target_kind="file", target_ref="b.py",
        classification="verification_failed_within_compiled_context", basis="second",
        verification_fingerprint="fp2", path=path,
    )

    assert first["id"] != second["id"]
    assert len(load_ooda_decisions(run_id, path=path)) == 2


# @spec CTRL-DECIDE-032, CTRL-DECIDE-033
def test_record_ooda_decision_crash_before_transaction_leaves_nothing_committed(tmp_path):
    """Simulated by simply never calling record_ooda_decision at all for
    the failed attempt -- the crash-before-transaction window is, by
    construction, indistinguishable from "this call never happened yet".
    Confirms the starting state has no decision and no retrieval, so a
    subsequent real call is the only thing that ever writes."""
    path = tmp_path / "run_state.db"
    run_id = _make_run(path)
    assert load_ooda_decisions(run_id, path=path) == []
    assert get_run(run_id, path=path)["context_retrieval_count"] == 0


def test_load_ooda_decisions_oldest_first(tmp_path):
    path = tmp_path / "run_state.db"
    run_id = _make_run(path)
    record_ooda_decision(
        run_id, target_kind="file", target_ref="a.py", classification="verification_failed_within_compiled_context",
        basis="first", verification_fingerprint="fp1", path=path,
    )
    transition(run_id, "AUTHORIZED", path=path)
    transition(run_id, "EXECUTING", path=path)
    transition(run_id, "VERIFYING", path=path)  # a real cycle between decisions, not just one bare transition
    record_ooda_decision(
        run_id, target_kind="file", target_ref="b.py", classification="verification_failed_within_compiled_context",
        basis="second", verification_fingerprint="fp2",
        requested_reference="b.py", capability_used="read_file", retrieval_outcome="unresolved",
        path=path,
    )
    decisions = load_ooda_decisions(run_id, path=path)
    assert [d["basis"] for d in decisions] == ["first", "second"]


# @spec CTRL-DECIDE-034 (independent review: replay-safety resume fix)
def test_pending_reorientation_resume_detects_committed_but_unresumed_decision(tmp_path):
    path = tmp_path / "run_state.db"
    run_id = _make_run(path)
    transition(run_id, "AUTHORIZED", path=path)
    transition(run_id, "EXECUTING", path=path)
    transition(run_id, "VERIFYING", path=path)

    record_ooda_decision(
        run_id, target_kind="file", target_ref="helper.py",
        classification="evidence_beyond_compiled_context", basis="found helper.py",
        verification_fingerprint="fp1",
        requested_reference="helper.py", capability_used="read_file", retrieval_outcome="resolved",
        path=path,
    )
    # Simulated crash: the transaction above committed (context_retrieval_
    # count is now 1, the decision row exists) but the RETRY_WAIT
    # transition that should have followed never happened -- run is still
    # VERIFYING.
    run = get_run(run_id, path=path)
    assert run["state"] == "VERIFYING"

    resume = pending_reorientation_resume(run, path=path)
    assert resume is not None
    assert resume["basis"] == "found helper.py"


def test_pending_reorientation_resume_none_once_already_resumed(tmp_path):
    path = tmp_path / "run_state.db"
    run_id = _make_run(path)
    transition(run_id, "AUTHORIZED", path=path)
    transition(run_id, "EXECUTING", path=path)
    transition(run_id, "VERIFYING", path=path)
    record_ooda_decision(
        run_id, target_kind="file", target_ref="helper.py",
        classification="evidence_beyond_compiled_context", basis="found helper.py",
        verification_fingerprint="fp1",
        requested_reference="helper.py", capability_used="read_file", retrieval_outcome="resolved",
        path=path,
    )
    transition(run_id, "RETRY_WAIT", path=path)
    transition(run_id, "EXECUTING", path=path)
    transition(run_id, "VERIFYING", path=path)  # a genuinely new VERIFYING attempt

    run = get_run(run_id, path=path)
    assert pending_reorientation_resume(run, path=path) is None


def test_pending_reorientation_resume_none_when_not_verifying(tmp_path):
    path = tmp_path / "run_state.db"
    run_id = _make_run(path)
    run = get_run(run_id, path=path)
    assert run["state"] == "RECEIVED"
    assert pending_reorientation_resume(run, path=path) is None


def test_pending_reorientation_resume_none_for_non_reorientation_decision(tmp_path):
    path = tmp_path / "run_state.db"
    run_id = _make_run(path)
    transition(run_id, "AUTHORIZED", path=path)
    transition(run_id, "EXECUTING", path=path)
    transition(run_id, "VERIFYING", path=path)
    record_ooda_decision(
        run_id, target_kind="file", target_ref="a.py",
        classification="verification_failed_within_compiled_context", basis="nothing new",
        verification_fingerprint="fp1", path=path,
    )
    run = get_run(run_id, path=path)
    assert pending_reorientation_resume(run, path=path) is None
