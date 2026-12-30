# ADR-0011: LLM gateway reuse via the CLI/JSON boundary; cross-plane oMLX resource contention (amends ADR-0002 and ADR-0006)

Status: Accepted
Date: 2026-12-30

## Context

The earlier agreement to "reuse the existing oMLX gateway" (rather than rebuild worker-adapter connectivity from scratch) was never reconciled against ADR-0001's rule that the controller never imports `modok.*` internals — reusing `modok.llm.gateway` directly would require exactly that import. Separately, ADR-0006 treated the oMLX server as an external shared resource the controller caps its own concurrency against, but did not account for the diagnostic plane *also* being a live oMLX caller today (ticket-text parsing, registry proposal/normalise, and the Standing Query Adapter's debug-packet summary step all already call the gateway). Both planes can call the same single-instance model server concurrently.

## Decision

**Gateway reuse happens through the same CLI/JSON boundary as everything else**, not through a direct import. A new, thin CLI command (`modok llm-complete --project <slug> ... --json`) wraps the existing gateway's dispatch logic (`modok.llm.gateway`) — the controller's worker adapter (M4) calls this exactly as it calls `retrieve`/`recall`/`events`. This reuses the actual implementation (protocol dispatch, backend config, oMLX/Ollama/OpenAI-compatible selection) without creating a second coupling path that would undermine ADR-0001's process boundary. It also means the gateway's behavior — and any future backend change — is defined in exactly one place, under the diagnostic plane's existing LLM Gateway LLD.

**Cross-plane resource contention is acknowledged, not architecturally solved at M0.** The diagnostic plane's own oMLX calls are not controlled by the controller and are not required to coordinate with it — doing so would itself be a coupling ADR-0001 exists to avoid. What this ADR does commit to:

1. The controller caps its *own* concurrency to one in-flight `llm-complete` call at a time (extending ADR-0006's "one worker" rule explicitly to cover gateway-reuse calls, not only "worker adapter" calls narrowly construed).
2. The diagnostic plane's existing oMLX usage can occur concurrently with a controller-initiated call; this is an accepted, measured-not-guessed risk, consistent with ADR-0006's "no caps until measured" stance — not a silent assumption that it won't happen.
3. M4.6's benchmark step (already in the Evolution Plan) is explicitly extended to measure this scenario directly: peak RSS/throughput with the diagnostic plane's own oMLX usage running concurrently with a controller worker call, not only the controller in isolation. This is new scope added to an existing gate, not a new gate.

## Alternatives considered

- **A shared internal library for gateway dispatch, imported by both planes.** Rejected — blurs the process boundary ADR-0001 established for a marginal reduction in subprocess overhead; the gateway's own calls are already seconds-scale (LLM inference), so subprocess spawn cost is noise by comparison.
- **The controller runs its own second oMLX server instance.** Rejected — doubles memory pressure on a 24 GB machine for no benefit; one model server, shared, is the entire point of ADR-0006.
- **Mutual-exclusion locking between the two planes' oMLX calls.** Rejected for now — real coordination infrastructure for a contention scenario not yet measured to be a problem; revisit if M4.6's extended benchmark shows actual degradation.

## Consequences

A new CLI command and its `LLM-CLI-*` (or folded into `CLI-JSON-*`) EARS coverage is required before M4's worker adapter can be built — this is new scope, tracked in the Evolution Plan's M1.0/M4 items. Cross-plane oMLX contention remains an open empirical question until M4.6 actually measures it concurrently; this ADR commits to measuring it, not to a number.
