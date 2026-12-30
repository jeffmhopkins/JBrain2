"""The owner-only location read tools (Phase 7 / L2): `where_is` / `where_was_i`
(#5), `device_status` (#10), `home_status` (#11), `nearby_now` (#12).

These read the location domain — a domain firewalled in Postgres. But TWO of the
tables behind these answers (`app.events`, `place_geofence`) are gated in RLS by
only `has_domain_scope`, which passes for ANY owner session (including a narrowed
`owner_scoped` agent context) and even a non-owner holding the `location` scope.
RLS therefore does NOT fail-close those reads. So the owner gate is the PRIMARY
barrier here, not a backstop — and it is applied as a registration-time WRAPPER
around every handler (`_owner_only`), so a new location tool added later *cannot
forget* it: the structural guarantee is the wrapper, not handler discipline. The
wrapper admits the owner in a chat whose scopes hold `location` and runs the read
under the owner's un-narrowed session, which is what the repo's own
`require_full_owner` asks for.

Tools return names / times / distances only. A coordinate never crosses into
model-facing text: where a position is needed (e.g. `nearby_now`) it is resolved
inside the repo query and only the resulting place names + distances come back.
"""

import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from math import cos, radians
from typing import TYPE_CHECKING, Any, Protocol
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.agent.briefs import FEED_TAG, neutralize_boundary
from jbrain.agent.contracts import ProposalRef, ViewPayload
from jbrain.agent.health_pass import HELPERS_FIRST
from jbrain.agent.location_pass import (
    ASK_VIEW,
    ASKED,
    LOCATION_TOOLS,
    NAME_SCOPES,
    OFF,
    OFF_TASK,
    OWNER_ONLY,
    PRIVATE_PLACE,
    LocationPass,
)
from jbrain.agent.loop import ToolContext, ToolHandler, ToolOutput
from jbrain.agent.pad_export import export_csv, wants_pad
from jbrain.agent.position_gate import offline
from jbrain.agent.proposals import NodeSpec, ProposalSpec
from jbrain.db.session import SessionContext, scoped_session
from jbrain.devices.repo import SqlDeviceRepo
from jbrain.locations import (
    DeviceActivity,
    Dwell,
    FixPoint,
    LatestPlace,
    NearbyPlace,
    NearestFix,
    PlaceGeofence,
    RosterEntry,
    SqlLocationRepo,
    require_full_owner,
)
from jbrain.locations.appsource import ReadsSharing, switch_note
from jbrain.locations.trail import build_trail, trail_view_data
from jbrain.locations.visits import Stay, haversine_m, name_stays, segment, usable
from jbrain.models.agent import AgentSession
from jbrain.models.note_conversation import AWAITING_OWNER
from jbrain.tile_trackers.sightings import signal_out

if TYPE_CHECKING:
    from jbrain.citygeocode import CityGeocoder
    from jbrain.mapplaces import MapPlace

log = structlog.get_logger()

# `location_history` / `location_query` window + radius bounds (the repo clamps
# again, but the tool clamps the parsed args first so the prose agrees). The trail
# fetch cap rides the helper's point budget — a wider window simply downsamples.
_HISTORY_DEFAULT_HOURS = 24.0
_HISTORY_MAX_HOURS = 31 * 24.0
_HISTORY_FIX_LIMIT = 50_000
# How far before a history window its stops look for their real start: a workday or a night,
# the stays a phone that reports sparsely while still is most likely to be quiet through.
_STOP_LOOKBACK = timedelta(hours=24)
_QUERY_DEFAULT_HOURS = 24.0
_QUERY_MAX_HOURS = 31 * 24.0
_QUERY_DEFAULT_RADIUS_M = 150.0
_QUERY_MAX_RADIUS_M = 50_000.0

# A fix older than this (relative to "now") is reported as stale: the position is
# the last KNOWN one, not necessarily where the subject is now. 30 minutes is the
# coarse-presence horizon the rest of the location stack uses.
_STALE_GAP_SECONDS = 30 * 60.0
# A device unheard-from for longer than this is flagged in `device_status`.
_DEVICE_STALE_SECONDS = 60 * 60.0
# Battery at or below this reads as "low" in `device_status`.
_LOW_BATTERY_PCT = 20
# `nearby_now` defaults / bounds — a bounded radius so one call can never sweep
# every fence, and a small result cap (names + distances only).
_NEARBY_DEFAULT_RADIUS_M = 1000.0
_NEARBY_MAX_RADIUS_M = 50_000.0
_NEARBY_DEFAULT_LIMIT = 5
_NEARBY_MAX_LIMIT = 20

# `time_at_place` / `find_when_at` lookback bounds. A wide-but-bounded default
# (a week) suits "how much time at X / when was I last at Y"; the max matches the
# repo dwell window the rest of the stack uses (~a year) so "this year" answers
# work while one call can never sum an unbounded history.
_DWELL_DEFAULT_HOURS = 7 * 24.0
_DWELL_MAX_HOURS = 366 * 24.0

# `save_place` defaults / bounds. A fix must be at least this fresh to anchor a
# new place — a stale "last known" position would fence the wrong spot. (Same
# coarse-presence horizon the rest of the stack treats as "current".)
_SAVE_PLACE_MAX_FIX_AGE_SECONDS = 30 * 60.0
# Geofence radius bounds: a sane default for a building/home, clamped so a typo
# can't fence a whole city (or a sub-meter point GPS noise drifts in and out of).
_SAVE_PLACE_DEFAULT_RADIUS_M = 100.0
_SAVE_PLACE_MIN_RADIUS_M = 10.0
_SAVE_PLACE_MAX_RADIUS_M = 5_000.0
# Proposal title cap (the chip label): a long place name is hard-truncated. The title
# is only a label — the note body carries the real content — so a mid-word cut is fine.
_TITLE_LEN = 80


class EntityResolver(Protocol):
    """The slice of the analysis repo `where_is` needs: name → candidate entities
    (so a named person/device can be resolved to the entity carrying the device
    binding)."""

    async def list_entities(
        self,
        ctx: SessionContext,
        q: str | None = None,
        kind: str | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]: ...


class ProposalStager(Protocol):
    """The slice of `ProposalRepo` `save_place` needs: stage an owner-approved
    Proposal (it never writes citable truth). `save_place` is the only WRITE tool in
    this module, and it is a write only in the sense `propose_correction` is — it
    stages a place-note for the owner to approve, never touching the graph, a fact,
    or the `place_geofence` mirror directly (#7)."""

    async def stage(self, ctx: SessionContext, *, principal_id: str, spec: ProposalSpec) -> str: ...


def _localize(dt: datetime, tz: str | None) -> datetime:
    """`dt` in the owner's display zone when known, else unchanged (an unknown zone
    name falls back rather than raising mid-render) — so the prose agrees with the
    client-localized cards."""
    if tz is None:
        return dt
    try:
        return dt.astimezone(ZoneInfo(tz))
    except (ZoneInfoNotFoundError, ValueError):
        return dt


def _when(dt: datetime | None, tz: str | None) -> str:
    """A time rendered in the owner's zone, or "unknown" when absent."""
    if dt is None:
        return "unknown"
    return _localize(dt, tz).strftime("%Y-%m-%d %H:%M")


def _age_seconds(dt: datetime | None, *, now: datetime) -> float | None:
    """How long ago `dt` was, in seconds (None when absent)."""
    if dt is None:
        return None
    return (now - dt).total_seconds()


def _staleness_note(last_seen: datetime | None, *, now: datetime, threshold: float) -> str:
    """A trailing freshness flag so an old fix is never read as "here now"."""
    age = _age_seconds(last_seen, now=now)
    if age is None:
        return " (no recent fix — position unknown)"
    if age > threshold:
        return " ⚠ STALE — this is the LAST KNOWN position, not necessarily current"
    return ""


def _place_phrase(place: LatestPlace | None, near: NearestFix | None) -> str:
    """The place clause: the current geofenced place when inside one, else a hint
    that only an ungeofenced fix is known. Names only — no coordinates."""
    if place is not None:
        return f"at {place.place_name}"
    if near is not None:
        return "not inside any saved place (only an ungeofenced fix is known)"
    return "no known position"


async def _resolve_subject(
    devices: SqlDeviceRepo, entities: EntityResolver, ctx: ToolContext, name: str
) -> tuple[list[str], str | None, str]:
    """Resolve a person/device NAME to its device subject id(s) via the owner-set #1
    binding. The binding lives only on Device entities: a Device entity carries an
    `operatedBy`→Person fact, and the L1 reconciler sets `entities.subject_id` (a
    device subject) on THAT Device — never on the Person. So resolution traverses
    Person entity → `operatedBy` → Device entity → that Device's `subject_id`, and
    also handles the Device being named directly (its own device `subject_id`); see
    `SqlDeviceRepo.device_subjects_for_entity`.

    Returns `(subject_ids, matched_label, status)` where status is one of "ok"
    (>=1 device subject), "none" (no entity matched), "unlinked" (entities matched
    but none reach a device subject). A name matching several owned devices is "ok"
    with multiple ids — the caller picks the most-recently-seen one rather than
    asking which. Never LLM-set — this only reads the deterministic binding back,
    RLS-scoped to the caller. An EXACT canonical-name match (case-insensitive) wins
    over looser substring rows when any exist, so naming a device precisely never
    drags in unrelated substring hits."""
    rows = await entities.list_entities(_names(ctx), name, None, 10)
    if not rows:
        return [], None, "none"
    exact = [r for r in rows if str(r["canonical_name"]).lower() == name.lower()]
    used = exact or rows
    subs: list[str] = []
    for r in used:
        for sid in await devices.device_subjects_for_entity(ctx.session, str(r["id"])):
            if sid not in subs:
                subs.append(sid)
    if not subs:
        return [], str(used[0]["canonical_name"]), "unlinked"
    return subs, str(used[0]["canonical_name"]), "ok"


async def _self_subjects(devices: SqlDeviceRepo, ctx: ToolContext) -> list[str]:
    """The owner's own device subjects, resolved DETERMINISTICALLY by the "Me"
    hard-link → operated devices (never a fuzzy "Me" substring search)."""
    return await devices.owner_device_subjects(ctx.session)


async def _pick_latest(locations: SqlLocationRepo, ctx: ToolContext, subs: list[str]) -> str | None:
    """When a person/owner has several devices, answer for the ACTIVE one: the
    subject whose latest fix is newest. One subject returns itself; none returns
    None; a subject with no recorded activity sorts lowest (None last)."""
    if not subs:
        return None
    if len(subs) == 1:
        return subs[0]
    activity = await locations.device_activity(ctx.session)
    floor = datetime.min.replace(tzinfo=UTC)
    return max(subs, key=lambda s: (a.last_seen if (a := activity.get(s)) else None) or floor)


def _format_where(
    label: str, place: LatestPlace | None, near: NearestFix | None, tz: str | None, *, now: datetime
) -> str:
    """The model-facing answer for where_is/where_was_i: the place + freshness, in
    names/times only. The freshness comes from the nearest-fix gap so a stale fix is
    flagged rather than reported as the current position."""
    last_seen = near.fix.captured_at if near is not None else None
    stale = _staleness_note(last_seen, now=now, threshold=_STALE_GAP_SECONDS)
    when = f" (last fix {_when(last_seen, tz)})" if last_seen is not None else ""
    return f"{label} is {_place_phrase(place, near)}{when}.{stale}"


def _brief_where(place: LatestPlace | None, near: NearestFix | None) -> str:
    """The row's answer for a where-question: the place, nothing else.

    It carries no more than the step's own result text already does over the same
    owner-scoped channel — the domain firewall is enforced in Postgres on the read, not on
    how the answer is phrased afterwards. It is NOT logged: `loop._log_call` records
    argument NAMES only, for exactly this reason."""
    phrase = _place_phrase(place, near)
    flat = " ".join(phrase.split())
    return flat if len(flat) <= 32 else flat[:31] + "\u2026"


def _battery_tone(battery: int | None) -> str:
    if battery is None:
        return "unknown"
    if battery <= _LOW_BATTERY_PCT:
        return "low"
    return "ok"


def _freshness_tone(last_seen: datetime | None, *, now: datetime) -> str:
    age = _age_seconds(last_seen, now=now)
    if age is None:
        return "no-fix"
    return "stale" if age > _DEVICE_STALE_SECONDS else "fresh"


def _format_device_status(
    rows: list[tuple[str, DeviceActivity]], tz: str | None, *, now: datetime
) -> str:
    """A computed, never-persisted device table: freshness + battery as enum tones.
    Labels come from the #1 binding when present, else the subject id is omitted
    from the prose (the owner sees the device by its linked name or "unlinked")."""
    if not rows:
        return "No devices have reported a position."
    lines = ["device | last seen | freshness | battery"]
    for label, act in rows:
        lines.append(
            f"{label} | {_when(act.last_seen, tz)} | {_freshness_tone(act.last_seen, now=now)}"
            f" | {act.battery_pct if act.battery_pct is not None else '?'}%"
            f" ({_battery_tone(act.battery_pct)})"
        )
    return "\n".join(lines)


def _format_home_status(roster: list[RosterEntry], tz: str | None, *, now: datetime) -> str:
    """Per-subject current place cross-checked against fix freshness, person-labeled.
    A subject whose latest fix is stale is reported as last-known, never "here now"."""
    if not roster:
        return "No one's location is known."
    lines = []
    for e in roster:
        where = e.place_name if e.place_name else "not at a saved place"
        stale = _staleness_note(e.last_seen, now=now, threshold=_STALE_GAP_SECONDS)
        when = f" (last fix {_when(e.last_seen, tz)})" if e.last_seen is not None else ""
        lines.append(f"{e.subject_label}: {where}{when}.{stale}")
    return "\n".join(lines)


def _format_nearby(places: list[NearbyPlace]) -> str:
    """Names + distances only (rounded to the nearest 10 m — a coarse distance is a
    presence cue, not a coordinate)."""
    if not places:
        return "No saved places nearby."
    return "\n".join(f"- {p.name}: {round(p.distance_m / 10) * 10} m away" for p in places)


def _day_arg(raw: object) -> date | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        return date.fromisoformat(raw.strip()[:10])
    except ValueError:
        return None


def _window(
    arguments: dict,
    *,
    default_hours: float,
    max_hours: float,
    now: datetime,
    tz: str | None = None,
) -> tuple[datetime, datetime]:
    """Resolve `[since, until)` from the tool args: local days `from`/`to` when either is
    given (a month ago is not "the last N hours"), else an `hours` lookback, defaulting to
    `default_hours`, ending now. Either way clamped to `max_hours`, keeping the newest end.
    The repo clamps again — this clamps first so the prose names the real window."""
    first, last = _day_arg(arguments.get("from")), _day_arg(arguments.get("to"))
    if first is not None or last is not None:
        zone = _zone(tz)
        last = last or now.astimezone(zone).date()
        first = first or last
        if first > last:
            first, last = last, first
        # Clamped by local days, not hours: a month holding a fall-back day is 745 hours long.
        first = max(first, last - timedelta(days=round(max_hours / 24) - 1))
        since = datetime.combine(first, time(), zone)
        until = min(now, datetime.combine(last + timedelta(days=1), time(), zone))
        return since, max(until, since)
    hours = arguments.get("hours")
    span = default_hours if not isinstance(hours, (int, float)) else float(hours)
    span = max(0.1, min(max_hours, span))
    return now - timedelta(hours=span), now


def _freshness(trail_data: dict, *, now: datetime) -> dict:
    """The map's freshness pill: how old the newest fix is, and whether it crosses
    the stale horizon (so an old trail is flagged "last known", never "here now").
    `offline` marks no fix at all. Times/labels only — never a coordinate."""
    legs = trail_data["legs"]
    if not legs:
        return {"freshness": "offline", "fresh_label": "no recent fix"}
    last = _parse_iso(legs[-1]["ended_at"])
    if last is None:
        return {"freshness": "offline", "fresh_label": "no recent fix"}
    age = (now - last).total_seconds()
    mins = round(age / 60)
    label = f"last fix {mins} min ago" if mins < 90 else f"last fix {round(age / 3600)} h ago"
    return {"freshness": "stale" if age > _STALE_GAP_SECONDS else "fresh", "fresh_label": label}


def _shown(arguments: dict) -> bool:
    """Whether the model asked for the map card. Off unless asked (owner, 2026-12-25): a
    card that attaches itself whenever the tool runs buries the answer it was fetched for."""
    return arguments.get("show") is True


def _trail_view(trail_data: dict, refs: list | None = None) -> ViewPayload:
    """The `location_map` view payload — render-only coordinates live in
    `trail_data["legs"][*]["points"]`, nothing else."""
    return ViewPayload(view="location_map", surface="inline", data=trail_data, refs=refs or [])


def _format_trail_summary(label: str, trail_data: dict, tz: str | None) -> str:
    """The prose lead for `location_history` — names/times/distances only, the gap
    explained in words BEFORE the map (Option B answer-first). Never a coordinate."""
    legs = trail_data["legs"]
    if not legs:
        return f"{label} has no recorded location in that window."
    km = trail_data["total_distance_m"] / 1000
    first_start = _when(_parse_iso(legs[0]["started_at"]), tz)
    last_end = _when(_parse_iso(legs[-1]["ended_at"]), tz)
    head = (
        f"{label} covered ~{km:.1f} km between {first_start} and {last_end}"
        f" ({trail_data['total_fixes']} fixes)."
    )
    gaps = trail_data["gaps"]
    if gaps:
        n = len(gaps)
        longest = max(g["seconds"] for g in gaps) / 3600
        leg_word = "legs" if len(legs) > 1 else "leg"
        head += (
            f" There {'is' if n == 1 else 'are'} {n} gap{'' if n == 1 else 's'}"
            f" (longest ~{longest:.0f}h — no signal), so the trail is {len(legs)}"
            f" separate {leg_word}, never drawn across the gap."
        )
    return head


# The most stops the prose lists; a month's window holds hundreds, and the newest are
# the ones a "where did I go" question is about.
_STOPS_LISTED = 20


class NearestPlaces(Protocol):
    """The on-box map places (`mapplaces.SqlMapPlaces`), narrowed to the one read naming uses."""

    async def nearest(
        self, ctx: SessionContext, lat: float, lon: float, *, radius_m: float, limit: int = 3
    ) -> list["MapPlace"]: ...


# How far a map place may sit from a stay's center and still be what the stay is told as.
# A store's point is its building's middle and a parked phone is often across the lot.
_PLACE_RADIUS_M = 100.0


async def _name_stops(
    stays: list[Stay],
    cities: "CityGeocoder | None",
    places: NearestPlaces | None,
    session: SessionContext,
) -> list[tuple[Stay, str, bool]]:
    """The newest `_STOPS_LISTED` stays (already named by any saved place holding them,
    `visits.name_stays`, as the Location screen does) with the name each is told by: the
    saved place, else the map place nearest it (`mapplaces`, a state downloaded to the box),
    else the nearest town (offline, `citygeocode`), else "an unsaved spot". Only the listed
    ones are named; nothing here leaves the box. The flag marks a map place's name, which
    is crowd-sourced text the model must read as data."""
    named: list[tuple[Stay, str, bool]] = []
    for stay in stays[-_STOPS_LISTED:]:
        if stay.place_name:
            named.append((stay, stay.place_name, False))
        elif mapped := await _map_place(stay, places, session):
            named.append((stay, mapped, True))
        else:
            named.append((stay, _town_name(stay, cities), False))
    return named


async def _stay_fences(locations: SqlLocationRepo, ctx: ToolContext) -> list[PlaceGeofence]:
    """The fences a stay is named by. A closed-list persona (Jerv, which has the internet)
    also gets the fences its scopes hide, renamed `PRIVATE_PLACE`: unnamed, such a stay would
    fall through to the map's shop beside it and name the clinic the firewall hides."""
    shown = await locations.places(ctx.session)
    if ctx.persona_tools is None:
        return shown
    every = await locations.places(replace(ctx.session, domain_scopes=()))
    kept = {p.place_entity_id for p in shown}
    return [p if p.place_entity_id in kept else replace(p, name=PRIVATE_PLACE) for p in every]


async def _map_place(
    stay: Stay, places: NearestPlaces | None, session: SessionContext
) -> str | None:
    if places is None:
        return None
    try:
        hits = await places.nearest(
            session, stay.latitude, stay.longitude, radius_m=_PLACE_RADIUS_M, limit=2
        )
    except Exception as exc:  # noqa: BLE001 - a lookup miss only costs the place name
        log.warning("agent.stop_place_failed", error=repr(exc))
        return None
    if not hits:
        return None
    told = [f"{h.name} ({h.address})" if h.address else h.name for h in hits]
    return _CONTROL.sub(" ", told[0] + (f", or next door {told[1]}" if len(told) > 1 else ""))


# A map place's name is third-party text: a newline in it could forge another stop line.
_CONTROL = re.compile(r"[\x00-\x1f\x7f]+")


def _told_name(name: str, from_map: bool) -> tuple[str, str]:
    """The stop's name as the prose says it and as the card shows it. A map place is
    "probably" (the nearest door, not proof the owner went in), and in the prose it is
    fenced as outside data so its words are never read as instructions."""
    if not from_map:
        return name, name
    fenced = f'<{FEED_TAG} source="map-places">{neutralize_boundary(name)}</{FEED_TAG}>'
    return f"probably {fenced}", f"probably {name}"


def _town_name(stay: Stay, cities: "CityGeocoder | None") -> str:
    if cities is not None:
        try:
            hit = cities.nearest(stay.latitude, stay.longitude)
        except Exception as exc:  # noqa: BLE001 - a lookup miss only costs the town name
            log.warning("agent.stop_city_failed", error=repr(exc))
            hit = None
        if hit is not None:
            return f"an unsaved spot near {hit.name}"
    return "an unsaved spot"


def _longest_quiet(stay: Stay, fixes: list[FixPoint]) -> tuple[datetime, datetime] | None:
    """The longest silence between the fixes inside a stay, as the fixes either side of it."""
    inside = [f.captured_at for f in fixes if stay.started_at <= f.captured_at <= stay.ended_at]
    pairs = list(zip(inside, inside[1:], strict=False))
    return max(pairs, key=lambda p: p[1] - p[0], default=None)


def _stay(seconds: float) -> str:
    minutes = round(seconds / 60)
    if minutes < 60:
        return f"{minutes} min"
    hours, rest = divmod(minutes, 60)
    return f"{hours} h {rest} min" if rest else f"{hours} h"


# A silence inside a stop longer than this is said aloud: the phone reports sparsely
# while still, but a long one could also hide a trip the app missed.
_QUIET_TOLD_SECONDS = 60 * 60.0


def _stop_row(stop: Stay, name: str, *, first: bool, last: bool) -> dict[str, Any]:
    """A stop as the card lists it: times, length, name and whether the window cut it,
    never its center."""
    return {
        "name": name,
        "started_at": stop.started_at.isoformat(),
        "ended_at": stop.ended_at.isoformat(),
        "seconds": round(stop.seconds),
        "from_window_start": first,
        "to_last_fix": last,
    }


def _stop_line(
    stop: Stay,
    name: str,
    tz: str | None,
    quiet: tuple[datetime, datetime] | None,
    *,
    first: bool,
    last: bool,
    earlier: bool = False,
    unseen: timedelta | None = None,
) -> str:
    """One stop as the model reads it. `earlier` is a stay that began before the window, told
    from its real arrival; `first` alone is one already under way at the earliest fix there
    is, whose arrival is not on record. `unseen` is how long the record was silent before a stay
    that opens it: its arrival may be anywhere in that silence, so it is never told as one.
    Negative, the stay opens the look back itself and its start is only a floor."""
    if earlier:
        upto = "still there at the last fix" if last else f"until {_when(stop.ended_at, tz)}"
        span = f"since {_when(stop.started_at, tz)} (began before the window; {upto})"
    elif first and last:
        span = f"the whole window, {_when(stop.started_at, tz)} to {_when(stop.ended_at, tz)}"
    elif first:
        span = f"until {_when(stop.ended_at, tz)} (already there when the window starts)"
    elif unseen is not None and unseen < timedelta(0):
        upto = "still there at the last fix" if last else f"until {_when(stop.ended_at, tz)}"
        span = (
            f"there since at least {_when(stop.started_at, tz)}, the earliest fix read"
            f" ({_stay(-unseen.total_seconds())} before the window); arrival not on record ({upto})"
        )
    elif unseen is not None:
        upto = "still there at the last fix" if last else f"until {_when(stop.ended_at, tz)}"
        span = (
            f"first seen {_when(stop.started_at, tz)}, maybe there earlier: no fixes in the"
            f" {_stay(unseen.total_seconds())} before it ({upto})"
        )
    elif last:
        span = f"since {_when(stop.started_at, tz)} (still there at the last fix)"
    else:
        span = f"{_when(stop.started_at, tz)} to {_when(stop.ended_at, tz)}"
    extra = ""
    if quiet is not None and (quiet[1] - quiet[0]).total_seconds() > _QUIET_TOLD_SECONDS:
        # When, not only how long: a silence is checked against what the owner was doing.
        gap = (quiet[1] - quiet[0]).total_seconds()
        extra = f", no fixes for {_stay(gap)} of it, {_when(quiet[0], tz)} to {_when(quiet[1], tz)}"
    return f"- {span} ({_stay(stop.seconds)}{extra}): {name}"


# A stay that begins at the window's first fix was "already there" only if that fix came
# soon after the window opened; after a long silence it is just when the record starts.
_EDGE_SLACK = timedelta(minutes=30)


def _stops_told(
    named: list[tuple[Stay, str, bool]],
    total: int,
    fixes: list[FixPoint],
    since: datetime,
    tz: str | None,
    looked_from: datetime | None = None,
) -> tuple[str, list[dict[str, Any]]]:
    """The stops as prose (newest last) and as card rows. The model reads "an unsaved
    spot" as a place it can't name, not as nowhere. `looked_from` is how far back `fixes`
    were fetched, which can be before the window (`since`)."""
    if not named:
        return " No stops of 5 minutes or more.", []
    lines: list[str] = []
    rows: list[dict[str, Any]] = []
    # The stays' own fixes: a poor first or last fix is dropped by `segment` too.
    good = usable(fixes) or fixes
    edges = (good[0].captured_at, good[-1].captured_at)
    for stop, name, from_map in named:
        at_edge = stop.started_at == edges[0]
        # Began before the window, and not at the earliest fix fetched: its arrival is known.
        earlier = stop.started_at < since and not at_edge
        # "Already there" only from a first fix just inside the window. One before it is the
        # earliest fix the look back found, where the arrival is no more known than after a
        # silence in the window.
        first = at_edge and timedelta(0) <= edges[0] - since <= _EDGE_SLACK
        # Negative for a stay that opens the look back: how far before the window it was read
        # from, not a silence, since the fixes before it were never read.
        unseen = None
        if at_edge and not first:
            unseen = edges[0] - since if edges[0] < since else edges[0] - (looked_from or since)
        last = stop.ended_at == edges[1]
        quiet = _longest_quiet(stop, fixes)
        prose, shown = _told_name(name, from_map)
        lines.append(
            _stop_line(
                stop, prose, tz, quiet, first=first, last=last, earlier=earlier, unseen=unseen
            )
        )
        before_window = stop.started_at < since
        rows.append(_stop_row(stop, shown, first=first or before_window, last=last))
    head = f"\nStops of 5 minutes or more ({total}"
    head += f", the newest {len(named)} listed):" if total > len(named) else "):"
    return "\n".join([head, *lines]), rows


def _parse_iso(value: str) -> datetime | None:
    try:
        return datetime.fromisoformat(value)
    except (ValueError, TypeError):
        return None


def _aggregate(fixes: list[FixPoint]) -> dict[str, Any]:
    """The numeric answer `location_query` reports: how many fixes fell inside the
    place + window, the battery range (min and last), and the mean accuracy — all
    derived from the fixes, never a coordinate."""
    batteries = [f.battery_pct for f in fixes if f.battery_pct is not None]
    accuracies = [f.accuracy_m for f in fixes if f.accuracy_m is not None]
    return {
        "count": len(fixes),
        "battery_min": min(batteries) if batteries else None,
        "battery_last": fixes[-1].battery_pct if fixes else None,
        "mean_accuracy_m": round(sum(accuracies) / len(accuracies), 1) if accuracies else None,
    }


def _format_query(
    place_name: str, agg: dict[str, Any], tz: str | None, fixes: list[FixPoint]
) -> str:
    """The aggregate prose for `location_query` — counts/battery/accuracy + place
    name, no coordinate. Empty result reads as "no fixes there in that window"."""
    if agg["count"] == 0:
        return f"No fixes recorded at {place_name} in that window."
    parts = [f"{agg['count']} fixes at {place_name}"]
    if agg["battery_last"] is not None:
        low = (
            f" (low {agg['battery_min']}%)"
            if agg["battery_min"] is not None and agg["battery_min"] != agg["battery_last"]
            else ""
        )
        parts.append(f"battery last {agg['battery_last']}%{low}")
    if agg["mean_accuracy_m"] is not None:
        parts.append(f"~{agg['mean_accuracy_m']} m mean accuracy")
    last_when = _when(fixes[-1].captured_at, tz)
    return f"{'; '.join(parts)}. Last fix {last_when}."


def _match_fence(places: list[PlaceGeofence], name: str) -> PlaceGeofence | None:
    """The saved circular fence whose name matches `name`: an exact (case-insensitive)
    name wins, else the first substring hit. Polygon-only fences are skipped (the
    spatial query needs a center+radius)."""
    circles = [p for p in places if p.center is not None and p.radius_m is not None]
    lowered = name.lower()
    exact = [p for p in circles if p.name.lower() == lowered]
    if exact:
        return exact[0]
    loose = [p for p in circles if lowered in p.name.lower()]
    return loose[0] if loose else None


def _match_places(places: list[PlaceGeofence], name: str) -> list[PlaceGeofence]:
    """The saved places (circle OR polygon) whose name matches `name`, applying the
    same exact-then-substring precedence as `_match_fence` but returning ALL hits.
    `time_at_place`/`find_when_at` resolve a place to its ENTITY (the dwell key), not
    its geometry, so polygon-only fences count too — and the dwell tools must SEE
    every candidate to fail closed on ambiguity rather than silently pick the first.

    An exact (case-insensitive) name wins outright: a precisely named place never
    drags in unrelated substring rows (so "Home" is unambiguous even when "Home
    Office" exists). Only when no exact hit exists do substring matches stand — and
    when several do, the caller ASKS which one rather than guessing."""
    lowered = name.lower()
    exact = [p for p in places if p.name.lower() == lowered]
    if exact:
        return exact
    return [p for p in places if lowered in p.name.lower()]


def _ambiguous_place_message(verb: str, candidates: list[PlaceGeofence]) -> str:
    """The fail-closed clarifying prompt when a place name matches several saved
    places: list the candidates by name and ASK which one — never pick. Names only.
    Distinct names are listed once each (two fences sharing a name collapse, since
    naming either resolves the same way)."""
    names: list[str] = []
    for c in candidates:
        if c.name not in names:
            names.append(c.name)
    listed = ", ".join(f'"{n}"' for n in names)
    return f"Several saved places match that — did you mean {listed}? {verb}"


def _localize_date(dt: datetime, tz: ZoneInfo) -> date:
    """The owner's LOCAL civil date for an instant — the bucket nights-away counts
    by, so a stay is attributed to the calendar day the owner experienced, not the
    UTC day. DST-safe by construction: `astimezone` applies the offset in effect at
    `dt`, so a date never shifts because a fixed 24h was assumed across a transition."""
    return dt.astimezone(tz).date()


def _home_dates(dwells: list[Dwell], tz: ZoneInfo) -> set[date]:
    """Every LOCAL civil date the owner was at home for any part of — derived by
    walking each Home dwell day-by-day in the owner's zone. Iterating the civil
    calendar (not `entered + n*24h`) is what makes this DST-safe: across a spring-
    forward/fall-back the day still advances by one calendar date, never skipping or
    repeating a day because an hour was added or removed. A night is "away" exactly
    when its date is absent from this set."""
    home: set[date] = set()
    for d in dwells:
        cur = _localize_date(d.entered_at, tz)
        last = _localize_date(d.exited_at, tz)
        while cur <= last:
            home.add(cur)
            cur += timedelta(days=1)
    return home


def _nights_away(dwells: list[Dwell], since: datetime, until: datetime, tz: ZoneInfo) -> int:
    """Count the LOCAL civil dates across `[since, until)` on which NO Home dwell
    falls — the nights the owner spent away. The day grid is the owner's calendar in
    `tz` (DST-safe), and each date is checked against `_home_dates`; a date with any
    home presence is "home", the rest are "away"."""
    home = _home_dates(dwells, tz)
    cur = _localize_date(since, tz)
    last = _localize_date(until - timedelta(microseconds=1), tz)
    away = 0
    while cur <= last:
        if cur not in home:
            away += 1
        cur += timedelta(days=1)
    return away


def _clamped_seconds(dwells: list[Dwell], since: datetime, until: datetime) -> float:
    """Total dwell time WITHIN `[since, until)`: a stay that began before the window
    (or ran past it) contributes only its overlap. The repo's `dwells` clamps only
    the upper edge (an open stay → `until`) and drops stays that exited before
    `since`, so a stay straddling `since` still carries its full pre-window length in
    `seconds` — clamp here so the reported figure is time-in-window, not stay length."""
    total = 0.0
    for d in dwells:
        start = max(d.entered_at, since)
        end = min(d.exited_at, until)
        if end > start:
            total += (end - start).total_seconds()
    return total


def _civil_nights(since: datetime, until: datetime, tz: ZoneInfo) -> int:
    """The number of LOCAL civil dates `[since, until)` spans — the denominator for
    nights-away. It walks the SAME owner-calendar grid as `_nights_away` (first date
    of `since` through the date of the last instant before `until`), so `away` can
    never exceed `nights` even when the window isn't aligned to local midnight."""
    first = _localize_date(since, tz)
    last = _localize_date(until - timedelta(microseconds=1), tz)
    return (last - first).days + 1


def _zone(tz: str | None) -> ZoneInfo:
    """The owner's zone, defaulting to UTC when unknown/unset — so civil-date math
    never raises mid-answer (it degrades to UTC days, the same fallback the prose
    helpers use)."""
    if tz is None:
        return ZoneInfo("UTC")
    try:
        return ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def _format_duration(seconds: float) -> str:
    """A coarse human duration (hours + minutes, or minutes under an hour) — a
    presence summary, never a precise coordinate-grade figure."""
    total_min = round(seconds / 60)
    hours, mins = divmod(total_min, 60)
    if hours and mins:
        return f"{hours}h {mins}m"
    if hours:
        return f"{hours}h"
    return f"{mins}m"


def _place_note_body(name: str, lat: float, lon: float, radius_m: float) -> str:
    """The note body a `save_place` Proposal stages — a self-contained, prose
    statement that DRIVES the normal extractor to mint a Place entity with a
    `geofence` fact (notes are the sole source of truth, #7; there is no direct-fact
    path). The owner reads and approves THIS text; on approval it re-enters as an
    ordinary agent-authored note, extraction reads it, and the existing
    `project_place_geofences` mirrors the resulting fact into `place_geofence`.

    The coordinates live here ONLY — in the owner-approvable note body that becomes
    the citable source — never in the model-facing tool reply. The body names the
    schema shape the extractor must emit (a `geofence` predicate carrying
    `center:{latitude,longitude}` + `radiusMeters`), stated as plain prose so a
    re-extraction converges on the same structural-identity key. Coordinates are
    rendered at ~6 dp (≈0.1 m) — enough to re-fence the exact spot, not more."""
    return (
        f"{name} is a saved place — a circular geofence centered at latitude"
        f" {lat:.6f}, longitude {lon:.6f}, with a radius of {round(radius_m)} meters."
        f' Record it as a Place named "{name}" with a geofence whose center is'
        f" that latitude/longitude and whose radiusMeters is {round(radius_m)}."
    )


def _clamp_radius(arguments: dict) -> float:
    """The owner-requested geofence radius, clamped to a sane fence size. A missing
    or non-numeric value falls back to the default rather than failing the save."""
    raw = arguments.get("radius_m")
    radius = _SAVE_PLACE_DEFAULT_RADIUS_M if not isinstance(raw, (int, float)) else float(raw)
    return max(_SAVE_PLACE_MIN_RADIUS_M, min(_SAVE_PLACE_MAX_RADIUS_M, radius))


# The export's columns (`to_pad`). The owner chose raw latitude and longitude in the file
# (2026-12-28) for a Brain chat, which holds no tool that leaves the box. Jerv holds the web, so
# its file keeps the old line (LOCATION_ASSISTANT_TOOLS.md "Names, not coordinates"): speeds,
# headings and meters between fixes, and near a saved place the distance from it alone.
_COORD_COLUMNS = ("lat", "lon")
_FIX_COLUMNS = (
    "time",
    "speed_mps",
    "course_deg",
    "accuracy_m",
    "altitude_m",
    "battery_pct",
    "gap_s",
    "step_m",
)
_PLACE_COLUMNS = ("dist_m", "east_m", "north_m")
_EARTH_M_PER_RAD = 6_371_000.0


def _r(v: float | None, places: int = 1) -> float | None:
    return None if v is None else round(v, places)


def _fix_rows(
    fixes: list[FixPoint],
    tz: str | None,
    center: tuple[float, float] | None = None,
    *,
    raw: bool = False,
) -> tuple[list[str], list[list[Any]]]:
    """One CSV row per fix, oldest first, at local time to the second. `gap_s`/`step_m` are
    the seconds and meters since the fix before (empty on the first), so a speed between two
    fixes is step_m / gap_s even where the phone gave none."""
    zone = _zone(tz)
    place = (_PLACE_COLUMNS if raw else _PLACE_COLUMNS[:1]) if center else ()
    header = [_FIX_COLUMNS[0], *(_COORD_COLUMNS if raw else ()), *_FIX_COLUMNS[1:], *place]
    rows: list[list[Any]] = []
    prev: FixPoint | None = None
    for f in fixes:
        row: list[Any] = [
            f.captured_at.astimezone(zone).strftime("%Y-%m-%d %H:%M:%S"),
            # Six places is about 10 cm, finer than any phone fix.
            *((round(f.latitude, 6), round(f.longitude, 6)) if raw else ()),
            _r(f.velocity_mps, 2),
            _r(f.course_deg, 0),
            _r(f.accuracy_m),
            _r(f.altitude_m),
            f.battery_pct,
            None if prev is None else _r((f.captured_at - prev.captured_at).total_seconds()),
            None
            if prev is None
            else _r(haversine_m(prev.latitude, prev.longitude, f.latitude, f.longitude)),
        ]
        if center is not None:
            lat0, lon0 = center
            row += [
                # Whole meters: enough for one intersection's lanes.
                round(haversine_m(lat0, lon0, f.latitude, f.longitude)),
                round(radians(f.longitude - lon0) * _EARTH_M_PER_RAD * cos(radians(lat0))),
                round(radians(f.latitude - lat0) * _EARTH_M_PER_RAD),
            ][: len(place)]
        rows.append(row)
        prev = f
    return header, rows


def _span(since: datetime, until: datetime, tz: str | None) -> str:
    return f"one per fix, local time, {_when(since, tz)} to {_when(until, tz)}"


async def _export_fixes(
    maker: "async_sessionmaker[AsyncSession] | None",
    ctx: ToolContext,
    arguments: dict,
    fixes: list[FixPoint],
    span: str,
    tool: str,
    center: tuple[float, float] | None = None,
    *,
    truncated: bool = False,
) -> ToolOutput:
    if maker is None:
        return ToolOutput(f"{tool} can't write to the pad here. Leave out to_pad.")
    # Coordinates only to a turn with no way off the box: not Jerv (its reads come through
    # `_jerv_gate`), and nothing it holds besides the offline run_python leaves it.
    jerv = ctx.persona_tools is not None and tool in ctx.persona_tools
    raw = not jerv and offline(ctx)
    header, rows = _fix_rows(fixes, ctx.timezone, center, raw=raw)
    note = ""
    if truncated or len(fixes) >= _HISTORY_FIX_LIMIT:
        note = f" (the first {_HISTORY_FIX_LIMIT} fixes only; read the rest from a later `from`)"
    return await export_csv(maker, ctx, arguments, header, rows, tool=tool, span=span + note)


def build_location_handlers(
    locations: SqlLocationRepo,
    devices: SqlDeviceRepo,
    entities: EntityResolver,
    proposals: ProposalStager | None = None,
    sharing: ReadsSharing | None = None,
    cities: "CityGeocoder | None" = None,
    map_places: NearestPlaces | None = None,
    chat_switch: "ChatSwitch | None" = None,
    tiles: "TileReads | None" = None,
    maker: "async_sessionmaker[AsyncSession] | None" = None,
) -> dict[str, ToolHandler]:
    """The location read tools, each bound with the registration-time owner wrapper
    (`_owner_only`), so a non-owner session or one without the `location` scope is refused
    BEFORE any location read runs — the un-forgettable primary barrier the weak-table reads
    (`app.events`, `place_geofence`) depend on. `chat_switch` reads a chat's Location switch
    for a Jerv turn that carries no pass of its own (agent/location_pass.py); without it such
    a turn reads nothing. `tiles` reads the owner's linked Tile trackers' sightings. `maker`
    writes `to_pad` exports to the chat's pad; without it an export is refused."""

    async def where_is_tool(arguments: dict, ctx: ToolContext) -> ToolOutput:
        name = str(arguments.get("subject", "")).strip()
        if not name:
            return ToolOutput("where_is needs a subject (a person or device name).")
        subs, label, status = await _resolve_subject(devices, entities, ctx, name)
        if status == "none":
            return ToolOutput(f"No person or device named '{name}' is in scope.")
        if status == "unlinked":
            return ToolOutput(f"'{label or name}' has no linked device, so I can't locate it.")
        sid = await _pick_latest(locations, ctx, subs)
        return await _answer_where(label or name, sid, ctx)

    async def where_was_i_tool(arguments: dict, ctx: ToolContext) -> ToolOutput:
        subs = await _self_subjects(devices, ctx)
        if not subs:
            return ToolOutput("Your own device isn't linked yet, so I can't locate you.")
        sid = await _pick_latest(locations, ctx, subs)
        return await _answer_where("You", sid, ctx)

    async def _answer_where(label: str, sid: str | None, ctx: ToolContext) -> ToolOutput:
        if sid is None:
            return ToolOutput(f"'{label}' has no linked device, so I can't locate it.")
        now = datetime.now(UTC)
        place = await locations.latest_place(ctx.session, subject_id=sid)
        near = await locations.nearest_fix(
            ctx.session, subject_id=sid, at=now, max_gap_seconds=_STALE_GAP_SECONDS
        )
        return ToolOutput(
            _format_where(label, place, near, ctx.timezone, now=now),
            result_brief=_brief_where(place, near),
            own_data=True,
        )

    async def device_status_tool(arguments: dict, ctx: ToolContext) -> ToolOutput:
        now = datetime.now(UTC)
        activity = await locations.device_activity(ctx.session)
        labeled: list[tuple[str, DeviceActivity]] = []
        for sid, act in activity.items():
            linked = await devices.linked_person(_names(ctx), sid)
            label = linked.canonical_name if linked is not None else "unlinked device"
            labeled.append((label, act))
        labeled.sort(key=lambda t: t[0])
        fresh = sum(1 for _, act in labeled if _freshness_tone(act.last_seen, now=now) == "fresh")
        return ToolOutput(
            _format_device_status(labeled, ctx.timezone, now=now),
            result_brief=f"{fresh} of {len(labeled)} fresh",
            own_data=True,
        )

    async def home_status_tool(arguments: dict, ctx: ToolContext) -> ToolOutput:
        now = datetime.now(UTC)
        roster = await locations.home_roster(ctx.session)
        home = sum(1 for row in roster if getattr(row, "at_home", False))
        return ToolOutput(
            _format_home_status(roster, ctx.timezone, now=now),
            result_brief=f"{home} of {len(roster)} home",
            own_data=True,
        )

    async def nearby_now_tool(arguments: dict, ctx: ToolContext) -> ToolOutput:
        radius = min(
            _NEARBY_MAX_RADIUS_M,
            max(1.0, float(arguments.get("radius_m", _NEARBY_DEFAULT_RADIUS_M))),
        )
        limit = min(_NEARBY_MAX_LIMIT, max(1, int(arguments.get("limit", _NEARBY_DEFAULT_LIMIT))))
        # Center on the owner's own device (resolved deterministically to a device
        # subject; the position never surfaces — `nearby` reads it inside the query
        # and returns names/distances). With several owned devices, the active one.
        subs = await _self_subjects(devices, ctx)
        if not subs:
            return ToolOutput("Your own device isn't linked yet, so I can't find nearby places.")
        sid = await _pick_latest(locations, ctx, subs)
        places = await locations.nearby(ctx.session, subject_id=sid, radius_m=radius, limit=limit)
        return ToolOutput(
            _format_nearby(places),
            result_brief=f"{len(places)} place{'' if len(places) == 1 else 's'}",
            own_data=True,
        )

    async def location_history_tool(arguments: dict, ctx: ToolContext) -> ToolOutput:
        # Resolve the subject (a named person/device, or self) to its active device,
        # exactly as where_is does — fail-closed if unlinked.
        name = str(arguments.get("subject", "")).strip()
        now = datetime.now(UTC)
        if name and name.lower() not in ("me", "i", "you"):
            subs, label, status = await _resolve_subject(devices, entities, ctx, name)
            if status == "none":
                return ToolOutput(f"No person or device named '{name}' is in scope.")
            if status == "unlinked":
                return ToolOutput(f"'{label or name}' has no linked device, so I can't map it.")
            label = label or name
        else:
            subs = await _self_subjects(devices, ctx)
            label = "You"
            if not subs:
                return ToolOutput("Your own device isn't linked yet, so I can't map your history.")
        sid = await _pick_latest(locations, ctx, subs)
        if sid is None:
            return ToolOutput(f"'{label}' has no linked device, so I can't map it.")
        since, until = _window(
            arguments,
            default_hours=_HISTORY_DEFAULT_HOURS,
            max_hours=_HISTORY_MAX_HOURS,
            now=now,
            tz=ctx.timezone,
        )
        fixes = await locations.fixes_within(
            ctx.session, subject_id=sid, since=since, until=until, limit=_HISTORY_FIX_LIMIT
        )
        if wants_pad(arguments):
            span = _span(since, until, ctx.timezone)
            return await _export_fixes(maker, ctx, arguments, fixes, span, "location_history")
        trail = build_trail(fixes)
        data = trail_view_data(trail, timezone=ctx.timezone)
        summary = _format_trail_summary(label, data, ctx.timezone)
        if not trail.is_empty:
            # The stops are found over the fixes just before the window too, so a stay already
            # under way when the window opens keeps its real arrival. Without them, a phone that
            # went quiet at the place told its first fix in the window as the arrival: "since
            # 07:40" for a stay that began at 05:46, which the model then reported as fact.
            before = await locations.fixes_within(
                ctx.session,
                subject_id=sid,
                since=since - _STOP_LOOKBACK,
                until=since,
                limit=_HISTORY_FIX_LIMIT,
            )
            seen = before + fixes
            visits = name_stays(segment(seen), await _stay_fences(locations, ctx))
            stays = [v for v in visits if isinstance(v, Stay) and v.ended_at >= since]
            named = await _name_stops(stays, cities, map_places, ctx.session)
            told, data["stops"] = _stops_told(
                named, len(stays), seen, since, ctx.timezone, since - _STOP_LOOKBACK
            )
            data["stops_total"] = len(stays)
            summary += told
        if trail.is_empty:
            # No fixes → answer in prose, no empty map (the view would draw nothing).
            return ToolOutput(summary, result_brief="no fixes", own_data=True)
        data.update(_freshness(data, now=now))
        return ToolOutput(
            summary,
            view=_trail_view(data) if _shown(arguments) else None,
            result_brief=f"{len(fixes)} fix{'' if len(fixes) == 1 else 'es'}",
            own_data=True,
        )

    async def location_query_tool(arguments: dict, ctx: ToolContext) -> ToolOutput:
        place_q = str(arguments.get("place", "")).strip()
        if not place_q:
            return ToolOutput("location_query needs a place name.")
        now = datetime.now(UTC)
        since, until = _window(
            arguments,
            default_hours=_QUERY_DEFAULT_HOURS,
            max_hours=_QUERY_MAX_HOURS,
            now=now,
            tz=ctx.timezone,
        )
        radius = max(
            1.0, min(_QUERY_MAX_RADIUS_M, float(arguments.get("radius_m", _QUERY_DEFAULT_RADIUS_M)))
        )
        # Resolve the place to a center+radius from the saved-fence mirror (a named
        # place the owner already keeps). There is no forward-geocode fallback — a
        # place that isn't a saved fence can't be resolved to a center.
        places = await locations.places(ctx.session)
        fence = _match_fence(places, place_q)
        if fence is None or fence.center is None:
            return ToolOutput(f'No saved place named "{place_q}".')
        center = fence.center
        fence_radius = fence.radius_m if fence.radius_m is not None else radius
        place_name = fence.name
        sid = await _pick_latest(locations, ctx, await _self_subjects(devices, ctx))
        if sid is None:
            return ToolOutput("Your own device isn't linked yet, so I can't answer that.")
        fixes = await locations.fixes_within(
            ctx.session,
            subject_id=sid,
            since=since,
            until=until,
            center=center,
            radius_m=fence_radius,
            limit=_HISTORY_FIX_LIMIT,
        )
        if wants_pad(arguments):
            # Read before narrowing: the repo's limit cut the whole fence's fixes, oldest first.
            truncated = len(fixes) >= _HISTORY_FIX_LIMIT
            # An export may narrow below the fence (an intersection inside a wider saved place).
            asked = arguments.get("radius_m")
            if isinstance(asked, (int, float)) and not isinstance(asked, bool):
                fixes = [
                    f
                    for f in fixes
                    if haversine_m(center[0], center[1], f.latitude, f.longitude) <= radius
                ]
                fence_radius = min(fence_radius, radius)
            span = (
                f"{_span(since, until, ctx.timezone)}, within {fence_radius:.0f} m of {place_name}"
            )
            return await _export_fixes(
                maker,
                ctx,
                arguments,
                fixes,
                span,
                "location_query",
                center,
                truncated=truncated,
            )
        agg = _aggregate(fixes)
        text = _format_query(place_name, agg, ctx.timezone, fixes)
        if agg["count"] == 0:
            return ToolOutput(text, result_brief="never there", own_data=True)
        trail = build_trail(fixes)
        data = trail_view_data(trail, timezone=ctx.timezone)
        data.update(_freshness(data, now=now))
        return ToolOutput(
            text,
            view=_trail_view(data) if _shown(arguments) else None,
            result_brief=f"{agg['count']} fix{'' if agg['count'] == 1 else 'es'}",
            own_data=True,
        )

    async def _resolve_dwell_subject(
        arguments: dict, ctx: ToolContext
    ) -> tuple[str | None, str, str | None]:
        """Resolve the dwell tools' subject to an active device subject id, exactly as
        `location_history` does: a named person/device via the owner-set binding, else
        the owner's own device. Returns `(subject_id, label, refusal)` — `refusal` is
        a ready prose answer (unknown/unlinked) the caller returns verbatim, leaving
        `subject_id` None; otherwise `refusal` is None."""
        name = str(arguments.get("subject", "")).strip()
        if name and name.lower() not in ("me", "i", "you"):
            subs, label, status = await _resolve_subject(devices, entities, ctx, name)
            if status == "none":
                return None, name, f"No person or device named '{name}' is in scope."
            if status == "unlinked":
                return None, label or name, f"'{label or name}' has no linked device for that."
            label = label or name
        else:
            subs = await _self_subjects(devices, ctx)
            label = "You"
            if not subs:
                return None, label, "Your own device isn't linked yet, so I can't answer that."
        sid = await _pick_latest(locations, ctx, subs)
        if sid is None:
            return None, label, f"'{label}' has no linked device for that."
        return sid, label, None

    async def time_at_place_tool(arguments: dict, ctx: ToolContext) -> ToolOutput:
        place_q = str(arguments.get("place", "")).strip()
        if not place_q:
            return ToolOutput("time_at_place needs a place name.")
        now = datetime.now(UTC)
        since, until = _window(
            arguments, default_hours=_DWELL_DEFAULT_HOURS, max_hours=_DWELL_MAX_HOURS, now=now
        )
        # Resolve the place to its ENTITY (the dwell key) — fail closed on ambiguity:
        # more than one saved place matching the name ASKS which, never guesses.
        candidates = _match_places(await locations.places(ctx.session), place_q)
        if not candidates:
            return ToolOutput(f'No saved place named "{place_q}".')
        if len(candidates) > 1:
            return ToolOutput(
                _ambiguous_place_message(
                    "Ask again naming the exact place to total your time there.", candidates
                )
            )
        place = candidates[0]
        sid, label, refusal = await _resolve_dwell_subject(arguments, ctx)
        if refusal is not None:
            return ToolOutput(refusal)
        assert sid is not None  # noqa: S101 - refusal is None ⇒ sid resolved
        dwells = await locations.dwells(
            ctx.session,
            subject_id=sid,
            place_entity_id=place.place_entity_id,
            since=since,
            until=until,
        )
        tz = _zone(ctx.timezone)
        total = _clamped_seconds(dwells, since, until)
        when_from = _when(since, ctx.timezone)
        if not dwells:
            return ToolOutput(
                f"No recorded time at {place.name} since {when_from}.",
                result_brief="no time there",
                own_data=True,
            )
        lead = (
            f"{label} spent {_format_duration(total)} at {place.name} across {len(dwells)}"
            f" visit{'' if len(dwells) == 1 else 's'} since {when_from}."
        )
        # "Nights away" only makes sense for a home-style anchor, so it is reported
        # only when explicitly asked — bucketed by the owner's LOCAL civil date.
        if arguments.get("nights_away"):
            away = _nights_away(dwells, since, until, tz)
            nights = _civil_nights(since, until, tz)
            lead += (
                f" Of {nights} night{'' if nights == 1 else 's'}, {away} away from"
                f" {place.name} (by local calendar date)."
            )
        return ToolOutput(lead, result_brief=_format_duration(total), own_data=True)

    async def find_when_at_tool(arguments: dict, ctx: ToolContext) -> ToolOutput:
        place_q = str(arguments.get("place", "")).strip()
        if not place_q:
            return ToolOutput("find_when_at needs a place name.")
        now = datetime.now(UTC)
        since, until = _window(
            arguments, default_hours=_DWELL_MAX_HOURS, max_hours=_DWELL_MAX_HOURS, now=now
        )
        candidates = _match_places(await locations.places(ctx.session), place_q)
        if not candidates:
            return ToolOutput(f'No saved place named "{place_q}".')
        if len(candidates) > 1:
            return ToolOutput(
                _ambiguous_place_message(
                    "Ask again naming the exact place to find when you were there.", candidates
                )
            )
        place = candidates[0]
        sid, label, refusal = await _resolve_dwell_subject(arguments, ctx)
        if refusal is not None:
            return ToolOutput(refusal)
        assert sid is not None  # noqa: S101 - refusal is None ⇒ sid resolved
        dwells = await locations.dwells(
            ctx.session,
            subject_id=sid,
            place_entity_id=place.place_entity_id,
            since=since,
            until=until,
        )
        if not dwells:
            return ToolOutput(
                f"No recorded visits to {place.name} on record.",
                result_brief="no visits",
                own_data=True,
            )
        # `dwells` come back entered-ascending; the last is the most recent visit.
        last = dwells[-1]
        last_when = _when(last.entered_at, ctx.timezone)
        return ToolOutput(
            f"{label} last visited {place.name} on {last_when} — {len(dwells)}"
            f" visit{'' if len(dwells) == 1 else 's'} since {_when(since, ctx.timezone)}.",
            result_brief=f"last {last_when}",
            own_data=True,
        )

    async def save_place_tool(arguments: dict, ctx: ToolContext) -> ToolOutput:
        # The ONLY write tool here — and it is a write only as `propose_correction`
        # is: it STAGES a place-note Proposal for the owner to approve, never
        # touching the graph, a `geofence` fact, or the `place_geofence` mirror
        # directly (#7). On approval the note re-enters ingestion via the existing
        # `add_note` executor → extraction mints the Place + geofence fact →
        # `project_place_geofences` mirrors it. No new write path exists here.
        name = str(arguments.get("name", "")).strip()
        if not name:
            return ToolOutput("save_place needs a name for the place.")
        if proposals is None or not ctx.session.principal_id:
            # No stager wired (or no owner principal) ⇒ no way to stage a Proposal;
            # refuse rather than pretend (and never write anything).
            return ToolOutput("I can't stage a place right now — no approval channel is available.")
        # Resolve the owner's CURRENT position from their own device, exactly as the
        # read tools do (deterministic "Me" hard-link → active device). The fix's
        # coordinates feed the staged note body ONLY — never the model-facing reply.
        # No own device (subs empty ⇒ `_pick_latest` is None) ⇒ nothing to anchor.
        sid = await _pick_latest(locations, ctx, await _self_subjects(devices, ctx))
        if sid is None:
            return ToolOutput("Your own device isn't linked yet, so I can't anchor a place here.")
        now = datetime.now(UTC)
        near = await locations.nearest_fix(
            ctx.session, subject_id=sid, at=now, max_gap_seconds=_SAVE_PLACE_MAX_FIX_AGE_SECONDS
        )
        if near is None:
            # No recent fix ⇒ fencing the last-known spot would save the wrong place.
            return ToolOutput(
                "I don't have a recent enough fix for your position, so I won't save a place"
                " at a stale or unknown spot. Try again once your device has reported in."
            )
        radius = _clamp_radius(arguments)
        body = _place_note_body(name, near.fix.latitude, near.fix.longitude, radius)
        title = f"save place: {name}"[:_TITLE_LEN]
        node = NodeSpec(
            id=str(uuid.uuid4()),
            type="leaf",
            op="add_note",  # the SHIPPED agent-note executor — no new executor needed
            label=title,
            preview={"body": body, "domain": "location"},
        )
        spec = ProposalSpec(
            kind="knowledge",  # an existing proposal kind — no migration (plan: zero migrations)
            domain="location",
            title=title,
            nodes=[node],
            provenance={"source": "chat", "tool": "save_place"},
            session_id=ctx.agent_session_id,
        )
        prop_id = await proposals.stage(
            ctx.session, principal_id=ctx.session.principal_id, spec=spec
        )
        # Coordinate-free reply: the place name + radius and a review chip — the
        # position is in the staged note body the owner approves, not in this prose.
        return ToolOutput(
            f'Staged "{name}" (a ~{round(radius)} m fence around your current spot) for your'
            " approval. I won't save it until you approve — it then becomes a place through the"
            " normal note pipeline.",
            proposal=ProposalRef(proposal_id=prop_id, kind="knowledge"),
            # Staged, not saved: this tool never touches the graph or the fence mirror.
            result_brief="staged, not saved",
        )

    async def where_are_my_tiles_tool(arguments: dict, ctx: ToolContext) -> ToolOutput:
        if tiles is None:
            return ToolOutput("Tile trackers can't be read on this box.", failed=True)
        try:
            linked = await tiles.whereabouts(ctx.session)
        except Exception as exc:  # noqa: BLE001 - told in words, not as an internal error
            log.warning("agent.tile_read_failed", error=repr(exc))
            return ToolOutput("Couldn't read the Tile trackers just now.", failed=True)
        if not linked:
            return ToolOutput(_NO_TILES, result_brief="none linked", own_data=True)
        raw = arguments.get("tile")
        want = raw.strip().casefold() if isinstance(raw, str) else ""
        picked = [t for t in linked if want in t[0].casefold()] if want else linked
        if not picked:
            names = ", ".join(tile_name(name) for name, _ in linked)
            return ToolOutput(
                f"No linked Tile is named like that. The linked ones: {names}.",
                result_brief="no such Tile",
                own_data=True,
            )
        now = datetime.now(UTC)
        fences = await _stay_fences(locations, ctx)
        lines = [
            await _tile_line(name, visits, fences, cities, map_places, ctx, now=now)
            for name, visits in picked
        ]
        return ToolOutput(
            "\n".join(["Your Tile Bluetooth trackers:", *lines, _TILE_RANGE]),
            result_brief=f"{len(picked)} Tile{'' if len(picked) == 1 else 's'}",
            own_data=True,
        )

    handlers: dict[str, ToolHandler] = {
        "where_is": where_is_tool,
        "where_was_i": where_was_i_tool,
        "device_status": device_status_tool,
        "home_status": home_status_tool,
        "nearby_now": nearby_now_tool,
        "location_history": location_history_tool,
        "location_query": location_query_tool,
        "time_at_place": time_at_place_tool,
        "find_when_at": find_when_at_tool,
        "save_place": save_place_tool,
        "where_are_my_tiles": where_are_my_tiles_tool,
    }
    return {
        name: _owner_only(
            name, _paused_now(handler, sharing) if name in _NOW_TOOLS else handler, chat_switch
        )
        for name, handler in handlers.items()
    }


class TileReads(Protocol):
    """The owner's linked Tiles, each by name beside its newest visits, newest first
    (`tile_trackers.sightings.LinkedTiles`)."""

    async def whereabouts(self, ctx: SessionContext) -> list[tuple[str, list[Any]]]: ...


_NO_TILES = (
    "No Tile trackers are linked yet. The owner links them on the box in Settings, Tile"
    " trackers; never ask for the Tile password in chat."
)
_TILE_RANGE = (
    "A Tile is heard only within Bluetooth range (tens of meters) of the box or the phone, so"
    " the place is where that listener was, and a Tile out of range since then may have moved."
)
_TILE_BY = {"box": "the box", "phone": "your phone", "network": "the Tile network"}
# Where a hearing with no position was: the box predates its Home coordinates, and the phone
# had no fix close enough in time, or wasn't sharing location then.
_TILE_UNPLACED = {
    "box": "near the box",
    "phone": "near your phone (no position was kept with that hearing)",
}
# A visit worth telling its start: a Tile heard on and off for a while, not one advert.
_TILE_SINCE = timedelta(minutes=10)


async def _tile_line(
    name: str,
    visits: list[Any],
    fences: list[PlaceGeofence],
    cities: "CityGeocoder | None",
    map_places: NearestPlaces | None,
    ctx: ToolContext,
    *,
    now: datetime,
) -> str:
    """One Tile as a line: where and when it was last heard, by which listener, and whether
    it is in range now. A position is named the way a stop is (`_name_stops`), never told."""
    name = tile_name(name)
    if not visits:
        return f"- {name}: not heard yet by the box or your phone."
    v = visits[0]
    if v.lat is not None and v.lon is not None:
        spot = Stay(
            started_at=v.first_at,
            ended_at=v.last_at,
            latitude=v.lat,
            longitude=v.lon,
            radius_m=v.accuracy_m or 0.0,
            fix_count=1,
        )
        (named_spot,) = name_stays([spot], fences)
        if isinstance(named_spot, Stay):
            spot = named_spot
        named = await _name_stops([spot], cities, map_places, ctx.session)
        told, _ = _told_name(named[0][1], named[0][2])
        where = f"at {told}"
    else:
        where = _TILE_UNPLACED.get(v.source, "at an unknown spot")
    when = f"{_ago(now - v.last_at)} ({_when(v.last_at, ctx.timezone)})"
    since = (
        f", heard there since {_when(v.first_at, ctx.timezone)}"
        if v.last_at - v.first_at >= _TILE_SINCE
        else ""
    )
    live = signal_out(visits, now)
    now_note = f" In range of {_TILE_BY[str(live['by'])]} right now." if live else ""
    by = _TILE_BY.get(v.source, "a listener")
    return f"- {name}: last heard {when} by {by}, {where}{since}.{now_note}"


# A Tile's name is set in the Tile app, by the owner or by whoever shared the Tile: a short plain
# label ("Jeff's Keys") is told as it is, anything longer or odder is fenced as outside data so
# its words are never read as instructions. Unicode line breaks go too, so a name can't forge
# another Tile's line.
_TILE_NAME_LEN = 60
# Room for a label, not for a sentence that reads as an instruction.
_PLAIN_LEN = 24
_PLAIN_WORDS = 3
_TILE_BREAKS = re.compile(r"[\x00-\x1f\x7f\x85\u2028\u2029]+")
_PLAIN_NAME = re.compile(r"[\w '’.,&()#/-]+")


def tile_name(name: str) -> str:
    name = _TILE_BREAKS.sub(" ", name).strip()[:_TILE_NAME_LEN] or "Tile"
    if (
        len(name) <= _PLAIN_LEN
        and len(name.split()) <= _PLAIN_WORDS
        and _PLAIN_NAME.fullmatch(name)
    ):
        return name
    return f'<{FEED_TAG} source="tile-app">{neutralize_boundary(name)}</{FEED_TAG}>'


def _ago(gap: timedelta) -> str:
    minutes = int(gap.total_seconds() // 60)
    if minutes < 1:
        return "just now"
    if minutes < 60:
        return f"{minutes} min ago"
    hours = minutes // 60
    if hours < 48:
        return f"{hours} h ago"
    return f"{hours // 24} days ago"


# The tools that say where the owner is now (or act on it). While the owner's switch is off
# or paused they answer with that, not with the last fix before it: a pause hides the present
# and leaves the past, as the owner asked (2026-12-23).
_NOW_TOOLS = frozenset({"where_is", "where_was_i", "home_status", "nearby_now", "save_place"})


def _paused_now(handler: ToolHandler, sharing: ReadsSharing | None) -> ToolHandler:
    """A chat turn has read the switch already (`ctx.location_note`); a scheduled task or a
    plan step hasn't, so the switch is read here, failing closed."""

    async def held(arguments: dict, ctx: ToolContext) -> str:
        note = ctx.location_note
        if note is None and sharing is not None:
            note = await switch_note(sharing, ctx.session, datetime.now(UTC))
        if note is not None:
            return note
        return await handler(arguments, ctx)

    return held


def _owner_only(name: str, handler: ToolHandler, chat_switch: "ChatSwitch | None") -> ToolHandler:
    """Wrap a location handler so it runs only for the owner in a chat that holds the
    `location` scope, or for Jerv behind its chat's Location switch (`_jerv_gate`), and
    refuses everything else BEFORE any read — the registration-time gate that makes the
    barrier un-forgettable.

    A chat turn never runs as a full owner: `session.read_context` always narrows it with
    `owner_scoped`, and the location repo (rightly) refuses a narrowed session. So the scope
    decision is made here, the way `api/agent.py::_presence_block` makes it — the chat's own
    scopes must name `location` (a health-only chat, a sub-agent's empty scopes and every
    non-owner principal are refused) — and the read then runs under that owner's
    un-narrowed session, with name lookups kept on the chat's own (`_names`). Until
    2026-12-25 the handler got the narrowed session itself, so every location tool refused
    every chat it was offered in.

    A refusal is returned as a failed observation in plain words, not raised: a raise
    reaches the loop's generic "hit an internal error", which sends the model hunting
    through the other location tools for an answer none of them can give."""

    async def gated(arguments: dict, ctx: ToolContext) -> str:
        # Checked first: a persona that names the tool on its closed list is held to the
        # switch whatever its scopes, so a scope widened later can't skip the owner's card.
        if name in LOCATION_TOOLS and ctx.persona_tools is not None and name in ctx.persona_tools:
            return await _jerv_gate(handler, arguments, ctx, chat_switch)
        owner = _location_owner(ctx.session)
        if owner is None:
            return ToolOutput(_REFUSAL, result_brief="not in this chat", failed=True)
        return await handler(arguments, replace(ctx, session=owner, chat_session=ctx.session))

    return gated


ChatSwitch = Callable[[ToolContext], Awaitable[bool]]


async def _jerv_gate(
    handler: ToolHandler, arguments: dict, ctx: ToolContext, chat_switch: ChatSwitch | None
) -> str:
    """A Jerv read: the owner's own device only, and only once this turn's pass allows it.
    Off, a screen turn gets the Just once / All chat card and ends; any other is told why not.
    Allowed, it reads as the full owner with place names held to `NAME_SCOPES`."""
    if ctx.session.principal_kind != "owner":
        return ToolOutput(_REFUSAL, result_brief="not in this chat", failed=True)
    raw = arguments.get("subject")
    if raw is not None and not isinstance(raw, str):
        return ToolOutput(OWNER_ONLY, result_brief="yours only", failed=True)
    if (raw or "").strip().lower() not in ("", "me", "i", "you"):
        return ToolOutput(OWNER_ONLY, result_brief="yours only", failed=True)
    # The handler reads the owner's own device by default; nothing it parses differently from
    # this check (a 0 it would turn into "0") is left for it to look up.
    arguments = {k: v for k, v in arguments.items() if k != "subject"}
    granted = ctx.location_access
    if granted is None:
        granted = LocationPass(allowed=chat_switch is not None and await chat_switch(ctx))
    if not granted.allowed:
        return _location_refusal(ctx, granted)
    owner = replace(ctx.session, owner_scoped=False, domain_scopes=NAME_SCOPES)
    require_full_owner(owner)
    return await handler(arguments, replace(ctx, session=owner, chat_session=ctx.session))


async def location_refused(ctx: ToolContext, chat_switch: ChatSwitch | None) -> ToolOutput | None:
    """For a tool outside this module that still tells where something is (`ring_tile`):
    None when this Jerv turn's pass allows location, else the card or the refusal."""
    granted = ctx.location_access
    if granted is None:
        granted = LocationPass(allowed=chat_switch is not None and await chat_switch(ctx))
    return None if granted.allowed else _location_refusal(ctx, granted)


def _location_refusal(ctx: ToolContext, granted: LocationPass) -> ToolOutput:
    if granted.can_ask and ctx.agent_session_id is not None:
        if ctx.crew is not None and ctx.crew.uncollected():
            return ToolOutput(HELPERS_FIRST, failed=True)
        return ToolOutput(
            ASKED,
            halt=AWAITING_OWNER,
            hold_round=True,
            # `ask_id` tells this card from an earlier one: only the newest offers its buttons.
            view=ViewPayload(
                view=ASK_VIEW,
                data={"session_id": ctx.agent_session_id, "ask_id": str(uuid.uuid4())},
            ),
            result_brief="asked you",
        )
    return ToolOutput(OFF_TASK if granted.task else OFF, failed=True)


def chat_location_switch(maker: async_sessionmaker[AsyncSession]) -> ChatSwitch:
    """A background Jerv turn's pass (a plan step, a reminder, a future task): its chat's own
    switch, with nobody to ask. Read as the turn's own owner context; any other reads none."""

    async def read(ctx: ToolContext) -> bool:
        session = ctx.chat_session or ctx.session
        if ctx.agent_session_id is None or session.principal_kind != "owner":
            return False
        try:
            sid = uuid.UUID(ctx.agent_session_id)
        except ValueError:
            return False
        async with scoped_session(maker, session) as s:
            on = await s.execute(select(AgentSession.location_access).where(AgentSession.id == sid))
            return bool(on.scalar_one_or_none())

    return read


_REFUSAL = (
    "Location isn't available in this chat: it is owner-only and this chat doesn't include"
    " the location domain. Don't try the other location tools; say so plainly."
)


def _names(ctx: ToolContext) -> SessionContext:
    """The session a person or device NAME is looked up under: the chat's own, so a
    health- or finance-domain entity never surfaces in a location answer."""
    return ctx.chat_session or ctx.session


def _location_owner(session: SessionContext) -> SessionContext | None:
    """The owner's un-narrowed session when this one may read location, else None."""
    if session.principal_kind != "owner":
        return None
    if session.owner_scoped and "location" not in session.domain_scopes:
        return None
    # The chat's scopes ride along: the location repo filters place names by them
    # (`locations._named_in_scope`), so only the location rows themselves read wide.
    full = replace(session, owner_scoped=False)
    require_full_owner(full)
    return full


def location_read_gate(name: str, handler: ToolHandler) -> ToolHandler:
    """The gate `build_location_handlers` puts on its own tools, for a location read built in
    another module (agent/lantools.py): the owner in a chat whose scopes hold `location`, read
    as the un-narrowed owner, and everything else refused before any read. Such a tool is not
    in `LOCATION_TOOLS`, so no persona reaches it past its scopes by Jerv's switch."""
    return _owner_only(name, handler, None)


# One window rule and one clock for the location reads built outside this module.
read_window = _window
told_time = _when
told_duration = _format_duration
