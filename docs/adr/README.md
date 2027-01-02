# Architectural Decision Records

Cross-cutting decisions that span both MODOK planes (diagnostic memory and execution controller), or that set a precedent either plane's own HLD "Key Design Decisions" section defers to. Decisions local to one plane stay in that plane's HLD, matching the rest of this project's convention — ADRs exist here only for choices that would otherwise have no single home.

Numbered, append-only. A *settled* decision is never edited in place — if it changes, a new ADR supersedes it and says so explicitly. (This differs deliberately from the HLD/LLD "mutation, not accumulation" rule: those reflect current intent, these are a dated log of how we got here.) The one carve-out: an ADR that explicitly flagged part of itself as an open sub-question (e.g. "this is a judgment call, not settled here") may be edited in place to close that specific sub-question once a later review resolves it — this is completing a decision that admitted it was incomplete, not reversing one that was settled. ADR-0008, 0009, and 0010 were each finalized this way on a third review round (2026-12-30); each carries a dated note at the point it was completed, so the in-place edit is itself traceable.

| ADR | Title | Status |
|---|---|---|
| [0001](0001-controller-plane-separation.md) | Execution plane as a separate controller package, independent process | Accepted |
| [0002](0002-cli-json-service-boundary.md) | CLI + JSON subprocess as the initial inter-plane service boundary; MCP deferred | Accepted |
| [0003](0003-sqlite-run-state.md) | SQLite for durable run/task state; Beads deferred | Accepted |
| [0004](0004-event-handoff-and-authorization.md) | Event handoff contract — durable, idempotent, authorization separated from detection | Accepted |
| [0005](0005-github-reporting-split.md) | GitHub reporting authority split between planes | Accepted |
| [0006](0006-resource-governance.md) | Resource governance under the shared 24 GB unified-memory budget | Accepted |
| [0007](0007-pointer-first-execution-plane.md) | Pointer-first memory discipline extends to the execution plane | Accepted (clarified 2026-12-30: ledger vs. transient work packets) |
| [0008](0008-durable-event-journal.md) | Durable, diagnostic-plane-owned event journal (amends 0004) | Accepted (finalized 2026-12-30: retention ceiling, invalid-cursor detection, gap recovery) |
| [0009](0009-revision-specific-authorization.md) | Revision-specific, actor-attributed authorization (amends 0004) | Accepted (finalized 2026-12-30: revocation, self-authorization, material-change handling) |
| [0010](0010-github-publication-reconciliation.md) | GitHub publication exactly-once semantics via reconciliation (amends 0005) | Accepted (finalized 2026-12-30: three-outcome check closes the uncertain-outcome loophole) |
| [0011](0011-llm-gateway-reuse-and-cross-plane-resource-contention.md) | LLM gateway reuse via CLI/JSON; cross-plane oMLX contention (amends 0002, 0006) | Accepted |
| [0012](0012-litellm-optional-gateway-and-postgres-accounting.md) | LiteLLM as an optional gateway backend; Postgres accounting; native platform installer (amends 0002, 0006, 0011) | Superseded by 0014 |
| [0013](0013-litellm-container-hybrid-deployment.md) | LiteLLM runs containerized; Postgres/Quine/oMLX/MODOK/controller stay native (amends 0012) | Superseded by 0014 |
| [0014](0014-bifrost-native-gateway-supersedes-litellm.md) | Bifrost as the native gateway backend; SQLite accounting; supersedes LiteLLM/Postgres/Docker (supersedes 0012, 0013; touches 0006) | Accepted |
| [0015](0015-bounded-iterative-context-retrieval.md) | Bounded iterative context retrieval resumes through the existing RETRY_WAIT edge | Accepted |
| [0016](0016-cognitive-resource-governance.md) | Configurable resource profiles, assignment-level usage accounting, and a consolidated circuit breaker (amends 0006, 0011, 0014) | Accepted |
| [0017](0017-evidence-driven-ooda-execution.md) | Evidence-driven OODA execution — decision/outcome traceability and contradiction-triggered re-orientation, reusing the existing controller lifecycle (extends 0006, 0016; no state-machine or write-interface changes) | Accepted |
