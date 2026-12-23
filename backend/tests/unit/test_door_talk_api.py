"""The owner's and the debug token's routes for a conversation at the door (api/door_talk.py,
DOOR_TALK_PLAN.md §6-§8), called directly over a stand-in app state with the real engine on a
fake camera: start one either way, one per camera, read it live and from the record, take it
over, speak typed or as a clip, hand it back, end it, fetch its recording; the debug token
only on a camera the owner has lent to a chat; and no camera audio service is a 503."""

import asyncio
import json
import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from jbrain.api import door_talk as api
from jbrain.audio.pcm import wav_bytes
from jbrain.auth.repo import PrincipalInfo
from jbrain.cameras.audio import MAX_CLIP_BYTES
from jbrain.cameras.talk_grants import TalkGrants
from jbrain.db.session import SessionContext
from jbrain.doortalk.engine import DoorTalks
from jbrain.settings_store import CAMERAS_KEY
from tests.unit.fakes import FakeSettingsStore
from tests.unit.test_door_talk import FakeAudio, FakeBlobs, FakeRepo, FakeRouter, FakeStt

OWNER = PrincipalInfo(id="owner", kind="owner", label="owner")
CTX = SessionContext(principal_id="owner", principal_kind="owner")
CAM_ID = "a1b2c3d4e5f6"
TURN = b"\x01\x00" * 16000


def _request(turns: list[Any] | None = None, service: bool = True) -> Any:
    store = FakeSettingsStore()
    store.values[CAMERAS_KEY] = [
        {"id": CAM_ID, "name": "Front door", "host": "192.168.1.40", "user": "r", "password": "p"}
    ]
    repo = FakeRepo()
    blobs = FakeBlobs()

    async def speak(words: str) -> bytes:
        return wav_bytes(b"\x02\x00" * 1600)

    audio = FakeAudio(turns if turns is not None else ["hold"])
    talks = DoorTalks(
        audio=audio,  # type: ignore[arg-type]
        repo=repo,  # type: ignore[arg-type]
        router=FakeRouter(replies=[json.dumps({"say": "ok", "end": False, "tell_owner": ""})]),
        speak=speak,
        stt=FakeStt(["hello"]),  # type: ignore[arg-type]
        blobs=blobs,  # type: ignore[arg-type]
    )
    state = SimpleNamespace(
        settings_store=store,
        camera_talk_grants=TalkGrants(),
        door_talks=talks if service else None,
        door_talk_repo=repo,
        blob_store=SimpleNamespace(get=_blob_get),
        camera_motion_events=FakeEvents(),
        audio=audio,
    )
    req = SimpleNamespace(app=SimpleNamespace(state=state), body_data=b"", headers={})

    async def stream() -> Any:
        yield req.body_data

    req.stream = stream
    return req


EVENT = "33333333-3333-3333-3333-333333333333"
OTHER_EVENT = "44444444-4444-4444-4444-444444444444"


class FakeEvents:
    async def get(self, ctx: SessionContext, event_id: str) -> Any:
        cams = {EVENT: CAM_ID, OTHER_EVENT: "ffffffffffff"}
        return SimpleNamespace(camera_id=cams[event_id]) if event_id in cams else None


async def _blob_get(sha: str) -> bytes:
    return b"RIFF" + sha.encode()


async def _wait_listening(req: Any) -> None:
    await asyncio.wait_for(req.app.state.audio.listening.wait(), 5)


async def test_the_owner_starts_reads_takes_over_speaks_and_ends_one() -> None:
    req = _request()
    talk = await api.start_talk(CAM_ID, api.StartIn(mode="jerv"), req, OWNER)
    assert talk.live and not talk.taken_over and talk.started_by == "owner"
    with pytest.raises(HTTPException) as err:
        await api.start_talk(CAM_ID, api.StartIn(), req, OWNER)
    assert err.value.status_code == 409
    await _wait_listening(req)

    got = await api.get_talk(talk.id, req, OWNER)
    assert got.live and [x.who for x in got.lines] == ["jerv"]

    await api.take_over(talk.id, req, OWNER)
    said = await api.owner_say(talk.id, api.SayIn(text="  One   moment "), req, OWNER)
    assert said.seconds == 1.0
    req.body_data = wav_bytes(b"\x03\x00" * 1600)
    assert (await api.owner_clip(talk.id, req, OWNER)).seconds == 1.0
    got = await api.get_talk(talk.id, req, OWNER)
    assert got.taken_over and [x.text for x in got.lines][1:] == ["One moment", "(spoke)"]
    await api.hand_back(talk.id, req, OWNER)
    assert not (await api.get_talk(talk.id, req, OWNER)).taken_over

    await api.end_talk(talk.id, req, OWNER)
    live = req.app.state.door_talks
    for _ in range(50):
        if live.live(talk.id) is None:
            break
        await asyncio.sleep(0.01)
    done = await api.get_talk(talk.id, req, OWNER)
    assert not done.live and done.end_reason == "ended"
    listed = await api.list_talks(req, OWNER, camera_id=None, limit=20)
    assert [t.id for t in listed.talks] == [talk.id]

    # Ended: the live routes refuse, and its recording is served.
    for call in (api.take_over, api.hand_back, api.end_talk):
        with pytest.raises(HTTPException) as err:
            await call(talk.id, req, OWNER)
        assert err.value.status_code == 409
    with pytest.raises(HTTPException) as err:
        await api.owner_say(talk.id, api.SayIn(text="hi"), req, OWNER)
    assert err.value.status_code == 409
    wav = await api.talk_audio(talk.id, req, OWNER)
    assert wav.media_type == "audio/wav" and wav.body == b"RIFF" + b"a" * 64


async def test_talk_myself_starts_with_the_owner_on_the_speaker() -> None:
    req = _request()
    talk = await api.start_talk(CAM_ID, api.StartIn(mode="owner"), req, OWNER)
    assert talk.taken_over
    await req.app.state.door_talks.close()


async def test_a_clip_that_is_empty_or_too_big_is_refused() -> None:
    req = _request()
    talk = await api.start_talk(CAM_ID, api.StartIn(), req, OWNER)
    for data in (b"", b"x" * (MAX_CLIP_BYTES + 1)):
        req.body_data = data
        req.headers = {}
        with pytest.raises(HTTPException) as err:
            await api.owner_clip(talk.id, req, OWNER)
        assert err.value.status_code == 413
    # A declared length past the cap is refused before the body is read.
    req.body_data, req.headers = b"never read", {"content-length": str(MAX_CLIP_BYTES + 1)}
    with pytest.raises(HTTPException) as err:
        await api.owner_clip(talk.id, req, OWNER)
    assert err.value.status_code == 413
    await req.app.state.door_talks.close()


async def test_unknown_ids_cameras_and_recordings_are_404() -> None:
    req = _request()
    for bad in ("not-a-uuid", "22222222-2222-2222-2222-222222222222"):
        with pytest.raises(HTTPException) as err:
            await api.get_talk(bad, req, OWNER)
        assert err.value.status_code == 404
        with pytest.raises(HTTPException) as err:
            await api.talk_audio(bad, req, OWNER)
        assert err.value.status_code == 404
    with pytest.raises(HTTPException) as err:
        await api.start_talk("nope", api.StartIn(), req, OWNER)
    assert err.value.status_code == 404
    for event, code in (("junk", 422), (OTHER_EVENT, 404), (str(uuid.uuid4()), 404)):
        with pytest.raises(HTTPException) as err:
            await api.start_talk(CAM_ID, api.StartIn(event_id=event), req, OWNER)
        assert err.value.status_code == code, event
    talk = await api.start_talk(CAM_ID, api.StartIn(event_id=EVENT), req, OWNER)
    assert talk.event_id == EVENT
    await req.app.state.door_talks.close()


def test_only_the_two_modes_and_short_sayings_are_accepted() -> None:
    with pytest.raises(ValidationError):
        api.StartIn(mode="robot")  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        api.SayIn(text="x" * 301)


async def test_no_camera_audio_service_is_503() -> None:
    req = _request(service=False)
    with pytest.raises(HTTPException) as err:
        await api.start_talk(CAM_ID, api.StartIn(), req, OWNER)
    assert err.value.status_code == 503
    assert (await api.list_talks(req, OWNER, camera_id=None, limit=5)).talks == []


async def test_debug_reaches_only_a_lent_camera() -> None:
    req = _request()
    with pytest.raises(HTTPException) as err:
        await api.debug_start(CAM_ID, api.StartIn(), req, OWNER, CTX)
    assert err.value.status_code == 403
    # One the owner started on a camera not lent: the debug token neither reads nor ends it.
    owners = await api.start_talk(CAM_ID, api.StartIn(), req, OWNER)
    with pytest.raises(HTTPException) as err:
        await api.debug_get(owners.id, req, OWNER, CTX)
    assert err.value.status_code == 403
    with pytest.raises(HTTPException) as err:
        await api.debug_end(owners.id, req, OWNER, CTX)
    assert err.value.status_code == 403
    await req.app.state.door_talks.close()
    req = _request()
    state = req.app.state
    await state.camera_talk_grants.grant(state.settings_store, CTX, CAM_ID, "chat-1", 15)
    talk = await api.debug_start(CAM_ID, api.StartIn(), req, OWNER, CTX)
    assert (await api.debug_get(talk.id, req, OWNER, CTX)).live
    await api.debug_end(talk.id, req, OWNER, CTX)
    await req.app.state.door_talks.close()


async def test_the_door_says_what_is_waiting_and_the_owner_can_leave_it() -> None:
    req = _request()
    talks = req.app.state.door_talks
    gate = asyncio.Event()

    async def wait(_s: float) -> None:
        await gate.wait()

    talks._wait = wait
    state = await api.door_state(CAM_ID, req, OWNER)
    assert (state.waiting, state.answers_in_s, state.talk_id) == (False, None, None)
    camera = await api._camera(req, CTX, CAM_ID)
    assert talks.answer_later(CTX, camera, event_id=EVENT, started_by="motion", wait_s=20)
    state = await api.door_state(CAM_ID, req, OWNER)
    assert state.waiting and state.answers_in_s is not None and 0 < state.answers_in_s <= 20
    await api.hold_answer(CAM_ID, req, OWNER)
    assert not (await api.door_state(CAM_ID, req, OWNER)).waiting
    talk = await api.start_talk(CAM_ID, api.StartIn(), req, OWNER)
    assert (await api.door_state(CAM_ID, req, OWNER)).talk_id == talk.id
    await talks.close()
    with pytest.raises(HTTPException) as err:
        await api.door_state("nope", req, OWNER)
    assert err.value.status_code == 404
