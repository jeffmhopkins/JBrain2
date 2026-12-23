"""The motion pipeline against a fake Thingino camera and fake stores: the gate before any
still, the still kept, the detector (or plain motion without one), the event recorded, a
direct alert to the phone, a wake left pending, a trigger that overlaps one running, the
frame-difference path with its motion mask, and the way back to the watch view."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from jbrain.cameras.activity import ActivityEntry
from jbrain.cameras.config import CameraConfig
from jbrain.cameras.detect import DetectorUnavailable
from jbrain.cameras.motion import (
    STREAM_DROP_EVERY_S,
    MotionPipeline,
    local_midnight,
    run_return_loop,
    zone_of,
)
from jbrain.cameras.motion_rules import Box, Detection, DetectionSettings, IgnoreRule, WatchRule
from jbrain.cameras.thingino import ThinginoCamera
from jbrain.db.session import SessionContext
from jbrain.notify import Notification
from tests.unit.fake_cameras import FakeActivity, FakeViews
from tests.unit.fake_motion import (
    FakeDetector,
    FakeEvents,
    FakeMotionFinder,
    FakeMotionSettings,
    FakeZones,
)
from tests.unit.fake_thingino import STEPS_PAN, FakeThingino, jpeg

CTX = SessionContext(principal_id="owner", principal_kind="owner")
NOW = datetime(2026, 12, 22, 19, 41, tzinfo=UTC)
PORCH = CameraConfig("porch", "Porch", "192.168.1.40", "root", "hunter2")
GROUND = [[0, 50], [100, 50], [100, 100], [0, 100]]
SKY = [[0, 0], [100, 0], [100, 40], [0, 40]]


async def _no_sleep(_s: float) -> None:
    return None


class Bus:
    def __init__(self) -> None:
        self.notes: list[Notification] = []
        self.subscriber_count = 1

    def publish(self, note: Notification) -> None:
        self.notes.append(note)


class Rig:
    def __init__(self, detector: FakeDetector | None = None) -> None:
        self.now = NOW
        self.fake = FakeThingino()
        self.views = FakeViews()
        self.activity = FakeActivity()
        self.activity.clock = lambda: self.now
        self.settings = FakeMotionSettings()
        self.zones = FakeZones()
        self.events = FakeEvents(clock=lambda: self.now)
        self.kept: list[bytes] = []
        self.bus = Bus()
        self.woken = 0
        self.cameras = [PORCH]
        self.keep_fails = False

        async def keep(_ctx: SessionContext, _camera: CameraConfig, frame: bytes) -> str | None:
            if self.keep_fails:
                raise RuntimeError("disk full")
            self.kept.append(frame)
            return f"img-{len(self.kept)}"

        async def cameras(_ctx: SessionContext) -> list[CameraConfig]:
            return self.cameras

        async def tz(_ctx: SessionContext) -> str | None:
            return "America/New_York"

        def poke() -> None:
            self.woken += 1

        self.pipeline = MotionPipeline(
            settings=self.settings,
            zones=self.zones,
            events=self.events,
            views=self.views,
            activity=self.activity,
            cameras=cameras,
            camera_factory=lambda c: ThinginoCamera(
                c.host, c.user, c.password, transport=self.fake.transport(), sleep=_no_sleep
            ),
            keep_still=keep,
            detector=detector,
            notify=self.bus,  # type: ignore[arg-type]
            timezone=tz,
            clock=lambda: self.now,
            on_wake=poke,
        )

    async def arm(self, *, rule: WatchRule | None = None, **settings: Any) -> str:
        """Porch on, a watch view where it points, a ground zone and a sky ignore zone."""
        await self.settings.put(CTX, "porch", DetectionSettings(enabled=True, **settings))
        view = await self.views.create(CTX, "porch", "Gate", 50, 50, watch=True)
        await self.zones.create(
            CTX, "porch", view.id, "Path", "watch", GROUND, rule or WatchRule(classes=["motion"])
        )
        await self.zones.create(CTX, "porch", view.id, "Sky", "ignore", SKY, IgnoreRule())
        return view.id


def _person(y: float = 60) -> Detection:
    return Detection("person", 0.9, Box(40, y, 10, 20))


async def test_a_camera_switched_off_keeps_nothing() -> None:
    rig = Rig()
    result = await rig.pipeline.trigger(CTX, PORCH, source="webhook")
    assert result is not None and result.verdict.reason == "disabled" and result.event is None
    assert rig.events.rows == [] and rig.fake.requests == []


async def test_the_gate_drops_without_a_still() -> None:
    rig = Rig()
    await rig.settings.put(CTX, "porch", DetectionSettings(enabled=True))
    result = await rig.pipeline.trigger(CTX, PORCH, source="webhook")
    assert result is not None and result.event is not None
    assert (result.event.outcome, result.event.reason) == ("dropped", "no_watch_view")
    await rig.views.create(CTX, "porch", "Gate", 50, 50, watch=True)
    rig.fake.x = STEPS_PAN  # aimed away
    result = await rig.pipeline.trigger(CTX, PORCH, source="webhook")
    assert result is not None and result.event is not None
    assert result.event.reason == "off_watch_view" and result.event.image_id is None
    assert rig.kept == [] and not any(r.url.path.endswith("dl0.jpg") for r in rig.fake.requests)


async def test_no_watch_zone_takes_and_keeps_no_still() -> None:
    rig = Rig()
    await rig.settings.put(CTX, "porch", DetectionSettings(enabled=True))
    view = await rig.views.create(CTX, "porch", "Gate", 50, 50, watch=True)
    await rig.zones.create(CTX, "porch", view.id, "Sky", "ignore", SKY, IgnoreRule())
    for frame in (None, jpeg()):
        result = await rig.pipeline.trigger(CTX, PORCH, source="webhook", frame=frame)
        assert result is not None and result.event is not None
        assert (result.event.reason, result.event.image_id) == ("no_zones", None)
    assert rig.kept == [] and not any(r.url.path.endswith("dl0.jpg") for r in rig.fake.requests)


async def test_a_camera_just_moved_is_still_swinging() -> None:
    rig = Rig()
    await rig.arm()
    await rig.activity.record(
        CTX, ActivityEntry(camera_id="porch", camera_name="Porch", kind="move", actor="jerv")
    )
    rig.now = NOW + timedelta(seconds=3)
    result = await rig.pipeline.trigger(CTX, PORCH, source="webhook")
    assert result is not None and result.verdict.reason == "camera_moving"
    rig.now = NOW + timedelta(seconds=30)
    result = await rig.pipeline.trigger(CTX, PORCH, source="webhook")
    assert result is not None and result.verdict.outcome == "wake"


async def test_an_unreachable_camera_is_a_dropped_event() -> None:
    rig = Rig()
    await rig.arm()
    rig.fake.password = "changed"
    result = await rig.pipeline.trigger(CTX, PORCH, source="webhook")
    assert result is not None and result.verdict.reason == "unreachable"
    assert rig.events.rows[0].reason == "unreachable"


async def test_without_a_detector_the_alarm_is_plain_motion_and_wakes_jerv() -> None:
    rig = Rig()
    await rig.arm()
    result = await rig.pipeline.trigger(CTX, PORCH, source="webhook")
    assert result is not None and result.event is not None
    event = result.event
    assert (event.outcome, event.zone_name, event.classes) == ("wake", "Path", ("motion",))
    assert event.alert_state == "pending" and event.image_id == "img-1" and rig.woken == 1
    # The box took its own still.
    assert rig.kept == [jpeg()]
    assert rig.bus.notes == []


async def test_a_still_sent_with_the_alarm_is_used() -> None:
    rig = Rig()
    await rig.arm()
    await rig.pipeline.trigger(CTX, PORCH, source="webhook", frame=b"\xff\xd8sent")
    assert rig.kept == [b"\xff\xd8sent"]


async def test_a_zone_that_tells_straight_away_notifies_the_phone() -> None:
    rig = Rig(FakeDetector([_person()]))
    await rig.arm(rule=WatchRule(classes=["person"], action="notify"))
    result = await rig.pipeline.trigger(CTX, PORCH, source="webhook")
    assert result is not None and result.event is not None
    assert result.event.outcome == "notify" and result.event.alert_state == "sent"
    (note,) = rig.bus.notes
    assert (note.kind, note.title, note.body, note.ref) == (
        "camera_motion",
        "Porch",
        "Person at Path",
        result.event.id,
    )
    assert result.event.box == {"x": 40, "y": 60, "w": 10, "h": 20}
    assert rig.woken == 0


async def test_repeat_and_cap_read_the_events_already_recorded() -> None:
    rig = Rig(FakeDetector([_person()]))
    await rig.arm(rule=WatchRule(classes=["person"]), daily_wake_cap=1, repeat_s=60)
    first = await rig.pipeline.trigger(CTX, PORCH, source="webhook")
    assert first is not None and first.verdict.outcome == "wake"
    rig.now = NOW + timedelta(seconds=30)
    again = await rig.pipeline.trigger(CTX, PORCH, source="webhook")
    assert again is not None and again.verdict.reason == "repeat"
    rig.now = NOW + timedelta(seconds=90)
    capped = await rig.pipeline.trigger(CTX, PORCH, source="webhook")
    assert capped is not None and capped.verdict.reason == "daily_cap"


async def test_dropped_stills_are_kept_only_when_asked() -> None:
    rig = Rig(FakeDetector([Detection("person", 0.9, Box(40, 10, 10, 20))]))
    await rig.arm(rule=WatchRule(classes=["person"]), keep_dropped_stills=False)
    result = await rig.pipeline.trigger(CTX, PORCH, source="webhook")
    assert result is not None and result.verdict.reason == "ignore_zone"
    assert result.event is not None and result.event.image_id is None and rig.kept == []


async def test_a_still_that_will_not_keep_leaves_the_event() -> None:
    rig = Rig()
    await rig.arm()
    rig.keep_fails = True
    result = await rig.pipeline.trigger(CTX, PORCH, source="webhook")
    assert result is not None and result.event is not None
    assert result.event.outcome == "wake" and result.event.image_id is None


async def test_a_trigger_while_one_runs_is_coalesced() -> None:
    rig = Rig()
    await rig.arm()
    rig.pipeline._busy.add("porch")
    assert await rig.pipeline.trigger(CTX, PORCH, source="webhook") is None
    rig.pipeline._busy.clear()
    assert await rig.pipeline.trigger(CTX, PORCH, source="webhook") is not None
    assert "porch" not in rig.pipeline._busy


async def test_the_stream_path_masks_motion_before_the_detector() -> None:
    detector = FakeDetector([_person()])
    rig = Rig(detector)
    await rig.arm(rule=WatchRule(classes=["person"]))
    finder = FakeMotionFinder([[Box(40, 10, 10, 10)], [Box(40, 60, 10, 10)]])
    sky = finder.regions(None)
    result = await rig.pipeline.trigger(CTX, PORCH, source="stream", frame=jpeg(), regions=sky)
    assert result is not None and result.verdict.reason == "ignore_zone"
    assert detector.calls == []
    ground = finder.regions(None)
    result = await rig.pipeline.trigger(CTX, PORCH, source="stream", frame=jpeg(), regions=ground)
    assert result is not None and result.verdict.outcome == "wake"
    assert detector.calls == [(jpeg(), ground)]
    assert finder.regions(None) == []


async def test_regions_without_a_detector_are_placed_motion() -> None:
    rig = Rig()
    await rig.arm()
    result = await rig.pipeline.trigger(
        CTX, PORCH, source="stream", frame=jpeg(), regions=[Box(40, 60, 10, 10)]
    )
    assert result is not None and result.event is not None
    assert result.event.box == {"x": 40, "y": 60, "w": 10, "h": 10}


async def test_dwell_carries_between_triggers() -> None:
    rig = Rig(FakeDetector([_person()]))
    await rig.arm(rule=WatchRule(classes=["person"], min_dwell_s=5))
    first = await rig.pipeline.trigger(CTX, PORCH, source="webhook")
    assert first is not None and first.verdict.reason == "too_short"
    rig.now = NOW + timedelta(seconds=6)
    later = await rig.pipeline.trigger(CTX, PORCH, source="webhook")
    assert later is not None and later.verdict.outcome == "wake"


async def test_the_camera_goes_back_to_its_watch_view() -> None:
    rig = Rig()
    await rig.arm(return_after_s=120)
    await rig.views.create(CTX, "porch", "Drive", 90, 50)
    rig.fake.x = STEPS_PAN * 9 // 10
    moved = ActivityEntry(
        camera_id="porch", camera_name="Porch", kind="move", actor="jerv", view_name="Drive"
    )
    await rig.activity.record(CTX, moved)
    rig.now = NOW + timedelta(seconds=60)
    assert await rig.pipeline.return_to_watch(CTX) == 0
    rig.now = NOW + timedelta(seconds=180)
    assert await rig.pipeline.return_to_watch(CTX) == 1
    back = rig.activity.entries[-1]
    assert (back.actor, back.action, back.view_name, back.to_pan) == (
        "motion",
        "return",
        "Gate",
        50,
    )
    assert rig.fake.x == STEPS_PAN // 2
    # Back at the watch view: nothing more to do.
    rig.now = NOW + timedelta(seconds=600)
    assert await rig.pipeline.return_to_watch(CTX) == 0


async def test_no_return_when_off_never_or_never_moved() -> None:
    rig = Rig()
    assert await rig.pipeline.return_to_watch(CTX) == 0
    await rig.arm(return_after_s=None)
    await rig.activity.record(
        CTX, ActivityEntry(camera_id="porch", camera_name="Porch", kind="move", actor="jerv")
    )
    rig.now = NOW + timedelta(hours=1)
    assert await rig.pipeline.return_to_watch(CTX) == 0
    await rig.settings.put(CTX, "porch", DetectionSettings(enabled=True))
    rig.fake.password = "changed"
    assert await rig.pipeline.return_to_watch(CTX) == 0  # unreachable: not logged as a move
    assert [e.actor for e in rig.activity.entries] == ["jerv"]


async def test_a_failing_camera_does_not_stop_the_others() -> None:
    rig = Rig()

    async def broken(_ctx: SessionContext, _cid: str) -> DetectionSettings:
        raise RuntimeError("db down")

    rig.settings.get = broken  # type: ignore[method-assign]
    assert await rig.pipeline.return_to_watch(CTX) == 0


async def test_the_return_loop_survives_a_bad_tick(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = Rig()
    calls = 0

    async def tick(_ctx: SessionContext) -> int:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("boom")
        raise _Stop

    class _Stop(BaseException):
        pass

    rig.pipeline.return_to_watch = tick  # type: ignore[method-assign]
    with pytest.raises(_Stop):
        await run_return_loop(rig.pipeline, CTX, interval=0)
    assert calls == 2


def test_time_zone_helpers() -> None:
    assert zone_of(None) is UTC and zone_of("Not/AZone") is UTC
    ny = zone_of("America/New_York")
    assert local_midnight(NOW, ny).isoformat() == "2026-12-22T00:00:00-05:00"


class _DownDetector(FakeDetector):
    async def detect(self, frame: bytes, regions: Any = None) -> list[Detection]:
        self.calls.append((frame, regions))
        raise DetectorUnavailable("no sidecar")


async def test_the_detector_switched_off_counts_plain_motion() -> None:
    detector = FakeDetector([_person()])
    rig = Rig(detector)
    await rig.arm(detector=False)
    result = await rig.pipeline.trigger(
        CTX, PORCH, source="stream", frame=jpeg(), regions=[Box(40, 60, 10, 10)]
    )
    assert result is not None and result.verdict.outcome == "wake"
    assert result.verdict.classes == ("motion",) and detector.calls == []


async def test_a_detector_that_cannot_answer_falls_back_to_motion() -> None:
    detector = _DownDetector()
    rig = Rig(detector)
    await rig.arm()
    result = await rig.pipeline.trigger(
        CTX, PORCH, source="stream", frame=jpeg(), regions=[Box(40, 60, 10, 10)]
    )
    assert result is not None and result.verdict.outcome == "wake"
    assert result.verdict.classes == ("motion",) and len(detector.calls) == 1


async def test_with_a_detector_a_motion_zone_still_hears_motion() -> None:
    rig = Rig(FakeDetector([]))
    await rig.arm()  # the Path zone watches "motion"
    result = await rig.pipeline.trigger(
        CTX, PORCH, source="stream", frame=jpeg(), regions=[Box(40, 60, 10, 10)]
    )
    assert result is not None and result.verdict.outcome == "wake"
    rig2 = Rig(FakeDetector([]))
    await rig2.arm(rule=WatchRule(classes=["person"]))
    result = await rig2.pipeline.trigger(
        CTX, PORCH, source="stream", frame=jpeg(), regions=[Box(40, 60, 10, 10)]
    )
    assert result is not None and result.verdict.reason == "nothing_found"


async def test_a_stream_drop_is_recorded_once_per_reason_for_a_while() -> None:
    rig = Rig(FakeDetector([]))
    await rig.arm(rule=WatchRule(classes=["person"]))
    region = [Box(40, 60, 10, 10)]
    first = await rig.pipeline.trigger(CTX, PORCH, source="stream", frame=jpeg(), regions=region)
    assert first is not None and first.event is not None
    rig.now = NOW + timedelta(seconds=10)
    again = await rig.pipeline.trigger(CTX, PORCH, source="stream", frame=jpeg(), regions=region)
    assert again is not None and again.verdict.reason == "nothing_found" and again.event is None
    # The camera's own alarm is always recorded.
    hook = await rig.pipeline.trigger(CTX, PORCH, source="webhook", frame=jpeg())
    assert hook is not None and hook.event is not None
    rig.now = NOW + timedelta(seconds=STREAM_DROP_EVERY_S + 1)
    later = await rig.pipeline.trigger(CTX, PORCH, source="stream", frame=jpeg(), regions=region)
    assert later is not None and later.event is not None
    assert len(rig.events.rows) == 3


async def test_the_pipeline_says_whether_a_camera_is_busy() -> None:
    rig = Rig()
    assert rig.pipeline.detector is None and not rig.pipeline.busy("porch")
    rig.pipeline._busy.add("porch")
    assert rig.pipeline.busy("porch")


async def test_every_verdict_reaches_the_hook_and_a_failing_hook_costs_nothing() -> None:
    rig = Rig(FakeDetector([_person()]))
    seen: list[tuple[str, str, bytes | None]] = []

    def hook(_ctx: SessionContext, camera: CameraConfig, _s: Any, verdict: Any, frame: Any) -> None:
        seen.append((camera.id, verdict.outcome, frame))
        raise RuntimeError("the TV is on fire")

    rig.pipeline._on_hit = hook
    await rig.arm(rule=WatchRule(classes=["person"], action="notify"))
    result = await rig.pipeline.trigger(CTX, PORCH, source="webhook", frame=jpeg())
    assert result is not None and result.event is not None and result.event.outcome == "notify"
    assert seen == [("porch", "notify", jpeg())]


async def test_a_heard_knock_runs_the_zones_with_a_still_and_skips_the_detector() -> None:
    detector = FakeDetector([_person()])
    rig = Rig(detector)
    await rig.arm(rule=WatchRule(classes=["person", "knock"]))
    result = await rig.pipeline.trigger(CTX, PORCH, source="sound", heard=[Detection("knock", 0.3)])
    assert result is not None and result.verdict.outcome == "wake"
    assert result.event is not None and result.event.source == "sound"
    assert tuple(result.event.classes) == ("knock",)
    # The still the camera showed when it was heard, kept with the event for jerv to judge.
    assert result.event.image_id is not None and len(rig.kept) == 1
    assert detector.calls == []


async def test_a_sound_drop_is_recorded_once_per_reason_for_a_while() -> None:
    rig = Rig()
    await rig.arm(rule=WatchRule(classes=["knock"]))
    heard = [Detection("speech", 0.9)]
    first = await rig.pipeline.trigger(CTX, PORCH, source="sound", heard=heard)
    assert first is not None and first.event is not None
    rig.now = NOW + timedelta(seconds=10)
    again = await rig.pipeline.trigger(CTX, PORCH, source="sound", heard=heard)
    assert again is not None and again.event is None


async def test_an_alert_from_an_answering_zone_asks_the_door_agent() -> None:
    asked: list[tuple[str, str, float]] = []
    for answer_door, answer, want in ((True, True, 1), (False, True, 0), (True, False, 0)):
        rig = Rig()
        rig.pipeline._on_answer = lambda _c, cam, ev, s: asked.append((cam.id, ev.id, s))
        await rig.arm(
            rule=WatchRule(classes=["knock"], answer=answer),
            answer_door=answer_door,
            answer_wait_s=15,
        )
        before = len(asked)
        result = await rig.pipeline.trigger(
            CTX, PORCH, source="sound", heard=[Detection("knock", 0.3)]
        )
        assert result is not None and result.event is not None
        assert len(asked) - before == want
        if want:
            assert asked[-1] == ("porch", result.event.id, 15.0)
    # A hit only logged (the zone's action) is never answered.
    rig = Rig()
    rig.pipeline._on_answer = lambda *_a: asked.append(("x", "x", 0))
    await rig.arm(rule=WatchRule(classes=["knock"], answer=True, action="log"), answer_door=True)
    before = len(asked)
    await rig.pipeline.trigger(CTX, PORCH, source="sound", heard=[Detection("knock", 0.3)])
    assert len(asked) == before
