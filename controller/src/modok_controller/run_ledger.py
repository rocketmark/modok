"""Run Ledger & Authorization Gate. See docs/adr/0003-sqlite-run-state.md,
docs/adr/0009-revision-specific-authorization.md, docs/llds/ctrl-run-ledger.md.

Detection (candidate_events, M1.2b) already decided "worth evaluating."
This module decides, and re-decides at every subsequent call boundary,
"approved to run" -- never trusted once and assumed forever.

@spec CTRL-RUN-001 through CTRL-RUN-018
"""

from __future__ import annotations

import json
import shutil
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
    # M4F: found during this milestone's own tests-first implementation,
    # not introduced by it -- a genuine, pre-existing latent bug. No
    # prior milestone's test suite ever drove a real VERIFYING failure
    # through the actual orchestrator+transition() integration path
    # (test_orchestrator.py has no "VERIFYING" reference at all before
    # this milestone); orchestrator.py's own VERIFYING branch has always
    # called transition(run_id, "RETRY_WAIT", ...) and block_run(...)
    # (-> BLOCKED) on a failed verification, neither of which this dict
    # declared as a valid edge from VERIFYING -- every real verification
    # failure would have raised InvalidTransitionError. docs/llds/
    # ctrl-run-ledger.md's documented "VERIFYING -> REVIEW_READY | FAILED"
    # was equally stale; corrected alongside this fix, not left
    # contradicting the code it describes.
    "VERIFYING": {"REVIEW_READY", "FAILED", "RETRY_WAIT", "BLOCKED"},
    "REVIEW_READY": {"COMPLETED"},
    # M4G (ADR-0016's correction to its own Decision 1; docs/llds/
    # ctrl-resource-guard.md): one new, narrowly-gated edge. The ONLY
    # caller in this codebase that invokes transition(run_id, "EXECUTING")
    # against a BLOCKED run is resume_from_budget_extension below, which
    # checks blocked_reason and an authorized budget_extensions record
    # before ever reaching this edge -- BLOCKED is still terminal from
    # every other call site's point of view (CTRL-RUN-031).
    "BLOCKED": {"EXECUTING"},
}

TERMINAL_STATES = frozenset({"COMPLETED", "REJECTED", "FAILED", "CANCELLED", "BLOCKED"})

# M4G: the only blocked_reason PREFIXES resume_from_budget_extension will
# act on -- every resource_guard-triggered BLOCKED reason starts with
# "budget_exhausted: " (wall-clock, assignment token/cloud, context-
# retrieval, repeated-identical -- any exhausted bound an operator might
# legitimately extend), and a plain operator pause is exactly
# "paused_by_operator". Revocation ("revoked") and staleness
# ("stale: ...") reasons are deliberately absent -- those BLOCKED causes
# stay exactly as unresumable as docs/llds/ctrl-run-ledger.md already
# documents (CTRL-RUN-030).
RESUMABLE_BLOCKED_REASON_PREFIXES = ("budget_exhausted", "paused_by_operator")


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
    db_existed_before_connect = db_path.exists()
    conn = sqlite3.connect(str(db_path))
    # Without this, a genuinely concurrent writer (a second OS process,
    # not just a second in-process call) hitting SQLite's file lock
    # raises sqlite3.OperationalError("database is locked") immediately
    # rather than waiting briefly -- which would turn transition()'s new
    # expected_from_state compare-and-swap (CTRL-RUN-039) into a raw
    # crash for the losing concurrent caller instead of the clean
    # InvalidTransitionError it's designed to raise. 5s is generous
    # relative to how long any single statement here actually holds the
    # write lock (a handful of single-row UPDATE/INSERT statements).
    conn.execute("PRAGMA busy_timeout = 5000")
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
            blocked_reason TEXT,
            context_retrieval_count INTEGER NOT NULL DEFAULT 0,
            execution_started_at TEXT,
            resource_profile TEXT NOT NULL DEFAULT 'engineering',
            assignment_token_budget INTEGER,
            assignment_cloud_budget_usd REAL,
            parent_run_id TEXT,
            -- Accounting-visibility-lag fix (independent review, found a
            -- genuine gap: a dispatch whose Bifrost log row isn't visible
            -- yet reads as zero usage, letting a second dispatch through
            -- before the first is ever counted). pending_reservation_*
            -- tracks the worst-case size of an attempt already dispatched
            -- but not yet confirmed via reconciliation -- see
            -- docs/llds/ctrl-resource-guard.md.
            pending_reservation_tokens INTEGER NOT NULL DEFAULT 0,
            pending_reservation_set_at TEXT,
            pending_reservation_usage_event_count INTEGER NOT NULL DEFAULT 0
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
    # M4C (CTRL-PROP-017, CTRL-RUN-022): pointers and status only -- never
    # the retrieved file/LID content itself.
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS context_retrievals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id TEXT NOT NULL,
            requested_reference TEXT NOT NULL,
            capability_used TEXT NOT NULL,
            outcome TEXT NOT NULL,
            byte_size INTEGER NOT NULL DEFAULT 0,
            retrieved_at TEXT NOT NULL
        )
        """
    )
    # M4G (CTRL-PROP-017, CTRL-RUN-027): pointers/aggregates only -- never
    # the content of any inference call. bifrost_log_id UNIQUE is the
    # mechanism preventing double-counting across retries, restarts, and
    # repeated reconciliation calls (CTRL-PROP-022).
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS usage_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id TEXT NOT NULL,
            -- TEXT, not INTEGER: live verification found Bifrost's own
            -- `logs.id` is a UUID string (`varchar(255)`), not an
            -- autoincrement integer -- corrected after a real call
            -- against real Bifrost, not assumed from the documented
            -- column list alone.
            bifrost_log_id TEXT NOT NULL UNIQUE,
            tokens_prompt INTEGER NOT NULL DEFAULT 0,
            tokens_completion INTEGER NOT NULL DEFAULT 0,
            tokens_reasoning INTEGER NOT NULL DEFAULT 0,
            cost_usd REAL NOT NULL DEFAULT 0.0,
            cost_confirmed INTEGER NOT NULL DEFAULT 1,
            recorded_at TEXT NOT NULL
        )
        """
    )
    # M4F (docs/llds/ctrl-ooda-decision.md): one row per decision, complete
    # at write time -- never a two-phase decision-then-outcome record
    # (CTRL-PROP-030). UNIQUE(run_id, run_retry_count, run_context_
    # retrieval_count) is the idempotent-insert identity, the exact
    # mechanism usage_events.bifrost_log_id UNIQUE already established --
    # a crash-replay that re-derives the identical decision at the
    # identical counter pair is a no-op via INSERT OR IGNORE, never a
    # duplicate row.
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS ooda_decisions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id TEXT NOT NULL,
            run_retry_count INTEGER NOT NULL,
            run_context_retrieval_count INTEGER NOT NULL,
            -- Snapshot of COUNT(*) FROM run_transitions for this run_id,
            -- taken in the SAME transaction as this row's own insert.
            -- pending_reorientation_resume compares this against the
            -- CURRENT count: if unchanged, no transition has happened
            -- since this decision was recorded -- the run is still in
            -- exactly the crash window between this decision's own
            -- transaction committing and the RETRY_WAIT transition that
            -- should have followed. If the count has grown, the run has
            -- since resumed (and possibly failed again, coincidentally
            -- at the same retry/context-retrieval counter values) --
            -- this is a genuinely new attempt, not a pending resume.
            -- Same "count snapshot, not a timestamp" pattern M4G's own
            -- pending_reservation_usage_event_count already established.
            transitions_count_at_recording INTEGER NOT NULL,
            target_kind TEXT NOT NULL,
            target_ref TEXT NOT NULL,
            classification TEXT NOT NULL,
            basis TEXT NOT NULL,
            incorporated_retrieval_id INTEGER,
            verification_basis_modified INTEGER NOT NULL DEFAULT 0,
            verification_fingerprint TEXT NOT NULL,
            recorded_at TEXT NOT NULL,
            -- transitions_count_at_recording is part of the identity
            -- itself, not just a side column: found while testing that
            -- (run_retry_count, run_context_retrieval_count) ALONE is
            -- not a sufficient identity whenever neither counter
            -- advances between two genuinely different attempts (e.g.
            -- two consecutive verification_failed_within_compiled_
            -- context decisions with no retrieval each time) -- at
            -- least the RETRY_WAIT/EXECUTING/VERIFYING transitions
            -- always occur between any two real verification-failure-
            -- handling invocations, so transitions_count reliably
            -- differs between them even when the other two counters
            -- coincide, while a genuine crash-replay (nothing committed
            -- since the original) has an IDENTICAL transitions_count too.
            UNIQUE (run_id, run_retry_count, run_context_retrieval_count, transitions_count_at_recording)
        )
        """
    )
    # M4G (CTRL-RUN-029): every operator-authorized budget extension,
    # pause-record, or resume is its own permanent row -- never
    # overwritten, never deleted.
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS budget_extensions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id TEXT NOT NULL,
            extension_type TEXT NOT NULL,
            amount REAL,
            authorized_by TEXT NOT NULL,
            justification TEXT NOT NULL,
            -- The run_transitions.rowid of the specific BLOCKED transition
            -- this extension authorizes resuming past -- NULL if the run
            -- was not BLOCKED at record time. Anchoring to a rowid, not a
            -- second-granularity timestamp, avoids a same-second collision
            -- between two distinct BLOCKED events wrongly validating each
            -- other's extension (independent review finding 4).
            authorizes_block_rowid INTEGER,
            created_at TEXT NOT NULL
        )
        """
    )
    _migrate_runs_table_for_m4c(conn, db_path, db_existed_before_connect)
    _migrate_runs_table_for_m4g(conn, db_path, db_existed_before_connect)
    conn.commit()
    return conn


def _migrate_runs_table_for_m4c(conn: sqlite3.Connection, db_path: Path, db_existed_before_connect: bool) -> None:
    """CTRL-RUN-024: idempotent ALTER TABLE for a `runs` table that
    predates M4C's two new columns -- a no-op for a fresh database (the
    CREATE TABLE above already declares both). Takes a file-copy backup
    before the ALTER, exactly once, per ADR-0003's "snapshot before any
    schema migration" -- never repeated on a later connection once the
    columns are present."""
    existing_cols = {row[1] for row in conn.execute("PRAGMA table_info(runs)")}
    missing = [
        col for col in ("context_retrieval_count", "execution_started_at") if col not in existing_cols
    ]
    if not missing:
        return

    if db_existed_before_connect:
        backup_path = db_path.with_name(db_path.name + ".pre-m4c.bak")
        if not backup_path.exists():
            shutil.copy2(db_path, backup_path)

    if "context_retrieval_count" in missing:
        conn.execute("ALTER TABLE runs ADD COLUMN context_retrieval_count INTEGER NOT NULL DEFAULT 0")
    if "execution_started_at" in missing:
        conn.execute("ALTER TABLE runs ADD COLUMN execution_started_at TEXT")


# @spec CTRL-RUN-025
def _migrate_runs_table_for_m4g(conn: sqlite3.Connection, db_path: Path, db_existed_before_connect: bool) -> None:
    """Idempotent ALTER TABLE for a `runs` table predating M4G's four new
    columns -- a no-op for a fresh database (CREATE TABLE IF NOT EXISTS
    above already declares all four). Same backup-before-migrate
    discipline as _migrate_runs_table_for_m4c, a distinct backup file."""
    existing_cols = {row[1] for row in conn.execute("PRAGMA table_info(runs)")}
    missing = [
        col
        for col in (
            "resource_profile",
            "assignment_token_budget",
            "assignment_cloud_budget_usd",
            "parent_run_id",
            "pending_reservation_tokens",
            "pending_reservation_set_at",
            "pending_reservation_usage_event_count",
        )
        if col not in existing_cols
    ]
    if not missing:
        return

    if db_existed_before_connect:
        backup_path = db_path.with_name(db_path.name + ".pre-m4g.bak")
        if not backup_path.exists():
            shutil.copy2(db_path, backup_path)

    if "resource_profile" in missing:
        conn.execute("ALTER TABLE runs ADD COLUMN resource_profile TEXT NOT NULL DEFAULT 'engineering'")
    if "assignment_token_budget" in missing:
        conn.execute("ALTER TABLE runs ADD COLUMN assignment_token_budget INTEGER")
    if "assignment_cloud_budget_usd" in missing:
        conn.execute("ALTER TABLE runs ADD COLUMN assignment_cloud_budget_usd REAL")
    if "parent_run_id" in missing:
        conn.execute("ALTER TABLE runs ADD COLUMN parent_run_id TEXT")
    if "pending_reservation_tokens" in missing:
        conn.execute("ALTER TABLE runs ADD COLUMN pending_reservation_tokens INTEGER NOT NULL DEFAULT 0")
    if "pending_reservation_set_at" in missing:
        conn.execute("ALTER TABLE runs ADD COLUMN pending_reservation_set_at TEXT")
    if "pending_reservation_usage_event_count" in missing:
        conn.execute(
            "ALTER TABLE runs ADD COLUMN pending_reservation_usage_event_count INTEGER NOT NULL DEFAULT 0"
        )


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


def transition(
    run_id: str,
    to_state: str,
    *,
    reason: str | None = None,
    path: Path | None = None,
    expected_from_state: str | None = None,
) -> None:
    """CTRL-RUN-003, CTRL-RUN-004, CTRL-RUN-005 -- validated against
    TRANSITIONS; terminal states (TERMINAL_STATES) have no outgoing edges
    at all, so any attempted transition from one always raises.

    expected_from_state (@spec CTRL-RUN-039, independent review finding
    4 follow-up: concurrent-invocation safety): when given, the mutation
    becomes an atomic compare-and-swap -- `UPDATE ... WHERE run_id = ?
    AND state = ?` -- instead of a separate SELECT-then-UPDATE. Two
    concurrent callers (two CLI processes racing the same run_id) each
    reading state='BLOCKED' before either writes can no longer both
    succeed: SQLite serializes the two UPDATE statements, the first to
    commit changes the row's state, and the second's WHERE clause no
    longer matches anything, so exactly one raises InvalidTransitionError
    rather than both silently "succeeding" against a stale read. Every
    EXISTING caller omits this parameter and keeps the prior SELECT-then-
    UPDATE behavior unchanged -- this is new, opt-in behavior for
    resume_from_budget_extension, not a change to the other 15+ existing
    call sites."""
    conn = _connect(path)
    try:
        if expected_from_state is not None:
            now = _now()
            cursor = conn.execute(
                "UPDATE runs SET state = ?, updated_at = ? WHERE run_id = ? AND state = ?",
                (to_state, now, run_id, expected_from_state),
            )
            if cursor.rowcount == 0:
                # Either no such run, or its state no longer matches
                # expected_from_state -- including because a concurrent
                # caller already won this exact race. Distinguish only
                # for a clearer error message; both raise the same type.
                row = conn.execute("SELECT state FROM runs WHERE run_id = ?", (run_id,)).fetchone()
                if row is None:
                    raise InvalidTransitionError(f"no such run: {run_id}")
                raise InvalidTransitionError(
                    f"expected state {expected_from_state!r} but found {row[0]!r} "
                    f"(run_id={run_id}) -- no transition applied"
                )
            from_state = expected_from_state
            allowed = TRANSITIONS.get(from_state, set())
            if to_state not in allowed:
                # The CAS already committed a state change above that
                # TRANSITIONS doesn't actually sanction -- this would be a
                # caller bug (expected_from_state paired with an invalid
                # to_state), not a race. Roll back rather than leave an
                # invalid state committed.
                conn.execute(
                    "UPDATE runs SET state = ?, updated_at = ? WHERE run_id = ?",
                    (from_state, now, run_id),
                )
                conn.commit()
                raise InvalidTransitionError(f"no edge {from_state} -> {to_state}")
        else:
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
    run_id: str,
    live: LiveIssueState,
    *,
    profile=None,  # modok_controller.policy.ResourceProfile | None -- M4G, CTRL-RUN-026
    path: Path | None = None,
) -> ExecGateOutcome:
    """Second gate -- AUTHORIZED -> EXECUTING, and re-checked at every
    subsequent capability/worker-call boundary during EXECUTING/VERIFYING
    by calling this again before each call. CTRL-RUN-011 through 014.

    M4G: when `profile` is given and this call is the run's first
    AUTHORIZED -> EXECUTING transition, pins resource_profile/
    assignment_token_budget/assignment_cloud_budget_usd alongside
    execution_started_at -- same "once only, never recomputed on a later
    RETRY_WAIT -> EXECUTING re-entry" discipline (CTRL-RUN-026), so a
    later policy change never silently moves this run's own goalposts.
    `profile=None` (the default, and every pre-M4G caller) leaves these
    three columns at their schema defaults, unchanged from before."""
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
        # CTRL-RUN-020: set once, at the run's first AUTHORIZED->EXECUTING
        # transition only -- never recomputed on a later RETRY_WAIT->
        # EXECUTING re-entry, which would reset M4C's wall-clock budget on
        # every repair/retrieval and never actually bound anything.
        conn = _connect(path)
        try:
            if profile is not None:
                # @spec CTRL-RUN-026
                conn.execute(
                    "UPDATE runs SET execution_started_at = ?, resource_profile = ?, "
                    "assignment_token_budget = ?, assignment_cloud_budget_usd = ? WHERE run_id = ?",
                    (
                        _now(),
                        profile.name,
                        profile.assignment_token_budget,
                        profile.assignment_cloud_budget_usd,
                        run_id,
                    ),
                )
            else:
                conn.execute(
                    "UPDATE runs SET execution_started_at = ? WHERE run_id = ?", (_now(), run_id)
                )
            conn.commit()
        finally:
            conn.close()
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


# @spec CTRL-RUN-021
def increment_context_retrieval_count(run_id: str, *, path: Path | None = None) -> int:
    """M4C: independent of retry_count -- a context-retrieval retry never
    touches retry_count/MAX_REPAIR_ATTEMPTS (see ADR-0015)."""
    conn = _connect(path)
    try:
        conn.execute(
            "UPDATE runs SET context_retrieval_count = context_retrieval_count + 1 WHERE run_id = ?",
            (run_id,),
        )
        conn.commit()
        return conn.execute(
            "SELECT context_retrieval_count FROM runs WHERE run_id = ?", (run_id,)
        ).fetchone()[0]
    finally:
        conn.close()


# @spec CTRL-RUN-022
def record_context_retrieval(
    run_id: str,
    requested_reference: str,
    capability_used: str,
    outcome: str,
    *,
    byte_size: int = 0,
    path: Path | None = None,
) -> None:
    """M4C: pointers and status only (CTRL-PROP-017) -- never the
    retrieved file/LID content itself."""
    conn = _connect(path)
    try:
        conn.execute(
            "INSERT INTO context_retrievals "
            "(run_id, requested_reference, capability_used, outcome, byte_size, retrieved_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (run_id, requested_reference, capability_used, outcome, byte_size, _now()),
        )
        conn.commit()
    finally:
        conn.close()


# @spec CTRL-RUN-023
def load_context_retrievals(run_id: str, *, path: Path | None = None) -> list[dict]:
    """M4C: every retrieval recorded for this run, oldest (first-
    requested) first -- an empty list, never None, when none exist."""
    conn = _connect(path)
    try:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM context_retrievals WHERE run_id = ? ORDER BY id ASC", (run_id,)
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# M4G: cognitive resource governance -- assignment-level usage accounting
# and operator-authorized budget extensions. See docs/llds/
# ctrl-resource-guard.md.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class UsageTotals:
    tokens_prompt: int = 0
    tokens_completion: int = 0
    tokens_reasoning: int = 0
    cost_usd: float = 0.0
    # True only when EVERY usage_events row reconciled for this run
    # carried a confirmed cost figure (Bifrost's logs table had a
    # recognized cost column for that row) -- False if even one row's
    # cost could not be confirmed (independent review finding 2,
    # CTRL-PROP-021). cost_usd is a best-effort numeric placeholder
    # (0.0) in the unconfirmed case -- resource_guard.check_preflight_
    # limits must check cost_confirmed before ever comparing cost_usd
    # against a configured cloud budget, never trust the number alone.
    cost_confirmed: bool = True

    @property
    def total_tokens(self) -> int:
        return self.tokens_prompt + self.tokens_completion + self.tokens_reasoning


# @spec CTRL-RUN-027
def record_usage_event(
    run_id: str,
    bifrost_log_id: str,
    tokens_prompt: int,
    tokens_completion: int,
    tokens_reasoning: int,
    cost_usd: float,
    *,
    cost_confirmed: bool = True,
    path: Path | None = None,
) -> None:
    """INSERT OR IGNORE on bifrost_log_id's UNIQUE constraint -- a
    bifrost_log_id already recorded (for this run or, in principle, any
    other -- the constraint is global, matching "one Bifrost log row is
    one real inference call, attributable to exactly one run") inserts
    nothing rather than raising or overwriting. This is the mechanism
    CTRL-PROP-022 (no double-counting on reconciliation/restart) rests
    on."""
    conn = _connect(path)
    try:
        conn.execute(
            "INSERT OR IGNORE INTO usage_events "
            "(run_id, bifrost_log_id, tokens_prompt, tokens_completion, tokens_reasoning, cost_usd, "
            "cost_confirmed, recorded_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                run_id, bifrost_log_id, tokens_prompt, tokens_completion, tokens_reasoning, cost_usd,
                1 if cost_confirmed else 0, _now(),
            ),
        )
        conn.commit()
    finally:
        conn.close()


# @spec CTRL-RUN-028
def load_usage_totals(run_id: str, *, path: Path | None = None) -> UsageTotals:
    """Sum across every usage_events row for this run_id -- a zero-valued
    UsageTotals, never None or a raised error, when none exist yet.
    cost_confirmed is True only when EVERY row for this run has
    cost_confirmed=1 (MIN aggregates to 1 only if no row is 0) --
    @spec CTRL-RUN-034, independent review finding 2."""
    conn = _connect(path)
    try:
        row = conn.execute(
            "SELECT COALESCE(SUM(tokens_prompt), 0), COALESCE(SUM(tokens_completion), 0), "
            "COALESCE(SUM(tokens_reasoning), 0), COALESCE(SUM(cost_usd), 0.0), "
            "COALESCE(MIN(cost_confirmed), 1) "
            "FROM usage_events WHERE run_id = ?",
            (run_id,),
        ).fetchone()
        return UsageTotals(
            tokens_prompt=row[0], tokens_completion=row[1], tokens_reasoning=row[2], cost_usd=row[3],
            cost_confirmed=bool(row[4]),
        )
    finally:
        conn.close()


# @spec CTRL-RUN-036
def count_usage_events(run_id: str, *, path: Path | None = None) -> int:
    """Row count, not a token total -- the snapshot reserve_pending_usage
    uses to later detect "has at least one new confirmed row landed
    since this reservation was made," independent of exactly how many
    tokens that row reports."""
    conn = _connect(path)
    try:
        return conn.execute(
            "SELECT COUNT(*) FROM usage_events WHERE run_id = ?", (run_id,)
        ).fetchone()[0]
    finally:
        conn.close()


# @spec CTRL-RUN-037 (independent review follow-up: accounting-visibility-lag fix)
def reserve_pending_usage(run_id: str, tokens: int, *, path: Path | None = None) -> None:
    """Records that a worker call worth up to `tokens` (the profile's own
    worst-case: active_context_token_budget + reserved_output_tokens) has
    just been dispatched for this run, before its real Bifrost-confirmed
    usage exists or is visible. check_preflight_limits adds this on top
    of reconciled usage_events totals so a SECOND dispatch, checked while
    the first's log row is still invisible (a real, measured write-
    visibility lag -- docs/llds/ctrl-resource-guard.md), cannot be
    authorized against an artificially-low total.

    At most one attempt is ever in flight per run by construction (the
    state machine never dispatches a second call for a run still
    EXECUTING its first), but a prior reservation can still be
    unconfirmed when this one is made (the lag can outlast one
    RETRY_WAIT -> EXECUTING cycle) -- ACCUMULATES onto any existing
    reservation rather than overwriting it, so the earlier attempt's
    worst-case is never silently dropped. The snapshot
    (pending_reservation_usage_event_count, pending_reservation_set_at)
    is taken only once, at the FIRST reservation in an accumulating
    sequence -- never reset by a later addition -- so "a new row has
    landed since this reservation's oldest unconfirmed member" stays
    correctly answerable throughout."""
    conn = _connect(path)
    try:
        row = conn.execute(
            "SELECT pending_reservation_tokens FROM runs WHERE run_id = ?", (run_id,)
        ).fetchone()
        already_reserved = row[0] if row else 0
        if already_reserved > 0:
            conn.execute(
                "UPDATE runs SET pending_reservation_tokens = pending_reservation_tokens + ? "
                "WHERE run_id = ?",
                (tokens, run_id),
            )
        else:
            current_count = conn.execute(
                "SELECT COUNT(*) FROM usage_events WHERE run_id = ?", (run_id,)
            ).fetchone()[0]
            conn.execute(
                "UPDATE runs SET pending_reservation_tokens = ?, pending_reservation_set_at = ?, "
                "pending_reservation_usage_event_count = ? WHERE run_id = ?",
                (tokens, _now(), current_count, run_id),
            )
        conn.commit()
    finally:
        conn.close()


# @spec CTRL-RUN-038
def clear_pending_reservation(run_id: str, *, path: Path | None = None) -> None:
    """Resets the reservation to zero -- called once reconciliation shows
    a new usage_events row has landed since it was made (the real figure
    has arrived, the provisional estimate is no longer needed), or once
    it has been outstanding longer than a generous, lag-exceeding timeout
    (the dispatch most likely never reached the backend at all -- e.g. a
    connection failure before any request left this process -- and will
    never reconcile; real usage, if any ever lands after all, is still
    picked up by the ordinary reconciliation path regardless of whether
    this reservation was cleared)."""
    conn = _connect(path)
    try:
        conn.execute(
            "UPDATE runs SET pending_reservation_tokens = 0, pending_reservation_set_at = NULL, "
            "pending_reservation_usage_event_count = 0 WHERE run_id = ?",
            (run_id,),
        )
        conn.commit()
    finally:
        conn.close()


def update_assignment_budget(
    run_id: str,
    *,
    token_budget: int | None = None,
    cloud_budget_usd: float | None = None,
    path: Path | None = None,
) -> None:
    """M4G: applies an operator-authorized budget extension's new ceiling.
    Exactly one of token_budget/cloud_budget_usd is expected non-None per
    call (the CLI layer enforces this); called only after
    record_budget_extension has already recorded the authorizing event."""
    conn = _connect(path)
    try:
        if token_budget is not None:
            conn.execute(
                "UPDATE runs SET assignment_token_budget = ? WHERE run_id = ?", (token_budget, run_id)
            )
        if cloud_budget_usd is not None:
            conn.execute(
                "UPDATE runs SET assignment_cloud_budget_usd = ? WHERE run_id = ?",
                (cloud_budget_usd, run_id),
            )
        conn.commit()
    finally:
        conn.close()


# @spec CTRL-RUN-029
def record_budget_extension(
    run_id: str,
    extension_type: str,
    amount: float | None,
    authorized_by: str,
    justification: str,
    *,
    path: Path | None = None,
) -> None:
    """Every extension/pause/resume is its own permanent row -- never
    overwritten or deleted. `authorized_by` is trusted by this function as
    already-verified (the CLI layer, modok_controller.cli, is responsible
    for the is_authorized_actor/allowlist check -- CTRL-BUDGET-011 --
    before ever calling this).

    Stamps authorizes_block_rowid with the run's CURRENT most-recent
    BLOCKED transition's rowid (NULL if the run is not currently
    BLOCKED) -- this is what ties the extension to the specific
    exhaustion it addresses, read at record time, not at resume time
    (CTRL-RUN-035, independent review finding 4)."""
    conn = _connect(path)
    try:
        run_row = conn.execute("SELECT state FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        block_rowid = None
        if run_row is not None and run_row[0] == "BLOCKED":
            block_row = conn.execute(
                "SELECT rowid FROM run_transitions WHERE run_id = ? AND to_state = 'BLOCKED' "
                "ORDER BY rowid DESC LIMIT 1",
                (run_id,),
            ).fetchone()
            block_rowid = block_row[0] if block_row else None
        conn.execute(
            "INSERT INTO budget_extensions "
            "(run_id, extension_type, amount, authorized_by, justification, authorizes_block_rowid, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (run_id, extension_type, amount, authorized_by, justification, block_rowid, _now()),
        )
        conn.commit()
    finally:
        conn.close()


def _most_recent_block_rowid(conn: sqlite3.Connection, run_id: str) -> int | None:
    """rowid of this run's most recent transition INTO BLOCKED, or None
    if it was never BLOCKED (shouldn't happen when this is called, but
    never assumed). rowid, not a timestamp, so two BLOCKED events
    recorded in the same wall-clock second (routine in hermetic tests,
    possible live) are still unambiguously ordered."""
    row = conn.execute(
        "SELECT rowid FROM run_transitions WHERE run_id = ? AND to_state = 'BLOCKED' "
        "ORDER BY rowid DESC LIMIT 1",
        (run_id,),
    ).fetchone()
    return row[0] if row else None


def _has_fresh_budget_extension(conn: sqlite3.Connection, run_id: str, current_block_rowid: int | None) -> bool:
    """@spec CTRL-RUN-035 (independent review finding 4): a budget_
    extensions row authorizes resumption only if its own
    authorizes_block_rowid exactly matches the run's CURRENT most-recent
    BLOCKED transition -- never a stale row left over from a PRIOR,
    already-resolved block event. Without this, a run blocked a second
    time for an unrelated reason could be resumed by replaying an old
    authorization nobody intended to cover this new exhaustion.
    `current_block_rowid=None` (no BLOCKED transition on record at all)
    requires any row to exist, preserving the pre-fix behavior for that
    edge case rather than vacuously failing it."""
    if current_block_rowid is None:
        row = conn.execute("SELECT 1 FROM budget_extensions WHERE run_id = ? LIMIT 1", (run_id,)).fetchone()
        return row is not None
    row = conn.execute(
        "SELECT 1 FROM budget_extensions WHERE run_id = ? AND authorizes_block_rowid = ? LIMIT 1",
        (run_id, current_block_rowid),
    ).fetchone()
    return row is not None


# @spec CTRL-RUN-030, CTRL-RUN-031
def resume_from_budget_extension(run_id: str, *, path: Path | None = None) -> None:
    """The one narrowly-gated path to the BLOCKED -> EXECUTING edge
    (ADR-0016's correction to its own Decision 1). Requires, checked here
    rather than trusted from the caller: the run is currently in state
    BLOCKED, its blocked_reason is a member of
    RESUMABLE_BLOCKED_REASON_PREFIXES, and a budget_extensions row exists
    whose authorizes_block_rowid matches this run's CURRENT most-recent
    transition into BLOCKED (CTRL-RUN-035 -- never a stale row from a
    prior, already-resolved block). Revocation/stale-authorization
    BLOCKED runs have no
    path here and remain exactly as unresumable as
    docs/llds/ctrl-run-ledger.md already documents. Raises
    InvalidTransitionError (the existing exception, not a new one) if
    any precondition fails -- no partial mutation, since this function
    itself writes nothing but the final transition.

    Concurrent-invocation safety (@spec CTRL-RUN-039, independent review
    finding 4 follow-up): the precondition reads above (state,
    blocked_reason, budget_extensions freshness) are an ordinary read and
    can be stale by the time the final transition runs -- deliberately
    not a problem, because that final transition is an atomic
    compare-and-swap (expected_from_state="BLOCKED"). Two processes
    racing the same run_id can both pass these precondition reads, but
    at most one of their transition() calls can actually flip the state;
    the other's WHERE clause no longer matches and it raises
    InvalidTransitionError cleanly, never silently double-applying."""
    run = get_run(run_id, path=path)
    if run is None:
        raise InvalidTransitionError(f"no such run: {run_id}")
    if run["state"] != "BLOCKED":
        raise InvalidTransitionError(
            f"resume_from_budget_extension: run {run_id} is at state {run['state']!r}, not BLOCKED"
        )
    blocked_reason = run["blocked_reason"] or ""
    if not blocked_reason.startswith(RESUMABLE_BLOCKED_REASON_PREFIXES):
        raise InvalidTransitionError(
            f"resume_from_budget_extension: run {run_id} has blocked_reason "
            f"{run['blocked_reason']!r}, not resumable"
        )
    conn = _connect(path)
    try:
        current_block_rowid = _most_recent_block_rowid(conn, run_id)
        if not _has_fresh_budget_extension(conn, run_id, current_block_rowid):
            raise InvalidTransitionError(
                f"resume_from_budget_extension: no authorized budget_extensions record for run "
                f"{run_id} since its most recent BLOCKED transition"
            )
    finally:
        conn.close()
    transition(
        run_id, "EXECUTING", reason="budget extension authorized", path=path,
        expected_from_state="BLOCKED",
    )


# ---------------------------------------------------------------------------
# M4F: OODA decision/outcome ledger. See docs/adr/0017-evidence-driven-
# ooda-execution.md, docs/llds/ctrl-ooda-decision.md.
# ---------------------------------------------------------------------------


# @spec CTRL-DECIDE-010, CTRL-DECIDE-031, CTRL-DECIDE-032, CTRL-DECIDE-033
def record_ooda_decision(
    run_id: str,
    *,
    target_kind: str,
    target_ref: str,
    classification: str,
    basis: str,
    verification_fingerprint: str,
    verification_basis_modified: bool = False,
    requested_reference: str | None = None,
    capability_used: str | None = None,
    retrieval_outcome: str | None = None,
    retrieval_byte_size: int = 0,
    path: Path | None = None,
) -> dict:
    """Records exactly one decision, identity-keyed to (run_id,
    run_retry_count, run_context_retrieval_count) read from the run's own
    counters at this moment, before either advances further. When
    requested_reference is given, the context_retrievals insert and the
    context_retrieval_count increment -- matching M4C's existing
    _handle_needs_more_context discipline of counting every retrieval
    attempt, regardless of outcome, against the budget -- commit in the
    SAME transaction as this ooda_decisions insert: all three land or
    none do. `incorporated_retrieval_id` is set only when
    retrieval_outcome == "resolved" (genuinely new, non-duplicate
    evidence); every other retrieval_outcome still consumes the budget
    and is still recorded in context_retrievals, but contributes no
    incorporated_retrieval_id.

    Returns the decision row as persisted -- identical to what a
    crash-replay would see on re-derivation, whether this call actually
    inserted a new row or INSERT OR IGNORE left an already-committed one
    from a prior attempt untouched (CTRL-PROP-030)."""
    conn = _connect(path)
    try:
        run_row = conn.execute(
            "SELECT retry_count, context_retrieval_count FROM runs WHERE run_id = ?", (run_id,)
        ).fetchone()
        if run_row is None:
            raise ValueError(f"no such run: {run_id}")
        retry_count, context_retrieval_count = run_row
        transitions_count = conn.execute(
            "SELECT COUNT(*) FROM run_transitions WHERE run_id = ?", (run_id,)
        ).fetchone()[0]

        incorporated_retrieval_id = None
        if requested_reference is not None:
            cursor = conn.execute(
                "INSERT INTO context_retrievals "
                "(run_id, requested_reference, capability_used, outcome, byte_size, retrieved_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (run_id, requested_reference, capability_used, retrieval_outcome, retrieval_byte_size, _now()),
            )
            conn.execute(
                "UPDATE runs SET context_retrieval_count = context_retrieval_count + 1 WHERE run_id = ?",
                (run_id,),
            )
            if retrieval_outcome == "resolved":
                incorporated_retrieval_id = cursor.lastrowid

        conn.execute(
            "INSERT OR IGNORE INTO ooda_decisions "
            "(run_id, run_retry_count, run_context_retrieval_count, transitions_count_at_recording, "
            "target_kind, target_ref, classification, basis, incorporated_retrieval_id, "
            "verification_basis_modified, verification_fingerprint, recorded_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                run_id, retry_count, context_retrieval_count, transitions_count, target_kind, target_ref,
                classification, basis, incorporated_retrieval_id, 1 if verification_basis_modified else 0,
                verification_fingerprint, _now(),
            ),
        )
        conn.commit()

        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT * FROM ooda_decisions WHERE run_id = ? AND run_retry_count = ? "
            "AND run_context_retrieval_count = ? AND transitions_count_at_recording = ?",
            (run_id, retry_count, context_retrieval_count, transitions_count),
        ).fetchone()
        return dict(row)
    finally:
        conn.close()


def load_ooda_decisions(run_id: str, *, path: Path | None = None) -> list[dict]:
    """Every decision recorded for this run, oldest first -- an empty
    list, never None, when none exist yet."""
    conn = _connect(path)
    try:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM ooda_decisions WHERE run_id = ? ORDER BY id ASC", (run_id,)
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def pending_reorientation_resume(run: dict, *, path: Path | None = None) -> dict | None:
    """@spec CTRL-DECIDE-034 fix (independent review): a crash between
    record_ooda_decision's own transaction committing and the caller's
    subsequent RETRY_WAIT transition committing must not be mistaken for
    a fresh VERIFYING failure on resumption -- re-running pytest against
    an unchanged worktree would only rediscover the identical failure,
    wastefully, and risks recording a second, redundant decision for the
    same originating attempt.

    Returns the most recent ooda_decisions row for this run if it
    represents exactly this unresumed window: its classification is
    evidence_beyond_compiled_context, its own run_context_retrieval_count
    is exactly one less than the run's CURRENT context_retrieval_count
    (the increment committed; nothing since has moved it further), the
    run is still sitting in VERIFYING, AND no run_transitions row has
    been added since this decision's own transitions_count_at_recording
    snapshot -- this last check is what actually distinguishes "still in
    the crash window" from "resumed via RETRY_WAIT -> EXECUTING and
    failed again, coincidentally landing back on the same counter
    values" (found while testing this function against exactly that
    second scenario: counters alone are not sufficient, since a second,
    genuinely new VERIFYING failure that happens not to trigger a new
    retrieval leaves both counters unchanged from the resumed decision's
    own values). None otherwise -- including once the run has already
    resumed, or the most recent decision was a different kind."""
    if run["state"] != "VERIFYING":
        return None
    conn = _connect(path)
    try:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT * FROM ooda_decisions WHERE run_id = ? ORDER BY id DESC LIMIT 1", (run["run_id"],)
        ).fetchone()
        if row is None:
            return None
        decision = dict(row)
        current_transitions_count = conn.execute(
            "SELECT COUNT(*) FROM run_transitions WHERE run_id = ?", (run["run_id"],)
        ).fetchone()[0]
        if (
            decision["classification"] == "evidence_beyond_compiled_context"
            and decision["run_context_retrieval_count"] + 1 == run["context_retrieval_count"]
            and decision["transitions_count_at_recording"] == current_transitions_count
        ):
            return decision
        return None
    finally:
        conn.close()
