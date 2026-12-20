#!/usr/bin/env bash
set -euo pipefail

KEY_FILE="${XDG_STATE_HOME:-/data/state}/opencode-aipass-server/api-key"
URL="${AIPASS_HEALTHZ_URL:-http://127.0.0.1:47838/healthz}"

[[ -r "$KEY_FILE" ]] || exit 1
KEY="$(tr -d '\r\n' < "$KEY_FILE")"
[[ -n "$KEY" ]] || exit 1

ESCAPED_KEY="${KEY//\\/\\\\}"
ESCAPED_KEY="${ESCAPED_KEY//\"/\\\"}"

printf 'header = "Authorization: Bearer %s"\n' "$ESCAPED_KEY" \
  | curl -fsS --max-time 4 -K - "$URL" >/dev/null
