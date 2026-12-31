"""The tracker's wire shapes. The PWA is built against exactly these
(docs/plans/FOOD_TRACKER_PLAN.md §5), so a field renamed here is a broken screen."""

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel

MealStatus = Literal["estimating", "ready", "failed"]
LeftoversStatus = Literal["estimating", "ready", "failed"]
# A correction's pass also waits, `proposed`, for the owner to approve what it would do (F9c).
AdjustStatus = Literal["estimating", "proposed", "ready", "failed"]
ItemSource = Literal["model", "usual", "owner"]
WeightUnit = Literal["lb", "kg"]
# Health Connect's sleep stage types, by the names the phone bridge gives them.
SleepStage = Literal[
    "awake", "sleeping", "out_of_bed", "light", "deep", "rem", "awake_in_bed", "unknown"
]


class SleepStageOut(BaseModel):
    start: datetime
    end: datetime
    stage: SleepStage


class NightOut(BaseModel):
    """One local night, the date the owner woke: every session ending that day summed (a nap
    counts on the day it ends, as one more of `sessions`). Overlapping sessions, the same sleep
    written by two apps, count once: the longest, a staged one counted as 5/4 as long.
    Bed, wake, `stages` and `source` are the longest kept session's, so an afternoon nap never
    reads as waking at 15:00."""

    night: date
    start_at: datetime
    end_at: datetime
    asleep_min: int
    awake_min: int
    light_min: int
    deep_min: int
    rem_min: int
    sessions: int
    stages: list[SleepStageOut] = []
    # The app that wrote it (Health Connect's data origin): the owner's watch app, or another.
    source: str | None = None


class HeartDayOut(BaseModel):
    date: date
    resting_bpm: int | None
    min_bpm: int | None
    avg_bpm: int | None
    max_bpm: int | None


class HeartSampleOut(BaseModel):
    """One slice's average, at the slice's start."""

    at: datetime
    bpm: int


class AdjustLineOut(BaseModel):
    """A line as the correction would leave it: `same` as now, `changed`, or a `new` food."""

    name: str
    grams: float
    kcal: float
    protein_g: float
    carbs_g: float
    fat_g: float
    change: Literal["same", "changed", "new"]


class AdjustProposalOut(BaseModel):
    """What approving the correction would do: the meal's lines and totals after it, and the
    names of the lines it would drop."""

    items: list[AdjustLineOut]
    removed: list[str]
    kcal: float
    protein_g: float
    carbs_g: float
    fat_g: float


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
    # The food-table row the estimate based this line on (F8b), else None.
    ref_source: Literal["usda", "off"] | None = None
    ref_name: str | None = None
    # The line as plated and the part of it left, when the meal's after photo scaled it down;
    # `grams` and `kcal` above are then what was eaten. None for a line eaten whole.
    served_grams: float | None = None
    served_kcal: float | None = None
    left_share: float | None = None


class MealOut(BaseModel):
    id: str
    note_id: str
    eaten_at: datetime
    meal_label: str
    note_text: str | None
    status: MealStatus
    photo_attachment_id: str | None
    # Every picture of the meal, the first (`photo_attachment_id`) first: the composer sends
    # several (MAX_MEAL_PHOTOS), and the meal sheet shows them all.
    photo_attachment_ids: list[str] = []
    kcal: float
    protein_g: float
    carbs_g: float
    fat_g: float
    items: list[ItemOut]
    # None while the meal waits for the owner's Approve and log; it counts nowhere until set.
    approved_at: datetime | None = None
    # How the estimate was worked out (F8b): live while estimating, kept afterwards. None in
    # a list of meals, which leaves it out; the one meal's own GET carries it.
    analysis: str | None = None
    # Which estimate `analysis` belongs to (`food_meals.estimate_run`): a retext or Try again
    # starts another, and the sheet's live stream is shown only while it is on the same one.
    estimate_run: int = 0
    # False once its note carries clarification answers, or a waiting meal moved out of the
    # food log (its recount could not see it): retyping it is refused (409).
    note_editable: bool = True
    # Logged from a favorite: Today marks it with a star, and its sheet names that favorite
    # instead of offering Make a favorite. Cleared when the favorite is deleted.
    favourite: bool = False
    favourite_id: str | None = None
    # The picture of what was left (F9), never one of `photo_attachment_ids`, and the
    # leftovers pass over it: None with no after photo.
    after_photo_attachment_id: str | None = None
    leftovers_status: LeftoversStatus | None = None
    leftovers_note: str | None = None
    # What the owner said they ate or left, sent with the after photo.
    after_note: str | None = None
    # The owner's correction in words of a counted meal (F9b), the recount from it, and what
    # that changed: None when never adjusted.
    adjust_status: AdjustStatus | None = None
    adjust_text: str | None = None
    adjust_note: str | None = None
    # How much the owner scaled the whole meal by, every line together (F9d): 1 as counted.
    portion: float = 1.0
    # While `proposed`: what approving it would do; nothing changes until the owner says so.
    adjust_proposal: AdjustProposalOut | None = None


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


class TypicalOut(BaseModel):
    """The owner's own last 7 complete days at this hour (food/typical.py): never a goal."""

    avg: float
    lo: float
    hi: float
    # How many of those days had any: a day with nothing logged (or no burn sent) is unknown.
    days: int
    # Burned only: each day's whole-day total scaled to the hour, since Health Connect sends
    # one total a day. The page says so.
    scaled: bool = False


class DayOut(BaseModel):
    date: date
    meals: list[MealOut]
    totals: TotalsOut
    weight: WeightOut | None
    weight_avg7: float | None
    kcal_avg28: float | None
    last_weight: WeightOut | None
    # The newest weigh-in on or before this day, for the row to show with its age when the day
    # has none; `last_weight` is the newest of all, which the weight sheet starts from.
    weight_latest: WeightOut | None = None
    # Total calories burned that day, resting included, from Health Connect; None when the
    # phone has sent none (a plain browser, or no watch data for the day).
    burned_kcal: float | None = None
    # Meals on this day still waiting for approval, shown as Needs review and in no total.
    needs_review: list[MealOut] = []
    # Last night (the night that ended this day) and the day's resting heart rate, from
    # Health Connect (F5); None when the phone has sent none.
    sleep: NightOut | None = None
    resting_bpm: int | None = None
    # The heart-rate slices from bed to wake of `sleep`, for the night sheet's line (F7).
    heart_samples: list[HeartSampleOut] = []
    # Today, direction A: the last 7 complete days by this hour when the day is the owner's
    # today (`typical_at`, his local "HH:MM"), else those days whole. None with no such days.
    typical_eaten: TypicalOut | None = None
    typical_burned: TypicalOut | None = None
    typical_at: str | None = None
    # The 7 nights and resting rates before this day, beside the sleep card's figures.
    asleep_avg7: float | None = None
    resting_avg7: float | None = None


class HeartLineOut(BaseModel):
    """One local day's heart rate for the day's heart sheet: its figures and every slice from
    its midnight to the next."""

    date: date
    resting_bpm: int | None = None
    min_bpm: int | None = None
    avg_bpm: int | None = None
    max_bpm: int | None = None
    samples: list[HeartSampleOut] = []


class TrendDayOut(BaseModel):
    date: date
    # None, not 0, on a day with no finished estimate: unknown is not "ate nothing".
    kcal: float | None
    meals: int
    protein_g: float | None
    carbs_g: float | None
    fat_g: float | None
    burned_kcal: float | None = None
    asleep_min: int | None = None
    # That night's minutes per stage: the night sheet sets a night against the recent ones.
    deep_min: int | None = None
    light_min: int | None = None
    rem_min: int | None = None
    awake_min: int | None = None
    resting_bpm: int | None = None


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
    sleep: NightOut | None = None
    resting_bpm: int | None = None


class LogOut(BaseModel):
    """The Log tab: whole local days, newest first. `next_before` pages further back, None
    when nothing older is logged."""

    days: list[LogDayOut]
    next_before: date | None
