"""`jbrain.video.narration`: lines spoken through a faked `/tts`, and where they start."""

from __future__ import annotations

import asyncio
import io
import struct

import httpx
import numpy as np
import pytest
import soundfile as sf

from jbrain.api.panel_agent import Voice
from jbrain.video import audio_data, recipes
from jbrain.video import narration as nar


def kokoro_wav(seconds: float, rate: int = 24000, subtype: str = "PCM_16") -> bytes:
    buf = io.BytesIO()
    sf.write(buf, np.zeros(int(seconds * rate), np.float32), rate, format="WAV", subtype=subtype)
    return buf.getvalue()


VOICE = Voice(params={"voice": "af_heart", "speed": "1.1"}, lexicon={"Titusville": "Tight us"})


async def test_lines_speak_in_the_owner_voice() -> None:
    seen: list[dict[str, str]] = []

    async def fetch(params: dict[str, str]) -> bytes:
        seen.append(params)
        return kokoro_wav(0.5 * len(seen))

    lines = ["  Welcome to Titusville. ", "Goodbye."]
    clips = await nar.synthesize(lines, voice=VOICE, fetch=fetch)
    assert [c.text for c in clips] == ["Welcome to Titusville.", "Goodbye."]
    assert [c.duration_s for c in clips] == [0.5, 1.0]
    assert clips[0].wav[:4] == b"RIFF"
    assert seen[0] == {"text": "Welcome to Tight us.", "voice": "af_heart", "speed": "1.1"}


async def test_through_the_tts_service() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["text"] == "Hello."
        if request.url.path == "/mouth":
            assert request.method == "POST" and request.content[:4] == b"RIFF"
            return httpx.Response(200, json={"cues": [{"start": 0, "end": 0.4, "value": "C"}]})
        assert request.url.path == "/tts"
        return httpx.Response(200, content=kokoro_wav(1.25, subtype="FLOAT"))

    real = httpx.AsyncClient

    def client(**kw: object) -> httpx.AsyncClient:
        return real(transport=httpx.MockTransport(handler), **kw)  # type: ignore[arg-type]

    mp = pytest.MonkeyPatch()
    mp.setattr(nar.httpx, "AsyncClient", client)
    try:
        clips = await nar.synthesize(["Hello."], voice=None, tts_url="http://tts-stt:8000/")
    finally:
        mp.undo()
    assert clips[0].duration_s == 1.25
    assert clips[0].mouth == [{"start": 0.0, "end": 0.4, "value": "C"}]


async def test_each_line_gets_its_mouth_cues() -> None:
    lip_read: list[tuple[int, str]] = []

    async def fetch(params: dict[str, str]) -> bytes:
        return kokoro_wav(0.5)

    async def mouth(wav: bytes, text: str) -> list[dict[str, object]] | None:
        lip_read.append((len(wav), text))
        if text == "Quiet.":
            return None
        return [{"start": 0, "end": 0.2, "value": "B"}, {"start": 0.2, "end": 0.1, "value": "A"}]

    clips = await nar.synthesize(["Hi.", "Quiet."], voice=None, fetch=fetch, mouth=mouth)
    assert [c.mouth for c in clips] == [[{"start": 0.0, "end": 0.2, "value": "B"}], None]
    assert sorted(t for _, t in lip_read) == ["Hi.", "Quiet."]


async def test_a_failed_lip_read_keeps_the_line() -> None:
    async def fetch(params: dict[str, str]) -> bytes:
        return kokoro_wav(0.5)

    async def mouth(wav: bytes, text: str) -> list[dict[str, object]] | None:
        raise httpx.ConnectError("down")

    clips = await nar.synthesize(["Hi."], voice=None, fetch=fetch, mouth=mouth)
    assert clips[0].duration_s == 0.5 and clips[0].mouth is None


async def test_a_service_without_lip_sync_speaks_without_cues() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/mouth":
            return httpx.Response(503, content=b"lip sync unavailable")
        return httpx.Response(200, content=kokoro_wav(0.5))

    real = httpx.AsyncClient

    def client(**kw: object) -> httpx.AsyncClient:
        return real(transport=httpx.MockTransport(handler), **kw)  # type: ignore[arg-type]

    mp = pytest.MonkeyPatch()
    mp.setattr(nar.httpx, "AsyncClient", client)
    try:
        clips = await nar.synthesize(["Hello."], voice=None, tts_url="http://tts-stt:8000")
    finally:
        mp.undo()
    assert clips[0].mouth is None


def test_clean_cues_keeps_only_known_forward_shapes() -> None:
    raw = [
        {"start": "0.1", "end": 0.3, "value": "X"},
        {"start": 0.3, "end": 0.3, "value": "A"},
        {"start": -1, "end": 0.2, "value": "A"},
        {"start": 0.3, "end": 0.5, "value": "Z"},
        {"start": "soon", "end": 0.5, "value": "A"},
        {"end": 0.5, "value": "A"},
        "C",
    ]
    assert nar.clean_cues(raw) == [{"start": 0.1, "end": 0.3, "value": "X"}]
    assert nar.clean_cues({"cues": []}) is None
    assert nar.clean_cues([{"start": 0, "end": 1, "value": "Q"}]) is None


async def test_a_failing_service() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(500)

    real = httpx.AsyncClient
    mp = pytest.MonkeyPatch()
    mp.setattr(
        nar.httpx,
        "AsyncClient",
        lambda **kw: real(transport=httpx.MockTransport(handler), **kw),  # type: ignore[arg-type]
    )
    try:
        with pytest.raises(nar.NarrationError, match="HTTPStatusError"):
            await nar.synthesize(["Hello."], voice=None, tts_url="http://tts")
    finally:
        mp.undo()

    async def not_a_wav(_: dict[str, str]) -> bytes:
        return b"<html>"

    with pytest.raises(nar.NarrationError, match="ValueError"):
        await nar.synthesize(["Hello."], voice=None, fetch=not_a_wav)


async def test_lines_speak_together_and_come_back_in_order() -> None:
    import asyncio

    running = peak = 0
    lines = [f"Line {i}." for i in range(7)]

    async def fetch(params: dict[str, str]) -> bytes:
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        n = int(params["text"].split()[1].rstrip("."))
        await asyncio.sleep(0.01 * (7 - n))  # earlier lines finish last
        running -= 1
        return kokoro_wav(0.1 * (n + 1))

    clips = await nar.synthesize(lines, voice=None, fetch=fetch)
    assert peak == nar.CONCURRENT_LINES
    assert [c.text for c in clips] == lines
    assert [c.duration_s for c in clips] == [round(0.1 * (n + 1), 3) for n in range(7)]


async def test_a_failed_line_stops_the_rest() -> None:
    import asyncio

    finished: list[str] = []

    async def fetch(params: dict[str, str]) -> bytes:
        if params["text"] == "Bad.":
            raise httpx.ConnectError("down")
        await asyncio.sleep(0.05)
        finished.append(params["text"])
        return kokoro_wav(0.5)

    with pytest.raises(nar.NarrationError, match="ConnectError"):
        await nar.synthesize(["One.", "Bad.", "Two."], voice=None, fetch=fetch)
    assert finished == []  # the lines speaking beside it were canceled, not left to run


async def test_an_unexpected_error_surfaces_bare() -> None:
    async def fetch(_: dict[str, str]) -> bytes:
        raise KeyError("a bug, not the service")

    with pytest.raises(KeyError):
        await nar.synthesize(["One.", "Two."], voice=None, fetch=fetch)


async def test_each_line_logs_the_service_timing() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        timing = {"x-tts-timing": "normalize_ms=3 synth_ms=900"}
        return httpx.Response(200, content=kokoro_wav(1.0), headers=timing)

    real = httpx.AsyncClient
    mp = pytest.MonkeyPatch()
    mp.setattr(
        nar.httpx,
        "AsyncClient",
        lambda **kw: real(transport=httpx.MockTransport(handler), **kw),  # type: ignore[arg-type]
    )
    seen: list[dict[str, object]] = []
    mp.setattr(nar.log, "info", lambda event, **kw: seen.append({"event": event, **kw}))
    try:
        await nar.synthesize(["Hello.", "Again."], voice=None, tts_url="http://tts")
    finally:
        mp.undo()
    lines = [e for e in seen if e["event"] == "narration.line_spoken"]
    assert len(lines) == 2 and lines[0]["tts_timing"] == "normalize_ms=3 synth_ms=900"
    assert [e["lines"] for e in seen if e["event"] == "narration.spoken"] == [2]


async def test_refusals() -> None:
    assert await nar.synthesize([], voice=None) == []
    with pytest.raises(nar.NarrationError, match="empty"):
        await nar.synthesize(["Hi.", "  "], voice=None, tts_url="http://tts")
    with pytest.raises(nar.NarrationError, match="characters"):
        await nar.synthesize(["x" * (nar.LINE_CHARS + 1)], voice=None, tts_url="http://tts")
    with pytest.raises(nar.NarrationError, match="at most"):
        await nar.synthesize(["Hi."] * (nar.MAX_LINES + 1), voice=None, tts_url="http://tts")
    with pytest.raises(nar.NarrationError, match="no speech service"):
        await nar.synthesize(["Hi."], voice=None)


def test_wav_duration() -> None:
    assert nar.wav_duration_s(kokoro_wav(2.0, rate=22050)) == 2.0
    # A LIST chunk before the data, and an odd-length chunk's pad byte.
    fmt = struct.pack("<HHIIHH", 1, 2, 8000, 32000, 4, 16)
    data = b"\0" * 16000
    body = b"WAVE" + b"fmt " + struct.pack("<I", 16) + fmt
    body += b"LIST" + struct.pack("<I", 3) + b"abc\0"
    body += b"data" + struct.pack("<I", len(data)) + data
    assert nar.wav_duration_s(b"RIFF" + struct.pack("<I", len(body)) + body) == 0.5
    # A streamed WAV whose data chunk claims more than it holds.
    streamed = b"WAVE" + b"fmt " + struct.pack("<I", 16) + fmt
    streamed += b"data" + struct.pack("<I", 0xFFFFFFFF) + data
    assert nar.wav_duration_s(b"RIFF" + struct.pack("<I", 0) + streamed) == 0.5
    with pytest.raises(ValueError, match="not a WAV"):
        nar.wav_duration_s(b"RIFF")
    with pytest.raises(ValueError, match="no fmt"):
        nar.wav_duration_s(b"RIFF\0\0\0\0WAVE")


BEATS = [round(0.5 * i, 3) for i in range(1, 120)]  # 120 BPM from 0.5 s, a 60 s video
BARS = BEATS[::4]


def test_lines_spread_and_land_on_bars() -> None:
    starts = nar.suggest_starts(
        [2.0, 2.0, 2.0], total_s=60.0, beats=BEATS, downbeats=BARS, confidence=0.9
    )
    # Aims at 9, 29 and 49 s: the bars nearest are 8.5, 28.5 and 48.5 (bars at 0.5 + 2k).
    assert starts == [8.5, 28.5, 48.5]


def test_low_confidence_uses_beats() -> None:
    starts = nar.suggest_starts(
        [2.0, 2.0, 2.0], total_s=60.0, beats=BEATS, downbeats=BARS, confidence=0.3
    )
    assert starts == [9.0, 29.0, 49.0]


def test_narration_needs_trusted_bars_but_cuts_take_any_bar_grid() -> None:
    # A line starting on the wrong beat of a bar is heard; a cut on one is only seen, and it
    # still falls on a beat. So the recipes cut on any bar grid, and a line waits for trust.
    assert nar.DOWNBEAT_TRUST is audio_data.DOWNBEAT_TRUST
    assert recipes._bars_ok({"downbeat_confidence": 0.1, "downbeats": BARS})
    starts = nar.suggest_starts(
        [2.0, 2.0, 2.0], total_s=60.0, beats=BEATS, downbeats=BARS, confidence=0.55
    )
    assert starts == [8.5, 28.5, 48.5]


def test_crowded_lines_never_overlap() -> None:
    durations = [7.0, 5.5, 6.0, 6.5]
    starts = nar.suggest_starts(
        durations, total_s=30.0, beats=BEATS, downbeats=BARS, confidence=0.9
    )
    for (a, da), b in zip(zip(starts, durations, strict=True), starts[1:], strict=False):
        assert b >= a + da + nar.MIN_GAP_S
    assert all(s in BEATS for s in starts)
    assert starts[-1] + durations[-1] <= 30.0


def test_bars_too_coarse_fall_back_to_beats() -> None:
    # A bar would push the second line past the end; a beat still fits it.
    starts = nar.suggest_starts(
        [2.0, 2.0], total_s=6.4, beats=BEATS, downbeats=BARS, confidence=0.9
    )
    assert starts == [0.5, 4.0]  # no bar lies between 2.75 and 4.4, where the second fits


def test_no_grid_and_overflow() -> None:
    assert nar.suggest_starts([1.0, 1.0], total_s=10.0, beats=[], downbeats=[], confidence=0) == [
        2.0,
        7.0,
    ]
    # Lines longer than the video run past its end rather than over each other.
    starts = nar.suggest_starts([6.0, 6.0], total_s=8.0, beats=[], downbeats=[], confidence=0)
    assert starts == [0.0, 6.25]
    assert nar.suggest_starts([], total_s=5.0, beats=BEATS, downbeats=BARS, confidence=1) == []


def test_suggest_refusals() -> None:
    with pytest.raises(ValueError, match="total_s"):
        nar.suggest_starts([1.0], total_s=0, beats=[], downbeats=[], confidence=0)
    with pytest.raises(ValueError, match="negative"):
        nar.suggest_starts([-1.0], total_s=5, beats=[], downbeats=[], confidence=0)


def test_lines_that_fit_together_always_fit() -> None:
    # Aimed at its slot's middle the first line would start at 2 s and leave the long second
    # one no room; it starts early enough that both end inside the video.
    durations = [1.0, 8.5]
    starts = nar.suggest_starts(durations, total_s=10.0, beats=[], downbeats=[], confidence=0)
    assert starts[1] >= starts[0] + 1.0 + nar.MIN_GAP_S
    assert starts[1] + 8.5 <= 10.0
    assert nar.span_s(durations) == 9.75
    assert nar.span_s([]) == 0.0


async def test_lines_are_lip_read_one_at_a_time_and_counted_as_spoken() -> None:
    reading, most, counted = 0, 0, []

    async def fetch(params: dict[str, str]) -> bytes:
        return kokoro_wav(0.5)

    async def mouth(wav: bytes, text: str) -> list[dict[str, object]] | None:
        nonlocal reading, most
        reading += 1
        most = max(most, reading)
        await asyncio.sleep(0.01)
        reading -= 1
        return None

    lines = [f"Line {i}." for i in range(8)]
    await nar.synthesize(
        lines, voice=None, fetch=fetch, mouth=mouth, on_line=lambda: counted.append(1)
    )
    assert most == 1 and len(counted) == 8


async def test_gesture_tags_come_out_before_a_line_is_spoken_and_are_timed() -> None:
    spoken: list[str] = []
    read: list[str] = []
    heard: list[int] = []

    async def fetch(params: dict[str, str]) -> bytes:
        spoken.append(params["text"])
        return kokoro_wav(1.0)

    async def mouth(wav: bytes, text: str) -> list[dict[str, object]] | None:
        read.append(text)
        return None

    async def words(wav: bytes) -> list[tuple[str, float]]:
        heard.append(len(wav))
        return [("hello", 0.1), ("there", 0.6)]

    lines = ["[wave] Hello [point] there.", "No tags."]
    clips = await nar.synthesize(lines, voice=None, fetch=fetch, mouth=mouth, words=words)
    assert sorted(spoken) == sorted(read) == ["Hello there.", "No tags."]
    assert [c.text for c in clips] == ["Hello there.", "No tags."]
    assert clips[0].gestures == [
        {"start": 0.1, "gesture": "wave"},
        {"start": 0.6, "gesture": "point"},
    ]
    # Only a line with tags is listened to.
    assert clips[1].gestures is None and len(heard) == 1
    with pytest.raises(nar.NarrationError, match="empty"):
        await nar.synthesize(["[wave]"], voice=None, fetch=fetch)


async def test_unheard_tags_are_timed_by_the_letters() -> None:
    async def fetch(params: dict[str, str]) -> bytes:
        return kokoro_wav(1.0)

    async def words(wav: bytes) -> list[tuple[str, float]]:
        raise httpx.ConnectError("down")

    clips = await nar.synthesize(["Hi [wave] you"], voice=None, fetch=fetch, words=words)
    assert clips[0].gestures == [{"start": round(3 / 6, 3), "gesture": "wave"}]
    plain = await nar.synthesize(["Hi [wave] you"], voice=None, fetch=fetch)
    assert plain[0].gestures == clips[0].gestures


async def test_tags_are_timed_by_the_speech_services_own_words() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/audio/transcriptions":
            words = [{"word": " Hello", "start": 0.05, "end": 0.4}]
            words.append({"word": " there", "start": 0.55, "end": 0.9})
            return httpx.Response(200, json={"text": "Hello there", "segments": [{"words": words}]})
        if request.url.path == "/mouth":
            return httpx.Response(503)
        assert request.url.params["text"] == "Hello there."
        return httpx.Response(200, content=kokoro_wav(1.0))

    real = httpx.AsyncClient

    def client(**kw: object) -> httpx.AsyncClient:
        kw.pop("transport", None)  # the speech-to-text client names its own, None
        return real(transport=httpx.MockTransport(handler), **kw)  # type: ignore[arg-type]

    mp = pytest.MonkeyPatch()
    mp.setattr(nar.httpx, "AsyncClient", client)
    try:
        clips = await nar.synthesize(["Hello [wave] there."], voice=None, tts_url="http://t:8000")
    finally:
        mp.undo()
    assert clips[0].gestures == [{"start": 0.55, "gesture": "wave"}]


async def test_a_gesture_timing_bug_never_costs_the_line(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fetch(params: dict[str, str]) -> bytes:
        return kokoro_wav(0.5)

    def broken(*_a: object) -> list[dict[str, object]]:
        raise RuntimeError("bug")

    monkeypatch.setattr(nar.gesture_tags, "timed", broken)
    clips = await nar.synthesize(["Hi [wave] you"], voice=None, fetch=fetch)
    assert clips[0].text == "Hi you" and clips[0].gestures is None
