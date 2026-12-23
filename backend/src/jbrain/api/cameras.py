"""The PWA's camera surface: status, a live still, aiming, saved views and the activity log
(docs/plans/LAN_CAMERAS_PLAN.md W3a). Owner-only at the router.

The cameras themselves are configured in Settings (`api.camera_settings`); these routes
use them. A move here takes the same path as jerv's `camera_move` (`jbrain.cameras.aim`),
so a nudge from the PWA lands on the same motor step, and is written to the same activity
log with the owner as its actor. A still fetched to show is not logged: the PWA refreshes
it as a preview, and a log of every refresh would bury what jerv looked at.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Literal, cast

import httpx
import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from jbrain.agent.cameratools import record_activity
from jbrain.api.deps import PrincipalDep, owner_only
from jbrain.api.notes import ctx_for
from jbrain.api.settings import SettingsStoreDep
from jbrain.cameras.activity import MAX_PAGE, ActivityEntry, ActivityLog, ActivityRow
from jbrain.cameras.aim import Aimed, aim, describe, pct_of, view_at
from jbrain.cameras.config import MAX_NAME_CHARS, CameraConfig, load_cameras
from jbrain.cameras.thingino import (
    DEFAULT_TIMEOUT_S,
    CameraError,
    MotorRange,
    Position,
    ThinginoCamera,
)
from jbrain.cameras.views import CameraView, CameraViewStore, ViewError
from jbrain.db.session import SessionContext

log = structlog.get_logger()

router = APIRouter(prefix="/cameras", dependencies=[Depends(owner_only)])

# A status probe is a login and two motor reads; a camera that has not answered in this
# long is reported offline rather than holding up the page that lists every camera.
STATUS_TIMEOUT_S = 3.0
# How long a status answer is reused: the PWA may poll the list, and each fresh probe logs
# in to every camera.
STATUS_TTL_S = 10.0


class CameraStatusOut(BaseModel):
    id: str
    name: str
    online: bool
    detail: str
    pan_pct: int | None = None
    tilt_pct: int | None = None
    # The saved view the camera sits at, if any, and the camera's watch view.
    view: str | None = None
    watch_view: str | None = None


class CamerasStatusOut(BaseModel):
    cameras: list[CameraStatusOut]


class MoveIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["nudge", "goto", "home", "where", "view"]
    direction: Literal["left", "right", "up", "down"] | None = None
    amount_pct: float | None = Field(default=None, ge=1, le=100)
    pan_pct: float | None = Field(default=None, ge=0, le=100)
    tilt_pct: float | None = Field(default=None, ge=0, le=100)
    view: str | None = Field(default=None, max_length=MAX_NAME_CHARS * 2)


class PositionOut(BaseModel):
    ok: bool
    detail: str
    pan_pct: int | None = None
    tilt_pct: int | None = None
    view: str | None = None


class ViewOut(BaseModel):
    id: str
    camera_id: str
    name: str
    pan_pct: float
    tilt_pct: float
    is_watch: bool

    @classmethod
    def of(cls, v: CameraView) -> ViewOut:
        return cls(
            id=v.id,
            camera_id=v.camera_id,
            name=v.name,
            pan_pct=v.pan_pct,
            tilt_pct=v.tilt_pct,
            is_watch=v.is_watch,
        )


class ViewsOut(BaseModel):
    views: list[ViewOut]


class ViewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=MAX_NAME_CHARS * 2)
    # Both left out: save where the camera points now.
    pan_pct: float | None = Field(default=None, ge=0, le=100)
    tilt_pct: float | None = Field(default=None, ge=0, le=100)
    watch: bool = False


class ViewPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=MAX_NAME_CHARS * 2)
    pan_pct: float | None = Field(default=None, ge=0, le=100)
    tilt_pct: float | None = Field(default=None, ge=0, le=100)
    watch: bool | None = None


class ActivityOut(BaseModel):
    id: str
    camera_id: str
    camera_name: str
    kind: str
    action: str
    actor: str
    session_id: str | None
    session_title: str | None
    task_id: str | None
    task_name: str | None
    from_pan: float | None
    from_tilt: float | None
    to_pan: float | None
    to_tilt: float | None
    view_name: str | None
    image_id: str | None
    ok: bool
    detail: str
    created_at: datetime

    @classmethod
    def of(cls, r: ActivityRow) -> ActivityOut:
        return cls(**r.__dict__)


class ActivityListOut(BaseModel):
    items: list[ActivityOut]


@dataclass
class _Cached:
    at: float
    status: CameraStatusOut


def _views(request: Request) -> CameraViewStore:
    return cast(CameraViewStore, request.app.state.camera_views)


def _activity(request: Request) -> ActivityLog:
    return cast(ActivityLog, request.app.state.camera_activity)


ViewsDep = Annotated[CameraViewStore, Depends(_views)]
ActivityDep = Annotated[ActivityLog, Depends(_activity)]


def _status_cache(request: Request) -> dict[str, _Cached]:
    cache = getattr(request.app.state, "camera_status_cache", None)
    if cache is None:
        cache = request.app.state.camera_status_cache = {}
    return cast(dict[str, _Cached], cache)


def open_camera(
    request: Request, camera: CameraConfig, *, timeout: float | None = None
) -> ThinginoCamera:
    """A driver session on `camera`. Tests put a fake camera's transport (and a no-wait
    sleep) on app.state; production leaves them unset and httpx dials the LAN."""
    state = request.app.state
    transport = cast(httpx.AsyncBaseTransport | None, getattr(state, "camera_transport", None))
    sleep = cast(Callable[[float], Awaitable[None]] | None, getattr(state, "camera_sleep", None))
    return ThinginoCamera(
        camera.host,
        camera.user,
        camera.password,
        transport=transport,
        timeout=timeout if timeout is not None else DEFAULT_TIMEOUT_S,
        sleep=sleep if sleep is not None else asyncio.sleep,
    )


async def _camera(store: SettingsStoreDep, ctx: SessionContext, camera_id: str) -> CameraConfig:
    for camera in await load_cameras(store, ctx):
        if camera.id == camera_id:
            return camera
    raise HTTPException(404, "no such camera")


def _watch_name(views: list[CameraView]) -> str | None:
    return next((v.name for v in views if v.is_watch), None)


async def _probe(
    request: Request, camera: CameraConfig, views: list[CameraView]
) -> CameraStatusOut:
    base = CameraStatusOut(
        id=camera.id, name=camera.name, online=False, detail="", watch_view=_watch_name(views)
    )
    try:
        async with open_camera(request, camera, timeout=STATUS_TIMEOUT_S) as cam:
            motors = await cam.motor_range()
            pan, tilt = pct_of(await cam.position(), motors)
    except CameraError as exc:
        return base.model_copy(update={"detail": str(exc)})
    at = view_at(views, pan, tilt)
    return base.model_copy(
        update={
            "online": True,
            "pan_pct": pan,
            "tilt_pct": tilt,
            "view": at.name if at else None,
        }
    )


@router.get("")
async def camera_status(
    request: Request,
    principal: PrincipalDep,
    store: SettingsStoreDep,
    views: ViewsDep,
    fresh: bool = False,
) -> CamerasStatusOut:
    """Each camera, online or not, and where it points: a short login and two motor reads
    each, all at once, reused for a few seconds so a polling page stays cheap."""
    ctx = ctx_for(principal)
    cameras = await load_cameras(store, ctx)
    saved = await views.list(ctx)
    cache = _status_cache(request)
    now = time.monotonic()

    async def one(camera: CameraConfig) -> CameraStatusOut:
        hit = cache.get(camera.id)
        if not fresh and hit is not None and now - hit.at < STATUS_TTL_S:
            return hit.status
        status = await _probe(request, camera, [v for v in saved if v.camera_id == camera.id])
        cache[camera.id] = _Cached(time.monotonic(), status)
        return status

    return CamerasStatusOut(cameras=list(await asyncio.gather(*(one(c) for c in cameras))))


@router.get("/activity")
async def camera_activity(
    principal: PrincipalDep,
    activity: ActivityDep,
    camera_id: str | None = Query(default=None, max_length=64),
    before: datetime | None = None,
    before_id: str | None = Query(default=None, max_length=64),
    limit: int = Query(default=50, ge=1, le=MAX_PAGE),
) -> ActivityListOut:
    """The looks and moves, newest first; page with the last row's `created_at` and `id` as
    `before` and `before_id`, so rows written in the same instant are never skipped."""
    rows = await activity.list(
        ctx_for(principal), camera_id=camera_id, before=before, before_id=before_id, limit=limit
    )
    return ActivityListOut(items=[ActivityOut.of(r) for r in rows])


@router.get("/{camera_id}/still")
async def camera_still(
    camera_id: str, request: Request, principal: PrincipalDep, store: SettingsStoreDep
) -> Response:
    camera = await _camera(store, ctx_for(principal), camera_id)
    try:
        async with open_camera(request, camera) as cam:
            frame = await cam.snapshot()
    except CameraError as exc:
        raise HTTPException(502, f"{camera.name}: {exc}") from exc
    return Response(content=frame, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@router.post("/{camera_id}/move")
async def camera_move(
    camera_id: str,
    body: MoveIn,
    request: Request,
    principal: PrincipalDep,
    store: SettingsStoreDep,
    views: ViewsDep,
    activity: ActivityDep,
) -> PositionOut:
    """Aim a camera from the PWA, the way jerv's `camera_move` does, and log it."""
    ctx = ctx_for(principal)
    camera = await _camera(store, ctx, camera_id)
    saved = await views.list(ctx, camera.id)
    _status_cache(request).pop(camera.id, None)

    def entry(**kw: object) -> ActivityEntry:
        return ActivityEntry(
            camera_id=camera.id,
            camera_name=camera.name,
            kind="move",
            actor="owner",
            action=body.action,
            **kw,  # type: ignore[arg-type]
        )

    try:
        async with open_camera(request, camera) as cam:
            motors = await cam.motor_range()
            # A camera following someone gives way as the owner's move goes out (W3h).
            moved = await aim(
                cam,
                motors,
                body.model_dump(exclude_none=True),
                body.action,
                saved,
                on_send=lambda: yield_follow(request, camera.id),
            )
    except CameraError as exc:
        if body.action != "where":
            await record_activity(activity, ctx, entry(ok=False, detail=str(exc)))
        raise HTTPException(502, f"{camera.name}: {exc}") from exc
    if not isinstance(moved, Aimed):
        here = _pct_or_none(moved.at, motors)
        return PositionOut(ok=False, detail=moved.reason, pan_pct=here[0], tilt_pct=here[1])
    (from_pan, from_tilt), (to_pan, to_tilt) = (
        pct_of(moved.before, motors),
        pct_of(moved.after, motors),
    )
    at = view_at(saved, to_pan, to_tilt)
    if body.action != "where":
        await record_activity(
            activity,
            ctx,
            entry(
                from_pan=from_pan,
                from_tilt=from_tilt,
                to_pan=to_pan,
                to_tilt=to_tilt,
                view_name=at.name if at else None,
            ),
        )
    return PositionOut(
        ok=True,
        detail=f"{camera.name} is at {describe(moved.after, motors)}.",
        pan_pct=to_pan,
        tilt_pct=to_tilt,
        view=at.name if at else None,
    )


def yield_follow(request: Request, camera_id: str) -> None:
    pipeline = getattr(request.app.state, "motion_pipeline", None)
    follow = getattr(pipeline, "follow", None)
    if follow is not None:
        follow.yield_now(camera_id)


def _pct_or_none(position: Position | None, motors: MotorRange) -> tuple[int | None, int | None]:
    return pct_of(position, motors) if position is not None else (None, None)


@router.get("/{camera_id}/views")
async def list_views(
    camera_id: str, principal: PrincipalDep, store: SettingsStoreDep, views: ViewsDep
) -> ViewsOut:
    ctx = ctx_for(principal)
    camera = await _camera(store, ctx, camera_id)
    return ViewsOut(views=[ViewOut.of(v) for v in await views.list(ctx, camera.id)])


@router.post("/{camera_id}/views", status_code=201)
async def create_view(
    camera_id: str,
    body: ViewIn,
    request: Request,
    principal: PrincipalDep,
    store: SettingsStoreDep,
    views: ViewsDep,
) -> ViewOut:
    """Save a view: at the pan/tilt given, or, with neither, where the camera points now."""
    ctx = ctx_for(principal)
    camera = await _camera(store, ctx, camera_id)
    pan, tilt = body.pan_pct, body.tilt_pct
    if pan is None or tilt is None:
        try:
            async with open_camera(request, camera) as cam:
                now_pan, now_tilt = pct_of(await cam.position(), await cam.motor_range())
        except CameraError as exc:
            raise HTTPException(502, f"{camera.name}: {exc}") from exc
        pan = now_pan if pan is None else pan
        tilt = now_tilt if tilt is None else tilt
    try:
        view = await views.create(ctx, camera.id, body.name, pan, tilt, watch=body.watch)
    except ViewError as exc:
        raise HTTPException(422, str(exc)) from exc
    _status_cache(request).pop(camera.id, None)
    return ViewOut.of(view)


async def _own_view(
    views: CameraViewStore, ctx: SessionContext, camera_id: str, view_id: str
) -> None:
    if not any(v.id == view_id for v in await views.list(ctx, camera_id)):
        raise HTTPException(404, "no such view")


@router.patch("/{camera_id}/views/{view_id}")
async def update_view(
    camera_id: str,
    view_id: str,
    body: ViewPatch,
    request: Request,
    principal: PrincipalDep,
    store: SettingsStoreDep,
    views: ViewsDep,
) -> ViewOut:
    ctx = ctx_for(principal)
    camera = await _camera(store, ctx, camera_id)
    await _own_view(views, ctx, camera.id, view_id)
    try:
        view = await views.update(
            ctx,
            view_id,
            name=body.name,
            pan_pct=body.pan_pct,
            tilt_pct=body.tilt_pct,
            watch=body.watch,
        )
    except ViewError as exc:
        raise HTTPException(422, str(exc)) from exc
    if view is None:
        raise HTTPException(404, "no such view")
    _status_cache(request).pop(camera.id, None)
    return ViewOut.of(view)


@router.delete("/{camera_id}/views/{view_id}", status_code=204)
async def delete_view(
    camera_id: str,
    view_id: str,
    request: Request,
    principal: PrincipalDep,
    store: SettingsStoreDep,
    views: ViewsDep,
) -> Response:
    ctx = ctx_for(principal)
    camera = await _camera(store, ctx, camera_id)
    await _own_view(views, ctx, camera.id, view_id)
    await views.delete(ctx, view_id)
    _status_cache(request).pop(camera.id, None)
    return Response(status_code=204)
