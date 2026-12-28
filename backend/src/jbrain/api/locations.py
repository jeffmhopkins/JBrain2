"""Location API: the owner's read-only view of the location slice (Phase 7 Wave 5).

Owner-only and read-only. The phones write fixes through `/owntracks` (a device
session); this surface is where the owner — and only the full owner — reads them
back, for the PWA's three tabs:

- **Devices** — each provisioned device with its last-seen, battery, connection,
  and fix count (identity from the device repo, activity from the fix stream).
- **Timeline** — the geofence-crossing feed ("left / arrived at <place>").
- **Map** — a device's fixes between two timestamps (the Trail / Heat modes).

RLS is the real barrier: every query runs under the owner's full `SessionContext`,
so `app.is_full_owner()` admits the rows and a narrowed/agent session would see
none. The `owner_only` router dependency 403s a non-owner before the DB. Fixes are
trimmed to coordinates + accuracy + battery — never the `raw` jsonb or the
SSID/BSSID metadata, which is location-revealing and stays server-side.
"""

from datetime import UTC, datetime, timedelta
from typing import Literal, cast

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from jbrain.api.deps import PrincipalDep, owner_only
from jbrain.api.location_app import get_app_source
from jbrain.api.notes import ctx_for
from jbrain.api.settings import get_settings_store
from jbrain.citygeocode import CityGeocoder
from jbrain.devices.repo import DeviceInfo, DeviceRepo, SqlDeviceRepo
from jbrain.locations import (
    DeviceActivity,
    Dwell,
    FixPoint,
    PlaceGeofence,
    SqlLocationRepo,
    TimelineEntry,
    devicehealth,
)
from jbrain.locations.appsource import AppLink
from jbrain.locations.digest import DayTrack, Digest, PlaceSeen, PlaceSegment, Trip, compute_digest
from jbrain.locations.presence import Presence, read_owner_presence
from jbrain.locations.visits import Stay, Visit, name_stays, segment
from jbrain.mapplaces import SKIPPED_KINDS, SqlMapPlaces

router = APIRouter(prefix="/locations", dependencies=[Depends(owner_only)])

_DEFAULT_TIMELINE_WINDOW = timedelta(days=30)
_DEFAULT_FIXES_WINDOW = timedelta(days=1)
# Bound a single read so an over-wide window can never stream the whole hypertable
# (the owner can page by narrowing the date range).
_FIXES_LIMIT = 20_000
_TIMELINE_LIMIT = 500
# The digest windows: the weekly view (the default) covers the trailing 7 local days;
# the nightly view the trailing 24h (the owner toggles between them). Compute-on-read,
# so these are read-time spans, not a stored cadence.
_DIGEST_SPANS = {
    "night": timedelta(days=1),
    "week": timedelta(days=7),
    "month": timedelta(days=30),
}
# The home anchor is resolved by name (case-insensitive), exactly as the dwell tools
# resolve nights-away; a saved place named any of these counts as "home".
_HOME_NAMES = ("home",)


def get_location_repo(request: Request) -> SqlLocationRepo:
    return cast(SqlLocationRepo, request.app.state.location_repo)


def get_device_repo(request: Request) -> DeviceRepo:
    return cast(DeviceRepo, request.app.state.device_repo)


def get_sql_device_repo(request: Request) -> SqlDeviceRepo:
    return cast(SqlDeviceRepo, request.app.state.device_repo)


def get_city_geocoder(request: Request) -> CityGeocoder:
    return cast(CityGeocoder, request.app.state.city_geocoder)


def get_map_places(request: Request) -> SqlMapPlaces:
    return cast(SqlMapPlaces, request.app.state.map_places)


log = structlog.get_logger()


def _parse(ts: str | None) -> datetime | None:
    if ts is None:
        return None
    try:
        return datetime.fromisoformat(ts)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"invalid timestamp: {ts!r}") from exc


class AppReportOut(BaseModel):
    """The app phone's own word on whether it can track, as of `reported_at`."""

    background_ok: bool | None = None
    precise_ok: bool | None = None
    battery_saver: bool | None = None
    tracking: str | None = None
    queued: int | None = None
    app_version: int | None = None
    reported_at: str | None = None

    @classmethod
    def of(cls, link: AppLink) -> "AppReportOut":
        r = link.report or {}
        return cls(
            background_ok=r.get("background_ok"),
            precise_ok=r.get("precise_ok"),
            battery_saver=r.get("battery_saver"),
            tracking=r.get("tracking"),
            queued=r.get("queued"),
            app_version=r.get("app_version"),
            reported_at=link.report_at.isoformat() if link.report_at else None,
        )


class DeviceSummaryOut(BaseModel):
    """A provisioned device for the Devices tab: stable identity + its current
    activity. `revoked` means it has no active key; `last_seen` is None until the
    device's first fix lands. `age_seconds` is the time since that fix and `silent`
    flags an active device that has gone dark past the liveness horizon — the owner's
    cue that its tracker may have been killed in the background."""

    id: str
    label: str
    created_at: str
    revoked: bool
    last_seen: str | None
    age_seconds: float | None
    silent: bool
    battery_pct: int | None
    connection: str | None
    velocity_mps: float | None
    fix_count: int
    # "app" once a paired JBrain app phone reports into this history (wave L of
    # ANDROID_APP_PLAN.md); "owntracks" for the old tracker's. An app phone needs no
    # OwnTracks key, so it is never `revoked` while it is enrolled.
    source: Literal["app", "owntracks"] = "owntracks"
    owner_device_id: str | None = None
    app: AppReportOut | None = None

    @classmethod
    def of(
        cls,
        d: DeviceInfo,
        a: DeviceActivity | None,
        now: datetime,
        link: AppLink | None = None,
    ) -> "DeviceSummaryOut":
        last_seen = a.last_seen if a else None
        revoked = d.revoked and link is None
        # A phone told to stop recording is quiet on purpose.
        stopped = bool(link and link.report and link.report.get("tracking") in ("paused", "off"))
        return cls(
            id=d.id,
            label=d.label,
            created_at=d.created_at.isoformat(),
            revoked=revoked,
            last_seen=last_seen.isoformat() if last_seen else None,
            age_seconds=devicehealth.fix_age_seconds(last_seen, now),
            silent=not stopped
            and devicehealth.is_silent(
                last_seen,
                now,
                revoked=revoked,
                horizon_seconds=(
                    devicehealth.APP_SILENT_AFTER_SECONDS
                    if link
                    else devicehealth.SILENT_AFTER_SECONDS
                ),
            ),
            source="app" if link else "owntracks",
            owner_device_id=link.owner_device_id if link else None,
            app=AppReportOut.of(link) if link else None,
            battery_pct=a.battery_pct if a else None,
            connection=a.connection if a else None,
            velocity_mps=a.velocity_mps if a else None,
            fix_count=a.fix_count if a else 0,
        )


class FixPointOut(BaseModel):
    captured_at: str
    latitude: float
    longitude: float
    accuracy_m: float | None
    battery_pct: int | None
    velocity_mps: float | None
    course_deg: float | None
    acceleration_mps2: float | None
    altitude_m: float | None

    @classmethod
    def of(cls, f: FixPoint) -> "FixPointOut":
        return cls(
            captured_at=f.captured_at.isoformat(),
            latitude=f.latitude,
            longitude=f.longitude,
            accuracy_m=f.accuracy_m,
            battery_pct=f.battery_pct,
            velocity_mps=f.velocity_mps,
            course_deg=f.course_deg,
            acceleration_mps2=f.acceleration_mps2,
            altitude_m=f.altitude_m,
        )


class TimelineEntryOut(BaseModel):
    occurred_at: str
    subject_id: str
    transition: str
    place_entity_id: str
    place_name: str

    @classmethod
    def of(cls, e: TimelineEntry) -> "TimelineEntryOut":
        return cls(
            occurred_at=e.occurred_at.isoformat(),
            subject_id=e.subject_id,
            transition=e.transition,
            place_entity_id=e.place_entity_id,
            place_name=e.place_name,
        )


class LatLon(BaseModel):
    lat: float
    lon: float


class PlaceOut(BaseModel):
    """A geofenced place for the map overlay: a circle (center + radius_m) or a
    polygon (ring of points). The geometry is the derived mirror; the graph stays
    the source of truth."""

    place_entity_id: str
    name: str
    enabled: bool
    center: LatLon | None
    radius_m: float | None
    polygon: list[LatLon] | None

    @classmethod
    def of(cls, p: PlaceGeofence) -> "PlaceOut":
        return cls(
            place_entity_id=p.place_entity_id,
            name=p.name,
            enabled=p.enabled,
            center=LatLon(lat=p.center[0], lon=p.center[1]) if p.center else None,
            radius_m=p.radius_m,
            polygon=[LatLon(lat=lat, lon=lon) for lat, lon in p.polygon] if p.polygon else None,
        )


@router.get("/devices")
async def list_devices(request: Request, principal: PrincipalDep) -> list[DeviceSummaryOut]:
    """Every provisioned device with its last-seen / battery / connection / fix
    count. Identity comes from the device repo (so a freshly provisioned device with
    no fixes still appears); activity is merged in per subject id."""
    ctx = ctx_for(principal)
    now = datetime.now(UTC)
    # PHONES ONLY. Panels are the same `Subject(kind='device')` substrate, so this list
    # showed every one ever flashed — one row per flash, each rendering a status line
    # (last fix, battery, speed) that a panel structurally never produces. Fifteen rows
    # of "no fixes yet" is not a device list, and the two the owner needed to revoke were
    # buried in them. Panels are managed on the jpanel screen, where their telemetry is.
    devices = await get_device_repo(request).list(ctx, scope="phones")
    activity = await get_location_repo(request).device_activity(ctx)
    links = await get_app_source(request).links(ctx)
    return [DeviceSummaryOut.of(d, activity.get(d.id), now, links.get(d.id)) for d in devices]


@router.get("/fixes")
async def list_fixes(
    request: Request,
    principal: PrincipalDep,
    subject_id: str,
    since: str | None = None,
    until: str | None = None,
) -> list[FixPointOut]:
    """A device's fixes in `[since, until)`, oldest first — the drawable trail the
    map's Trail/Heat modes render. The window defaults to the last day."""
    end = _parse(until) or datetime.now(UTC)
    start = _parse(since) or (end - _DEFAULT_FIXES_WINDOW)
    repo = get_location_repo(request)
    ctx = ctx_for(principal)
    rows = await repo.fixes(ctx, subject_id=subject_id, since=start, until=end, limit=_FIXES_LIMIT)
    return [FixPointOut.of(f) for f in rows]


@router.get("/timeline")
async def list_timeline(
    request: Request,
    principal: PrincipalDep,
    since: str | None = None,
    until: str | None = None,
) -> list[TimelineEntryOut]:
    """The geofence-crossing feed in `[since, until)`, newest first, each resolved
    to its place name. The window defaults to the last 30 days."""
    end = _parse(until) or datetime.now(UTC)
    start = _parse(since) or (end - _DEFAULT_TIMELINE_WINDOW)
    rows = await get_location_repo(request).timeline(
        ctx_for(principal), since=start, until=end, limit=_TIMELINE_LIMIT
    )
    return [TimelineEntryOut.of(e) for e in rows]


@router.get("/places")
async def list_places(request: Request, principal: PrincipalDep) -> list[PlaceOut]:
    """Every geofenced place's geometry, for the map's fence overlay. The geometry
    is the derived mirror; the geofence editor edits a place note, never this."""
    rows = await get_location_repo(request).places(ctx_for(principal))
    return [PlaceOut.of(p) for p in rows]


class AddressOut(BaseModel):
    address: str | None


@router.get("/geocode")
async def reverse_geocode(request: Request, lat: float, lon: float) -> AddressOut:
    """A coordinate's nearest-city name from the on-box offline geocoder, for the map
    caption. Local-only (no egress); fails closed to `None` on any error so the UI
    simply shows no caption. City-level, not a street address."""
    try:
        hit = get_city_geocoder(request).nearest(lat, lon)
    except Exception as exc:  # noqa: BLE001 - a geocoder hiccup is a missing caption, not a 500
        log.warning("locations.geocode_failed", error=repr(exc))
        return AddressOut(address=None)
    return AddressOut(address=hit.label if hit else None)


# Past this the nearest listed address is likely across a road or a parking lot from the pin,
# too far to offer even as a guess (owner, 2026-12-28: "the closest address guess").
_ADDRESS_GUESS_M = 150.0


class AddressGuessOut(BaseModel):
    """The street address nearest a point, from the map places kept on the box. `near` names
    the place it belongs to, left out for the kinds that are usually somebody's home office."""

    address: str | None
    near: str | None = None
    distance_m: float | None = None


@router.get("/address-guess")
async def address_guess(
    request: Request, principal: PrincipalDep, lat: float, lon: float
) -> AddressGuessOut:
    """The place editor's "closest address" line. A local lookup only, so the point never
    leaves the box; with no state downloaded or nothing numbered nearby it is null and the
    editor shows nothing rather than a far-off guess."""
    try:
        hit = await get_map_places(request).nearest_address(
            ctx_for(principal), lat, lon, radius_m=_ADDRESS_GUESS_M
        )
    except Exception as exc:  # noqa: BLE001 - a missing guess, not a 500
        log.warning("locations.address_guess_failed", error=repr(exc))
        return AddressGuessOut(address=None)
    if hit is None:
        return AddressGuessOut(address=None)
    return AddressGuessOut(
        address=hit.address,
        near=hit.name if hit.name and hit.kind not in SKIPPED_KINDS else None,
        distance_m=round(hit.distance_m),
    )


# ===== L7a — the nightly/weekly place digest (compute-on-read) =====
# No table, no migration, no scheduler: the rollup is computed at request time from
# the owner's own device dwells (`app.events`). `app.events`/`place_geofence`
# are NOT fail-closed by RLS for a narrowed owner, so the route's owner_only gate +
# the repo's `require_full_owner` are the real barrier here, asserted in the tests.


class PlaceSegmentOut(BaseModel):
    """One bar on a day's place-track: a place name (None = a no-signal gap) and the
    fraction of the local day it spans. Names + times only — no coordinate."""

    place_name: str | None
    start: float
    width: float
    entered_at: str
    exited_at: str

    @classmethod
    def of(cls, s: PlaceSegment) -> "PlaceSegmentOut":
        return cls(
            place_name=s.place_name,
            start=s.start,
            width=s.width,
            entered_at=s.entered_at.isoformat(),
            exited_at=s.exited_at.isoformat(),
        )


class DayTrackOut(BaseModel):
    day: str
    segments: list[PlaceSegmentOut]
    home: bool
    has_data: bool

    @classmethod
    def of(cls, d: DayTrack) -> "DayTrackOut":
        return cls(
            day=d.day.isoformat(),
            segments=[PlaceSegmentOut.of(s) for s in d.segments],
            home=d.home,
            has_data=d.has_data,
        )


class PlaceSeenOut(BaseModel):
    place_name: str
    first_seen: str
    last_seen: str

    @classmethod
    def of(cls, p: PlaceSeen) -> "PlaceSeenOut":
        return cls(
            place_name=p.place_name,
            first_seen=p.first_seen.isoformat(),
            last_seen=p.last_seen.isoformat(),
        )


class TripOut(BaseModel):
    place_name: str
    day: str
    entered_at: str
    exited_at: str
    seconds: float

    @classmethod
    def of(cls, t: Trip) -> "TripOut":
        return cls(
            place_name=t.place_name,
            day=t.day.isoformat(),
            entered_at=t.entered_at.isoformat(),
            exited_at=t.exited_at.isoformat(),
            seconds=t.seconds,
        )


class PlaceHoursOut(BaseModel):
    name: str
    hours: float
    visits: int


class DigestOut(BaseModel):
    """The computed place digest for the period — per-day tracks + headline rollups.
    Coordinate-free by construction (every field is a name, a time, or a count)."""

    period: str
    since: str
    until: str
    timezone: str
    days: list[DayTrackOut]
    nights_home: int
    nights_total: int
    places_visited: int
    longest_trip: TripOut | None
    seen: list[PlaceSeenOut]
    computed_at: str
    # From the fixes themselves (locations/visits.py), so they count with no saved place.
    distance_m: float = 0.0
    trips: int = 0
    places: list[PlaceHoursOut] = []
    unnamed_stays: int = 0

    @classmethod
    def of(cls, d: Digest, *, computed_at: datetime) -> "DigestOut":
        return cls(
            period=d.period,
            since=d.since.isoformat(),
            until=d.until.isoformat(),
            timezone=d.timezone,
            days=[DayTrackOut.of(t) for t in d.days],
            nights_home=d.nights_home,
            nights_total=d.nights_total,
            places_visited=d.places_visited,
            longest_trip=TripOut.of(d.longest_trip) if d.longest_trip is not None else None,
            seen=[PlaceSeenOut.of(s) for s in d.seen],
            computed_at=computed_at.isoformat(),
        )


def _home_name(places: list[PlaceGeofence]) -> str | None:
    """The saved place that counts as "home" (case-insensitive name match), or None
    when none is saved — resolved by name exactly as the dwell tools resolve it."""
    for p in places:
        if p.name.casefold() in _HOME_NAMES:
            return p.name
    return None


async def _owner_dwells(
    repo: SqlLocationRepo,
    devices: SqlDeviceRepo,
    ctx,
    *,
    since: datetime,
    until: datetime,  # noqa: ANN001
) -> list[Dwell]:
    """Every paired stay for the owner's OWN devices in `[since, until)`, merged across
    devices (the owner may carry more than one). `dwells` is full-owner gated (`app.events`
    RLS admits a narrowed owner); resolving the owner's device subjects is the deterministic
    "Me" hard-link, never an LLM/fuzzy match."""
    subs = await devices.owner_device_subjects(ctx)
    merged: list[Dwell] = []
    for sid in subs:
        merged.extend(await repo.dwells(ctx, subject_id=sid, since=since, until=until))
    return merged


@router.get("/digest")
async def place_digest(
    request: Request, principal: PrincipalDep, period: str = "week"
) -> DigestOut:
    """The owner's place digest for the period (week default, or night). Computed on
    read from the owner's own dwells — there is no stored feed and no scheduled write.

    Owner-only and FULL-owner gated: `app.events`/`place_geofence` RLS admits a
    narrowed owner, so the route's `owner_only` dependency + the
    repo's `require_full_owner` are the barrier — RLS will not fail this closed. A
    narrowed/non-owner session never reaches here (403/refused). Names + times only."""
    if period not in _DIGEST_SPANS:
        raise HTTPException(status_code=400, detail="period must be 'night', 'week' or 'month'")
    ctx = ctx_for(principal)
    repo = get_location_repo(request)
    devices = get_sql_device_repo(request)
    now = datetime.now(UTC)
    since = now - _DIGEST_SPANS[period]
    # `places()` is full-owner gated and reads place_geofence — it both names "home"
    # and is the first weak-table read the gate must pass before any dwell is fetched.
    places = await repo.places(ctx)
    sid = await owner_history_subject(request, ctx)
    visits = (await _visits(request, ctx, sid, since, now))[0] if sid else []
    stays = [v for v in visits if isinstance(v, Stay)]
    trips = [v for v in visits if not isinstance(v, Stay)]
    named = [s for s in stays if s.place_name is not None]
    # Stays the fixes show are the better record once there are any; crossings alone
    # still serve a window the phone never reported in.
    dwells = (
        [
            Dwell(
                place_entity_id=s.place_entity_id or "",
                place_name=s.place_name or "",
                entered_at=s.started_at,
                exited_at=s.ended_at,
                seconds=s.seconds,
            )
            for s in named
        ]
        if named
        else await _owner_dwells(repo, devices, ctx, since=since, until=now)
    )
    tz = await get_settings_store(request).owner_timezone(ctx)
    digest = compute_digest(
        dwells,
        since=since,
        until=now,
        timezone=tz,
        home_name=_home_name(places),
        period=period,
        computed_at=now,
    )
    hours: dict[str, tuple[float, int]] = {}
    for s in named:
        total, count = hours.get(s.place_name or "", (0.0, 0))
        hours[s.place_name or ""] = (total + s.seconds / 3600, count + 1)
    out = DigestOut.of(digest, computed_at=now)
    out.distance_m = sum(t.distance_m for t in trips)
    out.trips = len(trips)
    out.places = sorted(
        (PlaceHoursOut(name=n, hours=round(h, 2), visits=c) for n, (h, c) in hours.items()),
        key=lambda p: -p.hours,
    )
    out.unnamed_stays = len(stays) - len(named)
    return out


# ===== Visits: stays and trips from the fixes (locations/visits.py) =====

_VISITS_DEFAULT = timedelta(days=1)
_VISITS_MAX = timedelta(days=32)
# Enough for a month at the app's moving cadence; past it the answer says it was cut.
_VISITS_FIX_LIMIT = 120_000


class VisitOut(BaseModel):
    """A stay (`kind="stay"`: where, from when to when) or a trip between two stays.
    A stay's lat/lon are for drawing it on the owner's map, as `/fixes` are."""

    kind: Literal["stay", "trip"]
    started_at: str
    ended_at: str
    seconds: float
    place_entity_id: str | None = None
    place_name: str | None = None
    near: str | None = None
    lat: float | None = None
    lon: float | None = None
    radius_m: float | None = None
    distance_m: float | None = None
    max_speed_mps: float | None = None
    gap: bool | None = None


class VisitsOut(BaseModel):
    subject_id: str | None
    since: str
    until: str
    visits: list[VisitOut]
    truncated: bool


_NEVER = datetime.min.replace(tzinfo=UTC)


async def owner_history_subject(request: Request, ctx) -> str | None:  # noqa: ANN001
    """The owner's own phone history: the one an app phone reports into, else the newest
    phone "Me" operates."""
    links = await get_app_source(request).links(ctx)
    if links:
        return max(links.values(), key=lambda link: link.report_at or _NEVER).subject_id
    subs = await get_sql_device_repo(request).owner_device_subjects(ctx)
    if not subs:
        return None
    activity = await get_location_repo(request).device_activity(ctx)

    def last(sid: str) -> datetime:
        a = activity.get(sid)
        return a.last_seen if a is not None and a.last_seen is not None else _NEVER

    return max(subs, key=last)


async def _visits(
    request: Request,
    ctx,
    subject_id: str,
    since: datetime,
    until: datetime,  # noqa: ANN001
) -> tuple[list[Visit], bool]:
    repo = get_location_repo(request)
    fixes = await repo.fixes(
        ctx, subject_id=subject_id, since=since, until=until, limit=_VISITS_FIX_LIMIT
    )
    places = await repo.places(ctx)
    return name_stays(segment(fixes), places), len(fixes) >= _VISITS_FIX_LIMIT


def _visit_out(v: Visit, city: CityGeocoder) -> VisitOut:
    if isinstance(v, Stay):
        near = None
        if v.place_name is None:
            try:
                hit = city.nearest(v.latitude, v.longitude)
            except Exception:  # noqa: BLE001 - a name is a nicety; the stay stands without it
                hit = None
            near = hit.label if hit else None
        return VisitOut(
            kind="stay",
            started_at=v.started_at.isoformat(),
            ended_at=v.ended_at.isoformat(),
            seconds=v.seconds,
            place_entity_id=v.place_entity_id,
            place_name=v.place_name,
            near=near,
            lat=v.latitude,
            lon=v.longitude,
            radius_m=v.radius_m,
        )
    return VisitOut(
        kind="trip",
        started_at=v.started_at.isoformat(),
        ended_at=v.ended_at.isoformat(),
        seconds=v.seconds,
        distance_m=v.distance_m,
        max_speed_mps=v.max_speed_mps,
        gap=v.gap,
    )


@router.get("/visits")
async def list_visits(
    request: Request,
    principal: PrincipalDep,
    since: str | None = None,
    until: str | None = None,
    subject_id: str | None = None,
) -> VisitsOut:
    """The owner's stays and trips in `[since, until)` (default the last day, at most 32),
    worked out from the fixes on read. `subject_id` picks a phone history; by default the
    owner's own."""
    ctx = ctx_for(principal)
    end = _parse(until) or datetime.now(UTC)
    start = _parse(since) or end - _VISITS_DEFAULT
    if start >= end or end - start > _VISITS_MAX:
        raise HTTPException(status_code=400, detail="since must be before until, at most 32 days")
    sid = subject_id or await owner_history_subject(request, ctx)
    if sid is None:
        return VisitsOut(
            subject_id=None,
            since=start.isoformat(),
            until=end.isoformat(),
            visits=[],
            truncated=False,
        )
    visits, truncated = await _visits(request, ctx, sid, start, end)
    city = get_city_geocoder(request)
    return VisitsOut(
        subject_id=sid,
        since=start.isoformat(),
        until=end.isoformat(),
        visits=[_visit_out(v, city) for v in visits],
        truncated=truncated,
    )


# ===== L7b — the app-open presence read (the owner's own latest place) =====


class PresenceOut(BaseModel):
    """The owner's own current/last-known place + freshness for the app-open toast.
    `present` False → no usable fix (the toast is absent); `stale` flips it to the
    amber "last known" tone. Names + times only — no coordinate."""

    present: bool
    place_name: str | None
    last_seen: str | None
    age_seconds: float | None
    stale: bool

    @classmethod
    def of(cls, p: Presence) -> "PresenceOut":
        return cls(
            present=p.present,
            place_name=p.place_name,
            last_seen=p.last_seen.isoformat() if p.last_seen is not None else None,
            age_seconds=p.age_seconds,
            stale=p.stale,
        )


@router.get("/presence")
async def presence(request: Request, principal: PrincipalDep) -> PresenceOut:
    """The owner's OWN latest place + freshness, for the app-open presence toast.
    Owner-only and full-owner gated (`read_owner_presence` calls `require_full_owner`
    before any read). Freshness-honest: a stale fix is flagged so the toast reads
    "last known", never "here now". Coordinate-free."""
    p = await read_owner_presence(
        get_location_repo(request), get_sql_device_repo(request), ctx_for(principal)
    )
    return PresenceOut.of(p)
