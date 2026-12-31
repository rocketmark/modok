"""Structured patch proposal contract and validation (M4.3).

A model's response is data, not a permit to act on it -- every field is
validated deterministically before a PatchProposal is ever handed to the
apply/verify step (M4.4). Validation here is intentionally strict, not
lenient: malformed JSON is rejected outright (no bracket-scanning salvage
like the diagnostic-plane gateway's _extract_json -- that leniency fits
low-stakes metadata proposals, not code patches), any path outside the
work packet's allowed_paths is rejected, and a revision mismatch is
rejected unconditionally. Never executes anything the model proposes;
"diff" is text, applied later by git apply (M4.4), never by a shell.

@spec CTRL-PATCH-001 through CTRL-PATCH-008
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from modok_controller.work_packet import WorkPacket

_ALLOWED_STATUSES = frozenset({"complete", "needs_more_context", "blocked"})
_DIFF_HEADER_RE = re.compile(r"^(?:---|\+\+\+)\s+(?:a/|b/)?(\S+)")


class PatchProposalError(Exception):
    """Raised when a model's response cannot be turned into a valid,
    safe PatchProposal. Always carries a specific reason -- never a
    generic failure."""


@dataclass(frozen=True)
class PatchProposal:
    schema_version: int
    base_revision: str
    completion_status: str  # "complete" | "needs_more_context" | "blocked"
    diff: str
    requested_path: str | None
    explanation: str


def _extract_diff_paths(diff_text: str) -> set[str]:
    paths: set[str] = set()
    for line in diff_text.splitlines():
        match = _DIFF_HEADER_RE.match(line)
        if match and match.group(1) != "/dev/null":
            paths.add(match.group(1))
    return paths


# @spec CTRL-PATCH-001 through CTRL-PATCH-008
def parse_patch_proposal(raw_content: str, *, packet: WorkPacket) -> PatchProposal:
    try:
        data = json.loads(raw_content)
    except json.JSONDecodeError as exc:
        raise PatchProposalError(f"model response is not valid JSON: {exc}") from exc

    if not isinstance(data, dict):
        raise PatchProposalError("model response JSON is not an object")

    required = {"base_revision", "completion_status", "diff", "explanation"}
    missing = required - data.keys()
    if missing:
        raise PatchProposalError(f"missing required fields: {sorted(missing)}")

    status = data["completion_status"]
    if status not in _ALLOWED_STATUSES:
        raise PatchProposalError(f"unknown completion_status: {status!r}")

    base_revision = data["base_revision"]
    if base_revision != packet.pinned_commit:
        raise PatchProposalError(
            f"stale base_revision: model echoed {base_revision!r}, "
            f"packet was pinned to {packet.pinned_commit!r}"
        )

    diff = data["diff"] or ""
    requested_path = data.get("requested_path") or None

    if status == "complete":
        if not diff.strip():
            raise PatchProposalError("completion_status=complete but diff is empty")
        touched = _extract_diff_paths(diff)
        if not touched:
            raise PatchProposalError("completion_status=complete but diff touches no recognizable path")
        disallowed = touched - set(packet.allowed_paths)
        if disallowed:
            raise PatchProposalError(f"diff touches disallowed paths: {sorted(disallowed)}")
    elif status == "needs_more_context":
        if not requested_path:
            raise PatchProposalError(
                "completion_status=needs_more_context but requested_path is missing"
            )
        if diff.strip():
            raise PatchProposalError("completion_status=needs_more_context but diff is non-empty")
    else:  # blocked
        if diff.strip():
            raise PatchProposalError("completion_status=blocked but diff is non-empty")

    return PatchProposal(
        schema_version=1,
        base_revision=base_revision,
        completion_status=status,
        diff=diff,
        requested_path=requested_path,
        explanation=str(data.get("explanation", "")),
    )
