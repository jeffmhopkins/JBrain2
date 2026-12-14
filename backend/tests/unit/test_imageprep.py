"""The vision downscaler — keeps oversized images from flooding the model with
tokens, and falls open on anything it can't decode."""

import io

import pytest
from PIL import Image

from jbrain.ingest.imageprep import MAX_SIDE, downscale_for_vision, upright_for_model


def _png(width: int, height: int) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), (120, 30, 30)).save(buf, format="PNG")
    return buf.getvalue()


def test_large_image_is_downscaled_to_jpeg_within_cap() -> None:
    data, media_type = downscale_for_vision(_png(4000, 3000), "image/png")
    assert media_type == "image/jpeg"
    with Image.open(io.BytesIO(data)) as img:
        assert max(img.size) == MAX_SIDE
        # Aspect ratio preserved (4000:3000 → 2048:1536).
        assert img.size == (MAX_SIDE, round(MAX_SIDE * 3000 / 4000))


def test_small_image_passes_through_untouched() -> None:
    original = _png(800, 600)
    data, media_type = downscale_for_vision(original, "image/png")
    assert data == original
    assert media_type == "image/png"


def test_undecodable_bytes_fall_open() -> None:
    junk = b"not an image at all"
    data, media_type = downscale_for_vision(junk, "image/jpeg")
    assert data == junk
    assert media_type == "image/jpeg"


# --- the PDF rasterizer's memory ceiling ------------------------------------
#
# The INPUT is capped at 8 MiB (`ocr.MAX_OCR_BYTES`) but the expansion from it was not:
# a scanned PDF that size is routinely 500-2000 CCITT-G4 pages, and every page's PNG was
# retained until the whole document finished. That peak lands in the worker, which has no
# `mem_limit` and shares the unified pool with the resident models — and earlyoom is told to
# `--prefer ^llama-server$`, so the OS backstop would kill a MODEL, not the rasterizer.


def _pdf(pages: int) -> bytes:
    """A minimal multi-page PDF, built with the same library that reads it."""
    import pymupdf

    doc = pymupdf.open()
    for _ in range(pages):
        doc.new_page(width=200, height=200)
    return doc.tobytes()


def test_a_long_scan_stops_at_the_page_ceiling() -> None:
    from jbrain.ingest import imageprep

    pages = imageprep.pdf_page_images(_pdf(imageprep.MAX_PDF_PAGES + 25))
    assert len(pages) == imageprep.MAX_PDF_PAGES


def test_a_document_inside_the_ceiling_is_rendered_whole() -> None:
    """The cap must not cost an ordinary document any pages — a lab report is a handful."""
    from jbrain.ingest import imageprep

    assert len(imageprep.pdf_page_images(_pdf(6))) == 6


def test_the_byte_ceiling_stops_a_few_enormous_pages() -> None:
    """A page cap alone still admits pages big enough to matter, so the byte budget is
    checked independently. Exercised by lowering the ceiling rather than by building a
    multi-hundred-megabyte fixture."""
    from jbrain.ingest import imageprep

    original = imageprep.MAX_PDF_RASTER_BYTES
    try:
        imageprep.MAX_PDF_RASTER_BYTES = 1  # any page at all trips it after the first
        pages = imageprep.pdf_page_images(_pdf(10))
    finally:
        imageprep.MAX_PDF_RASTER_BYTES = original
    assert len(pages) == 1  # the first is rendered, then the budget is spent


def test_an_unreadable_pdf_still_degrades_to_no_pages() -> None:
    """The pre-existing contract: a corrupt attachment yields no OCR text rather than
    failing the import batch."""
    from jbrain.ingest import imageprep

    assert imageprep.pdf_page_images(b"not a pdf at all") == []


def _rotated_jpeg(orientation: int) -> bytes:
    """A 300x200 photo stored landscape with an EXIF orientation tag, red on its left."""
    img = Image.new("RGB", (300, 200), (0, 0, 255))
    img.paste((255, 0, 0), (0, 0, 60, 200))
    exif = Image.Exif()
    exif[0x0112] = orientation
    buf = io.BytesIO()
    img.save(buf, format="JPEG", exif=exif.tobytes())
    return buf.getvalue()


def _rgb(img: Image.Image, xy: tuple[int, int]) -> tuple[int, int, int]:
    pixel = img.convert("RGB").getpixel(xy)
    assert isinstance(pixel, tuple)
    return pixel[0], pixel[1], pixel[2]


def test_a_tagged_phone_photo_reaches_the_model_upright() -> None:
    """Orientation 6 (rotate 90 CW to view): the owner's browser shows it portrait, and so
    must the model, which reads raw pixels and ignores the tag."""
    out, media_type = upright_for_model(_rotated_jpeg(6), "image/jpeg")
    with Image.open(io.BytesIO(out)) as img:
        assert img.size == (200, 300) and media_type == "image/jpeg"
        assert img.getexif().get(0x0112, 1) == 1
        r, _, b = _rgb(img, (100, 10))
        assert r > 200 and b < 60  # the red left edge is now the top


def test_an_upright_photo_passes_through_byte_for_byte() -> None:
    """A history-anchored image must stay byte-identical to hit the cached prefix."""
    data = _rotated_jpeg(1)
    assert upright_for_model(data, "image/jpeg") == (data, "image/jpeg")
    assert upright_for_model(b"not an image", "image/png") == (b"not an image", "image/png")


def test_upright_is_deterministic() -> None:
    data = _rotated_jpeg(8)
    assert upright_for_model(data, "image/jpeg") == upright_for_model(data, "image/jpeg")


def test_a_decompression_bomb_falls_open_instead_of_breaking_the_chat(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Pillow refuses a huge image in `Image.open` itself; the original bytes must pass
    through, because history images are re-sent on every later turn of the chat."""
    data = _rotated_jpeg(7)  # an orientation no other test caches
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 100)
    assert upright_for_model(data, "image/jpeg") == (data, "image/jpeg")


def test_an_out_of_range_orientation_passes_through() -> None:
    data = _rotated_jpeg(9)
    assert upright_for_model(data, "image/jpeg") == (data, "image/jpeg")


def test_a_rotated_transparent_png_goes_onto_white() -> None:
    img = Image.new("RGBA", (30, 20), (0, 0, 0, 0))
    exif = Image.Exif()
    exif[0x0112] = 6
    buf = io.BytesIO()
    img.save(buf, format="PNG", exif=exif.tobytes())
    out, media_type = upright_for_model(buf.getvalue(), "image/png")
    with Image.open(io.BytesIO(out)) as flat:
        assert media_type == "image/jpeg" and flat.size == (20, 30)
        assert min(_rgb(flat, (10, 15))) > 240


def test_a_small_tagged_photo_is_still_rotated_for_ocr() -> None:
    """`downscale_for_vision` used to return a sub-cap photo untouched, tag and all."""
    out, _ = downscale_for_vision(_rotated_jpeg(6), "image/jpeg")
    with Image.open(io.BytesIO(out)) as img:
        assert img.size == (200, 300)


def test_a_huge_tagged_photo_is_capped_while_rotating() -> None:
    img = Image.new("RGB", (MAX_SIDE * 2, 100), (0, 0, 255))
    exif = Image.Exif()
    exif[0x0112] = 6
    buf = io.BytesIO()
    img.save(buf, format="JPEG", exif=exif.tobytes())
    out, _ = upright_for_model(buf.getvalue(), "image/jpeg")
    with Image.open(io.BytesIO(out)) as small:
        assert small.size == (50, MAX_SIDE)


def test_the_upright_verdict_is_remembered(monkeypatch: pytest.MonkeyPatch) -> None:
    """A PNG's EXIF read decodes the whole image; an anchored screenshot is re-sent every
    turn, so the second call must not open it again."""
    buf = io.BytesIO()
    Image.new("RGB", (37, 23), (1, 2, 3)).save(buf, format="PNG")
    data = buf.getvalue()
    assert upright_for_model(data, "image/png") == (data, "image/png")
    monkeypatch.setattr(Image, "open", lambda *_a, **_k: pytest.fail("decoded again"))
    assert upright_for_model(data, "image/png") == (data, "image/png")
