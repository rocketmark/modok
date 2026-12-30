# ADR-0005: GitHub reporting authority split between planes

Status: Accepted
Date: 2026-12-30
Amended by: `0010-github-publication-reconciliation.md` (this ADR's "durable publication key" claim is insufficient alone to guarantee exactly-once external side effects — see 0010 for the reconciliation mechanism that actually closes the gap)

## Context

MODOK's existing Standing Query Adapter already posts two kinds of comments tied to diagnostic investigation ("triggered" and "results"). `MODOK-Evolution-Plan.md` §4 separately specifies a centralized GitHub reporter for execution milestones (acknowledgement, status, blocker, completion). Two independent commenters on the same issue risk an incoherent or duplicate-feeling comment stream if their purposes aren't explicitly disjoint.

## Decision

Each plane owns a disjoint comment *purpose* and never shares a mutable comment or edit lock:

- The diagnostic plane keeps its current behavior exactly as-is: "triggered" + "results" comments from standing-query matches, unchanged by anything in this roadmap.
- The controller is the only writer of execution-run comments: acknowledgement, status, blocker/escalation, verification outcome, and PR link — keyed by its own durable publication key (run id + milestone) from ADR-0003's state machine, so retries and restarts never duplicate a comment.
- Both post best-effort and log failures independently (mirroring the diagnostic plane's existing rule that "both comments are independent best-effort posts") — one plane's comment failure never blocks or is blocked by the other's.
- Each plane authors under its own bot identity (also required by ADR-0004's self-trigger-loop prevention), so neither plane's poller mistakes the other's comments for new ticket content requiring re-ingestion.

## Alternatives considered

- **A single shared "commenter" module used by both planes.** Rejected — comment-posting is a thin `gh`/REST call either side can make independently; sharing it would reintroduce the cross-plane coupling ADR-0001 exists to avoid, for marginal code reuse.

## Consequences

A human watching a GitHub issue sees comments from two distinct identities and purposes — diagnostic (investigation) and execution (run status) — never conflated. Requires provisioning a second bot identity/token for the controller (see Outstanding Questions — this is an account/credential action outside what this review can decide or perform).
