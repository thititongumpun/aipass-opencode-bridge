"""Credit footer on final answers, the history scrub, and the read-only credit.sock monitor. Offline only."""
import asyncio
import json
import os
import re
import socket
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from aiohttp.test_utils import AioHTTPTestCase, TestServer

import bridge as bridge_module
from bridge import FOOTER_LATE, Bridge, application, footer_text, serve_credit, usage_text
from protocol import USAGE_OMITTED, prepare

CREDITS = {"available": 17586.16, "limit": 20000, "decimals": 2}
FOOTER = "\n\nAiPASS · เครดิตคงเหลือ 17,586.16 / 20,000 (87.9%)"
STATE = {"models": ["mock", "other"], "selected": "mock"}
READ = {"type": "function", "function": {"name": "read", "parameters": {
    "type": "object", "properties": {"filePath": {"type": "string"}}, "required": ["filePath"]}}}
USER = [{"role": "user", "content": "สวัสดี"}]


class ScrubTests(unittest.TestCase):
    def test_footer_shape_and_fallback(self):
        self.assertEqual(footer_text({"credits": CREDITS}), FOOTER)
        self.assertEqual(footer_text({"credits": {"available": 5, "limit": 10, "decimals": 0}}),
                         "\n\nAiPASS · เครดิตคงเหลือ 5 / 10 (50.0%)")
        for bad in ({}, {"credits": None}, {"credits": {"available": "x", "limit": 1, "decimals": 0}}):
            self.assertEqual(footer_text(bad), FOOTER_LATE)
        self.assertEqual(FOOTER_LATE, "\n\nAiPASS · อ่านเครดิตไม่ทัน · /aipass-usage")

    def prompt_of(self, messages):
        prompt, decode = prepare({"messages": messages})
        return prompt, decode.messages

    def test_footer_never_goes_upstream_but_other_text_is_untouched(self):
        usage = usage_text({"credits": CREDITS}, "mock")
        history = USER + [
            {"role": "assistant", "content": "ตอบแล้ว" + FOOTER}, {"role": "user", "content": "ต่อ"},
            {"role": "assistant", "content": [{"type": "text", "text": "ส่วนแรก"}, {"type": "text", "text": "ส่วนสอง" + FOOTER_LATE}]},
            {"role": "user", "content": "[[opencode-aipass:usage]]"}, {"role": "assistant", "content": usage},
            {"role": "user", "content": "ผู้ใช้พิมพ์เอง" + FOOTER},  # only assistant turns are scrubbed
            {"role": "assistant", "content": "ตัวอย่าง: AiPASS · เครดิตคงเหลือ 1 / 2 (50.0%) ในประโยค"},
            {"role": "assistant", "content": None, "tool_calls": []}]
        prompt, sent = self.prompt_of(history)
        self.assertEqual(sent[1], {"role": "assistant", "text": "ตอบแล้ว"})
        self.assertEqual(sent[3], {"role": "assistant", "text": "ส่วนแรกส่วนสอง"})
        self.assertEqual(sent[5], {"role": "assistant", "text": USAGE_OMITTED})
        self.assertEqual(sent[6], {"role": "user", "text": "ผู้ใช้พิมพ์เอง" + FOOTER})
        self.assertEqual(sent[7], {"role": "assistant", "text": "ตัวอย่าง: AiPASS · เครดิตคงเหลือ 1 / 2 (50.0%) ในประโยค"})
        self.assertEqual(prompt.count("17,586"), 1)  # only the user's own turn
        self.assertEqual(self.prompt_of(USER)[1], [{"role": "user", "text": "สวัสดี"}])

    def test_invalid_history_still_fails_validation(self):
        for bad in ([{"role": "assistant", "content": 5}], [{"role": "assistant", "content": [{"type": "image"}]}]):
            with self.assertRaises(ValueError):
                prepare({"messages": bad})


class FooterTests(AioHTTPTestCase):
    async def get_server(self, app):
        return TestServer(app, handler_cancellation=True)

    async def get_application(self):
        self.bridge = Bridge()
        self.bridge.footer = True
        self.auth = {"Authorization": "Bearer " + self.bridge.key}
        self.origin = "chrome-extension://" + "a" * 32
        self.reads = 0
        return application(self.bridge)

    async def connect(self, caps=("stream", "credit")):
        ws = await self.client.ws_connect("/extension", origin=self.origin)
        await ws.send_json({"pair": self.bridge.pin})
        await ws.receive_json(timeout=2)
        await ws.send_json({"state": STATE, "caps": list(caps)})
        await asyncio.wait_for(self.bridge.ready.wait(), 2)
        return ws

    def post(self, **body):
        return self.client.post("/v1/chat/completions", headers=self.auth,
                                json={"model": "mock", "messages": USER, **body})

    async def serve(self, ws, task, text="สวัสดีครับ", credits=CREDITS, reads=1):
        """Answers the chat job, then up to `reads` credit reads (a dict is a reading; None leaves it unanswered)."""
        job = await ws.receive_json(timeout=2)
        self.assertIn("prompt", job)
        await ws.send_json({"id": job["id"], "text": text})
        for _ in range(reads):
            read = await ws.receive_json(timeout=2)
            self.assertEqual(set(read), {"id", "op"})
            self.reads += 1
            if credits is not None:
                await ws.send_json({"id": read["id"], "credits": credits})
        return await asyncio.wait_for(task, 5)

    async def test_plain_answer_gets_a_fresh_footer_streaming_or_not(self):
        ws = await self.connect()
        response = await self.serve(ws, asyncio.create_task(self.post()))
        self.assertEqual((await response.json())["choices"][0]["message"]["content"], "สวัสดีครับ" + FOOTER)

        response = await self.serve(ws, asyncio.create_task(self.post(stream=True)))
        frames = [json.loads(f[6:]) for f in (await response.text()).strip().split("\n\n")[:-1]]
        content = "".join(f["choices"][0]["delta"].get("content", "") for f in frames)
        self.assertEqual(content, "สวัสดีครับ" + FOOTER)
        self.assertEqual(frames[-1]["choices"][0]["finish_reason"], "stop")
        self.assertEqual(self.reads, 2)  # a new reading per answer, never a cached one

    async def test_streaming_text_is_released_before_the_footer_and_footer_follows_the_last_delta(self):
        ws = await self.connect()
        task = asyncio.create_task(self.post(stream=True))
        job = await ws.receive_json(timeout=2)
        await ws.send_json({"id": job["id"], "delta": "สวัสดี"})
        await ws.send_json({"id": job["id"], "delta": "ครับ"})
        await ws.send_json({"id": job["id"], "text": "สวัสดีครับ"})
        read = await ws.receive_json(timeout=2)
        await ws.send_json({"id": read["id"], "credits": CREDITS})
        text = await (await asyncio.wait_for(task, 5)).text()
        self.assertEqual(text.count("AiPASS ·"), 1)
        self.assertLess(text.index("สวัสดี"), text.index("AiPASS ·"))

    async def test_slow_reading_gives_the_short_fallback_and_never_fails_the_answer(self):
        ws = await self.connect()
        with mock.patch.object(bridge_module, "FOOTER_WAIT", 0.1):
            response = await self.serve(ws, asyncio.create_task(self.post()), credits=None)
        self.assertEqual(response.status, 200)
        self.assertEqual((await response.json())["choices"][0]["message"]["content"], "สวัสดีครับ" + FOOTER_LATE)

    async def test_old_extension_without_credit_support_and_a_disconnected_tab_use_the_fallback(self):
        ws = await self.connect(caps=("stream",))
        task = asyncio.create_task(self.post())
        job = await ws.receive_json(timeout=2)
        await ws.send_json({"id": job["id"], "text": "ok"})
        content = (await (await asyncio.wait_for(task, 5)).json())["choices"][0]["message"]["content"]
        self.assertEqual(content, "ok" + FOOTER_LATE)

    async def test_nothing_else_carries_a_footer(self):
        ws = await self.connect()
        # a validated tool call, streaming and not
        for stream in (False, True):
            task = asyncio.create_task(self.post(tools=[READ], stream=stream))
            job = await ws.receive_json(timeout=2)
            nonce = re.search(r'"call":"([0-9a-f]{16})"', job["prompt"]).group(1)
            await ws.send_json({"id": job["id"], "text": json.dumps(
                {"call": nonce, "name": "read", "arguments": {"filePath": "a"}})})
            text = await (await asyncio.wait_for(task, 5)).text()
            self.assertIn("tool_calls", text)
            self.assertNotIn("AiPASS ·", text)
        # an invalid tool request, a tab error, structured output, a canceled job
        for reply, extra in [({"text": "{\"call\":\"x\"}"}, {"tools": [READ]}), ({"error": "limit"}, {}),
                             ({"text": "{}"}, {"response_format": {"type": "json_object"}})]:
            task = asyncio.create_task(self.post(**extra))
            job = await ws.receive_json(timeout=2)
            await ws.send_json({"id": job["id"], **reply})
            response = await asyncio.wait_for(task, 5)
            self.assertNotIn("AiPASS ·", await response.text())
        task = asyncio.create_task(self.post(stream=True))
        await ws.receive_json(timeout=2)
        task.cancel()
        self.assertIn("cancel", await ws.receive_json(timeout=2))
        # local answers: title and usage never gain a footer, and cost no extra reading
        system = "You name conversations so the user can find them later in a list of past sessions.\n\nx"
        title = await self.client.post("/v1/chat/completions", headers=self.auth, json={"model": "extension", "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": "<message>\nแก้ไฟล์\n</message>"}]})
        self.assertEqual((await title.json())["choices"][0]["message"]["content"], "แก้ไฟล์")
        usage = asyncio.create_task(self.post(model="extension", messages=[{"role": "user", "content": "/aipass-usage"}]))
        read = await ws.receive_json(timeout=2)
        await ws.send_json({"id": read["id"], "credits": CREDITS})
        content = (await (await asyncio.wait_for(usage, 5)).json())["choices"][0]["message"]["content"]
        self.assertTrue(content.startswith("AiPASS เครดิตคงเหลือ"))
        self.assertNotIn(FOOTER, content)

    async def test_footer_is_off_unless_enabled(self):
        self.bridge.footer = False
        ws = await self.connect()
        task = asyncio.create_task(self.post())
        job = await ws.receive_json(timeout=2)
        await ws.send_json({"id": job["id"], "text": "ok"})
        self.assertEqual((await (await asyncio.wait_for(task, 5)).json())["choices"][0]["message"]["content"], "ok")
        with self.assertRaises(asyncio.TimeoutError):
            await ws.receive_json(timeout=0.2)  # no credit read either


class MonitorTests(AioHTTPTestCase):
    async def get_application(self):
        self.bridge = Bridge()
        self.origin = "chrome-extension://" + "a" * 32
        self.dir = tempfile.TemporaryDirectory(prefix="cs")
        self.addCleanup(self.dir.cleanup)
        self.path = Path(self.dir.name) / "state" / "credit.sock"
        return application(self.bridge)

    async def connect(self):
        ws = await self.client.ws_connect("/extension", origin=self.origin)
        await ws.send_json({"pair": self.bridge.pin})
        await ws.receive_json(timeout=2)
        await ws.send_json({"state": STATE, "caps": ["credit"]})
        await asyncio.wait_for(self.bridge.ready.wait(), 2)
        return ws

    async def fetch(self, path=None):
        reader, writer = await asyncio.open_unix_connection(str(path or self.path))
        line = await asyncio.wait_for(reader.read(), 5)
        writer.close()
        self.assertTrue(line.endswith(b"\n") and line.count(b"\n") == 1)
        return json.loads(line)

    async def test_private_socket_one_compact_line_and_clean_exit(self):
        close = await serve_credit(self.bridge, self.path)
        self.assertEqual((stat.S_IMODE(self.path.stat().st_mode), stat.S_IMODE(self.path.parent.stat().st_mode)), (0o600, 0o700))
        self.assertEqual(await self.fetch(), {"error": "offline"})
        self.bridge.credit_last = None  # the offline answer is shared for a moment too
        ws = await self.connect()
        task = asyncio.create_task(self.fetch())
        read = await ws.receive_json(timeout=2)
        await ws.send_json({"id": read["id"], "credits": CREDITS, "chat": "secret-key"})
        reply = await task
        self.assertEqual(reply, {"credits": CREDITS, "selected": "mock"})  # nothing else leaves the bridge
        await close()
        self.assertFalse(self.path.exists())

    async def test_concurrent_and_repeated_monitors_share_one_reading(self):
        close = await serve_credit(self.bridge, self.path)
        ws = await self.connect()
        tasks = [asyncio.create_task(self.fetch()) for _ in range(6)]
        read = await ws.receive_json(timeout=2)
        await ws.send_json({"id": read["id"], "credits": CREDITS})
        self.assertTrue(all(r["credits"] == CREDITS for r in await asyncio.gather(*tasks)))
        self.assertEqual((await self.fetch())["credits"], CREDITS)  # within the cache window
        with self.assertRaises(asyncio.TimeoutError):
            await ws.receive_json(timeout=0.3)  # still the one reading
        await close()

    async def test_bad_or_missing_reading_is_unavailable_and_old_extension_too(self):
        close = await serve_credit(self.bridge, self.path)
        ws = await self.connect()
        task = asyncio.create_task(self.fetch())
        read = await ws.receive_json(timeout=2)
        await ws.send_json({"id": read["id"], "credits": {"available": -1, "limit": 1, "decimals": 0}})
        self.assertEqual(await task, {"error": "unavailable"})
        self.bridge.credit_last = None
        self.bridge.caps = set()
        self.assertEqual(await self.fetch(), {"error": "unavailable"})
        await close()

    async def test_stale_socket_is_replaced_and_live_or_foreign_paths_are_left_alone(self):
        self.path.parent.mkdir(mode=0o700)
        stale = socket.socket(socket.AF_UNIX)
        stale.bind(str(self.path))
        stale.close()  # nobody listens: a leftover from a crash
        close = await serve_credit(self.bridge, self.path)
        self.assertEqual(await self.fetch(), {"error": "offline"})
        other = Bridge()
        self.assertIsNone(await serve_credit(other, self.path))  # a live socket is never taken over
        self.assertEqual(await self.fetch(), {"error": "offline"})
        await close()
        self.path.write_text("not a socket")
        self.assertIsNone(await serve_credit(self.bridge, self.path))
        self.assertEqual(self.path.read_text(), "not a socket")

    async def test_close_leaves_a_successors_socket_alone(self):
        close = await serve_credit(self.bridge, self.path)
        self.path.unlink()  # someone else replaced it while we ran
        successor = await serve_credit(Bridge(), self.path)
        await close()
        self.assertEqual(await self.fetch(), {"error": "offline"})
        await successor()
        self.assertFalse(self.path.exists())

    async def test_foreign_owned_directory_is_refused(self):
        with mock.patch("bridge.os.getuid", return_value=os.getuid() + 1):
            self.assertIsNone(await serve_credit(self.bridge, self.path))
        self.assertFalse(self.path.exists())


class LauncherTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_the_launcher_turns_footer_and_socket_on_and_the_env_opts_out(self):
        import mobile
        import v2shim
        seen = []

        async def fake(*args, **kwargs):
            seen.append(kwargs)
            return 0

        root = tempfile.TemporaryDirectory(prefix="mb")
        self.addCleanup(root.cleanup)
        exe = Path(root.name) / "shim"
        exe.write_text("#!/bin/sh\n")
        exe.chmod(0o700)
        store = mock.Mock(root=Path(root.name))
        store.password.return_value = "p" * 32
        with mock.patch.object(mobile.bridge, "desktop", fake), mock.patch.object(v2shim, "resolve_opencode_bin", return_value=exe):
            for credits, env, footer in [(False, {}, False), (True, {}, True), (True, {"OPENCODE_AIPASS_CREDIT_FOOTER": "0"}, False),
                                         (True, {"OPENCODE_AIPASS_CREDIT_FOOTER": "Off"}, False)]:
                with mock.patch.dict(os.environ, env):
                    await mobile.run(store, 1, 2, exe, lambda **e: None, lambda *a: asyncio.sleep(0), credits=credits)
                self.assertEqual(seen[-1]["footer"], footer, (credits, env))
                self.assertEqual(seen[-1]["credit_socket"], Path(root.name) / "credit.sock" if credits else None)


if __name__ == "__main__":
    unittest.main()
