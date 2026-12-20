"""Desktop mode: private state, opt-in trust, the dedicated bridge and its lifetime. Offline, ephemeral ports."""
import asyncio
import hashlib
import hmac
import json
import os
import socket
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from uuid import uuid4

from aiohttp import ClientSession
from aiohttp.test_utils import AioHTTPTestCase, TestClient, TestServer

from bridge import DESKTOP_PORT, PORT, RESUME_WINDOW, SERVE_PORT, Bridge, Store, application, config_for, desktop

STATE = {"models": ["mock", "other"], "selected": "mock"}
ORIGIN = "chrome-extension://" + "a" * 32
HERE = Path(__file__).resolve().parent.parent


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def mode(path):
    return stat.S_IMODE(Path(path).stat().st_mode)


class StoreTests(unittest.TestCase):
    def test_private_stable_and_forgettable(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "state")
            credential = store.password()
            self.assertGreaterEqual(len(credential), 43)
            self.assertEqual(Store(store.root).password(), credential)
            self.assertEqual(mode(store.root), 0o700)
            self.assertEqual(mode(store.root / "server-password"), 0o600)
            self.assertIsNone(store.trust())
            sid, secret = uuid4().hex, "s" * 43
            store.remember(sid, secret)
            self.assertEqual(mode(store.root / "desktop-trust.json"), 0o600)
            self.assertEqual(store.trust(), (sid, secret))
            (store.root / "server-password").chmod(0o644)  # loosened by something else: repaired, not changed
            self.assertEqual(store.password(), credential)
            self.assertEqual(mode(store.root / "server-password"), 0o600)
            store.forget()
            store.forget()
            self.assertIsNone(store.trust())
            for junk in ("", "[]", "{}", '{"sid":"x","secret":"y"}', json.dumps({"sid": sid, "secret": 5})):
                (store.root / "desktop-trust.json").write_text(junk)
                self.assertIsNone(store.trust(), junk)
            (store.root / "server-password").write_text("short")  # too weak to keep
            self.assertNotEqual(store.password(), "short")

    def test_desktop_never_shares_the_cli_ports(self):
        self.assertEqual((PORT, DESKTOP_PORT, SERVE_PORT), (47836, 47837, 4097))
        bridge = Bridge(port=DESKTOP_PORT)
        self.assertIn(":47837/v1", config_for(bridge)["provider"]["aipass"]["options"]["baseURL"])
        self.assertIn(":47836/v1", config_for(Bridge())["provider"]["aipass"]["options"]["baseURL"])


class TrustTests(AioHTTPTestCase):
    async def get_application(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name) / "state")
        self.bridge = Bridge(port=DESKTOP_PORT, store=self.store)
        return application(self.bridge)

    async def pair(self, client=None, bridge=None, **extra):
        client, bridge = client or self.client, bridge or self.bridge
        ws = await client.ws_connect("/extension", origin=ORIGIN)
        await ws.send_json({"pair": bridge.pin, **extra})
        hello = await ws.receive_json(timeout=2)
        await ws.send_json({"state": STATE})
        await asyncio.wait_for(bridge.ready.wait(), 2)
        return ws, hello

    async def until(self, condition):
        async def poll():
            while not condition():
                await asyncio.sleep(0.01)
        await asyncio.wait_for(poll(), 2)

    async def test_trust_is_saved_only_when_the_user_asks_and_revoked_otherwise(self):
        ws, hello = await self.pair()  # no tick: nothing stored
        self.assertIsNone(self.store.trust())
        self.assertFalse(self.bridge.persisted)
        await ws.close()
        await self.until(lambda: not self.bridge.ready.is_set())
        ws, hello = await self.pair(remember=True)
        self.assertEqual(self.store.trust(), (hello["sid"], hello["secret"]))
        self.assertNotIn(self.bridge.pin, (self.store.root / "desktop-trust.json").read_text())
        self.assertTrue(self.bridge.persisted)
        await ws.close()
        await self.until(lambda: not self.bridge.ready.is_set())
        ws, _ = await self.pair(remember=False)  # a later unticked pairing opts out again
        self.assertIsNone(self.store.trust())
        self.assertFalse(self.bridge.persisted)
        await ws.close()

    async def test_forget_message_revokes_trust(self):
        ws, _ = await self.pair(remember=True)
        self.assertTrue(self.store.trust())
        await ws.send_json({"forget": True})
        await self.until(lambda: self.store.trust() is None)
        self.assertFalse(self.bridge.persisted)
        await ws.close()

    async def test_pair_message_is_strict(self):
        for auth in ({"pair": self.bridge.pin, "remember": "yes"}, {"pair": self.bridge.pin, "x": 1},
                     {"pair": "wrong", "remember": True}):
            ws = await self.client.ws_connect("/extension", origin=ORIGIN)
            await ws.send_json(auth)
            self.assertEqual((await ws.receive()).data, 1008)
        self.assertIsNone(self.store.trust())

    async def test_remembered_extension_resumes_after_a_bridge_restart_beyond_the_window(self):
        ws, hello = await self.pair(remember=True)
        await ws.close()
        again = Bridge(port=DESKTOP_PORT, store=self.store)  # the launcher started again
        again.lost -= 10 * RESUME_WINDOW
        self.assertTrue(again.persisted)
        async with TestClient(TestServer(application(again))) as client:
            ws = await client.ws_connect("/extension", origin=ORIGIN)
            await ws.send_json({"resume": hello["sid"], "nonce": "nonce-123"})
            challenge = await ws.receive_json(timeout=2)
            mac = lambda role, a, b: hmac.new(hello["secret"].encode(), f"{role}|{a}|{b}".encode(),
                                              hashlib.sha256).hexdigest()
            self.assertEqual(challenge["proof"], mac("bridge", "nonce-123", challenge["challenge"]))
            self.assertNotIn(hello["secret"], json.dumps(challenge))
            await ws.send_json({"proof": mac("ext", challenge["challenge"], "nonce-123")})
            self.assertEqual(await ws.receive_json(timeout=2), {"pinned": None})
            await ws.send_json({"state": STATE})
            await asyncio.wait_for(again.ready.wait(), 2)
            await ws.close()
            bad = await client.ws_connect("/extension", origin=ORIGIN)  # wrong proof never gets in
            await bad.send_json({"resume": hello["sid"], "nonce": "nonce-456"})
            await bad.receive_json(timeout=2)
            await bad.send_json({"proof": "0" * 64})
            self.assertEqual((await bad.receive()).data, 1008)

    async def test_cli_bridge_ignores_remember_and_has_no_trust_file(self):
        cli = Bridge()
        async with TestClient(TestServer(application(cli))) as client:
            ws = await client.ws_connect("/extension", origin=ORIGIN)
            await ws.send_json({"pair": cli.pin, "remember": True})
            self.assertEqual((await ws.receive()).data, 1008)
        self.assertFalse(cli.persisted)


FAKE_SERVE = """#!{python}
import os, socket, sys, time
args = sys.argv
port = int(args[args.index("--port") + 1])
open({log!r}, "w").write(repr({{"argv": args, "password": os.environ.get("OPENCODE_SERVER_PASSWORD"),
                               "config": os.environ.get("OPENCODE_CONFIG_CONTENT")}}))
server = socket.socket()
server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
server.bind(("127.0.0.1", port))
server.listen()
time.sleep(60)
"""


class DesktopRunTests(unittest.IsolatedAsyncioTestCase):
    async def start(self, stop, store, serve_port, exe):
        events = []
        port = free_port()
        task = asyncio.create_task(desktop(store, port, serve_port, exe, stop, lambda **e: events.append(e)))
        await self.until(lambda: events)
        return port, events, task

    async def until(self, condition):
        async def poll():
            while not condition():
                await asyncio.sleep(0.02)
        await asyncio.wait_for(poll(), 5)

    async def test_serve_starts_after_pairing_with_a_private_password_and_stops_with_the_launcher(self):
        with tempfile.TemporaryDirectory() as tmp:
            log, exe = Path(tmp) / "serve.log", Path(tmp) / "opencode"
            exe.write_text(FAKE_SERVE.format(python=sys.executable, log=str(log)))
            exe.chmod(0o700)
            store, stop, serve_port = Store(Path(tmp) / "state"), asyncio.Event(), free_port()
            port, events, task = await self.start(stop, store, serve_port, str(exe))
            listening = events[0]
            self.assertEqual((listening["event"], listening["port"], listening["serve"], listening["trusted"]),
                             ("listening", port, serve_port, False))
            self.assertEqual(listening["password"], store.password())
            self.assertGreaterEqual(len(listening["password"]), 43)
            self.assertFalse(log.exists())  # nothing is served before the extension pairs

            async with ClientSession() as http:
                ws = await http.ws_connect(f"http://127.0.0.1:{port}/extension", headers={"Origin": ORIGIN})
                await ws.send_json({"pair": listening["pin"], "remember": True})
                await ws.receive_json(timeout=2)
                await ws.send_json({"state": STATE})
                await self.until(lambda: {"event": "serving", "port": serve_port} in events)
                self.assertIn({"event": "extension", "connected": True}, events)
                seen = eval(log.read_text())
                self.assertEqual(seen["password"], listening["password"])
                self.assertEqual(seen["argv"][1:], ["serve", "--hostname", "127.0.0.1", "--port", str(serve_port)])
                self.assertNotIn(listening["password"], " ".join(seen["argv"]))
                self.assertIn(f":{port}/v1", seen["config"])
                self.assertNotIn(listening["pin"], seen["config"])
                self.assertTrue(store.trust())
                self.assertEqual(mode(store.root / "server-password"), 0o600)
                stop.set()  # the launcher closed stdin
                self.assertEqual(await asyncio.wait_for(task, 8), 0)
            self.assertEqual(events[-1], {"event": "stopped", "code": 0})
            for gone in (serve_port, port):  # serve and bridge are really gone
                with self.assertRaises(OSError):
                    socket.create_connection(("127.0.0.1", gone), timeout=0.5)

    async def test_trusted_start_is_reported_and_a_busy_serve_port_is_never_adopted(self):
        with tempfile.TemporaryDirectory() as tmp:
            store, stop = Store(Path(tmp) / "state"), asyncio.Event()
            store.remember(uuid4().hex, "k" * 43)
            squatter = await asyncio.start_server(lambda r, w: w.close(), "127.0.0.1", 0)
            busy = squatter.sockets[0].getsockname()[1]
            port, events, task = await self.start(stop, store, busy, "/nonexistent/opencode")
            self.assertTrue(events[0]["trusted"])
            async with ClientSession() as http:
                ws = await http.ws_connect(f"http://127.0.0.1:{port}/extension", headers={"Origin": ORIGIN})
                await ws.send_json({"pair": events[0]["pin"]})
                await ws.receive_json(timeout=2)
                await ws.send_json({"state": STATE})
                self.assertEqual(await asyncio.wait_for(task, 8), 1)
            self.assertIn({"event": "error", "reason": "port-busy", "port": busy}, events)
            self.assertFalse(store.trust())  # the unticked pairing revoked the old trust
            squatter.close()


class LifetimeTests(unittest.TestCase):
    CODE = ("import asyncio, sys; sys.path.insert(0, %r)\n"
            "from bridge import watch_stdin\n"
            "async def main():\n"
            "    stop = asyncio.Event(); task = asyncio.ensure_future(watch_stdin(stop))\n"
            "    print('up', flush=True); await asyncio.wait_for(stop.wait(), 10); print('stopped')\n"
            "asyncio.run(main())") % str(HERE)

    def run_with(self, *lines, close=True):
        import subprocess
        proc = subprocess.Popen([sys.executable, "-c", self.CODE], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.assertEqual(proc.stdout.readline().strip(), "up")
        for line in lines:
            proc.stdin.write(line)
            proc.stdin.flush()
        if close:
            proc.stdin.close()
        return proc.stdout.read().strip()

    def test_stop_line_or_a_closed_pipe_ends_the_session(self):
        self.assertEqual(self.run_with("noise\n", "stop\n", close=False), "stopped")  # after "stop" the pipe may stay open
        self.assertEqual(self.run_with(), "stopped")  # launcher died: EOF

    def test_die_with_parent_is_noop_on_non_linux(self):
        import bridge
        with mock.patch.object(sys, "platform", "darwin"), \
                mock.patch("ctypes.CDLL", side_effect=AssertionError("prctl must not run on non-Linux")):
            bridge.die_with_parent()


if __name__ == "__main__":
    unittest.main()
