"""Audio as data a rendered page can read (docs/plans/HTML_VIDEO_PLAN.md §4).

Nothing plays during a render, so a page cannot analyze its soundtrack live. The api analyzes
each track once, beforehand: per-frame loudness, an onset envelope and 16 bands for
audio-reactive motion, and beat and downbeat times for cuts. `to_js` writes the result as
`audio/audio-data.js`, which sets `window.__audio`; the vendored `jb_audio.js` turns that into
HyperFrames' own `__hfAudio` shape. numpy only: no librosa, no model.

Beats come from a 100 Hz onset envelope rather than the 30 fps frames: a video frame is 33 ms
wide, and a cut that lands a frame late on a kick is visible.
"""

from __future__ import annotations

import base64
import io
import json
import math
import re
import shutil
import subprocess
import tempfile
import wave
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from jbrain.media import INPUT_PROTOCOLS, run_media_proc
from jbrain.music.loop import beat_levels

RATE = 44100
# A video's own ceiling (the sidecar's 900 s). Analysis is chunked, so memory grows with the
# samples alone: 900 s of mono float32 is ~160 MB, its 16-bit decode ~80 MB more.
MAX_SECONDS = 900.0
# §7: 100 MB per audio file, checked before ffmpeg is asked to read it.
MAX_BYTES = 100 * 1024 * 1024
WINDOW = 4096
BAND_COUNT = 16
BAND_LOW_HZ = 30.0
BAND_HIGH_HZ = 16000.0
BPM_MIN = 70.0
BPM_MAX = 180.0
BEATS_PER_BAR = 4
# Fewer bars than this cannot tell an accent pattern from chance.
MIN_BARS = 4
# The downbeat confidence at or above which a bar's first beat is trusted: narration starts on
# the bars only above it. Recipes cut on the bar grid either way, since every bar line, right
# phase or not, falls on a beat.
DOWNBEAT_TRUST = 0.5

# Where T2's project builder puts the two files (docs: v1 contract, "Project layout").
AUDIO_DATA_PATH = "audio/audio-data.js"
JB_AUDIO_PATH = "vendor/jb-audio.js"
# The V4 helper library: shipped in every project, track or not, since its drawers fall back to
# a synthetic motion without one. The page loads it itself; nothing injects its script tag.
JB_FX_PATH = "vendor/jb-fx.js"

_DECODE_TIMEOUT_S = 180.0
_ONSET_HOP = 441  # 10 ms: beat times need finer steps than a 33 ms video frame
_ONSET_FPS = RATE / _ONSET_HOP
_ONSET_WINDOW = 1024
# A band (or rms, or onset) normalizes to its own 98th percentile so one transient cannot
# flatten the whole track, but never to less than this fraction of the loudest band's: an
# MP3's empty top band would otherwise blow its encoder noise up to full scale.
_PERCENTILE = 98.0
_FLOOR = 1e-3
_SILENT_PEAK = 10 ** (-60 / 20)
# The tempo prior: a log-normal around 120 BPM (or the hint) that breaks the tie between a
# tempo and its double, which autocorrelation alone scores alike.
_PRIOR_CENTER = 120.0
_PRIOR_OCTAVES = 1.0
_HINT_PRIOR_OCTAVES = 0.5
# Below this normalized autocorrelation the envelope has no pulse worth calling a tempo.
_MIN_PULSE = 0.05
# Ellis's beat-tracking tightness: how hard a beat interval is held to the period.
_TIGHTNESS = 100.0
_TRIM = 0.5


class AudioDataError(ValueError):
    """Why this audio cannot be analyzed; the message is a sentence for a person."""


class AudioTooLongError(AudioDataError):
    """The audio is longer than any video: another format would not help, a shorter cut would."""


def _too_long() -> AudioTooLongError:
    return AudioTooLongError(f"The audio is over {MAX_SECONDS / 60:g} minutes.")


@dataclass(frozen=True, eq=False)
class AudioAnalysis:
    duration_s: float
    fps: int
    bpm: float  # 0.0 when the audio has no pulse (silence, speech)
    beats: list[float]
    downbeats: list[float]
    downbeat_confidence: float
    rms: np.ndarray  # (frames,), 0..1, frame i at i / fps seconds
    onset: np.ndarray  # (frames,), 0..1
    bands: np.ndarray  # (frames, BAND_COUNT), 0..1, low to high
    band_edges_hz: tuple[float, ...]
    # The samples' own peak, which the normalized envelopes no longer carry; None when unknown.
    peak_dbfs: float | None = None

    @property
    def frames(self) -> int:
        return len(self.rms)

    def track_fields(self) -> dict[str, object]:
        """The analysis part of the asset manifest's `track` entry."""
        return {
            "duration_s": round(self.duration_s, 3),
            "bpm": round(self.bpm, 2),
            "beats": self.beats,
            "downbeats": self.downbeats,
            "downbeat_confidence": round(self.downbeat_confidence, 3),
        }


# ---- decode ------------------------------------------------------------------------------


def _decode_cmd(src: Path, *, rate: int = RATE, fmt: str = "s16le") -> list[str]:
    # One second past the cap, so a track over it is seen as over it rather than cut to fit.
    return [
        "ffmpeg",
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        *INPUT_PROTOCOLS,
        "-i",
        str(src),
        "-t",
        f"{MAX_SECONDS + 1:g}",
        "-vn",
        "-ac",
        "1",
        "-ar",
        str(rate),
        "-f",
        fmt,
        "-acodec",
        "pcm_s16le",
        "pipe:1",
    ]


def _check_input(audio: bytes | Path) -> None:
    if isinstance(audio, Path):
        try:
            size = audio.stat().st_size
        except OSError:
            raise AudioDataError("The audio file is no longer stored.") from None
    else:
        size = len(audio)
    if not size:
        raise AudioDataError("The audio file is empty.")
    if size > MAX_BYTES:
        raise AudioDataError("The audio file is over 100 MB.")
    if shutil.which("ffmpeg") is None:
        raise AudioDataError("This box has no ffmpeg to decode audio with.")


def _pcm(code: int | None, out: bytes, err: bytes) -> np.ndarray:
    if code != 0:
        why = err.decode("utf-8", "replace").strip()[-200:]
        raise AudioDataError(f"ffmpeg could not read the audio: {why}")
    return np.frombuffer(out[: len(out) // 2 * 2], dtype="<i2").astype(np.float32) / 32768.0


def decode(audio: bytes) -> np.ndarray:
    """`audio` as mono float32 at `RATE`. Blocking: run it off the event loop, or use
    `decode_async`, which a canceled job can kill."""
    _check_input(audio)
    with tempfile.TemporaryDirectory(prefix="jbrain-audio-") as tmp:
        # A file rather than a pipe: MP4/M4A keep their index at the end.
        src = Path(tmp) / "track"
        src.write_bytes(audio)
        try:
            proc = subprocess.run(  # noqa: S603 - an argv list; the path is ours
                _decode_cmd(src), capture_output=True, timeout=_DECODE_TIMEOUT_S, check=False
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise AudioDataError(f"ffmpeg did not finish: {type(exc).__name__}") from None
    return _pcm(proc.returncode, proc.stdout, proc.stderr)


async def decode_async(audio: bytes | Path) -> np.ndarray:
    """`decode` as a cancel-safe subprocess (`media.run_media_proc`). A `Path` is a file
    already on disk (a stored blob's `path_for`), read in place rather than copied."""
    _check_input(audio)
    if isinstance(audio, Path):
        return await _decode_file(audio)
    with tempfile.TemporaryDirectory(prefix="jbrain-audio-") as tmp:
        src = Path(tmp) / "track"
        src.write_bytes(audio)
        return await _decode_file(src)


async def _decode_file(src: Path) -> np.ndarray:
    try:
        code, out, err = await run_media_proc(_decode_cmd(src), timeout_s=_DECODE_TIMEOUT_S)
    except (OSError, TimeoutError) as exc:
        raise AudioDataError(f"ffmpeg did not finish: {type(exc).__name__}") from None
    return _pcm(code, out, err)


async def wav_async(audio: bytes, *, rate: int) -> bytes:
    """`audio` as a mono 16-bit WAV at `rate`, for code that reads it with the stdlib's `wave`
    (`run_python`'s `audio`). Cancel-safe like `decode_async`. Wrapped here rather than by
    ffmpeg: a piped WAV header can't carry its length, and `wave` would then report none."""
    _check_input(audio)
    with tempfile.TemporaryDirectory(prefix="jbrain-audio-") as tmp:
        src = Path(tmp) / "track"
        src.write_bytes(audio)
        try:
            code, out, err = await run_media_proc(
                _decode_cmd(src, rate=rate), timeout_s=_DECODE_TIMEOUT_S
            )
        except (OSError, TimeoutError) as exc:
            raise AudioDataError(f"ffmpeg did not finish: {type(exc).__name__}") from None
    if code != 0:
        why = err.decode("utf-8", "replace").strip()[-200:]
        raise AudioDataError(f"ffmpeg could not read the audio: {why}")
    if len(out) > MAX_SECONDS * rate * 2:
        raise _too_long()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(out[: len(out) // 2 * 2])
    return buf.getvalue()


# ---- analysis ----------------------------------------------------------------------------


def analyze(audio: bytes, *, bpm_hint: float | None = None, fps: int = 30) -> AudioAnalysis:
    """Decode `audio` and analyze it. Blocking (ffmpeg, then the numpy work)."""
    return analyze_samples(decode(audio), bpm_hint=bpm_hint, fps=fps)


async def analyze_async(
    audio: bytes | Path, *, bpm_hint: float | None = None, fps: int = 30
) -> AudioAnalysis:
    """`analyze` with a cancel-safe decode; the numpy work runs in a thread."""
    import asyncio  # noqa: PLC0415

    samples = await decode_async(audio)
    return await asyncio.to_thread(analyze_samples, samples, bpm_hint=bpm_hint, fps=fps)


def analyze_samples(
    samples: np.ndarray, *, bpm_hint: float | None = None, fps: int = 30
) -> AudioAnalysis:
    """The analysis of mono float samples at `RATE`. `bpm_hint` (a requested tempo) seeds the
    tempo search; the tempo reported is always the one measured."""
    if not 1 <= fps <= 120:
        raise AudioDataError("The frame rate must be between 1 and 120.")
    x = np.asarray(samples, dtype=np.float32).reshape(-1)
    if len(x) == 0:
        raise AudioDataError("The audio has no samples.")
    if len(x) > MAX_SECONDS * RATE + RATE // 100:
        raise _too_long()
    duration = len(x) / RATE
    hop = round(RATE / fps)
    frames = max(1, math.ceil(len(x) / hop))
    edges = _band_edges()
    rms, bands = _frames(x, hop, frames, edges)
    fine = _onset_envelope(x)
    onset = _pool_onset(fine, hop, frames)
    silent = float(np.max(np.abs(x))) < _SILENT_PEAK
    bpm, beats = (0.0, []) if silent else _beats(fine, bpm_hint)
    downbeats, confidence = _downbeats(x, beats, bpm, fine)
    return AudioAnalysis(
        duration_s=duration,
        fps=fps,
        bpm=bpm,
        beats=beats,
        downbeats=downbeats,
        downbeat_confidence=confidence,
        rms=_normalize(rms[:, None])[:, 0],
        onset=_normalize(onset[:, None])[:, 0],
        bands=_normalize(bands),
        band_edges_hz=tuple(round(float(e), 1) for e in edges),
        peak_dbfs=round(20.0 * math.log10(float(np.max(np.abs(x))) + 1e-10), 1),
    )


def _band_edges() -> np.ndarray:
    return np.geomspace(BAND_LOW_HZ, BAND_HIGH_HZ, BAND_COUNT + 1)


def _pooling(edges: np.ndarray) -> np.ndarray:
    """(bins, bands) averaging matrix over the rfft bins of a `WINDOW` STFT."""
    freqs = np.fft.rfftfreq(WINDOW, 1.0 / RATE)
    pool = np.zeros((len(freqs), BAND_COUNT), dtype=np.float64)
    for k in range(BAND_COUNT):
        # From 30 Hz up every band spans at least one 10.8 Hz bin.
        inside = (freqs >= edges[k]) & (freqs < edges[k + 1])
        pool[inside, k] = 1.0 / inside.sum()
    return pool


def _frames(
    x: np.ndarray, hop: int, frames: int, edges: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """Per-frame rms and band amplitudes, each frame a `WINDOW` centered on i * hop."""
    half = WINDOW // 2
    need = (frames - 1) * hop + WINDOW
    xp = np.zeros(need, dtype=np.float32)
    xp[half : half + len(x)] = x[: need - half]
    view = sliding_window_view(xp, WINDOW)[::hop][:frames]
    window = np.hanning(WINDOW).astype(np.float32)
    scale = float(np.sum(window))
    pool = _pooling(edges)
    rms = np.empty(frames, dtype=np.float64)
    bands = np.empty((frames, BAND_COUNT), dtype=np.float64)
    for a in range(0, frames, 512):
        chunk = view[a : a + 512]
        rms[a : a + len(chunk)] = np.sqrt(np.mean(np.square(chunk, dtype=np.float64), axis=1))
        power = np.square(np.abs(np.fft.rfft(chunk * window, axis=1)) / scale)
        bands[a : a + len(chunk)] = np.sqrt(power @ pool)
    return rms, bands


def _onset_envelope(x: np.ndarray) -> np.ndarray:
    """Log-magnitude spectral flux at `_ONSET_FPS`, frame j centered on j * `_ONSET_HOP`."""
    half = _ONSET_WINDOW // 2
    count = max(1, math.ceil(len(x) / _ONSET_HOP))
    need = (count - 1) * _ONSET_HOP + _ONSET_WINDOW
    xp = np.zeros(need, dtype=np.float32)
    xp[half : half + len(x)] = x[: need - half]
    view = sliding_window_view(xp, _ONSET_WINDOW)[::_ONSET_HOP][:count]
    window = np.hanning(_ONSET_WINDOW).astype(np.float32)
    scale = float(np.sum(window))
    flux = np.zeros(count, dtype=np.float64)
    prev: np.ndarray | None = None
    for a in range(0, count, 2048):
        chunk = view[a : a + 2048]
        logmag = np.log1p(1000.0 * np.abs(np.fft.rfft(chunk * window, axis=1)) / scale)
        diff = np.diff(logmag, axis=0, prepend=logmag[:1] if prev is None else prev[None])
        flux[a : a + len(chunk)] = np.maximum(diff, 0.0).sum(axis=1)
        prev = logmag[-1]
    return flux


def _pool_onset(fine: np.ndarray, hop: int, frames: int) -> np.ndarray:
    """The strongest fine onset within each video frame's own span."""
    times = np.arange(len(fine)) * _ONSET_HOP
    owner = np.clip(np.rint(times / hop).astype(np.int64), 0, frames - 1)
    out = np.zeros(frames, dtype=np.float64)
    np.maximum.at(out, owner, fine)
    return out


def _normalize(values: np.ndarray) -> np.ndarray:
    """Each column over its 98th percentile, floored against the loudest column's, in 0..1."""
    ref = np.percentile(values, _PERCENTILE, axis=0)
    top = float(np.max(ref)) if ref.size else 0.0
    if top <= 0.0:
        return np.zeros_like(values)
    ref = np.maximum(ref, top * _FLOOR)
    return np.clip(values / ref, 0.0, 1.0)


# ---- beats -------------------------------------------------------------------------------


def _fold(bpm: float) -> float:
    while bpm < BPM_MIN:
        bpm *= 2.0
    while bpm > BPM_MAX:
        bpm /= 2.0
    return bpm


def _tempo(env: np.ndarray, bpm_hint: float | None) -> float:
    """The envelope's tempo in `BPM_MIN`..`BPM_MAX` by autocorrelation, or 0.0 for no pulse."""
    e = env - env.mean()
    n = len(e)
    max_lag = int(math.ceil(60.0 * _ONSET_FPS / BPM_MIN)) + 2
    if n < 2 * max_lag:
        return 0.0
    spec = np.fft.rfft(e, 2 * n)
    ac = np.fft.irfft(np.abs(spec) ** 2)[:max_lag]
    if ac[0] <= 0.0:
        return 0.0
    ac = ac / ac[0]
    # Fewer overlapping samples at a longer lag; unbias so a slow tempo is not penalized.
    ac = ac * n / (n - np.arange(max_lag))
    grid = np.arange(BPM_MIN, BPM_MAX + 0.05, 0.05)
    strength = np.interp(60.0 * _ONSET_FPS / grid, np.arange(max_lag), ac)
    center, octaves = _PRIOR_CENTER, _PRIOR_OCTAVES
    if bpm_hint is not None and bpm_hint > 0:
        center, octaves = _fold(float(bpm_hint)), _HINT_PRIOR_OCTAVES
    prior = np.exp(-0.5 * (np.log2(grid / center) / octaves) ** 2)
    best = int(np.argmax(strength * prior))
    if strength[best] < _MIN_PULSE:
        return 0.0
    return float(grid[best])


def _track(local: np.ndarray, period: float) -> list[int]:
    """Ellis's dynamic-programming beat tracker over `local`, beats one `period` apart."""
    lo, hi = max(1, round(period / 2)), max(2, round(period * 2))
    gaps = np.arange(lo, hi + 1)
    cost = -_TIGHTNESS * np.log(gaps / period) ** 2
    score = local.copy()
    back = np.full(len(local), -1, dtype=np.int64)
    for t in range(lo, len(local)):
        first = max(0, t - hi)
        prev = score[first : t - lo + 1][::-1]  # gap lo first
        cand = prev + cost[: len(prev)]
        k = int(np.argmax(cand))
        if cand[k] > 0:
            score[t] += cand[k]
            back[t] = t - (lo + k)
    t = len(local) - 1 - int(np.argmax(score[::-1][: hi + 1]))
    beats = [t]
    while back[beats[-1]] >= 0:
        beats.append(int(back[beats[-1]]))
    beats.reverse()
    strong = local[beats]
    keep = strong >= _TRIM * float(np.median(strong))
    if not keep.any():
        return []
    first, last = int(np.argmax(keep)), len(keep) - 1 - int(np.argmax(keep[::-1]))
    return beats[first : last + 1]


def _refine(env: np.ndarray, frame: int) -> float:
    """The onset peak nearest `frame`, to a fraction of a frame by a parabola through it."""
    a, b = max(0, frame - 2), min(len(env), frame + 3)
    peak = a + int(np.argmax(env[a:b]))
    if 0 < peak < len(env) - 1:
        y0, y1, y2 = env[peak - 1], env[peak], env[peak + 1]
        den = y0 - 2 * y1 + y2
        if den < 0:
            return peak + 0.5 * (y0 - y2) / den
    return float(peak)


def _beats(env: np.ndarray, bpm_hint: float | None) -> tuple[float, list[float]]:
    bpm = _tempo(env, bpm_hint)
    if bpm <= 0.0:
        return 0.0, []
    period = 60.0 * _ONSET_FPS / bpm
    std = float(np.std(env))
    width = max(1, round(period / 32))
    kernel = np.exp(-0.5 * (np.arange(-2 * width, 2 * width + 1) / width) ** 2)
    local = np.convolve(env / std, kernel / kernel.sum(), mode="same")
    frames = _track(local, period)
    times = [_refine(env, f) / _ONSET_FPS for f in frames]
    if len(times) >= 4:
        # Beat times over beat numbers: the slope is the tempo actually played, which the
        # autocorrelation grid only brackets.
        slope = float(np.polyfit(np.arange(len(times)), np.array(times), 1)[0])
        if slope > 0:
            bpm = 60.0 / slope
    return round(bpm, 3), [round(float(t), 4) for t in times]


def _downbeats(
    x: np.ndarray, beats: list[float], bpm: float, env: np.ndarray
) -> tuple[list[float], float]:
    """Bar starts, by which of the four bar phases carries the accent, and how sure.

    A beat's accent is its level (`music.loop.beat_levels`, the level of the beat it opens)
    plus its onset strength, each as a z-score. Confidence is how often the chosen phase is
    the loudest beat of its bar, rescaled so chance (one in four) is 0 and every bar is 1."""
    if len(beats) < MIN_BARS * BEATS_PER_BAR or bpm <= 0.0:
        return beats[::BEATS_PER_BAR], 0.0
    start = round(beats[0] * RATE)
    levels = beat_levels(x[start:], RATE, bpm)
    count = min(len(levels), len(beats))
    hits = np.array([env[min(len(env) - 1, round(t * _ONSET_FPS))] for t in beats[:count]])
    accent = _z(levels[:count]) + _z(hits)
    bars = count // BEATS_PER_BAR
    best, best_wins = 0, -1.0
    for phase in range(BEATS_PER_BAR):
        grid = accent[phase : phase + (bars - 1) * BEATS_PER_BAR].reshape(-1, BEATS_PER_BAR)
        wins = float(np.mean(np.argmax(grid, axis=1) == 0))
        if wins > best_wins:
            best, best_wins = phase, wins
    chance = 1.0 / BEATS_PER_BAR
    confidence = float(np.clip((best_wins - chance) / (1.0 - chance), 0.0, 1.0))
    return beats[best::BEATS_PER_BAR], round(confidence, 3)


def _z(v: np.ndarray) -> np.ndarray:
    std = float(np.std(v))
    return (v - float(np.mean(v))) / std if std > 1e-9 else np.zeros_like(v)


# ---- the page's file ---------------------------------------------------------------------


def _quantize(values: np.ndarray) -> np.ndarray:
    return np.rint(np.clip(values, 0.0, 1.0) * 255.0).astype(np.uint8)


def _b64(values: np.ndarray) -> str:
    return base64.b64encode(_quantize(values).tobytes()).decode("ascii")


def to_js(analysis: AudioAnalysis, lyrics: list[dict[str, Any]] | None = None) -> bytes:
    """`audio/audio-data.js`: sets `window.__audio`, with rms, onset and bands as Uint8
    columns (0..255 for 0..1) in base64. `bands` is frame-major, `BAND_COUNT` per frame. The
    file is a script, not JSON, so the page loads it synchronously before its timeline.
    `lyrics` are the song's sung lines with their times in seconds, for JBFX.lyrics."""
    data: dict[str, Any] = {
        "v": 1,
        "duration": round(analysis.duration_s, 4),
        "fps": analysis.fps,
        "frames": analysis.frames,
        "bpm": round(analysis.bpm, 3),
        "beats": analysis.beats,
        "downbeats": analysis.downbeats,
        "downbeatConfidence": analysis.downbeat_confidence,
        "bandHz": list(analysis.band_edges_hz),
        "rms": _b64(analysis.rms),
        "onset": _b64(analysis.onset),
        "bands": _b64(analysis.bands.reshape(-1)),
    }
    if lyrics:
        data["lyrics"] = lyrics
    return ("window.__audio=" + json.dumps(data, separators=(",", ":")) + ";\n").encode()


@cache
def jb_audio_js() -> bytes:
    """The vendored browser helper the api ships to the sidecar as `JB_AUDIO_PATH`."""
    return (Path(__file__).parent / "jb_audio.js").read_bytes()


@cache
def gl_transitions() -> frozenset[str]:
    """The shader cuts jb_gl.js carries ("gl:<Name>" in a page), read from its catalog."""
    src = (Path(__file__).parent / "jb_gl.js").read_text()
    return frozenset(re.findall(r"^    (\w+): \{ by: ", src, re.M))


def jb_fx_reference() -> str:
    """Every JBFX helper's options, the transitions and looks, and a worked page: what
    `check_video reference=true` answers, kept out of the tool text every turn carries."""
    return (Path(__file__).parent / "jb_fx_reference.txt").read_text(encoding="utf-8")


def jb_fx_js() -> bytes:
    """The vendored drawing and motion helpers the api ships as `JB_FX_PATH`: jb_fx.js with
    jb_gl.js (the WebGL shaders) appended, so a page still loads JBFX with one tag."""
    here = Path(__file__).parent
    return (here / "jb_fx.js").read_bytes() + b"\n" + (here / "jb_gl.js").read_bytes()
