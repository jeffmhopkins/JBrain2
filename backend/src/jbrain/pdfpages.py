"""A PDF's pages as pictures, for the app's PDF viewer (owner, 2026-12-30: "a native in app
view"), and its text, for jerv (`text_isolated`: a book past the pages a turn shows as
pictures, and `read_pdf`).

Why pictures from the box rather than a PDF engine in the PWA: Android's browser doesn't show
a PDF at all (it downloads it), and pdf.js would put a megabyte of parser in front of every
owner device to read a file the box can already read. PyMuPDF is pinned for ingest, so a page
here is one render in a thread, and the viewer is plain lazy <img> tags that the media cache
keeps like any other picture.

No DB and no network; callers resolve the file under their own RLS-scoped lookup
(invariant #3) and pass its blob path.

**The file is untrusted, so MuPDF never runs in the api process.** An uploaded PDF, or one
jerv saved from the web, can be built to draw for minutes or to inflate a stream to
gigabytes, and a thread cannot be stopped or capped. `layout_isolated` and `render_isolated`
run each read in a child process with an address-space limit and kill it at the deadline, so
a hostile page costs one bounded process and nothing shared (the default thread pool every
`to_thread` uses, the api's memory, MuPDF's thread-unsafe globals).
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import json
import os
import resource
import sys
import time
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
#: WebP's own limit on either side; a sheet past it (a receipt roll) is drawn smaller.
MAX_PAGE_SIDE = 16_383
_WEBP_QUALITY = 82
#: A read's deadline and memory ceiling, in its own process.
WORKER_SECONDS = 30.0
WORKER_MEMORY_BYTES = 1_536 * 1024 * 1024
#: One page's text, past which it is cut: a real page is a few thousand characters, and a few
#: megabytes of content stream can extract to a page of hundreds of millions.
MAX_PAGE_TEXT_CHARS = 20_000
#: The most pages one text read walks: a file of endless empty pages spends no budget.
MAX_TEXT_PAGES = 3_000
#: A text read stops itself here and says how far it got, inside the worker's own deadline.
TEXT_READ_SECONDS = 20.0
# The exit code a worker uses for a file it found wanting, its reason on stderr.
_UNREADABLE = 3
_WORKER_ENV = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LANG": "C.UTF-8"}


class PdfUnreadable(ValueError):
    """The file is not a PDF this can open, or the page doesn't exist."""


class PdfBusy(RuntimeError):
    """The read didn't finish (its deadline, or its process was killed): try again later."""


@dataclass(frozen=True)
class PdfLayout:
    #: The file's whole page count.
    pages: int
    #: (width, height) of each listed page in PDF points, rotation applied: the viewer holds
    #: each page's box at its own shape before its picture loads.
    sizes: tuple[tuple[float, float], ...]


def _open(path: Path) -> pymupdf.Document:
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise PdfUnreadable("the file is missing from the box") from exc
    if size > MAX_SOURCE_BYTES:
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
        zoom = min(zoom, MAX_PAGE_SIDE / rect.width, MAX_PAGE_SIDE / rect.height)
        try:
            pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
        except Exception as exc:  # noqa: BLE001 - a broken page stream
            raise PdfUnreadable("the page would not draw") from exc
        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    buf = io.BytesIO()
    try:
        img.save(buf, format="WEBP", quality=_WEBP_QUALITY, method=4)
    except (OSError, ValueError) as exc:
        raise PdfUnreadable("the page would not encode") from exc
    return buf.getvalue()


@dataclass(frozen=True)
class PdfText:
    #: The file's whole page count.
    total: int
    #: The last page read; `first - 1` when none was.
    last: int
    #: (page number, its text) for each page read that carries text.
    pages: tuple[tuple[int, str], ...]
    #: The pages read that carry no text of their own (a scan, a picture).
    textless: tuple[int, ...]
    #: Why it stopped: `end` (the range's end), `budget`, `pages` (MAX_TEXT_PAGES) or `time`.
    stopped: str


def text_cost(text: str) -> int:
    """What a text costs against a budget kept in characters of English: a character past
    ASCII counts five. Such text runs nearer a token a character than 3.5 (a CJK book on a 1M
    window would overflow it), and the replay record's JSON spells it `\\uXXXX`."""
    return len(text) + 4 * sum(1 for c in text if ord(c) > 127)


def cut_page_text(text: str) -> str:
    if len(text) <= MAX_PAGE_TEXT_CHARS:
        return text
    cut = f"[this page's text is cut at {MAX_PAGE_TEXT_CHARS:,} characters]"
    return f"{text[:MAX_PAGE_TEXT_CHARS]}\n{cut}"


def pdf_text(
    path: Path, first: int, last: int | None, budget: int, *, at_least_one: bool
) -> PdfText:
    """The text of pages `first` to `last` (or the end), page by page while their cost stays
    within `budget`. `at_least_one` reads the first page whatever it costs, so a read always
    moves on. Stops itself at MAX_TEXT_PAGES pages or TEXT_READ_SECONDS."""
    deadline = time.monotonic() + TEXT_READ_SECONDS
    pages: list[tuple[int, str]] = []
    textless: list[int] = []
    used = 0
    with _open(path) as doc:
        total = int(doc.page_count)
        end = min(total, last or total)
        read_to = first - 1
        stopped = "end"
        for number in range(first, end + 1):
            if number - first >= MAX_TEXT_PAGES:
                stopped = "pages"
                break
            if time.monotonic() > deadline and (number > first or not at_least_one):
                stopped = "time"
                break
            text = cut_page_text(doc[number - 1].get_text("text").strip())  # type: ignore[no-untyped-call]
            cost = text_cost(text)
            if (number > first or not at_least_one) and used + cost > budget:
                stopped = "budget"
                break
            read_to = number
            used += cost
            if text:
                pages.append((number, text))
            else:
                textless.append(number)
    return PdfText(total, read_to, tuple(pages), tuple(textless), stopped)


def _limit_memory() -> None:
    resource.setrlimit(resource.RLIMIT_AS, (WORKER_MEMORY_BYTES, WORKER_MEMORY_BYTES))


async def _run_worker(*args: str) -> bytes:
    """Run this module's worker on `args` and return its output, killing it at the deadline.
    Returns or raises only once the child has exited, a canceled request included, so a
    caller holding a slot holds it for exactly as long as the work really runs, and no child
    outlives its read blocked on a pipe nobody drains.

    `PdfUnreadable` is the file's own fault, said by the child. A deadline or a death by
    signal is `PdfBusy`: a busy box can miss the one and the host can kill the other, so
    neither is proof the file is bad."""
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "jbrain.pdfpages",
        *args,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        # Not the api's environment: a child reading a hostile file holds no database URL
        # or key it could leak.
        env=_WORKER_ENV,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), WORKER_SECONDS)
    except TimeoutError:
        raise PdfBusy("the PDF took too long to read") from None
    finally:
        if proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            await asyncio.shield(proc.wait())
    if proc.returncode == _UNREADABLE:
        # The worker's reason is its last line: MuPDF may have printed its own above it.
        lines = err.decode("utf-8", "replace").strip().splitlines()
        raise PdfUnreadable((lines[-1] if lines else "")[:200] or "not a readable PDF")
    if proc.returncode != 0:
        raise PdfBusy("the PDF could not be read just now")
    return out


async def layout_isolated(path: Path) -> PdfLayout:
    raw = json.loads(await _run_worker("layout", str(path)))
    return PdfLayout(pages=int(raw["pages"]), sizes=tuple((w, h) for w, h in raw["sizes"]))


async def text_isolated(
    path: Path, first: int, last: int | None, budget: int, *, at_least_one: bool
) -> PdfText:
    raw = json.loads(
        await _run_worker(
            "text", str(path), str(first), str(last or 0), str(budget), str(int(at_least_one))
        )
    )
    return PdfText(
        total=int(raw["total"]),
        last=int(raw["last"]),
        pages=tuple((int(n), str(t)) for n, t in raw["pages"]),
        textless=tuple(int(n) for n in raw["textless"]),
        stopped=str(raw["stopped"]),
    )


async def render_isolated(path: Path, index: int, width: int) -> bytes:
    return await _run_worker("page", str(path), str(index), str(width))


def _worker(argv: list[str]) -> int:
    # Set by the child on itself, first: a preexec hook in the api's threaded process is not
    # safe, and nothing the file holds has been read yet.
    _limit_memory()
    # Our reason, alone on stderr, is what the viewer shows.
    pymupdf.TOOLS.mupdf_display_errors(False)
    try:
        if argv[0] == "layout":
            layout = pdf_layout(Path(argv[1]))
            out = json.dumps({"pages": layout.pages, "sizes": layout.sizes}).encode()
        elif argv[0] == "text":
            read = pdf_text(
                Path(argv[1]),
                int(argv[2]),
                int(argv[3]) or None,
                int(argv[4]),
                at_least_one=argv[5] == "1",
            )
            out = json.dumps(
                {
                    "total": read.total,
                    "last": read.last,
                    "pages": read.pages,
                    "textless": read.textless,
                    "stopped": read.stopped,
                }
            ).encode()
        else:
            out = render_page(Path(argv[1]), int(argv[2]), int(argv[3]))
    except PdfUnreadable as exc:
        sys.stderr.write(str(exc))
        return _UNREADABLE
    except MemoryError:
        sys.stderr.write("the PDF is too large to read")
        return _UNREADABLE
    except Exception:  # noqa: BLE001 - whatever else MuPDF raised on this file is the file's
        sys.stderr.write("not a readable PDF")
        return _UNREADABLE
    sys.stdout.buffer.write(out)
    return 0


if __name__ == "__main__":
    sys.exit(_worker(sys.argv[1:]))
