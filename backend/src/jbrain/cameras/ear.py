"""The ear: a camera's microphone, listened to for a knock, a doorbell or speech, keeping
nothing (docs/plans/DOOR_TALK_PLAN.md §5, A2).

A camera is listened to only while what it hears could alert: detection on, its *listen*
switch on, a watch view saved and a watch zone on it that names a sound. Its audio comes
from the camaudio relay as it plays (`CameraAudio.hear`), two seconds at a time. A window
quieter than a voice is dropped unheard; a louder one goes to the box's sound tagger (CED in
`tts-stt`), and a door sound that clears its floor (`audio.tagger.DOOR_SOUNDS`) runs the
motion pipeline with `source="sound"`, the way the stream reader's motion does: the zones,
quiet hours, repeat limit and daily cap decide, and the still is what the camera shows.

Nothing heard is kept: a window lives in memory until the tagger has answered, and only the
label and its score reach the event. The ear holds off while the camera's own speaker plays
and while a conversation is running on it, since the door talk is listening then and would
hear itself as speech.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncGenerator, Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Protocol

import structlog

from jbrain.audio.pcm import RATE, SAMPLE_BYTES, rms_dbfs, wav_bytes
from jbrain.audio.tagger import Tag, TaggerUnavailable, door_sounds
from jbrain.cameras.config import CameraConfig
from jbrain.cameras.motion import Source
from jbrain.cameras.motion_rules import SOUND_CLASSES, Detection, ObjectClass, WatchRule
from jbrain.cameras.motion_store import MotionSettingsStore, ZoneStore
from jbrain.cameras.views import CameraViewStore
from jbrain.db.session import SessionContext

log = structlog.get_logger()

WINDOW_S = 2.0
# A camera's alarm is one trigger in ten seconds: a knock is a few raps, a talk many words.
TRIGGER_EVERY_S = 10.0
REFRESH_S = 30.0
# One long read, opened again when it ends.
READ_S = 600.0
RETRY_S = 5.0
# Quieter than this is not worth asking CED about. Above the endpointer's voice floor, since a
# street's traffic and wind clear that; a guess until A5 hears a real porch.
EAR_FLOOR_DBFS = -40.0
RETRY_MAX_S = 120.0

# CED's AudioSet labels, as the zones name them.
_CLASS_OF: dict[str, ObjectClass] = {
    "Speech": "speech",
    "Knock": "knock",
    "Doorbell": "doorbell",
    "Ding-dong": "doorbell",
}


class Microphone(Protocol):
    def hear(self, camera: CameraConfig, seconds: float) -> AsyncGenerator[bytes, None]: ...

    def speaking(self, camera_id: str) -> bool: ...


class Tagger(Protocol):
    async def tag(self, wav: bytes) -> list[Tag]: ...


class Trigger(Protocol):
    def busy(self, camera_id: str) -> bool: ...

    async def trigger(
        self,
        ctx: SessionContext,
        camera: CameraConfig,
        *,
        source: Source,
        heard: Sequence[Detection] | None = None,
    ) -> object: ...


Cameras = Callable[[SessionContext], Awaitable[list[CameraConfig]]]


def heard_of(tags: list[Tag]) -> list[Detection]:
    """The door sounds in a window's tags, one per class at its best score."""
    best: dict[ObjectClass, float] = {}
    for tag in door_sounds(tags):
        cls = _CLASS_OF.get(tag.label)
        if cls is not None:
            best[cls] = max(best.get(cls, 0.0), tag.score)
    return [Detection(cls, score) for cls, score in sorted(best.items(), key=lambda kv: -kv[1])]


@dataclass
class _Heard:
    camera: CameraConfig
    # The sounds its watch zones name: anything else heard runs nothing.
    sounds: frozenset[str] = frozenset()
    task: asyncio.Task[None] | None = None
    # The one window being tagged; windows that come meanwhile are dropped.
    tagging: asyncio.Task[None] | None = None
    last_trigger: float = field(default=-1e9)
    pending: set[asyncio.Task[object]] = field(default_factory=set)


class Ear:
    def __init__(
        self,
        *,
        pipeline: Trigger,
        microphone: Microphone,
        tagger: Tagger,
        settings: MotionSettingsStore,
        zones: ZoneStore,
        views: CameraViewStore,
        cameras: Cameras,
        ctx: SessionContext,
        talking: Callable[[str], bool] = lambda _camera_id: False,
        clock: Callable[[], float] | None = None,
        sleep: Callable[[float], Awaitable[object]] = asyncio.sleep,
    ) -> None:
        self._pipeline = pipeline
        self._mic = microphone
        self._tagger = tagger
        self._settings = settings
        self._zones = zones
        self._views = views
        self._cameras = cameras
        self._ctx = ctx
        self._talking = talking
        self._clock = clock or asyncio.get_running_loop().time
        self._sleep = sleep
        self._heard: dict[str, _Heard] = {}

    @property
    def listening(self) -> list[str]:
        return sorted(self._heard)

    async def refresh(self) -> None:
        """Listen to the cameras whose zones listen for a sound, and stop on the rest."""
        want: dict[str, tuple[CameraConfig, frozenset[str]]] = {}
        for camera in await self._cameras(self._ctx):
            try:
                sounds = await self._armed(camera)
            except Exception:  # noqa: BLE001 — one camera must not stop the others
                log.warning("camera.ear_refresh_failed", camera_id=camera.id, exc_info=True)
                sounds = frozenset()
            if sounds:
                want[camera.id] = (camera, sounds)
        for camera_id in [c for c in self._heard if c not in want]:
            await self._stop(camera_id)
        for camera_id, (camera, sounds) in want.items():
            heard = self._heard.get(camera_id)
            if heard is not None and heard.camera != camera:
                await self._stop(camera_id)
                heard = None
            if heard is None:
                heard = _Heard(camera, sounds)
                self._heard[camera_id] = heard
                heard.task = asyncio.create_task(self._listen(heard))
            else:
                heard.sounds = sounds

    async def _armed(self, camera: CameraConfig) -> frozenset[str]:
        """The sounds the camera's watch zones listen for; none when it isn't listening."""
        settings = await self._settings.get(self._ctx, camera.id)
        if not settings.enabled or not settings.listen:
            return frozenset()
        watch = next((v for v in await self._views.list(self._ctx, camera.id) if v.is_watch), None)
        if watch is None:
            return frozenset()
        named: set[str] = set()
        for row in await self._zones.list(self._ctx, camera.id, watch.id):
            zone = row.as_zone()
            if zone.kind == "watch" and isinstance(zone.rule, WatchRule):
                named |= SOUND_CLASSES & set(zone.rule.classes)
        return frozenset(named)

    async def _stop(self, camera_id: str, *, runs: bool = False) -> None:
        """Stop listening. A pipeline run already under way finishes (its event and wake
        stand) unless `runs`, at shutdown."""
        heard = self._heard.pop(camera_id, None)
        if heard is None:
            return
        tasks: list[asyncio.Task[object] | asyncio.Task[None]] = [
            t for t in (heard.task, heard.tagging) if t is not None
        ]
        if runs:
            tasks += heard.pending
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def stop(self) -> None:
        for camera_id in list(self._heard):
            await self._stop(camera_id, runs=True)

    async def _listen(self, heard: _Heard) -> None:
        fails = 0
        size = int(WINDOW_S * RATE) * SAMPLE_BYTES
        while True:
            got = 0
            try:
                window = b""
                async with contextlib.aclosing(self._mic.hear(heard.camera, READ_S)) as chunks:
                    async for chunk in chunks:
                        got += 1
                        window += chunk
                        if len(window) >= size:
                            self.offer(heard, window[:size])
                            window = window[size:]
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — retried below
                log.info("camera.ear_failed", camera_id=heard.camera.id, error=str(exc))
            if got:
                # A read that ran out its time: open the next at once, so the door is not
                # deaf between reads.
                fails = 0
                continue
            fails += 1
            await self._sleep(min(RETRY_S * 2 ** min(fails - 1, 16), RETRY_MAX_S))

    def offer(self, heard: _Heard, pcm: bytes) -> None:
        """A window from the read, tagged beside it so a slow tagger never holds the read
        (the pipe behind ffmpeg holds about two seconds). One at a time; the rest dropped."""
        if heard.tagging is not None and not heard.tagging.done():
            return
        heard.tagging = asyncio.create_task(self.window(heard, pcm))

    async def window(self, heard: _Heard, pcm: bytes) -> None:
        """Two seconds of the camera's audio: dropped if quiet, or while the camera speaks or
        talks; otherwise tagged, and a door sound runs the pipeline. Then forgotten."""
        camera = heard.camera
        if rms_dbfs(pcm) < EAR_FLOOR_DBFS:
            return
        if self._mic.speaking(camera.id) or self._talking(camera.id):
            return
        now = self._clock()
        if now - heard.last_trigger < TRIGGER_EVERY_S or self._pipeline.busy(camera.id):
            return
        try:
            tags = await self._tagger.tag(wav_bytes(pcm, RATE))
        except TaggerUnavailable as exc:
            log.info("camera.ear_tagger_failed", camera_id=camera.id, error=str(exc))
            return
        found = [d for d in heard_of(tags) if d.cls in heard.sounds]
        if not found:
            return
        heard.last_trigger = now
        task: asyncio.Task[object] = asyncio.create_task(
            self._pipeline.trigger(self._ctx, camera, source="sound", heard=found)
        )
        heard.pending.add(task)
        task.add_done_callback(lambda t: self._done(heard, t))

    @staticmethod
    def _done(heard: _Heard, task: asyncio.Task[object]) -> None:
        heard.pending.discard(task)
        if not task.cancelled() and task.exception() is not None:
            log.warning(
                "camera.ear_trigger_failed", camera_id=heard.camera.id, error=repr(task.exception())
            )


async def run_ear_loop(ear: Ear, *, every_s: float = REFRESH_S) -> None:
    try:
        while True:
            try:
                await ear.refresh()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 — a failed pass is retried on the next one
                log.warning("camera.ear_pass_failed", exc_info=True)
            await asyncio.sleep(every_s)
    finally:
        await ear.stop()
