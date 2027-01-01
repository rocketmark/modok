#!/usr/bin/env bash
# Bifrost binary download/verification, credential provisioning, and
# provider/virtual-key setup (M4D-R). Supersedes lib/credentials.sh and
# lib/litellm_config.sh -- see docs/adr/0014-bifrost-native-gateway-supersedes-litellm.md
# and docs/llds/modok-platform-deployment.md.
#
# Bifrost is a single static Go binary with its own embedded SQLite
# persistence (config.db, logs.db under --app-dir) -- no container, no
# separate database server, no pip/pipx packaging layer to fail the way
# ADR-0013 found LiteLLM's did. Version pin + checksum verified mechanically
# (scripts/dependency-preflight/check-container-image.sh's sibling check for
# a plain binary: download, then compare SHA-256 against the vendor's own
# published .sha256 sidecar) -- recorded on tracking issue #54, not assumed
# from documentation.

set -euo pipefail

BIFROST_DIR="${BIFROST_DIR:-$MODOK_HOME/bifrost}"
SETUP_TOKEN_FILE="$BIFROST_DIR/setup.token"
BIFROST_BINARY="$BIFROST_DIR/bifrost-http"

# Pinned exact version -- see docs/adr/0014 and issue #54 for the full
# preflight record (7 GHSAs checked, all fixed at or below this pin; OSV.dev
# cross-check independently clean). Both Mac minis and this dev laptop are
# Apple Silicon; darwin/arm64 is the only platform this installer supports
# today -- a different platform is a deliberate unsupported-platform error,
# never a silent wrong-binary download.
BIFROST_VERSION="v2.10.0"
BIFROST_DOWNLOAD_BASE="https://downloads.getmaxim.ai/bifrost"
BIFROST_CHECKSUM_DARWIN_ARM64="de5102d48a5f93a8afd044dd4126e24287833c042cdaaef984d949ef4036d2d0"

# BIFROST_PORT itself is defined in discover.sh (sourced first by
# modok-platform) -- not redeclared here since nothing in this file uses
# it directly; its only consumers are discover_bifrost and the plist
# renderer. Bifrost's own documented default port is 8080, the same port
# Quine already uses on this platform (docs/setup.md); both this
# installer's default (8090) and discover.sh's own comment record why
# that collision was avoided rather than discovered the hard way.

bifrost_platform_binary_url() {
  local os arch
  os="$(uname -s)"
  arch="$(uname -m)"
  if [[ "$os" != "Darwin" || "$arch" != "arm64" ]]; then
    echo "UNSUPPORTED:$os/$arch"
    return 1
  fi
  echo "$BIFROST_DOWNLOAD_BASE/$BIFROST_VERSION/darwin/arm64/bifrost-http"
}

bifrost_expected_checksum() {
  local os arch
  os="$(uname -s)"
  arch="$(uname -m)"
  if [[ "$os" == "Darwin" && "$arch" == "arm64" ]]; then
    echo "$BIFROST_CHECKSUM_DARWIN_ARM64"
  else
    echo ""
  fi
}

# Idempotent: skip the download entirely when the binary is already present
# AND its checksum matches the pin -- a checksum mismatch (wrong/corrupt
# download, or a stale binary from a prior version) is treated the same as
# "absent", triggering a controlled re-download, never a silent run against
# the wrong binary (same principle M4D's DEPLOY-PLATFORM-011 applied to
# LiteLLM's image-tag mismatch).
ensure_bifrost_binary() {
  mkdir -p "$BIFROST_DIR"
  local expected
  expected="$(bifrost_expected_checksum)"
  if [[ -z "$expected" ]]; then
    echo "bifrost: unsupported platform ($(uname -s)/$(uname -m)) -- only darwin/arm64 is supported by this installer" >&2
    return 1
  fi
  if [[ -x "$BIFROST_BINARY" ]]; then
    local actual
    actual="$(shasum -a 256 "$BIFROST_BINARY" | awk '{print $1}')"
    if [[ "$actual" == "$expected" ]]; then
      return 0
    fi
    echo "bifrost: existing binary checksum mismatch -- re-downloading pinned $BIFROST_VERSION" >&2
  fi
  local url
  url="$(bifrost_platform_binary_url)"
  curl -fsSL -o "$BIFROST_BINARY.tmp" "$url"
  local actual
  actual="$(shasum -a 256 "$BIFROST_BINARY.tmp" | awk '{print $1}')"
  if [[ "$actual" != "$expected" ]]; then
    rm -f "$BIFROST_BINARY.tmp"
    echo "bifrost: downloaded binary checksum ($actual) does not match pinned $BIFROST_VERSION ($expected) -- refusing to install" >&2
    return 1
  fi
  mv "$BIFROST_BINARY.tmp" "$BIFROST_BINARY"
  chmod +x "$BIFROST_BINARY"
}

# Idempotent: never regenerates a token that already exists.
ensure_setup_token() {
  mkdir -p "$BIFROST_DIR"
  if [[ ! -f "$SETUP_TOKEN_FILE" ]]; then
    umask 077
    openssl rand -hex 32 > "$SETUP_TOKEN_FILE"
    chmod 600 "$SETUP_TOKEN_FILE"
  fi
  chmod 600 "$SETUP_TOKEN_FILE"
}

setup_token_path() { echo "$SETUP_TOKEN_FILE"; }
bifrost_binary_path() { echo "$BIFROST_BINARY"; }

# Registers one custom OpenAI-compatible provider per configured inference
# host. MODOK supports multiple hosts (two Mac minis) by configuring
# multiple [[llm.backends]] entries in ~/.modok/config.toml -- never a
# hardcoded hostname/IP in this installer. `base_url` must be the bare host
# root (no /v1 suffix) -- live-confirmed during preflight (#54) that
# Bifrost's OpenAI-compatible client appends the version path itself; a
# /v1-suffixed base_url produces a double /v1/v1/... request and fails
# model validation.
#
# Idempotent: a provider already registered at the target name is updated
# in place (PUT), never duplicated.
ensure_providers() {
  local endpoint="$1" setup_token="$2"
  local hosts_json
  hosts_json="$(python3 - "$MODOK_HOME/config.toml" <<'PYEOF'
import json, sys, tomllib
from pathlib import Path

path = Path(sys.argv[1])
if not path.exists():
    print("[]")
    sys.exit(0)
with open(path, "rb") as f:
    cfg = tomllib.load(f)
hosts = []
for b in cfg.get("llm", {}).get("backends", []):
    # accounting="bifrost" is MODOK's own route INTO Bifrost, not an
    # inference host for Bifrost to proxy TO -- registering it as a
    # provider would be circular. accounting="litellm" is the superseded
    # M4D value, never registered either.
    if b.get("protocol") != "openai" or b.get("accounting") in ("litellm", "bifrost"):
        continue
    ep = b.get("endpoint", "")
    base = ep[: -len("/v1")] if ep.endswith("/v1") else ep
    if not base:
        continue
    hosts.append({
        "provider_name": f"omlx-{b.get('name') or 'default'}",
        "base_url": base,
        "model": b.get("model", ""),
        "api_key": b.get("api_key", ""),
    })
print(json.dumps(hosts))
PYEOF
)"
  python3 - "$endpoint" "$setup_token" "$hosts_json" <<'PYEOF'
import json, sys, urllib.request

endpoint, setup_token, hosts_json = sys.argv[1], sys.argv[2], sys.argv[3]
hosts = json.loads(hosts_json)
headers = {"Content-Type": "application/json", "X-Bifrost-Setup-Token": setup_token}

for h in hosts:
    body = json.dumps({
        "name": h["provider_name"],
        "concurrency_and_buffer_size": {"concurrency": 1000, "buffer_size": 5000},
        "network_config": {"base_url": h["base_url"]},
        "custom_provider_config": {"base_provider_type": "openai", "is_key_less": not bool(h["api_key"])},
    }).encode()
    req = urllib.request.Request(
        f"{endpoint}/api/providers/{h['provider_name']}", data=body, method="PUT", headers=headers,
    )
    try:
        urllib.request.urlopen(req, timeout=5)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            # Provider doesn't exist yet -- create it.
            req = urllib.request.Request(
                f"{endpoint}/api/providers",
                data=json.dumps({"provider": h["provider_name"], **json.loads(body)}).encode(),
                method="POST",
                headers=headers,
            )
            urllib.request.urlopen(req, timeout=5)
        else:
            raise

    # A provider with a real (non-key-less) api_key needs an actual key
    # registered too -- a real gap found live (M4D-R acceptance): the
    # provider alone is not enough, Bifrost refuses the call with
    # "no_key_supports_model" until a key exists. Idempotent: list first,
    # only create if none of the existing keys already cover this model.
    if h["api_key"]:
        list_req = urllib.request.Request(
            f"{endpoint}/api/providers/{h['provider_name']}/keys", headers=headers,
        )
        with urllib.request.urlopen(list_req, timeout=5) as resp:
            existing = json.load(resp).get("keys") or []
        if not any(h["model"] in (k.get("models") or []) for k in existing):
            # Bifrost requires key `name` to be unique ACROSS providers, not
            # just within one -- a real 409 found live ("API key names must
            # be unique across providers") when two providers' keys both
            # defaulted to an empty name. Deriving the name from the
            # provider name keeps it unique by construction.
            key_req = urllib.request.Request(
                f"{endpoint}/api/providers/{h['provider_name']}/keys",
                data=json.dumps({
                    "name": f"{h['provider_name']}-key",
                    "value": h["api_key"],
                    "models": [h["model"]],
                    "weight": 1.0,
                }).encode(),
                method="POST",
                headers=headers,
            )
            urllib.request.urlopen(key_req, timeout=5)

    print(f"provider {h['provider_name']}: ensured ({h['base_url']})")
PYEOF
}

# Mints (once) a scoped virtual key restricted to every ensure_providers
# host/model pair, with disable_content_logging=true -- live-confirmed
# during preflight (#54) that this flag, at the virtual-key level, actually
# empties the content columns in a real logs.db row for a real call, while
# leaving usage/cost accounting intact. Idempotent: never regenerates if
# MODOK_KEY_FILE already exists.
#
# Attaches a budget directly in the same create call via the top-level
# `budgets` array (plural) -- Bifrost's docs explicitly name `budget` and
# `budget_id` (singular) as REMOVED fields; two earlier live attempts using
# those were exactly why this was a known gap until resolved. Default
# ceiling is conservative and local-dev-sized; MODOK_BIFROST_BUDGET_LIMIT
# overrides it per-machine without a code change.
MODOK_KEY_FILE="$BIFROST_DIR/modok.key"
BIFROST_BUDGET_LIMIT="${MODOK_BIFROST_BUDGET_LIMIT:-10}"
BIFROST_BUDGET_RESET="${MODOK_BIFROST_BUDGET_RESET:-1M}"
modok_key_path() { echo "$MODOK_KEY_FILE"; }

ensure_virtual_key() {
  local endpoint="$1" setup_token="$2"
  if [[ -f "$MODOK_KEY_FILE" ]]; then
    chmod 600 "$MODOK_KEY_FILE"
    return 0
  fi
  local hosts_json
  hosts_json="$(python3 - "$MODOK_HOME/config.toml" <<'PYEOF'
import json, sys, tomllib
from pathlib import Path

path = Path(sys.argv[1])
if not path.exists():
    print("[]")
    sys.exit(0)
with open(path, "rb") as f:
    cfg = tomllib.load(f)
hosts = []
for b in cfg.get("llm", {}).get("backends", []):
    if b.get("protocol") != "openai" or b.get("accounting") in ("litellm", "bifrost"):
        continue
    hosts.append({"provider": f"omlx-{b.get('name') or 'default'}", "model": b.get("model", "")})
print(json.dumps(hosts))
PYEOF
)"
  local response
  if ! response="$(python3 - "$endpoint" "$setup_token" "$hosts_json" "$BIFROST_BUDGET_LIMIT" "$BIFROST_BUDGET_RESET" <<'PYEOF'
import json, sys, urllib.request

endpoint, setup_token, hosts_json, budget_limit, budget_reset = sys.argv[1:6]
hosts = json.loads(hosts_json)
provider_configs = [
    # key_ids (not "keys"/"allow_all_keys" alone) is the field that
    # actually grants key access -- a real 400 ("no keys found for
    # provider") found live during M4D-R acceptance: allow_all_keys=true
    # with key_ids omitted still denies every key. ["*"] grants every key
    # registered on that provider.
    {"provider": h["provider"], "key_ids": ["*"], "allowed_models": [h["model"]] if h["model"] else []}
    for h in hosts
]
body = json.dumps({
    "name": "modok-worker",
    "disable_content_logging": True,
    "provider_configs": provider_configs,
    "budgets": [{"max_limit": float(budget_limit), "reset_duration": budget_reset}],
}).encode()
req = urllib.request.Request(
    f"{endpoint}/api/governance/virtual-keys",
    data=body,
    method="POST",
    headers={"Content-Type": "application/json", "X-Bifrost-Setup-Token": setup_token},
)
with urllib.request.urlopen(req, timeout=5) as resp:
    data = json.load(resp)
print(data["virtual_key"]["value"])
PYEOF
)"; then
    echo "could not create MODOK's scoped virtual key -- bifrost may not be running yet; run 'modok-platform start' then retry" >&2
    return 1
  fi
  umask 077
  printf '%s\n' "$response" > "$MODOK_KEY_FILE"
  chmod 600 "$MODOK_KEY_FILE"
}
