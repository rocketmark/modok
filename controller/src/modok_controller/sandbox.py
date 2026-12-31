"""Sandboxed execution (M2.4). Every guarantee here was verified directly
against this machine before writing this module -- see
docs/llds/ctrl-sandbox.md for what was tested and what was found not to
work (RLIMIT_AS / memory limiting, not implemented).

@spec CTRL-SB-001 through CTRL-SB-010
"""

from __future__ import annotations

import os
import platform
import resource
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from modok_controller.capability import CapabilityResult
from modok_controller.redaction import redact, truncate

ALLOWED_ENV_VARS = frozenset({"PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "TZ"})
DEFAULT_PATH = "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin"

# Verified against this machine (docs/llds/ctrl-sandbox.md): basic file
# I/O needs /dev/null and /dev/urandom explicitly allowed, or ordinary
# tools like `git status` fail outright with a confusing error.
_SEATBELT_PROFILE_TEMPLATE = """(version 1)
(deny default)
(allow process-exec)
(allow process-fork)
(allow file-read*)
(allow file-write* (subpath "{write_path}"))
(allow file-read* file-write* (literal "/dev/null"))
(allow file-read* (literal "/dev/urandom"))
(allow sysctl-read)
(allow mach-lookup)
(allow signal (target self))
(deny network*)
"""


class SandboxUnavailableError(Exception):
    """Raised on any platform with no implemented sandbox backend -- never
    silently runs unsandboxed. Only macOS (sandbox-exec) is implemented."""


@dataclass(frozen=True)
class SandboxPolicy:
    command: tuple[str, ...]
    cwd: Path
    timeout_seconds: float = 300.0
    cpu_seconds: float | None = None
    max_output_bytes: int = 1_000_000
    deny_network: bool = True


def _sanitized_env() -> dict[str, str]:
    # @spec CTRL-SB-001 -- allowlist, never a denylist (docs/llds/ctrl-sandbox.md)
    env = {k: v for k, v in os.environ.items() if k in ALLOWED_ENV_VARS}
    env.setdefault("PATH", DEFAULT_PATH)
    return env


def _cpu_limit_preexec(cpu_seconds: float):
    def _preexec() -> None:
        hard = int(cpu_seconds) + 1
        resource.setrlimit(resource.RLIMIT_CPU, (int(cpu_seconds), hard))

    return _preexec


def run_sandboxed(policy: SandboxPolicy) -> CapabilityResult:
    # @spec CTRL-SB-007
    if platform.system() != "Darwin":
        raise SandboxUnavailableError(
            "sandboxed execution is only implemented for macOS (sandbox-exec); "
            "see docs/llds/ctrl-sandbox.md"
        )

    command: list[str] = list(policy.command)
    if policy.deny_network:
        profile = _SEATBELT_PROFILE_TEMPLATE.format(write_path=str(policy.cwd.resolve()))
        command = ["sandbox-exec", "-p", profile, *command]

    preexec_fn = _cpu_limit_preexec(policy.cpu_seconds) if policy.cpu_seconds else None
    start = time.monotonic()

    try:
        proc = subprocess.run(
            command,
            cwd=str(policy.cwd),
            env=_sanitized_env(),
            capture_output=True,
            text=True,
            timeout=policy.timeout_seconds,
            preexec_fn=preexec_fn,
        )
        duration = time.monotonic() - start
        return CapabilityResult(
            capability_name="sandboxed_command",
            status="ok" if proc.returncode == 0 else "error",
            exit_code=proc.returncode,
            stdout_excerpt=redact(truncate(proc.stdout, policy.max_output_bytes)),
            stderr_excerpt=redact(truncate(proc.stderr, policy.max_output_bytes)),
            duration_seconds=duration,
        )
    except subprocess.TimeoutExpired as exc:
        # @spec CTRL-SB-002
        duration = time.monotonic() - start
        stdout = exc.stdout if isinstance(exc.stdout, str) else (exc.stdout or b"").decode(errors="replace")
        stderr = exc.stderr if isinstance(exc.stderr, str) else (exc.stderr or b"").decode(errors="replace")
        return CapabilityResult(
            capability_name="sandboxed_command",
            status="timeout",
            stdout_excerpt=redact(truncate(stdout, policy.max_output_bytes)),
            stderr_excerpt=redact(truncate(stderr, policy.max_output_bytes)),
            duration_seconds=duration,
            error_message=f"timed out after {policy.timeout_seconds}s",
        )
