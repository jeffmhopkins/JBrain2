"""Parakeet speech-to-text: NVIDIA's Parakeet TDT 0.6B v2 (CC-BY-4.0), English, on the CPU.

The box's only speech-to-text engine (docs/plans/PARAKEET_STT_PLAN.md). It replaced whisper.cpp,
whose encoder always chewed a fixed 30 s window, so a four-second room utterance cost ~10 s on
this CPU (ROOM_ENDPOINT_PLAN.md §10.4ca). Parakeet's FastConformer encoder costs in proportion
to the audio. It runs on the CPU on purpose: the iGPU belongs to the LLM engines, and one more
GPU process is the co-residence risk the Gufo/ComfyUI hang made concrete.

It answers in the OpenAI verbose_json shape the api's parser
(`jbrain.transcribe.parse_transcript`) reads: per-word start/end from the TDT frame each token
was emitted on and its duration head, and per-word probability from the joint network's
softmax for the chosen token.

Weights are the ONNX export at `istupakov/parakeet-tdt-0.6b-v2-onnx` (int8 encoder + decoder,
the NeMo 128-bin mel preprocessor as its own graph), baked into the image at /opt/parakeet,
pinned by revision and SHA-256 (Dockerfile.tts-stt). No new Python package: onnxruntime and
numpy already ride in with Kokoro, and ffmpeg (from the llama-swap base) decodes whatever
container the upload is.
"""

import os
import subprocess
import sys
import tempfile
import threading
import time
from collections import deque
from collections.abc import Callable
from pathlib import Path
from typing import Any

PARAKEET_DIR = Path(os.environ.get("BRAIN_PARAKEET_DIR", "/opt/parakeet"))
PREPROCESSOR = "nemo128.onnx"
ENCODER = "encoder-model.int8.onnx"
DECODER = "decoder_joint-model.int8.onnx"
VOCAB = "vocab.txt"
FILES = (PREPROCESSOR, ENCODER, DECODER, VOCAB)
MODEL_NAME = "parakeet-tdt-0.6b-v2"

RATE = 16000
# 10 ms mel hop x the encoder's 8x subsampling: one encoder frame is 80 ms of audio.
FRAME_S = 0.08
# The TDT duration head's choices, in the order the joint network emits them.
DURATIONS = (0, 1, 2, 3, 4)
# NeMo's greedy default: a frame that keeps emitting with duration 0 is forced on after this many.
MAX_SYMBOLS_PER_STEP = 10
# The export refuses more than 400 s (its config.json `max_audio_samples`), and full attention
# grows with the square of the length, so long recordings go through in chunks cut at a quiet
# spot near each boundary rather than mid-word.
CHUNK_S = 120
SEEK_S = 10
QUIET_WINDOW_S = 0.1
# Matches the api's `stt_max_bytes` with headroom for the multipart envelope.
MAX_UPLOAD_BYTES = 110 * 1024 * 1024
DECODE_TIMEOUT_S = 300
# Three hours, which a 100 MB lossy recording can hold. It bounds the decoded audio held in RAM,
# kept as int16 at 16 kHz (~1.9 MB a minute, so ~350 MB at the limit), and how long one job
# holds the model between chunks. Longer audio answers 503: there is no other engine to ask.
MAX_AUDIO_S = int(os.environ.get("BRAIN_STT_MAX_AUDIO_S", str(3 * 60 * 60)))
# How long a clip waits for the model, at each chunk. Long, because nothing else can hear it;
# the api's own timeout is longer still. A short clip that arrives during a long recording
# does not wait for the whole recording: `_lock` is fair and released between chunks, so it
# runs at the next chunk boundary (one chunk is ~10 s of CPU).
WAIT_S = float(os.environ.get("BRAIN_STT_WAIT_S", "900"))
# Uploads in flight hold their decoded audio in RAM until the clip is done, so two caps bound
# memory (the model is `_lock`'s). A long recording takes one of MAX_DECODES. An upload of at
# most SMALL_UPLOAD_BYTES takes one of MAX_SMALL instead and decodes at most SMALL_AUDIO_S
# (~38 MB), so two long recordings in flight never make a spoken turn wait for one to finish,
# which is what the fair `_lock` exists to prevent. A small upload that decodes past that
# (low-bitrate audio is small for its length) is heard as a long one. Memory is bounded by what
# the audio decodes to, never by the upload's size, which a crafted file can make tiny.
MAX_DECODES = 2
MAX_SMALL = 4
SMALL_UPLOAD_BYTES = 4 * 1024 * 1024
SMALL_AUDIO_S = 20 * 60
# How long an upload waits for one of those slots before it is a 503. Short, because a waiting
# upload already holds its body in RAM; the queue for the model itself is WAIT_S.
SLOT_WAIT_S = 30.0
# A remainder shorter than this joins the chunk before it: a sliver of trailing noise decoded
# on its own comes back as an invented word ("Uh", "Yeah.").
MIN_TAIL_S = 5
# The leveller (`level`) ahead of the model, tuned on this model with LibriSpeech made quiet,
# uneven and noisy (docs/plans/PARAKEET_STT_PLAN.md): 10 ms windows. The room is the 10th
# percentile window, loud speech the 95th of those LEVEL_SPEECH_DB over it. Anything louder
# than LEVEL_BELOW_DB under loud speech, and never within LEVEL_OVER_ROOM_DB of the room, is
# squeezed LEVEL_RATIO:1 (~15 ms attack, ~200 ms release); then the whole is raised so loud
# speech sits at LEVEL_TARGET_DB, by at most LEVEL_MAX_GAIN_DB, peaks kept under LEVEL_PEAK.
LEVEL_WINDOW_S = 0.01
LEVEL_BELOW_DB = 18.0
LEVEL_OVER_ROOM_DB = 10.0
# A window this far over the room counts as speech; a steady hiss never gets there.
LEVEL_SPEECH_DB = 6.0
# About one int16 step: a room quantized to a step or less reads partly as silence, which is fine.
LEVEL_SILENCE_DB = -90.0
LEVEL_RATIO = 3.0
LEVEL_ATTACK = 0.5
LEVEL_RELEASE = 0.05
LEVEL_TARGET_DB = -20.0
LEVEL_MAX_GAIN_DB = 48.0
# -1 dBFS.
LEVEL_PEAK = 0.891
THREADS = max(1, int(os.environ.get("BRAIN_STT_THREADS", "8")))
# ~0.7 GB resident while loaded. Unloaded when idle, so a box
# that transcribes once a day does not hold it all day.
IDLE_UNLOAD_S = float(os.environ.get("BRAIN_STT_IDLE_UNLOAD_S", "600"))


def available() -> bool:
    return all((PARAKEET_DIR / name).exists() for name in FILES)


def read_vocab(path: Path) -> list[str]:
    """vocab.txt is `<piece> <id>` per line, ids dense from 0; the last id is the blank."""
    pieces: dict[int, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        piece, _, idx = line.rpartition(" ")
        pieces[int(idx)] = piece
    return [pieces[i] for i in range(len(pieces))]


def decode_audio(raw: bytes, max_s: int | None = None) -> Any:
    """Any container ffmpeg reads, as mono int16 samples at 16 kHz, at most max_s + 1 s of it
    (MAX_AUDIO_S by default); None when it reads nothing or fails. The upload goes through a
    temp file because a pipe cannot seek, and an MP4/M4A written with its index at the end
    (common for phone recordings) does not decode from one."""
    import numpy as np

    limit = MAX_AUDIO_S if max_s is None else max_s
    with tempfile.NamedTemporaryFile(prefix="stt-", suffix=".bin") as src:
        src.write(raw)
        src.flush()
        try:
            proc = subprocess.run(
                # file only: an uploaded playlist must not make ffmpeg open anything else.
                ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
                 "-protocol_whitelist", "file", "-i", src.name, "-t", str(limit + 1),
                 "-f", "s16le", "-acodec", "pcm_s16le", "-ac", "1",
                 "-ar", str(RATE), "pipe:1"],
                capture_output=True,
                timeout=DECODE_TIMEOUT_S,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            print(f"[stt] ffmpeg failed: {exc}", file=sys.stderr)
            return None
    if proc.returncode != 0:
        # A half-decoded stream would be transcribed truncated with no error, so it is a 503.
        err = proc.stderr.decode("utf-8", "replace").strip()[-200:]
        print(f"[stt] ffmpeg exited {proc.returncode}: {err}", file=sys.stderr)
        return None
    pcm = proc.stdout[: len(proc.stdout) - len(proc.stdout) % 2]
    if not pcm:
        return None
    # int16, half the RAM of float32 for a long recording; `Parakeet.chunk` scales each chunk.
    return np.frombuffer(pcm, dtype="<i2")


def chunk_bounds(samples: Any, rate: int = RATE) -> list[tuple[int, int]]:
    """[start, end) sample ranges of about CHUNK_S each. Each cut falls on the quietest
    QUIET_WINDOW_S in the SEEK_S before the limit, so a word is not split between chunks, and a
    recording is cut only when more than MIN_TAIL_S would follow (the last chunk may run to
    CHUNK_S + MIN_TAIL_S, well inside the export's 400 s limit)."""
    import numpy as np

    n = len(samples)
    limit, seek, win = CHUNK_S * rate, SEEK_S * rate, int(QUIET_WINDOW_S * rate)
    bounds: list[tuple[int, int]] = []
    start = 0
    # A cut is made only when more than MIN_TAIL_S would follow it, so no chunk is a sliver.
    while n - start > limit + MIN_TAIL_S * rate:
        lo, hi = start + limit - seek, start + limit
        region = np.asarray(samples[lo:hi], dtype=np.float32) ** 2
        usable = len(region) // win
        energy = region[: usable * win].reshape(usable, win).sum(axis=1)
        cut = lo + int(energy.argmin()) * win + win // 2
        bounds.append((start, cut))
        start = cut
    if n > start:
        bounds.append((start, n))
    return bounds


def level(wave: Any, rate: int = RATE) -> Any:
    """A speech compressor with make-up gain, float32 in -1..1 to the same. Parakeet's mel
    features are normalized per clip, so loudness alone should not matter, but measured it does: a
    phone's raw mic puts speech at -45 dBFS or lower, where the mel power of the quietest bins
    meets the preprocessor's log floor, and errors roughly doubled. A soft word after a loud one
    is lifted with it. Downward only above the threshold, which never sits in the room, so the
    pauses keep their place under the speech, raised by the same make-up gain and no more."""
    import numpy as np

    win = max(1, int(rate * LEVEL_WINDOW_S))
    n = len(wave) // win
    if n < 3:
        return wave
    power = np.mean(wave[: n * win].reshape(n, win).astype(np.float64) ** 2, axis=1)
    db = 10 * np.log10(power + 1e-12)
    # Digital silence (a capture starting, a mic another app holds) is not the room: counted, it
    # would put the room at -120 dB and every window of hiss over it would read as speech.
    live = db[db > LEVEL_SILENCE_DB]
    if len(live) < 3:
        return wave
    room = float(np.percentile(live, 10))
    # Loud speech is read from what stands over the room: a clip that is mostly pause would
    # otherwise take the room for its speech and raise the hiss to speech level, which is how
    # Parakeet invents words. A clip with nothing over its room is left as it came.
    speech = db[db > room + LEVEL_SPEECH_DB]
    if len(speech) < 3:
        return wave
    top = float(np.percentile(speech, 95))
    # Never down into the room: squeezing speech toward a noise it barely clears hid the words in
    # it (measured: 37% of words wrong against 32% with this floor).
    threshold = max(top - LEVEL_BELOW_DB, room + LEVEL_OVER_ROOM_DB)
    over = np.maximum(db - threshold, 0.0)
    wanted = -over * (1 - 1 / LEVEL_RATIO)
    gain = np.empty(n)
    g = 0.0
    for i, w in enumerate(wanted.tolist()):
        g += (w - g) * (LEVEL_ATTACK if w < g else LEVEL_RELEASE)
        gain[i] = g
    squeezed = max(top - threshold, 0.0) * (1 - 1 / LEVEL_RATIO)
    makeup = min(LEVEL_TARGET_DB - top + squeezed, LEVEL_MAX_GAIN_DB)
    centers = np.arange(n) * win + win / 2
    per_sample = np.interp(np.arange(len(wave)), centers, 10 ** ((gain + makeup) / 20))
    out = wave * per_sample
    # Peaks the make-up gain pushed past full scale bring the whole clip down, rather than being
    # clipped flat (a clipped word is a different sound to the model).
    peak = float(np.abs(out).max())
    if peak > LEVEL_PEAK:
        out = out * (LEVEL_PEAK / peak)
    return out.astype(np.float32)


def greedy_tdt(
    step: Callable[[Any, int, Any], tuple[Any, Any]],
    frames: Any,
    blank: int,
    initial_state: Any,
) -> list[tuple[int, int, int, float]]:
    """Greedy TDT decoding over one chunk's encoder frames, as NeMo's greedy decoder does it.

    `step(frame, last_token, state)` runs the prediction + joint network once and returns
    (logits over vocab + durations, new state). The state only advances on an emitted token.
    Returns (token, start_frame, end_frame, probability) per emitted token, where the
    probability is the chosen token's softmax over the vocabulary logits.
    """
    import numpy as np

    out: list[tuple[int, int, int, float]] = []
    state = initial_state
    last = blank
    t, emitted = 0, 0
    n_vocab = blank + 1
    while t < len(frames):
        logits, new_state = step(frames[t], last, state)
        logits = np.asarray(logits, dtype=np.float32)
        vocab = logits[:n_vocab]
        token = int(vocab.argmax())
        dur = DURATIONS[int(logits[n_vocab:].argmax())]
        if token != blank:
            shifted = vocab - vocab.max()
            prob = float(np.exp(shifted[token]) / np.exp(shifted).sum())
            out.append((token, t, t + max(dur, 1), prob))
            state, last = new_state, token
            emitted += 1
        if dur > 0:
            t += dur
            emitted = 0
        elif token == blank or emitted >= MAX_SYMBOLS_PER_STEP:
            t += 1
            emitted = 0
    return out


def words_from_tokens(
    vocab: list[str], tokens: list[tuple[int, int, int, float]], offset_s: float
) -> list[dict[str, Any]]:
    """SentencePiece pieces → OpenAI-shaped words. A piece starting with "▁" begins a word;
    the rest (including punctuation) attach to it. Each word's text keeps a leading space,
    which is how `parse_transcript` tells word starts from continuations."""
    words: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    for token, start, end, prob in tokens:
        piece = vocab[token]
        if piece.startswith("<") and piece.endswith(">"):
            continue
        if piece.startswith("▁") or cur is None:
            if cur is not None:
                words.append(cur)
            cur = {"text": piece.lstrip("▁"), "start": start, "end": end, "probs": [prob]}
        else:
            cur["text"] += piece
            cur["end"] = end
            cur["probs"].append(prob)
    if cur is not None:
        words.append(cur)
    return [
        {
            "word": " " + w["text"],
            "start": round(offset_s + w["start"] * FRAME_S, 3),
            "end": round(offset_s + w["end"] * FRAME_S, 3),
            "probability": round(sum(w["probs"]) / len(w["probs"]), 4),
        }
        for w in words
        if w["text"]
    ]


def verbose_json(segments: list[list[dict[str, Any]]], bounds: list[tuple[int, int]]) -> dict:
    """The OpenAI verbose_json body: one segment per chunk."""
    import math

    segs = []
    for words, (start, end) in zip(segments, bounds, strict=True):
        if not words:
            continue
        probs = [max(w["probability"], 1e-6) for w in words]
        segs.append({
            "id": len(segs),
            "start": round(start / RATE, 3),
            "end": round(end / RATE, 3),
            "text": "".join(w["word"] for w in words).strip(),
            "avg_logprob": round(sum(math.log(p) for p in probs) / len(probs), 4),
            "words": words,
        })
    duration = bounds[-1][1] / RATE if bounds else 0.0
    return {
        "task": "transcribe",
        "language": "en",
        "duration": round(duration, 3),
        "text": " ".join(s["text"] for s in segs).strip(),
        "segments": segs,
    }


class Parakeet:
    """The three ONNX graphs and the vocabulary, loaded together."""

    def __init__(self, directory: Path, threads: int):
        import onnxruntime as ort

        opts = ort.SessionOptions()
        # It shares the container's CPU with Kokoro; THREADS leaves Kokoro room on a 16-core box.
        opts.intra_op_num_threads = threads
        cpu = ["CPUExecutionProvider"]
        self.preprocessor = ort.InferenceSession(str(directory / PREPROCESSOR), opts, providers=cpu)
        self.encoder = ort.InferenceSession(str(directory / ENCODER), opts, providers=cpu)
        self.decoder = ort.InferenceSession(str(directory / DECODER), opts, providers=cpu)
        self.vocab = read_vocab(directory / VOCAB)
        self.blank = len(self.vocab) - 1
        shapes = {i.name: i.shape for i in self.decoder.get_inputs()}
        self._state_layers = int(shapes["input_states_1"][0])
        self._state_width = int(shapes["input_states_1"][2])

    def _initial_state(self) -> tuple[Any, Any]:
        import numpy as np

        shape = (self._state_layers, 1, self._state_width)
        return np.zeros(shape, np.float32), np.zeros(shape, np.float32)

    def _step(self, frame: Any, last: int, state: tuple[Any, Any]) -> tuple[Any, Any]:
        import numpy as np

        outputs, s1, s2 = self.decoder.run(
            ["outputs", "output_states_1", "output_states_2"],
            {
                "encoder_outputs": frame[None, :, None],
                "targets": np.array([[last]], dtype=np.int32),
                "target_length": np.array([1], dtype=np.int32),
                "input_states_1": state[0],
                "input_states_2": state[1],
            },
        )
        return np.squeeze(outputs), (s1, s2)

    def chunk(self, samples: Any, offset_s: float) -> list[dict[str, Any]]:
        import numpy as np

        wave = np.asarray(samples, dtype=np.float32)
        if np.asarray(samples).dtype == np.int16:
            wave = wave / 32768.0
        wave = level(wave)[None, :]
        features, feature_lens = self.preprocessor.run(
            ["features", "features_lens"],
            {"waveforms": wave, "waveforms_lens": np.array([wave.shape[1]], dtype=np.int64)},
        )
        encoded, encoded_lens = self.encoder.run(
            ["outputs", "encoded_lengths"], {"audio_signal": features, "length": feature_lens}
        )
        frames = encoded[0].T[: min(int(encoded_lens[0]), encoded.shape[2])]
        tokens = greedy_tdt(self._step, frames, self.blank, self._initial_state())
        return words_from_tokens(self.vocab, tokens, offset_s)


class FairLock:
    """A lock handed to its waiters in arrival order. `threading.Lock` is not: a long recording
    that releases it between chunks and asks again at once usually wins it back, so a room
    utterance queued behind a two-hour voice note would wait for all of it."""

    def __init__(self) -> None:
        self._mutex = threading.Lock()
        self._waiters: deque[threading.Event] = deque()
        self._held = False

    def acquire(self, timeout: float) -> bool:
        with self._mutex:
            if not self._held and not self._waiters:
                self._held = True
                return True
            turn = threading.Event()
            self._waiters.append(turn)
        if turn.wait(timeout):
            return True
        with self._mutex:
            if turn.is_set():  # handed over just as the wait ran out
                return True
            self._waiters.remove(turn)
            return False

    def release(self) -> None:
        with self._mutex:
            if self._waiters:
                self._waiters.popleft().set()  # stays held, now by the next waiter
            else:
                self._held = False


_model: list[Parakeet | None] = []
_lock = FairLock()
_decodes = threading.BoundedSemaphore(MAX_DECODES)
_small = threading.BoundedSemaphore(MAX_SMALL)
_TOO_LONG = object()
_last_used = [0.0]
_reaper_started = [False]


def reap_if_idle(now: float) -> bool:
    """Drop the model (or a remembered failed load) once idle past IDLE_UNLOAD_S."""
    if not _lock.acquire(timeout=0):
        return False
    try:
        if _model and now - _last_used[0] > IDLE_UNLOAD_S:
            if _model[0] is not None:
                print("[stt] parakeet unloaded after idle", file=sys.stderr)
            _model.clear()
            return True
    finally:
        _lock.release()
    return False


def _reaper() -> None:
    while True:
        time.sleep(30)
        reap_if_idle(time.monotonic())


def _get_model() -> Parakeet | None:
    """Callers hold `_lock`. A failed load is remembered (None) until the next unload window,
    so a broken model is not reloaded on every clip."""
    if not _model:
        loaded: Parakeet | None = None
        if available():
            started = time.monotonic()
            try:
                loaded = Parakeet(PARAKEET_DIR, THREADS)
                took = round(time.monotonic() - started, 1)
                print(f"[stt] parakeet loaded in {took} s", file=sys.stderr)
            except Exception as exc:  # noqa: BLE001 — a bad model must not take TTS down
                print(f"[stt] parakeet failed to load: {exc}", file=sys.stderr)
        _model.append(loaded)
        _last_used[0] = time.monotonic()
        if not _reaper_started[0]:
            _reaper_started[0] = True
            threading.Thread(target=_reaper, name="stt-reaper", daemon=True).start()
    return _model[0]


def transcribe(raw: bytes, debug: bool = False) -> dict | None:
    """The upload as verbose_json, or None when the model is not baked or will not load, no
    slot or no turn at the model comes free in time, the audio is longer than MAX_AUDIO_S, or it
    does not decode. Each None is a 503. The model runs one chunk at a time, taken in arrival
    order, so a short clip slips in between a long recording's chunks."""
    if len(raw) <= SMALL_UPLOAD_BYTES:
        body = _transcribe_in(_small, raw, SMALL_AUDIO_S, debug)
        if body is not _TOO_LONG:
            return body
    body = _transcribe_in(_decodes, raw, MAX_AUDIO_S, debug)
    if body is _TOO_LONG:
        print(f"[stt] longer than {MAX_AUDIO_S} s", file=sys.stderr)
        return None
    return body


def _transcribe_in(slots: threading.BoundedSemaphore, raw: bytes, max_s: int, debug: bool) -> Any:
    if not slots.acquire(timeout=SLOT_WAIT_S):
        print("[stt] every upload slot is busy", file=sys.stderr)
        return None
    try:
        samples = decode_audio(raw, max_s)
        if samples is None or len(samples) == 0:
            return None
        if len(samples) > max_s * RATE:
            return _TOO_LONG
        started = time.monotonic()
        bounds = chunk_bounds(samples)
        segments = []
        for s, e in bounds:
            if not _lock.acquire(timeout=WAIT_S):
                print("[stt] busy past the wait", file=sys.stderr)
                return None
            try:
                model = _get_model()
                if model is None:
                    return None
                _last_used[0] = time.monotonic()
                segments.append(model.chunk(samples[s:e], s / RATE))
                _last_used[0] = time.monotonic()
            finally:
                _lock.release()
    finally:
        slots.release()
    body = verbose_json(segments, bounds)
    if debug:
        took = round((time.monotonic() - started) * 1000)
        print(f"[stt] {body['duration']:.1f}s in {took} ms", file=sys.stderr)
    return body


def health() -> dict[str, Any]:
    return {
        "stt_available": available(),
        "stt_loaded": bool(_model and _model[0] is not None),
        "stt_model": MODEL_NAME,
    }
