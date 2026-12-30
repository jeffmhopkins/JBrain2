"""Small versions of the pictures a chat or a list shows (docs/archive/MEDIA_CACHE_PLAN.md C2).

A phone photo is megabytes; the dock tile it fills needs tens of KB. Each small version is
made on the box the first time it is asked for, from the blob's own bytes, so files that
were on the box before this existed get one too with no backfill. It is stored by the
source blob's digest, so a restart never makes it again.

Callers resolve the source blob under their own RLS-scoped lookup and pass its digest
here; this module never takes a digest from the client, so it cannot cross the domain
firewall (invariant #3).
"""

import asyncio
from typing import cast

import structlog
from fastapi import HTTPException, Request
from fastapi.responses import Response

from jbrain.api.blob_cache import IMMUTABLE, if_none_match
from jbrain.media import FrameUnavailable, first_frame, gallery_thumbnail
from jbrain.pdfpages import PdfBusy, PdfUnreadable, render_isolated
from jbrain.storage import BlobStore, DerivedStore

log = structlog.get_logger(__name__)

#: A list tile (half a phone's width) and a chat card (its whole width), in device pixels.
#: Two widths and no more, so a phone holds at most two small copies of any one picture.
SMALL_WIDTHS = (640, 1280)

# Encodes are CPU-bound and a dock opening asks for dozens at once. A video's frame waits on
# ffmpeg for seconds, so videos queue apart and never hold up the photos beside them.
_ENCODES_AT_ONCE = 2

PDF_MEDIA_TYPE = "application/pdf"

#: A picture file past this is refused before it is read: a real photo is a few MB, and the
#: type was declared by the uploader, so a large "image/png" may be anything.
SMALL_MAX_SOURCE_BYTES = 50 * 1024 * 1024

#: Pillow decoders a small version may use: the photo and render formats the box takes, never
#: one of Pillow's rarer plugins. (A phone's MPO photo opens through the JPEG decoder.)
_FORMATS = ("JPEG", "PNG", "WEBP", "BMP", "TIFF")

# Digests whose file has no small version: refused at once from then on, not decoded again on
# every tile retry. Only a file found wanting is remembered, never a busy or broken box.
# Digests only, so a few KB at most.
_unmakeable: set[str] = set()


def slots(request: Request, video: bool) -> asyncio.Semaphore:
    # On app.state rather than at import: a semaphore binds to the loop that first waits on
    # it, and each app (each test client) runs its own loop.
    name = "small_version_video_slots" if video else "small_version_slots"
    slots = getattr(request.app.state, name, None)
    if slots is None:
        slots = asyncio.Semaphore(_ENCODES_AT_ONCE)
        setattr(request.app.state, name, slots)
    return cast(asyncio.Semaphore, slots)


def can_have_small(media_type: str) -> bool:
    # A GIF is left whole: a still of it would stop its animation, and GIFs are small.
    if media_type == "image/gif":
        return False
    # A PDF's small version is its first page, so its tile and card show the document.
    return media_type == PDF_MEDIA_TYPE or media_type.startswith(("image/", "video/"))


async def _make(blobs: BlobStore, sha: str, media_type: str, width: int) -> bytes | None:
    """The small version, or None when the file has none. Raises `FrameUnavailable` when the
    box couldn't make one this time."""
    if media_type == PDF_MEDIA_TYPE:
        try:
            # In its own bounded process: the file may be hostile (jbrain.pdfpages).
            return await render_isolated(blobs.path_for(sha), 0, width)
        except PdfUnreadable:
            return None
        except PdfBusy as exc:
            # Not the file's fault for sure: asked again on the next open, never remembered.
            raise FrameUnavailable(str(exc)) from exc
    if media_type.startswith("video/"):
        frame = await first_frame(blobs.path_for(sha))
        if frame is None:
            return None
        return await asyncio.to_thread(gallery_thumbnail, frame, width=width, crop=False)
    path = blobs.path_for(sha)
    if (await asyncio.to_thread(path.stat)).st_size > SMALL_MAX_SOURCE_BYTES:
        return None
    data = await blobs.get(sha)
    return await asyncio.to_thread(
        gallery_thumbnail, data, width=width, crop=False, formats=_FORMATS
    )


async def small_response(
    request: Request, blobs: BlobStore, sha: str, media_type: str, width: int
) -> Response:
    """The small WebP of blob `sha`, `width` wide at most; 404 when it has none (not a
    picture or a video, or bytes that won't decode), so a tile keeps its glyph card."""
    if width not in SMALL_WIDTHS:
        raise HTTPException(status_code=404, detail="no such size")
    if not can_have_small(media_type):
        raise HTTPException(status_code=404, detail="no small version")
    kind = f"small-{width}"
    etag = f'"{sha[:32]}-s{width}"'
    headers = {"X-Content-Type-Options": "nosniff", "ETag": etag, "Cache-Control": IMMUTABLE}
    if if_none_match(request, etag):
        return Response(status_code=304, headers=headers)
    store = cast(DerivedStore | None, getattr(request.app.state, "derived_store", None))
    data = await store.get(sha, kind) if store is not None else None
    if data is None:
        key = f"{sha}-{width}"
        if key in _unmakeable or not await blobs.exists(sha):
            raise HTTPException(status_code=404, detail="no small version")
        async with slots(request, media_type.startswith("video/")):
            data = await store.get(sha, kind) if store is not None else None
            if data is None:
                try:
                    data = await _make(blobs, sha, media_type, width)
                except FrameUnavailable as exc:
                    # Asked again on the next open; the tile shows its fallback meanwhile.
                    raise HTTPException(status_code=503, detail="try again later") from exc
                if data is None:
                    _unmakeable.add(key)
                    log.info("small_version.unmakeable", media_type=media_type)
                    raise HTTPException(status_code=404, detail="no small version")
                if store is not None:
                    await store.put(sha, kind, data)
    return Response(data, media_type="image/webp", headers=headers)
