"""Cognitive Resource Governance (M4G) -- consolidates the resource checks
M4/M4C left scattered across execution.py/orchestrator.py, adds
assignment-level cumulative usage accounting reconciled against Bifrost's
own logs.db, and a repeated-identical-retrieval circuit breaker.

Two entry points, not one -- found necessary while drafting
docs/llds/ctrl-resource-guard.md. check_preflight_limits is called once,
before any worker call is dispatched for an EXECUTING attempt: repair
attempts, wall-clock, and assignment usage are all knowable before that
call. check_retrieval_limits is called only after a worker has actually
responded needs_more_context, because whether a retrieval will even be
requested -- and which reference -- isn't known any earlier.

See docs/adr/0016-cognitive-resource-governance.md,
docs/llds/ctrl-resource-guard.md.

@spec CTRL-BUDGET-001 through CTRL-BUDGET-010, CTRL-ACCT-001 through
CTRL-ACCT-006
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from modok_controller.run_ledger import (
    UsageTotals,
    clear_pending_reservation,
    count_usage_events,
    load_usage_totals,
    record_usage_event,
)
from modok_controller.run_ledger import load_context_retrievals as _default_load_context_retrievals

#: Bifrost's own embedded accounting store (ADR-0014), read-only here --
#: see docs/modok-platform-runbook.md and ops/modok-platform/
#: verify_no_content_logging.sh for the established direct-SQLite-read
#: precedent this module follows.
BIFROST_LOGS_DB_PATH = Path("~/.modok/bifrost/logs.db").expanduser()

#: A pending reservation (CTRL-RUN-037) older than this is assumed never
#: going to reconcile -- generous relative to the ~5-6s write-visibility
#: lag actually measured live against this deployment's real Bifrost
#: instance (docs/llds/ctrl-resource-guard.md), not a guess.
RESERVATION_TIMEOUT_SECONDS = 120

_TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


class ReconciliationUnavailableError(Exception):
    """Raised by reconcile_assignment_usage when Bifrost's logs.db cannot
    be opened or queried. Never caught and converted to a zero-usage
    result by this module -- CTRL-PROP-021: missing/unverifiable usage
    data is budget-exhausted, never unlimited."""


@dataclass(frozen=True)
class GuardOutcome:
    allowed: bool
    reason: str | None = None
    # "blocked" | "failed" -- which terminal-state call the caller should
    # make when allowed=False. "failed" only for repair-attempt exhaustion
    # (matching this codebase's pre-M4G behavior exactly -- "exhausted
    # repair attempts without a passing patch" was always FAILED, never
    # BLOCKED); every other exhausted bound (wall-clock, assignment
    # budget) is "blocked", consistent with ADR-0016's "budget exhaustion
    # reuses BLOCKED" decision. Meaningless when allowed=True.
    terminal: str = "blocked"


def _elapsed_seconds_since(timestamp: str) -> float:
    started = datetime.strptime(timestamp, _TIMESTAMP_FORMAT).replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - started).total_seconds()


def _resolve_pending_reservation(
    run: dict, *, count_usage_events_fn, clear_pending_reservation_fn, db_path: Path | None
) -> int:
    """@spec CTRL-BUDGET-023 (independent review follow-up: accounting-
    visibility-lag fix). Returns the still-outstanding reservation
    (CTRL-RUN-037) to add on top of reconciled usage -- 0 if none is
    set, if a new usage_events row has landed since it was made (the
    real figure has arrived; clears it), or if it has been outstanding
    longer than RESERVATION_TIMEOUT_SECONDS (assumed never going to
    reconcile; clears it). Otherwise returns the reservation unchanged,
    still outstanding."""
    reserved = run.get("pending_reservation_tokens") or 0
    if reserved <= 0:
        return 0

    current_count = count_usage_events_fn(run["run_id"], path=db_path)
    if current_count > (run.get("pending_reservation_usage_event_count") or 0):
        clear_pending_reservation_fn(run["run_id"], path=db_path)
        return 0

    set_at = run.get("pending_reservation_set_at")
    if set_at and _elapsed_seconds_since(set_at) > RESERVATION_TIMEOUT_SECONDS:
        clear_pending_reservation_fn(run["run_id"], path=db_path)
        return 0

    return reserved


# @spec CTRL-BUDGET-001, CTRL-BUDGET-002, CTRL-BUDGET-003, CTRL-BUDGET-004, CTRL-BUDGET-005
def check_preflight_limits(
    run: dict,
    profile,  # modok_controller.policy.ResourceProfile
    *,
    reconcile_assignment_usage_fn=None,
    count_usage_events_fn=count_usage_events,
    clear_pending_reservation_fn=clear_pending_reservation,
    db_path: Path | None = None,
) -> GuardOutcome:
    """Called once by _advance_run, before dispatching a worker call for a
    run at EXECUTING (replacing that call site's own bare
    retry_count >= MAX_REPAIR_ATTEMPTS check) and again after a failed
    VERIFYING step (replacing that branch's identical existing check).
    Does not evaluate context-retrieval-specific bounds -- see
    check_retrieval_limits.

    db_path is the run ledger's own SQLite path (same one threaded
    everywhere else in execution.py/orchestrator.py as `path`/`db_path`)
    -- forwarded to reconcile_assignment_usage_fn as `run_ledger_db_path`
    so usage_events is read/written against the SAME database this run
    actually lives in, not silently against the real default
    ~/.modok/controller/run_state.db regardless of what the caller
    passed elsewhere. A prior version of this function omitted this
    parameter entirely; found and fixed after it caused exactly that --
    hermetic tests using a temp run ledger still touching the real
    default path for this one sub-check."""
    if run["retry_count"] >= profile.max_repair_attempts:
        return GuardOutcome(
            allowed=False,
            reason="exhausted repair attempts without a passing patch",
            terminal="failed",
        )

    # Every exhausted bound below is a "budget_exhausted"-prefixed reason
    # (not "failed") -- run_ledger.RESUMABLE_BLOCKED_REASON_PREFIXES matches on
    # this exact prefix, so an authorized budget extension can resume any
    # of them, not only an assignment-usage one; an operator extending a
    # run's wall-clock budget is as legitimate a resumption as extending
    # its token budget.
    execution_started_at = run.get("execution_started_at")
    if execution_started_at and _elapsed_seconds_since(execution_started_at) > profile.max_execution_wallclock_seconds:
        return GuardOutcome(allowed=False, reason="budget_exhausted: execution wall-clock budget exceeded")

    assignment_token_budget = run.get("assignment_token_budget")
    assignment_cloud_budget_usd = run.get("assignment_cloud_budget_usd")
    if assignment_token_budget is None and assignment_cloud_budget_usd is None:
        # No assignment-level cap configured for this run at all (e.g.
        # execution.DEFAULT_PROFILE, the pre-M4G fallback) -- nothing to
        # reconcile or enforce. Deliberately distinct from "a cap is
        # configured but usage couldn't be confirmed" (CTRL-BUDGET-004),
        # which still fails closed.
        return GuardOutcome(allowed=True)

    reconcile_fn = reconcile_assignment_usage_fn or reconcile_assignment_usage
    try:
        totals = reconcile_fn(run["run_id"], run_ledger_db_path=db_path)
    except ReconciliationUnavailableError:
        # @spec CTRL-BUDGET-004, CTRL-PROP-021
        return GuardOutcome(allowed=False, reason="budget_exhausted: assignment usage could not be confirmed")

    # @spec CTRL-BUDGET-016, CTRL-PROP-021 (independent review finding 2):
    # cost data that could not be CONFIRMED (Bifrost's logs table lacked a
    # recognized cost column for these rows) must never be read as "cost
    # is zero" when a cloud budget is actually being enforced -- that
    # would silently convert "unknown spend" into "zero spend, proceed,"
    # exactly the failure CTRL-PROP-021 exists to rule out. Token counts
    # are unaffected: M4D-R already live-verified prompt_tokens/
    # completion_tokens/total_tokens are always populated, so only cost
    # confirmability is ever in question.
    if assignment_cloud_budget_usd is not None and not totals.cost_confirmed:
        return GuardOutcome(
            allowed=False, reason="budget_exhausted: cloud cost data could not be confirmed"
        )

    if assignment_token_budget is not None:
        # @spec CTRL-BUDGET-017 (independent review finding 1): a HARD
        # CEILING, not only a post-consumption breaker. Checking
        # totals.total_tokens alone only ever detects exhaustion AFTER a
        # call that pushed usage over budget already happened -- the
        # run's very next dispatch could itself be the one that
        # overshoots. Reserving this attempt's worst-case cost (the
        # profile's own active_context_token_budget + reserved_output_
        # tokens -- the same ceiling _build_packet already enforces on
        # the request actually sent) before allowing dispatch makes this
        # a true pre-consumption ceiling for TOKENS specifically: no
        # dispatch is permitted whose worst case could exceed the budget.
        #
        # @spec CTRL-BUDGET-023 (independent review follow-up): that
        # ceiling is only as good as `totals` itself -- and `totals`
        # alone can under-count a run whose PRECEDING dispatch hasn't
        # become visible in Bifrost's logs.db yet (a real, measured
        # write-visibility lag). still_outstanding folds in that prior
        # attempt's own worst-case reservation until reconciliation
        # confirms it (or it times out, CTRL-RUN-038) -- without it, a
        # second dispatch checked during that lag window would be
        # authorized against an artificially-low total.
        still_outstanding = _resolve_pending_reservation(
            run, count_usage_events_fn=count_usage_events_fn,
            clear_pending_reservation_fn=clear_pending_reservation_fn, db_path=db_path,
        )
        worst_case_next_call = profile.active_context_token_budget + profile.reserved_output_tokens
        if totals.total_tokens + still_outstanding + worst_case_next_call >= assignment_token_budget:
            return GuardOutcome(
                allowed=False,
                reason=(
                    f"budget_exhausted: assignment token budget would be exceeded by the next call "
                    f"({totals.total_tokens} used + {still_outstanding} outstanding (unconfirmed) "
                    f"+ {worst_case_next_call} worst-case > {assignment_token_budget} budget)"
                ),
            )

    if assignment_cloud_budget_usd is not None and totals.cost_usd > assignment_cloud_budget_usd:
        # NOTE (independent review finding 1, cost half): this remains a
        # post-consumption breaker, not a pre-consumption ceiling --
        # documented, not hidden. A single call's real dollar cost isn't
        # known until Bifrost prices the tokens it actually consumed;
        # without a configured $/token rate (not part of this milestone)
        # there is no "worst-case cost" to reserve in advance the way
        # token counts allow above. `>` (not `>=`) so a genuinely
        # confirmed $0.00 of real cloud spend against a $0.00 budget
        # (i.e. local-only usage, correctly reported) never trips --
        # only spend that actually exceeds the allotted budget does.
        return GuardOutcome(
            allowed=False,
            reason=(
                f"budget_exhausted: assignment cloud budget exhausted "
                f"(${totals.cost_usd:.4f}/${assignment_cloud_budget_usd:.4f})"
            ),
        )

    return GuardOutcome(allowed=True)


# @spec CTRL-BUDGET-006, CTRL-BUDGET-007, CTRL-BUDGET-008
def check_retrieval_limits(
    run: dict,
    profile,  # modok_controller.policy.ResourceProfile
    *,
    load_context_retrievals_fn=_default_load_context_retrievals,
    db_path: Path | None = None,
) -> GuardOutcome:
    """Called only from execution._handle_needs_more_context, once a
    worker has responded needs_more_context, before deciding whether to
    honor that specific request. No file I/O beyond load_context_
    retrievals_fn -- never calls reconcile_assignment_usage_fn; assignment
    budget exhaustion is check_preflight_limits' concern for this
    attempt."""
    context_retrieval_count = run.get("context_retrieval_count", 0)
    if context_retrieval_count >= profile.max_context_retrievals:
        return GuardOutcome(
            allowed=False,
            reason=(
                f"budget_exhausted: context-retrieval budget exhausted "
                f"({context_retrieval_count}/{profile.max_context_retrievals})"
            ),
        )

    retrievals = load_context_retrievals_fn(run["run_id"], path=db_path)
    run_length = repeated_identical_retrieval_run_length(retrievals)
    if run_length > profile.max_repeated_identical_retrievals:
        return GuardOutcome(
            allowed=False,
            reason=(
                f"budget_exhausted: repeated identical retrieval budget exhausted "
                f"({run_length}/{profile.max_repeated_identical_retrievals})"
            ),
        )

    return GuardOutcome(allowed=True)


# @spec CTRL-BUDGET-009, CTRL-BUDGET-010
def repeated_identical_retrieval_run_length(retrievals: list[dict]) -> int:
    """Length of the trailing run of identical requested_reference values
    in a context_retrievals history already in first-requested-first
    order. Pure function, no I/O: [a, b, b, b] -> 3; [a, b, a] -> 1;
    [] -> 0."""
    if not retrievals:
        return 0
    last = retrievals[-1]["requested_reference"]
    run_length = 0
    for row in reversed(retrievals):
        if row["requested_reference"] != last:
            break
        run_length += 1
    return run_length


# @spec CTRL-ACCT-001 through CTRL-ACCT-006
def reconcile_assignment_usage(
    run_id: str,
    *,
    logs_db_path: Path | None = None,
    record_usage_event_fn=record_usage_event,
    load_usage_totals_fn=load_usage_totals,
    run_ledger_db_path: Path | None = None,
) -> UsageTotals:
    """Opens logs_db_path read-only (never writes to Bifrost's own
    database -- CTRL-ACCT-006), selects every `logs` row with
    session_id = run_id not already present in usage_events (by
    bifrost_log_id = logs.id), records each as a new usage_events row
    (record_usage_event_fn's own INSERT OR IGNORE makes this safe against
    a concurrent/repeated reconciliation of the same run -- CTRL-ACCT-002),
    and returns the run's running totals. Raises
    ReconciliationUnavailableError -- never returns a zero/empty
    UsageTotals on failure -- when logs_db_path cannot be opened or
    queried.

    logs_db_path defaults to None (resolved to the module-level
    BIFROST_LOGS_DB_PATH *inside* this function, read at call time) --
    not a literal `= BIFROST_LOGS_DB_PATH` default, which Python would
    bind once at function-definition/import time and never see a later
    monkeypatch of the module constant. Same pattern run_ledger.py's own
    `path: Path | None = None` / RUN_STATE_PATH already uses throughout
    this codebase."""
    resolved_logs_db_path = logs_db_path if logs_db_path is not None else BIFROST_LOGS_DB_PATH
    # @spec CTRL-ACCT-007 (independent review finding 2): cost_confirmed
    # is a property of THIS QUERY (whether Bifrost's logs table had a
    # recognized cost column to read at all), not of any individual row
    # -- tracked once per reconcile_assignment_usage call and applied to
    # every row it records this call, never silently treated as "cost is
    # zero" when it is actually "cost is unknown" (CTRL-PROP-021).
    cost_confirmed = True
    try:
        conn = sqlite3.connect(f"file:{resolved_logs_db_path}?mode=ro", uri=True)
        try:
            # Bifrost's `logs` table is confirmed (docs/llds/llm-gateway.md)
            # to carry prompt_tokens/completion_tokens/total_tokens/
            # session_id; a per-request dollar-cost column is NOT
            # confirmed to exist under a stable name at this pinned
            # version (ADR-0014/M4D-R's live verification covered token
            # accounting and content-suppression, not a cost column) --
            # tried first. See docs/llds/ctrl-resource-guard.md Open
            # Questions.
            try:
                rows = conn.execute(
                    "SELECT id, COALESCE(prompt_tokens, 0), COALESCE(completion_tokens, 0), "
                    "COALESCE(total_tokens, 0), COALESCE(cost, 0.0) FROM logs WHERE session_id = ?",
                    (run_id,),
                ).fetchall()
            except sqlite3.OperationalError:
                # The cost column does not exist at all in this Bifrost
                # version/schema -- cost is UNCONFIRMED for every row
                # this call would record, not "confirmed to be zero."
                cost_confirmed = False
                rows = [
                    (bifrost_log_id, prompt_tokens, completion_tokens, total_tokens, 0.0)
                    for bifrost_log_id, prompt_tokens, completion_tokens, total_tokens in conn.execute(
                        "SELECT id, COALESCE(prompt_tokens, 0), COALESCE(completion_tokens, 0), "
                        "COALESCE(total_tokens, 0) FROM logs WHERE session_id = ?",
                        (run_id,),
                    ).fetchall()
                ]
        finally:
            conn.close()
    except sqlite3.Error as exc:
        raise ReconciliationUnavailableError(
            f"could not query Bifrost logs.db at {resolved_logs_db_path}: {exc}"
        ) from exc

    for bifrost_log_id, prompt_tokens, completion_tokens, _total_tokens, cost_usd in rows:
        # Bifrost's own `logs` table (docs/llds/llm-gateway.md) is
        # confirmed to carry prompt_tokens/completion_tokens/total_tokens
        # -- no confirmed, separately-broken-out reasoning-token column.
        # completion_tokens already includes any reasoning tokens (the
        # OpenAI-style usage schema's own completion_tokens_details.
        # reasoning_tokens is a SUBSET of completion_tokens, not
        # additive), so tokens_reasoning is recorded as 0 here rather
        # than inventing a figure this reconciliation step cannot
        # actually confirm from Bifrost's data.
        record_usage_event_fn(
            run_id,
            bifrost_log_id,
            prompt_tokens,
            completion_tokens,
            0,
            cost_usd,
            cost_confirmed=cost_confirmed,
            path=run_ledger_db_path,
        )

    return load_usage_totals_fn(run_id, path=run_ledger_db_path)
