"""Orchestrator -- ties the Candidate-Event Consumer (M1.2b) and the Run
Ledger & Authorization Gate (M1.3) into one resumable cycle. M1 has no AI
and no capability registry yet (M2) -- "execution" here is a deterministic
no-op, proving the mechanism (resumability, idempotency, no duplicate
side effects) before M2 gives it anything real to do.

@spec CTRL-ORCH-001 through CTRL-ORCH-008
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from modok_controller.candidate_events import candidates_for_project, consume_once
from modok_controller.modok_cli import call_modok_json
from modok_controller.policy import ProjectPolicy
from modok_controller.run_ledger import (
    LiveIssueState,
    TERMINAL_STATES,
    authorize,
    check_before_execution,
    create_run_from_candidate,
    get_run,
    transition,
)


@dataclass(frozen=True)
class CycleResult:
    completed: list[str]
    blocked: list[str]
    rejected: list[str]
    errored: list[str]
    needs_reconciliation: bool


class LiveFetchError(Exception):
    """Raised by _advance_run when live_state_fetch itself failed -- not an
    authorization outcome, just an inability to check right now. The run's
    state is left exactly as it was found; the next cycle retries the same
    step. CTRL-ORCH-008 (resolves CTRL-GHAPI-008)."""


def _fetch_live(live_state_fetch: Callable[[dict], LiveIssueState], run: dict) -> LiveIssueState:
    try:
        return live_state_fetch(run)
    except Exception as exc:
        raise LiveFetchError(f"live_state_fetch failed for run {run['run_id']}: {exc}") from exc


def _advance_run(
    run_id: str,
    policy: ProjectPolicy,
    live_state_fetch: Callable[[dict], LiveIssueState],
    path: Path | None,
) -> None:
    """Drive a run forward from wherever it currently is -- never re-doing
    a step already committed, never skipping a run that stopped partway
    through (CTRL-ORCH-003, CTRL-ORCH-006). Raises LiveFetchError, leaving
    the run's state untouched, if the live fetch itself fails -- the
    caller (run_cycle) isolates that to this one run, never the whole
    cycle (CTRL-ORCH-008)."""
    run = get_run(run_id, path=path)
    assert run is not None
    state = run["state"]

    if state in TERMINAL_STATES:
        return

    if state == "RECEIVED":
        authorize(run_id, policy, _fetch_live(live_state_fetch, run), path=path)
        run = get_run(run_id, path=path)
        state = run["state"]
        if state in TERMINAL_STATES:
            return

    if state == "AUTHORIZED":
        outcome = check_before_execution(run_id, _fetch_live(live_state_fetch, run), path=path)
        if outcome.blocked:
            return
        state = get_run(run_id, path=path)["state"]  # now EXECUTING

    # M1: no capability registry yet (M2) -- the "execution" step is a
    # deterministic no-op. Re-check the gate at this call boundary too,
    # per ADR-0009's "every capability/worker-call boundary" requirement,
    # even though there is no real call here yet to gate.
    if state == "EXECUTING":
        outcome = check_before_execution(run_id, _fetch_live(live_state_fetch, run), path=path)
        if outcome.blocked:
            return
        transition(run_id, "VERIFYING", reason="no-op execution complete (M1)", path=path)
        state = "VERIFYING"

    if state == "VERIFYING":
        transition(run_id, "REVIEW_READY", reason="no-op verification passed (M1)", path=path)
        state = "REVIEW_READY"

    if state == "REVIEW_READY":
        transition(run_id, "COMPLETED", path=path)


def run_cycle(
    project_slug: str,
    policy: ProjectPolicy,
    *,
    modok_call: Callable[[list[str]], dict] = call_modok_json,
    live_state_fetch: Callable[[dict], LiveIssueState],
    path: Path | None = None,
) -> CycleResult:
    # @spec CTRL-ORCH-001
    consume_result = consume_once(project_slug, policy, path=path, modok_call=modok_call)

    completed: list[str] = []
    blocked: list[str] = []
    rejected: list[str] = []
    errored: list[str] = []

    # @spec CTRL-ORCH-002, CTRL-ORCH-003, CTRL-ORCH-005, CTRL-ORCH-008
    for row in candidates_for_project(project_slug, path=path):
        run_id = create_run_from_candidate(
            admission_key=row["admission_key"],
            project_slug=project_slug,
            repo=policy.repo,
            ticket_id=row["ticket_id"],
            pinned_content_hash=row["content_hash"],
            issue_author=row["author_login"],
            path=path,
        )

        initial_state = get_run(run_id, path=path)["state"]
        if initial_state in TERMINAL_STATES:
            continue  # already settled by a prior cycle -- nothing changed now

        try:
            _advance_run(run_id, policy, live_state_fetch, path)
        except LiveFetchError:
            # @spec CTRL-ORCH-008 -- isolate a live-fetch failure to this one
            # run; its state is untouched, so the next cycle retries the
            # same step. Every OTHER candidate in this cycle still gets
            # processed -- one bad network call never aborts the batch.
            errored.append(run_id)
            continue

        final_state = get_run(run_id, path=path)["state"]
        if final_state == "COMPLETED":
            completed.append(run_id)
        elif final_state in ("BLOCKED", "CANCELLED"):
            blocked.append(run_id)
        elif final_state == "REJECTED":
            rejected.append(run_id)

    return CycleResult(
        completed=completed,
        blocked=blocked,
        rejected=rejected,
        errored=errored,
        needs_reconciliation=consume_result.needs_reconciliation,
    )
