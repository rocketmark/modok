# Controller: Worktree Manager (M2.3)

*Execution Controller plane. `MODOK-Evolution-Plan.md` § M2.3: "pinned base SHA, dedicated branch/run directory, clean working tree checks, no access to shared checkout, bounded writes, path validation, cleanup, and concurrency limits."*

## Context

Every run that eventually gets to execute (M4+) needs an isolated place to do it. `git worktree` gives this natively — a separate working directory and index sharing the same object store, with no risk of the shared checkout's own working tree being touched by anything that happens inside the worktree. Verified directly against a real repository before writing any code: creating and removing a worktree leaves the shared checkout's `git status` exactly as it was.

## Module Layout

```
controller/src/modok_controller/worktree.py
    WorktreeHandle(run_id, path, base_sha, branch)
    WorktreeError, DirtyCheckoutError, ConcurrencyLimitError
    create_worktree(repo_path, base_sha, run_id, *, worktrees_root, max_concurrent=1, path=None) -> WorktreeHandle
    cleanup_worktree(handle, repo_path, *, worktrees_root, path=None) -> None
```

- **Pinned base SHA**: `git worktree add -b modok-run/<run_id> <worktrees_root>/<run_id> <base_sha>` — the worktree is created *at* that SHA, not at whatever `HEAD` happens to be.
- **Dedicated branch**: `modok-run/<run_id>`, namespaced so it can never collide with a repository's own branch names.
- **Clean working tree check**: `git status --porcelain` on `repo_path` must be empty before `create_worktree` proceeds — raises `DirtyCheckoutError` otherwise. Checked against the *shared* checkout, not the worktree-to-be (which doesn't exist yet).
- **Path validation**: `cleanup_worktree` resolves `handle.path` via `path_safety.resolve_within(worktrees_root, handle.path)` *before* ever calling `git worktree remove` — a handle is never trusted to already be a safe path just because it came from this module in the same process.
- **Concurrency limits**: a small table in the same `run_state.db` (`active_worktrees`), capped at `max_concurrent` (default `1`, matching ADR-0006's "one worker in flight" ethos through M7) — `create_worktree` raises `ConcurrencyLimitError` rather than silently queuing or blocking.

## Decisions & Alternatives

| Decision | Chosen | Alternatives Considered | Rationale |
|---|---|---|---|
| Isolation mechanism | `git worktree` | A full clone per run | A clone duplicates the entire object store per run — unnecessary disk cost on a single machine; `git worktree` shares objects and still gives a fully independent working directory and index. |
| Concurrency default | `1` | A higher default (e.g. `3`) | Matches the existing, already-agreed "one worker in flight" ceiling (ADR-0006) rather than inventing a new number before any real measurement exists. |
| Dirty-check target | The shared checkout (`repo_path`), not the worktree | Check the worktree itself after creation | By the time a worktree exists it's already isolated and dirty-by-design (it's where work happens); what matters is that the *shared* checkout wasn't disturbed to make room for it. |

## References

- `docs/llds/ctrl-path-safety.md`, `docs/llds/ctrl-capability.md`
- `docs/adr/0006-resource-governance.md`
- `docs/controller-property-register.md` — CTRL-PROP-012 (path containment), CTRL-PROP-015 (shared-checkout isolation)
