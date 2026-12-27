"""Food and weight tracker ORM models (migrations 0390, 0393, 0394; FOOD_TRACKER_PLAN.md §3).

Every row hangs off a health note: the note is the source, these are the tracker's
reading of it. Each row carries its own `domain_code` so RLS can fence it without a
join, and a note's domain move carries it along (notes/repo.py). The exceptions are
`EnergyBurned`, the watch's daily totals, and the favourites, shortcuts the owner saved:
no note stands behind either.
"""

import uuid
from datetime import date, datetime

from sqlalchemy import (
    Date,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    Numeric,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from jbrain.models.core import Base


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
    domain_code: Mapped[str] = mapped_column(Text, ForeignKey("app.domains.code"), default="health")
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
    domain_code: Mapped[str] = mapped_column(Text, ForeignKey("app.domains.code"), default="health")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    items: Mapped[list["FoodItem"]] = relationship(
        order_by="FoodItem.position, FoodItem.created_at",
        cascade="all, delete-orphan",
        lazy="selectin",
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
    domain_code: Mapped[str] = mapped_column(Text, ForeignKey("app.domains.code"), default="health")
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
    domain_code: Mapped[str] = mapped_column(Text, ForeignKey("app.domains.code"), default="health")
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
    domain_code: Mapped[str] = mapped_column(Text, ForeignKey("app.domains.code"), default="health")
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
    domain_code: Mapped[str] = mapped_column(Text, ForeignKey("app.domains.code"), default="health")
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
    domain_code: Mapped[str] = mapped_column(Text, ForeignKey("app.domains.code"), default="health")
