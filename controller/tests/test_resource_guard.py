"""Tests for modok_controller.resource_guard (M4G). Each test cites its
EARS spec via @spec. See docs/llds/ctrl-resource-guard.md."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from modok_controller.policy import ResourceProfile
from modok_controller.resource_guard import (
    GuardOutcome,
    ReconciliationUnavailableError,
    check_preflight_limits,
    check_retrieval_limits,
    reconcile_assignment_usage,
    repeated_identical_retrieval_run_length,
)
from modok_controller.run_ledger import load_usage_totals, record_usage_event


def _profile(**overrides):
    defaults = dict(
        name="test",
        max_repair_attempts=2,
        max_context_retrievals=3,
        max_repeated_identical_retrievals=2,
        max_execution_wallclock_seconds=1800,
        assignment_token_budget=None,
        assignment_cloud_budget_usd=None,
        # 0, not ResourceProfile's own 32_000/4_000 dataclass defaults --
        # these two feed the worst-case-reservation check (CTRL-BUDGET-017,
        # finding 1). Tests not specifically exercising that check use
        # small assignment_token_budget values (100, 1000) that would be
        # spuriously tripped by a 36_000-token worst-case reservation
        # otherwise; tests that DO exercise it override these explicitly.
        active_context_token_budget=0,
        reserved_output_tokens=0,
    )
    defaults.update(overrides)
    return ResourceProfile(**defaults)


def _run(**overrides):
    base = {
        "run_id": "run-1",
        "retry_count": 0,
        "context_retrieval_count": 0,
        "execution_started_at": None,
        "assignment_token_budget": None,
        "assignment_cloud_budget_usd": None,
    }
    base.update(overrides)
    return base


# ---------------------------------------------------------------------------
# check_preflight_limits
# ---------------------------------------------------------------------------


# @spec CTRL-BUDGET-001
def test_preflight_blocks_with_failed_terminal_when_repair_attempts_exhausted():
    outcome = check_preflight_limits(_run(retry_count=2), _profile(max_repair_attempts=2))
    assert outcome.allowed is False
    assert outcome.terminal == "failed"
    assert outcome.reason == "exhausted repair attempts without a passing patch"


# @spec CTRL-BUDGET-002
def test_preflight_blocks_on_wallclock_without_reaching_usage_check():
    import datetime as real_datetime

    long_ago = (
        real_datetime.datetime.now(real_datetime.timezone.utc) - real_datetime.timedelta(seconds=2000)
    ).strftime("%Y-%m-%dT%H:%M:%SZ")

    called = {"n": 0}

    def exploding_reconcile(run_id, **_kw):
        called["n"] += 1
        raise AssertionError("should not be called -- wall-clock check comes first")

    outcome = check_preflight_limits(
        _run(execution_started_at=long_ago),
        _profile(max_execution_wallclock_seconds=1800),
        reconcile_assignment_usage_fn=exploding_reconcile,
    )

    assert outcome.allowed is False
    assert outcome.terminal == "blocked"
    assert outcome.reason.startswith("budget_exhausted")
    assert "wall-clock" in outcome.reason
    assert called["n"] == 0


# @spec CTRL-BUDGET-003
def test_preflight_skips_reconciliation_entirely_when_no_assignment_budget_configured():
    called = {"n": 0}

    def exploding_reconcile(run_id, **_kw):
        called["n"] += 1
        raise AssertionError("should not be called -- no assignment budget configured")

    outcome = check_preflight_limits(
        _run(assignment_token_budget=None, assignment_cloud_budget_usd=None),
        _profile(),
        reconcile_assignment_usage_fn=exploding_reconcile,
    )

    assert outcome.allowed is True
    assert called["n"] == 0


# @spec CTRL-BUDGET-003
def test_preflight_blocks_when_reconciled_token_usage_meets_budget():
    from modok_controller.run_ledger import UsageTotals

    outcome = check_preflight_limits(
        _run(assignment_token_budget=100),
        _profile(),
        reconcile_assignment_usage_fn=lambda run_id, **_kw: UsageTotals(tokens_prompt=60, tokens_completion=40),
    )

    assert outcome.allowed is False
    assert outcome.terminal == "blocked"
    assert outcome.reason.startswith("budget_exhausted")
    assert "token budget" in outcome.reason


# @spec CTRL-BUDGET-003
def test_preflight_blocks_when_reconciled_cloud_cost_meets_budget():
    from modok_controller.run_ledger import UsageTotals

    outcome = check_preflight_limits(
        _run(assignment_cloud_budget_usd=1.0),
        _profile(),
        reconcile_assignment_usage_fn=lambda run_id, **_kw: UsageTotals(cost_usd=1.5),
    )

    assert outcome.allowed is False
    assert "cloud budget" in outcome.reason


# @spec CTRL-BUDGET-004, CTRL-PROP-021
def test_preflight_treats_reconciliation_failure_as_exhausted_never_unlimited():
    def raising_reconcile(run_id, **_kw):
        raise ReconciliationUnavailableError("logs.db unreachable")

    outcome = check_preflight_limits(
        _run(assignment_token_budget=100),
        _profile(),
        reconcile_assignment_usage_fn=raising_reconcile,
    )

    assert outcome.allowed is False
    assert outcome.reason.startswith("budget_exhausted")


# @spec CTRL-BUDGET-005
def test_preflight_allows_when_every_check_passes():
    from modok_controller.run_ledger import UsageTotals

    outcome = check_preflight_limits(
        _run(assignment_token_budget=1000),
        _profile(),
        reconcile_assignment_usage_fn=lambda run_id, **_kw: UsageTotals(tokens_prompt=10, tokens_completion=10),
    )

    assert outcome == GuardOutcome(allowed=True)


# ---------------------------------------------------------------------------
# check_retrieval_limits
# ---------------------------------------------------------------------------


# @spec CTRL-BUDGET-006
def test_retrieval_limits_blocks_on_iteration_count_without_checking_repeated():
    called = {"n": 0}

    def exploding_load(run_id, **k):
        called["n"] += 1
        raise AssertionError("should not be called -- iteration count already exhausted")

    outcome = check_retrieval_limits(
        _run(context_retrieval_count=3), _profile(max_context_retrievals=3),
        load_context_retrievals_fn=exploding_load,
    )

    assert outcome.allowed is False
    assert outcome.reason.startswith("budget_exhausted")
    assert "context-retrieval" in outcome.reason
    assert called["n"] == 0


# @spec CTRL-BUDGET-007
def test_retrieval_limits_blocks_on_repeated_identical_run_length():
    retrievals = [
        {"requested_reference": "helper.py"},
        {"requested_reference": "helper.py"},
        {"requested_reference": "helper.py"},
    ]
    outcome = check_retrieval_limits(
        _run(context_retrieval_count=3),
        _profile(max_context_retrievals=10, max_repeated_identical_retrievals=2),
        load_context_retrievals_fn=lambda run_id, **k: retrievals,
    )

    assert outcome.allowed is False
    assert "repeated identical retrieval" in outcome.reason


# @spec CTRL-BUDGET-008
def test_retrieval_limits_allows_when_both_checks_pass():
    outcome = check_retrieval_limits(
        _run(context_retrieval_count=0),
        _profile(),
        load_context_retrievals_fn=lambda run_id, **k: [],
    )
    assert outcome == GuardOutcome(allowed=True)


# ---------------------------------------------------------------------------
# repeated_identical_retrieval_run_length
# ---------------------------------------------------------------------------


# @spec CTRL-BUDGET-009
def test_run_length_of_empty_list_is_zero():
    assert repeated_identical_retrieval_run_length([]) == 0


# @spec CTRL-BUDGET-009
def test_run_length_counts_trailing_identical_run_only():
    rows = [{"requested_reference": x} for x in ["a", "b", "b", "b"]]
    assert repeated_identical_retrieval_run_length(rows) == 3

    rows2 = [{"requested_reference": x} for x in ["a", "b", "a"]]
    assert repeated_identical_retrieval_run_length(rows2) == 1


# @spec CTRL-BUDGET-010
def test_run_length_is_pure_and_deterministic():
    rows = [{"requested_reference": x} for x in ["x", "x"]]
    assert repeated_identical_retrieval_run_length(rows) == repeated_identical_retrieval_run_length(rows) == 2


# ---------------------------------------------------------------------------
# reconcile_assignment_usage -- against a real temporary fake logs.db
# ---------------------------------------------------------------------------


def _make_fake_logs_db(path: Path, rows: list[tuple]) -> None:
    conn = sqlite3.connect(str(path))
    conn.execute(
        "CREATE TABLE logs (id INTEGER PRIMARY KEY, session_id TEXT, prompt_tokens INTEGER, "
        "completion_tokens INTEGER, total_tokens INTEGER, cost REAL)"
    )
    conn.executemany(
        "INSERT INTO logs (id, session_id, prompt_tokens, completion_tokens, total_tokens, cost) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        rows,
    )
    conn.commit()
    conn.close()


# @spec CTRL-ACCT-001
def test_reconcile_inserts_one_usage_event_per_new_logs_row(tmp_path):
    logs_db = tmp_path / "logs.db"
    ledger_db = tmp_path / "run_state.db"
    _make_fake_logs_db(logs_db, [(1, "run-1", 100, 50, 150, 0.01), (2, "run-1", 10, 10, 20, 0.001)])

    totals = reconcile_assignment_usage("run-1", logs_db_path=logs_db, run_ledger_db_path=ledger_db)

    assert totals.tokens_prompt == 110
    assert totals.tokens_completion == 60
    assert round(totals.cost_usd, 4) == 0.011


# @spec CTRL-ACCT-002, acceptance criterion 9
def test_reconcile_twice_with_no_new_rows_does_not_double_count(tmp_path):
    logs_db = tmp_path / "logs.db"
    ledger_db = tmp_path / "run_state.db"
    _make_fake_logs_db(logs_db, [(1, "run-1", 100, 50, 150, 0.01)])

    first = reconcile_assignment_usage("run-1", logs_db_path=logs_db, run_ledger_db_path=ledger_db)
    second = reconcile_assignment_usage("run-1", logs_db_path=logs_db, run_ledger_db_path=ledger_db)

    assert first == second
    assert load_usage_totals("run-1", path=ledger_db).total_tokens == 150


# @spec CTRL-ACCT-003
def test_reconcile_survives_simulated_restart(tmp_path):
    """Simulated restart: fresh call with no in-memory state carried over
    -- this module already reads only persisted state on every call, so
    this is the same property as CTRL-ACCT-002 demonstrated across a
    'restart' rather than two calls in a row."""
    logs_db = tmp_path / "logs.db"
    ledger_db = tmp_path / "run_state.db"
    _make_fake_logs_db(logs_db, [(1, "run-1", 100, 50, 150, 0.01)])

    reconcile_assignment_usage("run-1", logs_db_path=logs_db, run_ledger_db_path=ledger_db)
    # "restart" -- nothing in this process held any state about run-1 between calls
    totals = reconcile_assignment_usage("run-1", logs_db_path=logs_db, run_ledger_db_path=ledger_db)

    assert totals.total_tokens == 150


# @spec CTRL-ACCT-004
def test_reconcile_increases_by_exactly_the_new_rows_amount(tmp_path):
    logs_db = tmp_path / "logs.db"
    ledger_db = tmp_path / "run_state.db"
    _make_fake_logs_db(logs_db, [(1, "run-1", 100, 50, 150, 0.01)])

    reconcile_assignment_usage("run-1", logs_db_path=logs_db, run_ledger_db_path=ledger_db)

    conn = sqlite3.connect(str(logs_db))
    conn.execute(
        "INSERT INTO logs (id, session_id, prompt_tokens, completion_tokens, total_tokens, cost) "
        "VALUES (2, 'run-1', 5, 5, 10, 0.002)"
    )
    conn.commit()
    conn.close()

    totals = reconcile_assignment_usage("run-1", logs_db_path=logs_db, run_ledger_db_path=ledger_db)
    assert totals.total_tokens == 160
    assert round(totals.cost_usd, 4) == 0.012


# @spec CTRL-ACCT-005
def test_reconcile_raises_when_logs_db_does_not_exist(tmp_path):
    ledger_db = tmp_path / "run_state.db"
    try:
        reconcile_assignment_usage(
            "run-1", logs_db_path=tmp_path / "does-not-exist.db", run_ledger_db_path=ledger_db
        )
        assert False, "expected ReconciliationUnavailableError"
    except ReconciliationUnavailableError:
        pass


# @spec CTRL-ACCT-005
def test_reconcile_raises_when_logs_table_missing(tmp_path):
    logs_db = tmp_path / "logs.db"
    ledger_db = tmp_path / "run_state.db"
    conn = sqlite3.connect(str(logs_db))
    conn.execute("CREATE TABLE something_else (id INTEGER)")
    conn.commit()
    conn.close()

    try:
        reconcile_assignment_usage("run-1", logs_db_path=logs_db, run_ledger_db_path=ledger_db)
        assert False, "expected ReconciliationUnavailableError"
    except ReconciliationUnavailableError:
        pass


# @spec CTRL-ACCT-006
def test_reconcile_never_writes_to_the_fake_logs_db(tmp_path):
    logs_db = tmp_path / "logs.db"
    ledger_db = tmp_path / "run_state.db"
    _make_fake_logs_db(logs_db, [(1, "run-1", 100, 50, 150, 0.01)])
    mtime_before = logs_db.stat().st_mtime_ns
    content_before = logs_db.read_bytes()

    reconcile_assignment_usage("run-1", logs_db_path=logs_db, run_ledger_db_path=ledger_db)

    assert logs_db.stat().st_mtime_ns == mtime_before
    assert logs_db.read_bytes() == content_before


# Falls back to zero cost (never raises, never "unlimited") when the fake
# logs.db has no `cost` column at all -- the documented, tried-then-
# falls-back behavior for an unconfirmed Bifrost schema detail.
def test_reconcile_falls_back_to_zero_cost_when_cost_column_absent(tmp_path):
    logs_db = tmp_path / "logs.db"
    ledger_db = tmp_path / "run_state.db"
    conn = sqlite3.connect(str(logs_db))
    conn.execute(
        "CREATE TABLE logs (id INTEGER PRIMARY KEY, session_id TEXT, prompt_tokens INTEGER, "
        "completion_tokens INTEGER, total_tokens INTEGER)"
    )
    conn.execute(
        "INSERT INTO logs (id, session_id, prompt_tokens, completion_tokens, total_tokens) "
        "VALUES (1, 'run-1', 100, 50, 150)"
    )
    conn.commit()
    conn.close()

    totals = reconcile_assignment_usage("run-1", logs_db_path=logs_db, run_ledger_db_path=ledger_db)
    assert totals.total_tokens == 150
    assert totals.cost_usd == 0.0


# Sanity check on record_usage_event's own idempotency, used directly by
# reconcile_assignment_usage -- already covered from run_ledger's own
# side in test_run_ledger.py, repeated here as a guard against a future
# regression specifically in how resource_guard calls it.
def test_record_usage_event_is_idempotent_on_bifrost_log_id(tmp_path):
    ledger_db = tmp_path / "run_state.db"
    record_usage_event("run-1", 42, 10, 10, 0, 0.01, path=ledger_db)
    record_usage_event("run-1", 42, 10, 10, 0, 0.01, path=ledger_db)
    assert load_usage_totals("run-1", path=ledger_db).total_tokens == 20


# ---------------------------------------------------------------------------
# Independent review findings (post-PR-#60 review)
# ---------------------------------------------------------------------------


# @spec CTRL-BUDGET-017 -- finding 1: hard ceiling, not post-consumption-only
def test_preflight_blocks_before_dispatch_when_next_call_could_exceed_budget():
    """Current usage (900) is still BELOW budget (1000) -- a pure
    post-consumption breaker would allow this call, only catching the
    overshoot on the call AFTER it. The worst-case reservation
    (active_context_token_budget + reserved_output_tokens = 150) pushes
    900+150=1050 over 1000, so this call must be refused BEFORE
    dispatch, not after."""
    from modok_controller.run_ledger import UsageTotals

    profile = _profile(active_context_token_budget=100, reserved_output_tokens=50)
    run = _run(assignment_token_budget=1000)

    outcome = check_preflight_limits(
        run, profile, reconcile_assignment_usage_fn=lambda run_id, **_kw: UsageTotals(tokens_prompt=900)
    )

    assert outcome.allowed is False
    assert "would be exceeded by the next call" in outcome.reason


# @spec CTRL-BUDGET-017
def test_preflight_allows_when_next_call_worst_case_still_fits():
    from modok_controller.run_ledger import UsageTotals

    profile = _profile(active_context_token_budget=100, reserved_output_tokens=50)
    run = _run(assignment_token_budget=1000)

    outcome = check_preflight_limits(
        run, profile, reconcile_assignment_usage_fn=lambda run_id, **_kw: UsageTotals(tokens_prompt=800)
    )

    assert outcome.allowed is True  # 800 + 150 = 950, still under 1000


# @spec CTRL-PROP-021 -- finding 2: unconfirmed cost must never read as zero
def test_preflight_blocks_when_cost_is_unconfirmed_and_cloud_budget_configured():
    from modok_controller.run_ledger import UsageTotals

    outcome = check_preflight_limits(
        _run(assignment_cloud_budget_usd=5.0),
        _profile(),
        reconcile_assignment_usage_fn=lambda run_id, **_kw: UsageTotals(cost_usd=0.0, cost_confirmed=False),
    )

    assert outcome.allowed is False
    assert "could not be confirmed" in outcome.reason


# @spec CTRL-PROP-021 -- unconfirmed cost is irrelevant when no cloud budget is configured
def test_preflight_allows_unconfirmed_cost_when_no_cloud_budget_configured():
    from modok_controller.run_ledger import UsageTotals

    outcome = check_preflight_limits(
        _run(assignment_token_budget=1000),
        _profile(),
        reconcile_assignment_usage_fn=lambda run_id, **_kw: UsageTotals(
            tokens_prompt=10, tokens_completion=10, cost_usd=0.0, cost_confirmed=False
        ),
    )

    assert outcome.allowed is True


# Cost comparison uses > not >= -- a genuinely confirmed $0 of real
# spend against a $0 budget (pure local usage, correctly reported) must
# never trip; only spend that actually exceeds the budget does.
def test_preflight_does_not_block_confirmed_zero_cost_against_zero_budget():
    from modok_controller.run_ledger import UsageTotals

    outcome = check_preflight_limits(
        _run(assignment_cloud_budget_usd=0.0),
        _profile(),
        reconcile_assignment_usage_fn=lambda run_id, **_kw: UsageTotals(
            tokens_prompt=10, tokens_completion=10, cost_usd=0.0, cost_confirmed=True
        ),
    )

    assert outcome.allowed is True


def test_preflight_blocks_any_positive_cost_against_zero_budget():
    from modok_controller.run_ledger import UsageTotals

    outcome = check_preflight_limits(
        _run(assignment_cloud_budget_usd=0.0),
        _profile(),
        reconcile_assignment_usage_fn=lambda run_id, **_kw: UsageTotals(cost_usd=0.01, cost_confirmed=True),
    )

    assert outcome.allowed is False
    assert "cloud budget exhausted" in outcome.reason


# ---------------------------------------------------------------------------
# Accounting-visibility-lag fix: pending reservations (independent review
# follow-up -- "does the hard ceiling hold across consecutive dispatches
# when the first's accounting isn't visible yet?")
# ---------------------------------------------------------------------------


def _make_ledger_run(db_path, run_id):
    from modok_controller.run_ledger import create_run_from_candidate

    create_run_from_candidate(
        admission_key=f"admission-{run_id}", project_slug="p", repo="r", ticket_id="t",
        pinned_content_hash="h", issue_author="carol", path=db_path,
    )
    # create_run_from_candidate mints its own run_id -- overwrite it with
    # the caller's chosen run_id directly so these tests can use readable
    # fixture names instead of real UUIDs.
    import sqlite3

    conn = sqlite3.connect(str(db_path))
    minted_id = conn.execute("SELECT run_id FROM runs WHERE admission_key = ?", (f"admission-{run_id}",)).fetchone()[0]
    conn.execute("UPDATE runs SET run_id = ? WHERE run_id = ?", (run_id, minted_id))
    conn.commit()
    conn.close()
    return run_id


# @spec CTRL-BUDGET-023 -- the core gap: a second dispatch, checked while
# the first's usage is still unreconciled, must NOT be authorized against
# an artificially-low total.
def test_preflight_blocks_second_dispatch_while_first_reservation_is_still_outstanding(tmp_path):
    from modok_controller.run_ledger import (
        count_usage_events,
        get_run,
        load_usage_totals,
        reserve_pending_usage,
    )

    db_path = tmp_path / "run_state.db"
    run_id = _make_ledger_run(db_path, "run-lag-1")

    # Simulate: a real call was just dispatched (reservation made), but
    # reconciliation still finds nothing for it (the real write-
    # visibility lag this project measured live).
    reserve_pending_usage(run_id, 10_000, path=db_path)

    # Real row, not the bare _run() fixture dict -- must actually carry
    # the reservation fields reserve_pending_usage just persisted.
    run = dict(get_run(run_id, path=db_path), assignment_token_budget=10_000)
    outcome = check_preflight_limits(
        run, _profile(active_context_token_budget=100, reserved_output_tokens=50),
        reconcile_assignment_usage_fn=lambda rid, **_kw: load_usage_totals(rid, path=db_path),
        count_usage_events_fn=count_usage_events,
        clear_pending_reservation_fn=lambda rid, **_kw: None,
        db_path=db_path,
    )

    assert outcome.allowed is False
    assert "outstanding (unconfirmed)" in outcome.reason
    assert "10000" in outcome.reason  # the still-outstanding reservation, not 0


# @spec CTRL-BUDGET-023
def test_preflight_clears_reservation_once_a_new_usage_event_lands(tmp_path):
    from modok_controller.run_ledger import (
        count_usage_events,
        load_usage_totals,
        record_usage_event,
        reserve_pending_usage,
    )

    db_path = tmp_path / "run_state.db"
    run_id = _make_ledger_run(db_path, "run-lag-2")

    reserve_pending_usage(run_id, 10_000, path=db_path)
    # Reconciliation "catches up": a real usage_events row now exists.
    record_usage_event(run_id, "bifrost-log-1", 500, 200, 0, 0.0, path=db_path)

    from modok_controller.run_ledger import get_run

    run = dict(get_run(run_id, path=db_path), assignment_token_budget=1_000_000)
    outcome = check_preflight_limits(
        run, _profile(),
        reconcile_assignment_usage_fn=lambda rid, **_kw: load_usage_totals(rid, path=db_path),
        count_usage_events_fn=count_usage_events,
        db_path=db_path,
    )

    assert outcome.allowed is True
    # The reservation was cleared as a side effect -- confirm directly.
    assert get_run(run_id, path=db_path)["pending_reservation_tokens"] == 0


# @spec CTRL-BUDGET-023, CTRL-RUN-038
def test_preflight_clears_reservation_after_timeout_when_never_confirmed(tmp_path):
    import datetime as real_datetime

    from modok_controller.run_ledger import count_usage_events, get_run, load_usage_totals

    db_path = tmp_path / "run_state.db"
    run_id = _make_ledger_run(db_path, "run-lag-3")

    # Manually place a reservation far enough in the past to exceed
    # RESERVATION_TIMEOUT_SECONDS -- simulating a call that failed before
    # ever reaching the backend, so it will never reconcile.
    import sqlite3

    from modok_controller.resource_guard import RESERVATION_TIMEOUT_SECONDS

    long_ago = (
        real_datetime.datetime.now(real_datetime.timezone.utc)
        - real_datetime.timedelta(seconds=RESERVATION_TIMEOUT_SECONDS + 30)
    ).strftime("%Y-%m-%dT%H:%M:%SZ")
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        "UPDATE runs SET pending_reservation_tokens = 10000, pending_reservation_set_at = ?, "
        "pending_reservation_usage_event_count = 0 WHERE run_id = ?",
        (long_ago, run_id),
    )
    conn.commit()
    conn.close()

    run = dict(get_run(run_id, path=db_path), assignment_token_budget=1_000_000)
    outcome = check_preflight_limits(
        run, _profile(),
        reconcile_assignment_usage_fn=lambda rid, **_kw: load_usage_totals(rid, path=db_path),
        count_usage_events_fn=count_usage_events,
        db_path=db_path,
    )

    assert outcome.allowed is True
    assert get_run(run_id, path=db_path)["pending_reservation_tokens"] == 0


# @spec CTRL-RUN-037 -- accumulation, not overwrite, when a second
# reservation is made while the first is still outstanding.
def test_reserve_pending_usage_accumulates_rather_than_overwrites(tmp_path):
    from modok_controller.run_ledger import get_run, reserve_pending_usage

    db_path = tmp_path / "run_state.db"
    run_id = _make_ledger_run(db_path, "run-lag-4")

    reserve_pending_usage(run_id, 1_000, path=db_path)
    first_snapshot = get_run(run_id, path=db_path)["pending_reservation_usage_event_count"]
    reserve_pending_usage(run_id, 2_000, path=db_path)

    run = get_run(run_id, path=db_path)
    assert run["pending_reservation_tokens"] == 3_000  # accumulated, not overwritten
    assert run["pending_reservation_usage_event_count"] == first_snapshot  # original snapshot kept


# Restart recovery: a fresh load (no in-memory state) sees the same
# persisted reservation -- trivially true for a DB column, demonstrated
# explicitly per the review's own request.
def test_pending_reservation_persists_across_a_simulated_restart(tmp_path):
    from modok_controller.run_ledger import get_run, reserve_pending_usage

    db_path = tmp_path / "run_state.db"
    run_id = _make_ledger_run(db_path, "run-lag-5")
    reserve_pending_usage(run_id, 4_242, path=db_path)

    # "Restart": nothing in this process carries over except the path.
    reloaded = get_run(run_id, path=db_path)
    assert reloaded["pending_reservation_tokens"] == 4_242
