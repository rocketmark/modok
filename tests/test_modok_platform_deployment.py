"""Tests for ops/modok-platform/ (M4D) -- the unified installer/lifecycle
package. Shells out to the real bash scripts with fake external tools on
PATH (brew/docker/pg_isready/openssl/...) so these run fast and without any
real service. Each test cites the EARS spec it verifies.

LiteLLM runs containerized (ADR-0013) -- "docker" is faked the same way
brew/pg_isready/curl are, never assumed absent just because it isn't
explicitly stubbed in a given test (this real host may have a real Docker
daemon running).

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
    """PATH with no brew/docker/omlx present at all -- every component
    discovers as absent except what we fake present below."""
    fakebin = _make_fake_bin(
        tmp_path,
        {
            "curl": "exit 1",  # nothing answers any health endpoint
            "pg_isready": "exit 1",
            "pgrep": "exit 1",
            # Isolate from whatever docker/litellm this real host actually
            # has running (e.g. after a real modok-platform install was
            # run here) -- tests must not depend on the running machine's
            # state.
            "docker": "exit 1",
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


_CORE_TOOLS = (
    "bash", "curl", "grep", "sed", "awk", "cat", "mkdir", "chmod", "date",
    "mktemp", "dirname", "basename", "id", "readlink", "python3", "tail",
)


def _minimal_real_path(tmp_path: Path) -> Path:
    """A PATH containing only symlinks to a handpicked set of real tools
    this script needs -- never a whole real directory. Directory-based
    exclusion (e.g. "just use /bin:/usr/bin, that's never where Homebrew
    puts things") is not portable: on Ubuntu CI runners `docker` lives at
    /usr/bin/docker (apt-installed), so excluding Homebrew's dirs doesn't
    exclude it there -- a real failure this found on GitHub Actions after
    passing locally on macOS. Symlinking exactly the tools needed, by
    name, is the only way to guarantee something NOT in that list (docker,
    brew, pg_isready, pgrep) is never resolvable regardless of platform."""
    minimal = tmp_path / "minimal-path"
    minimal.mkdir(exist_ok=True)
    for tool in _CORE_TOOLS:
        real = shutil.which(tool)
        if real and not (minimal / tool).exists():
            (minimal / tool).symlink_to(real)
    return minimal


def _env_no_docker_anywhere_on_path(tmp_path: Path) -> dict:
    """discover_docker treats a present-but-failing `docker` as "stopped",
    not "absent" -- genuinely exercising "absent" requires no `docker`
    executable findable via PATH at all."""
    minimal = _minimal_real_path(tmp_path)
    env = dict(os.environ)
    env["PATH"] = str(minimal)
    env["MODOK_HOME"] = str(tmp_path / "dot-modok")
    return env


# @spec DEPLOY-PLATFORM-001 (ADR-0013: litellm's own dependency, not a litellm state)
def test_discover_litellm_absent_when_docker_not_installed(tmp_path):
    env = _env_no_docker_anywhere_on_path(tmp_path)
    result = subprocess.run(
        ["bash", "-c", f"source {OPS_DIR / 'lib' / 'discover.sh'} && discover_litellm"],
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.stdout.strip() == "absent modok-managed"


# @spec DEPLOY-PLATFORM-011
def test_discover_litellm_absent_when_container_missing(tmp_path):
    fakebin = _make_fake_bin(
        tmp_path,
        {"docker": "if [[ \"$1\" == 'info' ]]; then exit 0; else exit 1; fi"},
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


# @spec DEPLOY-PLATFORM-011
def test_discover_litellm_image_tag_mismatch_treated_as_absent(tmp_path):
    fakebin = _make_fake_bin(
        tmp_path,
        {
            "docker": (
                "if [[ \"$1\" == 'info' ]]; then exit 0; "
                "elif [[ \"$1 $2\" == 'inspect -f' && \"$3\" == *Config.Image* ]]; then "
                "echo 'ghcr.io/berriai/litellm-database:v1.112.7'; "  # wrong/old tag
                "else exit 1; fi"
            ),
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
# Config rendering reaches the host, not the container, for oMLX/Postgres
# ---------------------------------------------------------------------------


# @spec DEPLOY-PLATFORM-001 (ADR-0013: containerized LiteLLM needs host.docker.internal, not 127.0.0.1)
def test_render_config_uses_host_docker_internal_when_asked(tmp_path):
    out = tmp_path / "config.yaml"
    result = subprocess.run(
        [
            "bash", "-c",
            f"source {OPS_DIR / 'lib' / 'litellm_config.sh'} && render_litellm_config "
            f"{out} http://host.docker.internal:10240/v1 Qwen3.8-27B-4bit mk123 "
            f"postgresql://u:p@host.docker.internal:5432/db",
        ],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    text = out.read_text()
    assert "host.docker.internal" in text
    assert "127.0.0.1" not in text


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
            "docker": "exit 1",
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
            "docker": "exit 1",  # isolate from whatever docker this real host actually has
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
            "docker": "exit 1",  # Docker unavailable: credentials/config still provisioned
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
    assert "Docker is not installed/running" in result.stdout


# @spec DEPLOY-PLATFORM-001 (ADR-0013: pulls the pinned image when docker is healthy)
def test_install_pulls_pinned_image_when_docker_is_healthy(tmp_path):
    pulled = tmp_path / "pulled"
    fakebin = _make_fake_bin(
        tmp_path,
        {
            "brew": "if [[ \"$1\" == 'install' ]]; then exit 0; elif [[ \"$1\" == 'services' ]]; then exit 0; else exit 1; fi",
            "pg_isready": "exit 1",
            "pgrep": "exit 1",
            "curl": "exit 1",
            "createuser": "exit 0",
            "createdb": "exit 0",
            "docker": (
                "if [[ \"$1\" == 'info' ]]; then exit 0; "
                f"elif [[ \"$1\" == 'pull' ]]; then touch {pulled}; "
                "elif [[ \"$1 $2\" == 'inspect -f' ]]; then exit 1; "
                "else exit 1; fi"
            ),
        },
    )
    env = dict(os.environ)
    env["PATH"] = f"{fakebin}:{env.get('PATH', '')}"
    env["MODOK_HOME"] = str(tmp_path / "dot-modok")

    result = _run(["install"], env)

    assert result.returncode == 0, result.stderr
    assert pulled.exists()


# @spec DEPLOY-PLATFORM-001 (regression: macOS's bundled /bin/bash 3.2 can't parse this script at all)
def test_installer_reexecs_under_capable_bash_when_invoked_with_old_bash(tmp_path):
    # Simulate /bin/bash (3.2) being the only bash found via a direct
    # invocation -- `bash modok-platform ...` with that specific old
    # interpreter -- and confirm the script re-execs itself under a
    # capable one (found by absolute path, not PATH) rather than failing
    # with a bash-3.2 parse error partway through.
    env = _env_no_docker_anywhere_on_path(tmp_path)
    result = subprocess.run(
        ["/bin/bash", str(INSTALLER), "health"], env=env, capture_output=True, text=True, timeout=30
    )
    assert result.returncode == 0, result.stderr
    assert "unexpected EOF" not in result.stderr
    assert "docker is not installed" in result.stdout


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


# @spec DEPLOY-PLATFORM-007 (ADR-0013: Docker's own state is surfaced as a litellm dependency note)
def test_health_notes_when_docker_is_not_available(tmp_path):
    env = _env_no_docker_anywhere_on_path(tmp_path)
    result = _run(["health"], env)
    assert result.returncode == 0
    assert "docker is not installed" in result.stdout
