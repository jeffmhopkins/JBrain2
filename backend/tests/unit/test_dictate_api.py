"""Hold-to-dictate's route (api/dictate.py): a phrase of raw PCM in, its words out, through the
box's own speech-to-text; owner-only, and an engine fault is a clean 502, not a 500."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from structlog.testing import capture_logs

from jbrain import dictate_live
from jbrain.api import dictate
from jbrain.api.deps import owner_only
from jbrain.auth.service import PrincipalInfo
from jbrain.transcribe import Transcript

OWNER = PrincipalInfo(id="o1", kind="owner", label="owner")


def _app(stt_url: str = "http://stt/v1") -> TestClient:
    app = FastAPI()
    app.state.settings = SimpleNamespace(stt_url=stt_url, stt_timeout=60.0)
    app.include_router(dictate.router, prefix="/api")
    app.dependency_overrides[owner_only] = lambda: OWNER
    return TestClient(app)


@pytest.fixture
def heard(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    async def fake(self: object, audio: bytes, **kw: Any) -> Transcript:
        calls.append({"audio": audio, **kw})
        return Transcript(text="  Send.  ")

    monkeypatch.setattr(dictate.SttClient, "transcribe", fake)
    return calls


def test_a_phrase_comes_back_as_its_words(heard: list[dict[str, Any]]) -> None:
    pcm = b"\x01\x00" * 16000
    r = _app().post("/api/dictate", content=pcm)
    assert r.status_code == 200
    assert r.json() == {"text": "Send."}
    sent = heard[0]
    assert sent["audio"][:4] == b"RIFF" and sent["audio"].endswith(pcm)
    assert "language" not in sent and "audio_ctx" not in sent
    assert sent["media_type"] == "audio/wav"


def test_an_overlong_phrase_is_trimmed_not_refused(heard: list[dict[str, Any]]) -> None:
    r = _app().post("/api/dictate", content=b"\x00" * (dictate.MAX_PHRASE_BYTES + 999))
    assert r.status_code == 200
    assert len(heard[0]["audio"]) - 44 == dictate.MAX_PHRASE_BYTES


def test_an_odd_byte_is_dropped_so_the_samples_stay_whole(heard: list[dict[str, Any]]) -> None:
    _app().post("/api/dictate", content=b"\x00" * 5)
    assert len(heard[0]["audio"]) - 44 == 4


def test_no_audio_is_a_400(heard: list[dict[str, Any]]) -> None:
    assert _app().post("/api/dictate", content=b"").status_code == 400
    assert _app().post("/api/dictate", content=b"\x00").status_code == 400
    assert heard == []


def test_a_runaway_upload_is_refused_before_it_is_read(heard: list[dict[str, Any]]) -> None:
    r = _app().post("/api/dictate", content=b"\x00" * (2 * dictate.MAX_PHRASE_BYTES + 2))
    assert r.status_code == 413
    assert heard == []


def test_a_phrase_streamed_while_it_is_said_is_heard_whole(heard: list[dict[str, Any]]) -> None:
    # JBrain Keyboard sends each phrase chunked as it is spoken, with no length up front.
    parts = [b"\x01\x00" * 320] * 5
    r = _app().post("/api/dictate", content=iter(parts))
    assert r.status_code == 200
    assert heard[0]["audio"].endswith(b"".join(parts))


def test_a_runaway_stream_is_cut_as_it_comes(heard: list[dict[str, Any]]) -> None:
    big = b"\x00" * (dictate.MAX_PHRASE_BYTES // 2)
    r = _app().post("/api/dictate", content=iter([big] * 6))
    assert r.status_code == 413
    assert heard == []


def test_a_phrase_the_phone_gives_up_on_is_heard_as_nothing(
    heard: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    from starlette.requests import ClientDisconnect, Request

    async def cut(self: Request) -> Any:
        yield b"\x01\x00" * 320
        raise ClientDisconnect

    monkeypatch.setattr(Request, "stream", cut)
    r = _app().post("/api/dictate", content=b"\x01\x00")
    assert r.json() == {"text": ""}
    assert heard == []


def test_a_box_that_cannot_hear_says_so() -> None:
    assert _app(stt_url="").post("/api/dictate", content=b"\x00\x00").status_code == 503


def test_an_engine_fault_is_a_502(monkeypatch: pytest.MonkeyPatch) -> None:
    async def boom(self: object, audio: bytes, **kw: Any) -> Transcript:
        raise RuntimeError("engine down")

    monkeypatch.setattr(dictate.SttClient, "transcribe", boom)
    assert _app().post("/api/dictate", content=b"\x00\x00").status_code == 502


def test_a_non_owner_is_refused() -> None:
    app = FastAPI()
    app.state.settings = SimpleNamespace(stt_url="x", stt_timeout=1)
    app.include_router(dictate.router, prefix="/api")

    def refuse() -> PrincipalInfo:
        from fastapi import HTTPException

        raise HTTPException(status_code=403)

    app.dependency_overrides[owner_only] = refuse
    assert TestClient(app).post("/api/dictate", content=b"\x00\x00").status_code == 403


def test_the_pwa_calls_this_route_with_the_rate_it_records_at() -> None:
    src = Path(__file__).resolve().parents[3] / "frontend" / "src"
    client = (src / "api" / "client.ts").read_text(encoding="utf-8")
    assert '"/api/dictate"' in client, "the composer no longer POSTs its phrases to /api/dictate"
    dictation = (src / "dictation.ts").read_text(encoding="utf-8")
    assert f"export const MAX_PHRASE_MS = {dictate.MAX_PHRASE_MS:_};" in dictation


# ---- The live engine (dictate_live): words while the phrase is said ----


class _Store:
    def __init__(self, engine: str | None = None) -> None:
        self.rows: dict[str, object] = {}
        if engine is not None:
            self.rows[dictate_live.ENGINE_KEY] = engine

    async def get(self, ctx: object, key: str, default: object = None) -> object:
        return self.rows.get(key, default)

    async def upsert(self, ctx: object, key: str, value: object) -> None:
        self.rows[key] = value


class _TtsStt:
    """tts-stt's /stt/live and /tts/health, as the api sees them."""

    def __init__(self, *, fail_at: str | None = None, health: dict[str, object] | None = None):
        self.calls: list[tuple[str, str, int]] = []
        self.fail_at = fail_at
        self.fed = 0
        self.health: dict[str, object] = health if health is not None else {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.calls.append((request.method, path, len(request.content)))
        if self.fail_at and self.fail_at in f"{request.method} {path}":
            return httpx.Response(503)
        if path == "/tts/health":
            return httpx.Response(200, json=self.health)
        if request.method == "DELETE":
            return httpx.Response(204)
        if path == "/stt/live":
            return httpx.Response(200, json={"id": "abc"})
        if path.endswith("/end"):
            return httpx.Response(200, json={"text": " Hello there. "})
        self.fed += len(request.content)
        return httpx.Response(200, json={"text": "Hello" if self.fed < 9000 else "Hello there"})


@pytest.fixture
def tts(monkeypatch: pytest.MonkeyPatch) -> _TtsStt:
    fake = _TtsStt()
    real = httpx.AsyncClient

    def client(*a: Any, **kw: Any) -> httpx.AsyncClient:
        kw["transport"] = httpx.MockTransport(fake)
        return real(*a, **kw)

    monkeypatch.setattr(dictate_live.httpx, "AsyncClient", client)
    return fake


def _live_app(engine: str | None = dictate_live.LIVE) -> tuple[TestClient, _Store]:
    app = FastAPI()
    app.state.settings = SimpleNamespace(
        stt_url="http://tts:8801/v1", stt_timeout=60.0, brain_tts_url="http://tts:8801"
    )
    store = _Store(engine)
    app.state.settings_store = store
    app.include_router(dictate.router, prefix="/api")
    app.dependency_overrides[owner_only] = lambda: OWNER
    return TestClient(app), store


def _drain(listen: str) -> list[dict[str, object]]:
    queue = dictate_live.channels.get(listen).queue
    out = []
    while not queue.empty():
        out.append(queue.get_nowait())
    return out


def test_a_live_phrase_shows_its_words_and_ends_on_the_live_engines_own(
    tts: _TtsStt, heard: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    from starlette.requests import Request

    parts = [b"\x01\x00" * 1600] * 6  # 0.6 s, a tenth of a second at a time

    async def said(self: Request) -> Any:
        for part in parts:
            await asyncio.sleep(0.02)  # as a phone's would, the audio arrives over time
            yield part

    monkeypatch.setattr(Request, "stream", said)
    client, _ = _live_app()
    with capture_logs() as logs:
        r = client.post("/api/dictate?listen=listen-one&n=3", content=b"x")
    assert r.json() == {"text": "Hello there."}
    line = next(e for e in logs if e["event"] == "dictate.live_phrase")
    assert line["ok"] and line["n"] == 3 and line["audio_s"] == 0.6
    assert line["partials"] >= 1 and line["first_partial_s"] is not None
    assert line["readers"] == 0, "no phone was reading this listening's stream"
    assert heard == [], "the batch engine is not asked when the live one answered"
    events = _drain("listen-one")
    assert {"n": 3, "text": "Hello"} in events
    assert events[-1] == {"n": 3, "done": True}
    sent = sum(size for method, path, size in tts.calls if method == "POST")
    assert sent == sum(len(p) for p in parts), "every byte said reaches the live engine"


def test_a_failing_live_engine_hands_the_phrase_to_the_batch_one(
    tts: _TtsStt, heard: list[dict[str, Any]]
) -> None:
    tts.fail_at = "/end"
    client, _ = _live_app()
    pcm = b"\x01\x00" * 16000
    r = client.post("/api/dictate?listen=listen-two&n=0", content=pcm)
    assert r.json() == {"text": "Send."}
    assert heard[0]["audio"].endswith(pcm)
    assert _drain("listen-two")[-1] == {"n": 0, "done": True}


def test_a_live_engine_that_will_not_open_hands_over_too(
    tts: _TtsStt, heard: list[dict[str, Any]]
) -> None:
    tts.fail_at = "POST /stt/live"
    client, _ = _live_app()
    assert client.post("/api/dictate?listen=listen-3x&n=0", content=b"\x01\x00" * 800).json() == {
        "text": "Send."
    }


def test_with_the_batch_engine_chosen_a_tagged_phrase_is_heard_as_ever(
    tts: _TtsStt, heard: list[dict[str, Any]]
) -> None:
    client, _ = _live_app(engine=dictate_live.BATCH)
    r = client.post("/api/dictate?listen=listen-four&n=0", content=b"\x01\x00" * 800)
    assert r.json() == {"text": "Send."}
    assert tts.calls == []


def test_a_live_phrase_the_phone_gives_up_on_lets_its_session_go(
    tts: _TtsStt, heard: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    from starlette.requests import ClientDisconnect, Request

    async def cut(self: Request) -> Any:
        yield b"\x01\x00" * 3200
        raise ClientDisconnect

    monkeypatch.setattr(Request, "stream", cut)
    client, _ = _live_app()
    assert client.post("/api/dictate?listen=listen-five&n=1", content=b"x").json() == {"text": ""}
    opened = any(path == "/stt/live" for _, path, _ in tts.calls)
    assert not opened or ("DELETE", "/stt/live/abc", 0) in tts.calls
    assert not any(path.endswith("/end") for _, path, _ in tts.calls)
    assert _drain("listen-five")[-1] == {"n": 1, "done": True}
    assert heard == []


def test_a_listen_id_that_is_not_an_id_is_refused(heard: list[dict[str, Any]]) -> None:
    client, _ = _live_app()
    assert client.post("/api/dictate?listen=../x&n=0", content=b"\x00\x00").status_code == 422
    assert client.get("/api/dictate/live?listen=a b").status_code == 422


def test_the_engines_and_the_choice_between_them(tts: _TtsStt) -> None:
    tts.health = {"stt_available": True, "stt_loaded": True, "stt_live_available": True}
    client, store = _live_app(engine=None)
    got = client.get("/api/dictate/engines").json()
    assert got["active"] == "parakeet-unified", "live words unless the owner picked otherwise"
    by_id = {e["id"]: e for e in got["engines"]}
    assert by_id["parakeet"]["available"] and by_id["parakeet"]["loaded"]
    assert by_id["parakeet-unified"] == by_id["parakeet-unified"] | {
        "live": True,
        "available": True,
        "loaded": False,
    }
    r = client.put("/api/dictate/engine", json={"id": "parakeet"})
    assert r.json()["active"] == "parakeet"
    assert store.rows[dictate_live.ENGINE_KEY] == "parakeet"
    assert client.put("/api/dictate/engine", json={"id": "whisper"}).status_code == 422


def test_a_stored_engine_this_box_does_not_know_reads_as_the_default(tts: _TtsStt) -> None:
    client, _ = _live_app(engine="nemotron")
    assert client.get("/api/dictate/engines").json()["active"] == "parakeet-unified"


def test_a_box_whose_speech_service_does_not_answer_lists_both_unavailable(
    tts: _TtsStt,
) -> None:
    tts.fail_at = "/tts/health"
    client, _ = _live_app()
    got = client.get("/api/dictate/engines").json()
    assert not any(e["available"] for e in got["engines"])


async def test_the_live_stream_says_whether_this_box_hears_live() -> None:
    off = [e async for e in dictate_live.events("listen-off", live=False)]
    assert off == ['data: {"live": false}\n\n']


async def test_the_live_stream_carries_what_its_phrases_publish() -> None:
    stream = dictate_live.events("listen-on", live=True)
    assert await anext(stream) == 'data: {"live": true}\n\n'
    channel = dictate_live.channels.get("listen-on")
    channel.put({"n": 0, "text": "Hi"})
    dictate_live.done(channel, 0)
    assert await anext(stream) == 'data: {"n": 0, "text": "Hi"}\n\n'
    assert await anext(stream) == 'data: {"n": 0, "done": true}\n\n'
    await stream.aclose()
    assert channel.readers == 0


def test_a_slow_reader_loses_the_oldest_live_words_not_the_newest() -> None:
    channel = dictate_live.Channel()
    for i in range(dictate_live.QUEUE_DEPTH + 5):
        channel.put({"n": 0, "text": str(i)})
    first = channel.queue.get_nowait()
    assert first == {"n": 0, "text": "5"}


def test_listenings_are_capped_and_idle_ones_let_go(monkeypatch: pytest.MonkeyPatch) -> None:
    chans = dictate_live.Channels()
    for i in range(dictate_live.MAX_CHANNELS + 3):
        chans.get(f"listen-{i}")
    assert len(chans._by_id) == dictate_live.MAX_CHANNELS
    later = dictate_live.time.monotonic() + dictate_live.CHANNEL_IDLE_S + 1
    monkeypatch.setattr(dictate_live.time, "monotonic", lambda: later)
    chans.get("fresh-one")
    assert list(chans._by_id) == ["fresh-one"]


async def test_warming_opens_and_lets_go_of_one_session(tts: _TtsStt) -> None:
    await dictate_live.warm("http://tts:8801")
    assert [(m, p) for m, p, _ in tts.calls] == [
        ("POST", "/stt/live"),
        ("DELETE", "/stt/live/abc"),
    ]


async def test_a_failed_warm_is_quiet(tts: _TtsStt) -> None:
    tts.fail_at = "POST /stt/live"
    await dictate_live.warm("http://tts:8801")


async def test_a_live_engine_far_behind_the_speaker_hands_the_phrase_over(tts: _TtsStt) -> None:
    channel = dictate_live.channels.get("listen-behind")
    phrase = dictate_live.LivePhrase("http://tts:8801", channel, 0)
    # Pushed all at once, before the pump has sent any of it: two seconds unsent at the end.
    phrase.push(b"\x00" * dictate_live.BYTES_PER_S * 2)
    assert await phrase.finish() is None
    assert not any(path.endswith("/end") for _, path, _ in tts.calls)


def test_a_full_queue_keeps_each_phrases_end() -> None:
    channel = dictate_live.Channel()
    dictate_live.done(channel, 0)
    for i in range(dictate_live.QUEUE_DEPTH + 3):
        channel.put({"n": 1, "text": str(i)})
    waiting = [channel.queue.get_nowait() for _ in range(channel.queue.qsize())]
    assert waiting[0] == {"n": 0, "done": True}
    assert waiting[-1] == {"n": 1, "text": str(dictate_live.QUEUE_DEPTH + 2)}
    assert len(waiting) == dictate_live.QUEUE_DEPTH


def test_a_listening_being_read_is_never_evicted() -> None:
    chans = dictate_live.Channels()
    for i in range(dictate_live.MAX_CHANNELS):
        chans.get(f"listen-{i}").readers = 1
    extra = chans.get("one-too-many")
    assert "one-too-many" not in chans._by_id
    extra.put({"n": 0, "text": "nowhere"})  # harmless: nobody reads it
    assert all(f"listen-{i}" in chans._by_id for i in range(dictate_live.MAX_CHANNELS))


def test_a_refused_live_phrase_still_ends_its_live_words(
    tts: _TtsStt, heard: list[dict[str, Any]]
) -> None:
    client, _ = _live_app()
    big = b"\x00" * (dictate.MAX_PHRASE_BYTES // 2)
    r = client.post("/api/dictate?listen=listen-413&n=4", content=iter([big] * 6))
    assert r.status_code == 413
    assert _drain("listen-413")[-1] == {"n": 4, "done": True}


def test_without_a_speech_service_a_tagged_phrase_is_not_heard_live(
    heard: list[dict[str, Any]],
) -> None:
    client, _ = _live_app()
    client.app.state.settings.brain_tts_url = ""  # type: ignore[attr-defined]
    r = client.post("/api/dictate?listen=listen-nourl&n=0", content=b"\x01\x00" * 800)
    assert r.json() == {"text": "Send."}


async def test_a_live_end_slower_than_its_budget_hands_the_phrase_over(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio

    async def slow(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/end"):
            await asyncio.sleep(5)
        if request.url.path == "/stt/live":
            return httpx.Response(200, json={"id": "abc"})
        return httpx.Response(200, json={"text": "x"})

    real = httpx.AsyncClient

    def client(*a: Any, **kw: Any) -> httpx.AsyncClient:
        kw["transport"] = httpx.MockTransport(slow)
        return real(*a, **kw)

    monkeypatch.setattr(dictate_live.httpx, "AsyncClient", client)
    monkeypatch.setattr(dictate_live, "FINISH_S", 0.2)
    phrase = dictate_live.LivePhrase("http://tts:8801", dictate_live.Channel(), 0)
    phrase.push(b"\x00" * 100)
    started = asyncio.get_running_loop().time()
    assert await phrase.finish() is None
    assert asyncio.get_running_loop().time() - started < 2


def test_a_phrase_arriving_holds_background_model_work(heard: list[dict[str, Any]]) -> None:
    client = _app()
    marks: list[int] = []
    client.app.state.dictation_hold = SimpleNamespace(mark=lambda: marks.append(1))  # type: ignore[attr-defined]
    r = client.post("/api/dictate", content=b"\x01\x00" * 16000)
    assert r.status_code == 200
    assert marks
