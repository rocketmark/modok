#!/usr/bin/env bash
# Deterministic PyPI-package preflight (docs/development-workflow.md).
# Confirms a specific version actually exists on PyPI, then queries OSV.dev
# (a real vulnerability database API, not a web-search summary) for known
# advisories affecting it. Both checks are mechanical HTTP calls -- this is
# what found litellm==1.112.7's real CVSS-9.9 advisory before it was used.
#
# Usage: check-pypi-package.sh <package> <version>
# Exit 0 if the version exists and no advisory matches it.
# Exit 1 if the version doesn't exist on PyPI, or if an advisory's affected
#   range includes it (prints the advisory id/summary/fixed versions).

set -euo pipefail

PACKAGE="${1:?usage: check-pypi-package.sh <package> <version>}"
VERSION="${2:?usage: check-pypi-package.sh <package> <version>}"

PYPI_CODE="$(curl -s -o /tmp/preflight-pypi.json -w '%{http_code}' "https://pypi.org/pypi/${PACKAGE}/${VERSION}/json")"
if [[ "$PYPI_CODE" != "200" ]]; then
  echo "NOT FOUND: ${PACKAGE}==${VERSION} does not exist on PyPI (HTTP ${PYPI_CODE})" >&2
  exit 1
fi
echo "PYPI_OK: ${PACKAGE}==${VERSION} exists"

OSV_QUERY=$(python3 -c "import json,sys; print(json.dumps({'package': {'name': sys.argv[1], 'ecosystem': 'PyPI'}, 'version': sys.argv[2]}))" "$PACKAGE" "$VERSION")
OSV_CODE="$(curl -s -o /tmp/preflight-osv.json -w '%{http_code}' -X POST -H "Content-Type: application/json" -d "$OSV_QUERY" "https://api.osv.dev/v1/query")"
if [[ "$OSV_CODE" != "200" ]]; then
  echo "OSV_CHECK_UNAVAILABLE: could not reach api.osv.dev (HTTP ${OSV_CODE}) -- advisory status unconfirmed, do not assume clean" >&2
  exit 1
fi

python3 - "$PACKAGE" "$VERSION" <<'PYEOF'
import json, sys
package, version = sys.argv[1], sys.argv[2]
with open("/tmp/preflight-osv.json") as f:
    data = json.load(f)
vulns = data.get("vulns", [])
if not vulns:
    print(f"OSV_OK: no known advisories affect {package}=={version}")
    sys.exit(0)
for v in vulns:
    fixed = []
    for aff in v.get("affected", []):
        for r in aff.get("ranges", []):
            for ev in r.get("events", []):
                if "fixed" in ev:
                    fixed.append(ev["fixed"])
    print(f"ADVISORY: {v.get('id')} -- {v.get('summary', '(no summary)')}", file=sys.stderr)
    if fixed:
        print(f"  fixed in: {', '.join(sorted(set(fixed)))}", file=sys.stderr)
sys.exit(1)
PYEOF
