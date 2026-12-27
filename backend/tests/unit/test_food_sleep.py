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


# The owner's night of 2026-12-26 exactly as the box holds it (Fitbit, 04:23-10:00 UTC): their
# other app reads REM 29m + light 2h 59m + deep 1h 37m = 5h 05m asleep, awake 32m.
_REAL = [
    ("04:23", "04:31", "awake"),
    ("04:31", "04:46", "light"),
    ("04:46", "05:13", "deep"),
    ("05:13", "05:19", "awake"),
    ("05:19", "05:36", "light"),
    ("05:36", "05:42", "rem"),
    ("05:42", "05:49", "light"),
    ("05:49", "06:02", "rem"),
    ("06:02", "06:37", "light"),
    ("06:37", "06:58", "deep"),
    ("06:58", "07:02", "light"),
    ("07:02", "07:23", "deep"),
    ("07:23", "07:28", "awake"),
    ("07:28", "07:39", "light"),
    ("07:39", "07:52", "awake"),
    ("07:52", "07:56", "light"),
    ("07:56", "08:01", "rem"),
    ("08:01", "08:04", "light"),
    ("08:04", "08:09", "rem"),
    ("08:09", "08:49", "light"),
    ("08:49", "09:17", "deep"),
    ("09:17", "10:00", "light"),
]


def _utc(hm: str) -> datetime:
    h, m = hm.split(":")
    return datetime(2026, 12, 26, int(h), int(m), tzinfo=UTC)


def _real_stages(swap: dict[int, str] | None = None) -> list[SleepStageOut]:
    return [
        SleepStageOut(start=_utc(a), end=_utc(b), stage=(swap or {}).get(i, st))  # type: ignore[arg-type]
        for i, (a, b, st) in enumerate(_REAL)
    ]


def _session(a: datetime, b: datetime, stages: list[SleepStageOut], source: str) -> SessionRow:
    m = stage_minutes(a, b, stages)
    return SessionRow(
        night=date(2026, 12, 26),
        start_at=a,
        end_at=b,
        asleep_min=m.asleep,
        awake_min=m.awake,
        light_min=m.light,
        deep_min=m.deep,
        rem_min=m.rem,
        stages=stages,
        source=source,
    )


def test_the_owners_real_night_reads_as_their_other_app_does() -> None:
    m = stage_minutes(_utc("04:23"), _utc("10:00"), _real_stages())
    assert (m.asleep, m.awake, m.light, m.deep, m.rem) == (305, 32, 179, 97, 29)


def test_out_of_bed_and_awake_in_bed_are_never_asleep() -> None:
    # The four awake stretches recorded as the other two waking kinds Health Connect has.
    swap = {0: "out_of_bed", 3: "awake_in_bed", 12: "out_of_bed", 14: "awake_in_bed"}
    m = stage_minutes(_utc("04:23"), _utc("10:00"), _real_stages(swap))
    assert (m.asleep, m.awake) == (305, 32)


def test_a_longer_stage_less_session_never_replaces_the_watchs_staged_night() -> None:
    # A phone's bedtime guess 9 minutes longer than the watch's night, with no stages, would
    # count its whole 5h 46m as asleep if the longest won.
    guess = _session(_utc("04:14"), _utc("10:00"), [], "phone")
    watch = _session(_utc("04:23"), _utc("10:00"), _real_stages(), "com.fitbit.FitbitMobile")
    assert guess.asleep_min == 346
    for rows in ([guess, watch], [watch, guess]):
        night = night_of(rows)
        assert (night.asleep_min, night.awake_min, night.sessions) == (305, 32, 1)
        assert night.source == "com.fitbit.FitbitMobile"
        assert night.start_at == _utc("04:23")


def test_a_staged_nap_never_stands_in_for_a_stage_less_night() -> None:
    nap = _session(_utc("14:00"), _utc("14:30"), [_st_utc("14:00", "14:30", "light")], "watch")
    bed = _session(_utc("03:00"), _utc("10:00"), [], "phone")
    night = night_of([nap, bed])
    assert night.asleep_min == 420 + 30 and night.sessions == 2
    assert (night.start_at, night.end_at, night.source) == (_utc("03:00"), _utc("10:00"), "phone")


def _st_utc(a: str, b: str, stage: str) -> SleepStageOut:
    return SleepStageOut(start=_utc(a), end=_utc(b), stage=stage)  # type: ignore[arg-type]


def test_a_watch_that_died_early_never_replaces_the_whole_night() -> None:
    # The watch's battery died at 01:30: its staged session covers 2h of a 7h night the phone
    # recorded without stages. Under 80% of the span, the longer stage-less night stands.
    watch = _session(_utc("04:30"), _utc("06:30"), [_st_utc("04:30", "06:30", "deep")], "watch")
    phone = _session(_utc("04:00"), _utc("11:00"), [], "phone")
    for rows in ([watch, phone], [phone, watch]):
        night = night_of(rows)
        assert (night.asleep_min, night.sessions, night.source) == (420, 1, "phone")


def test_the_staged_share_is_the_boundary() -> None:
    phone = _session(_utc("03:00"), _utc("08:00"), [], "phone")  # 300 min
    near = _session(_utc("03:00"), _utc("07:00"), [_st_utc("03:00", "07:00", "light")], "w")
    short = _session(_utc("03:00"), _utc("06:59"), [_st_utc("03:00", "06:59", "light")], "w")
    assert night_of([phone, near]).source == "w"  # 240 = 80% of 300
    assert night_of([phone, short]).source == "phone"


def test_the_timeline_folds_stages_as_the_screens_bar_does() -> None:
    from jbrain.food.sleep import timeline

    runs = timeline(
        [
            _st_utc("03:00", "03:10", "awake_in_bed"),
            _st_utc("03:10", "03:40", "sleeping"),
            _st_utc("03:40", "04:00", "unknown"),
            _st_utc("04:00", "04:30", "light"),
            _st_utc("04:30", "05:00", "deep"),
            _st_utc("05:00", "05:05", "out_of_bed"),
        ]
    )
    assert [(r.band, r.minutes) for r in runs] == [
        ("awake", 10),
        ("light", 80),
        ("deep", 30),
        ("awake", 5),
    ]
