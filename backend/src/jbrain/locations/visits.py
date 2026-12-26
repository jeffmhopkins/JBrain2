"""Stays and trips worked out from the fixes themselves, for the timeline.

The crossing timeline only has something to say once the owner has saved places, so a
day spent anywhere else was blank (owner, 2026-12-23: "I want to keep the timeline").
This reads the fix stream instead: a stay is the phone holding within `STAY_RADIUS_M`
of one spot for at least `MIN_STAY`, and a trip is the movement between two stays.

Pure (no DB, no clock), like `trail.py`. Fixes the phone itself marked as poor are left
out, since a jittery indoor fix would break one stay into several. The phone reports at
most every 15 minutes while it sits still, so a quiet span with no movement across it
is still one stay; one that ends somewhere else is a trip whose route is unknown
(`gap`), never a line drawn across it.
"""

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from math import asin, cos, radians, sin, sqrt

from jbrain.locations import FixPoint, PlaceGeofence

STAY_RADIUS_M = 75.0
MIN_STAY = timedelta(minutes=5)
# The longest the phone stays silent while it sits still.
HEARTBEAT = timedelta(minutes=15)
# A town driving speed, for a departure fix that carries none.
_DRIVE_MPS = 13.0
# A departure speed past this is a bad reading.
_MAX_MPS = 40.0
# How long the fixes themselves must show the phone held still before the quiet after them
# counts: longer than a traffic light, shorter than the shortest errand seen (3 minutes).
_HELD_SEEN = timedelta(minutes=2)
# A quiet span longer than this inside a trip means the route across it is unknown.
MAX_TRIP_GAP = timedelta(minutes=30)
# Worse than this, a fix says too little about where the phone was.
MAX_ACCURACY_M = 100.0
# Two stays this close, with only a short hop between, are one stay that jittered.
_MERGE_RADIUS_M = 2 * STAY_RADIUS_M
_MERGE_HOP = timedelta(minutes=3)
_EARTH_RADIUS_M = 6_371_000.0


@dataclass(frozen=True)
class Stay:
    started_at: datetime
    ended_at: datetime
    latitude: float
    longitude: float
    radius_m: float
    fix_count: int
    place_entity_id: str | None = None
    place_name: str | None = None

    @property
    def seconds(self) -> float:
        return (self.ended_at - self.started_at).total_seconds()


@dataclass(frozen=True)
class Trip:
    started_at: datetime
    ended_at: datetime
    distance_m: float
    max_speed_mps: float | None
    fix_count: int
    gap: bool

    @property
    def seconds(self) -> float:
        return (self.ended_at - self.started_at).total_seconds()


Visit = Stay | Trip


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = radians(lat1), radians(lat2)
    h = sin((p2 - p1) / 2) ** 2 + cos(p1) * cos(p2) * sin(radians(lon2 - lon1) / 2) ** 2
    return 2 * _EARTH_RADIUS_M * asin(min(1.0, sqrt(h)))


def usable(fixes: list[FixPoint]) -> list[FixPoint]:
    """The fixes `segment` reads: a poor fix is noise, never a stay's edge."""
    return [f for f in fixes if f.accuracy_m is None or f.accuracy_m <= MAX_ACCURACY_M]


def _stay_of(run: list[FixPoint]) -> Stay:
    lat = sum(f.latitude for f in run) / len(run)
    lon = sum(f.longitude for f in run) / len(run)
    spread = max(haversine_m(lat, lon, f.latitude, f.longitude) for f in run)
    return Stay(
        started_at=run[0].captured_at,
        ended_at=run[-1].captured_at,
        latitude=lat,
        longitude=lon,
        radius_m=max(spread, 25.0),
        fix_count=len(run),
    )


def _held_until(fixes: list[FixPoint], i: int, j: int) -> datetime:
    """When the stay made of fixes [i, j) really ended. The phone goes quiet while it sits
    still, so its last fix in place can be minutes before it left (2026-12-25: two
    10-minute store visits were measured as 4 and 3 minutes, under `MIN_STAY`, and never
    listed). When the next fix came within one heartbeat, the phone left about as long
    before it as the distance to it takes to drive, and not before its last fix in place.
    Only a run the fixes show held for `_HELD_SEEN` is extended: a sparse drive is a run of
    single fixes, and a red light a minute or two. After a longer
    silence when it left is unknown, and the stay ends at its last fix."""
    last = fixes[j - 1]
    held = last.captured_at - fixes[i].captured_at
    if held < _HELD_SEEN or j >= len(fixes) or fixes[j].captured_at - last.captured_at > HEARTBEAT:
        return last.captured_at
    nxt = fixes[j]
    speed = nxt.velocity_mps if nxt.velocity_mps and nxt.velocity_mps > 1 else _DRIVE_MPS
    speed = min(speed, _MAX_MPS)
    gone = haversine_m(last.latitude, last.longitude, nxt.latitude, nxt.longitude) / speed
    return max(last.captured_at, nxt.captured_at - timedelta(seconds=gone))


def _find_stays(fixes: list[FixPoint]) -> list[tuple[int, int]]:
    """Index ranges [i, j) of the runs that are stays, oldest first."""
    spans: list[tuple[int, int]] = []
    i, n = 0, len(fixes)
    while i < n:
        lat_sum, lon_sum, count = fixes[i].latitude, fixes[i].longitude, 1
        j = i + 1
        while j < n:
            c_lat, c_lon = lat_sum / count, lon_sum / count
            if haversine_m(c_lat, c_lon, fixes[j].latitude, fixes[j].longitude) > STAY_RADIUS_M:
                break
            lat_sum += fixes[j].latitude
            lon_sum += fixes[j].longitude
            count += 1
            j += 1
        if _held_until(fixes, i, j) - fixes[i].captured_at >= MIN_STAY:
            spans.append((i, j))
            i = j
        else:
            i += 1
    return spans


def _trip(fixes: list[FixPoint], start: FixPoint, end: FixPoint) -> Trip:
    path = [start, *fixes, end]
    distance = 0.0
    gap = False
    for a, b in zip(path, path[1:], strict=False):
        distance += haversine_m(a.latitude, a.longitude, b.latitude, b.longitude)
        if b.captured_at - a.captured_at > MAX_TRIP_GAP:
            gap = True
    speeds = [f.velocity_mps for f in fixes if f.velocity_mps is not None]
    return Trip(
        started_at=start.captured_at,
        ended_at=end.captured_at,
        distance_m=distance,
        max_speed_mps=max(speeds) if speeds else None,
        fix_count=len(fixes),
        gap=gap,
    )


def _merge(spans: list[tuple[int, int]], fixes: list[FixPoint]) -> list[tuple[int, int]]:
    merged: list[tuple[int, int]] = []
    for span in spans:
        if merged:
            prev = merged[-1]
            a, b = _stay_of(fixes[prev[0] : prev[1]]), _stay_of(fixes[span[0] : span[1]])
            near = haversine_m(a.latitude, a.longitude, b.latitude, b.longitude)
            held = _held_until(fixes, *prev)
            if near <= _MERGE_RADIUS_M and b.started_at - held <= _MERGE_HOP:
                merged[-1] = (prev[0], span[1])
                continue
        merged.append(span)
    return merged


def _left_at(trip: Trip, out: list[Visit]) -> Trip:
    """A trip starts when the stay before it ended, so the two never overlap."""
    stay = out[-1]
    return replace(trip, started_at=stay.ended_at) if stay.ended_at > trip.started_at else trip


def segment(fixes: list[FixPoint]) -> list[Visit]:
    """The fixes (oldest first) as alternating stays and trips. Movement before the first
    stay or after the last is a trip only when it ends or starts at a stay."""
    good = usable(fixes)
    spans = _merge(_find_stays(good), good)
    out: list[Visit] = []
    prev_end: int | None = None
    for i, j in spans:
        stay = replace(_stay_of(good[i:j]), ended_at=_held_until(good, i, j))
        if prev_end is not None:
            out.append(_left_at(_trip(good[prev_end:i], good[prev_end - 1], good[i]), out))
        out.append(stay)
        prev_end = j
    if prev_end is not None and prev_end < len(good):
        tail = good[prev_end:]
        out.append(_left_at(_trip(tail[:-1], good[prev_end - 1], tail[-1]), out))
    return out


def _inside(place: PlaceGeofence, lat: float, lon: float) -> float | None:
    """How far inside a saved place a point is (smaller is better), or None if outside."""
    if place.center is not None and place.radius_m is not None:
        d = haversine_m(place.center[0], place.center[1], lat, lon)
        return d if d <= place.radius_m + STAY_RADIUS_M / 2 else None
    if place.polygon:
        return 0.0 if _in_ring(place.polygon, lat, lon) else None
    return None


def _in_ring(ring: list[tuple[float, float]], lat: float, lon: float) -> bool:
    inside = False
    for (a_lat, a_lon), (b_lat, b_lon) in zip(ring, ring[1:] + ring[:1], strict=False):
        if (a_lon > lon) != (b_lon > lon):
            cross = a_lat + (lon - a_lon) * (b_lat - a_lat) / (b_lon - a_lon)
            if lat < cross:
                inside = not inside
    return inside


def name_stays(visits: list[Visit], places: list[PlaceGeofence]) -> list[Visit]:
    """Each stay named by the saved place it sits in, the closest when several overlap."""
    enabled = [p for p in places if p.enabled]
    out: list[Visit] = []
    for v in visits:
        if isinstance(v, Stay):
            hits = [
                (d, p) for p in enabled if (d := _inside(p, v.latitude, v.longitude)) is not None
            ]
            if hits:
                _, best = min(hits, key=lambda h: h[0])
                v = Stay(
                    **{
                        **v.__dict__,
                        "place_entity_id": best.place_entity_id,
                        "place_name": best.name,
                    }
                )
        out.append(v)
    return out
