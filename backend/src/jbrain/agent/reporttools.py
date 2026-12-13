"""jerv's `save_report`: the last task of a research plan (docs/plans/JERV_PLANS_AND_TASKS_PLAN.md
P3). It files a report jerv wrote in its own context into the research library and shows the
same report card `deep_research` does, which stays offered beside it until the owner confirms
this path works.

The guard is the citation check. A report cites with `[^n]` markers against an ordered list of
URLs, and every URL must be a page a tool actually opened and read in this conversation: this
turn's reads (`ToolContext.read_pages`) or an earlier turn's, read back from the transcript's
recorded `web_sources` with `read` set. Those come from the tools' own calls, never the model's
prose, so a report can't cite an address the model remembered or invented. Anything else is
refused with the bad entries named, so the model can fix the report and save again.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING
from urllib.parse import urlsplit, urlunsplit

import structlog

from jbrain.agent.contracts import ViewPayload
from jbrain.agent.loop import ToolContext, ToolHandler, ToolOutput
from jbrain.agent.transcript_store import AgentTranscript
from jbrain.external.research_corpus import persist_report

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

log = structlog.get_logger()

# The library row's tool tag: dedup is per (question, tool), so a plan report and a
# deep_research report on one question sit side by side for the comparison.
REPORT_TOOL = "plan_report"
MAX_REPORT_CHARS = 200_000
MAX_SOURCES = 120
MAX_RETENTION_DAYS = 3650
MAX_QUESTION_CHARS = 500
# `[^n]`, and the fullwidth forms a browsing model sometimes writes.
_MARKER = re.compile(r"\[\^(\d+)\]|【\^?(\d+)】")
# What never counts as a citation: code, and footnote definition lines (`[^1]: url`), which
# would otherwise "cite" every source without a single claim carrying a marker.
_CODE = re.compile(r"^[ \t]*```.*?(?:^[ \t]*```[^\n]*$|\Z)|`[^`\n]*`", re.MULTILINE | re.DOTALL)
_FOOTNOTE_DEF = re.compile(r"^\s*\[\^\d+\]:.*$", re.MULTILINE)
# What the PWA's renderer turns into a live link: `[text](target)` and `【target】`. The target
# runs to the first space or the closing parenthesis, allowing one balanced `(...)` inside it
# (a Wikipedia title). Bare URLs and `<url>` render as plain text, so they are not links.
_LINK = re.compile(r"\]\(\s*<?((?:[^()\s<>]|\([^()\s]*\))+)>?|【\s*([^】\s]+)\s*】")


def _key(url: str) -> str:
    """A URL as the ledger compares it: scheme and host case-folded, fragment and a trailing
    slash dropped, so the same page read and cited in two spellings still matches."""
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return url.strip()
    path = parts.path.rstrip("/")
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), path, parts.query, ""))


def _prose(markdown: str) -> str:
    return _FOOTNOTE_DEF.sub("", _CODE.sub("", markdown))


def markers(markdown: str) -> list[int]:
    """Every citation number in the report's prose, in order of appearance."""
    return [int(a or b) for a, b in _MARKER.findall(_prose(markdown))]


def body_links(markdown: str) -> list[str]:
    """Every link target the report body would render live, outside code. A `【n】` citation
    marker is not a link."""
    text = _CODE.sub("", markdown)
    out: list[str] = []
    for paren, bracket in _LINK.findall(text):
        target = paren or bracket
        if re.fullmatch(r"\^?\d+", target):
            continue
        out.append(target)
    return out


def check_citations(
    markdown: str, sources: list[str], ledger: dict[str, str]
) -> tuple[list[str], list[dict[str, object]]]:
    """The citation check: (problems, the sources as the library stores them). Every source
    must be a page read in this conversation, every marker must name one, and every source
    must be cited, so the list the owner taps through is exactly what the report rests on."""
    problems: list[str] = []
    read = {_key(u): (u, t) for u, t in ledger.items()}
    stored: list[dict[str, object]] = []
    unread: list[str] = []
    for url in sources:
        hit = read.get(_key(url))
        if hit is None:
            unread.append(url)
        else:
            stored.append({"url": hit[0], "title": hit[1] or hit[0], "read": True})
    if unread:
        problems.append(
            "these sources were never opened and read in this conversation (cite only pages"
            " a tool read, e.g. with web_fetch): " + ", ".join(unread[:10])
        )
    used = markers(markdown)
    dangling = sorted({n for n in used if n < 1 or n > len(sources)})
    if dangling:
        problems.append(
            "these markers name no source in the list: " + ", ".join(f"[^{n}]" for n in dangling)
        )
    unused = [i for i in range(1, len(sources) + 1) if i not in set(used)]
    if unused:
        problems.append(
            "these sources are never cited; cite them or drop them: "
            + ", ".join(f"{i} ({sources[i - 1]})" for i in unused[:10])
        )
    if not sources:
        problems.append("a report needs sources: list the pages it rests on and cite them.")
    elif not used:
        problems.append("the report carries no [^n] markers; cite each claim's source.")
    stray = [u for u in dict.fromkeys(body_links(markdown)) if _key(u) not in read]
    if stray:
        problems.append(
            "the report links to pages nobody read here; cite read pages with [^n] instead"
            " of writing links: " + ", ".join(stray[:10])
        )
    return problems, stored


def _ledger_from_turns(turns: list) -> dict[str, str]:
    pages: dict[str, str] = {}
    for turn in turns:
        for step in getattr(turn, "tools", None) or []:
            for src in step.get("web_sources") or []:
                if isinstance(src, dict) and src.get("read") and src.get("url"):
                    pages.setdefault(str(src["url"]), str(src.get("title") or ""))
    return pages


def build_report_handlers(maker: async_sessionmaker[AsyncSession]) -> dict[str, ToolHandler]:
    transcript = AgentTranscript(maker)

    async def save_report(arguments: dict, ctx: ToolContext) -> str | ToolOutput:
        question = " ".join(str(arguments.get("question") or "").split())
        markdown = str(arguments.get("markdown") or "").strip()
        raw_sources = arguments.get("sources") or []
        if not question or not markdown:
            return "Nothing saved: save_report needs the `question` and the report `markdown`."
        if len(question) > MAX_QUESTION_CHARS:
            return f"Nothing saved: keep the `question` under {MAX_QUESTION_CHARS} characters."
        if len(markdown) > MAX_REPORT_CHARS:
            return f"Nothing saved: the report is over {MAX_REPORT_CHARS} characters; tighten it."
        if not isinstance(raw_sources, list) or not all(isinstance(u, str) for u in raw_sources):
            return "Nothing saved: `sources` must be a list of URLs, in [^n] order."
        sources = [u.strip() for u in raw_sources if u.strip()]
        if len(sources) > MAX_SOURCES:
            return f"Nothing saved: at most {MAX_SOURCES} sources."
        if len({_key(u) for u in sources}) != len(sources):
            return "Nothing saved: a source is listed twice; list each page once."
        retention = arguments.get("retention_days")
        if retention is not None and (
            isinstance(retention, bool)
            or not isinstance(retention, int)
            or not 1 <= retention <= MAX_RETENTION_DAYS
        ):
            return (
                f"Nothing saved: `retention_days` is a whole number from 1 to {MAX_RETENTION_DAYS}."
            )

        ledger = dict(ctx.read_pages)
        if ctx.agent_session_id:
            try:
                turns = await transcript.load(ctx.session, ctx.agent_session_id)
            except Exception:  # noqa: BLE001 - this turn's reads still count without history
                log.warning("save_report.transcript_unread", exc_info=True)
                turns = []
            for url, title in _ledger_from_turns(turns).items():
                ledger.setdefault(url, title)
        problems, stored = check_citations(markdown, sources, ledger)
        if problems:
            return "Nothing saved. Fix the report and call save_report again:\n- " + "\n- ".join(
                problems
            )

        report_id = await persist_report(
            maker,
            session_id=ctx.agent_session_id,
            question=question,
            report_md=markdown,
            complexity="plan",
            rounds=0,
            # The card's count chip reads this as the report's source count.
            sub_agents=len(stored),
            analyzed=False,
            revised=False,
            coverage_limited=False,
            truncated=False,
            sources=stored,
            source_mode="web",
            tool=REPORT_TOOL,
            retention_days=retention,
            model_spec=ctx.model_override,
        )
        view = ViewPayload(
            view="deep_research_report",
            surface="inline",
            data={
                "question": question,
                "complexity": "plan",
                "report_md": markdown,
                "source_mode": "web",
                "sub_agents": len(stored),
                "rounds": 0,
                "analyzed": False,
                "revised": False,
                "coverage_limited": False,
                "truncated": False,
                "web_sources": [{"url": s["url"], "title": s["title"]} for s in stored],
                "children": [],
            },
        )
        return ToolOutput(
            f"Saved to the research library (id {report_id}), with {len(stored)} sources. The"
            " owner sees the report card; don't paste the report again, say in a sentence"
            " what it found.",
            view=view,
            result_brief=f"{len(stored)} sources",
        )

    return {"save_report": save_report}
