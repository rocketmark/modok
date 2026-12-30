"""GitHub Reporter -- the controller's sole writer of execution-run
comments. See docs/adr/0005-github-reporting-split.md,
docs/adr/0010-github-publication-reconciliation.md,
docs/llds/ctrl-github-reporter.md.

A local record of "I posted this" never substitutes for checking GitHub's
own state before writing -- the gap a local-only record can't close is a
crash between the API call succeeding and the local commit.

@spec CTRL-GH-001 through CTRL-GH-009
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Protocol

RUN_STATE_PATH = Path("~/.modok/controller/run_state.db").expanduser()


class CheckOutcome(Enum):
    FOUND = "found"
    NOT_FOUND = "not_found"
    UNCERTAIN = "uncertain"


@dataclass(frozen=True)
class PublishOutcome:
    status: str  # "already_published" | "posted" | "uncertain_blocked"


class GitHubApi(Protocol):
    def list_comments(self, repo: str, issue_number: str) -> list[str]: ...
    def post_comment(self, repo: str, issue_number: str, body: str) -> None: ...


def build_marker(run_id: str, milestone: str) -> str:
    # @spec CTRL-GH-001
    return f"<!-- modok-controller:run={run_id}:milestone={milestone} -->"


def _run_fragment(run_id: str) -> str:
    return f"modok-controller:run={run_id}"


def check_existing(
    github_api: GitHubApi, repo: str, issue_number: str, marker: str
) -> CheckOutcome:
    """CTRL-GH-002, 003, 004, 005."""
    try:
        comments = github_api.list_comments(repo, issue_number)
    except Exception:
        return CheckOutcome.UNCERTAIN

    run_fragment = marker.split(":milestone=")[0].removeprefix("<!-- ")
    for body in comments:
        if marker in body:
            return CheckOutcome.FOUND
    for body in comments:
        if run_fragment in body:
            # Same run referenced, but not the exact full marker -- an
            # ambiguous/malformed match. Never treated as FOUND.
            return CheckOutcome.UNCERTAIN
    return CheckOutcome.NOT_FOUND


def _connect(path: Path | None) -> sqlite3.Connection:
    db_path = path if path is not None else RUN_STATE_PATH
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS publications (
            run_id TEXT NOT NULL,
            milestone TEXT NOT NULL,
            published_at TEXT NOT NULL,
            PRIMARY KEY (run_id, milestone)
        )
        """
    )
    return conn


def is_already_published(run_id: str, milestone: str, *, path: Path | None = None) -> bool:
    conn = _connect(path)
    try:
        row = conn.execute(
            "SELECT 1 FROM publications WHERE run_id = ? AND milestone = ?", (run_id, milestone)
        ).fetchone()
        return row is not None
    finally:
        conn.close()


def _record_published(run_id: str, milestone: str, path: Path | None) -> None:
    conn = _connect(path)
    try:
        conn.execute(
            "INSERT OR IGNORE INTO publications (run_id, milestone, published_at) VALUES (?, ?, ?)",
            (run_id, milestone, datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")),
        )
        conn.commit()
    finally:
        conn.close()


def publish_milestone(
    run_id: str,
    repo: str,
    issue_number: str,
    milestone: str,
    body: str,
    github_api: GitHubApi,
    *,
    path: Path | None = None,
) -> PublishOutcome:
    """CTRL-GH-006, 007, 008, 009."""
    if is_already_published(run_id, milestone, path=path):
        return PublishOutcome(status="already_published")

    marker = build_marker(run_id, milestone)
    outcome = check_existing(github_api, repo, issue_number, marker)

    if outcome == CheckOutcome.FOUND:
        _record_published(run_id, milestone, path)
        return PublishOutcome(status="already_published")

    if outcome == CheckOutcome.UNCERTAIN:
        return PublishOutcome(status="uncertain_blocked")

    # NOT_FOUND -- the only outcome that permits a write.
    github_api.post_comment(repo, issue_number, f"{body}\n\n{marker}")
    _record_published(run_id, milestone, path)
    return PublishOutcome(status="posted")
