"""A task's "only if" rule (tasks/conditions.py): days, time windows that may pass midnight, a
Tile left behind or taken along, any/all groups, and what the API accepts as a rule."""

from datetime import UTC, datetime, timedelta

import pytest

from jbrain.tasks.conditions import TILE_WAIT_S, Facts, check, decide, tiles

NY = "America/New_York"
# Wednesday 2026-12-23, 7:30 AM in New York.
WED_MORNING = datetime(2026, 12, 23, 12, 30, tzinfo=UTC)
WEEKDAY_MORNINGS = {
    "all": [
        {"kind": "days", "days": [3, 4, 5]},
        {"kind": "between", "from": "05:00", "until": "12:00"},
    ]
}


def _at(at: datetime, **over: object) -> Facts:
    return Facts(at=at, tz=NY, **over)  # type: ignore[arg-type]


def test_no_rule_always_runs() -> None:
    assert decide(None, _at(WED_MORNING)) is True
    assert decide({}, _at(WED_MORNING)) is True


def test_wednesday_to_friday_mornings() -> None:
    assert decide(WEEKDAY_MORNINGS, _at(WED_MORNING)) is True
    # 1 PM the same day, then a Saturday morning.
    assert decide(WEEKDAY_MORNINGS, _at(datetime(2026, 12, 23, 18, 0, tzinfo=UTC))) is False
    assert decide(WEEKDAY_MORNINGS, _at(datetime(2026, 12, 26, 12, 30, tzinfo=UTC))) is False


def test_the_owners_zone_decides_the_day_and_hour() -> None:
    # 7:30 AM Wednesday in New York is 12:30 UTC; read as UTC it would be past noon.
    assert decide(WEEKDAY_MORNINGS, Facts(at=WED_MORNING, tz="UTC")) is False


def test_a_window_past_midnight_belongs_to_the_evening_it_started() -> None:
    friday_nights = {
        "all": [
            {"kind": "days", "days": [5]},
            {"kind": "between", "from": "22:00", "until": "02:00"},
        ]
    }
    # 1 AM Saturday in New York: still Friday night.
    assert decide(friday_nights, _at(datetime(2026, 12, 26, 6, 0, tzinfo=UTC))) is True
    # 1 AM Friday: Thursday night, not Friday's.
    assert decide(friday_nights, _at(datetime(2026, 12, 25, 6, 0, tzinfo=UTC))) is False


def test_any_of_these() -> None:
    rule = {
        "any": [
            {"kind": "days", "days": [0, 6]},
            {"kind": "between", "from": "05:00", "until": "09:00"},
        ]
    }
    assert decide(rule, _at(WED_MORNING)) is True
    assert decide(rule, _at(datetime(2026, 12, 23, 20, 0, tzinfo=UTC))) is False


def _caught_up(seconds: float) -> datetime:
    """The newest fix the phone has sent, this long after the crossing."""
    return WED_MORNING + timedelta(seconds=seconds)


@pytest.mark.parametrize(
    ("state", "heard", "waited", "answer"),
    [
        ("behind", False, 30, None),  # too soon to say
        ("behind", False, TILE_WAIT_S, True),
        ("behind", True, 30, False),  # the phone heard it: it came along
        ("with_me", True, 30, True),
        ("with_me", False, 30, None),
        ("with_me", False, TILE_WAIT_S, False),
    ],
)
def test_a_tile_left_behind_or_taken_along(
    state: str, heard: bool, waited: float, answer: bool | None
) -> None:
    rule = {"kind": "tile", "tile": "keys", "is": state}
    facts = _at(
        WED_MORNING, heard={"keys"} if heard else frozenset(), reported_until=_caught_up(waited)
    )
    assert decide(rule, facts) is answer


def test_an_undecided_tile_waits_only_when_the_rest_could_still_run() -> None:
    behind = {"kind": "tile", "tile": "keys", "is": "behind"}
    soon = _at(WED_MORNING, reported_until=_caught_up(30))
    assert decide({"all": [*WEEKDAY_MORNINGS["all"], behind]}, soon) is None
    saturday = _at(datetime(2026, 12, 26, 12, 30, tzinfo=UTC))
    assert decide({"all": [*WEEKDAY_MORNINGS["all"], behind]}, saturday) is False
    assert decide({"any": [{"kind": "days", "days": [3]}, behind]}, soon) is True


def test_a_rule_it_cannot_read_never_runs() -> None:
    assert decide({"all": [{"kind": "sunset"}]}, _at(WED_MORNING)) is False


def test_the_tiles_a_rule_asks_about() -> None:
    rule = {
        "all": [
            {"kind": "tile", "tile": "keys", "is": "behind"},
            {"any": [{"kind": "tile", "tile": "wallet", "is": "behind"}]},
        ]
    }
    assert tiles(rule) == {"keys", "wallet"}
    assert tiles(None) == set()


@pytest.mark.parametrize(
    "rule",
    [
        {"all": [{"kind": "days", "days": []}]},
        {"all": [{"kind": "days", "days": [7]}]},
        {"all": [{"kind": "days", "days": [True]}]},
        {"all": [{"kind": "between", "from": "05:00", "until": "05:00"}]},
        {"all": [{"kind": "between", "from": "5am", "until": "9am"}]},
        {"all": [{"kind": "tile", "tile": "keys", "is": "lost"}]},
        {"all": [{"kind": "sunset"}]},
        {"all": [], "any": []},
        {"all": {"kind": "days"}},
        {"all": [{"all": [{"all": [{"all": [{"all": [{"all": []}]}]}]}]}]},
        {"any": [{"kind": "days", "days": [1]}] * 31},
        {"all": [{"kind": "days", "days": [1], "extra": 1}]},
    ],
)
def test_a_malformed_rule_is_refused(rule: object) -> None:
    with pytest.raises(ValueError):
        check(rule)


def test_a_good_rule_passes() -> None:
    assert check({**WEEKDAY_MORNINGS}) == 3  # the group and its two pieces


def test_a_phone_that_went_quiet_never_reads_as_having_left_its_keys() -> None:
    # Ten minutes on, but the phone has sent nothing since the crossing: its Tile hearings
    # may still be on it, so the box keeps waiting (and the 15-minute limit drops it).
    behind = {"kind": "tile", "tile": "keys", "is": "behind"}
    assert decide(behind, _at(WED_MORNING, reported_until=None)) is None
    assert decide(behind, _at(WED_MORNING, reported_until=_caught_up(60))) is None


def test_a_midnight_window_nested_in_a_group_still_moves_the_day_back() -> None:
    rule = {
        "all": [
            {"kind": "days", "days": [5]},
            {
                "any": [
                    {"kind": "between", "from": "22:00", "until": "02:00"},
                    {"kind": "between", "from": "05:00", "until": "09:00"},
                ]
            },
        ]
    }
    # 1 AM Saturday in New York is Friday night.
    assert decide(rule, _at(datetime(2026, 12, 26, 6, 0, tzinfo=UTC))) is True


def test_wide_trees_of_empty_groups_and_repeated_days_are_refused() -> None:
    with pytest.raises(ValueError):
        check({"all": [{"all": []}] * 40})
    with pytest.raises(ValueError):
        check({"all": [{"kind": "days", "days": [1, 1]}]})
