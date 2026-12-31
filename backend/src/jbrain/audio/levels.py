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
# The leveler's reach: enough to undo a phone moved a hand's width, not enough to raise breath
# and room noise to speech level.
_MAX_BOOST_DB = 12.0
_MAX_CUT_DB = 12.0
_FRAME_S = 0.05
_SMOOTH_S = 0.3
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
    if width != 2:
        raise ValueError("only 16-bit audio is measured")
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
    if len(pcm) == 0:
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
    """The clip with its silent ends trimmed and its speech brought to one steady level: a slow
    gain that follows the voice's envelope, capped both ways, then a peak ceiling."""
    pcm, rate = _read(wav)
    size = max(int(rate * _FRAME_S), 1)
    rms = _frame_rms(pcm, size)
    if len(pcm) < size or rms.max() <= 1e-6:
        return wav
    frame_db = _db(rms)
    voiced = frame_db > frame_db.max() - _VOICED_BELOW_LOUDEST_DB
    # Trim to the first and last voiced frame, keeping a breath of room either side.
    idx = np.flatnonzero(voiced)
    pad = int(_PAD_S / _FRAME_S)
    lo, hi = max(int(idx[0]) - pad, 0), min(int(idx[-1]) + pad + 1, len(rms))
    pcm = pcm[lo * size : hi * size]
    frame_db, voiced = frame_db[lo:hi], voiced[lo:hi]
    # The voice's envelope, carried through pauses so a gap isn't boosted like quiet speech.
    env = np.copy(frame_db)
    last = float(np.median(frame_db[voiced]))
    for i in range(len(env)):
        if voiced[i]:
            last = float(env[i])
        else:
            env[i] = last
    k = max(int(_SMOOTH_S / _FRAME_S), 1)
    kernel = np.ones(k) / k
    env = np.convolve(np.pad(env, (k // 2, k - 1 - k // 2), mode="edge"), kernel, mode="valid")
    gain_db = np.clip(TARGET_DB - env, -_MAX_CUT_DB, _MAX_BOOST_DB)
    centers = (np.arange(len(gain_db)) + 0.5) * size
    gain = 10 ** (np.interp(np.arange(len(pcm)), centers, gain_db) / 20)
    out = pcm * gain
    ceiling = 10 ** (_PEAK_DB / 20)
    peak = np.abs(out).max()
    if peak > ceiling:
        out = out * (ceiling / peak)
    return _write(out, rate)
