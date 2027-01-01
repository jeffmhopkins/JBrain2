"""Read-aloud's cloned voices (jbrain.audio.voice_clones and `/api/brain/voice-clones`): the
recording check, the voice ids, the render request to tts-stt, and the routes with the repo and
the speech service faked. tests/integration/test_voice_clones_pg.py covers the table and RLS."""

import asyncio
import base64
import contextlib
import io
import json
import uuid
import wave
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jbrain import model_calls, voice_describe
from jbrain.api import brain
from jbrain.api.deps import get_settings
from jbrain.audio import tts
from jbrain.audio import voice_clones as vc
from jbrain.auth import service as auth_service
from jbrain.config import Settings
from jbrain.main import create_app
from tests.unit.fakes import FakeAuthRepo

ID = "0b7e1f4a-3c2d-4e5f-8a9b-1c2d3e4f5a6b"


def _wav(seconds: float = 5.0, rate: int = 24000, channels: int = 1, width: int = 2) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(width)
        w.setframerate(rate)
        w.writeframes(b"\x01" * width * channels * int(seconds * rate))
    return out.getvalue()


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


# --- the recording ----------------------------------------------------------------------------


def test_a_pcm16_clip_between_three_and_thirty_seconds_is_kept_with_its_length() -> None:
    assert vc.check_wav(_wav(12.5)) == 12.5
    assert vc.check_wav(_wav(3.0, rate=48000, channels=2)) == 3.0


@pytest.mark.parametrize(
    ("data", "why"),
    [
        (b"not a wav at all", "not a WAV"),
        (_wav(2.0), "at least 3"),
        (_wav(31.0, rate=8000), "at most 30"),
        (_wav(5.0, width=1), "16-bit"),
        (_wav(5.0, rate=96000), "16-bit"),
        (_wav(5.0)[:-1000], "cut short"),
        (b"RIFF" + b"\x00" * (vc.MAX_BYTES + 1), "too large"),
    ],
)
def test_a_clip_gufo_would_refuse_is_refused_at_save(data: bytes, why: str) -> None:
    with pytest.raises(vc.BadRecording, match=why):
        vc.check_wav(data)


def test_a_clone_speaks_from_its_clip_leveled_and_an_unreadable_clip_as_it_is() -> None:
    clip = _wav()
    assert vc.leveled(clip) != clip
    body = vc.clone_body("Hi.", (clip, "Hello."), npu=False, params={})
    assert body["reference_audio"] == _b64(vc.leveled(clip))
    raw = vc.clone_body("Hi.", (clip, "Hello."), npu=False, params={}, level=False)
    assert raw["reference_audio"] == _b64(clip)
    assert vc.leveled(b"RIFFclip") == b"RIFFclip"


def test_clone_ids_round_trip_and_nothing_else_parses_as_one() -> None:
    gpu, npu = vc.clone_ids(ID)
    assert (gpu, npu) == (f"qwen3-clone-{ID}", f"qwen3-npu-clone-{ID}")
    assert vc.parse_clone_id(gpu) == (ID, False)
    assert vc.parse_clone_id(npu) == (ID, True)
    for other in (
        "qwen3-ryan",
        "qwen3-npu-ryan",
        "kokoro-af_heart",
        f"qwen3-clone-{ID}x",
        "qwen3-clone-../../etc",
        f"qwen3-clone-{ID.upper()}",
    ):
        assert vc.parse_clone_id(other) is None, other


async def test_the_render_sends_the_clip_its_words_and_typed_effects_to_tts_stt() -> None:
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return httpx.Response(200, content=b"RIFFwav")

    resp = await vc.render_clone(
        "http://tts-stt:8801",
        "Hello there.",
        (b"RIFFclip", "The morning was quiet."),
        npu=True,
        params={"lead": "0", "trail": "250", "pitch": "-2.0", "chorus": "1", "robot": "0"},
        transport=httpx.MockTransport(handler),
    )
    assert resp.status_code == 200
    (req,) = seen
    assert str(req.url) == "http://tts-stt:8801/tts/clone"
    assert json.loads(req.content) == {
        "text": "Hello there.",
        "npu": True,
        "reference_audio": _b64(b"RIFFclip"),
        "reference_text": "The morning was quiet.",
        "lead": 0,
        "trail": 250,
        "pitch": -2.0,
        "chorus": True,
        "robot": False,
    }


# --- the routes -------------------------------------------------------------------------------


class _FakeRepo:
    def __init__(self) -> None:
        self.rows: dict[str, dict[str, Any]] = {}

    def _clone(self, cid: str) -> vc.Clone:
        r = self.rows[cid]
        return vc.Clone(cid, r["name"], r["transcript"], r["seconds"], r["at"])

    async def list(self, ctx: object) -> list[vc.Clone]:
        return [self._clone(c) for c in self.rows]

    async def add(
        self, ctx: object, name: str, transcript: str, audio: bytes, seconds: float
    ) -> vc.Clone:
        cid = str(uuid.uuid4())
        self.rows[cid] = {
            "name": name,
            "transcript": transcript,
            "audio": audio,
            "seconds": seconds,
            "at": datetime(2026, 12, 30, tzinfo=UTC),
        }
        return self._clone(cid)

    async def reference(self, ctx: object, cid: str) -> tuple[bytes, str] | None:
        r = self.rows.get(cid)
        return (r["audio"], r["transcript"]) if r else None

    async def update(
        self, ctx: object, cid: str, *, name: str | None = None, transcript: str | None = None
    ) -> vc.Clone | None:
        if cid not in self.rows:
            return None
        if name is not None:
            self.rows[cid]["name"] = name
        if transcript is not None:
            self.rows[cid]["transcript"] = transcript
        return self._clone(cid)

    async def delete(self, ctx: object, cid: str) -> bool:
        return self.rows.pop(cid, None) is not None


@pytest.fixture
def repo() -> _FakeRepo:
    return _FakeRepo()


@pytest.fixture
def client(repo: _FakeRepo) -> Iterator[TestClient]:
    settings = Settings(
        secure_cookies=False,
        database_url="postgresql+asyncpg://nobody@localhost:1/none",
        brain_tts_url="http://tts-stt:8801",
    )
    app = create_app(settings)
    app.dependency_overrides[brain._clones] = lambda: repo
    app.dependency_overrides[get_settings] = lambda: settings
    auth_repo = FakeAuthRepo()
    with TestClient(app) as test_client:
        app.state.auth_repo = auth_repo
        app.state.brain_tts_base_url = "http://tts-stt:8801"
        key = asyncio.run(auth_service.rotate_owner_key(auth_repo))
        assert (
            test_client.post(
                "/api/auth/session", json={"owner_key": key, "device_label": "t"}
            ).status_code
            == 204
        )
        yield test_client


def test_the_clone_routes_need_the_owner() -> None:
    app = create_app(
        Settings(secure_cookies=False, database_url="postgresql+asyncpg://nobody@localhost:1/none")
    )
    with TestClient(app) as anon:
        app.state.auth_repo = FakeAuthRepo()
        assert anon.get("/api/brain/voice-clones").status_code == 401
        assert anon.post("/api/brain/voice-clones", json={}).status_code == 401
        assert anon.post("/api/brain/voice-clones/design", json={}).status_code == 401
        assert anon.post("/api/brain/voice-clones/describe", json={}).status_code == 401
        assert anon.delete(f"/api/brain/voice-clones/{ID}").status_code == 401
        assert anon.get(f"/api/brain/voice-clones/{ID}/audio").status_code == 401


def test_a_clone_is_saved_listed_renamed_played_and_deleted(
    client: TestClient, repo: _FakeRepo
) -> None:
    clip = _wav(9.0)
    made = client.post(
        "/api/brain/voice-clones",
        json={"name": "  Dad ", "transcript": " The morning was quiet. ", "audio": _b64(clip)},
    )
    assert made.status_code == 201, made.text
    out = made.json()
    cid = out["id"]
    assert out["name"] == "Dad" and out["transcript"] == "The morning was quiet."
    assert out["seconds"] == 9.0
    assert out["voice"] == f"qwen3-clone-{cid}" and out["voice_npu"] == f"qwen3-npu-clone-{cid}"
    assert [c["id"] for c in client.get("/api/brain/voice-clones").json()] == [cid]

    renamed = client.patch(f"/api/brain/voice-clones/{cid}", json={"name": "Pop"})
    assert renamed.status_code == 200 and renamed.json()["name"] == "Pop"
    assert renamed.json()["transcript"] == "The morning was quiet."

    audio = client.get(f"/api/brain/voice-clones/{cid}/audio")
    assert audio.status_code == 200 and audio.content == clip
    assert audio.headers["content-type"] == "audio/wav"

    assert client.delete(f"/api/brain/voice-clones/{cid}").status_code == 204
    assert client.delete(f"/api/brain/voice-clones/{cid}").status_code == 404
    assert repo.rows == {}


@pytest.mark.parametrize(
    "body",
    [
        {"name": "Me", "transcript": "words", "audio": _b64(_wav(1.0))},
        {"name": "Me", "transcript": "words", "audio": "@@not base64@@"},
        {"name": "Me", "transcript": "   ", "audio": _b64(_wav(5.0))},
        {"name": "", "transcript": "words", "audio": _b64(_wav(5.0))},
        {"name": "x" * 41, "transcript": "words", "audio": _b64(_wav(5.0))},
    ],
)
def test_a_bad_clone_is_refused_and_nothing_is_kept(
    client: TestClient, repo: _FakeRepo, body: dict[str, str]
) -> None:
    assert client.post("/api/brain/voice-clones", json=body).status_code == 422
    assert repo.rows == {}


def test_an_unknown_or_malformed_clone_id_is_a_404(client: TestClient) -> None:
    for cid in (ID, "not-a-uuid", "..%2F..%2Fetc"):
        assert client.get(f"/api/brain/voice-clones/{cid}/audio").status_code == 404
        assert client.patch(f"/api/brain/voice-clones/{cid}", json={"name": "x"}).status_code in (
            404,
        )
    assert client.patch(f"/api/brain/voice-clones/{ID}", json={"name": " "}).status_code == 422


def test_transcribe_returns_what_parakeet_heard_and_keeps_nothing(
    client: TestClient, repo: _FakeRepo, monkeypatch: pytest.MonkeyPatch
) -> None:
    heard: list[bytes] = []

    async def fake(stt: object, lang: object, model: str, audio: bytes, **kw: object) -> dict:
        heard.append(audio)
        return {"text": " The morning was quiet. "}

    monkeypatch.setattr(brain, "transcribe_audio_chunked", fake)
    clip = _wav(6.0)
    resp = client.post("/api/brain/voice-clones/transcribe", json={"audio": _b64(clip)})
    assert resp.status_code == 200 and resp.json() == {"text": "The morning was quiet."}
    assert heard == [clip] and repo.rows == {}


def test_transcribe_reports_a_failure_without_its_detail(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def boom(*a: object, **kw: object) -> dict:
        raise RuntimeError("secret words")

    monkeypatch.setattr(brain, "transcribe_audio_chunked", boom)
    resp = client.post("/api/brain/voice-clones/transcribe", json={"audio": _b64(_wav(6.0))})
    assert resp.status_code == 502 and "secret" not in resp.text


def _fake_render(monkeypatch: pytest.MonkeyPatch, status: int = 200) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    async def render(base: str, words: str, ref: tuple[bytes, str], **kw: Any) -> httpx.Response:
        calls.append({"base": base, "words": words, "ref": ref, **kw})
        return httpx.Response(status, content=b"RIFFcloned", headers={"X-TTS-Timing": "engine=x"})

    monkeypatch.setattr(vc, "render_clone", render)
    return calls


@pytest.mark.parametrize("npu", [False, True])
def test_read_aloud_in_a_cloned_voice_renders_with_its_recording(
    client: TestClient, repo: _FakeRepo, monkeypatch: pytest.MonkeyPatch, npu: bool
) -> None:
    clip = _wav(5.0)
    cid = asyncio.run(repo.add(None, "Dad", "The morning was quiet.", clip, 5.0)).id
    calls = _fake_render(monkeypatch)
    voice = vc.clone_ids(cid)[1 if npu else 0]
    resp = client.get(
        "/api/brain/tts",
        params={"text": "Hello.", "voice": voice, "lead": 99999, "speed": 1.5, "chorus": True},
    )
    assert resp.status_code == 200 and resp.content == b"RIFFcloned"
    assert resp.headers["x-tts-timing"] == "engine=x"
    (call,) = calls
    assert call["base"] == "http://tts-stt:8801" and call["words"] == "Hello."
    assert call["ref"] == (clip, "The morning was quiet.") and call["npu"] is npu
    assert call["params"] == {"lead": "2000", "chorus": "1"}, "speed never reaches Qwen3"


def test_streamed_read_aloud_in_a_cloned_voice_relays_the_render_as_it_comes(
    client: TestClient, repo: _FakeRepo, monkeypatch: pytest.MonkeyPatch
) -> None:
    clip = _wav(5.0)
    cid = asyncio.run(repo.add(None, "Dad", "The morning was quiet.", clip, 5.0)).id
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return httpx.Response(200, content=b"RIFFstreamed")

    real = httpx.AsyncClient
    shim = type(
        "_Httpx",
        (),
        {
            "AsyncClient": lambda **kw: real(transport=httpx.MockTransport(handler), **kw),
            "HTTPError": httpx.HTTPError,
            "Timeout": httpx.Timeout,
        },
    )
    monkeypatch.setattr("jbrain.api.brain.httpx", shim)
    resp = client.get(
        "/api/brain/tts", params={"text": "Hello.", "voice": vc.clone_ids(cid)[0], "stream": True}
    )
    assert resp.status_code == 200 and resp.content == b"RIFFstreamed"
    (req,) = seen
    body = json.loads(req.content)
    assert req.url.path == "/tts/clone" and body["stream"] is True and body["npu"] is False
    # Read-aloud speaks from the clip leveled; the stored recording itself is left as it was.
    assert body["reference_audio"] == _b64(vc.leveled(clip))


def test_read_aloud_in_a_deleted_clone_is_a_404_and_a_failed_render_a_502(
    client: TestClient, repo: _FakeRepo, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _fake_render(monkeypatch, status=503)
    gone = client.get("/api/brain/tts", params={"text": "Hi.", "voice": f"qwen3-clone-{ID}"})
    assert gone.status_code == 404 and calls == []
    cid = asyncio.run(repo.add(None, "Dad", "words", _wav(5.0), 5.0)).id
    failed = client.get("/api/brain/tts", params={"text": "Hi.", "voice": f"qwen3-clone-{cid}"})
    assert failed.status_code == 502


def _fake_voices(monkeypatch: pytest.MonkeyPatch, voices: list[str]) -> None:
    class _Client:
        def __init__(self, *a: object, **kw: object) -> None:
            pass

        async def __aenter__(self) -> "_Client":
            return self

        async def __aexit__(self, *a: object) -> bool:
            return False

        async def get(self, url: str, params: object = None) -> httpx.Response:
            return httpx.Response(200, json={"voices": list(voices)})

    shim = type("_Httpx", (), {"AsyncClient": _Client, "HTTPError": httpx.HTTPError})
    monkeypatch.setattr("jbrain.api.brain.httpx", shim)


def test_cloned_voices_join_the_list_only_while_qwen3_answers_and_never_on_the_npu(
    client: TestClient, repo: _FakeRepo, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(brain, "qwen_installed", lambda settings, model_id: True)
    cid = asyncio.run(repo.add(None, "Dad", "words", _wav(5.0), 5.0)).id
    _fake_voices(monkeypatch, ["kokoro-af_heart"])
    assert client.get("/api/brain/voices").json() == {"voices": ["kokoro-af_heart"]}
    _fake_voices(monkeypatch, ["kokoro-af_heart", "qwen3-ryan", "qwen3-npu-ryan"])
    body = client.get("/api/brain/voices").json()
    gpu, npu = vc.clone_ids(cid)
    # An older speech service may still list the NPU's voices; the NPU is not offered.
    assert body["voices"] == ["kokoro-af_heart", "qwen3-ryan", gpu]
    # Named on both ids, so a pick saved on the NPU still shows whose voice it is.
    assert body["names"] == {gpu: "Dad", npu: "Dad"} and body["clones"] is True


@pytest.mark.parametrize(
    ("installed", "voices", "clones"),
    [
        ({"qwen3-tts-1.7b"}, ["kokoro-af_heart", "qwen3-ryan"], False),
        ({"qwen3-tts-1.7b-base"}, ["kokoro-af_heart", "clone"], True),
    ],
)
def test_only_an_installed_models_voices_are_offered(
    client: TestClient,
    repo: _FakeRepo,
    monkeypatch: pytest.MonkeyPatch,
    installed: set[str],
    voices: list[str],
    clones: bool,
) -> None:
    """gufo-tts runs while either model is installed and lists both, so the picker would offer
    nine speakers that never load, or clones that never render, without this."""
    monkeypatch.setattr(brain, "qwen_installed", lambda settings, model_id: model_id in installed)
    cid = asyncio.run(repo.add(None, "Dad", "words", _wav(5.0), 5.0)).id
    gpu = vc.clone_ids(cid)[0]
    _fake_voices(monkeypatch, ["kokoro-af_heart", "qwen3-ryan", "qwen3-npu-ryan"])
    body = client.get("/api/brain/voices").json()
    want = [gpu if v == "clone" else v for v in voices]
    assert body["voices"] == want and body["clones"] is clones


def test_qwen_installed_reads_the_catalogs_weights(tmp_path: object) -> None:
    settings = Settings(comfyui_models_dir="")
    assert brain.qwen_installed(settings, "qwen3-tts-1.7b-base") is False
    assert brain.qwen_installed(settings, "nope") is False


async def test_a_design_sends_the_description_and_the_script_and_checks_the_sample() -> None:
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return httpx.Response(200, content=_wav(12.0))

    audio, seconds = await vc.design_sample(
        "http://tts-stt:8801", "an old man", transport=httpx.MockTransport(handler)
    )
    assert seconds == 12.0 and audio == _wav(12.0)
    (req,) = seen
    assert str(req.url) == "http://tts-stt:8801/tts/design"
    assert json.loads(req.content) == {"description": "an old man", "text": vc.DESIGN_SCRIPT}


@pytest.mark.parametrize(
    "answer",
    [httpx.Response(503, content=b"no"), httpx.Response(200, content=_wav(1.0))],
)
async def test_a_design_that_cannot_run_or_comes_out_unusable_fails(
    answer: httpx.Response,
) -> None:
    with pytest.raises(vc.DesignFailed):
        await vc.design_sample(
            "http://tts-stt:8801", "an old man", transport=httpx.MockTransport(lambda _: answer)
        )


def test_the_design_route_returns_a_sample_ready_to_save_and_keeps_nothing(
    client: TestClient, repo: _FakeRepo, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[tuple[str, str]] = []

    async def fake(base: str, description: str) -> tuple[bytes, float]:
        asked.append((base, description))
        return _wav(12.0), 12.0

    monkeypatch.setattr(vc, "design_sample", fake)
    monkeypatch.setattr(brain, "qwen_installed", lambda settings, model_id: True)
    resp = client.post("/api/brain/voice-clones/design", json={"description": "  an old man "})
    assert resp.status_code == 200
    body = resp.json()
    assert asked == [("http://tts-stt:8801", "an old man")]
    assert body["seconds"] == 12.0 and body["transcript"] == vc.DESIGN_SCRIPT
    assert asyncio.run(repo.list(None)) == []
    saved = client.post(
        "/api/brain/voice-clones",
        json={"name": "Grandpa", "transcript": body["transcript"], "audio": body["audio"]},
    )
    assert saved.status_code == 201


def test_the_design_route_says_why_it_cannot_run(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(brain, "qwen_installed", lambda settings, model_id: False)
    off = client.post("/api/brain/voice-clones/design", json={"description": "an old man"})
    assert off.status_code == 503 and "not installed" in off.json()["detail"]
    monkeypatch.setattr(
        brain, "qwen_installed", lambda settings, model_id: model_id == "qwen3-tts-1.7b-design"
    )
    alone = client.post("/api/brain/voice-clones/design", json={"description": "an old man"})
    assert alone.status_code == 503, "without Base a kept sample is a voice nothing says"

    async def boom(base: str, description: str) -> tuple[bytes, float]:
        raise vc.DesignFailed("the voice designer is not running")

    monkeypatch.setattr(brain, "qwen_installed", lambda settings, model_id: True)
    monkeypatch.setattr(vc, "design_sample", boom)
    down = client.post("/api/brain/voice-clones/design", json={"description": "an old man"})
    assert down.status_code == 503
    blank = client.post("/api/brain/voice-clones/design", json={"description": "   "})
    assert blank.status_code == 422


def test_designing_is_offered_only_beside_base(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_voices(monkeypatch, ["kokoro-af_heart", "qwen3-ryan"])
    for installed, design in (
        ({"qwen3-tts-1.7b-design"}, False),
        ({"qwen3-tts-1.7b-base", "qwen3-tts-1.7b-design"}, True),
    ):
        monkeypatch.setattr(
            brain, "qwen_installed", lambda s, m, installed=installed: m in installed
        )
        assert client.get("/api/brain/voices").json()["design"] is design


class _FakeLlm:
    def __init__(self, text: object) -> None:
        self.text = text
        self.calls: list[dict[str, Any]] = []

    async def complete(self, task: str, **kw: Any) -> Any:
        self.calls.append({"task": task, **kw})
        if isinstance(self.text, Exception):
            raise self.text
        return type("R", (), {"text": self.text})()


def test_a_voice_is_described_at_random_or_from_the_owners_idea(client: TestClient) -> None:
    app = cast(FastAPI, client.app)
    llm = _FakeLlm(json.dumps({"description": "  An old man,\n deep and   slow. "}))
    app.state.llm_router = llm
    url = "/api/brain/voice-clones/describe"
    assert client.post(url, json={}).json() == {"description": "An old man, deep and slow."}
    assert client.post(url, json={"idea": "old  sailor"}).status_code == 200
    first, second = llm.calls
    assert first["task"] == second["task"] == "voice.describe"
    assert json.loads(first["user_text"])["idea"] == ""
    assert json.loads(second["user_text"])["idea"] == "old sailor"
    assert json.loads(second["user_text"])["seed_word"] in voice_describe._SEEDS
    for broken in ("not json", '{"description": 7}', RuntimeError("model is off")):
        app.state.llm_router = _FakeLlm(broken)
        assert client.post(url, json={}).status_code == 503
    # Expand takes a full Surprise me description back in, so the idea fits what the box holds.
    app.state.llm_router = _FakeLlm(json.dumps({"description": "A sea captain."}))
    assert client.post(url, json={"idea": "x" * vc.DESCRIPTION_MAX}).status_code == 200
    assert client.post(url, json={"idea": "x" * (vc.DESCRIPTION_MAX + 1)}).status_code == 422


def test_a_description_is_kept_inside_what_the_designer_takes() -> None:
    long = json.dumps({"description": "word " * 200})
    assert len(voice_describe.description_from(long)) == vc.DESCRIPTION_MAX


def test_a_lone_half_of_an_emoji_never_reaches_the_screen() -> None:
    from jbrain.voice_describe import description_from

    said = description_from('{"description": "a sly grin \\ud83d"}')
    said.encode()
    assert said.startswith("a sly grin")


@pytest.fixture
def listed(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, object]]:
    """Each Qwen3 clip Box vitals was asked to list, with how it ended."""
    seen: list[dict[str, object]] = []

    @contextlib.asynccontextmanager
    async def track(caller: str, label: str, **kw: object) -> AsyncIterator[model_calls.Call]:
        outcome: dict[str, object] = {"status": "ok", "error": ""}
        try:
            yield model_calls.Call(outcome)
        finally:
            seen.append({"caller": caller, **kw, **outcome})

    monkeypatch.setattr(model_calls, "track", track)
    return seen


async def test_clone_design_and_named_qwen3_clips_are_each_listed_once(
    listed: list[dict[str, object]],
) -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/tts/design":
            return httpx.Response(200, content=_wav(12.0))
        return httpx.Response(503 if "fail" in req.url.params.get("text", "") else 200)

    transport = httpx.MockTransport(handler)
    base = "http://tts-stt:8801"
    await vc.render_clone(base, "Hi.", (b"RIFF", "x"), npu=False, params={}, transport=transport)
    await vc.design_sample(base, "an old man", transport=transport)
    await tts.speak_wav(base, {"text": "Hello.", "voice": "qwen3-ryan"}, transport=transport)
    with pytest.raises(tts.SpeechUnavailable):
        await tts.speak_wav(base, {"text": "fail", "voice": "qwen3-ryan"}, transport=transport)
    await tts.speak_wav(base, {"text": "Hello.", "voice": "kokoro-af_heart"}, transport=transport)
    assert [(c["kind"], c["detail"], c["status"]) for c in listed] == [
        ("Qwen3 speech", "3 characters · a cloned voice", "ok"),
        ("Qwen3 voice design", "a voice from a 10-character description", "ok"),
        ("Qwen3 speech", "6 characters · ryan", "ok"),
        ("Qwen3 speech", "4 characters · ryan", "failed"),
    ]
    assert all(c["keep_preview"] is False and c["bare_errors"] is True for c in listed)


async def test_a_clone_with_no_recording_is_not_listed_as_qwen3(
    listed: list[dict[str, object]],
) -> None:
    """tts-stt speaks a clone id it has no recording for with Kokoro, on the CPU."""
    transport = httpx.MockTransport(lambda req: httpx.Response(200, content=b"RIFF"))
    voice = SimpleNamespace(
        reference=None, lexicon=(), params={"voice": f"{vc.CLONE_PREFIX}{uuid.uuid4()}"}
    )
    await tts.speak("http://tts-stt:8801", cast(Any, voice), "Hello.", transport=transport)
    assert listed == []
