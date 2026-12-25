"""The pure trail shaper: gap-split into legs, downsample under a point budget,
and the render-only view payload. No DB, no clock — a pure function over a fix
list, so these assert the shape the `location_map` view consumes (and that a gap
is NEVER bridged)."""

from datetime import UTC, datetime, timedelta

from jbrain.locations import FixPoint
from jbrain.locations.trail import (
    DEFAULT_MAX_GAP_SECONDS,
    STAY_RADIUS_M,
    STOP_MIN_SECONDS,
    build_trail,
    find_stops,
    trail_view_data,
)

_BASE = datetime(2026, 6, 10, 8, 0, tzinfo=UTC)


def _fix(
    minute: float,
    *,
    lat: float = 40.0,
    lon: float = -105.0,
    battery: int | None = None,
    accuracy: float | None = None,
) -> FixPoint:
    return FixPoint(
        captured_at=_BASE + timedelta(minutes=minute),
        latitude=lat,
        longitude=lon,
        accuracy_m=accuracy,
        battery_pct=battery,
    )


def test_empty_fix_list_is_empty_trail() -> None:
    trail = build_trail([])
    assert trail.is_empty
    assert trail.legs == [] and trail.gaps == []
    data = trail_view_data(trail)
    assert data["legs"] == [] and data["gaps"] == [] and data["total_fixes"] == 0


def test_single_point_is_one_leg_no_gap() -> None:
    trail = build_trail([_fix(0)])
    assert not trail.is_empty
    assert len(trail.legs) == 1 and trail.gaps == []
    leg = trail.legs[0]
    assert leg.fix_count == 1
    assert len(leg.points) == 1
    assert leg.distance_m == 0.0


def test_continuous_fixes_are_one_leg() -> None:
    # Fixes 1 minute apart — well under the max gap — stay a single leg.
    fixes = [_fix(i) for i in range(10)]
    trail = build_trail(fixes)
    assert len(trail.legs) == 1
    assert trail.gaps == []
    assert trail.legs[0].fix_count == 10


def test_a_gap_splits_into_separate_legs_never_bridged() -> None:
    # Two clusters separated by a > max-gap hole → two legs + one gap. The legs'
    # points stay disjoint: the second leg never includes the first's tail (no
    # bridge across the gap).
    gap_min = DEFAULT_MAX_GAP_SECONDS / 60 + 10
    leg1 = [_fix(i, lat=40.0) for i in range(3)]
    leg2 = [_fix(gap_min + i, lat=41.0) for i in range(3)]  # a distinct cluster
    trail = build_trail(leg1 + leg2)
    assert len(trail.legs) == 2
    assert len(trail.gaps) == 1
    gap = trail.gaps[0]
    assert gap.after_leg == 0
    assert gap.seconds == (leg2[0].captured_at - leg1[-1].captured_at).total_seconds()
    # The two legs hold disjoint clusters — leg 2 never includes leg 1's tail (the
    # gap is not bridged into one polyline).
    assert trail.legs[0].fix_count == 3 and trail.legs[1].fix_count == 3
    assert trail.legs[0].points[-1][0] == 40.0
    assert trail.legs[1].points[0][0] == 41.0


def test_a_quiet_stretch_that_ends_where_it_began_is_a_stay_not_a_gap() -> None:
    # The phone reports sparsely while still: a long silence that picks up within the stay
    # radius of where it stopped is the same leg, while one that ends farther off splits.
    gap_min = DEFAULT_MAX_GAP_SECONDS / 60 * 4
    near = 0.9 * STAY_RADIUS_M / 111_000  # degrees of latitude, just inside the radius
    far = 1.5 * STAY_RADIUS_M / 111_000
    still = [_fix(0, lat=40.0), _fix(gap_min, lat=40.0 + near)]
    trail = build_trail(still)
    assert len(trail.legs) == 1 and trail.gaps == []
    moved = [_fix(0, lat=40.0), _fix(gap_min, lat=40.0 + far)]
    trail = build_trail(moved)
    assert len(trail.legs) == 2 and len(trail.gaps) == 1


def test_downsample_bounds_total_points_keeping_endpoints() -> None:
    # A long continuous leg downsamples to the budget but keeps first + last fix.
    fixes = [_fix(i, lon=-105.0 + i * 0.001) for i in range(500)]
    trail = build_trail(fixes, max_points=50)
    leg = trail.legs[0]
    assert leg.fix_count == 500  # the count summarizes the full leg
    assert len(leg.points) <= 50  # but the drawn polyline is bounded
    assert leg.points[0] == [fixes[0].latitude, fixes[0].longitude]
    assert leg.points[-1] == [fixes[-1].latitude, fixes[-1].longitude]


def test_distance_is_over_full_fixes_not_downsampled() -> None:
    # Distance must reflect the real path, computed before downsampling thins it.
    fixes = [_fix(i, lon=-105.0 + i * 0.0001) for i in range(200)]
    dense = build_trail(fixes, max_points=10000)
    sparse = build_trail(fixes, max_points=10)
    assert abs(dense.total_distance_m - sparse.total_distance_m) < 1.0


def test_view_data_has_coordinates_only_in_leg_points() -> None:
    gap_min = DEFAULT_MAX_GAP_SECONDS / 60 + 10
    fixes = [_fix(0, battery=80, accuracy=5), _fix(1, battery=78)]
    fixes += [_fix(gap_min, lat=41.0, battery=60), _fix(gap_min + 1, lat=41.0, battery=58)]
    data = trail_view_data(build_trail(fixes), timezone="America/Denver")
    assert data["timezone"] == "America/Denver"
    assert len(data["legs"]) == 2 and len(data["gaps"]) == 1
    # Each leg carries ISO times + counts + a numeric distance, plus its points.
    leg = data["legs"][0]
    assert set(leg) == {"points", "fix_count", "started_at", "ended_at", "distance_m"}
    assert all(len(p) == 2 for p in leg["points"])  # [lat, lon] pairs
    # The gap row is times + duration only — no coordinate.
    gap = data["gaps"][0]
    assert set(gap) == {"after_leg", "started_at", "ended_at", "seconds"}
    assert "lat" not in gap and "points" not in gap


def test_find_stops_keeps_stays_of_ten_minutes_or_more() -> None:
    # A drive (fixes ~1 km apart), a 30-minute stay that reports twice, a short pause
    # under the minimum, then a second stay: two stops, oldest first, with their times.
    drive = [_fix(i, lat=40.0 + i * 0.01) for i in range(5)]
    store = [_fix(10, lat=41.0), _fix(40, lat=41.0001)]  # quiet in between: still a stay
    pause = [_fix(45, lat=42.0), _fix(47, lat=42.0)]
    home = [_fix(60, lat=43.0), _fix(75, lat=43.0)]
    stops = find_stops(drive + store + pause + home)
    assert [round(s.latitude) for s in stops] == [41, 43]
    first = stops[0]
    assert first.started_at == store[0].captured_at and first.ended_at == store[1].captured_at
    assert first.seconds == 30 * 60 and first.fix_count == 2
    assert all(s.seconds >= STOP_MIN_SECONDS for s in stops)


def test_find_stops_is_empty_for_a_drive_or_no_fixes() -> None:
    assert find_stops([]) == []
    assert find_stops([_fix(i, lat=40.0 + i * 0.01) for i in range(30)]) == []


def test_a_stray_fix_or_a_short_hop_does_not_split_a_stay() -> None:
    # A 2 h stay with one poor reading far off in the middle stays one stop: the inaccurate
    # fix is skipped, and two runs at the same spot a few minutes apart merge.
    stay = [_fix(m, lat=41.0) for m in range(0, 121, 5)]
    stray = _fix(60.5, lat=41.005, accuracy=400)
    hop = _fix(61, lat=41.01, accuracy=10)  # one accurate fix ~1 km off, then back
    stops = find_stops(sorted([*stay, stray, hop], key=lambda f: f.captured_at))
    assert len(stops) == 1
    assert stops[0].seconds == 120 * 60


def test_a_stop_carries_its_longest_silence() -> None:
    stops = find_stops([_fix(0, lat=41.0), _fix(5, lat=41.0), _fix(185, lat=41.0)])
    (stop,) = stops
    assert stop.longest_quiet_seconds == 180 * 60
