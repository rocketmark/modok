# ADR-0001: Execution plane as a separate controller package, independent process

Status: Accepted
Date: 2026-12-30

## Context

`MODOK-Evolution-Plan.md` proposes adding issue-driven, authorized execution (M1–M7) on top of MODOK's existing diagnostic memory. MODOK's current HLD scopes it deliberately narrow: "MODOK does not produce a diagnosis. It produces a debug packet. The agent reasons." Its Non-Goals explicitly rule out "a generalized workflow engine, multi-agent orchestration." The M0 audit confirmed this system is live and working as designed — 3,210 nodes / 3,898 edges on the one enrolled project (stagehand), with standing queries that have genuinely fired (27 Investigations, 2 RootCauseEscalations, 1 FileEscalation).

Grafting controller/capability-registry/worktree-manager/task-state logic directly into `src/modok/` would reverse a Non-Goal the current HLD states on purpose, and would couple an unproven system's blast radius to a proven, already-live diagnostic tool's process and release cadence.

## Decision

Add a new top-level package within this same git repository (working name `controller/` with its own `pyproject.toml` and entry point — see Outstanding Questions in the M0 review), running as its own process with its own lifecycle, independent of Quine and MODOK's webhook server. It gets its own HLD (`docs/controller-high-level-design.md`), LLDs, and EARS spec prefix family (`CTRL-*`). It never imports `modok.*` internals directly — only through the service boundary in ADR-0002.

## Alternatives considered

- **Extend MODOK in-process** (new modules inside `src/modok/`, revise the HLD's Non-Goals to allow orchestration). Rejected: directly reverses a stated Non-Goal, dilutes MODOK's narrow identity, and shares a process/blast-radius between proven and unproven code.
- **Separate repository/service.** Rejected for now: real operational overhead (two checkouts, two configs, two things to keep running) for a single-user, single Mac-mini deployment with no current need for independent release cadence. Revisit if the controller ever needs a different on-call owner, a different deploy target, or independent versioning.

## Consequences

Two HLDs now coexist in one repository — a deliberate, documented exception to "one HLD per project" (noted in both HLDs). Requires an explicit LID EARS-prefix convention so the two arrows never collide on spec IDs. The diagnostic plane's tests, deploy, and release process are unaffected by anything the controller package does or fails to do — enforced by the process boundary, not merely by convention.
