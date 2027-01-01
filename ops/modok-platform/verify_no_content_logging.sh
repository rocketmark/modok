#!/usr/bin/env bash
# M4D-R (supersedes verify_no_message_logging.sh, which queried LiteLLM's
# Postgres store): verify message-content logging is actually off IN THE
# DATA, not just in config/flag intent. Queries Bifrost's own SQLite
# logs.db directly after a real call and asserts content_hidden is set and
# the content columns are empty for the most recent row.
#
# Usage: verify_no_content_logging.sh <path-to-logs.db>
# Exits 0 if confirmed empty, 1 otherwise (including if the table/columns
# can't be reached -- fail closed, never assume clean on a failed check).

set -euo pipefail

LOGS_DB="${1:?usage: verify_no_content_logging.sh <path-to-logs.db>}"

result="$(sqlite3 "$LOGS_DB" \
  "SELECT content_hidden, COALESCE(input_history, ''), COALESCE(output_message, '') FROM logs ORDER BY created_at DESC LIMIT 1;" \
  2>&1)" || {
  echo "could not query $LOGS_DB's logs table -- failing closed, not assuming clean: $result" >&2
  exit 1
}

if [[ -z "$result" ]]; then
  echo "no log rows found yet -- nothing to verify (run a real call first)" >&2
  exit 1
fi

content_hidden="${result%%|*}"
rest="${result#*|}"
input_history="${rest%%|*}"
output_message="${rest#*|}"

if [[ "$content_hidden" != "1" ]]; then
  echo "FAIL: content_hidden is not set (got '$content_hidden') on the most recent log row" >&2
  exit 1
fi

if [[ -n "$input_history" || -n "$output_message" ]]; then
  echo "FAIL: message content found in logs despite disable_content_logging" >&2
  exit 1
fi

echo "OK: most recent log row carries no message content (content_hidden=1, content columns empty)."
