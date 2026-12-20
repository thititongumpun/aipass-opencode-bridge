#!/usr/bin/env bash
set -euo pipefail

INSTALL_DEPS=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --install-deps)
      INSTALL_DEPS=1
      shift
      ;;
    *)
      echo "Usage: $0 [--install-deps]" >&2
      exit 2
      ;;
  esac
done

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
APP_DIR="${AIPASS_APP_DIR:-$HOME/.local/share/aipass-bridge}"
BIN_DIR="${AIPASS_BIN_DIR:-$HOME/.local/bin}"
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
STATE_DIR="${XDG_STATE_HOME:-$HOME/.local/state}/opencode-aipass-server"

MISSING=()
for cmd in python3 Xvfb x11vnc websockify; do
  command -v "$cmd" >/dev/null 2>&1 || MISSING+=("$cmd")
done
if command -v python3 >/dev/null 2>&1; then
  python3 -c 'import ensurepip' >/dev/null 2>&1 || MISSING+=("python3-venv")
fi
[[ -d /usr/share/novnc ]] || MISSING+=("/usr/share/novnc")

if [[ ${#MISSING[@]} -gt 0 ]]; then
  if [[ "$INSTALL_DEPS" -eq 1 ]]; then
    sudo apt-get update
    sudo apt-get install -y python3-venv xvfb x11vnc websockify novnc
  else
    echo "Missing system dependencies: ${MISSING[*]}" >&2
    echo "Install them with:" >&2
    echo "  sudo apt-get install -y python3-venv xvfb x11vnc websockify novnc" >&2
    echo "  sudo \"$APP_DIR/.venv/bin/playwright\" install-deps chromium" >&2
    echo "(or re-run this script with --install-deps)" >&2
    exit 1
  fi
fi

python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' || {
  echo "Error: Python 3.11+ is required (found $(python3 -V 2>&1))." >&2
  exit 1
}

mkdir -p "$APP_DIR/extension" "$BIN_DIR" "$UNIT_DIR"
cp "$REPO_ROOT/bridge.py" "$REPO_ROOT/protocol.py" "$REPO_ROOT/requirements.txt" "$APP_DIR/"
cp -R "$REPO_ROOT/extension/." "$APP_DIR/extension/"
cp "$SCRIPT_DIR/start-chrome.sh" "$APP_DIR/start-chrome.sh"
cp "$SCRIPT_DIR/aipass-vnc" "$BIN_DIR/aipass-vnc"
chmod +x "$APP_DIR/bridge.py" "$APP_DIR/start-chrome.sh" "$BIN_DIR/aipass-vnc"

if [[ ! -d "$APP_DIR/.venv" ]]; then
  python3 -m venv "$APP_DIR/.venv"
fi
"$APP_DIR/.venv/bin/pip" install -q -r "$APP_DIR/requirements.txt" playwright
"$APP_DIR/.venv/bin/playwright" install chromium
if [[ "$INSTALL_DEPS" -eq 1 ]]; then
  sudo "$APP_DIR/.venv/bin/playwright" install-deps chromium
fi

cp "$SCRIPT_DIR/aipass-bridge-server.service" "$SCRIPT_DIR/aipass-chrome.service" "$UNIT_DIR/"

if command -v systemctl >/dev/null 2>&1; then
  systemctl --user daemon-reload 2>/dev/null || true
fi

cat <<EOF
Installed aipass-opencode-bridge server to: $APP_DIR
noVNC helper installed to: $BIN_DIR/aipass-vnc
systemd user units installed to: $UNIT_DIR

Next steps:
  1. Ensure Chromium system libraries are installed (skip if you passed --install-deps):
       sudo "$APP_DIR/.venv/bin/playwright" install-deps chromium
  2. Keep user services running after logout:
       loginctl enable-linger "\$USER"
  3. Start services:
       systemctl --user enable --now aipass-bridge-server aipass-chrome
  4. Open noVNC over SSH to sign in to AiPASS and pair the extension:
       ssh -t -L 6080:127.0.0.1:6080 <user>@<server> ~/.local/bin/aipass-vnc
  5. Read pairing PIN and API key (never share or commit):
       cat "$STATE_DIR/pair-pin"
       cat "$STATE_DIR/api-key"
  6. Optional HTTPS exposure via Tailscale Serve:
       tailscale serve --bg http://127.0.0.1:47838
EOF
