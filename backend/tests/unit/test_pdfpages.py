"""A PDF's pages as pictures for the app's viewer (jbrain/pdfpages.py): the layout, one page
drawn, and the caps that keep a hostile or enormous file from costing the box."""

import io
from pathlib import Path

import pymupdf
import pytest
from PIL import Image

from jbrain import pdfpages
from jbrain.pdfpages import PdfUnreadable, pdf_layout, render_page


def _write(path: Path, sizes: list[tuple[float, float]]) -> Path:
    doc = pymupdf.open()
    for w, h in sizes:
        doc.new_page(width=w, height=h)
    doc.save(path)
    doc.close()
    return path


def test_the_layout_lists_each_page_shape_up_to_the_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _write(tmp_path / "a.pdf", [(612, 792), (792, 612), (612, 792)])
    assert pdf_layout(path).sizes == ((612.0, 792.0), (792.0, 612.0), (612.0, 792.0))
    monkeypatch.setattr(pdfpages, "MAX_PAGES", 2)
    capped = pdf_layout(path)
    assert capped.pages == 3 and len(capped.sizes) == 2
    # A page past the listed ones is not drawn either.
    with pytest.raises(PdfUnreadable):
        render_page(path, 2, 1280)


def test_a_page_is_drawn_at_the_width_asked_on_white(tmp_path: Path) -> None:
    path = _write(tmp_path / "a.pdf", [(612, 792)])
    with Image.open(io.BytesIO(render_page(path, 0, 1280))) as img:
        assert img.format == "WEBP" and img.width == 1280
        assert img.getpixel((10, 10)) == (255, 255, 255)
    with pytest.raises(PdfUnreadable):
        render_page(path, -1, 1280)


def test_a_huge_sheet_is_drawn_smaller_than_asked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _write(tmp_path / "roll.pdf", [(200, 14_000)])
    monkeypatch.setattr(pdfpages, "MAX_PAGE_PIXELS", 2_000_000)
    with Image.open(io.BytesIO(render_page(path, 0, 2560))) as img:
        assert img.width * img.height <= 2_000_000 * 1.01 and img.width < 2560


def test_an_oversized_or_unreadable_file_is_refused_unread(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _write(tmp_path / "a.pdf", [(612, 792)])
    monkeypatch.setattr(pdfpages, "MAX_SOURCE_BYTES", 10)
    with pytest.raises(PdfUnreadable, match="too large"):
        pdf_layout(path)
    monkeypatch.undo()
    junk = tmp_path / "junk.pdf"
    junk.write_bytes(b"not a pdf at all")
    with pytest.raises(PdfUnreadable, match="not a readable PDF"):
        pdf_layout(junk)
