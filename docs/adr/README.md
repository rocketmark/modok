# Architectural Decision Records

Cross-cutting decisions that span both MODOK planes (diagnostic memory and execution controller), or that set a precedent either plane's own HLD "Key Design Decisions" section defers to. Decisions local to one plane stay in that plane's HLD, matching the rest of this project's convention — ADRs exist here only for choices that would otherwise have no single home.

Numbered, append-only. A decision is never edited in place once accepted — if it changes, a new ADR supersedes it and says so explicitly. (This differs deliberately from the HLD/LLD "mutation, not accumulation" rule: those reflect current intent, these are a dated log of how we got here.)

| ADR | Title | Status |
|---|---|---|
| [0001](0001-controller-plane-separation.md) | Execution plane as a separate controller package, independent process | Accepted |
| [0002](0002-cli-json-service-boundary.md) | CLI + JSON subprocess as the initial inter-plane service boundary; MCP deferred | Accepted |
| [0003](0003-sqlite-run-state.md) | SQLite for durable run/task state; Beads deferred | Accepted |
| [0004](0004-event-handoff-and-authorization.md) | Event handoff contract — durable, idempotent, authorization separated from detection | Accepted |
| [0005](0005-github-reporting-split.md) | GitHub reporting authority split between planes | Accepted |
| [0006](0006-resource-governance.md) | Resource governance under the shared 24 GB unified-memory budget | Accepted |
| [0007](0007-pointer-first-execution-plane.md) | Pointer-first memory discipline extends to the execution plane | Accepted (clarified 2026-12-30: ledger vs. transient work packets) |
| [0008](0008-durable-event-journal.md) | Durable, diagnostic-plane-owned event journal (amends 0004) | Accepted |
| [0009](0009-revision-specific-authorization.md) | Revision-specific, actor-attributed authorization (amends 0004) | Accepted |
| [0010](0010-github-publication-reconciliation.md) | GitHub publication exactly-once semantics via reconciliation (amends 0005) | Accepted |
| [0011](0011-llm-gateway-reuse-and-cross-plane-resource-contention.md) | LLM gateway reuse via CLI/JSON; cross-plane oMLX contention (amends 0002, 0006) | Accepted |
