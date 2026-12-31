"""Food and weight tracker ORM models (migrations 0390, 0393-0395; FOOD_TRACKER_PLAN.md §3).

Every meal and weigh-in hangs off a note: the note is the source, these are the tracker's
reading of it. Each row carries its own `domain_code` so RLS can fence it without a
join, and a note's domain move carries it along (notes/repo.py). The exceptions are the
watch's telemetry (`EnergyBurned`, `SleepSession`, `HeartDaily`) and the favorites,
shortcuts the owner saved: no note stands behind those.
"""

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    Numeric,
    Text,
    UniqueConstraint,
    exists,
    func,
    or_,
    select,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID, aggregate_order_by
from sqlalchemy.orm import Mapped, column_property, mapped_column, relationship

from jbrain.models.core import Base
from jbrain.models.notes import Attachment, NoteClarification

# The tracker's domain since F5 (migration 0395; the owner, 2026-12-27: "this is just personal
# statistics … Health domain is reserved for like medical records"). Every tracker row and the
# notes behind them are created here, and the estimate runs narrowed to it.
FOOD_DOMAIN = "general"


class FoodUsual(Base):
    __tablename__ = "food_usuals"
    __table_args__ = {"schema": "app"}

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(Text)
    grams: Mapped[float] = mapped_column(Float, default=0.0)
    kcal: Mapped[float] = mapped_column(Float, default=0.0)
    protein_g: Mapped[float] = mapped_column(Float, default=0.0)
    carbs_g: Mapped[float] = mapped_column(Float, default=0.0)
    fat_g: Mapped[float] = mapped_column(Float, default=0.0)
    times_used: Mapped[int] = mapped_column(Integer, default=0)
    domain_code: Mapped[str] = mapped_column(
        Text, ForeignKey("app.domains.code"), default=FOOD_DOMAIN
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class FoodMeal(Base):
    __tablename__ = "food_meals"
    __table_args__ = {"schema": "app"}

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    source_note_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app.notes.id", ondelete="CASCADE"), unique=True
    )
    photo_attachment_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app.attachments.id", ondelete="SET NULL"), nullable=True
    )
    # What was left on the plate, photographed after (migration 0430): an attachment on the same
    # note, kept out of `more_photo_ids` so the estimate never counts the leftovers as food.
    after_photo_attachment_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app.attachments.id", ondelete="SET NULL"), nullable=True
    )
    # The leftovers pass over it, apart from `status` so a logged meal never leaves the day
    # while it runs; NULL with no after photo.
    leftovers_status: Mapped[str | None] = mapped_column(Text, nullable=True)
    leftovers_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    # What the owner said they ate or left, sent with the after photo (migration 0436).
    after_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    # The owner's correction of a counted meal and the recount from it, apart from `status`
    # like the leftovers pass; NULL when never adjusted.
    adjust_status: Mapped[str | None] = mapped_column(Text, nullable=True)
    adjust_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    adjust_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    # How much the owner scaled every line by together (migration 0444): 1 as counted.
    portion: Mapped[float] = mapped_column(Float, default=1.0, server_default=text("1"))
    # What the pass would do, waiting for the owner's approval (`proposed`, migration 0439).
    adjust_proposal: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    eaten_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    tz_offset_minutes: Mapped[int] = mapped_column(Integer, default=0)
    meal_label: Mapped[str] = mapped_column(Text)
    note_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(Text, default="estimating")
    kcal: Mapped[float] = mapped_column(Float, default=0.0)
    protein_g: Mapped[float] = mapped_column(Float, default=0.0)
    carbs_g: Mapped[float] = mapped_column(Float, default=0.0)
    fat_g: Mapped[float] = mapped_column(Float, default=0.0)
    model: Mapped[str | None] = mapped_column(Text, nullable=True)
    # NULL while the meal waits for the owner's approval: then it counts nowhere (F4).
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # The chat and the run whose log_food proposed it (F6); NULL for the PWA's own meals.
    # A typed "yes" approves only a meal its own chat proposed on its previous answer.
    proposed_session_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("app.agent_sessions.id", ondelete="SET NULL"),
        nullable=True,
    )
    proposed_turn_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    # Whether that turn carried the owner's own words: if not, only his tap logs it.
    proposed_by_owner: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )
    # How the estimate was worked out (F8b): reasoning, lookups and searches, written live.
    analysis: Mapped[str] = mapped_column(Text, default="", server_default=text("''"))
    # Bumped by each re-ask, so an earlier job's late writes are told apart and dropped.
    estimate_run: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    # The favorite it was made from, so approving a proposed one counts a use of it.
    favourite_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("app.food_favourites.id", ondelete="SET NULL"),
        nullable=True,
    )
    domain_code: Mapped[str] = mapped_column(
        Text, ForeignKey("app.domains.code"), default=FOOD_DOMAIN
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    items: Mapped[list["FoodItem"]] = relationship(
        order_by="FoodItem.position, FoodItem.created_at",
        cascade="all, delete-orphan",
        lazy="selectin",
    )
    # Whether its note carries clarification answers: then the note's text is more than the
    # meal's words, and retyping them would drop the answers (notes' ClarificationsAltered),
    # so the sheet offers no edit. Read with every SELECT of the meal; one made in this
    # session has none.
    note_answered: Mapped[bool] = column_property(
        exists().where(NoteClarification.note_id == source_note_id),
        # Kept across a flush of the meal's own columns: an answer is never added through it.
        expire_on_flush=False,
    )
    # The meal's other pictures, oldest first: the composer sends up to MAX_MEAL_PHOTOS, all on
    # the one note, and `photo_attachment_id` stays the first (its time and its thumbnail), so
    # no column was needed. NULL with none. Read with every SELECT; one made in this session
    # has not been read back yet.
    more_photo_ids: Mapped[list[uuid.UUID] | None] = column_property(
        select(
            func.array_agg(aggregate_order_by(Attachment.id, Attachment.created_at, Attachment.id))
        )
        .where(
            Attachment.note_id == source_note_id,
            Attachment.media_type.like("image/%"),
            or_(photo_attachment_id.is_(None), Attachment.id != photo_attachment_id),
            or_(after_photo_attachment_id.is_(None), Attachment.id != after_photo_attachment_id),
        )
        .correlate_except(Attachment)
        .scalar_subquery(),
        expire_on_flush=False,
    )


class FoodItem(Base):
    __tablename__ = "food_items"
    # The line's domain is its meal's, held there by the composite key (0390).
    __table_args__ = (
        ForeignKeyConstraint(
            ["meal_id", "domain_code"],
            ["app.food_meals.id", "app.food_meals.domain_code"],
            onupdate="CASCADE",
            ondelete="CASCADE",
        ),
        {"schema": "app"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    meal_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    position: Mapped[int] = mapped_column(Integer, default=0)
    name: Mapped[str] = mapped_column(Text)
    grams: Mapped[float] = mapped_column(Float, default=0.0)
    kcal: Mapped[float] = mapped_column(Float, default=0.0)
    protein_g: Mapped[float] = mapped_column(Float, default=0.0)
    carbs_g: Mapped[float] = mapped_column(Float, default=0.0)
    fat_g: Mapped[float] = mapped_column(Float, default=0.0)
    source: Mapped[str] = mapped_column(Text)
    usual_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app.food_usuals.id", ondelete="SET NULL"), nullable=True
    )
    # The food-table row the estimate based the line on (F8b); not keyed, so it outlives
    # a removed or reimported table.
    ref_source: Mapped[str | None] = mapped_column(Text, nullable=True)
    ref_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    ref_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    # The line as plated, and the part of it left, when an after photo scaled it down
    # (migration 0430): the columns above stay what was eaten, so every sum counts that.
    served_grams: Mapped[float | None] = mapped_column(Float, nullable=True)
    served_kcal: Mapped[float | None] = mapped_column(Float, nullable=True)
    served_protein_g: Mapped[float | None] = mapped_column(Float, nullable=True)
    served_carbs_g: Mapped[float | None] = mapped_column(Float, nullable=True)
    served_fat_g: Mapped[float | None] = mapped_column(Float, nullable=True)
    left_share: Mapped[float | None] = mapped_column(Float, nullable=True)
    domain_code: Mapped[str] = mapped_column(
        Text, ForeignKey("app.domains.code"), default=FOOD_DOMAIN
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class WeightEntry(Base):
    __tablename__ = "weight_entries"
    __table_args__ = {"schema": "app"}

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    source_note_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app.notes.id", ondelete="CASCADE"), unique=True
    )
    measured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    value: Mapped[float] = mapped_column(Numeric(7, 2, asdecimal=False))
    unit: Mapped[str] = mapped_column(Text)
    domain_code: Mapped[str] = mapped_column(
        Text, ForeignKey("app.domains.code"), default=FOOD_DOMAIN
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EnergyBurned(Base):
    """A local day's total calories burned, synced from Health Connect (migration 0393).
    Device telemetry with no note behind it: replaced on every sync."""

    __tablename__ = "energy_burned"
    __table_args__ = (UniqueConstraint("domain_code", "day"), {"schema": "app"})

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    day: Mapped[date] = mapped_column(Date)
    kcal: Mapped[float] = mapped_column(Numeric(7, 1, asdecimal=False))
    source: Mapped[str] = mapped_column(Text, default="health_connect")
    domain_code: Mapped[str] = mapped_column(
        Text, ForeignKey("app.domains.code"), default=FOOD_DOMAIN
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class FoodFavourite(Base):
    """A whole named meal the owner logs again in one tap (migration 0394)."""

    __tablename__ = "food_favourites"
    __table_args__ = {"schema": "app"}

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(Text)
    times_used: Mapped[int] = mapped_column(Integer, default=0)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    domain_code: Mapped[str] = mapped_column(
        Text, ForeignKey("app.domains.code"), default=FOOD_DOMAIN
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    items: Mapped[list["FoodFavouriteItem"]] = relationship(
        order_by="FoodFavouriteItem.position",
        cascade="all, delete-orphan",
        lazy="selectin",
    )


class FoodFavouriteItem(Base):
    __tablename__ = "food_favourite_items"
    __table_args__ = (
        ForeignKeyConstraint(
            ["favourite_id", "domain_code"],
            ["app.food_favourites.id", "app.food_favourites.domain_code"],
            onupdate="CASCADE",
            ondelete="CASCADE",
        ),
        {"schema": "app"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    favourite_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    position: Mapped[int] = mapped_column(Integer, default=0)
    name: Mapped[str] = mapped_column(Text)
    grams: Mapped[float] = mapped_column(Float, default=0.0)
    kcal: Mapped[float] = mapped_column(Float, default=0.0)
    protein_g: Mapped[float] = mapped_column(Float, default=0.0)
    carbs_g: Mapped[float] = mapped_column(Float, default=0.0)
    fat_g: Mapped[float] = mapped_column(Float, default=0.0)
    domain_code: Mapped[str] = mapped_column(
        Text, ForeignKey("app.domains.code"), default=FOOD_DOMAIN
    )


class SleepSession(Base):
    """One sleep session from Health Connect, on the local night it ended (migration 0395).
    Device telemetry with no note behind it: upserted by Health Connect's record id."""

    __tablename__ = "sleep_sessions"
    __table_args__ = (UniqueConstraint("domain_code", "hc_id"), {"schema": "app"})

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    hc_id: Mapped[str] = mapped_column(Text)
    night: Mapped[date] = mapped_column(Date)
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    end_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    asleep_min: Mapped[int] = mapped_column(Integer, default=0)
    awake_min: Mapped[int] = mapped_column(Integer, default=0)
    light_min: Mapped[int] = mapped_column(Integer, default=0)
    deep_min: Mapped[int] = mapped_column(Integer, default=0)
    rem_min: Mapped[int] = mapped_column(Integer, default=0)
    stages: Mapped[list[dict[str, object]]] = mapped_column(JSONB, default=list)
    source: Mapped[str] = mapped_column(Text, default="health_connect")
    domain_code: Mapped[str] = mapped_column(
        Text, ForeignKey("app.domains.code"), default=FOOD_DOMAIN
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class HeartDaily(Base):
    """A local day's heart-rate summary from Health Connect (migration 0395)."""

    __tablename__ = "heart_daily"
    __table_args__ = (UniqueConstraint("domain_code", "day"), {"schema": "app"})

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    day: Mapped[date] = mapped_column(Date)
    resting_bpm: Mapped[int | None] = mapped_column(Integer, nullable=True)
    min_bpm: Mapped[int | None] = mapped_column(Integer, nullable=True)
    avg_bpm: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_bpm: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # `[epoch second, bpm]` slices for the night sheet's line (0397); NULL when none were sent.
    samples: Mapped[list[list[int]] | None] = mapped_column(JSONB, nullable=True)
    source: Mapped[str] = mapped_column(Text, default="health_connect")
    domain_code: Mapped[str] = mapped_column(
        Text, ForeignKey("app.domains.code"), default=FOOD_DOMAIN
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
