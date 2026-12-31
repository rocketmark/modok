"""Worktree manager (M2.3). git worktree gives isolated working
directories natively -- verified directly against a real repository
before writing this module that creating/removing a worktree leaves the
shared checkout's git status exactly as it was. See
docs/llds/ctrl-worktree.md.

@spec CTRL-WT-001 through CTRL-WT-007
"""

from __future__ import annotations

import sqlite3
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from modok_controller.path_safety import resolve_within

RUN_STATE_PATH = Path("~/.modok/controller/run_state.db").expanduser()
WORKTREES_ROOT = Path("~/.modok/controller/worktrees").expanduser()


class WorktreeError(Exception):
    pass


class DirtyCheckoutError(WorktreeError):
    pass


class ConcurrencyLimitError(WorktreeError):
    pass


@dataclass(frozen=True)
class WorktreeHandle:
    run_id: str
    path: Path
    base_sha: str
    branch: str


def _git(repo_path: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo_path), *args], capture_output=True, text=True)


def _connect(path: Path | None) -> sqlite3.Connection:
    db_path = path if path is not None else RUN_STATE_PATH
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS active_worktrees (
            run_id TEXT PRIMARY KEY,
            path TEXT NOT NULL,
            acquired_at TEXT NOT NULL
        )
        """
    )
    return conn


def _is_clean(repo_path: Path) -> bool:
    proc = _git(repo_path, "status", "--porcelain")
    return proc.stdout.strip() == ""


def create_worktree(
    repo_path: Path,
    base_sha: str,
    run_id: str,
    *,
    worktrees_root: Path | None = None,
    max_concurrent: int = 1,
    path: Path | None = None,
) -> WorktreeHandle:
    # @spec CTRL-WT-002
    if not _is_clean(repo_path):
        raise DirtyCheckoutError(f"{repo_path} has uncommitted changes; refusing to branch a worktree from it")

    root = worktrees_root if worktrees_root is not None else WORKTREES_ROOT

    conn = _connect(path)
    try:
        # @spec CTRL-WT-004
        active = conn.execute("SELECT COUNT(*) FROM active_worktrees").fetchone()[0]
        if active >= max_concurrent:
            raise ConcurrencyLimitError(
                f"{active} worktree(s) already active, at the limit of {max_concurrent}"
            )

        root.mkdir(parents=True, exist_ok=True)
        worktree_path = root / run_id
        branch = f"modok-run/{run_id}"

        # @spec CTRL-WT-001, CTRL-WT-003
        proc = _git(repo_path, "worktree", "add", "-b", branch, str(worktree_path), base_sha)
        if proc.returncode != 0:
            raise WorktreeError(f"git worktree add failed: {proc.stderr.strip()}")

        conn.execute(
            "INSERT INTO active_worktrees (run_id, path, acquired_at) VALUES (?, ?, ?)",
            (run_id, str(worktree_path), datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")),
        )
        conn.commit()
    finally:
        conn.close()

    return WorktreeHandle(run_id=run_id, path=worktree_path, base_sha=base_sha, branch=branch)


def worktree_exists(run_id: str, *, worktrees_root: Path | None = None) -> bool:
    """M4.4: lets a repair attempt reuse the same worktree instead of
    creating a new one each time -- create_worktree's own concurrency
    ceiling (CTRL-WT-004) would otherwise make a second attempt for the
    same run look like a second concurrent run."""
    root = worktrees_root if worktrees_root is not None else WORKTREES_ROOT
    return (root / run_id).exists()


def reset_worktree(handle: WorktreeHandle) -> None:
    """M4.4: discard any changes a previous (failed) repair attempt made
    and return the worktree to a clean checkout of handle.base_sha --
    reused across repair attempts rather than recreating the worktree."""
    _git(handle.path, "reset", "--hard", handle.base_sha)
    _git(handle.path, "clean", "-fd")


def worktree_handle_for(run_id: str, base_sha: str, *, worktrees_root: Path | None = None) -> WorktreeHandle:
    """Deterministically reconstructs the WorktreeHandle for an
    already-created worktree -- the path is always worktrees_root/run_id,
    so nothing beyond run_id needs to be persisted across orchestrator
    calls to resume working with it."""
    root = worktrees_root if worktrees_root is not None else WORKTREES_ROOT
    return WorktreeHandle(
        run_id=run_id, path=root / run_id, base_sha=base_sha, branch=f"modok-run/{run_id}"
    )


def cleanup_worktree(
    handle: WorktreeHandle,
    repo_path: Path,
    *,
    worktrees_root: Path | None = None,
    path: Path | None = None,
) -> None:
    # @spec CTRL-WT-005 -- raises PathEscapeError, propagated, before any removal
    root = worktrees_root if worktrees_root is not None else WORKTREES_ROOT
    resolve_within(root, handle.path)

    # @spec CTRL-WT-006, CTRL-WT-007
    proc = _git(repo_path, "worktree", "remove", "--force", str(handle.path))
    if proc.returncode != 0:
        raise WorktreeError(f"git worktree remove failed: {proc.stderr.strip()}")

    conn = _connect(path)
    try:
        conn.execute("DELETE FROM active_worktrees WHERE run_id = ?", (handle.run_id,))
        conn.commit()
    finally:
        conn.close()
