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
    load_usage_totals,
    record_usage_event,
)
from modok_controller.run_ledger import load_context_retrievals as _default_load_context_retrievals

#: Bifrost's own embedded accounting store (ADR-0014), read-only here --
#: see docs/modok-platform-runbook.md and ops/modok-platform/
#: verify_no_content_logging.sh for the established direct-SQLite-read
#: precedent this module follows.
BIFROST_LOGS_DB_PATH = Path("~/.modok/bifrost/logs.db").expanduser()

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


# @spec CTRL-BUDGET-001, CTRL-BUDGET-002, CTRL-BUDGET-003, CTRL-BUDGET-004, CTRL-BUDGET-005
def check_preflight_limits(
    run: dict,
    profile,  # modok_controller.policy.ResourceProfile
    *,
    reconcile_assignment_usage_fn=None,
) -> GuardOutcome:
    """Called once by _advance_run, before dispatching a worker call for a
    run at EXECUTING (replacing that call site's own bare
    retry_count >= MAX_REPAIR_ATTEMPTS check) and again after a failed
    VERIFYING step (replacing that branch's identical existing check).
    Does not evaluate context-retrieval-specific bounds -- see
    check_retrieval_limits."""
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
        totals = reconcile_fn(run["run_id"])
    except ReconciliationUnavailableError:
        # @spec CTRL-BUDGET-004, CTRL-PROP-021
        return GuardOutcome(allowed=False, reason="budget_exhausted: assignment usage could not be confirmed")

    if assignment_token_budget is not None and totals.total_tokens >= assignment_token_budget:
        return GuardOutcome(
            allowed=False,
            reason=(
                f"budget_exhausted: assignment token budget exhausted "
                f"({totals.total_tokens}/{assignment_token_budget})"
            ),
        )
    if assignment_cloud_budget_usd is not None and totals.cost_usd >= assignment_cloud_budget_usd:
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
    try:
        conn = sqlite3.connect(f"file:{resolved_logs_db_path}?mode=ro", uri=True)
        try:
            # Bifrost's `logs` table is confirmed (docs/llds/llm-gateway.md)
            # to carry prompt_tokens/completion_tokens/total_tokens/
            # session_id; a per-request dollar-cost column is NOT
            # confirmed to exist under a stable name at this pinned
            # version (ADR-0014/M4D-R's live verification covered token
            # accounting and content-suppression, not a cost column) --
            # tried first, falling back to 0.0 cost (never to "unlimited")
            # rather than assuming a column name this project has not
            # actually verified. See docs/llds/ctrl-resource-guard.md Open
            # Questions.
            try:
                rows = conn.execute(
                    "SELECT id, COALESCE(prompt_tokens, 0), COALESCE(completion_tokens, 0), "
                    "COALESCE(total_tokens, 0), COALESCE(cost, 0.0) FROM logs WHERE session_id = ?",
                    (run_id,),
                ).fetchall()
            except sqlite3.OperationalError:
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
            path=run_ledger_db_path,
        )

    return load_usage_totals_fn(run_id, path=run_ledger_db_path)
