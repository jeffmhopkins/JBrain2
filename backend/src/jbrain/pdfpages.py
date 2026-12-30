"""A PDF's pages as pictures, for the app's PDF viewer (owner, 2026-12-30: "a native in app
view").

Why pictures from the box rather than a PDF engine in the PWA: Android's browser doesn't show
a PDF at all (it downloads it), and pdf.js would put a megabyte of parser in front of every
owner device to read a file the box can already read. PyMuPDF is pinned for ingest, so a page
here is one render in a thread, and the viewer is plain lazy <img> tags that the media cache
keeps like any other picture.

Pure: a path in, bytes out. No DB and no network; callers resolve the file under their own
RLS-scoped lookup (invariant #3) and pass its blob path.
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import Path

import pymupdf
from PIL import Image

#: The page widths the viewer asks for, in device pixels: a phone at fit width, and zoomed in.
PAGE_WIDTHS = (1280, 2560)
#: The pages a layout lists. A longer file still opens; the viewer says it shows the first ones.
MAX_PAGES = 500
#: A file past this is refused unread: a PDF this big is scans, and the box has better uses
#: for a render thread than rasterizing them on a phone's scroll.
MAX_SOURCE_BYTES = 200 * 1024 * 1024
#: A page's picture, past which a wide or tall sheet (a poster, a receipt roll) is drawn
#: smaller than asked rather than as a gigapixel bitmap.
MAX_PAGE_PIXELS = 24_000_000
_WEBP_QUALITY = 82


class PdfUnreadable(ValueError):
    """The file is not a PDF this can open, or the page doesn't exist."""


@dataclass(frozen=True)
class PdfLayout:
    #: The file's whole page count.
    pages: int
    #: (width, height) of each listed page in PDF points, rotation applied: the viewer holds
    #: each page's box at its own shape before its picture loads.
    sizes: tuple[tuple[float, float], ...]


def _open(path: Path) -> pymupdf.Document:
    if path.stat().st_size > MAX_SOURCE_BYTES:
        raise PdfUnreadable("too large to show")
    try:
        doc = pymupdf.open(path, filetype="pdf")
    except Exception as exc:  # noqa: BLE001 - MuPDF raises its own types for a bad file
        raise PdfUnreadable("not a readable PDF") from exc
    if doc.needs_pass:
        doc.close()
        raise PdfUnreadable("the PDF is password-protected")
    return doc


def pdf_layout(path: Path) -> PdfLayout:
    with _open(path) as doc:
        sizes = tuple(
            (round(page.rect.width, 2), round(page.rect.height, 2))
            for page in (doc[i] for i in range(min(doc.page_count, MAX_PAGES)))
        )
        return PdfLayout(pages=int(doc.page_count), sizes=sizes)


def render_page(path: Path, index: int, width: int) -> bytes:
    """Page `index` (from 0) as a WebP `width` device pixels wide, never past
    `MAX_PAGE_PIXELS`. White behind it: a PDF page with no fill of its own is paper."""
    with _open(path) as doc:
        if not 0 <= index < min(doc.page_count, MAX_PAGES):
            raise PdfUnreadable("no such page")
        page = doc[index]
        rect = page.rect
        if rect.width <= 0 or rect.height <= 0:
            raise PdfUnreadable("the page has no size")
        zoom = width / rect.width
        if rect.width * rect.height * zoom * zoom > MAX_PAGE_PIXELS:
            zoom = (MAX_PAGE_PIXELS / (rect.width * rect.height)) ** 0.5
        try:
            pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
        except Exception as exc:  # noqa: BLE001 - a broken page stream
            raise PdfUnreadable("the page would not draw") from exc
        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    buf = io.BytesIO()
    img.save(buf, format="WEBP", quality=_WEBP_QUALITY, method=4)
    return buf.getvalue()
