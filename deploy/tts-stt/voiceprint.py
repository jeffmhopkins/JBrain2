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
