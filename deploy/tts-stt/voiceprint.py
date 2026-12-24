"""Voiceprints: CAM++ (3D-Speaker, Apache-2.0) turns a few seconds of speech into 512 numbers.

Two clips from the same voice score close (cosine), and two voices score far apart, which is how
the GrowBot knows who is talking (docs/plans/VOICE_ID_PLAN.md). Only the numbers leave this
module; no audio is kept anywhere. 29.6 MB of ONNX on two CPU threads: about 45 ms for 4 s of
speech on a 2.1 GHz Xeon, so it runs beside Parakeet and the turn waits on nothing new.

The export (`csukuangfj/speaker-embedding-models`, of `iic/speech_campplus_sv_en_voxceleb_16k`)
takes 80-bin Kaldi log-mel filterbanks with the utterance's mean taken off each bin, the features
3D-Speaker trained it on (torchaudio's `kaldi.fbank`, defaults). They are computed here with
numpy, which already rides in with Kokoro, so the speech service gains no package.
"""

from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path
from typing import Any

import numpy as np

CAMPP_DIR = Path(os.environ.get("BRAIN_CAMPP_DIR", "/opt/campp"))
CAMPP_MODEL = "campplus_en_voxceleb_16k.onnx"
RATE = 16000
DIM = 512
# Under a second the print is mostly the room; a turn's "hi Dave" is about that long.
MIN_S = 1.0
# The print settles within a few seconds of speech, so a long clip is read only this far.
MAX_S = 20.0

_FRAME = 400  # 25 ms
_HOP = 160  # 10 ms
_NFFT = 512
_MELS = 80
_LOW_HZ = 20.0
_PREEMPH = 0.97
# Kaldi's floor for the log, float32 epsilon.
_EPS = float(np.finfo(np.float32).eps)


def _mel(hz: np.ndarray | float) -> np.ndarray | float:
    return 1127.0 * np.log(1.0 + np.asarray(hz) / 700.0)


def _mel_banks() -> np.ndarray:
    """Kaldi's triangular filters, drawn in the mel domain from 20 Hz to Nyquist."""
    low, high = float(_mel(_LOW_HZ)), float(_mel(RATE / 2))
    step = (high - low) / (_MELS + 1)
    bins = np.asarray(_mel(np.arange(_NFFT // 2) * RATE / _NFFT))
    banks = np.zeros((_MELS, _NFFT // 2 + 1))
    for b in range(_MELS):
        left, centre, right = low + b * step, low + (b + 1) * step, low + (b + 2) * step
        rise = (bins - left) / (centre - left)
        fall = (right - bins) / (right - centre)
        banks[b, : _NFFT // 2] = np.maximum(0.0, np.minimum(rise, fall))
    return banks


_BANKS = _mel_banks()
# Kaldi's "povey" window: a Hann raised to 0.85.
_WINDOW = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(_FRAME) / (_FRAME - 1))) ** 0.85


def fbank(samples: np.ndarray) -> np.ndarray:
    """(frames, 80) log-mel features with each bin's mean removed, Kaldi's way: DC removed and
    pre-emphasis per frame, no dither, frames that fit wholly in the clip (snip_edges)."""
    n = 1 + (len(samples) - _FRAME) // _HOP
    frames = samples[np.arange(_FRAME)[None, :] + _HOP * np.arange(n)[:, None]].astype(np.float64)
    frames -= frames.mean(axis=1, keepdims=True)
    frames = np.concatenate(
        [frames[:, :1] * (1 - _PREEMPH), frames[:, 1:] - _PREEMPH * frames[:, :-1]], axis=1
    )
    power = np.abs(np.fft.rfft(frames * _WINDOW, _NFFT)) ** 2
    feats = np.log(np.maximum(power @ _BANKS.T, _EPS))
    feats -= feats.mean(axis=0)
    return feats.astype(np.float32)


# [] unloaded, [session], or [None] once a load has failed, so a missing model is not retried on
# every clip.
_holder: list[Any] = []
_load_lock = threading.Lock()
_run_lock = threading.Lock()


def available() -> bool:
    return (CAMPP_DIR / CAMPP_MODEL).exists()


def _load() -> Any:
    if not _holder:
        with _load_lock:
            if not _holder:
                loaded: Any = None
                if available():
                    try:
                        import onnxruntime as ort

                        opts = ort.SessionOptions()
                        # Two threads: it runs while Parakeet transcribes the same clip.
                        opts.intra_op_num_threads = 2
                        loaded = ort.InferenceSession(
                            str(CAMPP_DIR / CAMPP_MODEL), opts, providers=["CPUExecutionProvider"]
                        )
                    except Exception as exc:  # noqa: BLE001 — a bad model must not take TTS down
                        print(f"[voice] voiceprint model failed to load: {exc}", file=sys.stderr)
                _holder.append(loaded)
    return _holder[0]


def ready() -> bool:
    """Whether the model is loaded or loads now."""
    return _load() is not None


def _run(session: Any, feats: np.ndarray) -> np.ndarray:
    out = session.run(None, {session.get_inputs()[0].name: feats[None]})
    return np.asarray(out[0][0], dtype=np.float64)


def voiceprint(samples: list[float], *, debug: bool = False) -> list[float] | None:
    """The clip's voiceprint, unit length, from mono 16 kHz floats in [-1, 1]. None when the
    model is not baked or there is under a second of audio to read."""
    session = _load()
    if session is None or len(samples) < MIN_S * RATE:
        return None
    started = time.monotonic()
    clip = np.asarray(samples[: int(MAX_S * RATE)], dtype=np.float32)
    with _run_lock:
        emb = _run(session, fbank(clip))
    norm = float(np.linalg.norm(emb))
    if emb.shape != (DIM,) or not np.isfinite(norm) or norm == 0.0:
        return None
    if debug:
        took = round((time.monotonic() - started) * 1000)
        print(f"[voice] {len(clip) / RATE:.1f}s in {took} ms", file=sys.stderr)
    return [round(float(x), 5) for x in emb / norm]


# -- who spoke when ------------------------------------------------------------------------
# A long clip can hold more than one voice: someone talks, another answers (owner,
# 2026-12-24: "if we have one long voice recording where there's multiple talking … it
# correctly tags when the voices change over"). The clip is read in WINDOW_S windows every
# HOP_S; where the window just before a moment and the one just after it differ by CHANGE_AT,
# the voice changed there. Each stretch between changes gets its own print, and stretches whose
# prints agree by GROUP_AT are one voice. Set on LibriSpeech and speechocean762 (adults and
# children), clips of 2-3 people taking turns: about 9 in 10 changes found within 0.75 s, 8
# in 10 of those found were real, 90% of the speech given the right voice, and the right
# number of voices about two times in three (a short turn can split off as a voice of its
# own). Turns under 2 s, and people talking over each other, do worse.
TURNS_FROM_S = 4.0
WINDOW_S = 1.5
HOP_S = 0.5
CHANGE_AT = 0.6
GROUP_AT = 0.4
# A change closer than this to the last one is the same change, seen twice.
CHANGE_GAP_S = 1.0
SNAP_S = 0.75
MAX_VOICES = 4
TURNS_MAX_S = 30.0


def _unit(v: np.ndarray) -> np.ndarray:
    n = float(np.linalg.norm(v))
    return v / n if n > 0 and np.isfinite(n) else v


def _checked(v: np.ndarray) -> np.ndarray | None:
    """A stretch's print at unit length, or None for one `voiceprint` would refuse (wrong
    shape, zero or not finite): a bad print would open a voice of its own in `group`."""
    v = np.asarray(v, dtype=np.float32).reshape(-1)
    n = float(np.linalg.norm(v))
    return v / n if v.shape == (DIM,) and n > 0 and np.isfinite(n) else None


def changes(prints: np.ndarray, *, hop: int, window: int, at: float = CHANGE_AT) -> list[int]:
    """Sample offsets where the voice changes, from the prints of windows `window` long every
    `hop`: a peak in the distance between the window ending there and the one starting there."""
    k = max(1, window // hop)
    if len(prints) <= k:
        return []
    dist = np.array([1.0 - float(prints[i] @ prints[i + k]) for i in range(len(prints) - k)])
    found: list[int] = []
    i = 0
    while i < len(dist):
        if dist[i] < at:
            i += 1
            continue
        # One change is a run of windows over the bar; it is where the run peaks.
        j = i
        while j < len(dist) and dist[j] >= at:
            j += 1
        t = (i + int(np.argmax(dist[i:j])) + k) * hop
        if not found or t - found[-1] >= int(CHANGE_GAP_S * RATE):
            found.append(t)
        i = j
    return found


def snap(clip: np.ndarray, at: int) -> int:
    """A change moved to the quietest tenth of a second within SNAP_S of it: people take turns
    across a pause, and the windows alone put the change up to half a second early."""
    step = RATE // 10
    lo, hi = max(0, at - int(SNAP_S * RATE)), min(len(clip), at + int(SNAP_S * RATE))
    starts = list(range(lo, max(lo + 1, hi - step + 1), step // 2))
    energy = [float(np.mean(clip[i : i + step] ** 2)) for i in starts]
    return starts[int(np.argmin(energy))] + step // 2 if energy else at


def group(prints: list[np.ndarray | None], at: float = GROUP_AT) -> list[int]:
    """A voice number for each stretch, in order of first appearance. A stretch with no print
    (too short to know) goes with the one before it. Groups whose centres agree are merged, as a
    short first stretch can open a group the rest of that voice then misses."""
    centres: list[np.ndarray] = []
    raw: list[int] = []
    for p in prints:
        if p is None:
            raw.append(raw[-1] if raw else 0)
            continue
        scores = [float(p @ _unit(c)) for c in centres]
        if scores and max(scores) >= at:
            j = int(np.argmax(scores))
            centres[j] = centres[j] + p
        else:
            centres.append(p.copy())
            j = len(centres) - 1
        raw.append(j)
    parent = list(range(len(centres)))

    def root(x: int) -> int:
        while parent[x] != x:
            x = parent[x]
        return x

    for i in range(len(centres)):
        for j in range(i):
            if float(_unit(centres[i]) @ _unit(centres[j])) >= at:
                parent[root(i)] = root(j)
    order: dict[int, int] = {}
    return [order.setdefault(root(r), len(order)) for r in raw]


def turns(samples: list[float], *, debug: bool = False) -> dict[str, Any] | None:
    """Who spoke when in a clip: `{"voices": [print, …], "turns": [{"start", "end", "voice"}]}`,
    times in seconds, one print per voice (unit length). None when the model is not baked or
    there is under a second of audio. A clip under TURNS_FROM_S is one turn of one voice."""
    session = _load()
    if session is None or len(samples) < MIN_S * RATE:
        return None
    started = time.monotonic()
    clip = np.asarray(samples[: int(TURNS_MAX_S * RATE)], dtype=np.float32)
    window, hop = int(WINDOW_S * RATE), int(HOP_S * RATE)
    with _run_lock:
        cuts: list[int] = []
        if len(clip) >= TURNS_FROM_S * RATE:
            n = (len(clip) - window) // hop + 1
            wins = np.array(
                [_unit(_run(session, fbank(clip[i * hop : i * hop + window]))) for i in range(n)]
            )
            cuts = sorted({snap(clip, t) for t in changes(wins, hop=hop, window=window)})
        bounds = [0, *cuts, len(clip)]
        spans = [(bounds[i], bounds[i + 1]) for i in range(len(bounds) - 1)]
        prints = [
            _checked(_run(session, fbank(clip[s:e]))) if e - s >= MIN_S * RATE else None
            for s, e in spans
        ]
    voice = group(prints)
    if max(voice) >= MAX_VOICES:
        # More voices than a room of talk plausibly holds: the clip is noise to it, so it is
        # read as one voice rather than a crowd.
        voice = [0] * len(spans)
    out_turns: list[dict[str, Any]] = []
    for (s, e), v in zip(spans, voice, strict=True):
        if out_turns and out_turns[-1]["voice"] == v:
            out_turns[-1]["end"] = round(e / RATE, 2)
        else:
            out_turns.append({"start": round(s / RATE, 2), "end": round(e / RATE, 2), "voice": v})
    voices: list[list[float]] = []
    for v in range(max(voice) + 1):
        got = [p for p, w in zip(prints, voice, strict=True) if w == v and p is not None]
        if got:
            centre = _unit(np.sum(got, axis=0))
        else:
            with _run_lock:
                s, e = next(sp for sp, w in zip(spans, voice, strict=True) if w == v)
                one = _checked(_run(session, fbank(clip[s:e])))
            if one is None:
                return None
            centre = one
        voices.append([round(float(x), 5) for x in centre])
    if debug:
        took = round((time.monotonic() - started) * 1000)
        print(
            f"[voice] turns: {len(clip) / RATE:.1f}s, {len(out_turns)} turns, "
            f"{len(voices)} voices in {took} ms",
            file=sys.stderr,
        )
    return {"voices": voices, "turns": out_turns}
