"""A PDF's pages as pictures for the app's viewer (jbrain/pdfpages.py): the layout, one page
drawn, and the caps that keep a hostile or enormous file from costing the box."""

import io
from pathlib import Path
from typing import Any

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


def test_a_tall_narrow_sheet_stays_inside_webps_side_limit(tmp_path: Path) -> None:
    path = _write(tmp_path / "roll.pdf", [(100, 3_000)])
    with Image.open(io.BytesIO(render_page(path, 0, 1280))) as img:
        assert img.height <= pdfpages.MAX_PAGE_SIDE


async def test_reads_run_in_their_own_process(tmp_path: Path) -> None:
    path = _write(tmp_path / "a.pdf", [(612, 792), (792, 612)])
    layout = await pdfpages.layout_isolated(path)
    assert layout.pages == 2 and layout.sizes == ((612.0, 792.0), (792.0, 612.0))
    with Image.open(io.BytesIO(await pdfpages.render_isolated(path, 1, 1280))) as img:
        assert img.width == 1280
    junk = tmp_path / "junk.pdf"
    junk.write_bytes(b"nope")
    with pytest.raises(PdfUnreadable, match="not a readable PDF"):
        await pdfpages.layout_isolated(junk)


async def test_a_read_past_its_deadline_is_killed(monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio
    import sys

    real = asyncio.create_subprocess_exec
    started: list[Any] = []
    running = asyncio.Event()

    async def slow(*_args: Any, **kw: Any) -> Any:
        proc = await real(sys.executable, "-c", "import time; time.sleep(30)", **kw)
        started.append(proc)
        running.set()
        return proc

    monkeypatch.setattr(pdfpages.asyncio, "create_subprocess_exec", slow)
    monkeypatch.setattr(pdfpages, "WORKER_SECONDS", 0.3)
    # Not proof the file is bad (a busy box misses deadlines too), so it is not "unreadable".
    with pytest.raises(pdfpages.PdfBusy, match="too long"):
        await pdfpages.layout_isolated(Path("/nonexistent.pdf"))
    # The child is gone before the read returns, so a slot held around it is held honestly.
    assert started[0].returncode is not None


async def test_a_worker_that_dies_is_busy_not_unreadable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio
    import sys

    real = asyncio.create_subprocess_exec

    async def dies(*_args: Any, **kw: Any) -> Any:
        return await real(sys.executable, "-c", "import os; os.abort()", **kw)

    monkeypatch.setattr(pdfpages.asyncio, "create_subprocess_exec", dies)
    with pytest.raises(pdfpages.PdfBusy, match="could not be read"):
        await pdfpages.render_isolated(Path("/nonexistent.pdf"), 0, 1280)


async def test_a_canceled_read_kills_its_child_before_it_returns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio
    import sys

    real = asyncio.create_subprocess_exec
    started: list[Any] = []
    running = asyncio.Event()

    async def slow(*_args: Any, **kw: Any) -> Any:
        proc = await real(sys.executable, "-c", "import time; time.sleep(30)", **kw)
        started.append(proc)
        running.set()
        return proc

    monkeypatch.setattr(pdfpages.asyncio, "create_subprocess_exec", slow)
    task = asyncio.create_task(pdfpages.layout_isolated(Path("/nonexistent.pdf")))
    await running.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert started[0].returncode is not None


async def test_the_worker_holds_none_of_the_apis_secrets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio

    seen: dict[str, Any] = {}
    real = asyncio.create_subprocess_exec

    async def spy(*args: Any, **kw: Any) -> Any:
        seen.update(kw)
        return await real(*args, **kw)

    monkeypatch.setenv("JBRAIN_DATABASE_URL", "postgresql://secret")
    monkeypatch.setattr(pdfpages.asyncio, "create_subprocess_exec", spy)
    with pytest.raises(PdfUnreadable):
        await pdfpages.layout_isolated(Path("/nonexistent.pdf"))
    assert set(seen["env"]) == {"PATH", "LANG"}
