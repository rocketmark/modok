"""Path containment -- the check that makes "no access to shared
checkout" (M2.3) and bounded file/text operations (M2.2) actually
enforceable. See docs/llds/ctrl-path-safety.md.

@spec CTRL-PATH-001, CTRL-PATH-002, CTRL-PATH-003, CTRL-PATH-004
"""

from __future__ import annotations

from pathlib import Path


class PathEscapeError(Exception):
    """Raised when a candidate path resolves outside its required base
    directory -- via a `..` segment or a symlink, resolved paths either way."""


def resolve_within(base: Path, candidate: Path | str) -> Path:
    """Resolve `candidate` (interpreted relative to `base` if not already
    absolute within it) and verify it is `base` itself or genuinely nested
    under it, after resolving symlinks on both sides. Does not require
    `candidate` to exist (CTRL-PATH-004) -- a path about to be written is
    a valid input.
    """
    resolved_base = base.resolve(strict=False)
    candidate_path = Path(candidate)
    if not candidate_path.is_absolute():
        candidate_path = base / candidate_path
    resolved_candidate = candidate_path.resolve(strict=False)

    if resolved_candidate != resolved_base and not resolved_candidate.is_relative_to(resolved_base):
        raise PathEscapeError(f"{candidate!r} resolves outside base {base!r}")

    return resolved_candidate
