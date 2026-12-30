# High-Level Design: MODOK Controller

## Relationship to MODOK

This is the Execution Controller plane, introduced at the M0 architectural review (2026-12-30) alongside `docs/high-level-design.md` (the Diagnostic Memory plane, unchanged). The two are deliberately separate HLDs in one repository — see `docs/adr/0001-controller-plane-separation.md` for why, and `docs/adr/` generally for every cross-cutting decision referenced below.

The controller is, from MODOK's own point of view, nothing more than another caller — the same kind of caller MODOK's existing HLD already names under Target Users ("software agents... MODOK is a tool they call before debugging"). It reaches MODOK exclusively through the CLI's `--json` output (`docs/adr/0002-cli-json-service-boundary.md`). It never imports `modok.*`, never writes to Quine, and never reads Quine directly.

## Problem

A human can authorize a small, well-scoped engineering change on an enrolled repository by labeling a GitHub issue. Today nothing safely turns that authorization into isolated, verified, reviewable work: there is no durable record of what was authorized and what happened, no protection against a crash or a duplicate webhook delivery producing two conflicting attempts, and no separation between "MODOK noticed this issue" (which already happens) and "a human approved spending compute and opening a PR for it" (which doesn't exist yet).

## Approach

Deterministic controller, probabilistic workers. The controller owns every decision about *whether* and *how* something executes; models (local via oMLX, or cloud workers added later) only ever propose plans and patches, which the controller validates before anything is applied to a real worktree. This mirrors `MODOK-Evolution-Plan.md` §1's design invariants directly.

Four disciplines, each resolved by an ADR so this HLD states the decision once rather than re-arguing it:

- **Durable run state** — SQLite, not Quine, not Beads yet (`docs/adr/0003-sqlite-run-state.md`).
- **Event handoff from the diagnostic plane** — a durable, idempotent candidate-event table; detection and authorization are separate steps (`docs/adr/0004-event-handoff-and-authorization.md`).
- **GitHub reporting** — the controller is the sole writer of execution-run comments; the diagnostic plane's existing comments are untouched (`docs/adr/0005-github-reporting-split.md`).
- **Resource sharing** — Quine and the oMLX server are external, never-restarted dependencies; one worker in flight at a time through M7 (`docs/adr/0006-resource-governance.md`).

Everything the controller stores is a pointer back to Git, GitHub, or an already-validated MODOK fact — never a transcript or a duplicate of repository content (`docs/adr/0007-pointer-first-execution-plane.md`).

## Target Users

**Primary: the repository owner authorizing work.** A human who labels an issue, watches it progress through acknowledgement/status/blocker/completion comments, and reviews the resulting draft PR. The controller does not act without this human's explicit authorization signal (label + policy match) on each run.

**Secondary: deterministic tools and model workers**, called *by* the controller under its authority — not users of the controller themselves. oMLX-hosted local models (reusing MODOK's existing LLM gateway, per the earlier agreement to extend rather than replace it) for the first worker class; cloud workers (Claude Code, Codex) are an explicitly later milestone (M5), gated on verifying their non-interactive invocation and licensing actually permit this use.

**Not a user: MODOK's diagnostic plane.** It is a dependency the controller reads through the CLI boundary, not a peer that initiates or receives anything from the controller.

## Goals

- A human-authorized, small-scoped GitHub issue is carried through evidence-gathering, execution in an isolated worktree, verification, and a draft PR — without manual prompt assembly — for the first supported issue class (M4's target; this HLD describes the architecture that target is built on, not M4 itself).
- Every run is resumable or safely reconcilable after a controller crash or restart, with no duplicate side effects (no duplicate PR, no duplicate comment, no duplicate commit) — falsifiable by a controlled crash-and-restart test.
- Repeated or out-of-order event delivery produces at most one run per admission key — falsifiable by a controlled duplicate-delivery test.
- The diagnostic plane's tests, data, and comment behavior are unaffected by the controller's existence, failure, or absence — falsifiable by disabling the controller entirely and re-running the diagnostic plane's existing test suite and a live standing-query scenario unchanged.
- No unauthorized repository, path, command, credential, merge, or deployment occurs in adversarial/fixture testing of the authorization boundary.

## Non-Goals

- **Not a distributed, multi-writer task system.** Single controller process, sequential execution through M5; parallelism (still single-controller, isolated worktrees) is an explicit, separately-gated M7 concern, not assumed here. (`docs/adr/0003-sqlite-run-state.md`)
- **Not a general-purpose MCP server, yet.** The CLI/JSON boundary is the only integration surface this HLD specifies. MCP's existing, fully-speced, unimplemented design (`docs/llds/mcp-server.md`) is not built as part of this plane unless a concrete non-Python caller justifies it later. (`docs/adr/0002-cli-json-service-boundary.md`)
- **Not a second diagnostic memory.** The controller does not re-derive, cache, or duplicate anything MODOK's graph already knows; it asks MODOK through the CLI boundary each time it needs evidence.
- **Not an autonomous merge or deploy system.** Human review and merge remain mandatory at every milestone through at least M7; this HLD does not describe or enable removing that gate.
- **Does not change MODOK's own Non-Goals.** The diagnostic plane's prohibition on being "a generalized workflow engine" is unchanged *for that plane* — this document is the workflow engine that statement always implicitly excluded, built as its own plane rather than smuggled into the diagnostic plane's process.
- **APTrace stays out of scope.** No part of this design depends on or touches APTrace; a future adapter may reuse the capability interface this HLD eventually specifies for capabilities (M2+), but that is not a dependency of anything described here.

## System Design

```text
                    GitHub (issues, labels, comments, PRs)
                                    │
                         existing MODOK GitHub
                         poll/webhook pipeline
                      (UNCHANGED — HLD Key Design
                       Decision #12's normalized
                            IngestEvent stream)
                                    │
                                    ▼
                    ┌───────────────────────────────┐
                    │   Diagnostic Memory plane      │   docs/high-level-design.md
                    │   (Quine graph, standing       │   — entirely unaffected by
                    │    queries, DRE, LLM gateway)  │   anything below this line
                    └───────────────┬─────────────────┘
                                    │ read-only, via `modok <cmd> --json`
                                    │ subprocess (ADR-0002)
                                    │
   ┌────────────────────────────────┼─────────────────────────────────────┐
   │  MODOK Controller plane         │   docs/controller-high-level-design.md (this doc)
   │                                 ▼                                      │
   │                    Candidate-Event Adapter                            │
   │          (mechanical; same IngestEvent stream, read-only;             │
   │           excludes events authored by the controller's own            │
   │           bot identity — ADR-0004)                                    │
   │                                 │                                      │
   │                                 ▼                                      │
   │              SQLite: candidate_events (admission_key UNIQUE)          │
   │                                 │                                      │
   │                                 ▼                                      │
   │                    Authorization Check                                │
   │        (allowed repo, allowed actor, allowed branch, label            │
   │         present, actor ≠ controller identity — policy, can reject)    │
   │                                 │                                      │
   │                                 ▼                                      │
   │              SQLite: runs (RECEIVED → AUTHORIZED → ... )              │
   │                     leases · retries · attempt history                │
   │                                 │                                      │
   │           ┌─────────────────────┼─────────────────────┐              │
   │           ▼                                            ▼              │
   │   Deterministic capabilities                   Worker adapters        │
   │   (Git, LID/CLI-JSON reads,                     (oMLX via existing    │
   │    tests, validators — M2)                       LLM gateway — M4;    │
   │           │                                       cloud workers — M5) │
   │           └─────────────────────┬─────────────────────┘              │
   │                                 ▼                                      │
   │                   Isolated worktree + proposed patch                  │
   │                                 │                                      │
   │                                 ▼                                      │
   │                    Verification + policy gates                       │
   │                                 │                                      │
   │                                 ▼                                      │
   │              GitHub Reporter (controller's own bot identity)          │
   │        acknowledgement / status / blocker / completion / PR link      │
   │                   (ADR-0005 — never the diagnostic plane's            │
   │                    "triggered"/"results" comments)                    │
   └─────────────────────────────────────────────────────────────────────┘
```

### Major components

**Candidate-Event Adapter** — a small, mechanical, read-only subscriber of the diagnostic plane's already-normalized GitHub event stream. Writes one row per `(repo, issue, revision)` admission key to its own SQLite table, idempotently. Does not authorize anything. *Where this adapter's code physically lives — as a subscriber inside the controller package, vs. a minimal new emission point added to `src/modok/` — is explicitly not decided by this HLD; see Outstanding Questions in the M0 review.*

**Authorization Gate** — the only place a candidate event becomes a run. Evaluates project enrollment, triggering label, approved actor/author, allowed branch, and explicit exclusion of the controller's own bot identity (self-trigger prevention). Policy configuration (allowed repos, label name, approved actors) is operator-set data, not inferred.

**Run Ledger** — the SQLite database from `docs/adr/0003-sqlite-run-state.md`. Owns the state machine from `MODOK-Evolution-Plan.md` §4 (`RECEIVED → AUTHORIZED → PLANNING → READY → EXECUTING → VERIFYING → REVIEW_READY → COMPLETED`, with `REJECTED` / `BLOCKED` / `RETRY_WAIT` / `ESCALATED` / `FAILED` / `CANCELLED` branches), leases, retry counters, and durable publication keys for GitHub comments.

**Capability Registry** (M2 scope; named here for completeness of the diagram, not specified in depth in this HLD) — versioned, statically-registered deterministic operations: repo/revision identity, git diff/history, LID arrow resolution via the CLI/JSON boundary, bounded text search, worktree management, test/lint/build runners. No capability is sourced from issue text or model output at registration time.

**Worker Adapters** — M4 (oMLX, via MODOK's existing LLM gateway, reused rather than replaced per the earlier agreement) and M5 (cloud workers, separately gated on verifying non-interactive invocation and usage policy). Workers propose; they never execute arbitrary commands or gain permissions for themselves.

**GitHub Reporter** — the controller's sole channel for execution-run comments, under its own bot identity, keyed by run id + milestone so retries never duplicate a comment (`docs/adr/0005-github-reporting-split.md`).

### CLI/JSON contract (ADR-0002) — what this HLD requires of it

This plane depends on `retrieve --json` and `recall --json` behaving as a *versioned* contract from here on, not an internal convenience:

- Each JSON payload carries an explicit schema/version marker (new requirement — currently absent; to be added as part of closing this gap, not assumed to already exist).
- A non-zero exit code or malformed JSON is a capability failure the controller must handle explicitly (retry per policy, or `BLOCKED`), never silently ignored.
- A call that exceeds a controller-configured timeout is killed and treated as a failure, not left to hang a run's lease indefinitely.
- Backward compatibility: a minor schema addition (new optional field) must not break the controller; a breaking change requires a version bump the controller can detect and refuse rather than misparse.

This becomes its own small EARS spec family (`CLI-JSON-*`) rather than being assumed — see the LID structure proposal in the M0 review.

## Key Design Decisions

1. **Separate plane, separate process, same repo.** See `docs/adr/0001-controller-plane-separation.md`.
2. **CLI/JSON over MCP for now.** See `docs/adr/0002-cli-json-service-boundary.md`.
3. **SQLite over Beads/Quine for run state.** See `docs/adr/0003-sqlite-run-state.md`.
4. **Detection and authorization are separate steps, connected by a durable idempotent table.** See `docs/adr/0004-event-handoff-and-authorization.md`.
5. **Disjoint GitHub comment ownership per plane.** See `docs/adr/0005-github-reporting-split.md`.
6. **No numeric resource caps until measured; one worker in flight at a time until then.** See `docs/adr/0006-resource-governance.md`.
7. **Pointers only, never transcripts, in durable state.** See `docs/adr/0007-pointer-first-execution-plane.md`.
8. **Challenge complexity; prefer deterministic mechanisms over LLM calls.** Every decision above picks the mechanical option (idempotent `INSERT ... ON CONFLICT`, a SQLite lease, a label-and-actor policy check) over an LLM-mediated one wherever a deterministic mechanism fully solves the problem. LLM calls enter only at the worker-adapter boundary (M4+), proposing patches the controller still validates mechanically — consistent with MODOK's own "LLM output is a proposal" invariant, extended to this plane.

## Success Metrics

Mirrors the Goals section as falsifiable claims, in the same style as the diagnostic plane's existing Success Metrics:

- A crash or restart mid-run resumes from the last committed state transition or reports `BLOCKED` for reconciliation — never silently retries a side effect already performed — falsified by any duplicate commit, comment, or PR across a controlled crash/restart test.
- Duplicate or out-of-order delivery of the same GitHub event produces exactly one row in `candidate_events` and at most one run — falsified by any test that produces two runs from one admission key.
- An unauthorized issue (wrong repo, wrong actor, missing label) produces no run and no GitHub comment from the controller — falsified by any observed authorization bypass.
- Disabling or killing the controller process entirely leaves the diagnostic plane's existing test suite and a live standing-query fixture passing unchanged — falsified by any diagnostic-plane regression attributable to the controller's presence or absence.
- The controller's SQLite store, inspected directly, contains no full ticket body, file content, or model transcript — only pointers and status — falsified by finding any such content during a review of the schema or a live database.

## References

- `docs/high-level-design.md` — the Diagnostic Memory plane this plane depends on
- `docs/adr/` — every decision this HLD cites
- `MODOK-Evolution-Plan.md` — the roadmap this HLD's M1+ scope is drawn from
- `docs/llds/mcp-server.md` — the deferred alternative service boundary
