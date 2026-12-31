"""Tests for modok.ingestion.event_journal.
Written before implementation (Phase 5). Each test cites its EARS spec via @spec.
"""

from __future__ import annotations

from hypothesis import given, settings
from hypothesis import strategies as st

from modok.ingestion.event_journal import (
    append_journal_entry,
    prune_journal,
    read_since,
)
from modok.webhook.models import CustomerIssueData, IngestEvent


def _issue_event(project_slug="stagehand", ticket_id="1"):
    return IngestEvent(
        kind="customer_issue",
        project_slug=project_slug,
        data=CustomerIssueData(
            ticket_id=ticket_id,
            summary="test issue",
            raw_text="body",
            status="open",
            source_system="github",
        ),
    )


# ---------------------------------------------------------------------------
# Append
# ---------------------------------------------------------------------------


# @spec SI-JOURNAL-001
def test_customer_issue_event_is_appended(tmp_path):
    path = tmp_path / "journal.db"
    seq = append_journal_entry(_issue_event(), path=path)
    assert seq is not None

    result = read_since("stagehand", 0, path=path)
    assert len(result.entries) == 1
    assert result.entries[0]["kind"] == "customer_issue"


# @spec SI-JOURNAL-002
def test_journal_seq_strictly_increasing(tmp_path):
    path = tmp_path / "journal.db"
    seq1 = append_journal_entry(_issue_event(ticket_id="1"), path=path)
    seq2 = append_journal_entry(_issue_event(ticket_id="2"), path=path)
    seq3 = append_journal_entry(_issue_event(ticket_id="3"), path=path)

    assert seq1 < seq2 < seq3


# ---------------------------------------------------------------------------
# Read
# ---------------------------------------------------------------------------


# @spec SI-JOURNAL-005
def test_read_since_returns_only_rows_after_cursor(tmp_path):
    path = tmp_path / "journal.db"
    seq1 = append_journal_entry(_issue_event(ticket_id="1"), path=path)
    append_journal_entry(_issue_event(ticket_id="2"), path=path)
    append_journal_entry(_issue_event(ticket_id="3"), path=path)

    result = read_since("stagehand", seq1, path=path)
    tickets = [e["data"]["ticket_id"] for e in result.entries]
    assert tickets == ["2", "3"]


# @spec SI-JOURNAL-005
def test_read_since_scoped_to_project(tmp_path):
    path = tmp_path / "journal.db"
    append_journal_entry(_issue_event(project_slug="stagehand", ticket_id="1"), path=path)
    append_journal_entry(_issue_event(project_slug="other-project", ticket_id="2"), path=path)

    result = read_since("stagehand", 0, path=path)
    assert len(result.entries) == 1
    assert result.entries[0]["data"]["ticket_id"] == "1"


# @spec SI-JOURNAL-006
def test_gap_detected_when_cursor_before_retained_window(tmp_path):
    path = tmp_path / "journal.db"
    seq1 = append_journal_entry(_issue_event(ticket_id="1"), path=path)
    append_journal_entry(_issue_event(ticket_id="2"), path=path)
    seq3 = append_journal_entry(_issue_event(ticket_id="3"), path=path)

    # Simulate pruning: delete rows 1 and 2 directly, leaving only row 3 --
    # a genuine gap for a consumer whose cursor is still at (or before) row 1,
    # since the very next row it needs (row 2) is no longer retained.
    import sqlite3

    conn = sqlite3.connect(str(path))
    conn.execute("DELETE FROM journal WHERE journal_seq < ?", (seq3,))
    conn.commit()
    conn.close()

    result = read_since("stagehand", seq1, path=path)
    assert result.gap_detected is True
    assert result.entries == []
    assert result.earliest_available_cursor == seq3


# @spec SI-JOURNAL-007
def test_zero_cursor_never_gap_even_after_pruning(tmp_path):
    path = tmp_path / "journal.db"
    append_journal_entry(_issue_event(ticket_id="1"), path=path)
    seq2 = append_journal_entry(_issue_event(ticket_id="2"), path=path)

    import sqlite3

    conn = sqlite3.connect(str(path))
    conn.execute("DELETE FROM journal WHERE journal_seq < ?", (seq2,))
    conn.commit()
    conn.close()

    result = read_since("stagehand", 0, path=path)
    assert result.gap_detected is False


# @spec SI-JOURNAL-008
def test_invalid_cursor_when_beyond_max_seq(tmp_path):
    path = tmp_path / "journal.db"
    seq1 = append_journal_entry(_issue_event(ticket_id="1"), path=path)

    result = read_since("stagehand", seq1 + 1000, path=path)
    assert result.invalid_cursor is True
    assert result.gap_detected is False
    assert result.entries == []


# @spec SI-JOURNAL-008
def test_invalid_cursor_when_negative(tmp_path):
    path = tmp_path / "journal.db"
    append_journal_entry(_issue_event(ticket_id="1"), path=path)

    result = read_since("stagehand", -1, path=path)
    assert result.invalid_cursor is True


# @spec SI-JOURNAL-009
@settings(max_examples=50)
@given(
    tickets=st.lists(st.text(alphabet="123456789", min_size=1, max_size=3), min_size=1, max_size=20),
)
def test_read_since_exact_for_any_cursor_no_pruning(tmp_path_factory, tickets):
    path = tmp_path_factory.mktemp("journal") / "journal.db"
    seqs = [append_journal_entry(_issue_event(ticket_id=t), path=path) for t in tickets]

    for cursor in [0, *seqs]:
        result = read_since("stagehand", cursor, path=path, limit=10_000)
        expected_count = len([s for s in seqs if s > cursor])
        assert len(result.entries) == expected_count
        assert result.gap_detected is False
        assert result.invalid_cursor is False


# ---------------------------------------------------------------------------
# Retention
# ---------------------------------------------------------------------------


# @spec SI-JOURNAL-010
def test_prune_journal_removes_rows_older_than_max_age(tmp_path):
    import sqlite3

    path = tmp_path / "journal.db"
    append_journal_entry(_issue_event(ticket_id="1"), path=path)

    conn = sqlite3.connect(str(path))
    conn.execute("UPDATE journal SET created_at = '2000-01-01T00:00:00Z'")
    conn.commit()
    conn.close()

    pruned = prune_journal(path=path, max_age_days=90, max_rows=5_000_000)
    assert pruned == 1

    result = read_since("stagehand", 0, path=path)
    assert result.entries == []


# @spec SI-JOURNAL-010
def test_prune_journal_removes_oldest_rows_in_excess_of_max_rows(tmp_path):
    path = tmp_path / "journal.db"
    seqs = [append_journal_entry(_issue_event(ticket_id=str(i)), path=path) for i in range(5)]

    pruned = prune_journal(path=path, max_age_days=90_000, max_rows=3)
    assert pruned == 2

    result = read_since("stagehand", 0, path=path, limit=10)
    remaining = [e["journal_seq"] for e in result.entries]
    assert remaining == seqs[2:]


# @spec SI-JOURNAL-010
def test_prune_journal_returns_zero_when_nothing_to_prune(tmp_path):
    path = tmp_path / "journal.db"
    append_journal_entry(_issue_event(ticket_id="1"), path=path)

    pruned = prune_journal(path=path, max_age_days=90, max_rows=5_000_000)
    assert pruned == 0
