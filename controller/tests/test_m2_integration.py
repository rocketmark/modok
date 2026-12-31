"""End-to-end integration test for the M2 acceptance gate itself, not
just each M2 piece in isolation:

    "A synthetic deterministic change can be tested in an isolated
    fixture worktree. Disallowed paths, commands and network/credential
    accesses are denied. A failure or timeout is recorded without
    harming the base checkout. No model calls."

Ties M2.2 (read-only capabilities), M2.3 (worktree manager), and M2.4
(sandboxed runners) together against a real, disposable fixture
repository -- no mocking anywhere in this file.
"""

from __future__ import annotations

import subprocess

from modok_controller.capabilities.read_only import repo_identity
from modok_controller.capabilities.runners import run_approved_command
from modok_controller.sandbox import SandboxPolicy, run_sandboxed
from modok_controller.worktree import cleanup_worktree, create_worktree


def _run(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def _make_fixture_repo(tmp_path):
    repo = tmp_path / "fixture_repo"
    repo.mkdir()
    _run(repo, "init", "-q", "-b", "main")
    _run(repo, "config", "user.email", "t@t.com")
    _run(repo, "config", "user.name", "t")
    (repo / "add.py").write_text("def add(a, b):\n    return a + b\n")
    (repo / "test_add.py").write_text(
        "from add import add\n\ndef test_add():\n    assert add(2, 2) == 4\n"
    )
    _run(repo, "add", ".")
    _run(repo, "commit", "-q", "-m", "initial")
    return repo


def _status(repo):
    return subprocess.run(
        ["git", "-C", str(repo), "status", "--porcelain"], capture_output=True, text=True, check=True
    ).stdout


def _sha(repo):
    return subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()


def test_synthetic_deterministic_change_tested_in_isolated_worktree(tmp_path):
    """The gate's own first sentence, proven directly: create a worktree,
    make a deterministic change inside it, run an approved test command
    against it, and get a real pass result -- with the base checkout
    never touched."""
    repo = _make_fixture_repo(tmp_path)
    base_status_before = _status(repo)
    sha = _sha(repo)
    worktrees_root = tmp_path / "worktrees"
    db_path = tmp_path / "run_state.db"

    handle = create_worktree(repo, sha, "gate-run-1", worktrees_root=worktrees_root, path=db_path)
    try:
        # The synthetic deterministic change: fix a (hypothetically) broken
        # implementation inside the isolated worktree only.
        (handle.path / "add.py").write_text("def add(a, b):\n    return a + b  # fixed\n")

        identity = repo_identity(handle.path)
        assert identity.data["branch"] == "modok-run/gate-run-1"

        result = run_approved_command("pytest", handle.path)
        assert result.status == "ok"
        assert result.exit_code == 0

        # The base checkout was never touched by any of the above.
        assert _status(repo) == base_status_before == ""
        assert not (repo / "add.py").read_text().endswith("# fixed\n")
    finally:
        cleanup_worktree(handle, repo, worktrees_root=worktrees_root, path=db_path)


def test_disallowed_network_access_denied_inside_worktree_sandbox(tmp_path):
    """Gate's second sentence: network access is denied, inside a real
    worktree, not just in sandbox.py's own isolated tests."""
    repo = _make_fixture_repo(tmp_path)
    sha = _sha(repo)
    worktrees_root = tmp_path / "worktrees"
    db_path = tmp_path / "run_state.db"
    handle = create_worktree(repo, sha, "gate-run-2", worktrees_root=worktrees_root, path=db_path)

    try:
        policy = SandboxPolicy(
            command=("python3", "-c", "import socket; socket.create_connection(('8.8.8.8', 53), timeout=3)"),
            cwd=handle.path,
            deny_network=True,
        )
        result = run_sandboxed(policy)
        assert result.status == "error"
    finally:
        cleanup_worktree(handle, repo, worktrees_root=worktrees_root, path=db_path)


def test_failure_recorded_without_harming_base_checkout(tmp_path):
    """Gate's third sentence: a failing command is recorded as a failure
    (not an exception that crashes the caller), and the base checkout is
    unharmed afterward -- cleanup still succeeds normally."""
    repo = _make_fixture_repo(tmp_path)
    base_status_before = _status(repo)
    sha = _sha(repo)
    worktrees_root = tmp_path / "worktrees"
    db_path = tmp_path / "run_state.db"
    handle = create_worktree(repo, sha, "gate-run-3", worktrees_root=worktrees_root, path=db_path)

    try:
        # Break the implementation inside the worktree -- the test should fail.
        (handle.path / "add.py").write_text("def add(a, b):\n    return a - b  # deliberately broken\n")

        result = run_approved_command("pytest", handle.path)

        assert result.status == "error"
        assert result.exit_code != 0
    finally:
        cleanup_worktree(handle, repo, worktrees_root=worktrees_root, path=db_path)

    assert _status(repo) == base_status_before == ""


def test_timeout_recorded_without_harming_base_checkout(tmp_path):
    repo = _make_fixture_repo(tmp_path)
    base_status_before = _status(repo)
    sha = _sha(repo)
    worktrees_root = tmp_path / "worktrees"
    db_path = tmp_path / "run_state.db"
    handle = create_worktree(repo, sha, "gate-run-4", worktrees_root=worktrees_root, path=db_path)

    try:
        policy = SandboxPolicy(
            command=("python3", "-c", "import time; time.sleep(10)"),
            cwd=handle.path,
            timeout_seconds=0.5,
        )
        result = run_sandboxed(policy)
        assert result.status == "timeout"
    finally:
        cleanup_worktree(handle, repo, worktrees_root=worktrees_root, path=db_path)

    assert _status(repo) == base_status_before == ""
