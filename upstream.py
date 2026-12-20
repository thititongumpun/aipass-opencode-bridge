"""Optional upstream AiPASS server router with sticky multi-URL failover and strict pre-send-only local fallback."""
import asyncio
import json
import math
import re
import stat
from dataclasses import dataclass
from pathlib import Path

import aiohttp
from aiohttp import web

from bridge import ALIAS, INTERRUPTED, MODEL_ID, NOT_SUBMITTED_HEADER, TIMED_OUT, failure
from protocol import pack

KEY_RE = re.compile(r"[A-Za-z0-9_-]{32,}")
URL_RE = re.compile(r"https?://[^\s/]+(?:/[^\s]*)?")
FALLBACK_OFFLINE_MSG = (
    "เชื่อมต่อ AiPASS บน remote server ไม่ได้ และส่วนขยาย AiPASS ในเบราว์เซอร์บนเครื่องนี้ยังไม่ได้เชื่อมต่อ — "
    "เปิดแท็บส่วนขยาย AiPASS ในเบราว์เซอร์เพื่อใช้แบบ Local แทน แล้วลองส่งใหม่"
)


@dataclass(frozen=True)
class UpstreamConfig:
    urls: tuple[str, ...]
    key: str
    connect_timeout: float = 2.5


def load_upstream(root: Path) -> UpstreamConfig | None:
    """Load root/upstream.json, repair 0600 permissions, and return None on missing or malformed config."""
    path = Path(root) / "upstream.json"
    try:
        st = path.lstat()
        if not stat.S_ISREG(st.st_mode):
            return None
        if st.st_mode & 0o077:
            path.chmod(0o600)
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    raw_urls = data.get("urls")
    key = data.get("key")
    timeout = data.get("connect_timeout", 2.5)
    if (not isinstance(raw_urls, list) or not raw_urls
            or not all(isinstance(u, str) and URL_RE.fullmatch(u.strip()) for u in raw_urls)):
        return None
    if not isinstance(key, str) or not KEY_RE.fullmatch(key):
        return None
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or not 0.1 <= timeout <= 30.0:
        return None
    urls = tuple(dict.fromkeys(u.strip().rstrip("/") for u in raw_urls))
    return UpstreamConfig(urls=urls, key=key, connect_timeout=float(timeout))


def _valid_model_ids(payload) -> list[str] | None:
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        return None
    ids = []
    for item in payload["data"]:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            return None
        mid = item["id"]
        if mid == ALIAS:
            continue
        if not MODEL_ID.fullmatch(mid):
            return None
        if mid not in ids:
            ids.append(mid)
    return ids or None


class UpstreamRouter:
    """Transparent HTTP/SSE router to a remote `bridge.py --server` with strict pre-send-only fallback."""

    def __init__(self, config: UpstreamConfig, on_route=None, total_timeout: float = 185.0, probe_timeout: float = 4.0):
        self.config = config
        self.on_route = on_route
        self.total_timeout = total_timeout
        self.probe_timeout = probe_timeout
        self._active: str | None = None
        self._last_emitted: tuple[str, str | None] | None = None
        self._http: aiohttp.ClientSession | None = None

    def _session(self) -> aiohttp.ClientSession:
        if self._http is None or self._http.closed:
            # force_close avoids stale keep-alive sockets bypassing sock_connect failover when roaming/offline.
            self._http = aiohttp.ClientSession(
                connector=aiohttp.TCPConnector(force_close=True),
                headers={"Authorization": "Bearer " + self.config.key},
            )
        return self._http

    async def close(self) -> None:
        if self._http is not None and not self._http.closed:
            await self._http.close()

    def _candidates(self):
        if self._active in self.config.urls:
            yield self._active
        for url in self.config.urls:
            if url != self._active:
                yield url

    def _emit_route(self, mode: str, url: str | None = None) -> None:
        state = (mode, url)
        if state != self._last_emitted:
            self._last_emitted = state
            if self.on_route is not None:
                self.on_route(mode, url)

    async def models(self) -> tuple[str, dict] | None:
        timeout = aiohttp.ClientTimeout(sock_connect=self.config.connect_timeout, total=self.probe_timeout)
        session = self._session()
        for url in list(self._candidates()):
            try:
                async with session.get(url + "/v1/models", timeout=timeout) as resp:
                    if resp.status != 200:
                        continue
                    payload = await resp.json(content_type=None)
            except (aiohttp.ClientError, TimeoutError, ValueError):
                continue
            if _valid_model_ids(payload):
                self._active = url
                self._emit_route("remote", url)
                return url, payload
        return None

    async def probe(self) -> tuple[str, list[str]] | None:
        hit = await self.models()
        if hit is None:
            return None
        url, payload = hit
        ids = _valid_model_ids(payload)
        return (url, ids) if ids else None

    async def credit(self) -> dict | None:
        timeout = aiohttp.ClientTimeout(sock_connect=self.config.connect_timeout, total=self.probe_timeout)
        session = self._session()
        for url in list(self._candidates()):
            try:
                async with session.get(url + "/v1/credit", timeout=timeout) as resp:
                    if resp.status != 200:
                        continue
                    data = await resp.json(content_type=None)
            except (aiohttp.ClientError, TimeoutError, ValueError):
                continue
            if isinstance(data, dict) and ("credits" in data or "error" in data):
                self._active = url
                return data
        return None

    async def forward_chat(self, req: web.Request, body_bytes: bytes, local_connected: bool) -> web.StreamResponse | None:
        timeout = aiohttp.ClientTimeout(sock_connect=self.config.connect_timeout, total=self.total_timeout)
        session = self._session()
        for url in list(self._candidates()):
            try:
                resp = await session.post(
                    url + "/v1/chat/completions",
                    data=body_bytes,
                    headers={"Content-Type": "application/json"},
                    timeout=timeout,
                )
            except (aiohttp.ClientConnectorError, aiohttp.ConnectionTimeoutError):
                continue  # pre-send failure: safe to try next URL or fall back locally
            except (aiohttp.SocketTimeoutError, TimeoutError):
                return failure(424, TIMED_OUT)
            except aiohttp.ClientError:
                return failure(424, INTERRUPTED)

            if resp.status == 424 and resp.headers.get(NOT_SUBMITTED_HEADER) == "1":
                resp.release()
                continue  # upstream confirmed prompt was never submitted

            if resp.status >= 500 or resp.status in (408, 409, 429):
                resp.release()
                return failure(424, TIMED_OUT if resp.status in (408, 504) else INTERRUPTED)

            if resp.status not in (401, 403):
                self._active = url
                self._emit_route("remote", url)

            if resp.status == 200 and resp.content_type == "text/event-stream":
                return await self._stream(req, resp)
            try:
                data = await resp.read()
                return web.Response(status=resp.status, body=data, content_type=resp.content_type or "application/json")
            except (aiohttp.SocketTimeoutError, TimeoutError):
                return failure(424, TIMED_OUT)
            except aiohttp.ClientError:
                return failure(424, INTERRUPTED)
            finally:
                resp.release()

        self._emit_route("local", None)
        return None if local_connected else failure(424, FALLBACK_OFFLINE_MSG)

    async def _stream(self, req: web.Request, resp: aiohttp.ClientResponse) -> web.StreamResponse:
        out = web.StreamResponse(
            status=200,
            headers={"Content-Type": "text/event-stream", "Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )
        await out.prepare(req)
        try:
            async for chunk in resp.content.iter_any():
                if chunk:
                    await out.write(chunk)
            await out.write_eof()
        except (aiohttp.ClientError, TimeoutError) as error:
            # Never cut SSE raw (AI SDK would retry and duplicate-submit); leading \n\n terminates any partial line.
            msg = TIMED_OUT if isinstance(error, TimeoutError) else INTERRUPTED
            err_frame = "\n\ndata: " + pack({"error": {"message": msg, "type": "bridge_error"}}) + "\n\n"
            try:
                await out.write(err_frame.encode())
                await out.write_eof()
            except ConnectionError:
                pass
        except ConnectionError:
            resp.close()  # close upstream TCP immediately so remote server cancels the AiPASS tab
            return out
        except asyncio.CancelledError:
            resp.close()
            raise
        finally:
            resp.close()
        return out
