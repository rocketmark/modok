#!/usr/bin/env bash
# Credential provisioning for LiteLLM (M4D). Two tiers, least privilege:
# a master key used only to bootstrap, and a scoped virtual key that is
# the only credential MODOK's own gateway config ever references.
# See docs/adr/0012 and docs/llds/modok-platform-deployment.md.

set -euo pipefail

LITELLM_DIR="${LITELLM_DIR:-$MODOK_HOME/litellm}"
MASTER_KEY_FILE="$LITELLM_DIR/master.key"
MODOK_KEY_FILE="$LITELLM_DIR/modok.key"

# Idempotent: never regenerates a key file that already exists.
ensure_master_key() {
  mkdir -p "$LITELLM_DIR"
  if [[ ! -f "$MASTER_KEY_FILE" ]]; then
    umask 077
    printf 'sk-modok-master-%s\n' "$(openssl rand -hex 32)" > "$MASTER_KEY_FILE"
    chmod 600 "$MASTER_KEY_FILE"
  fi
  chmod 600 "$MASTER_KEY_FILE"
}

# Mints a scoped virtual key via LiteLLM's own key-management API, using
# the master key once. Idempotent: never regenerates if modok.key already
# exists. Requires LiteLLM to be reachable at $1 (endpoint).
ensure_scoped_key() {
  local endpoint="$1"
  mkdir -p "$LITELLM_DIR"
  if [[ -f "$MODOK_KEY_FILE" ]]; then
    chmod 600 "$MODOK_KEY_FILE"
    return 0
  fi
  local master_key
  master_key="$(cat "$MASTER_KEY_FILE")"

  # Real finding (M4D laptop verification): /key/generate accepts a
  # team_id that doesn't exist yet without complaint, but the resulting
  # key then fails every subsequent self-authenticated call ("Team
  # doesn't exist in db") -- the team must actually be created first.
  # /team/new is itself idempotent-by-id on LiteLLM's side; still guard
  # with || true since a second install run will find it already exists.
  curl -fsS -X POST "$endpoint/team/new" \
    -H "Authorization: Bearer $master_key" \
    -H "Content-Type: application/json" \
    -d '{"team_id": "modok", "team_alias": "modok"}' >/dev/null 2>&1 || true

  local response
  if ! response="$(curl -fsS -X POST "$endpoint/key/generate" \
    -H "Authorization: Bearer $master_key" \
    -H "Content-Type: application/json" \
    -d '{"team_id": "modok", "models": ["oMLX"]}')"; then
    echo "could not reach $endpoint/key/generate -- LiteLLM may not be running yet; run 'modok-platform start' then retry" >&2
    return 1
  fi
  local scoped_key
  if ! scoped_key="$(echo "$response" | python3 -c 'import json,sys; print(json.load(sys.stdin)["key"])' 2>/dev/null)"; then
    echo "unexpected response from $endpoint/key/generate: $response" >&2
    return 1
  fi
  umask 077
  printf '%s\n' "$scoped_key" > "$MODOK_KEY_FILE"
  chmod 600 "$MODOK_KEY_FILE"
}

master_key_path() { echo "$MASTER_KEY_FILE"; }
modok_key_path() { echo "$MODOK_KEY_FILE"; }
