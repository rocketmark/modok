# Controller: Cognitive Resource Governance Specs

Specs for `modok_controller.resource_guard` (M4G) and `modok_controller.cli`'s new `budget`/`pause`/`resume` commands. See `docs/specs/ctrl-run-ledger.md`'s "Cognitive resource governance (M4G)" section for the durable schema/functions these rely on, `docs/specs/ctrl-policy.md`'s "Resource profiles (M4G)" section for `ResourceProfile`, and `docs/specs/ctrl-orchestrator.md`'s same-named section for `_advance_run`'s integration.

LLD: `docs/llds/ctrl-resource-guard.md`

---

## Test Level Convention

- **[U]** — Unit test with mocked/fake dependencies (`reconcile_assignment_usage_fn`, `load_context_retrievals_fn` injected, same DI convention as `ctrl-context-retrieval.md`).
- **[C]** — SQLite-backed, against a real temporary `usage_events`/`budget_extensions` table or a real temporary fake `logs.db`.

---

## `check_preflight_limits` — ordering and fail-closed behavior (CTRL-PROP-020)

Called once before any worker call is dispatched for an `EXECUTING` attempt (`_advance_run`'s `EXECUTING`-entry and post-`VERIFYING` branches) — never from inside `run_executing_step` itself. Does not evaluate context-retrieval-specific bounds; see `check_retrieval_limits` below for why those are a separate function.

- [x] **CTRL-BUDGET-001** [U]: `check_preflight_limits(run, profile)` shall return `GuardOutcome(allowed=False, reason=...)` naming the repair-attempt bound when `run["retry_count"] >= profile.max_repair_attempts`, without calling `reconcile_assignment_usage_fn` or any other later check.
- [x] **CTRL-BUDGET-002** [U]: `check_preflight_limits` shall return `GuardOutcome(allowed=False, ...)` naming the wall-clock bound when `run["execution_started_at"]` is set and elapsed time since it exceeds `profile.max_execution_wallclock_seconds`, checked after `CTRL-BUDGET-001` and before the assignment-usage check.
- [x] **CTRL-BUDGET-003** [U]: `check_preflight_limits` shall call `reconcile_assignment_usage_fn` only after both earlier checks pass, and only when at least one of `run["assignment_token_budget"]`/`run["assignment_cloud_budget_usd"]` is not `None` — when both are `None` (no assignment-level cap configured for this run, e.g. `execution.DEFAULT_PROFILE`), it shall return `GuardOutcome(allowed=True)` without calling `reconcile_assignment_usage_fn` at all. When at least one is configured, it shall return `GuardOutcome(allowed=False, ...)` naming the exhausted resource when the reconciled totals meet or exceed whichever configured bound(s) apply.
- [x] **CTRL-BUDGET-004** [U]: When `reconcile_assignment_usage_fn` raises `ReconciliationUnavailableError`, `check_preflight_limits` shall return `GuardOutcome(allowed=False, reason="assignment usage could not be confirmed")` — never propagate the exception, and never return `allowed=True` (CTRL-PROP-021: missing/unverifiable usage data is budget-exhausted, never unlimited).
- [x] **CTRL-BUDGET-005** [U]: When every check passes, `check_preflight_limits` shall return `GuardOutcome(allowed=True, reason=None)`.

## `check_retrieval_limits` — ordering and fail-closed behavior

Called only from `_handle_needs_more_context`, after a worker has responded `needs_more_context` and before deciding whether to honor that specific request. Performs no file I/O and never calls `reconcile_assignment_usage_fn` — assignment-budget exhaustion is already `check_preflight_limits`' concern for this attempt.

- [x] **CTRL-BUDGET-006** [U]: `check_retrieval_limits(run, profile)` shall return `GuardOutcome(allowed=False, ...)` naming the retrieval-iteration bound when `run["context_retrieval_count"] >= profile.max_context_retrievals`, without evaluating the repeated-identical check.
- [x] **CTRL-BUDGET-007** [U]: `check_retrieval_limits` shall return `GuardOutcome(allowed=False, ...)` naming the repeated-identical-retrieval bound when `repeated_identical_retrieval_run_length(load_context_retrievals_fn(run_id)) > profile.max_repeated_identical_retrievals`, checked after `CTRL-BUDGET-006` passes — independent of, and generally reached before, the total retrieval-iteration bound would otherwise fire for a worker stuck on one request.
- [x] **CTRL-BUDGET-008** [U]: When both `check_retrieval_limits` checks pass, it shall return `GuardOutcome(allowed=True, reason=None)`.

## `repeated_identical_retrieval_run_length` — pure function

- [x] **CTRL-BUDGET-009** [U]: Given a `context_retrievals`-shaped list already in first-requested-first order, `repeated_identical_retrieval_run_length` shall return the length of the trailing run of consecutive rows sharing the same `requested_reference` value — `0` or `1` for an empty list or a list whose last element differs from its predecessor, and `N` when the last `N` rows (and no more) share the same `requested_reference`.
- [x] **CTRL-BUDGET-010** [U]: `repeated_identical_retrieval_run_length` shall perform no I/O and shall return the same result for the same input list across any number of calls (pure function, directly unit-testable without a database).

## `reconcile_assignment_usage` — Bifrost `logs.db` reconciliation (CTRL-PROP-021, CTRL-PROP-022)

- [x] **CTRL-ACCT-001** [C]: `reconcile_assignment_usage(run_id)` shall select every row from a fake `logs` table whose `session_id` equals `run_id` and whose `id` is not already present in `usage_events.bifrost_log_id` for that run, and shall insert exactly one `usage_events` row per such row via `record_usage_event`.
- [x] **CTRL-ACCT-002** [C]: Calling `reconcile_assignment_usage(run_id)` twice in succession, with no new `logs` rows added between calls, shall leave `load_usage_totals(run_id)` unchanged between the two calls — no double-counting on a repeated reconciliation (CTRL-PROP-022, acceptance criterion 9).
- [x] **CTRL-ACCT-003** [C]: Calling `reconcile_assignment_usage(run_id)`, simulating a restart (fresh connections to both databases, no in-memory state carried over), and calling it again shall produce the identical running total as two in-process calls with no restart — reconciliation reads only persisted state.
- [x] **CTRL-ACCT-004** [C]: When a genuinely new `logs` row for `run_id` is added between two reconciliation calls, the second call's returned totals shall increase by exactly that row's `prompt_tokens`/`completion_tokens`/`total_tokens` — never by more, never by less.
- [x] **CTRL-ACCT-005** [U]: `reconcile_assignment_usage` shall raise `ReconciliationUnavailableError` (never return a zero-valued `UsageTotals`) when `logs_db_path` does not exist, cannot be opened, or the query against it raises for any reason (malformed file, missing `logs` table, locked/corrupt database).
- [x] **CTRL-ACCT-006** [C]: `reconcile_assignment_usage` shall open `logs_db_path` read-only (e.g. `sqlite3.connect(f"file:{path}?mode=ro", uri=True)`) and shall never write to it — verified by asserting the fake `logs.db`'s own mtime/content is unchanged after a real reconciliation call.

## Lease-gated concurrency (CTRL-PROP-008, CTRL-PROP-023 context)

See `docs/specs/ctrl-orchestrator.md` `CTRL-ORCH-012`–`014` for the orchestrator-level wiring tests. `acquire_lease`/`release_lease` themselves are already specified in `docs/specs/ctrl-run-ledger.md` (`CTRL-RUN-016`–`018`) and unchanged by M4G — this milestone's new coverage is exclusively that `_advance_run` actually calls them, not a new lease-semantics claim.

## Operator budget extension (CTRL-PROP-023)

- [x] **CTRL-BUDGET-011** [U]: The `modok-controller budget extend <run_id>` CLI command shall require `--operator <login>` and shall refuse (non-zero exit, no `budget_extensions` row written, no ledger mutation) when `<login>` is not a member of the enrolled project's `policy.approved_operators` — reusing `is_authorized_actor`'s existing actor-type-then-allowlist check (with `actor_type` fixed to `ActorType.HUMAN` for a CLI-originated call, since a CLI invocation has no GitHub actor-type signal to classify; the allowlist membership check is what this command actually enforces).
- [x] **CTRL-BUDGET-012** [U]: `modok-controller budget extend <run_id> --tokens N --operator <login> --reason "..."` shall, for an authorized operator, call `record_budget_extension` then `resume_from_budget_extension`, and shall print the run's new state and updated budget — refusing (no ledger mutation) when the run's `blocked_reason` is not in `RESUMABLE_BLOCKED_REASON_PREFIXES` (`CTRL-RUN-030`).
- [x] **CTRL-BUDGET-013** [U]: `modok-controller budget show <run_id>` shall print the run's pinned `resource_profile`, `assignment_token_budget`/`assignment_cloud_budget_usd`, and `load_usage_totals`'s current reconciled totals, calling `reconcile_assignment_usage` first so the displayed totals are current, not stale.
- [x] **CTRL-BUDGET-014** [U]: `modok-controller pause <run_id> --operator <login> --reason "..."` shall call `block_run(run_id, "paused_by_operator")` (the exact string in `RESUMABLE_BLOCKED_REASON_PREFIXES`, `CTRL-RUN-030`) and then `record_budget_extension(run_id, "resume", None, login, reason)` — recording who paused it and why, without yet resuming — requiring the same operator-allowlist check as `CTRL-BUDGET-011`.
- [x] **CTRL-BUDGET-015** [U]: `modok-controller resume <run_id> --operator <login>` shall call `resume_from_budget_extension`, refusing for the same reasons `CTRL-BUDGET-012` does (a run not at `blocked_reason in RESUMABLE_BLOCKED_REASON_PREFIXES`, or no `budget_extensions` row), and requiring the same operator-allowlist check as `CTRL-BUDGET-011`.
