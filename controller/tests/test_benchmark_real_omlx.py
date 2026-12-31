"""Real, unmocked M4 acceptance test (M4.6): the full worker call ->
validate -> apply -> verify pipeline, against the real configured
backend, at the smallest standard context size. This is the thing
`modok-controller benchmark` also runs for real on the Mac mini; this
test makes the same claim discoverable and re-runnable through the
normal test suite, not only via a manual CLI invocation.

Unlike test_llm_gateway_real_omlx.py, this module cannot pre-check
reachability by reading the diagnostic-plane's own config file --
ADR-0001 forbids the controller from importing modok.llm.gateway even in
a test. Instead it runs the real call (through the same
modok_cli/llm-complete boundary every other controller code uses) and
skips only if the *failure itself* looks like "backend unreachable," not
if it looks like a real validation/application bug.

Confirmed passing against the real Qwen3.8-27B-4bit backend on this
machine as of this milestone, after three real, empirically-found fixes
(see docs/llds/ctrl-benchmark.md): the modok_cli subprocess timeout,
temperature defaulting to 0 for deterministic output, and `git apply
--recount` to tolerate the model's reliably-off-by-one hunk header
counts.
"""

from __future__ import annotations

import pytest

from modok_controller.benchmark import run_benchmark
from modok_controller.worker_adapter import WORKER_BACKEND_NAME

def test_real_acceptance_at_smallest_context_size():
    report = run_benchmark((2_000,), backend_name=WORKER_BACKEND_NAME)
    result = report.results[0]

    # _run_one_context_size's one "we never actually reached the worker"
    # failure mode is always prefixed exactly this way (see
    # benchmark.py) -- everything else means the worker genuinely ran and
    # produced output, so a real environment (modok installed, oMLX
    # reachable) is in place and a non-pass there is a real failure, not
    # a skip. This is deliberately a prefix check, not a fuzzy keyword
    # match against arbitrary error text (e.g. "No such file or
    # directory: 'modok'" when the modok CLI isn't installed at all, as
    # in a CI environment that only installs controller/).
    if not result.passed and (result.failure_reason or "").startswith("worker call failed:"):
        pytest.skip(f"backend {WORKER_BACKEND_NAME!r} unreachable: {result.failure_reason}")

    assert result.passed, result.failure_reason
    assert result.generation_tokens_per_second is not None
