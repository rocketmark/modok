"""Tests for modok_controller.capabilities.patch_apply (M4.4). Git-backed,
against a real throwaway repository -- no mocking of git itself, same
convention as ctrl-readonly-capabilities' own tests."""

from __future__ import annotations

import subprocess

import pytest

from modok_controller.capabilities.patch_apply import apply_patch


def _run(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "repo"
    r.mkdir()
    _run(r, "init", "-q", "-b", "main")
    _run(r, "config", "user.email", "t@t.com")
    _run(r, "config", "user.name", "t")
    (r / "widget.py").write_text("def f():\n    pass\n")
    (r / "other.py").write_text("x = 1\n")
    _run(r, "add", ".")
    _run(r, "commit", "-q", "-m", "initial")
    return r


VALID_DIFF = (
    "--- a/widget.py\n"
    "+++ b/widget.py\n"
    "@@ -1,2 +1,2 @@\n"
    " def f():\n"
    "-    pass\n"
    "+    return 1\n"
)


# @spec CTRL-APPLY-005
def test_apply_patch_writes_real_change_to_file(repo):
    result = apply_patch(repo, VALID_DIFF, allowed_paths=("widget.py",))

    assert result.status == "ok"
    assert (repo / "widget.py").read_text() == "def f():\n    return 1\n"
    assert result.data["changed_paths"] == ["widget.py"]


# @spec CTRL-APPLY-001, CTRL-APPLY-002
def test_apply_patch_rejects_disallowed_path_without_touching_disk(repo):
    original = (repo / "widget.py").read_text()

    result = apply_patch(repo, VALID_DIFF, allowed_paths=("other.py",))

    assert result.status == "error"
    assert "disallowed" in result.error_message
    assert (repo / "widget.py").read_text() == original


# @spec CTRL-APPLY-004
def test_apply_patch_invalid_diff_rejected(repo):
    bad_diff = "not a real diff at all\n"
    result = apply_patch(repo, bad_diff, allowed_paths=("widget.py",))
    assert result.status == "error"


# @spec CTRL-APPLY-004
def test_apply_patch_check_failure_leaves_file_unchanged(repo):
    """A diff whose context doesn't match the current file content fails
    git apply --check and must not partially modify anything."""
    original = (repo / "widget.py").read_text()
    stale_diff = (
        "--- a/widget.py\n+++ b/widget.py\n@@ -1,2 +1,2 @@\n"
        " def f():\n-    this_line_does_not_exist()\n+    return 1\n"
    )
    result = apply_patch(repo, stale_diff, allowed_paths=("widget.py",))

    assert result.status == "error"
    assert (repo / "widget.py").read_text() == original


# @spec CTRL-APPLY-005
def test_apply_patch_new_file_accepted(repo):
    new_file_diff = "--- /dev/null\n+++ b/new.py\n@@ -0,0 +1 @@\n+print('hi')\n"
    result = apply_patch(repo, new_file_diff, allowed_paths=("new.py",))

    assert result.status == "ok"
    assert (repo / "new.py").read_text().strip() == "print('hi')"


# @spec CTRL-APPLY-006
def test_apply_patch_tolerates_miscounted_hunk_header(repo):
    """Regression test: a real, reproducible Qwen3.8-27B-4bit output
    pattern -- correct content, but the @@ -a,b +c,d @@ header's `d`
    count is off by one. --recount (added to apply_patch) must still
    accept this, since git's own content/context matching is the real
    safety check, not the header arithmetic a model is known to get
    wrong."""
    miscounted_diff = (
        "--- a/widget.py\n"
        "+++ b/widget.py\n"
        "@@ -1,2 +1,5 @@\n"  # correct count would be +1,4, not +1,5
        " def f():\n"
        "+    if True:\n"
        "+        pass\n"
        "     pass\n"
    )
    result = apply_patch(repo, miscounted_diff, allowed_paths=("widget.py",))
    assert result.status == "ok"


# @spec CTRL-APPLY-006
def test_apply_patch_still_rejects_genuinely_incoherent_diff(repo):
    """--recount tolerates a wrong header count, not wrong content --
    a diff whose context lines don't match the file at all must still
    be rejected."""
    incoherent_diff = (
        "--- a/widget.py\n"
        "+++ b/widget.py\n"
        "@@ -1,2 +1,2 @@\n"
        " this line does not exist in the file\n"
        "-neither does this one\n"
        "+nor this one\n"
    )
    result = apply_patch(repo, incoherent_diff, allowed_paths=("widget.py",))
    assert result.status == "error"
