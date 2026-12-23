"""Motion, from a trigger to an outcome: the pipeline that runs the rules engine on what a
camera saw, records the event, and raises the alert; and the camera's way back to its
watch view (docs/plans/LAN_CAMERAS_PLAN.md W3b).

A trigger is the box's frame differencer on the camera's small stream (`watcher`, source
`stream`), or the camera's own motion alarm (the webhook). The checks that need no
picture run first, so a camera switched off, aimed away or mid-move costs one position
read and no still. Then the still, the detector where it moved (`detect.ObjectDetector`, or
plain "motion" when the camera's detector is off or the box has none), the zones and rules
(`motion_rules.evaluate`), and one event row. The stream triggers every couple of seconds
while something moves, so a drop from it is recorded once per reason per
`STREAM_DROP_EVERY_S`: a tree in the wind must not write an event every two seconds. A zone
set to tell the owner straight away notifies the phone here; a wake is left pending for the
alert runner (`agent.camera_alerts`), which runs jerv's turn.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, tzinfo
from typing import Literal, Protocol
from zoneinfo import ZoneInfo

import structlog

from jbrain.cameras.activity import ActivityEntry, ActivityLog
from jbrain.cameras.aim import Aimed, aim, pct_of, view_at
from jbrain.cameras.config import CameraConfig
from jbrain.cameras.detect import DetectorUnavailable, ObjectDetector
from jbrain.cameras.follow import ACTOR as FOLLOW_ACTOR
from jbrain.cameras.follow import CameraFollow
from jbrain.cameras.motion_rules import (
    Box,
    Detection,
    DetectionSettings,
    Situation,
    Verdict,
    WatchRule,
    Zone,
    describe_hit,
    evaluate,
    gate,
    motion_in_view,
)
from jbrain.cameras.motion_store import (
    MotionEvent,
    MotionEventStore,
    MotionSettingsStore,
    NewEvent,
    ZoneStore,
)
from jbrain.cameras.packages import PackageWatch, door_view
from jbrain.cameras.thingino import CameraError, MotorRange, Position
from jbrain.cameras.views import CameraView, CameraViewStore
from jbrain.db.session import SessionContext
from jbrain.notify import Notification, NotifyBus, notify_owner

log = structlog.get_logger()

Source = Literal["webhook", "stream", "sound"]
# Have the door agent answer this alert after `wait_s` (DOOR_TALK_PLAN.md A3b).
AnswerDoor = Callable[[SessionContext, CameraConfig, MotionEvent, float], None]
# A zone set to tell the owner straight away: `ref` is the motion event's id. jerv's own
# alerts are `agent.camera_alerts.ALERT_KIND`, whose `ref` is the Camera alerts chat.
NOTIFY_KIND = "camera_motion"
# A move this recent means the picture is still swinging (the camera mutes its own alarm
# while the motors run; this covers the frames just after).
MOVE_SETTLE_S = 8.0
# How often the way back to the watch view is checked.
RETURN_TICK_S = 30.0
# A stream trigger dropped for the same reason as one recorded this recently is not recorded.
STREAM_DROP_EVERY_S = 300.0


# Every verdict the pipeline reaches, with the frame it judged (`door_cast.DoorCast.on_hit`).
OnHit = Callable[[SessionContext, CameraConfig, DetectionSettings, Verdict, bytes | None], None]


class MotionCamera(Protocol):
    """The driver calls the pipeline makes (`ThinginoCamera`, or a test double)."""

    # How long the last move took, command to stop (None before one).
    last_move_s: float | None

    async def __aenter__(self) -> MotionCamera: ...

    async def __aexit__(self, *exc: object) -> None: ...

    async def motor_range(self) -> MotorRange: ...

    async def position(self) -> Position: ...

    async def snapshot(self) -> bytes: ...

    async def move_to(self, x: int, y: int) -> None: ...

    async def move_by(self, dx: int, dy: int) -> None: ...

    async def settle(self, target: Position | None = None) -> Position: ...

    async def home(self, motors: MotorRange) -> Position: ...


CameraFactory = Callable[[CameraConfig], MotionCamera]
# Keeps a still as a camera image and answers its image id (None when it could not).
KeepStill = Callable[[SessionContext, CameraConfig, bytes], Awaitable[str | None]]
Cameras = Callable[[SessionContext], Awaitable[list[CameraConfig]]]
Timezone = Callable[[SessionContext], Awaitable[str | None]]


@dataclass(frozen=True)
class MotionResult:
    verdict: Verdict
    event: MotionEvent | None


def zone_of(name: str | None) -> tzinfo:
    try:
        return ZoneInfo(name) if name else UTC
    except (KeyError, ValueError):
        return UTC


def local_midnight(now: datetime, tz: tzinfo) -> datetime:
    return now.astimezone(tz).replace(hour=0, minute=0, second=0, microsecond=0)


def _watch(views: Sequence[CameraView]) -> CameraView | None:
    return next((v for v in views if v.is_watch), None)


class MotionPipeline:
    def __init__(
        self,
        *,
        settings: MotionSettingsStore,
        zones: ZoneStore,
        events: MotionEventStore,
        views: CameraViewStore,
        activity: ActivityLog,
        cameras: Cameras,
        camera_factory: CameraFactory,
        keep_still: KeepStill,
        detector: ObjectDetector | None = None,
        notify: NotifyBus | None = None,
        timezone: Timezone | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        on_wake: Callable[[], None] | None = None,
        on_hit: OnHit | None = None,
        on_answer: AnswerDoor | None = None,
        packages: PackageWatch | None = None,
        follow: CameraFollow | None = None,
    ) -> None:
        self._packages = packages
        self._follow = follow
        self._settings = settings
        self._zones = zones
        self._events = events
        self._views = views
        self._activity = activity
        self._cameras = cameras
        self._factory = camera_factory
        self._keep = keep_still
        self._detector = detector
        self._notify = notify
        self._timezone = timezone
        self._clock = clock
        self._on_wake = on_wake
        self._on_hit = on_hit
        self._on_answer = on_answer
        # The dwell clock per camera: what has stood in which zone since when. In memory,
        # so a restart starts it over; a dwell is seconds long.
        self._presence: dict[str, dict] = {}
        self._busy: set[str] = set()
        self._dropped: dict[tuple[str, str], datetime] = {}

    @property
    def detector(self) -> ObjectDetector | None:
        return self._detector

    @property
    def follow(self) -> CameraFollow | None:
        return self._follow

    def following(self, camera_id: str) -> bool:
        return self._follow is not None and self._follow.following(camera_id)

    def busy(self, camera_id: str) -> bool:
        return camera_id in self._busy

    async def cameras(self, ctx: SessionContext) -> list[CameraConfig]:
        return await self._cameras(ctx)

    async def camera(self, ctx: SessionContext, camera_id: str) -> CameraConfig | None:
        return next((c for c in await self._cameras(ctx) if c.id == camera_id), None)

    async def _tz(self, ctx: SessionContext) -> tzinfo:
        if self._timezone is None:
            return UTC
        try:
            return zone_of(await self._timezone(ctx))
        except Exception:  # noqa: BLE001 — UTC is a wrong-hour rule, not a lost event
            return UTC

    async def _moving(self, ctx: SessionContext, camera_id: str, now: datetime) -> bool:
        last = await self._activity.list(ctx, camera_id=camera_id, kind="move", limit=1)
        return bool(last) and (now - last[0].created_at).total_seconds() < MOVE_SETTLE_S

    async def trigger(
        self,
        ctx: SessionContext,
        camera: CameraConfig,
        *,
        source: Source,
        frame: bytes | None = None,
        regions: Sequence[Box] | None = None,
        heard: Sequence[Detection] | None = None,
    ) -> MotionResult | None:
        """Run one trigger to its outcome. None when the camera is already mid-trigger: its
        alarm repeats every few seconds while something moves, and the one running covers it.
        `heard` is what the microphone heard (`cameras.ear`): it goes through the zones in
        place of the detector, with the still taken as for motion."""
        if camera.id in self._busy:
            return None
        self._busy.add(camera.id)
        try:
            return await self._run(ctx, camera, source, frame, regions, heard)
        finally:
            self._busy.discard(camera.id)

    async def _run(
        self,
        ctx: SessionContext,
        camera: CameraConfig,
        source: Source,
        frame: bytes | None,
        regions: Sequence[Box] | None,
        heard: Sequence[Detection] | None = None,
    ) -> MotionResult:
        settings = await self._settings.get(ctx, camera.id)
        now = self._clock()
        if not settings.enabled:
            # Not recorded: a camera switched off keeps no events.
            return MotionResult(Verdict("dropped", "disabled"), None)
        tz = await self._tz(ctx)
        views = await self._views.list(ctx, camera.id)
        watch = _watch(views)
        # A follow's own turns are the camera moving, but not for what the microphone heard:
        # a knock is the same sound wherever the camera points.
        hearing_a_follow = heard is not None and self.following(camera.id)
        moving = not hearing_a_follow and await self._moving(ctx, camera.id, now)
        presence = self._presence.get(camera.id, {})
        zones = (
            [z.as_zone() for z in await self._zones.list(ctx, camera.id, watch.id)]
            if watch is not None
            else []
        )
        try:
            async with self._factory(camera) as cam:
                pan, tilt = pct_of(await cam.position(), await cam.motor_range())
                at = view_at(views, pan, tilt)
                situation = Situation(
                    now=now,
                    tz=tz,
                    has_watch_view=watch is not None,
                    # A camera following someone has left its watch view in all but the
                    # motors' last step: the zones drawn there are paused (W3h). Not for
                    # what the microphone heard: the follow went out from the watch view.
                    at_watch_view=watch is not None
                    and (
                        hearing_a_follow
                        or (at is not None and at.id == watch.id and not self.following(camera.id))
                    ),
                    moving=moving,
                    woken_today=await self._events.woken_since(
                        ctx, camera.id, local_midnight(now, tz)
                    ),
                    last_alert=await self._events.last_alerts(
                        ctx, camera.id, now - timedelta(seconds=settings.repeat_s)
                    ),
                    presence=presence,
                )
                stopped = gate(settings, situation)
                if stopped is not None:
                    if stopped == "off_watch_view" and frame is not None:
                        await self._door_glance(ctx, camera, settings, views, at, frame, regions)
                    return await self._record(
                        ctx, camera, source, settings, Verdict("dropped", stopped), None
                    )
                door_only = not any(z.kind == "watch" for z in zones)
                if (
                    door_only
                    and not self._door_looks(settings)
                    and not self._follow_looks(settings)
                ):
                    # Nothing to alert on: no still is taken, and one sent with the alarm
                    # is not kept.
                    return await self._record(
                        ctx, camera, source, settings, Verdict("dropped", "no_zones"), None
                    )
                if frame is None:
                    frame = await cam.snapshot()
        except CameraError as exc:
            log.info("camera.motion_unreachable", camera_id=camera.id, error=str(exc))
            return await self._record(
                ctx, camera, source, settings, Verdict("dropped", "unreachable"), None
            )
        if door_only:
            # No zone to alert on, but the door area is the whole picture (or a zone that
            # is no watch zone): the detector looks only for a package visit, and the
            # event is the plain drop, its still not kept.
            if heard is None and (not regions or motion_in_view(regions, zones)):
                found = await self._detect(camera, frame, regions, settings, zones)
                await self._door_seen(ctx, camera, settings, views, at, found)
                self._spot(ctx, camera, settings, found)
            return await self._record(
                ctx, camera, source, settings, Verdict("dropped", "no_zones"), None
            )
        if heard is not None:
            verdict = evaluate(list(heard), zones, settings, situation)
        elif regions is not None and regions and not motion_in_view(regions, zones):
            verdict = Verdict("dropped", "ignore_zone", presence=presence)
        else:
            detections = await self._detect(camera, frame, regions, settings, zones)
            verdict = evaluate(detections, zones, settings, situation)
            await self._door_seen(ctx, camera, settings, views, at, detections)
            self._spot(ctx, camera, settings, detections)
        self._presence[camera.id] = dict(verdict.presence)
        return await self._record(ctx, camera, source, settings, verdict, frame)

    def _follow_looks(self, settings: DetectionSettings) -> bool:
        return (
            self._follow is not None
            and settings.follow.enabled
            and self._detector is not None
            and settings.detector
        )

    def _spot(
        self,
        ctx: SessionContext,
        camera: CameraConfig,
        settings: DetectionSettings,
        found: Sequence[Detection],
    ) -> None:
        """What the detector saw at the watch view, for a follow to start on (W3h). Never
        fails the trigger."""
        if self._follow is None:
            return
        try:
            self._follow.spotted(ctx, camera, settings, found)
        except Exception:  # noqa: BLE001
            log.warning("camera.follow_start_failed", camera_id=camera.id, exc_info=True)

    def _door_looks(self, settings: DetectionSettings) -> bool:
        return (
            self._packages is not None
            and settings.packages.enabled
            and self._detector is not None
            and settings.detector
        )

    async def _door_seen(
        self,
        ctx: SessionContext,
        camera: CameraConfig,
        settings: DetectionSettings,
        views: Sequence[CameraView],
        at: CameraView | None,
        detections: Sequence[Detection],
    ) -> None:
        """A person at the camera's door view opens or extends a package visit (W3g). Never
        fails the trigger: the motion event stands on its own."""
        if self._packages is None:
            return
        try:
            await self._packages.looked(ctx, camera, views, at, detections, settings)
        except Exception:  # noqa: BLE001
            log.warning("camera.package_sighting_failed", camera_id=camera.id, exc_info=True)

    async def _door_glance(
        self,
        ctx: SessionContext,
        camera: CameraConfig,
        settings: DetectionSettings,
        views: Sequence[CameraView],
        at: CameraView | None,
        frame: bytes,
        regions: Sequence[Box] | None,
    ) -> None:
        """The camera sits at a door view that is not its watch view: no zone alerts there,
        but a person still counts toward a package visit, so the detector looks."""
        if not self._door_looks(settings) or self._detector is None:
            return
        rule = settings.packages
        door = door_view(views, rule)
        if door is None or at is None or door.id != at.id:
            return
        try:
            found = list(await self._detector.detect(frame, regions))
        except DetectorUnavailable:
            return
        await self._door_seen(ctx, camera, settings, views, at, found)

    async def _detect(
        self,
        camera: CameraConfig,
        frame: bytes,
        regions: Sequence[Box] | None,
        settings: DetectionSettings,
        zones: Sequence[Zone],
    ) -> list[Detection]:
        # The motion itself, where it moved if that is known: what a zone watching "motion"
        # hears, and all there is without a detector.
        motion = (
            [Detection("motion", 1.0, r) for r in regions]
            if regions
            else [Detection("motion", 1.0, None)]
        )
        if self._detector is None or not settings.detector:
            return motion
        try:
            found = list(await self._detector.detect(frame, regions))
        except DetectorUnavailable as exc:
            log.info("camera.motion_detector_skipped", camera_id=camera.id, error=str(exc))
            return motion
        if any(
            z.kind == "watch" and isinstance(z.rule, WatchRule) and "motion" in z.rule.classes
            for z in zones
        ):
            found += motion
        return found

    async def _record(
        self,
        ctx: SessionContext,
        camera: CameraConfig,
        source: Source,
        settings: DetectionSettings,
        verdict: Verdict,
        frame: bytes | None,
    ) -> MotionResult:
        # Before the stream's drop limit: a person not yet standing long enough is still a
        # sighting that keeps a door cast up (`door_cast`).
        if self._on_hit is not None:
            try:
                self._on_hit(ctx, camera, settings, verdict, frame)
            except Exception:  # noqa: BLE001 — a hook never costs the event
                log.warning("camera.motion_hook_failed", camera_id=camera.id, exc_info=True)
        if source in ("stream", "sound") and verdict.outcome == "dropped":
            now = self._clock()
            key = (camera.id, verdict.reason or "")
            last = self._dropped.get(key)
            if last is not None and (now - last).total_seconds() < STREAM_DROP_EVERY_S:
                return MotionResult(verdict, None)
            self._dropped[key] = now
        image_id = None
        if frame is not None and (verdict.outcome != "dropped" or settings.keep_dropped_stills):
            try:
                image_id = await self._keep(ctx, camera, frame)
            except Exception:  # noqa: BLE001 — the event stands without its still
                log.warning("camera.motion_still_failed", camera_id=camera.id, exc_info=True)
        det = verdict.detection
        state = {"wake": "pending", "notify": "sent"}.get(verdict.outcome)
        event = await self._events.record(
            ctx,
            NewEvent(
                camera_id=camera.id,
                camera_name=camera.name,
                source=source,
                outcome=verdict.outcome,
                reason=verdict.reason or "",
                zone_id=verdict.zone.id if verdict.zone else None,
                zone_name=verdict.zone.name if verdict.zone else None,
                classes=verdict.classes,
                confidence=det.confidence if det else None,
                box=det.box if det else None,
                quiet=verdict.quiet,
                image_id=image_id,
                alert_state=state,
            ),
        )
        if verdict.outcome == "notify":
            notify_owner(
                self._notify,
                Notification(
                    kind=NOTIFY_KIND,
                    title=camera.name,
                    body=describe_hit(det, verdict.zone),
                    ref=event.id,
                ),
            )
        elif verdict.outcome == "wake" and self._on_wake is not None:
            self._on_wake()
        zone = verdict.zone
        if (
            verdict.outcome in ("wake", "notify")
            and settings.answer_door
            and zone is not None
            and isinstance(zone.rule, WatchRule)
            and zone.rule.answer
            and self._on_answer is not None
        ):
            try:
                self._on_answer(ctx, camera, event, float(settings.answer_wait_s))
            except Exception:  # noqa: BLE001 — the alert stands without the answer
                log.warning("camera.answer_failed", camera_id=camera.id, exc_info=True)
        return MotionResult(verdict, event)

    async def return_to_watch(self, ctx: SessionContext) -> int:
        """Send each camera that was aimed off its watch view, and left there longer than its
        `return_after_s` (or left there by a follow that never came back), back to it; how
        many went. Read from the activity log, so a quiet camera is not polled: the last move
        says where it was left and when."""
        now = self._clock()
        sent = 0
        for camera in await self._cameras(ctx):
            try:
                if await self._return_one(ctx, camera, now):
                    sent += 1
            except Exception:  # noqa: BLE001 — one camera must not stop the others
                log.warning("camera.return_failed", camera_id=camera.id, exc_info=True)
        return sent

    async def _return_one(self, ctx: SessionContext, camera: CameraConfig, now: datetime) -> bool:
        settings = await self._settings.get(ctx, camera.id)
        if not settings.enabled:
            return False
        if self.following(camera.id):
            # The follow brings it back itself, and its moves are its own.
            return False
        views = await self._views.list(ctx, camera.id)
        watch = _watch(views)
        if watch is None:
            return False
        moves = await self._activity.list(ctx, camera_id=camera.id, kind="move", limit=5)
        last = next((m for m in moves if m.ok), None)
        if last is None or last.view_name == watch.name:
            return False
        # A follow that is over but left the camera away (it failed before its own way
        # back) is due home now, whatever the owner's own wait says: nobody aimed it there.
        # Not once anyone else has tried a move since, even one that failed.
        stranded = last.actor == FOLLOW_ACTOR and moves[0] is last
        if not stranded and (
            settings.return_after_s is None
            or (now - last.created_at).total_seconds() < settings.return_after_s
        ):
            return False
        if self._packages is not None and await self._packages.holding(ctx, camera.id, watch.id):
            # A package visit is open at the camera's door view: it stays for the after still.
            return False
        try:
            async with self._factory(camera) as cam:
                motors = await cam.motor_range()
                moved = await aim(cam, motors, {"view": watch.name}, "view", views)
        except CameraError as exc:
            # Not logged as a failed move: it would be the last move, and retried every tick.
            log.info("camera.return_unreachable", camera_id=camera.id, error=str(exc))
            return False
        if not isinstance(moved, Aimed):
            return False
        (fp, ft), (tp, tt) = pct_of(moved.before, motors), pct_of(moved.after, motors)
        await self._activity.record(
            ctx,
            ActivityEntry(
                camera_id=camera.id,
                camera_name=camera.name,
                kind="move",
                actor="motion",
                action="return",
                from_pan=fp,
                from_tilt=ft,
                to_pan=tp,
                to_tilt=tt,
                view_name=watch.name,
                detail=(
                    "back to the watch view: a follow left it away"
                    if stranded
                    else f"back to the watch view after {settings.return_after_s} s"
                ),
            ),
        )
        return True


async def run_return_loop(
    pipeline: MotionPipeline, ctx: SessionContext, *, interval: float = RETURN_TICK_S
) -> None:
    while True:
        try:
            await pipeline.return_to_watch(ctx)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 — one bad tick must not end the loop
            log.warning("camera.return_tick_failed", exc_info=True)
        await asyncio.sleep(interval)
