"""Tests for modok_controller.modok_cli -- the subprocess boundary to the
diagnostic plane. Written before implementation (Phase 5)."""

from __future__ import annotations

import subprocess
from unittest.mock import patch

import pytest

from modok_controller.modok_cli import ModokCliError, call_modok_json


def _completed(returncode=0, stdout="", stderr=""):
    return subprocess.CompletedProcess(args=[], returncode=returncode, stdout=stdout, stderr=stderr)


# @spec CTRL-CLI-001
def test_returns_parsed_json_on_success():
    with patch(
        "modok_controller.modok_cli.subprocess.run",
        return_value=_completed(stdout='{"schema_version": 1, "project": "stagehand"}'),
    ):
        payload = call_modok_json(["recall", "--project", "stagehand"])

    assert payload == {"schema_version": 1, "project": "stagehand"}


# @spec CTRL-CLI-001
def test_does_not_append_json_flag_unconditionally():
    """Regression test: a prior version always appended --json, which broke
    `modok retrieve` (no such flag -- it always emits JSON unconditionally,
    per docs/llds/cli-json-contract.md). Callers must include --json
    themselves when their target subcommand needs it."""
    with patch(
        "modok_controller.modok_cli.subprocess.run",
        return_value=_completed(stdout='{"schema_version": 1}'),
    ) as mock_run:
        call_modok_json(["retrieve", "--project", "stagehand", "--ticket", "1"])

    called_command = mock_run.call_args[0][0]
    assert called_command == ["modok", "retrieve", "--project", "stagehand", "--ticket", "1"]
    assert "--json" not in called_command


# @spec CTRL-CLI-002
def test_nonzero_exit_raises_modok_cli_error():
    with patch(
        "modok_controller.modok_cli.subprocess.run",
        return_value=_completed(returncode=1, stderr="project not found"),
    ):
        with pytest.raises(ModokCliError, match="project not found"):
            call_modok_json(["recall", "--project", "unknown"])


# @spec CTRL-CLI-003
def test_malformed_json_raises_modok_cli_error():
    with patch(
        "modok_controller.modok_cli.subprocess.run",
        return_value=_completed(stdout="not json"),
    ):
        with pytest.raises(ModokCliError):
            call_modok_json(["recall", "--project", "stagehand"])


# @spec CTRL-CLI-004
def test_missing_schema_version_raises():
    with patch(
        "modok_controller.modok_cli.subprocess.run",
        return_value=_completed(stdout='{"project": "stagehand"}'),
    ):
        with pytest.raises(ModokCliError, match="schema_version"):
            call_modok_json(["recall", "--project", "stagehand"])


# @spec CTRL-CLI-004
def test_unsupported_schema_version_raises():
    with patch(
        "modok_controller.modok_cli.subprocess.run",
        return_value=_completed(stdout='{"schema_version": 2}'),
    ):
        with pytest.raises(ModokCliError, match="schema_version"):
            call_modok_json(["recall", "--project", "stagehand"])


# @spec CTRL-CLI-005
def test_timeout_raises_modok_cli_error():
    with patch(
        "modok_controller.modok_cli.subprocess.run",
        side_effect=subprocess.TimeoutExpired(cmd="modok", timeout=30),
    ):
        with pytest.raises(ModokCliError, match="timed out"):
            call_modok_json(["recall", "--project", "stagehand"], timeout=30)
