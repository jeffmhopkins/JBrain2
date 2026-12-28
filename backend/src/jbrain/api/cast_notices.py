"""Notices on the house's Chromecast TVs: the TVs, send, Sent, the frame, Take it down.

docs/plans/JPANEL_CAST_PLAN.md (K1), mock docs/mocks/jpanel-cast/. Two routers over one service
(`jbrain.cast.service`):

- `router` — the owner (`OwnerDep`): `GET /cast/tvs`, `POST /cast/send`, `GET /cast/sent`,
  `GET /cast/now` (what each TV is showing, for the floating cast button), `GET /cast/{id}`,
  `GET /cast/{id}/frame`, `POST /cast/{id}/stop` (every TV, or the `tv_ids` given),
  `POST /cast/{id}/volume` (a TV's volume while the notice is on it), `POST /cast/{id}/control`
  (the remote: play, pause, seek, jump, mute), and
  `POST /cast/video` (a rendered video at its own quality, the video card's Cast button),
  `POST /cast/preview` (the frame the TVs would get, nothing cast), `POST /cast/briefing`,
  `GET` and `DELETE /cast/briefing/{job}` (a report read aloud on a TV, `cast.briefing`), and
  `POST /cast/grant` (a cast card's "This chat", agent/casttools.py), and
  `GET /cast/chat/{chat}` with `PUT /cast/chat/{chat}/all` and `PUT /cast/chat/{chat}/tv/{tv}`
  (a chat's Settings: the TVs Jerv casts to there without a card, always).
- `debug_router` — a debug token (`DebugDep`, mounted only with debug access on):
  `POST /debug/cast/send` and `GET /debug/cast/sent`, so a session holding the token can cast
  a real notice and read how each TV took it without a terminal (CLAUDE.md #10).

Refusals are `{"detail": {"reason": …}}`: 422 for a field, 415 for a picture that is not one,
503 when the sidecar is not there.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import uuid
from dataclasses import asdict
from datetime import datetime
from typing import Annotated, Any, Literal, cast

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from jbrain.agent.casttools import CAST_OP, CAST_PROPOSAL_KIND, VIDEO_MAX_BYTES, play_clip
from jbrain.api.deps import DebugDep, OwnerDep
from jbrain.api.notes import ctx_for
from jbrain.cast import clip as K
from jbrain.cast import frame as F
from jbrain.cast.briefing import BriefingCasts, Job
from jbrain.cast.service import (
    KEEP_S,
    TITLE_MAX,
    CastRefused,
    CastService,
    CastView,
    meta_line,
)
from jbrain.db.session import scoped_session
from jbrain.storage import BlobStore

router = APIRouter(prefix="/cast", tags=["cast"])
debug_router = APIRouter(prefix="/debug/cast")

#: A phone photo, base64; the frame is drawn from it, so a bigger one buys nothing.
PICTURE_MAX = 8 * 1024 * 1024
#: Sent reads the whole kept week in one go, folded by day on the phone; a busy week of
#: scheduled casts runs to a few hundred, and each is a row plus a line per TV.
SENT_MAX = 500


def service(request: Request) -> CastService:
    return cast(CastService, request.app.state.cast_notices)


class VideoCastIn(BaseModel):
    video_id: uuid.UUID
    tv_ids: list[str] = Field(min_length=1, max_length=16)


class CastIn(BaseModel):
    tv_ids: list[str] = Field(min_length=1, max_length=16)
    title: str = Field(max_length=480)
    body: str = Field(default="", max_length=2400)
    #: A PNG, JPEG or WebP, base64.
    picture_b64: str | None = None
    #: How long it stays up before the box takes it down (5-300 s).
    seconds: int = Field(default=30, ge=5, le=300)
    #: The whole 16:9 frame, drawn on the phone (the composer's photo with its words placed
    #: over it), base64. With it, `body` and `picture_b64` are not drawn; `title` names it.
    frame_b64: str | None = None


class PreviewIn(BaseModel):
    title: str = Field(max_length=480)
    body: str = Field(default="", max_length=2400)
    picture_b64: str | None = None


class TvOut(BaseModel):
    tv_id: str
    name: str
    outcome: str
    why: str


class CastOut(BaseModel):
    id: str
    sender: str
    title: str
    body: str
    seconds: int
    created_at: datetime
    stopped_at: datetime | None
    tvs: list[TvOut]


class CastList(BaseModel):
    notices: list[CastOut]
    kept_s: int


class NowOut(BaseModel):
    notice_id: str
    tv_id: str
    tv_name: str
    sender: str
    title: str
    started_at: datetime
    until: datetime
    #: "live" for a camera's live picture, else "cast".
    kind: str
    #: "yes", "no" (it ended: `ended_at` says when), "unknown" (the TV can't be read) or
    #: "lost" (the box restarted since: the TV may still show it, but it can't be stopped).
    on_screen: str
    ended_at: datetime | None
    #: "turned off or closed", "something else took over", "replaced by another cast" or
    #: "closed on the TV".
    ended_why: str | None
    #: The TV's own volume, 0-100 (None while it can't be read), and whether only its remote
    #: moves it.
    volume: int | None = None
    volume_fixed: bool = False
    #: The player, for the remote (`cast.service.NowUp`).
    player_state: str | None = None
    position: float | None = None
    duration: float | None = None
    can_pause: bool = False
    can_seek: bool = False
    muted: bool = False
    live: bool = False
    live_start: float | None = None
    live_end: float | None = None
    loop: bool = False
    can_loop: bool = False


class NowList(BaseModel):
    casts: list[NowOut]


class StopIn(BaseModel):
    #: Only these TVs; the notice stays open for the rest. Absent, every TV showing it.
    tv_ids: list[Annotated[str, Field(min_length=1, max_length=64)]] | None = Field(
        default=None, min_length=1, max_length=32
    )


class VolumeIn(BaseModel):
    tv_id: str = Field(min_length=1, max_length=64)
    #: 0-100; absent, the volume is only read.
    level: int | None = Field(default=None, ge=0, le=100, strict=True)


class ControlIn(BaseModel):
    tv_id: str = Field(min_length=1, max_length=64)
    op: Literal["play", "pause", "seek", "jump", "mute", "unmute", "loop", "unloop"]
    #: For seek, where to (seconds from the start); for jump, how far (negative is back).
    seconds: float | None = Field(
        default=None, ge=-86400, le=86400, allow_inf_nan=False, strict=True
    )


def _out(v: CastView) -> CastOut:
    return CastOut(
        id=v.id,
        sender=v.sender,
        title=v.title,
        body=v.body,
        seconds=v.seconds,
        created_at=v.created_at,
        stopped_at=v.stopped_at,
        tvs=[TvOut(tv_id=t.tv_id, name=t.name, outcome=t.outcome, why=t.why) for t in v.tvs],
    )


def _picture(value: str | None, field: str = "picture_b64") -> bytes | None:
    if value is None:
        return None
    if len(value) > PICTURE_MAX * 4 // 3 + 4:
        raise HTTPException(413, detail={"reason": "picture_too_big", "max_bytes": PICTURE_MAX})
    try:
        return base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(
            422, detail={"reason": "bad_field", "field": field, "want": "base64"}
        ) from None


async def _meta(request: Request, sender: str) -> str:
    return await meta_line(request.app.state.settings_store, sender)


async def send(request: Request, body: CastIn, sender: str) -> CastOut:
    try:
        view = await service(request).send(
            sender=sender,
            title=body.title,
            body=body.body,
            picture=_picture(body.picture_b64),
            tv_ids=body.tv_ids,
            seconds=body.seconds,
            meta=await _meta(request, sender),
            frame=_picture(body.frame_b64, "frame_b64"),
        )
    except CastRefused as exc:
        raise HTTPException(exc.status, detail=exc.detail()) from None
    return _out(view)


async def sent(request: Request, limit: int) -> CastList:
    svc = service(request)
    await svc.sweep()
    return CastList(notices=[_out(v) for v in await svc.history(limit)], kept_s=KEEP_S)


# ---- the owner -----------------------------------------------------------------------------


@router.get("/tvs")
async def owner_tvs(request: Request, _o: OwnerDep) -> dict[str, Any]:
    """Every TV the box has found, with its verdict (idle / standby / busy / unknown) and why,
    live from the sidecar."""
    return await service(request).tvs()


@router.post("/send")
async def owner_send(body: CastIn, request: Request, _o: OwnerDep) -> CastOut:
    """Cast a notice to the chosen TVs now. Each TV's gate is checked at the instant of
    casting; the reply says how each took it (`shown`, `woke`, `skipped` with why, `failed`)."""
    return await send(request, body, "owner")


@router.post("/video")
async def owner_cast_video(body: VideoCastIn, request: Request, owner: OwnerDep) -> CastOut:
    """A finished render on the chosen TVs, played to its end at its own quality: the file is
    streamed from where the box keeps it, never read whole (`casttools.play_clip`). 404 for a
    video that isn't the owner's, 409 (`not_ready`) for one still rendering or failed, 422
    (`too_big`) for one over what a TV takes and (`bad_video`) for a file the clip can't be
    made from."""
    state = request.app.state
    async with scoped_session(state.session_maker, ctx_for(owner)) as session:
        row = await state.generated_video_repo.get(session, str(body.video_id))
    if row is None:
        raise HTTPException(404, detail={"reason": "not_found"})
    if row.status != "ready" or not row.blob_sha256:
        raise HTTPException(409, detail={"reason": "not_ready"})
    blobs = cast(BlobStore, state.blob_store)
    path = blobs.path_for(row.blob_sha256)
    if not await blobs.exists(row.blob_sha256):
        raise HTTPException(404, detail={"reason": "not_found"})
    if (await asyncio.to_thread(path.stat)).st_size > VIDEO_MAX_BYTES:
        raise HTTPException(422, detail={"reason": "too_big"})
    try:
        poster = (
            await blobs.get(row.poster_sha256)
            if row.poster_sha256 and await blobs.exists(row.poster_sha256)
            else await K.first_frame(path)
        )
        view = await play_clip(
            service(request),
            sender="owner",
            title=((row.title or "").strip() or "A video")
            .encode()[:TITLE_MAX]
            .decode(errors="ignore"),
            frame=poster,
            sound=None,
            film=path,
            tv_ids=body.tv_ids,
        )
    except K.ClipError:
        raise HTTPException(422, detail={"reason": "bad_video"}) from None
    except CastRefused as exc:
        raise HTTPException(exc.status, detail=exc.detail()) from None
    return _out(view)


@router.get("/sent")
async def owner_sent(
    request: Request, _o: OwnerDep, limit: Annotated[int, Query(ge=1, le=SENT_MAX)] = 30
) -> CastList:
    """What was cast, newest first, each with how every TV took it. Kept a week."""
    return await sent(request, limit)


@router.get("/now")
async def owner_now(request: Request, _o: OwnerDep) -> NowList:
    """Every TV showing one of the box's casts right now, one row per TV: what the floating
    cast button lists and stops."""
    return NowList(casts=[NowOut(**asdict(u)) for u in await service(request).now()])


@router.post("/preview", response_model=None)
async def owner_preview(body: PreviewIn, request: Request, _o: OwnerDep) -> Response:
    """The frame the TVs would be cast, as a PNG; nothing is sent."""
    picture = _picture(body.picture_b64)
    meta = await _meta(request, "owner")
    try:
        png = await asyncio.to_thread(F.render, body.title, body.body, picture, meta=meta)
    except F.FrameError:
        raise HTTPException(415, detail={"reason": "bad_picture"}) from None
    return Response(content=png, media_type="image/png", headers={"Cache-Control": "no-store"})


class BriefingIn(BaseModel):
    tv_id: str = Field(min_length=1, max_length=64)
    #: The report as the chat card has it; only its words are spoken and drawn.
    report_md: str = Field(min_length=1, max_length=200_000)
    title: str = Field(default="", max_length=480)


class BriefingOut(BaseModel):
    id: str
    title: str
    tv_id: str
    #: speaking (`done` of `total` stories read aloud), making, casting, cast or failed.
    state: str
    done: int
    total: int
    titles: list[str]
    #: Each story's start in the clip, in seconds, once it is made.
    chapters: list[float]
    seconds: float
    notice_id: str | None
    why: str


def briefings(request: Request) -> BriefingCasts:
    found = getattr(request.app.state, "briefing_casts", None)
    if found is None:
        raise HTTPException(503, detail={"reason": "unavailable"})
    return cast(BriefingCasts, found)


def _briefing_out(job: Job) -> BriefingOut:
    return BriefingOut(
        id=job.id,
        title=job.title,
        tv_id=job.tv_id,
        state=job.state,
        done=job.done,
        total=job.total,
        titles=job.titles,
        chapters=job.chapters,
        seconds=job.seconds,
        notice_id=job.notice_id,
        why=job.why,
    )


@router.post("/briefing", status_code=202)
async def owner_briefing(body: BriefingIn, request: Request, _o: OwnerDep) -> BriefingOut:
    """Cast a report read aloud, a screen per story, to one TV. The box reads it first, which
    takes minutes for a long briefing, so this answers at once with a job to follow."""
    try:
        job = briefings(request).start(
            report_md=body.report_md, title=body.title, tv_id=body.tv_id, sender="owner"
        )
    except CastRefused as exc:
        raise HTTPException(exc.status, detail=exc.detail()) from None
    return _briefing_out(job)


@router.get("/briefing/{job_id}")
async def owner_briefing_job(job_id: str, request: Request, _o: OwnerDep) -> BriefingOut:
    """Where a briefing cast is: reading aloud, being made, cast (with its notice and each
    story's start, for the phone's Prev and Next), or failed and why."""
    job = briefings(request).get(job_id)
    if job is None:
        raise HTTPException(404, detail={"reason": "no_such_job"})
    return _briefing_out(job)


@router.delete("/briefing/{job_id}")
async def owner_briefing_cancel(job_id: str, request: Request, _o: OwnerDep) -> BriefingOut:
    """Call off a briefing still being made, so it never goes to the TV."""
    job = briefings(request).cancel(job_id)
    if job is None:
        raise HTTPException(404, detail={"reason": "no_such_job"})
    return _briefing_out(job)


class GrantIn(BaseModel):
    #: The cast card the owner answered "This chat" on. The chat and the TV are the card's
    #: own, read from the stored proposal, never named by the caller.
    proposal_id: str = Field(min_length=1, max_length=64)


@router.post("/grant", status_code=204)
async def owner_grant(body: GrantIn, request: Request, principal: OwnerDep) -> None:
    """A cast card's "This chat": Jerv may cast to that card's TV in that chat without asking
    again. Owner-only, so the model can stage a card but never answer one."""
    ctx = ctx_for(principal)
    try:
        uuid.UUID(body.proposal_id)
        proposal, nodes = await request.app.state.agent_proposals.load(ctx, body.proposal_id)
    except ValueError:
        raise HTTPException(404, detail={"reason": "no_such_card"}) from None
    tvs = {str(n.preview.get("tv_id") or "") for n in nodes if n.op == CAST_OP}
    if proposal.kind != CAST_PROPOSAL_KIND or not proposal.session_id or len(tvs) != 1 or "" in tvs:
        raise HTTPException(404, detail={"reason": "not_a_cast_card"})
    # Only from a card still waiting: a settled one is no answer to anything now.
    if proposal.status != "staged":
        raise HTTPException(409, detail={"reason": "settled"})
    await request.app.state.settings_store.grant_cast(ctx, proposal.session_id, tvs.pop())


class ChatTvOut(BaseModel):
    id: str
    name: str
    #: Jerv casts to it in this chat without a card: always, or until `until`.
    on: bool
    #: Switched on in this chat's Settings, with no end.
    always: bool
    #: A card's "This chat" or a task run's window (epoch seconds); null with none.
    until: float | None


class ChatTvsOut(BaseModel):
    #: Every TV, those added later included.
    all: bool
    tvs: list[ChatTvOut]
    #: False when the sidecar couldn't be read: `tvs` is then only those already switched on.
    reachable: bool


class ChatSwitchIn(BaseModel):
    on: bool


def _chat(raw: str) -> str:
    try:
        return str(uuid.UUID(raw))
    except ValueError:
        raise HTTPException(404, detail={"reason": "no_such_chat"}) from None


async def _house_tvs(request: Request) -> list[dict[str, Any]] | None:
    try:
        listed = (await service(request).tvs()).get("tvs")
    except HTTPException:
        return None  # no sidecar, or it is down: the switches already on still show
    return [t for t in listed if isinstance(t, dict) and t.get("id")] if listed else []


@router.get("/chat/{chat_id}")
async def chat_tvs(chat_id: str, request: Request, principal: OwnerDep) -> ChatTvsOut:
    """A chat's Settings tab: which TVs Jerv may cast to here without a card."""
    chat = _chat(chat_id)
    ctx = ctx_for(principal)
    store = request.app.state.settings_store
    every, picked = await store.cast_always(ctx, chat)
    windows = await store.cast_windows(ctx, chat)
    house = await _house_tvs(request)
    names = {str(t["id"]): str(t.get("name") or t["id"]) for t in house or []}
    # A TV the box can't see now but that is switched on here still shows, so it can be
    # switched off.
    for tv_id in [*picked, *windows]:
        names.setdefault(tv_id, tv_id)
    tvs = [
        ChatTvOut(
            id=tv_id,
            name=name,
            on=every or tv_id in picked or tv_id in windows,
            always=every or tv_id in picked,
            until=windows.get(tv_id),
        )
        for tv_id, name in names.items()
    ]
    return ChatTvsOut(all=every, tvs=tvs, reachable=house is not None)


@router.put("/chat/{chat_id}/all", status_code=204)
async def switch_chat_all(
    chat_id: str, body: ChatSwitchIn, request: Request, principal: OwnerDep
) -> None:
    """Every TV, always, in this chat. Off goes back to the TVs picked one by one; a card's
    "This chat" or a task run's window still standing is left as it was."""
    chat = _chat(chat_id)
    store = request.app.state.settings_store
    await store.switch_cast_always(ctx_for(principal), chat, None, on=body.on)


@router.put("/chat/{chat_id}/tv/{tv_id}", status_code=204)
async def switch_chat_tv(
    chat_id: str, tv_id: str, body: ChatSwitchIn, request: Request, principal: OwnerDep
) -> None:
    """One TV, always, in this chat. Off also takes back a card's "This chat" for it."""
    chat = _chat(chat_id)
    ctx = ctx_for(principal)
    store = request.app.state.settings_store
    every, _picked = await store.cast_always(ctx, chat)
    if every and not body.on:
        # It would stay on under All TVs, so a 204 here would say something untrue.
        raise HTTPException(409, detail={"reason": "all_tvs_on"})
    if body.on:
        # Only a TV the box can see: an id the phone made up would be a grant to nothing,
        # or to a set added later under that id.
        house = await _house_tvs(request)
        if house is None:
            raise HTTPException(503, detail={"reason": "tvs_unreachable"})
        if tv_id not in {str(t["id"]) for t in house}:
            raise HTTPException(404, detail={"reason": "no_such_tv"})
    await store.switch_cast_always(ctx, chat, tv_id, on=body.on)


@router.get("/{notice_id}")
async def owner_get(notice_id: str, request: Request, _o: OwnerDep) -> CastOut:
    view = await service(request).get(_uuid(notice_id))
    if view is None:
        raise HTTPException(404, detail={"reason": "no_such_notice"})
    return _out(view)


@router.get("/{notice_id}/frame", response_model=None)
async def owner_frame(notice_id: str, request: Request, _o: OwnerDep) -> Response:
    """The frame the TVs were cast. It never changes, so the phone may keep it."""
    png = await service(request).frame(_uuid(notice_id))
    if png is None:
        raise HTTPException(404, detail={"reason": "no_such_notice"})
    return Response(
        content=png,
        media_type=F.mime_of(png),
        headers={"Cache-Control": "private, max-age=604800, immutable"},
    )


@router.post("/{notice_id}/stop")
async def owner_stop(
    notice_id: str, request: Request, _o: OwnerDep, body: StopIn | None = None
) -> dict[str, Any]:
    """Take it down: quit the notice on every TV still showing it, and only there; or, given
    `tv_ids`, on those TVs alone."""
    tv_ids = body.tv_ids if body is not None else None
    stopped = await service(request).stop(_uuid(notice_id), tv_ids=tv_ids)
    if stopped is None:
        raise HTTPException(404, detail={"reason": "no_such_notice"})
    return {"id": notice_id, "stopped": stopped}


@router.post("/{notice_id}/volume")
async def owner_volume(
    notice_id: str, body: VolumeIn, request: Request, _o: OwnerDep
) -> dict[str, Any]:
    """The volume of a TV this notice is on: read, or set to `level` (0-100). Only while the
    notice is still the one on that screen, never under somebody else's show."""
    out = await service(request).volume(_uuid(notice_id), body.tv_id, body.level)
    if out is None:
        raise HTTPException(404, detail={"reason": "no_such_notice"})
    return {"id": notice_id, "tv_id": body.tv_id, **asdict(out)}


@router.post("/{notice_id}/control")
async def owner_control(
    notice_id: str, body: ControlIn, request: Request, _o: OwnerDep
) -> dict[str, Any]:
    """The remote: play, pause, seek, jump, mute or unmute the player of a TV this notice is
    on, or loop / unloop its YouTube video, only while the notice is still the one on that
    screen."""
    seconds = body.seconds
    if body.op in ("seek", "jump") and seconds is None:
        raise HTTPException(422, detail={"reason": "bad_field", "field": "seconds"})
    if body.op == "seek" and seconds is not None and seconds < 0:
        raise HTTPException(422, detail={"reason": "bad_field", "field": "seconds"})
    out = await service(request).control(_uuid(notice_id), body.tv_id, body.op, body.seconds)
    if out is None:
        raise HTTPException(404, detail={"reason": "no_such_notice"})
    return {"id": notice_id, "tv_id": body.tv_id, **asdict(out)}


def _uuid(value: str) -> str:
    try:
        return str(uuid.UUID(value))
    except ValueError:
        raise HTTPException(404, detail={"reason": "no_such_notice"}) from None


# ---- a debug token ---------------------------------------------------------------------------


@debug_router.post("/send")
async def debug_send(body: CastIn, request: Request, _p: DebugDep) -> CastOut:
    """Cast a real notice as `debug` ("jbrain test" on the frame), gated like the owner's."""
    request.state.debug_detail = f"cast send {len(body.tv_ids)} tv(s)"
    return await send(request, body, "debug")


@debug_router.get("/sent")
async def debug_sent(
    request: Request, _p: DebugDep, limit: Annotated[int, Query(ge=1, le=SENT_MAX)] = 30
) -> CastList:
    request.state.debug_detail = "cast sent"
    return await sent(request, limit)
