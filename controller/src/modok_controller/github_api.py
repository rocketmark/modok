"""Real GitHub REST API adapter. Implements the GitHubApi protocol
(github_reporter.py) and the LiveIssueState fetch (run_ledger.py) for real.

Code-complete and unit-tested against mocked HTTP (see test_github_api.py).
NOT YET VERIFIED AGAINST THE REAL GITHUB API -- that requires the
controller's own bot token, tracked in a separate follow-up issue. Do not
read "implemented" as "live-verified."

@spec CTRL-GHAPI-001 through CTRL-GHAPI-007
"""

from __future__ import annotations

import os

import httpx

from modok_controller.candidate_events import content_hash
from modok_controller.policy import ActorType
from modok_controller.run_ledger import LiveIssueState

GITHUB_API_BASE = "https://api.github.com"
TOKEN_ENV_VAR = "MODOK_CONTROLLER_GITHUB_TOKEN"


class GitHubApiError(Exception):
    """Raised when the controller's own GitHub token is not configured."""


def _token() -> str:
    token = os.environ.get(TOKEN_ENV_VAR)
    if not token:
        raise GitHubApiError(f"{TOKEN_ENV_VAR} is not set")
    return token


def _headers() -> dict:
    return {"Authorization": f"Bearer {_token()}", "Accept": "application/vnd.github+json"}


def _next_link(resp: httpx.Response) -> str | None:
    link = resp.headers.get("link", "")
    for part in link.split(","):
        part = part.strip()
        if 'rel="next"' in part:
            return part.split(";")[0].strip().strip("<>")
    return None


class HttpGitHubApi:
    """Real implementation of the GitHubApi protocol
    (github_reporter.publish_milestone's github_api parameter)."""

    def __init__(self, *, client: httpx.Client | None = None, timeout: float = 15.0):
        self._client = client or httpx.Client(timeout=timeout)

    def list_comments(self, repo: str, issue_number: str) -> list[str]:
        # @spec CTRL-GHAPI-001
        bodies: list[str] = []
        url = f"{GITHUB_API_BASE}/repos/{repo}/issues/{issue_number}/comments"
        while url:
            resp = self._client.get(url, headers=_headers())
            resp.raise_for_status()
            bodies.extend(c.get("body", "") for c in resp.json())
            url = _next_link(resp)
        return bodies

    def post_comment(self, repo: str, issue_number: str, body: str) -> None:
        # @spec CTRL-GHAPI-002
        url = f"{GITHUB_API_BASE}/repos/{repo}/issues/{issue_number}/comments"
        resp = self._client.post(url, headers=_headers(), json={"body": body})
        resp.raise_for_status()

    def list_pull_requests(self, repo: str, head_branch: str) -> list[dict]:
        # @spec CTRL-GHAPI-008 -- M4.5's draft_pr.open_draft_pr idempotency
        # check. NOT YET VERIFIED AGAINST THE REAL GITHUB API, same caveat
        # as the rest of this class -- and PRODUCTION_EXECUTION_ENABLED
        # stays False (pending #45) regardless of this method's own
        # correctness.
        owner = repo.split("/", 1)[0]
        url = f"{GITHUB_API_BASE}/repos/{repo}/pulls"
        resp = self._client.get(
            url, headers=_headers(), params={"head": f"{owner}:{head_branch}", "state": "all"}
        )
        resp.raise_for_status()
        return resp.json()

    def create_pull_request(
        self, repo: str, head_branch: str, base_branch: str, title: str, body: str, *, draft: bool
    ) -> str:
        # @spec CTRL-GHAPI-009 -- same not-yet-live-verified caveat as above.
        url = f"{GITHUB_API_BASE}/repos/{repo}/pulls"
        resp = self._client.post(
            url,
            headers=_headers(),
            json={"title": title, "body": body, "head": head_branch, "base": base_branch, "draft": draft},
        )
        resp.raise_for_status()
        return resp.json().get("html_url", "")


def _classify_actor_type(github_user_type: str) -> ActorType:
    # @spec CTRL-GHAPI-007
    if github_user_type == "User":
        return ActorType.HUMAN
    if github_user_type == "Bot":
        return ActorType.BOT
    return ActorType.UNKNOWN


def _find_label_actor(
    repo: str, issue_number: str, trigger_label: str, client: httpx.Client
) -> tuple[str, str]:
    """Who most recently applied `trigger_label`, via the issue events API --
    NEVER the issue's own author field (CTRL-GHAPI-005). Returns
    (actor_login, github_user_type); ("", "") if no matching event found."""
    actor_login, github_type = "", ""
    url = f"{GITHUB_API_BASE}/repos/{repo}/issues/{issue_number}/events"
    while url:
        resp = client.get(url, headers=_headers())
        resp.raise_for_status()
        for event in resp.json():
            if event.get("event") == "labeled" and event.get("label", {}).get("name") == trigger_label:
                actor = event.get("actor") or {}
                actor_login = actor.get("login", "")
                github_type = actor.get("type", "")
        url = _next_link(resp)
    return actor_login, github_type


def fetch_live_issue_state(
    repo: str,
    issue_number: str,
    trigger_label: str,
    *,
    client: httpx.Client | None = None,
) -> LiveIssueState:
    """Real implementation of what M1.3's authorize()/check_before_execution()
    need -- a live GET, never trusting the journal snapshot (ADR-0009)."""
    c = client or httpx.Client(timeout=15.0)

    issue_url = f"{GITHUB_API_BASE}/repos/{repo}/issues/{issue_number}"
    resp = c.get(issue_url, headers=_headers())
    resp.raise_for_status()
    issue = resp.json()

    label_names = [label.get("name", "") for label in issue.get("labels", [])]
    data = {
        "summary": issue.get("title", ""),
        "raw_text": issue.get("body") or "",
        "labels": label_names,
        "status": "open" if issue.get("state") == "open" else "closed",
    }
    label_present = trigger_label in label_names

    # @spec CTRL-GHAPI-005, CTRL-GHAPI-006 -- actor comes from the labeling
    # event, never issue.user (the author); UNKNOWN if not found.
    actor_login, github_type = (
        _find_label_actor(repo, issue_number, trigger_label, c) if label_present else ("", "")
    )

    return LiveIssueState(
        actor_login=actor_login,
        actor_type=_classify_actor_type(github_type),
        content_hash=content_hash(data),
        label_present=label_present,
    )
