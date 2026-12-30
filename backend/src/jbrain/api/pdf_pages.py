"""The app's PDF viewer reads a PDF through these: its page layout, then each page as a
picture (jbrain.pdfpages has why pictures, and why each read runs in its own process). Callers
resolve the file under their own RLS-scoped lookup and pass its digest; nothing here takes a
digest from the client (invariant #3).

The layout and each page's picture are stored by the file's digest like a small version
(`pdf-layout`, `pdf-p<n>-<width>`), so a reopened PDF reads nothing twice, and both share the
small versions' encode slots, held until the read's process has exited, since a viewer
scrolling a long report asks for pages as fast as a dock asks for tiles. A file found wanting
is remembered, so a hostile PDF is read once, not once per page the viewer asks for.
"""

import json
import time
from collections import OrderedDict
from typing import cast

import structlog
from fastapi import HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel

from jbrain.api.blob_cache import IMMUTABLE, if_none_match
from jbrain.api.small_versions import PDF_MEDIA_TYPE, slots
from jbrain.pdfpages import (
    MAX_PAGES,
    PAGE_WIDTHS,
    PdfBusy,
    PdfLayout,
    PdfUnreadable,
    layout_isolated,
    render_isolated,
)
from jbrain.storage import BlobStore, DerivedStore

log = structlog.get_logger(__name__)

_LAYOUT_KIND = "pdf-layout"

# What a file was found wanting for, by digest (and by page for a picture): the reason the
# viewer shows, answered at once from then on. A read that only didn't finish (PdfBusy) is
# remembered for a while, so a file that draws forever isn't drawn again on every scroll, but
# not for good, since a busy box misses deadlines too. Capped, oldest out first.
_REMEMBERED = 4096
_BUSY_SECONDS = 600.0
_failures: "OrderedDict[str, tuple[str, float]]" = OrderedDict()


def _remember(key: str, reason: str, *, busy: bool) -> None:
    _failures[key] = (reason, time.monotonic() + _BUSY_SECONDS if busy else float("inf"))
    _failures.move_to_end(key)
    while len(_failures) > _REMEMBERED:
        _failures.popitem(last=False)


def _failure(key: str) -> str | None:
    got = _failures.get(key)
    if got is None:
        return None
    if got[1] < time.monotonic():
        del _failures[key]
        return None
    return got[0]


class PdfLayoutOut(BaseModel):
    pages: int
    # [width, height] in PDF points for each listed page (at most pdfpages.MAX_PAGES).
    sizes: list[list[float]]


def _must_be_pdf(media_type: str) -> None:
    if media_type != PDF_MEDIA_TYPE:
        raise HTTPException(status_code=404, detail="not a PDF")


def _store(request: Request) -> DerivedStore | None:
    return cast(DerivedStore | None, getattr(request.app.state, "derived_store", None))


async def _layout(request: Request, blobs: BlobStore, sha: str) -> PdfLayout:
    """The file's layout, read once in its own process and stored; raises PdfUnreadable."""
    if (known := _failure(sha)) is not None:
        raise PdfUnreadable(known)
    store = _store(request)
    cached = await store.get(sha, _LAYOUT_KIND) if store is not None else None
    if cached is None:
        async with slots(request, video=False):
            cached = await store.get(sha, _LAYOUT_KIND) if store is not None else None
            if cached is None:
                try:
                    layout = await layout_isolated(blobs.path_for(sha))
                except (PdfUnreadable, PdfBusy) as exc:
                    _remember(sha, str(exc), busy=isinstance(exc, PdfBusy))
                    log.info("pdf_layout.unreadable", reason=str(exc))
                    raise PdfUnreadable(str(exc)) from exc
                cached = json.dumps({"pages": layout.pages, "sizes": layout.sizes}).encode()
                if store is not None:
                    await store.put(sha, _LAYOUT_KIND, cached)
    raw = json.loads(cached)
    return PdfLayout(pages=int(raw["pages"]), sizes=tuple((w, h) for w, h in raw["sizes"]))


async def layout_response(
    request: Request, blobs: BlobStore, sha: str, media_type: str
) -> PdfLayoutOut:
    _must_be_pdf(media_type)
    if not await blobs.exists(sha):
        raise HTTPException(status_code=404, detail="file not found")
    try:
        layout = await _layout(request, blobs, sha)
    except PdfUnreadable as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return PdfLayoutOut(pages=layout.pages, sizes=[list(s) for s in layout.sizes])


async def page_response(
    request: Request, blobs: BlobStore, sha: str, media_type: str, page: int, width: int
) -> Response:
    """Page `page` (from 1) as a WebP `width` wide; 404 for a size or page there isn't."""
    _must_be_pdf(media_type)
    if width not in PAGE_WIDTHS or not 1 <= page <= MAX_PAGES:
        raise HTTPException(status_code=404, detail="no such page")
    kind = f"pdf-p{page}-{width}"
    etag = f'"{sha[:32]}-p{page}-{width}"'
    headers = {"X-Content-Type-Options": "nosniff", "ETag": etag, "Cache-Control": IMMUTABLE}
    if if_none_match(request, etag):
        return Response(status_code=304, headers=headers)
    store = _store(request)
    data = await store.get(sha, kind) if store is not None else None
    if data is None:
        key = f"{sha}-{kind}"
        known = _failure(sha) or _failure(key)
        if known is not None:
            raise HTTPException(status_code=404, detail=known)
        if not await blobs.exists(sha):
            raise HTTPException(status_code=404, detail="file not found")
        async with slots(request, video=False):
            data = await store.get(sha, kind) if store is not None else None
            if data is None:
                try:
                    data = await render_isolated(blobs.path_for(sha), page - 1, width)
                except (PdfUnreadable, PdfBusy) as exc:
                    _remember(key, str(exc), busy=isinstance(exc, PdfBusy))
                    log.info("pdf_page.unreadable", page=page, reason=str(exc))
                    raise HTTPException(status_code=404, detail=str(exc)) from exc
                if store is not None:
                    await store.put(sha, kind, data)
    return Response(data, media_type="image/webp", headers=headers)
