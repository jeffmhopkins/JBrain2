"""Package drop-offs: someone comes to the door, leaves a box and goes without knocking
(owner, 2026-12-23; docs/plans/LAN_CAMERAS_PLAN.md W3g).

A visit opens when the motion pipeline sees a person at the camera's door view (its watch
view, or the saved view its `PackageRule` names), keeping the stream's last calm frame from
before they came as the *before* still. Once no person has been seen for the rule's
`gone_after_s`, the camera is read again: only at the door view (a pan/tilt camera that
points elsewhere is skipped, with the reason recorded) and with nobody in the picture. The
*after* still is compared with the before over the door area by frame difference; if
something new stays there, the row is left for jerv's look (`agent.camera_alerts`), a turn
with the closed alert tools and the pair attached, which alone decides whether it is a
package and so whether the owner hears "Package left at Front door". Nothing else is told.

Follow-ups, each off unless switched on: a second line if it is still there after some
hours, and one when a later look finds the door area back as it was before (taken).

The decisions are pure functions; `PackageWatch` holds the per-camera calm frames in
memory (a restart only costs the next visit its before still) and moves the rows along.
"""

from __future__ import annotations

import asyncio
import io
from collections import deque
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Literal

import numpy as np
import structlog
from PIL import Image

from jbrain.cameras.activity import ActivityLog
from jbrain.cameras.aim import pct_of, view_at
from jbrain.cameras.config import CameraConfig
from jbrain.cameras.detect import DetectorUnavailable, ObjectDetector
from jbrain.cameras.framediff import changed_between, mask_of, to_gray
from jbrain.cameras.motion_rules import Box, Detection, DetectionSettings, PackageRule
from jbrain.cameras.motion_store import MotionSettingsStore, ZoneStore
from jbrain.cameras.package_store import CameraPackage, PackageStore
from jbrain.cameras.thingino import CameraError
from jbrain.cameras.views import CameraView, CameraViewStore
from jbrain.db.session import SessionContext
from jbrain.notify import Notification, NotifyBus, notify_owner

if TYPE_CHECKING:
    from jbrain.cameras.motion import MotionCamera

log = structlog.get_logger()

# A package alert, and its follow-ups: `ref` is the package row.
PACKAGE_KIND = "camera_package"
TICK_S = 5.0
# A calm frame is kept this often per camera, and a few of them, newest last.
CALM_EVERY_S = 5.0
CALM_KEPT = 6
# The before still must be at least this much older than the first sighting (the frames just
# before it may already hold the edge of the person) and no older than the cap.
BEFORE_GAP_S = 1.0
BEFORE_MAX_AGE_S = 30 * 60
# A camera moved this recently is still swinging (as `motion.MOVE_SETTLE_S`).
MOVE_SETTLE_S = 8.0
# Someone seen at the door for this long is not a drop-off (a gardener, a party).
MAX_VISIT_S = 30 * 60
# A package still out is looked at this often for the follow-ups, and for this long at most.
LOOK_EVERY_S = 10 * 60
FOLLOW_FOR_S = 24 * 3600
# Under this share of the door area changed, and with no region, nothing was left.
NEW_SHARE = 0.005
# Over this share the whole scene changed (the light, the IR switch): jerv is told so.
SCENE_SHARE = 0.45

Change = Literal["none", "new", "scene"]
Followup = Literal["look", "remind", "close"]

CameraFactory = Callable[[CameraConfig], "MotionCamera"]
KeepStill = Callable[[SessionContext, CameraConfig, bytes], Awaitable[str | None]]
LoadStill = Callable[[SessionContext, str], Awaitable[bytes | None]]
Cameras = Callable[[SessionContext], Awaitable[list[CameraConfig]]]


@dataclass(frozen=True)
class Compared:
    change: Change
    box: Box | None = None
    share: float = 0.0


def gray_of(jpeg: bytes) -> np.ndarray:
    with Image.open(io.BytesIO(jpeg)) as opened:
        rgb = np.asarray(opened.convert("RGB"))
    return to_gray(rgb)


def door_view(views: Sequence[CameraView], rule: PackageRule) -> CameraView | None:
    """The view the door is seen from: the one the rule names, else the watch view. A named
    view since deleted is no door view at all, rather than quietly the watch view."""
    if rule.view_id is not None:
        return next((v for v in views if v.id == rule.view_id), None)
    return next((v for v in views if v.is_watch), None)


def door_area(
    zones: Sequence[tuple[str, str, Sequence[tuple[float, float]]]], rule: PackageRule
) -> list[Sequence[tuple[float, float]]]:
    """The door area's polygons, from (id, kind, points) of the door view's zones: the zone
    the rule names, else every watch zone; none means the whole picture."""
    if rule.zone_id is not None:
        return [p for zid, _kind, p in zones if zid == rule.zone_id]
    return [p for _zid, kind, p in zones if kind == "watch"]


def compare(
    before: np.ndarray,
    after: np.ndarray,
    sensitivity: int,
    area: Sequence[Sequence[tuple[float, float]]] = (),
) -> Compared:
    """What changed between the before and after stills over the door area."""
    mask = mask_of(area) if area else None
    share, boxes = changed_between(before, after, sensitivity, mask)
    if share >= SCENE_SHARE:
        return Compared("scene", None, share)
    if not boxes or share < NEW_SHARE:
        return Compared("none", None, share)
    return Compared("new", boxes[0], share)


def box_area(box: Box) -> list[tuple[float, float]]:
    return [
        (box.x, box.y),
        (box.x + box.w, box.y),
        (box.x + box.w, box.y + box.h),
        (box.x, box.y + box.h),
    ]


def pick_before(
    calm: Sequence[tuple[datetime, bytes]], start: datetime, last_move: datetime | None
) -> tuple[datetime, bytes] | None:
    """The newest calm frame from before the visit, at this view: taken after the camera's
    last move settled, so it shows what the door view showed."""
    for at, frame in reversed(calm):
        if (start - at).total_seconds() < BEFORE_GAP_S:
            continue
        if (start - at).total_seconds() > BEFORE_MAX_AGE_S:
            return None
        if last_move is not None and (at - last_move).total_seconds() < MOVE_SETTLE_S:
            return None
        return at, frame
    return None


def visit_state(
    row: CameraPackage, rule: PackageRule, now: datetime
) -> Literal["on", "over", "too_long"]:
    if (now - row.started_at).total_seconds() >= MAX_VISIT_S:
        return "too_long"
    if (now - row.last_seen_at).total_seconds() >= rule.gone_after_s:
        return "over"
    return "on"


def followup(row: CameraPackage, rule: PackageRule, now: datetime) -> Followup | None:
    """What a package still out needs now: nothing, a look, a look that may remind, or to
    stop being followed (no follow-up on, or a day gone)."""
    told = row.told_at or row.checked_at or row.created_at
    if rule.still_out_after_h is None and not rule.tell_taken:
        return "close"
    if (now - told).total_seconds() >= FOLLOW_FOR_S:
        return "close"
    # One look per LOOK_EVERY_S, whatever it is for: a look the camera could not make (it
    # points elsewhere, someone is there) is tried again then, not every tick.
    if (now - (row.looked_at or told)).total_seconds() < LOOK_EVERY_S and row.looked_at:
        return None
    if (
        rule.still_out_after_h is not None
        and row.reminded_at is None
        and now - told >= timedelta(hours=rule.still_out_after_h)
    ):
        return "remind"
    if not rule.tell_taken:
        return None
    return "look" if (now - (row.looked_at or told)).total_seconds() >= LOOK_EVERY_S else None


def left_line(camera_name: str) -> str:
    return f"Package left at {camera_name}"


def persons(found: Sequence[Detection], settings: DetectionSettings) -> list[Detection]:
    return [d for d in found if d.cls == "person" and d.confidence >= settings.min_confidence]


class PackageWatch:
    def __init__(
        self,
        *,
        store: PackageStore,
        settings: MotionSettingsStore,
        views: CameraViewStore,
        zones: ZoneStore,
        activity: ActivityLog,
        cameras: Cameras,
        camera_factory: CameraFactory,
        keep_still: KeepStill,
        load_still: LoadStill,
        detector: ObjectDetector | None = None,
        notify: NotifyBus | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        on_check: Callable[[], None] | None = None,
    ) -> None:
        self._store = store
        self._settings = settings
        self._views = views
        self._zones = zones
        self._activity = activity
        self._cameras = cameras
        self._factory = camera_factory
        self._keep = keep_still
        self._load = load_still
        self._detector = detector
        self._notify = notify
        self._clock = clock
        self._on_check = on_check
        self._calm: dict[str, deque[tuple[datetime, bytes]]] = {}

    def calm(self, camera_id: str, jpeg: Callable[[], bytes]) -> None:
        """A settled frame with no motion in it, from the stream; `jpeg` encodes it only when
        it is kept."""
        now = self._clock()
        kept = self._calm.setdefault(camera_id, deque(maxlen=CALM_KEPT))
        if kept and (now - kept[-1][0]).total_seconds() < CALM_EVERY_S:
            return
        kept.append((now, jpeg()))

    async def _last_move(self, ctx: SessionContext, camera_id: str) -> datetime | None:
        moves = await self._activity.list(ctx, camera_id=camera_id, kind="move", limit=1)
        return moves[0].created_at if moves else None

    async def sighted(
        self, ctx: SessionContext, camera: CameraConfig, view: CameraView
    ) -> CameraPackage | None:
        """A person at the camera's door view now: the visit goes on, or one opens with the
        last calm frame from before it."""
        now = self._clock()
        open_ = await self._store.visit_of(ctx, camera.id)
        if open_ is not None:
            await self._store.seen(ctx, open_.id, now)
            return open_
        before = pick_before(
            self._calm.get(camera.id, ()), now, await self._last_move(ctx, camera.id)
        )
        image_id = None
        if before is not None:
            try:
                image_id = await self._keep(ctx, camera, before[1])
            except Exception:  # noqa: BLE001 — the visit is still recorded, and skipped later
                log.warning("camera.package_before_failed", camera_id=camera.id, exc_info=True)
        made = await self._store.open_visit(
            ctx,
            camera_id=camera.id,
            camera_name=camera.name,
            view_id=view.id,
            before_image_id=image_id,
            now=now,
        )
        if made is None:  # Opened by another sighting meanwhile.
            return await self._store.visit_of(ctx, camera.id)
        return made

    async def tick(self, ctx: SessionContext) -> int:
        """Move every open row along; how many changed state."""
        rows = await self._store.open_rows(ctx)
        if not rows:
            return 0
        cameras = {c.id: c for c in await self._cameras(ctx)}
        moved = 0
        for row in rows:
            try:
                moved += await self._one(ctx, cameras.get(row.camera_id), row)
            except Exception:  # noqa: BLE001 — one row must not stop the others
                log.warning("camera.package_tick_failed", package_id=row.id, exc_info=True)
        return moved

    async def _one(
        self, ctx: SessionContext, camera: CameraConfig | None, row: CameraPackage
    ) -> int:
        now = self._clock()
        settings = await self._settings.get(ctx, row.camera_id)
        rule = settings.packages
        if camera is None or not settings.enabled or not rule.enabled:
            if row.state == "visit":
                await self._store.update(ctx, row.id, state="skipped", reason="disabled")
            else:
                await self._store.update(ctx, row.id, closed_at=now)
            return 1
        if row.state == "visit":
            phase = visit_state(row, rule, now)
            if phase == "on":
                return 0
            if phase == "too_long":
                await self._store.update(ctx, row.id, state="skipped", reason="person_stayed")
                return 1
            return await self._finish_visit(ctx, camera, row, settings, now)
        due = followup(row, rule, now)
        if due is None:
            return 0
        if due == "close":
            await self._store.update(ctx, row.id, closed_at=now)
            return 1
        return await self._follow(ctx, camera, row, settings, now, remind=due == "remind")

    async def _at_door(
        self, ctx: SessionContext, camera: CameraConfig, row: CameraPackage, rule: PackageRule
    ) -> tuple[bytes | None, str]:
        """A still from the door view now, or why there is none: off the door view (or the
        view gone), still swinging, unreachable, or someone in the picture."""
        views = await self._views.list(ctx, camera.id)
        door = door_view(views, rule)
        if door is None or (row.view_id is not None and door.id != row.view_id):
            return None, "no_door_view"
        last = await self._last_move(ctx, camera.id)
        if last is not None and (self._clock() - last).total_seconds() < MOVE_SETTLE_S:
            return None, "camera_moving"
        try:
            async with self._factory(camera) as cam:
                pan, tilt = pct_of(await cam.position(), await cam.motor_range())
                at = view_at(views, pan, tilt)
                if at is None or at.id != door.id:
                    return None, "off_door_view"
                frame = await cam.snapshot()
        except CameraError as exc:
            log.info("camera.package_unreachable", camera_id=camera.id, error=str(exc))
            return None, "unreachable"
        return frame, ""

    async def _someone(self, frame: bytes, settings: DetectionSettings) -> bool:
        if self._detector is None or not settings.detector:
            return False
        try:
            return bool(persons(await self._detector.detect(frame, None), settings))
        except DetectorUnavailable:
            return False

    async def _area(
        self, ctx: SessionContext, camera_id: str, view_id: str | None, rule: PackageRule
    ) -> list[Sequence[tuple[float, float]]]:
        if view_id is None:
            return []
        zones = await self._zones.list(ctx, camera_id, view_id)
        return door_area([(z.id, z.kind, z.points) for z in zones], rule)

    async def _finish_visit(
        self,
        ctx: SessionContext,
        camera: CameraConfig,
        row: CameraPackage,
        settings: DetectionSettings,
        now: datetime,
    ) -> int:
        if row.before_image_id is None:
            await self._store.update(ctx, row.id, state="skipped", reason="no_before_still")
            return 1
        after, why = await self._at_door(ctx, camera, row, settings.packages)
        if after is None:
            if why == "camera_moving":
                return 0  # Asked again next tick; a visit that never settles runs too long.
            await self._store.update(ctx, row.id, state="skipped", reason=why)
            return 1
        if await self._someone(after, settings):
            await self._store.seen(ctx, row.id, now)
            return 0
        before = await self._load(ctx, row.before_image_id)
        if before is None:
            await self._store.update(ctx, row.id, state="skipped", reason="no_before_still")
            return 1
        area = await self._area(ctx, camera.id, row.view_id, settings.packages)
        got = await asyncio.to_thread(
            compare, gray_of(before), gray_of(after), settings.sensitivity, area
        )
        image_id = await self._keep(ctx, camera, after)
        if got.change == "none":
            await self._store.update(
                ctx,
                row.id,
                state="none",
                reason="nothing_left",
                after_image_id=image_id,
                checked_at=now,
            )
            return 1
        await self._store.update(
            ctx,
            row.id,
            state="pending",
            reason="scene_changed" if got.change == "scene" else "",
            after_image_id=image_id,
            box=got.box,
            checked_at=now,
        )
        if self._on_check is not None:
            self._on_check()
        return 1

    async def _follow(
        self,
        ctx: SessionContext,
        camera: CameraConfig,
        row: CameraPackage,
        settings: DetectionSettings,
        now: datetime,
        *,
        remind: bool,
    ) -> int:
        rule = settings.packages
        now_frame, _why = await self._at_door(ctx, camera, row, rule)
        if now_frame is None or await self._someone(now_frame, settings) or not row.before_image_id:
            await self._store.update(ctx, row.id, looked_at=now)
            return 0
        before = await self._load(ctx, row.before_image_id)
        if before is None:
            await self._store.update(ctx, row.id, closed_at=now)
            return 1
        area = (
            [box_area(Box(**row.box))]
            if row.box
            else await self._area(ctx, camera.id, row.view_id, rule)
        )
        got = await asyncio.to_thread(
            compare, gray_of(before), gray_of(now_frame), settings.sensitivity, area
        )
        if got.change == "none":
            await self._store.update(ctx, row.id, state="taken", looked_at=now, closed_at=now)
            if rule.tell_taken:
                self._tell(camera, row, f"Package taken from {camera.name}")
            return 1
        if remind:
            hours = rule.still_out_after_h or 0
            self._tell(camera, row, f"Package still at {camera.name} ({hours} h)")
            await self._store.update(ctx, row.id, looked_at=now, reminded_at=now)
            return 1
        await self._store.update(ctx, row.id, looked_at=now)
        return 0

    def _tell(self, camera: CameraConfig, row: CameraPackage, line: str) -> None:
        notify_owner(
            self._notify,
            Notification(kind=PACKAGE_KIND, title=camera.name, body=line, ref=row.id),
        )


async def run_package_loop(
    watch: PackageWatch, ctx: SessionContext, *, interval: float = TICK_S
) -> None:
    while True:
        try:
            await watch.tick(ctx)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 — one bad tick must not end the loop
            log.warning("camera.package_loop_failed", exc_info=True)
        await asyncio.sleep(interval)
