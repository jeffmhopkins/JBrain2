"""16 kHz mono 16-bit PCM, the one shape the box's ears work in (docs/plans/DOOR_TALK_PLAN.md).

Parakeet and the CED tagger both want 16 kHz mono, and a camera's microphone is read straight
into it by ffmpeg, so every listener here holds plain s16le bytes and only wraps them in a WAV
header at the edge (an upload to `tts-stt`, a clip parked for the camera's speaker).
"""

from __future__ import annotations

import io
import math
import wave

import numpy as np

RATE = 16000
SAMPLE_BYTES = 2
# Below this an RMS is silence for every purpose here; keeps log10 off zero.
FLOOR_DBFS = -96.0
_FULL_SCALE = 32768.0


class AudioError(ValueError):
    """A clip this module cannot read: not a WAV, or not PCM it knows."""


def wav_bytes(pcm: bytes, rate: int = RATE) -> bytes:
    """Mono s16le `pcm` as a WAV file."""
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(SAMPLE_BYTES)
        w.setframerate(rate)
        w.writeframes(pcm[: len(pcm) - len(pcm) % SAMPLE_BYTES])
    return out.getvalue()


def read_wav(data: bytes) -> tuple[np.ndarray, int]:
    """A 16-bit PCM WAV's samples, mixed down to mono int16, and its rate."""
    try:
        with wave.open(io.BytesIO(data), "rb") as w:
            channels, width, rate = w.getnchannels(), w.getsampwidth(), w.getframerate()
            frames = w.readframes(w.getnframes())
    except (wave.Error, EOFError) as exc:
        raise AudioError(f"not a WAV clip: {exc}") from None
    if width != SAMPLE_BYTES or channels < 1 or rate <= 0:
        raise AudioError("only 16-bit PCM WAV is read here")
    samples = np.frombuffer(frames[: len(frames) - len(frames) % (width * channels)], "<i2")
    if channels > 1:
        samples = samples.reshape(-1, channels).mean(axis=1).astype(np.int16)
    return samples, rate


def resample(samples: np.ndarray, rate_in: int, rate_out: int = RATE) -> np.ndarray:
    """Linear resampling: speech for a tagger and a recognizer, not music, so no filter."""
    if rate_in == rate_out or samples.size == 0:
        return samples.astype(np.int16, copy=False)
    n = max(1, round(samples.size * rate_out / rate_in))
    at = np.linspace(0, samples.size - 1, n)
    return np.interp(at, np.arange(samples.size), samples).astype(np.int16)


def to_pcm16k(wav: bytes) -> bytes:
    """Any 16-bit WAV as 16 kHz mono s16le."""
    samples, rate = read_wav(wav)
    return resample(samples, rate).astype("<i2").tobytes()


def samples_of(pcm: bytes) -> np.ndarray:
    return np.frombuffer(pcm[: len(pcm) - len(pcm) % SAMPLE_BYTES], "<i2")


def rms_dbfs(pcm: bytes) -> float:
    s = samples_of(pcm).astype(np.float64)
    if s.size == 0:
        return FLOOR_DBFS
    rms = math.sqrt(float(np.mean(s * s))) / _FULL_SCALE
    return max(FLOOR_DBFS, 20 * math.log10(rms)) if rms > 0 else FLOOR_DBFS


def peak_dbfs(pcm: bytes) -> float:
    s = samples_of(pcm)
    if s.size == 0:
        return FLOOR_DBFS
    peak = float(np.max(np.abs(s.astype(np.int32)))) / _FULL_SCALE
    return max(FLOOR_DBFS, 20 * math.log10(peak)) if peak > 0 else FLOOR_DBFS


def duration_s(pcm: bytes, rate: int = RATE) -> float:
    return len(pcm) // SAMPLE_BYTES / rate


def wav_duration_s(wav: bytes) -> float:
    samples, rate = read_wav(wav)
    return samples.size / rate
