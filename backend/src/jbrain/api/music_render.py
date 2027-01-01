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
`generated_music` table (rule 3); bytes ride the `BlobStore` (rule 2). The model calls (a
title, the lyric check's reconcile) go through the router (rule 1).

A sung track's lyric check (`music/lyric_checker.py`) starts once the track is stored: whisper
hears it and the lyrics are lined up against what it sang. The library carries each track's
summary of it; `GET /generated/{id}/lyrics` has the timed lines and heard words, and `POST` there
checks again.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Awaitable
from typing import Annotated, Any, cast

from fastapi import APIRouter, Form, HTTPException, Request, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain import model_calls
from jbrain.agent.musicmaketools import music_view
from jbrain.agent.musicrenders import ChatMusicRenders
from jbrain.api import jshare as jshare_api
from jbrain.api.blob_cache import blob_file
from jbrain.api.deps import OwnerDep, SettingsDep
from jbrain.api.notes import ctx_for
from jbrain.auth.service import PrincipalInfo
from jbrain.db.session import scoped_session
from jbrain.image_gen import catalog
from jbrain.image_gen.comfyui import (
    ImageGenError,
    ImageGenInterrupted,
    ImageGenUnsupported,
    OnProgress,
)
from jbrain.image_gen.gufo_music import (
    YUE2_BEAT_CHECKED,
    YUE2_MAX_S,
    YUE2_MODEL,
    score_header,
)
from jbrain.image_gen.llm_lend import LlmLender, app_lender
from jbrain.image_gen.render import (
    MUSIC_BPM_RANGE,
    MUSIC_SKETCH,
    ImageRenderService,
    ModelNotInstalledError,
    NoRoomError,
    RenderValidationError,
)
from jbrain.jshare import store as jshare_store
from jbrain.jshare.content import new_slug
from jbrain.llm import LlmError, LlmRouter
from jbrain.models.music import GeneratedMusic, GeneratedMusicRepo
from jbrain.music import abc_reshape, assist, edit_plan, loop_store, lyric_check, splice, stems
from jbrain.music.cover import COVER_EDIT_MAX, cover_edit_prompt, cover_prompt
from jbrain.music.jobs import Job, JobLimitError, RenderJobs
from jbrain.music.loop import LoopError
from jbrain.music.lyric_checker import LyricChecker, running_state
from jbrain.music.title import suggest_title
from jbrain.rpg.portrait import (
    MAX_UPLOAD_BYTES,
    PictureTooLarge,
    PortraitError,
    shrink_picture,
)
from jbrain.storage import BlobStore

# Bounded so the response never grows without limit; the screen pages nothing yet.
_LIST_LIMIT = 200
# A song's versions: dozens at most in use; the cap keeps a runaway chain's list bounded.
_FAMILY_LIMIT = 100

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
    # The lyric check without its heard words (`lyric_summary`): None when the track has none.
    lyric_check: dict[str, Any] | None = None
    # YuE2's: "complete", or "truncated" (the card's "ended early"); None for ACE-Step.
    finish: str | None = None
    # Whether a score was kept (YuE2); the score view and its route are Y3's.
    has_score: bool = False
    # The version it was made from (a re-render, a part redone, a loop), None for an original;
    # the stretch a part-redo re-rendered, None otherwise (YUE2_MUSIC_PLAN Y6).
    source_id: str | None = None
    window_start_s: float | None = None
    window_end_s: float | None = None
    # Whether the take is split into stems (Y5): the Stems tab plays them and mixes from them.
    stems: bool = False


# Tags and a sentence or two is what ACE-Step reads; the cap keeps a pasted page out of the
# text encoder and the row.
PROMPT_MAX = 2000
# A long song's verses and choruses with section tags: about 80 to 100 lines, an 8 min track.
LYRICS_MAX = 4000
# A full YuE2 score for a six-minute song runs to a few thousand characters; this leaves room
# for an edited one without letting a request carry a novel.
SCORE_MAX = 20000


class GenerateMusicRequest(_CamelModel):
    prompt: str = Field(max_length=PROMPT_MAX)
    # YuE2's maximum, and null lets it choose its length; ACE-Step reads null as a minute.
    duration_s: float | None = 60.0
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
    # YuE2 only (YUE2_MUSIC_PLAN Y3): an edited ABC score to render from, the track it came
    # from, and the stretch of it to re-render (both ends, in seconds, or neither).
    score: str | None = Field(default=None, max_length=SCORE_MAX)
    source_id: str | None = Field(default=None, max_length=64)
    window_start_s: float | None = Field(default=None, ge=0, le=YUE2_MAX_S, allow_inf_nan=False)
    window_end_s: float | None = Field(default=None, ge=0, le=YUE2_MAX_S, allow_inf_nan=False)
    # Y6, make it longer: keep the source up to this second (a bar line) and the new take,
    # a longer score, from there on.
    extend_from_s: float | None = Field(default=None, gt=0, le=YUE2_MAX_S, allow_inf_nan=False)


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
        lyric_check=lyric_summary(row.lyric_check),
        finish=row.finish,
        has_score=bool(row.score_abc),
        source_id=str(row.source_id) if row.source_id else None,
        window_start_s=row.window_start_s,
        window_end_s=row.window_end_s,
        stems=bool(row.stems),
    )


def lyric_summary(found: dict[str, Any] | None) -> dict[str, Any] | None:
    """A stored check without its heard words, which are hundreds a song and needed only by
    the timed lyrics view (`GET /generated/{id}/lyrics`)."""
    if found is None:
        return None
    return {key: value for key, value in found.items() if key != "words"}


def _checker(request: Request) -> LyricChecker | None:
    return getattr(request.app.state, "lyric_checker", None)


def _checked(request: Request, row: GeneratedMusic) -> GeneratedMusicOut:
    """The summary, saying `running` while a check of this track is in flight."""
    out = _summary(row)
    checker = _checker(request)
    if checker is not None and checker.running(str(row.id)):
        out.lyric_check = running_state()
    return out


def start_lyric_check(request: Request, ctx: Any, row: GeneratedMusic) -> None:
    """Check a freshly stored sung track in the background, when the box can hear it."""
    checker = _checker(request)
    if checker is not None and checker.wants(row):
        checker.start(ctx, str(row.id))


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
    return [_checked(request, row) for row in rows]


@list_router.get("/generated/{music_id}/audio")
async def serve_generated_music(music_id: str, owner: OwnerDep, request: Request) -> Response:
    """A track's bytes. RLS-scoped, so a row the owner can't see is a 404, never a 403. The type
    is the one the server wrote with the row (an MP3 render, a FLAC loop); nothing the client
    sent ever reaches it."""
    blobs = _blobs(request)
    async with scoped_session(_maker(request), ctx_for(owner)) as session:
        row = await _repo(request).get(session, music_id)
    if row is None or not await blobs.exists(row.blob_sha256):
        raise HTTPException(status_code=404, detail="track not found")
    # A track's render is never replaced: a new take is a new row.
    return blob_file(
        request,
        blobs.path_for(row.blob_sha256),
        row.blob_sha256,
        media_type=row.media_type,
        immutable=True,
    )


@list_router.get("/generated/{music_id}/cover")
async def serve_music_cover(music_id: str, owner: OwnerDep, request: Request) -> Response:
    """A track's cover art. RLS-scoped like the audio: a row the owner can't see, or one with
    no cover, is a 404."""
    blobs = _blobs(request)
    async with scoped_session(_maker(request), ctx_for(owner)) as session:
        row = await _repo(request).get(session, music_id)
    if row is None or row.cover_sha256 is None or not await blobs.exists(row.cover_sha256):
        raise HTTPException(status_code=404, detail="no cover")
    # A new cover can replace the old one under the same track id.
    return blob_file(
        request,
        blobs.path_for(row.cover_sha256),
        row.cover_sha256,
        media_type="image/png",
        immutable=False,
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
    return _checked(request, row)


@list_router.get("/generated/{music_id}/versions")
async def list_music_versions(
    music_id: str, owner: OwnerDep, request: Request
) -> list[GeneratedMusicOut]:
    """The song's Versions tab (YUE2_MUSIC_PLAN Y6): every version linked to this one through
    `source_id`, oldest first, each saying what it came from. Walked under the owner's RLS
    scope, so a track they can't see is a 404 and its lineage is never read."""
    async with scoped_session(_maker(request), ctx_for(owner)) as session:
        rows = await _repo(request).family(session, music_id, limit=_FAMILY_LIMIT)
    if not rows:
        raise HTTPException(status_code=404, detail="track not found")
    return [_checked(request, row) for row in rows]


@list_router.get("/generated/{music_id}/score")
async def get_music_score(music_id: str, owner: OwnerDep, request: Request) -> Response:
    """The ABC score a YuE2 track was planned from (YUE2_MUSIC_PLAN §6), as text; 404 for a
    track with none (every ACE-Step track)."""
    row = await _track(request, owner, music_id)
    if not row.score_abc:
        raise HTTPException(status_code=404, detail="this track has no score")
    return Response(
        content=row.score_abc,
        media_type="text/vnd.abc; charset=utf-8",
        headers={"X-Content-Type-Options": "nosniff"},
    )


@list_router.get("/generated/{music_id}/lyrics")
async def get_music_lyrics(music_id: str, owner: OwnerDep, request: Request) -> dict[str, Any]:
    """A track's whole lyric check: each line's status and times, and the heard words. A
    track never checked answers `state: none`; one being checked, `running`."""
    row = await _track(request, owner, music_id)
    checker = _checker(request)
    if checker is not None and checker.running(str(row.id)):
        return running_state()
    return row.lyric_check or {"version": lyric_check.VERSION, "state": "none"}


@list_router.post("/generated/{music_id}/lyrics", status_code=202)
async def check_music_lyrics(music_id: str, owner: OwnerDep, request: Request) -> dict[str, Any]:
    """Check a track's lyrics (again), in the background; poll the GET for the result."""
    row = await _track(request, owner, music_id)
    checker = _checker(request)
    if checker is None:
        raise HTTPException(
            status_code=503,
            detail="the box has no speech recognizer to hear the track with",
        )
    if not checker.wants(row):
        raise HTTPException(status_code=400, detail="this track has no lyrics to check")
    checker.start(ctx_for(owner), str(row.id))
    return running_state()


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


class NameMusicRequest(_CamelModel):
    # The launcher asks once a render lands; it must not overwrite a name the owner typed while
    # the model was thinking, so it sends this and the name is filed only on an untitled track.
    only_if_unnamed: bool = False
    # Playback's Suggest a name sends False: the name comes back to fill the field and is
    # filed only when the owner saves it, so Cancel loses nothing.
    keep: bool = True


@list_router.post("/generated/{music_id}/title")
async def name_generated_music(
    music_id: str, body: NameMusicRequest, owner: OwnerDep, request: Request
) -> GeneratedMusicOut:
    """Name a track with the language model (music/title.py), and file the name unless `keep`
    is false (then the track comes back with the suggestion in `title`, unsaved). A request of
    its own, never part of the render: a render that lent the model its memory would otherwise
    hold its answer for the model's reload, past the tunnel's timeout."""
    row = await _track(request, owner, music_id)
    if body.only_if_unnamed and row.title:
        return _summary(row)
    router = cast("LlmRouter | None", getattr(request.app.state, "llm_router", None))
    if router is None:
        raise HTTPException(status_code=503, detail="No language model is set up to name it.")
    try:
        title = await suggest_title(
            router, style=row.prompt, lyrics=row.lyrics, ref=f"music:{row.id}"
        )
    except LlmError as exc:
        raise HTTPException(
            status_code=502, detail="The language model couldn't name it just now."
        ) from exc
    title = _one_line(title)[:TITLE_MAX]
    if not title:
        raise HTTPException(status_code=502, detail="The language model gave no name; try again.")
    if not body.keep:
        return _summary(row).model_copy(update={"title": title})
    async with scoped_session(_maker(request), ctx_for(owner)) as session:
        repo = _repo(request)
        if body.only_if_unnamed:
            filed = await repo.name_if_untitled(session, music_id, title)
        else:
            filed = await repo.file(session, music_id, title=title)
    if filed is None:
        raise HTTPException(status_code=404, detail="track not found")
    return _summary(filed)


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
    if source.model == YUE2_MODEL:
        # Same guard as jerv's make_loop (YUE2_MUSIC_PLAN Y4): the bar grid is read from the
        # score's tempo, not yet checked against the beat YuE2 actually played.
        raise HTTPException(status_code=400, detail="a YuE2 song can't be looped yet")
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


class StemJobOut(_CamelModel):
    """A split in the background. Matches the frontend `StemJobOut` (client.ts)."""

    id: str
    # running | done | failed
    state: str
    # How much of the split is done, 0-100.
    done: int
    error_status: int | None
    error: str | None
    track: GeneratedMusicOut | None


def classify_stems(exc: BaseException) -> tuple[int, str]:
    if isinstance(exc, stems.StemsUnavailable):
        return 503, str(exc)
    if isinstance(exc, stems.StemsError):
        return 400, str(exc)
    raise exc


def _stem_jobs(request: Request) -> RenderJobs[GeneratedMusic]:
    jobs = getattr(request.app.state, "stem_jobs", None)
    if jobs is None:
        jobs = RenderJobs[GeneratedMusic](classify_stems)
        request.app.state.stem_jobs = jobs
        # One split per track in flight: a second tap or a reload rejoins it.
        request.app.state.stem_jobs_by_track = {}
    return cast("RenderJobs[GeneratedMusic]", jobs)


def _stems_client(request: Request) -> stems.StemsClient:
    client = getattr(request.app.state, "stems", None)
    if client is None or not client.configured:
        raise HTTPException(status_code=503, detail="Stems aren't set up on this box.")
    return cast(stems.StemsClient, client)


def _stem_job_out(job: Job[GeneratedMusic]) -> StemJobOut:
    failed = job.state == "failed"
    return StemJobOut(
        id=job.id,
        state=job.state,
        done=job.step,
        error_status=job.status if failed else None,
        error=job.detail if failed else None,
        track=_summary(job.result) if job.result is not None else None,
    )


@list_router.post("/generated/{music_id}/stems", status_code=202)
async def split_music_stems(music_id: str, owner: OwnerDep, request: Request) -> StemJobOut:
    """Split a track into vocals, drums, bass and other (YUE2_MUSIC_PLAN §6b) in the background:
    about a minute on the box's CPU, so the page polls `GET /music/stem-jobs/{id}`. A track
    already split comes back done. On the always-mounted router: no render model is involved."""
    client = _stems_client(request)
    source = await _track(request, owner, music_id)
    jobs = _stem_jobs(request)
    by_track: dict[str, str] = request.app.state.stem_jobs_by_track
    running = jobs.get(by_track.get(str(source.id), ""))
    if running is not None and running.state == "running":
        return _stem_job_out(running)

    async def run(progress: OnProgress) -> GeneratedMusic:
        return await stems.split_track(
            source,
            ctx=ctx_for(owner),
            client=client,
            blob_store=_blobs(request),
            repo=_repo(request),
            maker=_maker(request),
            on_split=lambda done: progress(round(done * 100), 100, None),
        )

    try:
        job = jobs.start(run)
    except JobLimitError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    by_track[str(source.id)] = job.id
    return _stem_job_out(job)


@list_router.get("/stem-jobs/{job_id}")
async def get_stem_job(job_id: str, owner: OwnerDep, request: Request) -> StemJobOut:
    job = _stem_jobs(request).get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="no such split (the box may have restarted)")
    return _stem_job_out(job)


@list_router.get("/generated/{music_id}/stems/{stem}")
async def serve_music_stem(music_id: str, stem: str, owner: OwnerDep, request: Request) -> Response:
    """One stem as the MP3 the Stems tab plays in its live mix. RLS-scoped like the audio."""
    if stem not in stems.STEMS:
        raise HTTPException(status_code=404, detail="no such stem")
    row = await _track(request, owner, music_id)
    sha = stems.stem_sha(row.stems, stem, "mp3")
    blobs = _blobs(request)
    if not sha or not await blobs.exists(sha):
        raise HTTPException(status_code=404, detail="that track isn't split into stems")
    # Splitting again can store new stems under the same track and stem name.
    return blob_file(request, blobs.path_for(sha), sha, media_type="audio/mpeg", immutable=False)


class MixRequest(_CamelModel):
    # Each stem's level, 0 (off) to stems.GAIN_MAX; a stem left out keeps its own level.
    gains: dict[str, float] = Field(max_length=len(stems.STEMS))


@list_router.post("/generated/{music_id}/mix", status_code=201)
async def mix_music_stems(
    music_id: str, body: MixRequest, owner: OwnerDep, request: Request
) -> GeneratedMusicOut:
    """Keep a mix of a split track as a new version of the same take, linked by `source_id`."""
    source = await _track(request, owner, music_id)
    try:
        row = await stems.store_mix(
            source,
            body.gains,
            ctx=ctx_for(owner),
            blob_store=_blobs(request),
            repo=_repo(request),
            maker=_maker(request),
        )
    except stems.StemsError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _summary(row)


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
    entry = catalog.get(body.model) if body.model else None
    if entry is not None and entry.probe_only:
        # Refused before the lend: a render the core would refuse must not unload the
        # language model for nothing.
        raise RenderValidationError(f"{entry.label.split(' · ')[0]} isn't offered yet.")
    # A model switched off in Settings likewise, before the lend.
    await _render(request).music_model(body.model)
    async with _lender(request).lend():
        return await _render_one(body, owner, request, on_progress)


def _lender(request: Request) -> LlmLender:
    return app_lender(request.app.state)


async def _render_one(
    body: GenerateMusicRequest,
    owner: PrincipalInfo,
    request: Request,
    on_progress: OnProgress | None,
) -> GeneratedMusic:
    source_id, window, extend_from = await _lineage(body, owner, request)
    with model_calls.about(purpose="Made on the Music screen"):
        row = await _render(request).music(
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
            score=body.score,
            source_id=source_id,
            window=window,
            extend_from=extend_from,
        )
    start_lyric_check(request, ctx_for(owner), row)
    return row


async def _lineage(
    body: GenerateMusicRequest, owner: PrincipalInfo, request: Request
) -> tuple[uuid.UUID | None, tuple[float, float] | None, float | None]:
    """The source track (read under the owner's RLS scope, so another principal's id is
    simply not found), the window and where a longer song's new part starts, checked before
    any render is spent."""
    ends = (body.window_start_s, body.window_end_s)
    if (ends[0] is None) != (ends[1] is None):
        raise RenderValidationError("A window needs both its start and its end.")
    window = (ends[0], ends[1]) if ends[0] is not None and ends[1] is not None else None
    extend_from = body.extend_from_s
    if body.source_id is None:
        if window is not None:
            raise RenderValidationError("A window re-renders part of a stored song: name it.")
        if extend_from is not None:
            raise RenderValidationError("Only a stored song can be made longer: name it.")
        return None, None, None
    async with scoped_session(_maker(request), ctx_for(owner)) as session:
        source = await _repo(request).get(session, body.source_id)
    if source is None:
        raise RenderValidationError("The song to render from is gone.")
    if window is not None and window[0] >= source.duration_s:
        raise RenderValidationError(
            f"The window starts past the song's end ({source.duration_s:.0f} s)."
        )
    if extend_from is not None and extend_from >= source.duration_s:
        raise RenderValidationError(
            f"The new part starts past the song's end ({source.duration_s:.0f} s)."
        )
    return source.id, window, extend_from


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
        with model_calls.about(purpose="Painting a song's cover"):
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


# The cover sheet (owner, 2026-12-14: "like the profile pictures and RPG"): a repaint or an edit
# comes back as a preview stored nowhere, and only Keep files it, so backing out of the sheet
# never loses the cover the track has. The flow is the RPG portrait's (api/rpg_characters.py).
_BUSY = "The box is rendering something else; try the cover once that's done."
# A chosen picture is kept at no more than the render's own size, so a 12 MP photo never sits
# behind a 120 px card thumbnail.
_COVER_SIDE = 1024


async def _track(request: Request, owner: PrincipalInfo, music_id: str) -> GeneratedMusic:
    async with scoped_session(_maker(request), ctx_for(owner)) as session:
        row = await _repo(request).get(session, music_id)
    if row is None:
        raise HTTPException(status_code=404, detail="track not found")
    return row


def _idle_render(request: Request) -> ImageRenderService:
    # Best-effort like make_music_cover's: the lock and admission are the real guard.
    render = _render(request)
    if render.busy():
        raise HTTPException(status_code=409, detail=_BUSY)
    return render


async def _drawn(work: Awaitable[tuple[Any, ...]]) -> bytes:
    try:
        return cast(bytes, (await work)[0])
    except Exception as exc:
        status, detail = classify(exc)
        if status == 502:
            detail = "the image model did not respond"
        raise HTTPException(status_code=status, detail=detail) from exc


def _preview(png: bytes) -> Response:
    return Response(png, media_type="image/png", headers={"Cache-Control": "no-store"})


async def _picture(file: UploadFile) -> bytes:
    data = await file.read(MAX_UPLOAD_BYTES + 1)
    try:
        return await shrink_picture(data, side=_COVER_SIDE, fmt="PNG", noun="A cover")
    except PortraitError as exc:
        too_big = len(data) > MAX_UPLOAD_BYTES or isinstance(exc, PictureTooLarge)
        raise HTTPException(413 if too_big else 415, str(exc)) from None


@router.post("/generated/{music_id}/cover/paint")
async def paint_music_cover(music_id: str, owner: OwnerDep, request: Request) -> Response:
    """A fresh cover from the track's own words, as a preview: nothing is kept until the owner
    keeps it with `PUT /generated/{id}/cover`."""
    row = await _track(request, owner, music_id)
    render = _idle_render(request)
    with model_calls.about(purpose="Painting a song's cover"):
        return _preview(
            await _drawn(
                render.render_generate(
                    prompt=cover_prompt(row.prompt, row.lyrics, row.title),
                    aspect=_COVER_ASPECT,
                    resolution=_COVER_RESOLUTION,
                )
            )
        )


@router.post("/generated/{music_id}/cover/edit")
async def edit_music_cover(
    music_id: str,
    owner: OwnerDep,
    request: Request,
    prompt: Annotated[str, Form(min_length=1, max_length=COVER_EDIT_MAX, pattern=r"\S")],
    file: UploadFile | None = None,
) -> Response:
    """Change a cover by the owner's words with the edit model, into a preview like a paint's.
    The source is `file` when sent (a preview not kept yet, so edits stack before Keep), else
    the track's stored cover."""
    row = await _track(request, owner, music_id)
    # An empty file part is no upload, as on the RPG portrait route.
    if file is not None and file.filename:
        source: bytes | None = await _picture(file)
    elif row.cover_sha256 is not None and await _blobs(request).exists(row.cover_sha256):
        source = await _blobs(request).get(row.cover_sha256)
    else:
        source = None
    if source is None:
        raise HTTPException(
            status_code=409, detail="There is no cover to edit yet: paint one first."
        )
    render = _idle_render(request)
    with model_calls.about(purpose="Editing a song's cover"):
        return _preview(
            await _drawn(
                render.render_edit(
                    prompt=cover_edit_prompt(prompt),
                    source_bytes=source,
                    resolution=_COVER_RESOLUTION,
                )
            )
        )


@list_router.put("/generated/{music_id}/cover")
async def keep_music_cover(
    music_id: str, owner: OwnerDep, request: Request, file: UploadFile
) -> GeneratedMusicOut:
    """Keep a picture as the track's cover: a previewed paint or edit, or one the owner chose.
    Re-encoded on the way in, so only a clean PNG is ever stored or served. On the always-on
    router: choosing a picture needs no image model."""
    await _track(request, owner, music_id)
    sha = await _blobs(request).put(await _picture(file))
    async with scoped_session(_maker(request), ctx_for(owner)) as session:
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


def _job_out(request: Request, job: Job[GeneratedMusic]) -> MusicJobOut:
    failed = job.state == "failed"
    return MusicJobOut(
        id=job.id,
        state=job.state,
        step=job.step,
        total=job.total,
        error_status=job.status if failed else None,
        error=job.detail if failed else None,
        track=_checked(request, job.result) if job.result is not None else None,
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
    return _job_out(request, job)


@router.get("/jobs/{job_id}")
async def get_music_job(job_id: str, owner: OwnerDep, request: Request) -> MusicJobOut:
    job = _jobs(request).get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="no such render (the box may have restarted)")
    return _job_out(request, job)


def _chat_renders(request: Request) -> ChatMusicRenders | None:
    return cast("ChatMusicRenders | None", getattr(request.app.state, "music_renders", None))


@router.get("/renders/{music_id}")
async def get_chat_render(music_id: str, owner: OwnerDep, request: Request) -> dict[str, Any]:
    """Where a chat track's render stands, for its card (agent/musicrenders.py): its step while
    it runs, the track's card data once stored. A render this process forgot answers from its
    row; one with no row never finished (the box restarted under it)."""
    try:
        key = uuid.UUID(music_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="no such render") from exc
    renders = _chat_renders(request)
    found = renders.get(key) if renders is not None else None
    if found is not None and renders is not None and found.state != "done":
        return {
            "state": found.state,
            "done": found.done,
            "total": found.total,
            "label": found.label,
            "stage_done": found.stage_done,
            "stage_total": found.stage_total,
            "stage_s": renders.stage_seconds(found),
            "loaded_gb": round(found.loaded_gb, 1),
            "load_gb": round(found.load_gb, 1),
            "error": found.error,
            "track": None,
        }
    async with scoped_session(_maker(request), ctx_for(owner)) as session:
        row = await _repo(request).get(session, str(key))
    if row is None:
        raise HTTPException(status_code=404, detail="no such render (the box may have restarted)")
    return {
        "state": "done",
        "done": 0,
        "total": 0,
        "label": "",
        "stage_done": 0,
        "stage_total": 0,
        "stage_s": 0,
        "loaded_gb": 0.0,
        "load_gb": 0.0,
        "error": "",
        "track": music_view(row).data,
    }


@router.post("/renders/{music_id}/stop")
async def stop_chat_render(music_id: str, owner: OwnerDep, request: Request) -> dict[str, Any]:
    """The card's Stop: end a chat track's render. A render that finished first keeps its
    track, and the answer says so."""
    try:
        key = uuid.UUID(music_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="no such render") from exc
    renders = _chat_renders(request)
    if renders is None or renders.get(key) is None:
        raise HTTPException(status_code=404, detail="no such render")
    return {"stopped": await renders.stop(key)}


class SketchRequest(_CamelModel):
    """A YuE2 score with no audio (YUE2_MUSIC_PLAN Y3, Sketch the score): the same words a
    render takes, so a sketch the owner likes is rendered with `score` set and nothing else
    retyped."""

    prompt: str = Field(max_length=PROMPT_MAX)
    lyrics: str = Field(default="", max_length=LYRICS_MAX)
    bpm: int | None = None
    keyscale: str | None = None
    language: str | None = Field(default=None, max_length=16)
    seed: int | None = None
    model: str = Field(default=YUE2_MODEL, max_length=64)


class SketchOut(_CamelModel):
    score: str
    seed: int
    # What the score's header says, as a render would store it (None when a line is missing).
    bpm: int | None
    keyscale: str | None
    timesignature: str | None


class SketchJobOut(_CamelModel):
    id: str
    state: str
    step: int
    total: int
    error_status: int | None
    error: str | None
    sketch: SketchOut | None


def _sketches(request: Request) -> RenderJobs[SketchOut]:
    jobs = getattr(request.app.state, "music_sketches", None)
    if jobs is None:
        jobs = RenderJobs[SketchOut](classify)
        request.app.state.music_sketches = jobs
    return cast("RenderJobs[SketchOut]", jobs)


async def _sketch(
    body: SketchRequest, request: Request, on_progress: OnProgress | None
) -> SketchOut:
    with model_calls.about(purpose="Sketched on the Music screen"):
        result, _spec, _stats = await _render(request).render_gufo_music(
            prompt=body.prompt,
            lyrics=body.lyrics,
            bpm=body.bpm,
            keyscale=body.keyscale,
            language=body.language,
            seed=body.seed,
            model=body.model,
            plan_only=True,
            on_progress=on_progress,
            work=MUSIC_SKETCH,
        )
    header = score_header(result.score, MUSIC_BPM_RANGE)
    return SketchOut(
        score=result.score,
        seed=result.seed,
        bpm=header.bpm,
        keyscale=header.keyscale,
        timesignature=header.timesignature,
    )


def _sketch_out(job: Job[SketchOut]) -> SketchJobOut:
    failed = job.state == "failed"
    return SketchJobOut(
        id=job.id,
        state=job.state,
        step=job.step,
        total=job.total,
        error_status=job.status if failed else None,
        error=job.detail if failed else None,
        sketch=job.result,
    )


@router.post("/sketches", status_code=202)
async def start_music_sketch(
    body: SketchRequest, owner: OwnerDep, request: Request
) -> SketchJobOut:
    """Write a YuE2 score with no audio, in the background like a render (the first sketch also
    loads the model, past the tunnel's timeout). Nothing is stored: the owner edits the score on
    Create and renders it, or drops it."""
    try:
        job = _sketches(request).start(lambda progress: _sketch(body, request, progress))
    except JobLimitError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    return _sketch_out(job)


@router.get("/sketches/{job_id}")
async def get_music_sketch(job_id: str, owner: OwnerDep, request: Request) -> SketchJobOut:
    job = _sketches(request).get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="no such sketch (the box may have restarted)")
    return _sketch_out(job)


class AskEditIn(_CamelModel):
    text: str = Field(min_length=1, max_length=600)


class EditPlanOut(_CamelModel):
    """The ask bar's plan, ready to apply: `POST /music/jobs` with these fields, the song's
    seed and `sourceId`. A section is already resolved to its window."""

    steps: list[str]
    refusal: str | None
    prompt: str
    lyrics: str
    score: str
    window_start_s: float | None
    window_end_s: float | None
    section: str | None
    # A stems edit (Y5): apply it with `POST /music/generated/{id}/mix`, splitting first if the
    # song has no stems; nothing is rendered.
    remove: list[str] = []
    keep: list[str] = []
    # Y6, make it longer: the second the new bars are cut on at; the rest is the exact take.
    extend_from_s: float | None = None


class ReshapeIn(_CamelModel):
    """The song page's Reshape actions (Y6): any of a new key ("E minor", "+2"), a tempo, and
    bars to add at the end."""

    key: str | None = Field(default=None, max_length=24)
    tempo: int | None = None
    longer: int | None = None


_LONGER_WAITS = (
    "Making a song longer waits until YuE2's beat is checked on the box. A key or tempo"
    " change renders the whole song and works now."
)


def _reshaped(
    row: GeneratedMusic,
    *,
    score: str | None,
    key: str | None,
    tempo: int | None,
    longer: int | None,
) -> abc_reshape.Reshaped:
    try:
        return edit_plan.reshape_song(row, score=score, key=key, tempo=tempo, longer=longer)
    except (abc_reshape.ReshapeError, splice.SpliceError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@router.post("/generated/{music_id}/reshape")
async def reshape_music(
    music_id: str, body: ReshapeIn, owner: OwnerDep, request: Request
) -> EditPlanOut:
    """The song page's key, tempo and longer (YUE2_MUSIC_PLAN Y6), done to the score in code
    with no model, so the page shows the plan at once; nothing renders until Apply."""
    row = await _track(request, owner, music_id)
    if not row.score_abc:
        raise HTTPException(status_code=400, detail="only a YuE2 song has a score to reshape")
    if body.key is None and body.tempo is None and body.longer is None:
        raise HTTPException(status_code=400, detail="Pick a key, a tempo or bars to add.")
    shaped = _reshaped(row, score=None, key=body.key, tempo=body.tempo, longer=body.longer)
    waits = shaped.extend_from_s is not None and not YUE2_BEAT_CHECKED
    return EditPlanOut(
        steps=shaped.steps,
        refusal=_LONGER_WAITS if waits else None,
        prompt=row.prompt,
        lyrics=row.lyrics,
        score=shaped.score,
        window_start_s=None,
        window_end_s=None,
        section=None,
        extend_from_s=shaped.extend_from_s,
    )


@router.post("/generated/{music_id}/ask")
async def ask_music_edit(
    music_id: str, body: AskEditIn, owner: OwnerDep, request: Request
) -> EditPlanOut:
    """The song page's ask bar (YUE2_MUSIC_PLAN Y3): the owner's words planned into one edit by
    the agent's model, shown before anything renders."""
    row = await _track(request, owner, music_id)
    if not row.score_abc:
        raise HTTPException(status_code=400, detail="only a YuE2 song has a score to edit")
    llm = getattr(request.app.state, "llm_router", None)
    if llm is None:
        raise HTTPException(status_code=503, detail="No model is available on this box.")
    try:
        plan = await edit_plan.plan_edit(
            cast("assist.Conversant", llm),
            ask=body.text,
            style=row.prompt,
            lyrics=row.lyrics,
            score=row.score_abc,
            duration_s=row.duration_s,
            lyric_check=row.lyric_check,
            bpm=row.bpm,
            keyscale=row.keyscale,
        )
    except assist.AssistError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None
    except LlmError:
        raise HTTPException(503, "The model isn't answering; try again in a moment.") from None
    if plan.remove or plan.keep:
        return EditPlanOut(
            steps=plan.steps,
            refusal=plan.refusal,
            prompt=row.prompt,
            lyrics=row.lyrics,
            score=row.score_abc,
            window_start_s=None,
            window_end_s=None,
            section=None,
            remove=list(plan.remove),
            keep=list(plan.keep),
        )
    window: tuple[float, float] | None = None
    refusal = plan.refusal
    wants_part = bool(plan.section) or (plan.start is not None and plan.end is not None)
    steps, score = plan.steps, plan.score or row.score_abc
    extend_from: float | None = None
    if plan.reshapes and refusal is None:
        other = plan.style or plan.lyrics or (plan.score and plan.longer is None)
        if wants_part:
            refusal = (
                "A key, tempo or longer song changes the whole song, so it can't be just one"
                " part of it: ask for one or the other."
            )
        elif plan.longer is not None and (plan.style or plan.lyrics):
            refusal = (
                "Making it longer keeps the song as it is, so the new bars can't change its"
                " sound or words: ask for those first, then make that version longer."
            )
        else:
            try:
                shaped = edit_plan.reshape_song(
                    row, score=plan.score, key=plan.key, tempo=plan.tempo, longer=plan.longer
                )
            except abc_reshape.NothingToChange as exc:
                # "Acoustic, at 90 BPM" on a song at 90: the style change still stands.
                shaped = None
                if not other:
                    refusal = str(exc)
            except (abc_reshape.ReshapeError, splice.SpliceError) as exc:
                shaped, refusal = None, str(exc)
            if shaped is not None:
                # The code's steps say what the score now does; the model's are kept only when
                # the edit also changes something the code didn't (the style, words, notes).
                steps = [*plan.steps, *shaped.steps] if other else shaped.steps
                score, extend_from = shaped.score, shaped.extend_from_s
                if extend_from is not None and not YUE2_BEAT_CHECKED:
                    refusal = _LONGER_WAITS
    # Said now, not after Apply: the render would refuse a window until Y1 checks the beat.
    if wants_part and refusal is None and not YUE2_BEAT_CHECKED:
        refusal = (
            "Redoing just part of a song waits until YuE2's beat is checked on the box."
            " Ask for the change across the whole song instead."
        )
    elif plan.section:
        try:
            window = splice.section_window(row.lyric_check, plan.section, plan.occurrence or 1)
        except splice.SpliceError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
    elif plan.start is not None and plan.end is not None:
        window = (plan.start, plan.end)
    return EditPlanOut(
        steps=steps,
        refusal=refusal,
        prompt=plan.style or row.prompt,
        lyrics=plan.lyrics if plan.lyrics is not None else row.lyrics,
        score=score,
        window_start_s=window[0] if window else None,
        window_end_s=window[1] if window else None,
        section=plan.section,
        extend_from_s=extend_from,
    )
