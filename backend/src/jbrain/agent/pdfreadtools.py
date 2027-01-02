"""jerv's `read_pdf`: an attached PDF's own text, by page range (owner, 2027-01-02: "with 1
million [context] we should be able to actually load all of this book into context").

A turn that attaches a PDF gets as much of its text as the window has room for
(`attachment_content.pdf_text_budget`). This is how jerv reads the rest: the pages after that,
a book attached on an earlier turn, or pages it has to read again. It reads the text the PDF
carries, exactly and at once, where `ocr` would draw and transcribe every page (about two
seconds a page on the box, and wrong where the engine misreads); pages with no text of their
own are named, for `ocr`.

What one call returns is sized to the room left in the turn's context (`ToolContext.context`),
so a small model reads a book in several calls and a 1M one in one. The attachment is read
under the chat's attachment context, so a foreign or out-of-scope id is a clean miss; the file
is read through the blob store (invariants #2 and #3). It shows the owner nothing.
"""

import asyncio
import uuid
from dataclasses import dataclass

import pymupdf

from jbrain.agent.attachment_content import (
    MAX_PDF_TEXT_CHARS,
    MAX_PDF_TEXT_PAGES,
    pdf_text_budget,
    textless_note,
)
from jbrain.agent.attachments import TurnAttachmentRepo
from jbrain.agent.loop import ToolContext, ToolHandler, ToolOutput
from jbrain.storage import BlobStore

PDF_MEDIA_TYPE = "application/pdf"
# One call's text when the turn's window is unknown (a caller that runs no meter).
DEFAULT_READ_CHARS = 120_000
_NO_PDF = "No attached PDF with that id is in this chat."
_NOT_PDF = "read_pdf reads PDFs; that attachment is not one."
_UNREADABLE = (
    "I couldn't open that PDF: it may be corrupt, encrypted or password-protected."
    " Try re-exporting or re-attaching it."
)


@dataclass(frozen=True)
class PdfRead:
    total: int
    first: int
    last: int  # the last page read; `first - 1` when `first` is past the end
    blocks: list[str]
    textless: list[int]


def _is_uuid(value: str) -> bool:
    try:
        uuid.UUID(value)
    except ValueError:
        return False
    return True


def _page_number(value: object, default: int) -> int | None:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return None
    try:
        return int(value)  # type: ignore[call-overload]
    except (TypeError, ValueError):
        return None


def read_pages(data: bytes, filename: str, first: int, last: int | None, budget: int) -> PdfRead:
    """Pages `first` to `last` (or the end), page by page while the text stays within
    `budget`; the first page is always read, so a call always moves on. A run of empty
    pages stops at `MAX_PDF_TEXT_PAGES`. Synchronous PyMuPDF work, run off the event loop."""
    blocks: list[str] = []
    textless: list[int] = []
    used = 0
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        total = doc.page_count
        end = min(total, last or total, first + MAX_PDF_TEXT_PAGES - 1)
        read_to = first - 1
        for number in range(first, end + 1):
            text = doc.load_page(number - 1).get_text("text").strip()  # type: ignore[no-untyped-call]
            if number > first and used + len(text) > budget:
                break
            read_to = number
            if not text:
                textless.append(number)
                continue
            blocks.append(f"[{filename}, page {number}]:\n{text}")
            used += len(text)
    return PdfRead(total=total, first=first, last=read_to, blocks=blocks, textless=textless)


def build_pdf_read_handlers(
    blobs: BlobStore, attachments: TurnAttachmentRepo
) -> dict[str, ToolHandler]:
    """The `read_pdf` handler over the blob store and the chat-attachment repo. It needs no
    sidecar, so it is wired on every box."""

    async def read_pdf(arguments: dict, ctx: ToolContext) -> ToolOutput | str:
        attachment_id = str(arguments.get("source_attachment_id", "")).strip()
        if ctx.agent_session_id is None or not _is_uuid(attachment_id):
            return _NO_PDF
        first = _page_number(arguments.get("first_page"), 1)
        last = _page_number(arguments.get("last_page"), 0)
        if first is None or last is None or first < 1 or last < 0:
            return "first_page and last_page are page numbers, counted from 1."
        if last and last < first:
            return "last_page comes before first_page."
        att_ctx = await attachments.session_read_context(ctx.session, ctx.agent_session_id)
        if att_ctx is None:
            return _NO_PDF
        info = await attachments.get(att_ctx, attachment_id)
        if info is None:
            return _NO_PDF
        if info.media_type != PDF_MEDIA_TYPE:
            return _NOT_PDF
        try:
            data = await blobs.get(info.sha256)
        except FileNotFoundError:
            return "That file is no longer available."
        fill = ctx.context
        budget = (
            pdf_text_budget(fill.window, fill.used)
            if fill.window
            else min(DEFAULT_READ_CHARS, MAX_PDF_TEXT_CHARS)
        )
        try:
            read = await asyncio.to_thread(
                read_pages, data, info.filename, first, last or None, budget
            )
        except Exception:  # noqa: BLE001 - a broken or locked file is an answer, not a crash
            return _UNREADABLE
        if first > read.total:
            return f'"{info.filename}" has {read.total} pages; there is no page {first}.'
        lines = [*read.blocks]
        span = f"pages {first}-{read.last}" if read.last > first else f"page {first}"
        summary = f"[{info.filename}]: read {span} of {read.total}."
        wanted_to = min(last or read.total, read.total)
        if read.last < wanted_to:
            summary += (
                f" Pages {read.last + 1}-{wanted_to} are NOT read yet (the context's room ran"
                f" out for this call): call read_pdf again with first_page={read.last + 1}."
            )
        lines.append(summary)
        if read.textless:
            lines.append(textless_note(info.filename, read.textless))
        return ToolOutput(
            "\n\n".join(lines),
            result_brief=f"{span} of {read.total}",
        )

    return {"read_pdf": read_pdf}
