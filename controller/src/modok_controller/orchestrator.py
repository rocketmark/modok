"""Orchestrator -- ties the Candidate-Event Consumer (M1.2b) and the Run
Ledger & Authorization Gate (M1.3) into one resumable cycle. M1 proved the
mechanism (resumability, idempotency, no duplicate side effects) with a
deterministic no-op standing in for EXECUTING/VERIFYING; M4.4 replaces
those no-ops with real work (modok_controller.execution) -- compile
context, invoke the worker, validate, apply, test, with bounded repairs
resumed through the existing RETRY_WAIT state rather than a new mechanism.

M4G (docs/llds/ctrl-resource-guard.md): the bare `retry_count >=
MAX_REPAIR_ATTEMPTS` checks this module previously made inline are now
one call each to resource_guard.check_preflight_limits, against a
`resource_profile` the caller passes in (resolved via
PolicyConfig.resolve_profile, typically -- _advance_run/run_cycle
themselves don't load policy.toml) and defaulting to
execution.DEFAULT_PROFILE, today's exact hardcoded values. _advance_run
also now acquires/releases the run ledger's own (previously unwired)
per-run_id lease around every EXECUTING-phase worker-call dispatch --
see CTRL-PROP-008's property-register entry for the precise scope of
what this does and doesn't guarantee (protects against a second,
concurrent controller process double-dispatching the SAME run; does not
itself cap concurrency across DIFFERENT runs, which already holds
trivially from this module's own sequential for-loop).

@spec CTRL-ORCH-001 through CTRL-ORCH-015, CTRL-EXEC-009, CTRL-EXEC-010
"""

from __future__ import annotations

import os
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from modok_controller.candidate_events import candidates_for_project, consume_once
from modok_controller.draft_pr import GitHubPrApi, ProductionExecutionDisabledError, open_draft_pr
from modok_controller.execution import (
    DEFAULT_PROFILE,
    StepResult,
    build_task_result,
    current_worktree_diff,
    handle_verification_failure_reorientation,
    record_target_criterion_outcome,
)
from modok_controller.execution import (
    run_executing_step as _default_run_executing_step,
)
from modok_controller.execution import (
    run_verifying_step as _default_run_verifying_step,
)
from modok_controller.github_api import HttpGitHubApi
from modok_controller.modok_cli import call_modok_json
from modok_controller.policy import ProjectPolicy, ResourceProfile
from modok_controller.resource_guard import GuardOutcome, check_preflight_limits
from modok_controller.run_ledger import (
    TERMINAL_STATES,
    LiveIssueState,
    acquire_lease,
    authorize,
    block_run,
    check_before_execution,
    create_run_from_candidate,
    fail_run,
    get_run,
    increment_retry_count,
    pending_reorientation_resume,
    release_lease,
    transition,
)
from modok_controller.worktree import cleanup_worktree, worktree_handle_for

#: M4G (CTRL-RUN-016/017): how long this process's lease on a run may be
#: held before another process could reclaim it -- generous relative to
#: one EXECUTING attempt's own worker-call timeout (worker_adapter.py's
#: default 180s + 10s buffer), never meant to expire during a live call.
LEASE_TTL_SECONDS = 300

#: M4G (CTRL-ORCH-012/013): this process's own identity for lease
#: ownership -- stable for the process's lifetime, distinct across
#: concurrently-running controller processes.
_PROCESS_LEASE_OWNER = f"pid-{os.getpid()}-{uuid.uuid4().hex[:8]}"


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
    *,
    run_executing_step_fn: Callable[..., StepResult] = _default_run_executing_step,
    run_verifying_step_fn: Callable[..., StepResult] = _default_run_verifying_step,
    build_task_result_fn: Callable[..., object] = build_task_result,
    github_api_fn: Callable[[], GitHubPrApi] = HttpGitHubApi,
    resource_profile: ResourceProfile = DEFAULT_PROFILE,
    check_preflight_limits_fn: Callable[..., GuardOutcome] = check_preflight_limits,
    acquire_lease_fn: Callable[..., bool] = acquire_lease,
    release_lease_fn: Callable[..., None] = release_lease,
    pending_reorientation_resume_fn: Callable[..., dict | None] = pending_reorientation_resume,
    handle_verification_failure_reorientation_fn: Callable[..., StepResult] = (
        handle_verification_failure_reorientation
    ),
    record_target_criterion_outcome_fn: Callable[..., None] = record_target_criterion_outcome,
    current_worktree_diff_fn: Callable[..., str] = current_worktree_diff,
) -> None:
    """Drive a run forward from wherever it currently is -- never re-doing
    a step already committed, never skipping a run that stopped partway
    through (CTRL-ORCH-003, CTRL-ORCH-006). Raises LiveFetchError, leaving
    the run's state untouched, if the live fetch itself fails -- the
    caller (run_cycle) isolates that to this one run, never the whole
    cycle (CTRL-ORCH-008). run_executing_step_fn/run_verifying_step_fn are
    injectable (M4.4) -- same DI convention as modok_call/live_state_fetch
    -- so tests of this module's own resumability/idempotency logic don't
    need a real worktree, model call, or git repo; modok_controller.
    execution's own tests cover what these functions actually do."""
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
        outcome = check_before_execution(
            run_id, _fetch_live(live_state_fetch, run), profile=resource_profile, path=path
        )
        if outcome.blocked:
            return
        state = get_run(run_id, path=path)["state"]  # now EXECUTING

    # M4.4: RETRY_WAIT->EXECUTING happens on the NEXT call, not within this
    # one -- a deliberate pause between repair attempts, not an internal
    # loop one crashed process could abandon mid-repair.
    if state == "RETRY_WAIT":
        transition(run_id, "EXECUTING", reason="retrying", path=path)
        return

    # M4.4: real execution, replacing M1's deterministic no-op. A project
    # with no local_repo_path configured cannot reach real work at all --
    # a deliberate extra safety rail on top of "production execution
    # disabled pending #45," not a gap.
    if state == "EXECUTING":
        outcome = check_before_execution(
            run_id, _fetch_live(live_state_fetch, run), profile=resource_profile, path=path
        )
        if outcome.blocked:
            return

        if policy.local_repo_path is None:
            block_run(run_id, "no local_repo_path configured for this project", path=path)
            return

        # @spec CTRL-ORCH-015 (M4G): replaces the bare retry_count >=
        # MAX_REPAIR_ATTEMPTS check -- same semantics for the default
        # profile, plus wall-clock and assignment-usage bounds.
        run = get_run(run_id, path=path)  # resource_profile/budgets may have just been pinned above
        guard_outcome = check_preflight_limits_fn(run, resource_profile, db_path=path)
        if not guard_outcome.allowed:
            if guard_outcome.terminal == "failed":
                fail_run(run_id, guard_outcome.reason, path=path)
            else:
                block_run(run_id, guard_outcome.reason, path=path)
            _cleanup_run_worktree(run, policy, path=path)
            return

        # @spec CTRL-ORCH-012, CTRL-ORCH-013, CTRL-ORCH-014 (M4G): one
        # in-flight worker call at a time, structurally -- not merely
        # claimed (CTRL-PROP-008). A lease miss is "nothing to do this
        # cycle," not an error or a blocked outcome; the next run_cycle
        # call tries again.
        if not acquire_lease_fn(run_id, owner=_PROCESS_LEASE_OWNER, ttl_seconds=LEASE_TTL_SECONDS, path=path):
            return
        try:
            exec_result = run_executing_step_fn(
                run, policy.local_repo_path, db_path=path, profile=resource_profile
            )
        finally:
            release_lease_fn(run_id, path=path)

        if exec_result.outcome == "blocked":
            block_run(run_id, exec_result.reason, path=path)
            _cleanup_run_worktree(run, policy, path=path)
            return
        if exec_result.outcome == "retry":
            # @spec CTRL-ORCH-010 (M4C): a context-retrieval retry has
            # already recorded itself via its own independent counter
            # (context_retrieval_count) inside run_executing_step -- it
            # must not also consume retry_count/MAX_REPAIR_ATTEMPTS,
            # which bounds repair attempts only.
            if exec_result.counts_as_repair_attempt:
                increment_retry_count(run_id, path=path)
            transition(run_id, "RETRY_WAIT", reason=exec_result.reason, path=path)
            return

        transition(run_id, "VERIFYING", reason=exec_result.reason, path=path)
        state = "VERIFYING"

    if state == "VERIFYING":
        # @spec CTRL-DECIDE-034 fix (M4F, independent review): a crash
        # between a prior re-orientation's own transaction committing
        # and the RETRY_WAIT transition that should have followed never
        # happened is not a fresh VERIFYING failure -- resume the
        # already-recorded decision directly, without re-running
        # verification, recording a second decision, or skipping the
        # repair attempt this cycle was always going to consume.
        resume = pending_reorientation_resume_fn(run, path=path)
        if resume is not None:
            increment_retry_count(run_id, path=path)
            transition(
                run_id, "RETRY_WAIT",
                reason=f"resuming recorded decision: {resume['basis']}", path=path,
            )
            return

        verify_result = run_verifying_step_fn(run)

        if verify_result.outcome == "advance":
            # @spec CTRL-DECIDE-013 through CTRL-DECIDE-016 (M4F): if a
            # prior decision named a target for this run, positively
            # confirm (never infer from the suite-level pass alone)
            # whether that specific target is what actually passed. The
            # winning diff is read fresh from the worktree (the same
            # "never carried in memory from a prior call" discipline
            # build_task_result already uses) -- it was applied by a
            # PRIOR EXECUTING call, not available in this call's memory.
            record_target_criterion_outcome_fn(
                run, verify_result, current_worktree_diff_fn(run), db_path=path,
            )
            transition(run_id, "REVIEW_READY", reason=verify_result.reason, path=path)
            state = "REVIEW_READY"
        else:
            run = get_run(run_id, path=path)  # retry_count may have moved since EXECUTING
            # @spec CTRL-ORCH-015 (M4G): same consolidated check as the
            # EXECUTING-entry branch above -- a failed verification that
            # would otherwise retry still respects wall-clock/assignment
            # budgets, not only retry_count.
            guard_outcome = check_preflight_limits_fn(run, resource_profile, db_path=path)
            if not guard_outcome.allowed:
                if guard_outcome.terminal == "failed":
                    fail_run(run_id, guard_outcome.reason, path=path)
                else:
                    block_run(run_id, guard_outcome.reason, path=path)
                _cleanup_run_worktree(run, policy, path=path)
                return

            # @spec CTRL-DECIDE-007 through CTRL-DECIDE-012 (M4F.2):
            # before an ordinary retry, see whether the failure's own
            # traceback implicates evidence outside the currently
            # compiled context -- and if so, retrieve it (or, when
            # genuinely outside this run's authorized scope, block for
            # human clarification) instead of blindly retrying
            # unchanged. retry_count is still incremented exactly as
            # before either way -- re-orientation enriches what context
            # the next repair attempt has, it does not change whether
            # that attempt counts as one.
            reorientation_result = handle_verification_failure_reorientation_fn(
                run, policy.local_repo_path, verify_result, profile=resource_profile, db_path=path,
            )
            if reorientation_result.outcome == "blocked":
                block_run(run_id, reorientation_result.reason, path=path)
                _cleanup_run_worktree(run, policy, path=path)
                return

            increment_retry_count(run_id, path=path)
            transition(run_id, "RETRY_WAIT", reason=reorientation_result.reason, path=path)
            return

    # M4.5: open a draft PR before marking COMPLETED -- "completed" for
    # this gate means "turned into a draft PR," not just "tests passed."
    # PRODUCTION_EXECUTION_ENABLED stays False pending #45; a run simply
    # stays at REVIEW_READY (not an error, not BLOCKED) until it flips --
    # the next cycle after it does picks this run up automatically.
    if state == "REVIEW_READY":
        task_result = build_task_result_fn(run)
        head_branch = f"modok-run/{run_id}"
        try:
            open_draft_pr(
                run_id,
                policy.repo,
                run["ticket_id"],
                head_branch,
                policy.allowed_branch,
                task_result,
                github_api_fn(),
                path=path,
            )
        except ProductionExecutionDisabledError:
            return
        transition(run_id, "COMPLETED", path=path)
        _cleanup_run_worktree(run, policy, path=path)


def _cleanup_run_worktree(run: dict, policy: ProjectPolicy, *, path: Path | None) -> None:
    """Best-effort: a run reaching a terminal state always tries to free
    its worktree, but a cleanup failure (e.g. the worktree was never
    created because EXECUTING blocked before creating one) must not mask
    the actual terminal-state transition that already committed."""
    if policy.local_repo_path is None:
        return
    handle = worktree_handle_for(run["run_id"], run["pinned_content_hash"])
    if not handle.path.exists():
        return
    try:
        cleanup_worktree(handle, policy.local_repo_path, path=path)
    except Exception:
        pass


def run_cycle(
    project_slug: str,
    policy: ProjectPolicy,
    *,
    modok_call: Callable[[list[str]], dict] = call_modok_json,
    live_state_fetch: Callable[[dict], LiveIssueState],
    path: Path | None = None,
    run_executing_step_fn: Callable[..., StepResult] = _default_run_executing_step,
    run_verifying_step_fn: Callable[..., StepResult] = _default_run_verifying_step,
    build_task_result_fn: Callable[..., object] = build_task_result,
    github_api_fn: Callable[[], GitHubPrApi] = HttpGitHubApi,
    resource_profile: ResourceProfile = DEFAULT_PROFILE,
    pending_reorientation_resume_fn: Callable[..., dict | None] = pending_reorientation_resume,
    handle_verification_failure_reorientation_fn: Callable[..., StepResult] = (
        handle_verification_failure_reorientation
    ),
    record_target_criterion_outcome_fn: Callable[..., None] = record_target_criterion_outcome,
    current_worktree_diff_fn: Callable[..., str] = current_worktree_diff,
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
            _advance_run(
                run_id,
                policy,
                live_state_fetch,
                path,
                run_executing_step_fn=run_executing_step_fn,
                run_verifying_step_fn=run_verifying_step_fn,
                build_task_result_fn=build_task_result_fn,
                github_api_fn=github_api_fn,
                resource_profile=resource_profile,
                pending_reorientation_resume_fn=pending_reorientation_resume_fn,
                handle_verification_failure_reorientation_fn=handle_verification_failure_reorientation_fn,
                record_target_criterion_outcome_fn=record_target_criterion_outcome_fn,
                current_worktree_diff_fn=current_worktree_diff_fn,
            )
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
