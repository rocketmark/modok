# Controller: Worktree Manager Specs

Specs for `modok_controller.worktree`.

LLD: `docs/llds/ctrl-worktree.md`

---

## Test Level Convention

- **[U]** — Unit test, against real throwaway git repositories.

---

- [x] **CTRL-WT-001** [U]: `create_worktree` shall create the worktree at exactly `base_sha`, on a dedicated branch named `modok-run/<run_id>`.
- [x] **CTRL-WT-002** [U]: `create_worktree` shall raise `DirtyCheckoutError`, and create no worktree, when `repo_path`'s working tree has uncommitted changes.
- [x] **CTRL-WT-003** [U]: `create_worktree` shall leave the shared checkout's `git status --porcelain` output unchanged (byte-for-byte) after creating a worktree.
- [x] **CTRL-WT-004** [U]: `create_worktree` shall raise `ConcurrencyLimitError`, and create no worktree, when `max_concurrent` active worktrees already exist for this controller instance.
- [x] **CTRL-WT-005** [U]: `cleanup_worktree` shall raise `PathEscapeError` (propagated, not swallowed) when `handle.path` does not resolve within `worktrees_root`, and shall not attempt any `git worktree remove` in that case.
- [x] **CTRL-WT-006** [U]: `cleanup_worktree` shall remove the worktree directory and its registration from `active_worktrees`, freeing a concurrency slot for a subsequent `create_worktree` call.
- [x] **CTRL-WT-007** [U]: After `cleanup_worktree`, the shared checkout's `git worktree list` shall no longer include the cleaned-up path.
