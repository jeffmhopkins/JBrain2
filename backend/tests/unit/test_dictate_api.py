"""Hold-to-dictate's route (api/dictate.py): a phrase of raw PCM in, its words out, through the
box's own speech-to-text; owner-only, and an engine fault is a clean 502, not a 500."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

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
