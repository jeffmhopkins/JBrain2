"""What a persona's creature can look up while it talks (docs/plans/GROWBOT_PLAN.md "Brain
tools"): the web, and where its person is right now.

Both answer in a few short spoken lines, because the creature reads them aloud on the follow-up
thought, and both are reached only through `api/growbot_brain.py`'s gate. They call the box's
own services directly rather than jerv's agent loop (owner, 2026-12-22: keep the GrowBot apart
from jerv, and keep its replies fast): one search, or a handful of indexed reads, and no model.

Where answers in names, a distance and a direction of travel, never a coordinate: the creature
is a robot in a room, and its words are heard by whoever is there.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final, Protocol

from jbrain.citygeocode import CityHit
from jbrain.db.session import SessionContext
from jbrain.locations import DeviceActivity, FixPoint, LatestPlace, NearbyPlace, NearestFix
from jbrain.web.search import SearchResult

WEB_HITS: Final = 3
# One hit, as it is said aloud: a sentence or two.
HIT_CHARS: Final = 240
# A fix older than this is where the person WAS: said so, and given no speed or heading.
STALE_S: Final = 30 * 60.0
STALE_TD: Final = timedelta(seconds=STALE_S)
# Older than a day, a fix says nothing about where the person is now.
FIX_DAY_S: Final = 24 * 3600.0
# Below this the phone is standing still or walking slowly in place; GPS jitter alone reads
# as a few km/h, so a parked car would otherwise be "moving north at 2 mph".
MOVING_MPS: Final = 1.5
NEARBY_M: Final = 2000.0
NEARBY_MAX: Final = 3
_M_PER_MILE: Final = 1609.344
_COMPASS: Final = (
    "north",
    "northeast",
    "east",
    "southeast",
    "south",
    "southwest",
    "west",
    "northwest",
)
# A search for something "near me" is asked about the person's town instead: the web's
# engines cannot know where "me" is. Only the town (never a street) leaves the box.
_NEAR_ME: Final = re.compile(r"\b(near\s+(me|here|us)|nearby|around\s+here|close\s+by)\b", re.I)


class Searcher(Protocol):
    async def search(self, query: str, limit: int) -> SearchResult: ...


class Locations(Protocol):
    async def device_activity(self, ctx: SessionContext) -> dict[str, DeviceActivity]: ...

    async def nearest_fix(
        self, ctx: SessionContext, *, subject_id: str, at: datetime, max_gap_seconds: float
    ) -> NearestFix | None: ...

    async def latest_place(self, ctx: SessionContext, *, subject_id: str) -> LatestPlace | None: ...

    async def nearby(
        self,
        ctx: SessionContext,
        *,
        subject_id: str | None = None,
        center: tuple[float, float] | None = None,
        radius_m: float,
        limit: int,
    ) -> list[NearbyPlace]: ...


class Devices(Protocol):
    async def owner_device_subjects(self, ctx: SessionContext) -> list[str]: ...


class Geocoder(Protocol):
    def nearest(self, lat: float, lon: float) -> CityHit | None: ...


@dataclass(frozen=True)
class Found:
    n: int
    text: str


def _clip(said: str, most: int = HIT_CHARS) -> str:
    said = " ".join(said.replace("<b>", "").replace("</b>", "").split())
    return said if len(said) <= most else said[:most].rsplit(" ", 1)[0] + "…"


def compass(deg: float) -> str:
    return _COMPASS[round((deg % 360) / 45) % 8]


def miles(m: float) -> str:
    mi = m / _M_PER_MILE
    if mi < 0.1:
        return "right here"
    return f"{mi:.1f} miles" if mi < 10 else f"{round(mi)} miles"


def ago(seconds: float) -> str:
    minutes = round(seconds / 60)
    if minutes < 1:
        return "just now"
    if minutes < 60:
        return f"{minutes} minute{'' if minutes == 1 else 's'} ago"
    hours = round(minutes / 60)
    return f"{hours} hour{'' if hours == 1 else 's'} ago"


def wants_town(query: str) -> bool:
    return _NEAR_ME.search(query) is not None


def near_me(query: str, town: str | None) -> str:
    """`query` with a "near me" turned into the person's town, when one is known."""
    if not town or not _NEAR_ME.search(query):
        return query
    return " ".join(_NEAR_ME.sub(f"near {town}", query).split())


def web_lines(found: SearchResult) -> Found:
    """A search as the creature says it: an instant answer or a knowledge panel first, then the
    top hits, each its site and a sentence."""
    lines: list[str] = [f"- {_clip(a)}" for a in found.answers[:1]]
    if found.infobox is not None and found.infobox.content:
        lines.append(f"- ({found.infobox.title}) {_clip(found.infobox.content)}")
    for hit in found.hits[:WEB_HITS]:
        said = _clip(hit.snippet) or _clip(hit.title)
        if said:
            lines.append(f"- ({_clip(hit.title, 80)}) {said}")
    return Found(n=len(lines), text="\n".join(lines))


async def web(searcher: Searcher, query: str, town: str | None = None) -> Found:
    return web_lines(await searcher.search(near_me(query, town), WEB_HITS + 2))


def where_lines(
    fix: FixPoint | None,
    place: LatestPlace | None,
    town: CityHit | None,
    nearby: list[NearbyPlace],
    *,
    now: datetime,
) -> Found:
    """Where the person is, how fast and which way they are going, and the saved places close
    by, in names and miles only."""
    if fix is None:
        return Found(0, "")
    age = (now - fix.captured_at).total_seconds()
    stale = age > STALE_S
    lines: list[str] = []
    if place is not None and not stale:
        lines.append(f"- at {place.place_name}")
    if town is not None:
        far = "" if town.distance_m < 1000 else f" ({miles(town.distance_m)} from its center)"
        lines.append(f"- {'was last ' if stale else ''}in or near {town.label}{far}")
    if not stale:
        moving = fix.velocity_mps is not None and fix.velocity_mps >= MOVING_MPS
        if moving and fix.velocity_mps is not None:
            mph = round(fix.velocity_mps * 3600 / _M_PER_MILE)
            way = f" heading {compass(fix.course_deg)}" if fix.course_deg is not None else ""
            lines.append(f"- moving at about {mph} mph{way}")
        elif fix.velocity_mps is not None:
            lines.append("- not moving")
        if fix.altitude_m is not None and moving:
            lines.append(f"- about {round(fix.altitude_m * 3.28084):,} feet up")
    for p in nearby:
        if place is None or p.name != place.place_name:
            far = miles(p.distance_m)
            lines.append(
                f"- {p.name} is {far}" if far == "right here" else f"- {p.name} is {far} away"
            )
    lines.append(f"- their phone last reported this {ago(age)}")
    return Found(n=len(lines), text="\n".join(lines))


async def _active(locations: Locations, devices: Devices, ctx: SessionContext) -> str | None:
    subs = await devices.owner_device_subjects(ctx)
    if len(subs) <= 1:
        return subs[0] if subs else None
    activity = await locations.device_activity(ctx)
    floor = datetime.min.replace(tzinfo=UTC)
    return max(subs, key=lambda s: (a.last_seen if (a := activity.get(s)) else None) or floor)


async def latest_fix(
    locations: Locations, devices: Devices, ctx: SessionContext, *, now: datetime
) -> tuple[str | None, FixPoint | None]:
    """The owner's active device and its newest fix of the last day (nothing is newer than
    now, so the fix nearest to now is the newest)."""
    sid = await _active(locations, devices, ctx)
    if sid is None:
        return None, None
    near = await locations.nearest_fix(ctx, subject_id=sid, at=now, max_gap_seconds=FIX_DAY_S)
    return sid, near.fix if near is not None else None


async def town_of(geocoder: Geocoder, fix: FixPoint | None) -> CityHit | None:
    if fix is None:
        return None
    return await asyncio.to_thread(geocoder.nearest, fix.latitude, fix.longitude)


async def where(
    locations: Locations,
    devices: Devices,
    geocoder: Geocoder,
    ctx: SessionContext,
    *,
    now: datetime | None = None,
) -> Found:
    now = now or datetime.now(UTC)
    sid, fix = await latest_fix(locations, devices, ctx, now=now)
    if sid is None or fix is None:
        return Found(0, "")
    place, town, nearby = await asyncio.gather(
        locations.latest_place(ctx, subject_id=sid),
        town_of(geocoder, fix),
        locations.nearby(ctx, subject_id=sid, radius_m=NEARBY_M, limit=NEARBY_MAX + 1),
    )
    return where_lines(fix, place, town, nearby[:NEARBY_MAX], now=now)
