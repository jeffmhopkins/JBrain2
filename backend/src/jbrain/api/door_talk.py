"""The owner's side of a conversation at the door (docs/plans/DOOR_TALK_PLAN.md §6-§8).

- `router` (owner): start one on a camera, jerv answering or the owner talking themselves;
  read it as it goes and afterwards (its lines, its summary, its audio); take it over, hand
  it back, say something through the speaker (typed, or a recorded WAV clip), and end it.
- `debug_router` (a debug token): start, read and end one, so a session can try the real
  door with no terminal (CLAUDE.md #10), on a camera the owner has lent to a chat right now
  (`camera_audio._lent`), like the debug say and listen.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from jbrain.api.camera_audio import DebugOwner, _camera, _lent
from jbrain.api.deps import DebugDep, OwnerDep, owner_only
from jbrain.api.notes import ctx_for
from jbrain.audio.tts import SpeechUnavailable
from jbrain.cameras.audio import MAX_CLIP_BYTES, CameraAudioError
from jbrain.db.session import SessionContext
from jbrain.doortalk.engine import DoorTalkBusy, DoorTalks, Live
from jbrain.doortalk.persona import MAX_SAY_CHARS
from jbrain.doortalk.store import DoorTalk, DoorTalkRepo

router = APIRouter(prefix="/cameras", dependencies=[Depends(owner_only)])
debug_router = APIRouter(prefix="/debug/door-talk")


class StartIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # "jerv": the door agent answers. "owner": the owner talks themselves (Talk myself).
    mode: Literal["jerv", "owner"] = "jerv"
    # The motion event the alert came from, when it did.
    event_id: str | None = Field(default=None, max_length=64)


class SayIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=MAX_SAY_CHARS)


class LineOut(BaseModel):
    who: str
    text: str


class TalkOut(BaseModel):
    id: str
    camera_id: str
    camera_name: str
    event_id: str | None
    started_by: str
    live: bool
    taken_over: bool
    end_reason: str
    summary: str
    lines: list[LineOut]
    audio_s: float | None
    created_at: str
    ended_at: str | None


class TalksOut(BaseModel):
    talks: list[TalkOut]


class SaidOut(BaseModel):
    seconds: float


def _service(request: Request) -> DoorTalks:
    talks = getattr(request.app.state, "door_talks", None)
    if talks is None:
        raise HTTPException(503, "this box has no camera audio service")
    return talks


def _repo(request: Request) -> DoorTalkRepo:
    return request.app.state.door_talk_repo


def _out(talk: DoorTalk, live: Live | None) -> TalkOut:
    lines = (
        [LineOut(who=x.who, text=x.text) for x in live.lines]
        if live is not None
        else [LineOut(who=str(x.get("who", "")), text=str(x.get("text", ""))) for x in talk.lines]
    )
    return TalkOut(
        id=talk.id,
        camera_id=talk.camera_id,
        camera_name=talk.camera_name,
        event_id=talk.event_id,
        started_by=talk.started_by,
        live=live is not None,
        taken_over=live.taken_over if live is not None else talk.taken_over,
        end_reason=talk.end_reason,
        summary=talk.summary,
        lines=lines,
        audio_s=talk.audio_s,
        created_at=talk.created_at.isoformat(),
        ended_at=talk.ended_at.isoformat() if talk.ended_at else None,
    )


def _id(raw: str) -> str:
    try:
        return str(uuid.UUID(raw))
    except ValueError:
        raise HTTPException(404, "no such conversation") from None


async def _start(request: Request, ctx: SessionContext, camera_id: str, body: StartIn) -> TalkOut:
    service = _service(request)
    camera = await _camera(request, ctx, camera_id)
    event = body.event_id
    if event is not None:
        try:
            event = str(uuid.UUID(event))
        except ValueError:
            raise HTTPException(422, "event_id is not an event id") from None
        events = getattr(request.app.state, "camera_motion_events", None)
        row = await events.get(ctx, event) if events is not None else None
        if row is None or row.camera_id != camera.id:
            raise HTTPException(404, "no such motion event on this camera")
    try:
        live = await service.start(
            ctx,
            camera,
            started_by="owner",
            event_id=event,
            owner_first=body.mode == "owner",
        )
    except DoorTalkBusy:
        raise HTTPException(409, f"{camera.name} is already in a conversation") from None
    except CameraAudioError as exc:
        raise HTTPException(503, str(exc)) from exc
    return _out(live.talk, live)


async def _get(request: Request, ctx: SessionContext, talk_id: str) -> TalkOut:
    talk_id = _id(talk_id)
    talks = getattr(request.app.state, "door_talks", None)
    live = talks.live(talk_id) if talks is not None else None
    talk = live.talk if live is not None else await _repo(request).get(ctx, talk_id)
    if talk is None:
        raise HTTPException(404, "no such conversation")
    return _out(talk, live)


def _live_only(request: Request, talk_id: str) -> str:
    talk_id = _id(talk_id)
    if _service(request).live(talk_id) is None:
        raise HTTPException(409, "that conversation has ended")
    return talk_id


@router.post("/{camera_id}/door")
async def start_talk(
    camera_id: str, body: StartIn, request: Request, principal: OwnerDep
) -> TalkOut:
    return await _start(request, ctx_for(principal), camera_id, body)


class DoorOut(BaseModel):
    # The door agent will answer an alert unless the owner chooses first (A3b).
    waiting: bool
    # Seconds until it does, for the countdown; null with nothing waiting.
    answers_in_s: float | None
    talk_id: str | None


@router.get("/{camera_id}/door")
async def door_state(camera_id: str, request: Request, principal: OwnerDep) -> DoorOut:
    """What the takeover screen opens on: a conversation running, or an answer waiting."""
    camera = await _camera(request, ctx_for(principal), camera_id)
    talks = getattr(request.app.state, "door_talks", None)
    if talks is None:
        return DoorOut(waiting=False, answers_in_s=None, talk_id=None)
    live = talks.live_on(camera.id)
    due = talks.answers_in(camera.id)
    return DoorOut(
        waiting=due is not None,
        answers_in_s=round(due, 1) if due is not None else None,
        talk_id=live.talk.id if live else None,
    )


@router.post("/{camera_id}/door/hold", status_code=204)
async def hold_answer(camera_id: str, request: Request, principal: OwnerDep) -> None:
    """*Leave it*: the waiting answer is not given."""
    camera = await _camera(request, ctx_for(principal), camera_id)
    _service(request).hold(camera.id)


@router.get("/door-talks")
async def list_talks(
    request: Request,
    principal: OwnerDep,
    camera_id: Annotated[str | None, Query(max_length=64)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> TalksOut:
    talks: Any = getattr(request.app.state, "door_talks", None)
    rows = await _repo(request).recent(ctx_for(principal), camera_id=camera_id, limit=limit)
    return TalksOut(talks=[_out(t, talks.live(t.id) if talks is not None else None) for t in rows])


@router.get("/door-talks/{talk_id}")
async def get_talk(talk_id: str, request: Request, principal: OwnerDep) -> TalkOut:
    return await _get(request, ctx_for(principal), talk_id)


@router.get("/door-talks/{talk_id}/audio.wav")
async def talk_audio(talk_id: str, request: Request, principal: OwnerDep) -> Response:
    talk = await _repo(request).get(ctx_for(principal), _id(talk_id))
    if talk is None or not talk.audio_sha256:
        raise HTTPException(404, "no recording")
    data = await request.app.state.blob_store.get(talk.audio_sha256)
    return Response(content=data, media_type="audio/wav", headers={"Cache-Control": "private"})


@router.post("/door-talks/{talk_id}/take-over", status_code=204)
async def take_over(talk_id: str, request: Request, principal: OwnerDep) -> None:
    _service(request).take_over(_live_only(request, talk_id))


@router.post("/door-talks/{talk_id}/hand-back", status_code=204)
async def hand_back(talk_id: str, request: Request, principal: OwnerDep) -> None:
    _service(request).hand_back(_live_only(request, talk_id))


@router.post("/door-talks/{talk_id}/end", status_code=204)
async def end_talk(talk_id: str, request: Request, principal: OwnerDep) -> None:
    _service(request).end(_live_only(request, talk_id))


@router.post("/door-talks/{talk_id}/say")
async def owner_say(talk_id: str, body: SayIn, request: Request, principal: OwnerDep) -> SaidOut:
    talk_id = _live_only(request, talk_id)
    try:
        seconds = await _service(request).owner_says(talk_id, text=" ".join(body.text.split()))
    except (SpeechUnavailable, CameraAudioError) as exc:
        raise HTTPException(502, str(exc)) from exc
    return SaidOut(seconds=round(seconds, 2))


async def _capped_body(request: Request) -> bytes:
    """The body, read no further than one byte past the cap (a chunked upload declares no
    length)."""
    out = bytearray()
    async for chunk in request.stream():
        out += chunk
        if len(out) > MAX_CLIP_BYTES:
            break
    return bytes(out)


@router.post("/door-talks/{talk_id}/clip")
async def owner_clip(talk_id: str, request: Request, principal: OwnerDep) -> SaidOut:
    """The owner's own voice, held-to-talk in the PWA, as a WAV body."""
    talk_id = _live_only(request, talk_id)
    # Refused on its declared length before the body is read, then held to it.
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > MAX_CLIP_BYTES:
        raise HTTPException(413, "that clip is too long")
    wav = await _capped_body(request)
    if not wav or len(wav) > MAX_CLIP_BYTES:
        raise HTTPException(413, "that clip is empty or too long")
    try:
        seconds = await _service(request).owner_says(talk_id, wav=wav)
    except CameraAudioError as exc:
        raise HTTPException(502, str(exc)) from exc
    return SaidOut(seconds=round(seconds, 2))


@debug_router.post("/{camera_id}/start")
async def debug_start(
    camera_id: str, body: StartIn, request: Request, _d: DebugDep, owner: DebugOwner
) -> TalkOut:
    await _lent(request, owner, camera_id)
    return await _start(request, owner, camera_id, body)


@debug_router.get("/talks/{talk_id}")
async def debug_get(talk_id: str, request: Request, _d: DebugDep, owner: DebugOwner) -> TalkOut:
    talk = await _get(request, owner, talk_id)
    await _lent(request, owner, talk.camera_id)
    return talk


@debug_router.post("/talks/{talk_id}/end", status_code=204)
async def debug_end(talk_id: str, request: Request, _d: DebugDep, owner: DebugOwner) -> None:
    talk_id = _live_only(request, talk_id)
    live = _service(request).live(talk_id)
    if live is not None:
        await _lent(request, owner, live.camera.id)
    _service(request).end(talk_id)
