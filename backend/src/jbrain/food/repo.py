"""The tracker's rows, read and written on RLS-scoped sessions only: whether a caller
sees a meal is Postgres's decision (the domain firewall, migrations 0390 and 0395), never
this module's."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import astuple, dataclass, replace
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, null, select, update
from sqlalchemy.dialects.postgresql import Insert
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import defer

from jbrain.db.session import SessionContext, scoped_session
from jbrain.food import typical
from jbrain.food.logic import (
    MAX_MEAL_PHOTOS,
    ItemDraft,
    Line,
    UsualRef,
    eaten,
    fits_scaled,
    meal_label,
    regram,
    scaled,
    to_unit,
    totals,
    weight_body,
)
from jbrain.food.sleep import (
    SessionIn,
    SessionRow,
    night_of,
    stage_json,
    stage_minutes,
    stages_from_json,
)
from jbrain.food.trends import (
    AVERAGE_DAYS,
    StageMinutes,
    daily_totals,
    day_start,
    in_one_unit,
    local_day,
    rolling_average,
)
from jbrain.food.views import (
    AdjustLineOut,
    AdjustProposalOut,
    DayOut,
    FavouriteItemOut,
    FavouriteOut,
    HeartDayOut,
    HeartLineOut,
    HeartSampleOut,
    ItemOut,
    LogDayOut,
    LogOut,
    MealOut,
    NightOut,
    TotalsOut,
    TrendsOut,
    UsualOut,
    WeightOut,
)
from jbrain.models.food import (
    FOOD_DOMAIN,
    EnergyBurned,
    FoodFavourite,
    FoodFavouriteItem,
    FoodItem,
    FoodMeal,
    FoodUsual,
    HeartDaily,
    SleepSession,
    WeightEntry,
)
from jbrain.models.notes import INGEST_HELD, Attachment, Note

# The watch's figures live with the rest of the tracker (F5: `general`).
BURNED_DOMAIN = FOOD_DOMAIN
BURNED_SOURCE = "health_connect"

# The estimate runs narrowed to the tracker's domain, so a meal the owner moved anywhere
# else neither reads nor writes the usuals.
USUALS_DOMAIN = FOOD_DOMAIN

# A favorite is a one-tap shortcut; past a few hundred the sheet is a list nobody scrolls,
# and the cap keeps a runaway client from filling the table.
MAX_FAVOURITES = 200
# The estimate's running account (F8b), as the column's CHECK holds it.
MAX_ANALYSIS = 40_000


def _clean(analysis: str) -> str:
    # Postgres text holds no NUL, and a model can emit one.
    return analysis.replace("\x00", "")[:MAX_ANALYSIS]


@dataclass(frozen=True)
class LiveState:
    status: str
    run: int
    analysis: str


class FoodConflict(Exception):
    """The request is valid but this meal cannot take it; the API answers 409."""


@dataclass(frozen=True)
class Capture:
    """The note a capture's client_id names, as the cancel-by-client_id path sees it."""

    note_id: str
    deleted: bool
    destination: str | None
    has_meal: bool


def _is_duplicate(exc: IntegrityError, constraint: str) -> bool:
    """A unique violation on exactly `constraint`. The column name alone would also match
    that column's foreign-key failure, which is a real error and must raise."""
    orig = exc.orig
    return getattr(orig, "sqlstate", None) == "23505" and constraint in str(orig)


def _uuid(raw: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(raw)
    except ValueError:
        return None


def _line(row: FoodItem | FoodUsual) -> Line:
    return Line(row.grams, row.kcal, row.protein_g, row.carbs_g, row.fat_g)


@dataclass(frozen=True)
class Provenance:
    """The chat (agent session) and run whose log_food proposed a meal (F6)."""

    session_id: str
    turn_id: str
    # Whether that turn carried the owner's own words (a typed yes may log only such a meal).
    by_owner: bool = False


def _take_proposal(meal: FoodMeal, proposed: Provenance) -> None:
    """The locked, waiting meal of this chat made this run's proposal, its owner's mark only
    ever kept or lowered."""
    if meal.approved_at is not None or str(meal.proposed_session_id) != proposed.session_id:
        raise FoodConflict("only this chat's waiting meal can change here")
    meal.proposed_turn_id = uuid.UUID(proposed.turn_id)
    meal.proposed_by_owner = bool(meal.proposed_by_owner) and proposed.by_owner


def _proposed(p: Provenance | None) -> dict[str, Any]:
    if p is None:
        return {}
    return {
        "proposed_session_id": uuid.UUID(p.session_id),
        "proposed_turn_id": uuid.UUID(p.turn_id),
        "proposed_by_owner": p.by_owner,
    }


def _stuck(meal: FoodMeal) -> bool:
    """A waiting meal moved out of the tracker's domain: its retext would need a recount,
    and the estimate job, narrowed to that domain, cannot see it."""
    return meal.approved_at is None and meal.domain_code != USUALS_DOMAIN


RETEXT_STUCK = "this meal moved out of the food log, so it can't be counted again"


def _photo_ids(meal: FoodMeal) -> list[str]:
    """The first picture, then the rest: read only if loaded, as `note_answered` is."""
    first = [str(meal.photo_attachment_id)] if meal.photo_attachment_id else []
    return first + [str(i) for i in meal.__dict__.get("more_photo_ids") or []]


def meal_out(meal: FoodMeal, *, analysis: bool = True) -> MealOut:
    """`analysis=False` for lists: a day's meals each carry up to 40,000 characters of
    account, which only the one meal's sheet reads (it fetches the meal)."""
    return MealOut(
        id=str(meal.id),
        note_id=str(meal.source_note_id),
        eaten_at=meal.eaten_at,
        meal_label=meal.meal_label,
        note_text=meal.note_text,
        status=meal.status,  # type: ignore[arg-type]  # the column's CHECK holds it to the three
        photo_attachment_id=str(meal.photo_attachment_id) if meal.photo_attachment_id else None,
        photo_attachment_ids=_photo_ids(meal),
        estimate_run=meal.estimate_run or 0,
        kcal=meal.kcal,
        protein_g=meal.protein_g,
        carbs_g=meal.carbs_g,
        fat_g=meal.fat_g,
        items=[
            ItemOut(
                id=str(i.id),
                position=i.position,
                name=i.name,
                grams=i.grams,
                kcal=i.kcal,
                protein_g=i.protein_g,
                carbs_g=i.carbs_g,
                fat_g=i.fat_g,
                source=i.source,  # type: ignore[arg-type]  # CHECK-constrained
                ref_source=i.ref_source,  # type: ignore[arg-type]  # CHECK-constrained
                ref_name=i.ref_name,
                served_grams=i.served_grams,
                served_kcal=i.served_kcal,
                left_share=i.left_share,
            )
            for i in meal.items
        ],
        approved_at=meal.approved_at,
        analysis=(meal.analysis or "") if analysis else None,
        # Read only if loaded: touching an unloaded column_property would lazy-load, which an
        # async session can't; a meal made in this session has no answers yet.
        note_editable=not meal.__dict__.get("note_answered", False) and not _stuck(meal),
        favourite=meal.favourite_id is not None,
        favourite_id=None if meal.favourite_id is None else str(meal.favourite_id),
        after_photo_attachment_id=(
            None if meal.after_photo_attachment_id is None else str(meal.after_photo_attachment_id)
        ),
        leftovers_status=meal.leftovers_status,  # type: ignore[arg-type]  # CHECK-constrained
        leftovers_note=meal.leftovers_note,
        after_note=meal.after_note,
        adjust_status=meal.adjust_status,  # type: ignore[arg-type]  # CHECK-constrained
        adjust_text=meal.adjust_text,
        adjust_note=meal.adjust_note,
        adjust_proposal=_proposal_out(meal),
        portion=meal.portion if meal.portion is not None else 1.0,
    )


def _served(item: FoodItem) -> Line:
    """The line as plated: its kept served amounts once leftovers scaled it, else itself."""
    if item.left_share is None:
        return _line(item)
    return Line(
        item.served_grams or 0.0,
        item.served_kcal or 0.0,
        item.served_protein_g or 0.0,
        item.served_carbs_g or 0.0,
        item.served_fat_g or 0.0,
    )


def _set_line(item: FoodItem, line: Line) -> None:
    item.grams, item.kcal = line.grams, line.kcal
    item.protein_g, item.carbs_g, item.fat_g = line.protein_g, line.carbs_g, line.fat_g


def _unscale(item: FoodItem) -> None:
    """Back to the line as plated, forgetting what was left."""
    if item.left_share is not None:
        _set_line(item, _served(item))
    _forget_served(item)


def _refit_left(item: FoodItem) -> None:
    """The share left implied by an eaten line the owner fixed, against what was served (by
    weight, else by kcal); eating all of it, or more, is a line eaten whole."""
    served = _served(item)
    if served.grams > 0:
        ate = item.grams / served.grams
    elif served.kcal > 0:
        ate = item.kcal / served.kcal
    else:
        ate = 1.0
    if ate >= 1:
        _forget_served(item)
    else:
        item.left_share = round(1.0 - ate, 3)


def _forget_served(item: FoodItem) -> None:
    item.served_grams = item.served_kcal = None
    item.served_protein_g = item.served_carbs_g = item.served_fat_g = None
    item.left_share = None


def _after_refusal(meal: FoodMeal) -> None:
    """Only a counted meal has lines to judge, and only one in the tracker's domain can be
    seen by the narrowed leftovers job."""
    if meal.domain_code != USUALS_DOMAIN:
        raise FoodConflict("only a meal in the food log can take an after photo")
    if meal.status != "ready" or not meal.items:
        raise FoodConflict("the meal needs its count before an after photo")


def _reread_proposal(meal: FoodMeal) -> None:
    """A waiting correction re-reads the lines the after photo just moved, so Approve doesn't
    take the leftovers' new numbers for the owner's own edits and keep every line as it was."""
    raw = meal.adjust_proposal
    if meal.adjust_status != "proposed" or not raw:
        return
    now = {str(i.id): [i.grams, i.kcal] for i in meal.items}
    lines = [
        {**line, "now": now.get(line.get("item_id"), line.get("now"))}
        for line in raw.get("lines", [])
    ]
    meal.adjust_proposal = {**raw, "lines": lines}


def _owners_lines(meal: FoodMeal) -> None:
    """A line the owner set, added or removed is what they ate, not part of the counted plate a
    portion scaled: the portion starts again at 1, so Back to 1x never rescales their edit."""
    meal.portion = 1.0


def _forget_adjust(meal: FoodMeal) -> None:
    meal.adjust_status = meal.adjust_text = meal.adjust_note = None
    meal.adjust_proposal = None


def _release(meal: FoodMeal) -> None:
    """The meal without its after photo: every line as served, nothing left over."""
    meal.after_photo_attachment_id = None
    meal.leftovers_status = None
    meal.leftovers_note = None
    meal.after_note = None
    for item in meal.items:
        _unscale(item)
    _reread_proposal(meal)
    _retotal(meal)


async def release_after_photo(session: AsyncSession, attachment_id: uuid.UUID) -> None:
    """Before an attachment is unlinked some other way (the notes API's delete): if it is a
    meal's after photo, that meal counts whole again, so no scaled line outlives its picture.
    Runs in the caller's transaction and scope."""
    meal = (
        await session.execute(
            select(FoodMeal)
            .where(FoodMeal.after_photo_attachment_id == attachment_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if meal is not None:
        _release(meal)


def favourite_out(row: FoodFavourite) -> FavouriteOut:
    return FavouriteOut(
        id=str(row.id),
        name=row.name,
        kcal=round(sum(i.kcal for i in row.items), 1),
        times_used=row.times_used,
        last_used_at=row.last_used_at,
        items=[
            FavouriteItemOut(
                position=i.position,
                name=i.name,
                grams=i.grams,
                kcal=i.kcal,
                protein_g=i.protein_g,
                carbs_g=i.carbs_g,
                fat_g=i.fat_g,
            )
            for i in row.items
        ],
    )


def favourite_body(name: str, items: Sequence[FoodFavouriteItem]) -> str:
    """A logged favorite's note text: the lines it was logged with, so the note alone says
    what was eaten, as a photo or a typed meal's note does."""
    lines = ", ".join(f"{i.name} {i.grams:g} g" if i.grams else i.name for i in items)
    return f"{name} (favorite): {lines}" if lines else f"{name} (favorite)"


def weight_out(row: WeightEntry) -> WeightOut:
    return WeightOut(
        id=str(row.id),
        note_id=str(row.source_note_id),
        measured_at=row.measured_at,
        value=float(row.value),
        unit=row.unit,  # type: ignore[arg-type]  # CHECK-constrained
    )


def usual_out(row: FoodUsual) -> UsualOut:
    return UsualOut(
        id=str(row.id),
        name=row.name,
        grams=row.grams,
        kcal=row.kcal,
        protein_g=row.protein_g,
        carbs_g=row.carbs_g,
        fat_g=row.fat_g,
        times_used=row.times_used,
    )


def usual_ref(row: FoodUsual) -> UsualRef:
    return UsualRef(
        id=str(row.id),
        name=row.name,
        grams=row.grams,
        kcal=row.kcal,
        protein_g=row.protein_g,
        carbs_g=row.carbs_g,
        fat_g=row.fat_g,
    )


def _retotal(meal: FoodMeal) -> None:
    """The cached totals follow every item change, so Today never sums lines itself."""
    sums = totals(_line(i) for i in meal.items)
    meal.kcal, meal.protein_g, meal.carbs_g, meal.fat_g = (
        sums.kcal,
        sums.protein_g,
        sums.carbs_g,
        sums.fat_g,
    )
    meal.updated_at = datetime.now(UTC)


@dataclass(frozen=True)
class EstimateInput:
    """What the estimate needs, read in one short transaction so the model call holds
    no database connection."""

    meal_id: str
    domain: str
    note_text: str | None
    eaten_at: datetime
    tz_offset_minutes: int
    # Each picture's (sha256, media type), the first first; empty for a typed meal.
    photos: list[tuple[str, str]]
    usuals: list[UsualRef]
    # Which estimate of the meal this is (`food_meals.estimate_run`).
    run: int | None = None


@dataclass(frozen=True)
class LeftoversLine:
    item_id: str
    name: str
    # As plated: the pass judges the share left of what was served, never of a line it
    # already scaled down.
    grams: float
    kcal: float
    # The line's (grams, kcal) as read: one the owner changed while the pass ran keeps theirs.
    now: tuple[float, float] = (0.0, 0.0)


@dataclass(frozen=True)
class LeftoversInput:
    """What the leftovers pass needs, read in one short transaction like `EstimateInput`."""

    meal_id: str
    note_text: str | None
    # The before pictures' (sha256, media type), then the after one's.
    before: list[tuple[str, str]]
    after: tuple[str, str]
    after_id: str
    lines: list[LeftoversLine]
    # The meal's `estimate_run` as read: a recount since replaced the lines this judged.
    run: int = 0
    # What the owner said they ate or left, sent with the after photo.
    after_note: str | None = None


@dataclass(frozen=True)
class AdjustLine:
    item_id: str
    name: str
    # As plated, like `LeftoversLine`: the recount is of the meal as served, and a meal with
    # an after photo is judged against the new lines again.
    served: Line
    source: str
    # The line's (grams, kcal) as read: one the owner changed while the pass ran keeps theirs.
    now: tuple[float, float] = (0.0, 0.0)


@dataclass(frozen=True)
class AdjustInput:
    """What the adjust pass needs, read in one short transaction like `EstimateInput`."""

    meal_id: str
    # The owner's correction, as read: a newer one since makes this pass's answer stale.
    text: str
    note_text: str | None
    eaten_at: datetime
    tz_offset_minutes: int
    photos: list[tuple[str, str]]
    lines: list[AdjustLine]
    usuals: list[UsualRef]
    run: int = 0


async def _usual_by_name(session: AsyncSession, name: str, domain: str) -> FoodUsual | None:
    if domain != USUALS_DOMAIN:
        return None
    return (
        await session.execute(
            select(FoodUsual).where(
                FoodUsual.domain_code == domain,
                func.lower(FoodUsual.name) == name.strip().lower(),
            )
        )
    ).scalar_one_or_none()


async def _meal_photos(session: AsyncSession, meal: FoodMeal) -> list[tuple[str, str]]:
    """Each of the meal's own pictures' (sha256, media type), the first first."""
    ids = [uuid.UUID(i) for i in _photo_ids(meal)][:MAX_MEAL_PHOTOS]
    found = (
        (await session.execute(select(Attachment).where(Attachment.id.in_(ids)))).scalars().all()
    )
    by_id = {a.id: a for a in found}
    return [(by_id[i].sha256, by_id[i].media_type) for i in ids if i in by_id]


async def _usuals_for(session: AsyncSession, meal: FoodMeal) -> list[UsualRef]:
    if meal.domain_code != USUALS_DOMAIN:
        return []
    rows = (
        await session.execute(
            select(FoodUsual).where(FoodUsual.domain_code == USUALS_DOMAIN).order_by(FoodUsual.name)
        )
    ).scalars()
    return [usual_ref(u) for u in rows]


async def _note_alive(session: AsyncSession, meal: FoodMeal) -> bool:
    note = (
        await session.execute(select(Note).where(Note.id == meal.source_note_id))
    ).scalar_one_or_none()
    return note is not None and note.deleted_at is None


def _adjust_refusal(meal: FoodMeal) -> None:
    """Only a counted meal has lines to adjust, and only one in the tracker's domain can be
    seen by the narrowed job."""
    if meal.domain_code != USUALS_DOMAIN:
        raise FoodConflict("only a meal in the food log can be adjusted")
    if meal.status != "ready" or not meal.items:
        raise FoodConflict("the meal needs its count before it can be adjusted")


_DRAFT_FIELDS = ("name", "grams", "kcal", "protein_g", "carbs_g", "fat_g", "source")
_DRAFT_REFS = ("usual_id", "ref_source", "ref_id", "ref_name")


def _proposal_json(
    inp: AdjustInput, drafts: Sequence[tuple[int | None, ItemDraft]]
) -> dict[str, Any]:
    """What a correction would do, kept on the meal until the owner approves or drops it."""
    return {
        "run": inp.run,
        "lines": [
            {
                "item_id": line.item_id,
                "name": line.name,
                "served": list(astuple(line.served)),
                "source": line.source,
                "now": list(line.now),
            }
            for line in inp.lines
        ],
        "drafts": [
            {"place": place, **{k: getattr(d, k) for k in (*_DRAFT_FIELDS, *_DRAFT_REFS)}}
            for place, d in drafts
        ],
    }


def _proposal_read(meal: FoodMeal) -> tuple[AdjustInput, list[tuple[int | None, ItemDraft]]]:
    raw = meal.adjust_proposal or {}
    inp = AdjustInput(
        meal_id=str(meal.id),
        text=meal.adjust_text or "",
        note_text=meal.note_text,
        eaten_at=meal.eaten_at,
        tz_offset_minutes=meal.tz_offset_minutes,
        photos=[],
        lines=[
            AdjustLine(
                item_id=line["item_id"],
                name=line["name"],
                served=Line(*line["served"]),
                source=line["source"],
                now=(line["now"][0], line["now"][1]),
            )
            for line in raw.get("lines", [])
        ],
        usuals=[],
        run=int(raw.get("run", -1)),
    )
    drafts = [
        (d["place"], ItemDraft(**{k: d[k] for k in (*_DRAFT_FIELDS, *_DRAFT_REFS)}))
        for d in raw.get("drafts", [])
    ]
    return inp, drafts


def _plan(
    by_id: Mapping[str, FoodItem],
    inp: AdjustInput,
    drafts: Sequence[tuple[int | None, ItemDraft]],
) -> list[tuple[FoodItem | None, ItemDraft, str, FoodItem | None]]:
    """The meal's lines after the correction, in order: each a row kept as it is (with the
    draft it came back as), or a draft to store, the source it would carry and the row it
    replaces (None for a new food). The owner's own
    edits since the read win: a line changed since keeps their numbers, one deleted stays gone,
    and one added stays at the end."""
    read = {line.item_id: line.now for line in inp.lines}
    touched = {
        key for key, item in by_id.items() if key in read and read[key] != (item.grams, item.kcal)
    }
    kept: set[str] = set()
    plan: list[tuple[FoodItem | None, ItemDraft, str, FoodItem | None]] = []
    for place, draft in drafts:
        was = inp.lines[place] if place is not None and place < len(inp.lines) else None
        if was is None:
            plan.append((None, draft, draft.source, None))
            continue
        old = by_id.get(was.item_id)
        if old is None or was.item_id in kept:
            continue
        if was.item_id in touched or _unchanged(draft, was):
            kept.add(was.item_id)
            plan.append((old, draft, old.source, None))
            continue
        same_weight = abs(draft.grams - was.served.grams) < 0.5
        source = "owner" if was.source == "owner" and same_weight else draft.source
        plan.append((None, draft, source, old))
    for key, item in by_id.items():
        if key not in read:
            draft = ItemDraft(item.name, 0, 0, 0, 0, 0, item.source)
            plan.append((item, draft, item.source, None))
    return plan


def _proposal_out(meal: FoodMeal) -> AdjustProposalOut | None:
    """What approving the waiting correction would do, for the sheet to show beside the meal."""
    if meal.adjust_status != "proposed" or not meal.adjust_proposal:
        return None
    try:
        inp, drafts = _proposal_read(meal)
    except (KeyError, TypeError, IndexError, ValueError):
        # A proposal of a shape this code can't read shows nothing rather than failing the
        # whole day; Approve refuses it and Dismiss clears it.
        return None
    by_id = {str(i.id): i for i in meal.items}
    plan = _plan(by_id, inp, drafts)
    places = {place for place, _ in drafts if place is not None}
    lines: list[AdjustLineOut] = []
    for row, draft, _source, replaces in plan:
        if row is not None:
            numbers = _line(row)
            name, change = row.name, "same"
        else:
            numbers = Line(draft.grams, draft.kcal, draft.protein_g, draft.carbs_g, draft.fat_g)
            if replaces is not None and replaces.left_share is not None:
                # The answer is of the plate as served; what was left of the line it replaces
                # is left of it too, until approving has the after photo judged again.
                numbers = eaten(numbers, replaces.left_share)
            name = draft.name
            change = "changed" if replaces is not None else "new"
        lines.append(
            AdjustLineOut(
                name=name,
                grams=numbers.grams,
                kcal=numbers.kcal,
                protein_g=numbers.protein_g,
                carbs_g=numbers.carbs_g,
                fat_g=numbers.fat_g,
                change=change,
            )
        )
    removed = [
        by_id[line.item_id].name
        for n, line in enumerate(inp.lines)
        if n not in places and line.item_id in by_id
    ]
    sums = totals(Line(o.grams, o.kcal, o.protein_g, o.carbs_g, o.fat_g) for o in lines)
    return AdjustProposalOut(
        items=lines,
        removed=removed,
        kcal=sums.kcal,
        protein_g=sums.protein_g,
        carbs_g=sums.carbs_g,
        fat_g=sums.fat_g,
    )


def _unchanged(draft: ItemDraft, was: AdjustLine) -> bool:
    """The line handed back as it was: same food, same weight, same numbers."""
    same = draft.name.strip().lower() == was.name.strip().lower()
    served = was.served
    numbers = zip(
        (draft.grams, draft.kcal, draft.protein_g, draft.carbs_g, draft.fat_g),
        (served.grams, served.kcal, served.protein_g, served.carbs_g, served.fat_g),
        strict=True,
    )
    return same and all(abs(a - b) < 0.5 for a, b in numbers)


def _draft_item(meal: FoodMeal, draft: ItemDraft, position: int, source: str) -> FoodItem:
    return FoodItem(
        position=position,
        name=draft.name,
        grams=draft.grams,
        kcal=draft.kcal,
        protein_g=draft.protein_g,
        carbs_g=draft.carbs_g,
        fat_g=draft.fat_g,
        source=source,
        usual_id=uuid.UUID(draft.usual_id) if draft.usual_id else None,
        ref_source=draft.ref_source,
        ref_id=draft.ref_id,
        ref_name=draft.ref_name,
        domain_code=meal.domain_code,
    )


class _Unset:
    """No `counted` text given: the caller is not an estimate job racing a retext."""


_UNSET = _Unset()


class FoodRepo:
    def __init__(self, maker: async_sessionmaker[AsyncSession]):
        self._maker = maker

    @asynccontextmanager
    async def capture_lock(
        self, ctx: SessionContext, principal_id: str, client_id: str
    ) -> AsyncIterator[bool]:
        """One capture of a principal's `client_id` at a time; yields False when another holds
        it. A capture is several transactions (the note, each picture, the meal), so two
        retries of one several-picture capture could each attach their copies before either
        made the meal. The second is turned away rather than made to wait: a waiter would sit
        on a pooled connection for as long as the first's uploads take, and a few of them
        would drain the pool. The lock is a transaction's, open for the whole capture, so it
        goes with it however the capture ends."""
        async with scoped_session(self._maker, ctx) as session:
            key = func.hashtextextended(f"food.capture:{principal_id}:{client_id}", 0)
            held = await session.scalar(select(func.pg_try_advisory_xact_lock(key)))
            yield bool(held)

    async def _meal(
        self, session: AsyncSession, meal_id: str, *, lock: bool = False
    ) -> FoodMeal | None:
        mid = _uuid(meal_id)
        if mid is None:
            return None
        query = select(FoodMeal).where(FoodMeal.id == mid)
        if lock:
            query = query.with_for_update()
        return (await session.execute(query)).scalar_one_or_none()

    async def _awaiting_estimate(
        self,
        session: AsyncSession,
        meal_id: str,
        counted: str | None | _Unset = _UNSET,
        run: int | None = None,
    ) -> FoodMeal | None:
        """The meal, row-locked, if an estimate is still wanted. A duplicate or late job
        (two re-estimate taps, a retried job) finds it already `ready` — perhaps with the
        owner's fixes on it — and must leave it alone; the lock keeps two jobs from both
        seeing `estimating`. `counted` is the text the job counted from: once the owner
        retyped the meal, that job's answer (or failure) is stale and the newer job's wins."""
        meal = await self._meal(session, meal_id, lock=True)
        if meal is None or meal.status != "estimating":
            return None
        if not isinstance(counted, _Unset) and counted != meal.note_text:
            return None
        # `run`: the estimate this job was started for. A Try again on a meal still estimating
        # starts another, and the first job's late writes must not land on the second's.
        return meal if run is None or meal.estimate_run == run else None

    async def get_meal(self, ctx: SessionContext, meal_id: str) -> MealOut | None:
        async with scoped_session(self._maker, ctx) as session:
            meal = await self._meal(session, meal_id)
            return None if meal is None else meal_out(meal)

    async def meal_for_note(self, ctx: SessionContext, note_id: str) -> MealOut | None:
        async with scoped_session(self._maker, ctx) as session:
            meal = (
                await session.execute(
                    select(FoodMeal).where(FoodMeal.source_note_id == uuid.UUID(note_id))
                )
            ).scalar_one_or_none()
            return None if meal is None else meal_out(meal)

    async def create_meal(
        self,
        ctx: SessionContext,
        *,
        note_id: str,
        domain: str,
        photo_attachment_id: str | None,
        eaten_at: datetime,
        tz_offset_minutes: int,
        note_text: str | None,
        proposed: Provenance | None = None,
    ) -> tuple[MealOut, bool]:
        """The new meal and True, or — when a racing twin of this capture inserted first —
        that meal and False, so the loser answers with it instead of a unique-key 500."""
        try:
            return await self._insert_meal(
                ctx,
                FoodMeal(
                    source_note_id=uuid.UUID(note_id),
                    photo_attachment_id=(
                        uuid.UUID(photo_attachment_id) if photo_attachment_id else None
                    ),
                    eaten_at=eaten_at,
                    tz_offset_minutes=tz_offset_minutes,
                    meal_label=meal_label(eaten_at, tz_offset_minutes),
                    note_text=note_text,
                    status="estimating",
                    domain_code=domain,
                    **_proposed(proposed),
                ),
            ), True
        except IntegrityError as exc:
            if not _is_duplicate(exc, "food_meals_source_note_id_key"):
                raise
        existing = await self.meal_for_note(ctx, note_id)
        if existing is None:
            # The twin's meal was there for the unique key, then a cancel deleted the
            # note and purged it before this read.
            raise FoodConflict("this capture was deleted")
        return existing, False

    async def capture(self, ctx: SessionContext, client_id: str) -> Capture | None:
        async with scoped_session(self._maker, ctx) as session:
            note = (
                await session.execute(select(Note).where(Note.client_id == client_id))
            ).scalar_one_or_none()
            if note is None:
                return None
            has_meal = (
                await session.execute(select(FoodMeal.id).where(FoodMeal.source_note_id == note.id))
            ).first() is not None
            return Capture(
                note_id=str(note.id),
                deleted=note.deleted_at is not None,
                destination=note.destination,
                has_meal=has_meal,
            )

    async def tombstone(
        self, ctx: SessionContext, *, client_id: str, domain: str, destination: str, body: str
    ) -> bool:
        """Claim `client_id` with a note that is born deleted, so a capture still in flight
        is refused when it lands. One insert, never a live note to delete afterwards: a
        crash in between would otherwise leave the meal the owner canceled on the log.
        Nothing is derived from a note that never lived, so there is nothing to purge.

        False when a note already holds the client_id (the capture landed first)."""
        try:
            async with scoped_session(self._maker, ctx) as session:
                session.add(
                    Note(
                        client_id=client_id,
                        domain_code=domain,
                        destination=destination,
                        body=body,
                        deleted_at=datetime.now(UTC),
                    )
                )
                await session.flush()
                return True
        except IntegrityError as exc:
            if not _is_duplicate(exc, "notes_client_id_key"):
                raise
            return False

    async def _insert_meal(self, ctx: SessionContext, meal: FoodMeal) -> MealOut:
        async with scoped_session(self._maker, ctx) as session:
            # A cancel can delete the note between the capture's note insert and this
            # one; the note delete holds this row lock, so a meal never lands on a note
            # whose purge has already run.
            alive = (
                await session.execute(
                    select(Note.id)
                    .where(Note.id == meal.source_note_id, Note.deleted_at.is_(None))
                    .with_for_update()
                )
            ).first()
            if alive is None:
                raise FoodConflict("this capture was deleted")
            session.add(meal)
            await session.flush()
            await session.refresh(meal, ["items"])
            return meal_out(meal)

    async def fail_estimate(
        self,
        ctx: SessionContext,
        meal_id: str,
        counted: str | None | _Unset = _UNSET,
        analysis: str | None = None,
        run: int | None = None,
    ) -> MealOut | None:
        async with scoped_session(self._maker, ctx) as session:
            meal = await self._awaiting_estimate(session, meal_id, counted, run)
            if meal is None:
                return None
            meal.status = "failed"
            if analysis is not None:
                meal.analysis = _clean(analysis)
            meal.updated_at = datetime.now(UTC)
            return meal_out(meal)

    async def request_estimate(self, ctx: SessionContext, meal_id: str) -> MealOut | None:
        """Mark the meal for another estimate. Refused once it has one (re-running would
        replace the owner's fixes) and outside the tracker's domain, where the narrowed job
        cannot see the meal and it would sit at `estimating` for good."""
        async with scoped_session(self._maker, ctx) as session:
            meal = await self._meal(session, meal_id)
            if meal is None:
                return None
            if meal.domain_code != USUALS_DOMAIN:
                raise FoodConflict("only a meal in the food log can be estimated")
            if meal.status == "ready":
                raise FoodConflict("meal is already estimated")
            meal.status = "estimating"
            # A new estimate tells its own story: the last one's would read as this one's.
            meal.analysis = ""
            meal.estimate_run += 1
            meal.updated_at = datetime.now(UTC)
            return meal_out(meal)

    async def live_state(self, ctx: SessionContext, meal_id: str) -> LiveState | None:
        """Where the meal's estimate stands, for the sheet's live stream: read under `ctx`, so
        a meal outside the caller's scope is None and is never subscribed to."""
        async with scoped_session(self._maker, ctx) as session:
            meal = await self._meal(session, meal_id)
            if meal is None:
                return None
            return LiveState(meal.status, meal.estimate_run, meal.analysis or "")

    async def set_analysis(
        self, ctx: SessionContext, meal_id: str, analysis: str, run: int | None = None
    ) -> bool:
        """Write the estimate's running account while the meal still awaits this run of it.
        False once the meal is gone, counted, or asked again, so the writer stops."""
        async with scoped_session(self._maker, ctx) as session:
            meal = await self._awaiting_estimate(session, meal_id, run=run)
            if meal is None:
                return False
            meal.analysis = _clean(analysis)
            return True

    async def retext_meal(
        self,
        ctx: SessionContext,
        meal_id: str,
        text: str | None,
        *,
        proposed: Provenance | None = None,
    ) -> tuple[MealOut, bool] | None:
        """The meal's own description, as the owner retyped it. A meal still waiting for
        approval is counted again from it (True), its lines replaced by the new estimate; a
        logged one keeps its lines and count, which the owner fixes line by line."""
        async with scoped_session(self._maker, ctx) as session:
            meal = await self._meal(session, meal_id, lock=True)
            if meal is None:
                return None
            if _stuck(meal):
                raise FoodConflict(RETEXT_STUCK)
            if proposed is not None:
                # Checked under the lock the words change under: a tap logging it, or the
                # meal moving chats, between the tool's read and here refuses the retype.
                _take_proposal(meal, proposed)
            meal.note_text = text
            meal.updated_at = datetime.now(UTC)
            recount = meal.approved_at is None
            if recount:
                meal.status = "estimating"
                meal.analysis = ""
                meal.estimate_run += 1
                # Counted afresh from the words: a correction of the old lines is moot, and
                # its pass, finding the meal estimating, writes nothing.
                _forget_adjust(meal)
            return meal_out(meal), recount

    async def retime_meal(
        self, ctx: SessionContext, meal_id: str, eaten_at: datetime, tz_offset_minutes: int
    ) -> MealOut | None:
        """When the meal was eaten, as the owner set it (a picture chosen from the phone carries
        the time it was taken, which may be wrong). Its label follows the new time, as it did
        at capture; its count and lines stay. The note keeps the time it was captured at."""
        async with scoped_session(self._maker, ctx) as session:
            meal = await self._meal(session, meal_id, lock=True)
            if meal is None:
                return None
            meal.eaten_at = eaten_at
            meal.tz_offset_minutes = tz_offset_minutes
            meal.meal_label = meal_label(eaten_at, tz_offset_minutes)
            meal.updated_at = datetime.now(UTC)
            return meal_out(meal)

    async def check_retext(self, ctx: SessionContext, meal_id: str) -> None:
        """Refuse before the note changes: `retext_meal` runs after it, in its own
        transaction, so refusing only there would leave the note retyped and the meal not."""
        async with scoped_session(self._maker, ctx) as session:
            meal = await self._meal(session, meal_id)
            if meal is not None and _stuck(meal):
                raise FoodConflict(RETEXT_STUCK)

    async def estimate_input(self, ctx: SessionContext, meal_id: str) -> EstimateInput | None:
        """None when the meal or its note is gone: a deleted meal is not estimated."""
        async with scoped_session(self._maker, ctx) as session:
            meal = await self._meal(session, meal_id)
            if meal is None:
                return None
            note = (
                await session.execute(select(Note).where(Note.id == meal.source_note_id))
            ).scalar_one_or_none()
            if note is None or note.deleted_at is not None:
                return None
            return EstimateInput(
                meal_id=str(meal.id),
                domain=meal.domain_code,
                note_text=meal.note_text,
                eaten_at=meal.eaten_at,
                tz_offset_minutes=meal.tz_offset_minutes,
                photos=await _meal_photos(session, meal),
                usuals=await _usuals_for(session, meal),
                run=meal.estimate_run,
            )

    async def apply_estimate(
        self,
        ctx: SessionContext,
        meal_id: str,
        drafts: Sequence[ItemDraft],
        model: str,
        counted: str | None | _Unset = _UNSET,
        analysis: str | None = None,
        run: int | None = None,
    ) -> MealOut | None:
        """Replace the meal's lines with the estimate's. A re-run replaces rather than
        appends, so retrying never doubles a plate. `counted`: see `_awaiting_estimate`."""
        async with scoped_session(self._maker, ctx) as session:
            meal = await self._awaiting_estimate(session, meal_id, counted, run)
            if meal is None:
                return None
            meal.items.clear()
            await session.flush()
            used: list[uuid.UUID] = []
            for position, d in enumerate(drafts):
                usual_id = uuid.UUID(d.usual_id) if d.usual_id else None
                if usual_id is not None:
                    used.append(usual_id)
                meal.items.append(
                    FoodItem(
                        position=position,
                        name=d.name,
                        grams=d.grams,
                        kcal=d.kcal,
                        protein_g=d.protein_g,
                        carbs_g=d.carbs_g,
                        fat_g=d.fat_g,
                        source=d.source,
                        usual_id=usual_id,
                        ref_source=d.ref_source,
                        ref_id=d.ref_id,
                        ref_name=d.ref_name,
                        domain_code=meal.domain_code,
                    )
                )
            if used:
                await session.execute(
                    update(FoodUsual)
                    .where(FoodUsual.id.in_(used))
                    .values(times_used=FoodUsual.times_used + 1)
                )
            meal.status = "ready"
            meal.model = model
            _forget_adjust(meal)
            # Fresh lines, as counted: a portion set on the old ones doesn't carry over.
            meal.portion = 1.0
            if analysis is not None:
                meal.analysis = _clean(analysis)
            if meal.after_photo_attachment_id is not None:
                # Fresh lines, as plated: the after photo is judged against them again.
                meal.leftovers_status = "estimating"
                meal.leftovers_note = None
            _retotal(meal)
            await session.flush()
            return meal_out(meal)

    async def check_after_photo(self, ctx: SessionContext, meal_id: str) -> MealOut | None:
        async with scoped_session(self._maker, ctx) as session:
            meal = await self._meal(session, meal_id)
            if meal is None:
                return None
            _after_refusal(meal)
            return meal_out(meal)

    async def set_after_photo(
        self,
        ctx: SessionContext,
        meal_id: str,
        *,
        sha256: str,
        filename: str,
        media_type: str,
        size_bytes: int,
        note: str | None = None,
    ) -> MealOut | None:
        """Hang a stored picture on the meal's note as its after photo and start the leftovers
        pass, unlinking the after photo it replaces. One transaction: a picture that is on the
        note but not yet (or no longer) the after photo would read as one of the meal's own,
        and a recount would count the leftovers as food. Refused until the meal has lines to
        judge, and outside the tracker's domain, where the narrowed job cannot see it."""
        async with scoped_session(self._maker, ctx) as session:
            meal = await self._meal(session, meal_id, lock=True)
            if meal is None:
                return None
            _after_refusal(meal)
            attachment = Attachment(
                note_id=meal.source_note_id,
                domain_code=meal.domain_code,
                sha256=sha256,
                filename=filename,
                media_type=media_type,
                size_bytes=size_bytes,
            )
            session.add(attachment)
            await session.flush()
            old = meal.after_photo_attachment_id
            meal.after_photo_attachment_id = attachment.id
            meal.after_note = note
            meal.leftovers_status = "estimating"
            meal.leftovers_note = None
            meal.updated_at = datetime.now(UTC)
            if old is not None:
                await session.execute(delete(Attachment).where(Attachment.id == old))
            await session.flush()
            await session.refresh(meal, ["more_photo_ids"])
            return meal_out(meal)

    async def clear_after_photo(self, ctx: SessionContext, meal_id: str) -> MealOut | None:
        """Drop the after photo, unlinked in the same transaction: every line back to what
        was served, counted whole. The content-addressed blob stays, as on any unlink."""
        async with scoped_session(self._maker, ctx) as session:
            meal = await self._meal(session, meal_id, lock=True)
            if meal is None:
                return None
            old = meal.after_photo_attachment_id
            _release(meal)
            if old is not None:
                await session.execute(delete(Attachment).where(Attachment.id == old))
            return meal_out(meal)

    async def _awaiting_leftovers(
        self,
        session: AsyncSession,
        meal_id: str,
        after_id: str | None = None,
        run: int | None = None,
    ) -> FoodMeal | None:
        """The meal, row-locked, while its leftovers pass is still wanted for this after photo
        and these lines: a replaced or removed photo, a recount since (`run`, the meal's
        `estimate_run`, which a retext bumps), or a duplicate job finds it otherwise and writes
        nothing."""
        meal = await self._meal(session, meal_id, lock=True)
        if meal is None or meal.leftovers_status != "estimating" or meal.status != "ready":
            return None
        if meal.after_photo_attachment_id is None:
            return None
        if after_id is not None and str(meal.after_photo_attachment_id) != after_id:
            return None
        if run is not None and meal.estimate_run != run:
            return None
        return meal

    async def leftovers_input(self, ctx: SessionContext, meal_id: str) -> LeftoversInput | None:
        """None when there is nothing to judge: the meal, its note or its after photo gone, the
        pass already done, or no lines."""
        async with scoped_session(self._maker, ctx) as session:
            meal = await self._awaiting_leftovers(session, meal_id)
            if meal is None or not meal.items:
                return None
            note = (
                await session.execute(select(Note).where(Note.id == meal.source_note_id))
            ).scalar_one_or_none()
            if note is None or note.deleted_at is not None:
                return None
            after_id = meal.after_photo_attachment_id
            assert after_id is not None  # `_awaiting_leftovers` holds it
            ids = [uuid.UUID(i) for i in _photo_ids(meal)][:MAX_MEAL_PHOTOS]
            found = (
                (
                    await session.execute(
                        select(Attachment).where(Attachment.id.in_([*ids, after_id]))
                    )
                )
                .scalars()
                .all()
            )
            by_id = {a.id: a for a in found}
            if after_id not in by_id:
                return None
            after = by_id[after_id]
            return LeftoversInput(
                meal_id=str(meal.id),
                note_text=meal.note_text,
                after_note=meal.after_note,
                before=[(by_id[i].sha256, by_id[i].media_type) for i in ids if i in by_id],
                after=(after.sha256, after.media_type),
                after_id=str(after_id),
                run=meal.estimate_run,
                lines=[
                    LeftoversLine(
                        item_id=str(i.id),
                        name=i.name,
                        grams=_served(i).grams,
                        kcal=_served(i).kcal,
                        now=(i.grams, i.kcal),
                    )
                    for i in meal.items
                ],
            )

    async def apply_leftovers(
        self,
        ctx: SessionContext,
        inp: LeftoversInput,
        shares: Mapping[str, float],
        note: str | None,
    ) -> MealOut | None:
        """Scale each line to what was eaten: `shares` is the part left, by item id. Always
        from the line as plated, so a second after photo never shrinks an already shrunk line,
        and a line it skipped counts whole. A line the owner fixed while the pass ran keeps
        their numbers, and one added since is counted whole."""
        async with scoped_session(self._maker, ctx) as session:
            meal = await self._awaiting_leftovers(session, inp.meal_id, inp.after_id, inp.run)
            if meal is None:
                return None
            read = {line.item_id: line.now for line in inp.lines}
            for item in meal.items:
                key = str(item.id)
                if read.get(key) != (item.grams, item.kcal):
                    continue
                left = shares.get(key, 0.0)
                served = _served(item)
                if left <= 0:
                    _unscale(item)
                    continue
                _set_line(item, eaten(served, left))
                item.served_grams, item.served_kcal = served.grams, served.kcal
                item.served_protein_g = served.protein_g
                item.served_carbs_g, item.served_fat_g = served.carbs_g, served.fat_g
                item.left_share = left
            meal.leftovers_status = "ready"
            meal.leftovers_note = note
            _reread_proposal(meal)
            _retotal(meal)
            return meal_out(meal)

    async def fail_leftovers(self, ctx: SessionContext, inp: LeftoversInput) -> None:
        async with scoped_session(self._maker, ctx) as session:
            meal = await self._awaiting_leftovers(session, inp.meal_id, inp.after_id, inp.run)
            if meal is not None:
                meal.leftovers_status = "failed"
                meal.updated_at = datetime.now(UTC)

    async def retry_leftovers(self, ctx: SessionContext, meal_id: str) -> MealOut | None:
        """Ask again after a failed pass, over the same after photo."""
        async with scoped_session(self._maker, ctx) as session:
            meal = await self._meal(session, meal_id, lock=True)
            if meal is None:
                return None
            if meal.domain_code != USUALS_DOMAIN:
                raise FoodConflict("only a meal in the food log can be worked out again")
            if meal.after_photo_attachment_id is None:
                raise FoodConflict("this meal has no after photo")
            if meal.leftovers_status == "ready":
                raise FoodConflict("what was left is already worked out")
            if meal.status != "ready":
                raise FoodConflict("the meal is still being counted")
            meal.leftovers_status = "estimating"
            meal.updated_at = datetime.now(UTC)
            return meal_out(meal)

    async def start_adjust(self, ctx: SessionContext, meal_id: str, text: str) -> MealOut | None:
        """The owner's correction of a counted meal in words: the adjust pass recounts its
        lines from it. A newer correction replaces one still running, whose answer is then
        dropped. The meal keeps its count, on the day if logged, until the new lines land."""
        async with scoped_session(self._maker, ctx) as session:
            meal = await self._meal(session, meal_id, lock=True)
            if meal is None:
                return None
            _adjust_refusal(meal)
            meal.adjust_text = text
            meal.adjust_status = "estimating"
            meal.adjust_note = None
            meal.adjust_proposal = None
            meal.updated_at = datetime.now(UTC)
            return meal_out(meal)

    async def _awaiting_adjust(
        self, session: AsyncSession, meal_id: str, text: str | None = None, run: int | None = None
    ) -> FoodMeal | None:
        """The meal, row-locked, while this correction's pass is still wanted: a newer
        correction (`text`), a recount since (`run`), or a duplicate job finds it otherwise."""
        meal = await self._meal(session, meal_id, lock=True)
        if meal is None or meal.adjust_status != "estimating" or meal.status != "ready":
            return None
        if text is not None and meal.adjust_text != text:
            return None
        if run is not None and meal.estimate_run != run:
            return None
        return meal

    async def adjust_input(self, ctx: SessionContext, meal_id: str) -> AdjustInput | None:
        async with scoped_session(self._maker, ctx) as session:
            meal = await self._awaiting_adjust(session, meal_id)
            if meal is None or not meal.items or not meal.adjust_text:
                return None
            if not await _note_alive(session, meal):
                return None
            return AdjustInput(
                meal_id=str(meal.id),
                text=meal.adjust_text,
                note_text=meal.note_text,
                eaten_at=meal.eaten_at,
                tz_offset_minutes=meal.tz_offset_minutes,
                photos=await _meal_photos(session, meal),
                lines=[
                    AdjustLine(
                        item_id=str(i.id),
                        name=i.name,
                        served=_served(i),
                        source=i.source,
                        now=(i.grams, i.kcal),
                    )
                    for i in meal.items
                ],
                usuals=await _usuals_for(session, meal),
                run=meal.estimate_run,
            )

    async def propose_adjust(
        self,
        ctx: SessionContext,
        inp: AdjustInput,
        drafts: Sequence[tuple[int | None, ItemDraft]],
        note: str | None,
    ) -> MealOut | None:
        """Keep what the correction would do for the owner to approve (F9c): the lines as the
        pass read them and the lines it handed back. Nothing on the meal changes; a newer
        correction or a recount since makes it stale, and this writes nothing."""
        async with scoped_session(self._maker, ctx) as session:
            meal = await self._awaiting_adjust(session, inp.meal_id, inp.text, inp.run)
            if meal is None:
                return None
            meal.adjust_proposal = _proposal_json(inp, drafts)
            meal.adjust_status = "proposed"
            meal.adjust_note = note
            meal.updated_at = datetime.now(UTC)
            return meal_out(meal)

    async def approve_adjust(self, ctx: SessionContext, meal_id: str) -> MealOut | None:
        """Apply the correction the owner approved. A line handed back unchanged keeps its own
        row, with the owner's fixes, its source and any leftovers on it; one the owner weighed
        keeps saying so while its weight stands. A line left out is gone. The owner's edits
        since the pass read the meal win over its answer, as in `apply_leftovers`. The meal's
        `estimate_run` moves on, so a leftovers pass over the old lines writes nothing, and one
        with an after photo is judged again against the new lines (the caller enqueues it)."""
        async with scoped_session(self._maker, ctx) as session:
            meal = await self._meal(session, meal_id, lock=True)
            if meal is None:
                return None
            if meal.adjust_status != "proposed" or meal.adjust_proposal is None:
                raise FoodConflict("there is no change waiting on this meal")
            _adjust_refusal(meal)
            try:
                inp, drafts = _proposal_read(meal)
            except (KeyError, TypeError, IndexError, ValueError):
                raise FoodConflict("this change can't be read; say it again") from None
            if meal.status != "ready" or meal.estimate_run != inp.run:
                raise FoodConflict("the meal was counted again since; say the change again")
            rows = [
                row if row is not None else _draft_item(meal, draft, 0, source)
                for row, draft, source, _ in _plan({str(i.id): i for i in meal.items}, inp, drafts)
            ]
            for position, row in enumerate(rows):
                row.position = position
            meal.items[:] = rows
            meal.estimate_run += 1
            meal.adjust_status = "ready"
            meal.adjust_proposal = None
            # The corrected lines are the meal's count now: a portion of the old ones is spent.
            meal.portion = 1.0
            if meal.after_photo_attachment_id is not None:
                meal.leftovers_status = "estimating"
                meal.leftovers_note = None
            _retotal(meal)
            await session.flush()
            return meal_out(meal)

    async def dismiss_adjust(self, ctx: SessionContext, meal_id: str) -> MealOut | None:
        """Drop a waiting, failed or running correction: the meal stays as it is, and a pass
        still running finds nothing to write to."""
        async with scoped_session(self._maker, ctx) as session:
            meal = await self._meal(session, meal_id, lock=True)
            if meal is None:
                return None
            if meal.adjust_status != "ready":
                _forget_adjust(meal)
                meal.updated_at = datetime.now(UTC)
            return meal_out(meal)

    async def fail_adjust(self, ctx: SessionContext, inp: AdjustInput) -> None:
        async with scoped_session(self._maker, ctx) as session:
            meal = await self._awaiting_adjust(session, inp.meal_id, inp.text, inp.run)
            if meal is not None:
                meal.adjust_status = "failed"
                meal.updated_at = datetime.now(UTC)

    async def scale_meal(self, ctx: SessionContext, meal_id: str, portion: float) -> MealOut | None:
        """Set the whole meal's portion (F9d): every line's grams, kcal and macros move by the
        same factor, so the ratio between its foods stays the estimate's, and the owner's own
        fixes scale with the rest. A line with leftovers scales what was served and keeps the
        share left, so an after photo still judges the plate as plated. Refused while a pass
        over the lines is running or a correction waits, whose answer is of the lines as read."""
        async with scoped_session(self._maker, ctx) as session:
            meal = await self._meal(session, meal_id, lock=True)
            if meal is None:
                return None
            if meal.status != "ready" or not meal.items:
                raise FoodConflict("the meal needs its count before its portion can change")
            if meal.leftovers_status == "estimating":
                raise FoodConflict("still working out what was left; try again in a moment")
            if meal.adjust_status in ("estimating", "proposed"):
                raise FoodConflict("a change to this meal is waiting; approve or dismiss it first")
            current = meal.portion or 1.0
            factor = portion / current
            if abs(factor - 1.0) < 1e-9:
                return meal_out(meal)
            # Each amount clamped on its own would break the line's ratio for good.
            if any(not fits_scaled(_served(i), factor) for i in meal.items):
                raise FoodConflict("a line would pass its limit at that portion")
            for item in meal.items:
                if item.left_share is None:
                    _set_line(item, scaled(_line(item), factor))
                    continue
                served = scaled(_served(item), factor)
                _set_line(item, eaten(served, item.left_share))
                item.served_grams, item.served_kcal = served.grams, served.kcal
                item.served_protein_g = served.protein_g
                item.served_carbs_g, item.served_fat_g = served.carbs_g, served.fat_g
            meal.portion = portion
            _retotal(meal)
            return meal_out(meal)

    async def _item(self, session: AsyncSession, item_id: str) -> FoodItem | None:
        iid = _uuid(item_id)
        if iid is None:
            return None
        return (
            await session.execute(select(FoodItem).where(FoodItem.id == iid))
        ).scalar_one_or_none()

    async def update_item(
        self,
        ctx: SessionContext,
        item_id: str,
        *,
        grams: float | None = None,
        name: str | None = None,
        kcal: float | None = None,
        remember: bool = False,
        proposed: Provenance | None = None,
    ) -> MealOut | None:
        """`proposed`: log_food's edit, allowed only on its own chat's unapproved meal, checked
        under the meal's lock in this transaction; the meal is then that run's proposal."""
        async with scoped_session(self._maker, ctx) as session:
            item = await self._item(session, item_id)
            if item is None:
                return None
            await self._reproposed(session, str(item.meal_id), proposed)
            if remember and item.domain_code != USUALS_DOMAIN:
                raise FoodConflict("only a food log meal's line can become a usual")
            if grams is not None:
                # A scaled line is regrammed at the plate's density: one judged all left has
                # no weight of its own to scale from.
                base = _served(item) if item.left_share is not None else _line(item)
                _set_line(item, regram(base, grams))
            if kcal is not None:
                item.kcal = kcal
            if (grams is not None or kcal is not None) and item.left_share is not None:
                # The owner's numbers are what they ate: the share left follows them, and what
                # was served stays, so a later after photo still judges the plate as plated.
                _refit_left(item)
            if name is not None:
                if name.strip().lower() != item.name.strip().lower():
                    # Another food now: the table row the estimate used no longer describes it.
                    item.ref_source = item.ref_id = item.ref_name = None
                item.name = name
            item.source = "owner"
            if remember:
                item.usual_id = await self._remember(session, item)
            meal = await self._meal(session, str(item.meal_id))
            assert meal is not None  # the item's own meal, same scope, same transaction
            _owners_lines(meal)
            _retotal(meal)
            return meal_out(meal)

    async def _remember(self, session: AsyncSession, item: FoodItem) -> uuid.UUID:
        return await self._remember_line(session, item.name, _line(item), item.domain_code)

    @staticmethod
    async def _remember_line(
        session: AsyncSession, name: str, line: Line, domain: str
    ) -> uuid.UUID:
        usual = await _usual_by_name(session, name, domain)
        if usual is None:
            usual = FoodUsual(name=name, times_used=0, domain_code=domain)
            session.add(usual)
        usual.grams, usual.kcal = line.grams, line.kcal
        usual.protein_g, usual.carbs_g, usual.fat_g = line.protein_g, line.carbs_g, line.fat_g
        usual.times_used = (usual.times_used or 0) + 1
        usual.updated_at = datetime.now(UTC)
        await session.flush()
        return usual.id

    async def repropose(self, ctx: SessionContext, meal_id: str, proposed: Provenance) -> None:
        """Make a waiting meal this run's proposal (a retype, a read-back): FoodConflict unless
        it is still this chat's and waiting. Never raises `proposed_by_owner`: a meal a turn
        without his words proposed stays tap-only however often it is read back."""
        async with scoped_session(self._maker, ctx) as session:
            meal = await self._meal(session, meal_id, lock=True)
            if meal is None:
                raise FoodConflict("only this chat's waiting meal can change here")
            _take_proposal(meal, proposed)

    async def _reproposed(
        self, session: AsyncSession, meal_id: str, proposed: Provenance | None
    ) -> None:
        if proposed is None:
            return
        meal = await self._meal(session, meal_id, lock=True)
        if meal is None:
            raise FoodConflict("only this chat's waiting meal can change here")
        _take_proposal(meal, proposed)

    async def delete_item(
        self, ctx: SessionContext, item_id: str, *, proposed: Provenance | None = None
    ) -> MealOut | None:
        async with scoped_session(self._maker, ctx) as session:
            item = await self._item(session, item_id)
            if item is None:
                return None
            await self._reproposed(session, str(item.meal_id), proposed)
            meal = await self._meal(session, str(item.meal_id))
            assert meal is not None
            meal.items.remove(item)
            await session.flush()
            _owners_lines(meal)
            _retotal(meal)
            return meal_out(meal)

    async def add_item(
        self,
        ctx: SessionContext,
        meal_id: str,
        *,
        name: str,
        grams: float | None = None,
        kcal: float | None = None,
        plain: bool = False,
        proposed: Provenance | None = None,
    ) -> MealOut | None:
        """`plain` adds the line as typed, with no usual looked up or counted: the review
        sheet's own placeholders ("Log as 0 kcal", "Add a line") are not the owner naming a
        food he eats."""
        async with scoped_session(self._maker, ctx) as session:
            meal = await self._meal(session, meal_id)
            if meal is None:
                return None
            await self._reproposed(session, meal_id, proposed)
            usual = None if plain else await _usual_by_name(session, name, meal.domain_code)
            if usual is None:
                line, source = Line(grams or 0.0, kcal or 0.0, 0.0, 0.0, 0.0), "owner"
            else:
                # A remembered food comes with the owner's own numbers, rescaled when
                # this serving's weight differs; a typed kcal makes the line theirs.
                name = usual.name
                line = _line(usual) if grams is None else regram(_line(usual), grams)
                source = "usual"
                if kcal is not None:
                    line, source = replace(line, kcal=kcal), "owner"
                usual.times_used += 1
            meal.items.append(
                FoodItem(
                    position=max((i.position for i in meal.items), default=-1) + 1,
                    name=name,
                    grams=line.grams,
                    kcal=line.kcal,
                    protein_g=line.protein_g,
                    carbs_g=line.carbs_g,
                    fat_g=line.fat_g,
                    source=source,
                    usual_id=usual.id if usual is not None else None,
                    domain_code=meal.domain_code,
                )
            )
            await session.flush()
            _owners_lines(meal)
            _retotal(meal)
            return meal_out(meal)

    async def list_usuals(self, ctx: SessionContext) -> list[UsualOut]:
        async with scoped_session(self._maker, ctx) as session:
            rows = (
                await session.execute(
                    select(FoodUsual).order_by(FoodUsual.times_used.desc(), FoodUsual.name)
                )
            ).scalars()
            return [usual_out(u) for u in rows]

    async def delete_usual(self, ctx: SessionContext, usual_id: str) -> bool:
        async with scoped_session(self._maker, ctx) as session:
            uid = _uuid(usual_id)
            row = None
            if uid is not None:
                row = (
                    await session.execute(select(FoodUsual).where(FoodUsual.id == uid))
                ).scalar_one_or_none()
            if row is None:
                return False
            await session.delete(row)
            return True

    async def weight_for_note(self, ctx: SessionContext, note_id: str) -> WeightOut | None:
        async with scoped_session(self._maker, ctx) as session:
            row = (
                await session.execute(
                    select(WeightEntry).where(WeightEntry.source_note_id == uuid.UUID(note_id))
                )
            ).scalar_one_or_none()
            return None if row is None else weight_out(row)

    async def create_weight(
        self,
        ctx: SessionContext,
        *,
        note_id: str,
        domain: str,
        measured_at: datetime,
        value: float,
        unit: str,
    ) -> tuple[WeightOut, bool]:
        """As `create_meal`: a racing twin's row comes back with False."""
        try:
            async with scoped_session(self._maker, ctx) as session:
                row = WeightEntry(
                    source_note_id=uuid.UUID(note_id),
                    measured_at=measured_at,
                    value=value,
                    unit=unit,
                    domain_code=domain,
                )
                session.add(row)
                await session.flush()
                return weight_out(row), True
        except IntegrityError as exc:
            if not _is_duplicate(exc, "weight_entries_source_note_id_key"):
                raise
        existing = await self.weight_for_note(ctx, note_id)
        assert existing is not None
        return existing, False

    async def get_weight(self, ctx: SessionContext, weight_id: str) -> WeightOut | None:
        wid = _uuid(weight_id)
        if wid is None:
            return None
        async with scoped_session(self._maker, ctx) as session:
            row = (
                await session.execute(select(WeightEntry).where(WeightEntry.id == wid))
            ).scalar_one_or_none()
            return None if row is None else weight_out(row)

    async def list_weights(self, ctx: SessionContext, *, since: datetime) -> list[WeightOut]:
        async with scoped_session(self._maker, ctx) as session:
            rows = (
                await session.execute(
                    select(WeightEntry)
                    .where(WeightEntry.measured_at >= since)
                    .order_by(WeightEntry.measured_at)
                )
            ).scalars()
            return [weight_out(r) for r in rows]

    async def meals_between(
        self,
        ctx: SessionContext,
        start: datetime,
        end: datetime,
        *,
        approved_only: bool = True,
    ) -> list[MealOut]:
        """Logged meals in the span. A meal still waiting for approval counts in no total,
        trend or agent read, so only the Log tab asks for those too."""
        query = select(FoodMeal).where(FoodMeal.eaten_at >= start, FoodMeal.eaten_at < end)
        if approved_only:
            query = query.where(FoodMeal.approved_at.is_not(None))
        async with scoped_session(self._maker, ctx) as session:
            rows = (
                await session.execute(query.order_by(FoodMeal.eaten_at, FoodMeal.created_at))
            ).scalars()
            return [meal_out(m, analysis=False) for m in rows]

    async def weights_between(
        self, ctx: SessionContext, start: datetime, end: datetime
    ) -> list[WeightOut]:
        async with scoped_session(self._maker, ctx) as session:
            rows = (
                await session.execute(
                    select(WeightEntry)
                    .where(WeightEntry.measured_at >= start, WeightEntry.measured_at < end)
                    .order_by(WeightEntry.measured_at)
                )
            ).scalars()
            return [weight_out(r) for r in rows]

    async def save_burned(
        self,
        ctx: SessionContext,
        days: Sequence[tuple[date, float]],
        *,
        window: tuple[date, date] | None = None,
    ) -> int:
        """Upsert each day's total. A later sync of the same day replaces it: today's is a
        running total, and a past day's moves when the watch syncs late. With `window`, a
        stored day inside it that was not sent is gone from the phone too, and is deleted in
        the same transaction."""
        latest: dict[date, float] = {}
        for day, kcal in days:
            latest[day] = round(kcal, 1)
        if window is not None:
            async with scoped_session(self._maker, ctx) as session:
                await self._drop_unsent(session, window, set(latest))
                if latest:
                    await session.execute(self._upsert(latest))
            return len(latest)
        if not latest:
            return 0
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(self._upsert(latest))
        return len(latest)

    @staticmethod
    async def _drop_unsent(
        session: AsyncSession, window: tuple[date, date], sent: set[date]
    ) -> None:
        first, last = window
        stmt = delete(EnergyBurned).where(
            EnergyBurned.domain_code == BURNED_DOMAIN,
            EnergyBurned.day >= first,
            EnergyBurned.day <= last,
        )
        if sent:
            stmt = stmt.where(EnergyBurned.day.not_in(sent))
        await session.execute(stmt)

    @staticmethod
    def _upsert(latest: dict[date, float]) -> Insert:
        rows = [
            {"day": d, "kcal": k, "source": BURNED_SOURCE, "domain_code": BURNED_DOMAIN}
            for d, k in sorted(latest.items())
        ]
        stmt = pg_insert(EnergyBurned).values(rows)
        stmt = stmt.on_conflict_do_update(
            index_elements=[EnergyBurned.domain_code, EnergyBurned.day],
            set_={
                "kcal": stmt.excluded.kcal,
                "source": stmt.excluded.source,
                "updated_at": func.now(),
            },
        )
        return stmt

    async def burned_between(
        self, ctx: SessionContext, first: date, last: date
    ) -> dict[date, float]:
        async with scoped_session(self._maker, ctx) as session:
            rows = (
                await session.execute(
                    select(EnergyBurned.day, EnergyBurned.kcal).where(
                        EnergyBurned.domain_code == BURNED_DOMAIN,
                        EnergyBurned.day >= first,
                        EnergyBurned.day <= last,
                    )
                )
            ).all()
        return {day: float(kcal) for day, kcal in rows}

    async def clear_burned(self, ctx: SessionContext) -> int:
        async with scoped_session(self._maker, ctx) as session:
            result = await session.execute(delete(EnergyBurned))
            return int(result.rowcount or 0)  # type: ignore[attr-defined]

    async def save_sleep(
        self,
        ctx: SessionContext,
        sessions: Sequence[SessionIn],
        *,
        window: tuple[date, date] | None = None,
    ) -> int:
        """Upsert each session by Health Connect's record id (a session the watch rewrote
        replaces its row). With `window`, a stored session whose night is inside it and was
        not sent is gone from the phone too, and is deleted in the same transaction."""
        latest = {s.hc_id: s for s in sessions}
        async with scoped_session(self._maker, ctx) as session:
            if window is not None:
                first, last = window
                stmt = delete(SleepSession).where(
                    SleepSession.domain_code == FOOD_DOMAIN,
                    SleepSession.night >= first,
                    SleepSession.night <= last,
                )
                if latest:
                    stmt = stmt.where(SleepSession.hc_id.not_in(list(latest)))
                await session.execute(stmt)
            if latest:
                rows = []
                for s in latest.values():
                    m = stage_minutes(s.start_at, s.end_at, s.stages)
                    rows.append(
                        {
                            "hc_id": s.hc_id,
                            "night": s.night,
                            "start_at": s.start_at,
                            "end_at": s.end_at,
                            "asleep_min": m.asleep,
                            "awake_min": m.awake,
                            "light_min": m.light,
                            "deep_min": m.deep,
                            "rem_min": m.rem,
                            "stages": stage_json(s.stages),
                            "source": s.source or BURNED_SOURCE,
                            "domain_code": FOOD_DOMAIN,
                        }
                    )
                stmt = pg_insert(SleepSession).values(rows)
                stmt = stmt.on_conflict_do_update(
                    index_elements=[SleepSession.domain_code, SleepSession.hc_id],
                    set_={
                        **{
                            c: stmt.excluded[c]
                            for c in (
                                "night",
                                "start_at",
                                "end_at",
                                "asleep_min",
                                "awake_min",
                                "light_min",
                                "deep_min",
                                "rem_min",
                                "stages",
                                "source",
                            )
                        },
                        "updated_at": func.now(),
                    },
                )
                await session.execute(stmt)
        return len(latest)

    async def nights_between(
        self, ctx: SessionContext, first: date, last: date
    ) -> dict[date, NightOut]:
        async with scoped_session(self._maker, ctx) as session:
            rows = (
                await session.execute(
                    select(SleepSession)
                    .where(
                        SleepSession.domain_code == FOOD_DOMAIN,
                        SleepSession.night >= first,
                        SleepSession.night <= last,
                    )
                    .order_by(SleepSession.night, SleepSession.start_at)
                )
            ).scalars()
            by: dict[date, list[SessionRow]] = {}
            for r in rows:
                by.setdefault(r.night, []).append(
                    SessionRow(
                        night=r.night,
                        start_at=r.start_at,
                        end_at=r.end_at,
                        asleep_min=r.asleep_min,
                        awake_min=r.awake_min,
                        light_min=r.light_min,
                        deep_min=r.deep_min,
                        rem_min=r.rem_min,
                        stages=stages_from_json(r.stages),
                        source=r.source,
                    )
                )
        return {night: night_of(group) for night, group in by.items()}

    async def clear_sleep(self, ctx: SessionContext) -> int:
        async with scoped_session(self._maker, ctx) as session:
            result = await session.execute(delete(SleepSession))
            return int(result.rowcount or 0)  # type: ignore[attr-defined]

    async def save_heart(
        self,
        ctx: SessionContext,
        days: Sequence[HeartDayOut],
        *,
        window: tuple[date, date] | None = None,
        samples: Mapping[date, list[tuple[int, int]]] | None = None,
    ) -> int:
        """Upsert each day's figures, as `save_burned` does: a day replaces what was there,
        and with `window` a stored day inside it that was not sent is deleted. A day's
        `samples` replace its stored slices; a day sent without any keeps the ones it had, as a
        backfill chunk (which reads none) must not wipe the recent nights' lines."""
        sent = samples or {}
        latest = {d.date: d for d in days}
        async with scoped_session(self._maker, ctx) as session:
            if window is not None:
                first, last = window
                stmt = delete(HeartDaily).where(
                    HeartDaily.domain_code == FOOD_DOMAIN,
                    HeartDaily.day >= first,
                    HeartDaily.day <= last,
                )
                if latest:
                    stmt = stmt.where(HeartDaily.day.not_in(list(latest)))
                await session.execute(stmt)
            if latest:
                stmt = pg_insert(HeartDaily).values(
                    [
                        {
                            "day": d.date,
                            "resting_bpm": d.resting_bpm,
                            "min_bpm": d.min_bpm,
                            "avg_bpm": d.avg_bpm,
                            "max_bpm": d.max_bpm,
                            # SQL NULL, not JSON null, so the COALESCE keeps the stored slices.
                            "samples": (
                                [list(p) for p in sent[d.date]] if d.date in sent else null()
                            ),
                            "source": BURNED_SOURCE,
                            "domain_code": FOOD_DOMAIN,
                        }
                        for d in sorted(latest.values(), key=lambda d: d.date)
                    ]
                )
                stmt = stmt.on_conflict_do_update(
                    index_elements=[HeartDaily.domain_code, HeartDaily.day],
                    set_={
                        **{
                            c: stmt.excluded[c]
                            for c in ("resting_bpm", "min_bpm", "avg_bpm", "max_bpm")
                        },
                        "samples": func.coalesce(stmt.excluded.samples, HeartDaily.samples),
                        "updated_at": func.now(),
                    },
                )
                await session.execute(stmt)
        return len(latest)

    async def heart_between(
        self, ctx: SessionContext, first: date, last: date
    ) -> dict[date, HeartDayOut]:
        async with scoped_session(self._maker, ctx) as session:
            rows = (
                await session.execute(
                    select(HeartDaily)
                    # The day's samples (up to 1,440 pairs) are the night sheet's alone.
                    .options(defer(HeartDaily.samples))
                    .where(
                        HeartDaily.domain_code == FOOD_DOMAIN,
                        HeartDaily.day >= first,
                        HeartDaily.day <= last,
                    )
                )
            ).scalars()
            return {
                r.day: HeartDayOut(
                    date=r.day,
                    resting_bpm=r.resting_bpm,
                    min_bpm=r.min_bpm,
                    avg_bpm=r.avg_bpm,
                    max_bpm=r.max_bpm,
                )
                for r in rows
            }

    async def heart_samples(
        self, ctx: SessionContext, start: datetime, end: datetime
    ) -> list[HeartSampleOut]:
        """The stored slices from `start` to `end`, in time order. A night spans two local
        days, so both days' rows (and one either side, for a zone far from UTC) are read."""
        first, last = start.date() - timedelta(days=1), end.date() + timedelta(days=1)
        lo, hi = start.timestamp(), end.timestamp()
        async with scoped_session(self._maker, ctx) as session:
            rows = (
                await session.execute(
                    select(HeartDaily.samples).where(
                        HeartDaily.domain_code == FOOD_DOMAIN,
                        HeartDaily.day >= first,
                        HeartDaily.day <= last,
                        HeartDaily.samples.is_not(None),
                    )
                )
            ).scalars()
            pairs = {int(at): int(bpm) for row in rows for at, bpm in row or [] if lo <= at <= hi}
        return [
            HeartSampleOut(at=datetime.fromtimestamp(at, UTC), bpm=bpm)
            for at, bpm in sorted(pairs.items())
        ]

    async def heart_line(
        self, ctx: SessionContext, day: date, tz_offset_minutes: int, end_tz_offset_minutes: int
    ) -> HeartLineOut:
        """`day`'s figures and its slices from local midnight to the next, on the client's
        clock: the offset at each midnight, which differ on a DST day of 23 or 25 hours."""
        start = day_start(day, tz_offset_minutes)
        end = day_start(day + timedelta(days=1), end_tz_offset_minutes)
        figures = (await self.heart_between(ctx, day, day)).get(day)
        samples = await self.heart_samples(ctx, start, end - timedelta(seconds=1))
        if figures is None:
            return HeartLineOut(date=day, samples=samples)
        return HeartLineOut(**figures.model_dump(), samples=samples)

    async def clear_heart(self, ctx: SessionContext) -> int:
        async with scoped_session(self._maker, ctx) as session:
            result = await session.execute(delete(HeartDaily))
            return int(result.rowcount or 0)  # type: ignore[attr-defined]

    async def trends(
        self, ctx: SessionContext, last: date, days: int, tz_offset_minutes: int
    ) -> TrendsOut:
        """The `days` local days ending `last`. Weigh-ins are read from six days earlier
        so the first days' averages have whole windows; only the span's own are listed."""
        first = last - timedelta(days=days - 1)
        start = day_start(first, tz_offset_minutes)
        end = day_start(last + timedelta(days=1), tz_offset_minutes)
        meals = await self.meals_between(ctx, start, end)
        weights = await self.weights_between(ctx, start - timedelta(days=AVERAGE_DAYS - 1), end)
        burned = await self.burned_between(ctx, first, last)
        nights = await self.nights_between(ctx, first, last)
        heart = await self.heart_between(ctx, first, last)
        unit, converted = in_one_unit(weights)
        listed = [w for w in converted if w.measured_at >= start]
        return TrendsOut(
            days=daily_totals(
                meals,
                first,
                last,
                tz_offset_minutes,
                burned,
                asleep={d: n.asleep_min for d, n in nights.items()},
                resting={d: h.resting_bpm for d, h in heart.items() if h.resting_bpm is not None},
                stages={
                    d: StageMinutes(
                        deep_min=n.deep_min,
                        light_min=n.light_min,
                        rem_min=n.rem_min,
                        awake_min=n.awake_min,
                    )
                    for d, n in nights.items()
                },
            ),
            weights=listed,
            # Weigh-ins only from before the span would draw an average line with no points
            # under it; the read_weight tool shows none then, and the chart matches.
            weight_avg7=(
                rolling_average(converted, first, last, tz_offset_minutes) if listed else []
            ),
            unit=unit,  # type: ignore[arg-type]  # a stored unit, CHECK-constrained
        )

    async def day(
        self,
        ctx: SessionContext,
        day: date,
        tz_offset_minutes: int,
        *,
        now: datetime | None = None,
    ) -> DayOut:
        """Today, as the owner's clock draws it: every window is whole local days. `now` sets
        the hour "usual by now" compares at (tests pin it)."""
        offset = timedelta(minutes=tz_offset_minutes)
        start = datetime(day.year, day.month, day.day, tzinfo=UTC) - offset
        end = start + timedelta(days=1)
        async with scoped_session(self._maker, ctx) as session:
            meals = (
                await session.execute(
                    select(FoodMeal)
                    .where(FoodMeal.eaten_at >= start, FoodMeal.eaten_at < end)
                    .order_by(FoodMeal.eaten_at, FoodMeal.created_at)
                )
            ).scalars()
            every = [meal_out(m, analysis=False) for m in meals]
            meal_views = [m for m in every if m.approved_at is not None]
            waiting = [m for m in every if m.approved_at is None]
            history = (
                await session.execute(
                    # An unestimated meal's calories are unknown, not zero, so it must
                    # not drag the average down; an unapproved one is not logged at all.
                    select(FoodMeal.eaten_at, FoodMeal.kcal).where(
                        FoodMeal.eaten_at >= start - timedelta(days=28),
                        FoodMeal.eaten_at < start,
                        FoodMeal.status == "ready",
                        FoodMeal.approved_at.is_not(None),
                    )
                )
            ).all()
            week = list(
                (
                    await session.execute(
                        select(WeightEntry)
                        .where(
                            WeightEntry.measured_at >= start - timedelta(days=6),
                            WeightEntry.measured_at < end,
                        )
                        .order_by(WeightEntry.measured_at)
                    )
                ).scalars()
            )
            last = (
                await session.execute(
                    select(WeightEntry).order_by(WeightEntry.measured_at.desc()).limit(1)
                )
            ).scalar_one_or_none()
            # The row's weigh-in on a day without one: never a later one, which a past day
            # couldn't have shown.
            latest = (
                await session.execute(
                    select(WeightEntry)
                    .where(WeightEntry.measured_at < end)
                    .order_by(WeightEntry.measured_at.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            burned = (
                await session.execute(
                    # Only ever written in the tracker's domain; one day is one row there.
                    select(EnergyBurned.kcal).where(
                        EnergyBurned.domain_code == BURNED_DOMAIN, EnergyBurned.day == day
                    )
                )
            ).scalar_one_or_none()
            first, last_day = typical.window(day)
            burned_week = {
                d: float(k)
                for d, k in (
                    await session.execute(
                        select(EnergyBurned.day, EnergyBurned.kcal).where(
                            EnergyBurned.domain_code == BURNED_DOMAIN,
                            EnergyBurned.day >= first,
                            EnergyBurned.day <= last_day,
                        )
                    )
                ).all()
            }
        sums = totals(Line(0.0, m.kcal, m.protein_g, m.carbs_g, m.fat_g) for m in meal_views)
        by_day: dict[date, float] = {}
        for eaten_at, kcal in history:
            local_day = (eaten_at + offset).date()
            by_day[local_day] = by_day.get(local_day, 0.0) + kcal
        today = [w for w in week if w.measured_at >= start]
        avg7 = None
        if week:
            # Mixed units average in the newest entry's unit, the one Today shows.
            unit = week[-1].unit
            avg7 = round(sum(to_unit(float(w.value), w.unit, unit) for w in week) / len(week), 1)
        nights = await self.nights_between(ctx, first, day)
        hearts = await self.heart_between(ctx, first, day)
        night = nights.get(day)
        heart = hearts.get(day)
        cutoff = typical.cutoff_minute(day, now or datetime.now(UTC), tz_offset_minutes)
        overnight = (
            await self.heart_samples(ctx, night.start_at, night.end_at) if night is not None else []
        )
        return DayOut(
            date=day,
            meals=meal_views,
            totals=TotalsOut(
                kcal=sums.kcal, protein_g=sums.protein_g, carbs_g=sums.carbs_g, fat_g=sums.fat_g
            ),
            weight=weight_out(today[-1]) if today else None,
            weight_avg7=avg7,
            kcal_avg28=round(sum(by_day.values()) / len(by_day), 1) if by_day else None,
            last_weight=weight_out(last) if last is not None else None,
            weight_latest=weight_out(latest) if latest is not None else None,
            burned_kcal=float(burned) if burned is not None else None,
            needs_review=waiting,
            sleep=night,
            resting_bpm=heart.resting_bpm if heart is not None else None,
            heart_samples=overnight,
            typical_eaten=typical.typical_eaten(
                ((t, k) for t, k in history), day, tz_offset_minutes, cutoff
            ),
            typical_burned=typical.typical_burned(burned_week, day, cutoff),
            typical_at=f"{cutoff // 60:02d}:{cutoff % 60:02d}" if cutoff is not None else None,
            asleep_avg7=typical.mean(n.asleep_min for d, n in nights.items() if d < day),
            resting_avg7=typical.mean(h.resting_bpm for d, h in hearts.items() if d < day),
        )

    async def approve_meal(
        self, ctx: SessionContext, meal_id: str
    ) -> tuple[MealOut, bool, str] | None:
        """Log a meal the owner approved: it starts counting, and its held note is released
        to ingest. True when this call approved it (the caller announces the note then);
        False when it already was, so a second tap announces nothing. The last field is the
        note's own domain, which the announcement carries."""
        async with scoped_session(self._maker, ctx) as session:
            meal = await self._meal(session, meal_id, lock=True)
            if meal is None:
                return None
            note_domain = (
                await session.execute(
                    select(Note.domain_code).where(Note.id == meal.source_note_id)
                )
            ).scalar_one()
            if meal.approved_at is not None:
                return meal_out(meal), False, note_domain
            if meal.status == "estimating":
                raise FoodConflict("still counting this meal")
            if not meal.items:
                # Approved meals must count something; a deliberate 0 kcal is one 0 kcal line.
                raise FoodConflict("add a line before logging this meal")
            # A failed estimate the owner filled in by hand is his count now.
            meal.status = "ready"
            now = datetime.now(UTC)
            meal.approved_at = now
            meal.updated_at = now
            # A favorite Jerv proposed counts as used once it is logged, as a tap's does.
            if meal.favourite_id is not None:
                fav = await self._favourite(session, str(meal.favourite_id), lock=True)
                if fav is not None:
                    fav.times_used += 1
                    fav.last_used_at = now
            await session.execute(
                update(Note)
                .where(Note.id == meal.source_note_id, Note.ingest_state == INGEST_HELD)
                .values(ingest_state="pending")
            )
            await session.flush()
            return meal_out(meal), True, note_domain

    async def provenance(self, ctx: SessionContext, meal_id: str) -> Provenance | None:
        """Which chat and run proposed this meal (F6), or None for one the PWA made or a meal
        this session cannot see."""
        async with scoped_session(self._maker, ctx) as session:
            meal = await self._meal(session, meal_id)
            if meal is None or meal.proposed_session_id is None or meal.proposed_turn_id is None:
                return None
            return Provenance(
                str(meal.proposed_session_id),
                str(meal.proposed_turn_id),
                bool(meal.proposed_by_owner),
            )

    async def proposals_in_run(self, ctx: SessionContext, session_id: str, run_id: str) -> int:
        """How many meals this chat's run has proposed or changed (log_food's per-turn cap)."""
        async with scoped_session(self._maker, ctx) as session:
            return (
                await session.execute(
                    select(func.count())
                    .select_from(FoodMeal)
                    .where(
                        FoodMeal.proposed_session_id == uuid.UUID(session_id),
                        FoodMeal.proposed_turn_id == uuid.UUID(run_id),
                    )
                )
            ).scalar_one()

    async def favourite_by_name(self, ctx: SessionContext, name: str) -> FavouriteOut | None:
        """The favorite with this name, case-blind, as its unique key holds it."""
        wanted = name.strip().casefold()
        for fav in await self.list_favourites(ctx):
            if fav.name.casefold() == wanted:
                return fav
        return None

    async def list_favourites(self, ctx: SessionContext) -> list[FavouriteOut]:
        async with scoped_session(self._maker, ctx) as session:
            rows = (
                await session.execute(
                    select(FoodFavourite).order_by(
                        FoodFavourite.times_used.desc(),
                        FoodFavourite.last_used_at.desc().nulls_last(),
                        FoodFavourite.name,
                    )
                )
            ).scalars()
            return [favourite_out(f) for f in rows]

    async def _favourite(
        self, session: AsyncSession, favourite_id: str, *, lock: bool = False
    ) -> FoodFavourite | None:
        fid = _uuid(favourite_id)
        if fid is None:
            return None
        query = select(FoodFavourite).where(FoodFavourite.id == fid)
        if lock:
            query = query.with_for_update()
        return (await session.execute(query)).scalar_one_or_none()

    async def create_favourite(
        self, ctx: SessionContext, *, meal_id: str, name: str
    ) -> FavouriteOut | None:
        """Save a logged meal's current lines under a name. A line with no usual yet is also
        remembered as one, so a later photo of the same food is counted the same way. The meal
        itself is left as it is: the phone matches it to the favorite by its lines."""
        try:
            async with scoped_session(self._maker, ctx) as session:
                # Locked, so its lines can't change under the copy.
                meal = await self._meal(session, meal_id, lock=True)
                if meal is None:
                    return None
                if meal.approved_at is None:
                    raise FoodConflict("log this meal before making it a favorite")
                if not meal.items:
                    raise FoodConflict("this meal has nothing to save")
                count = (
                    await session.execute(select(func.count()).select_from(FoodFavourite))
                ).scalar_one()
                if count >= MAX_FAVOURITES:
                    raise FoodConflict(
                        f"there are {MAX_FAVOURITES} favorites already; delete one first"
                    )
                fav = FoodFavourite(name=name, times_used=0, domain_code=meal.domain_code)
                session.add(fav)
                for position, item in enumerate(meal.items):
                    fav.items.append(
                        FoodFavouriteItem(
                            position=position,
                            name=item.name,
                            grams=item.grams,
                            kcal=item.kcal,
                            protein_g=item.protein_g,
                            carbs_g=item.carbs_g,
                            fat_g=item.fat_g,
                            domain_code=meal.domain_code,
                        )
                    )
                await session.flush()
                if meal.domain_code == USUALS_DOMAIN:
                    # Only a food with no usual yet is remembered: saving a favorite is
                    # not a use of each line, and an existing usual holds the owner's own
                    # numbers, which this meal's portion must not overwrite.
                    for item in meal.items:
                        if await _usual_by_name(session, item.name, meal.domain_code) is None:
                            item.usual_id = await self._remember(session, item)
                await session.refresh(fav, ["items"])
                return favourite_out(fav)
        except IntegrityError as exc:
            if not _is_duplicate(exc, "food_favourites_name_idx"):
                raise
            raise FoodConflict("a favorite already has that name") from None

    async def rename_favourite(
        self, ctx: SessionContext, favourite_id: str, name: str
    ) -> FavouriteOut | None:
        try:
            async with scoped_session(self._maker, ctx) as session:
                fav = await self._favourite(session, favourite_id)
                if fav is None:
                    return None
                fav.name = name
                await session.flush()
                return favourite_out(fav)
        except IntegrityError as exc:
            if not _is_duplicate(exc, "food_favourites_name_idx"):
                raise
            raise FoodConflict("a favorite already has that name") from None

    async def delete_favourite(self, ctx: SessionContext, favourite_id: str) -> bool:
        async with scoped_session(self._maker, ctx) as session:
            fav = await self._favourite(session, favourite_id)
            if fav is None:
                return False
            await session.delete(fav)
            return True

    async def favourite_note(
        self, ctx: SessionContext, favourite_id: str
    ) -> tuple[str, str] | None:
        """The body a logged favorite's note carries and the domain it is made in (the
        favorite's, which its meal takes too); None when there is no such favorite."""
        async with scoped_session(self._maker, ctx) as session:
            fav = await self._favourite(session, favourite_id)
            if fav is None:
                return None
            return favourite_body(fav.name, fav.items), fav.domain_code

    async def log_favourite(
        self,
        ctx: SessionContext,
        favourite_id: str,
        *,
        note_id: str,
        eaten_at: datetime,
        tz_offset_minutes: int,
        approve: bool = True,
        proposed: Provenance | None = None,
    ) -> tuple[MealOut, bool] | None:
        """A meal made from the favorite's lines, logged at once: its count was approved
        when the favorite was saved. As `create_meal`, a racing twin's meal comes back with
        False; None when the favorite is gone. With `approve` False (Jerv's log_food, when
        the favorite's name was not the owner's own words) the meal waits for his approval
        on a held note, and counts as a use only once logged."""
        existing = await self.meal_for_note(ctx, note_id)
        if existing is not None:
            return existing, False
        try:
            async with scoped_session(self._maker, ctx) as session:
                fav = await self._favourite(session, favourite_id, lock=True)
                if fav is None:
                    return None
                alive = (
                    await session.execute(
                        select(Note.id)
                        .where(Note.id == uuid.UUID(note_id), Note.deleted_at.is_(None))
                        .with_for_update()
                    )
                ).first()
                if alive is None:
                    raise FoodConflict("this capture was deleted")
                meal = FoodMeal(
                    source_note_id=uuid.UUID(note_id),
                    photo_attachment_id=None,
                    eaten_at=eaten_at,
                    tz_offset_minutes=tz_offset_minutes,
                    meal_label=meal_label(eaten_at, tz_offset_minutes),
                    note_text=None,
                    status="ready",
                    approved_at=datetime.now(UTC) if approve else None,
                    domain_code=fav.domain_code,
                    favourite_id=fav.id,
                    **_proposed(proposed),
                )
                for position, i in enumerate(fav.items):
                    meal.items.append(
                        FoodItem(
                            position=position,
                            name=i.name,
                            grams=i.grams,
                            kcal=i.kcal,
                            protein_g=i.protein_g,
                            carbs_g=i.carbs_g,
                            fat_g=i.fat_g,
                            source="owner",
                            domain_code=fav.domain_code,
                        )
                    )
                _retotal(meal)
                session.add(meal)
                # The count moves with the insert, in its transaction: a twin that loses the
                # row race rolls back and counts nothing.
                if approve:
                    fav.times_used += 1
                    fav.last_used_at = datetime.now(UTC)
                await session.flush()
                await session.refresh(meal, ["items"])
                return meal_out(meal), True
        except IntegrityError as exc:
            if not _is_duplicate(exc, "food_meals_source_note_id_key"):
                raise
        twin = await self.meal_for_note(ctx, note_id)
        if twin is None:
            raise FoodConflict("this capture was deleted")
        return twin, False

    async def update_weight(
        self,
        ctx: SessionContext,
        weight_id: str,
        *,
        value: float | None = None,
        unit: str | None = None,
        measured_at: datetime | None = None,
    ) -> WeightOut | None:
        """Fix a weigh-in: the row and its note's text change in one transaction, so the
        note (the source) and the tracker never disagree. The caller re-ingests the note."""
        wid = _uuid(weight_id)
        if wid is None:
            return None
        async with scoped_session(self._maker, ctx) as session:
            row = (
                await session.execute(
                    select(WeightEntry).where(WeightEntry.id == wid).with_for_update()
                )
            ).scalar_one_or_none()
            if row is None:
                return None
            note = (
                await session.execute(
                    select(Note)
                    .where(Note.id == row.source_note_id, Note.deleted_at.is_(None))
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if note is None:
                return None
            if note.clarifications:
                # Its text is more than the reading now; rewriting it would drop his answers.
                raise FoodConflict("this weigh-in's note has answers on it; edit the note")
            if value is not None:
                row.value = value
            if unit is not None:
                row.unit = unit
            if measured_at is not None:
                row.measured_at = measured_at
            note.body = weight_body(float(row.value), row.unit)
            note.updated_at = datetime.now(UTC)
            if note.ingest_state != INGEST_HELD:
                note.ingest_state = "pending"
            await session.flush()
            return weight_out(row)

    async def log(
        self,
        ctx: SessionContext,
        *,
        before: date,
        days: int,
        tz_offset_minutes: int,
        kinds: frozenset[str],
    ) -> LogOut:
        """The `days` local days before `before`, newest first, each with every meal
        (approved or waiting), weigh-in, night and the watch's burned and resting figures.
        Days with nothing of the asked kinds are left out."""
        first = before - timedelta(days=days)
        start = day_start(first, tz_offset_minutes)
        end = day_start(before, tz_offset_minutes)
        meals = await self.meals_between(ctx, start, end, approved_only=False)
        if "meal" not in kinds:
            meals = [m for m in meals if "review" in kinds and m.approved_at is None]
        elif "review" not in kinds:
            meals = [m for m in meals if m.approved_at is not None]
        weights = await self.weights_between(ctx, start, end) if "weight" in kinds else []
        burned = await self.burned_between(ctx, first, before - timedelta(days=1))
        heart = await self.heart_between(ctx, first, before - timedelta(days=1))
        nights = (
            await self.nights_between(ctx, first, before - timedelta(days=1))
            if "sleep" in kinds
            else {}
        )
        by_day: dict[date, LogDayOut] = {}

        def bucket(d: date) -> LogDayOut:
            if d not in by_day:
                h = heart.get(d)
                by_day[d] = LogDayOut(
                    date=d,
                    meals=[],
                    weights=[],
                    burned_kcal=burned.get(d),
                    resting_bpm=h.resting_bpm if h is not None else None,
                )
            return by_day[d]

        for m in meals:
            bucket(local_day(m.eaten_at, tz_offset_minutes)).meals.append(m)
        for w in weights:
            bucket(local_day(w.measured_at, tz_offset_minutes)).weights.append(w)
        for d, n in nights.items():
            bucket(d).sleep = n
        # The next page is found under the same filter, or Weight would page back through
        # weeks that hold only meals.
        older = older_w = None
        older_night: date | None = None
        async with scoped_session(self._maker, ctx) as session:
            if "meal" in kinds or "review" in kinds:
                query = select(func.max(FoodMeal.eaten_at)).where(FoodMeal.eaten_at < start)
                if "review" not in kinds:
                    query = query.where(FoodMeal.approved_at.is_not(None))
                elif "meal" not in kinds:
                    query = query.where(FoodMeal.approved_at.is_(None))
                older = (await session.execute(query)).scalar_one_or_none()
            if "weight" in kinds:
                older_w = (
                    await session.execute(
                        select(func.max(WeightEntry.measured_at)).where(
                            WeightEntry.measured_at < start
                        )
                    )
                ).scalar_one_or_none()
            if "sleep" in kinds:
                older_night = (
                    await session.execute(
                        select(func.max(SleepSession.night)).where(SleepSession.night < first)
                    )
                ).scalar_one_or_none()
        older_days = [local_day(t, tz_offset_minutes) for t in (older, older_w) if t is not None]
        if older_night is not None:
            older_days.append(older_night)
        newest_older = max(older_days, default=None)
        return LogOut(
            days=[by_day[d] for d in sorted(by_day, reverse=True)],
            # The day after the newest older entry, so the next page starts on it.
            next_before=newest_older + timedelta(days=1) if newest_older is not None else None,
        )
