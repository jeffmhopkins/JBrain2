"""A portrait upload becomes a small WebP, turned the way the phone took it and with its EXIF
dropped; anything that is not a picture, or is too big, is refused."""

from __future__ import annotations

import io

import pytest
from PIL import Image

from jbrain.rpg.portrait import MAX_UPLOAD_BYTES, PortraitError, make_portrait


def _photo(fmt: str, size: tuple[int, int], **save: object) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, (200, 30, 30)).save(out, format=fmt, **save)
    return out.getvalue()


async def test_a_photo_becomes_a_webp_of_512_at_most_with_no_exif() -> None:
    exif = Image.Exif()
    exif[0x0112] = 6  # stored sideways: the phone turns it a quarter on display
    exif[0x010F] = "PhoneCo"
    got = await make_portrait(_photo("JPEG", (1600, 1200), exif=exif))
    with Image.open(io.BytesIO(got)) as img:
        assert img.format == "WEBP"
        # Shown upright, it is taller than wide, as the browser drew the original.
        assert img.size == (384, 512)
        assert not img.getexif()


async def test_a_small_png_with_transparency_keeps_its_size_and_alpha() -> None:
    out = io.BytesIO()
    Image.new("RGBA", (100, 80), (0, 0, 0, 0)).save(out, format="PNG")
    with Image.open(io.BytesIO(await make_portrait(out.getvalue()))) as img:
        assert img.size == (100, 80) and img.mode == "RGBA"


async def test_an_animated_gif_keeps_its_first_frame() -> None:
    out = io.BytesIO()
    frames = [Image.new("P", (40, 40), i) for i in range(3)]
    frames[0].save(out, format="GIF", save_all=True, append_images=frames[1:])
    with Image.open(io.BytesIO(await make_portrait(out.getvalue()))) as img:
        assert img.size == (40, 40) and getattr(img, "n_frames", 1) == 1


@pytest.mark.parametrize(
    ("data", "says"),
    [
        (b"<html>not found</html>", "must be a PNG"),
        (b"\x89PNG\r\n\x1a\n" + b"\x00" * 40, "could not be read"),
        (b"\xff" * (MAX_UPLOAD_BYTES + 1), "8 MB"),
    ],
)
async def test_what_is_not_a_picture_is_refused(data: bytes, says: str) -> None:
    with pytest.raises(PortraitError, match=says):
        await make_portrait(data)


async def test_a_decompression_bomb_is_refused_on_its_header() -> None:
    # A one-colour PNG compresses to almost nothing however many pixels it claims.
    out = io.BytesIO()
    Image.new("1", (8000, 8000)).save(out, format="PNG")
    with pytest.raises(PortraitError, match="too large"):
        await make_portrait(out.getvalue())
