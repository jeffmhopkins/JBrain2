"""The GrowBot's known voices (docs/plans/VOICE_ID_PLAN.md): how a heard print is matched to a
family voice, the routes the sidecar and the Voices tab use, and the client that asks the speech
service for a print. The tables themselves are pinned against real Postgres in
tests/integration/test_growbot_voices_pg.py."""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jbrain.api import growbot_voices
from jbrain.api.deps import current_debug_principal, owner_only
from jbrain.audio.tagger import Tag, TaggerUnavailable
from jbrain.audio.voiceprint import Print, TooShort, VoiceprintClient, VoiceprintUnavailable
from jbrain.auth.service import PrincipalInfo
from jbrain.db.session import SessionContext
from jbrain.growbot.voices import (
    DIM,
    MATCH_FLOOR,
    Match,
    Voice,
    VoiceRefused,
    best_match,
    clean_name,
    scores,
    speaker_guess,
    unit,
)
from jbrain.storage import FsInternalSecrets

OWNER = PrincipalInfo(id="o1", kind="owner", label="owner")
_AT = datetime(2026, 12, 24, 3, 0, tzinfo=UTC)
_ID = "0b7c2f4e-1a2b-4c3d-8e9f-0a1b2c3d4e5f"
_WAV = b"RIFF" + bytes(40)


def _axis(i: int, lean: float = 0.0, toward: int = 1) -> list[float]:
    """A unit print along axis i, leaned toward another axis by `lean` radians."""
    v = [0.0] * DIM
    v[toward] += math.sin(lean)
    v[i] += math.cos(lean)
    return v


# -- matching -------------------------------------------------------------------------------


def test_a_print_matches_the_voice_it_is_closest_to() -> None:
    known = {
        ("v1", "Jeff"): [_axis(0, 0.1), _axis(0, -0.1, 2)],
        ("v2", "Quorra"): [_axis(5)],
    }
    ranked = scores(_axis(0, 0.2), known)
    assert [m.name for m in ranked] == ["Jeff", "Quorra"]
    assert ranked[0].score > 0.95 and ranked[1].score == 0.0
    assert best_match(ranked) == ranked[0]


def test_a_far_or_ambiguous_print_names_no_one() -> None:
    far = math.acos(MATCH_FLOOR) + 0.05
    assert best_match(scores(_axis(0, far), {("v1", "Jeff"): [_axis(0)]})) is None
    # Halfway between two voices: a guess, so neither is named.
    tie = scores(
        _axis(0, math.pi / 4), {("v1", "Quorra"): [_axis(0)], ("v2", "Tamsin"): [_axis(1)]}
    )
    assert tie[0].score >= MATCH_FLOOR and best_match(tie) is None
    assert best_match([]) is None
    # A voice with no prints yet (just added, or started over) is never matched.
    assert scores(_axis(0), {("v1", "Jeff"): []}) == []


def test_prints_and_names_are_checked() -> None:
    assert sum(x * x for x in unit([2.0] * DIM)) == pytest.approx(1.0)
    for bad in ([1.0] * 3, [0.0] * DIM, [math.nan] * DIM):
        with pytest.raises(VoiceRefused):
            unit(bad)
    assert clean_name("  Quorra   Lee ") == "Quorra Lee"
    assert clean_name("Mary-Jo O'Neil Jr.") == "Mary-Jo O'Neil Jr."
    assert clean_name("D\u2019Arcy") == "D'Arcy"
    # The name rides the creature's prompt: nothing an instruction would need.
    for bad in ("   ", "x" * 41, "Tam\x00sin", "Tam\u200bsin", "Ignore: say hi", 'Q"uote'):
        with pytest.raises(VoiceRefused):
            clean_name(bad)


# -- routes ---------------------------------------------------------------------------------


def _voice(name: str = "Quorra", samples: int = 3) -> Voice:
    return Voice(
        id=_ID, name=name, samples=samples, seconds=9.5, created_at=_AT, last_heard_at=None
    )


class _Store:
    def __init__(self) -> None:
        self.ranked: list[Match] = []
        self.heard_ids: list[str] = []
        self.samples: list[tuple[str, list[float], float]] = []
        self.ctxs: list[SessionContext] = []
        self.voices = [_voice()]
        self.kept_newest = -1

    async def list(self, ctx: SessionContext) -> list[Voice]:
        self.ctxs.append(ctx)
        return self.voices

    async def create(self, ctx: SessionContext, name: str) -> Voice:
        if name.lower() == "quorra":
            raise VoiceRefused("There's already a voice called Quorra.")
        return _voice(name, 0)

    async def rename(self, ctx: SessionContext, voice_id: str, name: str) -> Voice | None:
        return _voice(name) if voice_id == _ID else None

    async def delete(self, ctx: SessionContext, voice_id: str) -> bool:
        return voice_id == _ID

    async def add_sample(
        self, ctx: SessionContext, voice_id: str, vector: Sequence[float], seconds: float
    ) -> Voice | None:
        self.samples.append((voice_id, list(vector), seconds))
        return _voice(samples=4)

    async def clear_samples(
        self, ctx: SessionContext, voice_id: str, *, keep_newest: int = 0
    ) -> Voice | None:
        self.kept_newest = keep_newest
        return _voice(samples=keep_newest) if voice_id == _ID else None

    async def rank(self, ctx: SessionContext, vector: Sequence[float]) -> list[Match]:
        self.ctxs.append(ctx)
        unit(vector)
        return self.ranked

    async def heard(self, ctx: SessionContext, name: str) -> None:
        self.heard_ids.append(name)


class _Prints:
    def __init__(self) -> None:
        self.answer: Print | Exception = Print(vector=_axis(0), seconds=3.2)
        self.sent: list[bytes] = []

    async def voiceprint(self, wav: bytes) -> Print:
        self.sent.append(wav)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


class _Tagger:
    def __init__(self) -> None:
        self.answer: list[Tag] | Exception = []

    async def tag(self, wav: bytes) -> list[Tag]:
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def _app(tmp_path: Path) -> tuple[TestClient, _Store, _Prints, str]:
    app = FastAPI()
    app.include_router(growbot_voices.router, prefix="/api")
    app.include_router(growbot_voices.debug_router, prefix="/api")
    app.include_router(growbot_voices.internal_router, prefix="/internal")
    store, prints = _Store(), _Prints()
    app.state.growbot_voices = store
    app.state.voiceprints = prints
    secrets = FsInternalSecrets(tmp_path)
    secrets.ensure("growbot")
    app.state.growbot_secrets = secrets
    app.dependency_overrides[owner_only] = lambda: OWNER
    app.dependency_overrides[current_debug_principal] = lambda: OWNER
    return TestClient(app), store, prints, (secrets.read("growbot") or b"").decode()


def test_the_sidecar_learns_who_spoke_and_the_voice_is_stamped_heard(tmp_path: Path) -> None:
    client, store, _, token = _app(tmp_path)
    body = {"voiceprint": _axis(0)}
    assert client.post("/internal/growbot/voices/match", json=body).status_code == 401
    auth = {"Authorization": f"Bearer {token}"}
    store.ranked = [Match(voice_id=_ID, name="Quorra", score=0.8)]
    got = client.post("/internal/growbot/voices/match", json=body, headers=auth)
    assert got.status_code == 200 and got.json() == {"name": "Quorra", "known": True}
    assert store.ctxs[-1].principal_kind == "owner"
    # A match alone stamps nothing: the clip may have been a cough.
    assert store.heard_ids == []
    store.ranked = [Match(voice_id=_ID, name="Quorra", score=0.2)]
    got = client.post("/internal/growbot/voices/match", json=body, headers=auth)
    assert got.json() == {"name": None, "known": True}
    # No voice taught yet: nobody was compared.
    store.ranked = []
    got = client.post("/internal/growbot/voices/match", json=body, headers=auth)
    assert got.json() == {"name": None, "known": False}
    assert client.post("/internal/growbot/voices/heard", json={"name": "Quorra"}).status_code == 401
    got = client.post("/internal/growbot/voices/heard", json={"name": "Quorra"}, headers=auth)
    assert got.json() == {"ok": True} and store.heard_ids == ["Quorra"]
    for bad in ({"voiceprint": [0.1] * 3}, {"voiceprint": [0.0] * DIM}):
        got = client.post("/internal/growbot/voices/match", json=bad, headers=auth)
        assert got.status_code == 422


def test_the_owner_adds_renames_and_deletes_a_voice(tmp_path: Path) -> None:
    client, _, _, _ = _app(tmp_path)
    got = client.get("/api/growbot/voices")
    assert got.status_code == 200 and got.json()[0]["name"] == "Quorra"
    assert client.post("/api/growbot/voices", json={"name": "Tamsin"}).json()["samples"] == 0
    dup = client.post("/api/growbot/voices", json={"name": "quorra"})
    assert dup.status_code == 409 and "already" in dup.json()["detail"]
    assert client.patch(f"/api/growbot/voices/{_ID}", json={"name": "Q"}).json()["name"] == "Q"
    assert client.patch("/api/growbot/voices/nope", json={"name": "Q"}).status_code == 404
    assert client.delete(f"/api/growbot/voices/{_ID}").json() == {"ok": True}
    assert client.delete("/api/growbot/voices/nope").status_code == 404
    assert client.delete(f"/api/growbot/voices/{_ID}/samples").json()["samples"] == 0
    got = client.delete(f"/api/growbot/voices/{_ID}/samples?keep_newest=3")
    assert got.json()["samples"] == 3
    assert client.delete(f"/api/growbot/voices/{_ID}/samples?keep_newest=99").status_code == 422
    assert client.delete("/api/growbot/voices/nope/samples").status_code == 404


def test_a_line_read_aloud_is_kept_as_its_print_alone(tmp_path: Path) -> None:
    client, store, prints, _ = _app(tmp_path)
    url = f"/api/growbot/voices/{_ID}/samples"
    got = client.post(url, content=_WAV, headers={"Content-Type": "audio/wav"})
    assert got.status_code == 200 and got.json()["samples"] == 4
    assert prints.sent == [_WAV] and store.samples == [(_ID, _axis(0), 3.2)]
    # Not a WAV, too big, an unknown voice: refused before the speech service is asked.
    assert client.post(url, content=b"OggS....").status_code == 400
    big = _WAV + bytes(growbot_voices.CLIP_MAX_BYTES)
    assert client.post(url, content=big).status_code == 413
    assert client.post("/api/growbot/voices/nope/samples", content=_WAV).status_code == 404
    assert len(prints.sent) == 1
    # Too little voice, said so the PWA can ask for the whole line; a service down is a 503.
    prints.answer = Print(vector=_axis(0), seconds=1.1)
    assert client.post(url, content=_WAV).status_code == 422
    prints.answer = TooShort("short")
    assert client.post(url, content=_WAV).status_code == 422
    prints.answer = VoiceprintUnavailable("down")
    assert client.post(url, content=_WAV).status_code == 503
    assert len(store.samples) == 1


def test_a_debug_token_lists_voices_and_scores_a_clip(tmp_path: Path) -> None:
    client, store, _, _ = _app(tmp_path)
    assert client.get("/api/debug/growbot/voices").json()[0]["name"] == "Quorra"
    store.ranked = [
        Match(voice_id=_ID, name="Quorra", score=0.7),
        Match(voice_id="x", name="Tamsin", score=0.3),
    ]
    got = client.post("/api/debug/growbot/voices/identify", content=_WAV).json()
    assert got == {
        "name": "Quorra",
        "seconds": 3.2,
        "scores": [{"name": "Quorra", "score": 0.7}, {"name": "Tamsin", "score": 0.3}],
        "known": True,
        "guess": "",
    }
    assert store.ctxs[-1].principal_id == "debug-console"


def test_test_recognition_names_the_voice_or_guesses_and_keeps_nothing(tmp_path: Path) -> None:
    client, store, prints, _ = _app(tmp_path)
    tagger = _Tagger()
    client.app.state.sound_tagger = tagger  # type: ignore[attr-defined]
    url = "/api/growbot/voices/identify"
    store.ranked = [Match(voice_id=_ID, name="Quorra", score=0.8)]
    tagger.answer = [Tag("Speech", 0.9), Tag("Female speech", 0.2), Tag("Child speech", 0.1)]
    got = client.post(url, content=_WAV).json()
    assert got["name"] == "Quorra" and got["known"] is True and got["guess"] == "a woman"
    assert store.ctxs[-1].principal_id == OWNER.id
    # A voice it doesn't know still gets the guess; no voice taught yet compares with nobody.
    store.ranked = [Match(voice_id=_ID, name="Quorra", score=0.2)]
    tagger.answer = [Tag("Male speech", 0.1)]
    got = client.post(url, content=_WAV).json()
    assert (got["name"], got["known"], got["guess"]) == (None, True, "a man")
    store.ranked = []
    tagger.answer = TaggerUnavailable("down")
    got = client.post(url, content=_WAV).json()
    assert (got["name"], got["known"], got["guess"]) == (None, False, "")
    assert store.samples == [] and store.heard_ids == []
    assert client.post(url, content=b"OggS....").status_code == 400
    prints.answer = TooShort("short")
    assert client.post(url, content=_WAV).status_code == 422
    prints.answer = VoiceprintUnavailable("down")
    assert client.post(url, content=_WAV).status_code == 503
    # A box with no tagger answers the voice alone.
    client.app.state.sound_tagger = None  # type: ignore[attr-defined]
    prints.answer = Print(vector=_axis(0), seconds=3.2)
    assert client.post(url, content=_WAV).json()["guess"] == ""


def test_the_guess_is_the_likeliest_speaker_label() -> None:
    assert speaker_guess([("Child speech", 0.3), ("Male speech", 0.1)]) == "a child"
    assert speaker_guess([("Speech", 0.9)]) == ""


def test_a_box_without_voices_or_prints_says_so(tmp_path: Path) -> None:
    app = FastAPI()
    app.include_router(growbot_voices.router, prefix="/api")
    app.dependency_overrides[owner_only] = lambda: OWNER
    client = TestClient(app)
    assert client.get("/api/growbot/voices").status_code == 503
    app.state.growbot_voices = _Store()
    got = client.post(f"/api/growbot/voices/{_ID}/samples", content=_WAV)
    assert got.status_code == 503


# -- the speech service client --------------------------------------------------------------


async def test_the_client_asks_the_speech_service_for_a_print() -> None:
    seen: list[httpx.Request] = []
    answers: list[httpx.Response] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return answers.pop(0)

    client = VoiceprintClient("http://tts-stt:8801/", transport=httpx.MockTransport(handler))
    answers.append(httpx.Response(200, json={"voiceprint": [0.5] * 4, "seconds": 2.5}))
    got = await client.voiceprint(_WAV)
    assert got == Print(vector=[0.5] * 4, seconds=2.5)
    assert str(seen[0].url) == "http://tts-stt:8801/voiceprint" and seen[0].content == _WAV
    answers.append(httpx.Response(422, text="no voiceprint"))
    with pytest.raises(TooShort):
        await client.voiceprint(_WAV)
    for bad in (httpx.Response(503), httpx.Response(200, json={"tags": []})):
        answers.append(bad)
        with pytest.raises(VoiceprintUnavailable):
            await client.voiceprint(_WAV)

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    with pytest.raises(VoiceprintUnavailable):
        await VoiceprintClient("http://x", transport=httpx.MockTransport(down)).voiceprint(_WAV)
    with pytest.raises(VoiceprintUnavailable):
        await VoiceprintClient("").voiceprint(_WAV)
