"""Tests for upstream.py: UpstreamConfig validation/permissions, sticky multi-URL failover,
pre-send-only fallback, transparent SSE/JSON pass-through, mid-stream error framing, and cancel propagation."""
import asyncio
import json
import os
import socket
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import aiohttp
from aiohttp import ClientSession, web
from aiohttp.test_utils import TestServer

import bridge
import upstream

KEY = "k" * 43


def closed_url():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    return f"http://127.0.0.1:{port}"


def mode(path):
    return stat.S_IMODE(Path(path).stat().st_mode)


class UpstreamConfigTests(unittest.TestCase):
    def test_corrupt_or_weak_upstream_config_falls_back_to_local_and_repairs_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertIsNone(upstream.load_upstream(root))

            path = root / "upstream.json"
            path.write_text(json.dumps({
                "urls": ["https://aipass-bridge.example.ts.net/", "http://198.51.100.10:47838/"],
                "key": KEY,
                "connect_timeout": 2.5,
            }))
            path.chmod(0o644)
            cfg = upstream.load_upstream(root)
            self.assertEqual(cfg, upstream.UpstreamConfig(
                urls=("https://aipass-bridge.example.ts.net", "http://198.51.100.10:47838"),
                key=KEY,
                connect_timeout=2.5,
            ))
            self.assertEqual(mode(path), 0o600)

            bad_cases = [
                "{not json",
                json.dumps({"urls": [], "key": KEY}),
                json.dumps({"urls": ["ftp://198.51.100.10:47838"], "key": KEY}),
                json.dumps({"urls": ["http://198.51.100.10:47838"], "key": "short"}),
                json.dumps({"urls": ["http://198.51.100.10:47838"], "key": KEY, "connect_timeout": -1}),
                json.dumps({"urls": ["http://198.51.100.10:47838"], "key": KEY, "connect_timeout": "abc"}),
                json.dumps({"urls": ["http://198.51.100.10:47838"], "key": KEY, "connect_timeout": True}),
                json.dumps(["not", "a", "dict"]),
            ]
            for raw in bad_cases:
                path.write_text(raw)
                self.assertIsNone(upstream.load_upstream(root), f"should reject: {raw}")

    def test_load_upstream_skips_chmod_on_non_regular_file_and_rejects_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "target.json"
            target.write_text(json.dumps({
                "urls": ["https://aipass-bridge.example.ts.net"],
                "key": KEY,
                "connect_timeout": 2.5,
            }))
            target.chmod(0o644)

            # Directory named upstream.json returns None without calling chmod.
            up_dir = root / "upstream.json"
            up_dir.mkdir(mode=0o755)
            with mock.patch.object(Path, "chmod", autospec=True) as mock_chmod:
                self.assertIsNone(upstream.load_upstream(root))
                mock_chmod.assert_not_called()
            up_dir.rmdir()

            # Symlink to a valid 0644 file returns None without chmodding the target.
            up_link = root / "upstream.json"
            up_link.symlink_to(target)
            with mock.patch.object(Path, "chmod", autospec=True) as mock_chmod:
                self.assertIsNone(upstream.load_upstream(root))
                mock_chmod.assert_not_called()
            self.assertEqual(mode(target), 0o644)
            up_link.unlink()

            # FIFO is non-regular and must not be chmodded.
            if hasattr(os, "mkfifo"):
                os.mkfifo(root / "upstream.json", 0o644)
                with mock.patch.object(Path, "chmod", autospec=True) as mock_chmod:
                    self.assertIsNone(upstream.load_upstream(root))
                    mock_chmod.assert_not_called()

    def test_fallback_offline_msg_is_generic(self):
        self.assertIn("remote server", upstream.FALLBACK_OFFLINE_MSG)
        self.assertIn("เบราว์เซอร์", upstream.FALLBACK_OFFLINE_MSG)
        for banned in ("Dia", "/home/"):
            self.assertNotIn(banned, upstream.FALLBACK_OFFLINE_MSG)


class UpstreamRouterTests(unittest.IsolatedAsyncioTestCase):
    async def start_mock(self, handlers):
        app = web.Application()
        for method, path, fn in handlers:
            app.router.add_route(method, path, fn)
        srv = TestServer(app)
        await srv.start_server()
        self.addAsyncCleanup(srv.close)
        return srv, str(srv.make_url("")).rstrip("/")

    def make_proxy_server(self, router, local_connected_fn):
        async def handle_chat(req):
            raw = await req.read()
            res = await router.forward_chat(req, raw, local_connected_fn())
            if res is None:
                return web.json_response({"handled_by": "local"})
            return res

        app = web.Application()
        app.router.add_post("/v1/chat/completions", handle_chat)
        return TestServer(app)

    async def test_probe_and_models_validate_openai_list_and_auth_header(self):
        seen_auth = []

        async def models_ok(req):
            seen_auth.append(req.headers.get("Authorization"))
            return web.json_response({"object": "list", "data": [
                {"id": "extension"}, {"id": "mock"}, {"id": "other"}]})

        _, ok_url = await self.start_mock([("GET", "/v1/models", models_ok)])
        router = upstream.UpstreamRouter(upstream.UpstreamConfig(urls=(ok_url,), key=KEY, connect_timeout=1.0))
        self.addAsyncCleanup(router.close)
        probed = await router.probe()
        self.assertEqual(probed, (ok_url, ["mock", "other"]))
        self.assertEqual(seen_auth, ["Bearer " + KEY])

        # 503, 401, invalid JSON, empty model list all return None.
        for status, body in (
            (503, {"error": "offline"}),
            (401, {"error": "unauth"}),
            (200, {"object": "list", "data": [{"id": "extension"}]}),
            (200, "not-json"),
        ):
            async def bad_handler(req, status=status, body=body):
                if isinstance(body, str):
                    return web.Response(status=status, text=body)
                return web.json_response(body, status=status)

            _, bad_url = await self.start_mock([("GET", "/v1/models", bad_handler)])
            bad_router = upstream.UpstreamRouter(upstream.UpstreamConfig(urls=(bad_url,), key=KEY, connect_timeout=1.0))
            self.addAsyncCleanup(bad_router.close)
            self.assertIsNone(await bad_router.probe())

    async def test_multi_url_failover_remembers_working_url_and_blocks_post_send_failover(self):
        dead = closed_url()
        live_hits = 0

        async def live_models(req):
            return web.json_response({"object": "list", "data": [{"id": "extension"}, {"id": "mock"}]})

        async def live_chat(req):
            nonlocal live_hits
            live_hits += 1
            return web.json_response({"choices": [{"message": {"content": "from-live"}}]})

        _, live_url = await self.start_mock([
            ("GET", "/v1/models", live_models),
            ("POST", "/v1/chat/completions", live_chat),
        ])
        routes = []
        router = upstream.UpstreamRouter(
            upstream.UpstreamConfig(urls=(dead, live_url), key=KEY, connect_timeout=0.5),
            on_route=lambda m, u: routes.append((m, u)),
        )
        self.addAsyncCleanup(router.close)

        proxy = self.make_proxy_server(router, lambda: True)
        await proxy.start_server()
        self.addAsyncCleanup(proxy.close)

        # First call fails over from dead -> live_url and remembers live_url as active.
        async with ClientSession() as session:
            async with session.post(proxy.make_url("/v1/chat/completions"), json={"model": "mock"}) as r:
                self.assertEqual(r.status, 200)
                self.assertEqual((await r.json())["choices"][0]["message"]["content"], "from-live")
        self.assertEqual(routes, [("remote", live_url)])

        # Second call hits live_url FIRST without retrying dead URL.
        self.assertEqual(list(router._candidates())[0], live_url)
        async with ClientSession() as session:
            async with session.post(proxy.make_url("/v1/chat/completions"), json={"model": "mock"}) as r:
                self.assertEqual(r.status, 200)
        self.assertEqual(live_hits, 2)

        # Post-send read timeout on slow_read_url MUST NOT fail over to live_url.
        slow_hits = 0
        live_hits_before = live_hits

        async def slow_chat(req):
            nonlocal slow_hits
            slow_hits += 1
            await req.read()
            await asyncio.sleep(0.5)
            return web.json_response({"choices": [{"message": {"content": "late"}}]})

        _, slow_url = await self.start_mock([("POST", "/v1/chat/completions", slow_chat)])
        slow_router = upstream.UpstreamRouter(
            upstream.UpstreamConfig(urls=(slow_url, live_url), key=KEY, connect_timeout=0.5),
            total_timeout=0.15,
        )
        self.addAsyncCleanup(slow_router.close)
        slow_proxy = self.make_proxy_server(slow_router, lambda: True)
        await slow_proxy.start_server()
        self.addAsyncCleanup(slow_proxy.close)

        async with ClientSession() as session:
            async with session.post(slow_proxy.make_url("/v1/chat/completions"), json={"model": "mock"}) as r:
                self.assertEqual(r.status, 424)
                self.assertIn(bridge.TIMED_OUT, (await r.json())["error"]["message"])
        self.assertEqual(slow_hits, 1)
        self.assertEqual(live_hits, live_hits_before)

    async def test_streaming_and_non_streaming_passthrough_and_cancel_propagation(self):
        aborted = asyncio.Event()
        first_sent = asyncio.Event()

        async def chat_handler(req):
            body = await req.json()
            if not body.get("stream"):
                return web.Response(status=200, content_type="application/json",
                                    body=b'{"choices":[{"message":{"content":"hello\\n\\nAiPASS footer"}}]}')
            resp = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
            await resp.prepare(req)
            try:
                await resp.write(b'data: {"choices":[{"delta":{"content":"part1"}}]}\n\n')
                first_sent.set()
                if body.get("hold"):
                    for _ in range(50):
                        await asyncio.sleep(0.05)
                        await resp.write(b': keepalive\n\n')
                else:
                    await resp.write(b'data: {"choices":[{"delta":{"content":"part2"}}]}\n\n')
                    await resp.write(b'data: [DONE]\n\n')
                    await resp.write_eof()
            except (ConnectionError, asyncio.CancelledError):
                aborted.set()
            return resp

        _, url = await self.start_mock([("POST", "/v1/chat/completions", chat_handler)])
        router = upstream.UpstreamRouter(upstream.UpstreamConfig(urls=(url,), key=KEY, connect_timeout=1.0))
        self.addAsyncCleanup(router.close)
        proxy = self.make_proxy_server(router, lambda: True)
        await proxy.start_server()
        self.addAsyncCleanup(proxy.close)

        async with ClientSession() as session:
            # Non-streaming exact byte pass-through (no double footer).
            async with session.post(proxy.make_url("/v1/chat/completions"), json={"stream": False}) as r:
                self.assertEqual(r.status, 200)
                self.assertEqual(await r.read(), b'{"choices":[{"message":{"content":"hello\\n\\nAiPASS footer"}}]}')

            # Streaming pass-through.
            async with session.post(proxy.make_url("/v1/chat/completions"), json={"stream": True}) as r:
                self.assertEqual(r.status, 200)
                self.assertEqual(r.content_type, "text/event-stream")
                text = await r.text()
                self.assertIn("part1", text)
                self.assertIn("part2", text)
                self.assertIn("[DONE]", text)

            # Client cancel mid-stream closes upstream promptly.
            first_sent.clear()
            r = await session.post(proxy.make_url("/v1/chat/completions"), json={"stream": True, "hold": True})
            chunk = await r.content.readany()
            self.assertIn(b"part1", chunk)
            r.close()
            await asyncio.wait_for(aborted.wait(), 3)

    async def test_pre_send_fallback_and_anti_duplication(self):
        dead = closed_url()
        routes = []
        router = upstream.UpstreamRouter(
            upstream.UpstreamConfig(urls=(dead,), key=KEY, connect_timeout=0.5),
            on_route=lambda m, u: routes.append((m, u)),
        )
        self.addAsyncCleanup(router.close)

        # Unreachable + local_connected=True -> returns None -> handled locally.
        local_up = True
        proxy = self.make_proxy_server(router, lambda: local_up)
        await proxy.start_server()
        self.addAsyncCleanup(proxy.close)

        async with ClientSession() as session:
            async with session.post(proxy.make_url("/v1/chat/completions"), json={"model": "mock"}) as r:
                self.assertEqual(r.status, 200)
                self.assertEqual(await r.json(), {"handled_by": "local"})
            self.assertEqual(routes[-1], ("local", None))

            # Unreachable + local_connected=False -> 424 with Thai recovery message.
            local_up = False
            async with session.post(proxy.make_url("/v1/chat/completions"), json={"model": "mock"}) as r:
                self.assertEqual(r.status, 424)
                self.assertEqual((await r.json())["error"]["message"], upstream.FALLBACK_OFFLINE_MSG)

        # ConnectionTimeoutError also triggers pre-send fallback.
        local_up = True
        with mock.patch.object(router, "_session", autospec=True) as mock_sess:
            mock_sess.return_value.post.side_effect = aiohttp.ConnectionTimeoutError("connect timed out")
            async with ClientSession() as session:
                async with session.post(proxy.make_url("/v1/chat/completions"), json={"model": "mock"}) as r:
                    self.assertEqual(await r.json(), {"handled_by": "local"})

        # Upstream 424 WITH X-AiPASS-Not-Submitted: 1 -> falls back when local connected, else 424 Thai msg.
        async def not_submitted_handler(req):
            return bridge.failure(424, bridge.NOT_CONNECTED, headers={bridge.NOT_SUBMITTED_HEADER: "1"})

        _, ns_url = await self.start_mock([("POST", "/v1/chat/completions", not_submitted_handler)])
        ns_router = upstream.UpstreamRouter(upstream.UpstreamConfig(urls=(ns_url,), key=KEY, connect_timeout=0.5))
        self.addAsyncCleanup(ns_router.close)
        ns_local = True
        ns_proxy = self.make_proxy_server(ns_router, lambda: ns_local)
        await ns_proxy.start_server()
        self.addAsyncCleanup(ns_proxy.close)

        async with ClientSession() as session:
            async with session.post(ns_proxy.make_url("/v1/chat/completions"), json={"model": "mock"}) as r:
                self.assertEqual(await r.json(), {"handled_by": "local"})
            ns_local = False
            async with session.post(ns_proxy.make_url("/v1/chat/completions"), json={"model": "mock"}) as r:
                self.assertEqual(r.status, 424)
                self.assertEqual((await r.json())["error"]["message"], upstream.FALLBACK_OFFLINE_MSG)

        # Upstream 422, 400, 413, and 424 WITHOUT header MUST NEVER fall back even when local_connected=True.
        for code in (422, 400, 413, 424):
            async def err_handler(req, code=code):
                return bridge.failure(code, f"upstream-{code}")

            _, err_url = await self.start_mock([("POST", "/v1/chat/completions", err_handler)])
            err_router = upstream.UpstreamRouter(upstream.UpstreamConfig(urls=(err_url,), key=KEY, connect_timeout=0.5))
            self.addAsyncCleanup(err_router.close)
            err_proxy = self.make_proxy_server(err_router, lambda: True)
            await err_proxy.start_server()
            self.addAsyncCleanup(err_proxy.close)
            async with ClientSession() as session:
                async with session.post(err_proxy.make_url("/v1/chat/completions"), json={"model": "mock"}) as r:
                    self.assertEqual(r.status, code)
                    self.assertEqual((await r.json())["error"]["message"], f"upstream-{code}")

        # ServerDisconnectedError after TCP connect MUST NOT fall back (returns 424 INTERRUPTED).
        with mock.patch.object(router, "_session", autospec=True) as mock_sess:
            mock_sess.return_value.post.side_effect = aiohttp.ServerDisconnectedError("dropped")
            async with ClientSession() as session:
                async with session.post(proxy.make_url("/v1/chat/completions"), json={"model": "mock"}) as r:
                    self.assertEqual(r.status, 424)
                    self.assertEqual((await r.json())["error"]["message"], bridge.INTERRUPTED)

    async def test_mid_stream_upstream_drop_emits_sse_error_frame_without_fallback(self):
        # Raw TCP server sends HTTP 200 chunked SSE header + first delta, then slams socket shut with broken chunk.
        async def raw_dropper(reader, writer):
            await reader.read(4096)
            first = b'data: {"choices":[{"delta":{"content":"hello"}}]}\n\n'
            chunk = f"{len(first):x}\r\n".encode() + first + b"\r\n"
            # Send valid first chunk, then advertise a second chunk of 100 bytes and close immediately.
            writer.write(
                b"HTTP/1.1 200 OK\r\n"
                b"Content-Type: text/event-stream\r\n"
                b"Transfer-Encoding: chunked\r\n\r\n"
                + chunk
                + b"64\r\npartial"
            )
            await writer.drain()
            writer.close()

        tcp = await asyncio.start_server(raw_dropper, "127.0.0.1", 0)
        port = tcp.sockets[0].getsockname()[1]

        async def close_tcp():
            tcp.close()
            await tcp.wait_closed()

        self.addAsyncCleanup(close_tcp)

        router = upstream.UpstreamRouter(
            upstream.UpstreamConfig(urls=(f"http://127.0.0.1:{port}",), key=KEY, connect_timeout=1.0))
        self.addAsyncCleanup(router.close)
        proxy = self.make_proxy_server(router, lambda: True)
        await proxy.start_server()
        self.addAsyncCleanup(proxy.close)

        async with ClientSession() as session:
            async with session.post(proxy.make_url("/v1/chat/completions"), json={"stream": True}) as r:
                self.assertEqual(r.status, 200)
                body = await r.text()
                self.assertIn("hello", body)
                self.assertNotIn("handled_by", body)
                # Every SSE event split by \n\n must include a standalone parseable data: {"error": ...} frame.
                error_frames = []
                for block in body.split("\n\n"):
                    for line in block.splitlines():
                        if line.startswith("data: ") and line != "data: [DONE]":
                            parsed = json.loads(line[6:])
                            if "error" in parsed:
                                error_frames.append(parsed)
                self.assertEqual(len(error_frames), 1, f"raw wire body: {body!r}")
                self.assertEqual(error_frames[0]["error"]["message"], bridge.INTERRUPTED)

    async def test_upstream_5xx_and_retryable_statuses_translate_to_424_without_pinning_route(self):
        for status, expected_msg in (
            (502, bridge.INTERRUPTED),
            (503, bridge.INTERRUPTED),
            (504, bridge.TIMED_OUT),
            (408, bridge.TIMED_OUT),
            (409, bridge.INTERRUPTED),
            (429, bridge.INTERRUPTED),
        ):
            async def bad_handler(req, status=status):
                return web.Response(status=status, text="gateway error")

            _, bad_url = await self.start_mock([("POST", "/v1/chat/completions", bad_handler)])
            routes = []
            router = upstream.UpstreamRouter(
                upstream.UpstreamConfig(urls=(bad_url,), key=KEY, connect_timeout=0.5),
                on_route=lambda m, u: routes.append((m, u)),
            )
            self.addAsyncCleanup(router.close)
            proxy = self.make_proxy_server(router, lambda: True)
            await proxy.start_server()
            self.addAsyncCleanup(proxy.close)
            async with ClientSession() as session:
                async with session.post(proxy.make_url("/v1/chat/completions"), json={"model": "mock"}) as r:
                    self.assertEqual(r.status, 424, f"status {status} must translate to non-retryable 424")
                    self.assertEqual((await r.json())["error"]["message"], expected_msg)
            self.assertIsNone(router._active)
            self.assertEqual(routes, [])

        # 401/403 must pass through without pinning the failing URL as active remote route.
        for status in (401, 403):
            async def auth_err(req, status=status):
                return web.Response(status=status, text="denied")

            _, auth_url = await self.start_mock([("POST", "/v1/chat/completions", auth_err)])
            routes = []
            router = upstream.UpstreamRouter(
                upstream.UpstreamConfig(urls=(auth_url,), key=KEY, connect_timeout=0.5),
                on_route=lambda m, u: routes.append((m, u)),
            )
            self.addAsyncCleanup(router.close)
            proxy = self.make_proxy_server(router, lambda: True)
            await proxy.start_server()
            self.addAsyncCleanup(proxy.close)
            async with ClientSession() as session:
                async with session.post(proxy.make_url("/v1/chat/completions"), json={"model": "mock"}) as r:
                    self.assertEqual(r.status, status)
            self.assertIsNone(router._active)
            self.assertEqual(routes, [])

    async def test_session_uses_force_close_connector_to_avoid_stale_keepalive(self):
        router = upstream.UpstreamRouter(upstream.UpstreamConfig(urls=(closed_url(),), key=KEY, connect_timeout=0.5))
        self.addAsyncCleanup(router.close)
        sess = router._session()
        self.assertTrue(sess.connector.force_close)

    async def test_credit_proxy_fetches_remote_and_handles_offline(self):
        async def credit_ok(req):
            return web.json_response({"credits": {"available": 7.5, "limit": 10, "decimals": 1}, "selected": "mock"})

        _, ok_url = await self.start_mock([("GET", "/v1/credit", credit_ok)])
        router = upstream.UpstreamRouter(upstream.UpstreamConfig(urls=(ok_url,), key=KEY, connect_timeout=0.5))
        self.addAsyncCleanup(router.close)
        self.assertEqual(await router.credit(), {
            "credits": {"available": 7.5, "limit": 10, "decimals": 1}, "selected": "mock"})

        dead_router = upstream.UpstreamRouter(upstream.UpstreamConfig(urls=(closed_url(),), key=KEY, connect_timeout=0.5))
        self.addAsyncCleanup(dead_router.close)
        self.assertIsNone(await dead_router.credit())

    async def test_stream_returns_quietly_on_client_connection_error_and_closes_upstream(self):
        router = upstream.UpstreamRouter(upstream.UpstreamConfig(urls=(closed_url(),), key=KEY, connect_timeout=0.5))
        self.addAsyncCleanup(router.close)

        class FakeContent:
            async def iter_any(self):
                yield b"data: part1\n\n"

        resp = mock.Mock(content=FakeContent())
        req = mock.Mock()
        with mock.patch.object(web.StreamResponse, "prepare", new=mock.AsyncMock()), \
                mock.patch.object(web.StreamResponse, "write", new=mock.AsyncMock(side_effect=ConnectionResetError("gone"))):
            out = await router._stream(req, resp)
            self.assertIsInstance(out, web.StreamResponse)
            resp.close.assert_called()

        resp.close.reset_mock()
        with mock.patch.object(web.StreamResponse, "prepare", new=mock.AsyncMock()), \
                mock.patch.object(web.StreamResponse, "write", new=mock.AsyncMock(side_effect=asyncio.CancelledError())):
            with self.assertRaises(asyncio.CancelledError):
                await router._stream(req, resp)
            resp.close.assert_called()


if __name__ == "__main__":
    unittest.main()
