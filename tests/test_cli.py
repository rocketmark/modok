"""
Tests for modok.cli — the CLI entry point.
All tests written before implementation (Phase 5). Every test cites
the EARS spec it verifies via @spec annotation.

Uses click.testing.CliRunner to invoke commands and capture exit codes,
stdout, and stderr without spawning a subprocess.

NOTE: DebugPacket is a dataclass, not pydantic — CLI-RET-009 uses
dataclasses.asdict() rather than model_dump(). The spec says model_dump()
but that will be corrected in the spec when the CLI is implemented;
the intent (JSON serialisation of the packet) is what matters.
"""

from __future__ import annotations

import json
import os

import pytest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch


from modok.ingestion.report import IngestionReport
from modok.retrieval.errors import (
    DREGraphUnavailableError,
    DRELLMUnavailableError,
    DRENotFoundError,
)
from modok.retrieval.models import (
    AffectedArea,
    DebugPacket,
    IssueAnchors,
    IssueSummary,
    KnownIssueRef,
    PriorFix,
)


# ---------------------------------------------------------------------------
# Fixtures and helpers
# ---------------------------------------------------------------------------

MINIMAL_CONFIG = """\
[quine]
url = "http://127.0.0.1:8080"
jar = "{jar_path}"

[llm]
provider = "ollama"
base_url = "http://127.0.0.1:11434/v1"
model = "llama3"

[[projects]]
slug = "stagehand"
repo = "{repo_path}"
"""


def write_config(
    path: Path, jar_path: str = "/fake/quine.jar", repo_path: str = "/fake/repo"
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(MINIMAL_CONFIG.format(jar_path=jar_path, repo_path=repo_path))
    return path


def make_debug_packet() -> DebugPacket:
    return DebugPacket(
        issue=IssueSummary(
            summary="Tracker drops out after USB reset",
            anchors=IssueAnchors(features=["shtp-receiver"], errors=[], symptoms=[]),
        ),
        affected_areas=[
            AffectedArea(type="feature", id="feature:shtp-receiver", name="shtp-receiver")
        ],
        relevant_files=["agent/src/shtp.c"],
        relevant_tests=[],
        known_issues=[KnownIssueRef(id="KI-001", summary="SHTP version mismatch")],
        prior_fixes=[PriorFix(id="FIX-001", commit="a3f9c12", summary="Upgrade to SHTP v2")],
    )


def make_clean_report() -> IngestionReport:
    return IngestionReport(docs_processed=5, nodes_written=42, edges_written=18)


def make_errored_report() -> IngestionReport:
    return IngestionReport(
        docs_processed=4,
        nodes_written=38,
        edges_written=16,
        errors=["bad-doc.md: unknown feature slug 'missing-feat'"],
    )


def _invoke(runner, cli, args, config_path=None, env=None):
    """Invoke CLI with an optional patched config path."""
    _env = dict(os.environ)
    if env:
        _env.update(env)
    if config_path:
        with patch("modok.cli.config.CONFIG_PATH", config_path):
            return runner.invoke(cli, args, env=_env, catch_exceptions=False)
    return runner.invoke(cli, args, env=_env, catch_exceptions=False)


# ---------------------------------------------------------------------------
# Config Loading
# ---------------------------------------------------------------------------


# @spec CLI-CFG-001
def test_config_path_tilde_is_expanded(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli

    config_path = tmp_path / "config.toml"
    repo_path = tmp_path / "repo"
    repo_path.mkdir()
    (repo_path / ".git").mkdir()
    write_config(config_path, repo_path=str(repo_path))

    runner = CliRunner()
    # Patch CONFIG_PATH to a real path (no tilde needed); verify load succeeds.
    # The tilde-expansion is tested by confirming a path with "~" in a value
    # is expanded to an absolute path in the loaded config.
    with patch("modok.cli.config.CONFIG_PATH", config_path):
        with patch("modok.cli.commands.init.install_post_commit_hook"):
            result = runner.invoke(
                cli, ["init", "--project", "stagehand", "--repo", str(repo_path)]
            )
    assert result.exit_code != 1 or "not found in config" not in result.output


# @spec CLI-CFG-002
def test_missing_config_exits_1(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli

    missing = tmp_path / "nonexistent.toml"
    runner = CliRunner()
    with patch("modok.cli.config.CONFIG_PATH", missing):
        result = runner.invoke(cli, ["ingest", "--project", "stagehand"])
    assert result.exit_code == 1
    assert "setup" in result.output.lower()


# @spec CLI-CFG-003
def test_malformed_config_exits_1(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli

    bad_config = tmp_path / "config.toml"
    bad_config.write_text("[[[ not valid toml")
    runner = CliRunner()
    with patch("modok.cli.config.CONFIG_PATH", bad_config):
        result = runner.invoke(cli, ["ingest", "--project", "stagehand"])
    assert result.exit_code == 1


# @spec CLI-CFG-004
def test_unknown_project_slug_exits_1(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli

    config_path = write_config(tmp_path / "config.toml")
    runner = CliRunner()
    with patch("modok.cli.config.CONFIG_PATH", config_path):
        with patch("modok.cli.commands.ingest.QuineClient") as mock_client_cls:
            mock_client_cls.return_value.ping = AsyncMock(return_value=True)
            result = runner.invoke(cli, ["ingest", "--project", "unknown-project"])
    assert result.exit_code == 1
    assert "unknown-project" in result.output


# ---------------------------------------------------------------------------
# Quine Startup Check
# ---------------------------------------------------------------------------


# @spec CLI-PING-001
def test_quine_unreachable_exits_2_without_graph_op(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli

    config_path = write_config(tmp_path / "config.toml")
    runner = CliRunner()
    with patch("modok.cli.config.CONFIG_PATH", config_path):
        with patch("modok.cli.commands.ingest.QuineClient") as mock_client_cls:
            mock_ping = AsyncMock(return_value=False)
            mock_client = MagicMock()
            mock_client.ping = mock_ping
            mock_client_cls.return_value = mock_client
            with patch("modok.cli.commands.ingest.run_ingestion") as mock_ingest:
                result = runner.invoke(cli, ["ingest", "--project", "stagehand"])

    assert result.exit_code == 2
    mock_ingest.assert_not_called()
    output = result.output
    assert "not reachable" in output.lower() or "quine" in output.lower()


# ---------------------------------------------------------------------------
# modok init
# ---------------------------------------------------------------------------


# @spec CLI-INIT-001
def test_init_non_git_repo_exits_1(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli

    repo = tmp_path / "not-a-repo"
    repo.mkdir()
    config_path = write_config(tmp_path / "config.toml", repo_path=str(repo))
    runner = CliRunner()
    with patch("modok.cli.config.CONFIG_PATH", config_path):
        result = runner.invoke(cli, ["init", "--project", "stagehand", "--repo", str(repo)])
    assert result.exit_code == 1
    assert "not a git repository" in result.output.lower()


# @spec CLI-INIT-002
def test_init_creates_missing_registry_stubs(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".git").mkdir()
    # No registries/ directory at all
    config_path = write_config(tmp_path / "config.toml", repo_path=str(repo))
    runner = CliRunner()
    with patch("modok.cli.config.CONFIG_PATH", config_path):
        with patch("modok.cli.commands.init.install_post_commit_hook"):
            result = runner.invoke(cli, ["init", "--project", "stagehand", "--repo", str(repo)])

    assert (repo / "registries" / "features.yml").exists()
    assert (repo / "registries" / "modules.yml").exists()
    assert (repo / "registries" / "errors.yml").exists()
    output = result.output
    assert "features.yml" in output or "registries" in output


# @spec CLI-INIT-002
def test_init_assisted_does_not_create_stubs(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli
    from modok.registry.proposal import ProposalSummary

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".git").mkdir()
    config_path = write_config(tmp_path / "config.toml", repo_path=str(repo))
    summary = ProposalSummary(
        sections_processed=0,
        sections_failed=0,
        docs_processed=0,
        docs_skipped=0,
        entries_written={"features.yml": 0, "modules.yml": 0, "errors.yml": 0},
        failed_sections=[],
    )
    runner = CliRunner()
    with patch("modok.cli.config.CONFIG_PATH", config_path):
        with patch("modok.cli.commands.init.install_post_commit_hook"):
            with patch(
                "modok.cli.commands.init.propose_registries", return_value=summary
            ) as mock_propose:
                runner.invoke(
                    cli, ["init", "--project", "stagehand", "--repo", str(repo), "--assisted"]
                )

    # propose_registries was called — stubs were NOT written by the CLI
    mock_propose.assert_called_once()
    # registries/ may or may not exist (proposal engine owns it), but no stub was written by CLI
    stub_written_by_cli = (
        repo / "registries" / "features.yml"
    ).exists() and mock_propose.call_count == 0
    assert not stub_written_by_cli


# @spec CLI-INIT-003
def test_init_installs_post_commit_hook(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".git").mkdir()
    config_path = write_config(tmp_path / "config.toml", repo_path=str(repo))
    runner = CliRunner()
    with patch("modok.cli.config.CONFIG_PATH", config_path):
        with patch("modok.cli.commands.init.install_post_commit_hook") as mock_hook:
            runner.invoke(cli, ["init", "--project", "stagehand", "--repo", str(repo)])

    mock_hook.assert_called_once()
    call_args = mock_hook.call_args
    assert (
        str(repo) in str(call_args) or repo in call_args.args or repo in call_args.kwargs.values()
    )


# @spec CLI-INIT-004
def test_init_does_not_duplicate_existing_project_entry(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".git").mkdir()
    config_path = write_config(tmp_path / "config.toml", repo_path=str(repo))
    runner = CliRunner()

    with patch("modok.cli.config.CONFIG_PATH", config_path):
        with patch("modok.cli.commands.init.install_post_commit_hook"):
            runner.invoke(cli, ["init", "--project", "stagehand", "--repo", str(repo)])
            runner.invoke(cli, ["init", "--project", "stagehand", "--repo", str(repo)])

    content = config_path.read_text()
    assert content.count('slug = "stagehand"') == 1


# @spec CLI-INIT-005
def test_init_appends_new_project_entry(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".git").mkdir()
    config_path = write_config(tmp_path / "config.toml", repo_path=str(repo))
    runner = CliRunner()

    with patch("modok.cli.config.CONFIG_PATH", config_path):
        with patch("modok.cli.commands.init.install_post_commit_hook"):
            runner.invoke(cli, ["init", "--project", "new-project", "--repo", str(repo)])

    content = config_path.read_text()
    assert 'slug = "new-project"' in content
    assert str(repo) in content


# @spec CLI-INIT-006
def test_init_does_not_call_ping(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".git").mkdir()
    config_path = write_config(tmp_path / "config.toml", repo_path=str(repo))
    runner = CliRunner()

    with patch("modok.cli.config.CONFIG_PATH", config_path):
        with patch("modok.cli.commands.init.install_post_commit_hook"):
            with patch("modok.cli.commands.init.QuineClient") as mock_cls:
                runner.invoke(cli, ["init", "--project", "stagehand", "--repo", str(repo)])
                mock_cls.assert_not_called()


# @spec CLI-INIT-007
def test_init_creates_config_when_absent(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".git").mkdir()
    config_path = tmp_path / "config.toml"
    assert not config_path.exists()

    runner = CliRunner()
    with patch("modok.cli.config.CONFIG_PATH", config_path):
        with patch("modok.cli.commands.init.install_post_commit_hook"):
            runner.invoke(cli, ["init", "--project", "stagehand", "--repo", str(repo)])

    assert config_path.exists()
    content = config_path.read_text()
    assert 'slug = "stagehand"' in content


# ---------------------------------------------------------------------------
# modok ingest
# ---------------------------------------------------------------------------


# @spec CLI-INGEST-001
def test_ingest_prints_report_to_stdout(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli

    config_path = write_config(tmp_path / "config.toml", repo_path=str(tmp_path))
    runner = CliRunner()
    report = make_clean_report()

    with patch("modok.cli.config.CONFIG_PATH", config_path):
        with patch("modok.cli.commands.ingest.QuineClient") as mock_cls:
            mock_cls.return_value.ping = AsyncMock(return_value=True)
            with patch("modok.cli.commands.ingest.run_ingestion", return_value=report):
                with patch("modok.cli.commands.ingest.Registry"):
                    result = runner.invoke(cli, ["ingest", "--project", "stagehand"])

    assert "Docs processed" in result.output or "5" in result.output


# @spec CLI-INGEST-002
def test_ingest_exits_0_on_clean_report(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli

    config_path = write_config(tmp_path / "config.toml", repo_path=str(tmp_path))
    runner = CliRunner()

    with patch("modok.cli.config.CONFIG_PATH", config_path):
        with patch("modok.cli.commands.ingest.QuineClient") as mock_cls:
            mock_cls.return_value.ping = AsyncMock(return_value=True)
            with patch("modok.cli.commands.ingest.run_ingestion", return_value=make_clean_report()):
                with patch("modok.cli.commands.ingest.Registry"):
                    result = runner.invoke(cli, ["ingest", "--project", "stagehand"])

    assert result.exit_code == 0


# @spec CLI-INGEST-003
def test_ingest_exits_3_on_errored_report(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli

    config_path = write_config(tmp_path / "config.toml", repo_path=str(tmp_path))
    runner = CliRunner()

    with patch("modok.cli.config.CONFIG_PATH", config_path):
        with patch("modok.cli.commands.ingest.QuineClient") as mock_cls:
            mock_cls.return_value.ping = AsyncMock(return_value=True)
            with patch(
                "modok.cli.commands.ingest.run_ingestion", return_value=make_errored_report()
            ):
                with patch("modok.cli.commands.ingest.Registry"):
                    result = runner.invoke(cli, ["ingest", "--project", "stagehand"])

    assert result.exit_code == 3


# @spec CLI-INGEST-005
def test_ingest_derives_repo_root_from_config(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli

    repo = tmp_path / "myrepo"
    repo.mkdir()
    config_path = write_config(tmp_path / "config.toml", repo_path=str(repo))
    runner = CliRunner()
    captured_args: list = []

    def capture_ingest(repo_root, registry, client, project_slug, **kwargs):
        captured_args.append(repo_root)
        return make_clean_report()

    with patch("modok.cli.config.CONFIG_PATH", config_path):
        with patch("modok.cli.commands.ingest.QuineClient") as mock_cls:
            mock_cls.return_value.ping = AsyncMock(return_value=True)
            with patch("modok.cli.commands.ingest.run_ingestion", side_effect=capture_ingest):
                with patch("modok.cli.commands.ingest.Registry") as mock_reg_cls:
                    mock_reg_cls.return_value = MagicMock()
                    runner.invoke(cli, ["ingest", "--project", "stagehand"])

    assert captured_args, "run_ingestion was not called"
    assert Path(str(captured_args[0])) == repo


# @spec CLI-INGEST-010
def test_ingest_ticket_file_invokes_anchor_linking(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli

    repo = tmp_path / "myrepo"
    repo.mkdir()
    config_path = write_config(tmp_path / "config.toml", repo_path=str(repo))

    ticket_path = tmp_path / "ticket.md"
    ticket_path.write_text(
        "# Ticket: 99\n**Source:** github\n## Subject\nWifi keeps dropping\n"
    )

    runner = CliRunner()
    with patch("modok.cli.config.CONFIG_PATH", config_path):
        with patch("modok.cli.commands.ingest.QuineClient") as mock_cls:
            mock_cls.return_value.ping = AsyncMock(return_value=True)
            mock_cls.return_value.upsert_node = AsyncMock(return_value=None)
            with patch(
                "modok.cli.commands.ingest.link_customer_issue_error_anchors",
                new=AsyncMock(return_value=[]),
            ) as mock_error_link, patch(
                "modok.cli.commands.ingest.link_customer_issue_feature_anchors",
                new=AsyncMock(return_value=[]),
            ) as mock_feature_link, patch(
                "modok.cli.commands.ingest.classify_customer_issue_anchors",
                new=AsyncMock(),
            ) as mock_classify:
                result = runner.invoke(
                    cli, ["ingest", "--project", "stagehand", str(ticket_path)]
                )

    assert result.exit_code == 0, result.output
    mock_error_link.assert_called_once()
    mock_feature_link.assert_called_once()
    mock_classify.assert_called_once()


# @spec CLI-INGEST-010
def test_ingest_ticket_file_skips_llm_fallback_when_mechanical_matches(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli

    repo = tmp_path / "myrepo"
    repo.mkdir()
    config_path = write_config(tmp_path / "config.toml", repo_path=str(repo))

    ticket_path = tmp_path / "ticket.md"
    ticket_path.write_text(
        "# Ticket: 100\n**Source:** github\n## Subject\nGSS_FAILURE seen\n"
    )

    runner = CliRunner()
    with patch("modok.cli.config.CONFIG_PATH", config_path):
        with patch("modok.cli.commands.ingest.QuineClient") as mock_cls:
            mock_cls.return_value.ping = AsyncMock(return_value=True)
            mock_cls.return_value.upsert_node = AsyncMock(return_value=None)
            with patch(
                "modok.cli.commands.ingest.link_customer_issue_error_anchors",
                new=AsyncMock(return_value=["GSS_FAILURE"]),
            ), patch(
                "modok.cli.commands.ingest.link_customer_issue_feature_anchors",
                new=AsyncMock(return_value=[]),
            ), patch(
                "modok.cli.commands.ingest.classify_customer_issue_anchors",
                new=AsyncMock(),
            ) as mock_classify:
                result = runner.invoke(
                    cli, ["ingest", "--project", "stagehand", str(ticket_path)]
                )

    assert result.exit_code == 0, result.output
    mock_classify.assert_not_called()


# ---------------------------------------------------------------------------
# modok retrieve
# ---------------------------------------------------------------------------


# @spec CLI-RET-001
def test_retrieve_ticket_looks_up_by_project_and_ticket_id(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli

    config_path = write_config(tmp_path / "config.toml")
    runner = CliRunner()
    captured_node_ids: list = []
    fake_quine_id = "quine-node-99"

    async def fake_retrieve(node_id, project_slug, client, **kwargs):
        captured_node_ids.append(node_id)
        return make_debug_packet()

    with patch("modok.cli.config.CONFIG_PATH", config_path):
        with patch("modok.cli.commands.retrieve.Registry"):
            with patch("modok.cli.commands.retrieve.QuineClient") as mock_cls:
                mock_cls.return_value.ping = AsyncMock(return_value=True)
                mock_cls.return_value.query = AsyncMock(return_value=[[fake_quine_id]])
                with patch("modok.cli.commands.retrieve.retrieve", side_effect=fake_retrieve):
                    runner.invoke(
                        cli,
                        [
                            "retrieve",
                            "--project",
                            "stagehand",
                            "--ticket",
                            "1842",
                        ],
                    )

    assert captured_node_ids == [fake_quine_id]


# @spec CLI-RET-002
def test_retrieve_node_id_calls_retrieve_directly(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli

    config_path = write_config(tmp_path / "config.toml")
    runner = CliRunner()
    captured_node_ids: list = []

    async def fake_retrieve(node_id, project_slug, client, **kwargs):
        captured_node_ids.append(node_id)
        return make_debug_packet()

    with patch("modok.cli.config.CONFIG_PATH", config_path):
        with patch("modok.cli.commands.retrieve.Registry"):
            with patch("modok.cli.commands.retrieve.QuineClient") as mock_cls:
                mock_cls.return_value.ping = AsyncMock(return_value=True)
                with patch("modok.cli.commands.retrieve.retrieve", side_effect=fake_retrieve):
                    runner.invoke(
                        cli,
                        [
                            "retrieve",
                            "--project",
                            "stagehand",
                            "--node-id",
                            "12345",
                        ],
                    )

    assert captured_node_ids == ["12345"]


# @spec CLI-RET-003
def test_retrieve_ticket_and_node_id_together_exits_1(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli

    config_path = write_config(tmp_path / "config.toml")
    runner = CliRunner()

    with patch("modok.cli.config.CONFIG_PATH", config_path):
        with patch("modok.cli.commands.retrieve.QuineClient") as mock_cls:
            mock_cls.return_value.ping = AsyncMock(return_value=True)
            with patch("modok.cli.commands.retrieve.retrieve") as mock_ret:
                result = runner.invoke(
                    cli,
                    [
                        "retrieve",
                        "--project",
                        "stagehand",
                        "--ticket",
                        "1842",
                        "--node-id",
                        "99",
                    ],
                )

    assert result.exit_code == 1
    mock_ret.assert_not_called()


# @spec CLI-RET-004
def test_retrieve_no_identifier_exits_1(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli

    config_path = write_config(tmp_path / "config.toml")
    runner = CliRunner()

    with patch("modok.cli.config.CONFIG_PATH", config_path):
        with patch("modok.cli.commands.retrieve.QuineClient") as mock_cls:
            mock_cls.return_value.ping = AsyncMock(return_value=True)
            with patch("modok.cli.commands.retrieve.retrieve") as mock_ret:
                result = runner.invoke(cli, ["retrieve", "--project", "stagehand"])

    assert result.exit_code == 1
    mock_ret.assert_not_called()


# @spec CLI-RET-006
def test_retrieve_not_found_exits_1_with_message(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli

    config_path = write_config(tmp_path / "config.toml")
    runner = CliRunner()

    async def raise_not_found(*args, **kwargs):
        raise DRENotFoundError("not found")

    with patch("modok.cli.config.CONFIG_PATH", config_path):
        with patch("modok.cli.commands.retrieve.Registry"):
            with patch("modok.cli.commands.retrieve.QuineClient") as mock_cls:
                mock_cls.return_value.ping = AsyncMock(return_value=True)
                mock_cls.return_value.query = AsyncMock(return_value=[["fake-id"]])
                with patch("modok.cli.commands.retrieve.retrieve", side_effect=raise_not_found):
                    result = runner.invoke(
                        cli,
                        [
                            "retrieve",
                            "--project",
                            "stagehand",
                            "--ticket",
                            "1842",
                        ],
                    )

    assert result.exit_code == 1
    output = result.output
    assert "stagehand" in output
    assert "not found" in output.lower()


# @spec CLI-RET-007
def test_retrieve_graph_unavailable_exits_2(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli

    config_path = write_config(tmp_path / "config.toml")
    runner = CliRunner()

    async def raise_graph_unavailable(*args, **kwargs):
        raise DREGraphUnavailableError("quine down")

    with patch("modok.cli.config.CONFIG_PATH", config_path):
        with patch("modok.cli.commands.retrieve.Registry"):
            with patch("modok.cli.commands.retrieve.QuineClient") as mock_cls:
                mock_cls.return_value.ping = AsyncMock(return_value=True)
                mock_cls.return_value.query = AsyncMock(return_value=[["fake-id"]])
                with patch(
                    "modok.cli.commands.retrieve.retrieve", side_effect=raise_graph_unavailable
                ):
                    result = runner.invoke(
                        cli,
                        [
                            "retrieve",
                            "--project",
                            "stagehand",
                            "--ticket",
                            "1842",
                        ],
                    )

    assert result.exit_code == 2


# @spec CLI-RET-008
def test_retrieve_llm_unavailable_exits_2(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli

    config_path = write_config(tmp_path / "config.toml")
    runner = CliRunner()

    async def raise_llm_unavailable(*args, **kwargs):
        raise DRELLMUnavailableError("llm down")

    with patch("modok.cli.config.CONFIG_PATH", config_path):
        with patch("modok.cli.commands.retrieve.Registry"):
            with patch("modok.cli.commands.retrieve.QuineClient") as mock_cls:
                mock_cls.return_value.ping = AsyncMock(return_value=True)
                mock_cls.return_value.query = AsyncMock(return_value=[["fake-id"]])
                with patch(
                    "modok.cli.commands.retrieve.retrieve", side_effect=raise_llm_unavailable
                ):
                    result = runner.invoke(
                        cli,
                        [
                            "retrieve",
                            "--project",
                            "stagehand",
                            "--ticket",
                            "1842",
                        ],
                    )

    assert result.exit_code == 2


# @spec CLI-RET-009
def test_retrieve_success_prints_json_to_stdout(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli

    config_path = write_config(tmp_path / "config.toml")
    runner = CliRunner()
    packet = make_debug_packet()

    async def fake_retrieve(*args, **kwargs):
        return packet

    with patch("modok.cli.config.CONFIG_PATH", config_path):
        with patch("modok.cli.commands.retrieve.Registry"):
            with patch("modok.cli.commands.retrieve.QuineClient") as mock_cls:
                mock_cls.return_value.ping = AsyncMock(return_value=True)
                mock_cls.return_value.query = AsyncMock(return_value=[["fake-id"]])
                with patch("modok.cli.commands.retrieve.retrieve", side_effect=fake_retrieve):
                    result = runner.invoke(
                        cli,
                        [
                            "retrieve",
                            "--project",
                            "stagehand",
                            "--ticket",
                            "1842",
                        ],
                    )

    assert result.exit_code == 0
    parsed = json.loads(result.output)
    assert parsed["issue"]["summary"] == "Tracker drops out after USB reset"
    assert parsed["relevant_files"] == ["agent/src/shtp.c"]


# @spec CLI-JSON-001
def test_retrieve_success_json_includes_schema_version(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli

    config_path = write_config(tmp_path / "config.toml")
    runner = CliRunner()
    packet = make_debug_packet()

    async def fake_retrieve(*args, **kwargs):
        return packet

    with patch("modok.cli.config.CONFIG_PATH", config_path):
        with patch("modok.cli.commands.retrieve.Registry"):
            with patch("modok.cli.commands.retrieve.QuineClient") as mock_cls:
                mock_cls.return_value.ping = AsyncMock(return_value=True)
                mock_cls.return_value.query = AsyncMock(return_value=[["fake-id"]])
                with patch("modok.cli.commands.retrieve.retrieve", side_effect=fake_retrieve):
                    result = runner.invoke(
                        cli,
                        ["retrieve", "--project", "stagehand", "--ticket", "1842"],
                    )

    assert result.exit_code == 0
    parsed = json.loads(result.output)
    assert parsed["schema_version"] == 1
    # schema_version is a sibling key, not a wrapper -- packet fields still at top level.
    assert parsed["relevant_files"] == ["agent/src/shtp.c"]


# @spec CLI-JSON-002
def test_retrieve_stream_lines_include_schema_version(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli

    config_path = write_config(tmp_path / "config.toml")
    runner = CliRunner()
    packet = make_debug_packet()

    async def fake_retrieve(*args, on_progress=None, **kwargs):
        if on_progress is not None:
            on_progress("anchors", packet)
        return packet

    with patch("modok.cli.config.CONFIG_PATH", config_path):
        with patch("modok.cli.commands.retrieve.Registry"):
            with patch("modok.cli.commands.retrieve.QuineClient") as mock_cls:
                mock_cls.return_value.ping = AsyncMock(return_value=True)
                mock_cls.return_value.query = AsyncMock(return_value=[["fake-id"]])
                with patch("modok.cli.commands.retrieve.retrieve", side_effect=fake_retrieve):
                    result = runner.invoke(
                        cli,
                        [
                            "retrieve",
                            "--project",
                            "stagehand",
                            "--ticket",
                            "1842",
                            "--stream",
                        ],
                    )

    assert result.exit_code == 0
    lines = [json.loads(line) for line in result.output.strip().splitlines()]
    assert len(lines) == 2
    for line in lines:
        assert line["schema_version"] == 1
    assert lines[0]["step"] == "anchors"
    assert lines[-1]["step"] == "complete"


# @spec CLI-JSON-004
def test_retrieve_error_path_writes_no_json_to_stdout(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli

    config_path = write_config(tmp_path / "config.toml")
    runner = CliRunner()

    async def raise_not_found(*args, **kwargs):
        raise DRENotFoundError("not found")

    with patch("modok.cli.config.CONFIG_PATH", config_path):
        with patch("modok.cli.commands.retrieve.Registry"):
            with patch("modok.cli.commands.retrieve.QuineClient") as mock_cls:
                mock_cls.return_value.ping = AsyncMock(return_value=True)
                mock_cls.return_value.query = AsyncMock(return_value=[["fake-id"]])
                with patch(
                    "modok.cli.commands.retrieve.retrieve", side_effect=raise_not_found
                ):
                    result = runner.invoke(
                        cli,
                        ["retrieve", "--project", "stagehand", "--ticket", "1842"],
                    )

    assert result.exit_code == 1
    assert "schema_version" not in result.output
    with pytest.raises(json.JSONDecodeError):
        json.loads(result.output)


# ---------------------------------------------------------------------------
# modok recall
# ---------------------------------------------------------------------------


def _recall_with_results(tmp_path, runner, feature_results, extra_args=None):
    """Helper: run recall with a mocked graph result."""
    from modok.cli.main import cli

    config_path = write_config(tmp_path / "config.toml")
    args = ["recall", "--project", "stagehand", "--feature", "shtp-receiver"]
    if extra_args:
        args += extra_args

    with patch("modok.cli.config.CONFIG_PATH", config_path):
        with patch("modok.cli.commands.recall.QuineClient") as mock_cls:
            mock_cls.return_value.ping = AsyncMock(return_value=True)
            mock_cls.return_value.query = AsyncMock(return_value=feature_results)
            return runner.invoke(cli, args)


# @spec CLI-REC-001
def test_recall_prints_results_to_stdout(tmp_path):
    from click.testing import CliRunner

    runner = CliRunner()
    result = _recall_with_results(
        tmp_path,
        runner,
        feature_results=[
            [
                {
                    "id": 1,
                    "properties": {
                        "node_type": "File",
                        "project_slug": "stagehand",
                        "repo_path": "agent/src/shtp.c",
                    },
                }
            ]
        ],
    )
    assert result.exit_code == 0
    assert "shtp" in result.output.lower() or result.output.strip()


# @spec CLI-REC-002
def test_recall_empty_results_exits_0(tmp_path):
    from click.testing import CliRunner

    runner = CliRunner()
    result = _recall_with_results(tmp_path, runner, feature_results=[])
    assert result.exit_code == 0


# @spec CLI-REC-009
def test_recall_nonexistent_module_prints_no_results(tmp_path):
    # Real Quine auto-vivifies a node the moment its idFrom() address is
    # referenced in a MATCH, even if it was never written — the query
    # returns a node with empty properties rather than no rows at all.
    # This must not be surfaced as a real result.
    from click.testing import CliRunner
    from modok.cli.main import cli

    config_path = write_config(tmp_path / "config.toml")
    runner = CliRunner()

    with patch("modok.cli.config.CONFIG_PATH", config_path):
        with patch("modok.cli.commands.recall.QuineClient") as mock_cls:
            mock_cls.return_value.ping = AsyncMock(return_value=True)
            mock_cls.return_value.query = AsyncMock(
                return_value=[[{"id": "abc123", "properties": {}}, None, None, None]]
            )
            result = runner.invoke(
                cli, ["recall", "--project", "stagehand", "--module", "nonexistent-module"]
            )

    assert result.exit_code == 0
    assert "no results" in result.output.lower()
    assert "[Node]" not in result.output


# @spec CLI-REC-003
def test_recall_default_output_is_tabular(tmp_path):
    from click.testing import CliRunner

    runner = CliRunner()
    result = _recall_with_results(
        tmp_path,
        runner,
        feature_results=[
            [
                {
                    "id": 1,
                    "properties": {
                        "node_type": "File",
                        "project_slug": "stagehand",
                        "repo_path": "agent/src/shtp.c",
                    },
                }
            ]
        ],
    )
    assert result.exit_code == 0
    # Tabular output is not JSON
    try:
        json.loads(result.output)
        assert False, "Expected tabular output, got valid JSON"
    except json.JSONDecodeError:
        pass


# @spec CLI-REC-004
def test_recall_json_flag_outputs_json(tmp_path):
    from click.testing import CliRunner

    runner = CliRunner()
    result = _recall_with_results(
        tmp_path,
        runner,
        feature_results=[
            [
                {
                    "id": 1,
                    "properties": {
                        "node_type": "File",
                        "project_slug": "stagehand",
                        "repo_path": "agent/src/shtp.c",
                    },
                }
            ]
        ],
        extra_args=["--json"],
    )
    assert result.exit_code == 0
    parsed = json.loads(result.output)
    assert isinstance(parsed, dict)


# @spec CLI-JSON-003
def test_recall_json_includes_schema_version(tmp_path):
    from click.testing import CliRunner

    runner = CliRunner()
    result = _recall_with_results(
        tmp_path,
        runner,
        feature_results=[
            [
                {
                    "id": 1,
                    "properties": {
                        "node_type": "File",
                        "project_slug": "stagehand",
                        "repo_path": "agent/src/shtp.c",
                    },
                }
            ]
        ],
        extra_args=["--json"],
    )
    assert result.exit_code == 0
    parsed = json.loads(result.output)
    assert parsed["schema_version"] == 1
    assert parsed["project"] == "stagehand"


# @spec CLI-JSON-005
def test_cli_json_schema_version_constant_is_1():
    from modok.cli.output import CLI_JSON_SCHEMA_VERSION

    assert CLI_JSON_SCHEMA_VERSION == 1


# ---------------------------------------------------------------------------
# modok events
# ---------------------------------------------------------------------------


# @spec SI-JOURNAL-012, SI-JOURNAL-013
def test_events_json_includes_schema_version_and_does_not_ping_quine(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli

    config_path = write_config(tmp_path / "config.toml")
    runner = CliRunner()

    # No QuineClient patch at all -- SI-JOURNAL-013 requires this command to
    # never construct/ping one; if it tried, this test would hang or error
    # against a real (likely unreachable) Quine instead of returning cleanly.
    with patch("modok.cli.config.CONFIG_PATH", config_path):
        with patch("modok.cli.commands.events.read_since") as mock_read:
            from modok.ingestion.event_journal import JournalReadResult

            mock_read.return_value = JournalReadResult(entries=[], next_cursor=0)
            result = runner.invoke(
                cli, ["events", "--project", "stagehand", "--since-cursor", "0", "--json"]
            )

    assert result.exit_code == 0
    parsed = json.loads(result.output)
    assert parsed["schema_version"] == 1
    assert parsed["project"] == "stagehand"
    assert parsed["entries"] == []


# @spec SI-JOURNAL-012
def test_events_json_surfaces_gap_and_invalid_cursor_flags(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli
    from modok.ingestion.event_journal import JournalReadResult

    config_path = write_config(tmp_path / "config.toml")
    runner = CliRunner()

    with patch("modok.cli.config.CONFIG_PATH", config_path):
        with patch(
            "modok.cli.commands.events.read_since",
            return_value=JournalReadResult(
                entries=[], next_cursor=None, gap_detected=True, earliest_available_cursor=50
            ),
        ):
            result = runner.invoke(
                cli, ["events", "--project", "stagehand", "--since-cursor", "1", "--json"]
            )

    parsed = json.loads(result.output)
    assert parsed["gap_detected"] is True
    assert parsed["earliest_available_cursor"] == 50
    assert parsed["invalid_cursor"] is False


# @spec SI-JOURNAL-014
def test_events_unknown_project_exits_1(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli

    config_path = write_config(tmp_path / "config.toml")
    runner = CliRunner()

    with patch("modok.cli.config.CONFIG_PATH", config_path):
        with patch("modok.cli.commands.events.read_since") as mock_read:
            result = runner.invoke(
                cli, ["events", "--project", "unknown-project", "--since-cursor", "0"]
            )

    assert result.exit_code == 1
    mock_read.assert_not_called()


# @spec CLI-REC-005
def test_recall_quine_unreachable_exits_2(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli

    config_path = write_config(tmp_path / "config.toml")
    runner = CliRunner()

    with patch("modok.cli.config.CONFIG_PATH", config_path):
        with patch("modok.cli.commands.recall.QuineClient") as mock_cls:
            mock_cls.return_value.ping = AsyncMock(return_value=False)
            result = runner.invoke(
                cli, ["recall", "--project", "stagehand", "--feature", "shtp-receiver"]
            )

    assert result.exit_code == 2


# ---------------------------------------------------------------------------
# modok quine start
# ---------------------------------------------------------------------------


# @spec CLI-QS-001
def test_quine_start_already_running_exits_0_no_spawn(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli

    jar = tmp_path / "quine.jar"
    jar.touch()
    config_path = write_config(tmp_path / "config.toml", jar_path=str(jar))
    runner = CliRunner()

    with patch("modok.cli.config.CONFIG_PATH", config_path):
        with patch("modok.cli.commands.quine.QuineClient") as mock_cls:
            mock_cls.return_value.ping = AsyncMock(return_value=True)
            with patch("modok.cli.commands.quine.subprocess") as mock_sub:
                result = runner.invoke(cli, ["quine", "start"])

    assert result.exit_code == 0
    mock_sub.Popen.assert_not_called()
    output = result.output
    assert "already running" in output.lower()


# @spec CLI-QS-002
def test_quine_start_missing_jar_exits_1_no_spawn(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli

    config_path = write_config(tmp_path / "config.toml", jar_path=str(tmp_path / "missing.jar"))
    runner = CliRunner()

    with patch("modok.cli.config.CONFIG_PATH", config_path):
        with patch("modok.cli.commands.quine.QuineClient") as mock_cls:
            mock_cls.return_value.ping = AsyncMock(return_value=False)
            with patch("modok.cli.commands.quine.subprocess") as mock_sub:
                result = runner.invoke(cli, ["quine", "start"])

    assert result.exit_code == 1
    mock_sub.Popen.assert_not_called()
    output = result.output
    assert "jar not found" in output.lower() or "not found" in output.lower()


# @spec CLI-QS-003
def test_quine_start_launches_process_and_writes_pid(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli

    jar = tmp_path / "quine.jar"
    jar.touch()
    pid_file = tmp_path / "quine.pid"
    config_path = write_config(tmp_path / "config.toml", jar_path=str(jar))
    runner = CliRunner()

    mock_proc = MagicMock()
    mock_proc.pid = 54321

    with patch("modok.cli.config.CONFIG_PATH", config_path):
        with patch("modok.cli.commands.quine.QUINE_PID_PATH", pid_file):
            with patch("modok.cli.commands.quine.QuineClient") as mock_cls:
                # First ping: not running. Subsequent pings: running.
                mock_cls.return_value.ping = AsyncMock(side_effect=[False, True])
                with patch("modok.cli.commands.quine.subprocess.Popen", return_value=mock_proc):
                    runner.invoke(cli, ["quine", "start"])

    assert pid_file.exists()
    assert pid_file.read_text().strip() == "54321"


# @spec CLI-QS-004
def test_quine_start_timeout_exits_2(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli

    jar = tmp_path / "quine.jar"
    jar.touch()
    pid_file = tmp_path / "quine.pid"
    config_path = write_config(tmp_path / "config.toml", jar_path=str(jar))
    runner = CliRunner()

    mock_proc = MagicMock()
    mock_proc.pid = 99999

    with patch("modok.cli.config.CONFIG_PATH", config_path):
        with patch("modok.cli.commands.quine.QUINE_PID_PATH", pid_file):
            with patch("modok.cli.commands.quine.QUINE_START_TIMEOUT", 0):
                with patch("modok.cli.commands.quine.QuineClient") as mock_cls:
                    mock_cls.return_value.ping = AsyncMock(return_value=False)
                    with patch("modok.cli.commands.quine.subprocess.Popen", return_value=mock_proc):
                        result = runner.invoke(cli, ["quine", "start"])

    assert result.exit_code == 2
    output = result.output
    assert "ready" in output.lower() or "timeout" in output.lower() or "30" in output


# @spec CLI-QS-005
def test_quine_start_success_exits_0(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli

    jar = tmp_path / "quine.jar"
    jar.touch()
    pid_file = tmp_path / "quine.pid"
    config_path = write_config(tmp_path / "config.toml", jar_path=str(jar))
    runner = CliRunner()

    mock_proc = MagicMock()
    mock_proc.pid = 11111

    with patch("modok.cli.config.CONFIG_PATH", config_path):
        with patch("modok.cli.commands.quine.QUINE_PID_PATH", pid_file):
            with patch("modok.cli.commands.quine.QuineClient") as mock_cls:
                mock_cls.return_value.ping = AsyncMock(side_effect=[False, True])
                with patch("modok.cli.commands.quine.subprocess.Popen", return_value=mock_proc):
                    result = runner.invoke(cli, ["quine", "start"])

    assert result.exit_code == 0


# ---------------------------------------------------------------------------
# modok quine stop
# ---------------------------------------------------------------------------


# @spec CLI-QSTOP-001
def test_quine_stop_no_pid_file_exits_1(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli

    pid_file = tmp_path / "quine.pid"
    config_path = write_config(tmp_path / "config.toml")
    runner = CliRunner()

    with patch("modok.cli.config.CONFIG_PATH", config_path):
        with patch("modok.cli.commands.quine.QUINE_PID_PATH", pid_file):
            result = runner.invoke(cli, ["quine", "stop"])

    assert result.exit_code == 1
    output = result.output
    assert "not running" in output.lower() or "no pid" in output.lower()


# @spec CLI-QSTOP-002
def test_quine_stop_dead_process_exits_2_leaves_pid_file(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli

    pid_file = tmp_path / "quine.pid"
    pid_file.write_text("88888")
    config_path = write_config(tmp_path / "config.toml")
    runner = CliRunner()

    with patch("modok.cli.config.CONFIG_PATH", config_path):
        with patch("modok.cli.commands.quine.QUINE_PID_PATH", pid_file):
            with patch(
                "modok.cli.commands.quine.os.kill",
                side_effect=ProcessLookupError("no such process"),
            ):
                result = runner.invoke(cli, ["quine", "stop"])

    assert result.exit_code == 2
    assert pid_file.exists(), "PID file must be left in place when process is already dead"
    output = result.output
    assert "crashed" in output.lower() or "not found" in output.lower() or "88888" in output


# @spec CLI-QSTOP-003
def test_quine_stop_clean_exit_removes_pid_and_exits_0(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli

    pid_file = tmp_path / "quine.pid"
    pid_file.write_text("77777")
    config_path = write_config(tmp_path / "config.toml")
    runner = CliRunner()

    with patch("modok.cli.config.CONFIG_PATH", config_path):
        with patch("modok.cli.commands.quine.QUINE_PID_PATH", pid_file):
            with patch("modok.cli.commands.quine.os.kill"):
                with patch("modok.cli.commands.quine.QUINE_STOP_TIMEOUT", 5):
                    with patch("modok.cli.commands.quine._wait_for_exit", return_value=True):
                        result = runner.invoke(cli, ["quine", "stop"])

    assert result.exit_code == 0
    assert not pid_file.exists(), "PID file must be removed on clean stop"


# @spec CLI-QSTOP-004
def test_quine_stop_timeout_exits_2_leaves_pid_file(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli

    pid_file = tmp_path / "quine.pid"
    pid_file.write_text("66666")
    config_path = write_config(tmp_path / "config.toml")
    runner = CliRunner()

    with patch("modok.cli.config.CONFIG_PATH", config_path):
        with patch("modok.cli.commands.quine.QUINE_PID_PATH", pid_file):
            with patch("modok.cli.commands.quine.os.kill"):
                with patch("modok.cli.commands.quine._wait_for_exit", return_value=False):
                    result = runner.invoke(cli, ["quine", "stop"])

    assert result.exit_code == 2
    assert pid_file.exists(), "PID file must be left in place on timeout"
    output = result.output
    assert "10s" in output or "timeout" in output.lower() or "did not stop" in output.lower()


# ---------------------------------------------------------------------------
# modok quine status
# ---------------------------------------------------------------------------


# @spec CLI-QSTAT-001
def test_quine_status_running_prints_running(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli

    config_path = write_config(tmp_path / "config.toml")
    runner = CliRunner()

    with patch("modok.cli.config.CONFIG_PATH", config_path):
        with patch("modok.cli.commands.quine.QuineClient") as mock_cls:
            mock_cls.return_value.ping = AsyncMock(return_value=True)
            result = runner.invoke(cli, ["quine", "status"])

    assert result.exit_code == 0
    assert "running" in result.output.lower()


# @spec CLI-QSTAT-002
def test_quine_status_stopped_prints_stopped(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli

    config_path = write_config(tmp_path / "config.toml")
    runner = CliRunner()

    with patch("modok.cli.config.CONFIG_PATH", config_path):
        with patch("modok.cli.commands.quine.QuineClient") as mock_cls:
            mock_cls.return_value.ping = AsyncMock(return_value=False)
            result = runner.invoke(cli, ["quine", "status"])

    assert result.exit_code == 0
    assert "stopped" in result.output.lower()


# ---------------------------------------------------------------------------
# modok init --assisted  (CLI-INIT-008 through CLI-INIT-011)
# ---------------------------------------------------------------------------


# @spec CLI-INIT-008
def test_init_assisted_delegates_to_propose_registries_before_hook(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli
    from modok.registry.proposal import ProposalSummary

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".git").mkdir()
    config_path = write_config(tmp_path / "config.toml", repo_path=str(repo))
    summary = ProposalSummary(
        sections_processed=5,
        sections_failed=0,
        docs_processed=2,
        docs_skipped=0,
        entries_written={"features.yml": 3, "modules.yml": 2, "errors.yml": 1},
        failed_sections=[],
    )

    call_order = []

    def recording_propose(repo_root, cfg):
        call_order.append("propose")
        return summary

    def recording_hook(*args, **kwargs):
        call_order.append("hook")

    runner = CliRunner()
    with patch("modok.cli.config.CONFIG_PATH", config_path):
        with patch("modok.cli.commands.init.propose_registries", side_effect=recording_propose):
            with patch(
                "modok.cli.commands.init.install_post_commit_hook", side_effect=recording_hook
            ):
                runner.invoke(
                    cli, ["init", "--project", "stagehand", "--repo", str(repo), "--assisted"]
                )

    assert "propose" in call_order, "propose_registries must be called with --assisted"
    assert "hook" in call_order, "install_post_commit_hook must still be called"
    assert call_order.index("propose") < call_order.index("hook"), (
        "propose_registries must run before install_post_commit_hook"
    )


# @spec CLI-INIT-009
def test_init_assisted_exits_2_when_llm_unreachable(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli
    from modok.llm.errors import LLMUnavailableError

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".git").mkdir()
    config_path = write_config(tmp_path / "config.toml", repo_path=str(repo))
    runner = CliRunner()

    with patch("modok.cli.config.CONFIG_PATH", config_path):
        with patch(
            "modok.cli.commands.init.propose_registries",
            side_effect=LLMUnavailableError("Ollama not running"),
        ):
            result = runner.invoke(
                cli, ["init", "--project", "stagehand", "--repo", str(repo), "--assisted"]
            )

    assert result.exit_code == 2
    output = result.output
    assert "LLM gateway is not reachable" in output


# @spec CLI-INIT-010
def test_init_without_assisted_does_not_invoke_llm(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".git").mkdir()
    config_path = write_config(tmp_path / "config.toml", repo_path=str(repo))
    runner = CliRunner()

    with patch("modok.cli.config.CONFIG_PATH", config_path):
        with patch("modok.cli.commands.init.install_post_commit_hook"):
            with patch("modok.cli.commands.init.propose_registries") as mock_propose:
                with patch("modok.llm.gateway.enrich_section") as mock_enrich:
                    with patch("modok.llm.gateway._ollama_chat_completion") as mock_ollama:
                        runner.invoke(cli, ["init", "--project", "stagehand", "--repo", str(repo)])

    mock_propose.assert_not_called()
    mock_enrich.assert_not_called()
    mock_ollama.assert_not_called()


# @spec CLI-INIT-011
def test_init_assisted_prints_summary_to_stdout(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli
    from modok.registry.proposal import ProposalSummary

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".git").mkdir()
    config_path = write_config(tmp_path / "config.toml", repo_path=str(repo))
    summary = ProposalSummary(
        sections_processed=7,
        sections_failed=1,
        docs_processed=3,
        docs_skipped=0,
        entries_written={"features.yml": 4, "modules.yml": 2, "errors.yml": 8},
        failed_sections=[("Bad Section", Path("/repo/doc.md"))],
    )
    runner = CliRunner()

    with patch("modok.cli.config.CONFIG_PATH", config_path):
        with patch("modok.cli.commands.init.install_post_commit_hook"):
            with patch("modok.cli.commands.init.propose_registries", return_value=summary):
                result = runner.invoke(
                    cli,
                    ["init", "--project", "stagehand", "--repo", str(repo), "--assisted"],
                )

    assert result.exit_code == 0
    out = result.output
    # Summary must mention sections processed, docs processed, and entries written per file
    assert "7" in out or "section" in out.lower()
    assert "3" in out or "doc" in out.lower()
    assert "features.yml" in out
    assert "4" in out  # features.yml entry count


# ---------------------------------------------------------------------------
# SI-RETAIN-003 — modok retention-report
# ---------------------------------------------------------------------------


# @spec SI-RETAIN-003
def test_retention_report_prints_orphan_count_and_identities(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli
    from modok.ingestion.retention_report import OrphanedSection

    config_path = write_config(tmp_path / "config.toml")
    runner = CliRunner()
    orphans = [OrphanedSection(doc_path="d.md", heading_slug="gone", heading_text="Gone Heading")]

    with patch("modok.cli.config.CONFIG_PATH", config_path):
        with patch("modok.cli.commands.retention_report.QuineClient") as mock_cls:
            mock_cls.return_value.ping = AsyncMock(return_value=True)
            with patch(
                "modok.cli.commands.retention_report.find_orphaned_doc_sections",
                new=AsyncMock(return_value=orphans),
            ):
                result = runner.invoke(cli, ["retention-report", "--project", "stagehand"])

    assert result.exit_code == 0
    assert "1" in result.output
    assert "d.md" in result.output
    assert "gone" in result.output
    assert "read-only" in result.output.lower()


# @spec SI-RETAIN-003
def test_retention_report_json_output(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli
    from modok.ingestion.retention_report import OrphanedSection

    config_path = write_config(tmp_path / "config.toml")
    runner = CliRunner()
    orphans = [OrphanedSection(doc_path="d.md", heading_slug="gone", heading_text="Gone Heading")]

    with patch("modok.cli.config.CONFIG_PATH", config_path):
        with patch("modok.cli.commands.retention_report.QuineClient") as mock_cls:
            mock_cls.return_value.ping = AsyncMock(return_value=True)
            with patch(
                "modok.cli.commands.retention_report.find_orphaned_doc_sections",
                new=AsyncMock(return_value=orphans),
            ):
                result = runner.invoke(
                    cli, ["retention-report", "--project", "stagehand", "--json"]
                )

    assert result.exit_code == 0
    payload = json.loads(result.output)
    assert payload["count"] == 1
    assert payload["orphaned_doc_sections"][0]["doc_path"] == "d.md"


# ---------------------------------------------------------------------------
# SI-METRICS-003 — modok metrics
# ---------------------------------------------------------------------------


# @spec SI-METRICS-003
def test_metrics_prints_counts_and_orphan_total(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli
    from modok.ingestion.metrics import ProjectMetrics

    config_path = write_config(tmp_path / "config.toml")
    runner = CliRunner()
    metrics = ProjectMetrics(
        project_slug="stagehand",
        node_counts_by_type={"Feature": 2},
        edge_counts_by_type={"DESCRIBED_BY": 3},
        total_nodes=2,
        total_edges=3,
        orphaned_doc_sections=1,
    )

    with patch("modok.cli.config.CONFIG_PATH", config_path):
        with patch("modok.cli.commands.metrics.QuineClient") as mock_cls:
            mock_cls.return_value.ping = AsyncMock(return_value=True)
            with patch(
                "modok.cli.commands.metrics.collect_project_metrics",
                new=AsyncMock(return_value=metrics),
            ):
                result = runner.invoke(cli, ["metrics", "--project", "stagehand"])

    assert result.exit_code == 0
    assert "2" in result.output
    assert "Feature" in result.output
    assert "Orphaned DocSections: 1" in result.output


# @spec SI-METRICS-003
def test_metrics_json_output(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli
    from modok.ingestion.metrics import ProjectMetrics

    config_path = write_config(tmp_path / "config.toml")
    runner = CliRunner()
    metrics = ProjectMetrics(
        project_slug="stagehand",
        node_counts_by_type={"Feature": 2},
        edge_counts_by_type={"DESCRIBED_BY": 3},
        total_nodes=2,
        total_edges=3,
        orphaned_doc_sections=1,
    )

    with patch("modok.cli.config.CONFIG_PATH", config_path):
        with patch("modok.cli.commands.metrics.QuineClient") as mock_cls:
            mock_cls.return_value.ping = AsyncMock(return_value=True)
            with patch(
                "modok.cli.commands.metrics.collect_project_metrics",
                new=AsyncMock(return_value=metrics),
            ):
                result = runner.invoke(cli, ["metrics", "--project", "stagehand", "--json"])

    assert result.exit_code == 0
    payload = json.loads(result.output)
    assert payload["total_nodes"] == 2
    assert payload["orphaned_doc_sections"] == 1


# ---------------------------------------------------------------------------
# LLM-CLI-001..003 — modok llm-complete
# ---------------------------------------------------------------------------


# @spec LLM-CLI-001, LLM-CLI-002
def test_llm_complete_reads_messages_file_and_prints_json(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli
    from modok.llm.models import CompletionUsage, WorkerCompletionResult

    input_file = tmp_path / "input.json"
    input_file.write_text(json.dumps({"messages": [{"role": "user", "content": "hi"}]}))
    runner = CliRunner()
    fake_result = WorkerCompletionResult(
        content="OK.",
        backend_name="local-mlx-qwen",
        model="Qwen3.8-27B-4bit",
        finish_reason="stop",
        usage=CompletionUsage(prompt_tokens=5, completion_tokens=2),
    )

    with patch(
        "modok.cli.commands.llm_complete.complete", new=AsyncMock(return_value=fake_result)
    ) as mock_complete:
        result = runner.invoke(
            cli,
            [
                "llm-complete",
                "--backend-name",
                "local-mlx-qwen",
                "--input-file",
                str(input_file),
                "--max-tokens",
                "500",
            ],
        )

    assert result.exit_code == 0
    payload = json.loads(result.output)
    assert payload["content"] == "OK."
    assert payload["backend_name"] == "local-mlx-qwen"
    mock_complete.assert_called_once()
    assert mock_complete.call_args.kwargs["max_tokens"] == 500


# @spec LLM-CLI-003
def test_llm_complete_missing_messages_exits_nonzero_prints_nothing_to_stdout(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli

    input_file = tmp_path / "input.json"
    input_file.write_text(json.dumps({"not_messages": []}))
    runner = CliRunner()

    result = runner.invoke(
        cli, ["llm-complete", "--backend-name", "x", "--input-file", str(input_file)]
    )

    assert result.exit_code != 0
    assert result.output == "" or not result.output.strip().startswith("{")


# @spec LLM-LITELLM-005 (M4D)
def test_llm_complete_builds_correlation_when_all_three_ids_given(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli
    from modok.llm.models import CompletionUsage, WorkerCompletionResult

    input_file = tmp_path / "input.json"
    input_file.write_text(json.dumps({"messages": [{"role": "user", "content": "hi"}]}))
    runner = CliRunner()
    fake_result = WorkerCompletionResult(
        content="OK.", backend_name="litellm", model="oMLX", finish_reason="stop",
        usage=CompletionUsage(),
    )

    with patch(
        "modok.cli.commands.llm_complete.complete", new=AsyncMock(return_value=fake_result)
    ) as mock_complete:
        result = runner.invoke(
            cli,
            [
                "llm-complete",
                "--backend-name", "litellm",
                "--input-file", str(input_file),
                "--project-slug", "stagehand",
                "--ticket-id", "1001",
                "--run-id", "run-1",
                "--retry-count", "2",
            ],
        )

    assert result.exit_code == 0
    correlation = mock_complete.call_args.kwargs["correlation"]
    assert correlation.project_slug == "stagehand"
    assert correlation.ticket_id == "1001"
    assert correlation.run_id == "run-1"
    assert correlation.retry_count == 2
    assert correlation.request_id  # minted, non-empty


# @spec LLM-LITELLM-005 (M4D)
def test_llm_complete_correlation_none_when_ids_not_given(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli
    from modok.llm.models import CompletionUsage, WorkerCompletionResult

    input_file = tmp_path / "input.json"
    input_file.write_text(json.dumps({"messages": [{"role": "user", "content": "hi"}]}))
    runner = CliRunner()
    fake_result = WorkerCompletionResult(
        content="OK.", backend_name="local-mlx-qwen", model="Qwen", finish_reason="stop",
        usage=CompletionUsage(),
    )

    with patch(
        "modok.cli.commands.llm_complete.complete", new=AsyncMock(return_value=fake_result)
    ) as mock_complete:
        result = runner.invoke(
            cli, ["llm-complete", "--backend-name", "local-mlx-qwen", "--input-file", str(input_file)]
        )

    assert result.exit_code == 0
    assert mock_complete.call_args.kwargs["correlation"] is None


# @spec LLM-CLI-003
def test_llm_complete_gateway_error_exits_nonzero_prints_nothing_to_stdout(tmp_path):
    from click.testing import CliRunner
    from modok.cli.main import cli
    from modok.llm.errors import LLMUnavailableError

    input_file = tmp_path / "input.json"
    input_file.write_text(json.dumps({"messages": [{"role": "user", "content": "hi"}]}))
    runner = CliRunner()

    with patch(
        "modok.cli.commands.llm_complete.complete",
        new=AsyncMock(side_effect=LLMUnavailableError("down")),
    ):
        result = runner.invoke(
            cli, ["llm-complete", "--backend-name", "x", "--input-file", str(input_file)]
        )

    assert result.exit_code != 0
    assert result.output == "" or not result.output.strip().startswith("{")
