"""Tests for modok_controller.worktree. Written before implementation
(Phase 5). Against real throwaway git repositories -- no mocking of git."""

from __future__ import annotations

import subprocess

import pytest

from modok_controller.path_safety import PathEscapeError
from modok_controller.worktree import (
    ConcurrencyLimitError,
    DirtyCheckoutError,
    cleanup_worktree,
    create_worktree,
)


def _run(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def _make_repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _run(repo, "init", "-q", "-b", "main")
    _run(repo, "config", "user.email", "t@t.com")
    _run(repo, "config", "user.name", "t")
    (repo / "a.txt").write_text("hello\n")
    _run(repo, "add", "a.txt")
    _run(repo, "commit", "-q", "-m", "initial")
    return repo


def _sha(repo):
    return subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()


def _status(repo):
    return subprocess.run(
        ["git", "-C", str(repo), "status", "--porcelain"], capture_output=True, text=True, check=True
    ).stdout


def _worktree_list(repo):
    return subprocess.run(
        ["git", "-C", str(repo), "worktree", "list"], capture_output=True, text=True, check=True
    ).stdout


# @spec CTRL-WT-001
def test_create_worktree_at_pinned_sha_and_dedicated_branch(tmp_path):
    repo = _make_repo(tmp_path)
    sha = _sha(repo)
    worktrees_root = tmp_path / "worktrees"
    db_path = tmp_path / "run_state.db"

    handle = create_worktree(
        repo, sha, "run-1", worktrees_root=worktrees_root, path=db_path
    )

    assert handle.base_sha == sha
    assert handle.branch == "modok-run/run-1"
    assert (handle.path / "a.txt").exists()


# @spec CTRL-WT-002
def test_dirty_checkout_raises_and_creates_nothing(tmp_path):
    repo = _make_repo(tmp_path)
    (repo / "a.txt").write_text("uncommitted change\n")
    sha = _sha(repo)
    worktrees_root = tmp_path / "worktrees"
    db_path = tmp_path / "run_state.db"

    with pytest.raises(DirtyCheckoutError):
        create_worktree(repo, sha, "run-1", worktrees_root=worktrees_root, path=db_path)

    assert not worktrees_root.exists() or list(worktrees_root.iterdir()) == []


# @spec CTRL-WT-003
def test_shared_checkout_status_unchanged_after_create(tmp_path):
    repo = _make_repo(tmp_path)
    sha = _sha(repo)
    before = _status(repo)
    worktrees_root = tmp_path / "worktrees"
    db_path = tmp_path / "run_state.db"

    create_worktree(repo, sha, "run-1", worktrees_root=worktrees_root, path=db_path)

    assert _status(repo) == before == ""


# @spec CTRL-WT-004
def test_concurrency_limit_raises_when_exceeded(tmp_path):
    repo = _make_repo(tmp_path)
    sha = _sha(repo)
    worktrees_root = tmp_path / "worktrees"
    db_path = tmp_path / "run_state.db"

    create_worktree(repo, sha, "run-1", worktrees_root=worktrees_root, max_concurrent=1, path=db_path)

    with pytest.raises(ConcurrencyLimitError):
        create_worktree(
            repo, sha, "run-2", worktrees_root=worktrees_root, max_concurrent=1, path=db_path
        )


# @spec CTRL-WT-005
def test_cleanup_rejects_path_outside_worktrees_root(tmp_path):
    repo = _make_repo(tmp_path)
    sha = _sha(repo)
    worktrees_root = tmp_path / "worktrees"
    db_path = tmp_path / "run_state.db"
    handle = create_worktree(repo, sha, "run-1", worktrees_root=worktrees_root, path=db_path)

    from modok_controller.worktree import WorktreeHandle

    forged = WorktreeHandle(
        run_id=handle.run_id, path=tmp_path / "somewhere_else", base_sha=sha, branch=handle.branch
    )
    with pytest.raises(PathEscapeError):
        cleanup_worktree(forged, repo, worktrees_root=worktrees_root, path=db_path)


# @spec CTRL-WT-006, CTRL-WT-007
def test_cleanup_removes_worktree_and_frees_slot(tmp_path):
    repo = _make_repo(tmp_path)
    sha = _sha(repo)
    worktrees_root = tmp_path / "worktrees"
    db_path = tmp_path / "run_state.db"
    handle = create_worktree(
        repo, sha, "run-1", worktrees_root=worktrees_root, max_concurrent=1, path=db_path
    )

    cleanup_worktree(handle, repo, worktrees_root=worktrees_root, path=db_path)

    assert str(handle.path) not in _worktree_list(repo)
    # Slot freed -- a new worktree can be created without hitting the limit.
    create_worktree(
        repo, sha, "run-2", worktrees_root=worktrees_root, max_concurrent=1, path=db_path
    )
