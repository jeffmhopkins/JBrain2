"""The tracker's wire shapes. The PWA is built against exactly these
(docs/plans/FOOD_TRACKER_PLAN.md §5), so a field renamed here is a broken screen."""

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel

MealStatus = Literal["estimating", "ready", "failed"]
ItemSource = Literal["model", "usual", "owner"]
WeightUnit = Literal["lb", "kg"]


class ItemOut(BaseModel):
    id: str
    position: int
    name: str
    grams: float
    kcal: float
    protein_g: float
    carbs_g: float
    fat_g: float
    source: ItemSource


class MealOut(BaseModel):
    id: str
    note_id: str
    eaten_at: datetime
    meal_label: str
    note_text: str | None
    status: MealStatus
    photo_attachment_id: str | None
    kcal: float
    protein_g: float
    carbs_g: float
    fat_g: float
    items: list[ItemOut]
    # None while the meal waits for the owner's Approve and log; it counts nowhere until set.
    approved_at: datetime | None = None


class WeightOut(BaseModel):
    id: str
    note_id: str
    measured_at: datetime
    value: float
    unit: WeightUnit


class UsualOut(BaseModel):
    id: str
    name: str
    grams: float
    kcal: float
    protein_g: float
    carbs_g: float
    fat_g: float
    times_used: int


class TotalsOut(BaseModel):
    kcal: float
    protein_g: float
    carbs_g: float
    fat_g: float


class DayOut(BaseModel):
    date: date
    meals: list[MealOut]
    totals: TotalsOut
    weight: WeightOut | None
    weight_avg7: float | None
    kcal_avg28: float | None
    last_weight: WeightOut | None
    # Total calories burned that day, resting included, from Health Connect; None when the
    # phone has sent none (a plain browser, or no watch data for the day).
    burned_kcal: float | None = None
    # Meals on this day still waiting for approval, shown as Needs review and in no total.
    needs_review: list[MealOut] = []


class TrendDayOut(BaseModel):
    date: date
    # None, not 0, on a day with no finished estimate: unknown is not "ate nothing".
    kcal: float | None
    meals: int
    protein_g: float | None
    carbs_g: float | None
    fat_g: float | None
    burned_kcal: float | None = None


class AveragePointOut(BaseModel):
    date: date
    value: float


class TrendsOut(BaseModel):
    days: list[TrendDayOut]
    weights: list[WeightOut]
    weight_avg7: list[AveragePointOut]
    unit: WeightUnit


class FavouriteItemOut(BaseModel):
    position: int
    name: str
    grams: float
    kcal: float
    protein_g: float
    carbs_g: float
    fat_g: float


class FavouriteOut(BaseModel):
    id: str
    name: str
    kcal: float
    times_used: int
    last_used_at: datetime | None
    items: list[FavouriteItemOut]


class LogDayOut(BaseModel):
    date: date
    meals: list[MealOut]
    weights: list[WeightOut]
    burned_kcal: float | None


class LogOut(BaseModel):
    """The Log tab: whole local days, newest first. `next_before` pages further back, None
    when nothing older is logged."""

    days: list[LogDayOut]
    next_before: date | None
