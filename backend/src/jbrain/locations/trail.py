"""Pure shaping of an ordered fix list into the `location_map` view payload.

This is the single place coordinates become render-only map data, so no tool
hand-rolls coordinate text (the plan's "coordinates-to-UI only" rule). It is
deliberately pure (no DB, no ctx, no clock): given fixes oldest-first, it splits
the trail into separate legs at any gap wider than the max-gap threshold that the
phone moved across (a quiet stretch ending where it began is a stay) — never
bridging a gap, so a GPS hole is honestly two polylines, not one straight line
across unknown territory — downsamples each leg so the whole payload stays under
a bounded point count, and emits the gap/segment metadata Option B's segments
list needs (per-leg start/end times + distance, and the gap duration between
legs). Coordinates appear ONLY in each leg's `points`; the textual segment rows
carry times/distances, never lat/lon.
"""

from dataclasses import dataclass
from datetime import datetime
from itertools import pairwise
from math import asin, cos, radians, sin, sqrt

from jbrain.locations import FixPoint

# A gap wider than this between consecutive fixes ends a leg: the route across it
# is unknown (no signal / device off), so the trail must not be drawn across it.
DEFAULT_MAX_GAP_SECONDS = 30 * 60.0
# ...unless the phone picked up again where it left off. The owner's app reports
# sparsely while it sits still, so a long quiet stretch that ends this close to where it
# began is a stay, not a hole: on the owner's box every one of a two-day window's 27
# "gaps" ended within 200 m of its start, and the card listed 28 legs for one day at home.
STAY_RADIUS_M = 250.0
# The whole payload is bounded to this many coordinates so a wide window can never
# stream the hypertable into the bubble; each leg gets a share proportional to its
# size, with a floor so a tiny leg keeps its endpoints.
DEFAULT_MAX_POINTS = 2000
_MIN_LEG_POINTS = 2
_EARTH_RADIUS_M = 6_371_000.0


@dataclass(frozen=True)
class TrailLeg:
    """One continuous leg of a trail (no gap inside it): its downsampled points as
    [lat, lon] pairs, the fix-count it summarizes, its time span, and the
    great-circle distance walked. The map draws `points` as one polyline."""

    points: list[list[float]]
    fix_count: int
    started_at: datetime
    ended_at: datetime
    distance_m: float


@dataclass(frozen=True)
class TrailGap:
    """The unknown span between two legs: when signal was lost and regained and how
    long the hole was. The segments list renders this as a "no signal" row; the map
    never draws across it."""

    after_leg: int
    started_at: datetime
    ended_at: datetime
    seconds: float


@dataclass(frozen=True)
class Trail:
    """The full gap-split, downsampled trail: the legs (each a polyline) and the
    gaps between them, plus the totals the prose summary names. `is_empty` flags a
    window with no fixes so the caller can answer "no trail" without a view."""

    legs: list[TrailLeg]
    gaps: list[TrailGap]
    total_fixes: int
    total_distance_m: float

    @property
    def is_empty(self) -> bool:
        return self.total_fixes == 0


def _haversine_m(a: FixPoint, b: FixPoint) -> float:
    lat1, lon1, lat2, lon2 = map(radians, (a.latitude, a.longitude, b.latitude, b.longitude))
    h = sin((lat2 - lat1) / 2) ** 2 + cos(lat1) * cos(lat2) * sin((lon2 - lon1) / 2) ** 2
    return 2 * _EARTH_RADIUS_M * asin(min(1.0, sqrt(h)))


def _split_into_legs(fixes: list[FixPoint], max_gap_seconds: float) -> list[list[FixPoint]]:
    """Cut the ordered fixes wherever consecutive captures are more than
    `max_gap_seconds` apart AND the phone moved more than `STAY_RADIUS_M` across the
    silence — each cut starts a new leg. A quiet stretch that ends where it began is
    the phone sitting still, so the leg carries on through it."""
    legs: list[list[FixPoint]] = []
    current: list[FixPoint] = []
    for fix in fixes:
        gap = (fix.captured_at - current[-1].captured_at).total_seconds() if current else 0.0
        if current and gap > max_gap_seconds and _haversine_m(current[-1], fix) > STAY_RADIUS_M:
            legs.append(current)
            current = []
        current.append(fix)
    if current:
        legs.append(current)
    return legs


def _downsample(fixes: list[FixPoint], budget: int) -> list[FixPoint]:
    """Keep at most `budget` fixes, evenly spaced, always retaining the first and
    last so a leg's endpoints (and thus its drawn extent) survive. A leg already
    within budget is returned unchanged."""
    n = len(fixes)
    if n <= budget or budget < _MIN_LEG_POINTS:
        return fixes
    if budget == n:
        return fixes
    # Evenly-spaced indices across [0, n-1] inclusive, so first and last are kept.
    step = (n - 1) / (budget - 1)
    picked = sorted({round(i * step) for i in range(budget)})
    return [fixes[i] for i in picked]


def _leg_distance(fixes: list[FixPoint]) -> float:
    return sum(_haversine_m(fixes[i - 1], fixes[i]) for i in range(1, len(fixes)))


def build_trail(
    fixes: list[FixPoint],
    *,
    max_gap_seconds: float = DEFAULT_MAX_GAP_SECONDS,
    max_points: int = DEFAULT_MAX_POINTS,
) -> Trail:
    """Turn an ordered (oldest-first) fix list into a gap-split, downsampled
    `Trail`. Distance is computed over the FULL fixes (before downsampling) so the
    summary is honest; downsampling only thins the drawn polyline. The point budget
    is divided across legs in proportion to their size, with a per-leg floor so a
    small leg keeps both endpoints."""
    if not fixes:
        return Trail(legs=[], gaps=[], total_fixes=0, total_distance_m=0.0)

    raw_legs = _split_into_legs(fixes, max_gap_seconds)
    total_fixes = len(fixes)
    legs: list[TrailLeg] = []
    for raw in raw_legs:
        # Proportional budget, but never below the floor (so endpoints survive) and
        # never above the leg's own size.
        share = max(_MIN_LEG_POINTS, round(max_points * len(raw) / total_fixes))
        kept = _downsample(raw, min(share, len(raw)))
        distance = _leg_distance(raw)
        legs.append(
            TrailLeg(
                points=[[f.latitude, f.longitude] for f in kept],
                fix_count=len(raw),
                started_at=raw[0].captured_at,
                ended_at=raw[-1].captured_at,
                distance_m=distance,
            )
        )

    gaps: list[TrailGap] = []
    for i in range(1, len(raw_legs)):
        prev_end = raw_legs[i - 1][-1].captured_at
        next_start = raw_legs[i][0].captured_at
        gaps.append(
            TrailGap(
                after_leg=i - 1,
                started_at=prev_end,
                ended_at=next_start,
                seconds=(next_start - prev_end).total_seconds(),
            )
        )

    return Trail(
        legs=legs,
        gaps=gaps,
        total_fixes=total_fixes,
        total_distance_m=sum(leg.distance_m for leg in legs),
    )


def trail_view_data(trail: Trail, *, timezone: str | None = None) -> dict:
    """The `ViewPayload.data` for the `location_map` view. Render-only: the only
    coordinates are inside each leg's `points`; everything else is times/counts/
    distances. `timezone` is the owner's IANA zone the client localizes against
    (the component formats the ISO timestamps); legs/gaps carry ISO times so the
    segments list reads in the owner's clock."""
    return {
        "timezone": timezone,
        "total_fixes": trail.total_fixes,
        "total_distance_m": round(trail.total_distance_m),
        "legs": [
            {
                "points": leg.points,
                "fix_count": leg.fix_count,
                "started_at": leg.started_at.isoformat(),
                "ended_at": leg.ended_at.isoformat(),
                "distance_m": round(leg.distance_m),
            }
            for leg in trail.legs
        ],
        "gaps": [
            {
                "after_leg": gap.after_leg,
                "started_at": gap.started_at.isoformat(),
                "ended_at": gap.ended_at.isoformat(),
                "seconds": round(gap.seconds),
            }
            for gap in trail.gaps
        ],
    }


# A stop is the phone staying within this radius for at least this long. 150 m holds a
# store and its car park at the app's ~12 m accuracy without merging two shops a street
# apart; ten minutes keeps a red light or a drive-through out.
STOP_RADIUS_M = 150.0
STOP_MIN_SECONDS = 10 * 60.0


@dataclass(frozen=True)
class Stop:
    """Where the phone stayed put: its centre (render- and lookup-only, never prose), when
    it arrived and left, how many fixes it summarizes, and the longest silence inside it."""

    latitude: float
    longitude: float
    started_at: datetime
    ended_at: datetime
    fix_count: int
    longest_quiet_seconds: float = 0.0

    @property
    def seconds(self) -> float:
        return (self.ended_at - self.started_at).total_seconds()


def metres_between(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = radians(lat1), radians(lat2)
    h = sin((p2 - p1) / 2) ** 2 + cos(p1) * cos(p2) * sin(radians(lon2 - lon1) / 2) ** 2
    return 2 * _EARTH_RADIUS_M * asin(min(1.0, sqrt(h)))


def _stop_of(run: list[FixPoint]) -> Stop:
    quiet = max(
        ((b.captured_at - a.captured_at).total_seconds() for a, b in pairwise(run)),
        default=0.0,
    )
    return Stop(
        latitude=sum(f.latitude for f in run) / len(run),
        longitude=sum(f.longitude for f in run) / len(run),
        started_at=run[0].captured_at,
        ended_at=run[-1].captured_at,
        fix_count=len(run),
        longest_quiet_seconds=quiet,
    )


def find_stops(
    fixes: list[FixPoint],
    *,
    radius_m: float = STOP_RADIUS_M,
    min_seconds: float = STOP_MIN_SECONDS,
) -> list[Stop]:
    """The stays in an ordered (oldest-first) fix list, oldest first.

    A run of fixes all within `radius_m` of the run's running centre is one stay; it
    counts as a stop once it spans `min_seconds`. A quiet stretch between two fixes in the
    same spot belongs to the stay (the app reports sparsely while still), and the stop
    carries its longest silence so the prose can say so rather than pass it off as time
    seen there. A fix less accurate than the radius is skipped, so one stray reading
    can't cut a stay in two; two stays at the same spot a short gap apart are one."""
    runs: list[list[FixPoint]] = []
    run: list[FixPoint] = []
    lat_sum = lon_sum = 0.0
    for fix in fixes:
        if fix.accuracy_m is not None and fix.accuracy_m > radius_m:
            continue
        if (
            run
            and metres_between(lat_sum / len(run), lon_sum / len(run), fix.latitude, fix.longitude)
            > radius_m
        ):
            runs.append(run)
            run, lat_sum, lon_sum = [], 0.0, 0.0
        run.append(fix)
        lat_sum += fix.latitude
        lon_sum += fix.longitude
    if run:
        runs.append(run)
    stops: list[Stop] = []
    for candidate in runs:
        if (candidate[-1].captured_at - candidate[0].captured_at).total_seconds() < min_seconds:
            continue
        stop = _stop_of(candidate)
        last = stops[-1] if stops else None
        if (
            last is not None
            and (stop.started_at - last.ended_at).total_seconds() <= DEFAULT_MAX_GAP_SECONDS
            and metres_between(last.latitude, last.longitude, stop.latitude, stop.longitude)
            <= radius_m
        ):
            stop = _merged(last, stop)
            stops[-1] = stop
            continue
        stops.append(stop)
    return stops


def _merged(a: Stop, b: Stop) -> Stop:
    n = a.fix_count + b.fix_count
    return Stop(
        latitude=(a.latitude * a.fix_count + b.latitude * b.fix_count) / n,
        longitude=(a.longitude * a.fix_count + b.longitude * b.fix_count) / n,
        started_at=a.started_at,
        ended_at=b.ended_at,
        fix_count=n,
        longest_quiet_seconds=max(
            a.longest_quiet_seconds,
            b.longest_quiet_seconds,
            (b.started_at - a.ended_at).total_seconds(),
        ),
    )
