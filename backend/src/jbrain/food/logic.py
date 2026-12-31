"""The tracker's arithmetic, kept free of the database so it can be tested on its own:
the meal label from the local clock, the clamps on what a model may claim, usual
snapping, and the owner's grams fix (docs/plans/FOOD_TRACKER_PLAN.md §4-5)."""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta

MAX_GRAMS = 3000.0
# Pictures one meal takes: each is downscaled and read by the on-box vision model, whose time
# grows with every image, and the review waits on it (the sheet gives up polling at two
# minutes). Four covers a plate, a label, a side and a drink.
MAX_MEAL_PHOTOS = 4
MAX_KCAL = 5000.0
# Macros have no published ceiling of their own; a gram of anything weighs a gram, so a
# line cannot hold more of one than its whole serving's cap.
MAX_MACRO_G = MAX_GRAMS

MIN_WEIGHT = 20.0
MAX_WEIGHT = 1000.0
UNITS = ("lb", "kg")
KG_PER_LB = 0.45359237


@dataclass(frozen=True)
class ItemDraft:
    name: str
    grams: float
    kcal: float
    protein_g: float
    carbs_g: float
    fat_g: float
    source: str
    usual_id: str | None = None
    # The food-table row the line was based on (F8b): "usda" or "off", its id, its name.
    ref_source: str | None = None
    ref_id: str | None = None
    ref_name: str | None = None


@dataclass(frozen=True)
class UsualRef:
    id: str
    name: str
    grams: float
    kcal: float
    protein_g: float
    carbs_g: float
    fat_g: float


def local_time(at: datetime, tz_offset_minutes: int) -> datetime:
    """`at` on the owner's wall clock, as a naive datetime (the offset is minutes east)."""
    return (at + timedelta(minutes=tz_offset_minutes)).replace(tzinfo=None)


# A meal time before this, or further back than `OLDEST_MEAL_BACK`, is a broken clock or a typo,
# not a meal: refused rather than filed under a day nobody will ever look at. The app's routes
# and Jerv's log_food hold to the same bounds.
EARLIEST_MEAL = datetime(2000, 1, 1, tzinfo=UTC)
OLDEST_MEAL_BACK = timedelta(days=366)
MEAL_TOO_OLD = "eaten_at is more than a year ago"


def meal_time_refusal(at: datetime, now: datetime | None = None) -> str | None:
    """Why an aware meal time is refused, or None when it is one a meal could have."""
    if at < EARLIEST_MEAL or at < (now or datetime.now(UTC)) - OLDEST_MEAL_BACK:
        return MEAL_TOO_OLD
    return None


def meal_label(at: datetime, tz_offset_minutes: int) -> str:
    local = local_time(at, tz_offset_minutes)
    minute = local.hour * 60 + local.minute
    if minute < 10 * 60 + 30:
        return "breakfast"
    if minute < 15 * 60:
        return "lunch"
    if 17 * 60 <= minute < 21 * 60 + 30:
        return "dinner"
    return "snack"


def _number(value: object, ceiling: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    number = float(value)
    if number != number:  # NaN slips past both comparisons below
        return 0.0
    return round(max(0.0, min(ceiling, number)), 1)


def clamp_draft(row: Mapping[str, object], *, source: str = "model") -> ItemDraft | None:
    """One model line made safe to store, or None when it names nothing. The model's
    numbers are a guess about a photo, so a negative or absurd one is pinned to the
    nearest sane value rather than trusted or rejected."""
    name = row.get("name")
    if not isinstance(name, str) or not name.strip():
        return None
    grams = _number(row.get("grams"), MAX_GRAMS)
    macros = [_number(row.get(k), MAX_MACRO_G) for k in ("protein_g", "carbs_g", "fat_g")]
    # Protein, carbs and fat are part of the serving's weight, so together they cannot
    # outweigh it. Scaling them down together keeps the model's split, which is the part
    # of an over-count most likely to be right. A weightless line has nothing to fit in.
    if grams > 0 and sum(macros) > grams:
        factor = grams / sum(macros)
        macros = [round(m * factor, 1) for m in macros]
    return ItemDraft(
        name=name.strip()[:200],
        grams=grams,
        kcal=_number(row.get("kcal"), MAX_KCAL),
        protein_g=macros[0],
        carbs_g=macros[1],
        fat_g=macros[2],
        source=source,
    )


def find_usual(name: str | None, usuals: Iterable[UsualRef]) -> UsualRef | None:
    if not name or not name.strip():
        return None
    key = name.strip().lower()
    return next((u for u in usuals if u.name.strip().lower() == key), None)


def from_usual(usual: UsualRef) -> ItemDraft:
    return ItemDraft(
        name=usual.name,
        grams=usual.grams,
        kcal=usual.kcal,
        protein_g=usual.protein_g,
        carbs_g=usual.carbs_g,
        fat_g=usual.fat_g,
        source="usual",
        usual_id=usual.id,
    )


@dataclass(frozen=True)
class Basis:
    """A food-table row the model was shown, which a line may name as its basis."""

    source: str
    id: str
    name: str


def ref_key(raw: str) -> str:
    """How a model's `ref` is matched: "[USDA 171287]", "usda 171287" and "USDA  171287"
    are one."""
    return " ".join(raw.strip().strip("[]").lower().split())


def parse_estimate(
    payload: object, usuals: Sequence[UsualRef], bases: Mapping[str, Basis] | None = None
) -> list[ItemDraft]:
    """The model's answer as storable lines. A line the model tied to a usual (its
    `usual` field, else its own name) takes the usual's numbers: the owner weighed that
    once, which beats any guess from a photo. A line's `ref` counts only when it names a
    row the model was actually shown (`bases`), so a made-up id is never shown as a source."""
    if not isinstance(payload, dict):
        raise ValueError("estimate is not an object")
    rows = payload.get("items")
    if not isinstance(rows, list):
        raise ValueError("estimate has no items list")
    drafts: list[ItemDraft] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        draft = clamp_draft(row)
        if draft is None:
            continue
        named = row.get("usual")
        usual = find_usual(named if isinstance(named, str) else None, usuals) or find_usual(
            draft.name, usuals
        )
        if usual is not None:
            drafts.append(from_usual(usual))
            continue
        ref = row.get("ref")
        basis = (bases or {}).get(ref_key(ref)) if isinstance(ref, str) else None
        if basis is not None:
            draft = replace(
                draft, ref_source=basis.source, ref_id=basis.id, ref_name=basis.name[:300]
            )
        drafts.append(draft)
    return drafts


@dataclass(frozen=True)
class Line:
    grams: float
    kcal: float
    protein_g: float
    carbs_g: float
    fat_g: float


def regram(line: Line, grams: float) -> Line:
    """The line at a new weight, at its own per-gram density. A line with no weight has
    no density to scale by, so only its grams change."""
    if line.grams <= 0:
        return replace(line, grams=grams)
    factor = grams / line.grams
    return Line(
        grams=grams,
        kcal=round(min(MAX_KCAL, line.kcal * factor), 1),
        protein_g=round(min(MAX_MACRO_G, line.protein_g * factor), 1),
        carbs_g=round(min(MAX_MACRO_G, line.carbs_g * factor), 1),
        fat_g=round(min(MAX_MACRO_G, line.fat_g * factor), 1),
    )


# A whole meal scaled at once (F9d): a quarter to four times the plate, and the sum of every
# rescale held there, so repeated taps can't drift a meal to nothing or to absurd.
MIN_PORTION = 0.25
MAX_PORTION = 4.0


def scaled(line: Line, factor: float) -> Line:
    """Every amount of the line times `factor`, its ratios kept. Kept to a thousandth, not the
    tenth a model's line is, so a trace amount survives a small portion and Back to 1x
    restores it."""
    return Line(
        *(
            round(v * factor, 3)
            for v in (line.grams, line.kcal, line.protein_g, line.carbs_g, line.fat_g)
        )
    )


def fits_scaled(line: Line, factor: float) -> bool:
    """Whether the line stays inside every cap at `factor`, so `scaled` need clamp nothing."""
    return (
        line.grams * factor <= MAX_GRAMS
        and line.kcal * factor <= MAX_KCAL
        and max(line.protein_g, line.carbs_g, line.fat_g) * factor <= MAX_MACRO_G
    )


def totals(lines: Iterable[Line]) -> Line:
    """Summed over a meal's lines; `grams` is the plate's weight."""
    acc = [0.0] * 5
    for line in lines:
        for i, v in enumerate((line.grams, line.kcal, line.protein_g, line.carbs_g, line.fat_g)):
            acc[i] += v
    return Line(*(round(v, 1) for v in acc))


def to_unit(value: float, unit: str, target: str) -> float:
    if unit == target:
        return value
    return value * KG_PER_LB if target == "kg" else value / KG_PER_LB


def weight_body(value: float, unit: str) -> str:
    return f"Weight {value:g} {unit}"


# The model's sentence on what it saw left, as stored (`food_meals.leftovers_note`).
MAX_LEFTOVERS_NOTE = 600


def eaten(line: Line, left_share: float) -> Line:
    """The part of a plated line that was eaten, `left_share` of it having been left."""
    keep = 1.0 - min(1.0, max(0.0, left_share))
    return Line(
        *(
            round(v * keep, 1)
            for v in (line.grams, line.kcal, line.protein_g, line.carbs_g, line.fat_g)
        )
    )


def parse_leftovers(parsed: object, count: int) -> tuple[dict[int, float], str | None] | None:
    """The leftovers answer as each line's share left, keyed by its 0-based place, and the
    model's sentence; None for an answer with no list of lines at all, which is a failed
    pass, not a clean plate. A line it skipped or named out of range is taken as eaten whole:
    a missing answer must never shrink the meal. A share is clamped to 0..1, rounded to 0.05,
    since nobody judges a plate finer than that."""
    shares: dict[int, float] = {}
    note: str | None = None
    if not isinstance(parsed, Mapping) or not isinstance(parsed.get("lines"), list):
        return None
    rows = parsed["lines"]
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        number, left = row.get("line"), row.get("left")
        if isinstance(number, bool) or not isinstance(number, int | float):
            continue
        if isinstance(left, bool) or not isinstance(left, int | float):
            continue
        if not (math.isfinite(number) and math.isfinite(left)) or number != int(number):
            continue
        place = int(number) - 1
        if not 0 <= place < count:
            continue
        shares[place] = round(min(1.0, max(0.0, float(left))) * 20) / 20
    summary = parsed.get("summary")
    if isinstance(summary, str) and summary.strip():
        note = " ".join(summary.split())[:MAX_LEFTOVERS_NOTE]
    return shares, note


MAX_ADJUST_NOTE = 600


def parse_adjust(
    parsed: object, count: int, usuals: Sequence[UsualRef]
) -> tuple[list[tuple[int | None, ItemDraft]], str | None] | None:
    """The adjust answer as the meal's new lines, each with the 0-based place of the line it
    stands for (None for a new food), and the model's sentence; None for an answer with no
    lines at all, which is a failed pass: a correction never empties a counted meal. Each line
    is clamped and snapped to a usual as an estimate's is; a place out of range is a new food."""
    if not isinstance(parsed, Mapping) or not isinstance(parsed.get("items"), list):
        return None
    out: list[tuple[int | None, ItemDraft]] = []
    for row in parsed["items"]:
        if not isinstance(row, Mapping):
            continue
        drafts = parse_estimate({"items": [dict(row)]}, usuals)
        if not drafts:
            continue
        number = row.get("line")
        place: int | None = None
        if (
            not isinstance(number, bool)
            and isinstance(number, int | float)
            and math.isfinite(number)
            and number == int(number)
            and 1 <= int(number) <= count
        ):
            place = int(number) - 1
        out.append((place, drafts[0]))
    if not out:
        return None
    summary = parsed.get("summary")
    note = None
    if isinstance(summary, str) and summary.strip():
        note = " ".join(summary.split())[:MAX_ADJUST_NOTE]
    return out, note
