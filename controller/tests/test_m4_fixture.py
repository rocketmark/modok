"""M4 end-to-end fixture: a real git repo, a real worktree, a real
git-apply, and a real sandboxed pytest run -- proving run_executing_step
+ run_verifying_step's actual integration with M2's worktree/sandbox
machinery, not just their own internal branching (already covered by
test_execution.py's fully-faked unit tests).

Only the diagnostic-plane boundary (compile_context) and the model call
(invoke_worker) are faked here -- those each have their own dedicated
coverage (test_context_compiler.py, test_llm_gateway_real_omlx.py).
"""

from __future__ import annotations

import functools
import json
import subprocess

import pytest

from modok_controller.context_compiler import CompiledContext, ContextReference
from modok_controller.execution import run_executing_step, run_verifying_step
from modok_controller.worker_adapter import WorkerInvocation
from modok_controller.worktree import cleanup_worktree, create_worktree, worktree_handle_for


def _run(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


@pytest.fixture
def widget_repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _run(repo, "init", "-q", "-b", "main")
    _run(repo, "config", "user.email", "t@t.com")
    _run(repo, "config", "user.name", "t")
    (repo / "widget.py").write_text(
        "def validate(value):\n"
        "    return value\n"
    )
    (repo / "test_widget.py").write_text(
        "import widget\n\n"
        "def test_validate_rejects_empty():\n"
        "    try:\n"
        "        widget.validate('')\n"
        "        assert False, 'expected ValueError'\n"
        "    except ValueError:\n"
        "        pass\n"
    )
    _run(repo, "add", ".")
    _run(repo, "commit", "-q", "-m", "widget feature, missing validation")
    return repo


def _head_sha(repo) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True
    ).stdout.strip()


CORRECT_DIFF = (
    "--- a/widget.py\n"
    "+++ b/widget.py\n"
    "@@ -1,2 +1,4 @@\n"
    " def validate(value):\n"
    "+    if not value:\n"
    "+        raise ValueError('empty input')\n"
    "     return value\n"
)

BROKEN_DIFF = (
    "--- a/widget.py\n"
    "+++ b/widget.py\n"
    "@@ -1,2 +1,2 @@\n"
    " def validate(value):\n"
    "-    return value\n"
    "+    return value  # no fix at all\n"
)


def _run_row(run_id, pinned_sha):
    return {
        "run_id": run_id,
        "project_slug": "widget-project",
        "ticket_id": "9001",
        "pinned_content_hash": pinned_sha,
        "retry_count": 0,
    }


def _compiled(pinned_sha):
    return CompiledContext(
        project_slug="widget-project",
        ticket_id="9001",
        pinned_commit=pinned_sha,
        affected_features=("widget",),
        references=(
            ContextReference(kind="code", path="widget.py", status="resolved", excerpt="def validate(value):\n    return value\n"),
            ContextReference(kind="test", path="test_widget.py", status="resolved", excerpt="..."),
        ),
        issue_summary="validate() must reject empty input",
    )


def _worker_response(pinned_sha, diff):
    return WorkerInvocation(
        raw_content=json.dumps(
            {
                "base_revision": pinned_sha,
                "completion_status": "complete",
                "diff": diff,
                "explanation": "added empty-input check",
            }
        ),
        model="fake", backend_name="fake", finish_reason="stop", usage={},
    )


# @spec CTRL-EXEC-001, CTRL-APPLY-005, CTRL-EXEC-003
def test_correct_patch_applies_and_passes_real_sandboxed_tests(widget_repo, tmp_path):
    sha = _head_sha(widget_repo)
    run = _run_row("fixture-run-1", sha)
    db_path = tmp_path / "run_state.db"
    worktrees_root = tmp_path / "worktrees"
    create_fn = functools.partial(create_worktree, worktrees_root=worktrees_root, path=db_path)
    handle_for_fn = functools.partial(worktree_handle_for, worktrees_root=worktrees_root)

    exec_result = run_executing_step(
        run,
        widget_repo,
        compile_context_fn=lambda *a, **k: _compiled(sha),
        invoke_worker_fn=lambda packet, **_kw: _worker_response(sha, CORRECT_DIFF),
        worktree_exists_fn=lambda run_id: False,
        create_worktree_fn=create_fn,
        save_work_packet_fn=lambda *a, **k: None,
        db_path=db_path,
    )
    assert exec_result.outcome == "advance"
    assert exec_result.changed_paths == ("widget.py",)

    try:
        verify_result = run_verifying_step(run, worktree_handle_for_fn=handle_for_fn)
        assert verify_result.outcome == "advance", verify_result.reason
    finally:
        cleanup_worktree(handle_for_fn(run["run_id"], sha), widget_repo, worktrees_root=worktrees_root, path=db_path)


# @spec CTRL-EXEC-004
def test_broken_patch_applies_but_fails_real_tests_producing_retry_not_unverified_success(widget_repo, tmp_path):
    sha = _head_sha(widget_repo)
    run = _run_row("fixture-run-2", sha)
    db_path = tmp_path / "run_state.db"
    worktrees_root = tmp_path / "worktrees"
    create_fn = functools.partial(create_worktree, worktrees_root=worktrees_root, path=db_path)
    handle_for_fn = functools.partial(worktree_handle_for, worktrees_root=worktrees_root)

    exec_result = run_executing_step(
        run,
        widget_repo,
        compile_context_fn=lambda *a, **k: _compiled(sha),
        invoke_worker_fn=lambda packet, **_kw: _worker_response(sha, BROKEN_DIFF),
        worktree_exists_fn=lambda run_id: False,
        create_worktree_fn=create_fn,
        save_work_packet_fn=lambda *a, **k: None,
        db_path=db_path,
    )
    assert exec_result.outcome == "advance"  # patch applied cleanly...

    try:
        verify_result = run_verifying_step(run, worktree_handle_for_fn=handle_for_fn)
        assert verify_result.outcome == "retry"  # ...but did not actually fix the bug
    finally:
        cleanup_worktree(handle_for_fn(run["run_id"], sha), widget_repo, worktrees_root=worktrees_root, path=db_path)
