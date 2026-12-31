"""Candidate-Event Consumer. See docs/adr/0004-event-handoff-and-authorization.md,
docs/adr/0008-durable-event-journal.md, docs/llds/ctrl-candidate-events.md.

Detection is not authorization: admitting a row here means "worth
evaluating," never "approved to run." The full authorization check lives
in M1.3, checked fresh against live GitHub state regardless of what this
stage decided.

@spec CTRL-EVT-001, CTRL-EVT-002, CTRL-EVT-003, CTRL-EVT-004,
      CTRL-EVT-005, CTRL-EVT-006, CTRL-EVT-007
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from modok_controller.modok_cli import call_modok_json
from modok_controller.policy import ProjectPolicy

RUN_STATE_PATH = Path("~/.modok/controller/run_state.db").expanduser()


@dataclass(frozen=True)
class ConsumeResult:
    admitted: int
    needs_reconciliation: bool
    cursor_advanced_to: int | None


def _connect(path: Path | None) -> sqlite3.Connection:
    db_path = path if path is not None else RUN_STATE_PATH
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS candidate_events (
            admission_key TEXT PRIMARY KEY,
            project_slug TEXT NOT NULL,
            ticket_id TEXT NOT NULL,
            content_hash TEXT NOT NULL,
            journal_seq INTEGER NOT NULL,
            author_login TEXT,
            created_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS journal_cursors (
            project_slug TEXT PRIMARY KEY,
            last_cursor INTEGER NOT NULL
        )
        """
    )
    return conn


def content_hash(data: dict) -> str:
    """CTRL-EVT-002 -- deterministic SHA-256 of the fields that define a
    distinct "revision" of an issue for admission-key purposes."""
    canonical = json.dumps(
        {
            "summary": data.get("summary"),
            "raw_text": data.get("raw_text"),
            "labels": sorted(data.get("labels", [])),
            "status": data.get("status"),
        },
        sort_keys=True,
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def get_cursor(project_slug: str, *, path: Path | None = None) -> int:
    # @spec CTRL-EVT-005
    conn = _connect(path)
    try:
        row = conn.execute(
            "SELECT last_cursor FROM journal_cursors WHERE project_slug = ?", (project_slug,)
        ).fetchone()
        return row[0] if row else 0
    finally:
        conn.close()


def set_cursor(project_slug: str, cursor: int, *, path: Path | None = None) -> None:
    conn = _connect(path)
    try:
        conn.execute(
            "INSERT INTO journal_cursors (project_slug, last_cursor) VALUES (?, ?) "
            "ON CONFLICT(project_slug) DO UPDATE SET last_cursor = excluded.last_cursor",
            (project_slug, cursor),
        )
        conn.commit()
    finally:
        conn.close()


def consume_once(
    project_slug: str,
    policy: ProjectPolicy,
    *,
    path: Path | None = None,
    modok_call: Callable[[list[str]], dict] = call_modok_json,
) -> ConsumeResult:
    cursor = get_cursor(project_slug, path=path)
    payload = modok_call(["events", "--project", project_slug, "--since-cursor", str(cursor)])

    # @spec CTRL-EVT-007 -- never advance past what we cannot trust
    if payload.get("gap_detected") or payload.get("invalid_cursor"):
        return ConsumeResult(admitted=0, needs_reconciliation=True, cursor_advanced_to=None)

    conn = _connect(path)
    admitted = 0
    try:
        for entry in payload["entries"]:
            # @spec CTRL-EVT-001
            if entry["kind"] != "customer_issue":
                continue
            data = entry["data"]
            if policy.trigger_label not in data.get("labels", []):
                continue

            hash_ = content_hash(data)
            admission_key = f"{policy.repo}:{data['ticket_id']}:{hash_}"
            cur = conn.execute(
                "INSERT OR IGNORE INTO candidate_events "
                "(admission_key, project_slug, ticket_id, content_hash, journal_seq, author_login, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    admission_key,
                    project_slug,
                    data["ticket_id"],
                    hash_,
                    entry["journal_seq"],
                    data.get("author_login"),
                    entry["created_at"],
                ),
            )
            if cur.rowcount:
                admitted += 1
        conn.commit()
    finally:
        conn.close()

    # @spec CTRL-EVT-006 -- advance past every entry seen, admitted or not
    next_cursor = payload.get("next_cursor")
    if next_cursor is not None:
        set_cursor(project_slug, next_cursor, path=path)

    return ConsumeResult(admitted=admitted, needs_reconciliation=False, cursor_advanced_to=next_cursor)


def candidates_for_project(project_slug: str, *, path: Path | None = None) -> list[dict]:
    """All admitted candidate_events rows for a project -- the orchestrator's
    (M1.4) input set for creating/advancing runs."""
    conn = _connect(path)
    try:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM candidate_events WHERE project_slug = ? ORDER BY journal_seq ASC",
            (project_slug,),
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()
