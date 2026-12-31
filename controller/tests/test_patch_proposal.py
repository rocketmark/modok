"""Tests for modok_controller.patch_proposal (M4.3). Each test cites its
EARS spec via @spec."""

from __future__ import annotations

import json

import pytest

from modok_controller.patch_proposal import PatchProposalError, parse_patch_proposal
from modok_controller.work_packet import WorkPacket

VALID_DIFF = (
    "--- a/widget.py\n"
    "+++ b/widget.py\n"
    "@@ -1,2 +1,2 @@\n"
    "-def f(): pass\n"
    "+def f(): return 1\n"
)


def _packet(**overrides) -> WorkPacket:
    defaults = dict(
        schema_version=1,
        packet_id="p-1",
        run_id="run-1",
        project_slug="stagehand",
        ticket_id="1001",
        pinned_commit="abc123",
        objective="Fix the widget.",
        acceptance_criteria=("Tests pass",),
        allowed_paths=("widget.py",),
        references=(),
        spec_references=(),
        tool_names=(),
        output_schema="diff",
        verification_commands=("pytest",),
        token_estimate=100,
        created_at="2026-01-01T00:00:00Z",
    )
    defaults.update(overrides)
    return WorkPacket(**defaults)


def _response(**fields) -> str:
    base = {
        "base_revision": "abc123",
        "completion_status": "complete",
        "diff": VALID_DIFF,
        "explanation": "fixed it",
    }
    base.update(fields)
    return json.dumps(base)


# @spec CTRL-PATCH-001
def test_malformed_json_rejected():
    with pytest.raises(PatchProposalError, match="not valid JSON"):
        parse_patch_proposal("not json at all {{{", packet=_packet())


# @spec CTRL-PATCH-001
def test_non_object_json_rejected():
    with pytest.raises(PatchProposalError, match="not an object"):
        parse_patch_proposal("[1, 2, 3]", packet=_packet())


# @spec CTRL-PATCH-002
def test_missing_required_field_rejected():
    with pytest.raises(PatchProposalError, match="missing required fields"):
        parse_patch_proposal(json.dumps({"base_revision": "abc123"}), packet=_packet())


# @spec CTRL-PATCH-003
def test_unknown_completion_status_rejected():
    with pytest.raises(PatchProposalError, match="unknown completion_status"):
        parse_patch_proposal(_response(completion_status="done"), packet=_packet())


# @spec CTRL-PATCH-004
def test_stale_base_revision_rejected():
    with pytest.raises(PatchProposalError, match="stale base_revision"):
        parse_patch_proposal(_response(base_revision="old-sha"), packet=_packet())


# @spec CTRL-PATCH-005
def test_diff_touching_disallowed_path_rejected():
    bad_diff = "--- a/other.py\n+++ b/other.py\n@@ -1 +1 @@\n-x\n+y\n"
    with pytest.raises(PatchProposalError, match="disallowed paths"):
        parse_patch_proposal(_response(diff=bad_diff), packet=_packet())


# @spec CTRL-PATCH-005
def test_valid_diff_on_allowed_path_accepted():
    proposal = parse_patch_proposal(_response(), packet=_packet())
    assert proposal.completion_status == "complete"
    assert proposal.diff == VALID_DIFF


# @spec CTRL-PATCH-006
def test_complete_status_with_empty_diff_rejected():
    with pytest.raises(PatchProposalError, match="diff is empty"):
        parse_patch_proposal(_response(diff=""), packet=_packet())


# @spec CTRL-PATCH-007
def test_needs_more_context_without_requested_path_rejected():
    with pytest.raises(PatchProposalError, match="requested_path is missing"):
        parse_patch_proposal(
            _response(completion_status="needs_more_context", diff=""), packet=_packet()
        )


# @spec CTRL-PATCH-007
def test_needs_more_context_with_nonempty_diff_rejected():
    with pytest.raises(PatchProposalError, match="diff is non-empty"):
        parse_patch_proposal(
            _response(
                completion_status="needs_more_context", requested_path="x.py", diff=VALID_DIFF
            ),
            packet=_packet(),
        )


# @spec CTRL-PATCH-007
def test_needs_more_context_valid_case_accepted():
    proposal = parse_patch_proposal(
        _response(completion_status="needs_more_context", requested_path="x.py", diff=""),
        packet=_packet(),
    )
    assert proposal.completion_status == "needs_more_context"
    assert proposal.requested_path == "x.py"


# @spec CTRL-PATCH-008
def test_blocked_with_nonempty_diff_rejected():
    with pytest.raises(PatchProposalError, match="diff is non-empty"):
        parse_patch_proposal(
            _response(completion_status="blocked", diff=VALID_DIFF), packet=_packet()
        )


# @spec CTRL-PATCH-008
def test_blocked_valid_case_accepted():
    proposal = parse_patch_proposal(
        _response(completion_status="blocked", diff="", explanation="ambiguous requirements"),
        packet=_packet(),
    )
    assert proposal.completion_status == "blocked"
    assert proposal.explanation == "ambiguous requirements"


# @spec CTRL-PATCH-005
def test_new_file_diff_dev_null_source_accepted():
    new_file_diff = "--- /dev/null\n+++ b/widget.py\n@@ -0,0 +1 @@\n+print('hi')\n"
    proposal = parse_patch_proposal(_response(diff=new_file_diff), packet=_packet())
    assert proposal.diff == new_file_diff
