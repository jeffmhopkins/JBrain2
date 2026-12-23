"""Motion detection's API (docs/plans/LAN_CAMERAS_PLAN.md W3b): each camera's detection
settings, its watch and ignore zones, the motion events and their daily counts, and the
package visits (W3g), all owner-only; and the one route a camera calls itself, its motion webhook.

The webhook is outside the owner's session by necessity (the camera has no cookie), so it
carries its own credential: a token minted here, shown once, stored only as its sha-256,
and sent in a header (`Authorization: Bearer` or `X-Camera-Token`), never the URL, where
logs and proxies keep it. It is also refused from anywhere but the camera's own LAN
address, and never through the tunnel. The address is checked first, against a short-lived
in-memory map of the cameras' hosts, so a stranger on the LAN costs no database read; and
an address refused too often in a minute is refused before anything is looked at. What
Thingino actually sends is unverified until a real camera is tried (plan wave W2): the body
is read only as an optional JPEG still, checked for its declared size before any detector
sees it, and otherwise ignored.
"""

from __future__ import annotations

import asyncio
import time
from collections import OrderedDict, deque
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal, cast

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from jbrain.agent.chat_images import ImageTooLarge, UndecodableImage, image_dimensions
from jbrain.api.client_ip import client_ip, via_tunnel
from jbrain.api.deps import PrincipalDep, owner_only
from jbrain.api.notes import ctx_for
from jbrain.api.settings import SettingsStoreDep
from jbrain.cameras.config import MAX_NAME_CHARS, CameraConfig, load_cameras
from jbrain.cameras.motion import MotionPipeline, local_midnight, zone_of
from jbrain.cameras.motion_rules import (
    MAX_ZONE_POINTS,
    DetectionSettings,
    IgnoreRule,
    WatchRule,
    ZoneKind,
)
from jbrain.cameras.motion_store import (
    MAX_PAGE,
    CameraZone,
    MotionEvent,
    MotionEventStore,
    MotionSettingsStore,
    ZoneError,
    ZoneStore,
    hash_token,
    new_token,
    token_matches,
)
from jbrain.cameras.package_store import CameraPackage, PackageStore
from jbrain.cameras.packages import door_view
from jbrain.cameras.views import CameraViewStore
from jbrain.db.session import SessionContext
from jbrain.queue import SYSTEM_CTX

log = structlog.get_logger()

router = APIRouter(prefix="/cameras", dependencies=[Depends(owner_only)])
hook_router = APIRouter(prefix="/cameras")

# A camera's still is well under this; a body past it is not a still.
MAX_HOOK_BODY = 5 * 1024 * 1024
MAX_COUNT_DAYS = 31
# How long the cameras' hosts are trusted before they are read again: a camera just added,
# or moved to a new address, is heard from within this.
HOSTS_TTL_S = 30.0
# Refusals one address may earn in a window before it is refused unheard.
REFUSALS_PER_WINDOW = 10
REFUSAL_WINDOW_S = 60.0
# Addresses remembered for that count; the oldest go first.
MAX_TRACKED_ADDRESSES = 1024


def _state(request: Request, name: str) -> object:
    found = getattr(request.app.state, name, None)
    if found is None:
        raise HTTPException(503, "motion detection is not running")
    return found


def _settings(request: Request) -> MotionSettingsStore:
    return cast(MotionSettingsStore, _state(request, "camera_motion_settings"))


def _zones(request: Request) -> ZoneStore:
    return cast(ZoneStore, _state(request, "camera_zones"))


def _events(request: Request) -> MotionEventStore:
    return cast(MotionEventStore, _state(request, "camera_motion_events"))


def _views(request: Request) -> CameraViewStore:
    return cast(CameraViewStore, _state(request, "camera_views"))


def _packages(request: Request) -> PackageStore:
    return cast(PackageStore, _state(request, "camera_packages"))


PackagesDep = Annotated[PackageStore, Depends(_packages)]
SettingsDep = Annotated[MotionSettingsStore, Depends(_settings)]
ZonesDep = Annotated[ZoneStore, Depends(_zones)]
EventsDep = Annotated[MotionEventStore, Depends(_events)]
ViewsDep = Annotated[CameraViewStore, Depends(_views)]


async def _camera(store: SettingsStoreDep, ctx: SessionContext, camera_id: str) -> CameraConfig:
    for camera in await load_cameras(store, ctx):
        if camera.id == camera_id:
            return camera
    raise HTTPException(404, "no such camera")


class SettingsOut(BaseModel):
    camera_id: str
    settings: DetectionSettings
    has_webhook: bool
    # Whether the box's object detector answered its last call (None: not asked yet), so the
    # settings screen can say the "detector" switch has nothing behind it.
    detector_ready: bool | None = None
    # Whether the box reads the cameras' streams (the camaudio relay is set up): a package
    # visit's before still comes only from the stream, so without it none is ever checked.
    stream_ready: bool = False
    # The camera's follow now (W3h): None on a box that has no follow (no pipeline).
    follow: FollowOut | None = None


class FollowOut(BaseModel):
    following: bool
    # How it follows: the setting, or views once its moves proved too slow for smooth.
    mode: str
    note: str


def _follow(request: Request, camera_id: str, settings: DetectionSettings) -> FollowOut | None:
    pipeline = getattr(request.app.state, "motion_pipeline", None)
    follow = pipeline.follow if isinstance(pipeline, MotionPipeline) else None
    if follow is None:
        return None
    now = follow.status(camera_id, settings.follow)
    return FollowOut(following=now.following, mode=now.mode, note=now.note)


def _stream_ready(request: Request) -> bool:
    return getattr(request.app.state, "camera_audio", None) is not None


def _detector_ready(request: Request) -> bool | None:
    pipeline = getattr(request.app.state, "motion_pipeline", None)
    detector = pipeline.detector if isinstance(pipeline, MotionPipeline) else None
    if detector is None:
        return False
    ready = getattr(detector, "available", None)
    return ready if isinstance(ready, bool) else None


class TokenOut(BaseModel):
    """The webhook's token, shown this once; the box keeps only its hash."""

    token: str
    path: str


class ZoneOut(BaseModel):
    id: str
    camera_id: str
    view_id: str
    name: str
    kind: ZoneKind
    points: list[tuple[float, float]]
    rule: WatchRule | IgnoreRule

    @classmethod
    def of(cls, z: CameraZone) -> ZoneOut:
        return cls(
            id=z.id,
            camera_id=z.camera_id,
            view_id=z.view_id,
            name=z.name,
            kind=z.kind,
            points=list(z.points),
            rule=z.rule,
        )


class ZonesOut(BaseModel):
    view_id: str | None
    zones: list[ZoneOut]


Point = Annotated[list[float], Field(min_length=2, max_length=2)]


class ZoneIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=MAX_NAME_CHARS * 2)
    kind: ZoneKind
    points: list[Point] = Field(min_length=3, max_length=MAX_ZONE_POINTS)
    # A watch zone's WatchRule or an ignore zone's IgnoreRule, as JSON; left out, the
    # defaults for its kind.
    rule: dict | None = None
    # Left out: the camera's watch view.
    view_id: str | None = None


class ZonePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=MAX_NAME_CHARS * 2)
    points: list[Point] | None = Field(default=None, min_length=3, max_length=MAX_ZONE_POINTS)
    rule: dict | None = None


class EventOut(BaseModel):
    id: str
    camera_id: str
    camera_name: str
    source: str
    outcome: str
    reason: str
    zone_id: str | None
    zone_name: str | None
    classes: list[str]
    confidence: float | None
    box: dict[str, float] | None
    quiet: bool
    image_id: str | None
    alert_state: str | None
    alert_session_id: str | None
    jerv_said: str
    created_at: datetime

    @classmethod
    def of(cls, e: MotionEvent) -> EventOut:
        return cls(**{**e.__dict__, "classes": list(e.classes)})


class EventsOut(BaseModel):
    items: list[EventOut]


class PackageOut(BaseModel):
    """One visit to a camera's door and what it left (W3g): `state` is visit, pending,
    running, left, taken, none, skipped or failed; `reason` says why a visit was skipped."""

    id: str
    camera_id: str
    camera_name: str
    view_id: str | None
    state: str
    reason: str
    before_image_id: str | None
    after_image_id: str | None
    box: dict[str, float] | None
    started_at: datetime
    last_seen_at: datetime
    checked_at: datetime | None
    told_at: datetime | None
    reminded_at: datetime | None
    closed_at: datetime | None
    alert_session_id: str | None
    jerv_said: str
    created_at: datetime

    @classmethod
    def of(cls, p: CameraPackage) -> PackageOut:
        fields = {k: v for k, v in p.__dict__.items() if k != "looked_at"}
        return cls(**fields)


class PackagesOut(BaseModel):
    items: list[PackageOut]


class DayOut(BaseModel):
    day: str
    motion: int
    dropped: int
    logged: int
    notify: int
    wake: int
    # Why motion was dropped, or an alert only logged: reason → count.
    reasons: dict[str, int]


class CountsOut(BaseModel):
    timezone: str
    days: list[DayOut]


def _rule(kind: ZoneKind, raw: dict | None) -> WatchRule | IgnoreRule:
    model: type[WatchRule] | type[IgnoreRule] = WatchRule if kind == "watch" else IgnoreRule
    try:
        return model.model_validate(raw or {})
    except ValueError as exc:
        raise HTTPException(422, f"that {kind} rule doesn't read: {exc}") from exc


@router.get("/{camera_id}/motion/settings")
async def get_settings(
    camera_id: str,
    request: Request,
    principal: PrincipalDep,
    store: SettingsStoreDep,
    motion: SettingsDep,
) -> SettingsOut:
    ctx = ctx_for(principal)
    camera = await _camera(store, ctx, camera_id)
    settings = await motion.get(ctx, camera.id)
    return SettingsOut(
        camera_id=camera.id,
        settings=settings,
        has_webhook=await motion.webhook_hash(ctx, camera.id) is not None,
        detector_ready=_detector_ready(request),
        stream_ready=_stream_ready(request),
        follow=_follow(request, camera.id, settings),
    )


@router.put("/{camera_id}/motion/settings")
async def put_settings(
    camera_id: str,
    body: DetectionSettings,
    request: Request,
    principal: PrincipalDep,
    store: SettingsStoreDep,
    motion: SettingsDep,
    views: ViewsDep,
    zones: ZonesDep,
) -> SettingsOut:
    ctx = ctx_for(principal)
    camera = await _camera(store, ctx, camera_id)
    rule = body.packages
    # A door view or area that names nothing of this camera's would leave the rule on with
    # nothing behind it, so it is refused rather than saved.
    saved_views = await views.list(ctx, camera.id)
    if rule.view_id is not None and not any(v.id == rule.view_id for v in saved_views):
        raise HTTPException(422, "the door view is not one of this camera's saved views")
    if rule.zone_id is not None:
        # The door area is read on the door view's own picture: a zone drawn on another view
        # would mask a place the door view never shows.
        door = door_view(saved_views, rule)
        if door is None or not any(
            z.id == rule.zone_id for z in await zones.list(ctx, camera.id, door.id)
        ):
            raise HTTPException(422, "the door area is not one of the door view's zones")
    saved = await motion.put(ctx, camera.id, body)
    return SettingsOut(
        camera_id=camera.id,
        settings=saved,
        has_webhook=await motion.webhook_hash(ctx, camera.id) is not None,
        detector_ready=_detector_ready(request),
        stream_ready=_stream_ready(request),
        follow=_follow(request, camera.id, saved),
    )


@router.post("/{camera_id}/motion/webhook")
async def mint_webhook(
    camera_id: str, principal: PrincipalDep, store: SettingsStoreDep, motion: SettingsDep
) -> TokenOut:
    """A new token for the camera's motion webhook; the old one stops working."""
    ctx = ctx_for(principal)
    camera = await _camera(store, ctx, camera_id)
    token = new_token()
    await motion.set_webhook_hash(ctx, camera.id, hash_token(token))
    return TokenOut(token=token, path=f"/api/cameras/{camera.id}/motion-hook")


@router.delete("/{camera_id}/motion/webhook", status_code=204)
async def drop_webhook(
    camera_id: str, principal: PrincipalDep, store: SettingsStoreDep, motion: SettingsDep
) -> Response:
    ctx = ctx_for(principal)
    camera = await _camera(store, ctx, camera_id)
    await motion.set_webhook_hash(ctx, camera.id, None)
    return Response(status_code=204)


@router.post("/{camera_id}/motion/clear-today")
async def clear_today(
    camera_id: str,
    principal: PrincipalDep,
    store: SettingsStoreDep,
    events: EventsDep,
) -> dict[str, int]:
    ctx = ctx_for(principal)
    camera = await _camera(store, ctx, camera_id)
    tz = zone_of(await store.owner_timezone(ctx))
    since = local_midnight(datetime.now(UTC), tz)
    return {"cleared": await events.clear_today(ctx, camera.id, since)}


async def _view_id(
    views: CameraViewStore, ctx: SessionContext, camera_id: str, want: str | None
) -> str | None:
    saved = await views.list(ctx, camera_id)
    if want is not None:
        if not any(v.id == want for v in saved):
            raise HTTPException(404, "no such view")
        return want
    return next((v.id for v in saved if v.is_watch), None)


@router.get("/{camera_id}/zones")
async def list_zones(
    camera_id: str,
    principal: PrincipalDep,
    store: SettingsStoreDep,
    views: ViewsDep,
    zones: ZonesDep,
    view_id: str | None = Query(default=None, max_length=64),
) -> ZonesOut:
    """A view's zones: the watch view's unless another is named."""
    ctx = ctx_for(principal)
    camera = await _camera(store, ctx, camera_id)
    vid = await _view_id(views, ctx, camera.id, view_id)
    if vid is None:
        return ZonesOut(view_id=None, zones=[])
    return ZonesOut(
        view_id=vid, zones=[ZoneOut.of(z) for z in await zones.list(ctx, camera.id, vid)]
    )


@router.post("/{camera_id}/zones", status_code=201)
async def create_zone(
    camera_id: str,
    body: ZoneIn,
    principal: PrincipalDep,
    store: SettingsStoreDep,
    views: ViewsDep,
    zones: ZonesDep,
) -> ZoneOut:
    ctx = ctx_for(principal)
    camera = await _camera(store, ctx, camera_id)
    vid = await _view_id(views, ctx, camera.id, body.view_id)
    if vid is None:
        raise HTTPException(422, "save a watch view first: zones are drawn on it")
    try:
        made = await zones.create(
            ctx, camera.id, vid, body.name, body.kind, body.points, _rule(body.kind, body.rule)
        )
    except ZoneError as exc:
        raise HTTPException(422, str(exc)) from exc
    return ZoneOut.of(made)


async def _own_zone(
    zones: ZoneStore, ctx: SessionContext, camera_id: str, zone_id: str
) -> CameraZone:
    found = next((z for z in await zones.list(ctx, camera_id) if z.id == zone_id), None)
    if found is None:
        raise HTTPException(404, "no such zone")
    return found


@router.patch("/{camera_id}/zones/{zone_id}")
async def update_zone(
    camera_id: str,
    zone_id: str,
    body: ZonePatch,
    principal: PrincipalDep,
    store: SettingsStoreDep,
    zones: ZonesDep,
) -> ZoneOut:
    ctx = ctx_for(principal)
    camera = await _camera(store, ctx, camera_id)
    zone = await _own_zone(zones, ctx, camera.id, zone_id)
    rule = _rule(zone.kind, body.rule) if body.rule is not None else None
    try:
        saved = await zones.update(ctx, zone_id, name=body.name, points=body.points, rule=rule)
    except ZoneError as exc:
        raise HTTPException(422, str(exc)) from exc
    if saved is None:
        raise HTTPException(404, "no such zone")
    return ZoneOut.of(saved)


@router.delete("/{camera_id}/zones/{zone_id}", status_code=204)
async def delete_zone(
    camera_id: str,
    zone_id: str,
    principal: PrincipalDep,
    store: SettingsStoreDep,
    zones: ZonesDep,
) -> Response:
    ctx = ctx_for(principal)
    camera = await _camera(store, ctx, camera_id)
    await _own_zone(zones, ctx, camera.id, zone_id)
    await zones.delete(ctx, zone_id)
    return Response(status_code=204)


@router.get("/motion/events")
async def list_events(
    principal: PrincipalDep,
    events: EventsDep,
    camera_id: str | None = Query(default=None, max_length=64),
    outcome: Literal["dropped", "logged", "notify", "wake"] | None = None,
    before: datetime | None = None,
    before_id: str | None = Query(default=None, max_length=64),
    limit: int = Query(default=50, ge=1, le=MAX_PAGE),
) -> EventsOut:
    """Newest first; page with the last row's `created_at` and `id` as `before`/`before_id`."""
    rows = await events.list(
        ctx_for(principal),
        camera_id=camera_id,
        outcome=outcome,
        before=before,
        before_id=before_id,
        limit=limit,
    )
    return EventsOut(items=[EventOut.of(e) for e in rows])


@router.get("/motion/events/{event_id}")
async def get_event(event_id: str, principal: PrincipalDep, events: EventsDep) -> EventOut:
    found = await events.get(ctx_for(principal), event_id)
    if found is None:
        raise HTTPException(404, "no such event")
    return EventOut.of(found)


@router.get("/motion/packages")
async def list_packages(
    principal: PrincipalDep,
    packages: PackagesDep,
    camera_id: str | None = Query(default=None, max_length=64),
    limit: int = Query(default=20, ge=1, le=MAX_PAGE),
) -> PackagesOut:
    """The visits to the cameras' doors, newest first."""
    rows = await packages.list(ctx_for(principal), camera_id=camera_id, limit=limit)
    return PackagesOut(items=[PackageOut.of(p) for p in rows])


@router.get("/motion/packages/{package_id}")
async def get_package(
    package_id: str, principal: PrincipalDep, packages: PackagesDep
) -> PackageOut:
    """One visit: what a package alert opens."""
    found = await packages.get(ctx_for(principal), package_id)
    if found is None:
        raise HTTPException(404, "no such package visit")
    return PackageOut.of(found)


@router.get("/motion/counts")
async def daily_counts(
    principal: PrincipalDep,
    store: SettingsStoreDep,
    events: EventsDep,
    camera_id: str | None = Query(default=None, max_length=64),
    days: int = Query(default=7, ge=1, le=MAX_COUNT_DAYS),
) -> CountsOut:
    """Per day in the owner's time zone, today last: how much motion, and what came of it."""
    ctx = ctx_for(principal)
    tz_name = await store.owner_timezone(ctx) or "UTC"
    tz = zone_of(tz_name)
    since = local_midnight(datetime.now(UTC), tz) - timedelta(days=days - 1)
    by_day: dict[str, DayOut] = {}
    for c in await events.daily_counts(ctx, tz=tz_name, since=since, camera_id=camera_id):
        day = by_day.setdefault(
            c.day,
            DayOut(day=c.day, motion=0, dropped=0, logged=0, notify=0, wake=0, reasons={}),
        )
        day.motion += c.count
        setattr(day, c.outcome, getattr(day, c.outcome) + c.count)
        if c.reason:
            day.reasons[c.reason] = day.reasons.get(c.reason, 0) + c.count
    return CountsOut(timezone=tz_name, days=[by_day[k] for k in sorted(by_day)])


def _presented(request: Request) -> str:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return request.headers.get("x-camera-token", "")


@dataclass
class HookGuard:
    """What the webhook checks before it reads anything: each camera's host, read at most
    once per `HOSTS_TTL_S`, and how often each address was refused lately."""

    hosts: dict[str, str] = field(default_factory=dict)
    read_at: float | None = None
    refusals: OrderedDict[str, deque[float]] = field(default_factory=OrderedDict)
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    async def host_of(self, pipeline: MotionPipeline, camera_id: str) -> str | None:
        async with self._lock:
            now = time.monotonic()
            if self.read_at is None or now - self.read_at >= HOSTS_TTL_S:
                cameras = await pipeline.cameras(SYSTEM_CTX)
                self.hosts = {c.id: c.host for c in cameras}
                self.read_at = now
        return self.hosts.get(camera_id)

    def _recent(self, ip: str, now: float) -> deque[float]:
        seen = self.refusals.get(ip)
        if seen is None:
            return deque()
        while seen and now - seen[0] >= REFUSAL_WINDOW_S:
            seen.popleft()
        return seen

    def limited(self, ip: str) -> bool:
        return len(self._recent(ip, time.monotonic())) >= REFUSALS_PER_WINDOW

    def refused(self, ip: str) -> None:
        now = time.monotonic()
        seen = self._recent(ip, now)
        seen.append(now)
        self.refusals[ip] = seen
        self.refusals.move_to_end(ip)
        while len(self.refusals) > MAX_TRACKED_ADDRESSES:
            self.refusals.popitem(last=False)


def _guard(request: Request) -> HookGuard:
    found = getattr(request.app.state, "camera_hook_guard", None)
    if not isinstance(found, HookGuard):
        found = HookGuard()
        request.app.state.camera_hook_guard = found
    return found


@hook_router.post("/{camera_id}/motion-hook", status_code=202)
async def motion_hook(camera_id: str, request: Request) -> dict[str, str]:
    """The camera's own motion alarm. One answer for every refusal, so the route says
    nothing about which cameras exist; past `REFUSALS_PER_WINDOW` of them an address is
    told to slow down instead, before any check runs."""
    guard = _guard(request)
    ip = client_ip(request) or ""
    if guard.limited(ip):
        raise HTTPException(429, "too many refused")
    try:
        return await _hook(camera_id, request, guard, ip)
    except HTTPException as exc:
        if exc.status_code == 401:
            guard.refused(ip)
        raise


async def _hook(camera_id: str, request: Request, guard: HookGuard, ip: str) -> dict[str, str]:
    refused = HTTPException(401, "not accepted")
    presented = _presented(request)
    if not presented:
        raise refused  # Refused before any read: no token, nothing to look up.
    pipeline = cast(MotionPipeline | None, getattr(request.app.state, "motion_pipeline", None))
    settings = cast(
        MotionSettingsStore | None, getattr(request.app.state, "camera_motion_settings", None)
    )
    if pipeline is None or settings is None or len(camera_id) > 64 or via_tunnel(request):
        raise refused
    if not ip or await guard.host_of(pipeline, camera_id) != ip:
        raise refused
    ctx = SYSTEM_CTX
    if not token_matches(presented, await settings.webhook_hash(ctx, camera_id)):
        raise refused
    # Read fresh once the token holds: the map above may be a few seconds old.
    camera = await pipeline.camera(ctx, camera_id)
    if camera is None or camera.host != ip:
        raise refused
    frame = await _still_in(request)
    result = await pipeline.trigger(ctx, camera, source="webhook", frame=frame)
    if result is None:
        return {"outcome": "busy"}
    return {"outcome": result.verdict.outcome, "reason": result.verdict.reason or ""}


async def _still_in(request: Request) -> bytes | None:
    """A JPEG sent as the body, else None (the box takes its own still). Anything else the
    camera sends is read and dropped, so a large body can't be used to hold the route."""
    kind = request.headers.get("content-type", "").split(";")[0].strip().lower()
    size = 0
    chunks: list[bytes] = []
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_HOOK_BODY:
            raise HTTPException(413, "too large")
        if kind == "image/jpeg":
            chunks.append(chunk)
    body = b"".join(chunks)
    if kind != "image/jpeg" or not body.startswith(b"\xff\xd8"):
        return None
    try:
        # The declared size, from the header alone: a decompression bomb is refused before
        # the detector or the still keeper decodes it, and the box takes its own still.
        await asyncio.to_thread(image_dimensions, body)
    except (UndecodableImage, ImageTooLarge) as exc:
        log.info("camera.motion_hook_still_refused", reason=str(exc))
        return None
    return body
