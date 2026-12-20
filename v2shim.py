#!/usr/bin/env python3
"""The `exe` mobile.py hands to bridge.spawn: runs the isolated OpenCode V2 build as `serve` only.
Translates OPENCODE_SERVER_PASSWORD (what bridge.desktop sets) to V2's OPENCODE_PASSWORD, points config, data,
state and cache at their own folders under v2/, and disables auto-update. No upgrade, no other subcommand,
loopback only. Replaces itself (exec), so bridge.py's parent-death signal and reaping still apply."""
import os
import shutil
import sys
from pathlib import Path

ROOT = Path.home() / ".local/share/opencode-aipass/v2"


def build_env(environ, root=ROOT):
    credential = environ.get("OPENCODE_SERVER_PASSWORD")
    if not credential:
        raise SystemExit("v2shim: refusing to serve without a password")
    env = {k: v for k, v in environ.items() if k != "OPENCODE_SERVER_PASSWORD"}
    env["OPENCODE_PASSWORD"] = credential
    env["OPENCODE_DISABLE_AUTOUPDATE"] = "1"
    for name in ("config", "data", "state", "cache"):
        folder = root / name
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        env[f"XDG_{name.upper()}_HOME"] = str(folder)
    return env


def check(argv):
    host = argv[argv.index("--hostname") + 1] if "--hostname" in argv[:-1] else None
    if argv[:1] != ["serve"] or host != "127.0.0.1":
        raise SystemExit("v2shim: only `serve --hostname 127.0.0.1 ...` is allowed")


def resolve_opencode_bin(root=ROOT, environ=None):
    """Find OpenCode binary: OPENCODE_BIN override -> root/bin/opencode -> PATH."""
    env = os.environ if environ is None else environ
    if override := env.get("OPENCODE_BIN"):
        p = Path(override)
        return p if p.is_file() and os.access(p, os.X_OK) else None
    isolated = Path(root) / "bin/opencode"
    if isolated.is_file() and os.access(isolated, os.X_OK):
        return isolated
    found = shutil.which("opencode", path=env.get("PATH", ""))
    return Path(found) if found else None


def main(argv, environ, root=ROOT, execve=os.execve):
    check(argv)
    binary = resolve_opencode_bin(root, environ)
    if binary is None:
        raise SystemExit("v2shim: opencode binary not found")
    execve(binary, [str(binary), *argv], build_env(environ, root))


if __name__ == "__main__":
    main(sys.argv[1:], os.environ)
