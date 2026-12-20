#!/usr/bin/env python3
"""One local OpenCode client and one explicitly paired extension tab."""
import argparse
import asyncio
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import shutil
import signal
import socket
import stat
import sys
import time
from collections import deque
from pathlib import Path
from uuid import uuid4

from aiohttp import web, WSMsgType

from protocol import ProtocolError, pack, prepare

PORT = 47836
DESKTOP_PORT = 47837  # --desktop only: never shares the CLI bridge's port, pairing or trust
SERVER_PORT = 47838  # --server API port: /extension stays on loopback DESKTOP_PORT (47837)
SERVE_PORT = 4097  # --desktop only: `opencode serve` for OpenCode Desktop (4096 stays the user's own)
NOT_SUBMITTED_HEADER = "X-AiPASS-Not-Submitted"
MAX_BYTES = 2 * 1024 * 1024
MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_./:-]{0,159}")
ALIAS = "extension"  # aipass/extension: whatever model is selected in the extension right now
MAX_MODELS = 200
NONCE = re.compile(r"[A-Za-z0-9_-]{8,64}")  # no "|", so a nonce cannot shift the signed fields
RESUME_WINDOW = 120  # seconds after a drop during which the paired tab may prove itself and resume
NOT_CONNECTED = ("AiPASS extension is not connected. Keep both tabs open: the extension's connect.html tab "
                 "and the de.aipass.net/chat tab. Re-pair in the connect.html tab with the Pair code from the "
                 "bridge terminal, then retry.")
TIMED_OUT = ("AiPASS did not finish within 3 minutes. It was NOT resubmitted and may or may not have run. "
             "Check the AiPASS tab, then retry yourself.")  # 424 like a drop: the AI SDK retries 408 and would replay the job
INTERRUPTED = ("The AiPASS connection dropped during this request. It was NOT resubmitted and may or may not have "
               "run. Check the connect.html tab (it reconnects on its own, otherwise re-pair), then retry yourself.")


CAPS = {"stream", "credit"}  # what the connected extension says it can do; absent = an older extension
# /aipass-usage: OpenCode sends this template as the user message and the bridge answers it itself, never upstream.
USAGE_COMMAND, USAGE_MARKER = "aipass-usage", "[[opencode-aipass:usage]]"
TITLE = "AiPASS usage"
FOOTER_LATE = "\n\nAiPASS · อ่านเครดิตไม่ทัน · /aipass-usage"  # protocol.FOOTER must keep recognising both shapes
FOOTER_WAIT = 2  # seconds a final answer waits for a fresh reading before it goes out without the balance
MONITOR_WAIT, MONITOR_CACHE = 3, 2  # credit.sock: seconds a client waits; seconds a reading is shared between clients


class Interrupted(ConnectionError):
    pass


class NotSubmitted(ConnectionError):
    """Disconnected before any job was transmitted to the AiPASS tab: safe to fall back locally."""
    pass


class Outdated(Exception):
    pass


class Gone(Exception):  # the HTTP client went away while we were streaming to it
    pass


def parse_caps(message):
    caps = message.get("caps", [])
    if not isinstance(caps, list):
        raise ValueError
    return CAPS & {c for c in caps if isinstance(c, str)}


def parse_state(state):
    models, selected = state["models"], state["selected"]
    if (not isinstance(models, list) or not 0 < len(models) <= MAX_MODELS or len(set(models)) != len(models)
            or not all(isinstance(m, str) and MODEL_ID.fullmatch(m) and m != ALIAS for m in models)
            or selected not in models):
        raise ValueError
    return models, selected


class Feed:
    """Text deltas of one streamed job. Only the contiguous prefix counts: anything out of order, repeated or
    past the size cap is dropped, because the final reply carries the whole text and is what is validated."""

    def __init__(self, future):
        self.chunks, self.n, self.size, self.wake = deque(), 0, 0, asyncio.Event()
        future.add_done_callback(lambda _: self.wake.set())

    def push(self, reply):
        delta = reply["delta"]
        if reply.get("n") == self.n and isinstance(delta, str) and self.size + len(delta) <= MAX_BYTES:
            self.n, self.size = self.n + 1, self.size + len(delta)
            self.chunks.append(delta)
            self.wake.set()

    async def drain(self, future, send):
        while True:
            self.wake.clear()
            while self.chunks:
                await send(self.chunks.popleft())
            if future.done() and not self.chunks:
                return future.result()
            if not (self.chunks or future.done()):
                await self.wake.wait()


class Store:
    """Desktop-mode private state (dir 0700, files 0600): the stable server password and, only when the
    user ticked "remember", the resume identity of the trusted extension. Never the pair code."""

    def __init__(self, root):
        self.root = Path(root)

    def _read(self, name):
        try:
            path = self.root / name
            if path.stat().st_mode & 0o077:
                path.chmod(0o600)
            return path.read_text()
        except OSError:
            return None

    def _write(self, name, text):
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.root.chmod(0o700)
        tmp = self.root / (name + ".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as file:
            file.write(text)
        os.replace(tmp, self.root / name)

    def password(self):
        value = (self._read("server-password") or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{32,}", value):
            value = secrets.token_urlsafe(32)
            self._write("server-password", value + "\n")
        return value

    def api_key(self):
        value = (self._read("api-key") or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{32,}", value):
            value = secrets.token_urlsafe(32)
            self._write("api-key", value + "\n")
        return value

    def write_pin(self, pin):
        self._write("pair-pin", pin + "\n")
        return self.root / "pair-pin"

    def clear_pin(self):
        (self.root / "pair-pin").unlink(missing_ok=True)

    def trust(self):
        try:
            data = json.loads(self._read("desktop-trust.json") or "")
            sid, secret = data["sid"], data["secret"]
        except (ValueError, KeyError, TypeError):
            return None
        ok = re.fullmatch(r"[0-9a-f]{32}", str(sid)) and re.fullmatch(r"[A-Za-z0-9_-]{32,}", str(secret))
        return (sid, secret) if ok else None

    def remember(self, sid, secret):
        self._write("desktop-trust.json", json.dumps({"sid": sid, "secret": secret}))

    def forget(self):
        (self.root / "desktop-trust.json").unlink(missing_ok=True)


def default_store():
    return Store(Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "opencode-aipass-desktop")


def default_server_store():
    return Store(Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "opencode-aipass-server")


class Bridge:
    def __init__(self, pinned=None, port=PORT, store=None):
        self.pinned = pinned  # explicit --model, else None
        self.port, self.store = port, store  # store: desktop mode only
        self.models = []
        self.selected = None
        self.caps = set()
        self.timeout = 180  # seconds a job may run; the page aborts at the same time
        self.credit_wait = 8
        self.footer = False  # append the credit balance to each final plain answer (mobile.py V2 only)
        self.credit_run = self.credit_last = None  # shared reading: (started, task) / (finished, outcome, started)
        self.sinks = {}  # job id -> Feed.push, only for jobs asked to stream
        self.key = secrets.token_urlsafe(32)
        self.pin = secrets.token_urlsafe(12)
        self.sid = self.secret = None  # per-pairing resume identity; memory only unless the user opted in
        self.persisted = False  # sid/secret came from (or went to) the opt-in trust file: no resume time limit
        if store and (trust := store.trust()):
            self.sid, self.secret = trust
            self.persisted = True
        self.lost = time.monotonic()
        self.grace = 8  # seconds a new request waits for a paired tab that just dropped
        self.ready = asyncio.Event()
        self.lock = asyncio.Lock()
        self.ws = None
        self.pending = {}
        self.closing = set()

    def sign(self, role, first, second):
        return hmac.new(self.secret.encode(), f"{role}|{first}|{second}".encode(), hashlib.sha256).hexdigest()

    async def resume(self, ws, auth):
        # Mutual proof of the pairing secret: the secret never crosses the wire again, and the tab
        # can tell this bridge from any other process that took the port.
        nonce = auth.get("nonce")
        if (self.sid is None or auth.get("resume") != self.sid or not isinstance(nonce, str) or not NONCE.fullmatch(nonce)
                or (self.ws is None and not self.persisted and time.monotonic() - self.lost > RESUME_WINDOW)):
            return False
        challenge = secrets.token_urlsafe(16)
        await ws.send_json({"challenge": challenge, "proof": self.sign("bridge", nonce, challenge)})
        proof = (await ws.receive_json(timeout=10)).get("proof")
        return isinstance(proof, str) and hmac.compare_digest(proof, self.sign("ext", challenge, nonce))

    def may_pair(self, auth):
        extra = {"remember"} if self.store else set()
        return (self.ws is None and isinstance(auth, dict) and auth.get("pair") == self.pin
                and set(auth) <= {"pair", *extra} and isinstance(auth.get("remember", False), bool))

    def connected(self):
        return self.ws is not None and not self.ws.closed

    def interrupt(self):
        for future in self.pending.values():
            if not future.done():
                future.set_exception(Interrupted())

    async def extension(self, req):
        if req.remote not in ("127.0.0.1", "::1"):
            raise web.HTTPForbidden()
        if not re.fullmatch(r"chrome-extension://[a-p]{32}", req.headers.get("Origin", "")):
            raise web.HTTPForbidden()
        ws = web.WebSocketResponse(heartbeat=20, max_msg_size=MAX_BYTES)
        await ws.prepare(req)
        try:
            auth = await ws.receive_json(timeout=10)
            resumed = isinstance(auth, dict) and "resume" in auth
            allowed = await self.resume(ws, auth) if resumed else self.may_pair(auth)
            if not allowed:
                await ws.close(code=1008)
                return ws
            sid = self.sid  # what this connection proved; a pairing that wins meanwhile invalidates it
            hello = {"pinned": self.pinned}
            if not resumed:  # kept local until the state is valid and the pairing has won
                fresh = uuid4().hex, secrets.token_urlsafe(32)
                hello.update(sid=fresh[0], secret=fresh[1])
            await ws.send_json(hello)
            first = await ws.receive_json(timeout=10)
            models, selected = parse_state(first["state"])
            caps = parse_caps(first)
            if (self.ws is not None and not resumed) or (resumed and self.sid != sid) \
                    or (self.pinned and self.pinned not in models):
                await ws.close(code=1008)
                return ws
            if not resumed:
                if self.store:  # an unticked pairing also revokes whatever was remembered before
                    remember = auth.get("remember") is True
                    self.store.remember(*fresh) if remember else self.store.forget()
                    self.persisted = remember
                self.sid, self.secret = fresh
            self.models, self.selected, self.caps = models, selected, caps
            old, self.ws = self.ws, ws
            if old is not None:  # proven tab replaces a half-open socket; its job is interrupted, never replayed
                self.interrupt()
                task = asyncio.ensure_future(old.close())  # do not stall the new tab behind a dead socket
                self.closing.add(task)
                task.add_done_callback(self.closing.discard)
            self.credit_last = None  # a newly paired/resumed tab must not inherit a cached offline error
            self.ready.set()
            async for event in ws:
                if event.type != WSMsgType.TEXT:
                    break
                reply = event.json()
                if reply.get("forget") is True:  # the page's Forget button: stop trusting that extension
                    if self.store:
                        self.store.forget()
                        self.persisted = False
                    continue
                if "state" in reply:
                    self.models, self.selected = parse_state(reply["state"])
                    self.caps = parse_caps(reply)
                    continue
                if "delta" in reply:
                    if sink := self.sinks.get(reply["id"]):
                        sink(reply)
                    continue
                future = self.pending.get(reply["id"])
                if future is not None and not future.done():
                    future.set_result(reply)
        except (TimeoutError, TypeError, ValueError, KeyError, AttributeError, OSError):  # OSError: drops, trust file
            await ws.close(code=1008)
        finally:
            if self.ws is ws:
                self.ws = None
                self.lost = time.monotonic()
                self.ready.clear()
                self.interrupt()
        return ws

    async def link(self):
        if self.grace > 0 and self.sid and not self.connected():  # paired tab may be mid-reconnect
            try:
                await asyncio.wait_for(self.ready.wait(), self.grace)
            except TimeoutError:
                pass
        if not self.connected():
            raise NotSubmitted()
        return self.ws

    async def cancel(self, ws, job_id):
        if not ws.closed:
            try:
                await asyncio.wait_for(ws.send_json({"cancel": job_id}), 2)
            except (ConnectionError, TimeoutError):
                await ws.close()

    async def ask(self, prompt, model, on_delta=None):
        """One job at a time. With on_delta (async, called with the resolved model and each text piece, in
        order) the extension is asked to stream; an extension that cannot just answers once at the end."""
        async with self.lock:
            ws = await self.link()
            # Resolved here, so a selection change never touches a job already sent.
            model = self.selected if model == ALIAS else model
            if model not in self.models:
                raise LookupError(model)
            job_id = uuid4().hex
            future = asyncio.get_running_loop().create_future()
            self.pending[job_id] = future
            job = {"id": job_id, "prompt": prompt, "model": model}
            if on_delta:
                feed = Feed(future)
                self.sinks[job_id] = feed.push
                job["stream"] = True
            try:
                await ws.send_json(job)
                async with asyncio.timeout(self.timeout):
                    return model, await (feed.drain(future, lambda delta: on_delta(model, delta)) if on_delta else future)
            finally:
                self.pending.pop(job_id)
                self.sinks.pop(job_id, None)
                if not future.done() or future.cancelled():
                    await self.cancel(ws, job_id)

    async def credit(self):
        """A fresh credit reading from the AiPASS tab. Never takes the chat lock or touches a running job."""
        ws = await self.link()
        if "credit" not in self.caps:
            raise Outdated()
        job_id = uuid4().hex
        future = self.pending[job_id] = asyncio.get_running_loop().create_future()
        try:
            await ws.send_json({"id": job_id, "op": "credit"})
            return await asyncio.wait_for(future, self.credit_wait)
        finally:
            self.pending.pop(job_id)

    async def credit_reading(self, since=None, max_age=0, wait=FOOTER_WAIT):
        """credit() shared by concurrent callers, each waiting at most `wait` seconds (TimeoutError; the reading
        itself carries on). Joins a reading in flight that started at or after `since` (None: any) and reuses one
        that finished within `max_age` seconds, otherwise starts a new one."""
        now, last, run = time.monotonic(), self.credit_last, self.credit_run
        if last and now - last[0] <= max_age:
            if isinstance(last[1], type):
                raise last[1]()
            return last[1]
        if run is None or run[1].done() or (since is not None and run[0] < since):
            started = now

            def finished(task):
                if task.cancelled():
                    return
                error = task.exception()  # also marks it retrieved when nobody is waiting any more
                if (error is None or isinstance(error, (ConnectionError, Outdated, TimeoutError))) and (
                        self.credit_last is None or started >= self.credit_last[2]):
                    self.credit_last = (time.monotonic(), task.result() if error is None else type(error), started)

            task = asyncio.ensure_future(self.credit())
            task.add_done_callback(finished)
            run = self.credit_run = (started, task)
        done, _ = await asyncio.wait([run[1]], timeout=wait)  # not wait_for: a caller giving up must not cancel the reading
        if not done:
            raise TimeoutError()
        return run[1].result()


def failure(status, message, headers=None):
    return web.json_response({"error": {"message": message, "type": "bridge_error"}}, status=status, headers=headers)


def tab_error(code):
    errors = {"signed-out": "Sign in at AiPASS first.",
              "closed": ("แท็บ AiPASS หยุดตอบระหว่างส่ง ยังไม่ทราบว่างานถึง AiPASS หรือไม่ "
                         "ระบบไม่ได้ส่งซ้ำ โปรดตรวจผลก่อนลองอีกครั้ง"),
              "tab": ("ติดต่อแท็บ AiPASS ไม่ได้ เปิด https://de.aipass.net/chat ในโปรไฟล์เดิม "
                      "แล้วโหลดแท็บ AiPASS for OpenCode ใหม่ รอให้เชื่อมต่อแล้วตรวจผลก่อนส่งซ้ำ"),
              "model": "Selected model is unavailable.", "limit": "Quota or rate limit reached."}
    return errors.get(code, "AiPASS did not return a complete reply.") if isinstance(code, str) else "AiPASS did not return a complete reply."


def refusal(error):
    """HTTP status and message for a job that could not be run or finished."""
    if isinstance(error, LookupError):
        return 400, "Unknown AiPASS model"
    if isinstance(error, Interrupted):
        return 424, INTERRUPTED  # 424 is not retried by the AI SDK; 409/5xx would replay the job
    if isinstance(error, TimeoutError):
        return 424, TIMED_OUT
    if isinstance(error, ConnectionError):
        return 424, NOT_CONNECTED
    return 422, "Invalid tool response. No tool executed. Try another model."


def completion(model, message, stream):
    meta = {"id": "chatcmpl-" + uuid4().hex, "created": int(time.time()), "model": model}
    reason = "tool_calls" if "tool_calls" in message else "stop"
    if not stream:
        choice = {"index": 0, "message": message, "finish_reason": reason}
        return web.json_response({**meta, "object": "chat.completion", "choices": [choice]})

    # Buffer until we know whether this is plain text or a validated tool request.
    if reason == "tool_calls":
        message["tool_calls"][0]["index"] = 0

    def frame(delta, finish):
        choice = {"index": 0, "delta": delta, "finish_reason": finish}
        data = {**meta, "object": "chat.completion.chunk", "choices": [choice]}
        return "data: " + pack(data) + "\n\n"

    return web.Response(content_type="text/event-stream",
                        text=frame(message, None) + frame({}, reason) + "data: [DONE]\n\n")


class Sse:
    """A progressive chat completion. Headers go out with the first frame, so everything that fails before
    that still answers with its normal JSON status. After that the only honest ending is an error frame and a
    clean close: a cut stream makes OpenCode retry, which would replay the job."""

    def __init__(self, request):
        self.request, self.resp, self.model, self.meta = request, None, None, None

    async def write(self, text):
        try:
            if self.resp is None:
                self.resp = web.StreamResponse(headers={"Content-Type": "text/event-stream", "Cache-Control": "no-cache",
                                                        "X-Accel-Buffering": "no"})
                await self.resp.prepare(self.request)
            await self.resp.write(text.encode("utf-8", "replace"))
        except ConnectionError as error:
            raise Gone() from error

    async def send(self, delta, finish=None):
        if self.meta is None:
            self.meta = {"id": "chatcmpl-" + uuid4().hex, "created": int(time.time()), "model": self.model}
            delta = {"role": "assistant", **delta}
        choice = {"index": 0, "delta": delta, "finish_reason": finish}
        await self.write("data: " + pack({**self.meta, "object": "chat.completion.chunk", "choices": [choice]}) + "\n\n")

    async def end(self):
        await self.write("data: [DONE]\n\n")
        await self.resp.write_eof()
        return self.resp

    async def fail(self, status, message, headers=None):
        if self.resp is None:
            return failure(status, message, headers=headers)
        await self.write("data: " + pack({"error": {"message": message, "type": "bridge_error"}}) + "\n\n")
        await self.resp.write_eof()
        return self.resp


def text_of(message):
    content = message.get("content")
    return "".join(p.get("text", "") for p in content) if isinstance(content, list) else content or ""


def local_answer(messages):
    """What the bridge says itself, or None to ask AiPASS. Three kinds, none of which cost a model call:
    the /aipass-usage command, and OpenCode's small-model session titles (otherwise a whole upstream job that
    queues in front of the first real reply). A title is the first line of the first message, cut short."""
    last = text_of(messages[-1]).strip()
    system = next((text_of(m).strip() for m in messages if m.get("role") == "system"), "")
    v1_title = system.startswith("You are a title generator. You output ONLY a thread title.")
    v2_title = system.startswith("You name conversations so the user can find them later in a list of past sessions.")
    if v2_title:
        # 2.6.5 wraps the user's text in a separate title prompt. Never use that prompt as the title.
        _, marker, wrapped = last.partition("<message>\n")
        if not marker or "\n</message>" not in wrapped:
            return "title", "AiPASS"
        last = wrapped.rsplit("\n</message>", 1)[0].strip()
    # Some clients pass the literal slash command without expanding the configured template.
    usage = messages[-1].get("role") == "user" and (
        last in (USAGE_MARKER, "/" + USAGE_COMMAND) or last.startswith(USAGE_MARKER + "\n"))
    if v1_title or v2_title:
        return "title", TITLE if usage else " ".join(last.split("\n", 1)[0].split())[:50] or TITLE
    return ("usage", None) if usage else None


def credit_numbers(reply):
    """(available, limit, decimals) when AiPASS reported a usable balance, else None."""
    try:
        credit = reply.get("credits")
        available, limit, decimals = credit["available"], credit["limit"], credit["decimals"]
        numbers = [x for x in (available, limit) if isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)]
        if len(numbers) != 2 or not 0 <= available or not 0 < limit or type(decimals) is not int or not 0 <= decimals <= 20:
            return None
    except (TypeError, KeyError, AttributeError):
        return None
    return available, limit, decimals


def footer_text(reply):
    """The balance line for the end of a final answer: concise Thai, or a pointer to /aipass-usage."""
    if (numbers := credit_numbers(reply)) is None:
        return FOOTER_LATE
    available, limit, decimals = numbers
    top = f"{limit:,.0f}" if limit == int(limit) else f"{limit:,.{decimals}f}"
    return f"\n\nAiPASS · เครดิตคงเหลือ {available:,.{decimals}f} / {top} ({available / limit:.1%})"


def usage_text(reply, selected):
    """Only what AiPASS reported: the credit balance. It gives no per-request tokens or cost, so none is shown."""
    if (numbers := credit_numbers(reply)) is None:
        return ("AiPASS: อ่านเครดิตคงเหลือไม่ได้ในตอนนี้ (บัญชีนี้อาจไม่มีข้อมูลเครดิต หรือแท็บ AiPASS ไม่ตอบ) "
                "ไม่ได้เรียกโมเดลและไม่เสียเครดิต · ลองกดอ่านเครดิตใหม่ในหน้า connect.html")
    available, limit, decimals = numbers
    n = lambda value: f"{value:,.{decimals}f}"
    return (f"AiPASS เครดิตคงเหลือ {n(available)} / {n(limit)} ({available / limit:.1%}) · ใช้ไป {n(max(limit - available, 0))}\n"
            f"โมเดลที่เลือกอยู่: {selected}\n"
            "อ่านสดจากบัญชี AiPASS ผ่านแท็บเบราว์เซอร์เมื่อสักครู่ ไม่ได้เรียกโมเดลและไม่เสียเครดิต "
            "AiPASS ไม่ให้จำนวนโทเค็นหรือค่าใช้จ่ายต่อคำขอ จึงไม่แสดงตัวเลขเหล่านั้น")


async def credit_payload(bridge):
    try:
        numbers = credit_numbers(await bridge.credit_reading(max_age=MONITOR_CACHE, wait=MONITOR_WAIT))
        return {"error": "unavailable"} if numbers is None else {
            "credits": dict(zip(("available", "limit", "decimals"), numbers)), "selected": bridge.selected}
    except ConnectionError:
        return {"error": "offline"}
    except Exception:  # Outdated, a late tab, anything else
        return {"error": "unavailable"}


async def serve_credit(bridge, path, upstream=None):
    """Read-only monitor socket: connect, send nothing, get one JSON line {"credits":{...},"selected":model} or
    {"error":"offline"|"unavailable"}. Returns an async close(), or None when the path is not ours to take
    (someone else's live socket, a non-socket, a foreign directory): nothing is removed in that case."""
    path, sock = Path(path), None

    async def alive():
        try:
            _, writer = await asyncio.wait_for(asyncio.open_unix_connection(str(path)), 1)
        except (ConnectionRefusedError, FileNotFoundError):
            return False
        except OSError:
            return True
        except TimeoutError:  # a listener with a full backlog is still a listener
            return True
        writer.close()
        return True

    async def handle(reader, writer):  # never reads: the client has nothing to say
        try:
            out, remote_unavailable = None, False
            if upstream is not None:
                remote = await upstream.credit()
                if remote and credit_numbers(remote) is not None:
                    out = remote
                elif isinstance(remote, dict) and remote.get("error") == "unavailable":
                    remote_unavailable = True
            if out is None:
                out = await credit_payload(bridge)
                if remote_unavailable and out.get("error") == "offline":
                    out = {"error": "unavailable"}
            writer.write((pack(out) + "\n").encode())
            await asyncio.wait_for(writer.drain(), 2)
        except OSError:  # includes TimeoutError: the client left or never reads
            pass
        finally:
            writer.close()

    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if path.parent.stat().st_uid != os.getuid():
            return None
        path.parent.chmod(0o700)
        if os.path.lexists(path):
            if not stat.S_ISSOCK(path.lstat().st_mode) or await alive():
                return None
            path.unlink()  # stale: nobody listens
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        old = os.umask(0o177)
        try:
            sock.bind(str(path))
        finally:
            os.umask(old)
        path.chmod(0o600)
        made = path.lstat()
        server = await asyncio.start_unix_server(handle, sock=sock)
    except OSError:
        if sock is not None:
            sock.close()
        return None

    async def close():
        server.close()
        getattr(server, "close_clients", lambda: None)()
        try:
            await asyncio.wait_for(server.wait_closed(), 3)
        except TimeoutError:
            pass
        try:
            now = path.lstat()
            if (now.st_ino, now.st_dev) == (made.st_ino, made.st_dev):  # not a successor's socket
                path.unlink()
        except OSError:
            pass

    return close


def extension_application(bridge):
    """Loopback-only app for --server mode: mounts /extension and nothing else."""
    app = web.Application(client_max_size=MAX_BYTES)
    app.router.add_get("/extension", bridge.extension)
    return app


def _build_app(bridge, *, allow_extension, server_mode, upstream=None):
    @web.middleware
    async def authorize(request, handler):
        if not (allow_extension and request.path == "/extension"):
            if "Origin" in request.headers:
                raise web.HTTPForbidden()
            if not hmac.compare_digest(request.headers.get("Authorization") or "", "Bearer " + bridge.key):
                raise web.HTTPUnauthorized()
        return await handler(request)

    def error_headers(error):
        return {NOT_SUBMITTED_HEADER: "1"} if isinstance(error, NotSubmitted) else None

    async def models(req):
        if upstream is not None:
            hit = await upstream.models()
            if hit is not None:
                _, payload = hit
                bridge.models = [item["id"] for item in payload["data"] if item["id"] != ALIAS]
                return web.json_response(payload)
        if server_mode and not bridge.connected():
            return failure(503, NOT_CONNECTED, headers={NOT_SUBMITTED_HEADER: "1"})
        if upstream is not None and not bridge.connected() and not bridge.models:
            return failure(503, NOT_CONNECTED, headers={NOT_SUBMITTED_HEADER: "1"})
        return web.json_response({"object": "list", "data": [
            {"id": m, "object": "model", "owned_by": "aipass"} for m in [ALIAS, *bridge.models]]})

    async def credit_route(req):
        return web.json_response(await credit_payload(bridge))

    async def healthz(req):
        connected = bridge.connected()
        return web.json_response({"connected": connected, "models": len(bridge.models) if connected else 0,
                                  "selected": bridge.selected if connected else None})

    async def usage(model):
        selected = bridge.selected if model == ALIAS else model
        try:
            return usage_text(await bridge.credit(), selected)
        except Outdated:
            return ("ส่วนขยาย AiPASS for OpenCode เป็นเวอร์ชันเก่าและยังอ่านเครดิตให้ bridge ไม่ได้ "
                    "โหลดส่วนขยายใหม่ที่ chrome://extensions แล้วเชื่อมต่ออีกครั้ง")
        except TimeoutError:
            return usage_text({}, selected)

    def wants_footer(body):  # structured output must stay exactly what was asked for
        fmt = body.get("response_format")
        return bridge.footer and (fmt is None or isinstance(fmt, dict) and fmt.get("type") == "text")

    async def footer(since):  # a fresh reading, never at the cost of the answer
        try:
            return footer_text(await bridge.credit_reading(since=since, wait=FOOTER_WAIT))
        except Exception:
            return FOOTER_LATE

    async def with_footer(body, message, since):  # only a validated plain text answer gets one
        if wants_footer(body) and "tool_calls" not in message and isinstance(message.get("content"), str):
            message = {**message, "content": message["content"] + await footer(since)}
        return message

    async def progressive(req, body, prompt, decode):
        gate, sse = decode.gate(), Sse(req)

        async def on_delta(model, delta):
            sse.model = model
            if text := gate.feed(delta):
                await sse.send({"content": text})

        try:
            try:
                sse.model, reply = await bridge.ask(prompt, body["model"], on_delta)
                since = time.monotonic()  # the reading must start after the answer is complete
                if "error" in reply:
                    return await sse.fail(422, tab_error(reply["error"]))
                if gate.mode != "text":  # undecided or held: nothing was released, so a tool call may still be validated
                    return completion(sse.model, await with_footer(body, decode(reply.get("text")), since), True)
                rest = gate.finish(decode, reply.get("text"))
                if rest or sse.resp is None:
                    await sse.send({"content": rest})
                if wants_footer(body):
                    await sse.send({"content": await footer(since)})
                await sse.send({}, "stop")
                return await sse.end()
            except (LookupError, ConnectionError, TimeoutError, ProtocolError, RecursionError) as error:
                return await sse.fail(*refusal(error), headers=error_headers(error))
            except Exception:  # whatever else: still an error frame and a clean close, never a cut stream (OpenCode would retry)
                return await sse.fail(422, tab_error(None))
        except Gone:
            return sse.resp  # client left; ask() already told the tab to cancel

    async def chat(req):
        if upstream is not None:
            raw = await req.read()
            try:
                body = json.loads(raw)
                messages = body.get("messages") if isinstance(body, dict) else None
                if isinstance(messages, list) and messages:
                    local = local_answer(messages)
                    if local and local[0] == "title":
                        return completion(body.get("model") or ALIAS, {"role": "assistant", "content": local[1]},
                                          bool(body.get("stream", False)))
            except (TypeError, KeyError, AttributeError, ValueError, RecursionError):
                pass
            proxied = await upstream.forward_chat(req, raw, bridge.connected())
            if proxied is not None:
                return proxied
            try:
                body = json.loads(raw)
            except ValueError:
                return failure(400, "Invalid messages or tools. Text only.")
        else:
            try:
                body = await req.json()
            except ValueError:
                return failure(400, "Invalid messages or tools. Text only.")
        try:
            if server_mode and not bridge.connected():
                return failure(424, NOT_CONNECTED, headers={NOT_SUBMITTED_HEADER: "1"})
            if body["model"] not in (ALIAS, *bridge.models):
                return failure(400, "Unknown AiPASS model")
            prompt, decode = prepare(body)
            if len(prompt.encode()) > MAX_BYTES:
                return failure(413, "Context too large. Start a smaller session.")
            local = local_answer(body["messages"])
        except (TypeError, KeyError, AttributeError, ValueError, RecursionError):
            return failure(400, "Invalid messages or tools. Text only.")
        stream = body.get("stream", False)
        if local:
            try:
                kind, title = local
                return completion(body["model"], {"role": "assistant", "content": title or await usage(body["model"])}, stream)
            except ConnectionError as error:
                return failure(*refusal(error), headers=error_headers(error))
        if stream:
            return await progressive(req, body, prompt, decode)
        try:
            model, reply = await bridge.ask(prompt, body["model"])
            since = time.monotonic()
        except (LookupError, ConnectionError, TimeoutError) as error:
            return failure(*refusal(error), headers=error_headers(error))
        if "error" in reply:
            return failure(422, tab_error(reply["error"]))
        try:
            message = decode(reply.get("text"))
        except (ProtocolError, RecursionError) as error:
            return failure(*refusal(error))
        return completion(model, await with_footer(body, message, since), stream)

    app = web.Application(client_max_size=MAX_BYTES, middlewares=[authorize])
    if allow_extension:
        app.router.add_get("/extension", bridge.extension)
    app.router.add_get("/v1/models", models)
    app.router.add_post("/v1/chat/completions", chat)
    if server_mode:
        app.router.add_get("/v1/credit", credit_route)
        app.router.add_get("/healthz", healthz)
    return app


def application(bridge, upstream=None):
    return _build_app(bridge, allow_extension=True, server_mode=False, upstream=upstream)


def api_application(bridge):
    """Bearer-only API app for --server mode: never mounts /extension."""
    return _build_app(bridge, allow_extension=False, server_mode=True)


def config_for(bridge):
    model = "aipass/" + (bridge.pinned or ALIAS)
    return {
        "model": model,
        "small_model": model,
        "provider": {"aipass": {
            "npm": "@ai-sdk/openai-compatible",
            "name": "AiPASS Bridge",
            "options": {"baseURL": f"http://127.0.0.1:{bridge.port}/v1", "apiKey": bridge.key},
            "models": {ALIAS: {"name": "ตามที่เลือกใน extension", "tool_call": True},
                       **{m: {"name": m, "tool_call": True} for m in bridge.models}},
        }},
        "command": {USAGE_COMMAND: {"description": "แสดงเครดิต AiPASS คงเหลือ (อ่านในเครื่อง ไม่เรียกโมเดล ไม่เสียเครดิต)",
                                    "template": USAGE_MARKER}},
    }


def opencode_args(command, model):
    if command and command[0] == "--":
        command = command[1:]
    # `models`, `web`, `serve` and `acp` reject --model (default comes from the injected config), and an
    # explicit -m in the arguments (OpenCode-side pin) must win.
    if command[:1] in (["models"], ["web"], ["serve"], ["acp"]) or any(a in ("-m", "--model") or a.startswith("--model=") for a in command):
        return command
    return [*command, "--model", model]


def opencode_config(bridge):
    config = json.loads(os.environ.get("OPENCODE_CONFIG_CONTENT") or "{}")
    overrides = config_for(bridge)
    config.setdefault("provider", {}).update(overrides.pop("provider"))
    config["command"] = {**overrides.pop("command"), **config.get("command", {})}  # a command of the user's own wins
    config.update(overrides)
    return config


async def spawn(bridge, command, exe="opencode", extra_env=None, **kwargs):
    config = opencode_config(bridge)
    return await asyncio.create_subprocess_exec(
        exe, *opencode_args(command, config["model"]),
        env={**os.environ, **(extra_env or {}), "OPENCODE_CONFIG_CONTENT": pack(config)}, **kwargs)


async def reap(proc):
    if proc.returncode is None:
        proc.terminate()
        try:
            await asyncio.wait_for(proc.wait(), 4)
        except TimeoutError:
            proc.kill()
            await proc.wait()


def default_upstream_dir():
    return Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "opencode-aipass-mobile"


async def launch(args, port=PORT, upstream_dir=None, spawn_fn=None):
    from upstream import UpstreamRouter, load_upstream

    def report_route(mode, url=None):
        if mode == "remote" and url:
            print("Upstream route:", url, "(local browser fallback on /extension)", file=sys.stderr, flush=True)
        elif mode == "local":
            print("Upstream route: local browser", file=sys.stderr, flush=True)

    cfg = None if args.no_upstream else load_upstream(default_upstream_dir() if upstream_dir is None else upstream_dir)
    router = UpstreamRouter(cfg, on_route=report_route) if cfg else None
    bridge = Bridge(args.model, port=port)
    runner = web.AppRunner(application(bridge, upstream=router), access_log=None, handler_cancellation=True)
    await runner.setup()
    try:
        await web.TCPSite(runner, "127.0.0.1", port).start()
        print("Extension:", Path(__file__).resolve().parent / "extension", file=sys.stderr)
        print("AiPASS model:", args.model or "aipass/extension (ตามที่เลือกใน extension)", file=sys.stderr)
        print("Pair code:", bridge.pin, file=sys.stderr, flush=True)
        probed = await router.probe() if router is not None else None
        if probed is not None:
            _, bridge.models = probed
        else:
            # Built only after a valid browser handshake, so /models lists what the account really has.
            await bridge.ready.wait()
        from v2shim import resolve_opencode_bin
        exe = str(resolve_opencode_bin() or "opencode")
        proc = await (spawn_fn(bridge, args.command) if spawn_fn is not None else spawn(bridge, args.command, exe=exe))
        try:
            return await proc.wait()
        finally:
            await reap(proc)
    finally:
        if router is not None:
            await router.close()
        if bridge.ws is not None:
            await bridge.ws.close()
        await runner.cleanup()


def emit(**event):  # one ASCII JSON object per line on stdout: the launcher's only channel
    print(json.dumps(event), flush=True)


def die_with_parent():  # an orphaned `serve` would keep the port; Linux only
    if sys.platform != "linux":
        return
    import ctypes
    ctypes.CDLL(None).prctl(1, signal.SIGTERM)  # PR_SET_PDEATHSIG


async def accepting(port):
    try:
        _, writer = await asyncio.open_connection("127.0.0.1", port)
    except OSError:
        return False
    writer.close()
    return True


async def desktop(store, port, serve_port, exe, stop, emit=emit, footer=False, credit_socket=None, upstream=None):
    """Dedicated bridge for T3 Code / OpenCode: its own port and trust, optional remote upstream with
    pre-send-only local browser fallback, and `opencode serve` once ready. Ends when `stop` is set or serve exits."""
    bridge = Bridge(port=port, store=store)
    bridge.footer = footer
    credential = store.password()
    runner = web.AppRunner(application(bridge, upstream=upstream), access_log=None, handler_cancellation=True)
    await runner.setup()
    proc, code, tasks, monitor = None, 0, [], None
    startup_ready = asyncio.Event()
    try:
        await web.TCPSite(runner, "127.0.0.1", port).start()
        if credit_socket:
            monitor = await serve_credit(bridge, credit_socket, upstream=upstream)

        def report_route(mode, url=None):
            emit(event="route", mode=mode, **({"upstream": url} if url else {}))

        route, active_url = "local", None
        if upstream is not None:
            probed = await upstream.probe()
            if probed is not None:
                active_url, bridge.models = probed
                route = "remote"
                startup_ready.set()
            upstream.on_route = report_route

        emit(event="listening", port=port, serve=serve_port, trusted=bridge.persisted, pin=bridge.pin,
             route=route, upstream=active_url, **{"password": credential})
        report_route(route, active_url)

        async def watch():  # registered before serve(), so "connected" is always announced before "serving"
            emit(event="extension", connected=False)
            while True:
                await bridge.ready.wait()
                startup_ready.set()
                emit(event="extension", connected=True)
                while bridge.ready.is_set():
                    await asyncio.sleep(0.2)
                emit(event="extension", connected=False)

        async def serve():
            nonlocal proc
            await startup_ready.wait()
            if await accepting(serve_port):
                emit(event="error", reason="port-busy", port=serve_port)
                return 1
            proc = await spawn(bridge, ["serve", "--hostname", "127.0.0.1", "--port", str(serve_port)], exe,
                               {"OPENCODE_SERVER_PASSWORD": credential}, preexec_fn=die_with_parent)
            for _ in range(300):
                if proc.returncode is not None:
                    return proc.returncode
                if await accepting(serve_port):
                    emit(event="serving", port=serve_port)
                    return await proc.wait()
                await asyncio.sleep(0.2)
            emit(event="error", reason="serve-timeout")
            return 1

        tasks = [asyncio.ensure_future(c) for c in (stop.wait(), watch(), serve())]
        done, _ = await asyncio.wait([tasks[0], tasks[2]], return_when=asyncio.FIRST_COMPLETED)
        if tasks[2] in done:
            code = tasks[2].result()
    finally:
        for task in tasks:
            task.cancel()
        if monitor:
            await monitor()
        if upstream is not None:
            await upstream.close()
        if bridge.credit_run:
            bridge.credit_run[1].cancel()
        if proc is not None:
            await reap(proc)
        if bridge.ws is not None:
            await bridge.ws.close()
        await runner.cleanup()
        emit(event="stopped", code=code)
    return code


async def watch_stdin(stop):  # the launcher owns our lifetime: "stop" line or EOF ends the session
    try:
        reader = asyncio.StreamReader()
        await asyncio.get_running_loop().connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader), sys.stdin)
    except (ValueError, OSError):  # shortcut: no usable stdin, run until signalled
        return
    while (line := await reader.readline()) and line.strip() != b"stop":
        pass
    stop.set()


async def run_desktop():
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    reader = asyncio.ensure_future(watch_stdin(stop))
    from v2shim import resolve_opencode_bin
    home = Path.home()
    resolved = resolve_opencode_bin()
    exe = str(resolved) if resolved is not None else shutil.which(
        "opencode", path=f"{home}/.opencode/bin:{os.environ.get('PATH', '')}"
    )
    if exe is None:
        emit(event="error", reason="opencode-not-found")
        return 1
    try:
        return await desktop(default_store(), DESKTOP_PORT, SERVE_PORT, exe, stop)
    finally:
        reader.cancel()


async def server(store, host, port, extension_port, stop, footer=False):
    """Bridge-only remote server: /extension strictly on 127.0.0.1:extension_port, Bearer API on host:port."""
    bridge = Bridge(port=port, store=store)
    bridge.key = store.api_key()
    bridge.footer = footer
    bridge.grace = 0
    ext_runner = web.AppRunner(extension_application(bridge), access_log=None, handler_cancellation=True)
    api_runner = web.AppRunner(api_application(bridge), access_log=None, handler_cancellation=True)
    await ext_runner.setup()
    await api_runner.setup()
    pin_watcher = None
    try:
        await web.TCPSite(ext_runner, "127.0.0.1", extension_port).start()
        await web.TCPSite(api_runner, host, port).start()
        store.write_pin(bridge.pin)

        async def clear_pin_on_pair():
            await bridge.ready.wait()
            store.clear_pin()

        pin_watcher = asyncio.ensure_future(clear_pin_on_pair())
        await stop.wait()
        return 0
    finally:
        if pin_watcher is not None:
            pin_watcher.cancel()
        store.clear_pin()
        if bridge.credit_run:
            bridge.credit_run[1].cancel()
        if bridge.ws is not None:
            await bridge.ws.close()
        await api_runner.cleanup()
        await ext_runner.cleanup()


async def run_server(host, port, extension_port, footer):
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    return await server(default_server_store(), host, port, extension_port, stop, footer=footer)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Pair the AiPASS extension, then start OpenCode.")
    parser.add_argument("--model", help="Pin one exact AiPASS model ID; omit to follow the extension's selection")
    parser.add_argument("--no-upstream", action="store_true", help="Ignore upstream.json and pair with a local browser")
    parser.add_argument("--desktop", action="store_true", help="Launcher mode for OpenCode Desktop (port 47837, serve on 4097)")
    parser.add_argument("--desktop-forget", action="store_true", help="Delete the remembered desktop extension trust and exit")
    parser.add_argument("--server", action="store_true", help="Remote bridge-only server (API on --port, loopback /extension on --extension-port)")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host for --server API (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=SERVER_PORT, help=f"API port for --server (default: {SERVER_PORT})")
    parser.add_argument("--extension-port", type=int, default=DESKTOP_PORT, help=f"Loopback /extension port for --server (default: {DESKTOP_PORT})")
    parser.add_argument("--footer", action="store_true", help="Append AiPASS credit footer to plain answers in --server mode")
    parser.add_argument("command", nargs=argparse.REMAINDER, help="OpenCode arguments after --")
    args = parser.parse_args(argv)
    if args.model is not None and (args.model == ALIAS or not MODEL_ID.fullmatch(args.model)):
        parser.error("Invalid model ID")
    modes = sum(bool(x) for x in (args.desktop, args.desktop_forget, args.server))
    if modes > 1 or (modes and (args.model or args.command or args.no_upstream)):
        parser.error("--desktop / --desktop-forget / --server cannot be combined with each other or with --model/--no-upstream/command")
    if args.server and args.port == args.extension_port:
        parser.error("--port and --extension-port must differ in --server mode")
    return args


if __name__ == "__main__":
    args = parse_args()
    try:
        if args.desktop_forget:
            default_store().forget()
            sys.exit(0)
        if args.server:
            os.chdir(Path.home())
            sys.exit(asyncio.run(run_server(args.host, args.port, args.extension_port, args.footer)))
        if args.desktop:
            os.chdir(Path.home())  # never start in a project or /mnt/c
            sys.exit(asyncio.run(run_desktop()))
        sys.exit(asyncio.run(launch(args)))
    except KeyboardInterrupt:
        sys.exit(130)
    except (OSError, json.JSONDecodeError) as error:
        sys.exit(str(error))
