#!/usr/bin/env bash
set -euo pipefail

AIPASS_DISPLAY="${AIPASS_DISPLAY:-:98}"
X11VNC_PID=""
WEBSOCKIFY_PID=""

stop_stale() {
  pkill -u "$(id -u)" -x websockify 2>/dev/null || true
  pkill -u "$(id -u)" -x x11vnc 2>/dev/null || true
}

cleanup() {
  trap - EXIT INT TERM HUP
  [[ -n "$WEBSOCKIFY_PID" ]] && kill -TERM "$WEBSOCKIFY_PID" 2>/dev/null || true
  [[ -n "$X11VNC_PID" ]] && kill -TERM "$X11VNC_PID" 2>/dev/null || true
  wait 2>/dev/null || true
}

trap cleanup EXIT INT TERM HUP
stop_stale

x11vnc -display "$AIPASS_DISPLAY" -localhost -rfbport 5900 -forever -shared -nopw &
X11VNC_PID=$!

websockify --web /usr/share/novnc 0.0.0.0:6080 127.0.0.1:5900 &
WEBSOCKIFY_PID=$!

echo "noVNC ready via host loopback tunnel: http://127.0.0.1:6080/vnc.html (Ctrl+C to stop)"
wait -n "$X11VNC_PID" "$WEBSOCKIFY_PID"
