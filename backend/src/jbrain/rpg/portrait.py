"""Portraits for the roster's characters and for the personas who play them (plan §3a).

The owner uploads a picture from his phone; the box turns it into a 512 px WebP before it is
stored, so a 12 MP photo never reaches a game screen and its EXIF (a phone photo's GPS fix
among it) is dropped on the way. Portraits live in a blob namespace of their own: content
addressed like every blob (rule 2), but no attachment or chat image can name one, and a
delete need only ask the roster and the persona map whether anyone else still shows it.
"""

from __future__ import annotations

import asyncio
import io
from typing import Final

from PIL import Image, ImageOps

from jbrain.agent.chat_images import (
    ImageTooLarge,
    UndecodableImage,
    image_dimensions,
    sniff_image_media_type,
)

MAX_UPLOAD_BYTES: Final = 8 * 1024 * 1024
SIDE: Final = 512
NAMESPACE: Final = "rpg-portraits"
# Which persona shows which portrait, in the settings store: personas have no roster row.
PERSONA_KEY: Final = "rpg.persona_portraits"
_QUALITY: Final = 82


class PortraitError(ValueError):
    """An upload that is not a picture the box will keep. The message is for the owner."""


class PictureTooLarge(PortraitError):
    """Refused on its pixel size, from the header: a 413, not an unreadable file's 415."""


def _render(data: bytes, side: int, fmt: str) -> bytes:
    with Image.open(io.BytesIO(data)) as img:
        # An animated GIF or WebP keeps its first frame: a portrait is a still.
        img.seek(0)
        # A phone photo is stored sideways with an EXIF turn; the browser honors it, so the
        # portrait must too or it shows on its side.
        still = ImageOps.exif_transpose(img)
        still = still.convert("RGBA" if still.mode in ("RGBA", "LA", "P") else "RGB")
        still.thumbnail((side, side), Image.Resampling.LANCZOS)
        out = io.BytesIO()
        if fmt == "PNG":
            still.save(out, format="PNG")
        else:
            still.save(out, format="WEBP", quality=_QUALITY, method=4)
        return out.getvalue()


async def make_portrait(data: bytes) -> bytes:
    """The upload as a WebP no larger than 512 px a side, or `PortraitError`."""
    return await shrink_picture(data, side=SIDE, fmt="WEBP", noun="A portrait")


async def shrink_picture(data: bytes, *, side: int, fmt: str, noun: str) -> bytes:
    """Any owner-chosen picture as a still no larger than `side` a side, re-encoded so EXIF and
    any trailing payload are dropped, or `PortraitError` in words naming `noun`. Shared with a
    track's cover (music/cover.py), which takes a chosen picture the same way."""
    if len(data) > MAX_UPLOAD_BYTES:
        raise PortraitError(f"{noun} can be 8 MB at most.")
    if sniff_image_media_type(data) is None:
        raise PortraitError(f"{noun} must be a PNG, JPEG, GIF or WebP picture.")
    try:
        # From the header, before any decode: a decompression bomb is refused on its size.
        image_dimensions(data)
        return await asyncio.to_thread(_render, data, side, fmt)
    except ImageTooLarge:
        raise PictureTooLarge("That picture is too large to handle.") from None
    except (UndecodableImage, OSError, ValueError, Image.DecompressionBombError):
        raise PortraitError("That picture could not be read.") from None
