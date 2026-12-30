# ADR-0009: Revision-specific, actor-attributed authorization (amends ADR-0004)

Status: Accepted
Date: 2026-12-30

## Context

PR review of ADR-0004 correctly identified that its authorization check ("allowed repository, allowed actor/author, allowed branch, label present, actor ≠ controller identity") is under-specified: it does not record *who* approved *what*, does not distinguish the issue's author from the person who authorized execution, and says nothing about what happens when the issue changes after authorization or when authorization is withdrawn.

## Decision

**Authorship ≠ authorization.** Every run record stores two distinct identities, never conflated: `issue_author` (whoever opened the GitHub issue — untrusted data, same as any other ticket content) and `authorizing_actor` (whoever performed the specific action the policy treats as authorization — e.g., applying the triggering label). Whether an issue's own author may authorize their own issue is a policy knob in M1.1's config (default: permitted for a single-operator deployment; revisit per-project if a project enrolls multiple untrusted contributors).

**Authorization is revision-specific.** The authorizing event (label-added, with its GitHub event id, actor, and timestamp — a pointer, not duplicated content, per ADR-0007) is recorded as `authorization_evidence`, pinned to the issue's content state at that moment (a hash or `updated_at` watermark of title+body+labels). The run's objective is fixed to that pinned revision.

**Revocation.** Checked twice, not once: at `RECEIVED → AUTHORIZED` (as before) and again at the `AUTHORIZED → EXECUTING` gate, immediately before any worktree or worker call. If the triggering label is absent at that second check, the run does not proceed — it moves to `CANCELLED` if nothing has executed yet. If revocation is observed *during* `EXECUTING` or `VERIFYING`, the in-flight operation is not aborted mid-worktree-write (that risks a half-done state); instead the run is blocked from advancing to its next phase (no PR, no further commits) and transitions to `BLOCKED` with an explicit reason, pending human review. This is a judgment call — see the M0 review report's flagged disagreements for the alternative (abort-and-clean-up) this ADR did not choose.

**Staleness.** A candidate-event row may reflect a since-superseded state (label added, removed, re-added in quick succession all produce separate journal rows — ADR-0008). The authorization check always re-validates against *live* GitHub state at the moment it runs, never trusting only the journal snapshot. An issue edited after authorization but before execution is not silently executed against the new content: the pinned revision from authorization time is what gets worked on, and any detected drift (the issue changed after authorization) is reported in the run's output as a flagged discrepancy for human review, not silently absorbed or silently blocked.

## Alternatives considered

- **Authorization as a boolean, no revision pinning.** Rejected — this is exactly the gap the review caught: it cannot distinguish "still authorized" from "was authorized once, issue has since changed," and cannot attribute who authorized what.
- **Abort in-flight work immediately on revocation.** Considered but not chosen — flagged explicitly as a judgment call in the M0 review rather than settled here; worktree cleanup semantics are M2 scope and this ADR does not want to pre-decide them under authorization's heading.

## Consequences

The run ledger schema (ADR-0003) gains `issue_author`, `authorizing_actor`, `authorization_evidence` (pointer), and `pinned_revision` fields. The authorization gate is checked at two points in the state machine, not one. Self-authorization policy needs an explicit default chosen before M1.1 ships, not assumed.
