#!/usr/bin/env bash
# Render + lint the LiteLLM config (M4D). The lint runs every time a
# config is about to be used to start LiteLLM -- not only at template-
# render time -- because a hand-edited rendered file could drift from the
# template even though the template itself can't (docs/llds/modok-platform-deployment.md).

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TEMPLATES_DIR="$(cd "$SCRIPT_DIR/../templates" && pwd)"

render_litellm_config() {
  local out_path="$1" omlx_endpoint="$2" omlx_model="$3" master_key="$4" database_url="$5"
  sed \
    -e "s|__OMLX_ENDPOINT__|$omlx_endpoint|g" \
    -e "s|__OMLX_MODEL__|$omlx_model|g" \
    -e "s|__MASTER_KEY__|$master_key|g" \
    -e "s|__DATABASE_URL__|$database_url|g" \
    "$TEMPLATES_DIR/litellm.config.yaml.template" > "$out_path"
  chmod 600 "$out_path"
}

# DEPLOY-PLATFORM-010: refuse to start if the rendered config contains a
# fallbacks block, or more than one deployment sharing a model_name.
# Exits 1 and prints the violation; never silently proceeds.
# Renders and installs the launchd agent (parallel to Quine's existing
# io.modok.quine.plist pattern, docs/setup.md). Idempotent: overwriting
# the plist with identical rendered content is harmless; the caller
# decides whether to (re)load it.
render_litellm_plist() {
  local litellm_bin venv_bin port modok_home plist_path
  litellm_bin="$(command -v litellm || echo "$HOME/.local/bin/litellm")"
  # pipx exposes a symlink in ~/.local/bin; the actual venv (and its
  # sibling console scripts, e.g. prisma-client-py, that LiteLLM shells
  # out to internally) lives wherever that symlink resolves to --
  # dirname on the unresolved shim gives the wrong directory (a real
  # failure under launchd, confirmed before this fix: LiteLLM couldn't
  # find its own Prisma binaries because ~/.local/bin lacks them).
  litellm_bin="$(readlink -f "$litellm_bin" 2>/dev/null || echo "$litellm_bin")"
  venv_bin="$(dirname "$litellm_bin")"
  port="${LITELLM_PORT:-4000}"
  modok_home="${MODOK_HOME:-$HOME/.modok}"
  plist_path="$HOME/Library/LaunchAgents/io.modok.litellm.plist"
  mkdir -p "$(dirname "$plist_path")"
  sed \
    -e "s|__PIPX_LITELLM_BIN__|$litellm_bin|g" \
    -e "s|__LITELLM_VENV_BIN__|$venv_bin|g" \
    -e "s|__LITELLM_CONFIG_PATH__|$modok_home/litellm/config.yaml|g" \
    -e "s|__LITELLM_PORT__|$port|g" \
    -e "s|__MODOK_HOME__|$modok_home|g" \
    -e "s|__USER_HOME__|$HOME|g" \
    -e "s|__USER_NAME__|$(id -un)|g" \
    "$TEMPLATES_DIR/io.modok.litellm.plist.template" > "$plist_path"
  echo "$plist_path"
}

lint_litellm_config() {
  local config_path="$1"
  if grep -qE '^\s*fallbacks\s*:' "$config_path"; then
    echo "lint: $config_path contains a fallbacks: block -- refusing to start LiteLLM" >&2
    return 1
  fi
  local dup
  dup="$(grep -E '^\s*-?\s*model_name\s*:' "$config_path" | awk -F: '{gsub(/^[ \t-]+|[ \t]+$/,"",$2); print $2}' | sort | uniq -d)"
  if [[ -n "$dup" ]]; then
    echo "lint: $config_path reuses model_name across multiple deployments ($dup) -- refusing to start LiteLLM" >&2
    return 1
  fi
  if ! grep -qE '^\s*turn_off_message_logging\s*:\s*true' "$config_path"; then
    echo "lint: $config_path does not set turn_off_message_logging: true -- refusing to start LiteLLM" >&2
    return 1
  fi
  return 0
}
