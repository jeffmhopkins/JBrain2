"""Hearing and speaking through the cameras from the PWA and the debug console, and the owner's
answer to a chat's camera card (docs/plans/DOOR_TALK_PLAN.md §4).

- `router` (owner): which chat holds each camera's microphone and speaker, the card's time
  choice, letting go of a camera early, and the owner's own saying and listening (the owner
  needs no grant: the grant is how the owner lends a camera to a chat), and each chat's
  per-camera switches for its Settings tab (A1b).
- `debug_router` (a debug token): the same saying and listening, so a session can test the
  real camera's audio from the console with no terminal (CLAUDE.md #10), but only on a camera
  the owner has lent to a chat right now: a token handed to a coding session must not be a
  standing way into the house's microphones.
- `internal_router`: the clip URL the `camaudio` sidecar's ffmpeg fetches a saying from,
  behind `camaudio.token` as Basic auth (the only credential an http:// URL can carry), and
  named by a 256-bit token alive only while the clip plays.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any, Literal

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.agent.cameraaudiotools import (
    CAMERA_TALK_OP,
    CAMERA_TALK_PROPOSAL_KIND,
    MAX_LISTEN_S,
    MAX_SAY_CHARS,
    MIN_LISTEN_S,
)
from jbrain.api import panel_agent
from jbrain.api.deps import DebugDep, OwnerDep, owner_only
from jbrain.api.internal_auth import require_camaudio
from jbrain.api.notes import ctx_for
from jbrain.audio.hearing import Heard, hear
from jbrain.audio.tts import SpeechUnavailable, speak_wav
from jbrain.auth.owner import owner_principal_id
from jbrain.cameras.audio import CameraAudio, CameraAudioError
from jbrain.cameras.chat_switches import ChatCameras
from jbrain.cameras.config import CameraConfig, load_cameras
from jbrain.cameras.talk_grants import GRANT_MINUTES, TalkGrants
from jbrain.db.session import SessionContext

router = APIRouter(prefix="/cameras", dependencies=[Depends(owner_only)])
log = structlog.get_logger()
debug_router = APIRouter(prefix="/debug/camera-audio")
internal_router = APIRouter(prefix="/camaudio", dependencies=[Depends(require_camaudio)])


class SayIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=MAX_SAY_CHARS)


class SaidOut(BaseModel):
    seconds: float


class ListenIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    seconds: float = Field(default=8.0, ge=MIN_LISTEN_S, le=MAX_LISTEN_S)


class TagOut(BaseModel):
    label: str
    score: float


class HeardOut(BaseModel):
    seconds: float
    level_dbfs: float
    peak_dbfs: float
    tagged: bool
    tags: list[TagOut]
    speech: bool
    transcript: str | None
    stt_failed: bool

    @classmethod
    def of(cls, h: Heard) -> HeardOut:
        return cls(
            seconds=round(h.seconds, 2),
            level_dbfs=round(h.level_dbfs, 1),
            peak_dbfs=round(h.peak_dbfs, 1),
            tagged=h.tagged,
            tags=[TagOut(label=t.label, score=t.score) for t in h.tags],
            speech=h.speech,
            transcript=h.transcript,
            stt_failed=h.stt_failed,
        )


class GrantIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # The camera card the owner answered. The camera and the chat are the card's own, read
    # from the stored proposal, never named by the caller.
    proposal_id: str = Field(min_length=1, max_length=64)
    # 15, 60 or 240; null is "This chat".
    minutes: Literal[15, 60, 240] | None


class HolderOut(BaseModel):
    camera_id: str
    chat_id: str
    until: float


class HoldersOut(BaseModel):
    holders: list[HolderOut]


class ChatCameraOut(BaseModel):
    id: str
    name: str
    # Stills and moves without asking in this chat; `until` is a task run's window (null:
    # until the owner switches it off).
    on: bool
    until: float | None
    # This chat holds the camera's microphone and speaker until then; null when it doesn't.
    talk_until: float | None
    # Another chat holds them now.
    talk_elsewhere: bool


class ChatCamerasOut(BaseModel):
    cameras: list[ChatCameraOut]
    # Whether this box can hear and speak through a camera at all (the camaudio sidecar).
    audio: bool


class SwitchIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    on: bool


def _audio(request: Request) -> CameraAudio:
    audio = getattr(request.app.state, "camera_audio", None)
    if audio is None:
        raise HTTPException(503, "this box has no camera audio service")
    return audio


def _grants(request: Request) -> TalkGrants:
    return request.app.state.camera_talk_grants


async def _camera(request: Request, ctx: SessionContext, camera_id: str) -> CameraConfig:
    for camera in await load_cameras(request.app.state.settings_store, ctx):
        if camera.id == camera_id:
            return camera
    raise HTTPException(404, "no such camera")


async def _say(request: Request, ctx: SessionContext, camera_id: str, text: str) -> SaidOut:
    camera = await _camera(request, ctx, camera_id)
    store = request.app.state.settings_store
    voice = await panel_agent.owner_voice(store, ctx)
    words = " ".join(text.split())
    try:
        wav = await speak_wav(
            request.app.state.settings.brain_tts_url, panel_agent.tts_params(voice, words)
        )
        said = await _audio(request).say(camera, wav)
    except (SpeechUnavailable, CameraAudioError) as exc:
        raise HTTPException(502, f"{camera.name}: {exc}") from exc
    return SaidOut(seconds=round(said.seconds, 2))


async def _listen(
    request: Request, ctx: SessionContext, camera_id: str, seconds: float
) -> HeardOut:
    camera = await _camera(request, ctx, camera_id)
    try:
        pcm = await _audio(request).listen(camera, seconds)
    except CameraAudioError as exc:
        raise HTTPException(502, f"{camera.name}: {exc}") from exc
    state = request.app.state
    heard = await hear(
        pcm, tagger=getattr(state, "sound_tagger", None), stt=getattr(state, "camera_stt", None)
    )
    return HeardOut.of(heard)


@router.get("/talk")
async def talk_holders(request: Request, principal: OwnerDep) -> HoldersOut:
    grants = await _grants(request).all(request.app.state.settings_store, ctx_for(principal))
    return HoldersOut(
        holders=[
            HolderOut(camera_id=g.camera_id, chat_id=g.chat_id, until=g.until)
            for g in grants.values()
        ]
    )


@router.post("/talk/grant", status_code=204)
async def talk_grant(body: GrantIn, request: Request, principal: OwnerDep) -> None:
    """A camera card's time choice. Owner-only, so the model can stage a card, never answer
    one; it lands before the card's enact, which then finds the chat already holding it."""
    if body.minutes is not None and body.minutes not in GRANT_MINUTES:
        raise HTTPException(422, "minutes must be 15, 60, 240 or null")
    ctx = ctx_for(principal)
    try:
        uuid.UUID(body.proposal_id)
        proposal, nodes = await request.app.state.agent_proposals.load(ctx, body.proposal_id)
    except ValueError:
        raise HTTPException(404, "no such approval card") from None
    cams = {str(n.preview.get("camera_id") or "") for n in nodes if n.op == CAMERA_TALK_OP}
    if (
        proposal.kind != CAMERA_TALK_PROPOSAL_KIND
        or not proposal.session_id
        or len(cams) != 1
        or "" in cams
    ):
        raise HTTPException(404, "not a camera card from a chat")
    if proposal.status != "staged":
        raise HTTPException(409, "that card is already settled")
    await _grants(request).grant(
        request.app.state.settings_store, ctx, cams.pop(), proposal.session_id, body.minutes
    )


@router.post("/{camera_id}/talk/release", status_code=204)
async def talk_release(camera_id: str, request: Request, principal: OwnerDep) -> None:
    await _grants(request).release(request.app.state.settings_store, ctx_for(principal), camera_id)


def _chat_id(raw: str) -> str:
    try:
        return str(uuid.UUID(raw))
    except ValueError:
        raise HTTPException(404, "no such chat") from None


@router.get("/chat/{chat_id}")
async def chat_cameras(chat_id: str, request: Request, principal: OwnerDep) -> ChatCamerasOut:
    """A chat's Settings tab: each camera's switch in this chat, and who holds its audio."""
    chat = _chat_id(chat_id)
    ctx = ctx_for(principal)
    store = request.app.state.settings_store
    switches: ChatCameras = request.app.state.camera_chat_switches
    on = await switches.windows(store, ctx, chat)
    holders = await _grants(request).all(store, ctx)
    out = []
    for camera in await load_cameras(store, ctx):
        held = holders.get(camera.id)
        out.append(
            ChatCameraOut(
                id=camera.id,
                name=camera.name,
                on=camera.id in on,
                until=on.get(camera.id),
                talk_until=held.until if held and held.chat_id == chat else None,
                talk_elsewhere=held is not None and held.chat_id != chat,
            )
        )
    audio = getattr(request.app.state, "camera_audio", None) is not None
    return ChatCamerasOut(cameras=out, audio=audio)


@router.put("/chat/{chat_id}/{camera_id}", status_code=204)
async def switch_chat_camera(
    chat_id: str, camera_id: str, body: SwitchIn, request: Request, principal: OwnerDep
) -> None:
    """Switch a camera on or off in one chat. Off also takes back its microphone and speaker
    if this chat holds them: a camera switched off in a chat is off for everything."""
    chat = _chat_id(chat_id)
    ctx = ctx_for(principal)
    store = request.app.state.settings_store
    camera = await _camera(request, ctx, camera_id)
    switches: ChatCameras = request.app.state.camera_chat_switches
    await switches.switch(store, ctx, chat, [camera.id], on=body.on)
    if not body.on and await _grants(request).held_by(store, ctx, camera.id, chat):
        await _grants(request).release(store, ctx, camera.id)


@router.post("/{camera_id}/say")
async def owner_say(camera_id: str, body: SayIn, request: Request, principal: OwnerDep) -> SaidOut:
    return await _say(request, ctx_for(principal), camera_id, body.text)


@router.post("/{camera_id}/listen")
async def owner_listen(
    camera_id: str, body: ListenIn, request: Request, principal: OwnerDep
) -> HeardOut:
    return await _listen(request, ctx_for(principal), camera_id, body.seconds)


async def _debug_owner(request: Request) -> SessionContext:
    maker: async_sessionmaker[AsyncSession] = request.app.state.session_maker
    owner_id = await owner_principal_id(maker)
    if owner_id is None:
        raise HTTPException(409, "this box has no owner yet")
    return SessionContext(principal_id=owner_id, principal_kind="owner")


DebugOwner = Annotated[SessionContext, Depends(_debug_owner)]


async def _lent(request: Request, owner: SessionContext, camera_id: str) -> None:
    store = request.app.state.settings_store
    if await _grants(request).holder(store, owner, camera_id) is None:
        raise HTTPException(403, "lend this camera to a chat first (its camera card)")


@debug_router.post("/{camera_id}/say")
async def debug_say(
    camera_id: str, body: SayIn, request: Request, _d: DebugDep, owner: DebugOwner
) -> SaidOut:
    await _lent(request, owner, camera_id)
    log.info("camera_audio.debug_say", camera_id=camera_id)
    return await _say(request, owner, camera_id, body.text)


@debug_router.post("/{camera_id}/listen")
async def debug_listen(
    camera_id: str, body: ListenIn, request: Request, _d: DebugDep, owner: DebugOwner
) -> HeardOut:
    await _lent(request, owner, camera_id)
    log.info("camera_audio.debug_listen", camera_id=camera_id)
    return await _listen(request, owner, camera_id, body.seconds)


@internal_router.get("/clip/{token}.wav")
async def clip(token: str, request: Request) -> Response:
    audio: Any = getattr(request.app.state, "camera_audio", None)
    wav = audio.shelf.get(token) if audio is not None and len(token) <= 64 else None
    if wav is None:
        raise HTTPException(404)
    return Response(content=wav, media_type="audio/wav", headers={"Cache-Control": "no-store"})
