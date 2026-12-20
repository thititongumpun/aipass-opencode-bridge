"""Tests for bridge.py --server mode: split loopback extension & Bearer API apps, pre-job 424 header,
static api-key / pair-pin permissions, /v1/credit, and /healthz."""
import asyncio
import contextlib
import io
import json
import os
import socket
import stat
import tempfile
import time
import unittest
from pathlib import Path

from aiohttp import ClientSession, web
from aiohttp.test_utils import TestServer, make_mocked_request

import bridge

ORIGIN = "chrome-extension://" + "a" * 32
STATE = {"models": ["mock", "other"], "selected": "mock"}


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def mode(path):
    return stat.S_IMODE(Path(path).stat().st_mode)


async def pair_extension(session, url, pin, state=STATE, caps=("stream", "credit"), remember=True):
    ws = await session.ws_connect(url, headers={"Origin": ORIGIN})
    await ws.send_json({"pair": pin, "remember": remember})
    hello = await ws.receive_json(timeout=5)
    await ws.send_json({"state": state, "caps": list(caps)})
    return ws, hello


class ServerStoreTests(unittest.TestCase):
    def test_server_store_api_key_and_pair_pin_permissions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "server-state"
            store = bridge.Store(root)
            key = store.api_key()
            self.assertGreaterEqual(len(key), 32)
            self.assertEqual((mode(root), mode(root / "api-key")), (0o700, 0o600))
            self.assertEqual(bridge.Store(root).api_key(), key)

            # Repairs overly-permissive mode while preserving valid key.
            (root / "api-key").chmod(0o644)
            self.assertEqual(store.api_key(), key)
            self.assertEqual(mode(root / "api-key"), 0o600)

            # Replaces weak keys.
            (root / "api-key").write_text("short\n")
            rotated = store.api_key()
            self.assertNotEqual(rotated, "short")
            self.assertGreaterEqual(len(rotated), 32)

            pin_path = store.write_pin("pin-123456")
            self.assertEqual(pin_path, root / "pair-pin")
            self.assertEqual(mode(pin_path), 0o600)
            self.assertEqual(pin_path.read_text().strip(), "pin-123456")
            store.clear_pin()
            self.assertFalse(pin_path.exists())
            store.clear_pin()  # idempotent

    def test_default_server_store_uses_xdg_state_home(self):
        with tempfile.TemporaryDirectory() as tmp:
            old = os.environ.get("XDG_STATE_HOME")
            os.environ["XDG_STATE_HOME"] = tmp
            try:
                store = bridge.default_server_store()
                self.assertEqual(store.root, Path(tmp) / "opencode-aipass-server")
            finally:
                if old is None:
                    os.environ.pop("XDG_STATE_HOME", None)
                else:
                    os.environ["XDG_STATE_HOME"] = old

    def test_server_rejects_equal_api_and_extension_ports(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as cm:
            bridge.parse_args(["--server", "--port", "47837", "--extension-port", "47837"])
        self.assertEqual(cm.exception.code, 2)


class SplitAppTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = bridge.Store(Path(self.tmp.name) / "srv")
        self.br = bridge.Bridge(port=bridge.SERVER_PORT, store=self.store)
        self.br.key = self.store.api_key()
        self.br.grace = 0
        self.ext_server = TestServer(bridge.extension_application(self.br))
        self.api_server = TestServer(bridge.api_application(self.br))
        await self.ext_server.start_server()
        await self.api_server.start_server()
        self.session = ClientSession()

    async def asyncTearDown(self):
        await self.session.close()
        if self.br.ws is not None and not self.br.ws.closed:
            await self.br.ws.close()
        await self.api_server.close()
        await self.ext_server.close()
        self.tmp.cleanup()

    def auth(self):
        return {"Authorization": "Bearer " + self.br.key}

    async def test_split_apps_isolate_extension_and_enforce_loopback_and_bearer(self):
        # API app rejects missing/wrong Bearer and Origin header.
        async with self.session.get(self.api_server.make_url("/healthz")) as r:
            self.assertEqual(r.status, 401)
        async with self.session.get(self.api_server.make_url("/healthz"),
                                    headers={"Authorization": "Bearer wrong"}) as r:
            self.assertEqual(r.status, 401)
        async with self.session.get(self.api_server.make_url("/healthz"),
                                    headers={**self.auth(), "Origin": ORIGIN}) as r:
            self.assertEqual(r.status, 403)
        # /extension does NOT exist on the API app at all.
        async with self.session.get(self.api_server.make_url("/extension")) as r:
            self.assertEqual(r.status, 401)
        async with self.session.get(self.api_server.make_url("/extension"), headers=self.auth()) as r:
            self.assertEqual(r.status, 404)

        # Extension app rejects non-loopback peer and bad Origin.
        remote_req = make_mocked_request("GET", "/extension", headers={"Origin": ORIGIN})
        remote_req._transport_peername = ("198.51.100.50", 55555)
        with self.assertRaises(web.HTTPForbidden):
            await self.br.extension(remote_req)

        async with self.session.get(self.ext_server.make_url("/extension"),
                                    headers={"Origin": "https://evil.example"}) as r:
            self.assertEqual(r.status, 403)

        # Loopback extension connects cleanly.
        ws, hello = await pair_extension(self.session, self.ext_server.make_url("/extension"), self.br.pin)
        try:
            await asyncio.wait_for(self.br.ready.wait(), 2)
            self.assertIn("sid", hello)
            self.assertTrue(self.br.connected())
        finally:
            await ws.close()

    async def test_healthz_models_and_credit_endpoints(self):
        async with self.session.get(self.api_server.make_url("/healthz"), headers=self.auth()) as r:
            self.assertEqual(r.status, 200)
            self.assertEqual(await r.json(), {"connected": False, "models": 0, "selected": None})
        async with self.session.get(self.api_server.make_url("/v1/models"), headers=self.auth()) as r:
            self.assertEqual(r.status, 503)
            self.assertEqual(r.headers.get(bridge.NOT_SUBMITTED_HEADER), "1")
        async with self.session.get(self.api_server.make_url("/v1/credit"), headers=self.auth()) as r:
            self.assertEqual(r.status, 200)
            self.assertEqual(await r.json(), {"error": "offline"})

        ws, _ = await pair_extension(self.session, self.ext_server.make_url("/extension"), self.br.pin)
        await asyncio.wait_for(self.br.ready.wait(), 2)

        async def responder():
            async for msg in ws:
                data = msg.json()
                if data.get("op") == "credit":
                    await ws.send_json({"id": data["id"],
                                        "credits": {"available": 12.5, "limit": 50, "decimals": 2}})

        task = asyncio.create_task(responder())
        try:
            async with self.session.get(self.api_server.make_url("/healthz"), headers=self.auth()) as r:
                self.assertEqual(r.status, 200)
                self.assertEqual(await r.json(), {"connected": True, "models": 2, "selected": "mock"})
            async with self.session.get(self.api_server.make_url("/v1/models"), headers=self.auth()) as r:
                self.assertEqual(r.status, 200)
                ids = [item["id"] for item in (await r.json())["data"]]
                self.assertEqual(ids, ["extension", "mock", "other"])
            async with self.session.get(self.api_server.make_url("/v1/credit"), headers=self.auth()) as r:
                self.assertEqual(r.status, 200)
                self.assertEqual(await r.json(), {
                    "credits": {"available": 12.5, "limit": 50, "decimals": 2}, "selected": "mock"})
        finally:
            await ws.close()
            await task

    async def test_pre_job_disconnect_returns_424_not_submitted_immediately_without_grace(self):
        # Even with sid remembered and empty models list, disconnected server returns 424 + header fast.
        self.br.sid, self.br.secret = "0" * 32, "s" * 43
        self.br.models = []
        for stream in (False, True):
            t0 = time.monotonic()
            payload = {"model": "mock", "messages": [{"role": "user", "content": "hi"}], "stream": stream}
            async with self.session.post(self.api_server.make_url("/v1/chat/completions"),
                                         headers=self.auth(), json=payload) as r:
                elapsed = time.monotonic() - t0
                self.assertEqual(r.status, 424)
                self.assertEqual(r.headers.get(bridge.NOT_SUBMITTED_HEADER), "1")
                self.assertLess(elapsed, 0.5)

    async def test_disconnect_while_waiting_for_lock_returns_not_submitted_but_mid_job_drop_does_not(self):
        ws, _ = await pair_extension(self.session, self.ext_server.make_url("/extension"), self.br.pin)
        await asyncio.wait_for(self.br.ready.wait(), 2)
        received = asyncio.Event()

        async def hold_first():
            msg = await ws.receive_json(timeout=5)
            received.set()
            return msg

        holder = asyncio.create_task(hold_first())
        payload = {"model": "mock", "messages": [{"role": "user", "content": "hello"}], "stream": False}
        req_a = asyncio.create_task(
            self.session.post(self.api_server.make_url("/v1/chat/completions"), headers=self.auth(), json=payload))
        await asyncio.wait_for(received.wait(), 5)
        await holder

        # Request B queues on bridge.lock while A is in flight; then ws drops mid-job.
        req_b = asyncio.create_task(
            self.session.post(self.api_server.make_url("/v1/chat/completions"), headers=self.auth(), json=payload))
        await asyncio.sleep(0.05)
        await ws.close()

        resp_a = await req_a
        resp_b = await req_b
        async with resp_a, resp_b:
            self.assertEqual(resp_a.status, 424)
            self.assertIsNone(resp_a.headers.get(bridge.NOT_SUBMITTED_HEADER))
            self.assertEqual(resp_b.status, 424)
            self.assertEqual(resp_b.headers.get(bridge.NOT_SUBMITTED_HEADER), "1")

        # Mid-job timeout also must NOT carry X-AiPASS-Not-Submitted.
        ws2, _ = await pair_extension(self.session, self.ext_server.make_url("/extension"), self.br.pin)
        self.br.timeout = 0.15
        try:
            async with self.session.post(self.api_server.make_url("/v1/chat/completions"),
                                         headers=self.auth(), json=payload) as r:
                self.assertEqual(r.status, 424)
                self.assertIsNone(r.headers.get(bridge.NOT_SUBMITTED_HEADER))
        finally:
            await ws2.close()


class ServerLifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def test_server_lifecycle_writes_and_clears_pair_pin_and_serves_both_ports(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = bridge.Store(Path(tmp) / "srv")
            api_port, ext_port = free_port(), free_port()
            stop = asyncio.Event()
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                srv_task = asyncio.create_task(
                    bridge.server(store, "127.0.0.1", api_port, ext_port, stop, footer=True))
                pin_path = store.root / "pair-pin"
                for _ in range(50):
                    if pin_path.exists():
                        break
                    await asyncio.sleep(0.05)
                self.assertTrue(pin_path.exists())
                self.assertEqual(mode(pin_path), 0o600)
                pin = pin_path.read_text().strip()
                key = store.api_key()
                self.assertNotIn(key, out.getvalue() + err.getvalue())
                self.assertNotIn(pin, out.getvalue() + err.getvalue())

                async with ClientSession() as session:
                    ws, _ = await pair_extension(session, f"http://127.0.0.1:{ext_port}/extension", pin)
                    for _ in range(50):
                        if not pin_path.exists():
                            break
                        await asyncio.sleep(0.05)
                    self.assertFalse(pin_path.exists())

                    async def responder():
                        async for msg in ws:
                            data = msg.json()
                            if data.get("op") == "credit":
                                await ws.send_json({"id": data["id"],
                                                    "credits": {"available": 9.5, "limit": 20, "decimals": 1}})
                            else:
                                await ws.send_json({"id": data["id"], "text": "pong"})

                    bot = asyncio.create_task(responder())
                    try:
                        headers = {"Authorization": "Bearer " + key}
                        async with session.get(f"http://127.0.0.1:{api_port}/healthz", headers=headers) as r:
                            self.assertEqual(r.status, 200)
                            self.assertEqual((await r.json())["connected"], True)
                        async with session.post(f"http://127.0.0.1:{api_port}/v1/chat/completions",
                                                headers=headers,
                                                json={"model": "mock", "messages": [{"role": "user", "content": "ping"}],
                                                      "stream": False}) as r:
                            self.assertEqual(r.status, 200)
                            content = (await r.json())["choices"][0]["message"]["content"]
                            self.assertIn("pong", content)
                            self.assertIn("9.5 / 20", content)
                    finally:
                        await ws.close()
                        await bot
                stop.set()
                rc = await asyncio.wait_for(srv_task, 5)
                self.assertEqual(rc, 0)
                self.assertFalse(pin_path.exists())


if __name__ == "__main__":
    unittest.main()
