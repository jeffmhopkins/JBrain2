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
long as its cast. A clip is the same, at `/media/<nonce>.mp4`, with byte ranges.

    GET  /healthz
    GET  /tvs                         every TV found, its live verdict and reading,
                                      which of our casts it shows (`on_screen`), and
                                      the non-screen devices set aside
    GET  /tvs/<id>/history?since=<t>  that TV's timeline of readings and events
    POST /tvs/<id>/test {"seconds": n}
                                      gate, cast the card, quit after n s if ours
    POST /tvs/<id>/cast {"image_b64", "seconds", "title"[, "replace": true]}
                                      the same for a notice's frame (a PNG, or a
                                      JPEG for a photo the phone drew on); 202
                                      carries the `cast_id` that names it
    POST /tvs/<id>/play?seconds=n&title=t[&replace=1][&loop=1]
                                      a clip with sound or motion, the MP4 itself as
                                      the body (media.py), on disk until its cast is
                                      over; with loop=1 it starts over each time it
                                      ends, for up to `seconds` (12 h at most); 202
                                      carries the `cast_id`
    POST /tvs/<id>/youtube {"video_id", "seconds"[, "replace": true][, "loop": true]}
                                      a YouTube video, live or not, in the TV's own
                                      YouTube app (tvs.py); 202 carries the `cast_id`
    POST /tvs/<id>/live {"src", "seconds", "title"[, "replace": true]}
                                      a camera's live picture: go2rtc's HLS for
                                      stream `src`, relayed under a one-time
                                      `/live/<nonce>/` (live.py); 202 carries the
                                      `cast_id`
    GET  /live/<nonce>/...            that relay, unauthenticated like a frame
    POST /tvs/<id>/stop {"cast_id"}   take that cast down now, if still ours
    POST /tvs/<id>/volume {"cast_id"[, "level"]}
                                      the TV's volume (0..1), read, or set to `level`
                                      while that cast is still the one on its screen
    POST /tvs/<id>/control {"cast_id", "op"[, "seconds"]}
                                      a remote's button for that cast's player, under
                                      the same rule: play, pause, seek (to `seconds`),
                                      jump (by `seconds`), mute, unmute, loop and
                                      unloop (a YouTube video, or a clip cast with
                                      loop=1, starts over each time it ends, until
                                      stopped)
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
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Protocol
from urllib.parse import parse_qs, urlparse

import frame
import gate
import live
import mdns
import media

PORT = int(os.environ.get("CAST_PORT", "19190"))
TOKEN_PATH = os.environ.get("CAST_TOKEN_PATH", "/run/jbrain-internal/cast.token")
MAX_BODY = 4096
#: A notice carries its 1920x1080 frame, base64; nothing else may send this much.
CAST_MAX_BODY = 8 * 1024 * 1024
#: A card outlives its test by this much, for a TV that fetches late or twice: offered
#: before the cast, which can spend up to about 90 s reconnecting, queued and launching
#: (tvs.LAUNCH_LATE_S included) before the TV is first told to fetch it.
FRAME_GRACE_S = 120

_TV = re.compile(
    r"^/tvs/([0-9a-f-]{36})"
    r"(/history|/test|/cast|/youtube|/live|/stop|/volume|/control)?$"
)
#: YouTube's own id alphabet and length: the id is all the lounge API is ever sent.
_VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
_PLAY = re.compile(r"^/tvs/([0-9a-f-]{36})/play$")
_MEDIA = re.compile(r"^/media/([0-9a-f]{32})\.mp4$")
_CAST_ID = re.compile(r"[0-9a-f]{32}")
_FRAME = re.compile(r"^/frame/([0-9a-f]{32})\.(?:png|jpg)$")


class FleetLike(Protocol):
    def snapshot(self) -> list[dict[str, Any]]: ...
    def ignored(self) -> list[dict[str, Any]]: ...
    def history(self, key: str, since: float = 0.0) -> list[dict[str, Any]]: ...
    def host_of(self, key: str) -> str: ...
    def test(self, key: str, url: str, seconds: int) -> dict[str, Any]: ...
    def cast(
        self,
        key: str,
        url: str,
        seconds: int,
        title: str,
        mime: str = "image/png",
        long: bool = False,
        replace: bool | str = False,
        loop: bool = False,
    ) -> dict[str, Any]: ...
    def live(
        self, key: str, url: str, seconds: int, title: str, replace: bool | str = False
    ) -> dict[str, Any]: ...
    def youtube(
        self,
        key: str,
        video_id: str,
        seconds: int,
        replace: bool = False,
        loop: bool = False,
    ) -> dict[str, Any]: ...
    def stop(self, key: str, cast_id: str) -> bool: ...
    def volume(
        self, key: str, cast_id: str, level: float | None
    ) -> dict[str, Any]: ...
    def control(
        self, key: str, cast_id: str, op: str, seconds: float | None = None
    ) -> dict[str, Any]: ...


class Frames:
    """The frames on offer, by nonce, each until its cast is over: the test card, or a
    notice's own frame."""

    def __init__(self, now: Callable[[], float] = time.time):
        self._now = now
        self._lock = threading.Lock()
        self._live: dict[str, tuple[bytes, float]] = {}
        self._card: bytes | None = None
        self._casts: dict[str, str] = {}

    def offer(self, ttl_s: float, png: bytes | None = None) -> str:
        nonce = secrets.token_hex(16)
        with self._lock:
            if png is None:
                if self._card is None:
                    self._card = frame.png()
                png = self._card
            now = self._now()
            self._live = {k: v for k, v in self._live.items() if v[1] > now}
            self._casts = {c: n for c, n in self._casts.items() if n in self._live}
            self._live[nonce] = (png, now + ttl_s)
        return nonce

    def bind(self, cast_id: str, url: str) -> None:
        """Which cast the frame at `url` belongs to, so stopping that one drops it."""
        m = _FRAME.match(urlparse(url).path)
        if m:
            with self._lock:
                self._casts[cast_id] = m.group(1)

    def drop(self, cast_id: str) -> None:
        with self._lock:
            self._live.pop(self._casts.pop(cast_id, ""), None)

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
    streams: live.Streams | None = None,
    clips: media.Media | None = None,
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
                # True replaces whatever the box has up; a cast's id, only that one.
                asked = req.get("replace")
                named = isinstance(asked, str) and _CAST_ID.fullmatch(asked)
                replace = asked if named else asked is True
            except (ValueError, TypeError, KeyError, binascii.Error):
                return _json(
                    400, {"error": 'body must be {"image_b64", "seconds", "title"}'}
                )
            mime = mime_of(image)
            if mime is None:
                return _json(400, {"error": "image_b64 is not a PNG or a JPEG"})
            url_out = _frame_url(frames, fleet, key, seconds, image, address_for, port)
            try:
                out = fleet.cast(key, url_out, seconds, title, mime, replace=replace)
            except gate.Refused as exc:
                return _refused(exc)
            frames.bind(str(out["cast_id"]), url_out)
            if out.get("on_tv") == "closed":
                frames.drop(str(out["cast_id"]))
            _drop_replaced(out, frames, streams, clips)
            return _json(202, out)
        if method == "POST" and leaf == "/youtube":
            try:
                req = json.loads(body or b"{}")
                video_id = str(req["video_id"])
                seconds = int(req.get("seconds", gate.MAX_YOUTUBE_S))
                replace = req.get("replace") is True
                loop = req.get("loop") is True
            except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
                return _json(400, {"error": 'body must be {"video_id", "seconds"}'})
            if not _VIDEO_ID.fullmatch(video_id):
                return _json(400, {"error": "video_id is not a YouTube video id"})
            # Looked up first: only an unknown TV is a 404, never a launch's KeyError.
            fleet.host_of(key)
            try:
                out = fleet.youtube(key, video_id, seconds, replace=replace, loop=loop)
            except gate.Refused as exc:
                return _refused(exc)
            except Exception as exc:  # noqa: BLE001 - the launch's failure is the reply
                # Its name only: the lounge API's error text carries session ids.
                why = type(exc).__name__
                error = f"the TV's YouTube app didn't take it ({why})"
                return _json(502, {"error": error})
            _drop_replaced(out, frames, streams, clips)
            return _json(202, out)
        if method == "POST" and leaf == "/live":
            if streams is None:
                return _json(404, {"error": "no such route"})
            try:
                req = json.loads(body or b"{}")
                src = str(req["src"])
                seconds = gate.clamp_live_seconds(int(req.get("seconds", 300)))
                title = str(req.get("title") or "jbrain")[:80]
                asked = req.get("replace")
                named = isinstance(asked, str) and _CAST_ID.fullmatch(asked)
                replace = asked if named else asked is True
            except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
                return _json(400, {"error": 'body must be {"src", "seconds", "title"}'})
            if not live.valid_src(src):
                return _json(400, {"error": "src is not a stream name"})
            host = fleet.host_of(key)
            nonce = streams.offer(src, ttl_s=seconds + FRAME_GRACE_S)
            box = (address_for or _address_for)(host)
            url_out = f"http://{box}:{port}/live/{nonce}/stream.m3u8"
            try:
                out = fleet.live(key, url_out, seconds, title, replace=replace)
            except gate.Refused as exc:
                streams.drop(nonce)
                return _refused(exc)
            except BaseException:
                # Nothing went up: an unauthenticated camera URL must not outlive that.
                streams.drop(nonce)
                raise
            if out.get("on_tv") == "closed":
                # The TV closed it twice and nothing will stop it: an unauthenticated
                # camera URL must not outlive that either.
                streams.drop(nonce)
            else:
                streams.bind(str(out["cast_id"]), nonce)
            _drop_replaced(out, frames, streams, clips)
            return _json(202, out)
        if method == "POST" and leaf == "/stop":
            try:
                cast_id = str(json.loads(body or b"{}")["cast_id"])
            except (ValueError, TypeError, KeyError):
                return _json(400, {"error": 'body must be {"cast_id"}'})
            # Dropped even when the TV has moved on: the owner asked for it gone, and a
            # pairing code's frame must not outlive that (OWNER_TUNNEL_PLAN.md §3.5).
            frames.drop(cast_id)
            if streams is not None:
                streams.drop_cast(cast_id)
            stopped = fleet.stop(key, cast_id)
            # After the stop, so a TV that isn't there (a 404) costs no clip its file.
            if clips is not None:
                clips.drop_cast(cast_id)
            return _json(200, {"id": key, "stopped": stopped})
        if method == "POST" and leaf == "/volume":
            try:
                asked = json.loads(body or b"{}")
                cast_id = str(asked["cast_id"])
                raw = asked.get("level")
                if isinstance(raw, bool):
                    raise TypeError(raw)
                level = None if raw is None else float(raw)
            except (ValueError, TypeError, KeyError, AttributeError):
                return _json(400, {"error": 'body must be {"cast_id"[, "level"]}'})
            if level is not None and not 0.0 <= level <= 1.0:
                return _json(400, {"error": "level must be from 0 to 1"})
            return _json(200, fleet.volume(key, cast_id, level))
        if method == "POST" and leaf == "/control":
            try:
                asked = json.loads(body or b"{}")
                cast_id, op = str(asked["cast_id"]), str(asked["op"])
                raw = asked.get("seconds")
                if isinstance(raw, bool):
                    raise TypeError(raw)
                seconds = None if raw is None else float(raw)
            except (ValueError, TypeError, KeyError, AttributeError):
                wanted = 'body must be {"cast_id", "op"[, "seconds"]}'
                return _json(400, {"error": wanted})
            if op not in gate.CONTROL_OPS:
                return _json(400, {"error": f"op is one of {sorted(gate.CONTROL_OPS)}"})
            if seconds is not None and not -86400.0 <= seconds <= 86400.0:
                return _json(400, {"error": "seconds must be within a day"})
            if op in ("seek", "jump") and seconds is None:
                return _json(400, {"error": f"{op} needs seconds"})
            return _json(200, fleet.control(key, cast_id, op, seconds))
    except KeyError:
        return _json(404, {"error": f"no TV {key}"})
    return _json(405, {"error": "method not allowed"})


def play(
    target: str,
    auth_header: str,
    length: int,
    body: Any,
    fleet: FleetLike,
    clips: media.Media,
    token: Callable[[], bytes | None] = read_token,
    address_for: Callable[[str], str] | None = None,
    port: int = PORT,
    streams: live.Streams | None = None,
    frames: Frames | None = None,
) -> Reply:
    """`POST /tvs/<id>/play`: the body is the clip. Authorized and sized before a byte of
    it is read, then written to disk, then cast under the gate like a notice."""
    url = urlparse(target)
    m = _PLAY.match(url.path)
    if not m:
        return _json(404, {"error": "no such route"})
    if not authorised(auth_header, token()):
        return _json(401, {"error": "unauthorized"})
    if length <= 0 or length > media.MAX_BYTES:
        return _json(413, {"error": f"a clip is 1 byte to {media.MAX_BYTES} bytes"})
    key = m.group(1)
    q = parse_qs(url.query)
    loop = (q.get("loop") or ["0"])[0] == "1"
    clamp = gate.clamp_loop_seconds if loop else gate.clamp_media_seconds
    try:
        seconds = clamp(int((q.get("seconds") or ["60"])[0]))
    except ValueError:
        return _json(400, {"error": "seconds must be a whole number"})
    title = str((q.get("title") or ["jbrain"])[0])[:80]
    replace = (q.get("replace") or ["0"])[0] == "1"
    try:
        host = fleet.host_of(key)
    except KeyError:
        return _json(404, {"error": f"no TV {key}"})
    try:
        nonce = clips.receive(body, length, ttl_s=seconds + FRAME_GRACE_S)
    except media.BadClip as exc:
        return _json(400, {"error": str(exc)})
    except media.Full:
        # Read off what was sent, so the api hears this answer rather than a connection
        # cut mid-upload, which it could only call the sidecar unreachable.
        media.drain(body, length)
        return _json(
            507, {"error": "too many clips on offer at once; try again shortly"}
        )
    box = (address_for or _address_for)(host)
    url_out = f"http://{box}:{port}/media/{nonce}.mp4"
    try:
        out = fleet.cast(
            key,
            url_out,
            seconds,
            title,
            "video/mp4",
            long=True,
            replace=replace,
            loop=loop,
        )
        if out.get("on_tv") == "closed":
            clips.drop(nonce)
        elif out.get("cast_id"):
            clips.bind(str(out["cast_id"]), nonce)
        if frames is not None:
            _drop_replaced(out, frames, streams, clips)
        return _json(202, out)
    except gate.Refused as exc:
        clips.drop(nonce)
        return _refused(exc)
    except KeyError:
        clips.drop(nonce)
        return _json(404, {"error": f"no TV {key}"})
    except BaseException:
        # An app that never opened: nothing will fetch it, so it is not left on offer.
        clips.drop(nonce)
        raise


def media_reply(
    path: str, range_header: str, clips: media.Media
) -> tuple[int, dict[str, str], Any, int, int]:
    """`GET /media/<nonce>.mp4`: `(code, headers, file or None, start, length)`. The TV's
    player reads it in ranges, and must be told the clip's whole size to seek."""
    m = _MEDIA.match(path)
    clip = clips.path(m.group(1)) if m else None
    try:
        size = clip.stat().st_size if clip is not None else -1
    except OSError:
        # Swept between the lookup and the read: it is over either way.
        size = -1
    if clip is None or size < 0:
        return 404, {"Content-Type": "application/json"}, None, 0, 0
    head = {"Content-Type": "video/mp4", "Accept-Ranges": "bytes"}
    try:
        span = media.byte_range(range_header, size)
    except ValueError:
        return 416, {**head, "Content-Range": f"bytes */{size}"}, None, 0, 0
    if span is None:
        return 200, head, clip, 0, size
    start, end = span
    return (
        206,
        {**head, "Content-Range": f"bytes {start}-{end}/{size}"},
        clip,
        start,
        end - start + 1,
    )


def body_cap(
    path: str, auth_header: str, token: Callable[[], bytes | None] = read_token
) -> int:
    """How much body a request may send, decided before any of it is read: only an
    authorized notice may send a frame, so nobody on the LAN can make the sidecar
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


def _drop_replaced(
    out: dict[str, Any],
    frames: Frames,
    streams: live.Streams | None,
    clips: media.Media | None = None,
) -> None:
    """The cast a new one took the place of is over, and so is what it served without
    a token: its frame, a camera's live stream above all, and a clip, whose gigabytes
    would otherwise hold the disk until its own end."""
    replaced = out.get("replaced")
    if replaced:
        frames.drop(str(replaced))
        if streams is not None:
            streams.drop_cast(str(replaced))
        if clips is not None:
            clips.drop_cast(str(replaced))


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
    clips = media.Media()
    streams = live.Streams()
    if hasattr(fleet, "on_live_end"):
        fleet.on_live_end = streams.drop_cast  # type: ignore[attr-defined]
    if hasattr(fleet, "on_clip_end"):
        fleet.on_clip_end = clips.drop_cast  # type: ignore[attr-defined]

    class Handler(BaseHTTPRequestHandler):
        #: A slow or stalled client gives its thread back rather than holding it.
        timeout = 30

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
                        streams=streams,
                        clips=clips,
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

        def _send(self, code: int, ctype: str, raw: bytes) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _start(self, code: int, ctype: str, length: int | None) -> live.Sink:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            if length is not None:
                self.send_header("Content-Length", str(length))
            self.send_header("Cache-Control", "no-store")
            # A TV's player is a web page on another origin: it fetches with CORS.
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            return self.wfile

        def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler's interface
            if self.path.startswith("/live/"):
                url = urlparse(self.path)
                ask = streams.resolve(url.path, url.query)
                if ask is None:
                    self._send(404, "application/json", b'{"error": "no such stream"}')
                    return
                why = streams.enter(ask.nonce)
                if why is not None:
                    code = 404 if why == "gone" else 503
                    err = b'{"error": "%s"}' % why.encode()
                    self._send(code, "application/json", err)
                    return
                # Without go2rtc's length the body ends when the connection closes.
                self.close_connection = True
                try:
                    live.relay(ask, self._start, live.open_upstream, streams.learn)
                except (OSError, HTTPException):
                    return
                finally:
                    streams.leave(ask.nonce)
                return
            if self.path.startswith("/media/"):
                code, headers, clip, start, length = media_reply(
                    urlparse(self.path).path, self.headers.get("Range", ""), clips
                )
                if clip is None:
                    self._send(code, "application/json", b'{"error": "no such clip"}')
                    return
                self.send_response(code)
                for name, value in headers.items():
                    self.send_header(name, value)
                self.send_header("Content-Length", str(length))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                try:
                    media.copy_range(clip, self.wfile, start, length)
                except (BrokenPipeError, ConnectionResetError):
                    # The player hung up mid-range to seek: it asks again.
                    return
                return
            self._reply("GET")

        def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler's interface
            if _PLAY.match(urlparse(self.path).path):
                try:
                    length = int(self.headers.get("Content-Length") or 0)
                except ValueError:
                    length = -1
                try:
                    code, ctype, raw = play(
                        self.path,
                        self.headers.get("Authorization", ""),
                        length,
                        self.rfile,
                        fleet,
                        clips,
                        port=port,
                        streams=streams,
                        frames=frames,
                    )
                except Exception as exc:  # noqa: BLE001 - the caller gets the reason
                    code, ctype, raw = _json(
                        500, {"error": f"{type(exc).__name__}: {exc}"}
                    )
                if code in (401, 413):
                    # The body was never read: close rather than leave it in the pipe.
                    self.close_connection = True
                self._send(code, ctype, raw)
                return
            self._reply("POST")

    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()


if __name__ == "__main__":
    import tvs

    fleet = tvs.Fleet()
    fleet.start()
    serve(fleet)
