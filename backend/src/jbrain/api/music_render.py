"""The owner-only Music launcher API (docs/plans/MUSIC_GEN_PLAN.md): render a track with
ACE-Step 1.5 through the shared render core, list and delete the library, file a track (name,
star, tags, in or out of the library), share one at a JShare link, and serve a track.

`POST /music/jobs` starts a render in the background and `GET /music/jobs/{id}` reports its
step and its track, so a long render never holds a request past the tunnel's edge timeout;
`POST /music/generate` is the same render in one request. Both drive it through
`app.state.image_render`, the same service and the same co-load budget as the Images launcher:
a track renders beside the resident language model or is refused with the numbers, never by
unloading it. It mounts only when
ComfyUI is configured, so an unconfigured box 404s it; the library routes read existing rows
and are always mounted.

Every route is `OwnerDep` and runs on an RLS-scoped session over the owner-only
`generated_music` table (rule 3); bytes ride the `BlobStore` (rule 2). No LLM call (rule 1 n/a).
"""

from __future__ import annotations

import re
from typing import cast

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.api import jshare as jshare_api
from jbrain.api.deps import OwnerDep, SettingsDep
from jbrain.api.notes import ctx_for
from jbrain.auth.service import PrincipalInfo
from jbrain.db.session import scoped_session
from jbrain.image_gen.comfyui import (
    ImageGenError,
    ImageGenInterrupted,
    ImageGenUnsupported,
    OnProgress,
)
from jbrain.image_gen.llm_lend import LlmLender
from jbrain.image_gen.render import (
    ImageRenderService,
    ModelNotInstalledError,
    NoRoomError,
    RenderValidationError,
)
from jbrain.jshare import store as jshare_store
from jbrain.jshare.content import new_slug
from jbrain.models.music import GeneratedMusic, GeneratedMusicRepo
from jbrain.music import loop_store
from jbrain.music.cover import cover_prompt
from jbrain.music.jobs import Job, JobLimitError, RenderJobs
from jbrain.music.loop import LoopError
from jbrain.queue import SYSTEM_CTX
from jbrain.settings_store import SqlSettingsStore
from jbrain.storage import BlobStore

# Bounded so the response never grows without limit; the screen pages nothing yet.
_LIST_LIMIT = 200

list_router = APIRouter(prefix="/music")
router = APIRouter(prefix="/music")


class _CamelModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


class GeneratedMusicOut(_CamelModel):
    """One track in the library. Matches the frontend `GeneratedMusicOut` (client.ts)."""

    id: str
    prompt: str
    duration_s: float
    bpm: int
    keyscale: str
    timesignature: str
    seed: int
    model: str
    render_seconds: float
    created_at: str
    lyrics: str
    language: str
    # "audio/flac" for a loop, "audio/mpeg" for a render; the download names its file by it.
    media_type: str
    # A seamless loop's length in whole bars (make_loop), None for a plain track.
    loop_bars: int | None
    # The library's own fields: the owner's name (blank: the screen names it from the style),
    # star, tags, and whether the library lists it (a chat track starts outside).
    title: str
    starred: bool
    tags: list[str]
    in_library: bool
    # Whether the track has cover art; the picture itself is `/generated/{id}/cover`.
    cover: bool


# Tags and a sentence or two is what ACE-Step reads; the cap keeps a pasted page out of the
# text encoder and the row.
PROMPT_MAX = 2000
# A long song's verses and choruses with section tags: about 80 to 100 lines, an 8 min track.
LYRICS_MAX = 4000


class GenerateMusicRequest(_CamelModel):
    prompt: str = Field(max_length=PROMPT_MAX)
    duration_s: float = 60.0
    bpm: int | None = None
    keyscale: str | None = None
    timesignature: str | None = None
    seed: int | None = None
    lyrics: str = Field(default="", max_length=LYRICS_MAX)
    language: str | None = Field(default=None, max_length=16)
    # A music catalog id; blank is the standard model.
    model: str | None = Field(default=None, max_length=64)
    # The owner said yes to unloading the language model for this render (`llm_lend`).
    free_llm: bool = False


def _summary(row: GeneratedMusic) -> GeneratedMusicOut:
    return GeneratedMusicOut(
        id=str(row.id),
        prompt=row.prompt,
        duration_s=row.duration_s,
        bpm=row.bpm,
        keyscale=row.keyscale,
        timesignature=row.timesignature,
        seed=row.seed,
        model=row.model,
        render_seconds=row.render_seconds,
        created_at=row.created_at.isoformat(),
        lyrics=row.lyrics,
        language=row.language,
        media_type=row.media_type,
        loop_bars=row.loop_bars,
        title=row.title,
        starred=row.starred,
        tags=list(row.tags),
        in_library=row.in_library,
        cover=row.cover_sha256 is not None,
    )


def _repo(request: Request) -> GeneratedMusicRepo:
    return cast(GeneratedMusicRepo, request.app.state.generated_music_repo)


def _maker(request: Request) -> async_sessionmaker[AsyncSession]:
    return cast("async_sessionmaker[AsyncSession]", request.app.state.session_maker)


def _blobs(request: Request) -> BlobStore:
    return cast(BlobStore, request.app.state.blob_store)


def _render(request: Request) -> ImageRenderService:
    # Present whenever this router is mounted (main.py wires both on the comfyui_url gate).
    return cast(ImageRenderService, request.app.state.image_render)


@list_router.get("/generated")
async def list_generated_music(owner: OwnerDep, request: Request) -> list[GeneratedMusicOut]:
    """The owner's library, newest first."""
    async with scoped_session(_maker(request), ctx_for(owner)) as session:
        rows = await _repo(request).list(session, limit=_LIST_LIMIT)
    return [_summary(row) for row in rows]


@list_router.get("/generated/{music_id}/audio")
async def serve_generated_music(music_id: str, owner: OwnerDep, request: Request) -> FileResponse:
    """A track's bytes. RLS-scoped, so a row the owner can't see is a 404, never a 403. The type
    is the one the server wrote with the row (an MP3 render, a FLAC loop); nothing the client
    sent ever reaches it."""
    blobs = _blobs(request)
    async with scoped_session(_maker(request), ctx_for(owner)) as session:
        row = await _repo(request).get(session, music_id)
    if row is None or not await blobs.exists(row.blob_sha256):
        raise HTTPException(status_code=404, detail="track not found")
    return FileResponse(
        blobs.path_for(row.blob_sha256),
        media_type=row.media_type,
        headers={"X-Content-Type-Options": "nosniff"},
    )


@list_router.get("/generated/{music_id}/cover")
async def serve_music_cover(music_id: str, owner: OwnerDep, request: Request) -> FileResponse:
    """A track's cover art. RLS-scoped like the audio: a row the owner can't see, or one with
    no cover, is a 404."""
    blobs = _blobs(request)
    async with scoped_session(_maker(request), ctx_for(owner)) as session:
        row = await _repo(request).get(session, music_id)
    if row is None or row.cover_sha256 is None or not await blobs.exists(row.cover_sha256):
        raise HTTPException(status_code=404, detail="no cover")
    return FileResponse(
        blobs.path_for(row.cover_sha256),
        media_type="image/png",
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=300"},
    )


@list_router.get("/generated/{music_id}")
async def get_generated_music(
    music_id: str, owner: OwnerDep, request: Request
) -> GeneratedMusicOut:
    """One track, in the library or not: the chat card asks whether its track was added."""
    async with scoped_session(_maker(request), ctx_for(owner)) as session:
        row = await _repo(request).get(session, music_id)
    if row is None:
        raise HTTPException(status_code=404, detail="track not found")
    return _summary(row)


TITLE_MAX = 120
TAG_MAX = 32
TAGS_MAX = 12


class FileMusicRequest(_CamelModel):
    """What the library may change about a track; an absent field stays as it is."""

    title: str | None = Field(default=None, max_length=TITLE_MAX)
    starred: bool | None = None
    tags: list[str] | None = Field(default=None, max_length=TAGS_MAX)
    in_library: bool | None = None


_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def _one_line(value: str) -> str:
    """Control characters out (Postgres text refuses NUL) and whitespace collapsed."""
    return " ".join(_CONTROL.sub(" ", value).split())


def _clean_tags(raw: list[str]) -> list[str]:
    """Lowercased, whitespace collapsed, blanks and repeats dropped, first-seen order kept, so
    "Boss Fight" and "boss  fight" sort as one tag."""
    seen: list[str] = []
    for tag in raw:
        clean = _one_line(tag).lower()
        if len(clean) > TAG_MAX:
            raise HTTPException(status_code=422, detail=f"A tag is at most {TAG_MAX} characters.")
        if clean and clean not in seen:
            seen.append(clean)
    return seen


@list_router.patch("/generated/{music_id}")
async def file_generated_music(
    music_id: str, body: FileMusicRequest, owner: OwnerDep, request: Request
) -> GeneratedMusicOut:
    """Name, star, tag, or add a track to (or take it out of) the library. Only these columns
    take an UPDATE (migration 0306); what was rendered never changes."""
    async with scoped_session(_maker(request), ctx_for(owner)) as session:
        row = await _repo(request).file(
            session,
            music_id,
            title=_one_line(body.title) if body.title is not None else None,
            starred=body.starred,
            tags=_clean_tags(body.tags) if body.tags is not None else None,
            in_library=body.in_library,
        )
    if row is None:
        raise HTTPException(status_code=404, detail="track not found")
    return _summary(row)


def _file_stem(row: GeneratedMusic) -> str:
    """The shared file's name: the owner's title, else the style's first tag, as the screen's
    Download names it."""
    words = row.title or row.prompt.split(",")[0]
    stem = re.sub(r"[^\w]+", "-", words.strip().lower(), flags=re.UNICODE).strip("-_")
    return stem[:60].strip("-_") or "track"


def _share_title(row: GeneratedMusic) -> str:
    if row.title:
        return row.title
    first = ", ".join(t.strip() for t in row.prompt.split(",")[:2] if t.strip())
    return (first[:1].upper() + first[1:])[:TITLE_MAX] if first else "Untitled track"


@list_router.post("/generated/{music_id}/share")
async def share_generated_music(
    music_id: str, owner: OwnerDep, request: Request, settings: SettingsDep
) -> jshare_api.ShareItemOut:
    """Publish a track at its own JShare link, where anyone with the link can play it and the
    owner can rename or unpublish it like any other share. The track's own bytes are shared,
    so no copy is stored; sharing it again hands back the same link."""
    ctx = ctx_for(owner)
    maker = _maker(request)
    async with scoped_session(maker, ctx) as session:
        row = await _repo(request).get(session, music_id)
    blobs = _blobs(request)
    if row is None or not await blobs.exists(row.blob_sha256):
        raise HTTPException(status_code=404, detail="track not found")
    base = await jshare_api.share_base(request, settings)
    item = await jshare_store.find_or_add(
        maker,
        ctx,
        slug=new_slug(),
        title=_share_title(row),
        kind="audio",
        filename=f"{_file_stem(row)}.{_EXT.get(row.media_type, 'mp3')}",
        media_type=row.media_type,
        size_bytes=blobs.path_for(row.blob_sha256).stat().st_size,
        blob_sha256=row.blob_sha256,
    )
    return jshare_api.item_out(item, base)


# The two types a track is stored as (a render, a loop); JShare serves the type on the row.
_EXT = {"audio/mpeg": "mp3", "audio/flac": "flac"}


@list_router.delete("/generated/{music_id}", status_code=204)
async def delete_generated_music(music_id: str, owner: OwnerDep, request: Request) -> Response:
    """Delete one track. A foreign or missing id is a clean 404. The blob stays (keep-all), but
    its JShare link goes with it: a deleted song should stop playing for whoever has the link,
    unless another track still holds the same bytes."""
    ctx = ctx_for(owner)
    repo = _repo(request)
    async with scoped_session(_maker(request), ctx) as session:
        row = await repo.get(session, music_id)
        removed = row is not None and await repo.delete(session, music_id)
        still_held = row is not None and await repo.holds_blob(session, row.blob_sha256)
    if row is None or not removed:
        raise HTTPException(status_code=404, detail="track not found")
    if not still_held:
        await jshare_store.delete_by_blob(_maker(request), ctx, row.blob_sha256, "audio")
    return Response(status_code=204)


class MakeLoopRequest(_CamelModel):
    # Whole bars; None loops as much of the track as fits, in whole 4-bar phrases (the
    # screen's "Longest": minutes of game music, not a short cell).
    bars: int | None = Field(default=None, ge=1, le=256)


class MakeLoopOut(_CamelModel):
    track: GeneratedMusicOut
    # Whether the join scored clean; a flagged one still plays, and another length may join
    # better.
    seam_ok: bool


@list_router.post("/generated/{music_id}/loop", status_code=201)
async def make_music_loop(
    music_id: str, body: MakeLoopRequest, owner: OwnerDep, request: Request
) -> MakeLoopOut:
    """Cut a seamless loop of whole bars from a stored track and store it as its own FLAC row,
    the same path as jerv's make_loop. No ComfyUI, so it is on the always-mounted router."""
    ctx = ctx_for(owner)
    async with scoped_session(_maker(request), ctx) as session:
        source = await _repo(request).get(session, music_id)
    if source is None:
        raise HTTPException(status_code=404, detail="track not found")
    if source.loop_bars is not None:
        raise HTTPException(status_code=400, detail="that track is already a seamless loop")
    try:
        row, made = await loop_store.store_loop(
            source,
            body.bars,
            ctx=ctx,
            blob_store=_blobs(request),
            repo=_repo(request),
            maker=_maker(request),
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="that track's audio is missing") from exc
    except LoopError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return MakeLoopOut(track=_summary(row), seam_ok=made.score.ok)


def classify(exc: BaseException) -> tuple[int, str]:
    """A render failure as (HTTP status, owner-facing detail): one mapping for the one-shot
    route and the background job, so both fail in the same words."""
    if isinstance(exc, RenderValidationError | ModelNotInstalledError | ImageGenUnsupported):
        return 400, str(exc)
    if isinstance(exc, NoRoomError):
        return 503, str(exc)
    if isinstance(exc, ImageGenInterrupted):
        return 409, "the render was stopped"
    if isinstance(exc, ImageGenError):
        return 502, "the music model did not respond"
    raise exc


def _jobs(request: Request) -> RenderJobs[GeneratedMusic]:
    # Made on first use rather than in main.py's lifespan: it holds no resource, only the
    # renders this process started.
    jobs = getattr(request.app.state, "music_jobs", None)
    if jobs is None:
        jobs = RenderJobs[GeneratedMusic](classify)
        request.app.state.music_jobs = jobs
    return cast("RenderJobs[GeneratedMusic]", jobs)


async def _render_row(
    body: GenerateMusicRequest,
    owner: PrincipalInfo,
    request: Request,
    on_progress: OnProgress | None,
) -> GeneratedMusic:
    if not body.free_llm:
        return await _render_one(body, owner, request, on_progress)
    async with _lender(request).lend():
        return await _render_one(body, owner, request, on_progress)


def _lender(request: Request) -> LlmLender:
    # Made on first use, like the jobs: the services it reaches are read per lend.
    state = request.app.state
    lender = getattr(state, "music_lender", None)
    if lender is None:
        store = cast("SqlSettingsStore", state.settings_store)

        async def set_hold(until: float | None) -> None:
            await store.set_render_hold(SYSTEM_CTX, until)

        lender = LlmLender(
            gateway=lambda: getattr(state, "local_gateway", None),
            set_hold=set_hold,
            free_renderer=lambda: cast(ImageRenderService, state.image_render).free_now(),
            residency=lambda: getattr(state, "residency", None),
            keeper=lambda: getattr(state, "warm_keeper", None),
        )
        state.music_lender = lender
    return cast(LlmLender, lender)


async def _render_one(
    body: GenerateMusicRequest,
    owner: PrincipalInfo,
    request: Request,
    on_progress: OnProgress | None,
) -> GeneratedMusic:
    return await _render(request).music(
        ctx_for(owner),
        prompt=body.prompt,
        duration_s=body.duration_s,
        bpm=body.bpm,
        keyscale=body.keyscale,
        timesignature=body.timesignature,
        seed=body.seed,
        lyrics=body.lyrics,
        language=body.language,
        model=body.model,
        on_progress=on_progress,
    )


@router.post("/generate")
async def generate_music(
    body: GenerateMusicRequest, owner: OwnerDep, request: Request
) -> GeneratedMusicOut:
    """Render one track in this request, instrumental unless it carries lyrics. Typed render
    errors map to a clean 400/409/502/503. A track that renders past the tunnel's ~100 s edge
    timeout should go through `/music/jobs` instead."""
    try:
        row = await _render_row(body, owner, request, None)
    except Exception as exc:
        status, detail = classify(exc)
        raise HTTPException(status_code=status, detail=detail) from exc
    return _summary(row)


# Square and the core's "small" size: a thumbnail and a Playback header, never a print, and
# the cheapest klein render that still looks like art.
_COVER_ASPECT = "square"
_COVER_RESOLUTION = "small"


@router.post("/generated/{music_id}/cover")
async def make_music_cover(music_id: str, owner: OwnerDep, request: Request) -> GeneratedMusicOut:
    """Draw a cover for a track on demand with the image model, from the track's style and
    lyrics (`music/cover.py`), and keep it as the track's cover. It goes through the same
    render core as every picture and track: one render at a time, admitted only if it fits
    beside the language model, never by unloading it. A render already running (a track takes
    minutes) is a 409 at once rather than a request queued behind it past the tunnel's timeout.
    That check is best-effort (a render can take the lock just after it); the lock and the
    admission inside `render_generate` are what keep two renders from sharing memory."""
    ctx = ctx_for(owner)
    async with scoped_session(_maker(request), ctx) as session:
        row = await _repo(request).get(session, music_id)
    if row is None:
        raise HTTPException(status_code=404, detail="track not found")
    render = _render(request)
    if render.busy():
        raise HTTPException(
            status_code=409,
            detail="The box is rendering something else; make the cover once that's done.",
        )
    try:
        png, _spec, _stats = await render.render_generate(
            prompt=cover_prompt(row.prompt, row.lyrics, row.title),
            aspect=_COVER_ASPECT,
            resolution=_COVER_RESOLUTION,
        )
    except Exception as exc:
        status, detail = classify(exc)
        if status == 502:
            detail = "the image model did not respond"
        raise HTTPException(status_code=status, detail=detail) from exc
    sha = await _blobs(request).put(png)
    async with scoped_session(_maker(request), ctx) as session:
        filed = await _repo(request).set_cover(session, music_id, sha)
    if filed is None:
        raise HTTPException(status_code=404, detail="track not found")
    return _summary(filed)


class MusicJobOut(_CamelModel):
    """A background render. Matches the frontend `MusicJobOut` (client.ts)."""

    id: str
    # running | done | failed
    state: str
    step: int
    total: int
    # A failed job's status and words, as `/music/generate` would have answered them.
    error_status: int | None
    error: str | None
    track: GeneratedMusicOut | None


def _job_out(job: Job[GeneratedMusic]) -> MusicJobOut:
    failed = job.state == "failed"
    return MusicJobOut(
        id=job.id,
        state=job.state,
        step=job.step,
        total=job.total,
        error_status=job.status if failed else None,
        error=job.detail if failed else None,
        track=_summary(job.result) if job.result is not None else None,
    )


@router.post("/jobs", status_code=202)
async def start_music_job(
    body: GenerateMusicRequest, owner: OwnerDep, request: Request
) -> MusicJobOut:
    """Start a render in the background and answer at once with its job: the screen polls
    `GET /music/jobs/{id}` for the step and the track, so no request outlives the tunnel."""
    try:
        job = _jobs(request).start(lambda progress: _render_row(body, owner, request, progress))
    except JobLimitError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    return _job_out(job)


@router.get("/jobs/{job_id}")
async def get_music_job(job_id: str, owner: OwnerDep, request: Request) -> MusicJobOut:
    job = _jobs(request).get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="no such render (the box may have restarted)")
    return _job_out(job)
