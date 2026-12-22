"""A camera's live picture on a TV (LAN_CAMERAS_PLAN.md W3d): go2rtc's HLS, relayed.

The camera restream (go2rtc, in the `camaudio` sidecar) is owner-only and never on the
LAN, but a TV fetches what it plays itself and cannot send a header. So the api asks
for a live cast by the stream's name alone, and this module offers it under a one-time
`/live/<nonce>/` that lives only as long as the cast, relaying the few HLS paths go2rtc
serves for it from the one upstream this container is configured with. Nothing the TV
asks for can name another stream or another host: the stream comes from the nonce, and
the rest of the path must be one of go2rtc's own HLS leaves.

go2rtc's `stream.m3u8` is a master playlist naming `hls/playlist.m3u8?id=…` relative to
itself, and that playlist names `segment.ts?id=…&n=…` relative to it, so the relay
answers the same relative paths under the nonce and no playlist is rewritten. Legacy TS
segments, not fMP4: the Default Media Receiver plays TS HLS without being told the
segment format.
"""

from __future__ import annotations

import base64
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol
from urllib.parse import quote

#: go2rtc's HTTP API, as this host-networked container reaches it.
UPSTREAM = os.environ.get("CAST_LIVE_UPSTREAM", "http://127.0.0.1:1984").rstrip("/")
#: go2rtc's API can add streams (exec ones included) and its loopback port is open to
#: every host-networked container, so it takes Basic auth: user `jbrain`, the password
#: minted by the api into `camaudio_secrets`. Read per request, like `cast.token`.
TOKEN_PATH = os.environ.get(
    "CAST_LIVE_TOKEN_PATH", "/run/jbrain-camaudio/camaudio.token"
)
USER = "jbrain"
#: go2rtc's stream names: a camera id or a plain slug, never anything path-like.
_SRC = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_PATH = re.compile(
    r"^/live/([0-9a-f]{32})/"
    r"(stream\.m3u8|hls/playlist\.m3u8|hls/segment\.ts|hls/init\.mp4|hls/segment\.m4s)$"
)
#: go2rtc's own session and segment numbers; anything else in a query is dropped.
_QUERY = re.compile(r"^[A-Za-z0-9=&_.-]{0,200}$")
#: A segment is a second or two of 1080p; a playlist a few hundred bytes.
MAX_BYTES = 16 * 1024 * 1024
CHUNK = 64 * 1024
#: go2rtc answers the first playlist only once it holds a segment, a few seconds in.
TIMEOUT_S = 15.0
TYPES = {
    "stream.m3u8": "application/vnd.apple.mpegurl",
    "hls/playlist.m3u8": "application/vnd.apple.mpegurl",
    "hls/segment.ts": "video/mp2t",
    "hls/init.mp4": "video/mp4",
    "hls/segment.m4s": "video/iso.segment",
}
#: What the TV is told the stream is.
CONTENT_TYPE = "application/x-mpegURL"


class Sink(Protocol):
    def write(self, b: bytes, /) -> object: ...


class Upstream(Protocol):
    def read(self, n: int, /) -> bytes: ...

    def close(self) -> None: ...


Opener = Callable[[str], tuple[int, Upstream]]


def valid_src(src: str) -> bool:
    return bool(_SRC.fullmatch(src))


@dataclass(frozen=True)
class Ask:
    """One TV request, resolved: where it goes upstream and what it is."""

    url: str
    content_type: str


class Streams:
    """The live casts on offer, by nonce, each until its cast is over."""

    def __init__(
        self, upstream: str = UPSTREAM, now: Callable[[], float] = time.time
    ) -> None:
        self._upstream = upstream
        self._now = now
        self._lock = threading.Lock()
        self._live: dict[str, tuple[str, float]] = {}
        self._casts: dict[str, str] = {}

    def offer(self, src: str, ttl_s: float) -> str:
        if not valid_src(src):
            raise ValueError("not a stream name")
        nonce = secrets.token_hex(16)
        with self._lock:
            self._sweep()
            self._live[nonce] = (src, self._now() + ttl_s)
        return nonce

    def drop(self, nonce: str) -> None:
        with self._lock:
            self._live.pop(nonce, None)

    def bind(self, cast_id: str, nonce: str) -> None:
        """Which cast the stream belongs to, so stopping that cast ends the relay too:
        the TV's player would otherwise keep pulling segments until the nonce lapses."""
        with self._lock:
            self._casts[cast_id] = nonce

    def drop_cast(self, cast_id: str) -> None:
        with self._lock:
            self._live.pop(self._casts.pop(cast_id, ""), None)

    def resolve(self, path: str, query: str) -> Ask | None:
        """The upstream URL for a TV's GET, or None for anything not on offer."""
        m = _PATH.match(path)
        if not m:
            return None
        nonce, leaf = m.group(1), m.group(2)
        with self._lock:
            self._sweep()
            held = self._live.get(nonce)
        if held is None:
            return None
        src = held[0]
        if leaf == "stream.m3u8":
            # The stream is the nonce's, whatever the TV sent.
            url = f"{self._upstream}/api/stream.m3u8?src={quote(src)}"
            return Ask(url, TYPES[leaf])
        if not _QUERY.fullmatch(query):
            return None
        tail = f"?{query}" if query else ""
        return Ask(f"{self._upstream}/api/{leaf}{tail}", TYPES[leaf])

    def _sweep(self) -> None:
        now = self._now()
        for k in [k for k, (_, until) in self._live.items() if until <= now]:
            del self._live[k]
        for c in [c for c, n in self._casts.items() if n not in self._live]:
            del self._casts[c]


def read_token(path: str = TOKEN_PATH) -> str | None:
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip() or None
    except OSError:
        return None


def open_upstream(
    url: str, token: Callable[[], str | None] = read_token
) -> tuple[int, Upstream]:
    """A GET to go2rtc with no proxy (it is on this host), no redirects followed, and
    go2rtc's Basic auth. No token yet fails closed: go2rtc is not asked at all."""
    password = token()
    if password is None:
        return 503, _Empty()
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}), _NoRedirect()
    )
    raw = base64.b64encode(f"{USER}:{password}".encode()).decode()
    req = urllib.request.Request(url, headers={"Authorization": f"Basic {raw}"})
    try:
        resp = opener.open(req, timeout=TIMEOUT_S)
    except urllib.error.HTTPError as exc:
        exc.close()
        return exc.code, _Empty()
    return resp.status, resp


def relay(ask: Ask, out: Callable[[int, str], Sink], opener: Opener) -> int:
    """Copy the upstream answer to the TV; `out(code, content_type)` starts the reply
    and returns where the body goes. Returns the code sent. Capped at MAX_BYTES: the
    reply is streamed, so a runaway upstream ends the TV's read rather than the box's
    memory."""
    try:
        code, body = opener(ask.url)
    except OSError:
        out(502, "application/json").write(b'{"error": "the camera stream is down"}')
        return 502
    try:
        if code != 200:
            out(502, "application/json").write(
                b'{"error": "the camera stream did not answer"}'
            )
            return 502
        sink = out(200, ask.content_type)
        left = MAX_BYTES
        while left > 0:
            chunk = body.read(min(CHUNK, left))
            if not chunk:
                break
            sink.write(chunk)
            left -= len(chunk)
        return 200
    finally:
        body.close()


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_a: object, **_k: object) -> None:
        return None


class _Empty:
    def read(self, n: int, /) -> bytes:
        return b""

    def close(self) -> None:
        return None
