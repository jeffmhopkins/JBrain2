"""The YuE2 driver against a fake Gufo media server (docs/plans/YUE2_MUSIC_PLAN.md Y0). The job
objects follow Gufo's own media API tests (`tests/serving/api/media_api_test.cpp`) and its
functional music test; Y1 re-records them on the box."""

from __future__ import annotations

import asyncio
import io
import json
from collections.abc import Callable
from typing import Any

import httpx
import numpy as np
import pytest
import soundfile as sf

from jbrain.image_gen import stage
from jbrain.image_gen.comfyui import ImageGenError, ImageGenInterrupted
from jbrain.image_gen.gufo_music import (
    GufoMusicGen,
    GufoMusicMemory,
    GufoMusicMemoryError,
    GufoMusicSpec,
    ScoreHeader,
    audio_bpm,
    score_header,
    wav_to_mp3,
)

BASE = "http://gufo-music:8080"
ROUTE = "/upstream/yue2-3b/v1/audio/music"
SCORE = "X:1\nT:song\nQ:1/4=88\nM:4/4\nL:1/8\nK:Dm\nV:1\nD2 F2 A2 d2|\n"
SPEC = GufoMusicSpec(
    prompt="warm piano pop, 88 BPM, D minor", lyrics="[Verse]\nla", seed=7, steps=32
)


def _wav(seconds: float = 1.0, rate: int = 48000) -> bytes:
    t = np.linspace(0, seconds, int(seconds * rate), endpoint=False)
    tone = (0.2 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
    out = io.BytesIO()
    sf.write(out, np.stack([tone, tone], axis=1), rate, format="WAV", subtype="PCM_16")
    return out.getvalue()


def _job(status: str, phase: str = "", progress: int = 0, **gufo: Any) -> dict[str, Any]:
    return {
        "id": "audio_1",
        "object": "audio.music",
        "status": status,
        "progress": progress,
        "gufo": {"phase": phase, "completed": 0, "total": 0, **gufo},
    }


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.now += seconds


def _driver(
    handle: Callable[[httpx.Request], httpx.Response], clock: _Clock | None = None
) -> tuple[GufoMusicGen, list[tuple[str, str]]]:
    seen: list[tuple[str, str]] = []

    def record(req: httpx.Request) -> httpx.Response:
        seen.append((req.method, req.url.path))
        return handle(req)

    clock = clock or _Clock()
    client = httpx.AsyncClient(transport=httpx.MockTransport(record))
    return GufoMusicGen(BASE, client, monotonic=clock, sleep=clock.sleep, poll_s=2.0), seen


def _server(polls: list[dict[str, Any]], *, wav: bytes | None = None) -> Callable[..., Any]:
    """A job that walks through `polls`, then serves its WAV and score."""
    queue = list(polls)

    def handle(req: httpx.Request) -> httpx.Response:
        path = req.url.path
        if req.method == "POST" and path == ROUTE:
            return httpx.Response(202, json=_job("queued"))
        if req.method == "GET" and path == f"{ROUTE}/audio_1":
            return httpx.Response(200, json=queue.pop(0) if len(queue) > 1 else queue[0])
        if path == f"{ROUTE}/audio_1/content":
            return httpx.Response(200, content=wav or _wav(), headers={"content-type": "audio/wav"})
        if path == f"{ROUTE}/audio_1/score":
            return httpx.Response(200, text=SCORE)
        if req.method == "DELETE":
            return httpx.Response(200, json={"id": "audio_1", "deleted": True})
        return httpx.Response(404, json={"error": {"code": "not_found"}})

    return handle


class _StageSink:
    started = False

    def __init__(self) -> None:
        self.labels: list[str] = []

    def stage(self, label: str, done: int, total: int, *, before_start: bool) -> None:
        self.labels.append(label)

    def load(self, loaded_gb: float, of_gb: float) -> None:
        pass


async def test_a_song_runs_as_a_job_and_comes_back_as_mp3_with_its_score() -> None:
    clock = _Clock()
    driver, seen = _driver(
        _server(
            [
                _job("in_progress", "plan", 5),
                _job("in_progress", "semantic", 30),
                _job("in_progress", "acoustic", 70),
                _job("in_progress", "decode", 95),
                _job("completed", "decode", 100, finish="complete", seed=7, telemetry={"x": 1}),
            ],
            wav=_wav(2.0),
        ),
        clock,
    )
    ticks: list[int] = []
    sink = _StageSink()
    with stage.reporting(sink):
        result = await driver.generate(SPEC, lambda done, total, _p: ticks.append(done))

    assert result.audio[:3] == b"ID3" or result.audio[:2] == b"\xff\xfb"
    assert result.duration_s == pytest.approx(2.0, abs=0.05)
    assert result.score == SCORE
    assert result.finish == "complete" and result.seed == 7
    assert result.telemetry == {"x": 1}
    assert list(result.phase_seconds) == ["plan", "semantic", "acoustic", "decode"]
    assert ticks == [5, 30, 70, 95]
    # The card names each phase beside the percent, and the cold start before them.
    assert sink.labels == [
        "Starting YuE2",
        "Writing the score",
        "Composing",
        "Rendering the sound",
        "Decoding",
    ]
    assert seen[0] == ("POST", ROUTE)
    assert seen[-1] == ("DELETE", f"{ROUTE}/audio_1")


async def test_the_request_carries_only_fields_gufo_takes() -> None:
    """No bpm, key, metre or language: Gufo answers 400 for a field YuE2 doesn't declare."""
    bodies: list[dict[str, Any]] = []
    inner = _server([_job("completed", finish="complete")])

    def handle(req: httpx.Request) -> httpx.Response:
        if req.method == "POST":
            bodies.append(json.loads(req.content))
        return inner(req)

    driver, _ = _driver(handle)
    await driver.generate(
        GufoMusicSpec(prompt="p", lyrics="", seed=1, steps=32, max_duration_s=90.0)
    )
    assert bodies == [{"model": "yue2-3b", "prompt": "p", "seed": 1, "steps": 32, "duration": 90.0}]


async def test_a_sketch_asks_for_the_score_alone_and_fetches_no_audio() -> None:
    bodies: list[dict[str, Any]] = []
    inner = _server([_job("completed", "plan", 100, finish="complete", seed=3)])

    def handle(req: httpx.Request) -> httpx.Response:
        if req.method == "POST":
            bodies.append(json.loads(req.content))
        return inner(req)

    driver, seen = _driver(handle)
    result = await driver.generate(
        GufoMusicSpec(prompt="p", lyrics="", seed=1, steps=32, plan_only=True)
    )
    assert bodies[0]["plan_only"] is True
    assert ("GET", f"{ROUTE}/audio_1/content") not in seen
    assert (result.audio, result.duration_s, result.score, result.seed) == (b"", 0.0, SCORE, 3)


async def test_a_truncated_song_still_plays_and_says_so() -> None:
    driver, _ = _driver(_server([_job("completed", finish="truncated")]))
    result = await driver.generate(SPEC)
    assert result.finish == "truncated"


async def test_a_field_gufo_refuses_is_the_error_it_names() -> None:
    def handle(req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400,
            json={
                "error": {
                    "message": "Unsupported field: bpm",
                    "param": "bpm",
                    "code": "unsupported_parameter",
                }
            },
        )

    driver, _ = _driver(handle)
    with pytest.raises(ImageGenError, match=r"Unsupported field: bpm \(bpm\)"):
        await driver.generate(SPEC)


async def test_a_failed_job_says_why() -> None:
    failed = _job("failed")
    failed["error"] = {"code": "generation_failed", "message": "out of memory"}
    driver, _ = _driver(_server([failed]))
    with pytest.raises(ImageGenError, match="out of memory"):
        await driver.generate(SPEC)


async def test_a_job_that_never_ends_times_out() -> None:
    clock = _Clock()
    driver, _ = _driver(_server([_job("in_progress", "semantic", 10)]), clock)
    driver._timeout_s = 10.0
    with pytest.raises(ImageGenError, match="didn't finish"):
        await driver.generate(SPEC)


async def test_progress_reads_the_step_counts_and_survives_odd_fields() -> None:
    driver, _ = _driver(
        _server(
            [
                _job("in_progress", "semantic", 0, completed=3, total=12),
                {**_job("in_progress", "acoustic"), "progress": "soon"},
                _job("completed", "decode", 100, seed=None),
            ]
        )
    )
    ticks: list[int] = []
    result = await driver.generate(SPEC, lambda done, total, _p: ticks.append(done))
    assert ticks == [25, 0]
    assert result.seed == SPEC.seed


async def test_a_stop_before_the_song_starts_sends_nothing() -> None:
    """The core arms the driver before it records the render; a Stop after that, even one
    landing before `generate` runs, is never wiped by the song's own start."""
    driver, seen = _driver(_server([_job("completed", "decode", 100)]))
    driver.arm()
    driver.stop()
    with pytest.raises(ImageGenInterrupted):
        await driver.generate(SPEC)
    assert seen == []
    driver.arm()
    await driver.generate(SPEC)


async def test_a_stop_cancels_the_call_in_flight() -> None:
    """A cold start's first call can wait minutes on llama-swap: Stop ends it at once."""
    entered = asyncio.Event()

    async def hang(req: httpx.Request) -> httpx.Response:
        entered.set()
        await asyncio.Event().wait()
        raise AssertionError("unreachable")

    client = httpx.AsyncClient(transport=httpx.MockTransport(hang))
    driver = GufoMusicGen(BASE, client)
    song = asyncio.create_task(driver.generate(SPEC))
    await entered.wait()
    driver.stop()
    with pytest.raises(ImageGenInterrupted):
        await asyncio.wait_for(song, 1.0)


async def test_an_outside_cancel_stays_a_cancel() -> None:
    entered = asyncio.Event()

    async def hang(req: httpx.Request) -> httpx.Response:
        entered.set()
        await asyncio.Event().wait()
        raise AssertionError("unreachable")

    driver = GufoMusicGen(BASE, httpx.AsyncClient(transport=httpx.MockTransport(hang)))
    song = asyncio.create_task(driver.generate(SPEC))
    await entered.wait()
    song.cancel()
    with pytest.raises(asyncio.CancelledError):
        await song


async def test_a_lost_service_gets_no_delete() -> None:
    """A DELETE through llama-swap would start YuE2 again only to drop one job's files."""

    def handle(req: httpx.Request) -> httpx.Response:
        if req.method == "POST":
            return httpx.Response(202, json=_job("queued"))
        if req.method == "GET":
            raise httpx.ReadError("process died")
        raise AssertionError(f"unexpected {req.method}")

    driver, seen = _driver(handle)
    with pytest.raises(ImageGenError, match="Couldn't reach"):
        await driver.generate(SPEC)
    assert [m for m, _ in seen] == ["POST", "GET"]


async def test_a_stop_during_a_poll_is_the_stop_and_calls_nothing_after() -> None:
    """The render core stops the driver, then unloads the process: the poll that loses its
    connection reports the stop, and nothing calls upstream again, since every call through
    llama-swap would start the process back up."""
    driver: GufoMusicGen
    polls = 0

    def handle(req: httpx.Request) -> httpx.Response:
        nonlocal polls
        if req.method == "POST":
            return httpx.Response(202, json=_job("queued"))
        polls += 1
        if polls == 2:
            driver.stop()
            raise httpx.ConnectError("process unloaded")
        return httpx.Response(200, json=_job("in_progress", "semantic", 20))

    driver, seen = _driver(handle)
    with pytest.raises(ImageGenInterrupted):
        await driver.generate(SPEC)
    assert seen == [("POST", ROUTE), ("GET", f"{ROUTE}/audio_1"), ("GET", f"{ROUTE}/audio_1")]


async def test_a_lost_service_without_a_stop_is_a_failure() -> None:
    def handle(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    driver, _ = _driver(handle)
    with pytest.raises(ImageGenError, match="Couldn't reach") as info:
        await driver.generate(SPEC)
    assert not isinstance(info.value, ImageGenInterrupted)


def test_a_wav_that_isnt_one_is_refused() -> None:
    with pytest.raises(ImageGenError, match="readable WAV"):
        wav_to_mp3(b"RIFF....not audio")


def test_the_mp3_reads_back_at_the_wavs_length() -> None:
    mp3, seconds = wav_to_mp3(_wav(3.0))
    data, rate = sf.read(io.BytesIO(mp3))
    assert seconds == pytest.approx(3.0, abs=0.01)
    assert len(data) / rate == pytest.approx(3.0, abs=0.1)


RANGE = (40, 200)


@pytest.mark.parametrize(
    ("line", "bpm"),
    [
        ("Q:1/4=88", 88),
        ("Q:1/2=60", 120),
        ("Q:3/8=60", 90),
        ("Q:88", 88),
        ("Q:1/4=20", 40),
        ("Q:1/4=400", 200),
        ('Q:"Allegro"', None),
        ('Q:1/4=120 "Allegro"', 120),
        ('Q:"Allegro" 1/4=120', 120),
        ("Q:1/0=60", None),
    ],
)
def test_the_tempo_is_counted_in_quarter_notes_and_clamped(line: str, bpm: int | None) -> None:
    assert score_header(f"X:1\n{line}\nK:C\n", RANGE).bpm == bpm


@pytest.mark.parametrize(
    ("line", "metre"),
    [("M:4/4", "4"), ("M:2/4", "2"), ("M:3/4", "3"), ("M:6/8", "6"), ("M:C", "4"), ("M:C|", "2")],
)
def test_the_metre_maps_to_the_stored_ones(line: str, metre: str) -> None:
    assert score_header(f"X:1\n{line}\nK:C\n", RANGE).timesignature == metre


@pytest.mark.parametrize("line", ["M:5/4", "M:7/8", "M:none"])
def test_a_metre_the_box_doesnt_store_falls_back(line: str) -> None:
    assert score_header(f"X:1\n{line}\nK:C\n", RANGE).timesignature is None


@pytest.mark.parametrize(
    ("line", "key"),
    [
        ("K:D", "D major"),
        ("K:Dm", "D minor"),
        ("K:Dmin", "D minor"),
        ("K:Dmaj", "D major"),
        ("K:D minor", "D minor"),
        ("K:F#m", "F# minor"),
        ("K:Bb", "Bb major"),
        ("K:Ddor", "D minor"),
        ("K:Ddorian", "D minor"),
        ("K:Gmix", "G major"),
        ("K:Elyd", "E major"),
        ("K:Aaeo", "A minor"),
        ("K:none", None),
        ("K:Dxyz", None),
        ("K:C clef=treble", "C major"),
        ("K:D treble", "D major"),
        ("K:G exp ^f", "G major"),
        ("K:Am octave=1", "A minor"),
        ("K:Bb clef=bass", "Bb major"),
        ("K:Cb", "B major"),
        ("K:E#m", "F minor"),
    ],
)
def test_the_key_maps_a_mode_to_major_or_minor_by_its_third(line: str, key: str | None) -> None:
    assert score_header(f"X:1\n{line}\n", RANGE).keyscale == key


def test_a_score_with_no_header_lines_falls_back_on_every_field() -> None:
    assert score_header("X:1\nV:1\nCDEF|\n", RANGE) == ScoreHeader(None, None, None)


def test_only_the_header_is_read() -> None:
    """A tune body can change key or metre inline; the stored values are the opening ones."""
    header = score_header("X:1\nM:3/4\nK:G\nV:1\nM:4/4\nK:Dm\nCDEF|\n", RANGE)
    assert header == ScoreHeader(None, "G major", "3")


def _swap(running: object, unload_status: int = 200) -> tuple[httpx.AsyncClient, list[str]]:
    seen: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(f"{request.method} {request.url.path}")
        if request.url.path == "/running":
            if running is None:
                return httpx.Response(502)
            return httpx.Response(200, json=running)
        return httpx.Response(unload_status)

    return httpx.AsyncClient(transport=httpx.MockTransport(handle)), seen


async def test_a_running_yue2_is_unloaded_through_llama_swap() -> None:
    client, seen = _swap({"running": [{"model": "yue2-3b", "state": "ready"}]})
    assert await GufoMusicMemory(BASE, client).unload_if_running() is True
    assert seen == ["GET /running", "POST /api/models/unload/yue2-3b"]


async def test_a_yue2_that_isnt_running_gets_no_unload_call() -> None:
    """An unload call for a process llama-swap doesn't hold is a request it could answer by
    starting it; the handle only ever unloads what is listed."""
    client, seen = _swap({"running": []})
    assert await GufoMusicMemory(BASE, client).unload_if_running() is False
    assert seen == ["GET /running"]


async def test_a_service_that_cant_be_read_is_unknown_and_an_error_to_unload() -> None:
    """A slow or failing llama-swap is no proof YuE2 is gone: the core keeps it listed."""
    client, seen = _swap(None)
    memory = GufoMusicMemory(BASE, client)
    assert await memory.running() is None
    with pytest.raises(GufoMusicMemoryError, match="couldn't be read"):
        await memory.unload_if_running()
    assert seen == ["GET /running", "GET /running"]


async def test_a_service_that_isnt_there_holds_nothing() -> None:
    """The service is off until YuE2 is downloaded; its name doesn't even resolve then."""

    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Name or service not known")

    client = httpx.AsyncClient(transport=httpx.MockTransport(refuse))
    assert await GufoMusicMemory(BASE, client).unload_if_running() is False


async def test_a_refused_unload_is_its_own_error() -> None:
    client, _ = _swap({"running": ["yue2-3b"]}, unload_status=500)
    with pytest.raises(GufoMusicMemoryError, match="unload"):
        await GufoMusicMemory(BASE, client).unload_if_running()


def test_the_memory_handle_has_no_way_to_load() -> None:
    """A YuE2 load starts only from a song request the render core admitted."""
    public = {n for n in dir(GufoMusicMemory) if not n.startswith("_")}
    assert public == {"running", "unload", "unload_if_running"}


def _clicks(bpm: float, seconds: float = 20.0, rate: int = 44100) -> bytes:
    rng = np.random.default_rng(1)
    song = (rng.standard_normal(int(rate * seconds)) * 0.01).astype(np.float32)
    t = np.arange(int(0.05 * rate)) / rate
    click = (np.sin(2 * np.pi * 1000 * t) * np.exp(-t * 60)).astype(np.float32)
    for beat in np.arange(0, seconds, 60 / bpm):
        at = int(beat * rate)
        song[at : at + len(click)] += click[: len(song) - at]
    out = io.BytesIO()
    sf.write(out, song, rate, format="MP3")
    return out.getvalue()


@pytest.mark.parametrize("bpm", [45, 88, 120, 150, 172, 190])
def test_the_audio_beat_reads_within_two_bpm(bpm: int) -> None:
    played = audio_bpm(_clicks(bpm), RANGE)
    assert played is not None and abs(played - bpm) <= 2


def test_audio_too_short_or_unreadable_has_no_beat() -> None:
    assert audio_bpm(_clicks(120, seconds=2.0), RANGE) is None
    assert audio_bpm(b"not audio", RANGE) is None


def test_audio_that_isnt_numbers_has_no_beat() -> None:
    song = np.full(44100 * 20, np.nan, dtype=np.float32)
    out = io.BytesIO()
    sf.write(out, song, 44100, format="WAV", subtype="FLOAT")
    assert audio_bpm(out.getvalue(), RANGE) is None


def test_a_tempo_too_large_to_be_a_number_is_none() -> None:
    assert score_header("X:1\nQ:" + "9" * 400 + "\nK:C\n", RANGE).bpm is None
