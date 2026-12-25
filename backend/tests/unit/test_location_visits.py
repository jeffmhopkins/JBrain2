"""Stays and trips from the fix stream (locations/visits.py)."""

from datetime import UTC, datetime, timedelta

from jbrain.locations import FixPoint, PlaceGeofence
from jbrain.locations.visits import Stay, Trip, name_stays, segment

T0 = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)
HOME = (35.2000, -80.8000)
WORK = (35.2500, -80.8500)  # about 7 km away


def _fix(minute: float, at: tuple[float, float], acc: float = 10.0, vel: float | None = None):
    return FixPoint(
        captured_at=T0 + timedelta(minutes=minute),
        latitude=at[0],
        longitude=at[1],
        accuracy_m=acc,
        battery_pct=80,
        velocity_mps=vel,
    )


def _jitter(at: tuple[float, float], k: int) -> tuple[float, float]:
    # About 10 m of wobble, as a phone sitting on a desk reports.
    return (at[0] + (k % 3 - 1) * 0.00009, at[1] + (k % 2) * 0.00009)


def _day() -> list[FixPoint]:
    fixes = [_fix(m, _jitter(HOME, m)) for m in range(0, 60, 15)]  # still: 15-min heartbeats
    for k in range(1, 10):  # a 10-minute drive, a fix a minute
        t = k / 10
        fixes.append(
            _fix(
                60 + k,
                (HOME[0] + (WORK[0] - HOME[0]) * t, HOME[1] + (WORK[1] - HOME[1]) * t),
                vel=15.0,
            )
        )
    fixes += [_fix(70 + m, _jitter(WORK, m)) for m in range(0, 120, 5)]
    return fixes


def test_a_morning_is_home_then_a_drive_then_work() -> None:
    visits = segment(_day())
    kinds = [type(v).__name__ for v in visits]
    assert kinds == ["Stay", "Trip", "Stay"]
    home, drive, work = visits
    assert isinstance(home, Stay) and isinstance(drive, Trip) and isinstance(work, Stay)
    assert home.ended_at == T0 + timedelta(minutes=45)
    assert abs(home.latitude - HOME[0]) < 0.0002
    assert 6_000 < drive.distance_m < 8_000
    assert drive.max_speed_mps == 15.0 and not drive.gap
    assert work.seconds == 115 * 60


def test_a_short_stop_is_not_a_stay() -> None:
    fixes = [_fix(m, HOME) for m in range(0, 3)]
    assert segment(fixes) == []


def test_poor_fixes_do_not_break_a_stay() -> None:
    fixes = [_fix(m, _jitter(HOME, m)) for m in range(0, 30)]
    fixes.insert(10, _fix(10.5, WORK, acc=900.0))
    visits = segment(fixes)
    assert len(visits) == 1 and isinstance(visits[0], Stay)


def test_a_silent_move_is_a_trip_with_a_gap() -> None:
    fixes = [_fix(m, HOME) for m in range(0, 20, 5)] + [_fix(m, WORK) for m in range(120, 140, 5)]
    visits = segment(fixes)
    assert [type(v).__name__ for v in visits] == ["Stay", "Trip", "Stay"]
    trip = visits[1]
    assert isinstance(trip, Trip) and trip.gap


def test_moving_now_ends_with_a_trip() -> None:
    fixes = [_fix(m, HOME) for m in range(0, 20, 5)]
    fixes += [_fix(20 + k, (HOME[0] + 0.002 * k, HOME[1])) for k in range(1, 4)]
    visits = segment(fixes)
    assert isinstance(visits[-1], Trip) and visits[-1].ended_at == T0 + timedelta(minutes=23)


def test_stays_are_named_by_the_saved_place_they_sit_in() -> None:
    places = [
        PlaceGeofence("p-home", "Home", True, HOME, 100.0, None),
        PlaceGeofence("p-off", "Old office", False, WORK, 100.0, None),
        PlaceGeofence(
            "p-work",
            "Work",
            True,
            None,
            None,
            [(35.249, -80.851), (35.251, -80.851), (35.251, -80.849), (35.249, -80.849)],
        ),
    ]
    named = name_stays(segment(_day()), places)
    stays = [v for v in named if isinstance(v, Stay)]
    assert [s.place_name for s in stays] == ["Home", "Work"]
    assert stays[0].place_entity_id == "p-home"


def _errand(start: float, held: float, quiet: float) -> list[FixPoint]:
    """Arrive at WORK, report for `held` minutes, go quiet for `quiet`, then drive off."""
    fixes = [_fix(start + k / 3, _jitter(WORK, k)) for k in range(int(held * 3) + 1)]
    leave = start + held + quiet
    fixes += [_fix(leave + k / 30, (WORK[0] + 0.003 * k, WORK[1]), vel=15.0) for k in (1, 2, 3)]
    return fixes


def test_a_quick_errand_lasts_until_the_phone_moves_away() -> None:
    # The owner's two store visits: the phone reported for 4 and 3 minutes, went quiet as it
    # does while still, and next spoke as it drove off. Both were 10 minutes in the store.
    fixes = [_fix(m, _jitter(HOME, m)) for m in range(0, 30, 5)]
    fixes += _errand(40, 4, 7) + _errand(70, 3, 7)
    stays = [v for v in segment(fixes) if isinstance(v, Stay)]
    errands = [s for s in stays if abs(s.latitude - WORK[0]) < 0.001]
    assert [round(s.seconds / 60) for s in errands] == [11, 10]
    visits = segment(fixes)
    for before, after in zip(visits, visits[1:], strict=False):
        assert after.started_at >= before.ended_at


def test_a_long_silence_before_leaving_is_not_counted_as_the_stay() -> None:
    # Quiet longer than a heartbeat: when it left is unknown, so the stay is only what the
    # fixes show (and three minutes of them is no stay).
    assert [v for v in segment(_errand(0, 3, 20)) if isinstance(v, Stay)] == []


def test_a_sparse_drive_is_one_trip_not_a_chain_of_stays() -> None:
    # A fix every 6 minutes, each about 3 km on: no lone fix is a stay.
    fixes = [_fix(m, _jitter(HOME, m)) for m in range(0, 30, 5)]
    fixes += [_fix(30 + 6 * k, (HOME[0] + 0.03 * k, HOME[1])) for k in range(1, 6)]
    visits = segment(fixes)
    assert [type(v).__name__ for v in visits] == ["Stay", "Trip"]


def test_the_drive_to_a_far_next_fix_is_not_counted_as_the_stay() -> None:
    # Home until minute 8, then the next fix is at work 7 km off at minute 20: the stay
    # ends about a drive's length before that fix, never at it.
    fixes = [_fix(m, _jitter(HOME, m)) for m in range(0, 9, 2)]
    fixes += [_fix(20 + m, _jitter(WORK, m)) for m in range(0, 30, 5)]
    home, trip, _work = segment(fixes)
    assert isinstance(home, Stay) and isinstance(trip, Trip)
    assert T0 + timedelta(minutes=8) <= home.ended_at < T0 + timedelta(minutes=12)
    assert trip.seconds > 8 * 60


def test_two_nearby_stays_with_a_quiet_hop_are_one() -> None:
    near = (HOME[0] + 0.0008, HOME[1])  # about 90 m
    fixes = [_fix(m, HOME) for m in range(0, 9, 2)] + [_fix(14 + m, near) for m in range(0, 9, 2)]
    visits = segment(fixes)
    assert len(visits) == 1 and isinstance(visits[0], Stay)


def test_a_red_light_before_a_quiet_drive_is_no_stay() -> None:
    # Two fixes a minute apart, 12 quiet minutes, then the next fix 6 km on with no speed:
    # a minute held is a light, not an errand, whatever the drive after it was.
    fixes = [_fix(m, HOME) for m in (0, 10, 20, 30)]
    fixes += [_fix(31, (HOME[0] + 0.02, HOME[1]), vel=10.0)]
    fixes += [_fix(m, (HOME[0] + 0.03, HOME[1])) for m in (35, 36)]
    fixes += [_fix(48, (HOME[0] + 0.084, HOME[1]))]
    stays = [v for v in segment(fixes) if isinstance(v, Stay)]
    assert len(stays) == 1 and stays[0].latitude == HOME[0]


def test_a_wild_departure_speed_cannot_stretch_a_stay_to_the_next_fix() -> None:
    fixes = [_fix(m, _jitter(HOME, m)) for m in range(0, 9, 2)]
    fixes += [_fix(20, (HOME[0] + 0.03, HOME[1]), vel=300.0)]
    home = segment(fixes)[0]
    assert isinstance(home, Stay) and home.ended_at < T0 + timedelta(minutes=19)
