"""`make_pdf` (agent/pdftools.py): a report, a Markdown document or a laid-out page printed to a
PDF and kept as a chat attachment.

The renderer and the attachment store are faked; the sidecar's print path is
test_htmlrender_server.py's and the client's is test_htmlrender.py's. A real PDF stands in for
the sidecar's output, so the page count is read the way it is on the box. This file also
guards the `markdown-it-py` dependency (CLAUDE.md rule 8)."""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import pymupdf
import pytest

from jbrain.agent import pdftools
from jbrain.agent.attachments import AttachmentInfo
from jbrain.agent.loop import ToolContext, ToolOutput
from jbrain.agent.pdftools import (
    build_pdf_handlers,
    document_html,
    markdown_html,
    pdf_filename,
    sources_html,
)
from jbrain.db.session import SessionContext
from jbrain.external.research_corpus import ReportRecord
from jbrain.htmlrender import HtmlRenderError

SESSION = "11111111-1111-1111-1111-111111111111"
AID = "aaaaaaaa-0000-4000-8000-000000000001"


def _pdf(pages: int = 3) -> bytes:
    doc = pymupdf.open()
    for _ in range(pages):
        doc.new_page()
    data = doc.tobytes()
    doc.close()
    return data


# --- the page ---------------------------------------------------------------------------


def test_markdown_renders_with_raw_html_off() -> None:
    out = markdown_html("# Title\n\n<script>alert(1)</script>\n\n| a | b |\n|---|---|\n| 1 | 2 |")
    assert "<h1>Title</h1>" in out
    assert "<script>" not in out and "&lt;script&gt;" in out
    assert "<table>" in out and "<td>1</td>" in out


def test_citations_become_superscripts_and_definitions_are_dropped() -> None:
    out = markdown_html("Long-lived.[^1] Also 【2】.\n\n[^1]: https://example.com/a\n")
    assert '<sup class="pdf-cite"><a href="#src-1">1</a></sup>' in out
    assert '<a href="#src-2">2</a>' in out
    assert "example.com/a" not in out


def test_citations_never_land_inside_code_or_an_attribute() -> None:
    out = markdown_html("![alt [^1] x](u.png) `code [^3]`\n\n```lang[^2]\n[^4]: kept\n```")
    assert 'alt="alt [^1] x"' in out and "<code>code [^3]</code>" in out
    assert 'class="language-lang[^2]"' in out and "[^4]: kept" in out
    assert "pdf-cite" not in out


def test_sources_link_only_web_addresses_and_escape_titles() -> None:
    out = sources_html(
        [
            {"url": "https://pubmed.example/1", "title": "FOXO3 <b>study</b>"},
            {"url": "javascript:alert(1)", "title": "bad"},
            {"url": "https://only.example/x", "title": ""},
        ]
    )
    assert (
        '<li id="src-1">FOXO3 &lt;b&gt;study&lt;/b&gt; <a href="https://pubmed.example/1">' in out
    )
    assert "javascript:" not in out and '<li id="src-2">bad</li>' in out
    assert '<li id="src-3"><a href="https://only.example/x">https://only.example/x</a></li>' in out
    assert sources_html([]) == ""


def test_the_document_carries_the_print_stylesheet_and_an_escaped_title() -> None:
    out = document_html("A <i>title</i>", "<p>x</p>", meta="Research report")
    assert out.startswith(pdftools.PRINT_CSS)
    assert "<h1>A &lt;i&gt;title&lt;/i&gt;</h1>" in out
    assert '<p class="pdf-meta">Research report</p>' in out


@pytest.mark.parametrize(
    ("title", "name"),
    [
        ("FOXO3 Gene and Longevity", "FOXO3 Gene and Longevity.pdf"),
        ("../../etc/passwd", "etc passwd.pdf"),
        ("   ", "document.pdf"),
        ("a" * 200, "a" * 80 + ".pdf"),
    ],
)
def test_the_file_name_is_one_plain_segment(title: str, name: str) -> None:
    assert pdf_filename(title) == name


# --- the tool ---------------------------------------------------------------------------


@dataclass
class FakeRender:
    configured: bool = True
    data: bytes = field(default_factory=_pdf)
    error: str = ""
    calls: list[dict[str, Any]] = field(default_factory=list)

    async def pdf(self, html: str, **kw: Any) -> bytes:
        self.calls.append({"html": html, **kw})
        if self.error:
            raise HtmlRenderError(self.error)
        return self.data


class FakeBlobs:
    def __init__(self) -> None:
        self.data: dict[str, bytes] = {}

    async def put(self, data: bytes) -> str:
        key = f"sha-{len(self.data)}"
        self.data[key] = data
        return key


@dataclass
class FakeAttachments:
    visible: bool = True
    added: list[dict[str, Any]] = field(default_factory=list)

    async def session_write_context(
        self, owner_ctx: SessionContext, session_id: str
    ) -> tuple[SessionContext, str] | None:
        return (owner_ctx, "general") if self.visible else None

    async def add(self, ctx: SessionContext, session_id: str, **kw: Any) -> AttachmentInfo:
        self.added.append({"session_id": session_id, **kw})
        return AttachmentInfo(id=AID, session_id=session_id, **kw)


def _tool(render: FakeRender, atts: FakeAttachments | None = None, blobs: Any = None) -> Any:
    fake: Any = atts or FakeAttachments()
    store: Any = blobs or FakeBlobs()
    handlers = build_pdf_handlers(
        None,  # type: ignore[arg-type]  # no picture is inlined without a jbrain-image ref
        store,
        None,  # type: ignore[arg-type]
        fake,
        render,  # type: ignore[arg-type]
    )
    return handlers["make_pdf"]


def _ctx(session: str | None = SESSION) -> ToolContext:
    return ToolContext(
        session=SessionContext(principal_id="owner-1", principal_kind="owner"),
        scopes=(),
        agent_session_id=session,
    )


async def test_markdown_prints_to_a_pdf_kept_with_a_card() -> None:
    render, atts, blobs = FakeRender(), FakeAttachments(), FakeBlobs()
    out = await _tool(render, atts, blobs)(
        {"title": "Lisbon packing list", "markdown": "## Clothes\n\n- 4 shirts"}, _ctx()
    )
    assert isinstance(out, ToolOutput) and not out.failed and out.view is not None
    assert out.view.view == "pdf_document"
    assert out.view.data == {
        "attachment_id": AID,
        "filename": "Lisbon packing list.pdf",
        "title": "Lisbon packing list",
        "media_type": "application/pdf",
        "size_bytes": len(render.data),
        "pages": 3,
        "paper": "letter",
    }
    assert f"attachment_id {AID}" in out and "3 pages" in out
    (call,) = render.calls
    assert "<h1>Lisbon packing list</h1>" in call["html"] and "<li>4 shirts</li>" in call["html"]
    assert call == {**call, "paper": "letter", "landscape": False, "margin_in": 0.6}
    (row,) = atts.added
    assert row["media_type"] == "application/pdf" and row["domain_code"] == "general"
    assert blobs.data["sha-0"] == render.data


async def test_a_document_that_opens_with_its_title_does_not_print_it_twice() -> None:
    render = FakeRender()
    await _tool(render)({"title": "Notes", "markdown": "# Notes\n\nhello"}, _ctx())
    assert render.calls[0]["html"].count("<h1>Notes</h1>") == 1


async def test_a_report_prints_from_the_library_with_its_sources(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[tuple[str, str]] = []

    async def fetch(_maker: Any, ref: str, *, principal_id: str = "") -> ReportRecord | None:
        asked.append((ref, principal_id))
        return ReportRecord(
            id="r1",
            question="FOXO3 Gene and Longevity",
            report_md="FOXO3 matters.[^1]\n\n[^1]: https://pubmed.example/1",
            complexity="plan",
            rounds=0,
            sub_agents=1,
            analyzed=False,
            revised=False,
            coverage_limited=False,
            truncated=False,
            sources=[{"url": "https://pubmed.example/1", "title": "A study"}],
            created_at=datetime(2026, 12, 30, tzinfo=UTC),
        )

    monkeypatch.setattr(pdftools, "fetch_report", fetch)
    render = FakeRender()
    out = await _tool(render)({"report": "r1", "paper": "A4", "show": False}, _ctx())
    assert isinstance(out, ToolOutput) and out.view is not None
    assert asked == [("r1", "owner-1")]
    assert out.view.data["title"] == "FOXO3 Gene and Longevity"
    assert out.view.data["paper"] == "a4"
    # Kept on the shelf with no card, as save_file's show=false does.
    assert out.view.data["shelf_only"] is True and "without a card" in out
    html = render.calls[0]["html"]
    assert "Research report · December 30, 2026 · 1 source" in html
    assert '<a href="#src-1">1</a>' in html and '<li id="src-1">A study' in html


async def test_a_missing_report_is_named_and_nothing_is_made(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fetch(*_a: Any, **_k: Any) -> None:
        return None

    monkeypatch.setattr(pdftools, "fetch_report", fetch)
    render = FakeRender()
    out = await _tool(render)({"report": "nope"}, _ctx())
    assert isinstance(out, ToolOutput) and out.failed and "No research report" in out
    assert render.calls == []


async def test_a_page_with_its_own_margins_prints_without_ours() -> None:
    render = FakeRender()
    html = "<style>@page{margin:0}</style><h1>Sale</h1>"
    await _tool(render)({"title": "Flyer", "html": html, "landscape": True}, _ctx())
    (call,) = render.calls
    assert call["html"] == html and call["margin_in"] == 0.0 and call["landscape"] is True


async def test_a_report_quoting_at_page_keeps_its_margins() -> None:
    render = FakeRender()
    await _tool(render)({"title": "CSS", "markdown": "Use `@page { margin: 0 }`."}, _ctx())
    assert render.calls[0]["margin_in"] == 0.6


async def test_show_false_keeps_a_markdown_pdf_on_the_shelf_only() -> None:
    out = await _tool(FakeRender())({"title": "x", "markdown": "a", "show": False}, _ctx())
    assert isinstance(out, ToolOutput) and out.view is not None
    assert out.view.data["shelf_only"] is True and "without a card" in out
    # Only an explicit false hides it: a string "false" still shows the card.
    shown = await _tool(FakeRender())({"title": "x", "markdown": "a", "show": "false"}, _ctx())
    assert shown.view is not None and "shelf_only" not in shown.view.data


async def test_a_picture_that_cannot_be_placed_makes_no_pdf(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from jbrain.agent.htmltools import InlinedHtml

    async def miss(html: str, *_a: Any, **_k: Any) -> InlinedHtml:
        return InlinedHtml(html, "No image 1234.")

    monkeypatch.setattr(pdftools, "inline_image_refs", miss)
    render = FakeRender()
    out = await _tool(render)({"title": "x", "html": '<img src="jbrain-image:1234">'}, _ctx())
    assert out.failed and "No PDF made: No image 1234." in out and render.calls == []


@pytest.mark.parametrize(
    ("args", "says"),
    [
        ({"title": "x"}, "exactly one of"),
        ({"title": "x", "markdown": "a", "html": "<p>b</p>"}, "exactly one of"),
        ({"markdown": "a"}, "needs a `title`"),
        ({"title": "x" * 121, "markdown": "a"}, "under 120"),
        ({"title": "x", "markdown": "a", "paper": "tabloid"}, "`paper` is one of"),
        ({"title": "x", "markdown": "a" * 400_001}, "over 400000"),
        ({"title": "x", "html": "a" * 600_000}, "KB"),
    ],
)
async def test_bad_calls_are_refused_with_the_reason(args: dict[str, Any], says: str) -> None:
    render = FakeRender()
    out = await _tool(render)(args, _ctx())
    assert isinstance(out, ToolOutput) and out.failed and says in out
    assert render.calls == []


async def test_no_chat_no_renderer_or_a_failed_print_make_nothing() -> None:
    args = {"title": "x", "markdown": "a"}
    out = await _tool(FakeRender())(args, _ctx(session=None))
    assert out.failed and "no chat" in out
    out = await _tool(FakeRender(configured=False))(args, _ctx())
    assert out.failed and "isn't set up" in out
    atts = FakeAttachments()
    out = await _tool(FakeRender(error="the renderer rejected that page: x"), atts)(args, _ctx())
    assert out.failed and "No PDF made: the renderer rejected" in out and atts.added == []
    out = await _tool(FakeRender(), FakeAttachments(visible=False))(args, _ctx())
    assert out.failed and "can't keep files" in out


async def test_an_uncountable_pdf_is_still_kept() -> None:
    out = await _tool(FakeRender(data=b"%PDF-1.7 not really"))(
        {"title": "x", "markdown": "a"}, _ctx()
    )
    assert isinstance(out, ToolOutput) and not out.failed and out.view is not None
    assert out.view.data["pages"] == 0 and "page" not in out.result_brief
