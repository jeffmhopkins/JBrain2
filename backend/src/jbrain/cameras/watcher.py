"""The box's own motion trigger: each camera's small stream, read from the camaudio relay at a
few frames a second and differenced, so the pipeline runs whenever something moves on a
camera's watch view (docs/plans/LAN_CAMERAS_PLAN.md W3f).

Read in the api, with the ffmpeg its image already ships (the same as the microphone reads
in `audio.FfmpegPcm`): ffmpeg decodes go2rtc's RTSP restream of the camera's `ch1` substream
and hands raw RGB frames up a pipe, so the api never opens a connection to a camera for
video, and go2rtc keeps the one session to it. Decoding is ffmpeg's, on the CPU; the
differencing (`framediff`) is numpy on a 320 x 180 grey copy. The object detector is asked
only by the pipeline, only when the differencer found motion, at most every
`TRIGGER_EVERY_S` per camera.

A camera is read only while it could alert: detection on, a watch view saved and a watch
zone drawn on it, or its package rule on (W3g), which needs no zone. Every `REFRESH_S` the
list is read again, so a camera switched on in the PWA is watched within a minute and one
switched off stops being read.

The relay's URL carries the camaudio token as userinfo, so it sits in each long-running
ffmpeg's argv, readable in /proc by anything else in the api container. That is accepted:
the token only reaches go2rtc on the box's internal network, everything that can read the
api's /proc can already read the token from the api's own settings, and what ffmpeg writes
to stderr is redacted before it is logged.
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import re
from collections import deque
from collections.abc import AsyncGenerator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import Protocol

import numpy as np
import structlog
from PIL import Image

from jbrain.cameras.config import CameraConfig
from jbrain.cameras.framediff import FrameDiff, mask_of, to_gray
from jbrain.cameras.motion import MotionPipeline
from jbrain.cameras.motion_rules import IgnoreRule
from jbrain.cameras.motion_store import MotionSettingsStore, ZoneStore
from jbrain.cameras.packages import PackageWatch
from jbrain.cameras.views import CameraViewStore
from jbrain.db.session import SessionContext

log = structlog.get_logger()

# The substream is read at this size: Thingino's `ch1` is 640 x 360 by default, and a frame
# of another size is scaled to it, so boxes stay percent of the whole picture.
FRAME_W, FRAME_H = 640, 360
FPS = 3.0
TRIGGER_EVERY_S = 2.0
REFRESH_S = 30.0
# A stream that ends or never starts is opened again after this, doubling to the cap.
RETRY_S = 5.0
RETRY_MAX_S = 120.0
# No frame for this long: the stream is stalled, so ffmpeg is stopped and the read retried.
STALL_S = 20.0
# The last lines of ffmpeg's stderr kept for the exit log; the rest are dropped as they come.
STDERR_LINES = 20
JPEG_QUALITY = 85

_USERINFO = re.compile(rb"://[^/@\s]*@")


class FrameSource(Protocol):
    def frames(self, url: str) -> AsyncGenerator[np.ndarray, None]:
        """RGB frames (FRAME_H x FRAME_W x 3 uint8) until the stream ends."""
        ...


class FfmpegFrames:
    """ffmpeg reading an RTSP stream into raw RGB frames at FPS on its stdout. `input_args`
    go before `-i` (the tests use it to make ffmpeg the RTSP server a file is pushed to)."""

    def __init__(self, *, fps: float = FPS, input_args: tuple[str, ...] = ()) -> None:
        self._fps = fps
        self._input_args = input_args

    async def frames(self, url: str) -> AsyncGenerator[np.ndarray, None]:
        size = FRAME_W * FRAME_H * 3
        proc = await asyncio.create_subprocess_exec(
            "ffmpeg",
            "-nostdin",
            "-loglevel",
            "error",
            "-rtsp_transport",
            "tcp",
            # One decode thread: a 640 x 360 substream at 3 fps needs no more, and ffmpeg's
            # default of one per core would spread every camera over the whole CPU.
            "-threads",
            "1",
            *self._input_args,
            "-i",
            url,
            "-an",
            "-vf",
            f"fps={self._fps},scale={FRAME_W}:{FRAME_H}",
            "-pix_fmt",
            "rgb24",
            "-f",
            "rawvideo",
            "pipe:1",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        assert proc.stdout is not None and proc.stderr is not None
        # Drained the whole time: a stream that keeps complaining would otherwise fill the
        # pipe, block ffmpeg on its next write to stderr and so stall the frames too.
        tail: deque[bytes] = deque(maxlen=STDERR_LINES)
        drain = asyncio.create_task(_drain(proc.stderr, tail))
        try:
            while True:
                try:
                    raw = await asyncio.wait_for(proc.stdout.readexactly(size), STALL_S)
                except asyncio.IncompleteReadError:
                    break
                except TimeoutError:
                    log.info("camera.stream_stalled")
                    break
                yield np.frombuffer(raw, np.uint8).reshape(FRAME_H, FRAME_W, 3)
        finally:
            try:
                if proc.returncode is None:
                    with contextlib.suppress(ProcessLookupError):
                        proc.kill()
                await proc.wait()
                # ffmpeg is gone, so the drain sees the end of the pipe; the timeout and the
                # cancel are for a pipe some child of it still holds open.
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(asyncio.shield(drain), 2)
            finally:
                drain.cancel()
                await asyncio.gather(drain, return_exceptions=True)
            err = b"".join(tail)
            if err:
                # go2rtc's RTSP URL carries camaudio.token: redact before cutting.
                log.info("camera.stream_ended", err=_USERINFO.sub(b"://***@", err)[-300:])


async def _drain(stream: asyncio.StreamReader, tail: deque[bytes]) -> None:
    while True:
        try:
            line = await stream.readline()
        except ValueError:
            # A line past the reader's limit: readline dropped it and the next one follows.
            continue
        if not line:
            return
        tail.append(line)


def jpeg(rgb: np.ndarray) -> bytes:
    out = io.BytesIO()
    Image.fromarray(rgb).save(out, format="JPEG", quality=JPEG_QUALITY)
    return out.getvalue()


VideoUrl = Callable[[CameraConfig, bool], Awaitable[str]]
Cameras = Callable[[SessionContext], Awaitable[list[CameraConfig]]]


@dataclass
class _Watched:
    camera: CameraConfig
    diff: FrameDiff
    task: asyncio.Task[None] | None = None
    last_trigger: float = field(default=-1e9)
    pending: set[asyncio.Task[object]] = field(default_factory=set)
    # The camera's package rule is on: its quiet frames are kept as "before" stills.
    packages: bool = False


class MotionWatcher:
    """Reads every camera that could alert and runs the pipeline on what moved."""

    def __init__(
        self,
        *,
        pipeline: MotionPipeline,
        settings: MotionSettingsStore,
        zones: ZoneStore,
        views: CameraViewStore,
        cameras: Cameras,
        video_url: VideoUrl,
        ctx: SessionContext,
        source: FrameSource | None = None,
        clock: Callable[[], float] | None = None,
        sleep: Callable[[float], Awaitable[object]] = asyncio.sleep,
        packages: PackageWatch | None = None,
    ) -> None:
        self._packages = packages
        self._pipeline = pipeline
        self._settings = settings
        self._zones = zones
        self._views = views
        self._cameras = cameras
        self._video_url = video_url
        self._ctx = ctx
        self._source = source or FfmpegFrames()
        self._clock = clock or asyncio.get_running_loop().time
        self._sleep = sleep
        self._watched: dict[str, _Watched] = {}

    @property
    def watching(self) -> list[str]:
        return sorted(self._watched)

    async def refresh(self) -> None:
        """Start reading the cameras that could alert, with their current sensitivity and
        mask, and stop reading the rest."""
        want: dict[str, tuple[CameraConfig, int, np.ndarray | None, bool]] = {}
        for camera in await self._cameras(self._ctx):
            try:
                armed = await self._armed(camera)
            except Exception:  # noqa: BLE001 — one camera must not stop the others
                log.warning("camera.watch_refresh_failed", camera_id=camera.id, exc_info=True)
                armed = None
            if armed is not None:
                want[camera.id] = (camera, *armed)
        for camera_id in [c for c in self._watched if c not in want]:
            await self._stop(camera_id)
        for camera_id, (camera, sensitivity, mask, packages) in want.items():
            watched = self._watched.get(camera_id)
            if watched is not None and watched.camera != camera:
                await self._stop(camera_id)
                watched = None
            if watched is None:
                watched = _Watched(camera, FrameDiff(sensitivity, mask))
                self._watched[camera_id] = watched
                watched.task = asyncio.create_task(self._read(watched))
            else:
                watched.diff.sensitivity = sensitivity
                watched.diff.mask = mask
            watched.packages = packages

    async def _armed(self, camera: CameraConfig) -> tuple[int, np.ndarray | None, bool] | None:
        settings = await self._settings.get(self._ctx, camera.id)
        if not settings.enabled:
            return None
        watch = next((v for v in await self._views.list(self._ctx, camera.id) if v.is_watch), None)
        if watch is None:
            return None
        zones = [z.as_zone() for z in await self._zones.list(self._ctx, camera.id, watch.id)]
        # A package rule watches the door with no zone to alert on (its door area may be
        # the whole picture), so it alone arms the read; so does following (W3h).
        follows = settings.follow.enabled and self._pipeline.follow is not None
        if (
            not any(z.kind == "watch" for z in zones)
            and not settings.packages.enabled
            and not follows
        ):
            return None
        masks = [
            z.points
            for z in zones
            if z.kind == "ignore" and isinstance(z.rule, IgnoreRule) and z.rule.classes is None
        ]
        return settings.sensitivity, mask_of(masks), settings.packages.enabled

    async def _stop(self, camera_id: str) -> None:
        watched = self._watched.pop(camera_id, None)
        if watched is None:
            return
        tasks = [t for t in (watched.task, *watched.pending) if t is not None]
        for task in tasks:
            task.cancel()
        # gather collects the tasks' own CancelledErrors as results, but raises if the caller
        # itself is cancelled meanwhile, so a shutdown that cancels refresh() still stops.
        await asyncio.gather(*tasks, return_exceptions=True)

    async def stop(self) -> None:
        for camera_id in list(self._watched):
            await self._stop(camera_id)

    async def _read(self, watched: _Watched) -> None:
        fails = 0
        again = False
        while True:
            got = 0
            try:
                url = await self._video_url(watched.camera, again)
                # Closed on cancel too, so the ffmpeg under it is stopped with the read.
                async with contextlib.aclosing(self._source.frames(url)) as frames:
                    async for rgb in frames:
                        got += 1
                        self.frame(watched, rgb)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — retried below
                log.info("camera.stream_failed", camera_id=watched.camera.id, error=str(exc))
            watched.diff.reset()
            # A stream that gave frames ended for its own reasons; one that gave none may be
            # one go2rtc forgot, so it is put again next time.
            fails = 0 if got else fails + 1
            again = got == 0
            # RETRY_S after a stream that ran and after the first that did not, then doubling.
            await self._sleep(min(RETRY_S * 2 ** min(max(fails - 1, 0), 16), RETRY_MAX_S))

    def frame(self, watched: _Watched, rgb: np.ndarray) -> None:
        """One frame through the differencer, and a pipeline run if it moved and the camera
        is due one. The run is its own task, so frames keep being read meanwhile."""
        follow = self._pipeline.follow
        camera_id = watched.camera.id
        if follow is not None and (follow.following(camera_id) or follow.settling(camera_id)):
            # The camera is turning to follow someone (W3h): its own movement is not
            # motion, no zone of the watch view applies, and no calm frame is kept, so the
            # background starts over once it is home and still.
            follow.offer(camera_id, lambda: jpeg(rgb))
            watched.diff.reset()
            return
        regions = watched.diff.regions(to_gray(rgb))
        if not regions:
            if watched.packages and watched.diff.settled and self._packages is not None:
                # A quiet frame: the "before" a package check compares with (W3g).
                self._packages.calm(watched.camera.id, lambda: jpeg(rgb))
            return
        now = self._clock()
        camera = watched.camera
        if now - watched.last_trigger < TRIGGER_EVERY_S or self._pipeline.busy(camera.id):
            return
        watched.last_trigger = now
        task: asyncio.Task[object] = asyncio.create_task(
            self._pipeline.trigger(
                self._ctx, camera, source="stream", frame=jpeg(rgb), regions=regions
            )
        )
        watched.pending.add(task)
        task.add_done_callback(lambda t: self._done(watched, t))

    @staticmethod
    def _done(watched: _Watched, task: asyncio.Task[object]) -> None:
        watched.pending.discard(task)
        if not task.cancelled() and task.exception() is not None:
            log.warning(
                "camera.stream_trigger_failed",
                camera_id=watched.camera.id,
                error=repr(task.exception()),
            )


async def run_watch_loop(watcher: MotionWatcher, *, every_s: float = REFRESH_S) -> None:
    try:
        while True:
            try:
                await watcher.refresh()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 — a failed pass is retried on the next one
                log.warning("camera.watch_pass_failed", exc_info=True)
            await asyncio.sleep(every_s)
    finally:
        await watcher.stop()
