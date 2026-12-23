"""In-memory stand-ins for the motion stores, and fake stages for the frame differencer and
the object detector, for the pipeline, alert and API tests. The SQL repos are covered
against Postgres in `tests/integration/test_camera_motion_pg.py`."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Collection, Iterable, Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta

from jbrain.cameras.motion_rules import (
    MAX_ZONES_PER_VIEW,
    Box,
    Detection,
    DetectionSettings,
    IgnoreRule,
    WatchRule,
    ZoneKind,
)
from jbrain.cameras.motion_store import (
    WAKE_EXPIRES_S,
    CameraZone,
    DayCount,
    MotionEvent,
    NewEvent,
    ZoneError,
    zone_name,
    zone_points,
)
from jbrain.cameras.package_store import CHECK_EXPIRES_S, CameraPackage
from jbrain.db.session import SessionContext


class FakeMotionSettings:
    def __init__(self) -> None:
        self.rows: dict[str, DetectionSettings] = {}
        self.hashes: dict[str, str | None] = {}

    async def get(self, ctx: SessionContext, camera_id: str) -> DetectionSettings:
        return self.rows.get(camera_id, DetectionSettings())

    async def put(
        self, ctx: SessionContext, camera_id: str, settings: DetectionSettings
    ) -> DetectionSettings:
        self.rows[camera_id] = settings
        return settings

    async def all(self, ctx: SessionContext) -> dict[str, DetectionSettings]:
        return dict(self.rows)

    async def webhook_hash(self, ctx: SessionContext, camera_id: str) -> str | None:
        return self.hashes.get(camera_id)

    async def set_webhook_hash(
        self, ctx: SessionContext, camera_id: str, digest: str | None
    ) -> None:
        self.hashes[camera_id] = digest

    async def forget_cameras(self, ctx: SessionContext, keep: Iterable[str]) -> int:
        kept = set(keep)
        gone = [c for c in {*self.rows, *self.hashes} if c not in kept]
        for c in gone:
            self.rows.pop(c, None)
            self.hashes.pop(c, None)
        return len(gone)


class FakeZones:
    def __init__(self, view_owner: Callable[[str], str | None] = lambda _v: None) -> None:
        self.rows: list[CameraZone] = []
        # Which camera a view belongs to (the SQL repo reads app.camera_views).
        self.view_owner = view_owner

    async def list(
        self, ctx: SessionContext, camera_id: str, view_id: str | None = None
    ) -> list[CameraZone]:
        return [
            z
            for z in self.rows
            if z.camera_id == camera_id and (view_id is None or z.view_id == view_id)
        ]

    async def create(
        self,
        ctx: SessionContext,
        camera_id: str,
        view_id: str,
        name: str,
        kind: ZoneKind,
        points: Sequence[Sequence[float]],
        rule: WatchRule | IgnoreRule,
    ) -> CameraZone:
        name = zone_name(name)
        clean = zone_points(points)
        if self.view_owner(view_id) not in (None, camera_id):
            raise ZoneError("no such view")
        if any(z.view_id == view_id and z.name.casefold() == name.casefold() for z in self.rows):
            raise ZoneError(f"this view already has a zone called {name!r}")
        if sum(1 for z in self.rows if z.view_id == view_id) >= MAX_ZONES_PER_VIEW:
            raise ZoneError(f"a view keeps at most {MAX_ZONES_PER_VIEW} zones")
        zone = CameraZone(str(uuid.uuid4()), camera_id, view_id, name, kind, tuple(clean), rule)
        self.rows.append(zone)
        return zone

    async def update(
        self,
        ctx: SessionContext,
        zone_id: str,
        *,
        name: str | None = None,
        points: Sequence[Sequence[float]] | None = None,
        rule: WatchRule | IgnoreRule | None = None,
    ) -> CameraZone | None:
        found = next((z for z in self.rows if z.id == zone_id), None)
        if found is None:
            return None
        if rule is not None and isinstance(rule, WatchRule) != (found.kind == "watch"):
            raise ZoneError(f"a {found.kind} zone takes a {found.kind} rule")
        new = replace(
            found,
            name=zone_name(name) if name is not None else found.name,
            points=tuple(zone_points(points)) if points is not None else found.points,
            rule=rule if rule is not None else found.rule,
        )
        self.rows = [new if z.id == zone_id else z for z in self.rows]
        return new

    async def delete(self, ctx: SessionContext, zone_id: str) -> bool:
        before = len(self.rows)
        self.rows = [z for z in self.rows if z.id != zone_id]
        return len(self.rows) < before


class FakeEvents:
    def __init__(self, clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self.rows: list[MotionEvent] = []
        self.clock = clock
        self.finished: list[dict] = []
        # When each wake was claimed, as the SQL repo's `alert_claimed_at`.
        self.claimed_at: dict[str, datetime] = {}

    async def record(self, ctx: SessionContext, event: NewEvent) -> MotionEvent:
        box = event.box
        row = MotionEvent(
            id=str(uuid.uuid4()),
            camera_id=event.camera_id,
            camera_name=event.camera_name,
            source=event.source,
            outcome=event.outcome,
            reason=event.reason,
            zone_id=event.zone_id,
            zone_name=event.zone_name,
            classes=event.classes,
            confidence=event.confidence,
            box={"x": box.x, "y": box.y, "w": box.w, "h": box.h} if box else None,
            quiet=event.quiet,
            image_id=event.image_id,
            alert_state=event.alert_state,
            alert_session_id=None,
            jerv_said="",
            created_at=self.clock(),
        )
        self.rows.append(row)
        return row

    async def get(self, ctx: SessionContext, event_id: str) -> MotionEvent | None:
        return next((e for e in self.rows if e.id == event_id), None)

    async def list(
        self,
        ctx: SessionContext,
        *,
        camera_id: str | None = None,
        outcome: str | None = None,
        before: datetime | None = None,
        before_id: str | None = None,
        limit: int = 50,
        since: datetime | None = None,
        outcomes: Sequence[str] | None = None,
    ) -> list[MotionEvent]:
        rows = [
            e
            for e in reversed(self.rows)
            if (camera_id is None or e.camera_id == camera_id)
            and (outcome is None or e.outcome == outcome)
            and (outcomes is None or e.outcome in outcomes)
            and (
                before is None
                or e.created_at < before
                or (before_id is not None and e.created_at == before and e.id < before_id)
            )
            and (since is None or e.created_at >= since)
        ]
        return rows[:limit]

    async def daily_counts(
        self, ctx: SessionContext, *, tz: str, since: datetime, camera_id: str | None = None
    ) -> list[DayCount]:
        out: dict[tuple[str, str, str], int] = {}
        for e in self.rows:
            if e.created_at < since or (camera_id and e.camera_id != camera_id):
                continue
            key = (e.created_at.date().isoformat(), e.outcome, e.reason)
            out[key] = out.get(key, 0) + 1
        return [DayCount(d, o, r, n) for (d, o, r), n in sorted(out.items())]

    async def woken_since(self, ctx: SessionContext, camera_id: str, since: datetime) -> int:
        return sum(
            1
            for e in self.rows
            if e.camera_id == camera_id and e.outcome == "wake" and e.created_at >= since
        )

    async def last_alerts(
        self, ctx: SessionContext, camera_id: str, since: datetime
    ) -> dict[str, datetime]:
        out: dict[str, datetime] = {}
        for e in self.rows:
            if (
                e.camera_id == camera_id
                and e.outcome in ("notify", "wake")
                and e.zone_id
                and e.created_at >= since
            ):
                out[e.zone_id] = max(out.get(e.zone_id, e.created_at), e.created_at)
        return out

    def _set(self, event_id: str, **kw: object) -> MotionEvent:
        found = next(e for e in self.rows if e.id == event_id)
        new = replace(found, **kw)  # type: ignore[arg-type]
        self.rows = [new if e.id == event_id else e for e in self.rows]
        return new

    async def claim_wake(self, ctx: SessionContext, *, now: datetime) -> MotionEvent | None:
        cutoff = now - timedelta(seconds=WAKE_EXPIRES_S)
        pending = [e for e in self.rows if e.alert_state == "pending" and e.created_at >= cutoff]
        if not pending:
            return None
        self.claimed_at[pending[0].id] = now
        return self._set(pending[0].id, alert_state="running")

    async def reap_wakes(
        self,
        ctx: SessionContext,
        *,
        now: datetime,
        running_for_s: float,
        skip: Collection[str] = (),
    ) -> list[MotionEvent]:
        owed: list[MotionEvent] = []
        for e in list(self.rows):
            if e.alert_state == "pending" and e.created_at < now - timedelta(
                seconds=WAKE_EXPIRES_S
            ):
                done = self._set(e.id, alert_state="expired")
                if not done.quiet:
                    owed.append(done)
            elif e.alert_state == "running" and e.id not in skip:
                since = self.claimed_at.get(e.id, e.created_at)
                if since < now - timedelta(seconds=running_for_s):
                    owed.append(self._set(e.id, alert_state="failed"))
        return owed

    async def finish_alert(
        self,
        ctx: SessionContext,
        event_id: str,
        *,
        state: str,
        session_id: str | None = None,
        said: str = "",
    ) -> None:
        self.finished.append({"id": event_id, "state": state, "session_id": session_id})
        self._set(event_id, alert_state=state, alert_session_id=session_id, jerv_said=said)

    async def clear_today(self, ctx: SessionContext, camera_id: str, since: datetime) -> int:
        before = len(self.rows)
        self.rows = [e for e in self.rows if e.camera_id != camera_id or e.created_at < since]
        return before - len(self.rows)


class FakeDetector:
    """Answers what it is told to, and keeps what it was asked."""

    def __init__(self, found: Sequence[Detection] = ()) -> None:
        self.found = list(found)
        self.calls: list[tuple[bytes, Sequence[Box] | None]] = []

    async def detect(
        self, frame: bytes, regions: Sequence[Box] | None = None
    ) -> Sequence[Detection]:
        self.calls.append((frame, regions))
        return self.found


class FakeMotionFinder:
    """Frame differencing by script: each frame's regions, in order."""

    def __init__(self, script: Sequence[Sequence[Box]]) -> None:
        self.script = list(script)

    def regions(self, gray: object) -> Sequence[Box]:
        return self.script.pop(0) if self.script else []


class FakePackages:
    """`package_store.PackageStore` in memory; the SQL is covered in
    `tests/integration/test_camera_packages_pg.py`."""

    def __init__(self, clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self.rows: list[CameraPackage] = []
        self.clock = clock
        self.claimed_at: dict[str, datetime] = {}

    def _set(self, package_id: str, **kw: object) -> CameraPackage:
        found = next(p for p in self.rows if p.id == package_id)
        new = replace(found, **kw)  # type: ignore[arg-type]
        self.rows = [new if p.id == package_id else p for p in self.rows]
        return new

    async def open_visit(
        self,
        ctx: SessionContext,
        *,
        camera_id: str,
        camera_name: str,
        view_id: str | None,
        before_image_id: str | None,
        now: datetime,
        state: str = "visit",
        reason: str = "",
    ) -> CameraPackage | None:
        if state == "visit" and any(
            p.camera_id == camera_id and p.state == "visit" for p in self.rows
        ):
            return None
        row = CameraPackage(
            id=str(uuid.uuid4()),
            camera_id=camera_id,
            camera_name=camera_name,
            view_id=view_id,
            state=state,
            reason=reason,
            before_image_id=before_image_id,
            after_image_id=None,
            box=None,
            started_at=now,
            last_seen_at=now,
            checked_at=None,
            told_at=None,
            reminded_at=None,
            looked_at=None,
            closed_at=None,
            alert_session_id=None,
            jerv_said="",
            created_at=now,
        )
        self.rows.append(row)
        return row

    async def visit_of(self, ctx: SessionContext, camera_id: str) -> CameraPackage | None:
        return next((p for p in self.rows if p.camera_id == camera_id and p.state == "visit"), None)

    async def seen(self, ctx: SessionContext, package_id: str, now: datetime) -> None:
        found = next(p for p in self.rows if p.id == package_id)
        if found.state == "visit":
            self._set(package_id, last_seen_at=max(found.last_seen_at, now))

    async def open_rows(self, ctx: SessionContext) -> list[CameraPackage]:
        return [p for p in self.rows if p.state in ("visit", "left") and p.closed_at is None]

    async def update(self, ctx: SessionContext, package_id: str, **kw: object) -> None:
        box = kw.pop("box", None)
        changes = {k: v for k, v in kw.items() if v is not None}
        if box is not None:
            changes["box"] = {"x": box.x, "y": box.y, "w": box.w, "h": box.h}  # type: ignore[attr-defined]
        self._set(package_id, **changes)

    async def claim_check(self, ctx: SessionContext, *, now: datetime) -> CameraPackage | None:
        cutoff = now - timedelta(seconds=CHECK_EXPIRES_S)
        pending = [
            p
            for p in self.rows
            if p.state == "pending" and (p.checked_at or p.created_at) >= cutoff
        ]
        if not pending:
            return None
        self.claimed_at[pending[0].id] = now
        return self._set(pending[0].id, state="running")

    async def reap_checks(
        self,
        ctx: SessionContext,
        *,
        now: datetime,
        running_for_s: float,
        skip: Collection[str] = (),
    ) -> list[CameraPackage]:
        gone: list[CameraPackage] = []
        for p in list(self.rows):
            if p.state == "pending" and (p.checked_at or p.created_at) < now - timedelta(
                seconds=CHECK_EXPIRES_S
            ):
                gone.append(self._set(p.id, state="failed", reason="expired"))
            elif p.state == "running" and p.id not in skip:
                since = self.claimed_at.get(p.id, p.created_at)
                if since < now - timedelta(seconds=running_for_s):
                    gone.append(self._set(p.id, state="failed", reason="turn_lost"))
        return gone

    async def finish_check(
        self,
        ctx: SessionContext,
        package_id: str,
        *,
        state: str,
        session_id: str | None,
        said: str,
        told_at: datetime | None,
    ) -> None:
        self._set(
            package_id, state=state, alert_session_id=session_id, jerv_said=said, told_at=told_at
        )

    async def get(self, ctx: SessionContext, package_id: str) -> CameraPackage | None:
        return next((p for p in self.rows if p.id == package_id), None)

    async def list(
        self, ctx: SessionContext, *, camera_id: str | None = None, limit: int = 50
    ) -> list[CameraPackage]:
        rows = [p for p in reversed(self.rows) if camera_id is None or p.camera_id == camera_id]
        return rows[:limit]
