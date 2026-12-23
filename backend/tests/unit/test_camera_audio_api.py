"""The owner's, the debug console's and camaudio's routes for camera audio
(api/camera_audio.py, DOOR_TALK_PLAN.md §4), called directly over a stand-in app state: the
card's time choice lands only from a staged camera card from a chat, for that card's camera and
chat; letting go; the owner's and the debug token's saying and listening; and the clip route
that go2rtc's ffmpeg fetches a saying from, behind camaudio.token."""

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError

from jbrain.agent.cameraaudiotools import CAMERA_TALK_OP, CAMERA_TALK_PROPOSAL_KIND
from jbrain.agent.proposals import NodeRow, ProposalRow
from jbrain.api import camera_audio as api
from jbrain.api.internal_auth import CAMAUDIO
from jbrain.audio.pcm import wav_bytes
from jbrain.auth.repo import PrincipalInfo
from jbrain.cameras.audio import CameraAudio, CameraAudioError, ClipShelf, Said
from jbrain.cameras.config import CameraConfig
from jbrain.cameras.talk_grants import TalkGrants
from jbrain.config import Settings
from jbrain.db.session import SessionContext
from jbrain.main import create_app
from jbrain.settings_store import CAMERAS_KEY
from jbrain.storage import FsInternalSecrets
from tests.unit.fakes import FakeSettingsStore

OWNER = PrincipalInfo(id="owner", kind="owner", label="owner")
CTX = SessionContext(principal_id="owner", principal_kind="owner")
CAM_ID = "a1b2c3d4e5f6"
PROP = "11111111-1111-1111-1111-111111111111"


class FakeProposals:
    def __init__(
        self,
        kind: str = CAMERA_TALK_PROPOSAL_KIND,
        status: str = "staged",
        chat: str | None = "chat-1",
        nodes: list[NodeRow] | None = None,
    ) -> None:
        self.row = ProposalRow(PROP, kind, status, "general", "t", None, chat)
        self.nodes = (
            nodes
            if nodes is not None
            else [
                NodeRow(
                    "n1", None, "leaf", CAMERA_TALK_OP, "t", {"camera_id": CAM_ID}, (), "staged"
                )
            ]
        )

    async def load(
        self, ctx: SessionContext, proposal_id: str
    ) -> tuple[ProposalRow, list[NodeRow]]:
        if proposal_id != PROP:
            raise ValueError("no such proposal")
        return self.row, self.nodes  # fmt: skip


class FakeAudio:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.said: list[bytes] = []
        self.shelf = ClipShelf()

    async def say(self, camera: CameraConfig, wav: bytes) -> Said:
        if self.fail:
            raise CameraAudioError("refused")
        self.said.append(wav)
        return Said(seconds=1.234)

    async def listen(self, camera: CameraConfig, seconds: float) -> bytes:
        if self.fail:
            raise CameraAudioError("no mic")
        return b"\x00\x00" * int(seconds * 16000)


def _request(proposals: FakeProposals | None = None, audio: Any = None) -> Any:
    store = FakeSettingsStore()
    store.values[CAMERAS_KEY] = [
        {"id": CAM_ID, "name": "Porch", "host": "192.168.1.40", "user": "r", "password": "p"}
    ]
    state = SimpleNamespace(
        settings_store=store,
        agent_proposals=proposals or FakeProposals(),
        camera_talk_grants=TalkGrants(),
        camera_audio=audio if audio is not None else FakeAudio(),
        sound_tagger=None,
        camera_stt=None,
        settings=SimpleNamespace(brain_tts_url="http://tts"),
    )
    return SimpleNamespace(app=SimpleNamespace(state=state))


@pytest.fixture(autouse=True)
def _voice(monkeypatch: pytest.MonkeyPatch) -> None:
    async def owner_voice(store: Any, ctx: Any) -> None:
        return None

    async def speak(url: str, params: dict[str, str], **_k: Any) -> bytes:
        return wav_bytes(b"\x00\x00" * 160)

    monkeypatch.setattr(api.panel_agent, "owner_voice", owner_voice)
    monkeypatch.setattr(api, "speak_wav", speak)


async def _holders(req: Any) -> list[tuple[str, str]]:
    out = await api.talk_holders(req, OWNER)
    return [(h.camera_id, h.chat_id) for h in out.holders]


async def test_the_cards_time_choice_lends_its_camera_to_its_chat() -> None:
    req = _request()
    await api.talk_grant(api.GrantIn(proposal_id=PROP, minutes=60), req, OWNER)
    assert await _holders(req) == [(CAM_ID, "chat-1")]
    await api.talk_release(CAM_ID, req, OWNER)
    assert await _holders(req) == []


@pytest.mark.parametrize(
    ("proposals", "code"),
    [
        (FakeProposals(kind="cast"), 404),
        (FakeProposals(chat=None), 404),
        (FakeProposals(nodes=[]), 404),
        (FakeProposals(status="enacted"), 409),
    ],
)
async def test_a_grant_from_anything_but_a_waiting_camera_card_is_refused(
    proposals: FakeProposals, code: int
) -> None:
    req = _request(proposals)
    with pytest.raises(HTTPException) as err:
        await api.talk_grant(api.GrantIn(proposal_id=PROP, minutes=None), req, OWNER)
    assert err.value.status_code == code
    assert await _holders(req) == []


async def test_a_grant_for_an_unknown_card_is_404() -> None:
    for pid in ("not-a-uuid", "22222222-2222-2222-2222-222222222222"):
        with pytest.raises(HTTPException) as err:
            await api.talk_grant(api.GrantIn(proposal_id=pid, minutes=15), _request(), OWNER)
        assert err.value.status_code == 404


def test_only_the_cards_choices_are_accepted() -> None:
    with pytest.raises(ValidationError):
        api.GrantIn(proposal_id=PROP, minutes=5)  # type: ignore[arg-type]


async def test_the_owner_says_and_listens_without_a_grant() -> None:
    req = _request()
    said = await api.owner_say(CAM_ID, api.SayIn(text="  Hello   there "), req, OWNER)
    assert said.seconds == 1.23
    heard = await api.owner_listen(CAM_ID, api.ListenIn(seconds=3), req, OWNER)
    assert heard.seconds == 3 and heard.tagged is False and heard.transcript is None


async def test_debug_says_and_listens_only_on_a_lent_camera() -> None:
    req = _request()
    with pytest.raises(HTTPException) as err:
        await api.debug_say(CAM_ID, api.SayIn(text="hi"), req, OWNER, CTX)
    assert err.value.status_code == 403
    with pytest.raises(HTTPException) as err:
        await api.debug_listen(CAM_ID, api.ListenIn(), req, OWNER, CTX)
    assert err.value.status_code == 403
    state = req.app.state
    await state.camera_talk_grants.grant(state.settings_store, CTX, CAM_ID, "chat-1", 15)
    assert (await api.debug_say(CAM_ID, api.SayIn(text="hi"), req, OWNER, CTX)).seconds == 1.23
    assert (await api.debug_listen(CAM_ID, api.ListenIn(), req, OWNER, CTX)).seconds == 8


async def test_failures_are_502_and_unknown_cameras_404() -> None:
    req = _request(audio=FakeAudio(fail=True))
    with pytest.raises(HTTPException) as err:
        await api.owner_say(CAM_ID, api.SayIn(text="hi"), req, OWNER)
    assert err.value.status_code == 502
    with pytest.raises(HTTPException) as err:
        await api.owner_listen(CAM_ID, api.ListenIn(), req, OWNER)
    assert err.value.status_code == 502
    with pytest.raises(HTTPException) as err:
        await api.owner_say("nope", api.SayIn(text="hi"), _request(), OWNER)
    assert err.value.status_code == 404


async def test_no_camera_audio_service_is_503() -> None:
    req = _request()
    req.app.state.camera_audio = None
    with pytest.raises(HTTPException) as err:
        await api.owner_listen(CAM_ID, api.ListenIn(), req, OWNER)
    assert err.value.status_code == 503


@pytest.fixture
def clip_app(tmp_path: Path) -> Iterator[tuple[Any, TestClient, str]]:
    app = create_app(
        Settings(
            secure_cookies=False,
            database_url="postgresql+asyncpg://nobody@localhost:1/none",
            camaudio_secrets_dir=str(tmp_path),
            camaudio_url="http://camaudio:1984",
        )
    )
    with TestClient(app) as c:
        token = FsInternalSecrets(tmp_path).read(CAMAUDIO)
        assert token
        yield app, c, token.decode()


def test_the_clip_route_serves_a_parked_clip_to_camaudio_only(
    clip_app: tuple[Any, TestClient, str],
) -> None:
    app, c, token = clip_app
    audio: CameraAudio = app.state.camera_audio
    clip = audio.shelf.put(b"RIFFclip")
    url = f"/internal/camaudio/clip/{clip}.wav"
    bare = c.get(url)
    # ffmpeg only sends the URL's credentials after a challenge asking for Basic.
    assert bare.status_code == 401
    assert bare.headers["www-authenticate"] == 'Basic realm="camaudio"'
    assert c.get(url, auth=("jbrain", "wrong")).status_code == 401
    assert c.get(url, auth=("someone", token)).status_code == 401
    assert c.get(url, headers={"Authorization": "Basic !!!"}).status_code == 401
    ok = c.get(url, auth=("jbrain", token))
    assert ok.status_code == 200 and ok.content == b"RIFFclip"
    assert ok.headers["content-type"] == "audio/wav"
    assert c.get("/internal/camaudio/clip/nope.wav", auth=("jbrain", token)).status_code == 404
    audio.shelf.drop(clip)
    assert c.get(url, auth=("jbrain", token)).status_code == 404


def test_the_clip_url_camera_audio_builds_carries_the_token(
    clip_app: tuple[Any, TestClient, str],
) -> None:
    app, _, token = clip_app
    url = app.state.camera_audio._clip_url("abc")  # noqa: SLF001
    assert url == f"http://jbrain:{token}@api:8000/internal/camaudio/clip/abc.wav"
