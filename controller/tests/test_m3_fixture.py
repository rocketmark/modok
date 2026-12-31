"""M3 overall acceptance-gate fixture: issue -> specification -> implementation
-> tests, through compile_context + pack_work_packet, using bounded packets
with explicit missing-context handling.

Only the diagnostic-plane boundary (quine_retrieve/lid_recall, which in
production come from a real `modok retrieve`/`recall` call -- see
test_context_compiler.py and ctrl-readonly-capabilities' own tests for that
boundary's own coverage) is faked here, standing in for what a real
ingested+retrieved ticket would return. `read_file` is the REAL M2.2
capability, exercised against a real throwaway git repository -- this test
is the one place in the suite that proves the whole ladder-to-packet
pipeline actually reads real files end to end, not just injected strings.
"""

from __future__ import annotations

import subprocess

import pytest

from modok_controller.capabilities.read_only import read_file
from modok_controller.capability import CapabilityResult
from modok_controller.context_compiler import compile_context
from modok_controller.work_packet import WorkPacketTooLargeError, pack_work_packet


def _run(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def _ok(data=None, **kwargs):
    return CapabilityResult(capability_name="x", status="ok", data=data or {}, **kwargs)


@pytest.fixture
def widget_repo(tmp_path):
    """issue -> specification (docs/llds/widget.md) -> implementation
    (widget.py) -> tests (test_widget.py), as a real git repo."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _run(repo, "init", "-q", "-b", "main")
    _run(repo, "config", "user.email", "t@t.com")
    _run(repo, "config", "user.name", "t")

    (repo / "docs" / "llds").mkdir(parents=True)
    (repo / "docs" / "llds" / "widget.md").write_text(
        "# Widget\n\n## Overview\n\nThe widget must validate its input before use.\n"
        "## Edge Cases\n\nEmpty input is rejected.\n"
    )
    (repo / "widget.py").write_text(
        "def validate(value):\n"
        "    if not value:\n"
        "        raise ValueError('empty input')\n"
        "    return value\n"
    )
    (repo / "test_widget.py").write_text(
        "def test_validate_rejects_empty():\n"
        "    import widget\n"
        "    try:\n"
        "        widget.validate('')\n"
        "        assert False\n"
        "    except ValueError:\n"
        "        pass\n"
    )
    _run(repo, "add", ".")
    _run(repo, "commit", "-q", "-m", "widget feature")
    return repo


def _anchor_packet():
    """Stands in for a real `modok retrieve` result for an issue reporting
    that empty input crashes the widget -- citing the feature, the spec
    doc section, the implementation file, and the test file."""
    return {
        "affected_areas": [{"type": "feature", "id": "feature:widget", "name": "widget"}],
        "relevant_files": ["widget.py"],
        "relevant_tests": ["test_widget.py"],
    }


def _doc_section_node(doc_path, heading_slug, heading_text, line_start, line_end):
    return {
        "properties": {
            "node_type": "DocSection",
            "doc_path": doc_path,
            "heading_slug": heading_slug,
            "heading_text": heading_text,
            "doc_type": "lld",
            "line_start": line_start,
            "line_end": line_end,
        }
    }


# @spec CTRL-CTX-001, CTRL-CTX-006, CTRL-CTX-009, CTRL-WP-002, CTRL-WP-006
def test_issue_to_spec_to_implementation_to_tests_via_bounded_packet(widget_repo):
    compiled = compile_context(
        "widget-project",
        "9001",
        widget_repo,
        quine_retrieve_fn=lambda *a, **k: _ok(_anchor_packet()),
        lid_recall_fn=lambda *a, **k: _ok(
            {
                "nodes": [
                    _doc_section_node("docs/llds/widget.md", "overview", "Overview", 3, 5),
                ]
            }
        ),
        read_file_fn=read_file,  # the real capability -- real file reads
        text_search_fn=lambda *a, **k: _ok({"matches": []}),
    )

    by_path = {r.path: r for r in compiled.references}
    assert by_path["docs/llds/widget.md"].status == "resolved"
    assert "validate its input" in by_path["docs/llds/widget.md"].excerpt
    assert by_path["widget.py"].status == "resolved"
    assert "def validate" in by_path["widget.py"].excerpt
    assert by_path["test_widget.py"].status == "resolved"
    assert "test_validate_rejects_empty" in by_path["test_widget.py"].excerpt

    packet = pack_work_packet(
        compiled,
        run_id="run-9001",
        objective="Fix: empty input crashes the widget.",
        acceptance_criteria=("Empty input raises ValueError, not an unhandled crash.",),
        allowed_paths=("widget.py", "test_widget.py"),
        spec_references=("WIDGET-SPEC-001",),
        tool_names=("read_file", "text_search"),
        output_schema="diff",
        verification_commands=("pytest test_widget.py",),
        token_budget=5000,
        reserved_output_tokens=500,
    )

    assert packet.token_estimate > 0
    assert {r.path for r in packet.references} == {
        "docs/llds/widget.md",
        "widget.py",
        "test_widget.py",
    }


# @spec CTRL-CTX-007
def test_deleted_implementation_file_is_an_explicit_missing_context_error(widget_repo):
    """The spec references an implementation file that no longer exists on
    disk -- the ladder must mark it stale with a reason, not silently omit
    it or crash."""
    compiled = compile_context(
        "widget-project",
        "9002",
        widget_repo,
        quine_retrieve_fn=lambda *a, **k: _ok(
            {
                "affected_areas": [{"type": "feature", "id": "feature:widget", "name": "widget"}],
                "relevant_files": ["widget_v2.py"],  # never existed in this repo
                "relevant_tests": [],
            }
        ),
        lid_recall_fn=lambda *a, **k: _ok({"nodes": []}),
        read_file_fn=read_file,
        text_search_fn=lambda *a, **k: _ok({"matches": []}),
    )

    ref = next(r for r in compiled.references if r.path == "widget_v2.py")
    assert ref.status == "stale"
    assert ref.reason


# @spec CTRL-WP-003
def test_required_evidence_too_large_fails_loudly_not_silently(widget_repo):
    """An explicit missing-context error at the packing stage: required
    evidence that cannot fit raises, rather than being silently dropped."""
    compiled = compile_context(
        "widget-project",
        "9003",
        widget_repo,
        quine_retrieve_fn=lambda *a, **k: _ok(_anchor_packet()),
        lid_recall_fn=lambda *a, **k: _ok(
            {"nodes": [_doc_section_node("docs/llds/widget.md", "overview", "Overview", 3, 5)]}
        ),
        read_file_fn=read_file,
        text_search_fn=lambda *a, **k: _ok({"matches": []}),
    )

    with pytest.raises(WorkPacketTooLargeError):
        pack_work_packet(
            compiled,
            run_id="run-9003",
            objective="x",
            acceptance_criteria=(),
            allowed_paths=(),
            spec_references=(),
            tool_names=(),
            output_schema="diff",
            verification_commands=(),
            token_budget=10,
            reserved_output_tokens=0,
        )
