"""The music loop toolkit (docs/plans/MUSIC_GEN_PLAN.md, M2): turn a rendered track into a
seamless loop with no model and no GPU.

The loop is a whole number of bars at the track's own tempo, so it repeats on the beat. The
join is hidden with a level-holding crossfade: the audio that followed the loop's last bar in
the original track is faded out over the loop's first beat while the loop's own opening fades
in, so the sample after the wrap is the one the band actually played next. Bar-aligned starts
are tried and the one whose seam scores best is kept.

The seam score compares what a listener hears either side of the join: the loop's last moment
against the first moment after the crossfade (a level jump in dB and a spectral jump), plus the
sample step at the wrap itself (a click). Repainting a bad seam with the model is M3; here a bad
score is reported, not fixed.

Loops are written as FLAC: MP3 pads every file with encoder delay, which a looping player hears
as a gap at each repeat, and FLAC is sample-exact.
"""

from __future__ import annotations

import io
import math
from dataclasses import dataclass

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
MAX_CANDIDATES = 16
_MAX_CROSSFADE_S = 1.5
_MIN_CROSSFADE_S = 0.05
_SCORE_WINDOW_S = 0.25
_BANDS = 24
# What "seamless" means for the scorer: under a 3 dB level step, a spectral jump under 0.6 (the
# mean absolute difference of normalized log band energies) and a wrap step under 6 times the
# local sample-to-sample motion. Tuned on synthetic tones, noise, swells and a change of timbre
# (tests/unit/test_music_loop.py).
LEVEL_OK_DB = 3.0
SPECTRAL_OK = 0.6
CLICK_OK = 6.0
_EPS = 1e-9


class LoopError(ValueError):
    """Why a loop cannot be made from this audio; the message is a sentence for a person."""


@dataclass(frozen=True)
class SeamScore:
    level_db: float
    spectral: float
    click: float

    @property
    def ok(self) -> bool:
        return self.level_db < LEVEL_OK_DB and self.spectral < SPECTRAL_OK and self.click < CLICK_OK

    @property
    def cost(self) -> float:
        """One number to rank candidate seams by: each part over its own threshold."""
        return self.level_db / LEVEL_OK_DB + self.spectral / SPECTRAL_OK + self.click / CLICK_OK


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


def _window(rate: int, length: int, crossfade: int) -> int:
    return max(32, min(round(_SCORE_WINDOW_S * rate), (length - crossfade) // 2))


def score_seam(loop: np.ndarray, rate: int, crossfade: int) -> SeamScore:
    """Score the join of a loop as it wraps from its last frame back to its first."""
    if loop.ndim == 1:
        loop = loop[:, None]
    window = _window(rate, len(loop), crossfade)
    mono = _mono(loop)
    before = mono[-window:]
    after = mono[crossfade : crossfade + window]
    # The crossfade itself is measured too: a swell or a dip inside it is heard at every repeat
    # even when the two sides of it match.
    blend = mono[:crossfade] if crossfade else after
    level_db = max(
        abs(20.0 * math.log10(_rms(before) / _rms(after))),
        abs(20.0 * math.log10(_rms(blend) / _rms(after))),
    )
    spectral = float(np.mean(np.abs(_log_spectrum(before) - _log_spectrum(after))))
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
    """The best-seamed loop of whole bars in `audio` ((frames, channels) float)."""
    if audio.ndim == 1:
        audio = audio[:, None]
    bar = bar_frames(bpm, beats_per_bar, rate)
    crossfade = crossfade_frames(bpm, rate)
    count = pick_bars(max_bars(len(audio), bar, crossfade), bars)
    length = round(count * bar)
    latest = len(audio) - round(TAIL_BARS * bar) - crossfade - length
    # max_bars leaves room for the first bar line past the intro, so this is never empty.
    starts = [
        start
        for start in (round((HEAD_BARS + k) * bar) for k in range(MAX_CANDIDATES))
        if start <= latest
    ]
    window = _window(rate, length, crossfade)

    def seam(start: int) -> SeamScore:
        # Only the frames the scorer reads: the blended head, the plain audio after it, and
        # the loop's last moment. A full copy per candidate would cost a track's size each.
        view = np.concatenate(
            [
                _blend_head(audio, start, length, crossfade),
                audio[start + crossfade : start + crossfade + window],
                audio[start + length - window : start + length],
            ]
        )
        return score_seam(view, rate, crossfade)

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
