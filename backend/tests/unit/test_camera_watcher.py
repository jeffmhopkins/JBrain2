"""The stream watcher (jbrain.cameras.watcher) with scripted frames: which cameras it reads,
the mask and sensitivity it gives each, a pipeline run only when something moved and only so
often, the read retried (and the stream put again) when it gives nothing, and every read
stopped with the watcher."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncGenerator
from datetime import timedelta

import numpy as np

from jbrain.cameras.config import CameraConfig
from jbrain.cameras.framediff import WARMUP, FrameDiff
from jbrain.cameras.motion_rules import DetectionSettings, IgnoreRule, PackageRule, WatchRule
from jbrain.cameras.watcher import (
    FRAME_H,
    FRAME_W,
    RETRY_S,
    TRIGGER_EVERY_S,
    MotionWatcher,
    _Watched,
    jpeg,
    run_watch_loop,
)
from tests.unit.fake_motion import FakeDetector
from tests.unit.test_motion_pipeline import CTX, NOW, Rig, _person


def still() -> np.ndarray:
    return np.full((FRAME_H, FRAME_W, 3), 100, np.uint8)


def moved(x: int = 300) -> np.ndarray:
    frame = still()
    frame[200:350, x : x + 60] = 230
    return frame


class Script:
    """Frames by script, per open: each `frames` call plays the next list."""

    def __init__(self, *plays: list[np.ndarray]) -> None:
        self.plays = list(plays)
        self.urls: list[str] = []
        self.closed = 0
        self.gate = asyncio.Event()
        self.gate.set()

    async def frames(self, url: str) -> AsyncGenerator[np.ndarray, None]:
        self.urls.append(url)
        play = self.plays.pop(0) if self.plays else []
        try:
            for frame in play:
                await self.gate.wait()
                yield frame
            await asyncio.Event().wait() if not self.plays and play else None
        finally:
            self.closed += 1


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


def _watcher(rig: Rig, source: Script, clock: Clock | None = None) -> tuple[MotionWatcher, list]:
    asked: list[tuple[str, bool]] = []
    slept: list[float] = []

    async def video_url(camera: CameraConfig, again: bool) -> str:
        asked.append((camera.id, again))
        return f"rtsp://relay/{camera.id}_sub"

    async def sleep(s: float) -> None:
        slept.append(s)
        await asyncio.sleep(0)

    async def cameras(_ctx: object) -> list[CameraConfig]:
        return rig.cameras

    watcher = MotionWatcher(
        pipeline=rig.pipeline,
        settings=rig.settings,
        zones=rig.zones,
        views=rig.views,
        cameras=cameras,
        video_url=video_url,
        ctx=CTX,
        source=source,
        clock=clock or Clock(),
        sleep=sleep,
    )
    return watcher, [asked, slept]


async def _settle(rounds: int = 30) -> None:
    for _ in range(rounds):
        await asyncio.sleep(0)


async def test_only_a_camera_that_could_alert_is_read() -> None:
    rig = Rig()
    watcher, _ = _watcher(rig, Script())
    await watcher.refresh()
    assert watcher.watching == []  # detection off
    await rig.settings.put(CTX, "porch", DetectionSettings(enabled=True))
    await watcher.refresh()
    assert watcher.watching == []  # no watch view
    view = await rig.views.create(CTX, "porch", "Gate", 50, 50, watch=True)
    await watcher.refresh()
    assert watcher.watching == []  # no watch zone
    await rig.zones.create(
        CTX, "porch", view.id, "Sky", "ignore", [[0, 0], [100, 0], [100, 40], [0, 40]], IgnoreRule()
    )
    await watcher.refresh()
    assert watcher.watching == []  # an ignore zone alone alerts on nothing
    # A package rule watches the door with no watch zone (its door area the whole picture).
    await rig.settings.put(
        CTX, "porch", DetectionSettings(enabled=True, packages=PackageRule(enabled=True))
    )
    await watcher.refresh()
    assert watcher.watching == ["porch"] and watcher._watched["porch"].packages
    await rig.settings.put(CTX, "porch", DetectionSettings(enabled=True))
    await watcher.refresh()
    assert watcher.watching == []
    await rig.zones.create(
        CTX,
        "porch",
        view.id,
        "Path",
        "watch",
        [[0, 50], [100, 50], [100, 100], [0, 100]],
        WatchRule(),
    )
    await watcher.refresh()
    assert watcher.watching == ["porch"]
    watched = watcher._watched["porch"]
    assert watched.diff.mask is not None and watched.diff.mask[:20].all()
    await rig.settings.put(CTX, "porch", DetectionSettings(enabled=True, sensitivity=90))
    await watcher.refresh()
    assert watcher._watched["porch"] is watched and watched.diff.sensitivity == 90
    await rig.settings.put(CTX, "porch", DetectionSettings(enabled=False))
    await watcher.refresh()
    assert watcher.watching == []
    await watcher.stop()


async def test_a_changed_camera_is_read_again_and_a_removed_one_stops() -> None:
    rig = Rig()
    await rig.arm()
    source = Script([still()], [still()])
    watcher, (asked, _) = _watcher(rig, source)
    await watcher.refresh()
    await _settle()
    first = watcher._watched["porch"]
    rig.cameras = [CameraConfig("porch", "Porch", "192.168.1.41", "root", "hunter2")]
    await watcher.refresh()
    await _settle()
    assert watcher._watched["porch"] is not first and first.task is not None
    assert first.task.done()
    rig.cameras = []
    await watcher.refresh()
    assert watcher.watching == [] and source.closed >= 1
    assert asked[0] == ("porch", False)


async def test_motion_runs_the_pipeline_only_so_often() -> None:
    rig = Rig(FakeDetector([_person()]))
    await rig.arm(rule=WatchRule(classes=["person"]))
    clock = Clock()
    held = Script([still()])
    held.gate.clear()  # the reader waits, so only the frames below reach the differencer
    watcher, _ = _watcher(rig, held, clock)
    await watcher.refresh()
    watched = watcher._watched["porch"]
    for _ in range(WARMUP + 1):
        watcher.frame(watched, still())
    assert watched.pending == set()
    watcher.frame(watched, moved())
    assert len(watched.pending) == 1
    await asyncio.gather(*watched.pending)
    assert [e.source for e in rig.events.rows] == ["stream"]
    assert rig.events.rows[0].outcome == "wake"
    # Moving still, but too soon for another run.
    clock.t += TRIGGER_EVERY_S / 2
    watcher.frame(watched, moved(200))
    assert watched.pending == set()
    clock.t += TRIGGER_EVERY_S
    rig.pipeline._busy.add("porch")
    watcher.frame(watched, moved(100))
    assert watched.pending == set()
    rig.pipeline._busy.clear()
    rig.now = NOW + timedelta(seconds=400)
    watcher.frame(watched, moved(400))
    await asyncio.gather(*watched.pending)
    assert len(rig.events.rows) == 2
    await watcher.stop()


async def test_a_failing_run_is_logged_not_raised() -> None:
    rig = Rig()
    await rig.arm()
    held = Script([still()])
    held.gate.clear()
    watcher, _ = _watcher(rig, held)
    await watcher.refresh()
    watched = watcher._watched["porch"]

    async def boom(*_a: object, **_k: object) -> None:
        raise RuntimeError("db down")

    rig.pipeline.trigger = boom  # type: ignore[method-assign]
    for _ in range(WARMUP + 1):
        watcher.frame(watched, still())
    watcher.frame(watched, moved())
    await _settle()
    assert watched.pending == set()
    await watcher.stop()


async def test_a_stream_that_gives_nothing_is_put_again_and_backs_off() -> None:
    rig = Rig()
    await rig.arm()
    source = Script([], [], [still(), still()])
    watcher, (asked, slept) = _watcher(rig, source)
    await watcher.refresh()
    await _settle(60)
    assert asked[:3] == [("porch", False), ("porch", True), ("porch", True)]
    assert slept[:2] == [RETRY_S, RETRY_S * 2]
    await watcher.stop()
    assert watcher.watching == []


async def test_a_url_that_fails_is_retried() -> None:
    rig = Rig()
    await rig.arm()
    calls = 0

    async def video_url(_camera: CameraConfig, _again: bool) -> str:
        nonlocal calls
        calls += 1
        raise RuntimeError("relay down")

    watcher, _ = _watcher(rig, Script())
    watcher._video_url = video_url
    await watcher.refresh()
    await _settle()
    assert calls >= 2
    await watcher.stop()


async def test_the_loop_refreshes_and_stops_every_read() -> None:
    rig = Rig()
    await rig.arm()
    source = Script([still()] * 3)
    source.gate.clear()
    watcher, _ = _watcher(rig, source)
    task = asyncio.create_task(run_watch_loop(watcher, every_s=0.01))
    for _ in range(50):
        await asyncio.sleep(0.01)
        if watcher.watching:
            break
    assert watcher.watching == ["porch"]
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
    assert watcher.watching == [] and source.closed == 1


async def test_stopping_does_not_swallow_the_callers_own_cancel() -> None:
    rig = Rig()
    await rig.arm()
    watcher, _ = _watcher(rig, Script())
    release = asyncio.Event()

    async def slow_to_stop() -> None:
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            await release.wait()

    stubborn = asyncio.create_task(slow_to_stop())
    watcher._watched["porch"] = _Watched(rig.cameras[0], FrameDiff(), task=stubborn)
    stopper = asyncio.create_task(watcher._stop("porch"))
    await _settle()
    stopper.cancel()
    await _settle()
    release.set()
    await _settle()
    assert stopper.cancelled()
    assert stubborn.done()


def test_a_frame_encodes_as_a_jpeg() -> None:
    assert jpeg(still())[:2] == b"\xff\xd8"


class Calm:
    def __init__(self) -> None:
        self.kept: list[tuple[str, bytes]] = []

    def calm(self, camera_id: str, encode: object) -> None:
        self.kept.append((camera_id, encode()))  # type: ignore[operator]


async def test_quiet_frames_feed_the_package_check_only_when_its_rule_is_on() -> None:
    from jbrain.cameras.motion_rules import PackageRule

    rig = Rig()
    await rig.arm()
    held = Script([still()])
    held.gate.clear()
    watcher, _ = _watcher(rig, held)
    calm = Calm()
    watcher._packages = calm  # type: ignore[assignment]
    await watcher.refresh()
    watched = watcher._watched["porch"]
    for _ in range(WARMUP + 2):
        watcher.frame(watched, still())
    assert calm.kept == []  # The rule is off.
    await rig.settings.put(
        CTX, "porch", DetectionSettings(enabled=True, packages=PackageRule(enabled=True))
    )
    await watcher.refresh()
    watched.diff.reset()
    for _ in range(WARMUP):
        watcher.frame(watched, still())
    assert calm.kept == []  # Still learning the scene: not yet a settled frame.
    watcher.frame(watched, still())
    assert [c for c, _ in calm.kept] == ["porch"] and calm.kept[0][1].startswith(b"\xff\xd8")
    watcher.frame(watched, moved())
    assert len(calm.kept) == 1  # A frame that moved is no "before".
    await asyncio.gather(*watched.pending)
    await watcher.stop()
