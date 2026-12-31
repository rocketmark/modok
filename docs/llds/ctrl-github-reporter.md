# Controller: GitHub Reporter (M1.5)

*Execution Controller plane. See `docs/adr/0005-github-reporting-split.md`, `docs/adr/0010-github-publication-reconciliation.md`.*

## Context and Design Philosophy

The controller's sole writer of execution-run comments — acknowledgement, status, blocker, completion — disjoint from the diagnostic plane's own "triggered"/"results" comments (different purpose, different bot identity, ADR-0005). The core safety property, per ADR-0010: **a local record of "I posted this" can never substitute for checking GitHub's own state before writing** — a crash between the API call succeeding and the local commit is exactly the gap a local-only record can't close.

**Same scope boundary as M1.3's `LiveIssueState`:** an actual GitHub API call (listing/posting comments) requires the controller's own bot token, still an open item from the M0 review. `check_existing`/`publish_milestone` take a small injected `github_api` (two callables: `list_comments`, `post_comment`) rather than constructing a real HTTP client — the reconciliation *logic* (the part ADR-0010 actually specifies) is fully built and tested now; the real API client is deferred until the token question resolves.

## Module Layout

```
controller/src/modok_controller/github_reporter.py
    build_marker(run_id, milestone) -> str
    check_existing(github_api, repo, issue_number, marker) -> CheckOutcome   # FOUND | NOT_FOUND | UNCERTAIN
    publish_milestone(run_id, repo, issue_number, milestone, body, github_api, path=None) -> PublishOutcome
    is_already_published(run_id, milestone, path=None) -> bool
```

`github_api` is any object exposing `list_comments(repo, issue_number) -> list[str]` and `post_comment(repo, issue_number, body) -> None`, either of which may raise to signal a failed call.

## The three-outcome check (ADR-0010)

`check_existing` never collapses to a binary found/not-found:
- **`FOUND`** — the exact marker string appears verbatim in at least one existing comment body.
- **`NOT_FOUND`** — `list_comments` succeeded and returned a complete list containing no trace of this run's marker at all.
- **`UNCERTAIN`** — `list_comments` raised, **or** a comment contains this run's run-id portion of the marker (`modok-controller:run=<id>`) without the exact full marker (same run, different/malformed milestone marker — an ambiguous, possibly-edited match). Ambiguous is never treated as `FOUND`.

## `publish_milestone` control flow

1. `is_already_published(run_id, milestone)` — a local fast-path cache, consulted *only* as a positive confirmation that was itself previously earned by a live check (never a reason to skip the live check the first time). If true, return `already_published` without any API call.
2. Otherwise, `check_existing`. `FOUND` → record locally as published, return `already_published` (no post). `NOT_FOUND` → `post_comment` with the marker embedded; on success, record locally as published, return `posted`. `UNCERTAIN` → **do not post**, return `uncertain_blocked` — the caller (the orchestrator, eventually) is expected to retry the *check* later, bounded, never retry the *write* while uncertain.

## Scope decisions

**No real GitHub API client.** Same reasoning as M1.3's `LiveIssueState`: building one against a token that doesn't exist yet would be untested-against-reality code dressed up as tested code.

**`post_comment` failures are not retried inside this module.** A raised exception from `post_comment` propagates to the caller as-is — this module doesn't invent its own retry/backoff policy; that's the orchestrator's concern (not yet built for M1.5 specifically, since M1 has no live run loop calling this for real yet either).

## References

- `docs/adr/0005-github-reporting-split.md`, `docs/adr/0010-github-publication-reconciliation.md`
- `docs/controller-property-register.md` — CTRL-PROP-007
