# Controller: Run Ledger & Authorization Gate Specs

Specs for `modok_controller.run_ledger`.

LLD: `docs/llds/ctrl-run-ledger.md`

---

## Test Level Convention

- **[U]** — Unit test with mocked dependencies.
- **[P]** — Property test (`hypothesis`). Implies [U].

---

## Run Creation

- [x] **CTRL-RUN-001** [U]: `create_run_from_candidate` shall create exactly one `runs` row per distinct `admission_key`, in state `RECEIVED`.
- [x] **CTRL-RUN-002** [P]: Calling `create_run_from_candidate` more than once for the same `admission_key` shall never create a second row — property-tested across arbitrary repeat counts (CTRL-PROP-003).

---

## State Transitions

- [x] **CTRL-RUN-003** [U]: `transition(run_id, to_state)` shall apply the transition only if an edge from the run's current state to `to_state` exists in the declared transition table; otherwise it shall raise `InvalidTransitionError` and leave the run's state unchanged.
- [x] **CTRL-RUN-004** [U]: Every successful `transition` call shall append one row to `run_transitions` recording `from_state`, `to_state`, `reason`, and a timestamp — never overwriting prior rows.
- [x] **CTRL-RUN-005** [P]: No sequence of valid transitions shall ever move a run out of a terminal state (`COMPLETED`, `REJECTED`, `FAILED`, `CANCELLED`) — property-tested via random walks over the transition table (CTRL-PROP-004). **Narrowed M4G**, not weakened: `BLOCKED` (part of `TERMINAL_STATES` but never claimed terminal by this spec's own prose, only by its test's conservative use of the broader constant) gains exactly one outgoing edge, `BLOCKED -> EXECUTING` (`CTRL-RUN-031`); the property-based test now asserts that edge structurally succeeds while every other step out of `BLOCKED`, and every step out of the four states this spec does name, still raises `InvalidTransitionError`.

---

## Authorization Gate — first check (`RECEIVED → AUTHORIZED`)

- [x] **CTRL-RUN-006** [U]: When `live.label_present` is `False`, `authorize` shall transition the run to `REJECTED` with reason `"label not present"` and shall not record `authorizing_actor`.
- [x] **CTRL-RUN-007** [U]: When `live.content_hash` does not equal the run's `pinned_content_hash`, `authorize` shall transition the run to `REJECTED` with reason `"stale: content changed since detection"`.
- [x] **CTRL-RUN-008** [U]: When `is_authorized_actor` returns `False` for `(live.actor_login, live.actor_type, policy)`, `authorize` shall transition the run to `REJECTED` with reason `"actor not authorized"`.
- [x] **CTRL-RUN-009** [U]: When all three checks pass, `authorize` shall transition the run to `AUTHORIZED` and record `issue_author`, `authorizing_actor = live.actor_login`, and `authorization_evidence` containing at least `actor`, `checked_at`, and `content_hash` — `issue_author` and `authorizing_actor` shall be stored as distinct fields even when equal in value (CTRL-PROP-005).
- [x] **CTRL-RUN-010** [P]: For any `live.actor_type` other than `ActorType.HUMAN`, `authorize` shall reject regardless of `live.actor_login` or `policy.approved_operators` contents — property-tested (CTRL-PROP-005, same adversarial shape as CTRL-POLICY-007).

---

## Authorization Gate — second check (`AUTHORIZED → EXECUTING` and every subsequent call boundary)

- [x] **CTRL-RUN-011** [U]: When `live.label_present` is `False` and the run is still at `AUTHORIZED` (nothing executed yet), `check_before_execution` shall transition the run to `CANCELLED`.
- [x] **CTRL-RUN-012** [U]: When `live.label_present` is `False` and the run is at `EXECUTING` or `VERIFYING`, `check_before_execution` shall transition the run to `BLOCKED` with reason `"revoked"`, and shall not alter any other run field (CTRL-PROP-006).
- [x] **CTRL-RUN-013** [U]: When `live.content_hash` does not equal the run's `pinned_content_hash`, `check_before_execution` shall transition the run to `BLOCKED` with reason `"stale: content changed after authorization"`, regardless of whether the run is at `AUTHORIZED`, `EXECUTING`, or `VERIFYING` (CTRL-PROP-010).
- [x] **CTRL-RUN-014** [U]: When neither condition holds, `check_before_execution` shall return a non-blocking outcome and shall not transition the run's state.
- [D] **CTRL-RUN-015**: Resuming a `BLOCKED`/`REJECTED`/`CANCELLED` run via a fresh authorizing event. Deferred — resuming in this architecture is a new run via a new `candidate_events` row, not a mutation of the old one; no resume function is built or needed in M1.

---

## Leases

- [x] **CTRL-RUN-016** [U]: `acquire_lease(run_id, owner, ttl_seconds)` shall fail (return `False`, not raise) when an unexpired lease held by a different owner already exists for that run.
- [x] **CTRL-RUN-017** [U]: `acquire_lease` shall succeed when no lease exists, the existing lease has expired, or the existing lease is already held by the same owner.
- [x] **CTRL-RUN-018** [U]: `release_lease(run_id)` shall clear `lease_owner`/`lease_expires_at` unconditionally.

---

## Bounded iterative context retrieval (M4C)

- [x] **CTRL-RUN-020** [U]: `check_before_execution` shall set `execution_started_at` to the current time on the run's first `AUTHORIZED -> EXECUTING` transition only, and shall leave it unchanged on every subsequent call for the same run, including every `RETRY_WAIT -> EXECUTING` re-entry.
- [x] **CTRL-RUN-021** [U]: `increment_context_retrieval_count(run_id)` shall increment `runs.context_retrieval_count` by exactly one and return the new value, independent of and without altering `retry_count`.
- [x] **CTRL-RUN-022** [C]: `record_context_retrieval(run_id, requested_reference, capability_used, outcome, byte_size)` shall insert exactly one row into `context_retrievals`, and shall never write `requested_reference`'s resolved file/LID content to any column (CTRL-PROP-017).
- [x] **CTRL-RUN-023** [U]: `load_context_retrievals(run_id)` shall return every `context_retrievals` row for that `run_id` in ascending `id` (first-requested-first) order, and an empty sequence, not `None` or a raised error, when none exist.
- [x] **CTRL-RUN-024** [C]: On an existing `run_state.db` predating M4C (missing `context_retrieval_count`/`execution_started_at`), `_connect` shall take a file-copy backup of the database before running `ALTER TABLE runs ADD COLUMN`, and shall not repeat the backup or the `ALTER TABLE` on a subsequent connection once the columns are present (idempotent, per ADR-0003's "snapshot before any schema migration").

## Live-state fetch (deferred scope)

- [D] **CTRL-RUN-019**: A real GitHub API implementation of `LiveIssueState` fetching. Deferred — blocked on provisioning the controller's own GitHub bot identity/token (M0 review open item), not a design gap in this LLD. `authorize`/`check_before_execution` take `LiveIssueState` as an injected value and are fully specified and tested independent of how it is obtained.

---

## Cognitive resource governance (M4G)

LLD: `docs/llds/ctrl-resource-guard.md`.

- [x] **CTRL-RUN-025** [C]: On an existing `run_state.db` predating M4G (missing `resource_profile`/`assignment_token_budget`/`assignment_cloud_budget_usd`/`parent_run_id`), `_connect` shall take a file-copy backup of the database before running `ALTER TABLE runs ADD COLUMN` for each missing column, and shall not repeat the backup or any `ALTER TABLE` on a subsequent connection once all four columns are present — same idempotent-migration discipline as `CTRL-RUN-024`, a distinct backup file (`<db_path>.pre-m4g.bak`).
- [x] **CTRL-RUN-026** [U]: `check_before_execution` shall set `resource_profile`, `assignment_token_budget`, and `assignment_cloud_budget_usd` on the run's first `AUTHORIZED -> EXECUTING` transition only (the same call, and the same "once only" semantics, as `CTRL-RUN-020`'s `execution_started_at`), and shall leave all three unchanged on every subsequent `RETRY_WAIT -> EXECUTING` re-entry for the same run, even if the operator's policy file changes in between.
- [x] **CTRL-RUN-027** [U]: `record_usage_event(run_id, bifrost_log_id, ...)` shall insert exactly one `usage_events` row per distinct `bifrost_log_id`, and shall insert nothing (not raise, not overwrite) when called again with a `bifrost_log_id` already present for any run — `INSERT OR IGNORE` on the `UNIQUE` constraint.
- [x] **CTRL-RUN-028** [U]: `load_usage_totals(run_id)` shall return the sum of `tokens_prompt`, `tokens_completion`, `tokens_reasoning`, and `cost_usd` across every `usage_events` row for that `run_id`, and a zero-valued `UsageTotals` (never `None` or a raised error) when none exist.
- [x] **CTRL-RUN-029** [U]: `record_budget_extension(run_id, extension_type, amount, authorized_by, justification)` shall insert exactly one `budget_extensions` row, and shall never overwrite or delete a prior extension row for the same `run_id` — every extension is its own permanent record.
- [x] **CTRL-RUN-030** [U]: `resume_from_budget_extension(run_id)` shall raise `InvalidTransitionError` and perform no transition when the run's `blocked_reason` is not a member of `RESUMABLE_BLOCKED_REASON_PREFIXES` (`"budget_exhausted"` or `"paused_by_operator"`), or when no `budget_extensions` row exists for that `run_id`.
- [x] **CTRL-RUN-031** [U]: `resume_from_budget_extension(run_id)` shall transition the run from `BLOCKED` to `EXECUTING` (reason `"budget extension authorized"`) when both `CTRL-RUN-030` preconditions are satisfied. No other function in this codebase calls `transition(run_id, "EXECUTING")` against a `BLOCKED` run — `resume_from_budget_extension` is this project's one call site for the new edge, by code review, not by a mechanical guarantee the state machine itself enforces (the edge is unconditional in `TRANSITIONS` once added, exactly like every other edge).
- [x] **CTRL-RUN-032** [U]: A run created via `create_run_from_candidate` shall have `parent_run_id` equal to `NULL`/`None` unless a future caller explicitly sets it (no current caller does) — unused extensibility stub (M4G.8), not yet read or enforced anywhere.
- [x] **CTRL-RUN-033** [U]: `update_assignment_budget(run_id, token_budget=N)` shall update only `assignment_token_budget`, leaving `assignment_cloud_budget_usd` unchanged; `update_assignment_budget(run_id, cloud_budget_usd=N)` shall update only `assignment_cloud_budget_usd`, leaving `assignment_token_budget` unchanged.

### Stale-authorization replay (independent review finding 4)

- [x] **CTRL-RUN-034**: see `docs/specs/ctrl-resource-guard.md`'s own `CTRL-RUN-034` entry under "`UsageTotals.cost_confirmed`" — `load_usage_totals`'s aggregation is specified there, alongside the accounting module it primarily serves.
- [x] **CTRL-RUN-035** [U]: `resume_from_budget_extension(run_id)` shall raise `InvalidTransitionError` when the only `budget_extensions` row(s) for `run_id` were recorded against a **prior, already-resolved** `BLOCKED` transition — i.e. `authorizes_block_rowid` does not match the `rowid` of the run's *current* most-recent transition into `BLOCKED` — even though such a row exists and is otherwise well-formed. It shall succeed when a `budget_extensions` row's `authorizes_block_rowid` does match the current most-recent `BLOCKED` transition's `rowid`. Anchored to `run_transitions.rowid`, not `created_at`, specifically because two `BLOCKED` transitions recorded within the same wall-clock second (routine under hermetic tests, possible live) must still be unambiguously ordered — a timestamp-based check was drafted first and found, before being used anywhere, to wrongly validate a same-second stale row; replaced before code shipped.

### Accounting-visibility-lag fix: pending reservations (independent review follow-up)

A live-verification-confirmed genuine enforcement gap, not merely a documented limitation: the real write-visibility lag between a Bifrost call returning and its log row becoming queryable meant a second dispatch, checked while the first's usage was still invisible, could be authorized against an artificially-low reconciled total. LLD: `docs/llds/ctrl-resource-guard.md`.

- [x] **CTRL-RUN-036** [C]: `count_usage_events(run_id)` shall return the number of `usage_events` rows for that `run_id` — `0`, never `None` or an error, when none exist.
- [x] **CTRL-RUN-037** [C]: `reserve_pending_usage(run_id, tokens)` shall, when no reservation is currently outstanding for `run_id` (`pending_reservation_tokens == 0`), set `pending_reservation_tokens = tokens`, `pending_reservation_set_at` to the current time, and `pending_reservation_usage_event_count` to the current `usage_events` row count for that run. When a reservation IS already outstanding, it shall **add** `tokens` to the existing `pending_reservation_tokens` rather than overwrite it, and shall leave `pending_reservation_set_at`/`pending_reservation_usage_event_count` at their original values — the snapshot taken at the first reservation in an accumulating sequence is never reset by a later addition.
- [x] **CTRL-RUN-038** [U]: `clear_pending_reservation(run_id)` shall reset `pending_reservation_tokens` to `0` and `pending_reservation_set_at` to `NULL` unconditionally.
- [x] **CTRL-RUN-039** [C]: `transition(run_id, to_state, expected_from_state=X)` shall apply the state change only if the run's *current* `state` column equals `X` at the moment of the `UPDATE` (an atomic compare-and-swap, not a separate SELECT-then-UPDATE), and shall raise `InvalidTransitionError` without writing a `run_transitions` row when it does not — including when another concurrent writer already changed the state between this caller's own precondition reads and its call to `transition`. Every existing call site that omits `expected_from_state` shall behave exactly as before (plain SELECT-then-UPDATE, no compare-and-swap) — this is new, opt-in behavior for `resume_from_budget_extension` specifically, not a change to any other of the 15+ existing callers. `_connect`'s `PRAGMA busy_timeout` ensures a genuinely concurrent OS-level writer sees this as a clean `InvalidTransitionError`, not a raw `sqlite3.OperationalError`.
