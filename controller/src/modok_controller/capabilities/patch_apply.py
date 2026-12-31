"""apply_patch capability (M4.4) -- the only way a validated PatchProposal's
diff ever reaches a real file. Never interprets diff content as a command;
`git apply` is git's own plumbing for this exact operation, the same
trust level as worktree.py's own direct git calls (no sandbox wrapping --
git-apply needs no network, and the paths it may touch were already
checked against the work packet's allowed_paths by
patch_proposal.parse_patch_proposal; this capability re-checks that
independently, in defense of a caller that didn't go through that path).

@spec CTRL-APPLY-001 through CTRL-APPLY-005
"""

from __future__ import annotations

import re
import subprocess
import tempfile
from pathlib import Path

from modok_controller.capability import (
    CapabilityRegistry,
    CapabilityResult,
    CapabilitySpec,
    ResourceLimits,
    SideEffect,
)
from modok_controller.path_safety import PathEscapeError, resolve_within

_DIFF_HEADER_RE = re.compile(r"^(?:---|\+\+\+)\s+(?:a/|b/)?(\S+)")


def _diff_touched_paths(diff_text: str) -> set[str]:
    paths: set[str] = set()
    for line in diff_text.splitlines():
        match = _DIFF_HEADER_RE.match(line)
        if match and match.group(1) != "/dev/null":
            paths.add(match.group(1))
    return paths


def apply_patch(worktree_path: Path, diff_text: str, allowed_paths: tuple[str, ...]) -> CapabilityResult:
    # @spec CTRL-APPLY-001, CTRL-APPLY-002
    touched = _diff_touched_paths(diff_text)
    disallowed = touched - set(allowed_paths)
    if disallowed:
        return CapabilityResult(
            capability_name="apply_patch",
            status="error",
            error_message=f"diff touches disallowed paths: {sorted(disallowed)}",
        )

    try:
        for rel_path in touched:
            resolve_within(worktree_path, rel_path)  # @spec CTRL-APPLY-003
    except PathEscapeError as exc:
        return CapabilityResult(capability_name="apply_patch", status="error", error_message=str(exc))

    with tempfile.NamedTemporaryFile(mode="w", suffix=".diff", delete=False) as fd:
        fd.write(diff_text)
        patch_file = fd.name

    try:
        check = subprocess.run(
            ["git", "-C", str(worktree_path), "apply", "--check", patch_file],
            capture_output=True,
            text=True,
        )
        if check.returncode != 0:
            # @spec CTRL-APPLY-004
            return CapabilityResult(
                capability_name="apply_patch",
                status="error",
                error_message=f"git apply --check failed: {check.stderr.strip()}",
            )

        # @spec CTRL-APPLY-005
        applied = subprocess.run(
            ["git", "-C", str(worktree_path), "apply", patch_file],
            capture_output=True,
            text=True,
        )
        if applied.returncode != 0:
            return CapabilityResult(
                capability_name="apply_patch",
                status="error",
                error_message=f"git apply failed: {applied.stderr.strip()}",
            )
    finally:
        Path(patch_file).unlink(missing_ok=True)

    return CapabilityResult(
        capability_name="apply_patch",
        status="ok",
        data={"changed_paths": sorted(touched)},
    )


def register_into(registry: CapabilityRegistry) -> None:
    registry.register(
        CapabilitySpec(
            name="apply_patch",
            version=1,
            description="apply_patch",
            required_permissions=frozenset({"worktree:write"}),
            resource_limits=ResourceLimits(timeout_seconds=30.0),
            idempotent=False,
            side_effect=SideEffect.WORKTREE_WRITE,
        ),
        apply_patch,
    )
