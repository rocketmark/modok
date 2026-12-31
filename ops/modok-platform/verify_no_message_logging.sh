#!/usr/bin/env bash
# DEPLOY-PLATFORM text, docs/adr/0012: verify message-content logging is
# actually off IN THE DATA, not just in config. Queries LiteLLM's own
# spend-logs table directly after a real call and asserts the message/
# response content columns are empty for the most recent row.
#
# Usage: verify_no_message_logging.sh <database_url>
# Exits 0 if confirmed empty, 1 otherwise (including if the table/columns
# can't be reached -- fail closed, never assume clean on a failed check).

set -euo pipefail

DATABASE_URL="${1:?usage: verify_no_message_logging.sh <database_url>}"

result="$(psql "$DATABASE_URL" -t -A -c \
  "SELECT COALESCE(messages::text, ''), COALESCE(response::text, '') FROM \"LiteLLM_SpendLogs\" ORDER BY \"startTime\" DESC LIMIT 1;" \
  2>&1)" || {
  echo "could not query LiteLLM_SpendLogs -- failing closed, not assuming clean: $result" >&2
  exit 1
}

if [[ -z "$result" ]]; then
  echo "no spend-log rows found yet -- nothing to verify (run a real call first)" >&2
  exit 1
fi

messages_col="${result%%|*}"
response_col="${result##*|}"

if [[ -n "$messages_col" && "$messages_col" != "{}" ]] || [[ -n "$response_col" && "$response_col" != "{}" ]]; then
  echo "FAIL: message/response content found in LiteLLM_SpendLogs despite turn_off_message_logging" >&2
  exit 1
fi

echo "OK: most recent spend-log row carries no message/response content."
