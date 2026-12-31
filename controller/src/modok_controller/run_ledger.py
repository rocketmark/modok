"""Run Ledger & Authorization Gate. See docs/adr/0003-sqlite-run-state.md,
docs/adr/0009-revision-specific-authorization.md, docs/llds/ctrl-run-ledger.md.

Detection (candidate_events, M1.2b) already decided "worth evaluating."
This module decides, and re-decides at every subsequent call boundary,
"approved to run" -- never trusted once and assumed forever.

@spec CTRL-RUN-001 through CTRL-RUN-018
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from modok_controller.policy import ActorType, ProjectPolicy, is_authorized_actor

RUN_STATE_PATH = Path("~/.modok/controller/run_state.db").expanduser()

# Full state set declared now (matching MODOK-Evolution-Plan.md Section 4);
# PLANNING/READY/ESCALATED are forward-declared for M5, not reachable via
# transition() in M1 since nothing produces them yet -- see the LLD.
ALL_STATES = frozenset(
    {
        "RECEIVED", "AUTHORIZED", "PLANNING", "READY", "EXECUTING", "VERIFYING",
        "REVIEW_READY", "COMPLETED", "REJECTED", "BLOCKED", "RETRY_WAIT",
        "ESCALATED", "FAILED", "CANCELLED",
    }
)

TRANSITIONS: dict[str, set[str]] = {
    "RECEIVED": {"AUTHORIZED", "REJECTED"},
    "AUTHORIZED": {"EXECUTING", "BLOCKED", "CANCELLED"},
    "EXECUTING": {"VERIFYING", "FAILED", "RETRY_WAIT", "BLOCKED"},
    "RETRY_WAIT": {"EXECUTING"},
    "VERIFYING": {"REVIEW_READY", "FAILED"},
    "REVIEW_READY": {"COMPLETED"},
}

TERMINAL_STATES = frozenset({"COMPLETED", "REJECTED", "FAILED", "CANCELLED", "BLOCKED"})


class InvalidTransitionError(Exception):
    """Raised when a requested state transition has no edge in TRANSITIONS."""


@dataclass(frozen=True)
class LiveIssueState:
    """What a real GitHub API call would return. Injected by the caller --
    the real fetch implementation is deferred (CTRL-RUN-019), blocked on
    provisioning the controller's own GitHub bot token."""

    actor_login: str
    actor_type: ActorType
    content_hash: str
    label_present: bool


@dataclass(frozen=True)
class ExecGateOutcome:
    blocked: bool
    reason: str | None = None


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _connect(path: Path | None) -> sqlite3.Connection:
    db_path = path if path is not None else RUN_STATE_PATH
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS runs (
            run_id TEXT PRIMARY KEY,
            admission_key TEXT NOT NULL UNIQUE,
            project_slug TEXT NOT NULL,
            repo TEXT NOT NULL,
            ticket_id TEXT NOT NULL,
            state TEXT NOT NULL,
            pinned_content_hash TEXT NOT NULL,
            issue_author TEXT,
            authorizing_actor TEXT,
            authorization_evidence TEXT,
            lease_owner TEXT,
            lease_expires_at TEXT,
            retry_count INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            blocked_reason TEXT
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS run_transitions (
            run_id TEXT NOT NULL,
            from_state TEXT NOT NULL,
            to_state TEXT NOT NULL,
            reason TEXT,
            at TEXT NOT NULL
        )
        """
    )
    return conn


def create_run_from_candidate(
    *,
    admission_key: str,
    project_slug: str,
    repo: str,
    ticket_id: str,
    pinned_content_hash: str,
    issue_author: str | None = None,
    path: Path | None = None,
) -> str:
    """CTRL-RUN-001, CTRL-RUN-002 -- exactly one run per admission_key,
    regardless of how many times this is called for the same key."""
    conn = _connect(path)
    try:
        existing = conn.execute(
            "SELECT run_id FROM runs WHERE admission_key = ?", (admission_key,)
        ).fetchone()
        if existing:
            return existing[0]

        run_id = str(uuid.uuid4())
        now = _now()
        conn.execute(
            "INSERT INTO runs (run_id, admission_key, project_slug, repo, ticket_id, state, "
            "pinned_content_hash, issue_author, retry_count, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, 'RECEIVED', ?, ?, 0, ?, ?)",
            (run_id, admission_key, project_slug, repo, ticket_id, pinned_content_hash, issue_author, now, now),
        )
        conn.commit()
        return run_id
    finally:
        conn.close()


def get_run(run_id: str, *, path: Path | None = None) -> dict | None:
    conn = _connect(path)
    try:
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        if row is None:
            return None
        result = dict(row)
        if result.get("authorization_evidence"):
            result["authorization_evidence"] = json.loads(result["authorization_evidence"])
        return result
    finally:
        conn.close()


def transition(run_id: str, to_state: str, *, reason: str | None = None, path: Path | None = None) -> None:
    """CTRL-RUN-003, CTRL-RUN-004, CTRL-RUN-005 -- validated against
    TRANSITIONS; terminal states (TERMINAL_STATES) have no outgoing edges
    at all, so any attempted transition from one always raises."""
    conn = _connect(path)
    try:
        row = conn.execute("SELECT state FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        if row is None:
            raise InvalidTransitionError(f"no such run: {run_id}")
        from_state = row[0]

        allowed = TRANSITIONS.get(from_state, set())
        if to_state not in allowed:
            raise InvalidTransitionError(f"no edge {from_state} -> {to_state}")

        now = _now()
        conn.execute(
            "UPDATE runs SET state = ?, updated_at = ? WHERE run_id = ?", (to_state, now, run_id)
        )
        conn.execute(
            "INSERT INTO run_transitions (run_id, from_state, to_state, reason, at) VALUES (?, ?, ?, ?, ?)",
            (run_id, from_state, to_state, reason, now),
        )
        conn.commit()
    finally:
        conn.close()


def _reject(run_id: str, reason: str, *, path: Path | None) -> None:
    conn = _connect(path)
    try:
        conn.execute(
            "UPDATE runs SET blocked_reason = ? WHERE run_id = ?", (reason, run_id)
        )
        conn.commit()
    finally:
        conn.close()
    transition(run_id, "REJECTED", reason=reason, path=path)


# @spec CTRL-EXEC-006
def block_run(run_id: str, reason: str, *, path: Path | None = None) -> None:
    """M4.4: a well-characterized blocked result (model said "blocked",
    or a needs_more_context request could not be satisfied) -- never an
    unverified change pretending to be something else."""
    conn = _connect(path)
    try:
        conn.execute("UPDATE runs SET blocked_reason = ? WHERE run_id = ?", (reason, run_id))
        conn.commit()
    finally:
        conn.close()
    transition(run_id, "BLOCKED", reason=reason, path=path)


# @spec CTRL-EXEC-006
def fail_run(run_id: str, reason: str, *, path: Path | None = None) -> None:
    """M4.4: repair attempts exhausted without a passing patch."""
    conn = _connect(path)
    try:
        conn.execute("UPDATE runs SET blocked_reason = ? WHERE run_id = ?", (reason, run_id))
        conn.commit()
    finally:
        conn.close()
    transition(run_id, "FAILED", reason=reason, path=path)


# @spec CTRL-EXEC-005
def increment_retry_count(run_id: str, *, path: Path | None = None) -> int:
    """M4.4: bounds the number of repair attempts a run gets -- read back
    by _advance_run before trying another EXECUTING attempt."""
    conn = _connect(path)
    try:
        conn.execute(
            "UPDATE runs SET retry_count = retry_count + 1 WHERE run_id = ?", (run_id,)
        )
        conn.commit()
        return conn.execute(
            "SELECT retry_count FROM runs WHERE run_id = ?", (run_id,)
        ).fetchone()[0]
    finally:
        conn.close()


def authorize(
    run_id: str, policy: ProjectPolicy, live: LiveIssueState, *, path: Path | None = None
) -> None:
    """First gate, RECEIVED -> AUTHORIZED | REJECTED. CTRL-RUN-006 through 010."""
    run = get_run(run_id, path=path)
    assert run is not None

    if not live.label_present:
        _reject(run_id, "label not present", path=path)
        return
    if live.content_hash != run["pinned_content_hash"]:
        _reject(run_id, "stale: content changed since detection", path=path)
        return
    if not is_authorized_actor(live.actor_login, live.actor_type, policy):
        _reject(run_id, "actor not authorized", path=path)
        return

    evidence = json.dumps({"actor": live.actor_login, "checked_at": _now(), "content_hash": live.content_hash})
    conn = _connect(path)
    try:
        conn.execute(
            "UPDATE runs SET authorizing_actor = ?, authorization_evidence = ? WHERE run_id = ?",
            (live.actor_login, evidence, run_id),
        )
        conn.commit()
    finally:
        conn.close()
    transition(run_id, "AUTHORIZED", reason="authorized", path=path)


def check_before_execution(
    run_id: str, live: LiveIssueState, *, path: Path | None = None
) -> ExecGateOutcome:
    """Second gate -- AUTHORIZED -> EXECUTING, and re-checked at every
    subsequent capability/worker-call boundary during EXECUTING/VERIFYING
    by calling this again before each call. CTRL-RUN-011 through 014."""
    run = get_run(run_id, path=path)
    assert run is not None
    current_state = run["state"]

    if not live.label_present:
        if current_state == "AUTHORIZED":
            transition(run_id, "CANCELLED", reason="revoked before execution", path=path)
        else:
            conn = _connect(path)
            try:
                conn.execute("UPDATE runs SET blocked_reason = ? WHERE run_id = ?", ("revoked", run_id))
                conn.commit()
            finally:
                conn.close()
            transition(run_id, "BLOCKED", reason="revoked", path=path)
        return ExecGateOutcome(blocked=True, reason="revoked")

    if live.content_hash != run["pinned_content_hash"]:
        # CTRL-RUN-013: same treatment (BLOCKED) regardless of phase --
        # a material change after authorization invalidates it outright.
        reason = "stale: content changed after authorization"
        conn = _connect(path)
        try:
            conn.execute("UPDATE runs SET blocked_reason = ? WHERE run_id = ?", (reason, run_id))
            conn.commit()
        finally:
            conn.close()
        transition(run_id, "BLOCKED", reason=reason, path=path)
        return ExecGateOutcome(blocked=True, reason=reason)

    if current_state == "AUTHORIZED":
        transition(run_id, "EXECUTING", reason="execution gate passed", path=path)

    return ExecGateOutcome(blocked=False)


def acquire_lease(run_id: str, owner: str, *, ttl_seconds: int, path: Path | None = None) -> bool:
    """CTRL-RUN-016, CTRL-RUN-017."""
    conn = _connect(path)
    try:
        row = conn.execute(
            "SELECT lease_owner, lease_expires_at FROM runs WHERE run_id = ?", (run_id,)
        ).fetchone()
        if row is None:
            return False
        lease_owner, lease_expires_at = row

        if lease_owner is not None and lease_owner != owner:
            if lease_expires_at and datetime.strptime(lease_expires_at, "%Y-%m-%dT%H:%M:%SZ").replace(
                tzinfo=timezone.utc
            ) > datetime.now(timezone.utc):
                return False  # still held by someone else, not expired

        new_expiry = (datetime.now(timezone.utc) + timedelta(seconds=ttl_seconds)).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
        conn.execute(
            "UPDATE runs SET lease_owner = ?, lease_expires_at = ? WHERE run_id = ?",
            (owner, new_expiry, run_id),
        )
        conn.commit()
        return True
    finally:
        conn.close()


def release_lease(run_id: str, *, path: Path | None = None) -> None:
    """CTRL-RUN-018."""
    conn = _connect(path)
    try:
        conn.execute(
            "UPDATE runs SET lease_owner = NULL, lease_expires_at = NULL WHERE run_id = ?", (run_id,)
        )
        conn.commit()
    finally:
        conn.close()
