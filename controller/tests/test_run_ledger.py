"""Tests for modok_controller.run_ledger -- the Run Ledger & Authorization
Gate. Written before implementation (Phase 5). Each test cites its EARS
spec via @spec."""

from __future__ import annotations

import sqlite3

from hypothesis import given, settings
from hypothesis import strategies as st

from modok_controller.policy import ActorType, ProjectPolicy, ResourceProfile
from modok_controller.run_ledger import (
    TERMINAL_STATES,
    InvalidTransitionError,
    LiveIssueState,
    acquire_lease,
    authorize,
    check_before_execution,
    create_run_from_candidate,
    get_run,
    increment_context_retrieval_count,
    load_context_retrievals,
    load_usage_totals,
    record_budget_extension,
    record_context_retrieval,
    record_usage_event,
    release_lease,
    resume_from_budget_extension,
    transition,
    update_assignment_budget,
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
            # M4G (CTRL-RUN-031): BLOCKED -> EXECUTING is now the one
            # narrowly-gated exception -- added to TRANSITIONS
            # unconditionally (resume_from_budget_extension's own
            # preconditions are an application-level check above this,
            # not enforced by transition() itself), so it structurally
            # succeeds here too. Every OTHER terminal state, and every
            # OTHER step out of BLOCKED, must still raise -- the
            # property this test protects is narrowed, not dropped.
            if current == "BLOCKED" and step == "EXECUTING":
                transition(key, step, path=path)
                continue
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


# ---------------------------------------------------------------------------
# Bounded iterative context retrieval (M4C)
# ---------------------------------------------------------------------------


# @spec CTRL-RUN-020
def test_execution_started_at_set_once_on_first_authorized_to_executing(tmp_path):
    path = tmp_path / "run_state.db"
    key = _make_run(path)
    authorize(key, _policy(), _live(), path=path)  # -> AUTHORIZED

    check_before_execution(key, _live(), path=path)  # first AUTHORIZED -> EXECUTING
    first_started_at = get_run(key, path=path)["execution_started_at"]
    assert first_started_at is not None

    # A subsequent RETRY_WAIT -> EXECUTING re-entry must not reset it.
    transition(key, "RETRY_WAIT", path=path)
    transition(key, "EXECUTING", path=path)
    check_before_execution(key, _live(), path=path)
    assert get_run(key, path=path)["execution_started_at"] == first_started_at


# @spec CTRL-RUN-021
def test_increment_context_retrieval_count_is_independent_of_retry_count(tmp_path):
    path = tmp_path / "run_state.db"
    key = _make_run(path)

    new_value = increment_context_retrieval_count(key, path=path)
    assert new_value == 1
    run = get_run(key, path=path)
    assert run["context_retrieval_count"] == 1
    assert run["retry_count"] == 0  # unaffected


# @spec CTRL-RUN-022
def test_record_context_retrieval_inserts_pointer_only_row(tmp_path):
    path = tmp_path / "run_state.db"
    key = _make_run(path)

    record_context_retrieval(key, "helper.py", "read_file", "resolved", byte_size=42, path=path)
    rows = load_context_retrievals(key, path=path)

    assert len(rows) == 1
    assert rows[0]["requested_reference"] == "helper.py"
    assert rows[0]["capability_used"] == "read_file"
    assert rows[0]["outcome"] == "resolved"
    assert rows[0]["byte_size"] == 42
    # Pointer-only (CTRL-PROP-017): no column carries retrieved content.
    assert set(rows[0].keys()) == {
        "id", "run_id", "requested_reference", "capability_used", "outcome", "byte_size", "retrieved_at",
    }


# @spec CTRL-RUN-023
def test_load_context_retrievals_returns_empty_list_not_none(tmp_path):
    path = tmp_path / "run_state.db"
    key = _make_run(path)
    assert load_context_retrievals(key, path=path) == []


# @spec CTRL-RUN-023
def test_load_context_retrievals_ordered_first_requested_first(tmp_path):
    path = tmp_path / "run_state.db"
    key = _make_run(path)

    record_context_retrieval(key, "a.py", "read_file", "resolved", path=path)
    record_context_retrieval(key, "b.py", "read_file", "unresolved", path=path)
    record_context_retrieval(key, "c.py", "read_file", "resolved", path=path)

    rows = load_context_retrievals(key, path=path)
    assert [r["requested_reference"] for r in rows] == ["a.py", "b.py", "c.py"]


# @spec CTRL-RUN-024
def test_existing_database_missing_m4c_columns_is_migrated_with_backup(tmp_path):
    path = tmp_path / "run_state.db"

    # Simulate a pre-M4C database: create the `runs` table without the
    # two new columns, by hand, before anything in this module connects.
    import sqlite3

    conn = sqlite3.connect(str(path))
    conn.execute(
        """
        CREATE TABLE runs (
            run_id TEXT PRIMARY KEY,
            admission_key TEXT NOT NULL UNIQUE,
            project_slug TEXT NOT NULL,
            repo TEXT NOT NULL,
            ticket_id TEXT NOT NULL,
            state TEXT NOT NULL,
            pinned_content_hash TEXT NOT NULL,
            issue_author TEXT,
            authorizing_actor TEXT,
            authorization_evidence TEXT,
            lease_owner TEXT,
            lease_expires_at TEXT,
            retry_count INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            blocked_reason TEXT
        )
        """
    )
    conn.execute(
        "INSERT INTO runs (run_id, admission_key, project_slug, repo, ticket_id, state, "
        "pinned_content_hash, created_at, updated_at) VALUES "
        "('r1', 'k1', 'stagehand', 'rocketmark/stagehand', '1', 'RECEIVED', 'h1', 't', 't')"
    )
    conn.commit()
    conn.close()

    run = get_run("r1", path=path)  # first connection through this module -- triggers migration
    assert run["context_retrieval_count"] == 0
    assert run["execution_started_at"] is None

    backup_path = path.with_name(path.name + ".pre-m4c.bak")
    assert backup_path.exists()

    # Idempotent: a second connection does not re-back-up or re-alter.
    backup_mtime = backup_path.stat().st_mtime
    get_run("r1", path=path)
    assert backup_path.stat().st_mtime == backup_mtime


# ---------------------------------------------------------------------------
# M4G: cognitive resource governance
# ---------------------------------------------------------------------------


def _authorized_run(path, **make_run_kwargs):
    key = _make_run(path, **make_run_kwargs)
    authorize(key, _policy(), _live(), path=path)
    return key


# @spec CTRL-RUN-025
def test_m4g_migration_backs_up_and_adds_columns_on_pre_existing_database(tmp_path):
    path = tmp_path / "run_state.db"
    conn = sqlite3.connect(str(path))
    conn.execute(
        """
        CREATE TABLE runs (
            run_id TEXT PRIMARY KEY, admission_key TEXT NOT NULL UNIQUE, project_slug TEXT NOT NULL,
            repo TEXT NOT NULL, ticket_id TEXT NOT NULL, state TEXT NOT NULL,
            pinned_content_hash TEXT NOT NULL, issue_author TEXT, authorizing_actor TEXT,
            authorization_evidence TEXT, lease_owner TEXT, lease_expires_at TEXT,
            retry_count INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
            blocked_reason TEXT, context_retrieval_count INTEGER NOT NULL DEFAULT 0,
            execution_started_at TEXT
        )
        """
    )
    conn.execute(
        "INSERT INTO runs (run_id, admission_key, project_slug, repo, ticket_id, state, "
        "pinned_content_hash, created_at, updated_at) VALUES "
        "('r1', 'k1', 'stagehand', 'rocketmark/stagehand', '1', 'RECEIVED', 'h1', 't', 't')"
    )
    conn.commit()
    conn.close()

    run = get_run("r1", path=path)  # triggers the M4G migration
    assert run["resource_profile"] == "engineering"
    assert run["assignment_token_budget"] is None
    assert run["assignment_cloud_budget_usd"] is None
    assert run["parent_run_id"] is None

    backup_path = path.with_name(path.name + ".pre-m4g.bak")
    assert backup_path.exists()

    backup_mtime = backup_path.stat().st_mtime
    get_run("r1", path=path)
    assert backup_path.stat().st_mtime == backup_mtime  # idempotent


# @spec CTRL-RUN-026
def test_check_before_execution_pins_profile_and_budgets_once(tmp_path):
    path = tmp_path / "run_state.db"
    key = _authorized_run(path)
    profile = ResourceProfile(name="research", assignment_token_budget=500_000, assignment_cloud_budget_usd=2.5)

    check_before_execution(key, _live(), profile=profile, path=path)
    run = get_run(key, path=path)
    assert run["resource_profile"] == "research"
    assert run["assignment_token_budget"] == 500_000
    assert run["assignment_cloud_budget_usd"] == 2.5

    # A later RETRY_WAIT -> EXECUTING re-entry with a DIFFERENT profile
    # must not re-pin -- same "once only" discipline as execution_started_at.
    transition(key, "RETRY_WAIT", path=path)
    different_profile = ResourceProfile(name="routine", assignment_token_budget=1, assignment_cloud_budget_usd=0.0)
    check_before_execution(key, _live(), profile=different_profile, path=path)
    run2 = get_run(key, path=path)
    assert run2["resource_profile"] == "research"
    assert run2["assignment_token_budget"] == 500_000


# @spec CTRL-RUN-027
def test_record_usage_event_ignores_duplicate_bifrost_log_id(tmp_path):
    path = tmp_path / "run_state.db"
    record_usage_event("run-1", 7, 10, 20, 0, 0.5, path=path)
    record_usage_event("run-1", 7, 999, 999, 999, 99.0, path=path)  # same bifrost_log_id -- ignored

    totals = load_usage_totals("run-1", path=path)
    assert totals.tokens_prompt == 10
    assert totals.tokens_completion == 20
    assert totals.cost_usd == 0.5


# @spec CTRL-RUN-028
def test_load_usage_totals_is_zero_valued_for_unknown_run(tmp_path):
    path = tmp_path / "run_state.db"
    totals = load_usage_totals("never-existed", path=path)
    assert totals.tokens_prompt == 0
    assert totals.tokens_completion == 0
    assert totals.tokens_reasoning == 0
    assert totals.cost_usd == 0.0
    assert totals.total_tokens == 0


# @spec CTRL-RUN-029
def test_record_budget_extension_never_overwrites_prior_rows(tmp_path):
    path = tmp_path / "run_state.db"
    record_budget_extension("run-1", "extend_tokens", 100, "alice", "more work needed", path=path)
    record_budget_extension("run-1", "extend_tokens", 200, "alice", "still more", path=path)

    conn = sqlite3.connect(str(path))
    rows = conn.execute("SELECT amount FROM budget_extensions WHERE run_id = ? ORDER BY id", ("run-1",)).fetchall()
    conn.close()
    assert rows == [(100,), (200,)]


# @spec CTRL-RUN-030
def test_resume_from_budget_extension_raises_without_authorized_record(tmp_path):
    path = tmp_path / "run_state.db"
    key = _authorized_run(path)
    check_before_execution(key, _live(), path=path)  # -> EXECUTING
    from modok_controller.run_ledger import block_run

    block_run(key, "budget_exhausted: assignment token budget exhausted (100/100)", path=path)

    try:
        resume_from_budget_extension(key, path=path)
        assert False, "expected InvalidTransitionError: no budget_extensions record"
    except InvalidTransitionError:
        pass
    assert get_run(key, path=path)["state"] == "BLOCKED"


# @spec CTRL-RUN-030
def test_resume_from_budget_extension_raises_for_non_resumable_blocked_reason(tmp_path):
    path = tmp_path / "run_state.db"
    key = _authorized_run(path)
    check_before_execution(key, _live(), path=path)
    from modok_controller.run_ledger import block_run

    block_run(key, "revoked", path=path)
    record_budget_extension(key, "resume", None, "alice", "trying anyway", path=path)

    try:
        resume_from_budget_extension(key, path=path)
        assert False, "expected InvalidTransitionError: 'revoked' is not resumable"
    except InvalidTransitionError:
        pass
    assert get_run(key, path=path)["state"] == "BLOCKED"


# @spec CTRL-RUN-031
def test_resume_from_budget_extension_succeeds_with_authorized_record(tmp_path):
    path = tmp_path / "run_state.db"
    key = _authorized_run(path)
    check_before_execution(key, _live(), path=path)
    from modok_controller.run_ledger import block_run

    block_run(key, "budget_exhausted: assignment token budget exhausted (100/100)", path=path)
    record_budget_extension(key, "extend_tokens", 500, "alice", "extend it", path=path)

    resume_from_budget_extension(key, path=path)
    assert get_run(key, path=path)["state"] == "EXECUTING"


# @spec CTRL-RUN-031
def test_resume_from_budget_extension_also_works_for_paused_by_operator(tmp_path):
    path = tmp_path / "run_state.db"
    key = _authorized_run(path)
    check_before_execution(key, _live(), path=path)
    from modok_controller.run_ledger import block_run

    block_run(key, "paused_by_operator", path=path)
    record_budget_extension(key, "resume", None, "alice", "resuming the pause", path=path)

    resume_from_budget_extension(key, path=path)
    assert get_run(key, path=path)["state"] == "EXECUTING"


# @spec CTRL-RUN-032
def test_parent_run_id_defaults_to_none(tmp_path):
    path = tmp_path / "run_state.db"
    key = _make_run(path)
    assert get_run(key, path=path)["parent_run_id"] is None


# @spec CTRL-RUN-033
def test_update_assignment_budget_updates_only_the_given_field(tmp_path):
    path = tmp_path / "run_state.db"
    key = _authorized_run(path)
    check_before_execution(
        key, _live(),
        profile=ResourceProfile(name="x", assignment_token_budget=100, assignment_cloud_budget_usd=1.0),
        path=path,
    )

    update_assignment_budget(key, token_budget=9999, path=path)
    run = get_run(key, path=path)
    assert run["assignment_token_budget"] == 9999
    assert run["assignment_cloud_budget_usd"] == 1.0  # unchanged

    update_assignment_budget(key, cloud_budget_usd=5.0, path=path)
    run2 = get_run(key, path=path)
    assert run2["assignment_token_budget"] == 9999  # unchanged
    assert run2["assignment_cloud_budget_usd"] == 5.0


# ---------------------------------------------------------------------------
# Independent review findings (post-PR-#60 review)
# ---------------------------------------------------------------------------


# @spec CTRL-RUN-035 -- finding 4: a stale extension must not authorize
# resuming a LATER, unrelated block event.
def test_stale_budget_extension_does_not_authorize_a_later_unrelated_block(tmp_path):
    from modok_controller.run_ledger import block_run

    path = tmp_path / "run_state.db"
    key = _authorized_run(path)
    check_before_execution(key, _live(), path=path)

    # First exhaustion, extended and resumed -- a genuinely fresh authorization.
    block_run(key, "budget_exhausted: assignment token budget exhausted (100/100)", path=path)
    record_budget_extension(key, "extend_tokens", 500, "alice", "first extension", path=path)
    resume_from_budget_extension(key, path=path)
    assert get_run(key, path=path)["state"] == "EXECUTING"

    # Second, independent exhaustion -- NO new extension recorded this time.
    block_run(key, "budget_exhausted: assignment token budget exhausted (500/500)", path=path)

    try:
        resume_from_budget_extension(key, path=path)
        assert False, "the FIRST extension must not authorize resuming the SECOND, unrelated block"
    except InvalidTransitionError:
        pass
    assert get_run(key, path=path)["state"] == "BLOCKED"


# @spec CTRL-RUN-035
def test_fresh_budget_extension_after_a_second_block_does_authorize_resumption(tmp_path):
    from modok_controller.run_ledger import block_run

    path = tmp_path / "run_state.db"
    key = _authorized_run(path)
    check_before_execution(key, _live(), path=path)

    block_run(key, "budget_exhausted: assignment token budget exhausted (100/100)", path=path)
    record_budget_extension(key, "extend_tokens", 500, "alice", "first extension", path=path)
    resume_from_budget_extension(key, path=path)

    block_run(key, "budget_exhausted: assignment token budget exhausted (500/500)", path=path)
    record_budget_extension(key, "extend_tokens", 9999, "alice", "second extension", path=path)
    resume_from_budget_extension(key, path=path)  # authorized by the SECOND (fresh) extension

    assert get_run(key, path=path)["state"] == "EXECUTING"


# @spec CTRL-RUN-035 -- same-wall-clock-second collision (the scenario a
# timestamp-based freshness check would get wrong; rowid-based does not).
def test_fresh_budget_extension_check_is_immune_to_same_second_timestamp_collisions(tmp_path, monkeypatch):
    from modok_controller.run_ledger import block_run

    path = tmp_path / "run_state.db"
    key = _authorized_run(path)
    check_before_execution(key, _live(), path=path)

    # Freeze _now() so every event in this test lands in the identical
    # wall-clock second -- exactly what hermetic tests do by default
    # anyway, made explicit here.
    monkeypatch.setattr("modok_controller.run_ledger._now", lambda: "2027-01-01T00:00:00Z")

    block_run(key, "budget_exhausted: assignment token budget exhausted (100/100)", path=path)
    record_budget_extension(key, "extend_tokens", 500, "alice", "first extension", path=path)
    resume_from_budget_extension(key, path=path)

    block_run(key, "budget_exhausted: assignment token budget exhausted (500/500)", path=path)
    # No new extension -- same identical timestamp as the first, which a
    # `created_at >= most_recent_block_at` check would wrongly accept.
    try:
        resume_from_budget_extension(key, path=path)
        assert False, "same-second stale extension must still be rejected"
    except InvalidTransitionError:
        pass


# ---------------------------------------------------------------------------
# Concurrent-invocation safety (independent review finding 4 follow-up)
# ---------------------------------------------------------------------------


# @spec CTRL-RUN-039 -- two "concurrent" callers both pass the
# precondition reads (both see state=BLOCKED); at most one of their
# final transition() calls may actually succeed.
def test_resume_from_budget_extension_is_race_safe_under_concurrent_invocation(tmp_path):
    from modok_controller.run_ledger import block_run

    path = tmp_path / "run_state.db"
    key = _authorized_run(path)
    check_before_execution(key, _live(), path=path)
    block_run(key, "budget_exhausted: assignment token budget exhausted (100/100)", path=path)
    record_budget_extension(key, "extend_tokens", 500, "alice", "extend it", path=path)

    # Simulate two processes racing: both read the run (both see
    # BLOCKED, both find the fresh extension) BEFORE either calls the
    # final transition. Enacted here as two sequential calls to the same
    # underlying transition() with a stale expected_from_state, which is
    # exactly what a true race collapses to at the database level (the
    # first writer's UPDATE commits; the second's WHERE clause no longer
    # matches).
    resume_from_budget_extension(key, path=path)  # "process A" wins
    assert get_run(key, path=path)["state"] == "EXECUTING"

    try:
        # "process B", which had already read state=BLOCKED before A's
        # transition committed, now attempts its own transition().
        transition(key, "EXECUTING", reason="budget extension authorized", path=path, expected_from_state="BLOCKED")
        assert False, "process B's stale-state transition must not silently succeed"
    except InvalidTransitionError:
        pass

    # Exactly one run_transitions row for BLOCKED -> EXECUTING -- not two.
    conn = sqlite3.connect(str(path))
    count = conn.execute(
        "SELECT COUNT(*) FROM run_transitions WHERE run_id = ? AND from_state = 'BLOCKED' AND to_state = 'EXECUTING'",
        (key,),
    ).fetchone()[0]
    conn.close()
    assert count == 1


# @spec CTRL-RUN-039
def test_transition_with_expected_from_state_raises_when_state_already_moved(tmp_path):
    path = tmp_path / "run_state.db"
    key = _make_run(path)
    transition(key, "AUTHORIZED", path=path)  # real state is now AUTHORIZED

    try:
        transition(key, "EXECUTING", path=path, expected_from_state="RECEIVED")
        assert False, "expected InvalidTransitionError: state already moved past RECEIVED"
    except InvalidTransitionError:
        pass

    assert get_run(key, path=path)["state"] == "AUTHORIZED"  # untouched by the failed CAS


# @spec CTRL-RUN-039
def test_transition_with_expected_from_state_succeeds_when_state_matches(tmp_path):
    path = tmp_path / "run_state.db"
    key = _make_run(path)

    transition(key, "AUTHORIZED", path=path, expected_from_state="RECEIVED")

    assert get_run(key, path=path)["state"] == "AUTHORIZED"
    conn = sqlite3.connect(str(path))
    rows = conn.execute(
        "SELECT from_state, to_state FROM run_transitions WHERE run_id = ?", (key,)
    ).fetchall()
    conn.close()
    assert rows == [("RECEIVED", "AUTHORIZED")]


# @spec CTRL-RUN-039 -- existing callers (no expected_from_state) are
# completely unaffected by this addition.
def test_transition_without_expected_from_state_behaves_exactly_as_before(tmp_path):
    path = tmp_path / "run_state.db"
    key = _make_run(path)
    transition(key, "AUTHORIZED", path=path)
    assert get_run(key, path=path)["state"] == "AUTHORIZED"
