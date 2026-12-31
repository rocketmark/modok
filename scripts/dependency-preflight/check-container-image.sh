#!/usr/bin/env bash
# Deterministic container-image preflight (docs/development-workflow.md).
# Resolves a tag to its manifest, lists every platform it actually ships,
# and prints the immutable digest to pin against -- so "does this image
# exist, does it support this architecture, what's its digest" is answered
# by one real registry query, never by reading a rendered doc page or
# guessing a tag-naming convention.
#
# Usage: check-container-image.sh <image:tag> [required-platform]
#   required-platform defaults to "linux/arm64" (this project's Apple
#   Silicon deployment targets); pass "linux/amd64" or another to check that
#   instead, or "-" to skip the platform requirement and just report.
#
# Exit 0 and prints "DIGEST=sha256:..." on success (required platform found).
# Exit 1 with no DIGEST line if the tag doesn't exist or lacks that platform.
#
# Note: the digest printed is that PLATFORM's own manifest digest (proof it
# exists), not the multi-arch INDEX digest `docker pull image@sha256:...`
# should actually be pinned to (so the pull stays portable across
# architectures). Get the index digest separately, e.g.
# `docker pull <image:tag> && docker inspect --format='{{index .RepoDigests 0}}' <image:tag>`.

set -euo pipefail

IMAGE_TAG="${1:?usage: check-container-image.sh <image:tag> [required-platform]}"
REQUIRED_PLATFORM="${2:-linux/arm64}"

IMAGE="${IMAGE_TAG%%:*}"
TAG="${IMAGE_TAG##*:}"
if [[ "$IMAGE" == "$TAG" ]]; then
  echo "error: pass a tag explicitly (image:tag), not just an image name" >&2
  exit 1
fi

REGISTRY_HOST="${IMAGE%%/*}"
REPO_PATH="${IMAGE#*/}"

# Don't assume the registry host serves its own token endpoint (true for
# ghcr.io, not universal -- docker.litellm.ai, for one, is a vanity domain
# in front of ghcr.io and returned 401 against that assumption, a real bug
# found by actually running this check). Parse the real realm/service from
# the registry's own WWW-Authenticate challenge instead.
CHALLENGE="$(curl -s -o /dev/null -D - "https://${REGISTRY_HOST}/v2/${REPO_PATH}/manifests/${TAG}" | grep -i '^www-authenticate:' || true)"
REALM="$(echo "$CHALLENGE" | sed -n 's/.*realm="\([^"]*\)".*/\1/p')"
SERVICE="$(echo "$CHALLENGE" | sed -n 's/.*service="\([^"]*\)".*/\1/p')"

TOKEN=""
if [[ -n "$REALM" ]]; then
  TOKEN="$(curl -fsS "${REALM}?service=${SERVICE}&scope=repository:${REPO_PATH}:pull" 2>/dev/null \
    | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d.get("token",""))' 2>/dev/null || true)"
fi

AUTH_HEADER=()
if [[ -n "$TOKEN" ]]; then
  AUTH_HEADER=(-H "Authorization: Bearer $TOKEN")
fi

HTTP_CODE="$(curl -s -o /tmp/preflight-manifest.json -w '%{http_code}' \
  "${AUTH_HEADER[@]}" \
  -H "Accept: application/vnd.oci.image.index.v1+json,application/vnd.docker.distribution.manifest.list.v2+json" \
  "https://${REGISTRY_HOST}/v2/${REPO_PATH}/manifests/${TAG}")"

if [[ "$HTTP_CODE" != "200" ]]; then
  echo "NOT FOUND: ${IMAGE_TAG} (registry returned HTTP ${HTTP_CODE}) -- do not assume this tag exists from documentation alone" >&2
  exit 1
fi

python3 - "$REQUIRED_PLATFORM" <<'PYEOF'
import json, sys
required = sys.argv[1]
with open("/tmp/preflight-manifest.json") as f:
    data = json.load(f)
manifests = data.get("manifests", [])
if not manifests:
    print("NOT A MULTI-ARCH INDEX -- single-platform image or unexpected schema", file=sys.stderr)
    sys.exit(1)
platforms = []
for m in manifests:
    p = m.get("platform", {})
    arch, os_ = p.get("architecture", "unknown"), p.get("os", "unknown")
    platforms.append(f"{os_}/{arch}")
    if f"{os_}/{arch}" == required:
        print(f"PLATFORM_FOUND={required}")
        print(f"DIGEST={m['digest']}")
print("ALL_PLATFORMS=" + ",".join(platforms), file=sys.stderr)
if required != "-" and required not in platforms:
    print(f"REQUIRED PLATFORM NOT FOUND: {required} (available: {', '.join(platforms)})", file=sys.stderr)
    sys.exit(1)
PYEOF
