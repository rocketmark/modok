"""Tests for modok_controller.capabilities.read_only. Written before
implementation (Phase 5). Git-backed capabilities are tested against
real throwaway repositories -- no mocking of git itself."""

from __future__ import annotations

import subprocess
from unittest.mock import patch

import pytest

from modok_controller.capabilities.read_only import (
    git_diff,
    git_log,
    lid_recall,
    quine_retrieve,
    read_file,
    register_into,
    repo_identity,
    text_search,
)
from modok_controller.capability import CapabilityRegistry
from modok_controller.modok_cli import ModokCliError
from modok_controller.path_safety import PathEscapeError


def _run(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def _make_repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _run(repo, "init", "-q", "-b", "main")
    _run(repo, "config", "user.email", "t@t.com")
    _run(repo, "config", "user.name", "t")
    (repo / "a.txt").write_text("hello world\n")
    _run(repo, "add", "a.txt")
    _run(repo, "commit", "-q", "-m", "initial")
    return repo


def _sha(repo):
    return subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()


# ---------------------------------------------------------------------------
# Repository identity
# ---------------------------------------------------------------------------


# @spec CTRL-RO-001
def test_repo_identity_returns_sha_and_branch(tmp_path):
    repo = _make_repo(tmp_path)
    result = repo_identity(repo)
    assert result.data["sha"] == _sha(repo)
    assert result.data["branch"] == "main"
    assert result.data["remote_url"] is None  # no origin configured


# ---------------------------------------------------------------------------
# Git diff/history
# ---------------------------------------------------------------------------


# @spec CTRL-RO-002
def test_git_diff_shows_change_between_revisions(tmp_path):
    repo = _make_repo(tmp_path)
    base = _sha(repo)
    (repo / "a.txt").write_text("hello world\nmore\n")
    _run(repo, "commit", "-aq", "-m", "second")
    head = _sha(repo)

    result = git_diff(repo, base, head)
    assert "more" in result.stdout_excerpt


# @spec CTRL-RO-003
def test_git_log_returns_commits_newest_first(tmp_path):
    repo = _make_repo(tmp_path)
    (repo / "a.txt").write_text("v2\n")
    _run(repo, "commit", "-aq", "-m", "second commit")

    result = git_log(repo)
    summaries = [c["summary"] for c in result.data["commits"]]
    assert summaries[0] == "second commit"
    assert summaries[1] == "initial"


# @spec CTRL-RO-004
def test_git_log_since_sha_excludes_earlier_commits(tmp_path):
    repo = _make_repo(tmp_path)
    base = _sha(repo)
    (repo / "a.txt").write_text("v2\n")
    _run(repo, "commit", "-aq", "-m", "second commit")

    result = git_log(repo, since_sha=base)
    summaries = [c["summary"] for c in result.data["commits"]]
    assert summaries == ["second commit"]


# ---------------------------------------------------------------------------
# File/anchor lookup
# ---------------------------------------------------------------------------


# @spec CTRL-RO-005
def test_read_file_returns_content(tmp_path):
    repo = _make_repo(tmp_path)
    result = read_file(repo, "a.txt")
    assert result.stdout_excerpt == "hello world\n"


# @spec CTRL-RO-006
def test_read_file_escape_raises(tmp_path):
    repo = _make_repo(tmp_path)
    with pytest.raises(PathEscapeError):
        read_file(repo, "../../etc/passwd")


# @spec CTRL-RO-007
def test_read_file_missing_returns_error_status(tmp_path):
    repo = _make_repo(tmp_path)
    result = read_file(repo, "does_not_exist.txt")
    assert result.status == "error"
    assert result.error_message is not None


# ---------------------------------------------------------------------------
# Bounded text search
# ---------------------------------------------------------------------------


# @spec CTRL-RO-008
def test_text_search_finds_match_without_shell(tmp_path):
    repo = _make_repo(tmp_path)
    result = text_search(repo, r"hello \w+")
    assert len(result.data["matches"]) == 1


# @spec CTRL-RO-009
def test_text_search_stops_at_max_results(tmp_path):
    repo = _make_repo(tmp_path)
    for i in range(10):
        (repo / f"f{i}.txt").write_text("needle\n")

    result = text_search(repo, "needle", max_results=3)
    assert len(result.data["matches"]) == 3


# @spec CTRL-RO-010
def test_text_search_skips_git_directory(tmp_path):
    repo = _make_repo(tmp_path)
    result = text_search(repo, "initial")  # "initial" appears in .git/COMMIT_EDITMSG
    paths = [m["path"] for m in result.data["matches"]]
    assert not any(".git" in p for p in paths)


# ---------------------------------------------------------------------------
# LID arrow resolution / Quine retrieval (CLI/JSON reuse)
# ---------------------------------------------------------------------------


# @spec CTRL-RO-011
def test_lid_recall_calls_modok_cli_and_returns_payload():
    fake_payload = {"schema_version": 1, "project": "stagehand", "nodes": []}
    with patch(
        "modok_controller.capabilities.read_only.call_modok_json", return_value=fake_payload
    ) as mock_call:
        result = lid_recall("stagehand", feature_slug="shtp-receiver")

    mock_call.assert_called_once_with(
        ["recall", "--project", "stagehand", "--feature", "shtp-receiver", "--json"]
    )
    assert result.data == fake_payload


# @spec CTRL-RO-012
def test_quine_retrieve_calls_modok_cli_and_returns_payload():
    fake_payload = {"schema_version": 1, "issue": {}}
    with patch(
        "modok_controller.capabilities.read_only.call_modok_json", return_value=fake_payload
    ) as mock_call:
        result = quine_retrieve("stagehand", "1842")

    mock_call.assert_called_once_with(["retrieve", "--project", "stagehand", "--ticket", "1842"])
    assert result.data == fake_payload


# @spec CTRL-RO-013
def test_lid_recall_returns_error_status_on_cli_failure():
    with patch(
        "modok_controller.capabilities.read_only.call_modok_json",
        side_effect=ModokCliError("boom"),
    ):
        result = lid_recall("stagehand", feature_slug="x")

    assert result.status == "error"
    assert "boom" in result.error_message


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------


# @spec CTRL-RO-014
def test_register_into_registers_all_seven_read_only():
    registry = CapabilityRegistry()
    register_into(registry)
    assert len(registry.names()) == 7
    for name in registry.names():
        spec, _ = registry.get(name)
        assert spec.side_effect.value == "none"
        assert spec.idempotent is True
