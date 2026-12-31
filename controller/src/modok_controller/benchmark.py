"""M4.6: context-size and inference-performance benchmarking, plus the
repeatable acceptance-test entry point this milestone was asked to
produce for the MODOK Mac mini. Development verification (this session's
own test runs) and deployment verification (this module's report,
invoked explicitly on the target machine) are kept distinct on purpose --
`modok-controller benchmark` is meant to be re-run on different hardware
and produce a report that says which machine it ran on, not conflated
with `pytest`'s own pass/fail.

Uses the real worker backend configured in M4.1 (no fakes) -- this is
the one place in the test/tooling surface where that's the deliberate
point, not a gap: "test against real local models, not just mocked
inference responses."

@spec CTRL-BENCH-001 through CTRL-BENCH-007
"""

from __future__ import annotations

import platform
import socket
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from modok_controller.context_compiler import ContextReference
from modok_controller.memory_monitor import MemorySnapshot, snapshot_memory
from modok_controller.patch_proposal import PatchProposalError, parse_patch_proposal
from modok_controller.work_packet import WorkPacket, pack_work_packet
from modok_controller.worker_adapter import WORKER_BACKEND_NAME, invoke_worker

# @spec CTRL-BENCH-002 -- the Evolution Plan's own suggested sweep points,
# "subject to actual model/server support" (Qwen3.8-27B-4bit's configured
# max_model_len is 262144, so none of these are rejected by the server
# itself -- the question this sweep answers is whether the MACHINE, not
# the model's stated limit, actually sustains them).
DEFAULT_CONTEXT_SIZES_TOKENS = (2_000, 4_000, 8_000)

_WIDGET_PY = "def validate(value):\n    return value\n"
_TEST_WIDGET_PY = (
    "import widget\n\n"
    "def test_validate_rejects_empty():\n"
    "    try:\n"
    "        widget.validate('')\n"
    "        assert False, 'expected ValueError'\n"
    "    except ValueError:\n"
    "        pass\n"
)
def _padding_reference(target_chars: int) -> ContextReference:
    # @spec CTRL-BENCH-003 -- filler content the model must see past, not
    # content it needs; proves context *sufficiency*, not just that a
    # large prompt is accepted.
    filler = (
        "# Unrelated internal note: this module predates the current "
        "release and is retained for archival purposes only.\n"
    )
    repeated = (filler * (target_chars // len(filler) + 1))[:target_chars]
    return ContextReference(kind="code", path="archive/legacy_notes.py", status="resolved", excerpt=repeated)


def _build_packet(run_id: str, pinned_commit: str, target_tokens: int) -> WorkPacket:
    from modok_controller.context_compiler import CompiledContext

    real_refs = (
        ContextReference(kind="code", path="widget.py", status="resolved", excerpt=_WIDGET_PY),
        ContextReference(kind="test", path="test_widget.py", status="resolved", excerpt=_TEST_WIDGET_PY),
    )
    # ~4 chars/token, matching work_packet.estimate_tokens's own heuristic.
    real_chars = sum(len(r.excerpt or "") for r in real_refs)
    padding_chars = max(0, target_tokens * 4 - real_chars)
    references = real_refs + ((_padding_reference(padding_chars),) if padding_chars > 0 else ())

    compiled = CompiledContext(
        project_slug="benchmark",
        ticket_id="bench",
        pinned_commit=pinned_commit,
        affected_features=("widget",),
        references=references,
        issue_summary="validate() must reject empty input",
    )
    return pack_work_packet(
        compiled,
        run_id=run_id,
        objective=compiled.issue_summary,
        acceptance_criteria=("validate('') raises ValueError.",),
        allowed_paths=("widget.py",),
        spec_references=(),
        tool_names=(),
        output_schema='{"base_revision","completion_status","diff","requested_path","explanation"}',
        verification_commands=("pytest",),
        token_budget=max(target_tokens * 2, 40_000),
        reserved_output_tokens=4_000,
    )


def _make_fixture_repo(tmp_dir: Path) -> tuple[Path, str]:
    repo = tmp_dir / "repo"
    repo.mkdir()
    run = lambda *a: subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True)
    run("init", "-q", "-b", "main")
    run("config", "user.email", "t@t.com")
    run("config", "user.name", "t")
    (repo / "widget.py").write_text(_WIDGET_PY)
    (repo / "test_widget.py").write_text(_TEST_WIDGET_PY)
    run("add", ".")
    run("commit", "-q", "-m", "widget feature, missing validation")
    sha = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True
    ).stdout.strip()
    return repo, sha


@dataclass(frozen=True)
class ContextSizeResult:
    target_tokens: int
    prompt_tokens: int | None
    completion_tokens: int | None
    reasoning_tokens: int | None
    prompt_tokens_per_second: float | None
    generation_tokens_per_second: float | None
    time_to_first_token: float | None
    wall_clock_seconds: float
    passed: bool
    failure_reason: str | None
    model: str | None
    memory_before: MemorySnapshot
    memory_after: MemorySnapshot


@dataclass(frozen=True)
class BenchmarkReport:
    hostname: str
    platform: str
    backend_name: str
    results: tuple[ContextSizeResult, ...]


# @spec CTRL-BENCH-004, CTRL-BENCH-005
def _run_one_context_size(
    target_tokens: int,
    *,
    backend_name: str,
    repo: Path,
    sha: str,
    invoke_worker_fn: Callable = invoke_worker,
    apply_patch_fn=None,
    run_tests_fn=None,
) -> ContextSizeResult:
    from modok_controller.capabilities.patch_apply import apply_patch as _apply_patch
    from modok_controller.capabilities.runners import run_approved_command

    apply_fn = apply_patch_fn or _apply_patch
    test_fn = run_tests_fn or (lambda cwd: run_approved_command("pytest", cwd=cwd))

    packet = _build_packet(f"bench-{target_tokens}", sha, target_tokens)
    mem_before = snapshot_memory()
    t0 = time.monotonic()

    try:
        invocation = invoke_worker_fn(packet, backend_name=backend_name)
    except Exception as exc:
        mem_after = snapshot_memory()
        return ContextSizeResult(
            target_tokens=target_tokens, prompt_tokens=None, completion_tokens=None,
            reasoning_tokens=None, prompt_tokens_per_second=None, generation_tokens_per_second=None,
            time_to_first_token=None, wall_clock_seconds=time.monotonic() - t0,
            passed=False, failure_reason=f"worker call failed: {exc}", model=None,
            memory_before=mem_before, memory_after=mem_after,
        )

    wall_clock = time.monotonic() - t0
    mem_after = snapshot_memory()
    usage = invocation.usage or {}

    passed = False
    reason: str | None = None
    try:
        proposal = parse_patch_proposal(invocation.raw_content, packet=packet)
        if proposal.completion_status != "complete":
            reason = f"model did not complete the task: {proposal.completion_status} -- {proposal.explanation}"
        else:
            # parse_patch_proposal already guarantees the diff only
            # touches packet.allowed_paths == ("widget.py",) when
            # completion_status == "complete" -- nothing further to
            # check here before actually applying it.
            apply_result = apply_fn(repo, proposal.diff, packet.allowed_paths)
            if apply_result.status != "ok":
                reason = f"patch failed to apply: {apply_result.error_message}"
            else:
                test_result = test_fn(repo)
                if test_result.status == "ok" and test_result.exit_code == 0:
                    passed = True
                else:
                    reason = "patch applied but did not pass the real test"
                subprocess.run(["git", "-C", str(repo), "checkout", "--", "widget.py"], capture_output=True)
    except PatchProposalError as exc:
        reason = f"invalid model response: {exc}"

    return ContextSizeResult(
        target_tokens=target_tokens,
        prompt_tokens=usage.get("prompt_tokens"),
        completion_tokens=usage.get("completion_tokens"),
        reasoning_tokens=usage.get("reasoning_tokens"),
        prompt_tokens_per_second=usage.get("prompt_tokens_per_second"),
        generation_tokens_per_second=usage.get("generation_tokens_per_second"),
        time_to_first_token=usage.get("time_to_first_token"),
        wall_clock_seconds=wall_clock,
        passed=passed,
        failure_reason=reason,
        model=invocation.model,
        memory_before=mem_before,
        memory_after=mem_after,
    )


# @spec CTRL-BENCH-001, CTRL-BENCH-006, CTRL-BENCH-007
def run_benchmark(
    context_sizes: tuple[int, ...] = DEFAULT_CONTEXT_SIZES_TOKENS,
    *,
    backend_name: str = WORKER_BACKEND_NAME,
    invoke_worker_fn: Callable = invoke_worker,
) -> BenchmarkReport:
    """The repeatable benchmarking-and-acceptance-test entry point. Real
    git repo, real worktree-equivalent checkout, real worker calls, real
    sandboxed test runs -- no fakes anywhere in this function. An
    unreachable backend is not a separate precondition check -- it shows
    up as every context size failing with "worker call failed: ...",
    which is itself a complete, honest report rather than a crash."""
    with tempfile.TemporaryDirectory(prefix="modok-benchmark-") as tmp:
        repo, sha = _make_fixture_repo(Path(tmp))
        results = tuple(
            _run_one_context_size(size, backend_name=backend_name, repo=repo, sha=sha, invoke_worker_fn=invoke_worker_fn)
            for size in context_sizes
        )

    return BenchmarkReport(
        hostname=socket.gethostname(),
        platform=platform.platform(),
        backend_name=backend_name,
        results=results,
    )


def format_report(report: BenchmarkReport) -> str:
    # @spec CTRL-BENCH-006
    model = next((r.model for r in report.results if r.model), "(unknown)")
    lines = [
        f"MODOK M4 benchmark -- host={report.hostname} platform={report.platform}",
        f"backend={report.backend_name} model={model}",
        "",
    ]
    for r in report.results:
        mem_delta_gb = (r.memory_after.vm_stat.used_bytes - r.memory_before.vm_stat.used_bytes) / 1e9
        lines.append(
            f"  target={r.target_tokens:>6} tokens  pass={r.passed!s:<5}  "
            f"prompt_tok={r.prompt_tokens}  gen_tok/s={r.generation_tokens_per_second}  "
            f"wall={r.wall_clock_seconds:.1f}s  mem_used_now={r.memory_after.vm_stat.used_bytes / 1e9:.1f}GB "
            f"(delta {mem_delta_gb:+.2f}GB)"
            + (f"  FAIL: {r.failure_reason}" if not r.passed else "")
        )
    return "\n".join(lines)
