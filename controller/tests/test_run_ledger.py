"""Tests for modok_controller.run_ledger -- the Run Ledger & Authorization
Gate. Written before implementation (Phase 5). Each test cites its EARS
spec via @spec."""

from __future__ import annotations

import sqlite3

from hypothesis import given, settings
from hypothesis import strategies as st

from modok_controller.policy import ActorType, ProjectPolicy
from modok_controller.run_ledger import (
    InvalidTransitionError,
    LiveIssueState,
    TERMINAL_STATES,
    acquire_lease,
    authorize,
    check_before_execution,
    create_run_from_candidate,
    get_run,
    release_lease,
    transition,
)


def _policy(approved=("alice",)):
    return ProjectPolicy(
        project_slug="stagehand", repo="rocketmark/stagehand", approved_operators=frozenset(approved)
    )


def _live(
    actor_login="alice",
    actor_type=ActorType.HUMAN,
    content_hash="h1",
    label_present=True,
):
    return LiveIssueState(
        actor_login=actor_login,
        actor_type=actor_type,
        content_hash=content_hash,
        label_present=label_present,
    )


def _make_run(path, admission_key="rocketmark/stagehand:1:h1", content_hash="h1", issue_author="carol"):
    return create_run_from_candidate(
        admission_key=admission_key,
        project_slug="stagehand",
        repo="rocketmark/stagehand",
        ticket_id="1",
        pinned_content_hash=content_hash,
        issue_author=issue_author,
        path=path,
    )


# ---------------------------------------------------------------------------
# Run creation
# ---------------------------------------------------------------------------


# @spec CTRL-RUN-001
def test_create_run_from_candidate_starts_at_received(tmp_path):
    path = tmp_path / "run_state.db"
    key = _make_run(path)
    run = get_run(key, path=path)
    assert run["state"] == "RECEIVED"


# @spec CTRL-RUN-002
@settings(max_examples=30)
@given(repeat_count=st.integers(min_value=1, max_value=5))
def test_create_run_from_candidate_idempotent(tmp_path_factory, repeat_count):
    path = tmp_path_factory.mktemp("run_state") / "run_state.db"
    for _ in range(repeat_count):
        _make_run(path)

    conn = sqlite3.connect(str(path))
    count = conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
    conn.close()
    assert count == 1


# ---------------------------------------------------------------------------
# State transitions
# ---------------------------------------------------------------------------


# @spec CTRL-RUN-003
def test_transition_applies_valid_edge(tmp_path):
    path = tmp_path / "run_state.db"
    key = _make_run(path)
    transition(key, "AUTHORIZED", path=path)
    assert get_run(key, path=path)["state"] == "AUTHORIZED"


# @spec CTRL-RUN-003
def test_transition_rejects_invalid_edge(tmp_path):
    path = tmp_path / "run_state.db"
    key = _make_run(path)
    try:
        transition(key, "COMPLETED", path=path)  # RECEIVED -> COMPLETED is not an edge
        assert False, "expected InvalidTransitionError"
    except InvalidTransitionError:
        pass
    assert get_run(key, path=path)["state"] == "RECEIVED"


# @spec CTRL-RUN-004
def test_transition_appends_audit_row(tmp_path):
    path = tmp_path / "run_state.db"
    key = _make_run(path)
    transition(key, "AUTHORIZED", reason="test", path=path)

    conn = sqlite3.connect(str(path))
    rows = conn.execute(
        "SELECT from_state, to_state, reason FROM run_transitions WHERE run_id = ?", (key,)
    ).fetchall()
    conn.close()
    assert rows == [("RECEIVED", "AUTHORIZED", "test")]


# @spec CTRL-RUN-005
@settings(max_examples=100)
@given(
    steps=st.lists(
        st.sampled_from(
            ["AUTHORIZED", "EXECUTING", "BLOCKED", "CANCELLED", "VERIFYING", "FAILED",
             "RETRY_WAIT", "REVIEW_READY", "COMPLETED", "REJECTED"]
        ),
        min_size=0,
        max_size=15,
    )
)
def test_terminal_states_never_leave(tmp_path_factory, steps):
    path = tmp_path_factory.mktemp("run_state") / "run_state.db"
    key = _make_run(path)

    for step in steps:
        current = get_run(key, path=path)["state"]
        if current in TERMINAL_STATES:
            # Once terminal, no further transition should ever succeed.
            try:
                transition(key, step, path=path)
                assert False, f"transitioned out of terminal state {current} to {step}"
            except InvalidTransitionError:
                pass
            continue
        try:
            transition(key, step, path=path)
        except InvalidTransitionError:
            pass  # not every random step is a valid edge from every state -- fine


# ---------------------------------------------------------------------------
# Authorization Gate -- first check
# ---------------------------------------------------------------------------


# @spec CTRL-RUN-006
def test_authorize_rejects_when_label_absent(tmp_path):
    path = tmp_path / "run_state.db"
    key = _make_run(path)
    authorize(key, _policy(), _live(label_present=False), path=path)
    run = get_run(key, path=path)
    assert run["state"] == "REJECTED"
    assert run["blocked_reason"] == "label not present"
    assert run["authorizing_actor"] is None


# @spec CTRL-RUN-007
def test_authorize_rejects_when_content_changed(tmp_path):
    path = tmp_path / "run_state.db"
    key = _make_run(path, content_hash="h1")
    authorize(key, _policy(), _live(content_hash="h2"), path=path)
    run = get_run(key, path=path)
    assert run["state"] == "REJECTED"
    assert "stale" in run["blocked_reason"]


# @spec CTRL-RUN-008
def test_authorize_rejects_unauthorized_actor(tmp_path):
    path = tmp_path / "run_state.db"
    key = _make_run(path)
    authorize(key, _policy(approved=("bob",)), _live(actor_login="alice"), path=path)
    run = get_run(key, path=path)
    assert run["state"] == "REJECTED"
    assert run["blocked_reason"] == "actor not authorized"


# @spec CTRL-RUN-009
def test_authorize_succeeds_and_records_distinct_actors(tmp_path):
    path = tmp_path / "run_state.db"
    key = _make_run(path, issue_author="carol")
    authorize(key, _policy(approved=("alice",)), _live(actor_login="alice"), path=path)
    run = get_run(key, path=path)
    assert run["state"] == "AUTHORIZED"
    assert run["issue_author"] == "carol"
    assert run["authorizing_actor"] == "alice"
    assert run["authorization_evidence"] is not None


# @spec CTRL-RUN-010
@settings(max_examples=50)
@given(
    actor_login=st.text(min_size=1, max_size=20),
    actor_type=st.sampled_from([ActorType.BOT, ActorType.APP, ActorType.UNKNOWN]),
    allowlist=st.sets(st.text(min_size=1, max_size=20), max_size=5),
)
def test_authorize_never_passes_non_human_actor(tmp_path_factory, actor_login, actor_type, allowlist):
    path = tmp_path_factory.mktemp("run_state") / "run_state.db"
    key = _make_run(path)
    authorize(
        key,
        _policy(approved=tuple(allowlist)),
        _live(actor_login=actor_login, actor_type=actor_type),
        path=path,
    )
    assert get_run(key, path=path)["state"] == "REJECTED"


# ---------------------------------------------------------------------------
# Authorization Gate -- second check
# ---------------------------------------------------------------------------


# @spec CTRL-RUN-011
def test_check_before_execution_cancels_when_revoked_before_executing(tmp_path):
    path = tmp_path / "run_state.db"
    key = _make_run(path)
    authorize(key, _policy(), _live(), path=path)  # -> AUTHORIZED

    check_before_execution(key, _live(label_present=False), path=path)
    assert get_run(key, path=path)["state"] == "CANCELLED"


# @spec CTRL-RUN-012
def test_check_before_execution_blocks_revoked_mid_flight(tmp_path):
    path = tmp_path / "run_state.db"
    key = _make_run(path)
    authorize(key, _policy(), _live(), path=path)
    transition(key, "EXECUTING", path=path)

    check_before_execution(key, _live(label_present=False), path=path)
    run = get_run(key, path=path)
    assert run["state"] == "BLOCKED"
    assert run["blocked_reason"] == "revoked"


# @spec CTRL-RUN-013
def test_check_before_execution_blocks_stale_content_mid_flight(tmp_path):
    path = tmp_path / "run_state.db"
    key = _make_run(path, content_hash="h1")
    authorize(key, _policy(), _live(content_hash="h1"), path=path)
    transition(key, "EXECUTING", path=path)

    check_before_execution(key, _live(content_hash="h2"), path=path)
    run = get_run(key, path=path)
    assert run["state"] == "BLOCKED"
    assert "stale" in run["blocked_reason"]


# @spec CTRL-RUN-014
def test_check_before_execution_no_block_when_clean(tmp_path):
    path = tmp_path / "run_state.db"
    key = _make_run(path, content_hash="h1")
    authorize(key, _policy(), _live(content_hash="h1"), path=path)
    transition(key, "EXECUTING", path=path)

    outcome = check_before_execution(key, _live(content_hash="h1"), path=path)
    assert outcome.blocked is False
    assert get_run(key, path=path)["state"] == "EXECUTING"  # unchanged


# ---------------------------------------------------------------------------
# Leases
# ---------------------------------------------------------------------------


# @spec CTRL-RUN-016
def test_acquire_lease_fails_when_held_by_other_owner(tmp_path):
    path = tmp_path / "run_state.db"
    key = _make_run(path)
    assert acquire_lease(key, "worker-a", ttl_seconds=60, path=path) is True
    assert acquire_lease(key, "worker-b", ttl_seconds=60, path=path) is False


# @spec CTRL-RUN-017
def test_acquire_lease_succeeds_when_expired_or_same_owner(tmp_path):
    path = tmp_path / "run_state.db"
    key = _make_run(path)
    assert acquire_lease(key, "worker-a", ttl_seconds=-1, path=path) is True  # already expired
    assert acquire_lease(key, "worker-b", ttl_seconds=60, path=path) is True  # takes over
    assert acquire_lease(key, "worker-b", ttl_seconds=60, path=path) is True  # same owner, renews


# @spec CTRL-RUN-018
def test_release_lease_clears_fields(tmp_path):
    path = tmp_path / "run_state.db"
    key = _make_run(path)
    acquire_lease(key, "worker-a", ttl_seconds=60, path=path)
    release_lease(key, path=path)

    assert acquire_lease(key, "worker-b", ttl_seconds=60, path=path) is True
