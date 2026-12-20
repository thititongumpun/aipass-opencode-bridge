#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP_DIR="${AIPASS_INSTALL_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/aipass-opencode-bridge}"
BIN_DIR="${AIPASS_BIN_DIR:-$HOME/.local/bin}"

py_ok() {
    [[ -x "$1" ]] && "$1" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' >/dev/null 2>&1
}

PYTHON_BIN=""
if [[ -n "${PYTHON:-}" ]]; then
    if command -v "$PYTHON" >/dev/null 2>&1; then
        PYTHON_BIN="$(command -v "$PYTHON")"
    else
        PYTHON_BIN="$PYTHON"
    fi
    py_ok "$PYTHON_BIN" || {
        echo "Error: PYTHON ($PYTHON) must be an executable Python 3.11+ interpreter." >&2
        exit 1
    }
else
    for name in python3 python3.14 python3.13 python3.12 python3.11; do
        if candidate="$(command -v "$name" 2>/dev/null)" && py_ok "$candidate"; then
            PYTHON_BIN="$candidate"
            break
        fi
        for dir in /opt/homebrew/bin /usr/local/bin; do
            if py_ok "$dir/$name"; then
                PYTHON_BIN="$dir/$name"
                break 2
            fi
        done
    done
fi

if [[ -z "$PYTHON_BIN" ]]; then
    echo "Error: Python 3.11+ is required (checked python3, python3.14..3.11 in PATH, /opt/homebrew/bin, /usr/local/bin)." >&2
    exit 1
fi

mkdir -p "$APP_DIR/extension" "$BIN_DIR"
for f in bridge.py protocol.py upstream.py mobile.py v2shim.py credit.py requirements.txt; do
    cp "$REPO_ROOT/$f" "$APP_DIR/$f"
done
cp -R "$REPO_ROOT/extension/." "$APP_DIR/extension/"
chmod +x "$APP_DIR/bridge.py" "$APP_DIR/mobile.py" "$APP_DIR/v2shim.py" "$APP_DIR/credit.py"

if [[ "${AIPASS_SKIP_PIP:-0}" != "1" ]]; then
    if [[ ! -d "$APP_DIR/.venv" ]]; then
        "$PYTHON_BIN" -m venv "$APP_DIR/.venv"
    fi
    "$APP_DIR/.venv/bin/pip" install -q -r "$APP_DIR/requirements.txt"
fi

write_wrapper() {
    local name="$1" target="$2" escaped_dir
    printf -v escaped_dir '%q' "$APP_DIR"
    cat > "$BIN_DIR/$name" <<EOF
#!/usr/bin/env bash
APP_DIR=${escaped_dir}
exec "\$APP_DIR/.venv/bin/python" "\$APP_DIR/${target}" "\$@"
EOF
    chmod +x "$BIN_DIR/$name"
}

write_wrapper opencode-aipass bridge.py
write_wrapper aipass-bridge mobile.py
write_wrapper aipass-credit credit.py

cat <<EOF
Installed aipass-opencode-bridge to: $APP_DIR
Wrappers written to: $BIN_DIR (opencode-aipass, aipass-bridge, aipass-credit)

Next steps:
  1. Load $APP_DIR/extension in chrome://extensions (Developer mode -> Load unpacked)
  2. Open https://de.aipass.net/chat and sign in
  3. Run 'opencode-aipass' (OpenCode CLI/Web/Serve) or 'aipass-bridge' (T3 Code backend)
EOF

case ":$PATH:" in
    *":$BIN_DIR:"*) ;;
    *)
        echo ""
        echo "Note: $BIN_DIR is not in PATH. Add it to your shell profile, e.g.:"
        echo "  export PATH=\"$BIN_DIR:\$PATH\""
        ;;
esac
