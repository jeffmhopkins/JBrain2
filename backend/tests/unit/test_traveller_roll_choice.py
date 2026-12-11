"""A table roll the words give a choice over: "the same as a result of 2 on the Injury Table;
alternatively roll twice and take the lower". The screen offers both, and only those; a
worded "roll twice ... take the lower" is one roll keeping the worse. Invented rules only."""

from __future__ import annotations

import pytest

from jbrain.rpg.engine import RuleError
from jbrain.rpg.traveller import creation as cr
from jbrain.rpg.traveller.careers import roll_options
from jbrain.rpg.traveller.hints import event_hints
from jbrain.rpg.traveller.lifepath import Lifepath, Step
from tests.unit.test_traveller_lifepath import RULES, start

CHOICE = {"roll": "injury", "or_result": 2, "lowest_of": 2}


def _hurt(*effects: dict[str, object]) -> Lifepath:
    path = start()
    path.qualify("navy", "long_haul", [4, 4])
    path.basic_training()
    path.survival([4, 4])
    path._hold("navy mishap 1", "Badly hurt.", list(effects), Step.COMMISSION)  # pyright: ignore[reportPrivateUsage]
    path.pending[:] = path.pending[-1:]
    return path


def test_the_screen_is_offered_both_ways_and_the_set_rows_words() -> None:
    path = _hurt(CHOICE)
    rolls = cr._pending(path, RULES, {})[0]["rolls"]  # pyright: ignore[reportPrivateUsage]
    assert rolls == [
        {"table": "injury", "result": 2, "lowest_of": 2, "ways": ["result", "lowest"],
         "result_text": "Row 2."}
    ]  # fmt: skip
    assert cr.ACTIONS["event_roll"].needs(path, {"how": "result"}) == 0
    assert cr.ACTIONS["event_roll"].needs(path, {"how": "lowest"}) == 2


def test_taking_the_set_row_rolls_nothing() -> None:
    path = _hurt(CHOICE)
    assert path.event_roll([], "result") == "Row 2."
    assert path.pending[0]["rolls"] == []


def test_rolling_twice_keeps_the_lower() -> None:
    path = _hurt(CHOICE)
    assert path.event_roll([5, 3], "lowest") == "Row 3."


def test_a_plain_roll_is_not_one_of_the_choices() -> None:
    path = _hurt(CHOICE)
    with pytest.raises(RuleError):
        path.event_roll([4], "roll")
    assert path.pending[0]["rolls"]


def test_a_plain_roll_still_rolls_once() -> None:
    path = _hurt({"roll": "injury"})
    assert cr.ACTIONS["event_roll"].needs(path, {}) == 1
    assert path.event_roll([4]) == "Row 4."


@pytest.mark.parametrize(
    "bad", [{"or_result": 9}, {"or_result": "2"}, {"lowest_of": 1}, {"lowest_of": 7}]
)
def test_a_pack_with_a_bad_choice_is_refused(bad: dict[str, object]) -> None:
    with pytest.raises(RuleError):
        roll_options({"roll": "injury", **bad}, RULES.tables["injury"], "a mishap")


def test_worded_twice_and_take_the_lower_is_one_roll_keeping_the_worse() -> None:
    hints = event_hints(
        "Refuse, and you must roll twice on the Injury Table and take the lower result.",
        RULES,
        {},
        {},
    )
    action = hints[0]["actions"][0]
    assert action["args"] == {"kind": "table", "args": {"table": "injury", "lowest_of": 2}}
    assert action["label"] == "Roll twice on the Injury table, keep the lower"
    path = _hurt()
    path.adjust("table", table="injury", lowest_of=2)
    assert path.pending[0]["rolls"] == [{"table": "injury", "lowest_of": 2}]
    assert path.event_roll([6, 2], "lowest") == "Row 2."


def test_an_injury_rolled_for_someone_else_is_not_the_travellers() -> None:
    hints = event_hints(
        "Choose one of your Allies, and roll twice on the Injury Table for them, taking the "
        "lower result.",
        RULES,
        {},
        {},
    )
    assert all(a["args"].get("kind") != "table" for h in hints for a in h["actions"])


def test_worded_same_as_a_result_takes_that_row_and_twice_is_near_its_table() -> None:
    hints = event_hints(
        "Badly hurt (the same as a result of 2 on the Injury Table).", RULES, {}, {}
    )
    action = hints[0]["actions"][0]
    assert action["args"]["args"] == {"table": "injury", "or_result": 2}
    assert action["label"] == "Take result 2 on the Injury table"
    path = _hurt()
    path.adjust("table", table="injury", or_result=2)
    assert path.event_roll([], "result") == "Row 2."


def test_a_set_row_the_pack_lost_leaves_the_view_whole() -> None:
    path = _hurt()
    path.pending[0]["rolls"] = [{"table": "injury", "result": 99}]
    rolls = cr._pending(path, RULES, {})[0]["rolls"]  # pyright: ignore[reportPrivateUsage]
    assert rolls[0]["ways"] == ["result"] and "result_text" not in rolls[0]
