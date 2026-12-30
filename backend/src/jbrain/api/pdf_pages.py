"""The app's PDF viewer reads a PDF through these: its page layout, then each page as a
picture (jbrain.pdfpages has why pictures). Callers resolve the file under their own RLS-scoped
lookup and pass its digest; nothing here takes a digest from the client (invariant #3).

A page's picture is stored by the file's digest like a small version (`pdf-p<n>-<width>`), so
a reopened PDF draws nothing twice, and it shares the small versions' encode slots, since a
viewer scrolling a long report asks for pages as fast as a dock asks for tiles.
"""

import asyncio
from typing import cast

import structlog
from fastapi import HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel

from jbrain.api.blob_cache import IMMUTABLE, if_none_match
from jbrain.api.small_versions import PDF_MEDIA_TYPE, slots
from jbrain.pdfpages import PAGE_WIDTHS, PdfUnreadable, pdf_layout, render_page
from jbrain.storage import BlobStore, DerivedStore

log = structlog.get_logger(__name__)

# MuPDF has no deadline of its own; a page that takes longer than this is a hostile or broken
# file, answered as one while its thread finishes behind the response.
_RENDER_SECONDS = 30.0


class PdfLayoutOut(BaseModel):
    pages: int
    # [width, height] in PDF points for each listed page (at most pdfpages.MAX_PAGES).
    sizes: list[list[float]]


def _must_be_pdf(media_type: str) -> None:
    if media_type != PDF_MEDIA_TYPE:
        raise HTTPException(status_code=404, detail="not a PDF")


async def layout_response(blobs: BlobStore, sha: str, media_type: str) -> PdfLayoutOut:
    _must_be_pdf(media_type)
    if not await blobs.exists(sha):
        raise HTTPException(status_code=404, detail="file not found")
    try:
        layout = await asyncio.wait_for(
            asyncio.to_thread(pdf_layout, blobs.path_for(sha)), _RENDER_SECONDS
        )
    except PdfUnreadable as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except TimeoutError as exc:
        raise HTTPException(status_code=422, detail="the PDF took too long to read") from exc
    return PdfLayoutOut(pages=layout.pages, sizes=[list(s) for s in layout.sizes])


async def page_response(
    request: Request, blobs: BlobStore, sha: str, media_type: str, page: int, width: int
) -> Response:
    """Page `page` (from 1) as a WebP `width` wide; 404 for a size or page there isn't."""
    _must_be_pdf(media_type)
    if width not in PAGE_WIDTHS or page < 1:
        raise HTTPException(status_code=404, detail="no such page")
    kind = f"pdf-p{page}-{width}"
    etag = f'"{sha[:32]}-p{page}-{width}"'
    headers = {"X-Content-Type-Options": "nosniff", "ETag": etag, "Cache-Control": IMMUTABLE}
    if if_none_match(request, etag):
        return Response(status_code=304, headers=headers)
    store = cast(DerivedStore | None, getattr(request.app.state, "derived_store", None))
    data = await store.get(sha, kind) if store is not None else None
    if data is None:
        if not await blobs.exists(sha):
            raise HTTPException(status_code=404, detail="file not found")
        async with slots(request, video=False):
            data = await store.get(sha, kind) if store is not None else None
            if data is None:
                try:
                    data = await asyncio.wait_for(
                        asyncio.to_thread(render_page, blobs.path_for(sha), page - 1, width),
                        _RENDER_SECONDS,
                    )
                except PdfUnreadable as exc:
                    raise HTTPException(status_code=404, detail=str(exc)) from exc
                except TimeoutError as exc:
                    log.info("pdf_page.slow", page=page)
                    raise HTTPException(status_code=422, detail="the page took too long") from exc
                if store is not None:
                    await store.put(sha, kind, data)
    return Response(data, media_type="image/webp", headers=headers)
