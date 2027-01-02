"""Downscale oversized images before they reach a vision model.

A phone photo (several thousand px per side) becomes thousands of vision tokens:
slow to encode and enough to overflow a modest context window, which is what
wedged local OCR into a timeout/retry loop. Capping the long side keeps text
legible for OCR while cutting the token count sharply. Decode failures fall open
— the original bytes pass through untouched so a format Pillow can't read still
reaches the model.
"""

from __future__ import annotations

import hashlib
import io
import threading
from collections import OrderedDict

import pymupdf
import structlog
from PIL import Image, ImageOps

log = structlog.get_logger()

# Long-side cap: large enough that document text stays readable, small enough
# that a 4000px photo stops producing thousands of image tokens.
MAX_SIDE = 2048
# Re-encode quality — high enough to preserve OCR legibility.
JPEG_QUALITY = 90
# Rasterization DPI for a scanned PDF page: high enough that small lab-table type
# survives OCR, low enough to stay under the vision size cap after downscaling.
PDF_RENDER_DPI = 200

# Ceilings on what one document may rasterize into memory at once. The INPUT is already
# capped (`ocr.MAX_OCR_BYTES`, 8 MiB) but the expansion from it is not bounded by anything:
# a scanned PDF is CCITT-G4/JBIG2, so 8 MiB is routinely 500-2000 pages, and at 200 DPI a
# letter page is 1700x2200 — an ~11 MiB pixmap that retains as a ~0.5-3 MiB PNG. Every page
# was held until the whole document finished, so the peak was pages x that, in the worker,
# which has no `mem_limit` and shares the unified pool with up to ~91 GB of resident models.
# earlyoom would not even have helped: it is told to `--prefer ^llama-server$`, so the OS
# backstop kills a MODEL rather than the runaway rasterizer.
#
# Both bounds, not one: a page cap alone still admits a few enormous pages, and a byte cap
# alone still walks a thousand of them. Truncating beats refusing — OCR of the first pages of
# a huge scan is worth more than nothing — but it is LOGGED, because silently reading half a
# document is the kind of thing that should never be discovered from a wrong answer.
MAX_PDF_PAGES = 200
MAX_PDF_RASTER_BYTES = 512 * 1024 * 1024


def pdf_page_images(data: bytes) -> list[bytes]:
    """Render each page of a (scanned, text-less) PDF to PNG bytes for vision OCR.

    The one PDF-page rasterizer in the codebase (the text path uses `get_text`).
    Synchronous CPU work — the caller runs it off the event loop. An unreadable
    PDF yields no pages rather than raising, so a corrupt attachment degrades to
    'no OCR text' instead of failing the import batch.

    Bounded by `MAX_PDF_PAGES` and `MAX_PDF_RASTER_BYTES`: a document past either stops
    there and reports how far it got."""
    pages: list[bytes] = []
    total = 0
    stopped_at: int | None = None
    try:
        with pymupdf.open(stream=data, filetype="pdf") as doc:
            page_count = doc.page_count
            # Indexed rather than `enumerate(doc)`: pymupdf's Document is subscriptable but
            # not typed as Iterable, so iterating it directly fails the typecheck.
            for index in range(page_count):
                if index >= MAX_PDF_PAGES or total >= MAX_PDF_RASTER_BYTES:
                    stopped_at = index
                    break
                png = doc[index].get_pixmap(dpi=PDF_RENDER_DPI).tobytes("png")
                total += len(png)
                pages.append(png)
    except Exception as exc:  # noqa: BLE001 — a bad scan must not fail the batch
        log.info("vision.pdf_rasterize_skipped", error=str(exc))
        return pages
    if stopped_at is not None:
        log.warning(
            "vision.pdf_rasterize_truncated",
            rendered=stopped_at,
            page_count=page_count,
            bytes_rendered=total,
        )
    return pages


def pdf_pages_without_text(data: bytes) -> tuple[list[tuple[int, bytes]], int, int, int]:
    """The pages among the first `MAX_PDF_PAGES` that carry no text of their own, each as
    `(page number, PNG)` for OCR, with how many pages do carry text, how many without were past
    the raster byte cap, and the file's page count.
    A PDF with a text layer needs OCR only where it has none (a scanned insert, a figure); the
    rest is read exactly by the agent's `read_pdf`. Same ceilings and posture as
    `pdf_page_images`; an unreadable PDF yields nothing."""
    pages: list[tuple[int, bytes]] = []
    with_text = 0
    skipped = 0
    total = 0
    raster = 0
    try:
        with pymupdf.open(stream=data, filetype="pdf") as doc:
            total = doc.page_count
            for index in range(min(total, MAX_PDF_PAGES)):
                page = doc[index]
                if page.get_text("text").strip():  # type: ignore[no-untyped-call]
                    with_text += 1
                    continue
                if raster >= MAX_PDF_RASTER_BYTES:
                    skipped += 1
                    continue
                png = page.get_pixmap(dpi=PDF_RENDER_DPI).tobytes("png")
                raster += len(png)
                pages.append((index + 1, png))
    except Exception as exc:  # noqa: BLE001 — a bad file reads as no pages, as above
        log.info("vision.pdf_rasterize_skipped", error=str(exc))
    return pages, with_text, skipped, total


def downscale_for_vision(data: bytes, media_type: str) -> tuple[bytes, str]:
    """Return (possibly smaller) image bytes + media type for a vision call.

    No-op (returns the input unchanged) when the image is already within
    `MAX_SIDE` or can't be decoded."""
    try:
        with Image.open(io.BytesIO(data)) as img:
            img = ImageOps.exif_transpose(img)  # honor camera rotation before measuring
            width, height = img.size
            if max(width, height) <= MAX_SIDE:
                return upright_for_model(data, media_type)
            scale = MAX_SIDE / max(width, height)
            resized = img.resize(
                (max(1, round(width * scale)), max(1, round(height * scale))),
                Image.Resampling.LANCZOS,
            )
            if resized.mode not in ("RGB", "L"):
                resized = resized.convert("RGB")
            buf = io.BytesIO()
            resized.save(buf, format="JPEG", quality=JPEG_QUALITY)
    except Exception as exc:  # noqa: BLE001 — incl. a decompression bomb; fall open
        log.info("vision.downscale_skipped", media_type=media_type, error=str(exc))
        return data, media_type
    return buf.getvalue(), "image/jpeg"


_EXIF_ORIENTATION = 0x0112
# The tag values that name an actual rotation or flip; anything else (0, 1, junk) is upright.
_ROTATED = range(2, 9)
# Re-encoded images are remembered by content hash: an anchored photo is sent again on
# every later turn of its chat, and redoing the decode-rotate-encode each time would cost
# seconds per turn in a photo-heavy chat.
_UPRIGHT_CACHE_SIZE = 64
# None records "already upright, send as is": a PNG's EXIF read decodes the whole image,
# so the verdict is worth remembering as much as a re-encode.
_upright_cache: OrderedDict[bytes, tuple[bytes, str] | None] = OrderedDict()
_upright_lock = threading.Lock()


def upright_for_model(data: bytes, media_type: str) -> tuple[bytes, str]:
    """The image with its EXIF rotation applied, for a model that reads raw pixels.

    A phone photo is often stored sideways with an orientation tag that every browser
    honors and no vision encoder does (llama.cpp's loader ignores EXIF), so the owner saw
    the shelf upright while jerv saw it on its side and spent minutes reasoning about which
    shelf was the bottom one. Untagged or already-upright bytes pass through unchanged, and
    the re-encode is deterministic, so a history-anchored image still matches the cached
    prefix turn over turn. A rotated image is also capped at `MAX_SIDE`, since it is being
    re-encoded anyway. Any decode failure (a decompression bomb, malformed EXIF) falls open
    to the original bytes: this runs on every turn's history, so raising here would break
    the chat for good."""
    key = hashlib.sha256(data).digest()
    with _upright_lock:
        if key in _upright_cache:
            _upright_cache.move_to_end(key)
            hit = _upright_cache[key]
            return (data, media_type) if hit is None else hit
    try:
        with Image.open(io.BytesIO(data)) as img:
            if img.getexif().get(_EXIF_ORIENTATION, 1) not in _ROTATED:
                _remember(key, None)
                return data, media_type
            upright = ImageOps.exif_transpose(img)
            width, height = upright.size
            if max(width, height) > MAX_SIDE:
                scale = MAX_SIDE / max(width, height)
                upright = upright.resize(
                    (max(1, round(width * scale)), max(1, round(height * scale))),
                    Image.Resampling.LANCZOS,
                )
            buf = io.BytesIO()
            _flatten(upright).save(buf, format="JPEG", quality=JPEG_QUALITY)
    except Exception as exc:  # noqa: BLE001 — a bad image must not fail the turn
        log.info("vision.upright_skipped", media_type=media_type, error=str(exc))
        return data, media_type
    result = (buf.getvalue(), "image/jpeg")
    _remember(key, result)
    return result


def _remember(key: bytes, result: tuple[bytes, str] | None) -> None:
    with _upright_lock:
        _upright_cache[key] = result
        while len(_upright_cache) > _UPRIGHT_CACHE_SIZE:
            _upright_cache.popitem(last=False)


def _flatten(img: Image.Image) -> Image.Image:
    """RGB or L for JPEG; transparency goes onto white so dark-on-clear text stays legible."""
    if img.mode in ("RGB", "L"):
        return img
    rgba = img.convert("RGBA")
    sheet = Image.new("RGB", rgba.size, "white")
    sheet.paste(rgba, mask=rgba.getchannel("A"))
    return sheet
