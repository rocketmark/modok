"""Tests for modok_controller.draft_pr (M4.5). Each test cites its EARS
spec via @spec. PRODUCTION_EXECUTION_ENABLED is monkeypatched to True only
within these tests, against a FAKE GitHubApi -- never a real one; this is
exactly the "isolated fixtures until live GitHub authorization is
available" discipline, not production enablement."""

from __future__ import annotations

import pytest

from modok_controller import draft_pr as draft_pr_module
from modok_controller.draft_pr import (
    ProductionExecutionDisabledError,
    TaskResult,
    build_pr_body,
    build_pr_marker,
    open_draft_pr,
)


def _task_result(**overrides):
    defaults = dict(
        schema_version=1,
        run_id="run-1",
        status="completed",
        changed_paths=("widget.py",),
        commands_executed=("pytest",),
        verified=True,
        evidence_pointers=(),
        unresolved_concerns=(),
        proposed_next_action="Review and merge the fix for empty input validation.",
    )
    defaults.update(overrides)
    return TaskResult(**defaults)


class _FakeGitHubApi:
    def __init__(self, existing=None, raise_on_list=False):
        self.existing = existing or []
        self.raise_on_list = raise_on_list
        self.created = []

    def list_pull_requests(self, repo, head_branch):
        if self.raise_on_list:
            raise RuntimeError("network error")
        return self.existing

    def create_pull_request(self, repo, head_branch, base_branch, title, body, *, draft):
        self.created.append(
            {"repo": repo, "head": head_branch, "base": base_branch, "title": title, "body": body, "draft": draft}
        )
        return "https://github.com/x/y/pull/1"


# @spec CTRL-PR-003
def test_open_draft_pr_raises_when_gate_disabled(tmp_path):
    db_path = tmp_path / "run_state.db"
    api = _FakeGitHubApi()
    with pytest.raises(ProductionExecutionDisabledError):
        open_draft_pr("run-1", "x/y", "9001", "modok-run/run-1", "main", _task_result(), api, path=db_path)
    assert api.created == []


# @spec CTRL-PR-005
def test_open_draft_pr_creates_pr_when_enabled(tmp_path, monkeypatch):
    monkeypatch.setattr(draft_pr_module, "PRODUCTION_EXECUTION_ENABLED", True)
    db_path = tmp_path / "run_state.db"
    api = _FakeGitHubApi()

    outcome = open_draft_pr("run-1", "x/y", "9001", "modok-run/run-1", "main", _task_result(), api, path=db_path)

    assert outcome.status == "posted"
    assert len(api.created) == 1
    assert api.created[0]["draft"] is True
    assert "#9001" in api.created[0]["body"]


# @spec CTRL-PR-004
def test_open_draft_pr_is_idempotent_across_calls(tmp_path, monkeypatch):
    monkeypatch.setattr(draft_pr_module, "PRODUCTION_EXECUTION_ENABLED", True)
    db_path = tmp_path / "run_state.db"
    api = _FakeGitHubApi()

    open_draft_pr("run-1", "x/y", "9001", "modok-run/run-1", "main", _task_result(), api, path=db_path)
    outcome2 = open_draft_pr("run-1", "x/y", "9001", "modok-run/run-1", "main", _task_result(), api, path=db_path)

    assert outcome2.status == "already_published"
    assert len(api.created) == 1  # never created twice


# @spec CTRL-PR-006
def test_open_draft_pr_detects_pre_existing_pr_by_marker(tmp_path, monkeypatch):
    monkeypatch.setattr(draft_pr_module, "PRODUCTION_EXECUTION_ENABLED", True)
    db_path = tmp_path / "run_state.db"
    marker = build_pr_marker("run-1")
    api = _FakeGitHubApi(existing=[{"number": 1, "body": f"some pr body\n{marker}"}])

    outcome = open_draft_pr("run-1", "x/y", "9001", "modok-run/run-1", "main", _task_result(), api, path=db_path)

    assert outcome.status == "already_published"
    assert api.created == []


# @spec CTRL-PR-007
def test_open_draft_pr_uncertain_on_list_failure_does_not_create(tmp_path, monkeypatch):
    monkeypatch.setattr(draft_pr_module, "PRODUCTION_EXECUTION_ENABLED", True)
    db_path = tmp_path / "run_state.db"
    api = _FakeGitHubApi(raise_on_list=True)

    outcome = open_draft_pr("run-1", "x/y", "9001", "modok-run/run-1", "main", _task_result(), api, path=db_path)

    assert outcome.status == "uncertain_blocked"
    assert api.created == []


# @spec CTRL-PR-002
def test_build_pr_body_includes_envelope_fields():
    result = _task_result(
        changed_paths=("widget.py", "test_widget.py"),
        unresolved_concerns=("coverage for negative numbers not verified",),
    )
    body = build_pr_body(result, "9001", build_pr_marker("run-1"))

    assert "#9001" in body
    assert "widget.py" in body
    assert "pytest" in body
    assert "coverage for negative numbers" in body
    assert build_pr_marker("run-1") in body


# @spec M4F.3 (cumulative-learning ingestion, verified rather than built
# new): build_pr_body must emit a literal GitHub closing-keyword
# reference, not merely mention the issue number somewhere in the body
# -- otherwise a merge would never trigger the diagnostic plane's
# existing github.py ingestion to write CustomerIssue -[:RESOLVED_BY]->
# Fix at all, and the whole "existing pathway already serves cumulative
# learning" claim (docs/adr/0017) would be false. This plane cannot
# import src/modok/ingestion/github.py's _CLOSING_RE directly (ADR-0001
# forbids importing modok.* from the controller, even in a test) -- the
# companion assertion that this exact phrase IS recognized by that
# regex lives in tests/test_ingestion_github.py (root test suite),
# cross-referenced there back to this test.
def test_build_pr_body_emits_a_real_github_closing_keyword_reference():
    result = _task_result(changed_paths=("widget.py",), unresolved_concerns=())
    body = build_pr_body(result, "9001", build_pr_marker("run-1"))
    assert "Resolves #9001." in body
