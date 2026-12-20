#!/usr/bin/env bash
set -euo pipefail

AIPASS_DISPLAY="${AIPASS_DISPLAY:-:98}"
XDG_STATE_HOME="${XDG_STATE_HOME:-/data/state}"
AIPASS_PROFILE_DIR="${AIPASS_PROFILE_DIR:-/data/chrome-profile}"
PLAYWRIGHT_BROWSERS_PATH="${PLAYWRIGHT_BROWSERS_PATH:-/ms-playwright}"

export AIPASS_DISPLAY XDG_STATE_HOME AIPASS_PROFILE_DIR PLAYWRIGHT_BROWSERS_PATH

mkdir -p "$XDG_STATE_HOME" "$AIPASS_PROFILE_DIR"
chmod 700 "$XDG_STATE_HOME" "$AIPASS_PROFILE_DIR"

find_chrome() {
  local base="$PLAYWRIGHT_BROWSERS_PATH"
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
  echo "Could not find Playwright Chromium binary under $PLAYWRIGHT_BROWSERS_PATH" >&2
  exit 1
}

DISP_NUM="${AIPASS_DISPLAY#:}"
DISP_NUM="${DISP_NUM%%.*}"
rm -f "/tmp/.X${DISP_NUM}-lock"

PIDS=()
STOPPING=0

cleanup() {
  local pid
  for pid in "${PIDS[@]}"; do
    kill -TERM "$pid" 2>/dev/null || true
  done
  wait "${PIDS[@]}" 2>/dev/null || true
}

trap 'STOPPING=1; cleanup; exit 0' INT TERM

Xvfb "$AIPASS_DISPLAY" -screen 0 1280x900x24 -nolisten tcp &
XVFB_PID=$!
PIDS+=("$XVFB_PID")

X_SOCKET="/tmp/.X11-unix/X${DISP_NUM}"
for _ in $(seq 1 50); do
  [[ -S "$X_SOCKET" ]] && break
  kill -0 "$XVFB_PID" 2>/dev/null || { echo "Xvfb exited unexpectedly" >&2; exit 1; }
  sleep 0.1
done
[[ -S "$X_SOCKET" ]] || { echo "Timed out waiting for $X_SOCKET" >&2; cleanup; exit 1; }

rm -f "$AIPASS_PROFILE_DIR/SingletonLock" "$AIPASS_PROFILE_DIR/SingletonSocket" "$AIPASS_PROFILE_DIR/SingletonCookie"

DISPLAY="$AIPASS_DISPLAY" "$CHROME_BIN" \
  --load-extension=/app/extension \
  --disable-extensions-except=/app/extension \
  --user-data-dir="$AIPASS_PROFILE_DIR" \
  --no-sandbox \
  --disable-dev-shm-usage \
  --disable-gpu \
  --disable-background-timer-throttling \
  --disable-renderer-backgrounding \
  --no-first-run \
  --no-default-browser-check \
  "https://de.aipass.net/chat#opencode-aipass" &
CHROME_PID=$!
PIDS+=("$CHROME_PID")

EXTRA_ARGS=()
if [[ -n "${AIPASS_BRIDGE_ARGS:-}" ]]; then
  read -r -a EXTRA_ARGS <<< "$AIPASS_BRIDGE_ARGS"
fi

python3 /app/bridge.py --server --host 0.0.0.0 --port 47838 --extension-port 47837 --footer "${EXTRA_ARGS[@]}" &
BRIDGE_PID=$!
PIDS+=("$BRIDGE_PID")

STATUS=0
wait -n "${PIDS[@]}" || STATUS=$?
if [[ "$STOPPING" -eq 0 ]]; then
  echo "A critical process exited (status=$STATUS); stopping container." >&2
  cleanup
  [[ "$STATUS" -ne 0 ]] || STATUS=1
  exit "$STATUS"
fi
