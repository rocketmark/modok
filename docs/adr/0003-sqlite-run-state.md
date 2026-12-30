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

## Backup, retention, and replay-safety (added on PR review, 2026-12-30)

Location confirmed as `~/.modok/controller/run_state.db`, approved alongside `controller/`'s own `pyproject.toml` (ADR-0001) and the `CTRL-*`/`CLI-JSON-*` namespaces.

- **Backup.** A file-based snapshot copy (`cp`/`sqlite3 .backup`), not a replication system — consistent with this project's "no operational overhead for a single-user tool" ethos elsewhere (Quine's own JAR-not-cluster rationale, HLD §1). A snapshot is taken explicitly before any schema migration, mirroring the Evolution Plan M3.3's existing "back up before any destructive migration" rule for Quine. No continuous replication is proposed at this scale.
- **Retention.** No automatic deletion of run records. Volumes are low (sequential, single-controller execution through at least M7) and storage is cheap; building pruning infrastructure for a problem not yet observed would itself be the kind of unnecessary complexity this review asked to be challenged. Revisit if volume ever makes this file large enough to matter, with evidence, not in advance of it.
- **Replay-safety.** As stated in ADR-0008: the `UNIQUE` constraint on `admission_key`, not the consumer's cursor position, is what guarantees replaying any range of upstream events — including already-processed ranges, including a cursor reset to zero — produces no duplicate run. The cursor is an efficiency optimization only. This must hold under every transaction in this database, not just the common case.
