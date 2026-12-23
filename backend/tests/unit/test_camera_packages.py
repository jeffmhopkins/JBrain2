"""Package drop-offs (LAN_CAMERAS_PLAN.md W3g): the pure decisions (the before/after
comparison over the door area, which calm frame is the before, when a visit is over, the
follow-ups), and `PackageWatch` against a fake camera and fake stores: a visit opened with its
before still, a change left for jerv's look and nothing else told, nothing left, a camera off
its door view skipped with the reason, someone still there, and the still-out and taken
follow-ups; and the pipeline opening a visit at the watch view and at a separate door view."""

from __future__ import annotations

import io
from datetime import UTC, datetime, timedelta
from typing import Any

import numpy as np
import pytest
from PIL import Image, ImageDraw
from pydantic import ValidationError

from jbrain.cameras import packages as pk
from jbrain.cameras.activity import ActivityEntry
from jbrain.cameras.config import CameraConfig
from jbrain.cameras.motion import MotionPipeline
from jbrain.cameras.motion_rules import Box, Detection, DetectionSettings, PackageRule, WatchRule
from jbrain.cameras.package_store import CameraPackage
from jbrain.cameras.packages import (
    PACKAGE_KIND,
    PackageWatch,
    compare,
    door_area,
    door_view,
    followup,
    gray_of,
    left_line,
    pick_before,
    run_package_loop,
    visit_state,
)
from jbrain.cameras.thingino import ThinginoCamera
from jbrain.cameras.views import CameraView
from jbrain.db.session import SessionContext
from jbrain.notify import Notification
from tests.unit.fake_cameras import FakeActivity, FakeViews
from tests.unit.fake_motion import (
    FakeDetector,
    FakeEvents,
    FakeMotionSettings,
    FakePackages,
    FakeZones,
)
from tests.unit.fake_thingino import STEPS_PAN, FakeThingino

CTX = SessionContext(principal_id="owner", principal_kind="owner")
NOW = datetime(2026, 12, 23, 14, 0, tzinfo=UTC)
PORCH = CameraConfig("porch", "Front door", "192.168.1.40", "root", "hunter2")
STEP = [[30, 60], [70, 60], [70, 100], [30, 100]]


def scene(box: tuple[int, int, int, int] | None = None, light: int = 0) -> bytes:
    """A 640 x 360 porch: a plain wall over a step, and optionally a dark box on it."""
    pic = Image.new("RGB", (640, 360), (150 + light, 150 + light, 140 + light))
    draw = ImageDraw.Draw(pic)
    draw.rectangle((0, 220, 640, 360), fill=(100 + light, 90 + light, 80 + light))
    if box is not None:
        draw.rectangle(box, fill=(60, 40, 20))
    out = io.BytesIO()
    pic.save(out, format="JPEG", quality=90)
    return out.getvalue()


def _scene_with(box: tuple[int, int, int, int], fill: tuple[int, int, int]) -> bytes:
    pic = Image.open(io.BytesIO(scene()))
    ImageDraw.Draw(pic).rectangle(box, fill=fill)
    out = io.BytesIO()
    pic.save(out, format="JPEG", quality=90)
    return out.getvalue()


BEFORE = scene()
AFTER = scene((280, 260, 360, 320))


async def _no_sleep(_s: float) -> None:
    return None


class Bus:
    def __init__(self) -> None:
        self.notes: list[Notification] = []
        self.subscriber_count = 1

    def publish(self, note: Notification) -> None:
        self.notes.append(note)


class Rig:
    def __init__(self, detector: FakeDetector | None = None, **rule: Any) -> None:
        self.now = NOW
        self.fake = FakeThingino(snapshot_body=AFTER)
        self.views = FakeViews()
        self.activity = FakeActivity()
        self.activity.clock = lambda: self.now
        self.settings = FakeMotionSettings()
        self.zones = FakeZones()
        self.store = FakePackages(clock=lambda: self.now)
        self.bus = Bus()
        self.stills: dict[str, bytes] = {}
        self.checks = 0
        self.rule = PackageRule(enabled=True, **rule)
        self.detector = detector

        async def keep(_ctx: SessionContext, _camera: CameraConfig, frame: bytes) -> str:
            image_id = f"img-{len(self.stills) + 1}"
            self.stills[image_id] = frame
            return image_id

        async def load(_ctx: SessionContext, image_id: str) -> bytes | None:
            return self.stills.get(image_id)

        async def cameras(_ctx: SessionContext) -> list[CameraConfig]:
            return [PORCH]

        def poke() -> None:
            self.checks += 1

        self.watch = PackageWatch(
            store=self.store,
            settings=self.settings,
            views=self.views,
            zones=self.zones,
            activity=self.activity,
            cameras=cameras,
            camera_factory=lambda c: ThinginoCamera(
                c.host, c.user, c.password, transport=self.fake.transport(), sleep=_no_sleep
            ),
            keep_still=keep,
            load_still=load,
            detector=detector,
            notify=self.bus,  # type: ignore[arg-type]
            clock=lambda: self.now,
            on_check=poke,
        )

    async def arm(self, **settings: Any) -> CameraView:
        view = await self.views.create(CTX, "porch", "Door", 50, 50, watch=True)
        await self.zones.create(CTX, "porch", view.id, "Step", "watch", STEP, WatchRule())
        await self.settings.put(
            CTX, "porch", DetectionSettings(enabled=True, packages=self.rule, **settings)
        )
        return view

    async def visit(self, view: CameraView) -> str:
        """Calm frames until a minute ago, then a person at the door now."""
        self.now = NOW - timedelta(seconds=30)
        self.watch.calm("porch", lambda: BEFORE)
        self.now = NOW
        row = await self.watch.sighted(CTX, PORCH, view)
        assert row is not None
        return row.id


def _row(**kw: Any) -> CameraPackage:
    base = {
        "id": "p1",
        "camera_id": "porch",
        "camera_name": "Front door",
        "view_id": "v1",
        "state": "left",
        "reason": "",
        "before_image_id": "b",
        "after_image_id": "a",
        "box": None,
        "started_at": NOW,
        "last_seen_at": NOW,
        "checked_at": NOW,
        "told_at": NOW,
        "reminded_at": None,
        "looked_at": None,
        "closed_at": None,
        "alert_session_id": None,
        "jerv_said": "",
        "created_at": NOW,
    }
    return CameraPackage(**{**base, **kw})


# --- the pure decisions


def test_the_rule_is_off_by_default_and_bounded() -> None:
    assert DetectionSettings().packages == PackageRule()
    assert PackageRule().enabled is False and PackageRule().gone_after_s == 60
    with pytest.raises(ValidationError):
        PackageRule(gone_after_s=5)
    with pytest.raises(ValidationError):
        PackageRule(still_out_after_h=48)
    with pytest.raises(ValidationError):
        PackageRule.model_validate({"enabled": True, "surprise": 1})


def test_a_box_left_on_the_step_is_new_and_placed() -> None:
    got = compare(
        gray_of(BEFORE),
        gray_of(AFTER),
        50,
        [[(30.0, 60.0), (70.0, 60.0), (70.0, 100.0), (30.0, 100.0)]],
    )
    assert got.change == "new" and got.box is not None
    assert 40 <= got.box.x <= 50 and 65 <= got.box.y <= 80


def test_the_same_scene_and_a_change_outside_the_door_area_are_nothing() -> None:
    assert compare(gray_of(BEFORE), gray_of(BEFORE), 50).change == "none"
    sky = scene((20, 10, 100, 60))
    assert (
        compare(
            gray_of(BEFORE), gray_of(sky), 50, [[(30, 60), (70, 60), (70, 100), (30, 100)]]
        ).change
        == "none"
    )
    # The whole picture brighter is matched away first.
    assert compare(gray_of(BEFORE), gray_of(scene(light=30)), 50).change == "none"


def test_a_whole_new_scene_is_told_to_jerv_as_such() -> None:
    dark = np.full((180, 320), 10.0, dtype=np.float32)
    lit = np.zeros((180, 320), dtype=np.float32)
    lit[:, ::2] = 200.0
    assert compare(dark, lit, 50).change == "scene"


def test_the_before_is_the_newest_calm_frame_from_this_view() -> None:
    calm = [(NOW - timedelta(seconds=60), b"old"), (NOW - timedelta(seconds=20), b"new")]
    assert pick_before(calm, NOW, None) == calm[1]
    # A frame from the instant of the sighting may hold the edge of the person.
    assert pick_before([*calm, (NOW - timedelta(seconds=0.5), b"edge")], NOW, None) == calm[1]
    # From before the camera last moved, it showed another view.
    assert pick_before(calm, NOW, NOW - timedelta(seconds=25)) is None
    # Too old to compare with.
    assert pick_before([(NOW - timedelta(hours=2), b"x")], NOW, None) is None
    # From before the last visit ended: what that visit left would read as new.
    assert pick_before(calm, NOW, None, NOW - timedelta(seconds=30)) == calm[1]
    assert pick_before(calm, NOW, None, NOW - timedelta(seconds=10)) is None
    assert pick_before([], NOW, None) is None


def test_the_door_view_and_area() -> None:
    watch = CameraView("w", "porch", "Gate", 50, 50, True)
    door = CameraView("d", "porch", "Door", 10, 50, False)
    assert door_view([watch, door], PackageRule()) == watch
    assert door_view([watch, door], PackageRule(view_id="d")) == door
    assert door_view([watch], PackageRule(view_id="gone")) is None
    zones = [("z1", "watch", [(0, 0), (1, 0), (1, 1)]), ("z2", "ignore", [(2, 2), (3, 2), (3, 3)])]
    assert door_area(zones, PackageRule()) == [zones[0][2]]
    assert door_area(zones, PackageRule(zone_id="z2")) == [zones[1][2]]


def test_a_visit_is_over_once_nobody_is_seen() -> None:
    rule = PackageRule(enabled=True, gone_after_s=60)
    row = _row(state="visit")
    assert visit_state(row, rule, NOW + timedelta(seconds=30)) == "on"
    assert visit_state(row, rule, NOW + timedelta(seconds=61)) == "over"
    # Gone long ago is still over: its check may have waited on the camera.
    assert visit_state(row, rule, NOW + timedelta(hours=1)) == "over"
    there = _row(state="visit", last_seen_at=NOW + timedelta(minutes=29, seconds=50))
    assert visit_state(there, rule, NOW + timedelta(minutes=30)) == "too_long"
    stayed = _row(state="visit", last_seen_at=NOW + timedelta(minutes=31))
    assert visit_state(stayed, rule, NOW + timedelta(minutes=40)) == "too_long"


def test_the_followups() -> None:
    off = PackageRule(enabled=True)
    assert followup(_row(), off, NOW) == "close"
    taken = PackageRule(enabled=True, tell_taken=True)
    assert followup(_row(), taken, NOW + timedelta(minutes=5)) is None
    assert followup(_row(), taken, NOW + timedelta(minutes=11)) == "look"
    assert (
        followup(_row(looked_at=NOW + timedelta(minutes=20)), taken, NOW + timedelta(minutes=25))
        is None
    )
    assert followup(_row(), taken, NOW + timedelta(days=2)) == "close"
    still = PackageRule(enabled=True, still_out_after_h=2)
    assert followup(_row(), still, NOW + timedelta(hours=1)) is None
    assert followup(_row(), still, NOW + timedelta(hours=2)) == "remind"
    assert followup(_row(reminded_at=NOW), still, NOW + timedelta(hours=3)) is None
    assert left_line("Front door") == "Package left at Front door"


# --- the watch


async def test_a_visit_opens_with_its_before_still_and_a_second_sighting_extends_it() -> None:
    rig = Rig()
    view = await rig.arm()
    pid = await rig.visit(view)
    row = rig.store.rows[0]
    assert row.state == "visit" and rig.stills[row.before_image_id or ""] == BEFORE
    rig.now = NOW + timedelta(seconds=20)
    again = await rig.watch.sighted(CTX, PORCH, view)
    assert again is not None and again.id == pid and len(rig.store.rows) == 1
    assert rig.store.rows[0].last_seen_at == NOW + timedelta(seconds=20)
    assert len(rig.stills) == 1


async def test_a_visit_right_after_another_takes_no_before_from_the_first() -> None:
    rig = Rig()
    view = await rig.arm()
    await rig.visit(view)  # Calm at NOW - 30 s, seen at NOW.
    await rig.store.update(CTX, rig.store.rows[0].id, state="none")
    rig.now = NOW + timedelta(seconds=40)
    second = await rig.watch.sighted(CTX, PORCH, view)
    assert second is not None and second.before_image_id is None


async def test_the_last_real_move_is_found_past_a_long_follow() -> None:
    from jbrain.cameras.activity import ActivityEntry

    rig = Rig()
    await rig.arm()
    rig.now = NOW - timedelta(minutes=5)
    await rig.activity.record(CTX, ActivityEntry("porch", "Porch", "move", "owner", "view"))
    # A follow of 180 s turning every 0.5 s: more rows than one page of the log.
    for i in range(362):
        rig.now = NOW - timedelta(seconds=180) + timedelta(seconds=i / 2)
        action = "follow_start" if i == 0 else "return" if i == 361 else "follow"
        await rig.activity.record(CTX, ActivityEntry("porch", "Porch", "move", "follow", action))
    assert await rig.watch._last_move(CTX, "porch") == NOW - timedelta(minutes=5)


async def test_a_box_left_behind_waits_for_jervs_look_and_tells_nothing_yet() -> None:
    rig = Rig()
    view = await rig.arm()
    await rig.visit(view)
    rig.now = NOW + timedelta(seconds=30)
    assert await rig.watch.tick(CTX) == 0  # Still within gone_after_s.
    rig.now = NOW + timedelta(seconds=61)
    assert await rig.watch.tick(CTX) == 1
    row = rig.store.rows[0]
    assert row.state == "pending" and row.box is not None and row.checked_at == rig.now
    assert rig.stills[row.after_image_id or ""] == AFTER
    assert rig.checks == 1 and rig.bus.notes == []


async def test_nothing_left_is_closed_quietly() -> None:
    rig = Rig()
    view = await rig.arm()
    rig.fake.snapshot_body = BEFORE
    await rig.visit(view)
    rig.now = NOW + timedelta(seconds=90)
    await rig.watch.tick(CTX)
    row = rig.store.rows[0]
    assert (row.state, row.reason) == ("none", "nothing_left")
    assert rig.checks == 0 and rig.bus.notes == []


async def test_a_camera_off_its_door_view_waits_for_it_then_is_skipped_with_the_reason() -> None:
    rig = Rig()
    view = await rig.arm()
    await rig.visit(view)
    rig.fake.x = STEPS_PAN
    rig.now = NOW + timedelta(seconds=90)
    assert await rig.watch.tick(CTX) == 0
    assert rig.store.rows[0].state == "visit"
    assert not any(r.url.path.endswith("dl0.jpg") for r in rig.fake.requests)
    rig.now = NOW + timedelta(seconds=pk.MAX_VISIT_S)
    assert await rig.watch.tick(CTX) == 1
    row = rig.store.rows[0]
    assert (row.state, row.reason) == ("skipped", "off_door_view")


async def test_a_camera_back_at_its_door_view_in_time_is_checked() -> None:
    rig = Rig()
    view = await rig.arm()
    await rig.visit(view)
    rig.fake.x = STEPS_PAN
    rig.now = NOW + timedelta(seconds=90)
    await rig.watch.tick(CTX)
    rig.fake.x = STEPS_PAN // 2
    rig.now = NOW + timedelta(minutes=10)
    assert await rig.watch.tick(CTX) == 1
    assert rig.store.rows[0].state == "pending"


async def test_a_camera_still_swinging_is_asked_again() -> None:
    rig = Rig()
    view = await rig.arm()
    await rig.visit(view)
    rig.now = NOW + timedelta(seconds=90)
    await rig.activity.record(
        CTX, ActivityEntry(camera_id="porch", camera_name="Front door", kind="move", actor="jerv")
    )
    assert await rig.watch.tick(CTX) == 0 and rig.store.rows[0].state == "visit"


async def test_unreachable_no_before_and_a_view_gone_are_skipped() -> None:
    rig = Rig()
    view = await rig.arm()
    await rig.visit(view)
    rig.fake.password = "changed"
    rig.now = NOW + timedelta(seconds=90)
    await rig.watch.tick(CTX)
    assert rig.store.rows[0].reason == "unreachable"

    rig = Rig()
    view = await rig.arm()
    row = await rig.watch.sighted(CTX, PORCH, view)  # No calm frame was ever kept.
    assert row is not None and row.before_image_id is None
    rig.now = NOW + timedelta(seconds=90)
    await rig.watch.tick(CTX)
    assert rig.store.rows[0].reason == "no_before_still"

    rig = Rig()
    view = await rig.arm()
    await rig.visit(view)
    await rig.views.delete(CTX, view.id)
    rig.now = NOW + timedelta(seconds=90)
    await rig.watch.tick(CTX)
    assert rig.store.rows[0].reason == "no_door_view"


async def test_someone_still_in_the_after_still_keeps_the_visit_open() -> None:
    rig = Rig(FakeDetector([Detection("person", 0.9, Box(40, 40, 10, 40))]))
    view = await rig.arm()
    await rig.visit(view)
    rig.now = NOW + timedelta(seconds=90)
    assert await rig.watch.tick(CTX) == 0
    row = rig.store.rows[0]
    assert row.state == "visit" and row.last_seen_at == rig.now
    rig.now = NOW + timedelta(hours=1)
    await rig.watch.tick(CTX)
    assert (rig.store.rows[0].state, rig.store.rows[0].reason) == ("skipped", "person_stayed")


async def test_switching_the_rule_off_ends_what_is_open() -> None:
    rig = Rig()
    view = await rig.arm()
    await rig.visit(view)
    await rig.settings.put(CTX, "porch", DetectionSettings(enabled=True))
    await rig.watch.tick(CTX)
    assert (rig.store.rows[0].state, rig.store.rows[0].reason) == ("skipped", "disabled")


async def _left(rig: Rig, view: CameraView) -> str:
    pid = await rig.visit(view)
    rig.now = NOW + timedelta(seconds=90)
    await rig.watch.tick(CTX)
    await rig.store.finish_check(
        CTX, pid, state="left", session_id="chat-1", said="PACKAGE: a box", told_at=rig.now
    )
    return pid


async def test_still_out_after_the_hours_is_told_once() -> None:
    rig = Rig(still_out_after_h=2)
    view = await rig.arm()
    pid = await _left(rig, view)
    told = rig.now
    rig.now = told + timedelta(hours=1)
    assert await rig.watch.tick(CTX) == 0
    rig.now = told + timedelta(hours=2, minutes=1)
    assert await rig.watch.tick(CTX) == 1
    assert [(n.kind, n.body, n.ref) for n in rig.bus.notes] == [
        (PACKAGE_KIND, "Package still at Front door (2 h)", pid)
    ]
    rig.now = told + timedelta(hours=3)
    await rig.watch.tick(CTX)
    assert len(rig.bus.notes) == 1


async def test_a_door_like_neither_still_says_nothing() -> None:
    rig = Rig(tell_taken=True, still_out_after_h=2)
    view = await rig.arm()
    await _left(rig, view)
    told = rig.now
    # Something else in the box's place: not as it was left, nor as it was before.
    rig.fake.snapshot_body = _scene_with((280, 260, 360, 320), (240, 240, 250))
    rig.now = told + timedelta(minutes=11)
    assert await rig.watch.tick(CTX) == 0
    rig.now = told + timedelta(hours=2, minutes=1)
    assert await rig.watch.tick(CTX) == 0
    row = rig.store.rows[0]
    assert row.state == "left" and row.reminded_at is None and rig.bus.notes == []


async def test_taken_is_told_when_the_door_looks_as_it_did() -> None:
    rig = Rig(tell_taken=True)
    view = await rig.arm()
    pid = await _left(rig, view)
    told = rig.now
    rig.now = told + timedelta(minutes=11)
    assert await rig.watch.tick(CTX) == 0  # Still there.
    rig.fake.snapshot_body = BEFORE
    rig.now = told + timedelta(minutes=22)
    assert await rig.watch.tick(CTX) == 1
    row = rig.store.rows[0]
    assert row.state == "taken" and row.closed_at == rig.now
    assert [(n.body, n.ref) for n in rig.bus.notes] == [("Package taken from Front door", pid)]


async def test_a_look_the_camera_could_not_make_waits_for_the_next() -> None:
    rig = Rig(tell_taken=True)
    view = await rig.arm()
    await _left(rig, view)
    told = rig.now
    rig.fake.x = STEPS_PAN
    rig.now = told + timedelta(minutes=11)
    assert await rig.watch.tick(CTX) == 0
    assert rig.store.rows[0].looked_at == rig.now
    rig.now += timedelta(seconds=5)
    assert await rig.watch.tick(CTX) == 0  # Not asked again until LOOK_EVERY_S.


async def test_no_followup_closes_the_row() -> None:
    rig = Rig()
    view = await rig.arm()
    await _left(rig, view)
    await rig.watch.tick(CTX)
    assert rig.store.rows[0].closed_at is not None
    assert await rig.store.open_rows(CTX) == []


async def test_calm_frames_are_kept_sparingly() -> None:
    rig = Rig()
    made = []

    def frame() -> bytes:
        made.append(1)
        return BEFORE

    for i in range(20):
        rig.now = NOW + timedelta(seconds=i)
        rig.watch.calm("porch", frame)
    assert len(made) == 4  # Every CALM_EVERY_S, encoded only when kept.


async def test_the_loop_survives_a_bad_tick(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = Rig()
    calls = 0

    async def tick(_ctx: SessionContext) -> int:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("db down")
        raise _Done

    class _Done(BaseException):
        pass

    async def no_sleep(_s: float) -> None:
        return None

    monkeypatch.setattr(rig.watch, "tick", tick)
    monkeypatch.setattr(pk.asyncio, "sleep", no_sleep)
    with pytest.raises(_Done):
        await run_package_loop(rig.watch, CTX)
    assert calls == 2


# --- the pipeline opens visits


def _pipeline(rig: Rig, detector: FakeDetector) -> MotionPipeline:
    async def keep(_ctx: SessionContext, _camera: CameraConfig, frame: bytes) -> str:
        return "img-x"

    async def cameras(_ctx: SessionContext) -> list[CameraConfig]:
        return [PORCH]

    return MotionPipeline(
        settings=rig.settings,
        zones=rig.zones,
        events=FakeEvents(clock=lambda: rig.now),
        views=rig.views,
        activity=rig.activity,
        cameras=cameras,
        camera_factory=lambda c: ThinginoCamera(
            c.host, c.user, c.password, transport=rig.fake.transport(), sleep=_no_sleep
        ),
        keep_still=keep,
        detector=detector,
        clock=lambda: rig.now,
        packages=rig.watch,
    )


PERSON = Detection("person", 0.9, Box(40, 50, 10, 40))


async def test_a_person_at_the_watch_view_opens_a_visit() -> None:
    detector = FakeDetector([PERSON])
    rig = Rig(detector)
    await rig.arm()
    rig.watch.calm("porch", lambda: BEFORE)
    rig.now = NOW + timedelta(seconds=10)
    pipeline = _pipeline(rig, detector)
    await pipeline.trigger(CTX, PORCH, source="stream", frame=AFTER, regions=[PERSON.box])  # type: ignore[list-item]
    assert [r.state for r in rig.store.rows] == ["visit"]
    # Without the rule, or with no person, nothing opens.
    rig2 = Rig(FakeDetector([Detection("vehicle", 0.9, Box(40, 50, 10, 40))]))
    await rig2.arm()
    await _pipeline(rig2, rig2.detector).trigger(CTX, PORCH, source="webhook")  # type: ignore[arg-type]
    assert rig2.store.rows == []


async def test_a_separate_door_view_is_watched_for_people_when_the_camera_sits_there() -> None:
    detector = FakeDetector([PERSON])
    rig = Rig(detector)
    await rig.arm()
    door = await rig.views.create(CTX, "porch", "Steps", 0, 50)
    rule = PackageRule(enabled=True, view_id=door.id)
    await rig.settings.put(CTX, "porch", DetectionSettings(enabled=True, packages=rule))
    rig.fake.x = 0
    pipeline = _pipeline(rig, detector)
    result = await pipeline.trigger(CTX, PORCH, source="stream", frame=AFTER, regions=[PERSON.box])  # type: ignore[list-item]
    assert result is not None and result.verdict.reason == "off_watch_view"
    assert [(r.state, r.view_id) for r in rig.store.rows] == [("visit", door.id)]
    # Off both views, nothing is looked at for a visit.
    rig.store.rows.clear()
    detector.calls.clear()
    rig.fake.x = STEPS_PAN
    await pipeline.trigger(CTX, PORCH, source="stream", frame=AFTER, regions=[PERSON.box])  # type: ignore[list-item]
    assert rig.store.rows == [] and detector.calls == []


async def test_a_failed_sighting_never_fails_the_trigger(monkeypatch: pytest.MonkeyPatch) -> None:
    detector = FakeDetector([PERSON])
    rig = Rig(detector)
    await rig.arm()

    async def boom(*_a: Any) -> None:
        raise RuntimeError("db down")

    monkeypatch.setattr(rig.watch, "sighted", boom)
    result = await _pipeline(rig, detector).trigger(CTX, PORCH, source="webhook")
    assert result is not None and result.event is not None


async def test_only_a_person_at_the_door_area_counts() -> None:
    far = Detection("person", 0.9, Box(0, 5, 5, 20))  # Feet at (2.5, 25): far from the step.
    near = Detection("person", 0.9, Box(20, 40, 10, 15))  # Feet at (25, 55): just off it.
    settings = DetectionSettings(enabled=True)
    step = [(30.0, 60.0), (70.0, 60.0), (70.0, 100.0), (30.0, 100.0)]
    assert pk.at_door([far, near, PERSON], settings, [step]) == [near, PERSON]
    # The whole picture: anyone; an ignore-all zone: nobody in it.
    assert pk.at_door([far], settings) == [far]
    assert pk.at_door([far], settings, (), [[(0, 0), (10, 0), (10, 30), (0, 30)]]) == []
    # Through the pipeline: a passer-by far from the step opens nothing.
    rig = Rig(FakeDetector([far]))
    await rig.arm()
    rig.watch.calm("porch", lambda: BEFORE)
    await _pipeline(rig, rig.detector).trigger(CTX, PORCH, source="stream", frame=AFTER)  # type: ignore[arg-type]
    assert rig.store.rows == []


async def test_a_door_area_of_the_whole_picture_opens_visits_with_no_watch_zone() -> None:
    detector = FakeDetector([PERSON])
    rig = Rig(detector)
    await rig.views.create(CTX, "porch", "Door", 50, 50, watch=True)
    await rig.settings.put(CTX, "porch", DetectionSettings(enabled=True, packages=rig.rule))
    rig.watch.calm("porch", lambda: BEFORE)
    rig.now = NOW + timedelta(seconds=10)
    result = await _pipeline(rig, detector).trigger(CTX, PORCH, source="webhook")
    assert result is not None and result.verdict.reason == "no_zones"
    assert result.event is not None and result.event.image_id is None
    assert [r.state for r in rig.store.rows] == ["visit"]
    # With the rule off, no still is even taken.
    rig2 = Rig(FakeDetector([PERSON]))
    await rig2.views.create(CTX, "porch", "Door", 50, 50, watch=True)
    await rig2.settings.put(CTX, "porch", DetectionSettings(enabled=True))
    await _pipeline(rig2, rig2.detector).trigger(CTX, PORCH, source="webhook")  # type: ignore[arg-type]
    assert rig2.store.rows == [] and rig2.detector.calls == []  # type: ignore[union-attr]


async def test_the_way_back_to_the_watch_view_waits_for_a_visit_at_the_door_view() -> None:
    detector = FakeDetector([PERSON])
    rig = Rig(detector)
    await rig.arm()
    door = await rig.views.create(CTX, "porch", "Steps", 0, 50)
    rule = PackageRule(enabled=True, view_id=door.id)
    await rig.settings.put(
        CTX, "porch", DetectionSettings(enabled=True, packages=rule, return_after_s=30)
    )
    rig.fake.x = 0
    await rig.activity.record(
        CTX,
        ActivityEntry(
            camera_id="porch",
            camera_name="Front door",
            kind="move",
            actor="jerv",
            view_name="Steps",
        ),
    )
    await rig.store.open_visit(
        CTX,
        camera_id="porch",
        camera_name="Front door",
        view_id=door.id,
        before_image_id=None,
        now=rig.now,
    )
    pipeline = _pipeline(rig, detector)
    rig.now = NOW + timedelta(minutes=5)
    assert await pipeline.return_to_watch(CTX) == 0
    await rig.store.update(CTX, rig.store.rows[0].id, state="skipped")
    assert await pipeline.return_to_watch(CTX) == 1


async def test_a_follow_that_came_home_keeps_the_before_still_and_one_at_a_door_does_not() -> None:
    from jbrain.cameras.activity import ActivityEntry

    def move(actor: str, action: str) -> ActivityEntry:
        return ActivityEntry("porch", "Porch", "move", actor, action)  # type: ignore[arg-type]

    rig = Rig()
    view = await rig.arm()
    rig.now = NOW - timedelta(seconds=30)
    rig.watch.calm("porch", lambda: BEFORE)
    # A follow went out and came back home after the calm frame (`cameras.follow`).
    rig.now = NOW - timedelta(seconds=5)
    for action in ("follow_start", "follow", "return"):
        await rig.activity.record(CTX, move("follow", action))
    rig.now = NOW
    row = await rig.watch.sighted(CTX, PORCH, view)
    assert row is not None and row.before_image_id is not None
    assert await rig.watch.open_view(CTX, "porch") == view.id
    await rig.store.update(CTX, row.id, state="none")
    assert await rig.watch.open_view(CTX, "porch") is None
    # One that ended at a door view changed what the stream shows.
    rig.now = NOW + timedelta(minutes=5)
    rig.watch.calm("porch", lambda: BEFORE)
    rig.now = NOW + timedelta(minutes=5, seconds=5)
    await rig.activity.record(CTX, move("follow", "door"))
    rig.now = NOW + timedelta(minutes=5, seconds=10)
    second = await rig.watch.sighted(CTX, PORCH, view)
    assert second is not None and second.before_image_id is None
