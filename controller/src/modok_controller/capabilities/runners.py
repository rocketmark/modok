"""Approved test/lint/build runners (M2.4). A command is always selected
from a static dict by name -- never built from issue text or model
output, even if the selecting name itself were somehow attacker-
controlled, the worst case is "name not found," never arbitrary command
execution. See docs/llds/ctrl-sandbox.md.

@spec CTRL-SB-008, CTRL-SB-009, CTRL-SB-010
"""

from __future__ import annotations

from pathlib import Path

from modok_controller.capability import (
    CapabilityRegistry,
    CapabilityResult,
    CapabilitySpec,
    ResourceLimits,
    SideEffect,
)
from modok_controller.sandbox import SandboxPolicy, run_sandboxed

#: Static, code-declared command policies. Never populated from issue
#: text, model output, or any runtime input -- extend this dict in code,
#: in a reviewed change, to approve a new command.
APPROVED_COMMANDS: dict[str, tuple[str, ...]] = {
    "pytest": ("python3", "-m", "pytest", "-q"),
    "ruff": ("ruff", "check", "."),
}


def run_approved_command(
    policy_name: str,
    cwd: Path,
    *,
    timeout_seconds: float = 300.0,
    cpu_seconds: float | None = 120.0,
    approved_commands: dict[str, tuple[str, ...]] | None = None,
    extra_args: tuple[str, ...] = (),
) -> CapabilityResult:
    # @spec CTRL-SB-008
    commands = approved_commands if approved_commands is not None else APPROVED_COMMANDS
    command = commands.get(policy_name)
    if command is None:
        return CapabilityResult(
            capability_name="run_approved_command",
            status="error",
            error_message=f"not an approved command: {policy_name!r}",
        )

    # M4F: extra_args appends to the statically-approved base command --
    # never sourced from issue text or model output, only ever
    # controller-internal, deterministic values (e.g. a per-attempt
    # --junitxml report path) the caller itself constructs. The base
    # command policy_name selects remains exactly as static/code-
    # declared as before; this never lets a caller substitute or
    # override it, only append to it.
    full_command = command + extra_args if extra_args else command

    # @spec CTRL-SB-009
    policy = SandboxPolicy(
        command=full_command, cwd=cwd, timeout_seconds=timeout_seconds, cpu_seconds=cpu_seconds
    )
    result = run_sandboxed(policy)
    return CapabilityResult(
        capability_name="run_approved_command",
        status=result.status,
        exit_code=result.exit_code,
        stdout_excerpt=result.stdout_excerpt,
        stderr_excerpt=result.stderr_excerpt,
        duration_seconds=result.duration_seconds,
        error_message=result.error_message,
    )


def register_into(registry: CapabilityRegistry) -> None:
    # @spec CTRL-SB-010
    registry.register(
        CapabilitySpec(
            name="run_approved_command",
            version=1,
            description="run_approved_command",
            required_permissions=frozenset({"worktree:write"}),
            resource_limits=ResourceLimits(timeout_seconds=300.0, cpu_seconds=120.0),
            idempotent=False,
            side_effect=SideEffect.WORKTREE_WRITE,
        ),
        run_approved_command,
    )
