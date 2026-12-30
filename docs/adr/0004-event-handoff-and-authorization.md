# ADR-0004: Event handoff contract — durable, idempotent, authorization separated from detection

Status: Accepted
Date: 2026-12-30
Amended by: `0008-durable-event-journal.md` (the in-memory-subscriber framing in the Decision below understated durability — see 0008), `0009-revision-specific-authorization.md` (the authorization check below is under-specified on actor attribution, revision pinning, and revocation — see 0009)

## Context

Two independent processes (the diagnostic plane's existing GitHub poll/webhook pipeline and standing queries; the new controller) must hand off "this issue may warrant authorized execution work" without losing events if either side is down, creating duplicate runs on redelivery or restart, or self-triggering loops (the diagnostic plane already posts comments on issues; if the controller's own commits/comments re-enter either plane's ingestion, naive designs feed back on themselves). `MODOK-Evolution-Plan.md` M1.2/M1.3 already name a stable admission key, loop suppression, and replay-safety as requirements but don't yet specify the mechanism.

## Decision

- **Detection stays entirely the diagnostic plane's job, unchanged.** GitHub polling/webhook ingestion and standing queries keep writing exactly what they write today. Nothing about current ingestion or trigger behavior changes.
- **A new, append-only candidate-event table is the sole handoff point**, owned by the controller (same SQLite database as ADR-0003, not Quine). A small, mechanical adapter watches for an explicit trigger condition — e.g. an issue carrying the configured label (Evolution Plan proposes `modok:ready`) — observed via the existing GitHub poller's already-normalized `IngestEvent` stream (HLD Key Design Decision #12's unified routing) — and inserts one row per `(repo, issue, revision)` admission key via `INSERT ... ON CONFLICT (admission_key) DO NOTHING`. Idempotent by construction, not by best-effort deduplication.
- **Detection is not authorization.** A candidate-event row is necessary but not sufficient to run anything. A separate authorization check (allowed repository, allowed actor/author, allowed branch, label present, actor is not the controller's own bot identity) gates the `RECEIVED → AUTHORIZED` transition in the run-state machine (ADR-0003). This keeps "detection" (cheap, mechanical, always-on) separate from "authorization" (policy, can reject, never silently retries a rejected run) — directly implementing the Evolution Plan §4 state diagram.
- **Self-trigger-loop prevention is structural.** Every GitHub write the controller makes (comments, commits, PRs) is authored under its own bot identity, distinct from the one the diagnostic plane's poller already uses (see ADR-0005). The candidate-event adapter explicitly excludes events whose actor matches the controller's own identity.
- **Delivery mechanism for M1**: the controller polls its own SQLite table on an interval. No new transport. Revisit only if measured latency matters — not decided now.

## Alternatives considered

- **Controller reads Quine/`Investigation` nodes directly as its queue.** Rejected — this is reusing MODOK's diagnostic graph as a task queue, which the Authority model and Non-Goals already rule out, and reintroduces the coupling ADR-0001 exists to avoid.
- **Webhook push from MODOK directly into the controller process.** Rejected for M1 — adds a live dependency (the controller must be up at the instant MODOK fires) that a pull/poll model avoids, and works against the "replay-safe" requirement. Revisit only if latency matters later.

## Consequences

The diagnostic plane's ingestion and standing-query code is untouched by this decision — it does not know the controller exists. The only new code this implies on the diagnostic-plane side of the boundary is one small, mechanical translation from already-normalized `IngestEvent`s to candidate-event rows. ~~Where that adapter physically lives is an open question.~~ **Resolved by ADR-0008**: the durable journal (producer) lives in `src/modok/`; the candidate-event table (consumer) stays in the controller, reading the journal through the CLI boundary rather than an in-memory subscription.
