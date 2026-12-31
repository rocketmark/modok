"""Draft PR publication (M4.5) -- the final step: open a draft PR only
after required checks succeed (REVIEW_READY was only reached because
VERIFYING already passed), linked to the issue and provenance. Human
review and merge remain mandatory -- this module only ever opens a DRAFT
PR; it never marks one ready for review and never merges.

PRODUCTION_EXECUTION_ENABLED is a hard, code-level gate, False until
issue #45's live-GitHub-integration verification is complete. This is
deliberately not "nobody happened to wire this up yet" -- opening a PR
against a real repository is the single most consequential, hardest-to-
undo action this system can take, and gets an explicit, auditable
on/off switch independent of whatever call graph reaches it.
open_draft_pr raises rather than silently no-opping when the gate is
closed, so a caller can never mistake a skipped PR for a successful one.

@spec CTRL-PR-001 through CTRL-PR-007
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol

# _connect is private to github_reporter.py, reused deliberately: this
# module writes to the exact same `publications` table (a different
# milestone value, "draft_pr"), not a parallel schema.
from modok_controller.github_reporter import PublishOutcome, _connect

#: Hard gate. Flip only once issue #45's live GitHub integration
#: verification is complete -- never as a side effect of this milestone.
PRODUCTION_EXECUTION_ENABLED = False


class ProductionExecutionDisabledError(Exception):
    """Raised by open_draft_pr whenever PRODUCTION_EXECUTION_ENABLED is
    False -- never silently skipped."""


@dataclass(frozen=True)
class TaskResult:
    """The task-result envelope from MODOK-Evolution-Plan.md §4: status,
    changed paths, commands actually executed, verified outcome, evidence
    pointers, unresolved concerns, and a proposed next action -- never a
    permit to take that action by itself."""
    schema_version: int
    run_id: str
    status: str  # "completed" | "failed" | "blocked"
    changed_paths: tuple[str, ...]
    commands_executed: tuple[str, ...]
    verified: bool
    evidence_pointers: tuple[str, ...]
    unresolved_concerns: tuple[str, ...]
    proposed_next_action: str


class GitHubPrApi(Protocol):
    def list_pull_requests(self, repo: str, head_branch: str) -> list[dict]: ...
    def create_pull_request(
        self, repo: str, head_branch: str, base_branch: str, title: str, body: str, *, draft: bool
    ) -> str: ...  # returns the PR URL


def build_pr_marker(run_id: str) -> str:
    # @spec CTRL-PR-001
    return f"<!-- modok-controller:run={run_id}:pr -->"


def build_pr_body(task_result: TaskResult, issue_number: str, marker: str) -> str:
    # @spec CTRL-PR-002
    lines = [
        f"Resolves #{issue_number}.",
        "",
        f"**Status:** {task_result.status}",
        f"**Verified:** {'yes' if task_result.verified else 'no'}",
        "",
        "**Changed paths:**",
        *(f"- `{p}`" for p in task_result.changed_paths),
        "",
        "**Commands executed:**",
        *(f"- `{c}`" for c in task_result.commands_executed),
    ]
    if task_result.unresolved_concerns:
        lines += ["", "**Unresolved concerns:**", *(f"- {c}" for c in task_result.unresolved_concerns)]
    lines += ["", task_result.proposed_next_action, "", marker]
    return "\n".join(lines)


def is_already_opened(run_id: str, *, path: Path | None = None) -> bool:
    # @spec CTRL-PR-004
    conn = _connect(path)
    try:
        row = conn.execute(
            "SELECT 1 FROM publications WHERE run_id = ? AND milestone = 'draft_pr'", (run_id,)
        ).fetchone()
        return row is not None
    finally:
        conn.close()


def _record_opened(run_id: str, *, path: Path | None) -> None:
    conn = _connect(path)
    try:
        conn.execute(
            "INSERT OR IGNORE INTO publications (run_id, milestone, published_at) VALUES (?, 'draft_pr', ?)",
            (run_id, datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")),
        )
        conn.commit()
    finally:
        conn.close()


# @spec CTRL-PR-003, CTRL-PR-005, CTRL-PR-006, CTRL-PR-007
def open_draft_pr(
    run_id: str,
    repo: str,
    issue_number: str,
    head_branch: str,
    base_branch: str,
    task_result: TaskResult,
    github_api: GitHubPrApi,
    *,
    path: Path | None = None,
) -> PublishOutcome:
    """Opens a draft PR exactly once per run_id, linked to the issue and
    carrying the task-result envelope as provenance. Raises
    ProductionExecutionDisabledError, making no API call at all, unless
    PRODUCTION_EXECUTION_ENABLED is True."""
    if not PRODUCTION_EXECUTION_ENABLED:
        raise ProductionExecutionDisabledError(
            "production execution is disabled pending issue #45 "
            "(live GitHub integration verification)"
        )

    if is_already_opened(run_id, path=path):
        return PublishOutcome(status="already_published")

    marker = build_pr_marker(run_id)
    try:
        existing = github_api.list_pull_requests(repo, head_branch)
    except Exception:
        return PublishOutcome(status="uncertain_blocked")

    for pr in existing:
        if marker in (pr.get("body") or ""):
            _record_opened(run_id, path=path)
            return PublishOutcome(status="already_published")

    body = build_pr_body(task_result, issue_number, marker)
    title = f"modok: {task_result.proposed_next_action}"[:200]
    github_api.create_pull_request(repo, head_branch, base_branch, title, body, draft=True)
    _record_opened(run_id, path=path)
    return PublishOutcome(status="posted")
