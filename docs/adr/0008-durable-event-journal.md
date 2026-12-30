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

**Retention.** Journal rows are retained until every registered consumer has acknowledged past them — for now, one consumer (the controller), so retention is simply "don't prune past the controller's last confirmed cursor," plus a generous time/count floor (proposed: whichever is larger of 30 days or 10,000 rows) so a transient consumer outage doesn't force unbounded growth from a single stuck watermark. If the controller's cursor is ever found to be older than the retention floor — meaning rows it hasn't consumed were already pruned — this is a detected gap, not a silent one: the controller surfaces it and falls back to the reconciliation sweep below rather than assuming it saw everything.

**Recovery.** If the journal has a gap (pruned-past-cursor, corruption, or a journal predating this feature entirely) the controller falls back to the same fast-path-plus-sweep-backstop shape the diagnostic plane already uses for File Escalation and Root-Cause Escalation (HLD Key Design Decisions #15–#16): a reconciliation pass that lists currently-open, label-matching issues directly (a new bounded `modok list-ready-issues --project <slug> --json`-style read, not a new polling architecture) and reconciles against the run ledger's existing admission keys. This is not a new pattern invented for the controller — it is the same backstop MODOK's own diagnostic plane already relies on elsewhere.

## Alternatives considered

- **Keep the in-memory subscriber, add a shorter poll interval.** Rejected — shrinking the window doesn't remove it; only a durable write removes it.
- **Write journal rows into Quine.** Rejected — reintroduces the Quine-as-task-queue coupling ADR-0001 and ADR-0003 both exist to avoid; an event log is operational data with its own retention policy, not a validated diagnostic fact.

## Consequences

This revises the earlier claim that "the diagnostic plane's code is untouched" (ADR-0001's consequences, and the original M0 report). It is not: a small, mechanical, purely additive module is now needed in `src/modok/` (the journal writer, wired into the existing unified `IngestEvent` routing from HLD Key Design Decision #12) and one new CLI command. This is the same scale of change as Continuous CI Ingestion was to the GitHub poller — "additional coverage on the existing path, not new architecture" — not a reversal of plane separation; the controller still never imports `modok.*`, it reads the journal the same way it reads everything else, through the CLI.

This also resolves the previously-open question of where the candidate-event adapter's code lives: the **journal** (producer) lives in `src/modok/`; the **candidate-event table** (consumer, deciding what's worth admitting) stays in the controller, reading the journal through the CLI boundary.
