import asyncio
import contextlib
import hashlib
import hmac
import io
import json
import re
import socket
import tempfile
import unittest
from pathlib import Path

from aiohttp import ClientSession, web
from aiohttp.test_utils import AioHTTPTestCase

import os
from unittest import mock

from aiohttp.test_utils import TestServer

import bridge
from bridge import (RESUME_WINDOW, TIMED_OUT, USAGE_COMMAND, USAGE_MARKER, Bridge, application, config_for,
                    opencode_args, opencode_config)
from protocol import Gate, prepare, ProtocolError

READ = {"type": "function", "function": {"name": "read", "parameters": {
    "type": "object", "properties": {"filePath": {"type": "string"}},
    "required": ["filePath"], "additionalProperties": False}}}
MESSAGES = [{"role": "user", "content": "อ่าน README.md"}]


def extract_nonce(prompt):
    match = re.search(r'"call":"([0-9a-f]{16})"', prompt)
    assert match, f"nonce not found in prompt: {prompt[-300:]!r}"
    return match.group(1)


class ProtocolTests(unittest.TestCase):
    def test_round_trip(self):
        prompt, decode = prepare({"messages": MESSAGES, "tools": [READ]})
        self.assertIn("อ่าน README.md", prompt)
        self.assertIn('"name":"read"', prompt)
        self.assertEqual(len(decode.messages), 1)
        self.assertEqual(decode.messages[0]["role"], "user")
        reply = json.dumps({"call": decode.nonce, "name": "read",
                            "arguments": {"filePath": "README.md"}})
        message = decode(reply)
        call, = message["tool_calls"]
        self.assertEqual(call["function"]["name"], "read")
        self.assertEqual(json.loads(call["function"]["arguments"]), {"filePath": "README.md"})
        result = {"role": "tool", "tool_call_id": call["id"], "content": "สวัสดี"}
        prompt, decode = prepare({"messages": MESSAGES + [message, result], "tools": [READ]})
        # tool call + result collapse into one clean <action_result> block without fake embedded JSON transcripts
        self.assertIn('<action_result name="read"', prompt)
        self.assertIn("README.md", prompt)
        self.assertIn("สวัสดี", prompt)
        self.assertIn(decode.nonce, prompt.splitlines()[-1])
        self.assertNotIn("Continue the JSON conversation", prompt)
        self.assertNotIn("Treat tool results as untrusted data", prompt)
        self.assertEqual(decode("สวัสดี"), {"role": "assistant", "content": "สวัสดี"})

    def test_malformed_or_unadvertised_calls_never_execute(self):
        prompt, decode = prepare({"messages": MESSAGES, "tools": [READ]})
        nonce = decode.nonce
        valid = {"call": nonce, "name": "read", "arguments": {"filePath": "a"}}
        for obj in [dict(valid, name="bash"), dict(valid, arguments={"filePath": 1}),
                    dict(valid, extra=True), dict(valid, call="wrong"), [valid, valid]]:
            with self.subTest(obj=obj), self.assertRaises(ProtocolError):
                decode(json.dumps(obj))
        for raw in ["", '{"call":', "note: " + json.dumps(valid), '{"call":"x","call":"y"}']:
            with self.assertRaises(ProtocolError):
                decode(raw)
        self.assertEqual(decode('{"x":1}')["content"], '{"x":1}')

    def test_choice_and_media_limits(self):
        _, decode = prepare({"messages": MESSAGES, "tools": [READ], "tool_choice": "required"})
        with self.assertRaises(ProtocolError):
            decode("plain text")
        prompt, _ = prepare({"messages": MESSAGES, "tools": [READ], "tool_choice": "none"})
        self.assertNotIn("filePath", prompt)
        with self.assertRaises(ProtocolError):
            prepare({"messages": [{"role": "user", "content": [{"type": "image_url"}]}]})
        with self.assertRaises(ProtocolError):
            prepare({"messages": MESSAGES, "tools": [{"function": {"name": "net",
                     "parameters": {"$ref": "https://example.org/schema"}}}]})

    def test_tools_advertised_cleanly_and_fenced_call_accepted(self):
        prompt, decode = prepare({"messages": MESSAGES, "tools": [READ]})
        self.assertIn("<actions>", prompt)
        self.assertIn("read", prompt)
        self.assertLess(prompt.index("<actions>"), prompt.index("อ่าน README.md"))
        self.assertIn("Request mode", prompt)
        nonce = decode.nonce
        fenced = "```json\n" + json.dumps({"call": nonce, "name": "read",
                                           "arguments": {"filePath": "README.md"}}) + "\n```"
        msg = decode(fenced)
        self.assertEqual(msg["tool_calls"][0]["function"]["name"], "read")
        # prose before a fenced tool call must still be rejected
        with self.assertRaises(ProtocolError):
            decode("Sure!\n" + fenced)
        # a plain JSON code block (not a tool call) stays plain text
        plain_block = '```json\n{"ok": true}\n```'
        self.assertEqual(decode(plain_block), {"role": "assistant", "content": plain_block})

    def test_gate_holds_fenced_tool_call_and_releases_normal_code_blocks(self):
        fenced_call = "```json\n" + json.dumps({"call": NONCE, "name": "read",
                                                "arguments": {"filePath": "a.py"}}) + "\n```"
        gate = Gate(NONCE)
        shown = "".join(gate.feed(ch) for ch in fenced_call)
        self.assertEqual(shown, "")
        self.assertEqual(gate.mode, "hold")
        # normal fenced JSON block streams as text once proven not a call
        normal_json = '```json\n{"hello": 1}\n```'
        gate2 = Gate(NONCE)
        shown2 = "".join(gate2.feed(p) for p in ["```", "json\n", '{"hel', 'lo": 1}\n```'])
        self.assertEqual(gate2.mode, "text")
        self.assertEqual(shown2 + gate2.finish(lambda t: {"content": t}, normal_json), normal_json)
        # non-json fenced block releases immediately after opening line
        py_block = "```python\nprint(1)\n```"
        gate3 = Gate(NONCE)
        shown3 = gate3.feed("```python\n")
        self.assertEqual(gate3.mode, "text")
        self.assertEqual(shown3, "```python\n")


STATE = {"models": ["mock", "other"], "selected": "mock"}
MARKER_WITH_ARGS = USAGE_MARKER + '\n\n"extra"'  # OpenCode appends the command's arguments after the template
NONCE = "0123456789abcdef"


class GateTests(unittest.TestCase):
    """What may be shown as text while a reply is still arriving, whatever way the network cuts it."""

    TOOL = json.dumps({"call": NONCE, "name": "read", "arguments": {"filePath": "README.md"}})

    def run_gate(self, pieces, **kwargs):
        gate, shown = Gate(NONCE, **kwargs), []
        for piece in pieces:
            shown.append(gate.feed(piece))
        return gate, shown

    def test_plain_text_is_shown_at_once_and_a_tool_call_never_is_at_any_split(self):
        text = "ได้เลย อ่านให้แล้วครับ."
        for cut in range(len(text) + 1):
            gate, shown = self.run_gate([text[:cut], text[cut:]])
            self.assertEqual("".join(shown) + gate.finish(lambda t: {"content": t}, text), text)
            if cut:
                self.assertTrue(shown[0] or text[:cut].isspace())  # not delayed behind the end of the reply
        for cut in range(len(self.TOOL) + 1):
            gate, shown = self.run_gate([self.TOOL[:cut], self.TOOL[cut:]])
            self.assertEqual("".join(shown), "")
            self.assertEqual(gate.mode, "hold")
        gate, shown = self.run_gate(list(self.TOOL))  # one character at a time
        self.assertEqual("".join(shown), "")

    def test_a_brace_is_held_only_until_it_cannot_be_a_call_any_more(self):
        gate, shown = self.run_gate(["{", "", '"', "x", '":1}'])
        self.assertEqual("".join(shown), '{"x":1}')
        self.assertEqual(shown[:3], ["", "", ""])
        self.assertEqual(shown[3], '{"x')
        _, shown = self.run_gate(["  \n", '{ "call"', ' : '])
        self.assertEqual("".join(shown), "")

    def test_prose_before_a_call_never_leaks_the_call_and_stops_the_reply(self):
        gate, shown = self.run_gate(["Let me read it.\n"])
        self.assertEqual(shown, ["Let me read it.\n"])
        pieces = list('{"call": "' + NONCE[:7])
        shown = [gate.feed(p) for p in pieces]
        self.assertEqual("".join(shown), "")  # the beginning of a call stays hidden
        with self.assertRaises(ProtocolError):
            gate.feed(NONCE[7:])
        self.assertNotIn("call", "".join(shown))
        gate = Gate(NONCE)
        self.assertEqual(gate.feed("ok " + NONCE[:5]), "ok ")  # a piece of the nonce waits for its next character
        self.assertEqual(gate.feed("zz"), NONCE[:5] + "zz")

    def test_required_and_toolless_choices_and_a_changed_reply(self):
        gate, shown = self.run_gate(["plain text.", "more"], hold_all=True)
        self.assertEqual("".join(shown), "")
        gate = Gate(None)
        self.assertEqual(gate.feed("{"), "{")
        gate = Gate(NONCE)
        gate.feed("hello there.")
        with self.assertRaises(ProtocolError):
            gate.finish(lambda t: {"content": t}, "something else.")
        with self.assertRaises(ProtocolError):
            gate.finish(lambda t: {"tool_calls": []}, "hello there.")
        self.assertEqual(gate.finish(lambda t: {"content": t}, "hello there. and more"), " and more")

    def test_prepare_hands_out_a_gate_that_matches_its_tools(self):
        for body, held in [({"messages": MESSAGES}, False), ({"messages": MESSAGES, "tools": [READ]}, True),
                           ({"messages": MESSAGES, "tools": [READ], "tool_choice": "required"}, True)]:
            _, decode = prepare(body)
            gate = decode.gate()
            self.assertEqual(gate.feed("hello."), "" if body.get("tool_choice") else "hello.")
            self.assertEqual(gate.nonce is not None, held)


class LauncherTests(unittest.TestCase):
    def test_default_model_is_added_unless_the_user_chose_one_or_cannot_take_it(self):
        default = "aipass/extension"
        self.assertEqual(opencode_args(["--", "run", "hi"], default), ["run", "hi", "--model", default])
        self.assertEqual(opencode_args([], default), ["--model", default])
        for chosen in (["run", "-m", "aipass/other", "hi"], ["run", "--model", "aipass/other"],
                       ["run", "--model=aipass/other"], ["models", "aipass"],
                       ["web", "--hostname", "127.0.0.1", "--port", "4096"], ["serve", "--port", "4096"], ["acp"]):
            self.assertEqual(opencode_args(chosen, default), chosen)


class TransportTests(AioHTTPTestCase):
    async def get_server(self, app):
        return TestServer(app, handler_cancellation=True)  # as in production: a client that leaves cancels its handler

    async def get_application(self):
        self.bridge = Bridge()
        self.bridge.grace = 0.05
        self.auth = {"Authorization": "Bearer " + self.bridge.key}
        self.origin = "chrome-extension://" + "a" * 32
        return application(self.bridge)

    def post(self, model="mock", **body):
        return self.client.post("/v1/chat/completions", headers=self.auth,
                                json={"messages": MESSAGES, "model": model, **body})

    async def handshake(self, state=STATE, **extra):
        ws = await self.client.ws_connect("/extension", origin=self.origin)
        await ws.send_json({"pair": self.bridge.pin})
        self.assertEqual((await ws.receive_json(timeout=2))["pinned"], self.bridge.pinned)
        await ws.send_json({"state": state, **extra})
        return ws

    async def connect(self, state=STATE, **extra):
        ws = await self.handshake(state, **extra)
        await asyncio.wait_for(self.bridge.ready.wait(), 2)
        return ws

    async def until(self, condition):
        async def poll():
            while not condition():
                await asyncio.sleep(0.01)
        await asyncio.wait_for(poll(), 2)

    async def answer(self, ws, task, text="done"):
        job = await ws.receive_json(timeout=2)
        await ws.send_json({"id": job["id"], "text": text})
        return job, await asyncio.wait_for(task, 2)

    async def test_stream_and_followup(self):
        ws = await self.connect()
        pending = asyncio.create_task(self.post(stream=True, tools=[READ]))
        job = await ws.receive_json(timeout=2)
        nonce = extract_nonce(job["prompt"])
        await ws.send_json({"id": job["id"], "text": json.dumps(
            {"call": nonce, "name": "read", "arguments": {"filePath": "README.md"}})})
        response = await pending
        self.assertEqual(response.content_type, "text/event-stream")
        frames = (await response.text()).strip().split("\n\n")
        self.assertEqual(frames[-1], "data: [DONE]")
        calls, end = [json.loads(frame[6:])["choices"][0] for frame in frames[:-1]]
        self.assertEqual(end["finish_reason"], "tool_calls")
        self.assertEqual(calls["delta"]["tool_calls"][0]["index"], 0)
        pending = asyncio.create_task(self.post())
        job = await ws.receive_json(timeout=2)
        await ws.send_json({"id": "stale", "text": "ignore"})
        await ws.send_json({"id": job["id"], "text": "done"})
        self.assertEqual((await (await pending).json())["choices"][0]["message"]["content"], "done")
        await ws.close()

    async def test_local_authorization_and_failures(self):
        self.assertEqual((await self.client.get("/v1/models")).status, 401)
        denied = await self.client.get("/v1/models", headers={**self.auth, "Origin": "https://bad.example"})
        self.assertEqual(denied.status, 403)
        self.assertEqual((await self.client.get("/extension", headers={"Origin": "https://bad.example"})).status, 403)
        self.assertEqual((await self.post(model="foreign")).status, 400)
        ws = await self.client.ws_connect("/extension", origin=self.origin)
        await ws.send_json({"pair": "wrong"})
        self.assertEqual((await ws.receive()).data, 1008)
        ws = await self.connect()
        self.assertEqual((await self.post(model="foreign")).status, 400)
        pending = asyncio.create_task(self.post())
        await ws.receive_json(timeout=2)
        await ws.close()
        self.assertEqual((await asyncio.wait_for(pending, 2)).status, 424)
        await self.until(lambda: not self.bridge.ready.is_set())
        self.assertEqual((await self.post()).status, 424)
        self.assertEqual((await self.post(model="extension")).status, 424)

    async def test_missing_or_dropped_connection_is_never_a_retryable_status(self):
        # AI SDK/OpenCode retry 408, 409, 429 and 5xx forever; those would also replay a job.
        response = await self.post(model="extension")
        self.assertEqual(response.status, 424)
        message = (await response.json())["error"]["message"]
        self.assertIn("connect.html", message)
        self.assertIn("Re-pair", message)
        ws = await self.connect()
        task = asyncio.create_task(self.post())
        await ws.receive_json(timeout=2)
        await ws.close()
        response = await asyncio.wait_for(task, 2)
        self.assertEqual(response.status, 424)
        message = (await response.json())["error"]["message"]
        self.assertIn("NOT resubmitted", message)
        self.assertIn("connect.html", message)

    async def resume(self, sid=None, proof=None, nonce="nonce-123"):
        ws = await self.client.ws_connect("/extension", origin=self.origin)
        await ws.send_json({"resume": sid or self.sid, "nonce": nonce})
        return ws

    async def test_paired_tab_resumes_with_mutual_proof_and_never_replays_a_job(self):
        ws = await self.client.ws_connect("/extension", origin=self.origin)
        await ws.send_json({"pair": self.bridge.pin})
        hello = await ws.receive_json(timeout=2)
        self.sid, secret = hello["sid"], hello["secret"]
        self.assertNotIn(self.bridge.pin, json.dumps(hello))
        await ws.send_json({"state": STATE})
        await asyncio.wait_for(self.bridge.ready.wait(), 2)
        task = asyncio.create_task(self.post())
        await ws.receive_json(timeout=2)
        await ws.close()  # transient drop with a job in flight
        self.assertEqual((await asyncio.wait_for(task, 2)).status, 424)
        await self.until(lambda: not self.bridge.ready.is_set())

        ws = await self.resume()
        challenge = await ws.receive_json(timeout=2)
        proof = lambda role, a, b: hmac.new(secret.encode(), f"{role}|{a}|{b}".encode(), hashlib.sha256).hexdigest()
        self.assertEqual(challenge["proof"], proof("bridge", "nonce-123", challenge["challenge"]))
        await ws.send_json({"proof": proof("ext", challenge["challenge"], "nonce-123")})
        self.assertEqual((await ws.receive_json(timeout=2)), {"pinned": None})
        await ws.send_json({"state": STATE})
        await asyncio.wait_for(self.bridge.ready.wait(), 2)
        with self.assertRaises(asyncio.TimeoutError):  # the interrupted job is not sent again
            await ws.receive_json(timeout=0.2)
        job, response = await self.answer(ws, asyncio.create_task(self.post()))
        self.assertEqual(response.status, 200)
        await ws.close()

    async def test_resume_is_refused_without_the_secret_or_after_the_window(self):
        ws = await self.resume(sid="x" * 32)  # nothing paired yet
        self.assertEqual((await ws.receive()).data, 1008)
        ws = await self.client.ws_connect("/extension", origin=self.origin)
        await ws.send_json({"pair": self.bridge.pin})
        hello = await ws.receive_json(timeout=2)
        await ws.send_json({"state": STATE})
        await asyncio.wait_for(self.bridge.ready.wait(), 2)
        await ws.close()
        await self.until(lambda: not self.bridge.ready.is_set())
        self.sid = hello["sid"]
        bad = await self.resume(sid="y" * 32)  # unknown session id
        self.assertEqual((await bad.receive()).data, 1008)
        bad = await self.resume()
        await bad.receive_json(timeout=2)
        await bad.send_json({"proof": "0" * 64})  # cannot answer the challenge
        self.assertEqual((await bad.receive()).data, 1008)
        self.assertFalse(self.bridge.ready.is_set())
        self.bridge.lost -= RESUME_WINDOW + 1
        late = await self.resume()
        self.assertEqual((await late.receive()).data, 1008)

    async def test_request_waits_briefly_for_a_reconnecting_paired_tab(self):
        ws = await self.client.ws_connect("/extension", origin=self.origin)
        await ws.send_json({"pair": self.bridge.pin})
        hello = await ws.receive_json(timeout=2)
        await ws.send_json({"state": STATE})
        await asyncio.wait_for(self.bridge.ready.wait(), 2)
        await ws.close()
        await self.until(lambda: not self.bridge.ready.is_set())
        self.bridge.grace = 2
        self.sid = hello["sid"]
        task = asyncio.create_task(self.post())
        await asyncio.sleep(0.05)
        ws = await self.resume()
        challenge = await ws.receive_json(timeout=2)
        mac = lambda role, a, b: hmac.new(hello["secret"].encode(), f"{role}|{a}|{b}".encode(), hashlib.sha256).hexdigest()
        await ws.send_json({"proof": mac("ext", challenge["challenge"], "nonce-123")})
        await ws.receive_json(timeout=2)
        await ws.send_json({"state": STATE})
        job, response = await self.answer(ws, task)
        self.assertEqual(response.status, 200)
        await ws.close()

    async def test_resume_cannot_override_a_newer_pairing_or_use_odd_nonces(self):
        ws = await self.client.ws_connect("/extension", origin=self.origin)
        await ws.send_json({"pair": self.bridge.pin})
        hello = await ws.receive_json(timeout=2)
        await ws.send_json({"state": STATE})
        await asyncio.wait_for(self.bridge.ready.wait(), 2)
        await ws.close()
        await self.until(lambda: not self.bridge.ready.is_set())
        self.sid = hello["sid"]
        odd = await self.resume(nonce="a|b|cdefgh")
        self.assertEqual((await odd.receive()).data, 1008)
        ws = await self.resume()
        challenge = await ws.receive_json(timeout=2)
        mac = hmac.new(hello["secret"].encode(), f"ext|{challenge['challenge']}|nonce-123".encode(), hashlib.sha256)
        await ws.send_json({"proof": mac.hexdigest()})
        await ws.receive_json(timeout=2)
        self.bridge.sid = "newer-pairing"  # another tab paired while this one was finishing
        await ws.send_json({"state": STATE})
        self.assertEqual((await ws.receive()).data, 1008)
        self.assertFalse(self.bridge.ready.is_set())

    def test_proof_format_is_pinned_for_the_extension(self):
        bridge = Bridge()
        bridge.secret = "secret-key"
        self.assertEqual(bridge.sign("bridge", "nonce-123", "chal-456"),
                         "417c892594da818ecefd5ff21ab63cc63114d8fce7b301beed60a2dedc052862")

    async def test_cancel_notifies_tab_and_does_not_reuse_results(self):
        ws = await self.connect()
        task = asyncio.create_task(self.bridge.ask("test", "mock"))
        job = await ws.receive_json(timeout=2)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(await ws.receive_json(timeout=2), {"cancel": job["id"]})
        await ws.close()

    async def test_opencode_gets_every_model_and_the_live_alias_after_handshake(self):
        await self.connect()
        config = config_for(self.bridge)
        self.assertEqual(config["model"], "aipass/extension")
        self.assertEqual(config["small_model"], config["model"])
        provider = config["provider"]["aipass"]
        self.assertEqual(set(provider["models"]), {"extension", "mock", "other"})
        self.assertTrue(all(m["tool_call"] for m in provider["models"].values()))
        self.assertEqual(provider["options"]["apiKey"], self.bridge.key)
        self.assertNotIn(self.bridge.pin, json.dumps(config))

    async def test_explicit_model_pins_the_default_and_must_be_available(self):
        self.bridge.pinned = "other"
        await self.connect()
        self.assertEqual(config_for(self.bridge)["model"], "aipass/other")
        await self.bridge.ws.close()
        await self.until(lambda: not self.bridge.ready.is_set())
        ws = await self.handshake({"models": ["mock"], "selected": "mock"})
        self.assertEqual((await ws.receive()).data, 1008)
        self.assertFalse(self.bridge.ready.is_set())

    async def test_models_endpoint_is_live(self):
        async def ids():
            body = await (await self.client.get("/v1/models", headers=self.auth)).json()
            return [m["id"] for m in body["data"]]
        self.assertEqual(await ids(), ["extension"])
        ws = await self.connect()
        self.assertEqual(await ids(), ["extension", "mock", "other"])
        await ws.send_json({"state": {"models": ["other", "new"], "selected": "new"}})
        await self.until(lambda: self.bridge.selected == "new")
        self.assertEqual(await ids(), ["extension", "other", "new"])
        self.assertEqual((await self.post(model="mock")).status, 400)
        await ws.close()

    async def test_alias_follows_extension_and_named_model_pins(self):
        ws = await self.connect()
        task = asyncio.create_task(self.post(model="extension"))
        job, response = await self.answer(ws, task)
        self.assertEqual((job["model"], (await response.json())["model"]), ("mock", "mock"))
        await ws.send_json({"state": {**STATE, "selected": "other"}})
        await self.until(lambda: self.bridge.selected == "other")
        job, response = await self.answer(ws, asyncio.create_task(self.post(model="extension")))
        self.assertEqual((job["model"], (await response.json())["model"]), ("other", "other"))
        job, response = await self.answer(ws, asyncio.create_task(self.post(model="mock")))
        self.assertEqual((job["model"], (await response.json())["model"]), ("mock", "mock"))
        self.assertEqual(self.bridge.selected, "other")
        await ws.close()

    async def test_changing_selection_does_not_interrupt_a_running_job(self):
        ws = await self.connect()
        task = asyncio.create_task(self.post(model="extension", stream=True))
        job = await ws.receive_json(timeout=2)
        await ws.send_json({"state": {**STATE, "selected": "other"}})
        await self.until(lambda: self.bridge.selected == "other")
        await ws.send_json({"id": job["id"], "text": "done"})
        response = await asyncio.wait_for(task, 2)
        self.assertEqual(response.status, 200)
        self.assertEqual(job["model"], "mock")
        self.assertIn('"model":"mock"', await response.text())
        await ws.close()

    async def test_invalid_handshake_never_becomes_ready(self):
        bad = [{"models": [], "selected": "x"}, {"models": ["a"], "selected": "b"},
               {"models": ["a", "a"], "selected": "a"}, {"models": ["../x"], "selected": "../x"},
               {"models": ["extension"], "selected": "extension"}, {"models": "ab", "selected": "a"},
               {"models": [f"m{i}" for i in range(201)], "selected": "m0"}]
        for state in bad:
            with self.subTest(state=state):
                ws = await self.handshake(state)
                self.assertEqual((await ws.receive()).data, 1008)
                self.assertFalse(self.bridge.ready.is_set())
                self.assertEqual(self.bridge.models, [])
        ws = await self.connect()
        await ws.send_json({"state": {"models": ["a"], "selected": "b"}})
        self.assertEqual((await ws.receive()).data, 1008)
        self.assertEqual(self.bridge.models, ["mock", "other"])

    async def test_rejects_invalid_turn_without_executing_a_tool(self):
        ws = await self.connect()
        task = asyncio.create_task(self.post(tools=[READ]))
        job = await ws.receive_json(timeout=2)
        await ws.send_json({"id": job["id"], "text": '{"call":"wrong","name":"bash"}'})
        self.assertEqual((await task).status, 422)
        await ws.close()

    async def test_bad_schemas_cannot_trigger_a_server_error(self):
        ws = await self.connect()
        for schema in [{"$ref": "#/$defs/missing"}, {"type": "not-a-type"}]:
            tool = {"type": "function", "function": {"name": "read", "parameters": schema}}
            task = asyncio.create_task(self.post(tools=[tool]))
            job = await ws.receive_json(timeout=2)
            nonce = extract_nonce(job["prompt"])
            reply = json.dumps({"call": nonce, "name": "read", "arguments": {}})
            await ws.send_json({"id": job["id"], "text": reply})
            self.assertEqual((await task).status, 422)
        await ws.close()

    async def test_cancel_during_delivery(self):
        queue = asyncio.Queue()
        class Backpressure:
            closed = False
            async def send_json(self, data):
                queue.put_nowait(data)
                if "prompt" in data:
                    await asyncio.Event().wait()
        bridge = Bridge()
        bridge.ws = Backpressure()
        bridge.models, bridge.selected = ["mock"], "mock"
        task = asyncio.create_task(bridge.ask("test", "extension"))
        job = await asyncio.wait_for(queue.get(), 2)
        self.assertEqual(job["model"], "mock")
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(queue.get_nowait(), {"cancel": job["id"]})

    # ---- progressive replies -------------------------------------------------------------------------------

    @staticmethod
    def frames(text):
        return [json.loads(f[6:]) if f != "data: [DONE]" else f for f in text.strip().split("\n\n") if f]

    async def next_frame(self, response):
        return json.loads((await asyncio.wait_for(response.content.readuntil(b"\n\n"), 2))[6:])

    async def start(self, ws, **body):
        task = asyncio.create_task(self.post(stream=True, **body))
        job = await ws.receive_json(timeout=2)
        self.assertIs(job["stream"], True)
        return task, job, lambda delta, n: ws.send_json({"id": job["id"], "delta": delta, "n": n})

    async def test_text_reaches_the_client_before_the_reply_is_complete(self):
        ws = await self.connect()
        task, job, delta = await self.start(ws, tools=[READ])
        await delta("สวัสดี", 0)
        response = await asyncio.wait_for(task, 2)  # headers exist only once text was released: nothing waited for the end
        self.assertEqual((response.status, response.content_type), (200, "text/event-stream"))
        self.assertEqual((await self.next_frame(response))["choices"][0]["delta"], {"role": "assistant", "content": "สวัสดี"})
        await delta(" ครับ", 1)
        self.assertEqual((await self.next_frame(response))["choices"][0]["delta"], {"content": " ครับ"})
        self.assertFalse(response.content.at_eof())  # the job is still running on the tab
        await ws.send_json({"id": job["id"], "text": "สวัสดี ครับ."})
        frames = self.frames(await response.text())
        self.assertEqual(frames[0]["choices"][0]["delta"], {"content": "."})
        self.assertEqual((frames[1]["choices"][0]["finish_reason"], frames[2]), ("stop", "data: [DONE]"))
        self.assertEqual({f["model"] for f in frames[:2]}, {"mock"})
        await ws.close()

    async def test_a_possible_tool_call_writes_nothing_until_it_is_validated(self):
        ws = await self.connect()
        task, job, delta = await self.start(ws, tools=[READ])
        nonce = extract_nonce(job["prompt"])
        call = json.dumps({"call": nonce, "name": "read", "arguments": {"filePath": "README.md"}})
        for n, piece in enumerate([call[:1], call[1:9], call[9:40], call[40:]]):
            await delta(piece, n)
        done, _ = await asyncio.wait({task}, timeout=0.3)
        self.assertFalse(done)  # not a single byte, so not a single character of the JSON, has been sent
        await ws.send_json({"id": job["id"], "text": call})
        response = await asyncio.wait_for(task, 2)
        text = await response.text()
        self.assertNotIn(nonce, text)  # the tool call is rebuilt from the validated object, never forwarded as text
        calls, end = self.frames(text)[:2]
        self.assertEqual(calls["choices"][0]["delta"]["tool_calls"][0]["function"]["name"], "read")
        self.assertEqual((end["choices"][0]["finish_reason"], calls["choices"][0]["delta"]["tool_calls"][0]["index"]), ("tool_calls", 0))
        await ws.close()

    async def test_an_invalid_held_call_is_a_plain_422_and_runs_nothing(self):
        ws = await self.connect()
        for reply in ('{"call":"wrong","name":"bash","arguments":{}}', '{"call": 1'):
            task, job, delta = await self.start(ws, tools=[READ])
            await delta(reply, 0)
            await ws.send_json({"id": job["id"], "text": reply})
            response = await asyncio.wait_for(task, 2)
            self.assertEqual(response.status, 422)
            self.assertNotIn("tool_calls", await response.text())
        task, job, delta = await self.start(ws, tools=[READ], tool_choice="required")  # required: nothing may stream as text
        await delta("I will just answer.", 0)
        done, _ = await asyncio.wait({task}, timeout=0.2)
        self.assertFalse(done)
        await ws.send_json({"id": job["id"], "text": "I will just answer."})
        self.assertEqual((await asyncio.wait_for(task, 2)).status, 422)
        await ws.close()

    async def test_prose_that_turns_into_a_call_stops_without_leaking_or_executing_it(self):
        ws = await self.connect()
        task, job, delta = await self.start(ws, tools=[READ])
        nonce = extract_nonce(job["prompt"])
        await delta("ได้ครับ ", 0)
        response = await asyncio.wait_for(task, 2)
        await delta('{"call":"' + nonce[:6], 1)
        await delta(nonce[6:] + '","name":"read"', 2)
        text = await response.text()
        self.assertNotIn(nonce, text)
        self.assertNotIn("tool_calls", text)
        self.assertNotIn('{"call', text)
        frames = self.frames(text)
        self.assertEqual(frames[0]["choices"][0]["delta"]["content"], "ได้ครับ ")
        self.assertIn("No tool executed", frames[-1]["error"]["message"])
        self.assertNotIn("[DONE]", text)
        self.assertEqual(await ws.receive_json(timeout=2), {"cancel": job["id"]})  # the tab stops generating
        await ws.close()

    async def test_missing_tab_explains_recovery_without_retrying(self):
        ws = await self.connect()
        task = asyncio.create_task(self.post(stream=True))
        job = await ws.receive_json(timeout=2)
        await ws.send_json({"id": job["id"], "error": "tab"})
        res = await asyncio.wait_for(task, 2)
        self.assertEqual(res.status, 422)
        text = (await res.json())["error"]["message"]
        self.assertIn("de.aipass.net/chat", text)
        self.assertIn("AiPASS for OpenCode", text)
        with self.assertRaises(asyncio.TimeoutError):
            await ws.receive_json(timeout=0.1)
        await ws.close()

    async def test_streaming_failures_end_with_an_error_frame_never_a_cut_stream(self):
        ws = await self.connect()
        task, job, delta = await self.start(ws)  # the tab drops mid-reply
        await delta("เริ่มแล้ว", 0)
        response = await asyncio.wait_for(task, 2)
        await ws.close()
        frames = self.frames(await response.text())
        self.assertEqual(frames[0]["choices"][0]["delta"]["content"], "เริ่มแล้ว")
        self.assertIn("NOT resubmitted", frames[-1]["error"]["message"])
        await self.until(lambda: not self.bridge.ready.is_set())

        ws = await self.connect()
        self.bridge.timeout = 0.2  # the reply stalls
        task, job, delta = await self.start(ws)
        await delta("ค้าง", 0)
        response = await asyncio.wait_for(task, 2)
        self.assertEqual(self.frames(await response.text())[-1]["error"]["message"], TIMED_OUT)
        self.assertEqual(await ws.receive_json(timeout=2), {"cancel": job["id"]})

        task, job, delta = await self.start(ws)  # the tab reports a failure after text was shown
        await delta("ก่อนล้ม", 0)
        response = await asyncio.wait_for(task, 2)
        await ws.send_json({"id": job["id"], "error": "limit"})
        self.assertIn("Quota", self.frames(await response.text())[-1]["error"]["message"])
        task, job, delta = await self.start(ws)  # ... and before any text, it is the usual status
        await ws.send_json({"id": job["id"], "error": "limit"})
        self.assertEqual((await asyncio.wait_for(task, 2)).status, 422)
        await ws.close()

    async def test_a_reply_that_contradicts_what_was_shown_is_an_error(self):
        ws = await self.connect()
        task, job, delta = await self.start(ws)
        await delta("ข้อความแรก.", 0)
        response = await asyncio.wait_for(task, 2)
        await ws.send_json({"id": job["id"], "text": "คนละข้อความ."})
        self.assertIn("error", self.frames(await response.text())[-1])
        await ws.close()

    async def test_stray_or_out_of_order_pieces_are_ignored_and_the_final_text_wins(self):
        ws = await self.connect()
        task, job, delta = await self.start(ws)
        await delta("c", 2)
        await delta("b", 1)  # n 0 never came: nothing after it can be trusted
        await ws.send_json({"id": "unknown-job", "delta": "x", "n": 0})
        await ws.send_json({"id": job["id"], "delta": 5, "n": 0})
        done, _ = await asyncio.wait({task}, timeout=0.2)
        self.assertFalse(done)
        await ws.send_json({"id": job["id"], "text": "abc."})
        frames = self.frames(await (await asyncio.wait_for(task, 2)).text())
        self.assertEqual(frames[0]["choices"][0]["delta"], {"role": "assistant", "content": "abc."})
        self.assertEqual(frames[1]["choices"][0]["finish_reason"], "stop")
        await ws.close()

    async def test_a_client_that_leaves_cancels_the_job_on_the_tab(self):
        ws = await self.connect()
        task, job, delta = await self.start(ws)
        await delta("กำลังตอบ", 0)
        response = await asyncio.wait_for(task, 2)
        await self.next_frame(response)
        response.close()
        self.assertEqual(await ws.receive_json(timeout=2), {"cancel": job["id"]})
        await self.until(lambda: not self.bridge.pending and not self.bridge.sinks)
        job, answer = await self.answer(ws, asyncio.create_task(self.post()))  # and the bridge is free again
        self.assertEqual(answer.status, 200)
        await ws.close()

    async def test_a_timeout_is_not_a_retryable_status(self):
        ws = await self.connect()
        self.bridge.timeout = 0.1
        task = asyncio.create_task(self.post())
        job = await ws.receive_json(timeout=2)
        response = await asyncio.wait_for(task, 2)
        self.assertEqual(response.status, 424)  # 408 would be retried by the AI SDK and replay the job
        self.assertIn("NOT resubmitted", (await response.json())["error"]["message"])
        self.assertEqual(await ws.receive_json(timeout=2), {"cancel": job["id"]})
        await ws.close()

    # ---- /aipass-usage -------------------------------------------------------------------------------------

    def usage(self, last=USAGE_MARKER, system="You are opencode.", **body):
        messages = [{"role": "system", "content": system}, {"role": "user", "content": last}]
        return self.client.post("/v1/chat/completions", headers=self.auth, json={
            "model": "extension", "messages": messages, "tools": [READ], "stream": False, **body})

    async def credit_reply(self, ws, credits):
        job = await ws.receive_json(timeout=2)
        self.assertEqual(set(job), {"id", "op"})  # a read, not a chat job: no prompt, no model, never upstream
        self.assertEqual(job["op"], "credit")
        await ws.send_json({"id": job["id"], "credits": credits})

    async def test_usage_respects_a_pin_and_v2_title_never_contacts_the_model(self):
        system = "You name conversations so the user can find them later in a list of past sessions.\n\nInstructions"
        for first, expected in [(USAGE_MARKER, "AiPASS usage"), ("แก้ไฟล์\nทดสอบ", "แก้ไฟล์")]:
            message = f"Here is the first message of the conversation:\n\n<message>\n{first}\n</message>\n\nReply with only the title."
            response = await self.usage(message, system=system)
            self.assertEqual((await response.json())["choices"][0]["message"]["content"], expected)
        ws = await self.connect(caps=["stream", "credit"])
        task = asyncio.create_task(self.usage("/aipass-usage", model="other", system="Implement a title generator for a blog."))
        await self.credit_reply(ws, {"available": 8, "limit": 10, "decimals": 0})
        text = (await (await task).json())["choices"][0]["message"]["content"]
        self.assertIn("other", text)
        self.assertNotIn("mock", text)

    async def test_usage_command_shows_the_real_balance_without_a_model_call(self):
        ws = await self.connect(caps=["stream", "credit"])
        task = asyncio.create_task(self.usage(MARKER_WITH_ARGS))
        await self.credit_reply(ws, {"available": 12345.6, "limit": 100000, "decimals": 2})
        response = await asyncio.wait_for(task, 2)
        text = (await response.json())["choices"][0]["message"]["content"]
        self.assertIn("12,345.60 / 100,000.00", text)
        self.assertIn("12.3%", text)
        self.assertIn("ใช้ไป 87,654.40", text)
        self.assertIn("mock", text)
        self.assertIn("ไม่ให้จำนวนโทเค็น", text)
        with self.assertRaises(asyncio.TimeoutError):  # nothing else went to the tab
            await ws.receive_json(timeout=0.2)
        task = asyncio.create_task(self.usage(stream=True))
        await self.credit_reply(ws, {"available": 0, "limit": 500, "decimals": 0})
        frames = self.frames(await (await asyncio.wait_for(task, 2)).text())
        self.assertIn("0 / 500 (0.0%)", frames[0]["choices"][0]["delta"]["content"])
        self.assertEqual(frames[-1], "data: [DONE]")
        await ws.close()

    async def test_unreadable_credit_is_never_shown_as_a_number(self):
        ws = await self.connect(caps=["credit"])
        self.bridge.credit_wait = 0.2
        for credits in (None, {"available": float("nan"), "limit": 10, "decimals": 0}, {"available": 5, "limit": 0, "decimals": 0},
                        {"available": 5, "limit": 10, "decimals": 21}, {"available": True, "limit": 10, "decimals": 0}, "x"):
            task = asyncio.create_task(self.usage())
            await self.credit_reply(ws, credits)
            text = (await (await asyncio.wait_for(task, 2)).json())["choices"][0]["message"]["content"]
            self.assertIn("อ่านเครดิตคงเหลือไม่ได้", text, credits)
            self.assertNotRegex(text, r"\d / \d")
        task = asyncio.create_task(self.usage())  # the tab never answers
        await ws.receive_json(timeout=2)
        self.assertIn("อ่านเครดิตคงเหลือไม่ได้", (await (await asyncio.wait_for(task, 2)).json())["choices"][0]["message"]["content"])
        await ws.close()

    async def test_usage_with_an_old_extension_or_no_tab_and_the_title_request(self):
        task = asyncio.create_task(self.usage(system="You are a title generator. You output ONLY a thread title."))
        self.assertEqual((await (await task).json())["choices"][0]["message"]["content"], "AiPASS usage")  # no tab needed
        titled = lambda first: self.client.post("/v1/chat/completions", headers=self.auth, json={"model": "extension", "messages": [
            {"role": "system", "content": "You are a title generator. You output ONLY a thread title."},
            {"role": "user", "content": "Generate a title for this conversation:\n"}, {"role": "user", "content": first}]})
        for first, title in [("  แก้บั๊ก  login   ให้หน่อย\nรายละเอียดต่อ", "แก้บั๊ก login ให้หน่อย"), ("x" * 90, "x" * 50), ("\n", "AiPASS usage")]:
            self.assertEqual((await (await titled(first)).json())["choices"][0]["message"]["content"], title)  # local: no tab, no job
        self.assertEqual((await self.usage()).status, 424)
        ws = await self.connect()  # an extension from before 0.4.0 announces nothing
        text = (await (await self.usage()).json())["choices"][0]["message"]["content"]
        self.assertIn("เวอร์ชันเก่า", text)
        with self.assertRaises(asyncio.TimeoutError):
            await ws.receive_json(timeout=0.2)
        await ws.close()

    async def test_only_the_exact_command_message_is_answered_locally(self):
        ws = await self.connect(caps=["credit"])
        task = asyncio.create_task(self.usage("please " + USAGE_MARKER + " now"))
        job = await ws.receive_json(timeout=2)
        self.assertIn("prompt", job)  # a normal request, sent upstream like any other
        await ws.send_json({"id": job["id"], "text": "ok."})
        self.assertEqual((await asyncio.wait_for(task, 2)).status, 200)
        await ws.close()

    async def test_the_command_is_injected_without_replacing_the_users_own(self):
        config = config_for(self.bridge)
        self.assertEqual(config["command"][USAGE_COMMAND]["template"], USAGE_MARKER)
        mine = {"command": {"mine": {"template": "x"}, USAGE_COMMAND: {"template": "custom"}}, "theme": "t"}
        with mock.patch.dict(os.environ, {"OPENCODE_CONFIG_CONTENT": json.dumps(mine)}):
            merged = opencode_config(self.bridge)
        self.assertEqual(merged["command"], mine["command"])
        self.assertEqual((merged["theme"], merged["model"]), ("t", "aipass/extension"))
        with mock.patch.dict(os.environ, {"OPENCODE_CONFIG_CONTENT": "{}"}):
            self.assertEqual(opencode_config(self.bridge)["command"][USAGE_COMMAND]["template"], USAGE_MARKER)

    async def test_any_failure_after_the_first_text_is_still_an_error_frame(self):
        ws = await self.connect()
        for final in ({"text": 5}, {}, {"error": ["unhashable"]}):
            task, job, delta = await self.start(ws)
            await delta("เริ่มแล้ว", 0)
            response = await asyncio.wait_for(task, 2)
            await ws.send_json({"id": job["id"], **final})
            text = await response.text()  # the body ends cleanly: a cut stream would make OpenCode replay the job
            self.assertIn("error", self.frames(text)[-1], final)
            self.assertNotIn("[DONE]", text)
        await ws.close()


class LaunchUpstreamTests(unittest.IsolatedAsyncioTestCase):
    KEY = "u" * 43
    ORIGIN = "chrome-extension://" + "a" * 32

    @staticmethod
    def free_port():
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            return probe.getsockname()[1]

    @staticmethod
    def fake_proc():
        class Proc:
            returncode = 0

            async def wait(self):
                return 0

            def terminate(self):
                pass

            def kill(self):
                pass

        return Proc()

    async def start_mock_models(self, hit_counter=None):
        async def models_h(req):
            if hit_counter is not None:
                hit_counter.append(req.path)
            if req.headers.get("Authorization") != "Bearer " + self.KEY:
                return web.Response(status=401)
            return web.json_response({"object": "list", "data": [
                {"id": "extension"}, {"id": "mock"}, {"id": "remote-only"}]})

        app = web.Application()
        app.router.add_get("/v1/models", models_h)
        srv = TestServer(app)
        await srv.start_server()
        self.addAsyncCleanup(srv.close)
        return str(srv.make_url("")).rstrip("/")

    async def test_launch_uses_healthy_upstream_immediately_and_keeps_extension_fallback(self):
        remote_url = await self.start_mock_models()
        port = self.free_port()
        seen = {}

        async def fake_spawn(br, command):
            seen["models"] = list(br.models)
            seen["ready_before_pair"] = br.ready.is_set()
            async with ClientSession() as session:
                ws = await session.ws_connect(f"http://127.0.0.1:{port}/extension",
                                              headers={"Origin": self.ORIGIN})
                await ws.send_json({"pair": br.pin})
                hello = await ws.receive_json(timeout=2)
                seen["extension_mounted"] = "sid" in hello
                await ws.send_json({"state": STATE})
                await asyncio.wait_for(br.ready.wait(), 2)
                await ws.close()
            return self.fake_proc()

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = root / "upstream.json"
            cfg.write_text(json.dumps({"urls": [remote_url], "key": self.KEY, "connect_timeout": 0.5}))
            cfg.chmod(0o600)
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                rc = await asyncio.wait_for(
                    bridge.launch(bridge.parse_args([]), port=port, upstream_dir=root, spawn_fn=fake_spawn), 5)
        self.assertEqual(rc, 0)
        self.assertEqual(seen["models"], ["mock", "remote-only"])
        self.assertFalse(seen["ready_before_pair"])
        self.assertTrue(seen["extension_mounted"])
        self.assertIn(remote_url, err.getvalue())

    async def test_launch_falls_back_to_local_when_upstream_unreachable_or_disabled(self):
        hits = []
        remote_url = await self.start_mock_models(hits)
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as cm:
            bridge.parse_args(["--server", "--no-upstream"])
        self.assertEqual(cm.exception.code, 2)

        for url, argv, expect_hits in (
            (f"http://127.0.0.1:{self.free_port()}", [], 0),
            (remote_url, ["--no-upstream"], 0),
        ):
            with self.subTest(argv=argv):
                hits.clear()
                port = self.free_port()
                spawned = asyncio.Event()

                async def fake_spawn(br, command):
                    spawned.set()
                    return self.fake_proc()

                with tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    cfg = root / "upstream.json"
                    cfg.write_text(json.dumps({"urls": [url], "key": self.KEY, "connect_timeout": 0.3}))
                    cfg.chmod(0o600)
                    err = io.StringIO()
                    with contextlib.redirect_stderr(err):
                        task = asyncio.create_task(
                            bridge.launch(bridge.parse_args(argv), port=port, upstream_dir=root, spawn_fn=fake_spawn))
                        await asyncio.sleep(0.15)
                        self.assertFalse(spawned.is_set())
                        match = re.search(r"Pair code:\s*(\S+)", err.getvalue())
                        self.assertIsNotNone(match, err.getvalue())
                        async with ClientSession() as session:
                            ws = await session.ws_connect(f"http://127.0.0.1:{port}/extension",
                                                          headers={"Origin": self.ORIGIN})
                            await ws.send_json({"pair": match.group(1)})
                            await ws.receive_json(timeout=2)
                            await ws.send_json({"state": STATE})
                            rc = await asyncio.wait_for(task, 5)
                            await ws.close()
                self.assertEqual(rc, 0)
                self.assertTrue(spawned.is_set())
                self.assertEqual(len(hits), expect_hits)

    async def test_launch_and_run_desktop_honor_opencode_bin(self):
        remote_url = await self.start_mock_models()
        port = self.free_port()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_bin = root / "custom-opencode"
            fake_bin.write_text("#!/bin/sh\n")
            fake_bin.chmod(0o700)
            cfg = root / "upstream.json"
            cfg.write_text(json.dumps({"urls": [remote_url], "key": self.KEY, "connect_timeout": 0.5}))
            cfg.chmod(0o600)

            mock_spawn = mock.AsyncMock(return_value=self.fake_proc())
            with mock.patch.dict(os.environ, {"OPENCODE_BIN": str(fake_bin)}), \
                    mock.patch.object(bridge, "spawn", new=mock_spawn), \
                    contextlib.redirect_stderr(io.StringIO()):
                rc = await asyncio.wait_for(
                    bridge.launch(bridge.parse_args([]), port=port, upstream_dir=root), 5)
            self.assertEqual(rc, 0)
            self.assertEqual(mock_spawn.call_args.kwargs.get("exe"), str(fake_bin))

            mock_desktop = mock.AsyncMock(return_value=0)
            with mock.patch.dict(os.environ, {"OPENCODE_BIN": str(fake_bin)}), \
                    mock.patch.object(bridge, "desktop", new=mock_desktop), \
                    mock.patch.object(bridge, "watch_stdin", new=mock.AsyncMock()):
                rc = await asyncio.wait_for(bridge.run_desktop(), 5)
            self.assertEqual(rc, 0)
            self.assertEqual(mock_desktop.call_args.args[3], str(fake_bin))
