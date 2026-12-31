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
LITELLM_PINNED_VERSION="1.112.9"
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

# --- LiteLLM -- version-pinned; a mismatch is treated as absent -----------

discover_litellm() {
  if ! command -v pipx >/dev/null 2>&1; then
    echo "absent modok-managed"
    return
  fi
  local installed_version
  installed_version="$(pipx list --short 2>/dev/null | awk '/^litellm /{print $2}')"
  if [[ -z "$installed_version" ]]; then
    echo "absent modok-managed"
    return
  fi
  if [[ "$installed_version" != "$LITELLM_PINNED_VERSION" ]]; then
    # DEPLOY-PLATFORM-011: a version mismatch is "absent", triggering a
    # controlled reinstall at the pin -- never running against the
    # wrong version silently.
    echo "absent modok-managed"
    return
  fi
  if curl -fsS -o /dev/null --max-time 2 "http://127.0.0.1:$LITELLM_PORT/health/liveliness" 2>/dev/null; then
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
