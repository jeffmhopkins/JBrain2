"""Live speech-to-text: NVIDIA's Parakeet Unified 0.6B (English), words while they are said.

The box's batch engine (`stt_parakeet.py`, Parakeet TDT v2) hears a phrase only once it has
ended. Dictation's live choice (docs/plans/LIVE_DICTATION_PLAN.md) runs this one instead: a
FastConformer-RNNT trained for both offline and buffered streaming, so the words it shows mid-
phrase are nearly as good as the words it ends on (NVIDIA's model card: 6.52% average WER half a
second behind the speaker, 5.91% offline, against v2's 6.04%).

Buffered streaming recomputes about 5.6 s of left context for every 0.16 s chunk, so it costs far
more CPU per second of audio than a batch decode: it runs only while a phrase is being said, and
only for the dictation that asked for it. The decode is sherpa-onnx's (k2-fsa, Apache-2.0), whose
`nemo_transducer` online recognizer owns the feature window and the decoder state between chunks;
the export is csukuangfj2's sherpa-onnx int8 conversion with 560 ms of latency, baked into the
image at /opt/parakeet-unified, pinned by revision and SHA-256 (Dockerfile.tts-stt).

One phrase is one session: opened, fed its audio as it arrives, and finished, each a short call
from the api on the box's own network. Sessions share one model and decode one at a time.
"""

import os
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any

UNIFIED_DIR = Path(os.environ.get("BRAIN_PARAKEET_UNIFIED_DIR", "/opt/parakeet-unified"))
ENCODER = "encoder.int8.onnx"
# The int8 encoder's weights, an external-data file the encoder graph names.
WEIGHTS = "encoder.int8.weights"
DECODER = "decoder.int8.onnx"
JOINER = "joiner.int8.onnx"
TOKENS = "tokens.txt"
FILES = (ENCODER, WEIGHTS, DECODER, JOINER, TOKENS)
MODEL_NAME = "parakeet-unified-en-0.6b"

RATE = 16000
FEATURE_DIM = 128
THREADS = max(1, int(os.environ.get("BRAIN_STT_LIVE_THREADS", "8")))
# ~0.8 GB resident while loaded, given back like the batch model's.
IDLE_UNLOAD_S = float(os.environ.get("BRAIN_STT_IDLE_UNLOAD_S", "600"))
# The phone cuts a phrase at 30 s (`MAX_PHRASE_MS`); a little slack for a late timer.
MAX_SESSION_S = 32
# A phrase abandoned mid-way (the phone lost its road) is let go after this long unheard.
SESSION_IDLE_S = 30.0
# More phrases at once than one keyboard makes; the cap bounds what a stuck caller can hold.
MAX_SESSIONS = 6
# Silence after the last word, so the encoder's 0.4 s of right context sees past it and the
# last word is decoded rather than left in the window.
TAIL_S = 0.6
# How long a call waits for the model while another session decodes.
WAIT_S = 10.0

# The batch leveller's numbers (`stt_parakeet.level`), worked out as the phrase arrives: a phrase
# being said can't be measured whole first, so its loud speech so far sets one make-up gain,
# eased toward as it changes. Quiet raw phone audio is what the batch engine needed it for, and
# this model has the same 128-bin log-mel front end with the same floor.
LEVEL_WINDOW = RATE // 100
LEVEL_SPEECH_DB = 6.0
LEVEL_SILENCE_DB = -90.0
LEVEL_TARGET_DB = -20.0
LEVEL_MAX_GAIN_DB = 48.0
LEVEL_PEAK = 0.891
# Each chunk moves the gain this share of the way to where it should be: a jump in level inside
# the model's feature window reads to it as a different sound.
LEVEL_EASE = 0.5


def available() -> bool:
    """The weights are baked and sherpa-onnx installed."""
    if not all((UNIFIED_DIR / name).exists() for name in FILES):
        return False
    try:
        import sherpa_onnx  # noqa: F401
    except ImportError:
        return False
    return True


class Lift:
    """A phrase's make-up gain, from its loud speech so far: the 95th percentile of the 10 ms
    windows standing LEVEL_SPEECH_DB over the room (their 10th percentile), raised to
    LEVEL_TARGET_DB by at most LEVEL_MAX_GAIN_DB."""

    def __init__(self) -> None:
        self.db: list[float] = []
        self.gain_db = 0.0
        self._carry: Any = None

    def apply(self, wave: Any) -> Any:
        import numpy as np

        joined = wave if self._carry is None else np.concatenate([self._carry, wave])
        n = len(joined) // LEVEL_WINDOW
        if n:
            windows = joined[: n * LEVEL_WINDOW].reshape(n, LEVEL_WINDOW).astype(np.float64)
            self.db.extend((10 * np.log10(np.mean(windows**2, axis=1) + 1e-12)).tolist())
        self._carry = joined[n * LEVEL_WINDOW :]
        wanted = self._wanted()
        if wanted is not None:
            self.gain_db += (wanted - self.gain_db) * LEVEL_EASE
        out = wave * (10 ** (self.gain_db / 20))
        peak = float(np.max(np.abs(out))) if len(out) else 0.0
        # A word louder than any before it is brought down with its chunk rather than clipped.
        return out * (LEVEL_PEAK / peak) if peak > LEVEL_PEAK else out

    def _wanted(self) -> float | None:
        import numpy as np

        live = np.array([d for d in self.db if d > LEVEL_SILENCE_DB])
        if len(live) < 3:
            return None
        room = float(np.percentile(live, 10))
        speech = live[live > room + LEVEL_SPEECH_DB]
        if len(speech) < 3:
            return None
        top = float(np.percentile(speech, 95))
        return min(max(LEVEL_TARGET_DB - top, 0.0), LEVEL_MAX_GAIN_DB)


class Session:
    def __init__(self, stream: Any) -> None:
        self.stream = stream
        self.lift = Lift()
        self.samples = 0
        self.text = ""
        self.used = time.monotonic()
        self.busy = False


_model: list[Any] = []
_lock = threading.Lock()
_sessions: dict[str, Session] = {}
_sessions_lock = threading.Lock()
_last_used = [0.0]
_reaper_started = [False]


def _load() -> Any:
    import sherpa_onnx

    return sherpa_onnx.OnlineRecognizer.from_transducer(
        tokens=str(UNIFIED_DIR / TOKENS),
        encoder=str(UNIFIED_DIR / ENCODER),
        decoder=str(UNIFIED_DIR / DECODER),
        joiner=str(UNIFIED_DIR / JOINER),
        num_threads=THREADS,
        sample_rate=RATE,
        feature_dim=FEATURE_DIM,
        decoding_method="greedy_search",
        model_type="nemo_transducer",
    )


def _get_model() -> Any:
    """Callers hold `_lock`. A failed load is remembered (None) until the idle unload, so a broken
    model is not reloaded on every phrase."""
    if not _model:
        loaded = None
        if available():
            started = time.monotonic()
            try:
                loaded = _load()
                took = round(time.monotonic() - started, 1)
                print(f"[stt-live] parakeet unified loaded in {took} s", file=sys.stderr)
            except Exception as exc:  # noqa: BLE001 — a bad model must not take the server down
                print(f"[stt-live] parakeet unified failed to load: {exc}", file=sys.stderr)
        _model.append(loaded)
        _last_used[0] = time.monotonic()
        if not _reaper_started[0]:
            _reaper_started[0] = True
            threading.Thread(target=_reaper, name="stt-live-reaper", daemon=True).start()
    return _model[0]


def reap(now: float) -> None:
    """Lets go of phrases nobody finished, then of the model once nothing has used it a while."""
    with _sessions_lock:
        for key in [k for k, s in _sessions.items() if not s.busy and now - s.used > SESSION_IDLE_S]:
            del _sessions[key]
        idle = not _sessions
    if not idle or not _lock.acquire(timeout=0):
        return
    try:
        if _model and now - _last_used[0] > IDLE_UNLOAD_S:
            if _model[0] is not None:
                print("[stt-live] parakeet unified unloaded after idle", file=sys.stderr)
            _model.clear()
    finally:
        _lock.release()


def _reaper() -> None:
    while True:
        time.sleep(10)
        reap(time.monotonic())


def open_session() -> str | None:
    """A new phrase's id, or None when the model is not there or too many phrases are open."""
    if not _lock.acquire(timeout=WAIT_S):
        return None
    try:
        model = _get_model()
        if model is None:
            return None
        _last_used[0] = time.monotonic()
        with _sessions_lock:
            if len(_sessions) >= MAX_SESSIONS:
                print("[stt-live] every session is open", file=sys.stderr)
                return None
            key = uuid.uuid4().hex
            _sessions[key] = Session(model.create_stream())
        return key
    finally:
        _lock.release()


def _take(key: str) -> Session | None:
    with _sessions_lock:
        session = _sessions.get(key)
        if session is None or session.busy:
            return None
        session.busy = True
        session.used = time.monotonic()
        return session


def _give_back(session: Session) -> None:
    with _sessions_lock:
        session.busy = False
        session.used = time.monotonic()


def _decode(session: Session, pcm: bytes, last: bool) -> str | None:
    import numpy as np

    pcm = pcm[: len(pcm) - len(pcm) % 2]
    room = MAX_SESSION_S * RATE - session.samples
    wave = np.frombuffer(pcm, dtype="<i2")[: max(room, 0)].astype(np.float32) / 32768.0
    if not _lock.acquire(timeout=WAIT_S):
        return None
    try:
        model = _get_model()
        if model is None:
            return None
        _last_used[0] = time.monotonic()
        if len(wave):
            session.samples += len(wave)
            session.stream.accept_waveform(RATE, session.lift.apply(wave))
        if last:
            session.stream.accept_waveform(RATE, np.zeros(int(TAIL_S * RATE), dtype=np.float32))
            session.stream.input_finished()
        while model.is_ready(session.stream):
            model.decode_stream(session.stream)
        session.text = model.get_result(session.stream).strip()
        _last_used[0] = time.monotonic()
        return session.text
    finally:
        _lock.release()


def feed(key: str, pcm: bytes) -> str | None:
    """The phrase's words so far, with [pcm] (16 kHz mono s16) heard; None for an unknown phrase,
    one already being fed, or a model that can't be had in time."""
    session = _take(key)
    if session is None:
        return None
    try:
        return _decode(session, pcm, last=False)
    except Exception as exc:  # noqa: BLE001 — one phrase's failure is that phrase's 503
        print(f"[stt-live] decode failed: {exc}", file=sys.stderr)
        return None
    finally:
        _give_back(session)


def finish(key: str, pcm: bytes = b"") -> str | None:
    """The phrase's last words heard and its whole text; the session is gone either way."""
    session = _take(key)
    if session is None:
        return None
    try:
        return _decode(session, pcm, last=True)
    except Exception as exc:  # noqa: BLE001
        print(f"[stt-live] decode failed: {exc}", file=sys.stderr)
        return None
    finally:
        drop(key)


def drop(key: str) -> None:
    with _sessions_lock:
        _sessions.pop(key, None)


def health() -> dict[str, Any]:
    with _sessions_lock:
        open_now = len(_sessions)
    return {
        "stt_live_available": available(),
        "stt_live_loaded": bool(_model and _model[0] is not None),
        "stt_live_model": MODEL_NAME,
        "stt_live_sessions": open_now,
    }
