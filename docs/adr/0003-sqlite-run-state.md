# ADR-0003: SQLite for durable run/task state; Beads deferred

Status: Accepted
Date: 2026-12-30

## Context

The controller needs durable, transactional run/task state: state transitions, leases, retry counters, cancellation, and crash recovery, keyed on a stable admission key (repo, issue, authorized request revision) with a unique run ID (`MODOK-Evolution-Plan.md` §4). M0 audit found no existing persistence suitable for this: Quine's graph is explicitly scoped to validated diagnostic facts, not a task queue (MODOK's own Non-Goals rule out "a generalized workflow engine"), and `~/.modok/config.toml` holds only flat per-project sync cursors, not a state machine.

Beads (`github.com/gastownhall/beads`) was raised as a candidate. Evaluated directly: it is a Go CLI backed by Dolt (a version-controlled SQL database), embedded or server-mode, built around hash-based task IDs specifically so independent agents on independent git branches can create tasks that merge without collision, plus epic/task/subtask hierarchy and GitHub issue sync. It has no Python library mode — a Python controller would shell out to the `bd` binary.

## Decision

A SQLite database owned by the controller (e.g. `~/.modok/controller/run_state.db`, mirroring MODOK's own `~/.modok/` convention) holding run/task records: run id, admission key, state, lease owner/expiry, retry count, attempt history, worker/adapter used, timestamps, artifact/evidence pointers (not content — see ADR-0007), and verified outcome. Single writer, in-process, no new runtime dependency.

## Alternatives considered

- **Beads.** Its core value — merge-safe IDs across distributed, multi-writer agent collaboration — doesn't match this roadmap's actual shape: M1–M5 run strictly sequential, single-controller execution, and the Evolution Plan caps at one local worker through M7 ("Keep at most one local model inference worker initially"). Adopting it now means operating a Go binary and a Dolt database for a distributed-safety guarantee nothing here yet exercises.
- **Reuse Quine.** Rejected — would make the diagnostic graph a dependency for execution correctness, which the Authority model and Non-Goals already forbid, and reintroduces the coupling ADR-0001 exists to avoid.

## Consequences

Durable run state lives entirely outside Quine — the diagnostic graph is never a dependency for execution correctness (the diagnostic plane keeps working if the controller's database is corrupted or missing, and vice versa). Revisit Beads specifically if M7-or-later work introduces genuinely distributed multi-agent task creation across machines or branches — that is the scenario its design actually pays for.
