"""The owner's rendered videos (docs/plans/HTML_VIDEO_PLAN.md §6): status, the MP4, the
poster, delete, a full-quality re-render of a draft, and a JShare link.

Every route is `OwnerDep` on an RLS-scoped session over the owner-only `generated_videos`
table (rule 3), so another principal's id is a 404, never a 403. Bytes ride the BlobStore
(rule 2). The MP4 is a `FileResponse`, so Starlette answers Range requests and iOS can seek.
"""

from __future__ import annotations

import re
from typing import Any, cast

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.api import jshare as jshare_api
from jbrain.api.deps import OwnerDep, SettingsDep
from jbrain.api.notes import ctx_for
from jbrain.auth.service import PrincipalInfo
from jbrain.db.session import scoped_session
from jbrain.jshare import store as jshare_store
from jbrain.jshare.content import new_slug
from jbrain.models.video import GeneratedVideo, GeneratedVideoRepo
from jbrain.storage import BlobStore
from jbrain.video.render import VideoProjectError, VideoRenderService
from jbrain.video.view import video_status

router = APIRouter(prefix="/videos")

_NOSNIFF = {"X-Content-Type-Options": "nosniff"}


def _repo(request: Request) -> GeneratedVideoRepo:
    repo = getattr(request.app.state, "generated_video_repo", None)
    return cast(GeneratedVideoRepo, repo) if repo is not None else GeneratedVideoRepo()


def _maker(request: Request) -> async_sessionmaker[AsyncSession]:
    return cast("async_sessionmaker[AsyncSession]", request.app.state.session_maker)


def _blobs(request: Request) -> BlobStore:
    return cast(BlobStore, request.app.state.blob_store)


def _service(request: Request) -> VideoRenderService:
    service = getattr(request.app.state, "video_render", None)
    if service is None or not service.enabled:
        raise HTTPException(status_code=409, detail="video rendering is not configured")
    return cast(VideoRenderService, service)


async def _video(request: Request, owner: PrincipalInfo, video_id: str) -> GeneratedVideo:
    async with scoped_session(_maker(request), ctx_for(owner)) as session:
        row = await _repo(request).get(session, video_id)
    if row is None:
        raise HTTPException(status_code=404, detail="video not found")
    return row


@router.get("/{video_id}")
async def get_video(video_id: str, owner: OwnerDep, request: Request) -> dict[str, Any]:
    return video_status(await _video(request, owner, video_id))


async def _file(request: Request, sha: str | None, media_type: str, what: str) -> FileResponse:
    blobs = _blobs(request)
    if sha is None or not await blobs.exists(sha):
        raise HTTPException(status_code=404, detail=f"no {what}")
    return FileResponse(
        blobs.path_for(sha),
        media_type=media_type,
        headers={**_NOSNIFF, "Cache-Control": "private, max-age=300"},
    )


@router.get("/{video_id}/video")
async def serve_video(video_id: str, owner: OwnerDep, request: Request) -> FileResponse:
    row = await _video(request, owner, video_id)
    return await _file(
        request, row.blob_sha256 if row.status == "ready" else None, "video/mp4", "video"
    )


@router.get("/{video_id}/poster")
async def serve_poster(video_id: str, owner: OwnerDep, request: Request) -> FileResponse:
    row = await _video(request, owner, video_id)
    return await _file(request, row.poster_sha256, "image/jpeg", "poster")


@router.delete("/{video_id}", status_code=204)
async def delete_video(video_id: str, owner: OwnerDep, request: Request) -> Response:
    """Delete one video; a running render is stopped first. The blobs stay (keep-all), but the
    JShare link goes, unless another video still holds the same bytes."""
    ctx = ctx_for(owner)
    repo = _repo(request)
    row = await _video(request, owner, video_id)
    service = getattr(request.app.state, "video_render", None)
    if service is not None and row.status == "rendering":
        await cast(VideoRenderService, service).cancel(row.id)
    async with scoped_session(_maker(request), ctx) as session:
        removed = await repo.delete(session, video_id)
        still_held = row.blob_sha256 is not None and await repo.holds_blob(session, row.blob_sha256)
    if not removed:
        raise HTTPException(status_code=404, detail="video not found")
    if row.blob_sha256 is not None and not still_held:
        await jshare_store.delete_by_blob(_maker(request), ctx, row.blob_sha256, "video")
    return Response(status_code=204)


@router.post("/{video_id}/full-quality")
async def full_quality(video_id: str, owner: OwnerDep, request: Request) -> dict[str, Any]:
    """Render a draft again at `standard`, as a new video; its status comes back at once and
    the card polls it."""
    service = _service(request)
    row = await _video(request, owner, video_id)
    if row.quality != "draft":
        raise HTTPException(status_code=409, detail="this video is already full quality")
    try:
        made = await service.rerender(ctx_for(owner), video_id, quality="standard")
    except VideoProjectError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if made is None:
        raise HTTPException(status_code=404, detail="video not found")
    return video_status(made)


def _file_stem(title: str) -> str:
    stem = re.sub(r"[^\w]+", "-", title.strip().lower(), flags=re.UNICODE).strip("-_")
    return stem[:60].strip("-_") or "video"


@router.post("/{video_id}/share")
async def share_video(
    video_id: str, owner: OwnerDep, request: Request, settings: SettingsDep
) -> jshare_api.ShareItemOut:
    """Publish a video at its own JShare link, as a track is shared: the video's own bytes, no
    copy, and the same link again on a second share (JShare's advisory lock)."""
    row = await _video(request, owner, video_id)
    blobs = _blobs(request)
    if row.status != "ready" or row.blob_sha256 is None or not await blobs.exists(row.blob_sha256):
        raise HTTPException(status_code=409, detail="the video is not ready to share")
    base = await jshare_api.share_base(request, settings)
    item = await jshare_store.find_or_add(
        _maker(request),
        ctx_for(owner),
        slug=new_slug(),
        title=row.title or "Untitled video",
        kind="video",
        filename=f"{_file_stem(row.title)}.mp4",
        media_type="video/mp4",
        size_bytes=row.size_bytes or 0,
        blob_sha256=row.blob_sha256,
    )
    return jshare_api.item_out(item, base)
