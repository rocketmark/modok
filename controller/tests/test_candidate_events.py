"""Tests for modok_controller.candidate_events. Written before implementation
(Phase 5). Each test cites its EARS spec via @spec."""

from __future__ import annotations

import sqlite3

from hypothesis import given, settings
from hypothesis import strategies as st

from modok_controller.candidate_events import (
    candidates_for_project,
    consume_once,
    content_hash,
    get_cursor,
    set_cursor,
)
from modok_controller.policy import ProjectPolicy


def _policy(trigger_label="modok:ready"):
    return ProjectPolicy(
        project_slug="stagehand", repo="rocketmark/stagehand", trigger_label=trigger_label
    )


def _entry(
    journal_seq,
    ticket_id="1",
    labels=("modok:ready",),
    summary="s",
    status="open",
    author_login="carol",
):
    return {
        "journal_seq": journal_seq,
        "kind": "customer_issue",
        "data": {
            "ticket_id": ticket_id,
            "summary": summary,
            "raw_text": "body",
            "status": status,
            "source_system": "github",
            "ticket_kind": None,
            "labels": list(labels),
            "author_login": author_login,
        },
        "created_at": "2026-12-30T00:00:00Z",
    }


def _journal_payload(entries, *, next_cursor=None, gap_detected=False, invalid_cursor=False):
    return {
        "schema_version": 1,
        "project": "stagehand",
        "entries": entries,
        "next_cursor": next_cursor if next_cursor is not None else (entries[-1]["journal_seq"] if entries else 0),
        "gap_detected": gap_detected,
        "invalid_cursor": invalid_cursor,
        "earliest_available_cursor": None,
    }


def _candidate_rows(path):
    conn = sqlite3.connect(str(path))
    rows = conn.execute("SELECT admission_key FROM candidate_events").fetchall()
    conn.close()
    return [r[0] for r in rows]


# ---------------------------------------------------------------------------
# Admission
# ---------------------------------------------------------------------------


# @spec CTRL-EVT-001
def test_admits_only_labeled_customer_issue_entries(tmp_path):
    path = tmp_path / "run_state.db"
    payload = _journal_payload(
        [
            _entry(1, ticket_id="1", labels=("modok:ready",)),
            _entry(2, ticket_id="2", labels=("needs-triage",)),  # no trigger label
        ]
    )

    result = consume_once("stagehand", _policy(), path=path, modok_call=lambda args: payload)

    assert result.admitted == 1
    assert len(_candidate_rows(path)) == 1


# @spec CTRL-EVT-002
def test_admission_key_shape(tmp_path):
    path = tmp_path / "run_state.db"
    entry = _entry(1, ticket_id="42")
    payload = _journal_payload([entry])

    consume_once("stagehand", _policy(), path=path, modok_call=lambda args: payload)

    rows = _candidate_rows(path)
    expected_hash = content_hash(entry["data"])
    assert rows == [f"rocketmark/stagehand:42:{expected_hash}"]


# @spec CTRL-EVT-003
@settings(max_examples=30)
@given(repeat_count=st.integers(min_value=1, max_value=5))
def test_same_entry_processed_repeatedly_admits_once(tmp_path_factory, repeat_count):
    path = tmp_path_factory.mktemp("run_state") / "run_state.db"
    entry = _entry(1, ticket_id="1")
    payload = _journal_payload([entry])

    for _ in range(repeat_count):
        consume_once("stagehand", _policy(), path=path, modok_call=lambda args: payload)

    assert len(_candidate_rows(path)) == 1


# @spec CTRL-EVT-004
def test_distinct_revisions_produce_distinct_candidates(tmp_path):
    path = tmp_path / "run_state.db"
    payload1 = _journal_payload([_entry(1, ticket_id="1", summary="first version")])
    payload2 = _journal_payload([_entry(2, ticket_id="1", summary="edited version")])

    consume_once("stagehand", _policy(), path=path, modok_call=lambda args: payload1)
    set_cursor("stagehand", 0, path=path)  # force reprocessing from scratch for this test
    consume_once("stagehand", _policy(), path=path, modok_call=lambda args: payload2)

    assert len(_candidate_rows(path)) == 2


# @spec CTRL-EVT-009
def test_admitted_row_carries_author_login(tmp_path):
    path = tmp_path / "run_state.db"
    payload = _journal_payload([_entry(1, ticket_id="1", author_login="dave")])

    consume_once("stagehand", _policy(), path=path, modok_call=lambda args: payload)

    rows = candidates_for_project("stagehand", path=path)
    assert rows[0]["author_login"] == "dave"


# @spec CTRL-EVT-010
def test_candidates_for_project_ordered_by_journal_seq(tmp_path):
    path = tmp_path / "run_state.db"
    payload = _journal_payload(
        [_entry(1, ticket_id="1"), _entry(2, ticket_id="2"), _entry(3, ticket_id="3")]
    )

    consume_once("stagehand", _policy(), path=path, modok_call=lambda args: payload)

    rows = candidates_for_project("stagehand", path=path)
    assert [r["journal_seq"] for r in rows] == [1, 2, 3]


# ---------------------------------------------------------------------------
# Cursor
# ---------------------------------------------------------------------------


# @spec CTRL-EVT-005
def test_cursor_defaults_to_zero(tmp_path):
    path = tmp_path / "run_state.db"
    assert get_cursor("stagehand", path=path) == 0


# @spec CTRL-EVT-006
def test_cursor_advances_to_next_cursor_regardless_of_admission(tmp_path):
    path = tmp_path / "run_state.db"
    payload = _journal_payload(
        [_entry(1, labels=("needs-triage",)), _entry(2, labels=("needs-triage",))],
        next_cursor=2,
    )

    consume_once("stagehand", _policy(), path=path, modok_call=lambda args: payload)

    assert get_cursor("stagehand", path=path) == 2
    assert _candidate_rows(path) == []  # nothing admitted, cursor still moved


# @spec CTRL-EVT-007
def test_gap_detected_does_not_advance_cursor(tmp_path):
    path = tmp_path / "run_state.db"
    set_cursor("stagehand", 5, path=path)
    payload = _journal_payload([], gap_detected=True)

    result = consume_once("stagehand", _policy(), path=path, modok_call=lambda args: payload)

    assert result.needs_reconciliation is True
    assert result.admitted == 0
    assert get_cursor("stagehand", path=path) == 5  # unchanged


# @spec CTRL-EVT-007
def test_invalid_cursor_does_not_advance_cursor(tmp_path):
    path = tmp_path / "run_state.db"
    set_cursor("stagehand", 5, path=path)
    payload = _journal_payload([], invalid_cursor=True)

    result = consume_once("stagehand", _policy(), path=path, modok_call=lambda args: payload)

    assert result.needs_reconciliation is True
    assert get_cursor("stagehand", path=path) == 5
