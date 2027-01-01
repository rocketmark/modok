"""Tests for ops/modok-platform/ (M4D; reworked for Bifrost in M4D-R) --
the unified installer/lifecycle package. Shells out to the real bash
scripts with fake external tools on PATH (curl/shasum/pgrep/launchctl/...)
so these run fast and without any real service.

M4D-R replaces LiteLLM+PostgreSQL+Docker with Bifrost's native binary +
embedded SQLite -- "docker"/"brew"/"pg_isready"/"createdb" are no longer
platform dependencies at all (not faked-absent, simply irrelevant). See
docs/adr/0014-bifrost-native-gateway-supersedes-litellm.md and
docs/specs/modok-platform-deployment.md.

See docs/specs/modok-platform-deployment.md.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
OPS_DIR = REPO_ROOT / "ops" / "modok-platform"
INSTALLER = OPS_DIR / "modok-platform"

# Must match lib/discover.sh's/lib/bifrost.sh's hardcoded pin exactly --
# tests fake `shasum` to return this (or a deliberately different value)
# rather than overriding the pin itself, the same way the old LiteLLM tests
# faked `docker inspect` to return a matching/mismatching image@digest
# string instead of overriding a pinned-digest constant.
BIFROST_PINNED_CHECKSUM = "de5102d48a5f93a8afd044dd4126e24287833c042cdaaef984d949ef4036d2d0"

# bifrost.sh's platform check calls `uname -s`/`uname -m` directly (not
# Python's sys.platform) -- these tests must run correctly in CI on Linux
# runners too (this repo's "Test" workflow is ubuntu-latest), so ensure_
# bifrost_binary's own tests fake `uname` to report darwin/arm64 rather
# than inheriting the CI runner's real, irrelevant platform. A real CI
# failure found and fixed during M4D-R: these tests passed locally on this
# macOS dev laptop and failed on the very first push to ubuntu-latest.
FAKE_UNAME_DARWIN_ARM64 = "case \"$1\" in -s) echo Darwin ;; -m) echo arm64 ;; esac"


def _make_fake_bin(tmp_path: Path, scripts: dict[str, str]) -> Path:
    """Writes fake executables into tmp_path/fakebin and returns the dir,
    to be prepended to PATH ahead of the real tools."""
    fakebin = tmp_path / "fakebin"
    fakebin.mkdir(exist_ok=True)
    for name, body in scripts.items():
        script = fakebin / name
        script.write_text(f"#!/usr/bin/env bash\n{body}\n")
        script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return fakebin


def _env_everything_absent(tmp_path: Path) -> dict:
    """PATH with no omlx/bifrost binary present at all -- every component
    discovers as absent except what we fake present below."""
    fakebin = _make_fake_bin(
        tmp_path,
        {
            "curl": "exit 1",  # nothing answers any health endpoint
            "pgrep": "exit 1",
            "launchctl": "exit 0",
        },
    )
    env = dict(os.environ)
    env["PATH"] = f"{fakebin}:{env.get('PATH', '')}"
    env["MODOK_HOME"] = str(tmp_path / "dot-modok")
    env["MODOK_BIFROST_PLIST_PATH"] = str(tmp_path / "fake-launchagents" / "io.modok.bifrost.plist")
    return env


def _run(args: list[str], env: dict, cwd: Path | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        [str(INSTALLER), *args], env=env, cwd=cwd, capture_output=True, text=True, timeout=30
    )


# ---------------------------------------------------------------------------
# Discovery before action
# ---------------------------------------------------------------------------


# @spec DEPLOY-PLATFORM-001
def test_discover_all_reports_five_components(tmp_path):
    """M4D-R: five components, not six -- PostgreSQL and Docker are no
    longer platform dependencies."""
    env = _env_everything_absent(tmp_path)
    result = subprocess.run(
        ["bash", "-c", f"source {OPS_DIR / 'lib' / 'discover.sh'} && discover_all {REPO_ROOT}"],
        env=env,
        capture_output=True,
        text=True,
    )
    lines = [l for l in result.stdout.splitlines() if l.strip()]
    names = {l.split()[0] for l in lines}
    assert names == {"modok", "controller", "quine", "omlx", "bifrost"}


# @spec DEPLOY-PLATFORM-001, DEPLOY-PLATFORM-002
def test_discover_quine_absent_when_no_jar(tmp_path):
    env = _env_everything_absent(tmp_path)
    result = subprocess.run(
        ["bash", "-c", f"source {OPS_DIR / 'lib' / 'discover.sh'} && discover_quine"],
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.stdout.strip() == "absent modok-managed"


# @spec DEPLOY-PLATFORM-001
def test_discover_quine_stopped_when_jar_present_but_nothing_answers(tmp_path):
    env = _env_everything_absent(tmp_path)
    modok_home = Path(env["MODOK_HOME"])
    modok_home.mkdir(parents=True)
    (modok_home / "quine.jar").write_bytes(b"fake-jar-bytes")
    result = subprocess.run(
        ["bash", "-c", f"source {OPS_DIR / 'lib' / 'discover.sh'} && discover_quine"],
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.stdout.strip() == "stopped modok-managed"


# ---------------------------------------------------------------------------
# Bifrost discovery (M4D-R)
# ---------------------------------------------------------------------------


def _discover_bifrost(tmp_path: Path, extra_scripts: dict[str, str] | None = None) -> str:
    fakebin = _make_fake_bin(tmp_path, {**{"curl": "exit 1", "pgrep": "exit 1"}, **(extra_scripts or {})})
    env = dict(os.environ)
    env["PATH"] = f"{fakebin}:{env.get('PATH', '')}"
    env["MODOK_HOME"] = str(tmp_path / "dot-modok")
    result = subprocess.run(
        ["bash", "-c", f"source {OPS_DIR / 'lib' / 'discover.sh'} && discover_bifrost"],
        env=env,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


# @spec DEPLOY-PLATFORM-001
def test_discover_bifrost_absent_when_binary_missing(tmp_path):
    assert _discover_bifrost(tmp_path) == "absent modok-managed"


# @spec DEPLOY-PLATFORM-011 (checksum mismatch treated as absent, same principle M4D applied to litellm's image tag)
def test_discover_bifrost_checksum_mismatch_treated_as_absent(tmp_path):
    modok_home = tmp_path / "dot-modok"
    bifrost_dir = modok_home / "bifrost"
    bifrost_dir.mkdir(parents=True)
    binary = bifrost_dir / "bifrost-http"
    binary.write_bytes(b"not the real binary")
    binary.chmod(binary.stat().st_mode | stat.S_IEXEC)
    result = _discover_bifrost(
        tmp_path, {"shasum": "echo 'deadbeef00000000000000000000000000000000000000000000000000000000  x'"}
    )
    assert result == "absent modok-managed"


# @spec DEPLOY-PLATFORM-001
def test_discover_bifrost_stopped_when_checksum_ok_but_nothing_answers(tmp_path):
    modok_home = tmp_path / "dot-modok"
    bifrost_dir = modok_home / "bifrost"
    bifrost_dir.mkdir(parents=True)
    binary = bifrost_dir / "bifrost-http"
    binary.write_bytes(b"pretend-binary")
    binary.chmod(binary.stat().st_mode | stat.S_IEXEC)
    result = _discover_bifrost(
        tmp_path, {"shasum": f"echo '{BIFROST_PINNED_CHECKSUM}  x'", "pgrep": "exit 1"}
    )
    assert result == "stopped modok-managed"


# @spec DEPLOY-PLATFORM-001
def test_discover_bifrost_healthy_when_checksum_ok_process_running_and_port_answers(tmp_path):
    modok_home = tmp_path / "dot-modok"
    bifrost_dir = modok_home / "bifrost"
    bifrost_dir.mkdir(parents=True)
    binary = bifrost_dir / "bifrost-http"
    binary.write_bytes(b"pretend-binary")
    binary.chmod(binary.stat().st_mode | stat.S_IEXEC)
    result = _discover_bifrost(
        tmp_path, {"shasum": f"echo '{BIFROST_PINNED_CHECKSUM}  x'", "pgrep": "exit 0", "curl": "exit 0"}
    )
    assert result == "healthy modok-managed"


# ---------------------------------------------------------------------------
# Binary download + checksum verification (supersedes config lint -- there
# is no YAML config to lint any more; the equivalent safety property is
# "never run an unverified binary", checked here instead)
# ---------------------------------------------------------------------------


# @spec DEPLOY-PLATFORM-010 (supersedes the litellm fallbacks/duplicate-model_name lint)
def test_ensure_bifrost_binary_refuses_mismatched_checksum(tmp_path):
    modok_home = tmp_path / "dot-modok"
    fakebin = _make_fake_bin(
        tmp_path,
        {
            "curl": "touch \"${3}\"",  # `-fsSL -o <path> <url>`: $3 is the target path
            "shasum": "echo 'deadbeef00000000000000000000000000000000000000000000000000000000  x'",
            "uname": FAKE_UNAME_DARWIN_ARM64,
        },
    )
    env = dict(os.environ)
    env["PATH"] = f"{fakebin}:{env.get('PATH', '')}"
    env["MODOK_HOME"] = str(modok_home)
    result = subprocess.run(
        ["bash", "-c", f"source {OPS_DIR / 'lib' / 'bifrost.sh'} && ensure_bifrost_binary"],
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    assert "checksum" in result.stderr
    assert not (modok_home / "bifrost" / "bifrost-http").exists()


# @spec DEPLOY-PLATFORM-001
def test_ensure_bifrost_binary_installs_on_matching_checksum(tmp_path):
    modok_home = tmp_path / "dot-modok"
    fakebin = _make_fake_bin(
        tmp_path,
        {
            "curl": "touch \"${3}\"",
            "shasum": f"echo '{BIFROST_PINNED_CHECKSUM}  x'",
            "uname": FAKE_UNAME_DARWIN_ARM64,
        },
    )
    env = dict(os.environ)
    env["PATH"] = f"{fakebin}:{env.get('PATH', '')}"
    env["MODOK_HOME"] = str(modok_home)
    result = subprocess.run(
        ["bash", "-c", f"source {OPS_DIR / 'lib' / 'bifrost.sh'} && ensure_bifrost_binary"],
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    binary = modok_home / "bifrost" / "bifrost-http"
    assert binary.exists()
    assert os.access(binary, os.X_OK)


# @spec DEPLOY-PLATFORM-001
def test_ensure_bifrost_binary_skips_download_when_already_correct(tmp_path):
    modok_home = tmp_path / "dot-modok"
    bifrost_dir = modok_home / "bifrost"
    bifrost_dir.mkdir(parents=True)
    binary = bifrost_dir / "bifrost-http"
    binary.write_bytes(b"already-here")
    binary.chmod(binary.stat().st_mode | stat.S_IEXEC)

    downloaded_marker = tmp_path / "downloaded"
    fakebin = _make_fake_bin(
        tmp_path,
        {
            "curl": f"touch {downloaded_marker}",
            "shasum": f"echo '{BIFROST_PINNED_CHECKSUM}  x'",
            "uname": FAKE_UNAME_DARWIN_ARM64,
        },
    )
    env = dict(os.environ)
    env["PATH"] = f"{fakebin}:{env.get('PATH', '')}"
    env["MODOK_HOME"] = str(modok_home)
    result = subprocess.run(
        ["bash", "-c", f"source {OPS_DIR / 'lib' / 'bifrost.sh'} && ensure_bifrost_binary"],
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert not downloaded_marker.exists()


# ---------------------------------------------------------------------------
# Dry run (--plan) makes no changes
# ---------------------------------------------------------------------------


# @spec DEPLOY-PLATFORM-005
def test_install_plan_makes_no_filesystem_changes(tmp_path):
    env = _env_everything_absent(tmp_path)
    modok_home = Path(env["MODOK_HOME"])
    before = set(modok_home.rglob("*")) if modok_home.exists() else set()

    result = _run(["install", "--plan"], env)

    assert result.returncode == 0
    assert "would install" in result.stdout
    after = set(modok_home.rglob("*")) if modok_home.exists() else set()
    assert before == after


# @spec DEPLOY-PLATFORM-005
def test_stop_plan_reports_modok_managed_bifrost_would_stop_when_healthy(tmp_path):
    env = _env_everything_absent(tmp_path)
    modok_home_dir = Path(env["MODOK_HOME"]) / "bifrost"
    modok_home_dir.mkdir(parents=True)
    binary = modok_home_dir / "bifrost-http"
    binary.write_bytes(b"pretend-binary")
    binary.chmod(binary.stat().st_mode | stat.S_IEXEC)
    fakebin = _make_fake_bin(
        tmp_path,
        {"shasum": f"echo '{BIFROST_PINNED_CHECKSUM}  x'", "pgrep": "exit 0", "curl": "exit 0"},
    )
    env["PATH"] = f"{fakebin}:{env['PATH']}"

    result = _run(["stop", "--plan"], env)

    assert result.returncode == 0
    assert "bifrost: MODOK-managed and running -- would stop" in result.stdout


# ---------------------------------------------------------------------------
# Non-destructive to pre-existing Quine/oMLX state
# ---------------------------------------------------------------------------


# @spec DEPLOY-PLATFORM-013
def test_install_plan_never_touches_pre_existing_quine_jar(tmp_path):
    env = _env_everything_absent(tmp_path)
    modok_home = Path(env["MODOK_HOME"])
    modok_home.mkdir(parents=True)
    jar = modok_home / "quine.jar"
    jar.write_bytes(b"pre-existing-real-quine-bytes")
    before_hash = hashlib.sha256(jar.read_bytes()).hexdigest()

    result = _run(["install", "--plan"], env)
    assert result.returncode == 0

    after_hash = hashlib.sha256(jar.read_bytes()).hexdigest()
    assert before_hash == after_hash


# @spec DEPLOY-PLATFORM-001 (regression: step log directory must exist before first write)
def test_install_real_run_does_not_fail_on_fresh_modok_home(tmp_path):
    env = _env_everything_absent(tmp_path)
    fakebin = _make_fake_bin(
        tmp_path,
        {
            "curl": "touch \"${3}\"",
            "shasum": f"echo '{BIFROST_PINNED_CHECKSUM}  x'",
            "uname": FAKE_UNAME_DARWIN_ARM64,
        },
    )
    env["PATH"] = f"{fakebin}:{env['PATH']}"

    result = _run(["install"], env)

    assert result.returncode == 0, result.stderr
    assert (Path(env["MODOK_HOME"]) / "bifrost" / "bifrost-http").exists()
    assert (Path(env["MODOK_HOME"]) / "bifrost" / "setup.token").exists()
    assert Path(env["MODOK_BIFROST_PLIST_PATH"]).exists()


# @spec DEPLOY-PLATFORM-001 (regression: macOS's bundled /bin/bash 3.2 can't parse this script at all)
def test_installer_reexecs_under_capable_bash_when_invoked_with_old_bash(tmp_path):
    # Simulate /bin/bash (3.2) being the only bash found via a direct
    # invocation -- `bash modok-platform ...` with that specific old
    # interpreter -- and confirm the script re-execs itself under a
    # capable one (found by absolute path, not PATH) rather than failing
    # with a bash-3.2 parse error partway through.
    env = _env_everything_absent(tmp_path)
    result = subprocess.run(
        ["/bin/bash", str(INSTALLER), "health"], env=env, capture_output=True, text=True, timeout=30
    )
    assert result.returncode == 0, result.stderr
    assert "unexpected EOF" not in result.stderr
    assert "bifrost" in result.stdout


# ---------------------------------------------------------------------------
# health
# ---------------------------------------------------------------------------


# @spec DEPLOY-PLATFORM-007
def test_health_reports_ownership_for_every_component(tmp_path):
    env = _env_everything_absent(tmp_path)
    result = _run(["health"], env)
    assert result.returncode == 0
    for name in ("modok", "controller", "quine", "omlx", "bifrost"):
        assert name in result.stdout


# @spec DEPLOY-PLATFORM-007 (CTRL-PROP-018: a healthy process is explicitly not proof of working budget enforcement)
def test_health_notes_budget_check_is_separate_from_process_health(tmp_path):
    env = _env_everything_absent(tmp_path)
    result = _run(["health"], env)
    assert result.returncode == 0
    assert "NOT itself proof budget enforcement works" in result.stdout
