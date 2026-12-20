#!/usr/bin/env python3
"""OpenCode V2 backend for T3 Code: local router on loopback 47837 (remote upstream primary with
pre-send-only local browser fallback) and isolated V2 `serve` on loopback 4098. Controlled by mobile.ps1
over stdin (`stop` or EOF) and stdout (one JSON event per line)."""
import asyncio
import errno
import json
import os
import signal
import sys
from pathlib import Path

import bridge
import v2shim
from upstream import UpstreamRouter, load_upstream

HERE = Path(__file__).resolve().parent
V2_PORT = 4098  # V1 used 4097 and the user's own server 4096
OFF = {"0", "off", "false", "no"}  # OPENCODE_AIPASS_CREDIT_FOOTER=0 turns the answer footer off


class MobileStore(bridge.Store):
    """Own stable server password (private dir), sharing extension trust with desktop-trust.json."""

    def __init__(self, root, shared):
        super().__init__(root)
        self.shared = shared

    def trust(self):
        return self.shared.trust()

    def remember(self, sid, secret):
        self.shared.remember(sid, secret)

    def forget(self):
        self.shared.forget()


def default_mobile_store():
    state = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
    return MobileStore(state / "opencode-aipass-mobile", bridge.default_store())


async def run(store=None, port=bridge.DESKTOP_PORT, serve_port=V2_PORT, exe=None, out=bridge.emit,
              listen=bridge.watch_stdin, credits=False):
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    store, exe = store or default_mobile_store(), str(exe or HERE / "v2shim.py")
    if v2shim.resolve_opencode_bin() is None:
        out(event="error", reason="v2-not-found")
        return 1
    if not os.access(exe, os.X_OK):
        out(event="error", reason="shim-missing")
        return 1
    try:  # no self-upgrade, even if the shim's own switch is renamed in some V2 release
        config = json.loads(os.environ.get("OPENCODE_CONFIG_CONTENT") or "{}")
    except ValueError:
        config = {}
    os.environ["OPENCODE_CONFIG_CONTENT"] = json.dumps({**config, "autoupdate": False})
    store.password()

    def tap(**event):
        event.pop("password", None)  # never expose the server password to the launcher pipe
        out(**event)

    cfg = load_upstream(store.root)
    router = UpstreamRouter(cfg) if cfg else None
    commands = asyncio.ensure_future(listen(stop))
    try:
        # credits: the answer footer (env opt-out) and the monitor socket; only the real launcher turns them on
        footer = credits and os.environ.get("OPENCODE_AIPASS_CREDIT_FOOTER", "1").strip().lower() not in OFF
        return await bridge.desktop(store, port, serve_port, exe, stop, tap, footer=footer,
                                    credit_socket=store.root / "credit.sock" if credits else None,
                                    upstream=router)
    except OSError as error:
        out(event="error", reason="bridge-port-busy" if error.errno == errno.EADDRINUSE else "os-error")
        return 1
    finally:
        commands.cancel()


if __name__ == "__main__":
    os.chdir(Path.home())  # never start in a project or /mnt/c
    try:
        sys.exit(asyncio.run(run(credits=True)))
    except KeyboardInterrupt:
        sys.exit(130)
