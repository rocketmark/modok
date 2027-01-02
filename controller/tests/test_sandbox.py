"""Tests for modok_controller.sandbox. Written before implementation
(Phase 5). macOS-specific tests (real sandbox-exec) are skipped on other
platforms -- CI runs them on macos-latest specifically, not skipped
there. No mocking of sandbox-exec/subprocess for the macOS-tagged tests:
these run the real thing."""

from __future__ import annotations

import platform

import pytest

from modok_controller.sandbox import SandboxPolicy, SandboxUnavailableError, run_sandboxed

_MACOS_ONLY = pytest.mark.skipif(
    platform.system() != "Darwin", reason="sandbox-exec is macOS-only (CTRL-SB-007)"
)


# @spec CTRL-SB-001
def test_env_allowlist_excludes_unlisted_secret(tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_SECRET_TOKEN", "super-secret-value")
    policy = SandboxPolicy(command=("env",), cwd=tmp_path, deny_network=False)

    result = run_sandboxed(policy)

    assert "super-secret-value" not in result.stdout_excerpt
    assert "FAKE_SECRET_TOKEN" not in result.stdout_excerpt


# @spec CTRL-SB-002
def test_timeout_returns_timeout_status_not_exception(tmp_path):
    policy = SandboxPolicy(
        command=("python3", "-c", "import time; time.sleep(5)"),
        cwd=tmp_path,
        timeout_seconds=0.5,
        deny_network=False,
    )

    result = run_sandboxed(policy)

    assert result.status == "timeout"


# @spec CTRL-SB-003
@_MACOS_ONLY
def test_cpu_limit_kills_busy_loop(tmp_path):
    policy = SandboxPolicy(
        command=("python3", "-c", "i = 0\nwhile True:\n    i += 1"),
        cwd=tmp_path,
        cpu_seconds=1,
        timeout_seconds=10,
        deny_network=False,
    )

    result = run_sandboxed(policy)

    assert result.status == "error"
    assert result.exit_code != 0


# @spec CTRL-SB-004
@_MACOS_ONLY
def test_network_denied_blocks_real_connection(tmp_path):
    script = "import socket; socket.create_connection(('8.8.8.8', 53), timeout=3)"
    policy = SandboxPolicy(command=("python3", "-c", script), cwd=tmp_path, deny_network=True)

    result = run_sandboxed(policy)

    assert result.status == "error"
    assert result.exit_code != 0


@_MACOS_ONLY
def test_network_succeeds_when_not_denied_baseline(tmp_path):
    """Baseline for CTRL-SB-004 -- confirms the denial above is actually
    caused by the sandbox, not an unrelated network issue on this machine."""
    script = "import socket; socket.create_connection(('8.8.8.8', 53), timeout=3); print('connected')"
    policy = SandboxPolicy(command=("python3", "-c", script), cwd=tmp_path, deny_network=False)

    result = run_sandboxed(policy)

    assert result.status == "ok"
    assert "connected" in result.stdout_excerpt


# @spec CTRL-SB-005
def test_output_truncated_and_redacted(tmp_path):
    script = "print('ghp_' + 'a'*40); print('x'*10000)"
    policy = SandboxPolicy(
        command=("python3", "-c", script), cwd=tmp_path, max_output_bytes=100, deny_network=False
    )

    result = run_sandboxed(policy)

    assert len(result.stdout_excerpt.encode("utf-8")) <= 100 + len("\n... [truncated]")
    assert "ghp_" not in result.stdout_excerpt or "<redacted:github-token>" in result.stdout_excerpt


# @spec CTRL-SB-006
@_MACOS_ONLY
def test_file_write_confined_to_cwd(tmp_path):
    outside = tmp_path.parent / f"outside-{tmp_path.name}"
    outside.mkdir(exist_ok=True)
    try:
        script = f"open('{outside / 'bad.txt'}', 'w').write('x')"
        policy = SandboxPolicy(command=("python3", "-c", script), cwd=tmp_path, deny_network=True)

        result = run_sandboxed(policy)

        assert result.status == "error"
        assert not (outside / "bad.txt").exists()
    finally:
        import shutil

        shutil.rmtree(outside, ignore_errors=True)


@_MACOS_ONLY
def test_file_write_inside_cwd_succeeds(tmp_path):
    script = f"open('{tmp_path / 'ok.txt'}', 'w').write('x')"
    policy = SandboxPolicy(command=("python3", "-c", script), cwd=tmp_path, deny_network=True)

    result = run_sandboxed(policy)

    assert result.status == "ok"
    assert (tmp_path / "ok.txt").read_text() == "x"


# @spec CTRL-SB-007
def test_raises_on_non_macos_platform(tmp_path, monkeypatch):
    monkeypatch.setattr("modok_controller.sandbox.platform.system", lambda: "Linux")
    policy = SandboxPolicy(command=("echo", "hi"), cwd=tmp_path)

    with pytest.raises(SandboxUnavailableError):
        run_sandboxed(policy)


# ---------------------------------------------------------------------------
# Approved command policy (capabilities/runners.py)
# ---------------------------------------------------------------------------


def test_unapproved_command_returns_error_without_subprocess(tmp_path):
    from modok_controller.capabilities.runners import run_approved_command

    result = run_approved_command("not-a-real-policy", tmp_path, approved_commands={})
    assert result.status == "error"
    assert "not an approved command" in result.error_message


@_MACOS_ONLY
def test_approved_command_actually_executes(tmp_path):
    from modok_controller.capabilities.runners import run_approved_command

    result = run_approved_command(
        "hello", tmp_path, approved_commands={"hello": ("python3", "-c", "print('hello')")}
    )
    assert result.status == "ok"
    assert "hello" in result.stdout_excerpt


# @spec M4F: --junitxml added purely additively to the existing approved
# pytest command, never substituting the statically-declared base.
@_MACOS_ONLY
def test_approved_command_extra_args_appends_without_replacing_base(tmp_path):
    from modok_controller.capabilities.runners import run_approved_command

    result = run_approved_command(
        "echo_args",
        tmp_path,
        approved_commands={"echo_args": ("python3", "-c", "import sys; print(sys.argv[1:])")},
        extra_args=("--extra-flag",),
    )
    assert result.status == "ok"
    assert "--extra-flag" in result.stdout_excerpt


def test_unapproved_command_with_extra_args_still_returns_error_without_subprocess(tmp_path):
    from modok_controller.capabilities.runners import run_approved_command

    result = run_approved_command(
        "not-a-real-policy", tmp_path, approved_commands={}, extra_args=("--whatever",)
    )
    assert result.status == "error"
    assert "not an approved command" in result.error_message


def test_register_into_registers_run_approved_command():
    from modok_controller.capabilities.runners import register_into
    from modok_controller.capability import CapabilityRegistry, SideEffect

    registry = CapabilityRegistry()
    register_into(registry)

    spec, fn = registry.get("run_approved_command")
    assert spec.side_effect == SideEffect.WORKTREE_WRITE
