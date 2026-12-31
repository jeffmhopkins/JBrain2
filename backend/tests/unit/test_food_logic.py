"""The tracker's arithmetic: meal labels from the local clock, the clamps on a model's
guess, usual snapping, and the owner's grams fix (FOOD_TRACKER_PLAN.md §4-5)."""

from datetime import UTC, datetime

import pytest

from jbrain.food.logic import (
    Line,
    UsualRef,
    clamp_draft,
    find_usual,
    meal_label,
    parse_estimate,
    regram,
    to_unit,
    totals,
    weight_body,
)

OATS = UsualRef(
    id="00000000-0000-0000-0000-000000000001",
    name="Overnight oats",
    grams=250.0,
    kcal=380.0,
    protein_g=14.0,
    carbs_g=60.0,
    fat_g=9.0,
)


@pytest.mark.parametrize(
    ("hh", "mm", "label"),
    [
        (0, 0, "breakfast"),
        (10, 29, "breakfast"),
        (10, 30, "lunch"),
        (14, 59, "lunch"),
        (15, 0, "snack"),
        (16, 59, "snack"),
        (17, 0, "dinner"),
        (21, 29, "dinner"),
        (21, 30, "snack"),
        (23, 59, "snack"),
    ],
)
def test_meal_label_follows_the_local_hour(hh: int, mm: int, label: str) -> None:
    assert meal_label(datetime(2026, 12, 26, hh, mm, tzinfo=UTC), 0) == label


def test_meal_label_reads_the_owners_clock_not_utc() -> None:
    # 01:00 UTC is 19:00 the evening before at UTC-6.
    assert meal_label(datetime(2026, 12, 27, 1, 0, tzinfo=UTC), -360) == "dinner"


def test_clamp_pins_absurd_numbers_and_drops_nameless_lines() -> None:
    draft = clamp_draft(
        {"name": "  pizza ", "grams": 99999, "kcal": -5, "protein_g": "lots", "fat_g": True}
    )
    assert draft is not None
    assert draft.name == "pizza"
    assert draft.grams == 3000.0 and draft.kcal == 0.0
    assert draft.protein_g == 0.0 and draft.fat_g == 0.0 and draft.carbs_g == 0.0
    assert draft.source == "model"
    assert clamp_draft({"name": "   ", "kcal": 100}) is None
    assert clamp_draft({"kcal": 100}) is None
    assert clamp_draft({"name": "x", "kcal": float("nan")}).kcal == 0.0  # type: ignore[union-attr]
    assert clamp_draft({"name": "x", "kcal": 6000}).kcal == 5000.0  # type: ignore[union-attr]


def test_parse_snaps_to_a_usual_named_by_the_model_or_by_name() -> None:
    drafts = parse_estimate(
        {
            "items": [
                {"name": "oats in a jar", "grams": 100, "kcal": 150, "usual": "overnight OATS"},
                {"name": "overnight oats", "grams": 90, "kcal": 120},
                {"name": "coffee", "grams": 240, "kcal": 5, "usual": "not a usual"},
                {"name": "", "grams": 10, "kcal": 10},
                "garbage",
            ]
        },
        [OATS],
    )
    assert [d.name for d in drafts] == ["Overnight oats", "Overnight oats", "coffee"]
    assert drafts[0].kcal == 380.0 and drafts[0].grams == 250.0
    assert drafts[0].source == "usual" and drafts[0].usual_id == OATS.id
    assert drafts[1].source == "usual"
    assert drafts[2].source == "model" and drafts[2].usual_id is None


@pytest.mark.parametrize("payload", [None, [], {"items": "nope"}, {}])
def test_parse_refuses_a_shape_that_is_not_an_estimate(payload: object) -> None:
    with pytest.raises(ValueError):
        parse_estimate(payload, [])


def test_find_usual_is_case_insensitive_and_ignores_blank() -> None:
    assert find_usual(" overnight oats ", [OATS]) is OATS
    assert find_usual("", [OATS]) is None
    assert find_usual(None, [OATS]) is None


def test_regram_rescales_by_the_lines_own_density() -> None:
    line = regram(Line(200.0, 300.0, 20.0, 30.0, 10.0), 300.0)
    assert line == Line(300.0, 450.0, 30.0, 45.0, 15.0)


def test_regram_of_a_weightless_line_only_sets_grams() -> None:
    assert regram(Line(0.0, 120.0, 1.0, 2.0, 3.0), 50.0) == Line(50.0, 120.0, 1.0, 2.0, 3.0)


def test_regram_never_exceeds_the_kcal_cap() -> None:
    assert regram(Line(10.0, 4000.0, 0.0, 0.0, 0.0), 3000.0).kcal == 5000.0


def test_totals_sum_and_round() -> None:
    assert totals([Line(1.0, 100.04, 1, 2, 3), Line(2.0, 50.03, 1, 1, 1)]) == Line(
        3.0, 150.1, 2.0, 3.0, 4.0
    )
    assert totals([]) == Line(0.0, 0.0, 0.0, 0.0, 0.0)


def test_unit_conversion_and_weight_body() -> None:
    assert to_unit(100.0, "kg", "kg") == 100.0
    assert to_unit(100.0, "lb", "kg") == pytest.approx(45.359237)
    assert to_unit(45.359237, "kg", "lb") == pytest.approx(100.0)
    assert weight_body(183.4, "lb") == "Weight 183.4 lb"
    assert weight_body(80.0, "kg") == "Weight 80 kg"


def test_regram_caps_every_macro() -> None:
    # A line whose macros already outweigh it (a bad stored row) must not scale past the cap.
    line = regram(Line(1.0, 10.0, 5.0, 5.0, 5.0), 3000.0)
    assert line.protein_g == line.carbs_g == line.fat_g == 3000.0


def test_clamp_fits_macros_inside_the_lines_weight() -> None:
    draft = clamp_draft(
        {"name": "salad", "grams": 100, "kcal": 50, "protein_g": 300, "carbs_g": 100, "fat_g": 0}
    )
    assert draft is not None
    # Scaled down together so they sum to the line's own 100 g, keeping their proportions.
    assert draft.protein_g == 75.0 and draft.carbs_g == 25.0 and draft.fat_g == 0.0
    weightless = clamp_draft({"name": "sauce", "grams": 0, "protein_g": 4})
    assert weightless is not None and weightless.protein_g == 4.0


def test_a_line_scales_every_amount_and_stays_in_bounds() -> None:
    from jbrain.food.logic import Line, fits_scaled, scaled

    assert scaled(Line(40, 110, 4, 20, 2), 1.5) == Line(60, 165, 6, 30, 3)
    # A trace amount survives a quarter portion and comes back whole.
    assert scaled(scaled(Line(10, 3, 0.1, 0.5, 0.1), 0.25), 4) == Line(10, 3, 0.1, 0.5, 0.1)
    assert fits_scaled(Line(40, 1250, 4, 20, 2), 4)
    assert not fits_scaled(Line(40, 1500, 4, 20, 2), 4)
    assert not fits_scaled(Line(800, 100, 4, 20, 2), 4)
    assert not fits_scaled(Line(800, 100, 4, 800, 2), 3.9)
