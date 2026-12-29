"""The Android app's location routes, and the owner's sharing switch.

docs/plans/ANDROID_APP_PLAN.md wave L (`locations/appsource.py`).

`/locations/app/*` is the phone's own: it answers only on the owner site, where
`OwnerDeviceGuard` has matched the request's client certificate to an enrolled, confirmed,
unrevoked phone and left it in the scope. No session is involved, as with the sign-in mint:
the phone's key is the owner's credential in the app, and its background tracker has no
cookie. Each call then works as the owner, the one principal the phone stands for; the fix
writes themselves run subject-pinned (`device_context`) as the OwnTracks ingest's do.

`/locations/sharing` is the owner's, from any signed-in owner session.
"""

import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal, cast

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from jbrain.api.deps import AuthRepoDep, OwnerDep
from jbrain.api.notes import ctx_for
from jbrain.api.settings import SettingsStoreDep
from jbrain.db.session import SessionContext
from jbrain.locations import SqlLocationRepo
from jbrain.locations.appsource import Sharing, SqlAppSource
from jbrain.locations.ingest import OwnTracksLocation, ingest_location
from jbrain.locations.ratelimit import TokenBucket
from jbrain.owner_tunnel.devices import OwnerDeviceInfo
from jbrain.owner_tunnel.guard import STATE_KEY
from jbrain.tile_trackers import ids as tile_ids
from jbrain.tile_trackers.phone_ring import RingChallenges
from jbrain.tile_trackers.sightings import Heard, SqlSightings

log = structlog.get_logger()

phone_router = APIRouter(prefix="/locations/app")
owner_router = APIRouter(prefix="/locations")

MAX_BATCH = 100
MAX_BODY_BYTES = 256 * 1024
# The longest pause the switch takes; past it, "off" says what is meant.
MAX_PAUSE = timedelta(days=7)


def get_app_source(request: Request) -> SqlAppSource:
    return cast(SqlAppSource, request.app.state.location_app_source)


AppSourceDep = Annotated[SqlAppSource, Depends(get_app_source)]


class SharingOut(BaseModel):
    state: Literal["on", "paused", "off"]
    until: str | None
    changed_at: str | None

    @classmethod
    def of(cls, s: Sharing) -> "SharingOut":
        return cls(
            state=s.state,
            until=s.until.isoformat() if s.until else None,
            changed_at=s.changed_at.isoformat() if s.changed_at else None,
        )


class SharingIn(BaseModel):
    state: Literal["on", "paused", "off"]
    until: datetime | None = None

    @model_validator(mode="after")
    def _until_only_for_a_pause(self) -> "SharingIn":
        if (self.state == "paused") != (self.until is not None):
            raise ValueError("until is given for a pause, and only for one")
        if self.until is not None and self.until.tzinfo is None:
            raise ValueError("until needs a time zone")
        return self


def _checked_until(body: SharingIn, now: datetime) -> datetime | None:
    if body.until is None:
        return None
    until = body.until.astimezone(UTC)
    if until <= now:
        raise HTTPException(status_code=422, detail="until is in the past")
    if until - now > MAX_PAUSE:
        raise HTTPException(status_code=422, detail="a pause is at most 7 days; use off")
    return until


@owner_router.get("/sharing")
async def get_sharing(owner: OwnerDep, source: AppSourceDep) -> SharingOut:
    return SharingOut.of(await source.sharing(ctx_for(owner), datetime.now(UTC)))


@owner_router.put("/sharing")
async def put_sharing(body: SharingIn, owner: OwnerDep, source: AppSourceDep) -> SharingOut:
    now = datetime.now(UTC)
    until = _checked_until(body, now)
    return SharingOut.of(await source.set_sharing(ctx_for(owner), body.state, until, now))


class LinkIn(BaseModel):
    subject_id: uuid.UUID | None


@owner_router.put("/app/phones/{owner_device_id}/history", status_code=204)
async def relink_phone(
    owner_device_id: uuid.UUID, body: LinkIn, owner: OwnerDep, source: AppSourceDep
) -> None:
    """Point an app phone at another phone's history, or at none (it starts a new one)."""
    subject_id = str(body.subject_id) if body.subject_id is not None else None
    if not await source.relink(ctx_for(owner), str(owner_device_id), subject_id):
        raise HTTPException(status_code=404, detail="no such phone or free phone history")


# ---- the phone's own -------------------------------------------------------------------


class AppReport(BaseModel):
    """What the phone says about its own tracking. All optional: an older app sends less."""

    model_config = ConfigDict(extra="ignore")

    background_ok: bool | None = None
    precise_ok: bool | None = None
    battery_saver: bool | None = None
    tracking: Literal["on", "paused", "off", "no_permission"] | None = None
    queued: int | None = Field(default=None, ge=0, le=1_000_000)
    app_version: int | None = Field(default=None, ge=0)


class FixesIn(BaseModel):
    model_config = ConfigDict(extra="ignore")

    fixes: list[dict[str, Any]] = Field(default_factory=list, max_length=MAX_BATCH)
    report: AppReport | None = None


class FixesOut(BaseModel):
    sharing: SharingOut
    stored: int
    dropped: int


async def _phone_owner(request: Request, auth: AuthRepoDep) -> tuple[OwnerDeviceInfo, str]:
    device = cast(OwnerDeviceInfo | None, request.scope.get("state", {}).get(STATE_KEY))
    if device is None or not device.confirmed:
        raise HTTPException(status_code=403, detail="only from an enrolled phone")
    owner = await auth.find_active_owner()
    if owner is None:
        raise HTTPException(status_code=409, detail="no owner")
    return device, owner.id


PhoneDep = Annotated[tuple[OwnerDeviceInfo, str], Depends(_phone_owner)]


def _owner_ctx(owner_id: str) -> SessionContext:
    return SessionContext(principal_id=owner_id, principal_kind="owner")


@phone_router.get("/sharing")
async def phone_sharing(phone: PhoneDep, source: AppSourceDep) -> SharingOut:
    _, owner_id = phone
    return SharingOut.of(await source.sharing(_owner_ctx(owner_id), datetime.now(UTC)))


def from_the_tracker(request: Request) -> None:
    """The phone's key also rides any request the app's WebView makes to the box, a guest page's
    too, and a certificate isn't held back the way a SameSite cookie is. A JSON content type
    forces a page's request through a preflight this route never answers, and any page announces
    itself with Origin or Sec-Fetch-Site, which the tracker never sends."""
    kind = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if kind != "application/json":
        raise HTTPException(status_code=415, detail="json only")
    if "origin" in request.headers or "sec-fetch-site" in request.headers:
        raise HTTPException(status_code=403, detail="not the tracker")


async def capped_body(request: Request, limit: int = MAX_BODY_BYTES) -> bytes:
    """The body, refused once it passes `limit`: counted as it arrives, since a chunked
    upload has no length to check first."""
    clen = request.headers.get("content-length")
    if clen is not None and clen.isdigit() and int(clen) > limit:
        raise HTTPException(status_code=413, detail="payload too large")
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > limit:
            raise HTTPException(status_code=413, detail="payload too large")
    return bytes(data)


@phone_router.put("/sharing")
async def phone_set_sharing(body: SharingIn, phone: PhoneDep, source: AppSourceDep) -> SharingOut:
    """The notification's Pause and Resume. The phone's key is the owner's own credential (as
    `mint_session` treats it), so the owner may flip their switch from it as from the PWA."""
    device, owner_id = phone
    now = datetime.now(UTC)
    until = _checked_until(body, now)
    log.info("location.app_sharing", device=device.id, state=body.state)
    return SharingOut.of(await source.set_sharing(_owner_ctx(owner_id), body.state, until, now))


@phone_router.post("/fixes")
async def phone_fixes(request: Request, phone: PhoneDep, source: AppSourceDep) -> FixesOut:
    """Store a batch of the phone's fixes (oldest first, OwnTracks-shaped) and answer with
    the switch, so a phone learns of a pause on its next upload. A batch is validated
    whole before anything is written, and each fix stores idempotently, so a retry after a
    lost answer dedups."""
    device, owner_id = phone
    limiter = cast(TokenBucket, request.app.state.location_rate_limiter)
    if not limiter.allow(f"app:{device.id}"):
        raise HTTPException(status_code=429, detail="rate limited")
    from_the_tracker(request)
    raw = await capped_body(request)
    try:
        body = FixesIn.model_validate_json(raw)
        checked = [OwnTracksLocation.model_validate(item) for item in body.fixes]
    except (ValueError, ValidationError) as exc:
        raise HTTPException(status_code=422, detail="invalid batch") from exc
    if len(body.fixes) > 1 and not limiter.allow(f"app:{device.id}", cost=len(body.fixes) - 1):
        raise HTTPException(status_code=429, detail="rate limited")
    ctx = _owner_ctx(owner_id)
    now = datetime.now(UTC)
    sharing = await source.sharing(ctx, now)
    if body.report is not None:
        await source.save_report(ctx, device.id, body.report.model_dump(exclude_none=True), now)
    kept = [
        item
        for item, fix in zip(body.fixes, checked, strict=True)
        if sharing.allows(datetime.fromtimestamp(fix.tst, UTC))
    ]
    stored = 0
    if kept:
        subject_id = await source.subject_for(ctx, device.id, device.label)
        repo = cast(SqlLocationRepo, request.app.state.location_repo)
        maker = request.app.state.session_maker
        for item in kept:
            # `_type` is the OwnTracks marker the ingest core keys on; the app sends plain fixes.
            if await ingest_location(
                repo,
                maker,
                principal_id=owner_id,
                subject_id=subject_id,
                body={**item, "_type": "location"},
            ):
                stored += 1
    dropped = len(body.fixes) - len(kept)
    log.info("location.app_fixes", device=device.id, stored=stored, dropped=dropped)
    return FixesOut(sharing=SharingOut.of(sharing), stored=stored, dropped=dropped)


# ---- Tiles the phone heard (docs/plans/TILE_TRACKERS_PLAN.md T3) ------------------------

MAX_HEARD = 100
# The bound OwnTracksLocation.tst uses: past it `fromtimestamp` raises.
MAX_TST = 253_402_300_799
# A phone's last fix older than this says little about where it heard a Tile: the hearing is
# kept (the Tile was near the phone) but without a place.
FIX_FRESH = timedelta(minutes=15)
PHONE_PLACE = "Near your phone"


class TileHeardIn(BaseModel):
    model_config = ConfigDict(extra="ignore")

    service_data: str = Field(max_length=64, pattern=r"^[0-9a-fA-F]*$")
    # Unbounded here: Android says 127 for "unknown", which is read as no signal, not refused.
    rssi: int | None = None
    tst: int = Field(ge=0, le=MAX_TST)
    lat: float | None = Field(default=None, ge=-90, le=90)
    lon: float | None = Field(default=None, ge=-180, le=180)
    accuracy_m: float | None = Field(default=None, ge=0, le=100_000)
    fix_tst: int | None = Field(default=None, ge=0, le=MAX_TST)


class TilesHeardIn(BaseModel):
    model_config = ConfigDict(extra="ignore")

    # Checked one by one: a single odd advert must not cost the batch the owner's Tiles in it.
    heard: list[dict[str, Any]] = Field(default_factory=list, max_length=MAX_HEARD)


class TilesHeardOut(BaseModel):
    stored: int
    dropped: int


def _phone_heard(item: TileHeardIn, tile_uuid: str, sharing: Sharing, now: datetime) -> Heard:
    at = min(datetime.fromtimestamp(item.tst, UTC), now)
    fix_at = datetime.fromtimestamp(item.fix_tst, UTC) if item.fix_tst is not None else None
    # The place is the fix's, so the fix too must be from while the switch was on.
    placed = (
        item.lat is not None
        and item.lon is not None
        and fix_at is not None
        and abs(at - fix_at) <= FIX_FRESH
        and sharing.allows(fix_at)
    )
    rssi = item.rssi if item.rssi is not None and -127 <= item.rssi <= 20 else None
    return Heard(
        tile_uuid=tile_uuid,
        source="phone",
        at=at,
        rssi=rssi,
        lat=item.lat if placed else None,
        lon=item.lon if placed else None,
        accuracy_m=item.accuracy_m if placed else None,
        place_name=None if placed else PHONE_PLACE,
    )


# A fix this close to the hearing places it as well as any; past it the phone's trail may
# hold a nearer one (the phone sends its last known fix, which can be minutes stale).
FIX_NEAR = timedelta(minutes=1)
# A trail fix rougher than this (the places' own crossing gate) never displaces one the
# hearing came with: nearer in time but kilometers wide says less.
TRAIL_ACCURACY_M = 100.0


def _fix_gap(item: TileHeardIn, heard: Heard) -> timedelta:
    if heard.lat is None or item.fix_tst is None:
        return timedelta.max
    return abs(heard.at - datetime.fromtimestamp(item.fix_tst, UTC))


async def _placed_by_trail(
    repo: SqlLocationRepo,
    ctx: SessionContext,
    subject_id: str,
    item: TileHeardIn,
    heard: Heard,
    sharing: Sharing,
) -> Heard:
    """The hearing placed by the phone's own stored fix nearest it in time, when that is
    nearer than the one it came with. The phone uploads its fixes before its Tiles, so a
    Tile carried around takes the phone's position even when the hearing came with no fix
    or a stale one (owner, 2026-12-28: "it should be loaded with my phone tile location").
    A trail fix is checked against the switch again (it remembers only the last pause),
    and a rough one never replaces a sharp fix the hearing came with."""
    near = await repo.nearest_fix(
        ctx, subject_id=subject_id, at=heard.at, max_gap_seconds=FIX_FRESH.total_seconds()
    )
    if near is None or timedelta(seconds=near.gap_seconds) >= _fix_gap(item, heard):
        return heard
    if not sharing.allows(near.fix.captured_at):
        return heard
    rough = near.fix.accuracy_m is not None and near.fix.accuracy_m > TRAIL_ACCURACY_M
    if rough and heard.lat is not None:
        return heard
    return replace(
        heard,
        lat=near.fix.latitude,
        lon=near.fix.longitude,
        accuracy_m=near.fix.accuracy_m,
        place_name=None,
    )


@phone_router.post("/tiles")
async def phone_tiles(
    request: Request, phone: PhoneDep, source: AppSourceDep, store: SettingsStoreDep
) -> TilesHeardOut:
    """Tile adverts the phone heard, each with the phone's fix at the time. Only the owner's
    own Tiles are kept: each advert is matched against their keys here and the rest dropped,
    so the phone never needs a key and no one else's Tile is stored. A hearing from while the
    location switch was not on is dropped, as a fix is."""
    device, owner_id = phone
    limiter = cast(TokenBucket, request.app.state.location_rate_limiter)
    if not limiter.allow(f"app:{device.id}"):
        raise HTTPException(status_code=429, detail="rate limited")
    from_the_tracker(request)
    raw = await capped_body(request, limit=64 * 1024)
    try:
        body = TilesHeardIn.model_validate_json(raw)
    except (ValueError, ValidationError) as exc:
        raise HTTPException(status_code=422, detail="invalid batch") from exc
    # Each hearing is a key lookup and a write, so a batch costs what its size does, as fixes do.
    if len(body.heard) > 1 and not limiter.allow(f"app:{device.id}", cost=len(body.heard) - 1):
        raise HTTPException(status_code=429, detail="rate limited")
    items: list[TileHeardIn] = []
    for raw_item in body.heard:
        try:
            items.append(TileHeardIn.model_validate(raw_item))
        except ValidationError:
            continue
    ctx = _owner_ctx(owner_id)
    now = datetime.now(UTC)
    sharing = await source.sharing(ctx, now)
    linked = await store.tile_trackers(ctx)
    sightings = cast(SqlSightings, request.app.state.tile_sightings)
    repo = cast(SqlLocationRepo, request.app.state.location_repo)
    subject_id: str | None = None
    stored = 0
    for item in sorted(items, key=lambda h: h.tst):
        if not sharing.allows(datetime.fromtimestamp(item.tst, UTC)):
            continue
        owned = tile_ids.match(item.service_data, linked) if linked else None
        if owned is None:
            continue
        heard = _phone_heard(item, str(owned["tile_uuid"]), sharing, now)
        if _fix_gap(item, heard) > FIX_NEAR:
            subject_id = subject_id or await source.subject_for(ctx, device.id, device.label)
            heard = await _placed_by_trail(repo, ctx, subject_id, item, heard, sharing)
        await sightings.record(ctx, heard)
        stored += 1
    dropped = len(body.heard) - stored
    log.info("location.app_tiles", device=device.id, stored=stored, dropped=dropped)
    return TilesHeardOut(stored=stored, dropped=dropped)


# ---- Ringing a Tile from the phone (docs/plans/TILE_TRACKERS_PLAN.md T4) ---------------
# The phone finds and connects to the Tile itself, for a Tile the box can't hear; the box
# says which device it is and keys the one channel, so the Tile's own key never leaves it.

MAX_FIND = 50


class TileSeenIn(BaseModel):
    model_config = ConfigDict(extra="ignore")

    address: str = Field(pattern=r"^[0-9A-Fa-f]{2}(:[0-9A-Fa-f]{2}){5}$")
    service_data: str = Field(max_length=64, pattern=r"^[0-9a-fA-F]*$")
    rssi: int | None = None


class TileFindIn(BaseModel):
    model_config = ConfigDict(extra="ignore")

    tile_id: str = Field(max_length=64)
    heard: list[TileSeenIn] = Field(default_factory=list, max_length=MAX_FIND)


class TileFindOut(BaseModel):
    address: str
    name: str
    # The box's own for this one ring: the phone opens the channel with them (phone_ring.py).
    rand_a: str
    local_token: str


class ChannelKeyIn(BaseModel):
    model_config = ConfigDict(extra="ignore")

    tile_id: str = Field(max_length=64)
    channel_prefix: int = Field(ge=0, le=255)
    channel_data: str = Field(max_length=26, pattern=r"^([0-9a-fA-F]{2})*$")


class ChannelKeyOut(BaseModel):
    session_key: str


async def _ring_row(
    request: Request, phone: tuple[OwnerDeviceInfo, str], store: Any, tile_id: str
) -> dict[str, str]:
    device, owner_id = phone
    limiter = cast(TokenBucket, request.app.state.location_rate_limiter)
    if not limiter.allow(f"app:{device.id}"):
        raise HTTPException(status_code=429, detail="rate limited")
    rows = await store.tile_trackers(_owner_ctx(owner_id))
    row = next((r for r in rows if r.get("tile_uuid") == tile_id), None)
    if row is None:
        raise HTTPException(status_code=404, detail="no such Tile")
    return row


def _challenges(request: Request) -> RingChallenges:
    return cast(RingChallenges, request.app.state.tile_ring_challenges)


@phone_router.post("/tiles/find")
async def phone_find_tile(
    request: Request, phone: PhoneDep, store: SettingsStoreDep
) -> TileFindOut:
    """Which of the Tiles the phone hears right now is this one, by its key: the phone
    knows no keys, so it sends what it heard and the box names the address. The rest are
    matched against nothing and dropped. 404 when the Tile isn't among them."""
    from_the_tracker(request)
    raw = await capped_body(request, limit=16 * 1024)
    try:
        body = TileFindIn.model_validate_json(raw)
    except (ValueError, ValidationError) as exc:
        raise HTTPException(status_code=422, detail="invalid request") from exc
    row = await _ring_row(request, phone, store, body.tile_id)
    loudest = sorted(body.heard, key=lambda h: -(h.rssi if h.rssi is not None else -128))
    seen = next((h for h in loudest if tile_ids.match(h.service_data, [row]) is not None), None)
    if seen is None:
        raise HTTPException(status_code=404, detail="not heard")
    # A found Tile starts a ring: the ceiling counts rings, not the looking before one.
    device, _owner = phone
    ringing = cast(TokenBucket, request.app.state.phone_ring_limiter)
    if not ringing.allow(f"ring:{device.id}"):
        raise HTTPException(status_code=429, detail="too many rings")
    c = _challenges(request).issue(device.id, body.tile_id)
    return TileFindOut(
        address=seen.address.upper(),
        name=str(row.get("name", "")),
        rand_a=c.rand_a.hex(),
        local_token=c.token.hex(),
    )


@phone_router.post("/tiles/channel-key")
async def phone_tile_channel_key(
    request: Request, phone: PhoneDep, store: SettingsStoreDep
) -> ChannelKeyOut:
    """The key of the one channel the phone opened to a Tile with the box's own randA and
    token from `/tiles/find`, once: enough to ring the Tile over that link, and worthless
    once it closes. 409 without a live find for this Tile."""
    from_the_tracker(request)
    raw = await capped_body(request, limit=4 * 1024)
    try:
        body = ChannelKeyIn.model_validate_json(raw)
    except (ValueError, ValidationError) as exc:
        raise HTTPException(status_code=422, detail="invalid request") from exc
    row = await _ring_row(request, phone, store, body.tile_id)
    device, _owner = phone
    c = _challenges(request).take(device.id, body.tile_id)
    if c is None:
        raise HTTPException(status_code=409, detail="find the Tile first")
    try:
        key = tile_ids.channel_key(
            row["auth_key"],
            c.rand_a,
            bytes.fromhex(body.channel_data),
            body.channel_prefix,
            c.token,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="invalid channel") from exc
    log.info("location.app_tile_channel", device=device.id)
    return ChannelKeyOut(session_key=key.hex())
