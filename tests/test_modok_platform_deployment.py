"""Tests for ops/modok-platform/ (M4D) -- the unified installer/lifecycle
package. Shells out to the real bash scripts with fake external tools on
PATH (brew/pipx/pg_isready/openssl/...) so these run fast and without any
real service. Each test cites the EARS spec it verifies.

See docs/specs/modok-platform-deployment.md.
"""

from __future__ import annotations

import hashlib
import os
import stat
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
OPS_DIR = REPO_ROOT / "ops" / "modok-platform"
INSTALLER = OPS_DIR / "modok-platform"


def _make_fake_bin(tmp_path: Path, scripts: dict[str, str]) -> Path:
    """Writes fake executables into tmp_path/fakebin and returns the dir,
    to be prepended to PATH ahead of the real tools."""
    fakebin = tmp_path / "fakebin"
    fakebin.mkdir()
    for name, body in scripts.items():
        script = fakebin / name
        script.write_text(f"#!/usr/bin/env bash\n{body}\n")
        script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return fakebin


def _env_everything_absent(tmp_path: Path) -> dict:
    """PATH with no brew/pipx/omlx present at all -- every component
    discovers as absent except what we fake present below."""
    fakebin = _make_fake_bin(
        tmp_path,
        {
            "curl": "exit 1",  # nothing answers any health endpoint
            "pg_isready": "exit 1",
            "pgrep": "exit 1",
            # Isolate from whatever pipx/litellm this real host actually has
            # installed (e.g. after a real modok-platform install was run
            # here) -- tests must not depend on the running machine's state.
            "pipx": "exit 1",
        },
    )
    env = dict(os.environ)
    env["PATH"] = f"{fakebin}:{env.get('PATH', '')}"
    env["MODOK_HOME"] = str(tmp_path / "dot-modok")
    env.pop("HOMEBREW_PREFIX", None)
    return env


def _run(args: list[str], env: dict, cwd: Path | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        [str(INSTALLER), *args], env=env, cwd=cwd, capture_output=True, text=True, timeout=30
    )


# ---------------------------------------------------------------------------
# Discovery before action
# ---------------------------------------------------------------------------


# @spec DEPLOY-PLATFORM-001
def test_discover_all_reports_six_components(tmp_path):
    env = _env_everything_absent(tmp_path)
    result = subprocess.run(
        ["bash", "-c", f"source {OPS_DIR / 'lib' / 'discover.sh'} && discover_all {REPO_ROOT}"],
        env=env,
        capture_output=True,
        text=True,
    )
    lines = [l for l in result.stdout.splitlines() if l.strip()]
    names = {l.split()[0] for l in lines}
    assert names == {"modok", "controller", "quine", "omlx", "postgres", "litellm"}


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


# @spec DEPLOY-PLATFORM-006
def test_discover_postgres_absent_when_brew_formula_missing(tmp_path):
    fakebin = _make_fake_bin(tmp_path, {"brew": "exit 1"})
    env = dict(os.environ)
    env["PATH"] = f"{fakebin}:{env.get('PATH', '')}"
    env["MODOK_HOME"] = str(tmp_path / "dot-modok")
    result = subprocess.run(
        ["bash", "-c", f"source {OPS_DIR / 'lib' / 'discover.sh'} && discover_postgres"],
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.stdout.strip() == "absent n/a"


# @spec DEPLOY-PLATFORM-006
def test_discover_postgres_classified_external_without_modok_marker(tmp_path):
    fakebin = _make_fake_bin(
        tmp_path, {"brew": "echo 'postgresql@17 17.12'", "pg_isready": "exit 0"}
    )
    env = dict(os.environ)
    env["PATH"] = f"{fakebin}:{env.get('PATH', '')}"
    env["MODOK_HOME"] = str(tmp_path / "dot-modok")
    result = subprocess.run(
        ["bash", "-c", f"source {OPS_DIR / 'lib' / 'discover.sh'} && discover_postgres"],
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.stdout.strip() == "healthy external"


# @spec DEPLOY-PLATFORM-011
def test_discover_litellm_version_mismatch_treated_as_absent(tmp_path):
    fakebin = _make_fake_bin(
        tmp_path,
        {
            "pipx": "if [[ \"$1 $2\" == 'list --short' ]]; then echo 'litellm 1.112.7'; fi",
            "curl": "exit 1",
        },
    )
    env = dict(os.environ)
    env["PATH"] = f"{fakebin}:{env.get('PATH', '')}"
    env["MODOK_HOME"] = str(tmp_path / "dot-modok")
    result = subprocess.run(
        ["bash", "-c", f"source {OPS_DIR / 'lib' / 'discover.sh'} && discover_litellm"],
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.stdout.strip() == "absent modok-managed"


# ---------------------------------------------------------------------------
# Config lint (DEPLOY-PLATFORM-010)
# ---------------------------------------------------------------------------


def _lint(tmp_path: Path, body: str) -> subprocess.CompletedProcess:
    cfg = tmp_path / "config.yaml"
    cfg.write_text(body)
    return subprocess.run(
        ["bash", "-c", f"source {OPS_DIR / 'lib' / 'litellm_config.sh'} && lint_litellm_config {cfg}"],
        capture_output=True,
        text=True,
    )


# @spec DEPLOY-PLATFORM-010
def test_lint_rejects_config_with_fallbacks_block(tmp_path):
    result = _lint(
        tmp_path,
        "model_list:\n  - model_name: a\nfallbacks:\n  - a: [b]\ngeneral_settings:\n  turn_off_message_logging: true\n",
    )
    assert result.returncode != 0
    assert "fallbacks" in result.stderr


# @spec DEPLOY-PLATFORM-010
def test_lint_rejects_duplicated_model_name(tmp_path):
    result = _lint(
        tmp_path,
        "model_list:\n  - model_name: a\n  - model_name: a\ngeneral_settings:\n  turn_off_message_logging: true\n",
    )
    assert result.returncode != 0
    assert "reuses model_name" in result.stderr


# @spec DEPLOY-PLATFORM-010 (docs/adr/0012: logging off by default)
def test_lint_rejects_missing_turn_off_message_logging(tmp_path):
    result = _lint(tmp_path, "model_list:\n  - model_name: a\ngeneral_settings:\n  foo: bar\n")
    assert result.returncode != 0
    assert "turn_off_message_logging" in result.stderr


# @spec DEPLOY-PLATFORM-010
def test_lint_accepts_clean_rendered_config(tmp_path):
    result = _lint(
        tmp_path,
        "model_list:\n  - model_name: oMLX\ngeneral_settings:\n  turn_off_message_logging: true\n",
    )
    assert result.returncode == 0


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
def test_stop_plan_reports_external_would_not_stop(tmp_path):
    fakebin = _make_fake_bin(
        tmp_path,
        {
            "brew": "echo 'postgresql@17 17.12'",
            "pg_isready": "exit 0",
            "curl": "exit 1",
            "pgrep": "exit 1",
        },
    )
    env = dict(os.environ)
    env["PATH"] = f"{fakebin}:{env.get('PATH', '')}"
    env["MODOK_HOME"] = str(tmp_path / "dot-modok")

    result = _run(["stop", "--plan"], env)

    assert result.returncode == 0
    assert "externally-managed -- would NOT stop" in result.stdout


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


# @spec DEPLOY-PLATFORM-006 (start is the asymmetric exception -- not withheld)
def test_start_is_permitted_for_stopped_externally_managed_postgres(tmp_path):
    marker = tmp_path / "started"
    fakebin = _make_fake_bin(
        tmp_path,
        {
            "brew": (
                f"if [[ \"$1\" == 'services' && \"$2\" == 'start' ]]; then touch {marker}; "
                "elif [[ \"$1\" == 'list' ]]; then echo 'postgresql@17 17.12'; fi"
            ),
            "pg_isready": "exit 1",
            "curl": "exit 1",
            "pgrep": "exit 1",
            "pipx": "exit 1",  # isolate from whatever pipx/litellm this real host actually has
        },
    )
    env = dict(os.environ)
    env["PATH"] = f"{fakebin}:{env.get('PATH', '')}"
    env["MODOK_HOME"] = str(tmp_path / "dot-modok")

    result = _run(["start"], env)

    assert result.returncode == 0
    assert marker.exists()  # brew services start WAS called despite external ownership


# @spec DEPLOY-PLATFORM-001 (regression: step log directory must exist before first write)
def test_install_real_run_does_not_fail_on_fresh_modok_home(tmp_path):
    fakebin = _make_fake_bin(
        tmp_path,
        {
            "brew": "if [[ \"$1\" == 'install' ]]; then exit 0; elif [[ \"$1\" == 'services' ]]; then exit 0; else exit 1; fi",
            "pg_isready": "exit 1",
            "pgrep": "exit 1",
            "curl": "exit 1",
            "pipx": "exit 0",
            "createuser": "exit 0",
            "createdb": "exit 0",
        },
    )
    env = dict(os.environ)
    env["PATH"] = f"{fakebin}:{env.get('PATH', '')}"
    env["MODOK_HOME"] = str(tmp_path / "dot-modok")

    result = _run(["install"], env)

    assert result.returncode == 0, result.stderr
    assert (Path(env["MODOK_HOME"]) / "litellm" / "master.key").exists()
    assert (Path(env["MODOK_HOME"]) / "litellm" / "config.yaml").exists()


# @spec DEPLOY-PLATFORM-016 (regression: start must have a plist to load)
def test_install_renders_launchd_plist_so_start_has_something_to_load(tmp_path, monkeypatch):
    fakebin = _make_fake_bin(
        tmp_path,
        {
            "brew": "exit 0",
            "pg_isready": "exit 1",
            "pgrep": "exit 1",
            "curl": "exit 1",
            "pipx": "exit 0",
            "createuser": "exit 0",
            "createdb": "exit 0",
        },
    )
    env = dict(os.environ)
    env["PATH"] = f"{fakebin}:{env.get('PATH', '')}"
    env["MODOK_HOME"] = str(tmp_path / "dot-modok")
    fake_home = tmp_path / "fake-home"
    fake_home.mkdir()
    env["HOME"] = str(fake_home)

    result = _run(["install"], env)

    assert result.returncode == 0, result.stderr
    plist = fake_home / "Library" / "LaunchAgents" / "io.modok.litellm.plist"
    assert plist.exists()
    text = plist.read_text()
    assert "io.modok.litellm" in text
    # Real finding (M4D laptop verification): launchd gives a minimal PATH,
    # breaking LiteLLM's own internal calls to its venv's prisma-client-py
    # console script unless the venv's bin dir is explicitly on PATH here.
    assert "<key>PATH</key>" in text
    # Real finding: launchd agents don't inherit HOME/USER the way an
    # interactive shell does, and Prisma's query-engine binary lookup is
    # HOME-relative -- an already-generated client "disappears" without it.
    assert "<key>HOME</key>" in text
    assert str(fake_home) in text


# @spec DEPLOY-PLATFORM-016 (regression: resolve the pipx shim, not its symlink's own dir)
def test_render_plist_resolves_pipx_shim_to_real_venv_bin(tmp_path):
    # Real pipx layout: ~/.local/bin/litellm is a symlink into the venv's
    # own bin/ dir, which is where sibling console scripts (prisma-client-py)
    # actually live -- using the shim's own directory was a real bug found
    # on the laptop verification run.
    real_venv_bin = tmp_path / "venvs" / "litellm" / "bin"
    real_venv_bin.mkdir(parents=True)
    (real_venv_bin / "litellm").write_text("#!/usr/bin/env bash\necho fake\n")
    (real_venv_bin / "litellm").chmod(0o755)
    shim_dir = tmp_path / "local-bin"
    shim_dir.mkdir()
    (shim_dir / "litellm").symlink_to(real_venv_bin / "litellm")

    fakebin = _make_fake_bin(tmp_path, {})
    env = dict(os.environ)
    env["PATH"] = f"{shim_dir}:{fakebin}:{env.get('PATH', '')}"
    env["MODOK_HOME"] = str(tmp_path / "dot-modok")
    env["HOME"] = str(tmp_path / "fake-home")
    (tmp_path / "fake-home").mkdir()

    result = subprocess.run(
        ["bash", "-c", f"source {OPS_DIR / 'lib' / 'litellm_config.sh'} && render_litellm_plist"],
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    plist_path = Path(result.stdout.strip())
    text = plist_path.read_text()
    assert str(real_venv_bin) in text
    assert str(shim_dir) not in text


# ---------------------------------------------------------------------------
# health
# ---------------------------------------------------------------------------


# @spec DEPLOY-PLATFORM-007
def test_health_reports_ownership_for_every_component(tmp_path):
    env = _env_everything_absent(tmp_path)
    result = _run(["health"], env)
    assert result.returncode == 0
    for name in ("modok", "controller", "quine", "omlx", "postgres", "litellm"):
        assert name in result.stdout
