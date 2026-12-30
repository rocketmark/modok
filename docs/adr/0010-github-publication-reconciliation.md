# ADR-0010: GitHub publication exactly-once semantics via stable identifiers and reconciliation-before-retry (amends ADR-0005)

Status: Accepted
Date: 2026-12-30

## Context

PR review correctly identified that ADR-0005's "durable publication key" claim is insufficient on its own: a SQLite record of "I posted this" can itself be lost if the controller crashes *after* the GitHub API call succeeds but *before* the local commit — the classic at-least-once delivery problem. Local state alone cannot guarantee an external side effect happened exactly once; it can only be reconciled against the external system's own truth.

## Decision

**Stable external identifiers.** Every GitHub-side-effecting write (comment, PR) the controller makes embeds a deterministic, content-based marker — e.g. an HTML comment `<!-- modok-controller: run=<run_id> milestone=<milestone> -->` in the comment body, or the run id in the PR branch name/title for PRs. This marker is derived from the run ledger (ADR-0003), not invented per attempt.

**Reconciliation before retry.** Before posting or retrying any GitHub write, the controller first queries GitHub for existing comments/PRs carrying that marker. Found → mark the local record complete without re-posting. Not found → proceed. This converts "exactly once" (unachievable without native idempotency keys, which GitHub's comment/PR APIs do not offer) into "idempotent apply over an at-least-once check" — the same shape used anywhere a provider lacks native idempotency support.

**Blocking on uncertain outcomes.** If the reconciliation check itself cannot be completed (GitHub unreachable, rate-limited, ambiguous response) the run does not guess. It transitions to `BLOCKED` with the specific uncertain operation recorded, pending either an automatic retry of the *check* (not the write) or human review. A run is never allowed to retry a write it cannot first confirm the absence of.

**PRs specifically.** Before opening a draft PR, check for an existing open PR from the run's branch (GitHub supports querying by head branch) before creating a new one.

## Alternatives considered

- **Trust the local SQLite record alone.** Rejected — this is precisely the gap identified; a local record only describes local intent, never confirmed external fact, once a crash can occur between the API call and the local commit.
- **Use GitHub's own idempotency support.** Not available for comment/PR creation endpoints as of this review; revisit if that changes.

## Consequences

Every GitHub write the controller makes is preceded by a read against the same identifier it would use to write. This adds one extra API call per write but is the only mechanism that actually closes the gap the review identified — a local key proves intent, never fact, without it.
