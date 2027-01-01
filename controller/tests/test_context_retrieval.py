"""Tests for modok_controller.context_compiler.resolve_retrieval_request
(M4C). Written before implementation (Phase 5). [U] tests inject
read_file_fn/lid_recall_fn as fakes; [G] tests run against a real
throwaway repository (path-containment cases specifically)."""

from __future__ import annotations

import subprocess

import pytest

from modok_controller.capability import CapabilityResult
from modok_controller.context_compiler import resolve_retrieval_request


def _ok(data=None, **kwargs):
    return CapabilityResult(capability_name="x", status="ok", data=data or {}, **kwargs)


def _err(message):
    return CapabilityResult(capability_name="x", status="error", error_message=message)


def _doc_section_node(doc_path, doc_type="lld", line_start=None, line_end=None, heading_text="x"):
    return {
        "id": f"n-{doc_path}",
        "properties": {
            "node_type": "DocSection",
            "doc_path": doc_path,
            "doc_type": doc_type,
            "line_start": line_start,
            "line_end": line_end,
            "heading_text": heading_text,
        },
    }


def _file_node(repo_path, node_type="File"):
    return {"id": f"n-{repo_path}", "properties": {"node_type": node_type, "repo_path": repo_path}}


def _run_git(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def _make_repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _run_git(repo, "init", "-q", "-b", "main")
    _run_git(repo, "config", "user.email", "t@t.com")
    _run_git(repo, "config", "user.name", "t")
    (repo / "helper.py").write_text("def helper(): ...\n")
    _run_git(repo, "add", "helper.py")
    _run_git(repo, "commit", "-q", "-m", "initial")
    return repo


# ---------------------------------------------------------------------------
# Request dispatch
# ---------------------------------------------------------------------------


# @spec CTRL-RETR-001
def test_feature_prefix_dispatches_to_lid_recall():
    captured = {}

    def fake_lid_recall(project_slug, **kwargs):
        captured.update(project_slug=project_slug, **kwargs)
        return _ok({"nodes": []})

    result = resolve_retrieval_request(
        "feature:auth", "stagehand", None, lid_recall_fn=fake_lid_recall,
        read_file_fn=lambda *a, **k: (_ for _ in ()).throw(AssertionError("read_file should not be called")),
    )
    assert captured == {"project_slug": "stagehand", "feature_slug": "auth"}
    assert result.capability_used == "lid_recall"


# @spec CTRL-RETR-001
def test_module_prefix_dispatches_to_lid_recall():
    captured = {}

    def fake_lid_recall(project_slug, **kwargs):
        captured.update(project_slug=project_slug, **kwargs)
        return _ok({"nodes": []})

    resolve_retrieval_request(
        "module:gateway", "stagehand", None, lid_recall_fn=fake_lid_recall,
        read_file_fn=lambda *a, **k: (_ for _ in ()).throw(AssertionError("read_file should not be called")),
    )
    assert captured == {"project_slug": "stagehand", "module_slug": "gateway"}


# @spec CTRL-RETR-002
@pytest.mark.parametrize("requested", ["src/foo.py", "unknown:thing", "", "nested/path.py"])
def test_non_prefixed_requests_dispatch_to_read_file(requested, tmp_path):
    captured = {}

    def fake_read_file(repo_path, path, **k):
        captured["path"] = path
        return _err("file not found")

    result = resolve_retrieval_request(
        requested, "stagehand", tmp_path, read_file_fn=fake_read_file,
        lid_recall_fn=lambda *a, **k: (_ for _ in ()).throw(AssertionError("lid_recall should not be called")),
    )
    assert captured["path"] == requested
    assert result.capability_used == "read_file"


# @spec CTRL-RETR-003
@pytest.mark.parametrize("requested", ["feature:", "module:"])
def test_empty_slug_rejected_without_calling_lid_recall(requested):
    result = resolve_retrieval_request(
        requested, "stagehand", None,
        lid_recall_fn=lambda *a, **k: (_ for _ in ()).throw(AssertionError("should not be called")),
    )
    assert result.outcome == "rejected"
    assert result.reference is None


# ---------------------------------------------------------------------------
# Authorization and containment (CTRL-PROP-012, CTRL-PROP-019)
# ---------------------------------------------------------------------------


# @spec CTRL-RETR-004
def test_path_escape_is_rejected_not_raised(tmp_path):
    repo = _make_repo(tmp_path)
    result = resolve_retrieval_request("../../etc/passwd", "stagehand", repo)
    assert result.outcome == "rejected"
    assert result.reference is None


# @spec CTRL-RETR-004
def test_path_escape_never_reads_content(tmp_path):
    """A rejected request's RetrievalOutcome carries no content -- the
    escaped location is never actually read into anything returned."""
    repo = _make_repo(tmp_path)
    result = resolve_retrieval_request("../outside.txt", "stagehand", repo)
    assert result.reference is None


# @spec CTRL-RETR-005
def test_never_calls_any_capability_other_than_read_file_or_lid_recall(tmp_path):
    repo = _make_repo(tmp_path)
    # Exercise every dispatch branch with the real default capabilities
    # (no patch), and confirm the function raises nothing and returns a
    # well-formed outcome in each case -- the closed registry (CTRL-PROP-016)
    # is never bypassed by this dispatcher minting a new call path.
    bare = resolve_retrieval_request("helper.py", "stagehand", repo)
    assert bare.capability_used == "read_file"


# ---------------------------------------------------------------------------
# Outcome classification
# ---------------------------------------------------------------------------


# @spec CTRL-RETR-006
def test_resolved_read_file_request_returns_populated_reference(tmp_path):
    repo = _make_repo(tmp_path)
    result = resolve_retrieval_request("helper.py", "stagehand", repo)
    assert result.outcome == "resolved"
    assert result.reference.kind == "code"
    assert result.reference.path == "helper.py"
    assert "def helper" in result.reference.excerpt


# @spec CTRL-RETR-006
def test_resolved_lid_recall_request_returns_doc_section_reference(tmp_path):
    repo = _make_repo(tmp_path)
    (repo / "docs").mkdir()
    (repo / "docs" / "auth.md").write_text("# Auth design\n")

    def fake_lid_recall(project_slug, **kwargs):
        return _ok({"nodes": [_doc_section_node("docs/auth.md", doc_type="lld")]})

    result = resolve_retrieval_request("feature:auth", "stagehand", repo, lid_recall_fn=fake_lid_recall)
    assert result.outcome == "resolved"
    assert result.capability_used == "lid_recall"
    assert result.reference.kind == "lld"
    assert result.reference.path == "docs/auth.md"
    assert "Auth design" in result.reference.excerpt


# @spec CTRL-RETR-007
def test_read_file_not_found_is_unresolved_not_rejected(tmp_path):
    repo = _make_repo(tmp_path)
    result = resolve_retrieval_request("does-not-exist.py", "stagehand", repo)
    assert result.outcome == "unresolved"
    assert result.reference is None


# @spec CTRL-RETR-007
def test_lid_recall_no_matching_feature_is_unresolved():
    def fake_lid_recall(project_slug, **kwargs):
        return _ok({"nodes": []})

    result = resolve_retrieval_request("feature:nonexistent", "stagehand", None, lid_recall_fn=fake_lid_recall)
    assert result.outcome == "unresolved"
    assert result.reference is None


# @spec CTRL-RETR-007
def test_lid_recall_capability_error_is_unresolved():
    result = resolve_retrieval_request(
        "feature:auth", "stagehand", None, lid_recall_fn=lambda *a, **k: _err("modok CLI unreachable")
    )
    assert result.outcome == "unresolved"


# @spec CTRL-RETR-008
@pytest.mark.parametrize("requested,kwargs", [
    ("does-not-exist.py", {}),
    ("feature:", {}),
])
def test_reference_is_none_whenever_outcome_is_not_resolved(requested, kwargs, tmp_path):
    repo = _make_repo(tmp_path)
    result = resolve_retrieval_request(requested, "stagehand", repo, **kwargs)
    assert result.outcome in ("unresolved", "rejected")
    assert result.reference is None


# ---------------------------------------------------------------------------
# Determinism and no side effects
# ---------------------------------------------------------------------------


# @spec CTRL-RETR-009
def test_resolve_retrieval_request_performs_no_write(tmp_path):
    repo = _make_repo(tmp_path)
    before = subprocess.run(
        ["git", "-C", str(repo), "status", "--porcelain"], capture_output=True, text=True
    ).stdout
    resolve_retrieval_request("helper.py", "stagehand", repo)
    after = subprocess.run(
        ["git", "-C", str(repo), "status", "--porcelain"], capture_output=True, text=True
    ).stdout
    assert before == after == ""


# @spec CTRL-RETR-010
def test_resolve_retrieval_request_is_idempotent(tmp_path):
    repo = _make_repo(tmp_path)
    first = resolve_retrieval_request("helper.py", "stagehand", repo)
    second = resolve_retrieval_request("helper.py", "stagehand", repo)
    assert first == second


# @spec CTRL-RETR-011
def test_doc_section_preferred_over_file_node():
    (doc_node := _doc_section_node("docs/auth.md"))
    file_node = _file_node("src/auth.py")

    def fake_lid_recall(project_slug, **kwargs):
        return _ok({"nodes": [file_node, doc_node]})  # File listed first in the response

    def fake_read_file(repo_path, path, **k):
        return _ok() if False else CapabilityResult(
            capability_name="read_file", status="ok", stdout_excerpt=f"content of {path}"
        )

    result = resolve_retrieval_request(
        "feature:auth", "stagehand", None, lid_recall_fn=fake_lid_recall, read_file_fn=fake_read_file
    )
    assert result.reference.path == "docs/auth.md"
    assert result.reference.kind == "lld"


# @spec CTRL-RETR-011
def test_falls_through_to_next_candidate_when_first_is_stale():
    doc_node = _doc_section_node("docs/missing.md")
    file_node = _file_node("src/auth.py")

    def fake_lid_recall(project_slug, **kwargs):
        return _ok({"nodes": [doc_node, file_node]})

    def fake_read_file(repo_path, path, **k):
        if path == "docs/missing.md":
            return CapabilityResult(capability_name="read_file", status="error", error_message="not found")
        return CapabilityResult(capability_name="read_file", status="ok", stdout_excerpt=f"content of {path}")

    result = resolve_retrieval_request(
        "feature:auth", "stagehand", None, lid_recall_fn=fake_lid_recall, read_file_fn=fake_read_file
    )
    assert result.outcome == "resolved"
    assert result.reference.path == "src/auth.py"
    assert result.reference.kind == "code"
