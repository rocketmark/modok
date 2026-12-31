# Controller: Draft PR Specs

Specs for `modok_controller.draft_pr` and the `HttpGitHubApi`/`orchestrator.py` additions it relies on (M4.5).

LLD: `docs/llds/ctrl-draft-pr.md`

---

## Test Level Convention

- **[U]** — Unit test, against a fake `GitHubPrApi` (never a real network call).
- **[H]** — Unit test against mocked HTTP (`httpx.MockTransport`), for `HttpGitHubApi`'s own methods.

---

## Production gate

- [x] **CTRL-PR-003** [U]: `open_draft_pr` shall raise `ProductionExecutionDisabledError`, and make no call on `github_api`, whenever `PRODUCTION_EXECUTION_ENABLED` is `False` (its default value).

## Marker and body construction

- [x] **CTRL-PR-001** [U]: `build_pr_marker(run_id)` shall return a stable, distinct HTML comment string containing `run_id`.
- [x] **CTRL-PR-002** [U]: `build_pr_body(task_result, issue_number, marker)` shall include a reference to `issue_number`, every entry of `task_result.changed_paths`, every entry of `task_result.commands_executed`, every entry of `task_result.unresolved_concerns` when non-empty, `task_result.proposed_next_action`, and the given `marker` verbatim.

## Exactly-once publication

- [x] **CTRL-PR-004** [U]: `open_draft_pr` shall return `status="already_published"`, and make no `create_pull_request` call, when a prior call for the same `run_id` already recorded one (`is_already_opened`).
- [x] **CTRL-PR-005** [U]: `open_draft_pr` shall call `github_api.create_pull_request` with `draft=True`, record the publication, and return `status="posted"` when no existing record or matching PR is found.
- [x] **CTRL-PR-006** [U]: `open_draft_pr` shall return `status="already_published"`, and make no `create_pull_request` call, when `github_api.list_pull_requests` returns an existing PR whose body already contains this run's marker (recovering from a crash between a successful API call and the local record being written).
- [x] **CTRL-PR-007** [U]: `open_draft_pr` shall return `status="uncertain_blocked"`, and make no `create_pull_request` call, when `github_api.list_pull_requests` itself raises — never guessing that a check that failed means "not yet published."

## `HttpGitHubApi` PR methods

- [x] **CTRL-GHAPI-008** [H]: `HttpGitHubApi.list_pull_requests(repo, head_branch)` shall query `GET /repos/{repo}/pulls` filtered to `head={owner}:{head_branch}` and `state=all`, and return the parsed JSON list.
- [x] **CTRL-GHAPI-009** [H]: `HttpGitHubApi.create_pull_request(repo, head_branch, base_branch, title, body, draft=True)` shall `POST /repos/{repo}/pulls` with exactly `{title, body, head, base, draft}` and return the created PR's `html_url`.

## Orchestrator wiring

- [x] **CTRL-ORCH-009** [U]: At `REVIEW_READY`, `_advance_run` shall build a task result and call `open_draft_pr`; on `ProductionExecutionDisabledError`, it shall leave the run at `REVIEW_READY` (not `BLOCKED`, not `FAILED`) and return, without raising. On success, it shall transition the run to `COMPLETED` and clean up its worktree.
