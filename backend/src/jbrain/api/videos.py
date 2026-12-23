"""The owner's rendered videos (docs/plans/HTML_VIDEO_PLAN.md §6): status, the MP4 (to
stream, and to download at full quality), the poster, delete, a full-quality re-render of a
draft, and a JShare link. Also a narration line `video_assets` recorded, so the chat's card
and its Artifacts tile can play it.

Every route is `OwnerDep` on an RLS-scoped session over the owner-only `generated_videos`
table (rule 3), so another principal's id is a 404, never a 403. Bytes ride the BlobStore
(rule 2). The MP4 is a `FileResponse` (`blob_file`), so Starlette answers Range requests and
iOS can seek.
"""

from __future__ import annotations

import re
from typing import Any, cast

from fastapi import APIRouter, HTTPException, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain import blob_refs
from jbrain.api import jshare as jshare_api
from jbrain.api.blob_cache import blob_file
from jbrain.api.deps import OwnerDep, SettingsDep
from jbrain.api.notes import ctx_for
from jbrain.auth.service import PrincipalInfo
from jbrain.db.session import SessionContext, scoped_session
from jbrain.jshare import store as jshare_store
from jbrain.jshare.content import new_slug
from jbrain.models.video import GeneratedVideo, GeneratedVideoRepo, VideoAssetsRepo
from jbrain.storage import BlobStore
from jbrain.video.render import VideoProjectError, VideoRenderService
from jbrain.video.view import video_status

router = APIRouter(prefix="/videos")


def _repo(request: Request) -> GeneratedVideoRepo:
    repo = getattr(request.app.state, "generated_video_repo", None)
    return cast(GeneratedVideoRepo, repo) if repo is not None else GeneratedVideoRepo()


def _assets(request: Request) -> VideoAssetsRepo:
    repo = getattr(request.app.state, "video_assets_repo", None)
    return cast(VideoAssetsRepo, repo) if repo is not None else VideoAssetsRepo()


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


@router.get("/assets/{manifest_id}/narration/{name}")
async def serve_narration(
    manifest_id: str, name: str, owner: OwnerDep, request: Request
) -> Response:
    """One recorded narration line, by its manifest and its name there (`n1.wav`): never by
    digest, so only a line the owner's own manifest names is reachable. The manifest table
    is owner-only under RLS, so another principal's id is a 404."""
    async with scoped_session(_maker(request), ctx_for(owner)) as session:
        row = await _assets(request).get(session, manifest_id)
    lines = row.manifest.get("narration") if row is not None else None
    line = next((n for n in lines or [] if isinstance(n, dict) and n.get("name") == name), None)
    if line is None:
        raise HTTPException(status_code=404, detail="narration line not found")
    return await _file(request, line.get("sha256"), "audio/wav", "narration line")


@router.get("/{video_id}")
async def get_video(video_id: str, owner: OwnerDep, request: Request) -> dict[str, Any]:
    return video_status(await _video(request, owner, video_id))


@router.get("/{video_id}/strip")
async def get_strip(video_id: str, owner: OwnerDep, request: Request) -> dict[str, Any]:
    """The live card's frame rate and filmstrip while the render runs: backend-authored JPEG
    data URIs of the page at even times. Empty until the stills are taken and once this
    process no longer follows the render; the card asks until it has them, then stops."""
    row = await _video(request, owner, video_id)
    service = getattr(request.app.state, "video_render", None)
    strip = service.strip(row.id) if service is not None else None
    if strip is None:
        return {"fps": row.fps, "stills": []}
    return {"fps": strip.fps, "stills": [{"t": t, "src": src} for t, src in strip.stills]}


async def _file(
    request: Request, sha: str | None, media_type: str, what: str, *, filename: str | None = None
) -> Response:
    """A stored blob; with `filename`, as an attachment (Starlette encodes a non-ASCII name
    the RFC 6266 way)."""
    blobs = _blobs(request)
    if sha is None or not await blobs.exists(sha):
        raise HTTPException(status_code=404, detail=f"no {what}")
    # Not immutable: a lighter re-encode can replace a video's stream under the same id, and
    # a re-render its poster.
    return blob_file(
        request, blobs.path_for(sha), sha, media_type=media_type, immutable=False, filename=filename
    )


@router.get("/{video_id}/video")
async def serve_video(video_id: str, owner: OwnerDep, request: Request) -> Response:
    row = await _video(request, owner, video_id)
    return await _file(
        request, row.blob_sha256 if row.status == "ready" else None, "video/mp4", "video"
    )


@router.get("/{video_id}/download")
async def download_video(video_id: str, owner: OwnerDep, request: Request) -> Response:
    """The video as a file to keep: the render's full-quality original when the stream is a
    lighter re-encode of it, else the one file there is."""
    row = await _video(request, owner, video_id)
    if row.status != "ready":
        raise HTTPException(status_code=404, detail="no video")
    blobs = _blobs(request)
    sha = row.source_sha256
    if sha is None or not await blobs.exists(sha):
        sha = row.blob_sha256
    return await _file(request, sha, "video/mp4", "video", filename=f"{_file_stem(row.title)}.mp4")


@router.get("/{video_id}/poster")
async def serve_poster(video_id: str, owner: OwnerDep, request: Request) -> Response:
    row = await _video(request, owner, video_id)
    return await _file(request, row.poster_sha256, "image/jpeg", "poster")


@router.delete("/{video_id}", status_code=204)
async def delete_video(video_id: str, owner: OwnerDep, request: Request) -> Response:
    """Delete one video; a running render is stopped first. Its JShare link goes, and so do
    its files (the stream, the full-quality original, the poster), each unless something
    else on the box still holds the same bytes: another video, a chat attachment, a link."""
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
    await _free(request, ctx, (row.blob_sha256, row.source_sha256, row.poster_sha256))
    return Response(status_code=204)


async def _free(request: Request, ctx: SessionContext, shas: tuple[str | None, ...]) -> None:
    """Unlink a deleted video's blobs that nothing still references. Asked after the row and
    its link are gone, under the owner's context, which sees every domain (blob_refs), and
    under each blob's lock, so a render storing the same bytes cannot slip in between."""
    async with scoped_session(_maker(request), ctx) as session:
        await blob_refs.free_unreferenced(session, _blobs(request), shas)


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
    try:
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
            blobs=blobs,
        )
    except jshare_store.BlobGoneError as exc:
        # Deleted between the look above and the link.
        raise HTTPException(status_code=409, detail="the video is not ready to share") from exc
    return jshare_api.item_out(item, base)
