# Controller: Execution & Verification Specs

Specs for `modok_controller.execution`, `modok_controller.capabilities.patch_apply`, and the `orchestrator.py`/`run_ledger.py` additions they rely on (M4.4).

LLD: `docs/llds/ctrl-execution.md`

---

## Test Level Convention

- **[U]** — Unit test, with capability/worktree functions injected as fakes (same DI convention as `ctrl-orchestrator.md`).
- **[G]** — Git-backed, against a real throwaway repository (`apply_patch` only).

---

## apply_patch capability

- [x] **CTRL-APPLY-001** [G]: `apply_patch(worktree_path, diff_text, allowed_paths)` shall extract every path touched by `diff_text` (from its `---`/`+++` headers, excluding `/dev/null`) and return `status="error"` without writing anything when any touched path is not in `allowed_paths`.
- [x] **CTRL-APPLY-002** [G]: On a rejected diff (disallowed path), `apply_patch` shall leave the worktree's files byte-for-byte unchanged.
- [x] **CTRL-APPLY-003** [G]: `apply_patch` shall raise/propagate no `PathEscapeError` silently; a touched path that resolves outside `worktree_path` shall return `status="error"`, not write anything, and not raise an uncaught exception.
- [x] **CTRL-APPLY-004** [G]: `apply_patch` shall run `git apply --check` before applying, and shall return `status="error"` (leaving the worktree unchanged) when the check fails, rather than attempting a partial apply.
- [x] **CTRL-APPLY-005** [G]: On a valid diff touching only allowed paths, `apply_patch` shall apply it via `git apply` and return `status="ok"` with `data["changed_paths"]` listing every touched path, including new-file creation (`--- /dev/null`).

## Execution step (EXECUTING)

- [x] **CTRL-EXEC-001** [U]: `run_executing_step` shall compile context, pack a `WorkPacket`, invoke the worker, and (on a `"complete"` proposal) apply the resulting patch, returning a `StepResult` whose `outcome` is one of `"advance"`, `"retry"`, `"blocked"`, `"failed"` -- never raising for a model, validation, or apply failure.
- [x] **CTRL-EXEC-002** [U]: `run_executing_step` shall derive the work packet's `allowed_paths` from exactly the `compile_context` references whose `kind` is `"code"` or `"test"` and whose `status` is `"resolved"`, and shall return `outcome="blocked"` without invoking the worker when that set is empty.
- [x] **CTRL-EXEC-003** [U]: `run_verifying_step` shall run the project's verification command (`pytest`, via `run_approved_command`) against the worktree an `EXECUTING` step already applied a patch into, returning `outcome="advance"` when it exits `0` and `outcome="retry"` otherwise.
- [x] **CTRL-EXEC-004** [U]: `run_executing_step` shall return `outcome="retry"` (not `"blocked"` or `"failed"`) when the proposal's `diff` fails to apply (`apply_patch` returns `status="error"`).
- [x] **CTRL-EXEC-005** [U]: `run_executing_step` shall return `outcome="retry"` when the model's response cannot be parsed into a valid `PatchProposal` (`PatchProposalError`).
- [x] **CTRL-EXEC-006** [U]: `run_executing_step` shall return `outcome="blocked"` when the proposal's `completion_status` is `"blocked"`, with `StepResult.reason` including the model's explanation.
- [x] **CTRL-EXEC-007** [U]: `run_executing_step` shall return `outcome="blocked"` when the proposal's `completion_status` is `"needs_more_context"` and the run's `context_retrieval_count` already equals or exceeds the profile's `max_context_retrievals`, with `StepResult.reason` naming the requested reference and the exhausted bound. *(Revised M4C: previously blocked unconditionally on any `needs_more_context` response — see `docs/specs/ctrl-context-retrieval.md` `CTRL-RETR-*` for the honored-request case, below this bound. Revised M4G: `_handle_needs_more_context` now delegates this check, plus the new repeated-identical-retrieval check, to `resource_guard.check_retrieval_limits` rather than a bare module-constant comparison — see `docs/specs/ctrl-resource-guard.md` `CTRL-BUDGET-006`/`007`. The module constant `MAX_CONTEXT_RETRIEVALS` remains as `ResourceProfile`'s own default value, unchanged for any run using the default profile.)*
- [x] **CTRL-EXEC-008** [U]: `run_executing_step` shall reuse (reset, not recreate) an already-existing worktree for the same `run_id`, and shall create one only when none exists yet.

## Bounded iterative context retrieval (M4C)

See `docs/specs/ctrl-context-retrieval.md` (`CTRL-RETR-*`) for `resolve_retrieval_request`'s own dispatch/rejection behavior. These specs cover `run_executing_step`'s integration of it.

- [x] **CTRL-EXEC-012**: The run's wall-clock execution budget (`max_execution_wallclock_seconds`) shall be enforced before any capability or worker call is made for that attempt, with no model/repair/retrieval call ever dispatched once it is exceeded. *(Relocated M4G, not merely revised: previously `run_executing_step` itself checked `run["execution_started_at"]` against a bare module constant, before compiling context. `_advance_run` now enforces this instead, via `resource_guard.check_preflight_limits` — see `CTRL-ORCH-015`, `docs/specs/ctrl-resource-guard.md` `CTRL-BUDGET-002` — called before `run_executing_step_fn` is even invoked; `run_executing_step` itself no longer contains a wall-clock check. The requirement this ID names is unchanged; only which function satisfies it moved.)*
- [x] **CTRL-EXEC-013** [U]: `run_executing_step` shall append every previously-recorded `context_retrievals` row for this `run_id` with `outcome="resolved"` to `compiled.references`, re-resolved fresh via `resolve_retrieval_request` (never from stored content), in ascending `id` order, strictly after the references `compile_context` itself produced -- the original references' order and content shall be unchanged by this step (prefix-cache-friendly construction).
- [x] **CTRL-EXEC-014** [U]: `run_executing_step` shall catch `WorkPacketTooLargeError` raised while packing the work packet and return `StepResult(outcome="blocked", ...)` naming the context-size bound, rather than letting it propagate.
- [x] **CTRL-EXEC-015** [U]: When `completion_status="needs_more_context"` and `context_retrieval_count < MAX_CONTEXT_RETRIEVALS`, `run_executing_step` shall call `resolve_retrieval_request`, record the outcome via `record_context_retrieval`, increment `context_retrieval_count`, and return `StepResult(outcome="retry", counts_as_repair_attempt=False, ...)` -- never `outcome="blocked"` in this branch, and never incrementing `retry_count` itself.
- [x] **CTRL-EXEC-016** [U]: When the reference `resolve_retrieval_request` resolves for a `needs_more_context` request already appears among `compiled.references` (including one already recorded for this run in a prior attempt), `run_executing_step` shall record that retrieval's outcome as `"duplicate"` and still increment `context_retrieval_count` -- a repeated identical request shall never be a free, uncounted retry.
- [x] **CTRL-EXEC-017** [U]: `run_executing_step` shall compute `allowed_paths` (`CTRL-EXEC-002`) from `compile_context`'s own references only, before any retrieved reference is appended — a path resolved solely through `needs_more_context` retrieval shall never appear in `allowed_paths`, regardless of how many times it was requested or how many attempts accumulate.

## Orchestrator wiring (EXECUTING/VERIFYING/RETRY_WAIT)

- [x] **CTRL-EXEC-009** [U]: When `ProjectPolicy.local_repo_path` is `None`, `_advance_run` shall transition a run reaching `EXECUTING` directly to `BLOCKED` with a reason naming the missing configuration, without calling `run_executing_step`.
- [x] **CTRL-EXEC-010** [U]: On `run_executing_step`/`run_verifying_step` returning `outcome="retry"`, `_advance_run` shall increment the run's `retry_count` and transition to `RETRY_WAIT` when `retry_count` is below the run's repair-attempt bound, and shall transition to `FAILED` instead when the count has already reached that bound. `RETRY_WAIT` shall transition back to `EXECUTING` on the *next* `_advance_run` call, never within the same call that set it. *(Narrowed M4C: this applies when `StepResult.counts_as_repair_attempt` is `True` -- see `CTRL-ORCH-010`. Revised M4G: the bound is the run's pinned `ResourceProfile.max_repair_attempts`, checked via `resource_guard.check_preflight_limits` -- see `CTRL-ORCH-015`, `docs/specs/ctrl-resource-guard.md` `CTRL-BUDGET-001`. `MAX_REPAIR_ATTEMPTS` remains `ResourceProfile`'s own default value.)*
