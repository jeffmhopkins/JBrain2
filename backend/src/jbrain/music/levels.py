"""How loud a track is over time, and where it falls silent: what jerv reads instead of
listening (owner, 2026-12-20: a 90 s bed for a video "likely contains a lot of silence", and
nothing in the turn could tell).

ACE-Step writes a song, not a length: asked for more time than its song takes, it ends the
music early and fills the rest with near-silence, and the file's duration still says 90 s.
So a render is measured once it lands (`generate_music`, `edit_music`, a stems mix) and when a
track becomes a video's bed (`video_assets`), and the result names any silence in words.

Loudness is RMS over 100 ms windows. Silence is a window under `SILENT_UNDER_BODY_DB` below
the track's body (its 90th-percentile window, so a quiet intro does not set the bar), or under
`SILENT_FLOOR_DBFS` outright when the samples are absolute. A fade is not silence: it only
counts once it has died away. numpy only, no model.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

WINDOW_S = 0.1
# A track's body: the level most of its music sits at or under. The 90th percentile holds
# when the music is only a third of the file.
_BODY_PERCENTILE = 90.0
SILENT_UNDER_BODY_DB = 45.0
SILENT_FLOOR_DBFS = -60.0
# Silence shorter than these is a rest or a breath, not worth naming.
EDGE_MIN_S = 1.0
GAP_MIN_S = 2.0
# What is worth a warning in a render's result: a song's own last ring-out or count-in is
# shorter than these.
WARN_TAIL_S = 3.0
WARN_HEAD_S = 2.0
WARN_GAP_S = 3.0
# A sample this close to full scale is clipping.
_CLIP = 0.999
_EPS = 1e-10
_DB_FLOOR = -120.0


@dataclass(frozen=True)
class Span:
    start_s: float
    end_s: float

    @property
    def seconds(self) -> float:
        return self.end_s - self.start_s


@dataclass(frozen=True, eq=False)
class Levels:
    duration_s: float
    window_s: float
    # Each window's RMS in dB: dBFS when `absolute`, else relative to the envelope's own scale.
    db: np.ndarray
    body_db: float
    absolute: bool
    silences: tuple[Span, ...]
    peak_dbfs: float | None = None
    clipped_s: float = 0.0
    # Every window silent: read from the windows, not from the rounded spans.
    all_silent: bool = False

    @property
    def head_s(self) -> float:
        first = self.silences[0] if self.silences else None
        return first.seconds if first is not None and first.start_s <= _EPS else 0.0

    @property
    def tail_s(self) -> float:
        last = self.silences[-1] if self.silences else None
        if last is None or last.end_s < self.duration_s - self.window_s:
            return 0.0
        return last.seconds

    def body(self) -> tuple[float, float] | None:
        """Where the music has faded in and where it starts fading out (`body_span`)."""
        return body_span(self.db, self.window_s)

    @property
    def gaps(self) -> list[Span]:
        """Silences inside the music, neither its start nor its end."""
        return [
            s
            for s in self.silences
            if s.start_s > _EPS and s.end_s < self.duration_s - self.window_s
        ]

    def relative(self) -> np.ndarray:
        """Each window against the body: 0 is the track's usual level."""
        return self.db - self.body_db

    def steps(
        self, step_s: float, start_s: float = 0.0, end_s: float | None = None
    ) -> list[tuple[float, float]]:
        """`(time, dB under the body)` every `step_s` over [start_s, end_s): each step the RMS of
        its windows, so one loud hit does not hide a step that is mostly silence."""
        end = self.duration_s if end_s is None else min(end_s, self.duration_s)
        per = max(1, round(step_s / self.window_s))
        # The epsilons keep 0.3 / 0.1 from flooring to 2 and 1.1 / 0.1 from ceiling to 12.
        first = max(0, int(start_s / self.window_s + 1e-9))
        last = min(len(self.db), math.ceil(end / self.window_s - 1e-9))
        power = 10.0 ** (self.relative() / 10.0)
        out: list[tuple[float, float]] = []
        for i in range(first, last, per):
            chunk = power[i : min(i + per, last)]
            out.append((i * self.window_s, 10.0 * math.log10(float(np.mean(chunk)) + _EPS)))
        return out


# A song's body for a crossfade: where its fade-in has finished and its fade-out begins. A
# moment counts once its 1 s average is within `FADE_DB` of the level most of the music sits at
# (the 70th percentile of what isn't silence), so a quiet bar inside the song does not end it.
FADE_DB = 3.0
_FADE_PERCENTILE = 70.0
_FADE_SMOOTH_S = 1.0
# Shorter than this is no body to crossfade inside.
MIN_BODY_S = 4.0


def body_span(db: np.ndarray, window_s: float) -> tuple[float, float] | None:
    """(start, end) in seconds of the music between its fade-in and its fade-out, read from a
    loudness curve with one value per `window_s` (dB or LUFS: only differences are used).
    None when there is no body that long. A track with no fades gives about its whole length."""
    x = np.asarray(db, dtype=np.float64).reshape(-1)
    x = np.where(np.isfinite(x), x, _DB_FLOOR)
    if not x.size or window_s <= 0:
        return None
    heard = x[x > float(np.max(x)) - SILENT_UNDER_BODY_DB]
    level = float(np.percentile(heard, _FADE_PERCENTILE))
    per = max(1, round(_FADE_SMOOTH_S / window_s))
    # Edge-padded: a zero pad would read as loud next to a curve of negative dB.
    padded = np.pad(x, (per // 2, per - 1 - per // 2), mode="edge")
    smooth = np.convolve(padded, np.ones(per) / per, mode="valid")
    inside = np.flatnonzero(smooth >= level - FADE_DB)
    if not inside.size:
        return None
    start, end = float(inside[0] * window_s), float((inside[-1] + 1) * window_s)
    if end - start < MIN_BODY_S:
        return None
    return round(start, 2), round(min(end, len(x) * window_s), 2)


def measure(audio: np.ndarray, rate: int) -> Levels:
    """The levels of decoded samples, `(frames,)` or `(frames, channels)` in -1..1."""
    x = np.asarray(audio, dtype=np.float32)
    if x.ndim == 2:
        peak = float(np.max(np.abs(x))) if x.size else 0.0
        clipped = int(np.count_nonzero(np.max(np.abs(x), axis=1) >= _CLIP)) if x.size else 0
        # Power across channels, not their mean: a part out of phase between left and right
        # would cancel in a mono fold and read as silence.
        x = np.sqrt(np.mean(np.square(x, dtype=np.float64), axis=1))
    else:
        peak = float(np.max(np.abs(x))) if x.size else 0.0
        clipped = int(np.count_nonzero(np.abs(x) >= _CLIP))
    hop = max(1, round(rate * WINDOW_S))
    count = max(1, math.ceil(len(x) / hop))
    padded = np.zeros(count * hop, dtype=np.float64)
    padded[: len(x)] = x
    rms = np.sqrt(np.mean(padded.reshape(count, hop) ** 2, axis=1))
    duration = len(x) / rate if rate else 0.0
    return _levels(
        rms,
        WINDOW_S,
        duration,
        absolute=True,
        peak_dbfs=_db(peak),
        clipped_s=clipped / rate if rate else 0.0,
    )


def from_envelope(
    rms: np.ndarray, fps: float, duration_s: float, *, peak_dbfs: float | None = None
) -> Levels:
    """The levels of an RMS envelope on its own scale (`audio_data`'s 0..1 frames), pooled to
    `WINDOW_S`. Silence is judged against the body; `peak_dbfs`, the samples' own peak, also
    catches a track that is only a faint noise floor, which normalizing would lift to a body."""
    env = np.asarray(rms, dtype=np.float64).reshape(-1)
    per = max(1, round(fps * WINDOW_S))
    count = max(1, math.ceil(len(env) / per))
    padded = np.zeros(count * per, dtype=np.float64)
    padded[: len(env)] = env
    pooled = np.sqrt(np.mean(padded.reshape(count, per) ** 2, axis=1))
    quiet = peak_dbfs is not None and peak_dbfs < SILENT_FLOOR_DBFS
    return _levels(pooled, per / fps, duration_s, absolute=False, silent_outright=quiet)


def _db(value: float) -> float:
    return max(_DB_FLOOR, 20.0 * math.log10(value + _EPS))


def _levels(
    rms: np.ndarray,
    window_s: float,
    duration_s: float,
    *,
    absolute: bool,
    peak_dbfs: float | None = None,
    clipped_s: float = 0.0,
    silent_outright: bool = False,
) -> Levels:
    db = np.maximum(_DB_FLOOR, 20.0 * np.log10(rms + _EPS))
    body = float(np.percentile(db, _BODY_PERCENTILE)) if db.size else _DB_FLOOR
    floor = body - SILENT_UNDER_BODY_DB
    if absolute:
        floor = max(floor, SILENT_FLOOR_DBFS)
    silent = db < floor
    if silent_outright or body < (SILENT_FLOOR_DBFS if absolute else _DB_FLOOR + 1.0):
        silent[:] = True
    spans = _spans(silent, window_s, duration_s)
    return Levels(
        duration_s=duration_s,
        window_s=window_s,
        db=db,
        body_db=body,
        absolute=absolute,
        silences=spans,
        peak_dbfs=peak_dbfs,
        clipped_s=clipped_s,
        all_silent=bool(silent.all()),
    )


def _spans(silent: np.ndarray, window_s: float, duration_s: float) -> tuple[Span, ...]:
    out: list[Span] = []
    n = len(silent)
    i = 0
    while i < n:
        if not silent[i]:
            i += 1
            continue
        j = i
        while j < n and silent[j]:
            j += 1
        start, end = i * window_s, min(j * window_s, duration_s)
        edge = i == 0 or j == n
        if end - start >= (EDGE_MIN_S if edge else GAP_MIN_S) or (i == 0 and j == n):
            out.append(Span(round(start, 1), round(end, 1)))
        i = j
    return tuple(out)


def clock(seconds: float) -> str:
    whole = max(0.0, seconds)
    minutes, secs = divmod(whole, 60.0)
    return f"{int(minutes)}:{secs:04.1f}"


def problem(levels: Levels, *, pointer: bool = True) -> str | None:
    """The silence worth telling the owner about, as sentences for jerv, or None. `pointer`
    adds where to look closer (left off in `track_levels`' own report)."""
    if levels.all_silent:
        return (
            "The track is silent from start to end: the render produced no music. Say so and"
            " render it again (a new seed); do not use it."
        )
    said: list[str] = []
    if levels.tail_s >= WARN_TAIL_S:
        ends = levels.duration_s - levels.tail_s
        said.append(
            f"The music stops at {clock(ends)}: the last {levels.tail_s:.0f} s of the"
            f" {levels.duration_s:.0f} s file are silence"
        )
    if levels.head_s >= WARN_HEAD_S:
        said.append(f"the first {levels.head_s:.1f} s are silence")
    gaps = [g for g in levels.gaps if g.seconds >= WARN_GAP_S]
    if gaps:
        shown = ", ".join(f"{clock(g.start_s)}-{clock(g.end_s)}" for g in gaps[:4])
        more = f" and {len(gaps) - 4} more" if len(gaps) > 4 else ""
        said.append(f"it goes silent inside at {shown}{more}")
    if not said:
        return None
    text = "Silence check: " + "; ".join(said) + "."
    text += (
        " Tell the owner, and don't use the silent part as music: trim to the music, or render"
        " again (a new seed; a shorter length if the song ran out before its time)."
    )
    return text + (" track_levels shows the loudness over time." if pointer else "")


def brief(levels: Levels) -> str | None:
    """A few words for a result row when there is silence worth a warning."""
    if levels.all_silent:
        return "silent"
    if levels.tail_s >= WARN_TAIL_S:
        return f"silent after {clock(levels.duration_s - levels.tail_s)[:-2]}"
    if levels.head_s >= WARN_HEAD_S or any(g.seconds >= WARN_GAP_S for g in levels.gaps):
        return "has silence"
    return None


def report(
    levels: Levels, *, step_s: float, start_s: float = 0.0, end_s: float | None = None
) -> str:
    """The loudness timeline and every silence, for `track_levels`."""
    lines: list[str] = []
    if levels.absolute:
        head = f"Body (usual level) {levels.body_db:.1f} dBFS"
        if levels.peak_dbfs is not None:
            head += f", peak {levels.peak_dbfs:.1f} dBFS"
        if levels.clipped_s > 0:
            head += f", {levels.clipped_s * 1000:.0f} ms of clipped samples"
        lines.append(head + ".")
    if levels.all_silent:
        lines.append("Silent from start to end.")
    elif levels.silences:
        rows = []
        for s in levels.silences:
            where = (
                "start"
                if s.start_s <= _EPS
                else "end"
                if s.end_s >= levels.duration_s - levels.window_s
                else "inside"
            )
            rows.append(f"{clock(s.start_s)}-{clock(s.end_s)} ({s.seconds:.1f} s, {where})")
        lines.append("Silent: " + "; ".join(rows) + ".")
        last = levels.duration_s - levels.tail_s
        lines.append(f"Music from {clock(levels.head_s)} to {clock(last)}.")
    else:
        lines.append("No silence: sound from start to end.")
    lines.append(
        f"Loudness every {step_s:g} s, in dB against the body (0 is its usual level, -10 is"
        f" clearly quieter, -{SILENT_UNDER_BODY_DB:g} or lower is silence):"
    )
    for t, db in levels.steps(step_s, start_s, end_s):
        shown = max(db, -99.0)
        bar = "#" * max(0, round((shown + 48.0) / 3.0))
        lines.append(f"{clock(t)} {shown:+5.0f} {bar}")
    return "\n".join(lines)
