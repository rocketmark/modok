#!/usr/bin/env bash
# Shared discovery/ownership helpers for modok-platform (M4D; reworked for
# Bifrost in M4D-R). See docs/llds/modok-platform-deployment.md "Component
# Discovery Matrix".
#
# Every function below is read-only -- discovery never installs, starts,
# stops, or writes anything. State is one of: absent | stopped | healthy.
# Ownership is one of: modok-managed | external | n/a (n/a = component is
# absent, ownership not yet established).

set -euo pipefail

MODOK_HOME="${MODOK_HOME:-$HOME/.modok}"
BIFROST_DIR="${BIFROST_DIR:-$MODOK_HOME/bifrost}"
BIFROST_BINARY="$BIFROST_DIR/bifrost-http"
BIFROST_PORT="${MODOK_BIFROST_PORT:-8090}"
# shellcheck disable=SC2034  # used in ../modok-platform's human-readable echo lines
BIFROST_PINNED_VERSION="v2.10.0"
BIFROST_CHECKSUM_DARWIN_ARM64="de5102d48a5f93a8afd044dd4126e24287833c042cdaaef984d949ef4036d2d0"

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

# --- Bifrost (M4D-R) -- native binary, always MODOK-managed (no reason for ---
# a pre-existing Bifrost install on a MODOK machine to predate this
# installer). A checksum mismatch against the pin is treated as "absent",
# the same way M4D treated a LiteLLM image-tag mismatch -- triggering a
# controlled re-download, never a silent run against the wrong binary.

discover_bifrost() {
  if [[ ! -x "$BIFROST_BINARY" ]]; then
    echo "absent modok-managed"
    return
  fi
  local actual
  actual="$(shasum -a 256 "$BIFROST_BINARY" 2>/dev/null | awk '{print $1}')"
  if [[ "$actual" != "$BIFROST_CHECKSUM_DARWIN_ARM64" ]]; then
    echo "absent modok-managed"
    return
  fi
  if pgrep -f "bifrost-http" >/dev/null 2>&1 \
    && curl -s -o /dev/null --max-time 2 "http://127.0.0.1:$BIFROST_PORT/" 2>/dev/null; then
    echo "healthy modok-managed"
  else
    echo "stopped modok-managed"
  fi
}

# --- Discovery matrix -------------------------------------------------
# Five components (M4D-R): PostgreSQL and Docker are no longer part of this
# platform's dependency set -- Bifrost's own embedded SQLite replaces
# Postgres, and Bifrost's native binary replaces LiteLLM's container.

discover_all() {
  local repo_root="$1"
  printf '%-12s %s\n' "modok"      "$(discover_modok "$repo_root")"
  printf '%-12s %s\n' "controller" "$(discover_controller "$repo_root")"
  printf '%-12s %s\n' "quine"      "$(discover_quine)"
  printf '%-12s %s\n' "omlx"       "$(discover_omlx)"
  printf '%-12s %s\n' "bifrost"    "$(discover_bifrost)"
}
