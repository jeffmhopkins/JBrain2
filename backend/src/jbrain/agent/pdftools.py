"""jerv's `make_pdf`: a PDF the owner keeps, prints or sends (owner, 2026-12-30: "Can jerv
make pdfs as artifacts currently? We need to allow it, along with a native in app view").

Three ways in, because there are three things worth printing:

- `report`: a research report already in the library, by id or by its exact question. The
  report and its numbered sources print from the stored row, so a 30-page cited report is
  never typed out again by the model (the FOXO3 report that prompted this was exactly that).
- `markdown`: a document in Markdown, inline or as a `pad:` file, laid out here with the same
  print stylesheet.
- `html`: a page the model lays out itself, for a flyer, a form or a résumé where the layout
  is the point.

Markdown is rendered with raw HTML off (markdown-it-py's `html: False`), so a report's text
stays text. Whatever comes out, model HTML included, prints in the htmlrender sidecar: no
network, no scripts, popups closed (deploy/htmlrender/server.py), exactly as a canvas page
renders. A `jbrain-image:<id>` picture is inlined under the chat's own RLS scope first, as on
a canvas page.

The PDF is filed as a chat attachment the way `save_file` files one (same allowlist, same
firewall domain), so it collects on the Artifacts shelf, opens in the app's PDF viewer, and
every tool that reads an attachment reads it. The `pdf_document` card shows its first page;
with `show=false` it is kept on the shelf with no card, as `save_file` does.
"""

from __future__ import annotations

import asyncio
import re
from datetime import UTC, datetime
from html import escape
from typing import TYPE_CHECKING, Any

import pymupdf
import structlog
from markdown_it import MarkdownIt
from markdown_it.rules_core import StateCore
from markdown_it.token import Token

from jbrain.agent.chat_images import crew_reach
from jbrain.agent.contracts import ViewPayload
from jbrain.agent.htmltools import inline_image_refs
from jbrain.agent.loop import ToolContext, ToolHandler, ToolOutput
from jbrain.agent.savetools import SHELF_ONLY
from jbrain.external.research_corpus import fetch_report
from jbrain.htmlrender import MAX_MARKUP_BYTES, PAPERS, HtmlRenderClient, HtmlRenderError

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from jbrain.agent.attachments import TurnAttachmentRepo
    from jbrain.models.images import GeneratedImageRepo
    from jbrain.storage import BlobStore

log = structlog.get_logger()

PDF_MEDIA_TYPE = "application/pdf"
MAX_TITLE_CHARS = 120
MAX_MARKDOWN_CHARS = 400_000
_MAX_NAME = 80

# `[^n]` and the fullwidth forms a browsing model writes, as save_report reads them.
_MARKER = re.compile(r"\[\^(\d+)\]|【\^?(\d+)】")
# A footnote definition line: the report's sources live in their own list, printed once.
_DEFINITION = re.compile(r"^\s*\[\^\d+\]:.*$")
_FENCE = re.compile(r"^\s*(```|~~~)")

# No dots: a name is one segment, so a title can never spell `..` or a second extension.
_UNSAFE_NAME = re.compile(r"[^\w\- ,()]+")

# Paper, not screen: dark ink on white, serif body for long reading, the app's steel accent on
# links and rules so it still reads as JBrain's. `@page` margins come from the sidecar.
PRINT_CSS = """
<style>
  body { font: 10.5pt/1.55 Georgia, "Noto Serif", "Liberation Serif", "Times New Roman", serif;
         color: #1a1b1e; }
  h1, h2, h3, h4, h5, h6, .pdf-meta, table, figcaption, .pdf-sources {
    font-family: system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial,
                 "Noto Sans", "Liberation Sans", sans-serif; }
  h1 { font-size: 20pt; line-height: 1.2; margin: 0 0 4pt; }
  h2 { font-size: 14pt; margin: 18pt 0 6pt; padding-bottom: 3pt;
       border-bottom: 0.75pt solid #c9ced6; }
  h3 { font-size: 12pt; margin: 14pt 0 4pt; }
  h4, h5, h6 { font-size: 10.5pt; margin: 12pt 0 4pt; }
  h1, h2, h3, h4, h5, h6 { break-after: avoid; page-break-after: avoid; }
  p, li { orphans: 3; widows: 3; }
  .pdf-meta { color: #5d6470; font-size: 9pt; margin: 0 0 16pt; }
  a { color: #2f5f8a; text-decoration: none; }
  sup.pdf-cite { font-size: 7pt; line-height: 0; }
  sup.pdf-cite a { color: #2f5f8a; }
  blockquote { margin: 8pt 0; padding: 2pt 0 2pt 10pt; border-left: 2pt solid #c9ced6;
               color: #3c4149; }
  blockquote p { margin: 3pt 0; }
  code { font: 9pt/1.4 "DejaVu Sans Mono", "Liberation Mono", Menlo, monospace;
         background: #f2f3f5; padding: 0 2pt; border-radius: 2pt; }
  pre { background: #f2f3f5; padding: 8pt; border-radius: 3pt; white-space: pre-wrap;
        break-inside: avoid; }
  pre code { background: none; padding: 0; }
  table { border-collapse: collapse; width: 100%; margin: 8pt 0; font-size: 9pt;
          break-inside: auto; }
  th, td { border: 0.75pt solid #c9ced6; padding: 3pt 5pt; text-align: left;
           vertical-align: top; }
  th { background: #eef1f5; }
  tr { break-inside: avoid; }
  img { max-width: 100%; }
  hr { border: none; border-top: 0.75pt solid #c9ced6; margin: 14pt 0; }
  .pdf-sources { font-size: 8.5pt; color: #3c4149; }
  .pdf-sources ol { padding-left: 18pt; }
  .pdf-sources li { margin: 0 0 3pt; overflow-wrap: anywhere; }
</style>
"""


def _citations(state: StateCore) -> None:
    """Turn `[^n]` in running text into a superscript link to source n. A core rule over the
    parsed text tokens only, so a marker in code, a link's address or a picture's alt text
    stays as written and never lands inside an attribute."""
    for block in state.tokens:
        if block.type != "inline" or not block.children:
            continue
        children: list[Token] = []
        for tok in block.children:
            if tok.type != "text" or not _MARKER.search(tok.content):
                children.append(tok)
                continue
            at = 0
            for m in _MARKER.finditer(tok.content):
                if m.start() > at:
                    children.append(_text(tok.content[at : m.start()]))
                n = int(m.group(1) or m.group(2))
                cite = Token("html_inline", "", 0)
                cite.content = f'<sup class="pdf-cite"><a href="#src-{n}">{n}</a></sup>'
                children.append(cite)
                at = m.end()
            if at < len(tok.content):
                children.append(_text(tok.content[at:]))
        block.children = children


def _text(content: str) -> Token:
    tok = Token("text", "", 0)
    tok.content = content
    return tok


_md = MarkdownIt("commonmark", {"html": False, "linkify": False, "typographer": False}).enable(
    ["table", "strikethrough"]
)
_md.core.ruler.push("pdf_citations", _citations)


def _drop_definitions(markdown: str) -> str:
    """The markdown without its footnote definition lines, leaving fenced code whole."""
    out: list[str] = []
    fenced = False
    for line in markdown.split("\n"):
        if _FENCE.match(line):
            fenced = not fenced
        elif not fenced and _DEFINITION.match(line):
            continue
        out.append(line)
    return "\n".join(out)


def markdown_html(markdown: str) -> str:
    """The Markdown body as HTML, raw HTML off, with `[^n]` citations as superscripts that
    link to the printed source list and the definition lines dropped."""
    return _md.render(_drop_definitions(markdown))


def _href(url: str) -> str | None:
    return url if url.startswith(("https://", "http://")) else None


def sources_html(sources: list[dict[str, Any]]) -> str:
    """The numbered source list a report's citations point at, as save_report stored it."""
    items = []
    for i, src in enumerate(sources, start=1):
        url = str(src.get("url") or "")
        title = str(src.get("title") or "") or url
        link = _href(url)
        shown = escape(title)
        tail = f' <a href="{escape(link)}">{escape(url)}</a>' if link and title != url else ""
        body = f'<a href="{escape(link)}">{shown}</a>' if link and title == url else shown
        items.append(f'<li id="src-{i}">{body}{tail}</li>')
    if not items:
        return ""
    return f'<section class="pdf-sources"><h2>Sources</h2><ol>{"".join(items)}</ol></section>'


def document_html(title: str, body: str, *, meta: str = "", sources: str = "") -> str:
    """A whole printable page: the print stylesheet, the title and its line of detail, then
    the body and any sources."""
    head = f"<h1>{escape(title)}</h1>" if title else ""
    line = f'<p class="pdf-meta">{escape(meta)}</p>' if meta else ""
    return f"{PRINT_CSS}<article>{head}{line}{body}{sources}</article>"


def pdf_filename(title: str) -> str:
    """The file's name: the title as one plain segment, ending in .pdf."""
    clean = _UNSAFE_NAME.sub(" ", title).strip()
    clean = re.sub(r"\s+", " ", clean)[:_MAX_NAME].rstrip() or "document"
    return f"{clean}.pdf"


def page_count(data: bytes) -> int:
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        return int(doc.page_count)


def _size(n: int) -> str:
    if n >= 1024 * 1024:
        return f"{n / (1024 * 1024):.1f} MB"
    return f"{max(1, round(n / 1024))} KB"


def build_pdf_handlers(
    maker: async_sessionmaker[AsyncSession],
    blobs: BlobStore,
    images: GeneratedImageRepo,
    attachments: TurnAttachmentRepo,
    htmlrender: HtmlRenderClient,
) -> dict[str, ToolHandler]:
    """`make_pdf`, bound to the renderer, the blob store and chat attachments."""

    async def make_pdf(arguments: dict, ctx: ToolContext) -> ToolOutput:
        out = await _make(arguments, ctx)
        if isinstance(out, ToolOutput):
            return out
        # Every bare-text answer is a PDF that wasn't made: say so on the step row, so the
        # owner doesn't go looking on the shelf for it.
        return ToolOutput(out, failed=True, result_brief="no PDF made")

    async def _source(arguments: dict, ctx: ToolContext) -> tuple[str, str, bool] | str:
        """(title, printable html, whether the model laid the page out) from whichever
        source the call named, or why not."""
        title = " ".join(str(arguments.get("title") or "").split())
        report_ref = str(arguments.get("report") or "").strip()
        markdown = str(arguments.get("markdown") or "").strip()
        html = str(arguments.get("html") or "").strip()
        if sum(1 for v in (report_ref, markdown, html) if v) != 1:
            return (
                "make_pdf needs exactly one of `report` (a research report's library id or exact"
                " question), `markdown`, or `html`."
            )
        if len(title) > MAX_TITLE_CHARS:
            return f"Keep the `title` under {MAX_TITLE_CHARS} characters."
        today = datetime.now(UTC).strftime("%B %-d, %Y")
        if report_ref:
            record = await fetch_report(maker, report_ref, principal_id=ctx.session.principal_id)
            if record is None:
                return (
                    f"No research report matches {report_ref!r}. Pass the library id a report"
                    " tool returned (save_report, deep_research, list_research_reports), or the"
                    " report's exact question."
                )
            title = title or record.question or "Research report"
            made = record.created_at.strftime("%B %-d, %Y") if record.created_at else today
            count = len(record.sources)
            meta = f"Research report · {made}" + (
                f" · {count} source{'s' if count != 1 else ''}" if count else ""
            )
            body = markdown_html(record.report_md)
            sources = sources_html(record.sources)
            return title, document_html(title, body, meta=meta, sources=sources), False
        if not title:
            return "make_pdf needs a `title`; it names the file too."
        if markdown:
            if len(markdown) > MAX_MARKDOWN_CHARS:
                return f"That Markdown is over {MAX_MARKDOWN_CHARS} characters; split it."
            # A document that opens with its own title heading doesn't print it twice.
            first = markdown.lstrip().split("\n", 1)[0].strip()
            heading = "" if first.lstrip("# ").strip() == title and first.startswith("#") else title
            return title, document_html(heading, markdown_html(markdown)), False
        if len(html.encode("utf-8")) > MAX_MARKUP_BYTES:
            return f"That html is over {MAX_MARKUP_BYTES // 1000} KB; tighten it."
        return title, html, True

    async def _make(arguments: dict, ctx: ToolContext) -> ToolOutput | str:
        session_id = ctx.agent_session_id
        if session_id is None:
            return "make_pdf keeps the PDF in a chat, and this run has no chat."
        if not htmlrender.configured:
            return "The page renderer isn't set up on this box, so no PDF can be printed."
        paper = str(arguments.get("paper") or "letter").strip().lower()
        if paper not in PAPERS:
            return f"`paper` is one of: {', '.join(sorted(PAPERS))}."
        landscape = arguments.get("landscape") is True
        show = arguments.get("show", True) is not False
        got = await _source(arguments, ctx)
        if isinstance(got, str):
            return got
        title, page, laid_out = got
        inlined = await inline_image_refs(
            page,
            ctx.session,
            maker=maker,
            images=images,
            blobs=blobs,
            attachments=attachments,
            agent_session_id=session_id,
            reach=crew_reach(ctx),
        )
        if inlined.error:
            return f"No PDF made: {inlined.error}"
        # A page the model laid out may set its own margins with `@page`; ours, and any page
        # that doesn't, get the default (a report that merely quotes "@page" keeps them).
        margin = 0.0 if laid_out and "@page" in inlined.html else 0.6
        try:
            data = await htmlrender.pdf(
                inlined.html, paper=paper, landscape=landscape, margin_in=margin
            )
        except HtmlRenderError as exc:
            return f"No PDF made: {exc}"
        try:
            pages = await asyncio.to_thread(page_count, data)
        except Exception:  # noqa: BLE001 - the renderer's own output; a count is not essential
            log.warning("make_pdf.uncounted", exc_info=True)
            pages = 0
        resolved = await attachments.session_write_context(ctx.session, session_id)
        if resolved is None:
            return "This chat can't keep files."
        write_ctx, domain = resolved
        filename = pdf_filename(title)
        sha = await blobs.put(data)
        info = await attachments.add(
            write_ctx,
            session_id,
            sha256=sha,
            filename=filename,
            media_type=PDF_MEDIA_TYPE,
            size_bytes=len(data),
            domain_code=domain,
        )
        log.info("make_pdf.made", pages=pages, size_bytes=info.size_bytes)
        data_out: dict[str, Any] = {
            "attachment_id": info.id,
            "filename": info.filename,
            "title": title,
            "media_type": PDF_MEDIA_TYPE,
            "size_bytes": info.size_bytes,
            "pages": pages,
            "paper": paper,
        }
        if not show:
            data_out[SHELF_ONLY] = True
        view = ViewPayload(view="pdf_document", surface="inline", data=data_out)
        sheets = f"{pages} page{'s' if pages != 1 else ''}, " if pages else ""
        quietly = "" if show else " without a card in the chat"
        return ToolOutput(
            f"Made {info.filename} ({sheets}{_size(info.size_bytes)}) and kept it in this chat's"
            f" Artifacts{quietly} as attachment_id {info.id}; the owner can read it there, share"
            " it or download it. Don't paste its text again: say in a sentence what it is. To"
            " change it, call make_pdf again; each call makes a new file.",
            view=view,
            result_brief=f"{sheets}{info.filename}".strip(", "),
        )

    return {"make_pdf": make_pdf}
