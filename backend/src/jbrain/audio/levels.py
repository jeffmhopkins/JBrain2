"""How even a voice clip's loudness is, and a leveler for a clone's reference clip.

A cloned voice copies its reference clip's swings in level: a phone held closer for one
sentence and farther for the next becomes a voice that gets loud and soft by itself. The
measurement is numbers only (the debug token measures a clone, it never takes the audio away).
"""

from __future__ import annotations

import io
import wave
from dataclasses import dataclass

import numpy as np

# Windows long enough to span a syllable or two, so a stop between words isn't a "swing".
_WINDOW_S = 0.4
# A window this far under the loudest one is a pause, not quiet speech.
_VOICED_BELOW_LOUDEST_DB = 30.0
_FLOOR_DB = -60.0
# Speech leveled to here sits well under clipping with room for the louder syllables.
TARGET_DB = -20.0
_PEAK_DB = -1.0
# The leveler's reach: enough to undo a phone moved from the mouth to arm's length, not enough
# to raise a whisper of room noise to speech level.
_MAX_BOOST_DB = 18.0
_MAX_CUT_DB = 12.0
_FRAME_S = 0.05
# Long enough to leave a sentence's own rise and fall alone, short enough to follow a phone
# moved between two sentences (a 1.5 s window left most of such a swing in place).
_ENVELOPE_S = 1.0
_GAIN_GLIDE_S = 0.2
_OVER_FLOOR_DB = 10.0
_HOLD_S = 0.3
_NO_PAUSE_DB = 6.0
_MIN_SPEECH_S = 0.4
_SILENT_DB = -55.0
_PAD_S = 0.15


@dataclass(frozen=True)
class Levels:
    seconds: float
    peak_db: float
    #: Voiced windows only, so a long pause doesn't read as a quiet clip.
    speech_db: float
    #: The 90th minus the 10th percentile of the voiced windows: how far the level swings.
    spread_db: float
    #: Each 0.4 s window's level, dBFS, for a look at where it swings.
    windows_db: list[float]
    clipped_pct: float


def _read(wav: bytes) -> tuple[np.ndarray, int]:
    with wave.open(io.BytesIO(wav), "rb") as w:
        rate, width, channels = w.getframerate(), w.getsampwidth(), w.getnchannels()
        frames = w.readframes(w.getnframes())
    if width != 2 or rate < 8000:
        raise ValueError("only 16-bit audio at 8 kHz or more is measured")
    pcm = np.frombuffer(frames, dtype="<i2").astype(np.float64) / 32768.0
    if channels > 1:
        pcm = pcm.reshape(-1, channels).mean(axis=1)
    return pcm, rate


def _write(pcm: np.ndarray, rate: int) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes((np.clip(pcm, -1.0, 1.0) * 32767.0).astype("<i2").tobytes())
    return out.getvalue()


def _db(x: np.ndarray | float) -> np.ndarray:
    return 20.0 * np.log10(np.maximum(np.asarray(x, dtype=np.float64), 1e-6))


def _frame_rms(pcm: np.ndarray, size: int) -> np.ndarray:
    n = max(len(pcm) // size, 1)
    framed = np.resize(pcm, n * size).reshape(n, size) if len(pcm) >= size else pcm[None, :]
    return np.sqrt(np.mean(framed**2, axis=1))


def measure(wav: bytes) -> Levels:
    pcm, rate = _read(wav)
    if len(pcm) < int(rate * _WINDOW_S):
        return Levels(0.0, _FLOOR_DB, _FLOOR_DB, 0.0, [], 0.0)
    win = np.maximum(_db(_frame_rms(pcm, int(rate * _WINDOW_S))), _FLOOR_DB)
    voiced = win[win > win.max() - _VOICED_BELOW_LOUDEST_DB]
    p10, p90 = np.percentile(voiced, [10, 90])
    return Levels(
        seconds=round(len(pcm) / rate, 2),
        peak_db=round(float(_db(np.abs(pcm).max())), 1),
        speech_db=round(float(_db(np.sqrt(np.mean(10 ** (voiced / 10))))), 1),
        spread_db=round(float(p90 - p10), 1),
        windows_db=[round(float(x), 1) for x in win],
        clipped_pct=round(float(np.mean(np.abs(pcm) >= 0.999) * 100), 2),
    )


def level(wav: bytes) -> bytes:
    """The clip with its silent ends trimmed and its speech brought to one steady level: a gain
    that follows the voice's loudness over the second around it, capped both ways, raised only
    on speech and the short gaps between its words, then a peak ceiling."""
    pcm, rate = _read(wav)
    size = int(rate * _FRAME_S)
    rms = _frame_rms(pcm, size)
    if len(pcm) < size * 4 or rms.max() <= 1e-6:
        return wav
    frame_db = _db(rms)
    # Speech is told from the room by the room's own floor alone: a phone held at arm's length
    # for one sentence puts it 15 dB under the loudest one, and that sentence is what needs
    # lifting most. A clip with no pauses at all has no floor to stand over; its loudest
    # stretch is speech.
    floor = float(np.percentile(frame_db, 10))
    speech = frame_db > min(floor + _OVER_FLOOR_DB, float(frame_db.max()) - _NO_PAUSE_DB)
    # Only digital-quiet ends go: a soft last word stays, so the clip still matches its words.
    keep = np.flatnonzero(frame_db > _SILENT_DB)
    pad = int(_PAD_S / _FRAME_S)
    lo = max(int(keep[0]) - pad, 0) if len(keep) else 0
    hi = min(int(keep[-1]) + pad + 1, len(rms)) if len(keep) else len(rms)
    pcm = pcm[lo * size : hi * size]
    frame_db, speech = frame_db[lo:hi], speech[lo:hi]
    if not speech.any():
        return wav
    # A lone rustle or click in a pause is louder than the room too: speech is only what has
    # enough of itself nearby, or the gain would lift the click to the voice's level.
    k = int(_ENVELOPE_S / _FRAME_S)
    speech &= _window_sum(speech.astype(np.float64), k) >= _MIN_SPEECH_S / _FRAME_S
    if not speech.any():
        return wav
    # The speech's own loudness around each frame, its pauses left out of the average.
    power = _window_sum(np.where(speech, 10 ** (frame_db / 10), 0.0), k)
    count = _window_sum(speech.astype(np.float64), k)
    local = np.full(len(frame_db), np.nan)
    heard = count > 0
    local[heard] = 10 * np.log10(power[heard] / count[heard])
    # A pause longer than the window keeps the gain the speech before it had.
    last = float(np.nanmedian(local))
    for i in range(len(local)):
        if np.isnan(local[i]):
            local[i] = last
        else:
            last = float(local[i])
    gain_db = np.clip(TARGET_DB - local, -_MAX_CUT_DB, _MAX_BOOST_DB)
    # A short gap between words keeps its sentence's gain, so word onsets aren't swallowed by
    # the glide; a long pause is never raised, so breath and hiss stay where they were.
    hold = int(_HOLD_S / _FRAME_S)
    near = _window_sum(speech.astype(np.float64), 2 * hold + 1) > 0
    gain_db[~near] = np.minimum(gain_db[~near], 0.0)
    gain_db = _smooth(gain_db, int(_GAIN_GLIDE_S / _FRAME_S))
    centers = (np.arange(len(gain_db)) + 0.5) * size
    out = pcm * 10 ** (np.interp(np.arange(len(pcm)), centers, gain_db) / 20)
    ceiling = 10 ** (_PEAK_DB / 20)
    peak = np.abs(out).max()
    if peak > ceiling:
        out = out * (ceiling / peak)
    return _write(out, rate)


def _window_sum(x: np.ndarray, k: int) -> np.ndarray:
    """Each element's sum over the k around it, the same length as x however short x is."""
    k = max(k, 1)
    return np.convolve(np.pad(x, (k // 2, k - 1 - k // 2)), np.ones(k), mode="valid")


def _smooth(x: np.ndarray, k: int) -> np.ndarray:
    k = max(k, 1)
    padded = np.pad(x, (k // 2, k - 1 - k // 2), mode="edge")
    return np.convolve(padded, np.ones(k) / k, mode="valid")
