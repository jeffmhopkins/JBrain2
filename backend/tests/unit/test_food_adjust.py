"""A counted meal corrected in words, with the LLM faked (FOOD_TRACKER_PLAN.md F9b): how the
answer is read and what the vision call is told."""

import math
from datetime import UTC, datetime

from jbrain.food.adjust import user_text
from jbrain.food.logic import Line, UsualRef, parse_adjust
from jbrain.food.repo import AdjustInput, AdjustLine

ROW = {"name": "ground turkey", "grams": 400, "kcal": 600, "protein_g": 40, "carbs_g": 44}


def _input(*, photos: int = 1, note: str | None = "hamburger helper") -> AdjustInput:
    return AdjustInput(
        meal_id="m",
        text="I used turkey instead of beef",
        note_text=note,
        eaten_at=datetime(2026, 12, 30, 0, 47, tzinfo=UTC),
        tz_offset_minutes=-360,
        photos=[(f"p{i}", "image/jpeg") for i in range(photos)],
        lines=[
            AdjustLine("1", "Hamburger Helper stroganoff", Line(400, 700, 32, 44, 31), "owner"),
            AdjustLine("2", "milk", Line(240, 100, 8, 12, 2), "model"),
        ],
        usuals=[UsualRef("u", "Oat milk", 240, 120, 3, 16, 5)],
    )


def test_each_line_names_its_place_or_is_a_new_food() -> None:
    parsed = parse_adjust(
        {
            "items": [
                {**ROW, "line": 1},
                {**ROW, "name": "peas", "line": None},
                {**ROW, "name": "out of range", "line": 3},
                {**ROW, "name": "not whole", "line": 1.5},
                {**ROW, "name": "a flag", "line": True},
                {**ROW, "name": "endless", "line": math.inf},
                {**ROW, "name": "oat milk", "line": 2},
                {**ROW, "name": "  "},
                "nonsense",
            ],
            "summary": "  Turkey,\nnot beef. ",
        },
        2,
        _input().usuals,
    )
    assert parsed is not None
    drafts, note = parsed
    assert [(p, d.name) for p, d in drafts] == [
        (0, "ground turkey"),
        (None, "peas"),
        (None, "out of range"),
        (None, "not whole"),
        (None, "a flag"),
        (None, "endless"),
        # Snapped to the usual it names, as an estimate's line is.
        (1, "Oat milk"),
    ]
    assert drafts[-1][1].source == "usual" and drafts[-1][1].kcal == 120
    assert note == "Turkey, not beef."


def test_an_answer_with_no_lines_is_a_failure() -> None:
    assert parse_adjust({"items": [], "summary": "gone"}, 2, []) is None
    assert parse_adjust({"items": [{"name": " "}]}, 2, []) is None
    assert parse_adjust({"summary": "x"}, 2, []) is None
    assert parse_adjust(None, 2, []) is None
    parsed = parse_adjust({"items": [ROW]}, 2, [])
    assert parsed is not None and parsed[1] is None


def test_the_call_is_told_the_lines_the_owners_weights_and_the_correction() -> None:
    said = user_text(_input())
    assert "Eaten at Tuesday 18:47 local time." in said
    assert "<note>\nhamburger helper\n</note>" in said
    assert (
        "1. Hamburger Helper stroganoff: 400 g, 700 kcal, 32 g protein, 44 g carbs, 31 g fat"
        " (weighed by the owner)"
    ) in said
    assert "2. milk: 240 g, 100 kcal" in said and "2. milk: 240 g, 100 kcal, 8 g protein" in said
    assert "- Oat milk: 240 g, 120 kcal" in said
    assert said.endswith("<correction>\nI used turkey instead of beef\n</correction>")
    bare = user_text(_input(photos=0, note=None))
    assert "There is no photo" in bare and "<note>" not in bare
