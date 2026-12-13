"""The `news_briefing` tool: the daily-news `briefing` engine as a tool of its own.

The engine (deterministic gather, force-fetch, one tool-less writer: `daily_briefing.py`) used to
be reachable only as a `deep_research` preset. Research is moving onto Jerv's own plans
(`docs/plans/JERV_PLANS_AND_TASKS_PLAN.md` §6), and a briefing is not research: it has fixed
beats and no angles to steer. So the briefing keeps its engine and gets its own door, and the
save path, its framing and its progress phases live here rather than inside `deep_research.py`,
which P4 deletes. Until then `deep_research(preset=daily_news)` delegates to this same code.
"""

from __future__ import annotations

import re

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain import model_calls
from jbrain.agent.contracts import ToolProgressEvent, ViewPayload, WebSource
from jbrain.agent.daily_briefing import BRIEFING_PHASES, BriefingResult, DailyBriefingBuilder
from jbrain.agent.loop import ToolContext, ToolOutput
from jbrain.agent.reflexion import cited_indices
from jbrain.agent.research_presets import (
    PresetError,
    RenderedPreset,
    available,
    date_variables,
    get,
    render_preset,
)
from jbrain.external.research_corpus import persist_report
from jbrain.llm import LlmRouter
from jbrain.web.feeds import FeedClient
from jbrain.web.fetch import WebFetcher
from jbrain.web.search import SearxngClient

log = structlog.get_logger()

NEWS_BRIEFING_TOOL = "news_briefing"
DEFAULT_PRESET = "daily_news"
_BRIEFING_ENGINE = "briefing"

# A `## Sources` / `## References` heading LINE (exact heading text, any level, case-insensitive).
# Exact-text, not substring, so "## Data sources and methods" or a preset section never matches;
# the block is conventionally LAST (the Scope note references "the sources listed below"), so the
# LAST such heading is the real block and truncating from it to EOF strips it without eating prose.
_SOURCES_SECTION_RE = re.compile(r"(?im)^[ \t]*#{1,6}[ \t]*(?:sources|references)[ \t]*$")

_REPORT_NOTE = (
    "\n\n[NOTE TO ASSISTANT — not part of the report: the full cited report above is ALREADY "
    "shown to the owner as a card. Reply with only a one-line lead-in (or one genuinely new "
    "point). Do NOT restate, re-summarize, or re-list the report's contents.]"
)


def finalize_sources(report: str, sources: list[WebSource]) -> str:
    """Rebuild the report's trailing `## Sources` block DETERMINISTICALLY as a one-to-one
    mirror of the in-body `[^n]` markers — the engine enforcing what the prompt can't. gpt-oss
    is unreliable at this bookkeeping: it emits duplicate footnote definitions, orphan entries
    the prose never cites, or drops the block entirely (all seen in live runs). So discard
    whatever list it wrote and project the body's markers onto the canonical `sources` registry.

    Pure and NO-RENUMBER: body marker integers and the `sources` array are untouched — `[^n]`
    keeps binding positionally to `sources[n-1]` (== the persisted chips == the view's
    `web_sources[n-1]`), so nothing downstream desyncs. Only the trailing prose list is rewritten.
    Reads both ASCII `[^n]` and fullwidth `【n】` (via `cited_indices`) but writes ASCII. A marker
    past the registry is dropped from the list (the dangling-citation gate is what corrects it
    upstream); zero resolvable markers ⇒ no block at all (the honest all-noise / uncited case)."""
    matches = list(_SOURCES_SECTION_RE.finditer(report))
    body = report[: matches[-1].start()] if matches else report
    body = body.rstrip()
    nums = sorted({n for n in cited_indices(body) if 1 <= n <= len(sources)})
    if not nums:
        return body + "\n"
    lines = [f"[^{n}] {sources[n - 1].title or sources[n - 1].url}" for n in nums]
    return body + "\n\n## Sources\n" + "\n".join(lines) + "\n"


def _refuse(reason: str) -> str:
    return f"Refused: {reason}"


def _briefing_presets() -> list[str]:
    return [n for n in available() if (p := get(n)) is not None and p.engine == _BRIEFING_ENGINE]


class NewsBriefingService:
    """Runs one briefing preset end to end: gather, write, finalize, save, frame."""

    def __init__(
        self,
        *,
        router: LlmRouter,
        maker: async_sessionmaker[AsyncSession] | None = None,
        feeds: FeedClient | None = None,
        searxng: SearxngClient | None = None,
        fetcher: WebFetcher | None = None,
    ) -> None:
        # No DB (a headless or test build) skips the save; the briefing still renders.
        self._maker = maker
        self._builder = DailyBriefingBuilder(router, feeds=feeds, searxng=searxng, fetcher=fetcher)

    async def owner_tz(self, ctx: ToolContext) -> str | None:
        """The owner's IANA zone for `{{today}}`/`{{now}}`, or None (UTC). A settings hiccup
        must never fail a briefing, so any error falls back to UTC."""
        if self._maker is None:
            return None
        try:
            from jbrain.settings_store import SqlSettingsStore

            return await SqlSettingsStore(self._maker).owner_timezone(ctx.session)
        except Exception:  # noqa: BLE001 - UTC is the fallback, never a failed run.
            log.warning("news_briefing.owner_tz_read_failed", exc_info=True)
            return None

    async def brief(self, ctx: ToolContext, args: dict) -> str:
        """The `news_briefing` tool. Unlike `deep_research` it needs no sub-agent tree, so a
        headless scheduled task can run it without the fan-out opt-in."""
        name = args.get("preset") or DEFAULT_PRESET
        if not isinstance(name, str) or name not in _briefing_presets():
            return _refuse(f"unknown briefing {name!r}; choose one of {_briefing_presets()}.")
        variables = args.get("variables")
        if variables is not None and not isinstance(variables, dict):
            return _refuse("`variables` must be an object mapping preset variable names to values.")
        rendered = date_variables(await self.owner_tz(ctx))
        rendered.update({str(k): str(v) for k, v in (variables or {}).items()})
        try:
            rp = render_preset(name, rendered)
        except PresetError as exc:
            return _refuse(str(exc))
        # The framing and finding count assume a web briefing; a library-mode one would need
        # the pipeline's source labels, so it is refused until one exists.
        if rp.source_mode != "web":
            return _refuse(f"briefing {name!r} is not a web briefing.")
        with model_calls.about(
            activity=model_calls.JOBS,
            kind="Daily briefing",
            purpose=f"Writing the {name} briefing",
        ):
            return await self.run(ctx, rp, tool=NEWS_BRIEFING_TOOL)

    async def run(
        self,
        ctx: ToolContext,
        rp: RenderedPreset,
        *,
        tool: str,
        require_persist: bool = False,
    ) -> str:
        """Gather, write and save one briefing. `tool` is the library row's tool, so a run from
        `news_briefing` and one from `deep_research` on the same day are separate rows."""
        result: BriefingResult = await self._builder.build(
            ctx,
            question=rp.question,
            objective=rp.objective,
            sections=list(rp.sections),
            progress=lambda step, label, preview, reasoning: _phase(
                ctx, step, label, preview, reasoning
            ),
        )
        if result.empty:
            return _refuse(
                "the news briefing gathered no usable articles — the feeds and news search "
                "all came back empty."
            )
        # A failed writer refuses with the model diagnosis instead of saving a hollow report.
        if result.writer_failed:
            return _refuse(
                "the news briefing gathered the day's articles but the writer failed to produce "
                f"the briefing — {result.failure_detail}"
            )
        # A marker past the registry is dropped rather than re-written: a briefing has no
        # second synthesis pass, and a broken chip is worse than a missing one.
        n_src = len(result.sources)
        body = re.sub(
            r"\[\^(\d+)\]",
            lambda m: m.group(0) if int(m.group(1)) <= n_src else "",
            result.report_md,
        )
        report = finalize_sources(body, result.sources)
        findings = sum(1 for r in result.roster if r.ok and r.persona == "research_fetch")
        truncated = any(r.truncated for r in result.roster)
        await self._persist(
            ctx,
            rp,
            report=report,
            result=result,
            findings=findings,
            truncated=truncated,
            tool=tool,
            require_persist=require_persist,
        )
        return ToolOutput(
            _frame(report, rp.question, findings, result.coverage_limited),
            view=_view(report, rp, result, findings, truncated),
            result_brief=f"{n_src} sources",
        )

    async def _persist(
        self,
        ctx: ToolContext,
        rp: RenderedPreset,
        *,
        report: str,
        result: BriefingResult,
        findings: int,
        truncated: bool,
        tool: str,
        require_persist: bool,
    ) -> None:
        """Best-effort by default (the owner already sees the card); `require_persist` is for a
        caller whose only delivery is the library row, so a lost write fails the run."""
        if self._maker is None:
            return
        try:
            await persist_report(
                self._maker,
                session_id=ctx.agent_session_id,
                question=rp.question,
                report_md=report,
                complexity="deep",
                rounds=1,
                sub_agents=findings,
                analyzed=False,
                revised=False,
                coverage_limited=result.coverage_limited,
                truncated=truncated,
                sources=[
                    {"url": ws.url, "title": ws.title, "read": ws.read} for ws in result.sources
                ],
                source_mode=rp.source_mode,
                tool=tool,
                retention_days=rp.retention_days,
                model_spec=ctx.model_override,
            )
        except Exception:  # noqa: BLE001 - best-effort; the briefing already rendered
            log.warning("news_briefing.persist_failed", exc_info=True)
            if require_persist:
                raise


def _phase(
    ctx: ToolContext, step: int, label: str, preview: str | None, reasoning: str | None
) -> None:
    """One Gather / Read / Write phase. The event carries the briefing's own phase list, so the
    PWA draws these three rather than the research pipeline's eight."""
    if ctx.emit_event is not None:
        ctx.emit_event(
            ToolProgressEvent(
                tool_call_id="",
                step=step,
                total=0,
                label=label,
                preview=preview,
                reasoning=reasoning,
                phases=list(BRIEFING_PHASES),
            )
        )


def _frame(report: str, question: str, findings: int, coverage_limited: bool) -> str:
    """The model-facing observation: a provenance line, the report, and a trailing reminder not
    to restate it. A small local model obeys an instruction right before it writes far better
    than a distant schema line, which is why the reminder trails."""
    notes = ["complexity: deep", f"{findings} sub-agent finding(s)"]
    if coverage_limited:
        notes.append("gap round skipped (budget) — coverage may be partial")
    return f"DEEP RESEARCH REPORT — {question}\n({'; '.join(notes)})\n\n{report}{_REPORT_NOTE}"


def _view(
    report: str, rp: RenderedPreset, result: BriefingResult, findings: int, truncated: bool
) -> ViewPayload:
    """The same `deep_research_report` card a pipeline run shows, so the library card, the
    read-aloud sections and the citation chips need nothing new."""
    return ViewPayload(
        view="deep_research_report",
        data={
            "question": rp.question,
            "complexity": "deep",
            "report_md": report,
            "source_mode": rp.source_mode,
            "sub_agents": findings,
            "rounds": 1,
            "analyzed": False,
            "revised": False,
            "coverage_limited": result.coverage_limited,
            "truncated": truncated,
            "web_sources": [{"url": ws.url, "title": ws.title} for ws in result.sources],
            "children": [
                {
                    "label": r.label,
                    "persona": r.persona,
                    "ok": r.ok,
                    "summary": r.summary,
                    "session_id": r.session_id,
                }
                for r in result.roster
            ],
        },
    )


class NewsBriefingRef:
    """Late-bound handler: the service needs the router, which may be absent in a headless
    build, so an unbound ref refuses cleanly."""

    def __init__(self) -> None:
        self.service: NewsBriefingService | None = None

    async def __call__(self, args: dict, ctx: ToolContext) -> str:
        if self.service is None:
            return _refuse("the news briefing is not available in this configuration.")
        return await self.service.brief(ctx, args)
