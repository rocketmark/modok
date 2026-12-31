# Controller: Real GitHub API Adapter

*Execution Controller plane. Implements the `GitHubApi` protocol (`docs/llds/ctrl-github-reporter.md`) and M1.3's `LiveIssueState` fetch (`docs/llds/ctrl-run-ledger.md`) against the real GitHub REST API. Code-complete and unit-tested against mocked HTTP responses. **Not yet verified against the live GitHub API** — that requires the controller's own bot token, tracked in the follow-up issue this LLD references. Do not read "code-complete" as "live-verified"; they are different claims.*

## Context

M1.3 and M1.5 both deferred their live-GitHub call behind an injected interface rather than build one against a token that didn't exist. This module is that implementation, written once the decision was made to complete it now rather than leave the seam open indefinitely. It changes nothing about the decision logic those two modules already have fully tested — it only gives them a real thing to call.

## The issue-author vs. authorizing-actor distinction, gotten right here specifically

The most important correctness point in this module: **`fetch_live_issue_state`'s `actor_login`/`actor_type` must come from *whoever most recently applied the trigger label* — never from the issue's own `user` (author) field.** Those are the two fields ADR-0009 insists stay distinct (`issue_author` vs. `authorizing_actor`), and a naive implementation that read `issue.user` for both would silently conflate them — exactly the bug ADR-0009 was written to prevent. This module resolves the authorizing actor from GitHub's **issue events API** (`GET /repos/{repo}/issues/{number}/events`), finding the most recent `"labeled"` event whose `label.name` matches the configured trigger label, and uses *that event's* `actor.login`/`actor.type` — not the issue's author. If no matching labeling event is found at all (label present but the event is outside whatever the API returns, or some other edge case), `actor_type` resolves to `UNKNOWN` — fail-safe, since `is_authorized_actor` never passes `UNKNOWN` regardless of login.

## Module Layout

```
controller/src/modok_controller/github_api.py
    TOKEN_ENV_VAR = "MODOK_CONTROLLER_GITHUB_TOKEN"
    GitHubApiError(Exception)
    HttpGitHubApi                         # implements GitHubApi (list_comments, post_comment)
    fetch_live_issue_state(repo, issue_number, trigger_label, client=None) -> LiveIssueState
```

Actor-type classification from GitHub's REST `user.type` field: `"User"` → `ActorType.HUMAN`; `"Bot"` → `ActorType.BOT`; anything else (`"Organization"`, absent, unrecognized) → `ActorType.UNKNOWN`. `ActorType.APP` is not reachable through this mapping — GitHub's REST API does not cleanly distinguish a GitHub-App-driven actor from a plain bot account at this field; both read as `"Bot"`. This is a conservative under-distinction, not a safety gap: both map to a non-`HUMAN` type, which `is_authorized_actor` already rejects unconditionally.

## Scope boundaries, stated explicitly

- **Error handling is present but not production-hardened.** `httpx.Response.raise_for_status()` surfaces 4xx/5xx as exceptions; there is no exponential-backoff retry loop, unlike the diagnostic plane's own `GithubIngester` (which has one, built against years of real production traffic). Given this module is not yet live-verified at all, building a sophisticated retry policy now would be tuning against a target that's never actually been hit.
- **The orchestrator does not yet handle a live-fetch failure gracefully.** `orchestrator._advance_run` calls `live_state_fetch(run)` with no `try/except` — a real exception from `fetch_live_issue_state` (network error, rate limit, auth failure) would currently propagate up through `run_cycle` and abort processing of every other candidate in that cycle, not just the one that failed. This is a genuine reliability gap, **deliberately not fixed under this change** — the right fix (block the one run, continue the cycle, how retries/backoff should work) is real design work that deserves its own LID pass once there's a live token to actually test it against, not a rushed patch justified by nothing more than "it would be bad." Tracked in the follow-up issue.
- **Rate limiting** is not specially handled beyond `raise_for_status()` surfacing a 403/429 as an exception (which `check_existing` already treats as `UNCERTAIN`, correctly, for the comment-check path — but which would hit the orchestrator gap above for the live-issue-state path).

## Decisions & Alternatives

| Decision | Chosen | Alternatives Considered | Rationale |
|---|---|---|---|
| Authorizing-actor source | Issue events API, most recent matching `"labeled"` event | The issue's own `user` field | The whole point of distinguishing `issue_author`/`authorizing_actor` (ADR-0009) is defeated if the live-fetch path quietly uses the same field for both. |
| Token source | Environment variable (`MODOK_CONTROLLER_GITHUB_TOKEN`), distinct from the diagnostic plane's `GITHUB_TOKEN` | Reuse the diagnostic plane's token | ADR-0005 requires a distinct bot identity for the controller's own GitHub writes, so the controller needs its own credential, not a borrowed one. |
| Retry/backoff policy | None beyond `raise_for_status` | A full exponential-backoff client now | Tuning retry behavior against a target never yet exercised live is guessing, not engineering; defer until the live acceptance test exists to validate against. |

## References

- `docs/llds/ctrl-run-ledger.md`, `docs/llds/ctrl-github-reporter.md`
- `docs/adr/0005-github-reporting-split.md`, `docs/adr/0009-revision-specific-authorization.md`
- Follow-up issue: bot credential provisioning and live acceptance test (linked from the M1 tracking issue once created)
