# Controller: Benchmark & Memory Monitoring (M4.6)

*Execution Controller plane. `MODOK-Evolution-Plan.md` § M4.6: "Benchmark actual memory and throughput on MODOK. Start with one local inference worker at a time, context-cap experiments (e.g. 2k/4k/8k tokens, subject to actual model/server support), and compare peak unified-memory use, swap, tokens/sec, pass rate, and context sufficiency. Set caps empirically; 24 GB does not guarantee a particular context length." Plus the explicit instruction accompanying this milestone: separate development verification from deployment verification, and produce a repeatable benchmarking-and-acceptance-test command runnable on the MODOK Mac mini.*

## Context and Design Philosophy

**`modok-controller benchmark` is one command serving two purposes on purpose.** "A repeatable M4 benchmarking and acceptance-test command" was requested as one deliverable, and the two things it does — sweep context sizes measuring throughput/memory, and prove the real worker→validate→apply→verify pipeline actually works — are the same underlying operation at different sizes. There is no separate "acceptance test" code path; the smallest context size's pass/fail *is* the acceptance result, and `tests/test_benchmark_real_omlx.py` pins exactly that as a normal (if slow) part of the test suite, not only as a manual CLI invocation.

**Development verification and deployment verification stay distinct, concretely.** The report always states the hostname and platform it ran on (`BenchmarkReport.hostname`/`.platform`), so a report captured on this laptop is never confusable with one captured on the Mac mini — re-running the identical command on different hardware is the point, not a limitation to work around.

**No fakes anywhere in `run_benchmark` — this is the one place that's deliberate, not a gap.** Every other test in this milestone injects fakes for the worker call (`test_execution.py`, `test_worker_adapter.py`, `test_patch_proposal.py`) precisely so CI stays fast and deterministic. `run_benchmark` is the counterpart: real worker call, real `git apply`, real sandboxed `pytest`, against whatever backend is actually configured and reachable on the machine running it.

**An unreachable backend is not a separate precondition check.** `run_benchmark` does not probe reachability before starting; a disconnected backend simply shows up as every context size's result carrying `passed=False` with a `failure_reason` naming the failure — a complete, honest report, not a crash. `tests/test_benchmark_real_omlx.py` distinguishes "backend unreachable" (skip) from "backend reachable but the task genuinely failed" (a real test failure) by inspecting that same `failure_reason` text, since the controller cannot read the diagnostic plane's own config file to pre-check reachability (ADR-0001).

**`vm_stat`, not `ps -o rss` on the oMLX process, is the trusted memory signal.** Confirmed empirically during M4.1's design, reconfirmed here: Apple Silicon's MLX/Metal GPU-resident model weights are wired unified memory the kernel does not attribute to the serving process's classic RSS the way CPU-heap allocations are -- a live measurement showed `ps` reporting single-digit-MB RSS for a process that had, seconds earlier, OOM'd the GPU loading a ~15GB model. `memory_monitor.py`'s `VMStatSnapshot.used_bytes` (`active + inactive + wired`, system-wide) is what this module actually bases any memory claim on; per-process RSS readings (`ProcessMemory`) are still collected and reported, labeled, but never the basis for a pass/fail or capacity conclusion.

**The context-size sweep measures context *sufficiency*, not just acceptance of a large prompt.** `_padding_reference` adds clearly-irrelevant filler content the model must see past to find and act on the real, small task (the M4.4 widget fixture) -- this is what makes "does it still work at 8k tokens" a meaningful question rather than "does the server accept an 8k-token request," which oMLX's stated `max_model_len: 262144` already answers trivially.

## Three real, empirically-found fixes this milestone's own benchmark run required -- recorded here because the benchmark is what found them, not assumed from either oMLX's or the model's documentation

1. **`call_modok_json`'s own subprocess-wait timeout (default 30s) is independent of the inner HTTP timeout `modok llm-complete` is told to use.** `invoke_worker` was passing `--timeout 180` to the *inner* call but never raising the *outer* subprocess-wait timeout to match -- a real worker call that legitimately needed more than 30 seconds (which every single one did, given the model's actual throughput) was killed by the wrapper before the inner timeout ever had a chance to matter. Fixed: `invoke_worker` now passes `timeout=timeout + 10.0` to `modok_call` itself.
2. **Omitting `temperature` left the server's own default sampling temperature in effect, producing visibly different diffs (some well-formed, some malformed) across otherwise-identical calls.** `invoke_worker` now defaults `temperature=0.0` -- a controller-driven worker call should be as deterministic as the model allows, not a per-call judgment call.
3. **`Qwen3.8-27B-4bit` reliably miscounts unified-diff hunk-header line totals by one**, even with temperature 0 and an explicit worked example added to the system prompt. `apply_patch` now calls `git apply --check --recount` and `git apply --recount` -- `--recount` makes git *recompute* each hunk's `@@ -a,b +c,d @@` totals from the hunk's own body instead of trusting a header a known-unreliable source produced, while leaving git's real content/context matching (the actual defense against a genuinely incoherent diff) fully in effect. This single change took the real-model pass rate from 0/3 to 3/3 across the 2k/4k/8k sweep.

## Real results, captured on this laptop (not the Mac mini -- see § Deployment verification below)

Host: `Mackbook-KS05.local`, macOS arm64, 24 GB unified memory. Backend: `local-mlx-qwen` (`Qwen3.8-27B-4bit`, oMLX). Gemma (`gemma-4-26B-A4B-it-MLX-4bit`) was also resident throughout (not unloaded for this run) -- see the "one worker at a time" open question below.

| Target context | Pass | Prompt tokens (actual) | Generation tok/s | Wall clock | System memory used (vm_stat) |
|---|---|---|---|---|---|
| 2,000 | yes | 2,304 | 6.60 | 54.3s | 23.3 GB |
| 4,000 | yes | 3,877 | 6.49 | 61.0s | 23.1 GB |
| 8,000 | yes | 7,018 | 6.39 | 137.7s | 21.0 GB |

**Reading these honestly:** generation throughput (~6.3-6.6 tokens/sec) stayed essentially flat across context sizes -- consistent with generation length (capped at 4,000 output tokens, well below that in practice since `enable_thinking=False`) dominating wall clock more than prompt length does, at this model's prefill speed. System memory stayed in a 21-23 GB band out of 24 GB total *with two models resident* -- genuinely tight, and the swing between measurements (including a few *decreases* after a run) reflects the OS actively compressing/evicting pages under real pressure, not measurement noise to be smoothed over. This is exactly the "24 GB does not guarantee a particular context length" finding the Evolution Plan anticipated, now measured rather than assumed -- and specifically, it does not guarantee running *two* configured models at once on this machine, independent of context length (M4.1 already found a real OOM doing exactly that during model loading).

## Deployment verification -- the Mac mini command

```
cd controller && uv run modok-controller benchmark
```

Produces exactly the report above, for whatever machine it's run on (`--json` for a machine-readable version). This is the literal command to run on the MODOK Mac mini as this milestone's deployment-verification step, distinct from `uv run pytest` (development verification, this laptop, already run as part of every subtask in this milestone). Re-running it there will very likely show different peak-memory and throughput numbers, given different hardware -- that is the entire point of keeping the two kinds of verification separate rather than assuming this laptop's numbers transfer.

## Decisions & Alternatives

| Decision | Chosen | Alternatives Considered | Rationale |
|---|---|---|---|
| Memory signal | System-wide `vm_stat` (`active+inactive+wired`) | Per-process RSS via `ps` on the oMLX server | Empirically confirmed `ps` RSS is unreliable for Metal-resident model memory on Apple Silicon; `vm_stat` is the one signal that agreed with the real OOM observed in M4.1 |
| `git apply --recount` | Applied unconditionally in `apply_patch` | A prompt-only fix (more examples, stricter format instructions); rejecting and retrying on a miscounted header | `--recount` is git's own, purpose-built answer to exactly this failure mode, verified it still rejects genuinely incoherent diffs (wrong content, not just wrong counts); a prompt-only approach was tried first and did not fix it, so the mitigation needed to be mechanical, not aspirational |
| Context-sufficiency test design | A fixed small real task with irrelevant padding added around it | A synthetic needle-in-haystack recall task unrelated to patching | The actual thing M4 cares about is "can the worker still complete *this kind of task* at *this context size*," not generic long-context recall -- the fixture task already built for M4.4 is the more faithful measurement |
| Acceptance test vs. benchmark | One command/module (`run_benchmark`), the smallest context size's result serving as the acceptance signal | Two separate code paths | The instruction asked for one repeatable command serving both purposes; they are the same operation at different sizes, not two different operations |

## Open Questions & Future Decisions

### Deferred
1. **"One local inference worker at a time."** This run kept Gemma resident throughout (an artifact of this session's own earlier testing, not something `run_benchmark` controls) -- oMLX's own model lifecycle (load-on-demand, LRU-ish eviction) is not something this module manages or unloads. A true single-model-only measurement would need either an oMLX-level unload call (none was found) or a full server restart between runs; not built this milestone.
2. **Larger context sizes (16k/32k/...).** The Evolution Plan's own examples stop at 8k; Qwen's configured `max_model_len` (262144) suggests much larger prompts are server-accepted, but this milestone's real-model runs are slow enough (~1-2 minutes each) that a wider sweep is a deliberate choice for whoever next needs that data, not run speculatively here.
3. **Swap-specific measurement.** `VMStatSnapshot` carries `swapins`/`swapouts` counts (cumulative since boot, not per-run deltas); a per-run swap-delta metric would need two `vm_stat` snapshots compared the same way `used_bytes` already is, not yet wired into `format_report`.

## References

- `docs/llds/ctrl-execution.md` (M4.4), `docs/llds/ctrl-worker-adapter.md` (M4.2/M4.3) -- the real pipeline this module exercises end to end
- `docs/llds/llm-gateway.md` § Worker-Adapter Completion (M4.1) -- the `enable_thinking`/reasoning-token and cross-plane-contention findings this module's own findings build directly on
- `docs/adr/0006-resource-governance.md`, `docs/adr/0011-llm-gateway-reuse-and-cross-plane-resource-contention.md` -- "no numeric cap chosen by estimation; measured first," the standing instruction this entire module exists to satisfy
