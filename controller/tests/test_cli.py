"""Tests for modok_controller.cli's M4G operator-control commands
(`budget show`/`budget extend`/`pause`/`resume`). Each test cites its
EARS spec via @spec. See docs/llds/ctrl-resource-guard.md.

benchmark_cmd is exercised for real only against a live backend
(controller's own `modok-controller benchmark` acceptance path) and is
not re-tested here via CliRunner -- out of scope for this file.
"""

from __future__ import annotations

import sqlite3

from click.testing import CliRunner

from modok_controller.cli import cli
from modok_controller.policy import ActorType
from modok_controller.run_ledger import (
    authorize,
    check_before_execution,
    create_run_from_candidate,
    get_run,
    LiveIssueState,
)

POLICY_TOML = """\
[[projects]]
project_slug = "stagehand"
repo = "rocketmark/stagehand"
approved_operators = ["alice"]
"""


def _write_policy(path, content=POLICY_TOML):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)


def _make_fake_logs_db(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.execute(
        "CREATE TABLE logs (id INTEGER PRIMARY KEY, session_id TEXT, prompt_tokens INTEGER, "
        "completion_tokens INTEGER, total_tokens INTEGER, cost REAL)"
    )
    conn.commit()
    conn.close()


def _setup(tmp_path, monkeypatch):
    run_state_path = tmp_path / "run_state.db"
    policy_path = tmp_path / "policy.toml"
    logs_db_path = tmp_path / "logs.db"
    _write_policy(policy_path)
    _make_fake_logs_db(logs_db_path)

    monkeypatch.setattr("modok_controller.run_ledger.RUN_STATE_PATH", run_state_path)
    monkeypatch.setattr("modok_controller.policy.POLICY_PATH", policy_path)
    monkeypatch.setattr("modok_controller.resource_guard.BIFROST_LOGS_DB_PATH", logs_db_path)
    return run_state_path, policy_path, logs_db_path


def _budget_exhausted_run() -> str:
    run_id = create_run_from_candidate(
        admission_key="cli-test-run", project_slug="stagehand", repo="rocketmark/stagehand",
        ticket_id="1", pinned_content_hash="h1", issue_author="carol",
    )
    live = LiveIssueState(actor_login="alice", actor_type=ActorType.HUMAN, content_hash="h1", label_present=True)
    authorize(run_id, _policy(), live)
    check_before_execution(run_id, live)
    from modok_controller.run_ledger import block_run

    block_run(run_id, "budget_exhausted: assignment token budget exhausted (100/100)")
    return run_id


def _policy(approved=("alice",)):
    from modok_controller.policy import ProjectPolicy

    return ProjectPolicy(project_slug="stagehand", repo="rocketmark/stagehand", approved_operators=frozenset(approved))


# @spec CTRL-BUDGET-011
def test_budget_extend_refuses_unapproved_operator(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    run_id = _budget_exhausted_run()

    result = CliRunner().invoke(
        cli, ["budget", "extend", run_id, "--tokens", "500", "--operator", "mallory", "--reason", "x"]
    )

    assert result.exit_code != 0
    assert get_run(run_id)["state"] == "BLOCKED"  # no mutation


# @spec CTRL-BUDGET-012
def test_budget_extend_resumes_an_authorized_run(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    run_id = _budget_exhausted_run()

    result = CliRunner().invoke(
        cli, ["budget", "extend", run_id, "--tokens", "999999", "--operator", "alice", "--reason", "needs more"]
    )

    assert result.exit_code == 0, result.output
    run = get_run(run_id)
    assert run["state"] == "EXECUTING"
    assert run["assignment_token_budget"] == 999999


# @spec CTRL-BUDGET-012
def test_budget_extend_refuses_when_run_not_resumable(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    run_id = create_run_from_candidate(
        admission_key="cli-test-run-2", project_slug="stagehand", repo="rocketmark/stagehand",
        ticket_id="1", pinned_content_hash="h1", issue_author="carol",
    )
    live = LiveIssueState(actor_login="alice", actor_type=ActorType.HUMAN, content_hash="h1", label_present=True)
    authorize(run_id, _policy(), live)
    check_before_execution(run_id, live)
    from modok_controller.run_ledger import block_run

    block_run(run_id, "revoked")  # not a resumable reason

    result = CliRunner().invoke(
        cli, ["budget", "extend", run_id, "--tokens", "500", "--operator", "alice", "--reason", "x"]
    )

    assert result.exit_code != 0
    assert get_run(run_id)["state"] == "BLOCKED"


def test_budget_extend_requires_exactly_one_of_tokens_or_cloud_usd(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    run_id = _budget_exhausted_run()

    result = CliRunner().invoke(cli, ["budget", "extend", run_id, "--operator", "alice", "--reason", "x"])
    assert result.exit_code != 0

    result2 = CliRunner().invoke(
        cli,
        [
            "budget", "extend", run_id, "--tokens", "1", "--cloud-usd", "1.0",
            "--operator", "alice", "--reason", "x",
        ],
    )
    assert result2.exit_code != 0


# @spec CTRL-BUDGET-013
def test_budget_show_reports_profile_and_usage(tmp_path, monkeypatch):
    run_state_path, _policy_path, logs_db_path = _setup(tmp_path, monkeypatch)
    run_id = create_run_from_candidate(
        admission_key="cli-test-run-3", project_slug="stagehand", repo="rocketmark/stagehand",
        ticket_id="1", pinned_content_hash="h1", issue_author="carol",
    )
    from modok_controller.policy import ResourceProfile

    live = LiveIssueState(actor_login="alice", actor_type=ActorType.HUMAN, content_hash="h1", label_present=True)
    authorize(run_id, _policy(), live)
    check_before_execution(
        run_id, live, profile=ResourceProfile(name="research", assignment_token_budget=1000, assignment_cloud_budget_usd=2.0)
    )

    conn = sqlite3.connect(str(logs_db_path))
    conn.execute(
        "INSERT INTO logs (id, session_id, prompt_tokens, completion_tokens, total_tokens, cost) "
        "VALUES (1, ?, 10, 10, 20, 0.1)",
        (run_id,),
    )
    conn.commit()
    conn.close()

    result = CliRunner().invoke(cli, ["budget", "show", run_id])

    assert result.exit_code == 0, result.output
    assert "research" in result.output
    assert "20" in result.output  # total tokens used
    assert "1000" in result.output


# @spec CTRL-BUDGET-014, CTRL-BUDGET-015
def test_pause_then_resume_round_trip(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    run_id = create_run_from_candidate(
        admission_key="cli-test-run-4", project_slug="stagehand", repo="rocketmark/stagehand",
        ticket_id="1", pinned_content_hash="h1", issue_author="carol",
    )
    live = LiveIssueState(actor_login="alice", actor_type=ActorType.HUMAN, content_hash="h1", label_present=True)
    authorize(run_id, _policy(), live)
    check_before_execution(run_id, live)
    assert get_run(run_id)["state"] == "EXECUTING"

    pause_result = CliRunner().invoke(cli, ["pause", run_id, "--operator", "alice", "--reason", "investigating"])
    assert pause_result.exit_code == 0, pause_result.output
    assert get_run(run_id)["state"] == "BLOCKED"
    assert get_run(run_id)["blocked_reason"] == "paused_by_operator"

    resume_result = CliRunner().invoke(cli, ["resume", run_id, "--operator", "alice"])
    assert resume_result.exit_code == 0, resume_result.output
    assert get_run(run_id)["state"] == "EXECUTING"


# @spec CTRL-BUDGET-014
def test_pause_refuses_unapproved_operator(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    run_id = create_run_from_candidate(
        admission_key="cli-test-run-5", project_slug="stagehand", repo="rocketmark/stagehand",
        ticket_id="1", pinned_content_hash="h1", issue_author="carol",
    )
    live = LiveIssueState(actor_login="alice", actor_type=ActorType.HUMAN, content_hash="h1", label_present=True)
    authorize(run_id, _policy(), live)
    check_before_execution(run_id, live)

    result = CliRunner().invoke(cli, ["pause", run_id, "--operator", "mallory", "--reason", "x"])

    assert result.exit_code != 0
    assert get_run(run_id)["state"] == "EXECUTING"  # unchanged
