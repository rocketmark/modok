# Controller: Orchestrator Specs

Specs for `modok_controller.orchestrator`.

LLD: `docs/llds/ctrl-orchestrator.md`

---

## Test Level Convention

- **[U]** — Unit test with mocked dependencies.

---

- [x] **CTRL-ORCH-001** [U]: `run_cycle` shall call `consume_once` before processing any candidates, and shall carry its `needs_reconciliation` flag into the returned `CycleResult`.
- [x] **CTRL-ORCH-002** [U]: For every row returned by `candidates_for_project`, `run_cycle` shall call `create_run_from_candidate` (idempotent) and then advance that run.
- [x] **CTRL-ORCH-003** [U]: A run already in a terminal state (`COMPLETED`, `REJECTED`, `FAILED`, `CANCELLED`, `BLOCKED`) shall not be advanced further by `run_cycle`.
- [x] **CTRL-ORCH-004** [U]: An authorized, non-blocked run shall reach `COMPLETED` within a single `run_cycle` call, having passed through `EXECUTING`, `VERIFYING`, and `REVIEW_READY` with no capability or worker call performed at any step.
- [x] **CTRL-ORCH-005** [U]: Calling `run_cycle` a second time, with the same candidates and the same `LiveIssueState`, shall not change the outcome of any run already in a terminal state, and shall not duplicate any `run_transitions` row for a transition already recorded. `CycleResult`'s lists report only runs that *changed* state during that specific call — a run already `COMPLETED` before the call started shall not reappear in `completed` on a subsequent call with nothing new to do.
- [x] **CTRL-ORCH-006** [U]: A run interrupted after reaching `AUTHORIZED` but before `EXECUTING` (simulating a crash) shall, on the next `run_cycle` call, resume from `AUTHORIZED` and reach `COMPLETED` — not be skipped, and not be re-authorized from `RECEIVED`.
- [x] **CTRL-ORCH-007** [U]: A rejected run (e.g. unauthorized actor) shall appear in `CycleResult.rejected`, not `completed`, and shall not be advanced further on a subsequent `run_cycle` call.
- [x] **CTRL-ORCH-008** [U]: When `live_state_fetch` raises for a given run, `run_cycle` shall catch it, leave that run's state unchanged, add it to `CycleResult.errored`, and continue processing every other candidate in the same cycle — a live-fetch failure for one run shall never abort the rest of the batch. Resolves `CTRL-GHAPI-008`.
- [x] **CTRL-ORCH-010** [U] (M4C): On `run_executing_step` returning `outcome="retry"`, `_advance_run` shall call `increment_retry_count` only when `StepResult.counts_as_repair_attempt` is `True`; when it is `False` (a context-retrieval retry, which `run_executing_step` has already recorded via its own independent counter — `CTRL-EXEC-015`), `_advance_run` shall transition the run to `RETRY_WAIT` without incrementing `retry_count`. *(Numbered CTRL-ORCH-010, not -009 — CTRL-ORCH-009 already names `docs/specs/ctrl-draft-pr.md`'s `REVIEW_READY`/draft-PR gate behavior; IDs are never reused across files.)*
- [x] **CTRL-ORCH-011** [U] (M4C): A run interrupted (simulating a crash/restart) after a context retrieval is recorded (`context_retrievals` row written, `context_retrieval_count` incremented, transitioned to `RETRY_WAIT`) but before the next `EXECUTING` attempt resumes shall, on the next `run_cycle` call, resume with that retrieval intact — neither duplicated (no second `context_retrievals` row for the same request) nor lost (the accumulated reference still appears in the next attempt's work packet).

---

## Cognitive resource governance (M4G)

LLD: `docs/llds/ctrl-resource-guard.md`.

- [x] **CTRL-ORCH-012** [U]: Before dispatching `run_executing_step_fn` for a run at `EXECUTING`, `_advance_run` shall call `acquire_lease(run_id, owner=<this process's identity>, ttl_seconds=LEASE_TTL_SECONDS)`; when it returns `False` (lease held by another run), `_advance_run` shall return without calling `run_executing_step_fn`, without transitioning the run, and without recording it in any of `CycleResult`'s `completed`/`blocked`/`rejected`/`errored` lists for that cycle — a lease miss is "nothing to do this cycle," not an error or a blocked outcome.
- [x] **CTRL-ORCH-013** [U]: `_advance_run` shall call `release_lease(run_id)` after `run_executing_step_fn` returns, including when it raises — the lease is released in a `finally` block, never left held past one `EXECUTING` dispatch attempt regardless of that attempt's outcome.
- [x] **CTRL-ORCH-014** [U]: When a run at `EXECUTING` already holds an unexpired lease acquired by a different owner (simulating a second, concurrent controller process), a call to `_advance_run` for that same `run_id` shall not call `run_executing_step_fn` and shall leave the run's state unchanged. **Precision, not overclaim:** this protects against a *second process* double-dispatching the same run — the real failure mode the lease mechanism exists for. It is not the mechanism by which total in-flight worker calls across *different* runs stays at one; that already holds trivially because `run_cycle`'s own `for` loop drives every candidate sequentially within one process, with no threading/async parallelism anywhere in this module (`docs/adr/0006`'s "single controller process, sequential execution through M7"). `CTRL-PROP-008`'s register entry is updated to state this precisely rather than implying the lease alone caps cross-run concurrency.
- [x] **CTRL-ORCH-015** [U]: `_advance_run`'s `EXECUTING`-entry and post-`VERIFYING` repair-attempt checks (previously two separate inline `retry_count >= MAX_REPAIR_ATTEMPTS` comparisons) shall be replaced by one call to `resource_guard.check_preflight_limits`, resolving the run's pinned `resource_profile` via `PolicyConfig.resolve_profile` — the resulting `BLOCKED`/`FAILED` outcomes and reasons are unchanged from pre-M4G behavior for every run whose profile matches today's hardcoded `MAX_REPAIR_ATTEMPTS` default.
