"""Re-render part of a song (docs/plans/YUE2_MUSIC_PLAN.md, Y3): a new take from the same score
and seed is cut into the original over a window, on bar lines, so the rest of the take the owner
liked is kept sample for sample (owner, 2026-12-18: "re render the melody from 30s-50s").

YuE2 has no render-a-window mode: the new take is a whole song. Both takes are played from one
score, so a bar starts at the same moment in each only if the audio keeps the score's tempo. That
is what Y1's beat check measures, and until it holds the render core refuses a window
(`gufo_music.YUE2_BEAT_CHECKED`).

The window is widened to whole bars: a seam on a bar line falls where the music itself turns a
corner, and inside a bar a listener hears the join. Each seam is an equal-power crossfade a
fraction of a beat long, short enough that the two takes don't smear into each other and long
enough that it doesn't click.
"""

from __future__ import annotations

import io
import math
from dataclasses import dataclass
from typing import Any

import numpy as np
import soundfile as sf

from jbrain.music.loop import decode

# A seam is this share of a beat, held between these bounds in seconds.
_SEAM_BEATS = 0.125
_MIN_SEAM_S = 0.02
_MAX_SEAM_S = 0.15


class SpliceError(Exception):
    """A window that can't be cut as asked, in words the owner can act on."""


@dataclass(frozen=True)
class Spliced:
    audio: bytes
    duration_s: float
    # The window as cut, widened to bar lines.
    start_s: float
    end_s: float


def quarters_per_bar(metre: str) -> int:
    """Quarter-note beats in a bar of the stored meter: the stored BPM counts quarters (the
    score's `Q:1/4=`), so 6/8 is three of them, not six."""
    try:
        beats = int(metre)
    except ValueError as exc:
        raise SpliceError(f"The song's meter {metre!r} has no bar grid to cut on.") from exc
    return 3 if beats == 6 else beats


def bar_window(start_s: float, end_s: float, bpm: float, beats_per_bar: int) -> tuple[float, float]:
    """The window widened outward to whole bars, in seconds from the song's start."""
    if not (math.isfinite(start_s) and math.isfinite(end_s)) or start_s < 0 or end_s <= start_s:
        raise SpliceError("The window must start at 0 s or later and end after it starts.")
    bar = beats_per_bar * 60.0 / bpm
    return math.floor(start_s / bar) * bar, math.ceil(end_s / bar) * bar


def splice(
    original: bytes,
    take: bytes,
    *,
    bpm: float,
    beats_per_bar: int,
    start_s: float,
    end_s: float,
) -> Spliced:
    """The original with `take` cut in over [start_s, end_s] widened to bars, as MP3."""
    first, rate = decode(original)
    second, take_rate = decode(take)
    if take_rate != rate:
        raise SpliceError("The new take's sample rate differs from the original's.")
    channels = min(first.shape[1], second.shape[1])
    first, second = first[:, :channels], second[:, :channels]
    lo_s, hi_s = bar_window(start_s, end_s, bpm, beats_per_bar)
    beat_s = 60.0 / bpm
    half = max(1, round(min(_MAX_SEAM_S, max(_MIN_SEAM_S, beat_s * _SEAM_BEATS)) * rate / 2))
    lo = round(lo_s * rate)
    # A window that reaches the original's end keeps the new take to that end, with no
    # closing seam; one that ends inside the song needs the take past it for the seam, or
    # the join would land mid-bar wherever the take stopped.
    hi = min(round(hi_s * rate), len(first))
    if len(second) < (hi + half if hi < len(first) else hi):
        raise SpliceError("The new take ended before the window did; render the part again.")
    if hi - lo <= 4 * half:
        raise SpliceError("The window is past the end of the song, or the new take is shorter.")
    out = first.copy()
    out[lo:hi] = second[lo:hi]
    _seam(out, first, second, lo, half, into_take=True)
    if hi < len(first):
        _seam(out, first, second, hi, half, into_take=False)
    buf = io.BytesIO()
    sf.write(buf, np.clip(out, -1.0, 1.0), rate, format="MP3")
    return Spliced(buf.getvalue(), round(len(out) / rate, 2), lo / rate, hi / rate)


def extend(original: bytes, take: bytes, *, bpm: float, from_s: float) -> Spliced:
    """The original up to `from_s` (a bar line), then the new take to its own end, as MP3:
    a longer song whose start is still the exact take (YUE2_MUSIC_PLAN Y6, "make it longer").
    The take is the whole extended score, so it is past the original's end only from here on."""
    first, rate = decode(original)
    second, take_rate = decode(take)
    if take_rate != rate:
        raise SpliceError("The new take's sample rate differs from the original's.")
    channels = min(first.shape[1], second.shape[1])
    first, second = first[:, :channels], second[:, :channels]
    if not math.isfinite(from_s) or from_s <= 0:
        raise SpliceError("A longer song keeps its start, so the new part must start after 0 s.")
    # `from_s` is already a bar line of the score's own grid (`abc_reshape.reshape`), which is
    # finer than the stored, rounded BPM: re-flooring it here would land a bar early.
    beat_s = 60.0 / bpm
    half = max(1, round(min(_MAX_SEAM_S, max(_MIN_SEAM_S, beat_s * _SEAM_BEATS)) * rate / 2))
    lo = round(from_s * rate)
    if lo <= half or lo + half > len(first):
        raise SpliceError("The new bars would start past the end of the song as it is.")
    if len(second) <= lo + 4 * half:
        raise SpliceError("The new take ended before the new bars did; render it again.")
    out = second.copy()
    out[:lo] = first[:lo]
    _seam(out, first, second, lo, half, into_take=True)
    buf = io.BytesIO()
    sf.write(buf, np.clip(out, -1.0, 1.0), rate, format="MP3")
    return Spliced(buf.getvalue(), round(len(out) / rate, 2), lo / rate, len(out) / rate)


def _seam(
    out: np.ndarray, first: np.ndarray, second: np.ndarray, at: int, half: int, *, into_take: bool
) -> None:
    """An equal-power crossfade centered on `at`, from the original into the take or back."""
    a, b = max(0, at - half), min(len(out), len(second), at + half)
    if b <= a:
        return
    t = np.linspace(0.0, 1.0, b - a, dtype=np.float32)[:, None]
    rise, fall = np.sin(t * np.pi / 2), np.cos(t * np.pi / 2)
    if into_take:
        out[a:b] = first[a:b] * fall + second[a:b] * rise
    else:
        out[a:b] = second[a:b] * fall + first[a:b] * rise


def section_runs(check: dict[str, Any] | None) -> list[tuple[str, float, float]]:
    """The song's sections in order as (name, start s, end s): runs of lines under one tag,
    grouped over every line so an unheard verse still splits the choruses either side of it,
    then kept only where whisper heard a line. The page's bands, the edit planner's list and
    `section_window` all read these, so "the second chorus" means the same run everywhere."""
    groups: list[tuple[str, list[dict[str, Any]]]] = []
    for line in (check or {}).get("lines") or []:
        name = str(line.get("section") or "").strip() or "Song"
        if groups and groups[-1][0] == name:
            groups[-1][1].append(line)
        else:
            groups.append((name, [line]))
    runs: list[tuple[str, float, float]] = []
    for name, group in groups:
        starts = [ln["start_ms"] for ln in group if ln.get("start_ms") is not None]
        ends = [ln["end_ms"] for ln in group if ln.get("end_ms") is not None]
        if starts and ends:
            runs.append((name, min(starts) / 1000.0, max(ends) / 1000.0))
    return runs


def section_window(check: dict[str, Any] | None, section: str, nth: int = 1) -> tuple[float, float]:
    """Where the `nth` time `section` (a lyric tag such as "chorus" or "verse 2") is sung, in
    seconds, from the track's lyric check (owner, 2026-12-18: "redo the second chorus"). A bare
    name matches its numbered tags too, so "verse" finds "Verse 1" and "Verse 2" in order."""
    runs = section_runs(check)
    if not runs:
        raise SpliceError(
            "This song's lyrics haven't been checked yet, so its sections have no times."
        )
    want = section.strip().lower()
    found = [(a, b) for name, a, b in runs if _names(name.lower(), want)]
    if nth < 1 or nth > len(found):
        names = ", ".join(dict.fromkeys(name for name, _, _ in runs))
        raise SpliceError(
            f"The song sings {section!r} {len(found)} time(s), so there is no number {nth}."
            f" Its sections: {names}."
        )
    return found[nth - 1]


def _names(name: str, want: str) -> bool:
    return name == want or name.startswith(want + " ")
