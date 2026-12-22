"""A camera's live picture on a TV (LAN_CAMERAS_PLAN.md W3d): go2rtc's HLS, relayed.

The camera restream (go2rtc, in the `camaudio` sidecar) is owner-only and never on the
LAN, but a TV fetches what it plays itself and cannot send a header. So the api asks
for a live cast by the stream's name alone, and this module offers it under a one-time
`/live/<nonce>/` that lives only as long as the cast, relaying the few HLS paths go2rtc
serves for it from the one upstream this container is configured with. Nothing the TV
asks for can name another stream or another host: the stream comes from the nonce, the
rest of the path must be one of go2rtc's own HLS leaves, and a playlist or segment must
name a go2rtc session that this nonce's own master playlist handed out.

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
from http.client import HTTPException
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol
from urllib.parse import parse_qsl, quote, urlencode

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
#: A master playlist is read whole to learn its session ids.
MASTER_MAX = 64 * 1024
_SESSION = re.compile(r"[?&]id=([A-Za-z0-9]{1,32})")
MAX_SESSIONS = 8
#: Relays open at once: per nonce (a TV's player keeps one or two) and in all.
PER_NONCE = 3
TOTAL = 8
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
_DOWN = b'{"error": "the camera stream is down"}'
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
    """One TV request, resolved: where it goes upstream and what it is. `master` is the
    stream's first playlist, read whole so the sessions it names can be learned."""

    url: str
    content_type: str
    nonce: str = ""
    master: bool = False


@dataclass
class _Offer:
    src: str
    until: float
    #: go2rtc's HLS session ids this nonce's own master playlists named; a playlist or
    #: segment for any other session (another camera's, say) is refused.
    ids: dict[str, None] = field(default_factory=dict)
    open: int = 0


class Streams:
    """The live casts on offer, by nonce, each until its cast is over."""

    def __init__(
        self, upstream: str = UPSTREAM, now: Callable[[], float] = time.time
    ) -> None:
        self._upstream = upstream
        self._now = now
        self._lock = threading.Lock()
        self._live: dict[str, _Offer] = {}
        self._casts: dict[str, str] = {}
        self._open = 0

    def offer(self, src: str, ttl_s: float) -> str:
        if not valid_src(src):
            raise ValueError("not a stream name")
        nonce = secrets.token_hex(16)
        with self._lock:
            self._sweep()
            self._live[nonce] = _Offer(src, self._now() + ttl_s)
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

    def learn(self, nonce: str, playlist: bytes) -> None:
        found = _SESSION.findall(playlist.decode("ascii", "replace"))
        with self._lock:
            held = self._live.get(nonce)
            if held is not None:
                # A TV that reloads opens a new session. The newest few are kept, in
                # the order handed out, so the one playing now is never the one cut.
                for sid in found:
                    held.ids.pop(sid, None)
                    held.ids[sid] = None
                for old in list(held.ids)[:-MAX_SESSIONS]:
                    del held.ids[old]

    def enter(self, nonce: str) -> str | None:
        """Count a relay in (None), or say why not: "gone", or "busy" over the caps. The
        nonce is readable off the TV by anyone on the LAN, and each relay holds a thread
        and can open a camera session."""
        with self._lock:
            held = self._live.get(nonce)
            if held is None:
                return "gone"
            if held.open >= PER_NONCE or self._open >= TOTAL:
                return "busy"
            held.open += 1
            self._open += 1
            return None

    def leave(self, nonce: str) -> None:
        with self._lock:
            self._open = max(0, self._open - 1)
            held = self._live.get(nonce)
            if held is not None:
                held.open = max(0, held.open - 1)

    def resolve(self, path: str, query: str) -> Ask | None:
        """The upstream URL for a TV's GET, or None for anything not on offer."""
        m = _PATH.match(path)
        if not m:
            return None
        nonce, leaf = m.group(1), m.group(2)
        with self._lock:
            self._sweep()
            held = self._live.get(nonce)
            ids = set(held.ids) if held else set()
        if held is None:
            return None
        if leaf == "stream.m3u8":
            # The stream is the nonce's, whatever the TV sent.
            url = f"{self._upstream}/api/stream.m3u8?src={quote(held.src)}"
            return Ask(url, TYPES[leaf], nonce, master=True)
        if not _QUERY.fullmatch(query):
            return None
        try:
            pairs = parse_qsl(query, keep_blank_values=True, strict_parsing=True)
        except ValueError:
            return None
        got = dict(pairs)
        if (
            len(got) != len(pairs)
            or not set(got) <= {"id", "n"}
            or got.get("id") not in ids
            or not got.get("n", "0").isdigit()
        ):
            return None
        url = f"{self._upstream}/api/{leaf}?{urlencode(pairs)}"
        return Ask(url, TYPES[leaf], nonce)

    def _sweep(self) -> None:
        now = self._now()
        for k in [k for k, o in self._live.items() if o.until <= now]:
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


def relay(
    ask: Ask,
    out: Callable[[int, str, int | None], Sink],
    opener: Opener,
    learn: Callable[[str, bytes], None] | None = None,
) -> int:
    """Copy the upstream answer to the TV; `out(code, content_type, length)` starts the
    reply and returns where the body goes. Returns the code sent. The length is go2rtc's
    own when it gives one, so a segment cut short reads as cut short, not as whole.
    Capped at MAX_BYTES: the reply is streamed, so a runaway upstream ends the TV's read
    rather than the box's memory."""
    try:
        code, body = opener(ask.url)
    except OSError:
        out(502, "application/json", None).write(_DOWN)
        return 502
    try:
        if code != 200:
            out(502, "application/json", None).write(
                b'{"error": "the camera stream did not answer"}'
            )
            return 502
        if ask.master:
            try:
                whole = _read_all(body, MASTER_MAX)
            except (OSError, HTTPException):
                out(502, "application/json", None).write(_DOWN)
                return 502
            if learn is not None:
                learn(ask.nonce, whole)
            out(200, ask.content_type, len(whole)).write(whole)
            return 200
        length = _length(body)
        sink = out(200, ask.content_type, length)
        left = min(MAX_BYTES, length) if length is not None else MAX_BYTES
        try:
            while left > 0:
                chunk = body.read(min(CHUNK, left))
                if not chunk:
                    break
                sink.write(chunk)
                left -= len(chunk)
        except (OSError, HTTPException):
            # The upstream stalled or cut off, or the TV hung up mid-copy: it is over.
            pass
        return 200
    finally:
        body.close()


def _read_all(body: Upstream, cap: int) -> bytes:
    parts, left = [], cap
    while left > 0:
        chunk = body.read(min(CHUNK, left))
        if not chunk:
            break
        parts.append(chunk)
        left -= len(chunk)
    return b"".join(parts)


def _length(body: Upstream) -> int | None:
    headers = getattr(body, "headers", None)
    raw = headers.get("Content-Length") if headers is not None else None
    try:
        n = int(raw) if raw is not None else None
    except ValueError:
        return None
    return n if n is not None and 0 <= n <= MAX_BYTES else None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_a: object, **_k: object) -> None:
        return None


class _Empty:
    def read(self, n: int, /) -> bytes:
        return b""

    def close(self) -> None:
        return None
