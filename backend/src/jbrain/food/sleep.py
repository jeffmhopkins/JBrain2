"""Sleep sessions as Health Connect hands them, summed into the minutes the tracker shows
(FOOD_TRACKER_PLAN.md F5). Pure: the repo stores what these return, the tests read them."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from fractions import Fraction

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
    """A session's minutes by kind. Each stage is clipped to the session, and a stretch two
    stages both claim counts once, for the one that began first. With no stage of a known
    kind (a watch that records only the session, or only `unknown` stages) the whole session
    counts as asleep. Each figure is clamped to a day, the column's bound."""
    by: dict[str, float] = {}
    covered = start
    for st in sorted(stages[:MAX_STAGES], key=lambda x: x.start):
        lo = max(st.start, start, covered)
        hi = min(st.end, end)
        if hi <= lo:
            continue
        by[st.stage] = by.get(st.stage, 0.0) + _minutes(lo, hi)
        covered = hi

    def clamp(v: float) -> int:
        return min(round(v), DAY_MIN)

    asleep = sum(v for k, v in by.items() if k in _ASLEEP)
    awake = sum(v for k, v in by.items() if k in _AWAKE)
    if asleep + awake <= 0:
        return StageMinutes(clamp(_minutes(start, end)), 0, 0, 0, 0)
    return StageMinutes(
        asleep=clamp(asleep),
        awake=clamp(awake),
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


def _staged(r: SessionRow) -> bool:
    return any(st.stage in _ASLEEP or st.stage in _AWAKE for st in r.stages)


# A staged session wins an overlap with a stage-less one when it spans at least this share
# of it: near the same night, the watch's stages are the better record; much shorter (its
# battery died at 2 AM), the stage-less night is the truer total.
STAGED_SHARE = Fraction(4, 5)


def _rank(r: SessionRow) -> tuple[Fraction, bool]:
    # Exact, so a session at exactly the share ties and the staged one wins the tie.
    span = Fraction(int((r.end_at - r.start_at).total_seconds()))
    return (span / STAGED_SHARE if _staged(r) else span), _staged(r)


def _distinct(rows: Sequence[SessionRow]) -> list[SessionRow]:
    """The sessions that recorded different sleep. Two apps (the watch's and a phone's own
    tracker) can both write the same night; summed, it would read as twice the sleep. So of
    any overlapping sessions one is kept, the longest, a staged one counted as if
    1/STAGED_SHARE as long: a stage-less session counts its whole span as asleep, so a
    phone's bedtime guess a few minutes longer than the watch's night must not win and read
    the watch's awake stretches as sleep."""
    kept: list[SessionRow] = []
    for r in sorted(rows, key=lambda r: (*_rank(r), r.end_at), reverse=True):
        if all(r.end_at <= k.start_at or r.start_at >= k.end_at for k in kept):
            kept.append(r)
    return kept


def night_of(rows: Sequence[SessionRow]) -> NightOut:
    """The sessions that ended on one local day, overlaps collapsed (`_distinct`), summed. Bed,
    wake and stages are the main sleep's, the longest kept, so a staged nap never stands in
    for a night only a stage-less session recorded."""
    assert rows, "a night has at least one session"
    kept = _distinct(rows)
    longest = max(kept, key=lambda r: (r.end_at - r.start_at, r.end_at))
    return NightOut(
        night=longest.night,
        start_at=longest.start_at,
        end_at=longest.end_at,
        asleep_min=sum(r.asleep_min for r in kept),
        awake_min=sum(r.awake_min for r in kept),
        light_min=sum(r.light_min for r in kept),
        deep_min=sum(r.deep_min for r in kept),
        rem_min=sum(r.rem_min for r in kept),
        sessions=len(kept),
        stages=longest.stages,
        source=longest.source,
    )


@dataclass(frozen=True)
class Stretch:
    """A run of one kind in a night's timeline: consecutive stages of the same band merged."""

    start: datetime
    minutes: int
    band: str
    # The true end: start + minutes can sit a minute off it, as minutes is rounded.
    end: datetime | None = None


def _band(stage: str) -> str:
    # Folded as the screen's stage bar folds them (SleepCard.tsx BAND), so the timeline Jerv
    # reads is the bar the owner sees: plain `sleeping` and `unknown` draw as light.
    if stage in _AWAKE:
        return "awake"
    return stage if stage in ("deep", "rem") else "light"


def timeline(stages: Sequence[SleepStageOut]) -> list[Stretch]:
    """The night's stages as runs of awake / light / deep / REM, in order, a run of one band
    merged across stage records."""
    runs: list[tuple[datetime, datetime, str]] = []
    for st in sorted(stages[:MAX_STAGES], key=lambda x: x.start):
        band = _band(st.stage)
        if st.end <= st.start:
            continue
        if runs and runs[-1][2] == band:
            runs[-1] = (runs[-1][0], max(runs[-1][1], st.end), band)
        else:
            runs.append((st.start, st.end, band))
    return [Stretch(a, round(_minutes(a, b)), band, b) for a, b, band in runs]


def wake_ups(stretches: Sequence[Stretch]) -> int:
    """How often the owner woke in the night: each awake run between two runs of sleep. Lying
    awake before first falling asleep, or after the last sleep, is no wake-up."""
    asleep = [i for i, s in enumerate(stretches) if s.band != "awake"]
    if not asleep:
        return 0
    inner = stretches[asleep[0] : asleep[-1] + 1]
    return sum(1 for s in inner if s.band == "awake")


def fell_asleep(stretches: Sequence[Stretch]) -> datetime | None:
    return next((s.start for s in stretches if s.band != "awake"), None)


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
