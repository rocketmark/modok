#!/usr/bin/env bash
# Render + lint the LiteLLM config (M4D). The lint runs every time a
# config is about to be used to start LiteLLM -- not only at template-
# render time -- because a hand-edited rendered file could drift from the
# template even though the template itself can't (docs/llds/modok-platform-deployment.md).
#
# LiteLLM runs containerized (ADR-0013); this file renders the config
# mounted into that container. There is no launchd path for LiteLLM
# anymore -- see docs/adr/0013 for why the native pip/pipx path was
# abandoned.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TEMPLATES_DIR="$(cd "$SCRIPT_DIR/../templates" && pwd)"

render_litellm_config() {
  local out_path="$1" omlx_endpoint="$2" omlx_model="$3" master_key="$4" database_url="$5" omlx_api_key="${6:-}"
  sed \
    -e "s|__OMLX_ENDPOINT__|$omlx_endpoint|g" \
    -e "s|__OMLX_MODEL__|$omlx_model|g" \
    -e "s|__MASTER_KEY__|$master_key|g" \
    -e "s|__DATABASE_URL__|$database_url|g" \
    -e "s|__OMLX_API_KEY__|$omlx_api_key|g" \
    "$TEMPLATES_DIR/litellm.config.yaml.template" > "$out_path"
  chmod 600 "$out_path"
}

# DEPLOY-PLATFORM-010: refuse to start if the rendered config contains a
# fallbacks block, or more than one deployment sharing a model_name.
# Exits 1 and prints the violation; never silently proceeds.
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
