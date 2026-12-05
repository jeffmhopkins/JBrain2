"""The `cast` sidecar: the house's Chromecast TVs, watched, and a test card cast to one.

The jpanel Cast spike (docs/mocks/jpanel-cast/README.md). HOST NETWORK, like
`minecraft`, and for the same kind of reason: Cast devices are found by mDNS multicast,
which never reaches a container on a bridge network, and the TVs must fetch the card
from the box's own LAN address.

So the control routes are on the LAN and take a bearer — `cast.token`, which the api
mints into the `internal_secrets` volume this container mounts read-only (no `.env` key,
no host step). Read per request, so it works whichever of the two starts first; no token
yet fails closed. The one unauthenticated route is `/frame/<nonce>.png` (or `.jpg`):
a TV cannot send a header, so the frame is served under a random name that lives only as
long as its cast.

    GET  /healthz
    GET  /tvs                         every TV found, its live verdict and reading,
                                      and the non-screen devices set aside
    GET  /tvs/<id>/history?since=<t>  that TV's timeline of readings and events
    POST /tvs/<id>/test {"seconds": n}
                                      gate, cast the card, quit after n s if ours
    POST /tvs/<id>/cast {"image_b64", "seconds", "title"}
                                      the same for a notice's frame (a PNG, or a
                                      JPEG for a photo the phone drew on); 202
                                      carries the `cast_id` that names it
    POST /tvs/<id>/stop {"cast_id"}   take that cast down now, if still ours
    GET  /mdns/jstream                every JStream announcing itself on the LAN
                                      (mdns.py): name, address, port
"""

from __future__ import annotations

import base64
import binascii
import hmac
import json
import os
import re
import secrets
import threading
import time
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Protocol
from urllib.parse import parse_qs, urlparse

import frame
import gate
import mdns

PORT = int(os.environ.get("CAST_PORT", "19190"))
TOKEN_PATH = os.environ.get("CAST_TOKEN_PATH", "/run/jbrain-internal/cast.token")
MAX_BODY = 4096
#: A notice carries its 1920x1080 frame, base64; nothing else may send this much.
CAST_MAX_BODY = 8 * 1024 * 1024
#: A card outlives its test by this much, for a TV that fetches late or twice.
FRAME_GRACE_S = 60

_TV = re.compile(r"^/tvs/([0-9a-f-]{36})(/history|/test|/cast|/stop)?$")
_FRAME = re.compile(r"^/frame/([0-9a-f]{32})\.(?:png|jpg)$")


class FleetLike(Protocol):
    def snapshot(self) -> list[dict[str, Any]]: ...
    def ignored(self) -> list[dict[str, Any]]: ...
    def history(self, key: str, since: float = 0.0) -> list[dict[str, Any]]: ...
    def host_of(self, key: str) -> str: ...
    def test(self, key: str, url: str, seconds: int) -> dict[str, Any]: ...
    def cast(
        self, key: str, url: str, seconds: int, title: str, mime: str = "image/png"
    ) -> dict[str, Any]: ...
    def stop(self, key: str, cast_id: str) -> bool: ...


class Frames:
    """The frames on offer, by nonce, each until its cast is over: the test card, or a
    notice's own frame."""

    def __init__(self, now: Callable[[], float] = time.time):
        self._now = now
        self._lock = threading.Lock()
        self._live: dict[str, tuple[bytes, float]] = {}
        self._card: bytes | None = None

    def offer(self, ttl_s: float, png: bytes | None = None) -> str:
        nonce = secrets.token_hex(16)
        with self._lock:
            if png is None:
                if self._card is None:
                    self._card = frame.png()
                png = self._card
            now = self._now()
            self._live = {k: v for k, v in self._live.items() if v[1] > now}
            self._live[nonce] = (png, now + ttl_s)
        return nonce

    def get(self, nonce: str) -> bytes | None:
        with self._lock:
            hit = self._live.get(nonce)
        return hit[0] if hit and hit[1] > self._now() else None


def read_token(path: str = TOKEN_PATH) -> bytes | None:
    try:
        with open(path, "rb") as f:
            return f.read().strip() or None
    except OSError:
        return None


def authorised(header: str, expected: bytes | None) -> bool:
    scheme, _, presented = header.partition(" ")
    if scheme.lower() != "bearer" or not expected:
        return False
    return hmac.compare_digest(presented.strip().encode("latin-1"), expected)


Reply = tuple[int, str, bytes]


def _json(code: int, body: Any) -> Reply:
    return code, "application/json", json.dumps(body).encode()


def route(
    method: str,
    target: str,
    auth_header: str,
    body: bytes,
    fleet: FleetLike,
    frames: Frames,
    token: Callable[[], bytes | None] = read_token,
    address_for: Callable[[str], str] | None = None,
    port: int = PORT,
    discover: Callable[[], list[mdns.Found]] = mdns.discover,
) -> Reply:
    url = urlparse(target)
    path = url.path
    if method == "GET" and path == "/healthz":
        return _json(200, {"ok": True})
    if method == "GET" and (m := _FRAME.match(path)):
        card = frames.get(m.group(1))
        return (
            (200, mime_of(card) or "image/png", card)
            if card
            else _json(404, {"error": "no such frame"})
        )
    if not authorised(auth_header, token()):
        return _json(401, {"error": "unauthorized"})
    if method == "GET" and path == "/tvs":
        return _json(200, {"tvs": fleet.snapshot(), "ignored": fleet.ignored()})
    if method == "GET" and path == "/mdns/jstream":
        found = [
            {"name": f.name, "host": f.host, "port": f.port, "hostname": f.hostname}
            for f in discover()
        ]
        return _json(200, {"found": found})
    m = _TV.match(path)
    if not m or not m.group(2):
        return _json(404, {"error": "no such route"})
    key, leaf = m.group(1), m.group(2)
    try:
        if method == "GET" and leaf == "/history":
            try:
                since = float((parse_qs(url.query).get("since") or ["0"])[0])
            except ValueError:
                return _json(400, {"error": "since must be a number"})
            return _json(200, {"id": key, "entries": fleet.history(key, since)})
        if method == "POST" and leaf == "/test":
            try:
                seconds = int((json.loads(body or b"{}") or {}).get("seconds", 15))
            except (ValueError, TypeError, AttributeError):
                return _json(400, {"error": 'body must be {"seconds": n}'})
            # Before the card is offered: its unauthenticated URL lives as long as this.
            seconds = gate.clamp_seconds(seconds)
            url_out = _frame_url(frames, fleet, key, seconds, None, address_for, port)
            try:
                return _json(202, fleet.test(key, url_out, seconds))
            except gate.Refused as exc:
                return _refused(exc)
        if method == "POST" and leaf == "/cast":
            try:
                req = json.loads(body or b"{}")
                # png_b64 is the key before frames could be JPEGs: an api one release
                # behind this sidecar (a failed rebuild mid-update) still casts.
                raw = req["image_b64"] if "image_b64" in req else req["png_b64"]
                image = base64.b64decode(str(raw), validate=True)
                seconds = gate.clamp_notice_seconds(int(req.get("seconds", 30)))
                title = str(req.get("title") or "jbrain")[:80]
            except (ValueError, TypeError, KeyError, binascii.Error):
                return _json(
                    400, {"error": 'body must be {"image_b64", "seconds", "title"}'}
                )
            mime = mime_of(image)
            if mime is None:
                return _json(400, {"error": "image_b64 is not a PNG or a JPEG"})
            url_out = _frame_url(frames, fleet, key, seconds, image, address_for, port)
            try:
                return _json(202, fleet.cast(key, url_out, seconds, title, mime))
            except gate.Refused as exc:
                return _refused(exc)
        if method == "POST" and leaf == "/stop":
            try:
                cast_id = str(json.loads(body or b"{}")["cast_id"])
            except (ValueError, TypeError, KeyError):
                return _json(400, {"error": 'body must be {"cast_id"}'})
            return _json(200, {"id": key, "stopped": fleet.stop(key, cast_id)})
    except KeyError:
        return _json(404, {"error": f"no TV {key}"})
    return _json(405, {"error": "method not allowed"})


def body_cap(
    path: str, auth_header: str, token: Callable[[], bytes | None] = read_token
) -> int:
    """How much body a request may send, decided before any of it is read: only an
    authorised notice may send a frame, so nobody on the LAN can make the sidecar
    buffer megabytes without the token."""
    if path.endswith("/cast") and authorised(auth_header, token()):
        return CAST_MAX_BODY
    return MAX_BODY


def mime_of(data: bytes) -> str | None:
    """What a frame is, by its first bytes: the Default Media Receiver shows either."""
    if data.startswith(b"\x89PNG"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    return None


def _refused(exc: gate.Refused) -> Reply:
    return _json(409, {"error": "not idle", "state": exc.state, "why": exc.why})


def _frame_url(
    frames: Frames,
    fleet: FleetLike,
    key: str,
    seconds: int,
    png: bytes | None,
    address_for: Callable[[str], str] | None,
    port: int,
) -> str:
    """Offer the frame (after `seconds` is clamped: its unauthenticated URL lives this
    long) and name it at the box's address on the route to the TV."""
    host = fleet.host_of(key)
    nonce = frames.offer(ttl_s=seconds + FRAME_GRACE_S, png=png)
    box = (address_for or _address_for)(host)
    ext = "jpg" if png is not None and mime_of(png) == "image/jpeg" else "png"
    return f"http://{box}:{port}/frame/{nonce}.{ext}"


def _address_for(host: str) -> str:
    import tvs

    return tvs.local_address_for(host)


def serve(fleet: FleetLike, port: int = PORT) -> None:
    frames = Frames()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _reply(self, method: str) -> None:
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
            cap = body_cap(self.path, self.headers.get("Authorization", ""))
            if length < 0 or length > cap:
                code, ctype, raw = _json(413, {"error": "body too large"})
            else:
                body = self.rfile.read(length) if length else b""
                try:
                    code, ctype, raw = route(
                        method,
                        self.path,
                        self.headers.get("Authorization", ""),
                        body,
                        fleet,
                        frames,
                        port=port,
                    )
                except Exception as exc:  # noqa: BLE001 - the caller gets the reason
                    code, ctype, raw = _json(
                        500, {"error": f"{type(exc).__name__}: {exc}"}
                    )
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler's interface
            self._reply("GET")

        def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler's interface
            self._reply("POST")

    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()


if __name__ == "__main__":
    import tvs

    fleet = tvs.Fleet()
    fleet.start()
    serve(fleet)
