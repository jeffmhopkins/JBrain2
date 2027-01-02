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
under the chat's attachment context and only from this chat, so a foreign or out-of-scope id
is a clean miss. The file is untrusted, so it is read in `pdfpages`' isolated worker (its own
process, memory-capped and killed at a deadline), from the blob store's path (invariants #2
and #3). It shows the owner nothing.
"""

import math
import uuid

from jbrain.agent.attachment_content import (
    MAX_PDF_TEXT_CHARS,
    PDF_CHARS_PER_TOKEN,
    pdf_text_budget,
    textless_note,
)
from jbrain.agent.attachments import TurnAttachmentRepo
from jbrain.agent.loop import ToolContext, ToolHandler, ToolOutput
from jbrain.pdfpages import PdfBusy, PdfUnreadable, text_cost, text_isolated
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
_BUSY = "That PDF could not be read just now; try again in a moment."
# Why a read stopped short of the range asked for, as the note says it.
_STOPPED = {
    "budget": "the context's room ran out for this call",
    "pages": "one call reads at most 3,000 pages",
    "time": "the read hit its time limit",
}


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
    except (TypeError, ValueError, OverflowError):
        return None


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
        # RLS scopes a read by domain, not chat: only this chat's own files are read here.
        if info is None or info.session_id != ctx.agent_session_id:
            return _NO_PDF
        if info.media_type != PDF_MEDIA_TYPE:
            return _NOT_PDF
        fill = ctx.context
        budget = (
            pdf_text_budget(fill.window, fill.used)
            if fill.window
            else min(DEFAULT_READ_CHARS, MAX_PDF_TEXT_CHARS)
        )
        budget = max(0, min(budget, MAX_PDF_TEXT_CHARS - fill.pdf_chars))
        if budget <= 0:
            # A page a call past this would grow the context past its room, or the turn's
            # record past what its replay keeps, one page at a time.
            return (
                f'This turn has no room left for more of "{info.filename}". Answer from what'
                f" is read, say which pages are not, and read on from page {first} in the"
                " next turn."
            )
        try:
            read = await text_isolated(
                blobs.path_for(info.sha256), first, last or None, budget, at_least_one=True
            )
        except PdfUnreadable:
            return _UNREADABLE
        except PdfBusy:
            return _BUSY
        if first > read.total:
            return f'"{info.filename}" has {read.total} pages; there is no page {first}.'
        # Held against this turn at once: calls in one round run together, and the loop's own
        # figure arrives only with the next step.
        spent = sum(text_cost(t) for _n, t in read.pages)
        fill.pdf_chars += spent
        fill.used += math.ceil(spent / PDF_CHARS_PER_TOKEN)
        lines = [f"[{info.filename}, page {n}]:\n{t}" for n, t in read.pages]
        span = f"pages {first}-{read.last}" if read.last > first else f"page {first}"
        summary = f"[{info.filename}]: read {span} of {read.total}."
        wanted_to = min(last or read.total, read.total)
        if read.last < wanted_to:
            summary += (
                f" Pages {read.last + 1}-{wanted_to} are NOT read yet"
                f" ({_STOPPED.get(read.stopped, 'the read stopped')}): call read_pdf again"
                f" with first_page={read.last + 1}."
            )
        lines.append(summary)
        if read.textless:
            lines.append(textless_note(info.filename, read.textless))
        return ToolOutput("\n\n".join(lines), result_brief=f"{span} of {read.total}")

    return {"read_pdf": read_pdf}
