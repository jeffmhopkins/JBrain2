"""A camera's microphone and speaker, through the `camaudio` go2rtc sidecar (DOOR_TALK_PLAN.md §2).

The only module that knows go2rtc. Thingino takes sound for the speaker on the RTSP back
channel, which ffmpeg cannot send and go2rtc can, so each camera is a go2rtc stream
(`cam_<id>`) the api puts through go2rtc's API before the first use and again whenever go2rtc
has forgotten it (a restart). Its password then lives only in go2rtc's memory.

- **Listening** reads go2rtc's re-served stream with ffmpeg as 16 kHz mono PCM, so one RTSP
  session to the camera serves every listener.
- **Speaking** parks a WAV on the `ClipShelf` behind an unguessable one-time path and asks
  go2rtc to play it on the camera's back channel; go2rtc's ffmpeg fetches it from the api
  (`GET /internal/camaudio/clip/{token}.wav`). One clip at a time per camera, held for its
  length, so two sayings never talk over each other.

UNVERIFIED UNTIL A5: the go2rtc API shapes below are from its README (`PUT /api/streams`,
`POST /api/streams?dst=&src=` for two-way audio), the `?audio` filter on its RTSP server, and
whether a Pan v3's prudynt answers the back channel at all.
"""

from __future__ import annotations

import asyncio
import hashlib
import re
import secrets
import time
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol
from urllib.parse import quote

import httpx
import structlog

from jbrain.api.internal_auth import CAMAUDIO_USER
from jbrain.audio.pcm import RATE, wav_duration_s
from jbrain.audio.vad import Endpointer
from jbrain.cameras.config import CameraConfig
from jbrain.cameras.thingino import rtsp_url

log = structlog.get_logger()

GO2RTC_TIMEOUT_S = 10.0
# A parked clip outlives the time go2rtc's ffmpeg takes to open it; a clip that was never
# fetched is swept, so the shelf never grows.
CLIP_TTL_S = 120.0
MAX_CLIP_BYTES = 8 * 1024 * 1024
MAX_LISTEN_S = 60.0
# How long a clip is held past its own length before the next one may start: go2rtc's ffmpeg
# opens the clip and the camera buffers it, so a saying is heard a moment after it is sent.
PLAY_TAIL_S = 0.6
# ffmpeg is given this long past the clip itself to connect, before it is killed.
LISTEN_CONNECT_S = 8.0


class CameraAudioError(Exception):
    """A listen or a saying that failed in a way the owner can act on."""


def stream_name(camera: CameraConfig) -> str:
    return f"cam_{camera.id}"


def substream_name(camera: CameraConfig) -> str:
    """The camera's small stream, for the motion detector (LAN_CAMERAS_PLAN.md W3f). Its own
    go2rtc stream: go2rtc opens it on the camera only while something reads it, and every
    reader shares that one session."""
    return f"cam_{camera.id}_sub"


def _fingerprint(src: str) -> str:
    return hashlib.sha256(src.encode()).hexdigest()


class ClipShelf:
    """WAVs waiting for go2rtc to fetch them, by a 256-bit token, for at most CLIP_TTL_S."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clips: dict[str, tuple[bytes, float]] = {}
        self._clock = clock

    def _sweep(self) -> None:
        now = self._clock()
        for token in [t for t, (_, until) in self._clips.items() if until <= now]:
            del self._clips[token]

    def put(self, wav: bytes) -> str:
        self._sweep()
        token = secrets.token_urlsafe(32)
        self._clips[token] = (wav, self._clock() + CLIP_TTL_S)
        return token

    def get(self, token: str) -> bytes | None:
        self._sweep()
        held = self._clips.get(token)
        return held[0] if held else None

    def drop(self, token: str) -> None:
        self._clips.pop(token, None)


class Go2rtc(Protocol):
    async def put_stream(self, name: str, src: str) -> None: ...

    async def play(self, name: str, src: str) -> None: ...

    async def stream_names(self) -> set[str]: ...


class Go2rtcApi:
    """go2rtc's HTTP API on the `cameras` network, which only it and the api join."""

    def __init__(
        self,
        base_url: str,
        *,
        token: Callable[[], str],
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self._base = base_url.rstrip("/")
        self._token = token
        self._transport = transport

    async def _call(self, method: str, params: dict[str, str]) -> httpx.Response:
        if not self._base:
            raise CameraAudioError("this box has no camera audio service")
        token = self._token()
        if not token:
            raise CameraAudioError("the camera audio service's key is not minted yet")
        try:
            async with httpx.AsyncClient(
                base_url=self._base,
                timeout=GO2RTC_TIMEOUT_S,
                transport=self._transport,
                auth=httpx.BasicAuth(CAMAUDIO_USER, token),
            ) as http:
                resp = await http.request(method, "/api/streams", params=params)
        except httpx.HTTPError as exc:
            raise CameraAudioError(
                f"the camera audio service did not answer ({type(exc).__name__})"
            ) from None
        if resp.status_code >= 400:
            # go2rtc's body can echo the source, which carries the camera's password.
            raise CameraAudioError(f"the camera audio service refused ({resp.status_code})")
        return resp

    async def put_stream(self, name: str, src: str) -> None:
        await self._call("PUT", {"name": name, "src": src})

    async def play(self, name: str, src: str) -> None:
        await self._call("POST", {"dst": name, "src": src})

    async def stream_names(self) -> set[str]:
        resp = await self._call("GET", {})
        try:
            body = resp.json()
        except ValueError:
            raise CameraAudioError("the camera audio service answered garbage") from None
        return set(body) if isinstance(body, dict) else set()


# How much audio before the endpointer's start a turn keeps (in stream chunks).
PRE_ROLL_CHUNKS = 3

# ffmpeg echoes the input URL on errors, and go2rtc's RTSP URL carries `camaudio.token`.
_USERINFO = re.compile(rb"://[^/@\s]*@")


class PcmSource(Protocol):
    async def read(self, url: str, seconds: float) -> bytes:
        """`seconds` of the stream's audio as 16 kHz mono s16le."""
        ...

    def stream(self, url: str, seconds: float) -> AsyncIterator[bytes]:
        """The same audio as it arrives, in short chunks, for at most `seconds`. Closing the
        iterator early stops the reader."""
        ...


def _ffmpeg_args(url: str, seconds: float) -> list[str]:
    return [
        "ffmpeg",
        "-nostdin",
        "-loglevel",
        "error",
        "-rtsp_transport",
        "tcp",
        "-i",
        url,
        "-vn",
        "-ac",
        "1",
        "-ar",
        str(RATE),
        "-t",
        f"{seconds:.2f}",
        "-f",
        "s16le",
        "pipe:1",
    ]


# A tenth of a second of 16 kHz s16le: what the stream hands on at a time.
STREAM_CHUNK = RATE // 10 * 2


class FfmpegPcm:
    """ffmpeg (in the api's image) reading go2rtc's RTSP into PCM on its stdout."""

    async def stream(self, url: str, seconds: float) -> AsyncIterator[bytes]:
        proc = await asyncio.create_subprocess_exec(
            *_ffmpeg_args(url, seconds),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        assert proc.stdout is not None
        got = False
        try:
            while True:
                try:
                    chunk = await asyncio.wait_for(proc.stdout.read(STREAM_CHUNK), LISTEN_CONNECT_S)
                except TimeoutError:
                    raise CameraAudioError("the camera's microphone stopped answering") from None
                if not chunk:
                    break
                got = True
                yield chunk
        finally:
            if proc.returncode is None:
                proc.kill()
            await proc.wait()
        if not got:
            raise CameraAudioError("couldn't read the camera's microphone")

    async def read(self, url: str, seconds: float) -> bytes:
        proc = await asyncio.create_subprocess_exec(
            *_ffmpeg_args(url, seconds),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            out, err = await asyncio.wait_for(proc.communicate(), seconds + LISTEN_CONNECT_S)
        except TimeoutError:
            proc.kill()
            await proc.wait()
            raise CameraAudioError("the camera's microphone did not answer in time") from None
        if proc.returncode != 0 or not out:
            # Redact before cutting: a cut inside the credentials would leave no "://" to match.
            tail = _USERINFO.sub(b"://***@", err)[-400:]
            log.warning("camera_audio.ffmpeg_failed", code=proc.returncode, err=tail)
            raise CameraAudioError("couldn't read the camera's microphone")
        return out


@dataclass(frozen=True)
class Said:
    seconds: float


class CameraAudio:
    """Listen through a camera and speak through it. `clip_base` is where go2rtc fetches a
    parked clip (the api on the `cameras` network); `rtsp_base` is go2rtc's RTSP server."""

    def __init__(
        self,
        go2rtc: Go2rtc,
        shelf: ClipShelf,
        *,
        clip_base: str,
        rtsp_base: str,
        token: Callable[[], str],
        pcm: PcmSource | None = None,
        sleep: Callable[[float], Awaitable[object]] = asyncio.sleep,
    ) -> None:
        self._go2rtc = go2rtc
        self._shelf = shelf
        self._clip_base = clip_base.rstrip("/")
        self._rtsp_base = rtsp_base.rstrip("/")
        self._pcm = pcm or FfmpegPcm()
        self._sleep = sleep
        self._token = token
        self._known: dict[str, str] = {}
        self._speaking: dict[str, asyncio.Lock] = {}

    def _with_creds(self, base: str) -> str:
        scheme, sep, rest = base.partition("://")
        return f"{scheme}{sep}{CAMAUDIO_USER}:{quote(self._token(), safe='')}@{rest}"

    def _clip_url(self, clip: str) -> str:
        """Where go2rtc's ffmpeg fetches a clip, with `camaudio.token` as the URL's Basic
        credentials: the clip route's caller check (`internal_auth.require_camaudio`)."""
        return f"{self._with_creds(self._clip_base)}/{clip}.wav"

    def _listen_url(self, name: str) -> str:
        """go2rtc's RTSP server asks for the same credentials: the host reaches a container's
        bridge address, and every camera (indoor ones too) is restreamed there."""
        return f"{self._with_creds(self._rtsp_base)}/{name}?audio"

    @property
    def shelf(self) -> ClipShelf:
        return self._shelf

    async def _ensure(
        self, camera: CameraConfig, *, again: bool = False, channel: str = "ch0"
    ) -> str:
        name = stream_name(camera) if channel == "ch0" else substream_name(camera)
        try:
            src = rtsp_url(camera.host, camera.user, camera.password, channel)
        except ValueError as exc:
            raise CameraAudioError(str(exc)) from None
        mark = _fingerprint(src)
        if again or self._known.get(name) != mark:
            await self._go2rtc.put_stream(name, src)
            self._known[name] = mark
        return name

    async def video_url(self, camera: CameraConfig, *, again: bool = False) -> str:
        """go2rtc's RTSP URL for the camera's substream, video only, put first if go2rtc lacks
        it (`again` after a read failed: a restarted go2rtc has forgotten it)."""
        name = await self._ensure(camera, again=again, channel="ch1")
        return f"{self._with_creds(self._rtsp_base)}/{name}?video"

    async def listen(self, camera: CameraConfig, seconds: float) -> bytes:
        seconds = max(0.5, min(MAX_LISTEN_S, seconds))
        name = await self._ensure(camera)
        url = self._listen_url(name)
        try:
            return await self._pcm.read(url, seconds)
        except CameraAudioError:
            # A restarted go2rtc has forgotten the stream: put it again, once.
            await self._ensure(camera, again=True)
            return await self._pcm.read(url, seconds)

    async def listen_turn(
        self, camera: CameraConfig, *, wait_s: float, max_s: float = 20.0
    ) -> bytes | None:
        """One visitor's turn: wait up to `wait_s` for speech to start, then take it until
        the endpointer hears them stop (or `max_s`). None when nobody spoke. A little audio
        from before the start is kept, so the first word isn't clipped."""
        name = await self._ensure(camera)
        ear = Endpointer(max_ms=int(max_s * 1000))
        before: list[bytes] = []
        heard: list[bytes] = []
        started = False
        chunks = self._pcm.stream(self._listen_url(name), wait_s + max_s)
        try:
            async for chunk in chunks:
                if started:
                    heard.append(chunk)
                else:
                    before = [*before[-PRE_ROLL_CHUNKS:], chunk]
                marks = ear.feed(chunk)
                if any(m.kind == "start" for m in marks) and not started:
                    started = True
                    heard = list(before)
                if any(m.kind == "end" for m in marks):
                    return b"".join(heard)
                if not started and ear.at_ms >= wait_s * 1000:
                    return None
        finally:
            close = getattr(chunks, "aclose", None)
            if close is not None:
                await close()
        return b"".join(heard) if started else None

    async def hear(self, camera: CameraConfig, seconds: float) -> AsyncGenerator[bytes, None]:
        """The camera's audio as it comes, 16 kHz s16le in about 100 ms chunks, for up to
        `seconds` (the ear's long read, `cameras.ear`)."""
        name = await self._ensure(camera)
        chunks = self._pcm.stream(self._listen_url(name), seconds)
        try:
            async for chunk in chunks:
                yield chunk
        finally:
            close = getattr(chunks, "aclose", None)
            if close is not None:
                await close()

    def speaking(self, camera_id: str) -> bool:
        """Whether the camera's speaker is playing a saying now."""
        lock = self._speaking.get(camera_id)
        return lock is not None and lock.locked()

    async def say(self, camera: CameraConfig, wav: bytes) -> Said:
        if len(wav) > MAX_CLIP_BYTES:
            raise CameraAudioError("that clip is too long to play")
        try:
            seconds = wav_duration_s(wav)
        except ValueError:
            raise CameraAudioError("that clip is not a WAV the camera can play") from None
        lock = self._speaking.setdefault(camera.id, asyncio.Lock())
        async with lock:
            name = await self._ensure(camera)
            token = self._shelf.put(wav)
            src = f"ffmpeg:{self._clip_url(token)}#audio=pcmu#input=file"
            try:
                try:
                    await self._go2rtc.play(name, src)
                except CameraAudioError:
                    await self._ensure(camera, again=True)
                    await self._go2rtc.play(name, src)
                await self._sleep(seconds + PLAY_TAIL_S)
            finally:
                self._shelf.drop(token)
        log.info("camera_audio.said", camera_id=camera.id, seconds=round(seconds, 2))
        return Said(seconds=seconds)

    async def sync(self, cameras: list[CameraConfig]) -> None:
        """Make sure every camera's stream exists, so other readers of go2rtc (the cast
        sidecar's live view) can count on `cam_<id>`. Only a missing or changed stream is put:
        a PUT replaces the stream, cutting off whoever is reading the old one and opening a
        second RTSP session to the camera. A camera that fails is left for the next pass."""
        try:
            live = await self._go2rtc.stream_names()
        except CameraAudioError as exc:
            log.info("camera_audio.sync_failed", error=str(exc))
            return
        for camera in cameras:
            name = stream_name(camera)
            try:
                await self._ensure(camera, again=name not in live)
            except CameraAudioError as exc:
                log.info("camera_audio.sync_failed", camera_id=camera.id, error=str(exc))


# Often enough that a restarted go2rtc or a camera just added in Settings has its stream back
# within a minute; a pass is one GET, plus a PUT only for a stream go2rtc lacks.
SYNC_EVERY_S = 60.0


async def sync_loop(
    audio: CameraAudio,
    cameras: Callable[[], Awaitable[list[CameraConfig]]],
    *,
    every_s: float = SYNC_EVERY_S,
) -> None:
    while True:
        try:
            await audio.sync(await cameras())
        except Exception:  # noqa: BLE001 — a failed pass is retried on the next one
            log.warning("camera_audio.sync_pass_failed", exc_info=True)
        await asyncio.sleep(every_s)
