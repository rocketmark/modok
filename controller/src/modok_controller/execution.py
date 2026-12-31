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

needs_more_context escalates to BLOCKED rather than auto-retrying with
expanded context this milestone -- both are named as acceptable in the
Evolution Plan's own wording ("request bounded evidence or escalate");
auto-retrying would require persisting an updated WorkPacket/allowed-path
set across calls for a case this milestone's fixtures don't yet need.
See docs/llds/ctrl-execution.md Open Questions.

@spec CTRL-EXEC-001 through CTRL-EXEC-011
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from modok_controller.capabilities.patch_apply import apply_patch
from modok_controller.capabilities.runners import run_approved_command
from modok_controller.capability import CapabilityResult
from modok_controller.context_compiler import CompiledContext, compile_context
from modok_controller.draft_pr import TaskResult
from modok_controller.patch_proposal import PatchProposal, PatchProposalError, parse_patch_proposal
from modok_controller.work_packet import WorkPacket, pack_work_packet, save_work_packet
from modok_controller.worker_adapter import WorkerInvocation, invoke_worker
from modok_controller.worktree import create_worktree, reset_worktree, worktree_exists, worktree_handle_for

MAX_REPAIR_ATTEMPTS = 2
TOKEN_BUDGET = 60_000
RESERVED_OUTPUT_TOKENS = 4_000
WORK_PACKET_MAX_BYTES = 2_000_000


@dataclass(frozen=True)
class StepResult:
    outcome: str  # "advance" | "retry" | "blocked" | "failed"
    reason: str
    changed_paths: tuple[str, ...] = ()
    commands_executed: tuple[str, ...] = ()
    diff: str = ""


def _allowed_paths_from(compiled: CompiledContext) -> tuple[str, ...]:
    # @spec CTRL-EXEC-002
    return tuple(sorted({
        r.path for r in compiled.references
        if r.kind in ("code", "test") and r.status == "resolved"
    }))


def _build_packet(run_id: str, compiled: CompiledContext, allowed_paths: tuple[str, ...]) -> WorkPacket:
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
        token_budget=TOKEN_BUDGET,
        reserved_output_tokens=RESERVED_OUTPUT_TOKENS,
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
    db_path: Path | None = None,
) -> StepResult:
    """One EXECUTING attempt: compile -> pack -> invoke -> validate ->
    apply. Never raises for a model/validation/apply failure -- those are
    StepResult(outcome="retry"/"blocked"/"failed"), the well-characterized
    outcomes the gate requires. Only a genuine infrastructure error
    (context compilation itself failing, worktree creation failing)
    propagates as an exception."""
    run_id = run["run_id"]
    pinned_commit = run["pinned_content_hash"]

    compiled = compile_context_fn(run["project_slug"], run["ticket_id"], repo_path)
    allowed_paths = _allowed_paths_from(compiled)
    if not allowed_paths:
        return StepResult(
            outcome="blocked",
            reason="no modifiable files were resolved from context for this ticket",
        )

    packet = _build_packet(run_id, compiled, allowed_paths)
    save_work_packet_fn(packet, max_bytes=WORK_PACKET_MAX_BYTES, path=db_path)

    if worktree_exists_fn(run_id):
        handle = worktree_handle_for_fn(run_id, packet.pinned_commit)
        reset_worktree_fn(handle)
    else:
        handle = create_worktree_fn(repo_path, packet.pinned_commit, run_id, path=db_path)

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
        return StepResult(
            outcome="blocked",
            reason=(
                f"model requested additional context ({proposal.requested_path}) "
                f"not provided this milestone: {proposal.explanation}"
            ),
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
