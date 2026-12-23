"""The ear (jbrain.cameras.ear) on a scripted microphone and a fake tagger, over the real
motion pipeline: which cameras it listens to (listen on, a watch zone naming a sound), a quiet
window never sent to the tagger, a knock running the pipeline as `sound` with the still, the
pause while the camera speaks or talks, the trigger limit, and every read stopped with it."""

from __future__ import annotations

import asyncio
import math
from collections.abc import AsyncGenerator

import numpy as np
import pytest
from pydantic import ValidationError

from jbrain.audio.tagger import Tag, TaggerUnavailable
from jbrain.cameras.config import CameraConfig
from jbrain.cameras.ear import TRIGGER_EVERY_S, WINDOW_S, Ear, _Heard, heard_of, run_ear_loop
from jbrain.cameras.motion_rules import DetectionSettings, IgnoreRule, WatchRule
from tests.unit.test_motion_pipeline import CTX, PORCH, Rig

CHUNK = 3200
KNOCK = frozenset({"knock"})


def _tone(seconds: float, dbfs: float = -20) -> bytes:
    t = np.arange(int(seconds * 16000)) / 16000
    amp = 32767 * 10 ** (dbfs / 20) * math.sqrt(2)
    return (amp * np.sin(2 * np.pi * 440 * t)).astype("<i2").tobytes()


def _quiet(seconds: float) -> bytes:
    return b"\x00\x00" * int(seconds * 16000)


class Mic:
    def __init__(self, audio: bytes = b"") -> None:
        self.audio = audio
        self.opened: list[str] = []
        self.closed = 0
        self.talking = False

    async def hear(self, camera: CameraConfig, seconds: float) -> AsyncGenerator[bytes, None]:
        self.opened.append(camera.id)
        try:
            for at in range(0, len(self.audio), CHUNK):
                yield self.audio[at : at + CHUNK]
            await asyncio.Event().wait()
        finally:
            self.closed += 1

    def speaking(self, camera_id: str) -> bool:
        return self.talking


class Tagger:
    def __init__(self, tags: list[Tag] | None = None, fail: bool = False) -> None:
        self.tags = tags if tags is not None else [Tag("Knock", 0.4), Tag("Speech", 0.1)]
        self.fail = fail
        self.asked = 0

    async def tag(self, wav: bytes) -> list[Tag]:
        self.asked += 1
        if self.fail:
            raise TaggerUnavailable("down")
        return self.tags


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


def _ear(rig: Rig, mic: Mic, tagger: Tagger, *, talking: bool = False) -> tuple[Ear, Clock]:
    clock = Clock()

    async def cameras(_ctx: object) -> list[CameraConfig]:
        return rig.cameras

    async def sleep(_s: float) -> None:
        await asyncio.Event().wait()

    ear = Ear(
        pipeline=rig.pipeline,
        microphone=mic,
        tagger=tagger,
        settings=rig.settings,
        zones=rig.zones,
        views=rig.views,
        cameras=cameras,
        ctx=CTX,
        talking=lambda _cid: talking,
        clock=clock,
        sleep=sleep,
    )
    return ear, clock


async def _arm(rig: Rig, *, listen: bool = True, classes: list | None = None) -> None:
    await rig.arm(rule=WatchRule(classes=classes or ["person", "knock"]), listen=listen)


def test_the_tags_become_one_detection_per_door_sound() -> None:
    tags = [Tag("Ding-dong", 0.5), Tag("Doorbell", 0.3), Tag("Speech", 0.2), Tag("Dog", 0.9)]
    found = heard_of(tags)
    # Speech under its floor (0.3) and a dog (no zone class) are not door sounds here.
    assert [(d.cls, d.confidence, d.box) for d in found] == [("doorbell", 0.5, None)]


async def test_only_cameras_whose_zones_listen_are_heard() -> None:
    rig = Rig()
    ear, _ = _ear(rig, Mic(), Tagger())
    await _arm(rig, listen=False)
    await ear.refresh()
    assert ear.listening == []
    rig2 = Rig()
    ear2, _ = _ear(rig2, Mic(), Tagger())
    await _arm(rig2, classes=["person"])
    await ear2.refresh()
    assert ear2.listening == []
    rig3 = Rig()
    mic = Mic()
    ear3, _ = _ear(rig3, mic, Tagger())
    await _arm(rig3)
    await ear3.refresh()
    assert ear3.listening == ["porch"]
    await asyncio.sleep(0)
    await rig3.settings.put(CTX, "porch", DetectionSettings(enabled=True, listen=False))
    await ear3.refresh()
    assert ear3.listening == [] and mic.closed == 1


async def test_a_knock_runs_the_pipeline_as_sound_with_only_the_still_kept() -> None:
    rig = Rig()
    await _arm(rig)
    tagger = Tagger()
    ear, clock = _ear(rig, Mic(), tagger)
    heard = _Heard(PORCH, KNOCK)
    await ear.window(heard, _tone(WINDOW_S))
    await asyncio.gather(*heard.pending)
    [event] = rig.events.rows
    assert event.source == "sound" and tuple(event.classes) == ("knock",)
    # What reaches the record: the label and score, and the camera's still (a JPEG, not
    # the audio).
    assert event.outcome == "wake" and event.confidence == 0.4
    assert len(rig.kept) == 1 and rig.kept[0][:2] == b"\xff\xd8"
    # Within the trigger limit, another knock isn't even tagged.
    clock.t += TRIGGER_EVERY_S / 2
    await ear.window(heard, _tone(WINDOW_S))
    assert tagger.asked == 1


async def test_quiet_and_busy_windows_are_never_tagged() -> None:
    rig = Rig()
    await _arm(rig)
    tagger = Tagger()
    mic = Mic()
    ear, _ = _ear(rig, mic, tagger)
    heard = _Heard(PORCH, KNOCK)
    await ear.window(heard, _quiet(WINDOW_S))
    mic.talking = True
    await ear.window(heard, _tone(WINDOW_S))
    assert tagger.asked == 0
    talking, _ = _ear(rig, Mic(), tagger, talking=True)
    await talking.window(_Heard(PORCH, KNOCK), _tone(WINDOW_S))
    assert tagger.asked == 0 and rig.events.rows == []


async def test_a_failed_tagger_or_no_door_sound_runs_nothing() -> None:
    rig = Rig()
    await _arm(rig)
    for tagger in (Tagger(fail=True), Tagger(tags=[Tag("Vehicle", 0.9)])):
        ear, _ = _ear(rig, Mic(), tagger)
        heard = _Heard(PORCH, KNOCK)
        await ear.window(heard, _tone(WINDOW_S))
        assert tagger.asked == 1 and not heard.pending
    assert rig.events.rows == []


async def test_a_sound_no_zone_names_runs_nothing() -> None:
    rig = Rig()
    await _arm(rig)  # the zone names a knock, not speech
    ear, _ = _ear(rig, Mic(), Tagger(tags=[Tag("Speech", 0.9)]))
    heard = _Heard(PORCH, KNOCK)
    await ear.window(heard, _tone(WINDOW_S))
    assert not heard.pending and rig.events.rows == []


async def test_the_read_is_cut_into_windows_tagged_beside_it_and_stopped_with_the_loop() -> None:
    rig = Rig()
    await _arm(rig)

    class Slow(Tagger):
        def __init__(self) -> None:
            super().__init__(tags=[])
            self.go = asyncio.Event()

        async def tag(self, wav: bytes) -> list[Tag]:
            self.asked += 1
            await self.go.wait()
            return []

    tagger = Slow()
    mic = Mic(_tone(WINDOW_S * 3.5))
    ear, _ = _ear(rig, mic, tagger)
    loop = asyncio.create_task(run_ear_loop(ear, every_s=3600))
    for _ in range(100):
        if tagger.asked:
            break
        await asyncio.sleep(0.01)
    await asyncio.sleep(0.05)
    # The read went on past the first window while the tagger sat on it; the windows that
    # came meanwhile were dropped, not queued.
    assert tagger.asked == 1 and mic.opened == ["porch"]
    tagger.go.set()
    loop.cancel()
    await asyncio.gather(loop, return_exceptions=True)
    assert ear.listening == [] and mic.closed == 1


def test_an_ignore_zone_cannot_name_a_sound() -> None:
    with pytest.raises(ValidationError):
        IgnoreRule(classes=["knock"])  # type: ignore[list-item]
    assert IgnoreRule(classes=["vehicle"]).classes == ["vehicle"]
