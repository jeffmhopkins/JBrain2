"""The music loop toolkit (docs/plans/MUSIC_GEN_PLAN.md, M2): turn a rendered track into a
seamless loop with no model and no GPU.

The loop is a whole number of bars at the track's own tempo, so it repeats on the beat. The
join is hidden with a level-holding crossfade: the audio that followed the loop's last bar in
the original track is faded out over the loop's first beat while the loop's own opening fades
in, so the sample after the wrap is the one the band actually played next. Bar-aligned starts
are tried and the one whose seam scores best is kept.

A generated track ramps in and, near its end, fades out: a loop that took in either would die
away and swell back at every repeat, which reads as a fade-out and a fade-in, not a loop (owner,
2026-12-14). So the cut is drawn from the track's body, the stretch between its first and last
beats within `BODY_DB` of its sustained level, and a loop whose first or last bar still sits
well under its own middle is scored as a fade.

The seam score compares what a listener hears either side of the join: the loop's last moment
against the first moment after the crossfade (a level jump in dB and a spectral jump), plus the
sample step at the wrap itself (a click), plus that fade. Repainting a bad seam with the model
is M3; here a bad score is reported, not fixed.

Loops are written as FLAC: MP3 pads every file with encoder delay, which a looping player hears
as a gap at each repeat, and FLAC is sample-exact.
"""

from __future__ import annotations

import io
import math
from dataclasses import dataclass, replace

import numpy as np
import soundfile as sf

LOOP_MEDIA_TYPE = "audio/flac"

# The intro and the outro are where a generated track ramps in and fades out; a loop drawn from
# them would swell or die at every repeat, so a loop starts at least this many bars in and ends
# this many bars before the end.
HEAD_BARS = 1.0
TAIL_BARS = 0.5
# Musical phrases come in fours: an unasked-for loop length is a multiple of four bars when the
# track is long enough, so it does not end mid-phrase.
PHRASE_BARS = 4
MAX_CANDIDATES = 64
# A stretch this far under the track's sustained level (its 70th-percentile bar) is ramp or
# fade. Levels are taken a bar at a time, so a quiet beat inside a phrase does not end the body.
BODY_DB = 3.0
_BODY_PERCENTILE = 70.0
# What a new track rendered for a loop carries around it: ACE-Step writes a song, with an intro
# that builds and an ending that fades over several seconds, so the margins are in seconds as
# well as bars.
RENDER_HEAD_S = 8.0
RENDER_TAIL_S = 14.0
# Measured on the box (2026-12-14, the owner's 30 s ambient loop re-rendered): a 40 s track's
# music ended near 20 s, and a 60 s one wound down from ~33 s and fell silent near 50 s. So a
# track for a loop is sized for its body to be at most 60% of it, and never under 45 s.
RENDER_BODY_FRACTION = 0.6
RENDER_MIN_S = 45.0
_MAX_CROSSFADE_S = 1.5
_MIN_CROSSFADE_S = 0.05
_SCORE_WINDOW_S = 0.25
_BANDS = 24
# What "seamless" means for the scorer: under a 3 dB level step, a spectral jump under 0.6 past
# the music's own motion (the mean absolute difference of normalized log band energies, less
# that between neighbouring windows either side) and a wrap step under 6 times the local
# sample-to-sample motion. Tuned on synthetic tones, noise, swells and a change of timbre
# (tests/unit/test_music_loop.py).
LEVEL_OK_DB = 3.0
SPECTRAL_OK = 0.6
CLICK_OK = 6.0
# How far the loop's first or last two beats may sit under its own middle before it reads as a
# fade. Above `BODY_DB`, so a loop drawn wholly from the body never scores as one by its edges.
FADE_OK_DB = 3.5
_FADE_BEATS = 2
# Bars quieter than this are silence (a track that ended early), left out of the level a body
# is measured against, or a mostly silent track would call its silence the body.
_SILENT_DB = -60.0
_EPS = 1e-9


class LoopError(ValueError):
    """Why a loop cannot be made from this audio; the message is a sentence for a person."""


@dataclass(frozen=True)
class SeamScore:
    level_db: float
    spectral: float
    click: float
    fade_db: float = 0.0

    @property
    def ok(self) -> bool:
        return (
            self.level_db < LEVEL_OK_DB
            and self.spectral < SPECTRAL_OK
            and self.click < CLICK_OK
            and self.fade_db < FADE_OK_DB
        )

    @property
    def cost(self) -> float:
        """One number to rank candidate seams by: each part over its own threshold."""
        return (
            self.level_db / LEVEL_OK_DB
            + self.spectral / SPECTRAL_OK
            + self.click / CLICK_OK
            + self.fade_db / FADE_OK_DB
        )


@dataclass(frozen=True)
class Loop:
    audio: np.ndarray  # (frames, channels) float32
    rate: int
    bars: int
    start_s: float
    score: SeamScore

    @property
    def seconds(self) -> float:
        return len(self.audio) / self.rate


def bar_frames(bpm: float, beats_per_bar: int, rate: int) -> float:
    """One bar in frames. Kept fractional: rounding per bar would drift off the beat over a
    long loop, so only the loop's total length is rounded."""
    if bpm <= 0 or beats_per_bar <= 0 or rate <= 0:
        raise LoopError("tempo, beats per bar and sample rate must all be positive.")
    return beats_per_bar * 60.0 / bpm * rate


def max_bars(frames: int, bar: float, crossfade: int) -> int:
    """The most whole bars a loop can hold, leaving the intro, the outro and the crossfade."""
    # Two frames of slack: the starts and lengths below are rounded to whole frames.
    room = frames - crossfade - (HEAD_BARS + TAIL_BARS) * bar - 2
    return max(0, math.floor(room / bar + _EPS))


def pick_bars(available: int, wanted: int | None) -> int:
    """The loop's length in bars: the asked-for count, or the longest whole phrase that fits."""
    if available < 1:
        raise LoopError("The track is too short to hold a single bar after its intro and outro.")
    if wanted is not None:
        if wanted < 1:
            raise LoopError("A loop needs at least one bar.")
        if wanted > available:
            raise LoopError(
                f"The track holds at most {available} bar{'s' if available != 1 else ''} of loop"
                f" at this tempo; ask for {available} or fewer, or use a longer track."
            )
        return wanted
    return available - available % PHRASE_BARS if available >= PHRASE_BARS else available


def crossfade_frames(bpm: float, rate: int) -> int:
    """One beat, bounded: long enough to hide the join, short enough not to smear a phrase."""
    beat_s = 60.0 / bpm
    return round(min(_MAX_CROSSFADE_S, max(_MIN_CROSSFADE_S, beat_s)) * rate)


def _render_core(bars: int, bpm: float, beats_per_bar: int) -> tuple[float, float]:
    """(the intro, the loop, a bar of slack and the crossfade; the least ending after them)."""
    bar_s = beats_per_bar * 60.0 / bpm
    crossfade_s = min(_MAX_CROSSFADE_S, max(_MIN_CROSSFADE_S, 60.0 / bpm))
    head = max(HEAD_BARS * bar_s, RENDER_HEAD_S)
    return head + (bars + 1) * bar_s + crossfade_s, max(TAIL_BARS * bar_s, RENDER_TAIL_S)


def least_render_seconds(bars: int, bpm: float, beats_per_bar: int) -> float:
    """The shortest track that can hold `bars` of loop clear of its intro and its ending."""
    core, tail = _render_core(bars, bpm, beats_per_bar)
    return max(RENDER_MIN_S, core + tail)


def render_seconds(bars: int, bpm: float, beats_per_bar: int, cap: float) -> float:
    """How long to render a track for `bars` of loop: long enough that the loop sits in its
    body, within `cap` (the longest track the box renders). A very long loop gets the least
    that holds it, and the body score says whether that was enough."""
    core, _ = _render_core(bars, bpm, beats_per_bar)
    ideal = max(least_render_seconds(bars, bpm, beats_per_bar), core / RENDER_BODY_FRACTION)
    return min(cap, ideal)


def beat_levels(audio: np.ndarray, rate: int, bpm: float) -> np.ndarray:
    """The level of each whole beat, in dB."""
    mono = _mono(audio if audio.ndim == 2 else audio[:, None])
    beat = 60.0 / bpm * rate
    count = int(len(mono) / beat)
    edges = [round(i * beat) for i in range(count + 1)]
    pairs = zip(edges, edges[1:], strict=False)
    return np.array([20.0 * math.log10(_rms(mono[a:b])) for a, b in pairs])


def body_bounds(levels: np.ndarray, beat: float, beats_per_bar: int) -> tuple[int, int]:
    """(first, end) frames of the track's body: from its first bar within `BODY_DB` of its
    sustained level to the end of its last such bar, bars counted from the track's start."""
    bars = len(levels) // beats_per_bar
    if bars == 0:
        return 0, 0
    per_bar = levels[: bars * beats_per_bar].reshape(bars, beats_per_bar).mean(axis=1)
    sounding = per_bar[per_bar > _SILENT_DB]
    if len(sounding) == 0:
        return 0, round(len(levels) * beat)
    loud = per_bar >= np.percentile(sounding, _BODY_PERCENTILE) - BODY_DB
    first = int(np.argmax(loud))
    last = len(loud) - 1 - int(np.argmax(loud[::-1]))
    return round(first * beats_per_bar * beat), round((last + 1) * beats_per_bar * beat)


def fade_db(levels: np.ndarray, first_beat: int, beats: int, beats_per_bar: int) -> float:
    """How far the loop's quieter end (its first or last two beats) sits under its middle."""
    span = levels[first_beat : first_beat + beats]
    if len(span) < 2 * max(beats_per_bar, _FADE_BEATS):
        return 0.0
    middle = float(np.median(span))
    head = float(np.mean(span[:_FADE_BEATS]))
    tail = float(np.mean(span[-_FADE_BEATS:]))
    return round(max(0.0, middle - min(head, tail)), 3)


def _mono(audio: np.ndarray) -> np.ndarray:
    return audio.mean(axis=1) if audio.ndim == 2 else audio


def _rms(x: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.square(x)) + _EPS))


def _log_spectrum(x: np.ndarray) -> np.ndarray:
    """Log energy in log-spaced bands, normalized to sum to one: banded so one window of noise
    reads as steady (single FFT bins scatter wildly), normalized so the score measures a
    change of timbre, not of level (the level part has its own number)."""
    power = np.square(np.abs(np.fft.rfft(x * np.hanning(len(x)))))
    edges = np.unique(np.geomspace(1, len(power), _BANDS + 1).astype(int))
    bands = np.add.reduceat(power, edges[:-1])
    return np.log(bands / (bands.sum() + _EPS) + _EPS)


def _spectral_jump(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.mean(np.abs(_log_spectrum(a) - _log_spectrum(b))))


def _window(rate: int, length: int, crossfade: int) -> int:
    # Two windows either side of the join: the seam's own and the one next to it.
    return max(32, min(round(_SCORE_WINDOW_S * rate), (length - crossfade) // 4))


def score_seam(loop: np.ndarray, rate: int, crossfade: int) -> SeamScore:
    """Score the join of a loop as it wraps from its last frame back to its first."""
    if loop.ndim == 1:
        loop = loop[:, None]
    window = _window(rate, len(loop), crossfade)
    mono = _mono(loop)
    before = mono[-window:]
    after = mono[crossfade : crossfade + window]
    earlier = mono[-2 * window : -window]
    later = mono[crossfade + window : crossfade + 2 * window]
    # The crossfade itself is measured too: a swell or a dip inside it is heard at every repeat
    # even when the two sides of it match.
    blend = mono[:crossfade] if crossfade else after
    level_db = max(
        abs(20.0 * math.log10(_rms(before) / _rms(after))),
        abs(20.0 * math.log10(_rms(blend) / _rms(after))),
    )
    # Music changes timbre from one quarter second to the next anyway: what the join adds is its
    # jump past the music's own motion either side of it (a steady tone or noise moves by ~0).
    jump = _spectral_jump(before, after)
    motion = (_spectral_jump(earlier, before) + _spectral_jump(after, later)) / 2.0
    spectral = max(0.0, jump - motion)
    # The wrap step against how much the signal moves per sample just before it, per channel:
    # a sine cut mid-cycle jumps far further than it ever moves from one sample to the next.
    step = np.abs(loop[0] - loop[-1])
    motion = np.median(np.abs(np.diff(loop[-window:], axis=0)), axis=0) + 1e-6
    click = float(np.max(step / motion))
    return SeamScore(
        level_db=round(level_db, 3), spectral=round(spectral, 4), click=round(click, 3)
    )


def _blend_head(audio: np.ndarray, start: int, length: int, crossfade: int) -> np.ndarray:
    """The loop's first `crossfade` frames: its own opening fading in over the audio that
    followed its last bar, fading out.

    Plain sin/cos gains hold the level only for unrelated signals; a good loop point is one
    where the two ARE alike, and there they would sum to a +3 dB swell (and clip a hot master).
    So the gains are normalized by the two signals' correlation r: equal power at r = 0,
    equal gain at r = 1, and the summed level held flat across the range. Opposed signals
    (r < 0) would dip in the middle, so they are lifted the same way; r stops at -0.9 so the
    normalizer never nears zero."""
    head = audio[start : start + crossfade]
    tail = audio[start + length : start + length + crossfade]
    a, b = _mono(head), _mono(tail)
    r = float(np.dot(a, b) / (np.sqrt(np.dot(a, a) * np.dot(b, b)) + _EPS))
    r = min(1.0, max(-0.9, r))
    t = (np.arange(crossfade, dtype=np.float64) + 0.5) / crossfade
    g_in, g_out = np.sin(t * np.pi / 2), np.cos(t * np.pi / 2)
    norm = np.sqrt(g_in**2 + g_out**2 + 2 * r * g_in * g_out)
    return head * (g_in / norm)[:, None] + tail * (g_out / norm)[:, None]


def make_loop(
    audio: np.ndarray,
    rate: int,
    *,
    bpm: float,
    beats_per_bar: int,
    bars: int | None = None,
) -> Loop:
    """The best-seamed loop of whole bars in `audio` ((frames, channels) float), drawn from the
    track's body where it fits there."""
    if audio.ndim == 1:
        audio = audio[:, None]
    bar = bar_frames(bpm, beats_per_bar, rate)
    beat = bar / beats_per_bar
    crossfade = crossfade_frames(bpm, rate)
    levels = beat_levels(audio, rate, bpm)
    body_lo, body_hi = body_bounds(levels, beat, beats_per_bar)
    lo = max(round(HEAD_BARS * bar), body_lo)
    hi = min(len(audio) - round(TAIL_BARS * bar), body_hi)
    # Bars the body holds after the first bar line inside it, past its crossfade.
    first_bar = math.ceil(lo / bar - _EPS)
    in_body = max(0, math.floor((hi - crossfade - 2 - first_bar * bar) / bar + _EPS))
    whole = max_bars(len(audio), bar, crossfade)
    # Unasked, the loop is the longest phrase the body holds; asked, any length the track does.
    count = pick_bars(in_body, None) if bars is None and in_body >= 1 else pick_bars(whole, bars)
    length = round(count * bar)
    if count <= in_body:
        starts = [
            start
            for start in (round((first_bar + k) * bar) for k in range(MAX_CANDIDATES))
            if start + length + crossfade <= hi
        ]
    else:
        # Longer than the body: the old margins, and the fade score says what it costs.
        latest = len(audio) - round(TAIL_BARS * bar) - crossfade - length
        starts = [
            start
            for start in (round((HEAD_BARS + k) * bar) for k in range(MAX_CANDIDATES))
            if start <= latest
        ]
    window = _window(rate, length, crossfade)
    beats = count * beats_per_bar

    def seam(start: int) -> SeamScore:
        # Only the frames the scorer reads: the blended head, the plain audio after it, and
        # the loop's last moment. A full copy per candidate would cost a track's size each.
        view = np.concatenate(
            [
                _blend_head(audio, start, length, crossfade),
                audio[start + crossfade : start + crossfade + 2 * window],
                audio[start + length - 2 * window : start + length],
            ]
        )
        score = score_seam(view, rate, crossfade)
        fade = fade_db(levels, round(start / beat), beats, beats_per_bar)
        return replace(score, fade_db=fade)

    scored = [(seam(start), start) for start in starts]
    score, start = min(scored, key=lambda pair: pair[0].cost)
    out = audio[start : start + length].copy()
    out[:crossfade] = _blend_head(audio, start, length, crossfade)
    return Loop(out.astype(np.float32, copy=False), rate, count, start / rate, score)


def decode(data: bytes) -> tuple[np.ndarray, int]:
    """A track's bytes (MP3, FLAC, WAV, Ogg) as (frames, channels) float32 and its rate."""
    try:
        audio, rate = sf.read(io.BytesIO(data), dtype="float32", always_2d=True)
    except (sf.LibsndfileError, RuntimeError) as exc:
        raise LoopError("That audio could not be decoded.") from exc
    return audio, int(rate)


def encode_flac(audio: np.ndarray, rate: int) -> bytes:
    out = io.BytesIO()
    sf.write(out, np.clip(audio, -1.0, 1.0), rate, format="FLAC", subtype="PCM_16")
    return out.getvalue()
