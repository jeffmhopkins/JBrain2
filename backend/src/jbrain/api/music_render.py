"""The owner-only Music launcher API (docs/plans/MUSIC_GEN_PLAN.md): render a track with
ACE-Step 1.5 through the shared render core, list and delete the library, and serve a track.

`POST /music/generate` drives one render through `app.state.image_render`, the same service
and the same co-load budget as the Images launcher: a track renders beside the resident
language model or is refused with the numbers, never by unloading it. It mounts only when
ComfyUI is configured, so an unconfigured box 404s it; the library routes read existing rows
and are always mounted.

Every route is `OwnerDep` and runs on an RLS-scoped session over the owner-only
`generated_music` table (rule 3); bytes ride the `BlobStore` (rule 2). No LLM call (rule 1 n/a).
"""

from __future__ import annotations

from typing import cast

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.api.deps import OwnerDep
from jbrain.api.notes import ctx_for
from jbrain.db.session import scoped_session
from jbrain.image_gen.comfyui import ImageGenError, ImageGenInterrupted
from jbrain.image_gen.render import (
    ImageRenderService,
    ModelNotInstalledError,
    NoRoomError,
    RenderValidationError,
)
from jbrain.models.music import GeneratedMusic, GeneratedMusicRepo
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


# Tags and a sentence or two is what ACE-Step reads; the cap keeps a pasted page out of the
# text encoder and the row.
PROMPT_MAX = 2000
# A song's worth of verses and choruses with section tags; a 4 min track sings no more.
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


@list_router.delete("/generated/{music_id}", status_code=204)
async def delete_generated_music(music_id: str, owner: OwnerDep, request: Request) -> Response:
    """Delete one track. A foreign or missing id is a clean 404. The blob stays (keep-all)."""
    async with scoped_session(_maker(request), ctx_for(owner)) as session:
        removed = await _repo(request).delete(session, music_id)
    if not removed:
        raise HTTPException(status_code=404, detail="track not found")
    return Response(status_code=204)


@router.post("/generate")
async def generate_music(
    body: GenerateMusicRequest, owner: OwnerDep, request: Request
) -> GeneratedMusicOut:
    """Render one track, instrumental unless it carries lyrics. Typed render errors map to a
    clean 400/409/502/503."""
    try:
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
        )
    except (RenderValidationError, ModelNotInstalledError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except NoRoomError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ImageGenInterrupted as exc:
        raise HTTPException(status_code=409, detail="the render was stopped") from exc
    except ImageGenError as exc:
        raise HTTPException(status_code=502, detail="the music model did not respond") from exc
    return _summary(row)
