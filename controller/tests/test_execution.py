"""Tests for modok_controller.execution (M4.4). Each test cites its EARS
spec via @spec. Uses injected fakes throughout -- apply_patch/worktree's
own real-git behavior is covered separately in test_patch_apply.py and
test_worktree.py."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from modok_controller.capability import CapabilityResult
from modok_controller.context_compiler import CompiledContext, ContextReference
from modok_controller.execution import run_executing_step, run_verifying_step
from modok_controller.worker_adapter import WorkerInvocation
from modok_controller.worktree import WorktreeHandle


def _run(run_id="run-1", project_slug="stagehand", ticket_id="1001", pinned="abc123", retry_count=0):
    return {
        "run_id": run_id,
        "project_slug": project_slug,
        "ticket_id": ticket_id,
        "pinned_content_hash": pinned,
        "retry_count": retry_count,
    }


def _compiled(references=(), issue_summary="Fix widget"):
    return CompiledContext(
        project_slug="stagehand",
        ticket_id="1001",
        pinned_commit="abc123",
        affected_features=("widget",),
        references=tuple(references),
        issue_summary=issue_summary,
    )


VALID_DIFF = "--- a/widget.py\n+++ b/widget.py\n@@ -1 +1 @@\n-x\n+y\n"


def _worker_invocation(content):
    return WorkerInvocation(
        raw_content=content, model="Qwen3.8-27B-4bit", backend_name="local-mlx-qwen",
        finish_reason="stop", usage={},
    )


def _handle(run_id="run-1"):
    return WorktreeHandle(run_id=run_id, path=Path("/tmp/wt"), base_sha="abc123", branch="modok-run/run-1")


def _model_response(pinned_commit, **fields):
    base = {"base_revision": pinned_commit, "completion_status": "complete", "diff": "", "explanation": ""}
    base.update(fields)
    return json.dumps(base)


# @spec CTRL-EXEC-002
def test_run_executing_step_blocks_when_no_allowed_paths_resolved():
    result = run_executing_step(
        _run(),
        Path("/repo"),
        compile_context_fn=lambda *a, **k: _compiled(references=()),
        invoke_worker_fn=lambda *a, **k: (_ for _ in ()).throw(AssertionError("should not be called")),
        worktree_exists_fn=lambda run_id: False,
        create_worktree_fn=lambda *a, **k: _handle(),
    )
    assert result.outcome == "blocked"
    assert "no modifiable files" in result.reason


# @spec CTRL-EXEC-001, CTRL-EXEC-004
def test_run_executing_step_applies_valid_complete_patch():
    ref = ContextReference(kind="code", path="widget.py", status="resolved", excerpt="x")
    captured = {}

    def fake_apply(path, diff, allowed_paths):
        captured["diff"] = diff
        captured["allowed_paths"] = allowed_paths
        return CapabilityResult(capability_name="apply_patch", status="ok", data={"changed_paths": ["widget.py"]})

    result = run_executing_step(
        _run(),
        Path("/repo"),
        compile_context_fn=lambda *a, **k: _compiled(references=(ref,)),
        invoke_worker_fn=lambda packet, **_kw: _worker_invocation(
            _model_response(packet.pinned_commit, diff=VALID_DIFF, explanation="done")
        ),
        apply_patch_fn=fake_apply,
        worktree_exists_fn=lambda run_id: False,
        create_worktree_fn=lambda *a, **k: _handle(),
        save_work_packet_fn=lambda *a, **k: None,
    )

    assert result.outcome == "advance"
    assert result.changed_paths == ("widget.py",)
    assert captured["diff"] == VALID_DIFF


# @spec CTRL-EXEC-005
def test_run_executing_step_retries_on_invalid_model_response():
    ref = ContextReference(kind="code", path="widget.py", status="resolved", excerpt="x")

    result = run_executing_step(
        _run(),
        Path("/repo"),
        compile_context_fn=lambda *a, **k: _compiled(references=(ref,)),
        invoke_worker_fn=lambda packet, **_kw: _worker_invocation("not json at all"),
        worktree_exists_fn=lambda run_id: False,
        create_worktree_fn=lambda *a, **k: _handle(),
        save_work_packet_fn=lambda *a, **k: None,
    )

    assert result.outcome == "retry"
    assert "invalid" in result.reason


# @spec CTRL-EXEC-006
def test_run_executing_step_blocks_when_model_reports_blocked():
    ref = ContextReference(kind="code", path="widget.py", status="resolved", excerpt="x")

    result = run_executing_step(
        _run(),
        Path("/repo"),
        compile_context_fn=lambda *a, **k: _compiled(references=(ref,)),
        invoke_worker_fn=lambda packet, **_kw: _worker_invocation(
            _model_response(packet.pinned_commit, completion_status="blocked", explanation="ambiguous task")
        ),
        worktree_exists_fn=lambda run_id: False,
        create_worktree_fn=lambda *a, **k: _handle(),
        save_work_packet_fn=lambda *a, **k: None,
    )

    assert result.outcome == "blocked"
    assert "ambiguous task" in result.reason


# @spec CTRL-EXEC-007
def test_run_executing_step_blocks_on_needs_more_context():
    ref = ContextReference(kind="code", path="widget.py", status="resolved", excerpt="x")

    result = run_executing_step(
        _run(),
        Path("/repo"),
        compile_context_fn=lambda *a, **k: _compiled(references=(ref,)),
        invoke_worker_fn=lambda packet, **_kw: _worker_invocation(
            _model_response(
                packet.pinned_commit,
                completion_status="needs_more_context",
                requested_path="helper.py",
                explanation="need helper.py",
            )
        ),
        worktree_exists_fn=lambda run_id: False,
        create_worktree_fn=lambda *a, **k: _handle(),
        save_work_packet_fn=lambda *a, **k: None,
    )

    assert result.outcome == "blocked"
    assert "helper.py" in result.reason


# @spec CTRL-EXEC-004
def test_run_executing_step_retries_when_apply_fails():
    ref = ContextReference(kind="code", path="widget.py", status="resolved", excerpt="x")

    result = run_executing_step(
        _run(),
        Path("/repo"),
        compile_context_fn=lambda *a, **k: _compiled(references=(ref,)),
        invoke_worker_fn=lambda packet, **_kw: _worker_invocation(
            _model_response(packet.pinned_commit, diff=VALID_DIFF, explanation="done")
        ),
        apply_patch_fn=lambda *a, **k: CapabilityResult(
            capability_name="apply_patch", status="error", error_message="does not apply"
        ),
        worktree_exists_fn=lambda run_id: False,
        create_worktree_fn=lambda *a, **k: _handle(),
        save_work_packet_fn=lambda *a, **k: None,
    )

    assert result.outcome == "retry"
    assert "does not apply" in result.reason


# @spec CTRL-EXEC-008
def test_run_executing_step_reuses_and_resets_existing_worktree():
    ref = ContextReference(kind="code", path="widget.py", status="resolved", excerpt="x")
    calls = {"reset": 0, "create": 0}

    run_executing_step(
        _run(),
        Path("/repo"),
        compile_context_fn=lambda *a, **k: _compiled(references=(ref,)),
        invoke_worker_fn=lambda packet, **_kw: _worker_invocation(
            _model_response(packet.pinned_commit, completion_status="blocked", explanation="x")
        ),
        worktree_exists_fn=lambda run_id: True,
        reset_worktree_fn=lambda handle: calls.__setitem__("reset", calls["reset"] + 1),
        create_worktree_fn=lambda *a, **k: calls.__setitem__("create", calls["create"] + 1) or _handle(),
        save_work_packet_fn=lambda *a, **k: None,
    )

    assert calls["reset"] == 1
    assert calls["create"] == 0


# @spec CTRL-EXEC-003
def test_run_verifying_step_passes_when_tests_pass():
    result = run_verifying_step(
        _run(),
        run_tests_fn=lambda cwd: CapabilityResult(capability_name="run_approved_command", status="ok", exit_code=0),
        worktree_handle_for_fn=lambda run_id, base_sha: _handle(run_id),
    )
    assert result.outcome == "advance"


# @spec CTRL-EXEC-003
def test_run_verifying_step_retries_when_tests_fail():
    result = run_verifying_step(
        _run(),
        run_tests_fn=lambda cwd: CapabilityResult(
            capability_name="run_approved_command", status="ok", exit_code=1, stderr_excerpt="AssertionError"
        ),
        worktree_handle_for_fn=lambda run_id, base_sha: _handle(run_id),
    )
    assert result.outcome == "retry"
    assert "AssertionError" in result.reason


# @spec CTRL-EXEC-009
def test_run_executing_step_retries_when_worker_call_itself_raises():
    """The worker call can fail before producing any response at all
    (unreachable backend, modok CLI not installed/runnable, timeout) --
    this must be a bounded retry, like an invalid response, never an
    uncaught exception propagating through _advance_run/run_cycle."""
    ref = ContextReference(kind="code", path="widget.py", status="resolved", excerpt="x")

    def raising_invoke_worker(packet, **_kw):
        raise FileNotFoundError("[Errno 2] No such file or directory: 'modok'")

    result = run_executing_step(
        _run(),
        Path("/repo"),
        compile_context_fn=lambda *a, **k: _compiled(references=(ref,)),
        invoke_worker_fn=raising_invoke_worker,
        worktree_exists_fn=lambda run_id: False,
        create_worktree_fn=lambda *a, **k: _handle(),
        save_work_packet_fn=lambda *a, **k: None,
    )

    assert result.outcome == "retry"
    assert "worker call failed" in result.reason


# @spec LLM-LITELLM-005 (M4D)
def test_run_executing_step_forwards_run_retry_count_to_invoke_worker():
    ref = ContextReference(kind="code", path="widget.py", status="resolved", excerpt="x")
    captured = {}

    def capturing_invoke_worker(packet, **kwargs):
        captured["retry_count"] = kwargs.get("retry_count")
        return _worker_invocation(_model_response(packet.pinned_commit, diff=VALID_DIFF, explanation="done"))

    run_executing_step(
        _run(retry_count=2),
        Path("/repo"),
        compile_context_fn=lambda *a, **k: _compiled(references=(ref,)),
        invoke_worker_fn=capturing_invoke_worker,
        apply_patch_fn=lambda path, diff, allowed_paths: CapabilityResult(
            capability_name="apply_patch", status="ok", data={"changed_paths": ["widget.py"]}
        ),
        worktree_exists_fn=lambda run_id: False,
        create_worktree_fn=lambda *a, **k: _handle(),
        save_work_packet_fn=lambda *a, **k: None,
    )

    assert captured["retry_count"] == 2
