"""Parakeet speech-to-text in the `tts-stt` speech service (deploy/tts-stt/stt_parakeet.py) and
its OpenAI-style route on tts_server.py.

The ONNX graphs live only in the tts-stt image, so the decoder is driven by a scripted joint
network: these tests pin the greedy TDT walk (durations, blanks, the per-frame symbol cap), the
SentencePiece-to-word fold with its timestamps and confidences, the quiet-spot chunking of long
recordings, and that the verbose_json it answers is what the api's one parser reads.
"""

import importlib.util
import io
import json
import math
import shutil
import sys
import types
import wave
from pathlib import Path

import numpy as np
import pytest

from jbrain.transcribe import Word, parse_transcript

_DIR = Path(__file__).resolve().parents[3] / "deploy" / "tts-stt"
_DOCKERFILE = _DIR.parent / "Dockerfile.tts-stt"


def _load(name: str) -> types.ModuleType:
    spec = importlib.util.spec_from_file_location(name, _DIR / f"{name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def stt() -> types.ModuleType:
    return _load("stt_parakeet")


BLANK = 4
VOCAB = ["▁He", "llo", "▁world", ".", "<blk>"]


def _logits(token: int, duration: int, confidence: float = 5.0) -> np.ndarray:
    """Joint-network output: vocab logits (the chosen token `confidence` above the rest), then
    the five duration logits with `duration` chosen."""
    vocab = np.zeros(BLANK + 1, np.float32)
    vocab[token] = confidence
    durations = np.zeros(5, np.float32)
    durations[duration] = 1.0
    return np.concatenate([vocab, durations])


def _scripted(script: list[np.ndarray]):  # type: ignore[no-untyped-def]
    calls: list[tuple[int, int, object]] = []

    def step(frame: np.ndarray, last: int, state: object) -> tuple[np.ndarray, object]:
        calls.append((int(frame[0]), last, state))
        return script[len(calls) - 1], len(calls)

    return step, calls


def test_greedy_tdt_follows_durations_and_carries_state_only_on_emission(
    stt: types.ModuleType,
) -> None:
    frames = np.arange(8, dtype=np.float32)[:, None]
    step, calls = _scripted(
        [
            _logits(0, 2),  # t0: "▁He", jump 2
            _logits(1, 0),  # t2: "llo", stay
            _logits(BLANK, 0),  # t2: blank with duration 0 still moves on one frame
            _logits(2, 3, confidence=1e-4),  # t3: "▁world", barely ahead of the rest, jump 3
            _logits(3, 4),  # t6: ".", jump 4, off the end
        ]
    )
    out = stt.greedy_tdt(step, frames, BLANK, "s0")

    assert [(tok, start, end) for tok, start, end, _ in out] == [
        (0, 0, 2),
        (1, 2, 3),
        (2, 3, 6),
        (3, 6, 10),
    ]
    assert out[2][3] == pytest.approx(0.2, abs=1e-3)  # five near-equal logits
    assert out[0][3] == pytest.approx(math.exp(5) / (math.exp(5) + 4))
    # Frames visited, the token fed back, and the state threaded only through emissions.
    assert [(f, last) for f, last, _ in calls] == [(0, 4), (2, 0), (2, 1), (3, 1), (6, 2)]
    assert [s for _, _, s in calls] == ["s0", 1, 2, 2, 4]


def test_greedy_tdt_moves_on_after_too_many_symbols_on_one_frame(
    stt: types.ModuleType,
) -> None:
    cap = stt.MAX_SYMBOLS_PER_STEP
    step, calls = _scripted([_logits(0, 0)] * cap + [_logits(BLANK, 1)])
    out = stt.greedy_tdt(step, np.zeros((2, 1), np.float32), BLANK, None)

    assert len(out) == cap and all(start == 0 for _, start, _, _ in out)
    assert [f for f, _, _ in calls] == [0] * cap + [0]  # the scripted frame values are all 0
    assert len(calls) == cap + 1


def test_tokens_fold_into_whisper_shaped_words(stt: types.ModuleType) -> None:
    tokens = [(0, 0, 2, 0.9), (1, 2, 3, 0.7), (2, 3, 6, 0.5), (3, 6, 7, 1.0), (4, 7, 8, 1.0)]
    words = stt.words_from_tokens(VOCAB, tokens, offset_s=10.0)

    assert words == [
        {"word": " Hello", "start": 10.0, "end": 10.24, "probability": 0.8},
        {"word": " world.", "start": 10.24, "end": 10.56, "probability": 0.75},
    ]


def test_verbose_json_reads_back_through_the_apis_parser(stt: types.ModuleType) -> None:
    words = stt.words_from_tokens(VOCAB, [(0, 1, 2, 0.9), (1, 2, 3, 0.7), (2, 4, 6, 0.5)], 0.0)
    rate = stt.RATE
    body = stt.verbose_json([words, []], [(0, 2 * rate), (2 * rate, 3 * rate)])

    assert body["duration"] == 3.0 and body["language"] == "en"
    assert len(body["segments"]) == 1  # the silent chunk adds no segment
    transcript = parse_transcript(json.dumps(body))
    assert transcript.text == "Hello world"
    assert transcript.duration_ms == 3000
    assert transcript.words == (
        Word(text="Hello", start_ms=80, end_ms=240, confidence=0.8),
        Word(text="world", start_ms=320, end_ms=480, confidence=0.5),
    )


def test_a_short_recording_is_one_chunk(stt: types.ModuleType) -> None:
    assert stt.chunk_bounds(np.zeros(5 * stt.RATE, np.float32)) == [(0, 5 * stt.RATE)]
    assert stt.chunk_bounds(np.zeros(0, np.float32)) == []


def test_a_long_recording_is_cut_at_its_quiet_spot(stt: types.ModuleType) -> None:
    rate = stt.RATE
    samples = np.full(250 * rate, 0.5, np.float32)
    quiet = (stt.CHUNK_S - 4) * rate  # four seconds before the limit, inside the seek window
    samples[quiet : quiet + rate // 5] = 0.0
    bounds = stt.chunk_bounds(samples)

    assert bounds[0][0] == 0 and bounds[-1][1] == len(samples)
    assert all(a[1] == b[0] for a, b in zip(bounds, bounds[1:], strict=False))
    assert all(end - start <= (stt.CHUNK_S + stt.MIN_TAIL_S) * rate for start, end in bounds)
    assert all(end - start > stt.MIN_TAIL_S * rate for start, end in bounds)
    assert quiet <= bounds[0][1] < quiet + rate // 5


def test_a_short_tail_joins_the_chunk_before_it(stt: types.ModuleType) -> None:
    """A sliver past the limit decoded on its own comes back as an invented word."""
    rate = stt.RATE
    samples = np.full((stt.CHUNK_S + stt.MIN_TAIL_S - 1) * rate, 0.5, np.float32)
    assert stt.chunk_bounds(samples) == [(0, len(samples))]


def test_read_vocab_orders_pieces_by_id(stt: types.ModuleType, tmp_path: Path) -> None:
    path = tmp_path / "vocab.txt"
    path.write_text("▁b 1\n<unk> 0\n\n<blk> 2\n", encoding="utf-8")
    assert stt.read_vocab(path) == ["<unk>", "▁b", "<blk>"]


class _FakeModel:
    """Stands in for the three ONNX graphs: one word per chunk, at the chunk's offset."""

    def __init__(self, directory: Path, threads: int) -> None:
        self.chunks: list[tuple[int, float]] = []

    def chunk(self, samples: np.ndarray, offset_s: float) -> list[dict]:
        self.chunks.append((len(samples), offset_s))
        return [{"word": " hi", "start": offset_s, "end": offset_s + 0.4, "probability": 0.9}]


@pytest.fixture
def baked(stt: types.ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    for name in stt.FILES:
        (tmp_path / name).write_bytes(b"x")
    monkeypatch.setattr(stt, "PARAKEET_DIR", tmp_path)
    monkeypatch.setattr(stt, "Parakeet", _FakeModel)
    monkeypatch.setattr(stt, "_reaper_started", [True])  # no idle-unload thread in tests
    return stt


def test_transcribe_loads_once_and_answers_verbose_json(
    baked: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    rate = baked.RATE
    monkeypatch.setattr(
        baked, "decode_audio", lambda raw, max_s=None: np.zeros(3 * rate, np.float32)
    )
    first = baked.transcribe(b"clip")
    second = baked.transcribe(b"clip")

    assert first == second
    assert first["text"] == "hi" and first["duration"] == 3.0
    assert baked.health() == {
        "stt_available": True,
        "stt_loaded": True,
        "stt_model": "parakeet-tdt-0.6b-v2",
    }
    model = baked._model[0]
    assert model.chunks == [(3 * rate, 0.0), (3 * rate, 0.0)]


def test_an_idle_model_is_unloaded_and_reloads_on_the_next_clip(
    baked: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(baked, "decode_audio", lambda raw, max_s=None: np.zeros(160, np.float32))
    baked.transcribe(b"clip")
    used = baked._last_used[0]
    assert baked.reap_if_idle(used + baked.IDLE_UNLOAD_S - 1) is False
    assert baked.health()["stt_loaded"] is True
    assert baked.reap_if_idle(used + baked.IDLE_UNLOAD_S + 1) is True
    assert baked.health()["stt_loaded"] is False
    assert baked.transcribe(b"clip") is not None
    assert baked.health()["stt_loaded"] is True


def test_a_clip_that_finds_the_model_busy_waits_its_turn(
    baked: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """There is no other engine to hand a busy clip to, so it queues; only a wait past WAIT_S
    is a 503."""
    import threading

    monkeypatch.setattr(baked, "decode_audio", lambda raw, max_s=None: np.zeros(160, np.float32))
    assert baked._lock.acquire(timeout=0)
    answers: list[object] = []
    waiter = threading.Thread(target=lambda: answers.append(baked.transcribe(b"clip")))
    waiter.start()
    waiter.join(0.2)
    assert waiter.is_alive() and not answers
    baked._lock.release()
    waiter.join(5)
    assert answers and answers[0] is not None

    monkeypatch.setattr(baked, "WAIT_S", 0.01)
    assert baked._lock.acquire(timeout=0)
    try:
        assert baked.transcribe(b"clip") is None
    finally:
        baked._lock.release()


def test_the_model_lock_is_handed_over_in_arrival_order(baked: types.ModuleType) -> None:
    """A long recording that releases between chunks and asks again goes behind a clip that
    was already waiting, so a room utterance waits one chunk, not the whole recording."""
    import threading

    lock = baked.FairLock()
    order: list[str] = []
    assert lock.acquire(timeout=0)

    def short() -> None:
        assert lock.acquire(timeout=5)
        order.append("short")
        lock.release()

    t = threading.Thread(target=short)
    t.start()
    while not lock._waiters:
        pass
    lock.release()
    assert lock.acquire(timeout=5)  # the long job's next chunk
    order.append("long")
    lock.release()
    t.join(5)
    assert order == ["short", "long"]
    assert lock.acquire(timeout=0)  # free again once nobody waits
    lock.release()


def test_a_timed_out_waiter_leaves_the_queue(baked: types.ModuleType) -> None:
    lock = baked.FairLock()
    assert lock.acquire(timeout=0)
    assert lock.acquire(timeout=0.01) is False
    assert not lock._waiters
    lock.release()
    assert lock.acquire(timeout=0)


def test_a_long_recording_is_heard_chunk_by_chunk(
    baked: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    rate = baked.RATE
    monkeypatch.setattr(baked, "CHUNK_S", 2)
    monkeypatch.setattr(baked, "SEEK_S", 1)
    monkeypatch.setattr(baked, "MIN_TAIL_S", 1)
    monkeypatch.setattr(baked, "decode_audio", lambda raw, max_s=None: np.zeros(7 * rate, np.int16))
    body = baked.transcribe(b"clip")
    assert body is not None and body["duration"] == 7.0
    chunks = baked._model[0].chunks
    assert len(chunks) > 1 and sum(n for n, _ in chunks) == 7 * rate


def test_a_small_clip_is_not_held_behind_two_large_uploads(
    baked: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Long recordings have their own slots: a spoken turn must not wait for a whole recording
    to finish, which is what the fair model lock exists to prevent."""
    monkeypatch.setattr(baked, "decode_audio", lambda raw, max_s=None: np.zeros(160, np.int16))
    monkeypatch.setattr(baked, "SLOT_WAIT_S", 0.01)
    held = [baked._decodes.acquire(timeout=0) for _ in range(baked.MAX_DECODES)]
    try:
        assert all(held)
        assert baked.transcribe(b"clip") is not None
        assert baked.transcribe(b"x" * (baked.SMALL_UPLOAD_BYTES + 1)) is None
    finally:
        for _ in held:
            baked._decodes.release()


def test_memory_is_bounded_by_what_a_small_upload_decodes_to(
    baked: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Low-bitrate audio is tiny for its length, so a small upload is decoded only as far as
    SMALL_AUDIO_S; one that runs past it is heard again under a long recording's slot."""
    monkeypatch.setattr(baked, "SMALL_AUDIO_S", 2)
    rate = baked.RATE
    limits: list[int | None] = []

    def decode(raw: bytes, max_s: int | None = None) -> np.ndarray:
        limits.append(max_s)
        return np.zeros(((max_s or 0) + 1) * rate if max_s == 2 else 5 * rate, np.int16)

    monkeypatch.setattr(baked, "decode_audio", decode)
    body = baked.transcribe(b"tiny but long")
    assert limits == [2, baked.MAX_AUDIO_S]
    assert body is not None and body["duration"] == 5.0

    monkeypatch.setattr(baked, "SLOT_WAIT_S", 0.01)
    limits.clear()
    held = [baked._decodes.acquire(timeout=0) for _ in range(baked.MAX_DECODES)]
    try:
        assert baked.transcribe(b"tiny but long") is None
        assert limits == [2]
    finally:
        for _ in held:
            baked._decodes.release()


def test_int16_audio_reaches_the_preprocessor_as_unit_floats(stt: types.ModuleType) -> None:
    seen: list[np.ndarray] = []

    class _Stop(Exception):
        pass

    class _Pre:
        def run(self, _names: list[str], feeds: dict[str, np.ndarray]) -> None:
            seen.append(feeds["waveforms"])
            raise _Stop

    model = object.__new__(stt.Parakeet)
    model.preprocessor = _Pre()
    with pytest.raises(_Stop):
        model.chunk(np.array([-32768, 0, 16384, 32767], np.int16), 0.0)
    wave = seen[0]
    assert wave.dtype == np.float32 and wave.shape == (1, 4)
    assert wave.min() == -1.0 and wave.max() < 1.0 and wave[0, 2] == 0.5


def _tone(seconds: float, amp: float, rate: int = 16000) -> np.ndarray:
    t = np.arange(int(seconds * rate)) / rate
    return (amp * np.sin(2 * np.pi * 220 * t)).astype(np.float32)


def _db(x: np.ndarray) -> float:
    return float(10 * np.log10(np.mean(x.astype(np.float64) ** 2)))


def _room(seconds: float, db: float, seed: int = 0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return rng.normal(0, 10 ** (db / 20), int(seconds * 16000)).astype(np.float32)


def test_quiet_speech_is_raised_to_the_target_level(stt: types.ModuleType) -> None:
    # A soft voice on a phone's raw mic, -50 dBFS, between pauses in a quiet room.
    said = np.concatenate([_room(0.5, -80), _tone(2.0, 10 ** (-47 / 20)), _room(0.5, -80, 1)])
    out = stt.level(said)
    assert out.dtype == np.float32 and out.shape == said.shape
    # A steady tone is all loud speech: squeezed by the ratio, then made up to the target.
    assert abs(_db(out[8000:40000]) - stt.LEVEL_TARGET_DB) < 1.0


def test_a_soft_word_after_a_loud_one_is_brought_closer(stt: types.ModuleType) -> None:
    loud, soft = _tone(1.0, 0.3), _tone(1.0, 0.003)
    out = stt.level(np.concatenate([loud, soft]))
    before = _db(loud) - _db(soft)
    after = _db(out[: len(loud)]) - _db(out[len(loud) :])
    # 40 dB apart, squeezed 3:1 above 18 dB under the loud part: about 22 dB apart now.
    assert before > 39 and after < before - 10


def test_soft_speech_is_never_squeezed_into_the_room(stt: types.ModuleType) -> None:
    # Speech 17 dB over a hiss: squeezed toward it from 18 dB down, the words sank into it.
    room = _room(1.0, -70)
    said = np.concatenate([room, _tone(1.0, 0.003) + room, room])
    out = stt.level(said)
    gap = _db(out[16000:32000]) - _db(out[:16000])
    assert _db(said[16000:32000]) - _db(said[:16000]) > 16
    assert gap > stt.LEVEL_OVER_ROOM_DB


def test_a_clip_that_is_mostly_pause_does_not_raise_its_hiss(stt: types.ModuleType) -> None:
    # Ten seconds of room and one short word: the room is not taken for the speech.
    said = _room(10.0, -65)
    said[80000:83200] += _tone(0.2, 10 ** (-26 / 20))
    out = stt.level(said)
    # The word goes to the target and the room stays far under it (before, the room went there).
    assert abs(_db(out[80000:83200]) - stt.LEVEL_TARGET_DB) < 2
    assert _db(out[:80000]) < stt.LEVEL_TARGET_DB - 20
    assert np.abs(out).max() <= stt.LEVEL_PEAK + 1e-6
    # Only hiss, nothing over it: as it came, even behind digital silence (a capture starting).
    hiss = _room(5.0, -65)
    assert stt.level(hiss) is hiss
    lead_in = np.concatenate([np.zeros(16000, np.float32), hiss])
    assert stt.level(lead_in) is lead_in


def test_quiet_speech_between_digital_silence_is_still_levelled(stt: types.ModuleType) -> None:
    # Pauses that are exact zeros (a browser's noise suppression), around speech whose level moves.
    zeros = np.zeros(8000, np.float32)
    said = np.concatenate([zeros, _tone(0.5, 0.004), _tone(0.5, 0.0008), _tone(0.5, 0.004), zeros])
    out = stt.level(said)
    assert out is not said
    assert _db(out[8000:16000]) > _db(said[8000:16000]) + 20


def test_the_lift_is_capped_peaks_kept_and_silence_left_alone(stt: types.ModuleType) -> None:
    faint = np.concatenate([_room(0.5, -85), _tone(1.0, 10 ** (-75 / 20))])
    assert _db(stt.level(faint)[8000:]) - _db(faint[8000:]) <= stt.LEVEL_MAX_GAIN_DB + 0.5
    silent = np.zeros(16000, np.float32)
    assert stt.level(silent) is silent
    loud = np.concatenate([_room(0.5, -60), _tone(1.0, 1.0)])
    assert np.abs(stt.level(loud)).max() <= stt.LEVEL_PEAK + 1e-6


def test_the_model_hears_the_levelled_audio(stt: types.ModuleType) -> None:
    seen: list[np.ndarray] = []

    class _Stop(Exception):
        pass

    class _Pre:
        def run(self, _names: list[str], feeds: dict[str, np.ndarray]) -> None:
            seen.append(feeds["waveforms"])
            raise _Stop

    model = object.__new__(stt.Parakeet)
    model.preprocessor = _Pre()
    quiet = np.round(np.concatenate([_room(0.5, -80), _tone(1.0, 0.003)]) * 32767).astype(np.int16)
    with pytest.raises(_Stop):
        model.chunk(quiet, 0.0)
    assert _db(seen[0]) > _db(quiet / 32768.0) + 20


def test_audio_over_the_cap_is_refused(
    baked: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert baked.MAX_AUDIO_S >= 3 * 60 * 60
    monkeypatch.setattr(baked, "MAX_AUDIO_S", 2)
    monkeypatch.setattr(baked, "SMALL_AUDIO_S", 1)
    monkeypatch.setattr(
        baked, "decode_audio", lambda raw, max_s=None: np.zeros(3 * baked.RATE, np.float32)
    )
    assert baked.transcribe(b"clip") is None
    assert baked.health()["stt_loaded"] is False  # refused before the model was loaded


def test_transcribe_is_none_without_weights_or_audio(
    stt: types.ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(stt, "PARAKEET_DIR", tmp_path)
    monkeypatch.setattr(stt, "decode_audio", lambda raw, max_s=None: np.zeros(160, np.float32))
    assert stt.transcribe(b"clip") is None
    assert stt.health()["stt_available"] is False
    monkeypatch.setattr(stt, "decode_audio", lambda raw, max_s=None: None)
    assert stt.transcribe(b"clip") is None


def test_a_model_that_will_not_load_is_none_not_a_crash(
    baked: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(directory: Path, threads: int) -> None:
        raise RuntimeError("bad graph")

    monkeypatch.setattr(baked, "Parakeet", broken)
    monkeypatch.setattr(baked, "decode_audio", lambda raw, max_s=None: np.zeros(160, np.float32))
    assert baked.transcribe(b"clip") is None
    assert baked.health()["stt_loaded"] is False


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
def test_decode_audio_resamples_any_container_to_16k_mono(stt: types.ModuleType) -> None:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(8000)
        w.writeframes(b"\x00\x40\x00\x40" * 8000)  # one second, both channels at 0.5
    samples = stt.decode_audio(buf.getvalue())

    assert samples.dtype == np.int16  # half the RAM of float32 for a long recording
    assert abs(len(samples) - stt.RATE) < 100
    assert float(np.median(samples)) / 32768 == pytest.approx(0.5, abs=0.01)
    assert stt.decode_audio(b"not audio at all") is None


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
def test_decode_audio_reads_an_m4a_with_its_index_at_the_end(
    stt: types.ModuleType, tmp_path: Path
) -> None:
    """Phone recordings put the MP4 index after the audio; a pipe cannot seek back to it."""
    import subprocess

    out = tmp_path / "end.m4a"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=1",
            "-c:a",
            "aac",
            "-movflags",
            "-faststart",
            str(out),
        ],
        check=True,
    )
    samples = stt.decode_audio(out.read_bytes())
    assert samples is not None and abs(len(samples) - stt.RATE) < 2000


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
def test_decode_audio_is_none_when_ffmpeg_fails_part_way(stt: types.ModuleType) -> None:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\x00\x40" * 16000)
    flac = buf.getvalue()
    assert stt.decode_audio(flac[:30]) is None  # a header with no audio behind it


def test_dockerfile_bakes_the_pinned_weights(stt: types.ModuleType) -> None:
    """The route answers only if the image bakes the files under the names the module reads,
    from one pinned revision, each checked by hash."""
    dockerfile = _DOCKERFILE.read_text()
    assert "istupakov/parakeet-tdt-0.6b-v2-onnx/resolve/{rev}/{name}" in dockerfile
    for name in stt.FILES:
        assert f'"{name}": "' in dockerfile
    assert 'Path("/opt/parakeet")' in dockerfile and str(stt.PARAKEET_DIR) == "/opt/parakeet"
    assert "digest.hexdigest() != sha" in dockerfile


# --- The OpenAI-style route on tts_server.py --------------------------------------------------


def _multipart(fields: dict[str, bytes]) -> tuple[str, bytes]:
    boundary = "jbrainboundary42"
    out = b""
    for name, value in fields.items():
        disposition = f'form-data; name="{name}"'
        if name == "file":
            disposition += '; filename="clip.wav"'
        out += f"--{boundary}\r\nContent-Disposition: {disposition}\r\n\r\n".encode()
        out += value + b"\r\n"
    out += f"--{boundary}--\r\n".encode()
    return f"multipart/form-data; boundary={boundary}", out


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> types.ModuleType:
    for name in ("kokoro_onnx", "misaki", "misaki.en", "misaki.espeak"):
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
    return _load("tts_server")


def test_multipart_file_returns_the_file_bytes_exactly(server: types.ModuleType) -> None:
    audio = bytes(range(256)) * 4  # every byte value, CRLFs included
    ctype, body = _multipart({"model": b"parakeet", "file": audio, "language": b"en"})
    assert server.multipart_file(ctype, body) == audio
    ctype, body = _multipart({"model": b"parakeet"})
    assert server.multipart_file(ctype, body) is None
    assert server.multipart_file("application/json", b"{}") is None


def test_the_transcription_route_answers_verbose_json_or_503(
    server: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    from http.server import ThreadingHTTPServer
    from threading import Thread
    from urllib.error import HTTPError
    from urllib.request import Request, urlopen

    answers: list[dict | None] = [{"text": "hi", "segments": []}, None]
    heard: list[bytes] = []

    def fake(raw: bytes, debug: bool = False) -> dict | None:
        heard.append(raw)
        return answers.pop(0)

    monkeypatch.setattr(server.stt_parakeet, "transcribe", fake)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    Thread(target=httpd.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{httpd.server_address[1]}/v1/audio/transcriptions"
    ctype, body = _multipart({"model": b"parakeet", "file": b"RIFFclip"})
    try:
        req = Request(url, data=body, method="POST", headers={"Content-Type": ctype})
        with urlopen(req) as resp:
            assert json.loads(resp.read()) == {"text": "hi", "segments": []}
        assert heard == [b"RIFFclip"]
        for data, headers, code in [
            (body, {"Content-Type": ctype}, 503),  # the model said no
            (b"{}", {"Content-Type": "application/json"}, 400),  # no file part
        ]:
            with pytest.raises(HTTPError) as err:
                urlopen(Request(url, data=data, method="POST", headers=headers))
            assert err.value.code == code
    finally:
        httpd.shutdown()


def test_an_oversize_upload_is_refused_and_closes_its_connection(
    server: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    import http.client
    from http.server import ThreadingHTTPServer
    from threading import Thread

    monkeypatch.setattr(server.stt_parakeet, "MAX_UPLOAD_BYTES", 10)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", httpd.server_address[1])
        conn.request("POST", "/v1/audio/transcriptions", body=b"x" * 11)
        resp = conn.getresponse()
        assert resp.status == 413
        assert resp.getheader("Connection") == "close"
        conn.close()
    finally:
        httpd.shutdown()
