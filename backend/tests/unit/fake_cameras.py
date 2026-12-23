"""In-memory stand-ins for the camera views and the camera activity log, for the tool and
API tests. The SQL repos behind them are covered against Postgres in
`tests/integration/test_camera_views_activity_pg.py`."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable
from dataclasses import replace
from datetime import UTC, datetime, timedelta

from jbrain.cameras.activity import ActivityEntry, ActivityRow
from jbrain.cameras.views import CameraView, ViewError, bounded, view_name
from jbrain.db.session import SessionContext


class FakeViews:
    def __init__(self) -> None:
        self.rows: list[CameraView] = []

    async def list(self, ctx: SessionContext, camera_id: str | None = None) -> list[CameraView]:
        return [v for v in self.rows if camera_id is None or v.camera_id == camera_id]

    def _unwatch(self, camera_id: str) -> None:
        self.rows = [
            replace(v, is_watch=False) if v.camera_id == camera_id else v for v in self.rows
        ]

    async def create(
        self,
        ctx: SessionContext,
        camera_id: str,
        name: str,
        pan_pct: float,
        tilt_pct: float,
        *,
        watch: bool = False,
    ) -> CameraView:
        name = view_name(name)
        if any(
            v.camera_id == camera_id and v.name.casefold() == name.casefold() for v in self.rows
        ):
            raise ViewError(f"this camera already has a view called {name!r}")
        if watch:
            self._unwatch(camera_id)
        view = CameraView(
            str(uuid.uuid4()), camera_id, name, bounded(pan_pct), bounded(tilt_pct), watch
        )
        self.rows.append(view)
        return view

    async def update(
        self,
        ctx: SessionContext,
        view_id: str,
        *,
        name: str | None = None,
        pan_pct: float | None = None,
        tilt_pct: float | None = None,
        watch: bool | None = None,
    ) -> CameraView | None:
        found = next((v for v in self.rows if v.id == view_id), None)
        if found is None:
            return None
        if watch:
            self._unwatch(found.camera_id)
            found = next(v for v in self.rows if v.id == view_id)
        new = replace(
            found,
            name=view_name(name) if name is not None else found.name,
            pan_pct=bounded(pan_pct) if pan_pct is not None else found.pan_pct,
            tilt_pct=bounded(tilt_pct) if tilt_pct is not None else found.tilt_pct,
            is_watch=watch if watch is not None else found.is_watch,
        )
        self.rows = [new if v.id == view_id else v for v in self.rows]
        return new

    async def delete(self, ctx: SessionContext, view_id: str) -> bool:
        before = len(self.rows)
        self.rows = [v for v in self.rows if v.id != view_id]
        return len(self.rows) < before

    async def forget_cameras(self, ctx: SessionContext, keep: Iterable[str]) -> int:
        kept = set(keep)
        before = len(self.rows)
        self.rows = [v for v in self.rows if v.camera_id in kept]
        return before - len(self.rows)


class FakeActivity:
    def __init__(self, *, fail: bool = False) -> None:
        self.entries: list[ActivityEntry] = []
        self.fail = fail
        self._t0 = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
        # When each entry was written: a minute apart from noon, unless a test sets a clock.
        self.clock: Callable[[], datetime] | None = None
        self.times: list[datetime] = []

    async def record(self, ctx: SessionContext, entry: ActivityEntry) -> str:
        if self.fail:
            raise RuntimeError("database down")
        self.entries.append(entry)
        at = self.clock() if self.clock else self._t0 + timedelta(minutes=len(self.times))
        self.times.append(at)
        return str(len(self.entries))

    async def list(
        self,
        ctx: SessionContext,
        *,
        camera_id: str | None = None,
        before: datetime | None = None,
        before_id: str | None = None,
        kind: str | None = None,
        limit: int = 50,
    ) -> list[ActivityRow]:
        rows = [
            ActivityRow(
                id=str(i + 1),
                camera_id=e.camera_id,
                camera_name=e.camera_name,
                kind=e.kind,
                action=e.action,
                actor=e.actor,
                session_id=e.session_id,
                session_title=None,
                task_id=None,
                task_name=None,
                from_pan=e.from_pan,
                from_tilt=e.from_tilt,
                to_pan=e.to_pan,
                to_tilt=e.to_tilt,
                view_name=e.view_name,
                image_id=e.image_id,
                ok=e.ok,
                detail=e.detail,
                created_at=self.times[i],
            )
            for i, e in enumerate(self.entries)
        ]
        rows = [
            r
            for r in rows
            if (camera_id is None or r.camera_id == camera_id)
            and (kind is None or r.kind == kind)
            and (
                before is None
                or r.created_at < before
                or (before_id is not None and r.created_at == before and int(r.id) < int(before_id))
            )
        ]
        return list(reversed(rows))[:limit]
