"""jerv's `read_pdf`: an attached PDF's own text by page range, sized to the room left in the
turn's context. In-memory attachment repo and blob store; RLS is modeled by membership."""

import dataclasses
import tempfile
from pathlib import Path

import pymupdf

from jbrain.agent.attachments import AttachmentInfo
from jbrain.agent.loop import ContextFill, ToolContext, ToolOutput
from jbrain.agent.pdfreadtools import build_pdf_read_handlers
from jbrain.db.session import SessionContext
from jbrain.pdfpages import pdf_text

SESSION = "11111111-1111-1111-1111-111111111111"
ATT = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
PNG = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"


def _ctx(window: int | None = None, used: int = 0, session: str | None = SESSION) -> ToolContext:
    return ToolContext(
        session=SessionContext(principal_kind="owner"),
        scopes=(),
        agent_session_id=session,
        context=ContextFill(window, used),
    )


def make_pdf(*page_texts: str | None) -> bytes:
    doc = pymupdf.open()
    for text in page_texts:
        page = doc.new_page()
        if text is not None:
            page.insert_text((72, 72), text)
    return doc.tobytes()


class FakeBlobs:
    def __init__(self) -> None:
        self.data: dict[str, bytes] = {}
        self._dir = Path(tempfile.mkdtemp(prefix="blobs-"))

    def put(self, sha: str, data: bytes) -> None:
        self.data[sha] = data
        (self._dir / sha).write_bytes(data)

    def path_for(self, sha256: str) -> Path:
        return self._dir / sha256

    async def get(self, sha256: str) -> bytes:
        try:
            return self.data[sha256]
        except KeyError as exc:
            raise FileNotFoundError(sha256) from exc


class FakeAttachments:
    def __init__(self) -> None:
        self.rows: dict[str, AttachmentInfo] = {}

    def add(self, attachment_id: str, media_type: str, sha: str, filename: str) -> None:
        self.rows[attachment_id] = AttachmentInfo(
            id=attachment_id,
            filename=filename,
            media_type=media_type,
            size_bytes=10,
            sha256=sha,
            domain_code="general",
            session_id=SESSION,
        )

    async def session_read_context(
        self, ctx: SessionContext, agent_session_id: str
    ) -> SessionContext | None:
        return ctx if agent_session_id == SESSION else None

    async def get(self, ctx: SessionContext, attachment_id: str) -> AttachmentInfo | None:
        return self.rows.get(attachment_id)


def _setup(pdf: bytes):  # type: ignore[no-untyped-def]
    blobs, atts = FakeBlobs(), FakeAttachments()
    blobs.put("pdf", pdf)
    blobs.put("png", b"\x89PNG")
    atts.add(ATT, "application/pdf", "pdf", "book.pdf")
    atts.add(PNG, "image/png", "png", "shot.png")
    return build_pdf_read_handlers(blobs, atts)["read_pdf"]  # type: ignore[arg-type]


async def test_reads_the_rest_of_a_book_in_one_call_on_a_big_window() -> None:
    tool = _setup(make_pdf(*[f"words on page {i + 1}" for i in range(340)]))
    out = await tool({"source_attachment_id": ATT, "first_page": 11}, _ctx(1_000_000, 200_000))
    assert isinstance(out, ToolOutput)
    assert "[book.pdf, page 11]:\nwords on page 11" in str(out)
    assert "[book.pdf, page 340]:\nwords on page 340" in str(out)
    assert "page 10]" not in str(out)
    assert "[book.pdf]: read pages 11-340 of 340." in str(out)
    assert "NOT read yet" not in str(out)
    assert out.result_brief == "pages 11-340 of 340"


async def test_a_small_window_reads_part_and_says_where_to_go_on() -> None:
    tool = _setup(make_pdf(*["\n".join(["x" * 50] * 20) for _ in range(100)]))
    # A 64k window a third full: (65_536 * 0.5 tokens) capped by what is left of it.
    out = await tool({"source_attachment_id": ATT}, _ctx(65_536, 20_000))
    assert isinstance(out, ToolOutput)
    read_to = int(out.result_brief.split("-")[1].split(" ")[0])
    assert 1 < read_to < 100
    assert f"Pages {read_to + 1}-100 are NOT read yet" in str(out)
    assert f"first_page={read_to + 1}" in str(out)


async def test_a_page_past_the_room_left_still_comes_so_a_call_moves_on() -> None:
    tool = _setup(make_pdf("\n".join(["z" * 50] * 20), "two", "three"))
    # Room for a few hundred characters: the first page, over it, still comes.
    out = await tool({"source_attachment_id": ATT}, _ctx(65_536, 65_536 - 32_768 - 100))
    assert isinstance(out, ToolOutput)
    assert out.result_brief == "page 1 of 3"
    assert "Pages 2-3 are NOT read yet (the context's room ran out" in str(out)


async def test_a_range_is_honored_and_textless_pages_are_named() -> None:
    tool = _setup(make_pdf("one", None, "three", "four", "five"))
    out = await tool(
        {"source_attachment_id": ATT, "first_page": 1, "last_page": 3}, _ctx(1_000_000)
    )
    assert isinstance(out, ToolOutput)
    assert "[book.pdf, page 3]:\nthree" in str(out) and "four" not in str(out)
    assert "read pages 1-3 of 5." in str(out) and "NOT read yet" not in str(out)
    assert "page 2 carry no text of their own" in str(out)


async def test_no_window_keeps_to_the_default_size() -> None:
    tool = _setup(make_pdf("a", "b"))
    out = await tool({"source_attachment_id": ATT}, _ctx())
    assert isinstance(out, ToolOutput) and out.result_brief == "pages 1-2 of 2"


async def test_misses_and_bad_arguments_are_clean_answers() -> None:
    tool = _setup(make_pdf("a"))
    assert await tool({"source_attachment_id": "nope"}, _ctx()) == (
        "No attached PDF with that id is in this chat."
    )
    # Another chat's id, or no chat at all, reads as the same miss.
    assert "No attached PDF" in str(await tool({"source_attachment_id": ATT}, _ctx(session=None)))
    other = "22222222-2222-2222-2222-222222222222"
    assert "No attached PDF" in str(await tool({"source_attachment_id": ATT}, _ctx(session=other)))
    assert "not one" in str(await tool({"source_attachment_id": PNG}, _ctx()))
    assert "counted from 1" in str(
        await tool({"source_attachment_id": ATT, "first_page": 0}, _ctx())
    )
    assert "counted from 1" in str(
        await tool({"source_attachment_id": ATT, "first_page": True}, _ctx())
    )
    assert "comes before" in str(
        await tool({"source_attachment_id": ATT, "first_page": 3, "last_page": 2}, _ctx())
    )
    assert "has 1 pages; there is no page 5" in str(
        await tool({"source_attachment_id": ATT, "first_page": 5}, _ctx())
    )


async def test_a_corrupt_file_is_an_answer() -> None:
    tool = _setup(b"%PDF-1.7 not really")
    assert "couldn't open that PDF" in str(await tool({"source_attachment_id": ATT}, _ctx()))


def test_empty_pages_stop_at_the_page_ceiling(monkeypatch, tmp_path) -> None:  # type: ignore[no-untyped-def]
    from jbrain import pdfpages

    monkeypatch.setattr(pdfpages, "MAX_TEXT_PAGES", 5)
    path = tmp_path / "blank.pdf"
    path.write_bytes(make_pdf(*[None] * 12))
    read = pdf_text(path, 1, None, 10, at_least_one=True)
    assert read.last == 5 and read.textless == (1, 2, 3, 4, 5) and read.stopped == "pages"


def test_a_huge_page_is_cut_and_non_ascii_costs_more(tmp_path) -> None:  # type: ignore[no-untyped-def]
    from jbrain.pdfpages import MAX_PAGE_TEXT_CHARS, cut_page_text, text_cost

    assert len(cut_page_text("x" * (MAX_PAGE_TEXT_CHARS * 3))) < MAX_PAGE_TEXT_CHARS + 100
    assert text_cost("abc") == 3 and text_cost("a\u201cb") == 7


async def test_a_file_from_another_chat_is_a_miss() -> None:
    blobs, atts = FakeBlobs(), FakeAttachments()
    blobs.put("pdf", make_pdf("theirs"))
    atts.add(ATT, "application/pdf", "pdf", "other.pdf")
    atts.rows[ATT] = dataclasses.replace(atts.rows[ATT], session_id="someone-else")
    tool = build_pdf_read_handlers(blobs, atts)["read_pdf"]  # type: ignore[arg-type]
    assert await tool({"source_attachment_id": ATT}, _ctx()) == (
        "No attached PDF with that id is in this chat."
    )


async def test_a_round_of_reads_holds_what_it_took_against_the_turn() -> None:
    tool = _setup(make_pdf(*["\n".join(["y" * 50] * 20) for _ in range(50)]))
    ctx = _ctx(1_000_000, 0)
    await tool({"source_attachment_id": ATT}, ctx)
    assert ctx.context.pdf_chars > 50_000
    assert ctx.context.used >= ctx.context.pdf_chars // 4


async def test_a_spent_turn_reads_nothing_and_says_to_go_on_next_turn() -> None:
    from jbrain.agent.attachment_content import MAX_PDF_TEXT_CHARS

    tool = _setup(make_pdf("one", "two", "three"))
    ctx = _ctx(1_000_000, 0)
    ctx.context.pdf_chars = MAX_PDF_TEXT_CHARS
    out = str(await tool({"source_attachment_id": ATT, "first_page": 2}, ctx))
    assert "no room left" in out and "from page 2 in the next turn" in out
    assert "two" not in out
    # A full window says the same.
    full = str(await tool({"source_attachment_id": ATT}, _ctx(32_768, 32_000)))
    assert "no room left" in full


async def test_an_infinite_page_number_is_a_clean_answer() -> None:
    tool = _setup(make_pdf("a"))
    out = await tool({"source_attachment_id": ATT, "first_page": float("inf")}, _ctx())
    assert "counted from 1" in str(out)
