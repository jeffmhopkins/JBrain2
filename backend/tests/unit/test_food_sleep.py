"""Sleep sessions summed into a night (FOOD_TRACKER_PLAN.md F5): stages clipped and counted
once, overlapping sessions from two apps counted once, and bed and wake the main sleep's."""

from datetime import UTC, date, datetime, timedelta

from jbrain.food.sleep import SessionRow, night_of, stage_minutes
from jbrain.food.views import SleepStageOut

T0 = datetime(2026, 12, 25, 23, 0, tzinfo=UTC)


def _at(minutes: int) -> datetime:
    return T0 + timedelta(minutes=minutes)


def _st(a: int, b: int, stage: str) -> SleepStageOut:
    return SleepStageOut(start=_at(a), end=_at(b), stage=stage)  # type: ignore[arg-type]


def test_stages_are_clipped_to_the_session_and_an_overlap_counts_once() -> None:
    m = stage_minutes(
        _at(0),
        _at(480),
        [
            _st(-60, 120, "light"),  # an hour before the session starts is not counted
            _st(100, 200, "deep"),  # its first 20 minutes the light stage already claimed
            _st(200, 230, "awake"),
            _st(230, 540, "rem"),  # runs an hour past the session's end
        ],
    )
    assert (m.light, m.deep, m.rem, m.awake) == (120, 80, 250, 30)
    assert m.asleep == 450


def test_a_session_with_no_known_stage_counts_whole() -> None:
    for stages in ([], [_st(0, 480, "unknown")], [_st(600, 700, "deep")]):
        m = stage_minutes(_at(0), _at(480), stages)
        assert (m.asleep, m.awake, m.light) == (480, 0, 0)


def _row(a: int, b: int, asleep: int, source: str = "watch") -> SessionRow:
    return SessionRow(
        night=date(2026, 12, 26),
        start_at=_at(a),
        end_at=_at(b),
        asleep_min=asleep,
        awake_min=0,
        light_min=asleep,
        deep_min=0,
        rem_min=0,
        stages=[],
        source=source,
    )


def test_a_nap_adds_its_minutes_but_not_its_wake_time() -> None:
    night = night_of([_row(0, 480, 450), _row(960, 1000, 40)])  # 15:00-15:40 the next day
    assert (night.start_at, night.end_at) == (_at(0), _at(480))
    assert night.asleep_min == 490 and night.sessions == 2


def test_the_same_sleep_from_two_apps_counts_once() -> None:
    night = night_of([_row(10, 470, 430, "phone"), _row(0, 480, 450), _row(960, 1000, 40)])
    assert night.asleep_min == 490 and night.sessions == 2
    assert night.source == "watch" and night.start_at == _at(0)
