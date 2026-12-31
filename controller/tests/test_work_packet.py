"""Tests for modok_controller.work_packet (M3.5). Written before
implementation review (Phase 5). Each test cites its EARS spec."""

from __future__ import annotations

import pytest

from modok_controller.context_compiler import CompiledContext, ContextReference
from modok_controller.work_packet import (
    WorkPacketTooLargeError,
    estimate_tokens,
    load_work_packet,
    pack_work_packet,
    save_work_packet,
)


def _compiled(references):
    return CompiledContext(
        project_slug="stagehand",
        ticket_id="1001",
        pinned_commit="abc123",
        affected_features=("shtp",),
        references=tuple(references),
    )


def _pack(compiled, **overrides):
    kwargs = dict(
        run_id="run-1",
        objective="Fix the bug",
        acceptance_criteria=("Tests pass",),
        allowed_paths=("agent/src/shtp.c",),
        spec_references=("SI-HEAD-001",),
        tool_names=("read_file",),
        output_schema="diff",
        verification_commands=("pytest",),
        token_budget=1000,
        reserved_output_tokens=100,
    )
    kwargs.update(overrides)
    return pack_work_packet(compiled, **kwargs)


# @spec CTRL-WP-001
def test_estimate_tokens_is_deterministic():
    assert estimate_tokens("hello world") == estimate_tokens("hello world")


# @spec CTRL-WP-001
def test_estimate_tokens_empty_string_is_zero():
    assert estimate_tokens("") == 0


# @spec CTRL-WP-002
def test_pack_includes_all_required_references_in_order():
    refs = [
        ContextReference(kind="lld", path="a.md", status="resolved", excerpt="short"),
        ContextReference(kind="code", path="b.c", status="resolved", excerpt="short2"),
    ]
    packet = _pack(_compiled(refs))
    assert [r.path for r in packet.references] == ["a.md", "b.c"]


# @spec CTRL-WP-003
def test_pack_raises_when_required_reference_does_not_fit():
    refs = [ContextReference(kind="lld", path="a.md", status="resolved", excerpt="x" * 10_000)]
    with pytest.raises(WorkPacketTooLargeError):
        _pack(_compiled(refs), token_budget=50, reserved_output_tokens=0)


# @spec CTRL-WP-004
def test_pack_drops_optional_maps_reference_when_budget_exhausted_without_raising():
    required = ContextReference(kind="lld", path="a.md", status="resolved", excerpt="x" * 100)
    optional = ContextReference(kind="maps", path="maps.md", status="resolved", excerpt="y" * 10_000)
    packet = _pack(_compiled([required, optional]), token_budget=200, reserved_output_tokens=0)

    paths = [r.path for r in packet.references]
    assert "a.md" in paths
    assert "maps.md" not in paths


# @spec CTRL-WP-004
def test_pack_includes_optional_reference_when_it_fits():
    required = ContextReference(kind="lld", path="a.md", status="resolved", excerpt="x" * 10)
    optional = ContextReference(kind="maps", path="maps.md", status="resolved", excerpt="y" * 10)
    packet = _pack(_compiled([required, optional]), token_budget=1000, reserved_output_tokens=0)

    paths = [r.path for r in packet.references]
    assert "maps.md" in paths


# @spec CTRL-WP-005
def test_pack_raises_when_fixed_fields_alone_exceed_budget():
    with pytest.raises(WorkPacketTooLargeError):
        _pack(
            _compiled([]),
            objective="x" * 10_000,
            token_budget=50,
            reserved_output_tokens=0,
        )


# @spec CTRL-WP-006
def test_token_estimate_reflects_actual_included_content_not_the_budget():
    refs = [ContextReference(kind="lld", path="a.md", status="resolved", excerpt="short")]
    packet = _pack(_compiled(refs), token_budget=1000, reserved_output_tokens=0)
    assert packet.token_estimate < 1000


# @spec CTRL-WP-007
def test_save_and_load_round_trips(tmp_path):
    db_path = tmp_path / "run_state.db"
    refs = [ContextReference(kind="lld", path="a.md", status="resolved", excerpt="short")]
    packet = _pack(_compiled(refs))

    save_work_packet(packet, max_bytes=1_000_000, path=db_path)
    loaded = load_work_packet(packet.packet_id, path=db_path)

    assert loaded == packet


# @spec CTRL-WP-008
def test_save_raises_and_writes_nothing_when_over_byte_ceiling(tmp_path):
    db_path = tmp_path / "run_state.db"
    refs = [ContextReference(kind="lld", path="a.md", status="resolved", excerpt="x" * 1000)]
    packet = _pack(_compiled(refs))

    with pytest.raises(WorkPacketTooLargeError):
        save_work_packet(packet, max_bytes=10, path=db_path)

    assert load_work_packet(packet.packet_id, path=db_path) is None


# @spec CTRL-WP-009
def test_load_returns_none_for_unknown_packet_id(tmp_path):
    db_path = tmp_path / "run_state.db"
    assert load_work_packet("no-such-packet", path=db_path) is None
