"""The overall M4 acceptance gate, proven end to end with the real model
in the loop -- not just each piece in isolation.

> A human-approved small fixture issue is completed through oMLX,
> verified, reported, and turned into a draft PR without manual prompt
> assembly. If the model fails, the controller produces a
> well-characterized blocked result rather than an unverified change.

Every other M4 test either fakes the worker call (test_execution.py,
test_worker_adapter.py, test_m4_fixture.py -- deliberately, for CI
speed/determinism) or calls run_executing_step/run_verifying_step
directly, bypassing the orchestrator's own state-machine wiring
(test_benchmark.py/test_benchmark_real_omlx.py). This test is the one
place that drives the real Run Ledger state machine
(RECEIVED -> AUTHORIZED -> EXECUTING -> VERIFYING -> REVIEW_READY ->
COMPLETED) with a real, unmocked model call inside it, proving the
wiring itself -- not just the pieces -- works with oMLX actually in the
loop. Only the diagnostic-plane boundary (compile_context, which would
otherwise need a real enrolled project and ticket) and GitHub (which
must never be touched for real, per #45) are faked; both have their own
dedicated real/fake coverage elsewhere.
"""

from __future__ import annotations

import functools
import subprocess

import pytest

from modok_controller import draft_pr as draft_pr_module
from modok_controller.context_compiler import CompiledContext, ContextReference
from modok_controller.execution import build_task_result, run_executing_step, run_verifying_step
from modok_controller.orchestrator import _advance_run
from modok_controller.policy import ActorType, ProjectPolicy
from modok_controller.run_ledger import LiveIssueState, authorize, create_run_from_candidate, get_run
from modok_controller.worktree import (
    cleanup_worktree,
    create_worktree,
    reset_worktree,
    worktree_exists,
    worktree_handle_for,
)

_WIDGET_PY = "def validate(value):\n    return value\n"
_TEST_WIDGET_PY = (
    "import widget\n\n"
    "def test_validate_rejects_empty():\n"
    "    try:\n"
    "        widget.validate('')\n"
    "        assert False, 'expected ValueError'\n"
    "    except ValueError:\n"
    "        pass\n"
)


def _run_git(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


@pytest.fixture
def widget_repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _run_git(repo, "init", "-q", "-b", "main")
    _run_git(repo, "config", "user.email", "t@t.com")
    _run_git(repo, "config", "user.name", "t")
    (repo / "widget.py").write_text(_WIDGET_PY)
    (repo / "test_widget.py").write_text(_TEST_WIDGET_PY)
    _run_git(repo, "add", ".")
    _run_git(repo, "commit", "-q", "-m", "widget feature, missing validation")
    return repo


def _head_sha(repo) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True
    ).stdout.strip()


class _FakeGitHubPrApi:
    """Never touches real GitHub -- #45 stays the only path to that."""

    def __init__(self):
        self.created = []

    def list_pull_requests(self, repo, head_branch):
        return []

    def create_pull_request(self, repo, head_branch, base_branch, title, body, *, draft):
        self.created.append({"repo": repo, "title": title, "body": body, "draft": draft})
        return "https://example.invalid/pr/1"


def test_real_model_gate_end_to_end(widget_repo, tmp_path, monkeypatch):
    sha = _head_sha(widget_repo)

    def fake_compile_context(project_slug, ticket_id, repo_path):
        return CompiledContext(
            project_slug=project_slug,
            ticket_id=ticket_id,
            pinned_commit=sha,
            affected_features=("widget",),
            references=(
                ContextReference(kind="code", path="widget.py", status="resolved", excerpt=_WIDGET_PY),
                ContextReference(kind="test", path="test_widget.py", status="resolved", excerpt=_TEST_WIDGET_PY),
            ),
            issue_summary="validate() must reject empty input",
        )

    db_path = tmp_path / "run_state.db"
    policy = ProjectPolicy(
        project_slug="widget-project",
        repo="example/widget-project",
        approved_operators=frozenset(("alice",)),
        local_repo_path=widget_repo,
    )

    run_id = create_run_from_candidate(
        admission_key="gate-test-1",
        project_slug="widget-project",
        repo=policy.repo,
        ticket_id="9001",
        pinned_content_hash="content-hash-1",
        issue_author="alice",
        path=db_path,
    )

    def live_state(run):
        return LiveIssueState(
            actor_login="alice", actor_type=ActorType.HUMAN,
            content_hash=run["pinned_content_hash"], label_present=True,
        )

    authorize(run_id, policy, live_state(get_run(run_id, path=db_path)), path=db_path)
    assert get_run(run_id, path=db_path)["state"] == "AUTHORIZED"

    fake_github_api = _FakeGitHubPrApi()
    monkeypatch.setattr(draft_pr_module, "PRODUCTION_EXECUTION_ENABLED", True)

    # Worktrees must live under a tmp_path-scoped root, not the real
    # ~/.modok/controller/worktrees -- the same test-isolation mistake
    # caught and fixed in test_m4_fixture.py earlier this milestone.
    worktrees_root = tmp_path / "worktrees"
    handle_for = functools.partial(worktree_handle_for, worktrees_root=worktrees_root)
    real_executing_step = functools.partial(
        run_executing_step,
        compile_context_fn=fake_compile_context,
        create_worktree_fn=functools.partial(create_worktree, worktrees_root=worktrees_root),
        worktree_exists_fn=lambda rid: worktree_exists(rid, worktrees_root=worktrees_root),
        reset_worktree_fn=reset_worktree,
        worktree_handle_for_fn=handle_for,
    )
    real_verifying_step = functools.partial(run_verifying_step, worktree_handle_for_fn=handle_for)
    real_build_task_result = functools.partial(build_task_result, worktree_handle_for_fn=handle_for)

    try:
        # Enough calls to either reach COMPLETED in one real pass, or
        # exhaust MAX_REPAIR_ATTEMPTS worth of RETRY_WAIT<->EXECUTING
        # cycles if every attempt fails (e.g. the worker call itself
        # fails -- see the skip check below).
        for _ in range(10):
            state = get_run(run_id, path=db_path)["state"]
            if state in ("COMPLETED", "FAILED", "BLOCKED"):
                break
            _advance_run(
                run_id, policy, live_state, db_path,
                run_executing_step_fn=real_executing_step,
                run_verifying_step_fn=real_verifying_step,
                build_task_result_fn=real_build_task_result,
                github_api_fn=lambda: fake_github_api,
            )

        final = get_run(run_id, path=db_path)

        # run_executing_step's one "the worker call itself never
        # succeeded" failure mode is always prefixed exactly this way
        # (see execution.py) -- e.g. the modok CLI isn't installed at
        # all, as in a CI environment that only installs controller/.
        # Every other failure means the worker genuinely ran, so a real
        # environment is in place and a non-COMPLETED result there is a
        # real failure, not a skip. The specific reason lands in
        # run_transitions (fail_run's own blocked_reason is a fixed,
        # generic string, not the underlying StepResult.reason).
        import sqlite3

        conn = sqlite3.connect(str(db_path))
        reasons = [
            r[0]
            for r in conn.execute(
                "SELECT reason FROM run_transitions WHERE run_id = ? AND reason IS NOT NULL", (run_id,)
            ).fetchall()
        ]
        conn.close()
        if final["state"] in ("FAILED", "BLOCKED") and any("worker call failed" in r for r in reasons):
            pytest.skip(f"worker backend unreachable: {next(r for r in reasons if 'worker call failed' in r)}")

        assert final["state"] == "COMPLETED", f"got {final['state']}: {final.get('blocked_reason')}"
        assert len(fake_github_api.created) == 1
        assert fake_github_api.created[0]["draft"] is True
        assert "#9001" in fake_github_api.created[0]["body"]
    finally:
        if worktree_exists(run_id, worktrees_root=worktrees_root):
            cleanup_worktree(handle_for(run_id, sha), widget_repo, worktrees_root=worktrees_root, path=db_path)
