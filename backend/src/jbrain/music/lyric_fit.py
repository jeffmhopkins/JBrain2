"""How long a sung track needs to be for its lyrics, before anything renders.

ACE-Step sings what fits in the length it is given and drops the rest without saying so: lyrics
too long for the track come back with lines missing (owner, 2026-12-15). So the length is
reckoned from the lyrics first, in the launcher's own terms (`lyricsLengthS` in
`screens/MusicScreen.tsx`): two bars a sung line, one a section tag, and four bars of room for
the intro and the ending. The two must agree, or the launcher's "auto" length and jerv's
refusal would disagree about the same words.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

# Quarter-note beats a bar, as the launcher's BAR_BEATS counts them: 6/8 is two dotted beats,
# three quarters long, not six. Anything else reads as 4/4, as the launcher's fallback does.
BAR_BEATS = {"2": 2, "3": 3, "4": 4, "6": 3}

_TAG_LINE = re.compile(r"^\[[^\]]*\]$")
# Past this much over, a render is likely to drop lines. The reckoning is already generous (its
# four spare bars), so a little over still sings everything; a lot over is where lines go.
_SLACK = 1.2


@dataclass(frozen=True)
class LyricFit:
    """`needed_s` is the length these lyrics want; `fits` is whether `duration_s` holds them."""

    sung_lines: int
    needed_s: float
    duration_s: float

    @property
    def fits(self) -> bool:
        return self.needed_s <= self.duration_s * _SLACK


def counts(lyrics: str) -> tuple[int, int]:
    """(sung lines, section-tag lines) in the lyrics; blank lines count as neither."""
    lines = [line.strip() for line in lyrics.splitlines()]
    tags = sum(1 for line in lines if _TAG_LINE.match(line))
    sung = sum(1 for line in lines if line and not _TAG_LINE.match(line))
    return sung, tags


def bar_seconds(bpm: float, metre: str) -> float:
    return BAR_BEATS.get(metre, 4) * 60.0 / bpm


def needed_seconds(lyrics: str, bpm: float, metre: str) -> float:
    """The seconds these lyrics take at this tempo and metre, unrounded."""
    sung, tags = counts(lyrics)
    bar_s = bar_seconds(bpm, metre)
    return bar_s * (2 * sung + tags + 4)


def auto_seconds(lyrics: str, bpm: float, metre: str, lo: float, hi: float) -> float:
    """A track length for these lyrics, rounded up to 10 s within [lo, hi] (the launcher's
    "auto")."""
    seconds = math.ceil(needed_seconds(lyrics, bpm, metre) / 10) * 10
    return float(min(hi, max(lo, seconds)))


def fit(lyrics: str, duration_s: float, bpm: float, metre: str) -> LyricFit:
    sung, _ = counts(lyrics)
    return LyricFit(
        sung_lines=sung, needed_s=needed_seconds(lyrics, bpm, metre), duration_s=duration_s
    )


def shortest_that_fits(needed_s: float) -> float:
    """The shortest whole-ten-seconds length that holds `needed_s` under the slack."""
    return math.ceil(needed_s / _SLACK / 10) * 10


def lines_that_fit(lyrics: str, duration_s: float, bpm: float, metre: str) -> int:
    """How many sung lines `duration_s` holds with these lyrics' tags, at least one."""
    _, tags = counts(lyrics)
    bars = duration_s * _SLACK / bar_seconds(bpm, metre)
    return max(1, math.floor((bars - tags - 4) / 2))
