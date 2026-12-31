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
- [x] **CTRL-EXEC-007** [U]: `run_executing_step` shall return `outcome="blocked"` when the proposal's `completion_status` is `"needs_more_context"`, with `StepResult.reason` naming the requested path -- this milestone escalates rather than auto-retrying with expanded context (see LLD Open Questions).
- [x] **CTRL-EXEC-008** [U]: `run_executing_step` shall reuse (reset, not recreate) an already-existing worktree for the same `run_id`, and shall create one only when none exists yet.

## Orchestrator wiring (EXECUTING/VERIFYING/RETRY_WAIT)

- [x] **CTRL-EXEC-009** [U]: When `ProjectPolicy.local_repo_path` is `None`, `_advance_run` shall transition a run reaching `EXECUTING` directly to `BLOCKED` with a reason naming the missing configuration, without calling `run_executing_step`.
- [x] **CTRL-EXEC-010** [U]: On `run_executing_step`/`run_verifying_step` returning `outcome="retry"`, `_advance_run` shall increment the run's `retry_count` and transition to `RETRY_WAIT` when `retry_count` is below `MAX_REPAIR_ATTEMPTS`, and shall transition to `FAILED` instead when the count has already reached `MAX_REPAIR_ATTEMPTS`. `RETRY_WAIT` shall transition back to `EXECUTING` on the *next* `_advance_run` call, never within the same call that set it.
