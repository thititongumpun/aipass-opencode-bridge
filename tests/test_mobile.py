"""V2 T3-Code launcher: shared trust + own password, remote upstream routing + automatic local fallback,
V2 shim, and slim launcher files. Offline."""
import asyncio
import base64
import json
import os
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from uuid import uuid4

from aiohttp import ClientSession, web
from aiohttp.test_utils import TestServer

import bridge
import mobile
import upstream
import v2shim
from bridge import Store

REPO_ROOT = Path(__file__).resolve().parent.parent
STATE = {"models": ["mock", "other"], "selected": "mock"}
ORIGIN = "chrome-extension://" + "a" * 32
REMOTE_KEY = "r" * 43


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def mode(path):
    return stat.S_IMODE(Path(path).stat().st_mode)


class StoreTests(unittest.TestCase):
    def test_own_password_but_the_trusted_extension_is_shared_with_v1(self):
        with tempfile.TemporaryDirectory() as tmp:
            v1 = Store(Path(tmp) / "v1")
            store = mobile.MobileStore(Path(tmp) / "v2", v1)
            credential = store.password()
            self.assertNotEqual(credential, v1.password())
            self.assertEqual(store.password(), credential)
            self.assertEqual((mode(store.root), mode(store.root / "server-password")), (0o700, 0o600))
            self.assertIsNone(store.trust())
            sid, secret = uuid4().hex, "s" * 43
            store.remember(sid, secret)  # V2 pairing with "Remember" ...
            self.assertEqual(v1.trust(), (sid, secret))  # ... is what V1 trusts, and the other way round
            self.assertFalse((store.root / "desktop-trust.json").exists())
            v1.forget()
            self.assertIsNone(store.trust())
            v1.remember(sid, secret)
            store.forget()
            self.assertIsNone(v1.trust())

    def test_ports_never_collide_with_v1_or_the_users_server(self):
        self.assertEqual(mobile.V2_PORT, 4098)
        self.assertEqual(mobile.bridge.DESKTOP_PORT, 47837)


FAKE_V2 = """#!{python}
import json, os, sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
port = int(sys.argv[sys.argv.index("--port") + 1])
open({log!r}, "w").write(json.dumps({{"argv": sys.argv, "config": os.environ.get("OPENCODE_CONFIG_CONTENT")}}))
class H(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
    def log_message(self, *args):
        pass
ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
"""


class RunTests(unittest.IsolatedAsyncioTestCase):
    async def until(self, condition):
        async def poll():
            while not condition():
                await asyncio.sleep(0.02)
        await asyncio.wait_for(poll(), 5)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.v2 = self.root / "opencode"
        self.v2.write_text("#!/bin/sh\n")
        self.v2.chmod(0o700)
        patch = mock.patch.object(v2shim, "resolve_opencode_bin", return_value=self.v2)
        patch.start()
        self.addCleanup(patch.stop)
        self.resolve_patch = patch
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("OPENCODE_CONFIG_CONTENT", None)
        self.v1 = Store(self.root / "v1")
        self.store = mobile.MobileStore(self.root / "v2", self.v1)

    async def test_pairing_serving_and_stop(self):
        log, exe = self.root / "serve.log", self.root / "fake-v2"
        exe.write_text(FAKE_V2.format(python=sys.executable, log=str(log)))
        exe.chmod(0o700)
        events, stop_box = [], []

        async def listen(stop):
            stop_box.append(stop)
            await stop.wait()

        port, serve_port = free_port(), free_port()
        task = asyncio.create_task(mobile.run(self.store, port, serve_port, exe, lambda **e: events.append(e), listen))
        await self.until(lambda: events)
        listening = events[0]
        self.assertEqual((listening["event"], listening["port"], listening["serve"], listening["route"]),
                         ("listening", port, serve_port, "local"))
        self.assertNotIn("password", listening)
        self.assertNotIn(self.store.password(), json.dumps(events))
        async with ClientSession() as http:
            ws = await http.ws_connect(f"http://127.0.0.1:{port}/extension", headers={"Origin": ORIGIN})
            await ws.send_json({"pair": listening["pin"], "remember": True})
            await ws.receive_json(timeout=2)
            await ws.send_json({"state": STATE})
            await self.until(lambda: {"event": "serving", "port": serve_port} in events)
            self.assertTrue(self.v1.trust())
            seen = json.loads(log.read_text())
            self.assertEqual(seen["argv"][1:], ["serve", "--hostname", "127.0.0.1", "--port", str(serve_port)])
            config = json.loads(seen["config"])
            self.assertIs(config["autoupdate"], False)
            self.assertIn(f":{port}/v1", json.dumps(config))
            self.assertEqual(sorted(p.name for p in self.store.root.iterdir()), ["server-password"])
            self.assertEqual(mode(self.store.root), 0o700)
            stop_box[0].set()
            self.assertEqual(await asyncio.wait_for(task, 8), 0)
        self.assertEqual(events[-1], {"event": "stopped", "code": 0})
        for gone in (serve_port, port):
            with self.assertRaises(OSError):
                socket.create_connection(("127.0.0.1", gone), timeout=0.5)

    async def test_other_launcher_holding_the_bridge_port_is_reported_not_adopted(self):
        exe = self.root / "fake-v2"
        exe.write_text("#!/bin/sh\n")
        exe.chmod(0o700)
        squatter = await asyncio.start_server(lambda r, w: w.close(), "127.0.0.1", 0)
        busy, events = squatter.sockets[0].getsockname()[1], []

        async def listen(stop):
            await stop.wait()

        code = await asyncio.wait_for(mobile.run(self.store, busy, free_port(), exe, lambda **e: events.append(e), listen), 5)
        squatter.close()
        self.assertEqual(code, 1)
        self.assertIn({"event": "error", "reason": "bridge-port-busy"}, events)

    async def test_missing_v2_or_shim_is_a_clear_error(self):
        events = []
        with mock.patch.object(v2shim, "resolve_opencode_bin", return_value=None):
            self.assertEqual(await mobile.run(self.store, free_port(), free_port(), "/x", lambda **e: events.append(e), None), 1)
        self.assertEqual(await mobile.run(self.store, free_port(), free_port(), self.root / "nope", lambda **e: events.append(e), None), 1)
        self.assertEqual([e["reason"] for e in events], ["v2-not-found", "shim-missing"])

    async def test_mobile_run_uses_resolve_opencode_bin(self):
        self.resolve_patch.stop()
        log, exe = self.root / "serve.log", self.root / "fake-v2"
        exe.write_text(FAKE_V2.format(python=sys.executable, log=str(log)))
        exe.chmod(0o700)
        events, stop_box = [], []

        async def listen(stop):
            stop_box.append(stop)
            await stop.wait()

        with mock.patch.dict(os.environ, {"OPENCODE_BIN": str(self.v2)}):
            task = asyncio.create_task(
                mobile.run(self.store, free_port(), free_port(), exe, lambda **e: events.append(e), listen))
            await self.until(lambda: events)
            self.assertEqual(events[0]["event"], "listening")
            stop_box[0].set()
            self.assertEqual(await asyncio.wait_for(task, 8), 0)

        events.clear()
        with mock.patch.dict(os.environ, {"OPENCODE_BIN": str(self.root / "missing-opencode")}):
            code = await mobile.run(self.store, free_port(), free_port(), exe, lambda **e: events.append(e), listen)
        self.assertEqual(code, 1)
        self.assertEqual(events, [{"event": "error", "reason": "v2-not-found"}])
        self.resolve_patch.start()


class UpstreamRoutingTests(unittest.IsolatedAsyncioTestCase):
    async def until(self, condition):
        async def poll():
            while not condition():
                await asyncio.sleep(0.02)
        await asyncio.wait_for(poll(), 5)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.v2 = self.root / "opencode"
        self.v2.write_text("#!/bin/sh\n")
        self.v2.chmod(0o700)
        patch = mock.patch.object(v2shim, "resolve_opencode_bin", return_value=self.v2)
        patch.start()
        self.addCleanup(patch.stop)
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("OPENCODE_CONFIG_CONTENT", None)
        self.v1 = Store(self.root / "v1")
        self.store = mobile.MobileStore(self.root / "v2", self.v1)
        self.store.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.log = self.root / "serve.log"
        self.exe = self.root / "fake-v2"
        self.exe.write_text(FAKE_V2.format(python=sys.executable, log=str(self.log)))
        self.exe.chmod(0o700)

    def write_upstream(self, urls):
        p = self.store.root / "upstream.json"
        p.write_text(json.dumps({"urls": urls, "key": REMOTE_KEY, "connect_timeout": 0.5}))
        p.chmod(0o600)

    async def start_mock_remote(self):
        async def models_h(req):
            if req.headers.get("Authorization") != "Bearer " + REMOTE_KEY:
                return web.Response(status=401)
            return web.json_response({"object": "list", "data": [
                {"id": "extension"}, {"id": "mock"}, {"id": "remote-only"}]})

        async def chat_h(req):
            if req.headers.get("Authorization") != "Bearer " + REMOTE_KEY:
                return web.Response(status=401)
            return web.json_response({
                "id": "chatcmpl-remote", "object": "chat.completion", "created": 1, "model": "mock",
                "choices": [{"index": 0, "message": {"role": "assistant", "content": "remote-reply\n\nAiPASS · remote footer"},
                             "finish_reason": "stop"}],
            })

        async def credit_h(req):
            if req.headers.get("Authorization") != "Bearer " + REMOTE_KEY:
                return web.Response(status=401)
            return web.json_response({"credits": {"available": 42.0, "limit": 100.0, "decimals": 1}, "selected": "mock"})

        app = web.Application()
        app.router.add_get("/v1/models", models_h)
        app.router.add_post("/v1/chat/completions", chat_h)
        app.router.add_get("/v1/credit", credit_h)
        srv = TestServer(app)
        await srv.start_server()
        return srv, str(srv.make_url("")).rstrip("/")

    async def test_remote_startup_starts_opencode_without_local_extension(self):
        srv, remote_url = await self.start_mock_remote()
        self.addAsyncCleanup(srv.close)
        self.write_upstream([remote_url])

        events, stop_box = [], []

        async def listen(stop):
            stop_box.append(stop)
            await stop.wait()

        port, serve_port = free_port(), free_port()
        task = asyncio.create_task(mobile.run(self.store, port, serve_port, self.exe,
                                              lambda **e: events.append(e), listen, credits=True))
        await self.until(lambda: {"event": "serving", "port": serve_port} in events)

        listening = next(e for e in events if e["event"] == "listening")
        self.assertEqual(listening["route"], "remote")
        self.assertEqual(listening["upstream"], remote_url)
        self.assertIn({"event": "route", "mode": "remote", "upstream": remote_url}, events)

        cfg = json.loads(json.loads(self.log.read_text())["config"])
        local_key = cfg["provider"]["aipass"]["options"]["apiKey"]
        self.assertIn("remote-only", cfg["provider"]["aipass"]["models"])

        async with ClientSession() as http:
            async with http.post(f"http://127.0.0.1:{port}/v1/chat/completions",
                                 headers={"Authorization": "Bearer " + local_key},
                                 json={"model": "mock", "messages": [{"role": "user", "content": "hi"}], "stream": False}) as r:
                self.assertEqual(r.status, 200)
                content = (await r.json())["choices"][0]["message"]["content"]
                self.assertEqual(content.count("AiPASS"), 1)
                self.assertIn("remote-reply", content)

        stop_box[0].set()
        self.assertEqual(await asyncio.wait_for(task, 8), 0)

    async def test_unreachable_upstream_falls_back_to_local_at_startup(self):
        self.write_upstream([f"http://127.0.0.1:{free_port()}"])
        events, stop_box = [], []

        async def listen(stop):
            stop_box.append(stop)
            await stop.wait()

        port, serve_port = free_port(), free_port()
        task = asyncio.create_task(mobile.run(self.store, port, serve_port, self.exe,
                                              lambda **e: events.append(e), listen))
        await self.until(lambda: any(e["event"] == "listening" for e in events))
        listening = next(e for e in events if e["event"] == "listening")
        self.assertEqual(listening["route"], "local")
        await asyncio.sleep(0.15)
        self.assertFalse(any(e["event"] == "serving" for e in events))

        async with ClientSession() as http:
            ws = await http.ws_connect(f"http://127.0.0.1:{port}/extension", headers={"Origin": ORIGIN})
            await ws.send_json({"pair": listening["pin"], "remember": True})
            await ws.receive_json(timeout=2)
            await ws.send_json({"state": STATE, "caps": ["stream", "credit"]})
            await self.until(lambda: {"event": "serving", "port": serve_port} in events)
            cfg = json.loads(json.loads(self.log.read_text())["config"])
            local_key = cfg["provider"]["aipass"]["options"]["apiKey"]

            async def bot():
                async for msg in ws:
                    d = msg.json()
                    if "prompt" in d:
                        await ws.send_json({"id": d["id"], "text": "local-ok"})

            bot_task = asyncio.create_task(bot())
            try:
                async with http.post(f"http://127.0.0.1:{port}/v1/chat/completions",
                                     headers={"Authorization": "Bearer " + local_key},
                                     json={"model": "mock", "messages": [{"role": "user", "content": "hi"}], "stream": False}) as r:
                    self.assertEqual(r.status, 200)
                    self.assertEqual((await r.json())["choices"][0]["message"]["content"], "local-ok")
            finally:
                await ws.close()
                await bot_task
        stop_box[0].set()
        self.assertEqual(await asyncio.wait_for(task, 8), 0)

    async def test_remote_start_then_upstream_loss_returns_thai_424_until_local_dia_connects(self):
        srv, remote_url = await self.start_mock_remote()
        self.write_upstream([remote_url])
        events, stop_box = [], []

        async def listen(stop):
            stop_box.append(stop)
            await stop.wait()

        port, serve_port = free_port(), free_port()
        task = asyncio.create_task(mobile.run(self.store, port, serve_port, self.exe,
                                              lambda **e: events.append(e), listen))
        await self.until(lambda: {"event": "serving", "port": serve_port} in events)
        listening = next(e for e in events if e["event"] == "listening")
        cfg = json.loads(json.loads(self.log.read_text())["config"])
        local_key = cfg["provider"]["aipass"]["options"]["apiKey"]

        # Shut down remote server; without local Dia, chat returns 424 Thai recovery message (not 400).
        await srv.close()
        async with ClientSession() as http:
            async with http.post(f"http://127.0.0.1:{port}/v1/chat/completions",
                                 headers={"Authorization": "Bearer " + local_key},
                                 json={"model": "mock", "messages": [{"role": "user", "content": "hi"}], "stream": False}) as r:
                self.assertEqual(r.status, 424)
                self.assertEqual((await r.json())["error"]["message"], upstream.FALLBACK_OFFLINE_MSG)
            self.assertIn({"event": "route", "mode": "local"}, events)

            # Now connect local Dia extension: next chat succeeds through Dia without restarting serve.
            ws = await http.ws_connect(f"http://127.0.0.1:{port}/extension", headers={"Origin": ORIGIN})
            await ws.send_json({"pair": listening["pin"], "remember": False})
            await ws.receive_json(timeout=2)
            await ws.send_json({"state": STATE, "caps": ["stream", "credit"]})
            await self.until(lambda: {"event": "extension", "connected": True} in events)

            async def bot():
                async for msg in ws:
                    d = msg.json()
                    if "prompt" in d:
                        await ws.send_json({"id": d["id"], "text": "fallback-dia-ok"})

            bot_task = asyncio.create_task(bot())
            try:
                async with http.post(f"http://127.0.0.1:{port}/v1/chat/completions",
                                     headers={"Authorization": "Bearer " + local_key},
                                     json={"model": "mock", "messages": [{"role": "user", "content": "hi"}], "stream": False}) as r:
                    self.assertEqual(r.status, 200)
                    self.assertEqual((await r.json())["choices"][0]["message"]["content"], "fallback-dia-ok")
            finally:
                await ws.close()
                await bot_task
        stop_box[0].set()
        self.assertEqual(await asyncio.wait_for(task, 8), 0)

    async def test_credit_socket_prefers_upstream_and_falls_back_to_local(self):
        srv, remote_url = await self.start_mock_remote()
        self.write_upstream([remote_url])
        events, stop_box = [], []

        async def listen(stop):
            stop_box.append(stop)
            await stop.wait()

        port, serve_port = free_port(), free_port()
        task = asyncio.create_task(mobile.run(self.store, port, serve_port, self.exe,
                                              lambda **e: events.append(e), listen, credits=True))
        await self.until(lambda: {"event": "serving", "port": serve_port} in events)
        listening = next(e for e in events if e["event"] == "listening")
        sock = self.store.root / "credit.sock"

        async def read_sock():
            r, w = await asyncio.open_unix_connection(str(sock))
            line = await asyncio.wait_for(r.readline(), 5)
            w.close()
            return json.loads(line.decode())

        self.assertEqual(await read_sock(), {
            "credits": {"available": 42.0, "limit": 100.0, "decimals": 1}, "selected": "mock"})

        # Stop remote, connect local Dia -> credit.sock falls back to local extension.
        await srv.close()
        async with ClientSession() as http:
            ws = await http.ws_connect(f"http://127.0.0.1:{port}/extension", headers={"Origin": ORIGIN})
            await ws.send_json({"pair": listening["pin"], "remember": False})
            await ws.receive_json(timeout=2)
            await ws.send_json({"state": STATE, "caps": ["stream", "credit"]})
            await self.until(lambda: {"event": "extension", "connected": True} in events)

            async def bot():
                async for msg in ws:
                    d = msg.json()
                    if d.get("op") == "credit":
                        await ws.send_json({"id": d["id"],
                                            "credits": {"available": 5.0, "limit": 10.0, "decimals": 1}})

            bot_task = asyncio.create_task(bot())
            try:
                self.assertEqual(await read_sock(), {
                    "credits": {"available": 5.0, "limit": 10.0, "decimals": 1}, "selected": "mock"})
            finally:
                await ws.close()
                await bot_task
        stop_box[0].set()
        self.assertEqual(await asyncio.wait_for(task, 8), 0)

    async def test_credit_socket_preserves_remote_unavailable_instead_of_masking_as_offline(self):
        async def models_h(req):
            return web.json_response({"object": "list", "data": [{"id": "extension"}, {"id": "mock"}]})

        async def credit_unavail(req):
            return web.json_response({"error": "unavailable"})

        app = web.Application()
        app.router.add_get("/v1/models", models_h)
        app.router.add_get("/v1/credit", credit_unavail)
        srv = TestServer(app)
        await srv.start_server()
        self.addAsyncCleanup(srv.close)
        self.write_upstream([str(srv.make_url("")).rstrip("/")])

        events, stop_box = [], []

        async def listen(stop):
            stop_box.append(stop)
            await stop.wait()

        port, serve_port = free_port(), free_port()
        task = asyncio.create_task(mobile.run(self.store, port, serve_port, self.exe,
                                              lambda **e: events.append(e), listen, credits=True))
        await self.until(lambda: {"event": "serving", "port": serve_port} in events)
        sock = self.store.root / "credit.sock"
        r, w = await asyncio.open_unix_connection(str(sock))
        line = await asyncio.wait_for(r.readline(), 5)
        w.close()
        self.assertEqual(json.loads(line.decode()), {"error": "unavailable"})
        stop_box[0].set()
        self.assertEqual(await asyncio.wait_for(task, 8), 0)


class ShimTests(unittest.TestCase):
    def test_password_is_translated_state_is_isolated_and_nothing_but_serve_runs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "v2"
            env = v2shim.build_env({"OPENCODE_SERVER_PASSWORD": "pw" * 20, "PATH": "/bin", "OPENCODE_CONFIG_CONTENT": "{}"}, root)
            self.assertEqual(env["OPENCODE_PASSWORD"], "pw" * 20)
            self.assertNotIn("OPENCODE_SERVER_PASSWORD", env)
            self.assertEqual((env["PATH"], env["OPENCODE_CONFIG_CONTENT"], env["OPENCODE_DISABLE_AUTOUPDATE"]), ("/bin", "{}", "1"))
            for name in ("config", "data", "state", "cache"):
                self.assertEqual(env[f"XDG_{name.upper()}_HOME"], str(root / name))
                self.assertEqual(mode(root / name), 0o700)
            with self.assertRaises(SystemExit):  # never an unauthenticated server
                v2shim.build_env({"PATH": "/bin"}, root)
            with self.assertRaises(SystemExit):
                v2shim.build_env({"OPENCODE_SERVER_PASSWORD": ""}, root)

    def test_main_execs_the_v2_binary_only_for_a_loopback_serve(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, calls = Path(tmp), []
            (root / "bin").mkdir()
            (root / "bin/opencode").write_text("")
            (root / "bin/opencode").chmod(0o700)
            good = ["serve", "--hostname", "127.0.0.1", "--port", "4098"]
            v2shim.main(good, {"OPENCODE_SERVER_PASSWORD": "p" * 40}, root, lambda *a: calls.append(a))
            self.assertEqual(calls[0][0], root / "bin/opencode")
            self.assertEqual(calls[0][1], [str(root / "bin/opencode"), *good])
            for bad in (["upgrade"], ["web"], ["serve"], ["serve", "--hostname", "0.0.0.0", "--port", "1"],
                        ["serve", "--hostname"], ["--hostname", "127.0.0.1", "serve"], []):
                with self.assertRaises(SystemExit, msg=bad):
                    v2shim.main(bad, {"OPENCODE_SERVER_PASSWORD": "p" * 40}, root, lambda *a: calls.append(a))
            (root / "bin/opencode").unlink()
            with self.assertRaises(SystemExit):
                v2shim.main(good, {"OPENCODE_SERVER_PASSWORD": "p" * 40}, root, lambda *a: calls.append(a))
            self.assertEqual(len(calls), 1)

    def test_shim_and_mobile_are_directly_executable(self):
        for name in ("v2shim.py", "mobile.py"):
            self.assertTrue(os.access(REPO_ROOT / name, os.X_OK), name)
            self.assertTrue((REPO_ROOT / name).read_text().startswith("#!/usr/bin/env python3"))

    def test_resolve_opencode_bin_precedence_and_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "v2"
            isolated = root / "bin/opencode"
            isolated.parent.mkdir(parents=True)
            isolated.write_text("#!/bin/sh\n")
            isolated.chmod(0o700)

            override = Path(tmp) / "override-opencode"
            override.write_text("#!/bin/sh\n")
            override.chmod(0o700)

            path_dir = Path(tmp) / "bin"
            path_dir.mkdir()
            on_path = path_dir / "opencode"
            on_path.write_text("#!/bin/sh\n")
            on_path.chmod(0o700)

            self.assertEqual(
                v2shim.resolve_opencode_bin(root, {"OPENCODE_BIN": str(override), "PATH": str(path_dir)}),
                override,
            )
            isolated.chmod(0o644)
            self.assertIsNone(v2shim.resolve_opencode_bin(root, {}))
            isolated.chmod(0o700)
            self.assertEqual(
                v2shim.resolve_opencode_bin(root, {"PATH": str(path_dir)}),
                isolated,
            )
            isolated.unlink()
            self.assertEqual(
                v2shim.resolve_opencode_bin(root, {"PATH": str(path_dir)}),
                on_path,
            )
            self.assertIsNone(v2shim.resolve_opencode_bin(root, {}))
            self.assertIsNone(
                v2shim.resolve_opencode_bin(root, {"OPENCODE_BIN": str(Path(tmp) / "nope"), "PATH": str(path_dir)}),
            )


class LauncherFileTests(unittest.TestCase):
    def setUp(self):
        raw = (REPO_ROOT / "client" / "windows" / "mobile.ps1").read_bytes()
        self.assertTrue(all(b < 128 for b in raw), "mobile.ps1 must stay pure ASCII for Windows PowerShell 5.1")
        self.text = raw.decode()

    def test_expected_wiring_for_t3_code_only_launcher(self):
        for needle in (
            "AiPASS Bridge",
            "[string]$Mobile = ''",
            "'-d ' + $Distro + ' --cd ~ -- bash -lc \"exec \\\"$HOME/.local/bin/aipass-bridge\\\"\"'",
            "--exec ",
            "[string]$Browser = ''",
            "Resolve-Browser",
            "Dia.exe",
            "chrome.exe",
            "msedge.exe",
            "4098",
            "Local\\OpenCodeAiPASS.Mobile",
            "StandardInput",
            "#opencode-aipass",
            "-STA",
            "Remote server",
            "Local (Browser)",
        ):
            self.assertIn(needle, self.text)

    def test_desktop_iphone_tailscale_and_qr_are_removed_and_no_secrets_leak(self):
        self.assertNotIn("/home/", self.text)
        low = self.text.lower()
        for banned in ("opencode-desktop", "ai.opencode.desktop", "tailscale", "8443", "get-desktoptoken",
                       "show-qr", "pair phone", "pair local", "/api/pair", "funnel", "executionpolicy",
                       "bypass", "47836", "4097", "4096", "out-file", "set-content", "add-content",
                       "write-host", "invoke-webrequest", "invoke-restmethod", "set-clipboard", "curl"):
            self.assertNotIn(banned, low)
        self.assertEqual(self.text.count("Start-Process"), 2)  # STA relaunch and browser marker only
        self.assertEqual(self.text.count("[System.Diagnostics.Process]::Start"), 1)  # wsl.exe only
        self.assertEqual(self.text.count("Clipboard]::SetText"), 1)  # Pair code copy button only
        self.assertNotRegex(self.text, r"(?i)(password|pin)\s*[=:]\s*\S*(\$\(|\"[^\"$]{6,})")


def ps_function(text, name):
    return re.search(rf"^function {re.escape(name)}\b.*?^\}}$", text, re.S | re.M).group(0)


SLIM_HARNESS = r"""
$ErrorActionPreference = 'Stop'
$ServePort = 4098
$statusLabel = New-Object PSObject -Property @{ Text = '' }
$pinBox = New-Object PSObject -Property @{ Text = '' }
$markerCalls = 0
function Open-Marker { $script:markerCalls++ }
__FUNCTIONS__
$out = [ordered]@{}

# Case 1: remote startup -> browser NOT opened, status shows Remote + 127.0.0.1:4098
$fromIcon = $false; $markerCalls = 0
$S = @{ Listening = $false; Connected = $false; Serving = $false; Trusted = $false; Stopped = $false; Route = 'local'; Upstream = ''; ListenAt = $null; Note = '' }
Read-Event '{"event":"listening","route":"remote","upstream":"https://aipass-bridge.example.ts.net","trusted":false,"pin":"abc"}'
$out.remote_marker = $markerCalls
$out.remote_pin = $pinBox.Text
Read-Event '{"event":"serving","port":4098}'
$out.remote_status = $statusLabel.Text

# Case 2: local startup (not from icon) -> browser IS opened once; serving shows Local (Browser)
$fromIcon = $false; $markerCalls = 0
$S = @{ Listening = $false; Connected = $false; Serving = $false; Trusted = $false; Stopped = $false; Route = 'local'; Upstream = ''; ListenAt = $null; Note = '' }
Read-Event '{"event":"listening","route":"local","trusted":true,"pin":"def"}'
$out.local_marker = $markerCalls
Read-Event '{"event":"extension","connected":true}'
Read-Event '{"event":"serving","port":4098}'
$out.local_status = $statusLabel.Text

# Case 3: local startup from browser icon -> browser NOT opened again
$fromIcon = $true; $markerCalls = 0
$S = @{ Listening = $false; Connected = $false; Serving = $false; Trusted = $false; Stopped = $false; Route = 'local'; Upstream = ''; ListenAt = $null; Note = '' }
Read-Event '{"event":"listening","route":"local","trusted":true,"pin":"ghi"}'
$out.icon_marker = $markerCalls

# Case 4: runtime fallback from remote -> local while Serving=true and Connected=false, then recover to remote
$S = @{ Listening = $true; Connected = $false; Serving = $true; Trusted = $true; Stopped = $false; Route = 'remote'; Upstream = 'https://aipass-bridge.example.ts.net'; ListenAt = (Get-Date); Note = '' }
Read-Event '{"event":"route","mode":"local"}'
$out.fallback_status = $statusLabel.Text
Read-Event '{"event":"route","mode":"remote","upstream":"http://198.51.100.10:47838"}'
$out.recovered_status = $statusLabel.Text

'RESULT=' + ($out | ConvertTo-Json -Depth 5 -Compress)
"""


@unittest.skipUnless(shutil.which("powershell.exe"), "Windows PowerShell not reachable")
class SlimLauncherFunctionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        text = (REPO_ROOT / "client" / "windows" / "mobile.ps1").read_text()
        funcs = "\n".join(ps_function(text, n) for n in ("Set-Status", "Read-Event"))
        script = SLIM_HARNESS.replace("__FUNCTIONS__", funcs)
        encoded = base64.b64encode(script.encode("utf-16-le")).decode()
        run = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
                             capture_output=True, text=True, timeout=120)
        line = next((l for l in run.stdout.splitlines() if l.startswith("RESULT=")), None)
        if line is None:
            raise AssertionError("harness failed: " + run.stderr[-800:] + run.stdout[-400:])
        cls.r = json.loads(line[7:])

    def test_remote_startup_does_not_open_browser_and_reports_remote_route(self):
        r = self.r
        self.assertEqual(r["remote_marker"], 0)
        self.assertEqual(r["remote_pin"], "abc")
        self.assertIn("127.0.0.1:4098", r["remote_status"])
        self.assertIn("Remote", r["remote_status"])

    def test_local_startup_opens_browser_only_when_not_from_icon(self):
        r = self.r
        self.assertEqual(r["local_marker"], 1)
        self.assertIn("Local (Browser)", r["local_status"])
        self.assertEqual(r["icon_marker"], 0)

    def test_runtime_route_switch_updates_status_for_fallback_and_recovery(self):
        r = self.r
        self.assertIn("browser", r["fallback_status"].lower())
        self.assertIn("Remote", r["recovered_status"])
        self.assertIn("198.51.100.10:47838", r["recovered_status"])

    def test_default_wsl_arguments_parse_cleanly_with_command_line_to_argv_w(self):
        text = (REPO_ROOT / "client" / "windows" / "mobile.ps1").read_text()
        m = re.search(r"(\$psi\.Arguments\s*=\s*if\s*\(\$Mobile\)\s*\{.*?\n\}\s*else\s*\{.*?\n\})", text, re.S)
        self.assertIsNotNone(m, "could not locate $psi.Arguments block in mobile.ps1")
        script = "\n".join([
            "$ErrorActionPreference = 'Stop'",
            "$Distro = 'Ubuntu'",
            "$Mobile = ''",
            "$psi = New-Object PSObject -Property @{ Arguments = '' }",
            m.group(1),
            "Add-Type -TypeDefinition @'",
            "using System;",
            "using System.Runtime.InteropServices;",
            "public static class ArgvProbe {",
            "    [DllImport(\"shell32.dll\", SetLastError = true)]",
            "    static extern IntPtr CommandLineToArgvW([MarshalAs(UnmanagedType.LPWStr)] string lpCmdLine, out int pNumArgs);",
            "    [DllImport(\"kernel32.dll\")]",
            "    static extern IntPtr LocalFree(IntPtr hMem);",
            "    public static string[] Split(string cmd) {",
            "        int n;",
            "        IntPtr ptr = CommandLineToArgvW(cmd, out n);",
            "        if (ptr == IntPtr.Zero) throw new System.ComponentModel.Win32Exception();",
            "        try {",
            "            string[] res = new string[n];",
            "            for (int i = 0; i < n; i++) res[i] = Marshal.PtrToStringUni(Marshal.ReadIntPtr(ptr, i * IntPtr.Size));",
            "            return res;",
            "        } finally { LocalFree(ptr); }",
            "    }",
            "}",
            "'@",
            "$out = @{ raw = $psi.Arguments; argv = [ArgvProbe]::Split('wsl.exe ' + $psi.Arguments) }",
            "'ARGV=' + ($out | ConvertTo-Json -Depth 3 -Compress)",
        ])
        encoded = base64.b64encode(script.encode("utf-16-le")).decode()
        run = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
                             capture_output=True, text=True, timeout=120)
        line = next((l for l in run.stdout.splitlines() if l.startswith("ARGV=")), None)
        self.assertIsNotNone(line, run.stderr[-800:] + run.stdout[-400:])
        parsed = json.loads(line[5:])
        self.assertEqual(
            parsed["raw"],
            '-d Ubuntu --cd ~ -- bash -lc "exec \\"$HOME/.local/bin/aipass-bridge\\""',
        )
        self.assertEqual(
            parsed["argv"],
            ["wsl.exe", "-d", "Ubuntu", "--cd", "~", "--", "bash", "-lc", 'exec "$HOME/.local/bin/aipass-bridge"'],
        )


if __name__ == "__main__":
    unittest.main()
