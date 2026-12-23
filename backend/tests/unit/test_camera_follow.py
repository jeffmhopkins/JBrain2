"""A camera following what it sees (W3h): the tracking decisions on synthetic boxes (centring,
the dead zone, the rate limit, lost, the time limit, views mode and the slow camera's switch to
it), then the follow against a fake Thingino camera and fake stores (the log, the way back,
yielding to the owner, the package visit's door view), and the pipeline and watcher around it.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

import numpy as np
import pytest

from jbrain.cameras.activity import ActivityEntry
from jbrain.cameras.config import CameraConfig
from jbrain.cameras.detect import DetectorUnavailable
from jbrain.cameras.follow import (
    REST_S,
    CameraFollow,
    End,
    Hold,
    MoveTo,
    Tracker,
    followed,
    nearest_view,
    seen_at,
    smooth_target,
)
from jbrain.cameras.framediff import FrameDiff
from jbrain.cameras.motion import MotionPipeline
from jbrain.cameras.motion_rules import (
    Box,
    Detection,
    DetectionSettings,
    FollowRule,
    PackageRule,
    WatchRule,
)
from jbrain.cameras.packages import PackageWatch
from jbrain.cameras.thingino import ThinginoCamera
from jbrain.cameras.views import CameraView
from jbrain.cameras.watcher import MotionWatcher, _Watched
from jbrain.db.session import SessionContext
from tests.unit.fake_cameras import FakeActivity, FakeViews
from tests.unit.fake_motion import FakeEvents, FakeMotionSettings, FakePackages, FakeZones
from tests.unit.fake_thingino import HOME, STEPS_PAN, FakeThingino

CTX = SessionContext(principal_id="owner", principal_kind="owner")
PORCH = CameraConfig("porch", "Porch", "192.168.1.40", "root", "hunter2")
NOW = datetime(2026, 12, 23, 15, 0, tzinfo=UTC)
GROUND = [[0, 50], [100, 50], [100, 100], [0, 100]]
RULE = FollowRule(enabled=True)


def _box(cx: float = 50, cy: float = 50, w: float = 10, h: float = 20) -> Box:
    return Box(cx - w / 2, cy - h / 2, w, h)


def _view(name: str, pan: float, tilt: float = 50, *, watch: bool = False) -> CameraView:
    return CameraView(name.lower(), "porch", name, pan, tilt, watch)


# --- the decisions


def test_a_box_off_to_the_right_pans_right_and_one_below_tilts_down() -> None:
    to = smooth_target(_box(85, 50), 50, 50, RULE)
    assert to is not None and to[0] > 50 and to[1] == 50
    # 35 % of the picture right, a picture 25 % of the pan's travel, 80 % of the way.
    assert to[0] == pytest.approx(50 + 0.8 * 0.35 * 25, abs=0.1)
    down = smooth_target(_box(50, 90), 50, 50, RULE)
    assert down is not None and down[0] == 50 and down[1] < 50
    assert seen_at(_box(15, 50), 50, 50, RULE)[0] < 50


def test_inside_the_dead_zone_or_at_the_motors_end_nothing_moves() -> None:
    assert smooth_target(_box(60, 58), 50, 50, RULE) is None
    assert smooth_target(_box(95, 50), 100, 50, RULE) is None
    # Only the axis past the dead zone moves.
    to = smooth_target(_box(90, 60), 50, 50, RULE)
    assert to is not None and to[1] == 50


def test_moves_are_rate_limited_and_held_in_the_dead_zone() -> None:
    track = Tracker(RULE, started=0.0, pan=50, tilt=50)
    first = track.decide(1.0, _box(90))
    assert isinstance(first, MoveTo)
    track.moved(1.5, first.pan, first.tilt, 0.5)
    assert isinstance(track.decide(2.0, _box(90)), Hold)
    assert isinstance(track.decide(3.6, _box(90)), MoveTo)
    assert isinstance(track.decide(5.0, _box(52)), Hold)


def test_lost_after_the_return_delay_and_done_at_the_time_limit() -> None:
    rule = FollowRule(enabled=True, return_after_s=10, max_follow_s=60)
    track = Tracker(rule, started=0.0, pan=50, tilt=50)
    assert isinstance(track.decide(5.0, _box(52)), Hold)
    assert isinstance(track.decide(14.0, None), Hold)
    assert track.decide(15.0, None) == End("lost")
    busy = Tracker(rule, started=0.0, pan=50, tilt=50)
    assert busy.decide(60.0, _box(90)) == End("timeout")


def test_the_one_followed_is_the_one_nearest_where_it_was() -> None:
    track = Tracker(RULE, started=0.0, pan=50, tilt=50)
    big, small = _box(20, 50, 30, 40), _box(80, 50)
    assert track.pick([small, big]) == big
    track.point = (78, 50)
    assert track.pick([small, big]) == small
    assert track.pick([]) is None
    found = [
        Detection("person", 0.9, small),
        Detection("vehicle", 0.9, big),
        Detection("person", 0.1, big),
        Detection("person", 0.9, None),
    ]
    assert followed(found, RULE, 0.55) == [small]


def test_views_mode_jumps_to_the_nearest_saved_view() -> None:
    gate, path, door = _view("Gate", 50, watch=True), _view("Path", 60), _view("Door", 75)
    views = [gate, path, door]
    # Seen near the right edge: about 9 % of pan to the right.
    assert nearest_view(_box(85), 50, 50, RULE, views, gate) == path
    # Near the middle, or the nearest view is where it is: stay.
    assert nearest_view(_box(55), 50, 50, RULE, views, gate) is None
    assert nearest_view(_box(70), 60, 50, RULE, views, path) is None
    assert nearest_view(_box(85), 50, 50, RULE, [], None) is None
    track = Tracker(RULE, started=0.0, pan=50, tilt=50, mode="views")
    to = track.decide(1.0, _box(85), views, gate)
    assert isinstance(to, MoveTo) and to.view == path


def test_a_camera_twice_slower_than_the_limit_follows_by_views() -> None:
    rule = FollowRule(enabled=True, slow_move_s=2)
    track = Tracker(rule, started=0.0, pan=50, tilt=50)
    assert not track.moved(1.0, 55, 50, 3.0)
    assert not track.moved(2.0, 55, 50, 1.0)  # a quick one in between starts the count over
    assert not track.moved(3.0, 55, 50, 3.0)
    assert track.moved(4.0, 60, 50, 3.0) and track.mode == "views"
    assert not track.moved(5.0, 60, 50, 9.0)


def test_the_follow_rule_defaults_off_and_keeps_classes_once() -> None:
    assert DetectionSettings().follow.enabled is False
    assert FollowRule(classes=["person", "person", "animal"]).classes == ["person", "animal"]
    with pytest.raises(ValueError):
        FollowRule(classes=[])
    with pytest.raises(ValueError):
        FollowRule.model_validate({"classes": ["motion"]})


# --- the follow against a fake camera


class Clock:
    def __init__(self) -> None:
        self.t = 100.0

    def __call__(self) -> float:
        return self.t

    async def sleep(self, s: float) -> None:
        self.t += s
        await asyncio.sleep(0)


class Script:
    """A detector answering each call from a script of person boxes, then nothing."""

    def __init__(self, boxes: Sequence[Box | None], *, fail: bool = False) -> None:
        self.boxes = list(boxes)
        self.calls = 0
        self.fail = fail

    async def detect(self, frame: bytes, regions: Sequence[Box] | None = None) -> list[Detection]:
        self.calls += 1
        if self.fail:
            raise DetectorUnavailable("down")
        box = self.boxes.pop(0) if self.boxes else None
        return [Detection("person", 0.9, box)] if box is not None else []


class OpenVisit:
    def __init__(self, view_id: str | None) -> None:
        self.view_id = view_id

    async def open_view(self, ctx: SessionContext, camera_id: str) -> str | None:
        return self.view_id


class Rig:
    def __init__(
        self,
        detector: Script,
        *,
        rule: FollowRule = RULE,
        packages: OpenVisit | None = None,
        lag: int = 0,
    ) -> None:
        self.clock = Clock()
        self.fake = FakeThingino()
        self.lag = lag
        self.views = FakeViews()
        self.activity = FakeActivity()
        self.wall = NOW
        self.activity.clock = lambda: self.wall + timedelta(seconds=self.clock.t)
        self.settings = FakeMotionSettings()
        self.detector = detector
        self.rule = rule
        self.follow = CameraFollow(
            settings=self.settings,
            views=self.views,
            activity=self.activity,
            camera_factory=self._camera,
            detector=detector,
            packages=packages,  # type: ignore[arg-type]
            clock=self.clock,
            wall=lambda: self.wall + timedelta(seconds=self.clock.t),
            sleep=self.clock.sleep,
        )

    def _camera(self, c: CameraConfig) -> ThinginoCamera:
        async def sleep(s: float) -> None:
            self.clock.t += s
            # Each poll the motors are still running costs one read of the lag.

        cam = ThinginoCamera(
            c.host,
            c.user,
            c.password,
            transport=self.fake.transport(),
            sleep=sleep,
            clock=self.clock,
        )
        original = cam.move_to

        async def move_to(x: int, y: int) -> None:
            self.fake.lag_reads = self.lag
            await original(x, y)

        cam.move_to = move_to  # type: ignore[method-assign]
        return cam

    async def arm(self, **extra: object) -> CameraView:
        settings = DetectionSettings(enabled=True, follow=self.rule, **extra)  # type: ignore[arg-type]
        await self.settings.put(CTX, "porch", settings)
        return await self.views.create(CTX, "porch", "Gate", 50, 50, watch=True)

    def start(self, box: Box) -> bool:
        started = self.follow.spotted(
            CTX,
            PORCH,
            DetectionSettings(enabled=True, follow=self.rule),
            [Detection("person", 0.9, box)],
        )
        if started:
            self.task = self.follow._runs["porch"].task
        return started

    async def run(self) -> None:
        if "porch" in self.follow._runs:
            self.task = self.follow._runs["porch"].task
        await self.task

    def follow_rows(self) -> list[ActivityEntry]:
        return [e for e in self.activity.entries if e.actor == "follow"]


async def test_a_person_is_followed_and_the_camera_goes_back_home() -> None:
    rig = Rig(Script([_box(85), _box(60), None]))
    await rig.arm()
    assert rig.start(_box(85))
    assert rig.follow.following("porch")
    await rig.run()
    assert not rig.follow.following("porch")
    actions = [e.action for e in rig.follow_rows()]
    assert actions[0] == "follow_start" and actions[-1] == "return"
    assert "follow" in actions
    moved = next(e for e in rig.follow_rows() if e.action == "follow")
    assert moved.to_pan is not None and moved.to_pan > 50
    assert rig.follow_rows()[-1].view_name == "Gate"
    assert (rig.fake.x, rig.fake.y) == HOME
    status = rig.follow.status("porch", RULE)
    assert not status.following and "lost them" in status.note
    # Resting: the same person seen again moments later does not start another.
    assert not rig.start(_box(85))
    rig.clock.t += REST_S
    assert rig.start(_box(85))
    await rig.follow.stop()


async def test_a_follow_that_never_moves_writes_no_return() -> None:
    rig = Rig(Script([]))
    await rig.arm()
    assert rig.start(_box(52))
    await rig.run()
    assert [e.action for e in rig.follow_rows()] == ["follow_start"]


async def test_the_time_limit_brings_it_home_and_rests_for_as_long() -> None:
    rule = FollowRule(enabled=True, max_follow_s=60, move_every_s=0.5, settle_s=0.3)
    rig = Rig(Script([_box(90)] * 200), rule=rule)
    await rig.arm()
    assert rig.start(_box(90))
    await rig.run()
    last = rig.follow_rows()[-1]
    assert last.action == "return" and "followed for 60 s" in last.detail
    rig.clock.t += REST_S
    assert not rig.start(_box(90))


async def test_the_owner_aiming_it_stops_the_follow_with_no_return() -> None:
    rig = Rig(Script([_box(90)] * 100))
    await rig.arm()
    assert rig.start(_box(90))
    task = rig.task
    for _ in range(5):
        await asyncio.sleep(0)
    rig.follow.yield_now("porch")
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not rig.follow.following("porch")
    assert all(e.action != "return" for e in rig.follow_rows())
    assert "aimed it" in rig.follow.status("porch", RULE).note
    rig.follow.yield_now("porch")  # nothing following: nothing to do


async def test_a_move_by_someone_else_in_the_log_ends_it_too() -> None:
    rig = Rig(Script([_box(52), _box(90)]))
    await rig.arm()
    assert rig.start(_box(52))
    await asyncio.sleep(0)
    rig.clock.t += 1
    await rig.activity.record(
        CTX, ActivityEntry("porch", "Porch", "move", "jerv", "nudge", to_pan=10, to_tilt=50)
    )
    await rig.run()
    assert [e.action for e in rig.follow_rows()] == ["follow_start"]
    assert not rig.follow.following("porch")


async def test_an_open_package_visit_ends_it_at_the_door_view() -> None:
    rig = Rig(Script([_box(90), None]))
    await rig.arm(packages=PackageRule(enabled=True))
    door = await rig.views.create(CTX, "porch", "Door", 70, 40)
    rig.follow._packages = OpenVisit(door.id)  # type: ignore[assignment]
    assert rig.start(_box(90))
    await rig.run()
    last = rig.follow_rows()[-1]
    assert last.action == "door" and last.view_name == "Door"
    assert rig.fake.x == round(0.7 * STEPS_PAN)


async def test_a_slow_camera_switches_to_views_and_says_so() -> None:
    rule = FollowRule(enabled=True, slow_move_s=1, move_every_s=0.5, settle_s=0.3)
    rig = Rig(Script([_box(90)] * 6 + [None]), rule=rule, lag=6)
    await rig.arm()
    await rig.views.create(CTX, "porch", "Path", 62, 50)
    assert rig.start(_box(90))
    await rig.run()
    status = rig.follow.status("porch", rule)
    assert status.mode == "views" and "Too slow" in status.note
    # The next follow starts by views and jumps to a saved one.
    rig.clock.t += REST_S
    rig.detector.boxes = [_box(95), None]
    assert rig.start(_box(95))
    await rig.run()
    assert any(e.view_name == "Path" for e in rig.follow_rows() if e.action == "follow")


async def test_views_mode_needs_two_saved_views() -> None:
    rule = FollowRule(enabled=True, mode="views")
    rig = Rig(Script([]), rule=rule)
    await rig.arm()
    assert rig.start(_box(90))
    await rig.run()
    assert rig.follow_rows() == []
    assert "save a view" in rig.follow.status("porch", rule).note


async def test_nothing_starts_without_the_rule_the_detector_or_a_followed_class() -> None:
    rig = Rig(Script([]))
    assert not rig.follow.spotted(CTX, PORCH, DetectionSettings(enabled=True), [])
    off = DetectionSettings(enabled=True, detector=False, follow=RULE)
    assert not rig.follow.spotted(CTX, PORCH, off, [Detection("person", 0.9, _box())])
    on = DetectionSettings(enabled=True, follow=RULE)
    assert not rig.follow.spotted(CTX, PORCH, on, [Detection("vehicle", 0.9, _box())])
    assert not rig.follow.following("porch")


async def test_frames_from_the_stream_are_used_once_the_picture_settles() -> None:
    rig = Rig(Script([None]))
    await rig.arm()
    encoded: list[int] = []

    def encode() -> bytes:
        encoded.append(1)
        return b"frame"

    rig.follow.offer("porch", encode)  # not following: dropped
    assert "porch" not in rig.follow._frames
    assert rig.start(_box(52))
    rig.follow.offer("porch", encode)
    await rig.run()
    assert encoded


async def test_a_detector_that_cannot_answer_loses_them() -> None:
    rig = Rig(Script([], fail=True))
    await rig.arm()
    assert rig.start(_box(52))
    await rig.run()
    assert rig.detector.calls > 0 and not rig.follow.following("porch")


async def test_an_unreachable_camera_ends_the_follow_and_says_why() -> None:
    rig = Rig(Script([]))
    await rig.arm()
    rig.fake.motor_error = "motor stuck"
    assert rig.start(_box(52))
    await rig.run()
    assert "motor stuck" in rig.follow.status("porch", RULE).note


async def test_a_follow_starts_only_from_the_watch_view_and_rests_if_not() -> None:
    rig = Rig(Script([_box(90)] * 5))
    await rig.arm()
    assert rig.start(_box(90))
    rig.fake.x = 0
    await rig.run()
    assert rig.follow_rows() == [] and rig.fake.x == 0
    assert not rig.start(_box(90))


async def test_the_early_ends_rest_too() -> None:
    rig = Rig(Script([]))
    await rig.settings.put(CTX, "porch", DetectionSettings(enabled=True, follow=RULE))
    assert rig.start(_box(90))  # no watch view saved
    await rig.run()
    assert not rig.start(_box(90))
    views = Rig(Script([]), rule=FollowRule(enabled=True, mode="views"))
    await views.arm()
    assert views.start(_box(90))
    await views.run()
    assert not views.start(_box(90))


async def test_the_way_back_yields_to_a_move_made_since_the_last_turn() -> None:
    rig = Rig(Script([]))

    class Aimer(Script):
        async def detect(
            self, frame: bytes, regions: Sequence[Box] | None = None
        ) -> list[Detection]:
            if self.calls == 1:
                await rig.activity.record(
                    CTX,
                    ActivityEntry("porch", "Porch", "move", "jerv", "nudge", to_pan=10, to_tilt=50),
                )
            return await super().detect(frame, regions)

    rig.detector = rig.follow._detector = Aimer([None])  # type: ignore[assignment]
    await rig.arm()
    assert rig.start(_box(90))
    await rig.run()
    assert [e.action for e in rig.follow_rows()] == ["follow_start", "follow"]
    assert (rig.fake.x, rig.fake.y) != HOME
    assert "aimed it" in rig.follow.status("porch", RULE).note


class Flaky(FakeActivity):
    """The activity log failing once the follow has made its first turn."""

    def __init__(self) -> None:
        super().__init__()
        self.reads = 0

    async def list(self, ctx: SessionContext, **kw: object):  # type: ignore[override]
        self.reads += 1
        if self.reads > 1:
            raise RuntimeError("database down")
        return await super().list(ctx, **kw)  # type: ignore[arg-type]


async def test_a_follow_that_crashes_sends_the_camera_home() -> None:
    rule = FollowRule(enabled=True, move_every_s=0.5, settle_s=0.3)
    rig = Rig(Script([_box(90)] * 20), rule=rule)
    flaky = Flaky()
    flaky.clock = rig.activity.clock
    rig.activity = rig.follow._activity = flaky  # type: ignore[assignment]
    await rig.arm()
    assert rig.start(_box(90))
    await rig.run()
    assert (rig.fake.x, rig.fake.y) == HOME
    last = rig.follow_rows()[-1]
    assert last.action == "return" and "the follow failed" in last.detail
    assert "database down" in rig.follow.status("porch", rule).note
    assert not rig.follow.following("porch") and not rig.start(_box(90))


async def test_a_camera_that_stops_answering_mid_follow_is_sent_home_and_rests() -> None:
    rig = Rig(Script([]))

    class Breaks(Script):
        async def detect(
            self, frame: bytes, regions: Sequence[Box] | None = None
        ) -> list[Detection]:
            rig.fake.snapshot_body = b"not a jpeg"
            return await super().detect(frame, regions)

    rig.detector = rig.follow._detector = Breaks([_box(90)] * 5)  # type: ignore[assignment]
    await rig.arm()
    assert rig.start(_box(90))
    await rig.run()
    assert any(e.action == "follow" for e in rig.follow_rows())
    assert (rig.fake.x, rig.fake.y) == HOME
    assert "not a JPEG" in rig.follow.status("porch", RULE).note
    assert not rig.start(_box(90))


async def test_stopping_the_box_sends_a_following_camera_home() -> None:
    rule = FollowRule(enabled=True, move_every_s=0.5, settle_s=0.3)
    rig = Rig(Script([_box(90)] * 200), rule=rule)
    await rig.arm()
    assert rig.start(_box(90))
    for _ in range(50):
        await asyncio.sleep(0)
        if any(e.action == "follow" for e in rig.follow_rows()):
            break
    assert (rig.fake.x, rig.fake.y) != HOME
    await rig.follow.stop()
    assert (rig.fake.x, rig.fake.y) == HOME
    assert "the box stopped" in rig.follow_rows()[-1].detail


async def test_a_person_followed_to_the_door_view_opens_a_visit() -> None:
    # Seen first out by the street at the watch view, which is no door view, then followed
    # to the door: the pipeline doesn't run while it follows, so the follow tells the watch.
    rule = FollowRule(enabled=True, mode="views")
    rig = Rig(Script([Box(40, 50, 10, 40), None]), rule=rule)
    gate = await rig.arm()
    door = await rig.views.create(CTX, "porch", "Door", 62, 50)
    zones = FakeZones()
    step = [[30, 60], [70, 60], [70, 100], [30, 100]]
    await zones.create(CTX, "porch", door.id, "Step", "watch", step, WatchRule())
    store = FakePackages(clock=lambda: NOW)

    async def keep(_ctx: SessionContext, _c: CameraConfig, _f: bytes) -> str | None:
        return "img"

    async def load(_ctx: SessionContext, _id: str) -> bytes | None:
        return None

    async def cameras(_ctx: SessionContext) -> list[CameraConfig]:
        return [PORCH]

    rig.follow._packages = PackageWatch(
        store=store,
        settings=rig.settings,
        views=rig.views,
        zones=zones,
        activity=rig.activity,
        cameras=cameras,
        camera_factory=rig._camera,
        keep_still=keep,
        load_still=load,
        clock=lambda: NOW,
    )
    settings = DetectionSettings(
        enabled=True, follow=rule, packages=PackageRule(enabled=True, view_id=door.id)
    )
    await rig.settings.put(CTX, "porch", settings)
    assert rig.follow.spotted(CTX, PORCH, settings, [Detection("person", 0.9, _box(85))])
    await rig.run()
    assert [(r.state, r.view_id) for r in store.rows] == [("visit", door.id)]
    # It stays at the door view for the visit's after still.
    assert rig.follow_rows()[-1].view_name == "Door" and gate.id != door.id


# --- the pipeline and the watcher around it


class PipelineRig(Rig):
    def __init__(self, detector: Script) -> None:
        super().__init__(detector)
        self.zones = FakeZones()
        self.events = FakeEvents(clock=lambda: NOW)

        async def keep(_ctx: SessionContext, _c: CameraConfig, _f: bytes) -> str | None:
            return "img"

        async def cameras(_ctx: SessionContext) -> list[CameraConfig]:
            return [PORCH]

        self.pipeline = MotionPipeline(
            settings=self.settings,
            zones=self.zones,
            events=self.events,
            views=self.views,
            activity=self.activity,
            cameras=cameras,
            camera_factory=self._camera,
            keep_still=keep,
            detector=detector,
            clock=lambda: NOW + timedelta(hours=1),
            follow=self.follow,
        )


async def test_the_pipeline_starts_a_follow_on_a_person_at_the_watch_view() -> None:
    rig = PipelineRig(Script([_box(85, 70)] * 30 + [None]))
    view = await rig.arm()
    await rig.zones.create(CTX, "porch", view.id, "Path", "watch", GROUND, WatchRule())
    result = await rig.pipeline.trigger(CTX, PORCH, source="stream", frame=b"x", regions=None)
    assert result is not None and result.verdict.outcome == "wake"
    assert rig.pipeline.following("porch")
    # While it follows, the watch view's zones are paused.
    paused = await rig.pipeline.trigger(CTX, PORCH, source="webhook")
    assert paused is not None and paused.verdict.reason == "off_watch_view"
    # The box's way back leaves a following camera to the follow.
    assert not await rig.pipeline._return_one(CTX, PORCH, NOW + timedelta(hours=2))
    await rig.run()
    assert rig.follow_rows()[-1].action == "return"


async def test_follow_alone_runs_the_detector_with_no_watch_zone() -> None:
    rig = PipelineRig(Script([_box(85), None]))
    await rig.arm()
    result = await rig.pipeline.trigger(CTX, PORCH, source="stream", frame=b"x", regions=None)
    assert result is not None and result.verdict.reason == "no_zones"
    assert rig.pipeline.following("porch")
    await rig.run()


async def test_the_watcher_arms_for_follow_and_drops_frames_while_it_moves() -> None:
    rig = PipelineRig(Script([_box(90)] * 50))
    await rig.arm()

    async def url(_c: CameraConfig, _again: bool) -> str:
        return "rtsp://x"

    async def cameras(_ctx: SessionContext) -> list[CameraConfig]:
        return [PORCH]

    watcher = MotionWatcher(
        pipeline=rig.pipeline,
        settings=rig.settings,
        zones=rig.zones,
        views=rig.views,
        cameras=cameras,
        video_url=url,
        ctx=CTX,
        clock=rig.clock,
    )
    assert await watcher._armed(PORCH) is not None
    watched = _Watched(PORCH, FrameDiff())
    rgb = np.zeros((360, 640, 3), np.uint8)
    watcher.frame(watched, rgb)
    watcher.frame(watched, rgb)
    assert watched.diff._background is not None
    assert rig.start(_box(90))
    watcher.frame(watched, rgb)
    assert watched.diff._background is None and "porch" in rig.follow._frames
    await rig.follow.stop()


async def test_a_knock_while_it_follows_is_still_heard() -> None:
    rig = PipelineRig(Script([_box(90)] * 30 + [None]))
    view = await rig.arm()
    await rig.zones.create(
        CTX, "porch", view.id, "Door", "watch", GROUND, WatchRule(classes=["person", "knock"])
    )
    # The follow's own turns are logged as moves just now, by the pipeline's clock.
    rig.activity.clock = lambda: NOW + timedelta(hours=1)
    assert rig.start(_box(90))
    for _ in range(20):
        await asyncio.sleep(0)
    assert rig.follow_rows()
    seen = await rig.pipeline.trigger(CTX, PORCH, source="webhook")
    assert seen is not None and seen.verdict.reason == "camera_moving"
    knock = [Detection("knock", 0.6, None)]
    heard = await rig.pipeline.trigger(CTX, PORCH, source="sound", heard=knock)
    assert heard is not None and heard.verdict.outcome == "wake"
    await rig.follow.stop()


async def test_a_camera_a_follow_left_away_is_sent_home_at_once() -> None:
    rig = PipelineRig(Script([]))
    await rig.arm()
    await rig.settings.put(
        CTX, "porch", DetectionSettings(enabled=True, follow=RULE, return_after_s=None)
    )
    rig.fake.x = 0
    await rig.activity.record(
        CTX, ActivityEntry("porch", "Porch", "move", "follow", "follow", to_pan=0, to_tilt=50)
    )
    assert await rig.pipeline._return_one(CTX, PORCH, NOW)
    assert (rig.fake.x, rig.fake.y) == HOME
    assert "a follow left it away" in rig.activity.entries[-1].detail
    # A move the owner tried since, even one that failed, leaves it to the owner's setting.
    await rig.activity.record(
        CTX, ActivityEntry("porch", "Porch", "move", "follow", "follow", to_pan=0, to_tilt=50)
    )
    rig.fake.x = 0
    await rig.activity.record(
        CTX, ActivityEntry("porch", "Porch", "move", "owner", "nudge", ok=False, detail="x")
    )
    assert not await rig.pipeline._return_one(CTX, PORCH, NOW + timedelta(hours=9))
    # The owner's own move left there waits for the owner's setting, here never.
    await rig.activity.record(
        CTX, ActivityEntry("porch", "Porch", "move", "owner", "goto", to_pan=0, to_tilt=50)
    )
    assert not await rig.pipeline._return_one(CTX, PORCH, NOW + timedelta(hours=9))
