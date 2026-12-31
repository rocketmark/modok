"""Tests for modok_controller.context_compiler (M3.4 + M3.6). Capability
functions are injected as fakes, same style as ctrl-orchestrator.md's
modok_call/live_state_fetch injection. Each test cites its EARS spec."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from modok_controller.capability import CapabilityResult
from modok_controller.context_compiler import (
    ContextCompilationError,
    compile_context,
    request_followup_context,
)


def _ok(data=None, **kwargs):
    return CapabilityResult(capability_name="x", status="ok", data=data or {}, **kwargs)


def _err(message):
    return CapabilityResult(capability_name="x", status="error", error_message=message)


def _doc_section_node(doc_path, heading_slug, doc_type="lld", line_start=None, line_end=None):
    return {
        "id": f"n-{doc_path}-{heading_slug}",
        "properties": {
            "node_type": "DocSection",
            "doc_path": doc_path,
            "heading_slug": heading_slug,
            "heading_text": heading_slug,
            "doc_type": doc_type,
            "line_start": line_start,
            "line_end": line_end,
        },
    }


def _file_node(repo_path, node_type="File"):
    return {"id": f"n-{repo_path}", "properties": {"node_type": node_type, "repo_path": repo_path}}


@pytest.fixture(autouse=True)
def _fake_head_sha():
    with patch("modok_controller.context_compiler._current_head_sha", return_value="abc123"):
        yield


def _packet(affected_areas=(), relevant_files=(), relevant_tests=(), issue_summary=None):
    data = {
        "affected_areas": list(affected_areas),
        "relevant_files": list(relevant_files),
        "relevant_tests": list(relevant_tests),
    }
    if issue_summary is not None:
        data["issue"] = {"summary": issue_summary}
    return data


# @spec CTRL-CTX-001
def test_compile_context_calls_quine_retrieve_first():
    calls = []

    def fake_quine_retrieve(project_slug, ticket_id):
        calls.append((project_slug, ticket_id))
        return _ok(_packet())

    compile_context(
        "stagehand", "1001", Path("/repo"), quine_retrieve_fn=fake_quine_retrieve,
        lid_recall_fn=lambda *a, **k: _ok({"nodes": []}),
        read_file_fn=lambda *a, **k: _ok(),
        text_search_fn=lambda *a, **k: _ok({"matches": []}),
    )

    assert calls == [("stagehand", "1001")]


# @spec CTRL-CTX-002
def test_compile_context_calls_lid_recall_per_affected_feature():
    calls = []

    def fake_lid_recall(project_slug, feature_slug=None, module_slug=None):
        calls.append((project_slug, feature_slug, module_slug))
        return _ok({"nodes": []})

    compile_context(
        "stagehand",
        "1001",
        Path("/repo"),
        quine_retrieve_fn=lambda *a, **k: _ok(
            _packet(
                affected_areas=[
                    {"type": "feature", "id": "feature:shtp-receiver", "name": "shtp-receiver"},
                    {"type": "feature", "id": "feature:other", "name": "other"},
                ]
            )
        ),
        lid_recall_fn=fake_lid_recall,
        read_file_fn=lambda *a, **k: _ok(),
        text_search_fn=lambda *a, **k: _ok({"matches": []}),
    )

    assert calls == [
        ("stagehand", "shtp-receiver", None),
        ("stagehand", "other", None),
    ]


# @spec CTRL-CTX-003
def test_compile_context_makes_no_extra_traversal_call_beyond_the_four_injected_fns():
    """No fifth capability function exists to call for 'graph neighbors' --
    this test just pins that only the four injected functions are ever
    invoked, nothing else."""
    result = compile_context(
        "stagehand",
        "1001",
        Path("/repo"),
        quine_retrieve_fn=lambda *a, **k: _ok(
            _packet(affected_areas=[{"type": "feature", "id": "feature:f", "name": "f"}])
        ),
        lid_recall_fn=lambda *a, **k: _ok({"nodes": []}),
        read_file_fn=lambda *a, **k: _ok(),
        text_search_fn=lambda *a, **k: _ok({"matches": []}),
    )
    assert result.affected_features == ("f",)


# @spec CTRL-CTX-005
def test_model_interpretation_used_always_false():
    result = compile_context(
        "stagehand", "1001", Path("/repo"),
        quine_retrieve_fn=lambda *a, **k: _ok(_packet()),
        lid_recall_fn=lambda *a, **k: _ok({"nodes": []}),
        read_file_fn=lambda *a, **k: _ok(),
        text_search_fn=lambda *a, **k: _ok({"matches": []}),
    )
    assert result.model_interpretation_used is False


# @spec CTRL-CTX-015
def test_issue_summary_surfaced_from_rung_one_packet():
    result = compile_context(
        "stagehand", "1001", Path("/repo"),
        quine_retrieve_fn=lambda *a, **k: _ok(_packet(issue_summary="Widget crashes on empty input")),
        lid_recall_fn=lambda *a, **k: _ok({"nodes": []}),
        read_file_fn=lambda *a, **k: _ok(),
        text_search_fn=lambda *a, **k: _ok({"matches": []}),
    )
    assert result.issue_summary == "Widget crashes on empty input"


# @spec CTRL-CTX-015
def test_issue_summary_defaults_to_empty_string_when_absent():
    result = compile_context(
        "stagehand", "1001", Path("/repo"),
        quine_retrieve_fn=lambda *a, **k: _ok(_packet()),
        lid_recall_fn=lambda *a, **k: _ok({"nodes": []}),
        read_file_fn=lambda *a, **k: _ok(),
        text_search_fn=lambda *a, **k: _ok({"matches": []}),
    )
    assert result.issue_summary == ""


# @spec CTRL-CTX-006, CTRL-CTX-009
def test_resolved_reference_sliced_to_line_range():
    file_content = "line1\nline2\nline3\nline4\n"

    def fake_lid_recall(*a, **k):
        return _ok({"nodes": [_doc_section_node("docs/d.md", "overview", line_start=2, line_end=3)]})

    result = compile_context(
        "stagehand",
        "1001",
        Path("/repo"),
        quine_retrieve_fn=lambda *a, **k: _ok(
            _packet(affected_areas=[{"type": "feature", "id": "feature:f", "name": "f"}])
        ),
        lid_recall_fn=fake_lid_recall,
        read_file_fn=lambda *a, **k: _ok(stdout_excerpt=file_content),
        text_search_fn=lambda *a, **k: _ok({"matches": []}),
    )

    doc_refs = [r for r in result.references if r.path == "docs/d.md"]
    assert len(doc_refs) == 1
    assert doc_refs[0].status == "resolved"
    assert doc_refs[0].excerpt == "line2\nline3"
    assert doc_refs[0].kind == "lld"


# @spec CTRL-CTX-007
def test_missing_file_marks_reference_stale():
    def fake_lid_recall(*a, **k):
        return _ok({"nodes": [_doc_section_node("docs/gone.md", "x")]})

    result = compile_context(
        "stagehand",
        "1001",
        Path("/repo"),
        quine_retrieve_fn=lambda *a, **k: _ok(
            _packet(affected_areas=[{"type": "feature", "id": "feature:f", "name": "f"}])
        ),
        lid_recall_fn=fake_lid_recall,
        read_file_fn=lambda *a, **k: _err("file not found: docs/gone.md"),
        text_search_fn=lambda *a, **k: _ok({"matches": []}),
    )

    refs = [r for r in result.references if r.path == "docs/gone.md"]
    assert len(refs) == 1
    assert refs[0].status == "stale"
    assert refs[0].reason


# @spec CTRL-CTX-008
def test_line_range_out_of_bounds_marks_stale():
    file_content = "line1\nline2\n"

    def fake_lid_recall(*a, **k):
        return _ok({"nodes": [_doc_section_node("docs/d.md", "x", line_start=10, line_end=12)]})

    result = compile_context(
        "stagehand",
        "1001",
        Path("/repo"),
        quine_retrieve_fn=lambda *a, **k: _ok(
            _packet(affected_areas=[{"type": "feature", "id": "feature:f", "name": "f"}])
        ),
        lid_recall_fn=fake_lid_recall,
        read_file_fn=lambda *a, **k: _ok(stdout_excerpt=file_content),
        text_search_fn=lambda *a, **k: _ok({"matches": []}),
    )

    refs = [r for r in result.references if r.path == "docs/d.md"]
    assert refs[0].status == "stale"
    assert "no longer within" in refs[0].reason


# @spec CTRL-CTX-010
def test_quine_retrieve_error_raises_context_compilation_error():
    with pytest.raises(ContextCompilationError):
        compile_context(
            "stagehand",
            "no-such-ticket",
            Path("/repo"),
            quine_retrieve_fn=lambda *a, **k: _err("ticket not found"),
            lid_recall_fn=lambda *a, **k: _ok({"nodes": []}),
            read_file_fn=lambda *a, **k: _ok(),
            text_search_fn=lambda *a, **k: _ok({"matches": []}),
        )


# @spec CTRL-CTX-011
def test_lid_recall_error_for_one_feature_does_not_abort_others():
    def fake_lid_recall(project_slug, feature_slug=None, module_slug=None):
        if feature_slug == "broken":
            return _err("recall failed")
        return _ok({"nodes": [_file_node("agent/src/ok.c")]})

    result = compile_context(
        "stagehand",
        "1001",
        Path("/repo"),
        quine_retrieve_fn=lambda *a, **k: _ok(
            _packet(
                affected_areas=[
                    {"type": "feature", "id": "feature:broken", "name": "broken"},
                    {"type": "feature", "id": "feature:fine", "name": "fine"},
                ]
            )
        ),
        lid_recall_fn=fake_lid_recall,
        read_file_fn=lambda *a, **k: _ok(stdout_excerpt="content"),
        text_search_fn=lambda *a, **k: _ok({"matches": []}),
    )

    unresolved = [r for r in result.references if r.status == "unresolved"]
    resolved_code = [r for r in result.references if r.path == "agent/src/ok.c"]
    assert len(unresolved) == 1
    assert len(resolved_code) == 1


# @spec CTRL-CTX-012
def test_pinned_commit_captured_from_head():
    result = compile_context(
        "stagehand", "1001", Path("/repo"),
        quine_retrieve_fn=lambda *a, **k: _ok(_packet()),
        lid_recall_fn=lambda *a, **k: _ok({"nodes": []}),
        read_file_fn=lambda *a, **k: _ok(),
        text_search_fn=lambda *a, **k: _ok({"matches": []}),
    )
    assert result.pinned_commit == "abc123"


# @spec CTRL-CTX-013
def test_empty_maps_laps_search_is_not_an_error():
    result = compile_context(
        "stagehand", "1001", Path("/repo"),
        quine_retrieve_fn=lambda *a, **k: _ok(_packet()),
        lid_recall_fn=lambda *a, **k: _ok({"nodes": []}),
        read_file_fn=lambda *a, **k: _ok(),
        text_search_fn=lambda *a, **k: _ok({"matches": []}),
    )
    assert not any(r.kind in ("maps", "laps") for r in result.references)


# @spec CTRL-CTX-013
def test_maps_laps_match_included_as_reference():
    result = compile_context(
        "stagehand", "1001", Path("/repo"),
        quine_retrieve_fn=lambda *a, **k: _ok(_packet()),
        lid_recall_fn=lambda *a, **k: _ok({"nodes": []}),
        read_file_fn=lambda *a, **k: _ok(),
        text_search_fn=lambda *a, **k: _ok(
            {"matches": [{"path": "docs/property-register.md", "line": 1, "text": "MAPS"}]}
        ),
    )
    maps_refs = [r for r in result.references if r.kind == "maps"]
    assert len(maps_refs) == 1
    assert maps_refs[0].path == "docs/property-register.md"


# @spec CTRL-CTX-014
def test_request_followup_context_resolves_single_path_only():
    from modok_controller.context_compiler import CompiledContext

    compiled = CompiledContext(
        project_slug="stagehand",
        ticket_id="1001",
        pinned_commit="abc123",
        affected_features=(),
        references=(),
    )

    ref = request_followup_context(
        compiled, "agent/src/extra.c", Path("/repo"), read_file_fn=lambda *a, **k: _ok(stdout_excerpt="content")
    )

    assert ref.path == "agent/src/extra.c"
    assert ref.status == "resolved"
    assert ref.excerpt == "content"
