#!/usr/bin/env bash
# Shared discovery/ownership helpers for modok-platform (M4D).
# See docs/llds/modok-platform-deployment.md "Component Discovery Matrix".
#
# Every function below is read-only -- discovery never installs, starts,
# stops, or writes anything. State is one of: absent | stopped | healthy.
# Ownership is one of: modok-managed | external | n/a (n/a = component is
# absent, ownership not yet established).

set -euo pipefail

MODOK_HOME="${MODOK_HOME:-$HOME/.modok}"
# LiteLLM runs containerized (ADR-0013): the official image ships a Prisma
# toolchain pre-matched to this exact litellm release at build time --
# avoiding the real pip/pipx incompatibility found on the laptop
# (docs/adr/0013). Plain pip install of litellm is no longer used anywhere.
# Exact reference + digest verified via `scripts/preflight-container-image.sh`
# (docs/development-workflow.md) -- never assumed from a tag name alone;
# ghcr.io/berriai/litellm* does NOT carry PyPI-version-matching tags, only
# docker.litellm.ai does. See docs/adr/0013's preflight record.
LITELLM_IMAGE="docker.litellm.ai/berriai/litellm"
# shellcheck disable=SC2034  # used in ../modok-platform's human-readable echo lines
LITELLM_PINNED_VERSION="1.112.9"
LITELLM_PINNED_DIGEST="sha256:ce8b88299038cd2edeead957e7dd93612b3598e6b33b41be98d85f91998f0ff9"
LITELLM_CONTAINER_NAME="modok-litellm"
POSTGRES_FORMULA="postgresql@17"
LITELLM_PORT="${MODOK_LITELLM_PORT:-4000}"

# --- MODOK / controller Python environments -------------------------------

discover_modok() {
  local repo_root="$1"
  if [[ ! -d "$repo_root/.venv" ]]; then
    echo "absent modok-managed"
    return
  fi
  if "$repo_root/.venv/bin/python" -c "import modok" >/dev/null 2>&1; then
    echo "healthy modok-managed"
  else
    echo "stopped modok-managed"
  fi
}

discover_controller() {
  local repo_root="$1"
  if [[ ! -d "$repo_root/controller/.venv" ]]; then
    echo "absent modok-managed"
    return
  fi
  if "$repo_root/controller/.venv/bin/python" -c "import modok_controller" >/dev/null 2>&1; then
    echo "healthy modok-managed"
  else
    echo "stopped modok-managed"
  fi
}

# --- Quine (reuses docs/setup.md's existing files -- never re-downloaded) --

discover_quine() {
  local jar="$MODOK_HOME/quine.jar"
  if [[ ! -f "$jar" ]]; then
    echo "absent modok-managed"
    return
  fi
  if curl -fsS -o /dev/null --max-time 2 "http://127.0.0.1:8080" 2>/dev/null; then
    echo "healthy modok-managed"
  else
    echo "stopped modok-managed"
  fi
}

# --- oMLX --------------------------------------------------------------

discover_omlx() {
  if ! command -v omlx >/dev/null 2>&1; then
    echo "absent modok-managed"
    return
  fi
  if pgrep -f "omlx-server" >/dev/null 2>&1; then
    echo "healthy modok-managed"
  else
    echo "stopped modok-managed"
  fi
}

# --- PostgreSQL -- never assumed present; may be externally-managed --------

discover_postgres() {
  if ! brew list --versions "$POSTGRES_FORMULA" >/dev/null 2>&1; then
    echo "absent n/a"
    return
  fi
  local ownership="modok-managed"
  if [[ -f "$MODOK_HOME/postgres/.modok-managed" ]]; then
    ownership="modok-managed"
  else
    # The formula is present but this installer didn't put it there
    # (no marker file from a prior modok-platform install) -- treat as
    # externally-managed: this installer never stops/upgrades the server
    # itself, only its own role/database inside it.
    ownership="external"
  fi
  if pg_isready -q 2>/dev/null; then
    echo "healthy $ownership"
  else
    echo "stopped $ownership"
  fi
}

# --- Docker -- LiteLLM's own dependency (ADR-0013), not a platform ---------
# component in its own right; checked separately so a missing/stopped
# Docker Desktop is reported as what it actually is, not conflated with
# "litellm absent".

discover_docker() {
  if ! command -v docker >/dev/null 2>&1; then
    echo "absent"
    return
  fi
  if docker info >/dev/null 2>&1; then
    echo "healthy"
  else
    echo "stopped"
  fi
}

# --- LiteLLM -- containerized (ADR-0013); image tag is the version pin -----

discover_litellm() {
  local docker_state
  docker_state="$(discover_docker)"
  if [[ "$docker_state" != "healthy" ]]; then
    # Can't be running without a healthy Docker daemon; don't attempt any
    # docker subcommand against an absent/stopped daemon.
    echo "absent modok-managed"
    return
  fi
  local running_image
  running_image="$(docker inspect -f '{{.Config.Image}}' "$LITELLM_CONTAINER_NAME" 2>/dev/null || true)"
  if [[ -z "$running_image" || "$running_image" != "${LITELLM_IMAGE}@${LITELLM_PINNED_DIGEST}" ]]; then
    # DEPLOY-PLATFORM-011: no container, or the wrong image tag, is
    # "absent" -- triggering a controlled (re)create at the pin, never
    # running against the wrong version silently.
    echo "absent modok-managed"
    return
  fi
  local running
  running="$(docker inspect -f '{{.State.Running}}' "$LITELLM_CONTAINER_NAME" 2>/dev/null || echo false)"
  if [[ "$running" == "true" ]] && curl -fsS -o /dev/null --max-time 2 "http://127.0.0.1:$LITELLM_PORT/health/liveliness" 2>/dev/null; then
    echo "healthy modok-managed"
  else
    echo "stopped modok-managed"
  fi
}

# --- Discovery matrix -------------------------------------------------

discover_all() {
  local repo_root="$1"
  printf '%-12s %s\n' "modok"      "$(discover_modok "$repo_root")"
  printf '%-12s %s\n' "controller" "$(discover_controller "$repo_root")"
  printf '%-12s %s\n' "quine"      "$(discover_quine)"
  printf '%-12s %s\n' "omlx"       "$(discover_omlx)"
  printf '%-12s %s\n' "postgres"   "$(discover_postgres)"
  printf '%-12s %s\n' "litellm"    "$(discover_litellm)"
}

# Not a seventh platform-component row (the six above match the Evolution
# Plan's own list) -- a detail note about litellm's own dependency, surfaced
# so "litellm: absent" because Docker isn't running is never confused with
# "litellm: absent" because the container just hasn't been created yet.
litellm_docker_dependency_note() {
  local docker_state
  docker_state="$(discover_docker)"
  case "$docker_state" in
    absent)  echo "note: litellm runs containerized (ADR-0013) and docker is not installed" ;;
    stopped) echo "note: litellm runs containerized (ADR-0013) and the docker daemon is not running" ;;
    healthy) ;;  # nothing to add
  esac
}
