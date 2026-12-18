"""Parakeet speech-to-text: NVIDIA's Parakeet TDT 0.6B v2 (CC-BY-4.0), English, on the CPU.

The box's other STT engine beside whisper.cpp (docs/plans/PARAKEET_STT_PLAN.md). Whisper's
encoder always chews a fixed 30 s window, so a four-second room utterance cost ~10 s on this
CPU (ROOM_ENDPOINT_PLAN.md §10.4ca). Parakeet's FastConformer encoder costs in proportion to
the audio, and it scores better than whisper large-v3 on the Open ASR leaderboard. It runs on
the CPU on purpose: the iGPU belongs to the LLM engines, and one more GPU process is the
co-residence risk the Gufo/ComfyUI hang made concrete.

It answers in whisper-server's verbose_json shape so the api's one parser
(`jbrain.transcribe.parse_transcript`) reads both engines: per-word start/end from the TDT
frame each token was emitted on and its duration head, and per-word probability from the
joint network's softmax for the chosen token.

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
# Matches the api's `whisper_max_bytes` with headroom for the multipart envelope.
MAX_UPLOAD_BYTES = 110 * 1024 * 1024
DECODE_TIMEOUT_S = 300
# Longer recordings go to whisper (the route answers 503). It bounds both the decoded audio
# held in RAM (float32 at 16 kHz is ~3.8 MB a minute) and how long one job holds the model.
MAX_AUDIO_S = int(os.environ.get("BRAIN_STT_MAX_AUDIO_S", str(30 * 60)))
# A clip that finds another being transcribed waits this long, then answers busy so the api
# falls back to whisper at once instead of spending its whole timeout queued here.
BUSY_WAIT_S = float(os.environ.get("BRAIN_STT_BUSY_WAIT_S", "2"))
# A remainder shorter than this joins the chunk before it: a sliver of trailing noise decoded
# on its own comes back as an invented word ("Uh", "Yeah.").
MIN_TAIL_S = 5
THREADS = max(1, int(os.environ.get("BRAIN_STT_THREADS", "8")))
# ~0.7 GB resident while loaded. Unloaded when idle, like whisper's llama-swap ttl, so a box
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


def decode_audio(raw: bytes) -> Any:
    """Any container ffmpeg reads, as mono float32 samples at 16 kHz, at most MAX_AUDIO_S + 1 s
    of it; None when it reads nothing or fails. The upload goes through a temp file because a
    pipe cannot seek, and an MP4/M4A written with its index at the end (common for phone
    recordings) does not decode from one."""
    import numpy as np

    with tempfile.NamedTemporaryFile(prefix="stt-", suffix=".bin") as src:
        src.write(raw)
        src.flush()
        try:
            proc = subprocess.run(
                ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-i", src.name,
                 "-t", str(MAX_AUDIO_S + 1), "-f", "s16le", "-acodec", "pcm_s16le", "-ac", "1",
                 "-ar", str(RATE), "pipe:1"],
                capture_output=True,
                timeout=DECODE_TIMEOUT_S,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            print(f"[stt] ffmpeg failed: {exc}", file=sys.stderr)
            return None
    if proc.returncode != 0:
        # A half-decoded stream would be transcribed truncated with no error; whisper gets it.
        err = proc.stderr.decode("utf-8", "replace").strip()[-200:]
        print(f"[stt] ffmpeg exited {proc.returncode}: {err}", file=sys.stderr)
        return None
    pcm = proc.stdout[: len(proc.stdout) - len(proc.stdout) % 2]
    if not pcm:
        return None
    return np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0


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
    """SentencePiece pieces → whisper-shaped words. A piece starting with "▁" begins a word;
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
    """The whisper-server/OpenAI verbose_json body: one segment per chunk."""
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

        wave = np.asarray(samples, dtype=np.float32)[None, :]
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


_model: list[Parakeet | None] = []
_lock = threading.Lock()
_last_used = [0.0]
_reaper_started = [False]


def reap_if_idle(now: float) -> bool:
    """Drop the model (or a remembered failed load) once idle past IDLE_UNLOAD_S."""
    with _lock:
        if _model and now - _last_used[0] > IDLE_UNLOAD_S:
            if _model[0] is not None:
                print("[stt] parakeet unloaded after idle", file=sys.stderr)
            _model.clear()
            return True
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
    """The upload as verbose_json, or None when the model is not baked, will not load, is busy
    with another clip past BUSY_WAIT_S, the audio is longer than MAX_AUDIO_S, or it does not
    decode. Each None is a 503 the api answers by asking whisper. One clip at a time, decode
    included, so concurrent long uploads cannot stack their decoded audio in RAM."""
    if not _lock.acquire(timeout=BUSY_WAIT_S):
        print("[stt] busy with another clip; the api will use whisper", file=sys.stderr)
        return None
    try:
        samples = decode_audio(raw)
        if samples is None or len(samples) == 0:
            return None
        if len(samples) > MAX_AUDIO_S * RATE:
            print(f"[stt] longer than {MAX_AUDIO_S} s; the api will use whisper", file=sys.stderr)
            return None
        model = _get_model()
        if model is None:
            return None
        _last_used[0] = time.monotonic()
        started = time.monotonic()
        bounds = chunk_bounds(samples)
        segments = [model.chunk(samples[s:e], s / RATE) for s, e in bounds]
        _last_used[0] = time.monotonic()
    finally:
        _lock.release()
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
