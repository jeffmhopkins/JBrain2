"""A door visit casts itself (LAN_CAMERAS_PLAN.md W3e): what starts one, what keeps it up,
the 30 s and 3 minute ends, a TV that would not take it, taking it off by hand, and the
camera Activity rows; plus the camera's cast settings and who a cast's sender is."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import replace as dc_replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pydantic import ValidationError

from jbrain.cameras.config import CameraConfig
from jbrain.cameras.door_cast import GONE_AFTER_S, MAX_S, DoorCast, starts_visit
from jbrain.cameras.motion_rules import (
    Box,
    Detection,
    DetectionSettings,
    IgnoreRule,
    Verdict,
    WatchRule,
    Zone,
)
from jbrain.cast.screens import TvOutcome
from jbrain.cast.service import CastRefused, CastService, CastView, LiveUp, sender_actor
from jbrain.db.session import SessionContext
from tests.unit.fake_cameras import FakeActivity

CTX = SessionContext(principal_id="owner", principal_kind="owner")
NOW = datetime(2026, 12, 23, 15, 0, tzinfo=UTC)
PORCH = CameraConfig("porch", "Porch", "192.168.1.40", "root", "hunter2")
PATH = Zone("z1", "Path", "watch", ((0, 50), (100, 50), (100, 100), (0, 100)), WatchRule())
SKY = Zone("z2", "Sky", "ignore", ((0, 0), (100, 0), (100, 40), (0, 40)), IgnoreRule())
ON = DetectionSettings(enabled=True, cast_live=True, cast_tvs=["tv-living"])
PERSON = Detection("person", 0.9, Box(40, 60, 10, 20))


def hit(outcome: str = "notify", *, cls: str = "person", **kw: Any) -> Verdict:
    det = Detection(cls, 0.9, Box(40, 60, 10, 20))  # type: ignore[arg-type]
    return Verdict(outcome, kw.pop("reason", None), kw.pop("zone", PATH), det, **kw)  # type: ignore[arg-type]


class FakeCasts:
    def __init__(self, clock: Callable[[], datetime]) -> None:
        self.clock = clock
        self.sent: list[dict[str, Any]] = []
        self.stopped: list[str] = []
        self.up: dict[str, LiveUp] = {}
        self.handed: set[str] = set()
        self.outcome = "shown"
        self.refuse: str | None = None
        self.boom = False

    async def live(self, **kw: Any) -> CastView:
        self.sent.append(kw)
        if self.boom:
            raise RuntimeError("sidecar down")
        if self.refuse:
            raise CastRefused(self.refuse)
        nid = f"n{len(self.sent)}"
        tvs = [
            TvOutcome(
                t, "Living room TV", self.outcome, "", "c1" if self.outcome != "skipped" else None
            )
            for t in kw["tv_ids"]
        ]
        if self.outcome != "skipped":
            self.up[nid] = LiveUp(
                notice_id=nid,
                camera_id=kw["camera_id"],
                camera_name=kw["camera_name"],
                sender=kw["sender"],
                until=self.clock() + timedelta(seconds=kw["seconds"]),
                casts={t: "c1" for t in kw["tv_ids"]},
                tv_names={},
            )
        return CastView(
            nid, kw["sender"], "Porch · live", "", kw["seconds"], self.clock(), None, tvs
        )

    async def stop(self, notice_id: str, tv_ids: list[str] | None = None) -> dict[str, bool]:
        self.stopped.append(notice_id)
        self.up.pop(notice_id, None)
        return {}

    def handed_on(self, notice_id: str) -> bool:
        return notice_id in self.handed

    def live_now(self, now: datetime | None = None) -> list[LiveUp]:
        at = now or self.clock()
        return [v for v in self.up.values() if v.until > at]


class Rig:
    def __init__(self) -> None:
        self.now = NOW
        self.casts = FakeCasts(lambda: self.now)
        self.activity = FakeActivity()
        #: Called on every poll, after the clock moves: a test's person coming and going.
        self.tick: Callable[[], None] = lambda: None
        self.door = DoorCast(self.casts, self.activity, clock=lambda: self.now, sleep=self.sleep)

    async def sleep(self, s: float) -> None:
        self.now += timedelta(seconds=s)
        self.tick()

    async def settle(self) -> None:
        await asyncio.gather(*list(self.door._tasks))

    def details(self) -> list[tuple[str, str, bool, str]]:
        return [(e.kind, e.action, e.ok, e.detail) for e in self.activity.entries]


async def test_a_person_at_the_door_goes_live_and_comes_off_30_s_after_they_leave() -> None:
    rig = Rig()
    rig.door.on_hit(CTX, PORCH, ON, hit(), b"still")
    assert rig.door.up("porch")
    await rig.settle()
    (sent,) = rig.casts.sent
    assert sent == {
        "sender": "motion",
        "camera_id": "porch",
        "camera_name": "Porch",
        "poster": b"still",
        "seconds": MAX_S,
        "tv_ids": ["tv-living"],
    }
    assert rig.casts.stopped == ["n1"]
    assert rig.details() == [
        ("cast", "off", True, f"Off the TV after 0:30: nobody seen for {GONE_AFTER_S} s")
    ]
    assert not rig.door.up("porch")


async def test_sightings_keep_it_up_and_a_second_alert_casts_nothing_new() -> None:
    rig = Rig()
    until = NOW + timedelta(seconds=60)

    def seen() -> None:
        if rig.now <= until:
            # The repeat limit holds this one back to a log: it still counts as seen.
            rig.door.on_hit(CTX, PORCH, ON, hit("logged", reason="repeat"), None)
        if rig.now == NOW + timedelta(seconds=10):
            rig.door.on_hit(CTX, PORCH, ON, hit("wake"), None)

    rig.tick = seen
    rig.door.on_hit(CTX, PORCH, ON, hit("wake"), None)
    await rig.settle()
    assert len(rig.casts.sent) == 1 and rig.casts.stopped == ["n1"]
    assert rig.details()[0][3].startswith("Off the TV after 1:30")


async def test_it_never_runs_past_its_three_minutes() -> None:
    rig = Rig()
    rig.tick = lambda: rig.door.on_hit(CTX, PORCH, ON, hit("logged"), None)
    rig.door.on_hit(CTX, PORCH, ON, hit(), None)
    await rig.settle()
    # The sidecar quits it on its own time: nothing to stop.
    assert rig.casts.stopped == []
    assert rig.details() == [("cast", "off", True, "Off the TV after 3:00: its 3 minutes were up")]


async def test_taken_off_by_hand_is_left_to_the_owner() -> None:
    rig = Rig()

    def by_hand() -> None:
        rig.door.on_hit(CTX, PORCH, ON, hit("logged"), None)
        if rig.now >= NOW + timedelta(seconds=6):
            rig.casts.up.clear()

    rig.tick = by_hand
    rig.door.on_hit(CTX, PORCH, ON, hit(), None)
    await rig.settle()
    assert rig.casts.stopped == []
    assert rig.details()[0][3] == "Off the TV after 0:06: taken off by hand"


@pytest.mark.parametrize(
    ("settings", "verdict"),
    [
        (DetectionSettings(enabled=True, cast_tvs=["tv-living"]), hit()),  # switch off
        (DetectionSettings(enabled=True, cast_live=True), hit()),  # no TVs picked
        (ON, hit("logged", reason="repeat")),  # held back: only keeps one up
        (ON, hit("dropped", reason="too_short")),
        (ON, hit(quiet=True)),  # quiet hours
        (ON, hit(cls="vehicle")),
        (ON, hit(zone=SKY)),  # an ignore zone's box
        (ON, Verdict("notify", None, PATH, None)),
        (ON, Verdict("notify", None, None, PERSON)),
    ],
)
async def test_what_does_not_start_a_visit(settings: DetectionSettings, verdict: Verdict) -> None:
    rig = Rig()
    rig.door.on_hit(CTX, PORCH, settings, verdict, None)
    assert not rig.door.up("porch") and rig.door._tasks == set()
    assert not starts_visit(verdict, settings)


async def test_a_refusal_is_noted_and_no_tv_taking_it_ends_the_visit() -> None:
    rig = Rig()
    rig.casts.refuse = "no_tvs"
    rig.door.on_hit(CTX, PORCH, ON, hit(), None)
    await rig.settle()
    assert rig.details() == [("cast", "refused", False, "Not cast: no_tvs")]
    assert not rig.door.up("porch")

    # The person still there: no second try until the door has been empty 30 s.
    rig.casts.refuse = None
    rig.door.on_hit(CTX, PORCH, ON, hit(), None)
    assert len(rig.casts.sent) == 1 and rig.door._tasks == set()

    rig.now += timedelta(seconds=GONE_AFTER_S)
    rig.casts.outcome = "skipped"  # the TV was busy: skipped, and the cast's own row says so
    rig.door.on_hit(CTX, PORCH, ON, hit(), None)
    await rig.settle()
    assert len(rig.casts.sent) == 2
    assert len(rig.activity.entries) == 1 and rig.casts.stopped == []
    assert not rig.door.up("porch")


async def test_a_failure_never_escapes_and_a_dead_activity_log_costs_nothing() -> None:
    rig = Rig()
    rig.casts.boom = True
    rig.door.on_hit(CTX, PORCH, ON, hit(), None)
    await rig.settle()
    assert not rig.door.up("porch") and rig.activity.entries == []

    rig.casts.boom = False
    rig.activity.fail = True
    rig.now += timedelta(seconds=GONE_AFTER_S)
    rig.door.on_hit(CTX, PORCH, ON, hit(), None)
    await rig.settle()
    assert rig.casts.stopped == ["n2"] and not rig.door.up("porch")


def test_the_cast_settings_take_only_tv_ids() -> None:
    assert DetectionSettings().cast_live is False and DetectionSettings().cast_tvs == []
    ok = DetectionSettings(cast_tvs=["0b6a8c1e-2f3d-4a5b-9c7d-1e2f3a4b5c6d"])
    assert ok.cast_tvs == ["0b6a8c1e-2f3d-4a5b-9c7d-1e2f3a4b5c6d"]
    with pytest.raises(ValidationError):
        DetectionSettings(cast_tvs=["../etc"])
    with pytest.raises(ValidationError):
        DetectionSettings(cast_tvs=[f"tv{i}" for i in range(17)])


def test_who_a_cast_sender_is_in_camera_activity() -> None:
    assert [sender_actor(s) for s in ("owner", "jerv", "motion", "workflow:x", "debug")] == [
        "owner",
        "jerv",
        "motion",
        "task",
        "owner",
    ]


class _Sidecar:
    pass


def _view(tvs: list[TvOutcome], sender: str = "jerv") -> CastView:
    return CastView("n1", sender, "Porch · live", "", 300, NOW, None, tvs)


async def test_every_live_cast_writes_one_activity_row() -> None:
    activity = FakeActivity()
    svc = CastService(None, None, _Sidecar(), activity=activity)  # type: ignore[arg-type]
    view = _view(
        [
            TvOutcome("a", "Living room TV", "shown", "", "c1"),
            TvOutcome("b", "Bedroom TV", "skipped", "something is playing"),
        ]
    )
    await svc._log_live(view, "porch", "Porch", 300, extend=False)
    await svc._log_live(
        _view([TvOutcome("b", "Bedroom TV", "failed", "")]), "porch", "Porch", 65, extend=True
    )
    (first, second) = activity.entries
    assert (first.kind, first.actor, first.action, first.ok) == ("cast", "jerv", "live", True)
    assert first.detail == "On Living room TV for 5:00; Bedroom TV: something is playing"
    assert (second.action, second.ok, second.detail) == (
        "extend",
        False,
        "No TV took it; Bedroom TV: failed",
    )

    activity.fail = True
    await svc._log_live(view, "porch", "Porch", 300, extend=False)  # logged, never raised
    await CastService(None, None, _Sidecar())._log_live(view, "porch", "Porch", 5, extend=False)  # type: ignore[arg-type]


async def test_a_stop_or_the_cap_is_not_undone_while_someone_is_still_there() -> None:
    rig = Rig()

    def stays() -> None:
        rig.door.on_hit(CTX, PORCH, ON, hit("notify"), None)
        if rig.now == NOW + timedelta(seconds=4):
            rig.casts.up.clear()  # the owner pressed Stop

    rig.tick = stays
    rig.door.on_hit(CTX, PORCH, ON, hit(), None)
    await rig.settle()
    for _ in range(10):  # still at the door, alerting every 2 s
        await rig.sleep(2)
    assert len(rig.casts.sent) == 1 and rig.door._tasks == set()
    rig.tick = lambda: None
    rig.now += timedelta(seconds=GONE_AFTER_S)
    rig.door.on_hit(CTX, PORCH, ON, hit(), None)  # a new visit, after the door was empty
    assert rig.door.up("porch")
    await rig.door.aclose()
    assert rig.door._tasks == set()


async def test_handed_on_by_hand_or_by_jerv_is_not_called_off() -> None:
    rig = Rig()

    def more_time() -> None:
        rig.door.on_hit(CTX, PORCH, ON, hit("logged"), None)
        if rig.now == NOW + timedelta(seconds=4):
            # Mid-recast: the old record is gone and the new one not listed yet.
            rig.casts.up.pop("n1")
            rig.casts.handed.add("n1")

    rig.tick = more_time
    rig.door.on_hit(CTX, PORCH, ON, hit(), None)
    await rig.settle()
    assert rig.activity.entries == [] and rig.casts.stopped == []


async def test_a_still_that_will_not_draw_casts_the_plain_card() -> None:
    rig = Rig()
    real = rig.casts.live

    async def picky(**kw: Any) -> CastView:
        if kw["poster"] is not None:
            rig.casts.sent.append(kw)
            raise CastRefused("bad_picture", status=415)
        return await real(**kw)

    rig.casts.live = picky  # type: ignore[method-assign]
    rig.door.on_hit(CTX, PORCH, ON, hit(), b"not a jpeg")
    await rig.settle()
    assert [k["poster"] for k in rig.casts.sent] == [b"not a jpeg", None]
    assert rig.casts.stopped == ["n2"]


async def test_the_owner_giving_the_door_more_time_is_the_owners_row() -> None:
    activity = FakeActivity()
    svc = CastService(None, None, _Sidecar(), activity=activity)  # type: ignore[arg-type]
    up = [TvOutcome("a", "Living room TV", "shown", "", "c1")]
    await svc._log_live(_view(up, "motion"), "porch", "Porch", 300, extend=True, actor="owner")
    (row,) = activity.entries
    assert (row.actor, row.action) == ("owner", "extend")


def test_the_service_remembers_which_live_casts_were_handed_on() -> None:
    svc = CastService(None, None, _Sidecar())  # type: ignore[arg-type]
    up = LiveUp("n1", "porch", "Porch", "motion", NOW, {"a": "c1", "b": "c2"}, {})
    svc._live["n1"] = up
    assert svc._forget_live({"a"}, "n2") == [] and svc.handed_on("n1")
    assert not svc.handed_on("n2")
    for i in range(70):
        svc._live[f"x{i}"] = dc_replace(up, notice_id=f"x{i}", casts={"z": "c"})
        svc._forget_live({"z"}, f"y{i}")
    assert not svc.handed_on("n1") and svc.handed_on("x69")
