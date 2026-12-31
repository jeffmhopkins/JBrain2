"""`/api/cards`: the Card values screen's backend (docs/plans/CARD_VALUES_PLAN.md W2-W3).

Upload a clip or photos (streamed into the blob store), make a stack of them (which enqueues
the `card_scan` job), read it back, answer the box's questions about a card, and publish the
stack's showcase page at a JShare link that keeps its address when the page is rebuilt. All
owner-only.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncGenerator, AsyncIterator
from datetime import datetime  # noqa: TC003 - Pydantic needs the runtime symbol
from typing import Annotated, Any, Literal, cast

import httpx
import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.agent.session import AgentSessionRepo
from jbrain.api import jshare as jshare_api
from jbrain.api.deps import PrincipalDep, SettingsDep, owner_only
from jbrain.api.notes import BlobStoreDep, JobQueueDep, SessionMakerDep, ctx_for
from jbrain.api.panel_agent import owner_voice
from jbrain.audio.voice_clones import VoiceCloneRepo
from jbrain.blob_refs import free_unreferenced
from jbrain.cards.catalog import Match, finish_of
from jbrain.cards.graded import GradedPrices, OutOfCredits
from jbrain.cards.job import CARD_SCAN_KIND, MAX_PHOTO_BYTES, enqueue_scan
from jbrain.cards.live import prefix as live_prefix
from jbrain.cards.live import step_of
from jbrain.cards.page import build_site
from jbrain.cards.reel import HEIGHT as REEL_HEIGHT
from jbrain.cards.reel import WIDTH as REEL_WIDTH
from jbrain.cards.reel import (
    ReelError,
    ReelPlan,
    Speak,
    chat_note,
    gather,
    plan_reel,
    reel_page,
)
from jbrain.cards.repo import (
    CONDITIONS,
    DEFAULT_TITLE,
    REJECTED,
    CardStackRepo,
    Stack,
    StoredCard,
)
from jbrain.cards.uploads import record_upload
from jbrain.db.session import SessionContext, scoped_session
from jbrain.jshare import store as jshare_store
from jbrain.jshare.content import new_slug
from jbrain.live_hub import LiveHub, Slice
from jbrain.models.video import GeneratedVideo, GeneratedVideoRepo, VideoAssetsRepo
from jbrain.settings_store import SqlSettingsStore
from jbrain.storage import BlobStore
from jbrain.video import narration as speech
from jbrain.video.recipes import RecipeError
from jbrain.video.render import VideoBusyError, VideoProjectError, VideoRenderService

log = structlog.get_logger()

router = APIRouter(prefix="/cards", dependencies=[Depends(owner_only)])

# A phone's few-minute clip, uploaded over the LAN; the tunnel caps a request at 100 MB anyway.
MAX_UPLOAD_BYTES = 2 * 1024**3
_FREE_MARGIN_BYTES = 1024**3
MAX_PHOTOS = 30
_SHA = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


def _repo(maker: SessionMakerDep) -> CardStackRepo:
    return CardStackRepo(maker)


RepoDep = Annotated[CardStackRepo, Depends(_repo)]


class UploadOut(BaseModel):
    sha256: str
    media_type: str
    size_bytes: int


class UploadRef(BaseModel):
    sha256: _SHA
    media_type: str = Field(min_length=1, max_length=100)


class StackIn(BaseModel):
    title: str = Field(default="", max_length=120)
    uploads: list[UploadRef] = Field(min_length=1, max_length=MAX_PHOTOS)


class AddIn(BaseModel):
    uploads: list[UploadRef] = Field(min_length=1, max_length=MAX_PHOTOS)


class CombineIn(BaseModel):
    # The stack whose cards move here; it is deleted once they have.
    from_stack_id: str = Field(min_length=1, max_length=40)


class RereadIn(BaseModel):
    # A new picture of the card, uploaded first; none reads its own picture again.
    upload: UploadRef | None = None


class PriceOut(BaseModel):
    source: str
    variant: str
    currency: str
    market: float
    low: float | None
    updated: str | None
    # The finishes the catalog prices this printing in (holo, reverse_holo, non_holo), each
    # once, for the sheet's finish buttons.
    finishes: list[str] = Field(default_factory=list)


class GradeOut(BaseModel):
    company: str
    grade: str
    price: float
    # Sold slabs of this grade on record, and the tracker's own word on its estimate.
    sales: int
    confidence: str | None


class MatchOut(BaseModel):
    catalog_id: str
    name: str
    number: str
    set_name: str
    set_total: int | None
    rarity: str | None
    types: list[str]
    price: PriceOut | None
    # What graded copies sell for, in dollars, by company and grade; empty when not asked or
    # none sold. `graded_at` is when they were asked (None: never).
    graded: list[GradeOut] = Field(default_factory=list)
    graded_at: str | None = None


class CardOut(BaseModel):
    id: str
    kind: str
    name: str
    number: str | None
    set_name: str | None
    illustrator: str | None
    hp: int | None
    attacks: list[str]
    rarity: str | None
    first_edition: bool
    condition: str
    condition_notes: str
    confidence: float
    timestamp_ms: int | None
    seen: int
    has_crop: bool
    crop_sha256: str | None
    match: MatchOut | None
    candidates: list[MatchOut]
    # What the box could not settle, in words; empty when the card is matched.
    question: str
    # The owner said it is none of the candidates: unmatched, but not asked about again.
    rejected: bool
    removed: bool
    value: float | None
    currency: str | None
    # The picture it was read from (a photo, or the still a clip was held on).
    source_sha256: str | None = None
    # The owner answered about it: kept when the stack is scanned again.
    fixed: bool = False
    # Being read again on its own, or why the last try failed.
    rereading: bool = False
    reread_error: str | None = None
    # When the read started: one left past two minutes can be started again.
    reread_at: datetime | None = None
    # A slabbed copy's company and grade; its value is that grade's price.
    grade_company: str | None = None
    grade: str | None = None
    finish: str = "unknown"


class TraceStepOut(BaseModel):
    # One thing the scan did (cards/trace.py): pull stills, read a frame, zoom in on a number,
    # look a card up, or its last word.
    kind: str
    title: str
    # The cards the step was about, as "name number", so the card sheet can show its own.
    cards: list[str]
    detail: str | None
    # The model's thinking for the step, as it streamed.
    reasoning: str
    state: Literal["active", "done", "failed"]
    started_at: str
    ms: int | None


class StackOut(BaseModel):
    id: str
    title: str
    source_kind: str
    status: str
    error: str | None
    frames: int
    stills: int
    created_at: datetime
    scanned_at: datetime | None
    # Which scan is running, so a screen reopens its live stream when a take-over starts another.
    scan_id: str = ""
    card_count: int
    open_questions: int
    # Dollars only: a euro-priced card is listed with its own currency, not added in.
    total_value: float
    # The public page's address while it is up; a bare `/s/<slug>/` path when the box has no
    # public host configured.
    share_url: str | None
    cards: list[CardOut]
    # The scan's steps, live while it runs and kept after; empty in the list of stacks.
    trace: list[TraceStepOut] = Field(default_factory=list)
    # The page was built before the stack last changed: Update page brings it up to date.
    share_stale: bool = False
    source_count: int = 0
    # The newest reel's render, followed through `/api/videos/{id}`; null before the first.
    reel_video_id: str | None = None
    # The reel the share page was built with: a finished newer one is not on it yet.
    shared_reel_video_id: str | None = None


class CardPatch(BaseModel):
    # Exactly one answer per call, or a condition fix alongside none.
    catalog_id: str | None = Field(default=None, max_length=80)
    none_of_these: bool = False
    condition: Literal["NM", "LP", "MP", "HP", "unknown"] | None = None
    removed: bool | None = None
    # The slab it is in, both together; `raw` says it is in none.
    grade_company: Literal["PSA", "CGC", "BGS", "SGC"] | None = None
    grade: Literal["10", "9.5", "9", "8.5", "8", "7", "6", "5", "4", "3", "2", "1"] | None = None
    raw: bool = False
    # Which copy of the printing it is; the card is priced as that finish.
    finish: Literal["holo", "reverse_holo", "non_holo"] | None = None


class TitleIn(BaseModel):
    title: str = Field(min_length=1, max_length=120)


def _match_out(match: Match) -> MatchOut:
    price = match.price
    return MatchOut(
        catalog_id=match.catalog_id,
        name=match.name,
        number=match.number,
        set_name=match.set_name,
        set_total=match.set_total,
        rarity=match.rarity,
        types=list(match.types),
        price=PriceOut(
            source=price.source,
            variant=price.variant,
            currency=price.currency,
            market=price.market,
            low=price.low,
            updated=price.updated,
            finishes=list(dict.fromkeys(finish_of(v) for v, _ in price.options)),
        )
        if price is not None
        else None,
        graded=[
            GradeOut(
                company=g.company,
                grade=g.grade,
                price=g.price,
                sales=g.sales,
                confidence=g.confidence,
            )
            for g in match.graded.prices
        ]
        if match.graded is not None
        else [],
        graded_at=match.graded.fetched if match.graded is not None else None,
    )


def card_out(card: StoredCard) -> CardOut:
    return CardOut(
        id=card.id,
        kind=card.kind,
        name=card.name,
        number=card.number,
        set_name=card.set_name,
        illustrator=card.illustrator,
        hp=card.hp,
        attacks=list(card.attacks),
        rarity=card.rarity,
        first_edition=card.first_edition,
        condition=card.condition,
        condition_notes=card.condition_notes,
        confidence=card.confidence,
        timestamp_ms=card.timestamp_ms,
        seen=card.seen,
        has_crop=card.crop_sha256 is not None,
        crop_sha256=card.crop_sha256,
        match=_match_out(card.match) if card.match is not None else None,
        candidates=[_match_out(m) for m in card.candidates],
        question="" if card.match is not None else card.question,
        rejected=card.match is None and card.question == REJECTED,
        removed=card.removed,
        value=card.value,
        currency=card.currency,
        source_sha256=card.source_sha256,
        fixed=card.fixed,
        rereading=card.rereading,
        reread_error=card.reread_error,
        reread_at=card.reread_at,
        grade_company=card.grade_company,
        grade=card.grade_value,
        finish=card.finish,
    )


async def _share_urls(
    request: Request, settings: SettingsDep, ctx: SessionContext
) -> dict[str, str]:
    """Each live JShare item's link by its id, read once per request."""
    items = await jshare_store.list_items(request.app.state.session_maker, ctx)
    base = await jshare_api.share_base(request, settings)
    return {i.id: _link(i, base) for i in items}


def _link(item: jshare_store.ShareItem, base: str) -> str:
    # With no public host configured the link is the path alone, and the screen puts its own
    # origin in front, as JShare's list does.
    return jshare_api.item_out(item, base).url or f"/s/{item.slug}/"


async def _share_url(
    request: Request, settings: SettingsDep, ctx: SessionContext, stack: Stack
) -> str | None:
    if stack.share_item_id is None:
        return None
    return (await _share_urls(request, settings, ctx)).get(stack.share_item_id)


def stack_out(stack: Stack, share_url: str | None) -> StackOut:
    kept = stack.kept
    removed = [c for c in stack.cards if c.removed]
    return StackOut(
        id=stack.id,
        title=stack.title,
        source_kind=stack.source_kind,
        status=stack.status,
        error=stack.error,
        frames=stack.frames,
        stills=stack.stills,
        created_at=stack.created_at,
        scanned_at=stack.scanned_at,
        scan_id=stack.scan_id,
        card_count=len(kept),
        open_questions=stack.open_questions,
        total_value=stack.total_value,
        share_url=share_url,
        cards=[card_out(c) for c in [*kept, *removed]],
        trace=[_step_out(step) for step in stack.trace],
        share_stale=share_url is not None and stack.share_stale,
        source_count=len(stack.source_sha256s),
        reel_video_id=stack.reel_video_id,
        shared_reel_video_id=stack.shared_reel_video_id,
    )


def _step_out(step: dict[str, Any]) -> TraceStepOut:
    """A stored step, read leniently: a step the job wrote in an older shape still shows."""
    state = step.get("state")
    ms = step.get("ms")
    return TraceStepOut(
        kind=str(step.get("kind") or "step"),
        title=str(step.get("title") or ""),
        cards=[str(c) for c in step.get("cards") or [] if isinstance(c, str)],
        detail=str(step["detail"]) if step.get("detail") is not None else None,
        reasoning=str(step.get("reasoning") or ""),
        state=state if state in ("active", "done", "failed") else "done",
        started_at=str(step.get("started_at") or ""),
        ms=ms if isinstance(ms, int) else None,
    )


async def _get(repo: CardStackRepo, ctx: SessionContext, stack_id: str) -> Stack:
    stack = await repo.get(ctx, stack_id) if _is_uuid(stack_id) else None
    if stack is None:
        raise HTTPException(status_code=404, detail="no such stack")
    return stack


def _is_uuid(value: str) -> bool:
    try:
        uuid.UUID(value)
    except ValueError:
        return False
    return True


@router.post("/uploads", status_code=201)
async def upload(
    principal: PrincipalDep,
    request: Request,
    blobs: BlobStoreDep,
    media_type: str = Query(min_length=1, max_length=100),
) -> UploadOut:
    """The clip or one photo as the raw request body, streamed into the blob store (a
    multipart form would be spooled whole onto the container's disk first)."""
    if not (media_type.startswith("video/") or media_type.startswith("image/")):
        raise HTTPException(status_code=415, detail="only a video or a photo can be scanned")
    raw_length = request.headers.get("content-length", "")
    if not raw_length.isdigit():
        raise HTTPException(status_code=411, detail="The upload needs a Content-Length.")
    cap = MAX_UPLOAD_BYTES if media_type.startswith("video/") else MAX_PHOTO_BYTES
    too_big = (
        "That file is larger than 2 GB."
        if cap == MAX_UPLOAD_BYTES
        else "That photo is larger than 50 MB."
    )
    if int(raw_length) > cap:
        raise HTTPException(status_code=413, detail=too_big)
    if blobs.free_bytes() < int(raw_length) + _FREE_MARGIN_BYTES:
        raise HTTPException(status_code=507, detail="The box is too full to keep that file.")
    size = 0

    async def chunks() -> AsyncIterator[bytes]:
        nonlocal size
        async for data in request.stream():
            size += len(data)
            if size > cap:
                raise HTTPException(status_code=413, detail=too_big)
            yield data

    if int(raw_length) == 0:
        raise HTTPException(status_code=422, detail="The upload was empty.")
    sha = await blobs.put_stream(chunks())
    if not await record_upload(
        request.app.state.session_maker, ctx_for(principal), blobs, sha, media_type
    ):
        raise HTTPException(status_code=409, detail="The upload was lost. Send it again.")
    return UploadOut(sha256=sha, media_type=media_type, size_bytes=size)


@router.post("/stacks", status_code=201)
async def create_stack(
    body: StackIn,
    principal: PrincipalDep,
    repo: RepoDep,
    jobs: JobQueueDep,
    blobs: BlobStoreDep,
) -> StackOut:
    videos = [u for u in body.uploads if u.media_type.startswith("video/")]
    photos = [u for u in body.uploads if u.media_type.startswith("image/")]
    if len(videos) + len(photos) != len(body.uploads):
        raise HTTPException(status_code=422, detail="only videos and photos can be scanned")
    if videos and len(body.uploads) != 1:
        raise HTTPException(status_code=422, detail="scan one video on its own, or only photos")
    ctx = ctx_for(principal)
    kind = "video" if videos else "photos"
    # Unnamed, the stack is named after its most valuable card once it is scanned.
    title = body.title.strip() or DEFAULT_TITLE
    try:
        stack = await repo.create(
            ctx,
            title=title,
            source_kind=kind,
            source_sha256s=[u.sha256 for u in body.uploads],
            blobs=blobs,
        )
        if body.title.strip():
            await repo.rename(ctx, stack.id, body.title.strip())
    except LookupError:
        raise HTTPException(status_code=409, detail="an upload is missing; send it again") from None
    await _enqueue(repo, jobs, ctx, principal.id, stack.id)
    return stack_out(stack, None)


@router.get("/stacks")
async def list_stacks(
    principal: PrincipalDep, repo: RepoDep, request: Request, settings: SettingsDep
) -> list[StackOut]:
    ctx = ctx_for(principal)
    stacks = await repo.list_stacks(ctx)
    urls = await _share_urls(request, settings, ctx) if any(s.share_item_id for s in stacks) else {}
    return [stack_out(s, urls.get(s.share_item_id or "")) for s in stacks]


@router.get("/stacks/{stack_id}")
async def get_stack(
    stack_id: str, principal: PrincipalDep, repo: RepoDep, request: Request, settings: SettingsDep
) -> StackOut:
    ctx = ctx_for(principal)
    stack = await _get(repo, ctx, stack_id)
    return stack_out(stack, await _share_url(request, settings, ctx, stack))


# A live stream rides the tunnel, which drops a quiet connection: chat's cadence.
LIVE_KEEPALIVE_S = 10.0
# How often the stream rereads the stack to notice the scan has finished.
LIVE_STATUS_S = 2.0


def _live_frame(piece: Slice) -> bytes:
    """A slice as a frame, or nothing for a key that names no step. A lone surrogate, which
    NOTIFY can carry though the worker never sends one, is replaced rather than raised on."""
    step = step_of(piece.key)
    if step is None:
        return b""
    event = {"type": "delta", "step": step, "run": piece.run, "offset": piece.offset}
    body = json.dumps({**event, "text": piece.text}, ensure_ascii=False)
    return f"data: {body}\n\n".encode(errors="replace")


async def _live_events(
    hub: LiveHub, repo: CardStackRepo, ctx: SessionContext, stack_id: str, scan_id: str
) -> AsyncGenerator[bytes]:
    # Subscribed inside the generator, so its `finally` is the one place it is undone. Under the
    # scan the stack is on, so a rescan's screen hears none of the last scan's steps.
    under = live_prefix(stack_id, scan_id)
    queue = hub.subscribe(under)
    try:
        if not await hub.ready():
            yield b'data: {"type": "unavailable"}\n\n'
            return
        # Replayed after subscribing, so a slice heard meanwhile is told apart by its offset.
        for piece in hub.recent_under(under):
            if frame := _live_frame(piece):
                yield frame
        loop = asyncio.get_running_loop()
        checked = quiet = loop.time()
        while True:
            if hub.closed:
                yield b'data: {"type": "unavailable"}\n\n'
                return
            try:
                piece = await asyncio.wait_for(queue.get(), timeout=LIVE_STATUS_S)
            except TimeoutError:
                piece = None
            now = loop.time()
            if piece is not None and (frame := _live_frame(piece)):
                yield frame
                quiet = now
            elif now - quiet >= LIVE_KEEPALIVE_S:
                yield b": keepalive\n\n"
                quiet = now
            if now - checked >= LIVE_STATUS_S:
                checked = now
                stack = await repo.get(ctx, stack_id)
                # A take-over starts another scan: this stream's is over, and the screen
                # reopens on the new one when its poll brings it.
                if stack is None or stack.status != "scanning" or stack.scan_id != scan_id:
                    break
        yield b'data: {"type": "end"}\n\n'
    finally:
        hub.unsubscribe(queue)


@router.get("/stacks/{stack_id}/live")
async def stack_live(
    stack_id: str, principal: PrincipalDep, repo: RepoDep, request: Request
) -> StreamingResponse:
    """A running scan's thinking as the worker writes it (`cards/live.py`): a `delta` per slice,
    each with its step, its scan's `run` and its offset into that step's thinking, the hub's
    recent slices first, then `end` once the stack is no longer scanning. `unavailable` means
    no live feed right now; the screen tries again."""
    ctx = ctx_for(principal)
    stack = await _get(repo, ctx, stack_id)
    hub = cast(LiveHub, request.app.state.live_hub)
    return StreamingResponse(
        _live_events(hub, repo, ctx, str(uuid.UUID(stack.id)), stack.scan_id),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.patch("/stacks/{stack_id}")
async def rename_stack(
    stack_id: str,
    body: TitleIn,
    principal: PrincipalDep,
    repo: RepoDep,
    request: Request,
    settings: SettingsDep,
) -> StackOut:
    ctx = ctx_for(principal)
    await _get(repo, ctx, stack_id)
    await repo.rename(ctx, stack_id, body.title.strip())
    stack = await _get(repo, ctx, stack_id)
    return stack_out(stack, await _share_url(request, settings, ctx, stack))


@router.post("/stacks/{stack_id}/scan")
async def rescan_stack(
    stack_id: str,
    principal: PrincipalDep,
    repo: RepoDep,
    jobs: JobQueueDep,
    request: Request,
    settings: SettingsDep,
) -> StackOut:
    """Scan the stack again from its clips and photos. A card read the same way again keeps
    the owner's answers on it, and a card the owner deleted stays out. A stack left
    `scanning` with no job behind it (a killed worker) is taken over rather than refused,
    so it never needs a delete to recover."""
    ctx = ctx_for(principal)
    await _get(repo, ctx, stack_id)
    started = await repo.start_scan(ctx, stack_id)
    if started is None:
        if await jobs.has_active(ctx, CARD_SCAN_KIND, payload_field="stack_id", value=stack_id):
            raise HTTPException(status_code=409, detail="that stack is already being scanned")
        # Only a stack nothing has touched for a while: a double tap's first scan may be
        # committed and its job not yet, and has_active cannot see that job.
        if await repo.start_scan(ctx, stack_id, take_over=True) is None:
            raise HTTPException(status_code=409, detail="that stack is already being scanned")
    await _enqueue(repo, jobs, ctx, principal.id, stack_id)
    stack = await _get(repo, ctx, stack_id)
    return stack_out(stack, await _share_url(request, settings, ctx, stack))


async def _enqueue(
    repo: CardStackRepo, jobs: JobQueueDep, ctx: SessionContext, principal_id: str, stack_id: str
) -> None:
    try:
        await enqueue_scan(jobs, ctx, principal_id, stack_id)
    except Exception:
        # Not left `scanning` with no job behind it.
        await repo.fail_scan(ctx, stack_id, "the scan could not be queued; scan again")
        raise


async def _graded(
    request: Request, repo: RepoDep, ctx: SessionContext, stack_id: str, card: StoredCard
) -> StoredCard:
    """The card with its printing's graded prices, asked for now when it has none (or only
    old ones) and a key is set. A tracker that fails leaves the card as it was."""
    match = card.match
    product = match.price.product_id if match and match.price else None
    graded = cast(GradedPrices | None, getattr(request.app.state, "graded_prices", None))
    if match is None or product is None or graded is None:
        return card
    if match.graded is not None and not match.graded.stale:
        return card
    try:
        found = await graded.fetch(product)
    except (OutOfCredits, httpx.HTTPError, ValueError) as exc:
        log.info("cards.graded_skipped", error=type(exc).__name__)
        return card
    if found is None:
        return card
    return await repo.set_graded(ctx, stack_id, card.id, match.catalog_id, found) or card


@router.patch("/stacks/{stack_id}/cards/{card_id}")
async def answer_card(
    stack_id: str,
    card_id: str,
    body: CardPatch,
    request: Request,
    principal: PrincipalDep,
    repo: RepoDep,
) -> CardOut:
    """The owner's answer about one card: which printing it is (one of its candidates), that
    it is none of them, its condition, the slab it is graded in (or that it is raw), or that
    it isn't a card at all. A new grade or printing asks for graded prices it lacks."""
    if body.catalog_id is not None and body.none_of_these:
        raise HTTPException(status_code=422, detail="pick a printing or none of them, not both")
    if (body.grade_company is None) != (body.grade is None):
        raise HTTPException(status_code=422, detail="a grade needs its company, and both")
    if body.raw and body.grade is not None:
        raise HTTPException(status_code=422, detail="raw or graded, not both")
    if not (_is_uuid(stack_id) and _is_uuid(card_id)):
        raise HTTPException(status_code=404, detail="no such card")
    try:
        card = await repo.update_card(
            ctx_for(principal),
            stack_id,
            card_id,
            catalog_id=body.catalog_id,
            unmatch=body.none_of_these,
            condition=body.condition if body.condition in CONDITIONS else None,
            removed=body.removed,
            grade=(
                (body.grade_company, body.grade)
                if body.grade_company is not None and body.grade is not None
                else None
            ),
            ungrade=body.raw,
            finish=body.finish,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    if card is None:
        raise HTTPException(status_code=404, detail="no such card")
    if body.grade is not None or body.catalog_id is not None:
        card = await _graded(request, repo, ctx_for(principal), stack_id, card)
    return card_out(card)


@router.get("/stacks/{stack_id}/crops/{sha256}")
async def card_crop(
    stack_id: str, sha256: str, principal: PrincipalDep, repo: RepoDep, blobs: BlobStoreDep
) -> Response:
    """A card's picture, only when it is one of this stack's cards: never any blob by digest."""
    stack = await _get(repo, ctx_for(principal), stack_id)
    if not any(c.crop_sha256 == sha256 for c in stack.cards):
        raise HTTPException(status_code=404, detail="no such picture")
    try:
        data = await blobs.get(sha256)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="no such picture") from None
    return Response(
        data,
        media_type="image/jpeg",
        headers={"Cache-Control": "private, max-age=31536000, immutable"},
    )


async def _crops(blobs: BlobStoreDep, stack: Stack) -> dict[str, bytes]:
    crops: dict[str, bytes] = {}
    for card in stack.kept:
        sha = card.crop_sha256
        if sha and sha not in crops and await blobs.exists(sha):
            crops[sha] = await blobs.get(sha)
    return crops


async def _free(
    maker: SessionMakerDep, ctx: SessionContext, blobs: BlobStoreDep, shas: list[str | None]
) -> None:
    async with scoped_session(maker, ctx) as session:
        await free_unreferenced(session, blobs, shas)


async def _reel_bytes(
    maker: async_sessionmaker[AsyncSession], ctx: SessionContext, blobs: BlobStore, stack: Stack
) -> bytes | None:
    """The stack's newest reel, once it has rendered, for its share page."""
    if stack.reel_video_id is None:
        return None
    async with scoped_session(maker, ctx) as session:
        row = await GeneratedVideoRepo().get(session, stack.reel_video_id)
    sha = row.blob_sha256 if row is not None and row.status == "ready" else None
    if sha is None or not await blobs.exists(sha):
        return None
    return await blobs.get(sha)


# The stacks whose Make reel is being started in this process: a second tap is refused rather
# than speaking the lines and making a chat of its own beside the first's.
_REELS_STARTING: set[str] = set()


@router.post("/stacks/{stack_id}/share")
async def share_stack(
    stack_id: str,
    principal: PrincipalDep,
    repo: RepoDep,
    request: Request,
    settings: SettingsDep,
    blobs: BlobStoreDep,
    maker: SessionMakerDep,
) -> StackOut:
    """Publish (or rebuild) the stack's showcase page. A rebuilt page keeps its link: the
    JShare item is pointed at the new bytes, so the address already sent out still works."""
    ctx = ctx_for(principal)
    stack = await _get(repo, ctx, stack_id)
    if stack.status != "ready":
        raise HTTPException(status_code=409, detail="the stack is not scanned yet")
    reel = await _reel_bytes(maker, ctx, blobs, stack)
    site = await asyncio.to_thread(build_site, stack, await _crops(blobs, stack), reel)
    sha = await blobs.put(site)
    item = None
    if stack.share_item_id is not None:
        replaced = await jshare_store.replace_blob(
            maker,
            ctx,
            stack.share_item_id,
            blob_sha256=sha,
            size_bytes=len(site),
            title=stack.title,
            blobs=blobs,
        )
        if replaced is not None:
            item, old_sha = replaced
            await repo.mark_shared(ctx, stack_id)
            if old_sha != sha:
                await _free(maker, ctx, blobs, [old_sha])
    if item is None:
        # A plain add, not `find_or_add`: two stacks whose pages came out byte-identical
        # must still get links of their own, or taking one down would take both.
        item = await jshare_store.add(
            maker,
            ctx,
            slug=new_slug(),
            title=stack.title,
            kind="site",
            filename="cards.zip",
            media_type="application/zip",
            size_bytes=len(site),
            blob_sha256=sha,
            site_root="",
        )
        if not await repo.claim_share(ctx, stack_id, item.id):
            # Another tap published first: take this copy down rather than leave a live link
            # the stack does not know about.
            gone = await jshare_store.delete(maker, ctx, item.id)
            if gone is not None:
                await _free(maker, ctx, blobs, [gone.blob_sha256])
            stack = await _get(repo, ctx, stack_id)
            return stack_out(stack, await _share_url(request, settings, ctx, stack))
    await repo.set_shared_reel(ctx, stack_id, stack.reel_video_id if reel is not None else None)
    log.info("cards.shared", stack_id=stack_id, item_id=item.id, bytes=len(site))
    base = await jshare_api.share_base(request, settings)
    return stack_out(await _get(repo, ctx, stack_id), _link(item, base))


@router.delete("/stacks/{stack_id}/share")
async def unshare_stack(
    stack_id: str,
    principal: PrincipalDep,
    repo: RepoDep,
    blobs: BlobStoreDep,
    maker: SessionMakerDep,
) -> StackOut:
    """Take the page down: its link 404s at once."""
    ctx = ctx_for(principal)
    stack = await _get(repo, ctx, stack_id)
    if stack.share_item_id is not None:
        gone = await jshare_store.delete(maker, ctx, stack.share_item_id)
        await repo.set_share(ctx, stack_id, None)
        if gone is not None:
            await _free(maker, ctx, blobs, [gone.blob_sha256])
    return stack_out(await _get(repo, ctx, stack_id), None)


@router.delete("/stacks/{stack_id}", status_code=204)
async def delete_stack(
    stack_id: str,
    principal: PrincipalDep,
    repo: RepoDep,
    blobs: BlobStoreDep,
    maker: SessionMakerDep,
) -> None:
    """The stack, its page and its pictures. The clip or photos go too, unless something
    else on the box holds the same bytes."""
    ctx = ctx_for(principal)
    if not _is_uuid(stack_id):
        raise HTTPException(status_code=404, detail="no such stack")
    # What the delete itself read under its row lock, not an earlier read: a scan or a share
    # landing in between is then freed or taken down too.
    stack = await repo.delete(ctx, stack_id)
    if stack is None:
        raise HTTPException(status_code=404, detail="no such stack")
    page_sha: str | None = None
    if stack.share_item_id is not None:
        gone = await jshare_store.delete(maker, ctx, stack.share_item_id)
        page_sha = gone.blob_sha256 if gone is not None else None
    shas: list[str | None] = [
        *stack.source_sha256s,
        *(c.crop_sha256 for c in stack.cards),
        *(c.source_sha256 for c in stack.cards),
        page_sha,
    ]
    await _free(maker, ctx, blobs, shas)


def _media_type(head: bytes) -> str:
    """What a stored picture is, from its first bytes: a photo keeps its own format."""
    if head.startswith(b"\x89PNG"):
        return "image/png"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    if head[4:12] in (b"ftypheic", b"ftypheix", b"ftypmif1"):
        return "image/heic"
    return "image/jpeg"


@router.get("/stacks/{stack_id}/sources/{sha256}")
async def card_source(
    stack_id: str, sha256: str, principal: PrincipalDep, repo: RepoDep, blobs: BlobStoreDep
) -> Response:
    """The picture a card was read from, only when it is one of this stack's cards'."""
    stack = await _get(repo, ctx_for(principal), stack_id)
    if not any(c.source_sha256 == sha256 for c in stack.cards):
        raise HTTPException(status_code=404, detail="no such picture")
    try:
        data = await blobs.get(sha256)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="no such picture") from None
    return Response(
        data,
        media_type=_media_type(data[:16]),
        headers={"Cache-Control": "private, max-age=31536000, immutable"},
    )


def _kinds(uploads: list[UploadRef]) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for u in uploads:
        if u.media_type.startswith("video/"):
            out.append(("video", u.sha256))
        elif u.media_type.startswith("image/"):
            out.append(("photo", u.sha256))
        else:
            raise HTTPException(status_code=422, detail="only videos and photos can be scanned")
    return out


@router.post("/stacks/{stack_id}/add")
async def add_to_stack(
    stack_id: str,
    body: AddIn,
    principal: PrincipalDep,
    repo: RepoDep,
    jobs: JobQueueDep,
    blobs: BlobStoreDep,
    request: Request,
    settings: SettingsDep,
) -> StackOut:
    """More cards for a stack: the clips or photos are added to it and only they are
    scanned; the cards it has, and the owner's answers on them, stay."""
    ctx = ctx_for(principal)
    await _get(repo, ctx, stack_id)
    sources = _kinds(body.uploads)
    try:
        started = await repo.add_sources(ctx, stack_id, sources, blobs=blobs)
    except LookupError:
        raise HTTPException(status_code=409, detail="an upload is missing; send it again") from None
    if started is None:
        raise HTTPException(
            status_code=409, detail="the stack is being scanned, or would hold too many files"
        )
    try:
        await enqueue_scan(
            jobs, ctx, principal.id, stack_id, mode="add", sources=[sha for _, sha in sources]
        )
    except Exception:
        await repo.fail_scan(ctx, stack_id, "the scan could not be queued; scan again")
        raise
    stack = await _get(repo, ctx, stack_id)
    return stack_out(stack, await _share_url(request, settings, ctx, stack))


@router.post("/stacks/{stack_id}/combine")
async def combine_stacks(
    stack_id: str,
    body: CombineIn,
    principal: PrincipalDep,
    repo: RepoDep,
    blobs: BlobStoreDep,
    maker: SessionMakerDep,
    request: Request,
    settings: SettingsDep,
) -> StackOut:
    """Move another stack's cards here, with the owner's answers on them, and delete it. Its
    share page is taken down; this stack's page, if it has one, is marked out of date."""
    ctx = ctx_for(principal)
    if not (_is_uuid(stack_id) and _is_uuid(body.from_stack_id)):
        raise HTTPException(status_code=404, detail="no such stack")
    if stack_id == body.from_stack_id:
        raise HTTPException(status_code=422, detail="a stack can't be combined with itself")
    await _get(repo, ctx, stack_id)
    await _get(repo, ctx, body.from_stack_id)
    merged = await repo.combine(ctx, stack_id, body.from_stack_id)
    if merged is None:
        raise HTTPException(
            status_code=409,
            detail="both stacks must be done scanning and reading, and hold 200 files at most",
        )
    if merged.share_item_id is not None:
        gone = await jshare_store.delete(maker, ctx, merged.share_item_id)
        if gone is not None:
            await _free(maker, ctx, blobs, [gone.blob_sha256])
    await repo.retitle(ctx, stack_id)
    log.info("cards.combined", into=stack_id, merged=body.from_stack_id)
    stack = await _get(repo, ctx, stack_id)
    return stack_out(stack, await _share_url(request, settings, ctx, stack))


@router.delete("/stacks/{stack_id}/cards/{card_id}")
async def delete_card(
    stack_id: str,
    card_id: str,
    principal: PrincipalDep,
    repo: RepoDep,
    blobs: BlobStoreDep,
    maker: SessionMakerDep,
    request: Request,
    settings: SettingsDep,
) -> StackOut:
    """A card the owner no longer has (sold, given away): gone from the stack and its total,
    and left out when the stack is scanned again. "Not a card" is for a misread instead."""
    ctx = ctx_for(principal)
    if not (_is_uuid(stack_id) and _is_uuid(card_id)):
        raise HTTPException(status_code=404, detail="no such card")
    stack = await _get(repo, ctx, stack_id)
    if not any(c.id == card_id for c in stack.cards):
        raise HTTPException(status_code=404, detail="no such card")
    card = await repo.delete_card(ctx, stack_id, card_id)
    if card is None:
        raise HTTPException(status_code=409, detail="the stack is scanning; try again after")
    await _free(maker, ctx, blobs, [card.crop_sha256, card.source_sha256])
    await repo.retitle(ctx, stack_id)
    stack = await _get(repo, ctx, stack_id)
    return stack_out(stack, await _share_url(request, settings, ctx, stack))


@router.post("/stacks/{stack_id}/cards/{card_id}/reread")
async def reread_card(
    stack_id: str,
    card_id: str,
    body: RereadIn,
    principal: PrincipalDep,
    repo: RepoDep,
    jobs: JobQueueDep,
    blobs: BlobStoreDep,
    maker: SessionMakerDep,
) -> CardOut:
    """Read one card again, from its own picture or a new one the owner just took, without
    scanning the whole stack. The owner's answers on it start over with the new read."""
    ctx = ctx_for(principal)
    if not (_is_uuid(stack_id) and _is_uuid(card_id)):
        raise HTTPException(status_code=404, detail="no such card")
    stack = await _get(repo, ctx, stack_id)
    if not any(c.id == card_id for c in stack.cards):
        raise HTTPException(status_code=404, detail="no such card")
    sha: str | None = None
    if body.upload is not None:
        if not body.upload.media_type.startswith("image/"):
            raise HTTPException(status_code=422, detail="a card is read again from a photo")
        sha = body.upload.sha256
    try:
        started = await repo.start_reread(ctx, stack_id, card_id, sha, blobs=blobs)
    except LookupError:
        raise HTTPException(
            status_code=409, detail="the upload is missing; send it again"
        ) from None
    if started is None:
        raise HTTPException(
            status_code=409, detail="it is already being read, or the stack is scanning"
        )
    card, replaced = started
    if replaced is not None:
        await _free(maker, ctx, blobs, [replaced])
    try:
        await enqueue_scan(jobs, ctx, principal.id, stack_id, mode="card", card_id=card_id)
    except Exception:
        await repo.fail_reread(ctx, stack_id, card_id, "it could not be queued; try again")
        raise
    return card_out(card)


def reel_speaker(
    request: Request,
    settings: SettingsDep,
    principal: PrincipalDep,
    blobs: BlobStoreDep,
    maker: SessionMakerDep,
) -> Speak | None:
    """The reel's voice: the owner's read-aloud voice on the box's TTS, or None when the box
    has none (the reel is made silent). A dependency, so a test swaps in a fake voice."""
    if not settings.brain_tts_url:
        return None
    store: SqlSettingsStore = request.app.state.settings_store
    ctx = ctx_for(principal)

    async def speak(lines: list[str]) -> list[dict[str, Any]]:
        voice = await owner_voice(store, ctx)
        reference = await VoiceCloneRepo(maker).reference_for(ctx, voice.params.get("voice", ""))
        clips = await speech.synthesize(
            lines, voice=voice, tts_url=settings.brain_tts_url, reference=reference
        )
        return [
            {"sha256": await blobs.put(c.wav), "text": c.text, "duration_s": c.duration_s}
            for c in clips
        ]

    return speak


ReelSpeakDep = Annotated[Speak | None, Depends(reel_speaker)]


def _chat_title(stack: Stack) -> str:
    # The title is often the top card's name as read off a photo: one plain line, no markup.
    plain = " ".join(stack.title.split()).translate(str.maketrans("", "", "*_`[]<>#|\\"))
    return f"Card reel: {plain}"[:120]


async def _start_reel(
    request: Request,
    repo: CardStackRepo,
    ctx: SessionContext,
    maker: async_sessionmaker[AsyncSession],
    blobs: BlobStore,
    service: VideoRenderService,
    speak: Speak | None,
    stack: Stack,
) -> tuple[GeneratedVideo, ReelPlan]:
    if stack.reel_video_id is not None:
        async with scoped_session(maker, ctx) as session:
            last = await GeneratedVideoRepo().get(session, stack.reel_video_id)
        if last is not None and last.status == "rendering":
            raise HTTPException(status_code=409, detail="A reel of this stack is still rendering.")
    held = {
        c.crop_sha256 for c in stack.kept if c.crop_sha256 and await blobs.exists(c.crop_sha256)
    }
    try:
        plan = plan_reel(stack, lambda c: c.crop_sha256 in held)
    except ReelError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    try:
        manifest = await gather(plan, blobs, speak)
    except ReelError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    try:
        html, length = reel_page(plan, manifest)
    except RecipeError as exc:
        # The speech was stored before the page was refused; nothing else holds it.
        await _free(maker, ctx, blobs, [n["sha256"] for n in manifest["narration"]])
        raise HTTPException(status_code=409, detail=str(exc)) from None
    sessions: AgentSessionRepo = request.app.state.agent_sessions
    chat = stack.reel_session_id
    if chat is None or await sessions.get(ctx, chat) is None:
        made = await sessions.create(
            ctx, domain_scopes=["general"], title=_chat_title(stack), agent="jerv", origin="pwa"
        )
        chat = made.id
        await repo.set_reel_chat(ctx, stack.id, chat)
        await request.app.state.agent_transcript.record_answer(
            ctx,
            session_id=chat,
            run_id=None,
            assistant_text=chat_note(plan, length, narrated=bool(manifest["narration"])),
            tools=[],
        )
    async with scoped_session(maker, ctx) as session:
        assets = await VideoAssetsRepo().save(session, uuid.UUID(chat), manifest)
    try:
        row = await service.start_render(
            ctx,
            agent_session_id=uuid.UUID(chat),
            width=REEL_WIDTH,
            height=REEL_HEIGHT,
            html=html,
            manifest_id=assets.id,
            quality="standard",
            title=_chat_title(stack),
            recipe="slideshow",
        )
    except VideoBusyError:
        raise HTTPException(
            status_code=409, detail="The box is busy rendering; try again in a few minutes."
        ) from None
    except VideoProjectError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    if not await repo.set_reel(ctx, stack.id, video_id=str(row.id), seen=stack.reel_video_id):
        log.warning("cards.reel_superseded", stack_id=stack.id, video_id=str(row.id))
    return row, plan


@router.post("/stacks/{stack_id}/reel")
async def make_reel(
    stack_id: str,
    principal: PrincipalDep,
    repo: RepoDep,
    request: Request,
    settings: SettingsDep,
    blobs: BlobStoreDep,
    maker: SessionMakerDep,
    speak: ReelSpeakDep,
) -> StackOut:
    """Start a narrated reel of the stack (cards/reel.py) on the box's video renderer. The
    reel lands in the stack's reel chat, made on the first reel; the stack points at the new
    render, which the app follows through `/api/videos/{id}` like any other."""
    ctx = ctx_for(principal)
    stack = await _get(repo, ctx, stack_id)
    if stack.status != "ready":
        raise HTTPException(status_code=409, detail="Wait for the scan to finish first.")
    service: VideoRenderService | None = getattr(request.app.state, "video_render", None)
    if service is None or not service.enabled:
        raise HTTPException(status_code=409, detail="Video rendering is off on this box.")
    # Keyed by the stored id: the path accepts other spellings of the same uuid.
    key = stack.id
    if key in _REELS_STARTING:
        raise HTTPException(status_code=409, detail="A reel of this stack is already starting.")
    _REELS_STARTING.add(key)
    try:
        # Read again inside the guard: a tap that finished a moment ago changed the reel.
        stack = await _get(repo, ctx, stack_id)
        row, plan = await _start_reel(request, repo, ctx, maker, blobs, service, speak, stack)
    finally:
        _REELS_STARTING.discard(key)
    log.info("cards.reel", stack_id=stack_id, video_id=str(row.id), cards=len(plan.cards))
    stack = await _get(repo, ctx, stack_id)
    return stack_out(stack, await _share_url(request, settings, ctx, stack))
