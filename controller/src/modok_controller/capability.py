"""Capability contract and result envelope (M2.1 + M2.5). Every mechanical
operation the controller performs under its own authority is a
statically-registered, typed function -- never a string assembled from
issue text or model output. See docs/llds/ctrl-capability.md.

@spec CTRL-CAP-001, CTRL-CAP-002, CTRL-CAP-003, CTRL-CAP-004
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Callable


class SideEffect(Enum):
    NONE = "none"
    WORKTREE_WRITE = "worktree_write"


@dataclass(frozen=True)
class ResourceLimits:
    timeout_seconds: float = 30.0
    cpu_seconds: float | None = None
    max_output_bytes: int = 1_000_000


@dataclass(frozen=True)
class CapabilitySpec:
    name: str
    version: int
    description: str
    required_permissions: frozenset[str]
    resource_limits: ResourceLimits
    idempotent: bool
    side_effect: SideEffect
    errors: tuple[type[Exception], ...] = ()


@dataclass(frozen=True)
class ArtifactPointer:
    kind: str
    path: str
    size_bytes: int


@dataclass(frozen=True)
class CapabilityResult:
    capability_name: str
    status: str
    exit_code: int | None = None
    stdout_excerpt: str = ""
    stderr_excerpt: str = ""
    data: dict | None = None
    duration_seconds: float = 0.0
    artifacts: tuple[ArtifactPointer, ...] = field(default_factory=tuple)
    error_message: str | None = None


class CapabilityRegistry:
    """Instance-based -- see docs/llds/ctrl-capability.md Decisions &
    Alternatives for why this is never a module-level global."""

    def __init__(self) -> None:
        self._capabilities: dict[str, tuple[CapabilitySpec, Callable]] = {}

    def register(self, spec: CapabilitySpec, fn: Callable[..., CapabilityResult]) -> None:
        # @spec CTRL-CAP-001
        if spec.name in self._capabilities:
            raise ValueError(f"capability already registered: {spec.name}")
        self._capabilities[spec.name] = (spec, fn)

    def get(self, name: str) -> tuple[CapabilitySpec, Callable] | None:
        # @spec CTRL-CAP-002
        return self._capabilities.get(name)

    def names(self) -> list[str]:
        return sorted(self._capabilities)
