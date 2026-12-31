"""Read-only capabilities (M2.2). Git metadata and local file/text access
go straight to the real git binary / filesystem (trusted, controller-
invoked, typed arguments -- not the untrusted "repository script"
M2.4's sandboxing exists for). LID/Quine access reuses the existing
modok_cli CLI/JSON boundary (ADR-0002) -- never a second path into the
diagnostic plane. See docs/llds/ctrl-readonly-capabilities.md.

@spec CTRL-RO-001 through CTRL-RO-014
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from modok_controller.capability import (
    CapabilityRegistry,
    CapabilityResult,
    CapabilitySpec,
    ResourceLimits,
    SideEffect,
)
from modok_controller.modok_cli import ModokCliError, call_modok_json
from modok_controller.path_safety import resolve_within
from modok_controller.redaction import truncate

_SKIP_DIRS = {".git"}
_BINARY_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".pdf", ".zip", ".so", ".dylib", ".pyc"}


def _git(repo_path: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(repo_path), *args], capture_output=True, text=True
    )


def repo_identity(repo_path: Path) -> CapabilityResult:
    # @spec CTRL-RO-001
    sha = _git(repo_path, "rev-parse", "HEAD").stdout.strip()
    branch = _git(repo_path, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    remote = _git(repo_path, "remote", "get-url", "origin")
    remote_url = remote.stdout.strip() if remote.returncode == 0 else None
    return CapabilityResult(
        capability_name="repo_identity",
        status="ok",
        data={"sha": sha, "branch": branch, "remote_url": remote_url},
    )


def git_diff(
    repo_path: Path, base_sha: str, head_sha: str, *, max_bytes: int = 1_000_000
) -> CapabilityResult:
    # @spec CTRL-RO-002
    proc = _git(repo_path, "diff", f"{base_sha}..{head_sha}")
    return CapabilityResult(
        capability_name="git_diff",
        status="ok" if proc.returncode == 0 else "error",
        exit_code=proc.returncode,
        stdout_excerpt=truncate(proc.stdout, max_bytes),
        error_message=proc.stderr.strip() or None if proc.returncode != 0 else None,
    )


def git_log(repo_path: Path, since_sha: str | None = None, max_commits: int = 100) -> CapabilityResult:
    # @spec CTRL-RO-003, CTRL-RO-004
    rev_range = f"{since_sha}..HEAD" if since_sha else "HEAD"
    proc = _git(
        repo_path, "log", rev_range, f"--max-count={max_commits}", "--format=%H%x1f%an%x1f%s"
    )
    commits = []
    for line in proc.stdout.strip().splitlines():
        if not line:
            continue
        sha, author, summary = line.split("\x1f", 2)
        commits.append({"sha": sha, "author": author, "summary": summary})
    return CapabilityResult(capability_name="git_log", status="ok", data={"commits": commits})


def read_file(repo_path: Path, relative_path: str, max_bytes: int = 100_000) -> CapabilityResult:
    # @spec CTRL-RO-005, CTRL-RO-006, CTRL-RO-007
    target = resolve_within(repo_path, relative_path)  # raises PathEscapeError, propagated
    if not target.exists():
        return CapabilityResult(
            capability_name="read_file",
            status="error",
            error_message=f"file not found: {relative_path}",
        )
    content = target.read_text(errors="replace")
    return CapabilityResult(
        capability_name="read_file", status="ok", stdout_excerpt=truncate(content, max_bytes)
    )


def text_search(repo_path: Path, pattern: str, max_results: int = 50) -> CapabilityResult:
    # @spec CTRL-RO-008, CTRL-RO-009, CTRL-RO-010
    regex = re.compile(pattern)
    matches: list[dict] = []
    for path in sorted(repo_path.rglob("*")):
        if len(matches) >= max_results:
            break
        if not path.is_file():
            continue
        if any(part in _SKIP_DIRS for part in path.relative_to(repo_path).parts):
            continue
        if path.suffix in _BINARY_EXTENSIONS:
            continue
        try:
            text = path.read_text(errors="ignore")
        except OSError:
            continue
        for line_num, line in enumerate(text.splitlines(), start=1):
            if regex.search(line):
                matches.append(
                    {
                        "path": str(path.relative_to(repo_path)),
                        "line": line_num,
                        "text": line.strip()[:300],
                    }
                )
                if len(matches) >= max_results:
                    break
    return CapabilityResult(capability_name="text_search", status="ok", data={"matches": matches})


def lid_recall(
    project_slug: str,
    feature_slug: str | None = None,
    module_slug: str | None = None,
) -> CapabilityResult:
    # @spec CTRL-RO-011, CTRL-RO-013
    args = ["recall", "--project", project_slug]
    if feature_slug:
        args += ["--feature", feature_slug]
    if module_slug:
        args += ["--module", module_slug]
    args += ["--json"]  # recall requires this flag to emit JSON; retrieve below does not
    try:
        payload = call_modok_json(args)
    except ModokCliError as exc:
        return CapabilityResult(capability_name="lid_recall", status="error", error_message=str(exc))
    return CapabilityResult(capability_name="lid_recall", status="ok", data=payload)


def quine_retrieve(project_slug: str, ticket_id: str) -> CapabilityResult:
    # @spec CTRL-RO-012, CTRL-RO-013
    try:
        payload = call_modok_json(["retrieve", "--project", project_slug, "--ticket", ticket_id])
    except ModokCliError as exc:
        return CapabilityResult(
            capability_name="quine_retrieve", status="error", error_message=str(exc)
        )
    return CapabilityResult(capability_name="quine_retrieve", status="ok", data=payload)


#: Seven read-only capabilities, each registered with the permission scope
#: matching what it actually touches: local repo access, or the
#: diagnostic plane via the CLI/JSON boundary.
_REPO_READ_FNS = (repo_identity, git_diff, git_log, read_file, text_search)
_DIAGNOSTIC_READ_FNS = (lid_recall, quine_retrieve)


def register_into(registry: CapabilityRegistry) -> None:
    # @spec CTRL-RO-014
    read_only_limits = ResourceLimits(timeout_seconds=15.0)
    for fn in (*_REPO_READ_FNS, *_DIAGNOSTIC_READ_FNS):
        permissions = (
            frozenset({"repo:read"}) if fn in _REPO_READ_FNS else frozenset({"diagnostic:read"})
        )
        registry.register(
            CapabilitySpec(
                name=fn.__name__,
                version=1,
                description=fn.__name__,
                required_permissions=permissions,
                resource_limits=read_only_limits,
                idempotent=True,
                side_effect=SideEffect.NONE,
            ),
            fn,
        )
