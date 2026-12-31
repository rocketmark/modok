# Controller: Benchmark & Memory Monitoring Specs

Specs for `modok_controller.benchmark` and `modok_controller.memory_monitor` (M4.6), and the `worker_adapter.py`/`capabilities/patch_apply.py` fixes this milestone's real benchmark run required.

LLD: `docs/llds/ctrl-benchmark.md`

---

## Test Level Convention

- **[U]** — Unit test, with the worker call injected as a fake (deterministic, CI-safe) but real git/pytest underneath (same discipline as `ctrl-execution.md`'s fixture tests).
- **[R]** — Real, unmocked, against the actually-configured backend; skipped (not failed) when it isn't reachable.

---

## Memory monitoring

- [x] **CTRL-MEM-001** [U]: `parse_vm_stat(raw)` shall extract the page size and the `free`/`active`/`inactive`/`wired down`/`occupied by compressor` page counts and the `Swapins`/`Swapouts` counts from `vm_stat`'s real output format, converting page counts to bytes using the parsed page size.
- [x] **CTRL-MEM-002** [U]: `VMStatSnapshot.used_bytes` shall equal `active_bytes + inactive_bytes + wired_bytes` — the system-wide "in use" figure this module treats as authoritative for any memory-pressure claim.
- [x] **CTRL-MEM-003** [U]: Process-RSS lookups (`find_quine_process`, `find_omlx_process`) shall return `None`, not raise, when no matching process is found.
- [x] **CTRL-MEM-004** [U]: `snapshot_memory` shall include a `VMStatSnapshot`, a lookup for the diagnostic-plane Quine process, a lookup for the oMLX server process, and the calling (controller) process's own RSS.
- [x] **CTRL-MEM-005** [U]: A `ProcessMemory` for the oMLX server shall still be reported by `snapshot_memory` even though its RSS is documented as unreliable for GPU-resident model memory — reported, not omitted, so a caller can see it labeled rather than have no visibility at all.

## Context-size benchmark

- [x] **CTRL-BENCH-001** [U]: `run_benchmark(context_sizes, ...)` shall produce one `ContextSizeResult` per requested size, each independently invoking the real worker-adapter pipeline (no shared mutable state carried between sizes beyond the same disposable fixture repo, reset between attempts).
- [x] **CTRL-BENCH-002** [U]: `DEFAULT_CONTEXT_SIZES_TOKENS` shall be `(2_000, 4_000, 8_000)`, matching the Evolution Plan's own suggested sweep points.
- [x] **CTRL-BENCH-003** [U]: A larger `target_tokens` value shall produce a larger padding reference, such that the actual reported `prompt_tokens` for a larger target exceeds that of a smaller one for the same fixture task.
- [x] **CTRL-BENCH-004** [U]: `run_benchmark` shall record `passed=True` for a context size only when the worker's response parses as a valid, `"complete"` `PatchProposal`, the diff applies via `apply_patch`, and the resulting real sandboxed test run exits `0`; any other outcome shall record `passed=False` with a specific `failure_reason`.
- [x] **CTRL-BENCH-005** [U]: A worker call that raises (e.g. a network/connection error) shall not propagate out of `run_benchmark` — it shall be recorded as a failed `ContextSizeResult` with the exception text in `failure_reason`, and the sweep shall continue to the remaining context sizes.
- [x] **CTRL-BENCH-006** [U]: `format_report` shall include, for every result, its target size, pass/fail, reported prompt tokens, generation tokens/sec, wall-clock duration, and the post-call system memory (`vm_stat`-derived `used_bytes`).
- [x] **CTRL-BENCH-007** [R]: Against the real, currently-configured worker backend, `run_benchmark((2_000,))` shall report `passed=True` at the smallest standard context size — this is the repeatable acceptance-test claim this milestone's gate rests on.

## Real fixes this benchmark run required

- [x] **CTRL-ROUTE-006** [U]: `invoke_worker` shall pass a subprocess-wait `timeout` to `modok_call` that is at least as large as the inner HTTP `timeout` it tells `modok llm-complete` to use (`timeout + 10.0` seconds) — the two timeouts are independent, and the outer one must never be shorter than the inner one it's meant to bound.
- [x] **CTRL-ROUTE-007** [U]: `invoke_worker` shall default `temperature` to `0.0` and pass it through to `modok llm-complete` on every call, for deterministic worker output.
- [x] **CTRL-APPLY-006** [G]: `apply_patch` shall invoke `git apply` with `--recount` (on both the `--check` and real-apply calls), so a diff whose hunk header line-counts don't match its actual body — but whose content and context lines are otherwise coherent — is still accepted, while a diff with genuinely incoherent content is still rejected.
