"""The after photo's leftovers pass with the LLM faked (FOOD_TRACKER_PLAN.md F9): how its
answer is read, how a line is scaled, and what the vision call is told."""

import math
from dataclasses import replace

from jbrain.food.leftovers import user_text
from jbrain.food.logic import Line, eaten, parse_leftovers
from jbrain.food.repo import LeftoversInput, LeftoversLine


def _input(*, before: int = 1, note: str | None = "eggs and toast") -> LeftoversInput:
    return LeftoversInput(
        meal_id="m",
        note_text=note,
        before=[(f"b{i}", "image/jpeg") for i in range(before)],
        after=("a", "image/jpeg"),
        after_id="after",
        lines=[
            LeftoversLine(item_id="1", name="fried eggs", grams=100.0, kcal=180.0),
            LeftoversLine(item_id="2", name="toast", grams=40.0, kcal=110.0),
        ],
    )


def test_each_line_is_read_clamped_and_rounded() -> None:
    parsed = parse_leftovers(
        {
            "lines": [
                {"line": 1, "left": 0.52},
                {"line": 2, "left": 7},
                {"line": 3, "left": 0.5},
                {"line": 0, "left": 0.5},
                {"line": 1.5, "left": 0.5},
                {"line": True, "left": 0.5},
                {"line": 2, "left": "half"},
                "nonsense",
            ],
            "summary": "  Half   the eggs\nleft. ",
        },
        2,
    )
    assert parsed == ({0: 0.5, 1: 1.0}, "Half the eggs left.")


def test_a_skipped_line_is_eaten_whole_and_no_list_is_a_failure() -> None:
    assert parse_leftovers({"lines": [], "summary": ""}, 2) == ({}, None)
    assert parse_leftovers({"summary": "all gone"}, 2) is None
    assert parse_leftovers(None, 2) is None
    assert parse_leftovers({"lines": [{"line": 1, "left": math.nan}]}, 2) == ({}, None)
    assert parse_leftovers({"lines": [{"line": 1, "left": -1}]}, 1) == ({0: 0.0}, None)
    # json reads 1e400 as infinity: skipped, never an OverflowError that strands the pass.
    inf = float("inf")
    assert parse_leftovers({"lines": [{"line": inf, "left": 0.5}]}, 2) == ({}, None)
    assert parse_leftovers({"lines": [{"line": 1, "left": inf}]}, 2) == ({}, None)


def test_eaten_keeps_the_part_not_left() -> None:
    served = Line(100.0, 180.0, 12.0, 1.0, 14.0)
    assert eaten(served, 0.25) == Line(75.0, 135.0, 9.0, 0.8, 10.5)
    assert eaten(served, 1.0) == Line(0.0, 0.0, 0.0, 0.0, 0.0)
    assert eaten(served, -3) == served


def test_the_call_is_told_which_photo_is_after_and_the_lines_as_served() -> None:
    told = user_text(_input(before=2))
    assert "first 2 photos show the meal before" in told
    assert "LAST photo" in told
    assert "1. fried eggs: 100 g served, 180 kcal" in told
    assert "2. toast: 40 g served, 110 kcal" in told
    assert "<note>\neggs and toast\n</note>" in told

    alone = user_text(_input(before=0, note=None))
    assert "no photo from before eating" in alone and "<note>" not in alone


def test_what_the_owner_said_after_is_told_beside_the_photo() -> None:
    plain = user_text(_input())
    assert "<after>" not in plain
    said = user_text(replace(_input(), after_note="left the crusts"))
    assert "<after>\nleft the crusts\n</after>" in said
    assert "go by what they said" in said
