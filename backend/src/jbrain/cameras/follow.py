"""A pan/tilt camera following what it sees, then going back to its watch view (owner,
2026-12-23: "could we have a default position that it's looking at, and then when it has
motion it follows it? ... And then after it times out or whatever it goes back to the home
position"; docs/plans/LAN_CAMERAS_PLAN.md W3h).

The motion pipeline hands every detection it makes at a camera's watch view to `spotted`; a
followed class there (a person, by default) starts a follow. The follow runs in its own task:
it reads the newest frame of the watcher's stream (or a still when there is none), asks the
detector where the followed thing is, and moves so its box comes back toward the middle of
the picture. `Tracker` holds those decisions and does no I/O, so the tests drive it with
boxes and a clock.

Two ways to move (`FollowRule.mode`): *smooth*, a goto by the box's offset scaled by how much
of each axis one picture spans, and *views*, a jump to the saved view nearest where the box
is. Moves are rate-limited, a dead zone round the middle keeps the camera still, and after
each move the stream is not read until the picture settles: the watcher drops its frames and
resets its background, so the camera's own turning is never motion. Zones drawn on the watch
view are paused while it follows (the pipeline treats a following camera as off its watch
view).

It yields at once to the owner or a chat aiming the camera (`yield_now`, called by both move
paths as their move goes out, once `aim` has found it good, with the activity log read
before every move and before the way back as a backstop), and does not start again until
the camera is seen at its watch view. What it sees is also handed to the package watch
(`PackageWatch.looked`): the pipeline doesn't run while it follows, so a delivery driver
first seen out on the street and followed to the door still opens a visit there.

A follow that fails for any reason but a yield tries once to put the camera back on its
watch view; one that can't is left to the box's return loop, which sends home at once a
camera whose last move was the follow's. At shutdown each follow is ended and its camera
sent home, for a few seconds at most. When nothing followed has
been seen for `return_after_s`, or `max_follow_s` is up, it goes back: to the watch view, or
to the door view while a package visit is open there, so the visit's after still is taken
from the same place as its before (the way back to the watch view then waits for the visit,
`PackageWatch.holding`). Every start, move and return is in the camera's activity log as
actor `follow`.

The Pan v3's motors are known only second-hand (roughly 350 ms a step), so the pace is
settings with slow defaults, and each move is timed in the driver (`last_move_s`): a camera
whose moves keep taking longer than `slow_move_s` follows by saved views instead, and its
status says so.
"""

from __future__ import annotations

import asyncio
import math
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Literal

import structlog

from jbrain.cameras.activity import ActivityEntry, ActivityLog
from jbrain.cameras.aim import Aimed, aim, pct_of, view_at
from jbrain.cameras.config import CameraConfig
from jbrain.cameras.detect import DetectorUnavailable, ObjectDetector
from jbrain.cameras.motion_rules import Box, Detection, DetectionSettings, FollowMode, FollowRule
from jbrain.cameras.thingino import PAN_RIGHT, TILT_UP, CameraError, MotorRange
from jbrain.cameras.views import CameraView, CameraViewStore
from jbrain.db.session import SessionContext

if TYPE_CHECKING:
    from jbrain.cameras.motion import MotionCamera
    from jbrain.cameras.motion_store import MotionSettingsStore
    from jbrain.cameras.packages import PackageWatch

log = structlog.get_logger()

ACTOR = "follow"
# How often a follow looks again.
TICK_S = 0.5
# A move goes this share of the way to centring the box: the field of view is a guess, and
# undershooting only costs another move where overshooting swings past the person.
GAIN = 0.8
# A saved view must be this much nearer (percent of travel) than the one the camera sits at
# before views mode jumps to it, so a person between two views doesn't bounce it.
VIEW_MARGIN_PCT = 5.0
# A frame from the stream older than this is not the newest; a still is taken instead.
FRESH_S = 1.5
# After a follow that lost its person or yielded, none starts again for this long; after
# one that ran out of time, for another `max_follow_s`, so someone standing at the door
# isn't followed over and over.
REST_S = 30.0
# Two slow moves in a row, not one: a single long one may be a big jump.
SLOW_MOVES = 2
# At shutdown, how long the box waits for the cameras it was following with to go home.
STOP_HOME_S = 5.0

EndReason = Literal["lost", "timeout"]
# Moves that leave the camera on the view it started from, as far as the stream's calm
# frames go: the watcher keeps none while a follow runs (`PackageWatch._last_move`).
ROUND_TRIP_ACTIONS = frozenset({"follow_start", "follow", "return"})

CameraFactory = Callable[[CameraConfig], "MotionCamera"]


@dataclass(frozen=True)
class Hold:
    """Nothing to do this tick."""


@dataclass(frozen=True)
class MoveTo:
    pan: float
    tilt: float
    view: CameraView | None = None


@dataclass(frozen=True)
class End:
    reason: EndReason


Decision = Hold | MoveTo | End


def _clamp(pct: float) -> float:
    return max(0.0, min(100.0, pct))


def offset(box: Box) -> tuple[float, float]:
    """The box's centre from the middle of the picture, percent of it (right and down +)."""
    cx, cy = box.center
    return cx - 50, cy - 50


def seen_at(box: Box, pan: float, tilt: float, rule: FollowRule) -> tuple[float, float]:
    """Where, in percent of travel, the camera would point to have the box in the middle."""
    dx, dy = offset(box)
    return (
        _clamp(pan + PAN_RIGHT * dx / 100 * rule.fov_pan_pct),
        _clamp(tilt - TILT_UP * dy / 100 * rule.fov_tilt_pct),
    )


def smooth_target(
    box: Box, pan: float, tilt: float, rule: FollowRule
) -> tuple[float, float] | None:
    """The goto that brings the box toward the middle, each axis only past the dead zone;
    None when it is near enough, or the motors are already at their end that way."""
    dx, dy = offset(box)
    want_pan, want_tilt = seen_at(box, pan, tilt, rule)
    to_pan = pan + GAIN * (want_pan - pan) if abs(dx) > rule.dead_zone_pct else pan
    to_tilt = tilt + GAIN * (want_tilt - tilt) if abs(dy) > rule.dead_zone_pct else tilt
    if abs(to_pan - pan) < 0.5 and abs(to_tilt - tilt) < 0.5:
        return None
    return round(to_pan, 1), round(to_tilt, 1)


def _distance(view: CameraView, pan: float, tilt: float) -> float:
    return math.hypot(view.pan_pct - pan, view.tilt_pct - tilt)


def nearest_view(
    box: Box,
    pan: float,
    tilt: float,
    rule: FollowRule,
    views: Sequence[CameraView],
    at: CameraView | None,
) -> CameraView | None:
    """The saved view to jump to, or None to stay: the box is near the middle, the nearest
    view is the one the camera is at, or it isn't nearer by `VIEW_MARGIN_PCT`."""
    dx, dy = offset(box)
    if abs(dx) <= rule.dead_zone_pct and abs(dy) <= rule.dead_zone_pct:
        return None
    if not views:
        return None
    want_pan, want_tilt = seen_at(box, pan, tilt, rule)
    best = min(views, key=lambda v: _distance(v, want_pan, want_tilt))
    here = (
        _distance(at, want_pan, want_tilt)
        if at is not None
        else math.hypot(pan - want_pan, tilt - want_tilt)
    )
    if at is not None and best.id == at.id:
        return None
    if here - _distance(best, want_pan, want_tilt) < VIEW_MARGIN_PCT:
        return None
    return best


def followed(found: Sequence[Detection], rule: FollowRule, min_confidence: float) -> list[Box]:
    return [
        d.box
        for d in found
        if d.box is not None and d.cls in rule.classes and d.confidence >= min_confidence
    ]


@dataclass
class Tracker:
    """One follow's decisions, from the boxes seen and the time: no I/O."""

    rule: FollowRule
    started: float
    pan: float
    tilt: float
    mode: FollowMode = "smooth"
    last_seen: float = field(default=0.0)
    last_move: float = field(default=-math.inf)
    # Where the followed thing was last seen in the picture, to keep to the same one of two.
    point: tuple[float, float] | None = None
    slow: int = 0

    def __post_init__(self) -> None:
        self.last_seen = self.started

    def pick(self, boxes: Sequence[Box]) -> Box | None:
        """The box to follow: nearest where the last one was, else the biggest."""
        if not boxes:
            return None
        if self.point is None:
            return max(boxes, key=lambda b: b.w * b.h)
        px, py = self.point
        return min(boxes, key=lambda b: math.hypot(b.center[0] - px, b.center[1] - py))

    def decide(
        self,
        now: float,
        box: Box | None,
        views: Sequence[CameraView] = (),
        at: CameraView | None = None,
    ) -> Decision:
        if box is not None:
            self.last_seen = now
            self.point = box.center
        if now - self.started >= self.rule.max_follow_s:
            return End("timeout")
        if box is None:
            if now - self.last_seen >= self.rule.return_after_s:
                return End("lost")
            return Hold()
        if now - self.last_move < self.rule.move_every_s:
            return Hold()
        if self.mode == "views":
            view = nearest_view(box, self.pan, self.tilt, self.rule, views, at)
            return Hold() if view is None else MoveTo(view.pan_pct, view.tilt_pct, view)
        target = smooth_target(box, self.pan, self.tilt, self.rule)
        return Hold() if target is None else MoveTo(*target)

    def moved(self, now: float, pan: float, tilt: float, took_s: float | None) -> bool:
        """After a move: where the camera is now, and whether it is too slow for smooth
        following (True the once it switches to views)."""
        self.last_move = now
        # The picture moved under the box: after a smooth move it should be near the middle.
        self.point = (50.0, 50.0) if self.mode == "smooth" else None
        self.pan, self.tilt = pan, tilt
        if self.mode != "smooth" or took_s is None:
            return False
        self.slow = self.slow + 1 if took_s > self.rule.slow_move_s else 0
        if self.slow >= SLOW_MOVES:
            self.mode = "views"
            return True
        return False


@dataclass(frozen=True)
class FollowStatus:
    following: bool
    # How it follows now: the setting, or views after the camera proved too slow.
    mode: FollowMode
    note: str


@dataclass
class _Run:
    ctx: SessionContext
    camera: CameraConfig
    task: asyncio.Task[None]
    started_wall: datetime


def _watch(views: Sequence[CameraView]) -> CameraView | None:
    return next((v for v in views if v.is_watch), None)


class CameraFollow:
    def __init__(
        self,
        *,
        settings: MotionSettingsStore,
        views: CameraViewStore,
        activity: ActivityLog,
        camera_factory: CameraFactory,
        detector: ObjectDetector | None,
        packages: PackageWatch | None = None,
        clock: Callable[[], float] = time.monotonic,
        wall: Callable[[], datetime] = lambda: datetime.now(UTC),
        sleep: Callable[[float], Awaitable[object]] = asyncio.sleep,
        tick_s: float = TICK_S,
    ) -> None:
        self._settings = settings
        self._views = views
        self._activity = activity
        self._factory = camera_factory
        self._detector = detector
        self._packages = packages
        self._clock = clock
        self._wall = wall
        self._sleep = sleep
        self._tick = tick_s
        self._runs: dict[str, _Run] = {}
        # When each camera's last follow move finished, and how long it takes to settle.
        self._moved: dict[str, tuple[float, float]] = {}
        self._frames: dict[str, tuple[float, Callable[[], bytes]]] = {}
        self._rest_until: dict[str, float] = {}
        # Cameras measured too slow to follow smoothly, by how long a move took (this run of
        # the box only: a firmware update may make them quicker).
        self._slow: dict[str, float] = {}
        self._notes: dict[str, str] = {}
        self._slow_notes: dict[str, str] = {}

    def following(self, camera_id: str) -> bool:
        return camera_id in self._runs

    def settling(self, camera_id: str) -> bool:
        """A follow moved this camera so recently that its picture is still swinging."""
        moved = self._moved.get(camera_id)
        return moved is not None and self._clock() - moved[0] < moved[1]

    def offer(self, camera_id: str, encode: Callable[[], bytes]) -> None:
        """The newest frame of a followed camera's stream; `encode` makes its JPEG only if
        the follow reads it."""
        if camera_id in self._runs:
            self._frames[camera_id] = (self._clock(), encode)

    def status(self, camera_id: str, rule: FollowRule) -> FollowStatus:
        slow = self._slow_notes.get(camera_id)
        mode: FollowMode = "views" if camera_id in self._slow else rule.mode
        note = "; ".join(n for n in (slow, self._notes.get(camera_id)) if n)
        return FollowStatus(camera_id in self._runs, mode, note)

    def yield_now(self, camera_id: str) -> None:
        """The owner or a chat is about to aim this camera: stop following at once, with no
        way back (the camera goes where it is sent, and the follow starts again only once
        it is seen at its watch view)."""
        run = self._release(camera_id)
        if run is not None:
            run.task.cancel()

    def _release(self, camera_id: str) -> _Run | None:
        run = self._runs.pop(camera_id, None)
        if run is not None:
            self._frames.pop(camera_id, None)
            self._notes[camera_id] = "Stopped following: you or a chat aimed it"
            self._rest_until[camera_id] = self._clock() + REST_S
        return run

    def spotted(
        self,
        ctx: SessionContext,
        camera: CameraConfig,
        settings: DetectionSettings,
        found: Sequence[Detection],
    ) -> bool:
        """What the pipeline saw at the camera's watch view: a followed class starts a
        follow (True), unless one runs or the last one ended moments ago."""
        rule = settings.follow
        if not rule.enabled or not settings.detector or self._detector is None:
            return False
        if camera.id in self._runs or self._clock() < self._rest_until.get(camera.id, 0.0):
            return False
        boxes = followed(found, rule, settings.min_confidence)
        if not boxes:
            return False
        task = asyncio.create_task(self._follow(ctx, camera, settings, boxes))
        self._runs[camera.id] = _Run(ctx, camera, task, self._wall())
        task.add_done_callback(lambda t: self._done(camera.id, t))
        return True

    def _done(self, camera_id: str, task: asyncio.Task[None]) -> None:
        run = self._runs.get(camera_id)
        if run is not None and run.task is task:
            self._runs.pop(camera_id, None)
            self._frames.pop(camera_id, None)
        if not task.cancelled() and task.exception() is not None:
            log.warning("camera.follow_failed", camera_id=camera_id, error=repr(task.exception()))

    async def stop(self) -> None:
        """At shutdown: end every follow, then try, for a few seconds at most, to send its
        camera home, so a restart doesn't leave one pointing wherever it last looked."""
        runs = list(self._runs.values())
        self._runs.clear()
        for run in runs:
            run.task.cancel()
        await asyncio.gather(*(r.task for r in runs), return_exceptions=True)
        if not runs:
            return
        homes = [self._send_home(r.ctx, r.camera, "the box stopped") for r in runs]
        try:
            await asyncio.wait_for(asyncio.gather(*homes, return_exceptions=True), STOP_HOME_S)
        except TimeoutError:
            log.warning("camera.follow_stop_home_timeout", cameras=[r.camera.id for r in runs])

    async def _send_home(self, ctx: SessionContext, camera: CameraConfig, why: str) -> None:
        """Best effort, after a follow that ended without its own way back: to the watch
        view, on a fresh connection, logged as the follow's return. Never raises."""
        try:
            views = await self._views.list(ctx, camera.id)
            watch = _watch(views)
            if watch is None:
                return
            async with self._factory(camera) as cam:
                motors = await cam.motor_range()
                at = view_at(views, *pct_of(await cam.position(), motors))
                if at is not None and at.id == watch.id:
                    return
                moved = await aim(cam, motors, {"view": watch.name}, "view", views)
        except Exception:  # noqa: BLE001 — the box's return loop tries again (`motion`)
            log.warning("camera.follow_home_failed", camera_id=camera.id, exc_info=True)
            return
        if isinstance(moved, Aimed):
            before, after = pct_of(moved.before, motors), pct_of(moved.after, motors)
            await self._record(ctx, camera, "return", before, after, watch.name, f"back: {why}")

    async def _frame(self, camera_id: str, cam: MotionCamera, rule: FollowRule) -> bytes:
        moved = self._moved.get(camera_id)
        ready = moved[0] + rule.settle_s if moved is not None else -math.inf
        wait = ready - self._clock()
        if wait > 0:
            await self._sleep(wait)
        got = self._frames.get(camera_id)
        if got is not None and got[0] >= ready and self._clock() - got[0] <= FRESH_S:
            return got[1]()
        return await cam.snapshot()

    async def _look(
        self, camera_id: str, cam: MotionCamera, settings: DetectionSettings
    ) -> list[Detection]:
        assert self._detector is not None
        frame = await self._frame(camera_id, cam, settings.follow)
        try:
            return list(await self._detector.detect(frame, None))
        except DetectorUnavailable:
            return []

    async def _at_door(
        self,
        ctx: SessionContext,
        camera: CameraConfig,
        settings: DetectionSettings,
        views: Sequence[CameraView],
        at: CameraView | None,
        found: Sequence[Detection],
    ) -> None:
        """What a follow saw, for the package watch: the pipeline doesn't run while the
        camera follows, so a person followed to the door view is seen there only here.
        Never fails the follow."""
        if self._packages is None or not found:
            return
        try:
            await self._packages.looked(ctx, camera, views, at, found, settings)
        except Exception:  # noqa: BLE001 — the follow goes on without the sighting
            log.warning("camera.follow_sighting_failed", camera_id=camera.id, exc_info=True)

    def _rest(self, camera_id: str, for_s: float = REST_S) -> None:
        self._rest_until[camera_id] = self._clock() + for_s

    async def _moved_by_someone_else(self, ctx: SessionContext, camera_id: str) -> bool:
        """`_someone_else_moved` for a best-effort way home: unknown counts as no."""
        try:
            return await self._someone_else_moved(ctx, camera_id)
        except Exception:  # noqa: BLE001
            return False

    async def _someone_else_moved(self, ctx: SessionContext, camera_id: str) -> bool:
        """The backstop for `yield_now`: a move by anyone but the follow (or the box's own
        way back) since this follow began."""
        run = self._runs.get(camera_id)
        if run is None:
            return True
        moves = await self._activity.list(ctx, camera_id=camera_id, kind="move", limit=3)
        return any(
            m.actor not in (ACTOR, "motion") and m.created_at > run.started_wall for m in moves
        )

    async def _record(
        self,
        ctx: SessionContext,
        camera: CameraConfig,
        action: str,
        before: tuple[float, float],
        after: tuple[float, float],
        view: str | None,
        detail: str = "",
    ) -> None:
        try:
            await self._activity.record(
                ctx,
                ActivityEntry(
                    camera_id=camera.id,
                    camera_name=camera.name,
                    kind="move",
                    actor=ACTOR,
                    action=action,
                    from_pan=before[0],
                    from_tilt=before[1],
                    to_pan=after[0],
                    to_tilt=after[1],
                    view_name=view,
                    detail=detail,
                ),
            )
        except Exception:  # noqa: BLE001 — the log is a record of the move, not part of it
            log.warning("camera.follow_log_failed", camera_id=camera.id, exc_info=True)

    async def _follow(
        self,
        ctx: SessionContext,
        camera: CameraConfig,
        settings: DetectionSettings,
        first: Sequence[Box],
    ) -> None:
        rule = settings.follow
        views = await self._views.list(ctx, camera.id)
        watch = _watch(views)
        if watch is None:
            self._rest(camera.id)
            return
        mode: FollowMode = "views" if camera.id in self._slow else rule.mode
        if mode == "views" and len(views) < 2:
            self._notes[camera.id] = "Can't follow by views: save a view or two in Aim"
            self._rest(camera.id)
            return
        what = " or ".join(rule.classes)
        try:
            async with self._factory(camera) as cam:
                motors = await cam.motor_range()
                pan, tilt = pct_of(await cam.position(), motors)
                start_at = view_at(views, pan, tilt)
                if start_at is None or start_at.id != watch.id:
                    # Aimed away between the pipeline's look and now: a follow only ever
                    # starts from the watch view, the place its way back returns to.
                    self._rest(camera.id)
                    return
                track = Tracker(rule, self._clock(), pan, tilt, mode)
                self._notes[camera.id] = f"Following a {what}"
                await self._record(
                    ctx,
                    camera,
                    "follow_start",
                    (pan, tilt),
                    (pan, tilt),
                    watch.name,
                    f"started following a {what}",
                )
                boxes: Sequence[Box] = first
                while True:
                    at = view_at(views, track.pan, track.tilt)
                    decision = track.decide(self._clock(), track.pick(boxes), views, at)
                    if isinstance(decision, End):
                        await self._finish(ctx, camera, cam, motors, views, watch, track, decision)
                        return
                    if isinstance(decision, MoveTo):
                        if await self._someone_else_moved(ctx, camera.id):
                            self._release(camera.id)
                            return
                        await self._move(ctx, camera, cam, motors, views, track, decision)
                    await self._sleep(self._tick)
                    found = await self._look(camera.id, cam, settings)
                    at = view_at(views, track.pan, track.tilt)
                    await self._at_door(ctx, camera, settings, views, at, found)
                    boxes = followed(found, rule, settings.min_confidence)
        except CameraError as exc:
            log.info("camera.follow_unreachable", camera_id=camera.id, error=str(exc))
            await self._failed(ctx, camera, f"Stopped following: {exc}")
        except Exception as exc:  # noqa: BLE001 — not CancelledError: a yield stays put
            log.warning("camera.follow_crashed", camera_id=camera.id, exc_info=True)
            await self._failed(ctx, camera, f"Stopped following: {exc!r}")

    async def _failed(self, ctx: SessionContext, camera: CameraConfig, note: str) -> None:
        """A follow that ended on an error: it rests, so a flaky camera isn't followed over
        and over, and tries once to go home unless someone else has aimed it."""
        self._notes[camera.id] = note
        self._rest(camera.id)
        if not await self._moved_by_someone_else(ctx, camera.id):
            await self._send_home(ctx, camera, "the follow failed")

    async def _move(
        self,
        ctx: SessionContext,
        camera: CameraConfig,
        cam: MotionCamera,
        motors: MotorRange,
        views: Sequence[CameraView],
        track: Tracker,
        to: MoveTo,
    ) -> None:
        rule = track.rule
        if to.view is not None:
            moved = await aim(cam, motors, {"view": to.view.name}, "view", views)
        else:
            moved = await aim(cam, motors, {"pan_pct": to.pan, "tilt_pct": to.tilt}, "goto")
        if not isinstance(moved, Aimed):
            return
        before, after = pct_of(moved.before, motors), pct_of(moved.after, motors)
        self._moved[camera.id] = (self._clock(), rule.settle_s)
        took = cam.last_move_s
        if track.moved(self._clock(), *after, took):
            self._slow[camera.id] = took or 0.0
            self._slow_notes[camera.id] = (
                f"Too slow to follow smoothly (a move took {took:.1f} s): following by saved views"
                if len(views) >= 2
                else f"Too slow to follow smoothly (a move took {took:.1f} s), and there are"
                " no saved views to follow by"
            )
        at = view_at(views, *after)
        await self._record(ctx, camera, "follow", before, after, at.name if at else None)

    async def _finish(
        self,
        ctx: SessionContext,
        camera: CameraConfig,
        cam: MotionCamera,
        motors: MotorRange,
        views: Sequence[CameraView],
        watch: CameraView,
        track: Tracker,
        end: End,
    ) -> None:
        rule = track.rule
        self._rest(camera.id, rule.max_follow_s if end.reason == "timeout" else REST_S)
        door = await self._door(ctx, camera.id, views)
        home = door or watch
        why = (
            f"lost them for {rule.return_after_s} s"
            if end.reason == "lost"
            else f"followed for {rule.max_follow_s} s"
        )
        self._notes[camera.id] = f"Last follow ended: {why}"
        at = view_at(views, track.pan, track.tilt)
        if at is not None and at.id == home.id:
            return
        if await self._someone_else_moved(ctx, camera.id):
            # Aimed by the owner or a chat since the last move: the camera stays put.
            self._release(camera.id)
            return
        moved = await aim(cam, motors, {"view": home.name}, "view", views)
        if not isinstance(moved, Aimed):
            return
        self._moved[camera.id] = (self._clock(), rule.settle_s)
        before, after = pct_of(moved.before, motors), pct_of(moved.after, motors)
        if door is not None:
            detail = f"to the door view for the package visit: {why}"
            await self._record(ctx, camera, "door", before, after, door.name, detail)
        else:
            await self._record(ctx, camera, "return", before, after, watch.name, f"back: {why}")

    async def _door(
        self, ctx: SessionContext, camera_id: str, views: Sequence[CameraView]
    ) -> CameraView | None:
        """The door view of a package visit open now, where the follow ends instead."""
        if self._packages is None:
            return None
        settings = await self._settings.get(ctx, camera_id)
        if not settings.packages.enabled:
            return None
        try:
            view_id = await self._packages.open_view(ctx, camera_id)
        except Exception:  # noqa: BLE001 — without the visit's view, the follow goes home
            log.warning("camera.follow_door_failed", camera_id=camera_id, exc_info=True)
            return None
        return next((v for v in views if v.id == view_id), None) if view_id else None
