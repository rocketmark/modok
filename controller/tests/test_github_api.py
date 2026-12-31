"""Tests for modok_controller.github_api -- the real GitHub REST API
adapter. All HTTP is mocked via httpx.MockTransport; none of these tests
touch the real GitHub API. Written before implementation (Phase 5)."""

from __future__ import annotations

import json

import httpx
import pytest

from modok_controller.github_api import HttpGitHubApi, fetch_live_issue_state
from modok_controller.policy import ActorType


def _client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler), base_url="https://api.github.com")


@pytest.fixture(autouse=True)
def _token(monkeypatch):
    monkeypatch.setenv("MODOK_CONTROLLER_GITHUB_TOKEN", "fake-token")


# @spec CTRL-GHAPI-001
def test_list_comments_follows_pagination():
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(
                200,
                json=[{"body": "first"}],
                headers={"link": '<https://api.github.com/page2>; rel="next"'},
            )
        return httpx.Response(200, json=[{"body": "second"}])

    api = HttpGitHubApi(client=_client(handler))
    bodies = api.list_comments("rocketmark/stagehand", "1")
    assert bodies == ["first", "second"]


# @spec CTRL-GHAPI-002
def test_post_comment_sends_body():
    captured = {}

    def handler(request):
        captured["body"] = json.loads(request.content)
        return httpx.Response(201, json={})

    api = HttpGitHubApi(client=_client(handler))
    api.post_comment("rocketmark/stagehand", "1", "hello")
    assert captured["body"] == {"body": "hello"}


# @spec CTRL-GHAPI-002
def test_post_comment_raises_on_failure():
    def handler(request):
        return httpx.Response(403, json={"message": "forbidden"})

    api = HttpGitHubApi(client=_client(handler))
    with pytest.raises(httpx.HTTPStatusError):
        api.post_comment("rocketmark/stagehand", "1", "hello")


def _issue_response(labels=("modok:ready",), title="t", body="b", state="open"):
    return httpx.Response(
        200,
        json={
            "title": title,
            "body": body,
            "state": state,
            "labels": [{"name": name} for name in labels],
            "user": {"login": "the-issue-author", "type": "User"},
        },
    )


def _events_response(events):
    return httpx.Response(200, json=events)


# @spec CTRL-GHAPI-003, CTRL-GHAPI-004
def test_fetch_live_issue_state_content_hash_and_label_present():
    from modok_controller.candidate_events import content_hash

    def handler(request):
        if request.url.path.endswith("/events"):
            return _events_response([])
        return _issue_response(labels=("modok:ready", "bug"), title="t", body="b", state="open")

    live = fetch_live_issue_state(
        "rocketmark/stagehand", "1", "modok:ready", client=_client(handler)
    )
    expected_hash = content_hash(
        {"summary": "t", "raw_text": "b", "labels": ["bug", "modok:ready"], "status": "open"}
    )
    assert live.content_hash == expected_hash
    assert live.label_present is True


# @spec CTRL-GHAPI-005
def test_fetch_live_issue_state_actor_from_labeling_event_not_issue_author():
    """The core correctness point: actor must come from the labeling event,
    never from issue.user (the author) -- ADR-0009's issue_author vs
    authorizing_actor distinction must hold here specifically."""

    def handler(request):
        if request.url.path.endswith("/events"):
            return _events_response(
                [
                    {
                        "event": "labeled",
                        "label": {"name": "modok:ready"},
                        "actor": {"login": "alice-the-approver", "type": "User"},
                    }
                ]
            )
        return _issue_response(labels=("modok:ready",))

    live = fetch_live_issue_state(
        "rocketmark/stagehand", "1", "modok:ready", client=_client(handler)
    )
    assert live.actor_login == "alice-the-approver"
    assert live.actor_login != "the-issue-author"
    assert live.actor_type == ActorType.HUMAN


# @spec CTRL-GHAPI-005
def test_fetch_live_issue_state_uses_most_recent_matching_labeled_event():
    def handler(request):
        if request.url.path.endswith("/events"):
            return _events_response(
                [
                    {"event": "labeled", "label": {"name": "modok:ready"}, "actor": {"login": "bob", "type": "User"}},
                    {"event": "unlabeled", "label": {"name": "modok:ready"}, "actor": {"login": "bob", "type": "User"}},
                    {"event": "labeled", "label": {"name": "modok:ready"}, "actor": {"login": "alice", "type": "User"}},
                ]
            )
        return _issue_response(labels=("modok:ready",))

    live = fetch_live_issue_state(
        "rocketmark/stagehand", "1", "modok:ready", client=_client(handler)
    )
    assert live.actor_login == "alice"  # the most recent labeled event, not the first


# @spec CTRL-GHAPI-006
def test_fetch_live_issue_state_unknown_actor_when_no_labeling_event_found():
    def handler(request):
        if request.url.path.endswith("/events"):
            return _events_response([])  # no labeled event at all
        return _issue_response(labels=("modok:ready",))

    live = fetch_live_issue_state(
        "rocketmark/stagehand", "1", "modok:ready", client=_client(handler)
    )
    assert live.actor_type == ActorType.UNKNOWN


# @spec CTRL-GHAPI-007
@pytest.mark.parametrize(
    "github_type,expected",
    [("User", ActorType.HUMAN), ("Bot", ActorType.BOT), ("Organization", ActorType.UNKNOWN), ("", ActorType.UNKNOWN)],
)
def test_classify_actor_type_mapping(github_type, expected):
    from modok_controller.github_api import _classify_actor_type

    assert _classify_actor_type(github_type) == expected


# @spec CTRL-GHAPI-008
def test_list_pull_requests_returns_parsed_json():
    def handler(request):
        assert request.url.params["head"] == "rocketmark:modok-run/run-1"
        return httpx.Response(200, json=[{"number": 1, "body": "<!-- modok-controller:run=run-1:pr -->"}])

    api = HttpGitHubApi(client=_client(handler))
    prs = api.list_pull_requests("rocketmark/stagehand", "modok-run/run-1")
    assert prs[0]["number"] == 1


# @spec CTRL-GHAPI-009
def test_create_pull_request_sends_expected_body_and_returns_url():
    captured = {}

    def handler(request):
        captured["body"] = json.loads(request.content)
        return httpx.Response(201, json={"html_url": "https://github.com/rocketmark/stagehand/pull/5"})

    api = HttpGitHubApi(client=_client(handler))
    url = api.create_pull_request(
        "rocketmark/stagehand", "modok-run/run-1", "main", "Fix widget", "body text", draft=True
    )

    assert captured["body"] == {
        "title": "Fix widget",
        "body": "body text",
        "head": "modok-run/run-1",
        "base": "main",
        "draft": True,
    }
    assert url == "https://github.com/rocketmark/stagehand/pull/5"
