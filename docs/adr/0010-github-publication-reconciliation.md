# ADR-0010: GitHub publication exactly-once semantics via stable identifiers and reconciliation-before-retry (amends ADR-0005)

Status: Accepted
Date: 2026-12-30

## Context

PR review correctly identified that ADR-0005's "durable publication key" claim is insufficient on its own: a SQLite record of "I posted this" can itself be lost if the controller crashes *after* the GitHub API call succeeds but *before* the local commit — the classic at-least-once delivery problem. Local state alone cannot guarantee an external side effect happened exactly once; it can only be reconciled against the external system's own truth.

## Decision

**Stable external identifiers.** Every GitHub-side-effecting write (comment, PR) the controller makes embeds a deterministic, content-based marker — e.g. an HTML comment `<!-- modok-controller: run=<run_id> milestone=<milestone> -->` in the comment body, or the run id in the PR branch name/title for PRs. This marker is derived from the run ledger (ADR-0003), not invented per attempt.

**Reconciliation before retry.** Before posting or retrying any GitHub write, the controller first queries GitHub for existing comments/PRs carrying that marker. Found → mark the local record complete without re-posting. Not found → proceed. This converts "exactly once" (unachievable without native idempotency keys, which GitHub's comment/PR APIs do not offer) into "idempotent apply over an at-least-once check" — the same shape used anywhere a provider lacks native idempotency support.

**Blocking on uncertain outcomes — finalized on third review round, closing a specific loophole.** The reconciliation check has exactly three possible outcomes, never two: `FOUND` (an exact, unambiguous match of the full stable marker — the comment/PR is confirmed already published), `NOT_FOUND` (GitHub returned a complete, successful listing and the marker is confirmably absent from it), and `UNCERTAIN` (anything else — GitHub unreachable, rate-limited, a partial or truncated response, or — this is the loophole a looser reading could miss — **a marker that is present but only as a partial, edited, or otherwise ambiguous match**, which does not count as `FOUND` either). Only `NOT_FOUND` permits the write to proceed. Only `FOUND` marks the local record complete without writing. **`UNCERTAIN` always transitions the run to `BLOCKED`, and the write is never attempted from that state under any circumstance** — automatic retry is permitted only of the *check itself* (bounded: capped attempts with backoff, not an unbounded tight loop), never of the write, until a check resolves cleanly to `FOUND` or `NOT_FOUND`. A run blocked on `UNCERTAIN` after exhausting its bounded check-retries requires human review to resolve, not a timeout-based fallback to either outcome.

**PRs specifically.** Before opening a draft PR, check for an existing open PR from the run's branch (GitHub supports querying by head branch) before creating a new one.

## Alternatives considered

- **Trust the local SQLite record alone.** Rejected — this is precisely the gap identified; a local record only describes local intent, never confirmed external fact, once a crash can occur between the API call and the local commit.
- **Use GitHub's own idempotency support.** Not available for comment/PR creation endpoints as of this review; revisit if that changes.

## Consequences

Every GitHub write the controller makes is preceded by a read against the same identifier it would use to write. This adds one extra API call per write but is the only mechanism that actually closes the gap the review identified — a local key proves intent, never fact, without it.
