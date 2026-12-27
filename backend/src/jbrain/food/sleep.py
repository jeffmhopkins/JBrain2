"""Sleep sessions as Health Connect hands them, summed into the minutes the tracker shows
(FOOD_TRACKER_PLAN.md F5). Pure: the repo stores what these return, the tests read them."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime

from jbrain.food.views import NightOut, SleepStageOut

# Health Connect allows any number of stages; the bridge sends at most this many a session,
# and the box keeps no more, so one malformed record cannot grow a row without bound.
MAX_STAGES = 300
DAY_MIN = 1440

_AWAKE = frozenset({"awake", "out_of_bed", "awake_in_bed"})
_ASLEEP = frozenset({"sleeping", "light", "deep", "rem"})


@dataclass(frozen=True)
class StageMinutes:
    asleep: int
    awake: int
    light: int
    deep: int
    rem: int


def _minutes(start: datetime, end: datetime) -> float:
    return max(0.0, (end - start).total_seconds() / 60)


def stage_minutes(start: datetime, end: datetime, stages: Sequence[SleepStageOut]) -> StageMinutes:
    """A session's minutes by kind. With no stages (a watch that records only the session),
    the whole session counts as asleep. Each figure is clamped to a day, the column's bound."""
    if not stages:
        whole = round(_minutes(start, end))
        return StageMinutes(min(whole, DAY_MIN), 0, 0, 0, 0)
    by: dict[str, float] = {}
    for st in stages[:MAX_STAGES]:
        by[st.stage] = by.get(st.stage, 0.0) + _minutes(st.start, st.end)

    def clamp(v: float) -> int:
        return min(round(v), DAY_MIN)

    return StageMinutes(
        asleep=clamp(sum(v for k, v in by.items() if k in _ASLEEP)),
        awake=clamp(sum(v for k, v in by.items() if k in _AWAKE)),
        light=clamp(by.get("light", 0.0)),
        deep=clamp(by.get("deep", 0.0)),
        rem=clamp(by.get("rem", 0.0)),
    )


@dataclass(frozen=True)
class SessionRow:
    night: date
    start_at: datetime
    end_at: datetime
    asleep_min: int
    awake_min: int
    light_min: int
    deep_min: int
    rem_min: int
    stages: list[SleepStageOut]
    source: str | None


def night_of(rows: Sequence[SessionRow]) -> NightOut:
    """The sessions that ended on one local day, summed."""
    assert rows, "a night has at least one session"
    longest = max(rows, key=lambda r: r.end_at - r.start_at)
    return NightOut(
        night=rows[0].night,
        start_at=min(r.start_at for r in rows),
        end_at=max(r.end_at for r in rows),
        asleep_min=sum(r.asleep_min for r in rows),
        awake_min=sum(r.awake_min for r in rows),
        light_min=sum(r.light_min for r in rows),
        deep_min=sum(r.deep_min for r in rows),
        rem_min=sum(r.rem_min for r in rows),
        sessions=len(rows),
        stages=longest.stages,
        source=longest.source,
    )


@dataclass(frozen=True)
class SessionIn:
    """One session as the phone sends it; `night` is its end's local date on the phone."""

    hc_id: str
    night: date
    start_at: datetime
    end_at: datetime
    stages: list[SleepStageOut]
    source: str | None = None


def stage_json(stages: Sequence[SleepStageOut]) -> list[dict[str, str]]:
    return [
        {"start": s.start.isoformat(), "end": s.end.isoformat(), "stage": s.stage}
        for s in stages[:MAX_STAGES]
    ]


def stages_from_json(raw: object) -> list[SleepStageOut]:
    if not isinstance(raw, list):
        return []
    return [SleepStageOut.model_validate(s) for s in raw[:MAX_STAGES] if isinstance(s, dict)]
