# ADR-0008: Durable, diagnostic-plane-owned event journal (amends ADR-0004)

Status: Accepted
Date: 2026-12-30

## Context

PR review of ADR-0004 correctly identified a durability gap: "watches... via the existing GitHub poller's already-normalized `IngestEvent` stream" described an in-memory subscription. If the controller is down, crashes between normalization and its own insert, or is simply slower than the poll cycle, the event is gone — the diagnostic plane's poller advances its resource-type cursor (`last_github_sync` etc.) regardless of whether any downstream consumer (the controller) saw the event. An in-memory subscriber is not durable, and ADR-0004 should not have assumed it was.

## Decision

The diagnostic plane owns a new, small, durable, append-only **event journal** — a SQLite table separate from Quine (an event log is not a validated graph fact, so it does not belong in Quine any more than run state does) and separate from the controller's own run ledger (it is diagnostic-plane data, not controller data). Exposed through a new CLI command (`modok events --project <slug> --since-cursor <N> --json`), consistent with ADR-0002's boundary.

**Producer checkpoint ordering.** A journal row is written transactionally *before* the corresponding resource-type sync cursor (`last_github_sync`, `last_workflow_sync`, etc.) is advanced — same commit, or the journal write strictly precedes the cursor advance within one poll-cycle batch. If the journal write fails, the cursor does not advance and the batch is retried next cycle. This makes the journal, not the sync cursor, the thing a crash can never get ahead of.

**Ordering key.** Each row gets a strictly increasing `journal_seq` (per project), assigned at write time. The controller's cursor is a `journal_seq` watermark, not a timestamp — timestamps can collide or go backward across clock adjustments; `journal_seq` cannot.

**Replay.** The controller's cursor is purely an efficiency optimization, never the correctness mechanism. Correctness comes from the `UNIQUE` constraint on `admission_key` in the controller's own `candidate_events` table (`INSERT ... ON CONFLICT (admission_key) DO NOTHING`, per ADR-0004) — replaying any range of journal rows, including ranges already processed, produces no duplicate candidate events and therefore no duplicate runs. This holds even if the controller's stored cursor is stale, wrong, or reset to zero.

**Retention — finalized on third review round.** Two independent limits, checked separately, so a confusion between "nothing has consumed this yet" and "the journal is simply too large" can never produce the wrong response:

- **Soft floor (consumer-aware).** Rows are retained at least until every registered consumer has acknowledged past them — today, one consumer (the controller) — plus a generous backstop of whichever is larger of 30 days or 10,000 rows, so a transient consumer outage alone never forces pruning. Pruning below this floor only happens once the controller's last confirmed cursor has moved past the row *and* the backstop window has also elapsed.
- **Hard ceiling (storage safety valve), independent of consumer state.** A fixed cap (proposed: 500 MB or 5,000,000 rows, whichever is reached first) that the soft floor's consumer-awareness can never override — if the controller is down long enough that honoring "wait for the consumer" would breach this ceiling, the ceiling wins: oldest rows are pruned regardless of whether the controller has consumed them, and this is surfaced as an explicit, visible warning in the diagnostic plane's existing `IngestionReport` (the same mechanism that already surfaces unregistered docs and other anomalies) — never a silent drop. This converts "unbounded growth from a wedged consumer" from a silent risk into a visible operational incident, consistent with this project's "fails loudly" ingestion discipline.

**Invalid-cursor detection — finalized.** `modok events --since-cursor <N>` distinguishes three cases explicitly in its JSON response, never conflating them:
1. `N` is within the currently-retained range → normal result, rows returned.
2. `N` is *older* than the oldest retained row (pruned past, by either the soft floor or the hard ceiling) → response carries `gap_detected: true` and `earliest_available_cursor: <M>`, never an empty "no new events" result, which would be indistinguishable from "you are fully caught up." This is the specific, machine-checkable signal that triggers the controller's reconciliation sweep below — not a heuristic the controller has to infer from an empty page.
3. `N` is *newer* than the journal's current maximum `journal_seq` (a cursor that cannot correspond to any real past position — e.g., restored from a stale backup of the controller's own database while the journal kept advancing, or a cursor copied from a different project) → a distinct error, `invalid_cursor: true`, returned instead of silently clamping or guessing; the controller must treat this as its own state being untrustworthy and fall back to the same reconciliation sweep as case 2, rather than resuming from any value it cannot independently verify.

**Recovery.** On either `gap_detected` or `invalid_cursor`, the controller falls back to the same fast-path-plus-sweep-backstop shape the diagnostic plane already uses for File Escalation and Root-Cause Escalation (HLD Key Design Decisions #15–#16): a reconciliation pass that lists currently-open, label-matching issues directly (a new bounded `modok list-ready-issues --project <slug> --json`-style read, not a new polling architecture) and reconciles against the run ledger's existing admission keys, before resuming normal cursor-based consumption from the journal's current `earliest_available_cursor` (or current max, for `invalid_cursor`). This is not a new pattern invented for the controller — it is the same backstop MODOK's own diagnostic plane already relies on elsewhere.

## Alternatives considered

- **Keep the in-memory subscriber, add a shorter poll interval.** Rejected — shrinking the window doesn't remove it; only a durable write removes it.
- **Write journal rows into Quine.** Rejected — reintroduces the Quine-as-task-queue coupling ADR-0001 and ADR-0003 both exist to avoid; an event log is operational data with its own retention policy, not a validated diagnostic fact.

## Consequences

This revises the earlier claim that "the diagnostic plane's code is untouched" (ADR-0001's consequences, and the original M0 report). It is not: a small, mechanical, purely additive module is now needed in `src/modok/` (the journal writer, wired into the existing unified `IngestEvent` routing from HLD Key Design Decision #12) and one new CLI command. This is the same scale of change as Continuous CI Ingestion was to the GitHub poller — "additional coverage on the existing path, not new architecture" — not a reversal of plane separation; the controller still never imports `modok.*`, it reads the journal the same way it reads everything else, through the CLI.

This also resolves the previously-open question of where the candidate-event adapter's code lives: the **journal** (producer) lives in `src/modok/`; the **candidate-event table** (consumer, deciding what's worth admitting) stays in the controller, reading the journal through the CLI boundary.
