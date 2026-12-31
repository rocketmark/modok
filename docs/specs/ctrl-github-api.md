# Controller: Real GitHub API Adapter Specs

Specs for `modok_controller.github_api`.

LLD: `docs/llds/ctrl-github-api.md`

**Verification note:** all specs below are verified with mocked HTTP responses only. None have been exercised against the real GitHub API — that requires a live token and is tracked as a separate follow-up, not claimed here.

---

## Test Level Convention

- **[U]** — Unit test with mocked HTTP (no real network call).

---

- [x] **CTRL-GHAPI-001** [U]: `HttpGitHubApi.list_comments(repo, issue_number)` shall `GET /repos/{repo}/issues/{issue_number}/comments`, follow pagination via the response `Link` header, and return the `body` of every comment across all pages.
- [x] **CTRL-GHAPI-002** [U]: `HttpGitHubApi.post_comment(repo, issue_number, body)` shall `POST /repos/{repo}/issues/{issue_number}/comments` with `{"body": body}` and raise on a non-2xx response.
- [x] **CTRL-GHAPI-003** [U]: `fetch_live_issue_state` shall set `content_hash` from the live issue's `title`, `body`, current label names, and open/closed status — using the same `content_hash` function `candidate_events` uses, so a pinned hash from detection time can be compared against it directly.
- [x] **CTRL-GHAPI-004** [U]: `fetch_live_issue_state` shall set `label_present` from whether the configured `trigger_label` appears in the issue's current labels.
- [x] **CTRL-GHAPI-005** [U]: `fetch_live_issue_state` shall resolve `actor_login`/`actor_type` from the most recent `"labeled"` event (via the issue events API) whose `label.name` equals `trigger_label` — **never** from the issue's own `user` (author) field.
- [x] **CTRL-GHAPI-006** [U]: When no matching `"labeled"` event is found, `fetch_live_issue_state` shall set `actor_type` to `ActorType.UNKNOWN` rather than falling back to the issue author or guessing `HUMAN`.
- [x] **CTRL-GHAPI-007** [U]: `_classify_actor_type` shall map GitHub's `user.type` of `"User"` to `ActorType.HUMAN`, `"Bot"` to `ActorType.BOT`, and anything else to `ActorType.UNKNOWN`.
- [x] **CTRL-GHAPI-008**: Graceful orchestrator handling of a live-fetch failure. **Resolved** — see `CTRL-ORCH-008` in `docs/specs/ctrl-orchestrator.md` and `docs/llds/ctrl-orchestrator.md` "Live-fetch failure isolation." A failure now leaves the affected run's state untouched, surfaces it in `CycleResult.errored`, and never aborts the rest of that cycle's batch.
