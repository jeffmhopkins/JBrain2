"""The tracker's rows, read and written on RLS-scoped sessions only: whether a caller
sees a meal is Postgres's decision (the health firewall, migration 0390), never this
module's."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import Insert
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.db.session import SessionContext, scoped_session
from jbrain.food.logic import (
    ItemDraft,
    Line,
    UsualRef,
    meal_label,
    regram,
    to_unit,
    totals,
)
from jbrain.food.trends import (
    AVERAGE_DAYS,
    daily_totals,
    day_start,
    in_one_unit,
    rolling_average,
)
from jbrain.food.views import (
    DayOut,
    ItemOut,
    MealOut,
    TotalsOut,
    TrendsOut,
    UsualOut,
    WeightOut,
)
from jbrain.models.food import EnergyBurned, FoodItem, FoodMeal, FoodUsual, WeightEntry
from jbrain.models.notes import Attachment, Note

# Calories burned are the watch's health data, kept in health like the rest of the tracker.
BURNED_DOMAIN = "health"
BURNED_SOURCE = "health_connect"

# Usuals are the owner's health data and the estimate runs narrowed to health, so a meal
# anywhere else neither reads nor writes them.
USUALS_DOMAIN = "health"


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


def meal_out(meal: FoodMeal) -> MealOut:
    return MealOut(
        id=str(meal.id),
        note_id=str(meal.source_note_id),
        eaten_at=meal.eaten_at,
        meal_label=meal.meal_label,
        note_text=meal.note_text,
        status=meal.status,  # type: ignore[arg-type]  # the column's CHECK holds it to the three
        photo_attachment_id=str(meal.photo_attachment_id) if meal.photo_attachment_id else None,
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
            )
            for i in meal.items
        ],
    )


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
    photo_sha256: str | None
    photo_media_type: str | None
    usuals: list[UsualRef]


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


class FoodRepo:
    def __init__(self, maker: async_sessionmaker[AsyncSession]):
        self._maker = maker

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

    async def _awaiting_estimate(self, session: AsyncSession, meal_id: str) -> FoodMeal | None:
        """The meal, row-locked, if an estimate is still wanted. A duplicate or late job
        (two re-estimate taps, a retried job) finds it already `ready` — perhaps with the
        owner's fixes on it — and must leave it alone; the lock keeps two jobs from both
        seeing `estimating`."""
        meal = await self._meal(session, meal_id, lock=True)
        return meal if meal is not None and meal.status == "estimating" else None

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
        crash in between would otherwise leave the meal the owner cancelled on the log.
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

    async def fail_estimate(self, ctx: SessionContext, meal_id: str) -> MealOut | None:
        async with scoped_session(self._maker, ctx) as session:
            meal = await self._awaiting_estimate(session, meal_id)
            if meal is None:
                return None
            meal.status = "failed"
            meal.updated_at = datetime.now(UTC)
            return meal_out(meal)

    async def request_estimate(self, ctx: SessionContext, meal_id: str) -> MealOut | None:
        """Mark the meal for another estimate. Refused once it has one (re-running would
        replace the owner's fixes) and outside health, where the health-narrowed job
        cannot see the meal and it would sit at `estimating` for good."""
        async with scoped_session(self._maker, ctx) as session:
            meal = await self._meal(session, meal_id)
            if meal is None:
                return None
            if meal.domain_code != USUALS_DOMAIN:
                raise FoodConflict("only a health meal can be estimated")
            if meal.status == "ready":
                raise FoodConflict("meal is already estimated")
            meal.status = "estimating"
            meal.updated_at = datetime.now(UTC)
            return meal_out(meal)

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
            photo = None
            if meal.photo_attachment_id is not None:
                photo = (
                    await session.execute(
                        select(Attachment).where(Attachment.id == meal.photo_attachment_id)
                    )
                ).scalar_one_or_none()
            usuals = (
                (
                    await session.execute(
                        select(FoodUsual)
                        .where(FoodUsual.domain_code == USUALS_DOMAIN)
                        .order_by(FoodUsual.name)
                    )
                ).scalars()
                if meal.domain_code == USUALS_DOMAIN
                else []
            )
            return EstimateInput(
                meal_id=str(meal.id),
                domain=meal.domain_code,
                note_text=meal.note_text,
                eaten_at=meal.eaten_at,
                tz_offset_minutes=meal.tz_offset_minutes,
                photo_sha256=photo.sha256 if photo else None,
                photo_media_type=photo.media_type if photo else None,
                usuals=[usual_ref(u) for u in usuals],
            )

    async def apply_estimate(
        self, ctx: SessionContext, meal_id: str, drafts: Sequence[ItemDraft], model: str
    ) -> MealOut | None:
        """Replace the meal's lines with the estimate's. A re-run replaces rather than
        appends, so retrying never doubles a plate."""
        async with scoped_session(self._maker, ctx) as session:
            meal = await self._awaiting_estimate(session, meal_id)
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
            _retotal(meal)
            await session.flush()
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
    ) -> MealOut | None:
        async with scoped_session(self._maker, ctx) as session:
            item = await self._item(session, item_id)
            if item is None:
                return None
            if remember and item.domain_code != USUALS_DOMAIN:
                raise FoodConflict("only a health meal's line can become a usual")
            if grams is not None:
                line = regram(_line(item), grams)
                item.grams, item.kcal = line.grams, line.kcal
                item.protein_g, item.carbs_g, item.fat_g = line.protein_g, line.carbs_g, line.fat_g
            if kcal is not None:
                item.kcal = kcal
            if name is not None:
                item.name = name
            item.source = "owner"
            if remember:
                item.usual_id = await self._remember(session, item)
            meal = await self._meal(session, str(item.meal_id))
            assert meal is not None  # the item's own meal, same scope, same transaction
            _retotal(meal)
            return meal_out(meal)

    async def _remember(self, session: AsyncSession, item: FoodItem) -> uuid.UUID:
        usual = await _usual_by_name(session, item.name, item.domain_code)
        if usual is None:
            usual = FoodUsual(name=item.name, times_used=0, domain_code=item.domain_code)
            session.add(usual)
        usual.grams, usual.kcal = item.grams, item.kcal
        usual.protein_g, usual.carbs_g, usual.fat_g = item.protein_g, item.carbs_g, item.fat_g
        usual.times_used = (usual.times_used or 0) + 1
        usual.updated_at = datetime.now(UTC)
        await session.flush()
        return usual.id

    async def delete_item(self, ctx: SessionContext, item_id: str) -> MealOut | None:
        async with scoped_session(self._maker, ctx) as session:
            item = await self._item(session, item_id)
            if item is None:
                return None
            meal = await self._meal(session, str(item.meal_id))
            assert meal is not None
            meal.items.remove(item)
            await session.flush()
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
    ) -> MealOut | None:
        async with scoped_session(self._maker, ctx) as session:
            meal = await self._meal(session, meal_id)
            if meal is None:
                return None
            usual = await _usual_by_name(session, name, meal.domain_code)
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
        self, ctx: SessionContext, start: datetime, end: datetime
    ) -> list[MealOut]:
        async with scoped_session(self._maker, ctx) as session:
            rows = (
                await session.execute(
                    select(FoodMeal)
                    .where(FoodMeal.eaten_at >= start, FoodMeal.eaten_at < end)
                    .order_by(FoodMeal.eaten_at, FoodMeal.created_at)
                )
            ).scalars()
            return [meal_out(m) for m in rows]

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
        unit, converted = in_one_unit(weights)
        listed = [w for w in converted if w.measured_at >= start]
        return TrendsOut(
            days=daily_totals(meals, first, last, tz_offset_minutes, burned),
            weights=listed,
            # Weigh-ins only from before the span would draw an average line with no points
            # under it; the read_weight tool shows none then, and the chart matches.
            weight_avg7=(
                rolling_average(converted, first, last, tz_offset_minutes) if listed else []
            ),
            unit=unit,  # type: ignore[arg-type]  # a stored unit, CHECK-constrained
        )

    async def day(self, ctx: SessionContext, day: date, tz_offset_minutes: int) -> DayOut:
        """Today, as the owner's clock draws it: every window is whole local days."""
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
            meal_views = [meal_out(m) for m in meals]
            history = (
                await session.execute(
                    # An unestimated meal's calories are unknown, not zero, so it must
                    # not drag the average down.
                    select(FoodMeal.eaten_at, FoodMeal.kcal).where(
                        FoodMeal.eaten_at >= start - timedelta(days=28),
                        FoodMeal.eaten_at < start,
                        FoodMeal.status == "ready",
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
            burned = (
                await session.execute(
                    # Only ever written in health; the key is per domain, so one day is one row.
                    select(EnergyBurned.kcal).where(
                        EnergyBurned.domain_code == BURNED_DOMAIN, EnergyBurned.day == day
                    )
                )
            ).scalar_one_or_none()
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
            burned_kcal=float(burned) if burned is not None else None,
        )
