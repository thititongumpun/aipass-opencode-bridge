#!/usr/bin/env bash
set -euo pipefail

AIPASS_DISPLAY="${AIPASS_DISPLAY:-:98}"
AIPASS_APP_DIR="${AIPASS_APP_DIR:-$HOME/.local/share/aipass-bridge}"
AIPASS_PROFILE_DIR="${AIPASS_PROFILE_DIR:-${XDG_STATE_HOME:-$HOME/.local/state}/opencode-aipass-server/chrome-profile}"

mkdir -p "$AIPASS_PROFILE_DIR"
chmod 700 "$AIPASS_PROFILE_DIR"

find_chrome() {
  if [[ -n "${AIPASS_CHROME_BIN:-}" ]]; then
    if [[ -x "$AIPASS_CHROME_BIN" ]]; then
      printf '%s\n' "$AIPASS_CHROME_BIN"
      return 0
    fi
    echo "AIPASS_CHROME_BIN is not executable: $AIPASS_CHROME_BIN" >&2
    return 1
  fi
  local base="${PLAYWRIGHT_BROWSERS_PATH:-$HOME/.cache/ms-playwright}"
  local candidate candidates=()
  shopt -s nullglob
  for candidate in \
    "$base"/chromium-*/chrome-linux64/chrome \
    "$base"/chromium-*/chrome-linux/chrome; do
    [[ -x "$candidate" ]] && candidates+=("$candidate")
  done
  shopt -u nullglob
  if [[ ${#candidates[@]} -gt 0 ]]; then
    printf '%s\n' "${candidates[@]}" | sort -V | tail -n 1
    return 0
  fi
  return 1
}

CHROME_BIN="$(find_chrome)" || {
  echo "Could not find Playwright Chromium binary under ${PLAYWRIGHT_BROWSERS_PATH:-$HOME/.cache/ms-playwright}" >&2
  exit 1
}

DISP_NUM="${AIPASS_DISPLAY#:}"
DISP_NUM="${DISP_NUM%%.*}"
rm -f "/tmp/.X${DISP_NUM}-lock"

XVFB_PID=""
CHROME_PID=""
STOPPING=0

cleanup() {
  trap - EXIT INT TERM
  [[ -n "$CHROME_PID" ]] && kill -TERM "$CHROME_PID" 2>/dev/null || true
  [[ -n "$XVFB_PID" ]] && kill -TERM "$XVFB_PID" 2>/dev/null || true
  wait 2>/dev/null || true
}

trap 'STOPPING=1; cleanup; exit 0' INT TERM
trap cleanup EXIT

Xvfb "$AIPASS_DISPLAY" -screen 0 1280x900x24 -nolisten tcp &
XVFB_PID=$!

X_SOCKET="/tmp/.X11-unix/X${DISP_NUM}"
for _ in $(seq 1 50); do
  [[ -S "$X_SOCKET" ]] && break
  kill -0 "$XVFB_PID" 2>/dev/null || { echo "Xvfb exited unexpectedly" >&2; exit 1; }
  sleep 0.1
done
[[ -S "$X_SOCKET" ]] || { echo "Timed out waiting for $X_SOCKET" >&2; exit 1; }

rm -f "$AIPASS_PROFILE_DIR/SingletonLock" "$AIPASS_PROFILE_DIR/SingletonSocket" "$AIPASS_PROFILE_DIR/SingletonCookie"

CHROME_ARGS=()
if [[ -n "${AIPASS_CHROME_ARGS:-}" ]]; then
  read -r -a CHROME_ARGS <<< "$AIPASS_CHROME_ARGS"
fi

DISPLAY="$AIPASS_DISPLAY" "$CHROME_BIN" \
  --load-extension="$AIPASS_APP_DIR/extension" \
  --disable-extensions-except="$AIPASS_APP_DIR/extension" \
  --user-data-dir="$AIPASS_PROFILE_DIR" \
  --disable-dev-shm-usage \
  --disable-gpu \
  --disable-background-timer-throttling \
  --disable-renderer-backgrounding \
  --no-first-run \
  --no-default-browser-check \
  "${CHROME_ARGS[@]}" \
  "https://de.aipass.net/chat#opencode-aipass" &
CHROME_PID=$!

STATUS=0
wait -n "$XVFB_PID" "$CHROME_PID" || STATUS=$?
if [[ "$STOPPING" -eq 0 ]]; then
  echo "A critical process exited (status=$STATUS); stopping." >&2
  cleanup
  [[ "$STATUS" -ne 0 ]] || STATUS=1
  exit "$STATUS"
fi
