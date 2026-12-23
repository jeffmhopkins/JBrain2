"""A door visit casts itself (docs/plans/LAN_CAMERAS_PLAN.md W3e).

A person in a camera's watch zone, on a camera whose Detection settings have "Cast live when
someone's at the door" on, puts that camera live on the TVs picked there, with no card: the
switch is the owner's standing okay (owner, 2026-12-22). Decided with him: a TV already
playing something is skipped (the sidecar's own gate refuses it, and the phone still gets the
alert), and the picture comes off 30 s after the camera last saw the person, never past
3 minutes.

Only a hit that alerts (notify or wake) starts one, and not when quiet hours sent it to jerv
(quiet hours set to alert as usual cast as usual). A hit the repeat limit held back, or a
person who has not stood long enough yet, only keeps one already up on.
A sighting is the detector's person in a watch zone, whatever the outcome; a sound (A2's
knock or doorbell) is never a sighting. The visit is in memory: after a restart the sidecar
still takes the cast down when its 3 minutes are up. Once the cast is over (off, run out,
stopped by hand), the visit stays until the door has been empty 30 s, so a person still
standing there never brings it straight back.

The pipeline calls `on_hit` and carries on: the cast runs in its own task, so a TV slow to
wake never holds the camera's next trigger. Taking it off by hand, or giving it more time
from the Cameras screen (which recasts it under a new record), ends the visit's hold on it:
the owner has it now.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

import structlog

from jbrain.cameras.activity import ActivityEntry, ActivityLog
from jbrain.cameras.config import CameraConfig
from jbrain.cameras.motion_rules import DetectionSettings, Verdict
from jbrain.cast.screens import UP
from jbrain.cast.service import CastRefused, CastView, LiveUp
from jbrain.db.session import SessionContext

log = structlog.get_logger()

#: Off this long after the last sighting.
GONE_AFTER_S = 30
#: Never up longer than this: the cast's own time, so the sidecar quits it even if the box
#: restarts mid-visit.
MAX_S = 180
#: How often a visit looks at whether the person is still there.
POLL_S = 2.0
SENDER = "motion"


class LiveCasts(Protocol):
    async def live(
        self,
        *,
        sender: str,
        camera_id: str,
        camera_name: str,
        poster: bytes | None,
        seconds: int,
        tv_ids: list[str],
    ) -> CastView: ...

    async def stop(
        self, notice_id: str, tv_ids: list[str] | None = None
    ) -> dict[str, bool] | None: ...

    def live_now(self, now: datetime | None = None) -> list[LiveUp]: ...

    def handed_on(self, notice_id: str) -> bool: ...


@dataclass
class _Visit:
    last_seen: datetime
    notice_id: str | None = None
    #: The cast is over (came off, ran out, was stopped, or never went up), but the person
    #: may still be there: sightings keep it here, so nothing recasts until the door has been
    #: empty `GONE_AFTER_S`. Without this the owner's Stop, or the 3 minute cap, would be
    #: undone by the next alert.
    done: bool = False


def is_sighting(verdict: Verdict) -> bool:
    det = verdict.detection
    return (
        det is not None
        and det.cls == "person"
        and verdict.zone is not None
        and verdict.zone.kind == "watch"
    )


def starts_visit(verdict: Verdict, settings: DetectionSettings) -> bool:
    return (
        settings.cast_live
        and bool(settings.cast_tvs)
        and verdict.outcome in ("notify", "wake")
        and not verdict.quiet
        and is_sighting(verdict)
    )


def _mins(seconds: float) -> str:
    s = max(0, round(seconds))
    return f"{s // 60}:{s % 60:02d}"


class DoorCast:
    def __init__(
        self,
        casts: LiveCasts,
        activity: ActivityLog,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._casts = casts
        self._activity = activity
        self._clock = clock
        self._sleep = sleep
        self._visits: dict[str, _Visit] = {}
        self._tasks: set[asyncio.Task[None]] = set()

    def up(self, camera_id: str) -> bool:
        visit = self._visits.get(camera_id)
        return visit is not None and not visit.done

    async def aclose(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)

    def on_hit(
        self,
        ctx: SessionContext,
        camera: CameraConfig,
        settings: DetectionSettings,
        verdict: Verdict,
        frame: bytes | None,
    ) -> None:
        """What the pipeline calls with every recorded verdict. Never raises, never waits."""
        if not is_sighting(verdict):
            return
        now = self._clock()
        visit = self._visits.get(camera.id)
        if visit is not None and not (
            visit.done and (now - visit.last_seen).total_seconds() >= GONE_AFTER_S
        ):
            visit.last_seen = now
            return
        if not starts_visit(verdict, settings):
            return
        visit = _Visit(last_seen=now)
        self._visits[camera.id] = visit
        task = asyncio.create_task(
            self._run(ctx, camera, list(settings.cast_tvs), frame, visit),
            name=f"door-cast-{camera.id}",
        )
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _run(
        self,
        ctx: SessionContext,
        camera: CameraConfig,
        tv_ids: list[str],
        frame: bytes | None,
        visit: _Visit,
    ) -> None:
        try:
            try:
                try:
                    view = await self._live(camera, tv_ids, frame)
                except CastRefused as exc:
                    if exc.reason != "bad_picture" or frame is None:
                        raise
                    # A still the frame code can't read: the plain card, rather than no cast.
                    view = await self._live(camera, tv_ids, None)
            except CastRefused as exc:
                # The cast's own Activity row is written only once something was cast.
                await self._note(ctx, camera, "refused", False, f"Not cast: {exc.reason}")
                return
            if not any(t.cast_id and t.outcome in UP for t in view.tvs):
                return
            visit.notice_id = view.id
            started = self._clock()
            why = await self._hold(visit, view.id)
            if why is not None:
                ran = _mins((self._clock() - started).total_seconds())
                await self._note(ctx, camera, "off", True, f"Off the TV after {ran}: {why}")
        except Exception:  # noqa: BLE001 — a failed door cast never stops the camera's alerts
            log.warning("camera.door_cast_failed", camera_id=camera.id, exc_info=True)
        finally:
            visit.done = True

    async def _live(
        self, camera: CameraConfig, tv_ids: list[str], poster: bytes | None
    ) -> CastView:
        return await self._casts.live(
            sender=SENDER,
            camera_id=camera.id,
            camera_name=camera.name,
            poster=poster,
            seconds=MAX_S,
            tv_ids=tv_ids,
        )

    async def _hold(self, visit: _Visit, notice_id: str) -> str | None:
        """Keep it up while the person is seen; why it came off, or None when it was handed
        on (more time from the Cameras screen, or jerv's own cast over it) and is not off."""
        until: datetime | None = None
        while True:
            await self._sleep(POLL_S)
            now = self._clock()
            up = next((v for v in self._casts.live_now(now) if v.notice_id == notice_id), None)
            if up is None:
                if until is not None and now >= until:
                    return "its 3 minutes were up"
                if self._casts.handed_on(notice_id):
                    return None
                return "taken off by hand"
            until = up.until
            if (now - visit.last_seen).total_seconds() >= GONE_AFTER_S:
                await self._casts.stop(notice_id)
                return f"nobody seen for {GONE_AFTER_S} s"

    async def _note(
        self, ctx: SessionContext, camera: CameraConfig, action: str, ok: bool, detail: str
    ) -> None:
        try:
            await self._activity.record(
                ctx,
                ActivityEntry(
                    camera_id=camera.id,
                    camera_name=camera.name,
                    kind="cast",
                    actor="motion",
                    action=action,
                    ok=ok,
                    detail=detail[:500],
                ),
            )
        except Exception:  # noqa: BLE001 — the record never fails the visit
            log.warning("camera.door_cast_activity_failed", camera_id=camera.id, exc_info=True)
