"""Profile-image helpers (Phase-6 profile-image chain): size cap + magic-byte sniffing.

Uploaded image bytes are content-addressed in the blob store (sha256) and served back by
`FileResponse`. We never trust the client's `Content-Type`: the media type is derived from the
bytes' magic number both to reject non-images on upload and to label the response on serve.
"""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from pathlib import Path
from typing import cast

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.api.deps import OwnerDep, owner_only
from jbrain.api.notes import ctx_for
from jbrain.api.small_versions import small_response
from jbrain.db.session import scoped_session
from jbrain.media import GALLERY_THUMB_WIDTH, gallery_thumbnail
from jbrain.models.images import GeneratedImage, GeneratedImageRepo
from jbrain.storage import BlobStore

# A profile image is small; cap well below the 100MB attachment limit.
MAX_IMAGE_BYTES = 10 * 1024 * 1024


def sniff_image_type(header: bytes) -> str | None:
    """The image media type implied by the leading magic bytes, or None when unrecognized."""
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if header.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if header.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if header[:4] == b"RIFF" and header[8:12] == b"WEBP":
        return "image/webp"
    return None


def sniff_path(path: Path) -> str:
    """Sniff a stored blob's media type from its first bytes (octet-stream fallback)."""
    try:
        with path.open("rb") as fh:
            return sniff_image_type(fh.read(16)) or "application/octet-stream"
    except OSError:
        return "application/octet-stream"


# Generated images are owner-only chat artifacts (Wave G2). The gate is the OwnerDep
# *and* RLS: a non-owner is refused at the dependency, and the owner-only `generated_images`
# policy means a row a query can't see is simply absent — a missing/forbidden row is one
# clean 404, never a 403 that would confirm an id exists.
generated_router = APIRouter(prefix="/images/generated", dependencies=[Depends(owner_only)])

# A row's id names one set of bytes forever (rows are never updated, an edit is a new row), so
# the phone may keep what it fetched: reopening the gallery then downloads nothing. `private`
# keeps the owner-only bytes out of any shared cache between the phone and the box (the
# phone's own cache keeps them past a sign-out, fine for the one owner's device).
_IMMUTABLE_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "private, max-age=31536000, immutable",
}

# Thumbnails are made on demand and kept in memory by blob digest; a restart only costs the
# next gallery open a re-encode. Bounded by bytes (~40 KB a tile, so a few thousand tiles).
_THUMB_CACHE_BYTES = 128 * 1024 * 1024
_thumb_cache: OrderedDict[str, bytes] = OrderedDict()
_thumb_cache_size = 0
# Decoding a 20-megapixel photo is CPU-heavy; two at a time keeps a gallery scroll from
# starving every other request of the API's cores.
_THUMB_ENCODES_AT_ONCE = 2


def _thumb_slots(request: Request) -> asyncio.Semaphore:
    # On app.state rather than at import: a semaphore binds to the loop that first waits on
    # it, and each app (each test client) runs its own loop.
    slots = getattr(request.app.state, "gallery_thumb_slots", None)
    if slots is None:
        slots = asyncio.Semaphore(_THUMB_ENCODES_AT_ONCE)
        request.app.state.gallery_thumb_slots = slots
    return cast(asyncio.Semaphore, slots)


def _thumb_cached(sha: str) -> bytes | None:
    data = _thumb_cache.get(sha)
    if data is not None:
        _thumb_cache.move_to_end(sha)
    return data


# Blobs that wouldn't make a thumbnail: served as they are from then on, without reading and
# failing to decode them again on every tile retry. Digests only, so a few KB at most.
_thumb_undecodable: set[str] = set()


def _thumb_remember(sha: str, data: bytes) -> None:
    global _thumb_cache_size
    if sha in _thumb_cache:
        return
    _thumb_cache[sha] = data
    _thumb_cache_size += len(data)
    while _thumb_cache_size > _THUMB_CACHE_BYTES and _thumb_cache:
        _, dropped = _thumb_cache.popitem(last=False)
        _thumb_cache_size -= len(dropped)


def _get_generated_repo(request: Request) -> GeneratedImageRepo:
    return cast(GeneratedImageRepo, request.app.state.generated_image_repo)


def _get_blob_store(request: Request) -> BlobStore:
    return cast(BlobStore, request.app.state.blob_store)


def _get_session_maker(request: Request) -> async_sessionmaker[AsyncSession]:
    return cast("async_sessionmaker[AsyncSession]", request.app.state.session_maker)


@generated_router.get("/{image_id}")
async def serve_generated_image(image_id: str, owner: OwnerDep, request: Request) -> FileResponse:
    """Serve a generated image's bytes by id. Owner-gated; the lookup runs on the owner's
    RLS-scoped session, so a row the owner can't see is a 404. The media type is sniffed
    from the bytes — a stored content-type is never trusted."""
    repo = _get_generated_repo(request)
    blobs = _get_blob_store(request)
    async with scoped_session(_get_session_maker(request), ctx_for(owner)) as session:
        row: GeneratedImage | None = await repo.get(session, image_id)
    if row is None or not await blobs.exists(row.blob_sha256):
        raise HTTPException(status_code=404, detail="generated image not found")
    path = blobs.path_for(row.blob_sha256)
    # nosniff: served inline with a magic-byte-derived type, so the browser must not re-sniff
    # a chameleon file (image header + executable tail) into something it would run.
    return FileResponse(path, media_type=sniff_path(path), headers=_IMMUTABLE_HEADERS)


@generated_router.get("/{image_id}/thumb")
async def serve_generated_image_thumb(image_id: str, owner: OwnerDep, request: Request) -> Response:
    """A small WebP of a generated image for the gallery grid, which otherwise pulls every
    render at full size at once and loses dozens to a single dropped connection. Owner-gated
    and RLS-scoped exactly like the full-size route; bytes that won't decode are served as
    they are, so a tile never breaks where the full image would have shown."""
    repo = _get_generated_repo(request)
    blobs = _get_blob_store(request)
    async with scoped_session(_get_session_maker(request), ctx_for(owner)) as session:
        row: GeneratedImage | None = await repo.get(session, image_id)
    if row is None or not await blobs.exists(row.blob_sha256):
        raise HTTPException(status_code=404, detail="generated image not found")
    sha = row.blob_sha256
    thumb = _thumb_cached(sha)
    if thumb is None and sha not in _thumb_undecodable:
        async with _thumb_slots(request):
            thumb = _thumb_cached(sha)
            if thumb is None and sha not in _thumb_undecodable:
                thumb = await asyncio.to_thread(gallery_thumbnail, await blobs.get(sha))
                if thumb is None:
                    _thumb_undecodable.add(sha)
                else:
                    _thumb_remember(sha, thumb)
    if thumb is None:
        path = blobs.path_for(sha)
        return FileResponse(path, media_type=sniff_path(path), headers=_IMMUTABLE_HEADERS)
    return Response(
        thumb,
        media_type="image/webp",
        headers={**_IMMUTABLE_HEADERS, "ETag": f'"{sha[:32]}-w{GALLERY_THUMB_WIDTH}"'},
    )


@generated_router.get("/{image_id}/small/{width}")
async def serve_generated_image_small(
    image_id: str, width: int, owner: OwnerDep, request: Request
) -> Response:
    """The uncropped small version a chat card or the Artifacts dock shows; the full render
    loads only when the picture is opened. Owner-gated and RLS-scoped like the full route."""
    repo = _get_generated_repo(request)
    blobs = _get_blob_store(request)
    async with scoped_session(_get_session_maker(request), ctx_for(owner)) as session:
        row: GeneratedImage | None = await repo.get(session, image_id)
    if row is None or not await blobs.exists(row.blob_sha256):
        raise HTTPException(status_code=404, detail="generated image not found")
    # Every render is a still; its stored type isn't trusted, and the encoder sniffs anyway.
    return await small_response(request, blobs, row.blob_sha256, "image/*", width)


# A static `/source` suffix under the same `{image_id}` path. FastAPI matches the more specific
# route first, so this never shadows (nor is shadowed by) the bare `/{image_id}` serve route above.
@generated_router.get("/{image_id}/source")
async def serve_generated_image_source(
    image_id: str, owner: OwnerDep, request: Request
) -> FileResponse:
    """Serve an *edit's* source ("before") image by the edit's id — the chat view's before/after.
    Owner-gated and RLS-scoped exactly like the result route. A non-edit generation has no source
    (`source_sha256` is NULL), so a generate row — like a missing row or a vanished blob — is a 404,
    never a 403. The media type is sniffed from the bytes; a stored type is never trusted."""
    repo = _get_generated_repo(request)
    blobs = _get_blob_store(request)
    async with scoped_session(_get_session_maker(request), ctx_for(owner)) as session:
        row: GeneratedImage | None = await repo.get(session, image_id)
    if row is None or row.source_sha256 is None or not await blobs.exists(row.source_sha256):
        raise HTTPException(status_code=404, detail="generated image source not found")
    path = blobs.path_for(row.source_sha256)
    return FileResponse(path, media_type=sniff_path(path), headers=_IMMUTABLE_HEADERS)
