"""Durable, diagnostic-plane-owned event journal for candidate-triggering
GitHub events. See docs/adr/0008-durable-event-journal.md and
docs/llds/event-journal.md.

@spec SI-JOURNAL-001, SI-JOURNAL-002, SI-JOURNAL-005, SI-JOURNAL-006,
      SI-JOURNAL-007, SI-JOURNAL-008, SI-JOURNAL-009, SI-JOURNAL-010
"""

from __future__ import annotations

import dataclasses
import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from modok.webhook.models import IngestEvent

JOURNAL_PATH = Path("~/.modok/event_journal.db").expanduser()

# Hard storage ceiling only -- see docs/llds/event-journal.md "Scope of
# M1.2a's retention implementation" for why the consumer-aware soft floor
# is deliberately deferred.
MAX_JOURNAL_ROWS = 5_000_000
MAX_JOURNAL_AGE_DAYS = 90


@dataclass(frozen=True)
class JournalReadResult:
    entries: list[dict]
    next_cursor: int | None
    gap_detected: bool = False
    invalid_cursor: bool = False
    earliest_available_cursor: int | None = None


def _connect(path: Path | None) -> sqlite3.Connection:
    journal_path = path if path is not None else JOURNAL_PATH
    journal_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(journal_path))
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS journal (
            journal_seq INTEGER PRIMARY KEY AUTOINCREMENT,
            project_slug TEXT NOT NULL,
            kind TEXT NOT NULL,
            data_json TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_journal_project_seq ON journal(project_slug, journal_seq)"
    )
    return conn


def append_journal_entry(event: IngestEvent, *, path: Path | None = None) -> int:
    """Append one journal row for `event`. Returns the assigned journal_seq.

    Callers must only invoke this for kind == "customer_issue" events --
    the scoping decision is enforced at the run_ingest_event call site
    (docs/llds/event-journal.md), not inside this module. A failure here
    must propagate uncaught so the calling poll-cycle batch's sync cursor
    does not advance (SI-JOURNAL-004).
    """
    conn = _connect(path)
    try:
        data_dict = dataclasses.asdict(event.data) if event.data is not None else None
        cursor = conn.execute(
            "INSERT INTO journal (project_slug, kind, data_json, created_at) VALUES (?, ?, ?, ?)",
            (
                event.project_slug,
                event.kind,
                json.dumps(data_dict),
                datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            ),
        )
        conn.commit()
        assert cursor.lastrowid is not None
        return cursor.lastrowid
    finally:
        conn.close()


def read_since(
    project_slug: str,
    since_cursor: int,
    *,
    limit: int = 1000,
    path: Path | None = None,
) -> JournalReadResult:
    """Read journal rows for `project_slug` after `since_cursor`.

    Three outcomes (docs/adr/0008): normal (possibly empty, if genuinely
    caught up), gap_detected (rows before the requested position were
    pruned), invalid_cursor (the requested position cannot correspond to
    any real past state for this project).
    """
    conn = _connect(path)
    try:
        if since_cursor < 0:
            return JournalReadResult(entries=[], next_cursor=None, invalid_cursor=True)

        max_row = conn.execute(
            "SELECT MAX(journal_seq) FROM journal WHERE project_slug = ?", (project_slug,)
        ).fetchone()
        max_seq = max_row[0] if max_row and max_row[0] is not None else 0

        if since_cursor > max_seq:
            return JournalReadResult(entries=[], next_cursor=None, invalid_cursor=True)

        min_row = conn.execute(
            "SELECT MIN(journal_seq) FROM journal WHERE project_slug = ?", (project_slug,)
        ).fetchone()
        min_seq = min_row[0] if min_row and min_row[0] is not None else None

        if since_cursor != 0 and min_seq is not None and since_cursor < min_seq - 1:
            return JournalReadResult(
                entries=[],
                next_cursor=None,
                gap_detected=True,
                earliest_available_cursor=min_seq,
            )

        rows = conn.execute(
            "SELECT journal_seq, kind, data_json, created_at FROM journal "
            "WHERE project_slug = ? AND journal_seq > ? ORDER BY journal_seq ASC LIMIT ?",
            (project_slug, since_cursor, limit),
        ).fetchall()

        entries = [
            {
                "journal_seq": row[0],
                "kind": row[1],
                "data": json.loads(row[2]),
                "created_at": row[3],
            }
            for row in rows
        ]
        next_cursor = entries[-1]["journal_seq"] if entries else since_cursor
        return JournalReadResult(entries=entries, next_cursor=next_cursor)
    finally:
        conn.close()


def prune_journal(
    *,
    max_rows: int = MAX_JOURNAL_ROWS,
    max_age_days: int = MAX_JOURNAL_AGE_DAYS,
    path: Path | None = None,
) -> int:
    """Enforce the hard storage ceiling. Returns the number of rows deleted.

    Caller (the GitHub poll cycle) is responsible for printing a visible
    stderr warning when the return value is nonzero -- see SI-JOURNAL-011.
    """
    conn = _connect(path)
    try:
        pruned = 0

        total = conn.execute("SELECT COUNT(*) FROM journal").fetchone()[0]
        if total > max_rows:
            excess = total - max_rows
            cur = conn.execute(
                "DELETE FROM journal WHERE journal_seq IN "
                "(SELECT journal_seq FROM journal ORDER BY journal_seq ASC LIMIT ?)",
                (excess,),
            )
            pruned += cur.rowcount

        cutoff = (datetime.now(timezone.utc) - timedelta(days=max_age_days)).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
        cur = conn.execute("DELETE FROM journal WHERE created_at < ?", (cutoff,))
        pruned += cur.rowcount

        conn.commit()
        return pruned
    finally:
        conn.close()
