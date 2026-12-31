"""`/api/debug/tts/*`: the read-aloud probe and the voice switch a debug token drives."""

from __future__ import annotations

import base64
import io
import json
import wave
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import httpx
import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jbrain.api import debug_tts
from jbrain.api.deps import current_debug_principal, get_settings
from tests.unit.fakes import FakeSettingsStore
from tests.unit.test_voice_clones import _FakeRepo

PRINCIPAL: Any = SimpleNamespace(id="x", label="l", kind="capability_token")


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def _wav(seconds: float) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(24000)
        w.writeframes(b"\x00\x00" * int(24000 * seconds))
    return out.getvalue()


class _Speech:
    """tts-stt as the probe meets it: records each /tts and answers with a 1.5 s clip."""

    def __init__(self) -> None:
        self.calls: list[httpx.Request] = []
        self.status = 200

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        if request.url.path == "/tts/voices":
            return httpx.Response(200, json={"voices": ["kokoro-af_heart", "qwen3-npu-ryan"]})
        if request.url.path == "/tts/design":
            return httpx.Response(self.status, content=_wav(12.0))
        if request.url.path == "/tts/health":
            return httpx.Response(200, json={"qwen_tts": {"configured": True, "reachable": True}})
        timing = "normalize_ms=3 engine=qwen3-tts-npu qwen_ms=640 audio_s=1.5"
        if request.url.params.get("stream") == "1":
            # What tts-stt streams: a header whose sizes say "unknown", then the frames.
            pcm = _wav(1.5)[44:]
            head = _wav(1.5)[:44]
            head = head[:4] + b"\xff" * 4 + head[8:40] + b"\xff" * 4
            return httpx.Response(self.status, content=head + pcm, headers={"X-TTS-Timing": timing})
        return httpx.Response(self.status, content=_wav(1.5), headers={"X-TTS-Timing": timing})


@pytest.fixture
def rig(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[TestClient, _Speech, FakeSettingsStore]]:
    speech = _Speech()
    real = httpx.AsyncClient

    def client(**kw: Any) -> httpx.AsyncClient:
        kw.pop("transport", None)
        return real(transport=httpx.MockTransport(speech.handler), **kw)

    monkeypatch.setattr(debug_tts.httpx, "AsyncClient", client)

    async def owner(_maker: object) -> str:
        return "00000000-0000-0000-0000-000000000001"

    monkeypatch.setattr(debug_tts, "owner_principal_id", owner)

    async def transcribe(*_a: object, **_k: object) -> dict[str, str]:
        return {"text": "Hello from the box."}

    monkeypatch.setattr(debug_tts, "transcribe_audio_chunked", transcribe)
    monkeypatch.setattr(debug_tts.host_metrics, "read_memory_gb", lambda: (121.0, 80.0))
    store = FakeSettingsStore()
    app = FastAPI()
    app.include_router(debug_tts.router, prefix="/api")
    app.state.brain_tts_base_url = "http://tts-stt:8801"
    app.state.session_maker = object()
    app.state.settings_store = store
    app.dependency_overrides[current_debug_principal] = lambda: PRINCIPAL
    app.dependency_overrides[get_settings] = lambda: SimpleNamespace(
        stt_url="http://tts-stt:8801/v1", stt_timeout=60.0
    )
    clones = _FakeRepo()
    monkeypatch.setattr(debug_tts, "_repo", lambda _request: clones)
    with TestClient(app) as test_client:
        yield test_client, speech, store


def test_the_probe_renders_through_tts_and_reports_what_it_cost(rig: Any) -> None:
    client, speech, _ = rig
    resp = client.post(
        "/api/debug/tts/probe",
        json={"text": "Hello.", "voice": "qwen3-npu-ryan", "transcribe": True},
    )
    assert resp.status_code == 200, resp.text
    out = resp.json()
    (call,) = speech.calls
    assert call.url.path == "/tts"
    assert call.url.params["voice"] == "qwen3-npu-ryan" and call.url.params["lead"] == "0"
    assert out["audio_s"] == 1.5
    assert out["timing"]["engine"] == "qwen3-tts-npu" and out["timing"]["qwen_ms"] == "640"
    assert out["free_before_gb"] == 41.0 and out["free_after_gb"] == 41.0
    assert out["transcript"] == "Hello from the box."
    assert out["wav_base64"] is None


def test_a_streamed_probe_says_when_the_first_audio_came_and_reads_the_whole_clip(
    rig: Any,
) -> None:
    client, speech, _ = rig
    resp = client.post(
        "/api/debug/tts/probe",
        json={"text": "Hello.", "voice": "qwen3-ryan", "transcribe": True, "stream": True},
    )
    assert resp.status_code == 200, resp.text
    out = resp.json()
    assert speech.calls[0].url.params["stream"] == "1"
    assert out["first_audio_s"] is not None and out["first_audio_s"] <= out["seconds"]
    assert out["audio_s"] == 1.5, "the unknown-size header is settled before it is read"
    assert out["transcript"] == "Hello from the box."


def test_a_failed_render_is_a_502(rig: Any) -> None:
    client, speech, _ = rig
    speech.status = 503
    assert client.post("/api/debug/tts/probe", json={}).status_code == 502


def test_voices_lists_what_tts_stt_offers_with_its_health(rig: Any) -> None:
    client, _, _ = rig
    out = client.get("/api/debug/tts/voices").json()
    assert "qwen3-npu-ryan" in out["voices"]
    assert out["health"]["qwen_tts"]["reachable"] is True


def test_settings_switch_the_owners_voice_through_settings_own_checks(rig: Any) -> None:
    client, _, store = rig
    before = client.get("/api/debug/tts/settings").json()
    assert before["brain_answer_voice"] == "kokoro-af_heart"
    resp = client.put(
        "/api/debug/tts/settings",
        json={"brain_answer_voice": "qwen3-ryan", "brain_answer_pitch": -1.5},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["brain_answer_voice"] == "qwen3-ryan"
    assert resp.json()["brain_answer_pitch"] == -1.5
    assert store.values["brain_answer_voice"] == "qwen3-ryan"
    # Settings' own bounds hold here too.
    bad = client.put("/api/debug/tts/settings", json={"brain_answer_pitch": 40})
    assert bad.status_code == 422
    assert (
        client.put("/api/debug/tts/settings", json={"brain_answer_voice": "  "}).status_code == 422
    )
    typo = client.put("/api/debug/tts/settings", json={"brain_answer_speeed": 1.2})
    assert typo.status_code == 422
    # The video narrator is set here too, with no terminal.
    narrated = client.put("/api/debug/tts/settings", json={"video_narrator_voice": "qwen3-ryan"})
    assert narrated.json()["video_narrator_voice"] == "qwen3-ryan"
    # Each voice's own sound too, and a null resets one.
    tuned = client.put(
        "/api/debug/tts/settings", json={"voice_sounds": {"kokoro-af_bella": {"robot": True}}}
    )
    assert tuned.json()["voice_sounds"]["kokoro-af_bella"]["robot"] is True
    reset = client.put("/api/debug/tts/settings", json={"voice_sounds": {"kokoro-af_bella": None}})
    assert "kokoro-af_bella" not in reset.json()["voice_sounds"]


def test_a_clone_made_from_the_token_is_probed_on_base_and_deleted(rig: Any) -> None:
    client, speech, _ = rig
    clip = _wav(6.0)
    made = client.post(
        "/api/debug/tts/clones",
        json={"name": "Test", "transcript": "The morning was quiet.", "audio": _b64(clip)},
    )
    assert made.status_code == 201, made.text
    out = made.json()
    assert [c["id"] for c in client.get("/api/debug/tts/clones").json()] == [out["id"]]

    resp = client.post("/api/debug/tts/probe", json={"text": "Hi.", "voice": out["voice_npu"]})
    assert resp.status_code == 200, resp.text
    (call,) = speech.calls
    assert call.url.path == "/tts/clone"
    sent = json.loads(call.content)
    assert sent["npu"] is True and sent["reference_audio"] == _b64(clip)
    assert sent["reference_text"] == "The morning was quiet." and sent["lead"] == 0

    assert client.delete(f"/api/debug/tts/clones/{out['id']}").status_code == 204
    assert client.delete(f"/api/debug/tts/clones/{out['id']}").status_code == 404
    gone = client.post("/api/debug/tts/probe", json={"voice": out["voice"]})
    assert gone.status_code == 404


def test_a_clip_gufo_would_refuse_is_a_422_from_the_token_too(rig: Any) -> None:
    client, _, _ = rig
    resp = client.post(
        "/api/debug/tts/clones",
        json={"name": "Test", "transcript": "words", "audio": _b64(_wav(1.0))},
    )
    assert resp.status_code == 422 and "at least" in resp.text


def test_the_token_never_takes_a_cloned_voices_audio_away(rig: Any) -> None:
    client, speech, _ = rig
    made = client.post(
        "/api/debug/tts/clones",
        json={"name": "Test", "transcript": "words", "audio": _b64(_wav(6.0))},
    ).json()
    resp = client.post("/api/debug/tts/probe", json={"voice": made["voice"], "include_wav": True})
    assert resp.status_code == 400 and speech.calls == []


def test_a_designed_voice_is_sampled_and_saved_as_a_clone_from_the_token(
    rig: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, speech, _ = rig
    monkeypatch.setattr(debug_tts, "qwen_installed", lambda settings, model_id: True)
    just = client.post("/api/debug/tts/design", json={"description": "an old man"})
    assert just.status_code == 200, just.text
    assert just.json()["clone"] is None and just.json()["seconds"] == 12.0
    assert client.get("/api/debug/tts/clones").json() == []
    kept = client.post(
        "/api/debug/tts/design", json={"description": "an old man", "name": "Grandpa"}
    ).json()
    assert kept["clone"]["name"] == "Grandpa"
    assert [c["name"] for c in client.get("/api/debug/tts/clones").json()] == ["Grandpa"]
    assert json.loads(speech.calls[0].content)["description"] == "an old man"


def test_the_token_cannot_design_without_the_model(
    rig: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, _, _ = rig
    monkeypatch.setattr(debug_tts, "qwen_installed", lambda settings, model_id: False)
    assert client.post("/api/debug/tts/design", json={"description": "x"}).status_code == 503


def _tone(seconds: float, amp: float) -> bytes:
    t = np.arange(int(24000 * seconds)) / 24000
    pcm = (amp * np.sin(2 * np.pi * 150 * t) * 32767).astype("<i2")
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(24000)
        w.writeframes(pcm.tobytes())
    return out.getvalue()


def test_a_clones_levels_are_numbers_and_a_probe_speaks_leveled_unless_raw(rig: Any) -> None:
    client, speech, _ = rig
    clip = _tone(6.0, 0.02)
    made = client.post(
        "/api/debug/tts/clones",
        json={"name": "Test", "transcript": "The morning was quiet.", "audio": _b64(clip)},
    ).json()
    out = client.get(f"/api/debug/tts/clones/{made['id']}/levels")
    assert out.status_code == 200, out.text
    body = out.json()
    assert set(body) == {"clip", "leveled"}
    assert body["clip"]["seconds"] == 6.0 and "windows_db" in body["clip"]
    assert "audio" not in out.text and _b64(clip) not in out.text
    assert client.get("/api/debug/tts/clones/not-a-uuid/levels").status_code == 404

    for raw in (False, True):
        probe = client.post(
            "/api/debug/tts/probe",
            json={"text": "Hi.", "voice": made["voice"], "raw_reference": raw},
        )
        assert probe.status_code == 200, probe.text
        assert probe.json()["levels"] is not None
    leveled, as_recorded = (json.loads(c.content)["reference_audio"] for c in speech.calls)
    assert leveled != _b64(clip)
    assert as_recorded == _b64(clip)
