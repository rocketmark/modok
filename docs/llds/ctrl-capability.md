# Controller: Capability Contract & Result Envelope (M2.1 + M2.5)

*Execution Controller plane. `MODOK-Evolution-Plan.md` § M2.1/M2.5.*

## Context and Design Philosophy

Every mechanical operation the controller performs under its own authority — reading a file, diffing a commit, running a test suite — is a **capability**: a statically-registered, typed Python function, never a string assembled from issue text or model output. "Register capabilities statically; no arbitrary commands sourced from issues or model output" (Evolution Plan M2.1) is the one sentence this whole module exists to make true, not just claim. M2.5's structured result envelope is folded in here rather than bolted on afterward, because every capability needs it as its return type from the moment it's written — building capabilities first and a result shape second would mean reshaping every capability once M2.5 eventually arrived.

**The core safety property this module enforces structurally:** there is no API anywhere in this module, or in anything registered through it, that accepts a free-form command string. A capability's parameters are typed (paths, SHAs, counts) — never `command: str`. This isn't a convention asked of callers; it's enforced by the registry only accepting `Callable`s with a declared `CapabilitySpec`, and no spec in this codebase declares a string-command parameter. (M2.4's sandboxed runners still execute real subprocesses — but the *command* for each is a fixed `tuple[str, ...]` declared in a static per-repository policy, never user input; see `docs/llds/ctrl-sandbox.md`.)

## Module Layout

```
controller/src/modok_controller/capability.py
    ResourceLimits, SideEffect, CapabilitySpec
    ArtifactPointer, CapabilityResult
    CapabilityRegistry   -- instance-based, not global mutable state
```

```python
class SideEffect(Enum):
    NONE = "none"                      # read-only
    WORKTREE_WRITE = "worktree_write"  # writes confined to an isolated worktree

@dataclass(frozen=True)
class ResourceLimits:
    timeout_seconds: float = 30.0
    cpu_seconds: float | None = None    # None = no CPU cap (read-only capabilities don't need one)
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
    """A pointer, never content -- ADR-0007 extended to M2 capability output."""
    kind: str        # "file" | "log" | "diff"
    path: str         # location on disk, outside Quine
    size_bytes: int

@dataclass(frozen=True)
class CapabilityResult:
    capability_name: str
    status: str        # "ok" | "error" | "timeout"
    exit_code: int | None = None
    stdout_excerpt: str = ""   # already truncated + redacted by the caller
    stderr_excerpt: str = ""
    data: dict | None = None   # structured output for non-process capabilities (e.g. repo_identity)
    duration_seconds: float = 0.0
    artifacts: tuple[ArtifactPointer, ...] = ()
    error_message: str | None = None

class CapabilityRegistry:
    """Instance-based, not a class-level global -- so tests never share
    registration state across each other, and production code builds one
    default registry explicitly at startup rather than relying on import
    order to populate a shared singleton."""
    def register(self, spec: CapabilitySpec, fn: Callable[..., CapabilityResult]) -> None: ...
    def get(self, name: str) -> tuple[CapabilitySpec, Callable] | None: ...
    def names(self) -> list[str]: ...
```

## Decisions & Alternatives

| Decision | Chosen | Alternatives Considered | Rationale |
|---|---|---|---|
| Registry shape | Instance, built explicitly (`build_default_registry()`) | A module-level global dict, populated by import-time decorators | A global shared across every test in the process means one test's registration (or a bug in one) can leak into another's assertions. An explicit instance makes every test's registry state obvious and isolated. |
| No string-command capability | Never offered, anywhere in this module | A generic `run_command(cmd: str)` escape hatch "for flexibility" | This is exactly the hole M2.1's own stated purpose exists to close. Not offering it is the whole point, not an oversight to patch later. |
| Structured vs. process output | One `CapabilityResult` type, with `data` for structured output and `stdout_excerpt`/`stderr_excerpt` for process output | Two separate result types | A capability caller (the orchestrator, eventually) shouldn't need to know in advance whether a given capability happens to shell out or not; one shape is simpler and already covers both. |
| Artifacts | Pointers only (`ArtifactPointer`), full content written to a file outside Quine | Inlining large output directly in `CapabilityResult` | ADR-0007's pointer-first discipline, extended here explicitly: a capability that produces megabytes of output (a full build log) must not balloon the run ledger or any in-memory result object. |

## References

- `docs/adr/0001-controller-plane-separation.md`, `docs/adr/0007-pointer-first-execution-plane.md`
- `docs/llds/ctrl-sandbox.md` (M2.4) — where the command-policy static-declaration discipline this module enables actually gets exercised against real subprocesses
