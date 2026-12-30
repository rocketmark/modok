# ADR-0006: Resource governance under the shared 24 GB unified-memory budget

Status: Accepted
Date: 2026-12-30
Amended by: `0011-llm-gateway-reuse-and-cross-plane-resource-contention.md` (this ADR did not originally account for the diagnostic plane's own, already-live oMLX usage contending with the controller's — see 0011)

## Context

M0 audit confirmed the actual deployment machine (Apple M4, 24 GB unified memory) and the actually-configured local model backend (`gemma-4-26B-A4B-it-MLX-4bit` via oMLX at `127.0.0.1:8000`). Quine (JVM) and the oMLX model server are already-resident processes sharing the same unified-memory pool that controller-driven local-worker calls would add load to. `MODOK-Evolution-Plan.md` M4.6 already warns "24 GB does not guarantee a particular context length" and wants caps "set empirically."

## Decision

No fixed numeric caps are set at M0 — per the Evolution Plan's own §5 table, thresholds are chosen from measured results, not advertised model sizes. What is decided now:

1. The controller treats Quine and the oMLX server as external, shared resources it may call via their existing APIs but never restart, reconfigure, or otherwise compete with for exclusive control.
2. The controller caps its own concurrency to **one in-flight local-worker call at a time** through M7, matching the Evolution Plan's own stated ceiling. This is enforced structurally by the run-state machine's lease mechanism (ADR-0003) — a run cannot acquire a worker lease while another holds it — not by a separate semaphore that could be bypassed or forgotten.
3. Before any cloud-worker routing (M5+) or any context-length cap is chosen, the controller must record actual peak RSS/unified-memory and tokens/sec from a real local run on this machine. This is a gate on M4's benchmark step, not an M0 decision made by estimation.

## Alternatives considered

- **Pre-committing a specific numeric cap now** (e.g. "4k-token context, 2 concurrent workers"). Rejected explicitly — this is exactly the "advertised model size" guess both the Evolution Plan and this ADR agree to avoid.

## Consequences

M4's memory/throughput benchmark becomes a hard gate on M4/M5 configuration, not an optional nice-to-have. No concurrency or context cap is considered final until measured on this machine under real load.
