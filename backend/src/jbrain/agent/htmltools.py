"""HTML page rendering for the one figure tool: the page constants and picture inlining.

`render_html` lived here until FIGURE_TOOL_PLAN folded it into `canvas` as the PAGE
figure (`agent/drawtools.py`, `draw/page.py`). What a page is stays what that tool made
it, and these constants are why a card looks the same:

- It renders OPAQUE on a themed ground — a transparent PNG gets flattened onto an
  unknown colour somewhere downstream, and light text on it disappears.
- It renders at 2x, so type survives the downscale every vision path applies.
- `docs/reference/DESIGN.md` keeps the tool-view registry closed and bars
  model-authored markup, URLs and colour from the DOM; a rendered image is not DOM, so
  the expressiveness costs the PWA nothing.

The renderer has no network, so `jbrain-image:<id>` refs in the markup are inlined here,
under the session's RLS scope, before the sidecar sees the page.
"""

from __future__ import annotations

import asyncio
import base64
import io
import re
from typing import cast

import structlog
from PIL import Image, ImageOps
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.agent.attachments import TurnAttachmentRepo
from jbrain.agent.chat_images import (
    _CREW_MISS,
    CrewReach,
    resolve_source,
)
from jbrain.db.session import SessionContext, scoped_session
from jbrain.htmlrender import (
    MAX_HTML_BYTES,
)
from jbrain.models.images import GeneratedImage, GeneratedImageRepo
from jbrain.storage import BlobStore

log = structlog.get_logger()

PROVENANCE_HTML = "html"

# Rendered at 2x. The owner reads the card on a phone, where 1x type is soft, and every
# vision path downscales to a 2048px long side before the model sees it — rendering at
# 2x is what leaves small type still legible on the far side of that resize.
RENDER_SCALE = 2.0

# CSS-pixel layout width. 900 is a comfortable measure for a card of prose or a table
# and lands at 1800px of image, which is inside the vision downscale with room to spare.
DEFAULT_WIDTH = 900
MIN_WIDTH = 240
MAX_WIDTH = 1600

# The gutter the PAGE owns (sidecar-side `pad`), so a card does not need its own padded
# outer <div>. That wrapper is exactly how a render grows a second visible edge inside
# the app's image card, which is the "frame inside a frame" this default exists to stop.
DEFAULT_PAD = 28
MAX_PAD = 120
# The narrowest content box a gutter may leave behind — roughly a readable phrase.
MIN_CONTENT_WIDTH = 160

# `jbrain-image:<image_id>` in the markup (an <img src>, a CSS url()) names a chat image —
# a generate_image picture under exact HTML text is the point (klein cannot draw text).
# The renderer has no network, so each is inlined as a data: URI here, re-encoded to a
# bounded size so a few pictures fit the sidecar's request cap.
_IMAGE_REF = re.compile(
    r"jbrain-image:([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})"
)
MAX_INLINE_IMAGES = 4
_INLINE_LONG_SIDE = 1600
_INLINE_JPEG_QUALITY = 85


class InlinedHtml:
    __slots__ = ("error", "html")

    def __init__(self, html: str, error: str = "") -> None:
        self.html = html
        self.error = error


async def inline_image_refs(
    html: str,
    session_ctx: SessionContext,
    *,
    maker: async_sessionmaker[AsyncSession],
    images: GeneratedImageRepo,
    blobs: BlobStore,
    attachments: TurnAttachmentRepo | None = None,
    agent_session_id: str | None = None,
    reach: CrewReach | None = None,
) -> InlinedHtml:
    """Swap each `jbrain-image:<id>` for its bytes as a data: URI (RLS-scoped lookup:
    an id from another owner, or a guess, is a clean miss the model can correct). Shared
    by canvas pages and photo html blocks, which both render with no network.

    An id that is no chat image is tried as a photo the owner attached to this chat, read
    under the session's attachment context exactly as analyze_image reads one, so "put a
    title on my photo" is one page rather than a detour through edit_image or a canvas."""
    ids = list(dict.fromkeys(m.lower() for m in _IMAGE_REF.findall(html)))
    if not ids:
        return InlinedHtml(html)
    if len(ids) > MAX_INLINE_IMAGES:
        return InlinedHtml(
            html, f"At most {MAX_INLINE_IMAGES} jbrain-image references in one render."
        )
    uris: dict[str, str] = {}
    rows: dict[str, GeneratedImage | None] = dict.fromkeys(ids)
    if reach is None:
        async with scoped_session(maker, session_ctx) as session:
            rows = {i: await images.get(session, i) for i in ids}
    elif reach.chat is not None:
        # A child's page places only what its crew made or was handed (§4.3).
        chat = reach.chat
        async with scoped_session(maker, session_ctx) as session:
            rows = {
                i: await images.get_in_crew(session, i, chat=chat, granted=reach.images)
                for i in ids
            }
    for image_id, row in rows.items():
        if row is not None:
            try:
                data = await blobs.get(row.blob_sha256)
            except FileNotFoundError:
                return InlinedHtml(html, f"Image {image_id} is no longer readable.")
        else:
            attached = (
                await resolve_source(
                    "",
                    image_id,
                    session_ctx=session_ctx,
                    agent_session_id=agent_session_id,
                    blobs=blobs,
                    repo=images,
                    attachments=attachments,
                    maker=maker,
                    reach=reach,
                )
                if attachments is not None
                else None
            )
            if not isinstance(attached, tuple) and reach is not None:
                return InlinedHtml(html, f"{image_id}: {_CREW_MISS}")
            if not isinstance(attached, tuple):
                return InlinedHtml(
                    html,
                    f"No image {image_id}. Use the full image_id a tool returned"
                    " (generate_image, edit_image, crop_regions, a shown canvas, fetch_image) or"
                    " the full id of a photo attached to this chat.",
                )
            data = attached[0]
        try:
            # Decode, resize and encode are CPU work: off the event loop.
            uris[image_id] = await asyncio.to_thread(_data_uri, data)
        # A stored row was only header-checked, and Pillow reports a corrupt body as
        # OSError, SyntaxError or ValueError depending on the codec: any decode failure
        # is the same clean miss, never a tool crash.
        except Exception:  # noqa: BLE001
            return InlinedHtml(html, f"Image {image_id} is no longer readable.")
    refs = [m.lower() for m in _IMAGE_REF.findall(html)]
    markup = len(html.encode("utf-8"))
    if markup + sum(len(uris[i]) for i in refs) > MAX_HTML_BYTES:
        # Each occurrence is a full copy, so a picture repeated on several cards adds up.
        return InlinedHtml(
            html,
            "Those pictures are too large to inline together. Reference each image once"
            " (reuse it with a CSS class) and use fewer of them.",
        )
    return InlinedHtml(_IMAGE_REF.sub(lambda m: uris[m.group(1).lower()], html))


def _data_uri(data: bytes) -> str:
    """The image as a bounded data: URI: long side capped, JPEG unless it really has
    transparency (a cut-out keeps it as lossy WebP, which Chromium renders and which stays
    near JPEG's size where a PNG of a photo would not). Bounded so several fit the
    sidecar's request cap."""
    with Image.open(io.BytesIO(data)) as opened:
        opened.load()
        # A fetched photo keeps its EXIF turn, which the browser would honor on the raw
        # bytes; re-encoding drops the tag, so apply it or the picture lands sideways.
        img = ImageOps.exif_transpose(opened)
        if max(img.size) > _INLINE_LONG_SIDE:
            img.thumbnail((_INLINE_LONG_SIDE, _INLINE_LONG_SIDE))
        out = io.BytesIO()
        if _translucent(img):
            img.convert("RGBA").save(out, format="WEBP", quality=_INLINE_JPEG_QUALITY)
            mime = "image/webp"
        else:
            img.convert("RGB").save(out, format="JPEG", quality=_INLINE_JPEG_QUALITY)
            mime = "image/jpeg"
    return f"data:{mime};base64,{base64.b64encode(out.getvalue()).decode('ascii')}"


def _translucent(img: Image.Image) -> bool:
    """Whether any pixel is see-through: an RGBA screenshot with an all-opaque alpha is a
    photo for encoding purposes."""
    if not img.has_transparency_data:
        return False
    # A single band's extrema is a (min, max) pair; the stubs type it for any band count.
    low = cast(tuple[int, int], img.convert("RGBA").getchannel("A").getextrema())[0]
    return low < 255


def optional_dim(value: object, low: int, high: int) -> int | None:
    """A dimension the model may legitimately omit, clamped, or None when it gave none.

    Separate from `_clamp` because for height, absent is the GOOD answer — measure and
    fit — so a junk value must degrade to that rather than to some number."""
    number = model_number(value)
    if number is None or int(number) <= 0:
        # A 0 (or a negative) is how a model spells "no opinion" at least as often as it
        # is a mistake, and the clamp would otherwise turn it into a 1px hairline that
        # reports success. Absent is the good answer here, so junk lands on it.
        return None
    return max(low, min(high, int(number)))


def model_number(value: object) -> float | None:
    """A model-supplied numeric, accepting the string form a model often emits."""
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return None
    # `bool` is an `int`, and True as a width is a model slip, not a 1px card.
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def clamp_dim(value: object, default: int, low: int, high: int) -> int:
    """A model-supplied dimension, coerced into range. A junk value takes the default
    rather than failing the call — the markup is the point, the width is a detail."""
    number = model_number(value)
    return default if number is None else max(low, min(high, int(number)))
