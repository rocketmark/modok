"""Execution & verification (M4.4) -- replaces _advance_run's hardcoded
EXECUTING/VERIFYING no-ops (M1) with real work: compile context, pack a
work packet, invoke the worker, validate its proposal, apply it in an
isolated worktree, run tests.

One orchestrator call does at most one attempt. A repair is resumed
through the Run Ledger's own RETRY_WAIT state (already declared in M1's
TRANSITIONS) rather than an internal loop -- consistent with "resumable,
idempotent, no duplicate side effects": each cycle call does bounded
work and leaves a clear resumption point, never a long-running loop one
crashed process could silently abandon mid-repair.

needs_more_context resolves the requested evidence through an existing
read-only capability and resumes via RETRY_WAIT, bounded independently
of repair attempts (M4C, docs/adr/0015-bounded-iterative-context-
retrieval.md) -- closing the gap this module's own M4.4 docstring and
docs/llds/ctrl-execution.md's Open Questions previously named as
deliberately deferred. See docs/llds/ctrl-context-retrieval.md.

M4G (docs/llds/ctrl-resource-guard.md): the wall-clock check previously
here, and the needs_more_context budget check previously inline in
_handle_needs_more_context, are now resource_guard.check_preflight_limits
(called by _advance_run, before this module is even invoked) and
resource_guard.check_retrieval_limits (called below) respectively --
profile-resolved bounds, not bare module constants. MAX_REPAIR_ATTEMPTS/
MAX_CONTEXT_RETRIEVALS/MAX_EXECUTION_WALLCLOCK_SECONDS/TOKEN_BUDGET/
RESERVED_OUTPUT_TOKENS/WORK_PACKET_MAX_BYTES remain as DEFAULT_PROFILE's
own values -- unchanged behavior for any run using the default profile.

@spec CTRL-EXEC-001 through CTRL-EXEC-017
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable

from modok_controller.capabilities.patch_apply import apply_patch
from modok_controller.capabilities.runners import run_approved_command
from modok_controller.capability import CapabilityResult
from modok_controller.context_compiler import (
    CompiledContext,
    RetrievalOutcome,
    compile_context,
    resolve_retrieval_request,
)
from modok_controller.draft_pr import TaskResult
from modok_controller.patch_proposal import PatchProposal, PatchProposalError, parse_patch_proposal
from modok_controller.policy import ResourceProfile
from modok_controller.resource_guard import GuardOutcome, check_retrieval_limits
from modok_controller.run_ledger import (
    increment_context_retrieval_count,
    load_context_retrievals,
    record_context_retrieval,
    reserve_pending_usage,
)
from modok_controller.work_packet import (
    WorkPacket,
    WorkPacketTooLargeError,
    pack_work_packet,
    save_work_packet,
)
from modok_controller.worker_adapter import WorkerInvocation, invoke_worker
from modok_controller.worktree import (
    create_worktree,
    reset_worktree,
    worktree_exists,
    worktree_handle_for,
)

MAX_REPAIR_ATTEMPTS = 2
MAX_CONTEXT_RETRIEVALS = 3
MAX_EXECUTION_WALLCLOCK_SECONDS = 1800  # 30 minutes; see docs/llds/ctrl-context-retrieval.md Decisions
TOKEN_BUDGET = 60_000
RESERVED_OUTPUT_TOKENS = 4_000
WORK_PACKET_MAX_BYTES = 2_000_000

#: M4G: the pre-M4G constants' exact values -- any caller (tests
#: included) that doesn't pass a profile explicitly gets identical
#: behavior to before this milestone. assignment_token_budget/
#: assignment_cloud_budget_usd are explicitly None (not a numeric
#: default) -- a caller using this fallback never configured an
#: assignment-level cap, so resource_guard skips that check entirely
#: rather than retroactively imposing one nobody asked for.
DEFAULT_PROFILE = ResourceProfile(
    name="engineering",
    max_repair_attempts=MAX_REPAIR_ATTEMPTS,
    max_context_retrievals=MAX_CONTEXT_RETRIEVALS,
    max_execution_wallclock_seconds=MAX_EXECUTION_WALLCLOCK_SECONDS,
    active_context_token_budget=TOKEN_BUDGET,
    reserved_output_tokens=RESERVED_OUTPUT_TOKENS,
    work_packet_max_bytes=WORK_PACKET_MAX_BYTES,
    assignment_token_budget=None,
    assignment_cloud_budget_usd=None,
)


@dataclass(frozen=True)
class StepResult:
    outcome: str  # "advance" | "retry" | "blocked" | "failed"
    reason: str
    changed_paths: tuple[str, ...] = ()
    commands_executed: tuple[str, ...] = ()
    diff: str = ""
    # M4C: False only for a context-retrieval retry -- _advance_run must
    # not count it against retry_count/MAX_REPAIR_ATTEMPTS, which bounds
    # repair attempts only (CTRL-ORCH-010). Every other retry cause keeps
    # the pre-M4C default unchanged.
    counts_as_repair_attempt: bool = True


def _allowed_paths_from(compiled: CompiledContext) -> tuple[str, ...]:
    # @spec CTRL-EXEC-002
    return tuple(sorted({
        r.path for r in compiled.references
        if r.kind in ("code", "test") and r.status == "resolved"
    }))


def _load_accumulated_references(
    run_id: str,
    project_slug: str,
    repo_path: Path,
    *,
    load_context_retrievals_fn,
    resolve_retrieval_request_fn,
    db_path: Path | None,
):
    # @spec CTRL-EXEC-013: re-resolved fresh every attempt, never from
    # stored content -- context_retrievals holds pointers only.
    refs = []
    for row in load_context_retrievals_fn(run_id, path=db_path):
        if row["outcome"] != "resolved":
            continue
        retrieval: RetrievalOutcome = resolve_retrieval_request_fn(
            row["requested_reference"], project_slug, repo_path
        )
        if retrieval.outcome == "resolved" and retrieval.reference is not None:
            refs.append(retrieval.reference)
    return tuple(refs)


def _with_extra_references(compiled: CompiledContext, extra: tuple) -> CompiledContext:
    return replace(compiled, references=compiled.references + extra)


def _handle_needs_more_context(
    run: dict,
    repo_path: Path,
    proposal: PatchProposal,
    packing_context: CompiledContext,
    *,
    resolve_retrieval_request_fn,
    record_context_retrieval_fn,
    increment_context_retrieval_count_fn,
    db_path: Path | None,
    profile: ResourceProfile = DEFAULT_PROFILE,
    check_retrieval_limits_fn: Callable[..., GuardOutcome] = check_retrieval_limits,
) -> StepResult:
    # @spec CTRL-EXEC-007 (exhausted), CTRL-EXEC-015 (honored)
    guard_outcome = check_retrieval_limits_fn(run, profile, db_path=db_path)
    if not guard_outcome.allowed:
        return StepResult(
            outcome="blocked",
            reason=f"{guard_outcome.reason}; last request: {proposal.requested_path}",
        )

    requested = proposal.requested_path
    retrieval: RetrievalOutcome = resolve_retrieval_request_fn(requested, run["project_slug"], repo_path)

    # @spec CTRL-EXEC-016: a request that resolves to a reference already
    # present (this attempt's own compiled+accumulated set) is recorded
    # as "duplicate", not "resolved" -- still consumes the budget.
    already_present = retrieval.reference is not None and any(
        r.path == retrieval.reference.path for r in packing_context.references
    )
    outcome = "duplicate" if already_present else retrieval.outcome
    byte_size = len((retrieval.reference.excerpt or "").encode("utf-8")) if retrieval.reference else 0

    record_context_retrieval_fn(
        run["run_id"], requested, retrieval.capability_used, outcome, byte_size=byte_size, path=db_path
    )
    increment_context_retrieval_count_fn(run["run_id"], path=db_path)

    return StepResult(
        outcome="retry",
        reason=f"requested additional context: {requested} ({outcome})",
        counts_as_repair_attempt=False,
    )


def _build_packet(
    run_id: str, compiled: CompiledContext, allowed_paths: tuple[str, ...], profile: ResourceProfile
) -> WorkPacket:
    return pack_work_packet(
        compiled,
        run_id=run_id,
        objective=compiled.issue_summary or f"Address ticket {compiled.ticket_id}.",
        acceptance_criteria=("All verification commands below pass.",),
        allowed_paths=allowed_paths,
        spec_references=(),
        tool_names=("read_file", "text_search"),
        output_schema=(
            'JSON object: {"base_revision", "completion_status", "diff", '
            '"requested_path", "explanation"} -- see worker_adapter\'s system prompt'
        ),
        verification_commands=("pytest",),
        token_budget=profile.active_context_token_budget,
        reserved_output_tokens=profile.reserved_output_tokens,
    )


# @spec CTRL-EXEC-001, CTRL-EXEC-003, CTRL-EXEC-004
def run_executing_step(
    run: dict,
    repo_path: Path,
    *,
    compile_context_fn: Callable[..., CompiledContext] = compile_context,
    invoke_worker_fn: Callable[..., WorkerInvocation] = invoke_worker,
    apply_patch_fn: Callable[..., CapabilityResult] = apply_patch,
    create_worktree_fn=create_worktree,
    worktree_exists_fn=worktree_exists,
    reset_worktree_fn=reset_worktree,
    worktree_handle_for_fn=worktree_handle_for,
    save_work_packet_fn=save_work_packet,
    resolve_retrieval_request_fn: Callable[..., RetrievalOutcome] = resolve_retrieval_request,
    record_context_retrieval_fn=record_context_retrieval,
    increment_context_retrieval_count_fn=increment_context_retrieval_count,
    load_context_retrievals_fn=load_context_retrievals,
    reserve_pending_usage_fn=reserve_pending_usage,
    db_path: Path | None = None,
    profile: ResourceProfile = DEFAULT_PROFILE,
) -> StepResult:
    """One EXECUTING attempt: compile -> pack -> invoke -> validate ->
    apply. Never raises for a model/validation/apply failure -- those are
    StepResult(outcome="retry"/"blocked"/"failed"), the well-characterized
    outcomes the gate requires. Only a genuine infrastructure error
    (context compilation itself failing, worktree creation failing)
    propagates as an exception.

    M4G: the repair-attempt/wall-clock/assignment-usage preflight check
    (resource_guard.check_preflight_limits) is the caller's
    (_advance_run's) responsibility, before this function is even
    invoked -- not repeated here. `profile` is threaded through for the
    two checks that remain this function's own concern: the work-packet
    token budget (_build_packet) and the needs_more_context retrieval
    budget (_handle_needs_more_context)."""
    run_id = run["run_id"]
    pinned_commit = run["pinned_content_hash"]

    compiled = compile_context_fn(run["project_slug"], run["ticket_id"], repo_path)
    # @spec CTRL-EXEC-017: allowed_paths derives from compile_context's own
    # references only -- computed before any retrieved reference is
    # appended, so retrieval can never expand write authority.
    allowed_paths = _allowed_paths_from(compiled)
    if not allowed_paths:
        return StepResult(
            outcome="blocked",
            reason="no modifiable files were resolved from context for this ticket",
        )

    # @spec CTRL-EXEC-013: accumulated retrievals appended strictly after
    # the originally-compiled references -- prefix-cache-friendly.
    retrieved_refs = _load_accumulated_references(
        run_id,
        run["project_slug"],
        repo_path,
        load_context_retrievals_fn=load_context_retrievals_fn,
        resolve_retrieval_request_fn=resolve_retrieval_request_fn,
        db_path=db_path,
    )
    packing_context = compiled if not retrieved_refs else _with_extra_references(compiled, retrieved_refs)

    try:
        packet = _build_packet(run_id, packing_context, allowed_paths, profile)
    except WorkPacketTooLargeError as exc:
        # @spec CTRL-EXEC-014
        return StepResult(outcome="blocked", reason=f"context size budget exceeded: {exc}")
    save_work_packet_fn(packet, max_bytes=profile.work_packet_max_bytes, path=db_path)

    if worktree_exists_fn(run_id):
        handle = worktree_handle_for_fn(run_id, packet.pinned_commit)
        reset_worktree_fn(handle)
    else:
        handle = create_worktree_fn(repo_path, packet.pinned_commit, run_id, path=db_path)

    # @spec CTRL-EXEC-018 (independent review follow-up: accounting-
    # visibility-lag fix). Reserved BEFORE dispatch, only when this run
    # actually has an assignment token budget pinned -- a run using
    # DEFAULT_PROFILE (no assignment budget at all) has nothing for
    # resource_guard to ever read or clear this reservation against, so
    # skip writing it rather than leaving unused state to accumulate.
    # See docs/llds/ctrl-resource-guard.md; the reservation itself is
    # cleared by resource_guard.check_preflight_limits once reconciled
    # usage confirms it (or it times out), never by this function.
    if run.get("assignment_token_budget") is not None:
        reserve_pending_usage_fn(
            run_id, profile.active_context_token_budget + profile.reserved_output_tokens, path=db_path
        )

    try:
        # M4D: retry_count is already on the run row (ADR-0012 correlation);
        # threaded through so a LiteLLM-accounted backend's accounting can
        # distinguish repeat attempts at the same run from one another.
        invocation = invoke_worker_fn(packet, retry_count=run["retry_count"])
    except Exception as exc:
        # The worker call itself failed (unreachable backend, modok CLI
        # not installed/runnable, timeout, ...) -- an infrastructure
        # failure, not a model response to validate. Bounded retry, same
        # as an invalid model response, rather than letting this
        # propagate uncaught through _advance_run/run_cycle.
        return StepResult(outcome="retry", reason=f"worker call failed: {exc}")

    try:
        proposal: PatchProposal = parse_patch_proposal(invocation.raw_content, packet=packet)
    except PatchProposalError as exc:
        return StepResult(outcome="retry", reason=f"model response invalid: {exc}")

    if proposal.completion_status == "blocked":
        return StepResult(outcome="blocked", reason=f"model reported blocked: {proposal.explanation}")

    if proposal.completion_status == "needs_more_context":
        return _handle_needs_more_context(
            run,
            repo_path,
            proposal,
            packing_context,
            resolve_retrieval_request_fn=resolve_retrieval_request_fn,
            record_context_retrieval_fn=record_context_retrieval_fn,
            increment_context_retrieval_count_fn=increment_context_retrieval_count_fn,
            db_path=db_path,
            profile=profile,
        )

    apply_result = apply_patch_fn(handle.path, proposal.diff, packet.allowed_paths)
    if apply_result.status != "ok":
        return StepResult(outcome="retry", reason=f"patch failed to apply: {apply_result.error_message}")

    return StepResult(
        outcome="advance",
        reason="patch applied, pending test verification",
        changed_paths=tuple((apply_result.data or {}).get("changed_paths", ())),
        diff=proposal.diff,
    )


# @spec CTRL-EXEC-003
def run_verifying_step(
    run: dict,
    *,
    run_tests_fn: Callable[[Path], CapabilityResult] | None = None,
    worktree_handle_for_fn=worktree_handle_for,
) -> StepResult:
    """Runs the one verification command (pytest) against the worktree an
    EXECUTING step already applied a patch into."""
    handle = worktree_handle_for_fn(run["run_id"], run["pinned_content_hash"])
    run_tests = run_tests_fn or (lambda cwd: run_approved_command("pytest", cwd=cwd))
    result = run_tests(handle.path)

    if result.status == "ok" and result.exit_code == 0:
        return StepResult(outcome="advance", reason="tests passed", commands_executed=("pytest",))
    return StepResult(
        outcome="retry",
        reason=f"tests failed: {result.stderr_excerpt or result.stdout_excerpt or result.error_message}",
        commands_executed=("pytest",),
    )


# @spec CTRL-EXEC-011
def build_task_result(
    run: dict, *, worktree_handle_for_fn=worktree_handle_for
) -> TaskResult:
    """Built fresh from the real worktree's uncommitted diff at
    REVIEW_READY, rather than carried in memory from the EXECUTING call
    that applied the patch -- correct even when REVIEW_READY is reached
    on a later orchestrator call than the one that did the work."""
    handle = worktree_handle_for_fn(run["run_id"], run["pinned_content_hash"])
    diff_proc = subprocess.run(
        ["git", "-C", str(handle.path), "diff", "--name-only"], capture_output=True, text=True
    )
    changed_paths = tuple(sorted(p for p in diff_proc.stdout.splitlines() if p))

    return TaskResult(
        schema_version=1,
        run_id=run["run_id"],
        status="completed",
        changed_paths=changed_paths,
        commands_executed=("pytest",),
        verified=True,
        evidence_pointers=(f"worktree:{handle.path}",),
        unresolved_concerns=(),
        proposed_next_action="Review and merge the proposed change.",
    )
