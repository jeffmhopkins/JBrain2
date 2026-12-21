"""Where an update's minutes went, read back from the updater container's own log.

Every update is a detached `jbrain-updater-<epoch>` container that is kept (only a hung
one is reaped), and Docker keeps a timestamp on every line it logged. So the timing of
every past update is already on the box; this turns it into per-step durations without
the updater having to measure itself. A step is one `[update]` line and everything
logged after it until the next one (a build's output belongs to the "building images"
line that started it).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

# Docker's `--timestamps` prefix: RFC 3339 with nanoseconds, then one space.
_TS_LINE = re.compile(
    r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d+))?(Z|[+-]\d\d:\d\d) "
)
_MARKER = "[update] "
# Docker's zero time, which State.FinishedAt carries while a container is running.
_ZERO_TIME_PREFIX = "0001-01-01"


@dataclass(frozen=True, slots=True)
class UpdateStep:
    started_at: str
    offset_s: float
    duration_s: float
    line: str


def parse_docker_time(value: str | None) -> datetime | None:
    """Docker's times carry nanoseconds; `fromisoformat` takes at most six digits."""
    if not value or value.startswith(_ZERO_TIME_PREFIX):
        return None
    m = _TS_LINE.match(value + " ")
    if m is None:
        return None
    whole, frac, zone = m.groups()
    frac = (frac or "0")[:6].ljust(6, "0")
    zone = "+00:00" if zone == "Z" else zone
    return datetime.fromisoformat(f"{whole}.{frac}{zone}")


def duration_seconds(started_at: str | None, finished_at: str | None) -> float | None:
    start, end = parse_docker_time(started_at), parse_docker_time(finished_at)
    if start is None or end is None:
        return None
    return round((end - start).total_seconds(), 1)


def step_timings(log: str, finished_at: str | None) -> list[UpdateStep]:
    """Per-step durations from a log read with timestamps. The last step runs to the
    container's finish, or has no end yet (duration up to its last logged line) while
    the update is still running."""
    marks: list[tuple[datetime, str, str]] = []
    last_seen: datetime | None = None
    for raw in log.splitlines():
        m = _TS_LINE.match(raw)
        if m is None:
            continue
        at = parse_docker_time(raw[: m.end() - 1])
        if at is None:
            continue
        last_seen = at
        text = raw[m.end() :]
        if text.startswith(_MARKER):
            marks.append((at, raw[: m.end() - 1], text[len(_MARKER) :]))
    if not marks:
        return []
    end = parse_docker_time(finished_at) or last_seen or marks[-1][0]
    first = marks[0][0]
    steps: list[UpdateStep] = []
    for i, (at, stamp, text) in enumerate(marks):
        nxt = marks[i + 1][0] if i + 1 < len(marks) else end
        steps.append(
            UpdateStep(
                started_at=stamp,
                offset_s=round((at - first).total_seconds(), 1),
                duration_s=round(max((nxt - at).total_seconds(), 0.0), 1),
                line=text,
            )
        )
    return steps
