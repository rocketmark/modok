"""Tests for modok_controller.path_safety. Written before implementation
(Phase 5). Uses real filesystem paths and symlinks -- no mocking, this is
fully testable against reality."""

from __future__ import annotations

import pytest

from modok_controller.path_safety import PathEscapeError, resolve_within


# @spec CTRL-PATH-001
def test_candidate_is_base_itself(tmp_path):
    assert resolve_within(tmp_path, tmp_path) == tmp_path.resolve()


# @spec CTRL-PATH-001
def test_candidate_nested_under_base(tmp_path):
    nested = tmp_path / "a" / "b.txt"
    assert resolve_within(tmp_path, nested) == nested.resolve()


# @spec CTRL-PATH-002
def test_dotdot_escape_raises(tmp_path):
    outside = tmp_path / ".." / "escaped.txt"
    with pytest.raises(PathEscapeError):
        resolve_within(tmp_path, outside)


# @spec CTRL-PATH-003
def test_symlink_escape_raises(tmp_path):
    outside_dir = tmp_path.parent / f"outside-{tmp_path.name}"
    outside_dir.mkdir(exist_ok=True)
    try:
        link = tmp_path / "escape_link"
        link.symlink_to(outside_dir)
        with pytest.raises(PathEscapeError):
            resolve_within(tmp_path, link / "file.txt")
    finally:
        import shutil

        shutil.rmtree(outside_dir, ignore_errors=True)


# @spec CTRL-PATH-004
def test_nonexistent_candidate_is_valid_input(tmp_path):
    not_yet_created = tmp_path / "will_be_written.txt"
    assert not not_yet_created.exists()
    result = resolve_within(tmp_path, not_yet_created)
    assert result == not_yet_created.resolve()
