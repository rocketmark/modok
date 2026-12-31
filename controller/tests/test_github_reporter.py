"""Tests for modok_controller.github_reporter. Written before implementation
(Phase 5). Each test cites its EARS spec via @spec."""

from __future__ import annotations

from dataclasses import dataclass

from modok_controller.github_reporter import (
    CheckOutcome,
    build_marker,
    check_existing,
    is_already_published,
    publish_milestone,
)


@dataclass
class FakeGitHubApi:
    comments: list[str]
    posted: list[str]
    list_fails: bool = False

    def list_comments(self, repo, issue_number):
        if self.list_fails:
            raise RuntimeError("GitHub unreachable")
        return self.comments

    def post_comment(self, repo, issue_number, body):
        self.posted.append(body)
        self.comments.append(body)


# @spec CTRL-GH-001
def test_build_marker_deterministic_and_distinguishes_milestones():
    m1 = build_marker("run-1", "status")
    m2 = build_marker("run-1", "status")
    m3 = build_marker("run-1", "completion")
    assert m1 == m2
    assert m1 != m3
    assert "run-1" in m1


# @spec CTRL-GH-002
def test_check_existing_found_on_exact_marker():
    marker = build_marker("run-1", "status")
    api = FakeGitHubApi(comments=[f"some text {marker} more text"], posted=[])
    assert check_existing(api, "rocketmark/stagehand", "1", marker) == CheckOutcome.FOUND


# @spec CTRL-GH-003
def test_check_existing_not_found_when_no_trace():
    marker = build_marker("run-1", "status")
    api = FakeGitHubApi(comments=["unrelated comment"], posted=[])
    assert check_existing(api, "rocketmark/stagehand", "1", marker) == CheckOutcome.NOT_FOUND


# @spec CTRL-GH-004
def test_check_existing_uncertain_on_list_failure():
    marker = build_marker("run-1", "status")
    api = FakeGitHubApi(comments=[], posted=[], list_fails=True)
    assert check_existing(api, "rocketmark/stagehand", "1", marker) == CheckOutcome.UNCERTAIN


# @spec CTRL-GH-005
def test_check_existing_uncertain_on_ambiguous_partial_match():
    marker = build_marker("run-1", "status")
    # Same run, but malformed/edited marker -- carries the run fragment
    # without the exact full marker.
    api = FakeGitHubApi(comments=["<!-- modok-controller:run=run-1 edited by someone -->"], posted=[])
    outcome = check_existing(api, "rocketmark/stagehand", "1", marker)
    assert outcome == CheckOutcome.UNCERTAIN


# @spec CTRL-GH-007
def test_publish_milestone_posts_when_not_found(tmp_path):
    path = tmp_path / "run_state.db"
    api = FakeGitHubApi(comments=[], posted=[])

    outcome = publish_milestone(
        "run-1", "rocketmark/stagehand", "1", "status", "Status: running", api, path=path
    )

    assert outcome.status == "posted"
    assert len(api.posted) == 1
    assert build_marker("run-1", "status") in api.posted[0]


# @spec CTRL-GH-006
def test_publish_milestone_skips_post_when_already_found(tmp_path):
    path = tmp_path / "run_state.db"
    marker = build_marker("run-1", "status")
    api = FakeGitHubApi(comments=[f"existing {marker}"], posted=[])

    outcome = publish_milestone(
        "run-1", "rocketmark/stagehand", "1", "status", "Status: running", api, path=path
    )

    assert outcome.status == "already_published"
    assert api.posted == []


# @spec CTRL-GH-006
def test_publish_milestone_skips_live_check_when_locally_cached(tmp_path):
    path = tmp_path / "run_state.db"
    api = FakeGitHubApi(comments=[], posted=[])

    publish_milestone("run-1", "rocketmark/stagehand", "1", "status", "x", api, path=path)
    assert len(api.posted) == 1

    # Second call: local cache says already published -- must not call
    # list_comments/post_comment again at all.
    api.list_fails = True  # would raise if list_comments were called
    outcome2 = publish_milestone(
        "run-1", "rocketmark/stagehand", "1", "status", "x", api, path=path
    )
    assert outcome2.status == "already_published"
    assert len(api.posted) == 1  # unchanged


# @spec CTRL-GH-008
def test_publish_milestone_blocks_when_uncertain(tmp_path):
    path = tmp_path / "run_state.db"
    api = FakeGitHubApi(comments=[], posted=[], list_fails=True)

    outcome = publish_milestone(
        "run-1", "rocketmark/stagehand", "1", "status", "x", api, path=path
    )

    assert outcome.status == "uncertain_blocked"
    assert api.posted == []


# @spec CTRL-GH-009
def test_is_already_published_true_after_post(tmp_path):
    path = tmp_path / "run_state.db"
    api = FakeGitHubApi(comments=[], posted=[])

    assert is_already_published("run-1", "status", path=path) is False
    publish_milestone("run-1", "rocketmark/stagehand", "1", "status", "x", api, path=path)
    assert is_already_published("run-1", "status", path=path) is True
