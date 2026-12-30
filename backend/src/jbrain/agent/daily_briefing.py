"""A lean, single-writer daily-news briefing builder (docs/plans/DAILY_NEWS_V2_PLAN.md).

An alternative to the fan pipeline for the `daily_news` shape, built on one observation:
now that fetch/extract is reliable (the reader→byparr→Tavily recovery chain un-walls a URL
off-box), GATHERING no longer needs a fan of search-scout + fetch-reader sub-agents. It is a
DETERMINISTIC step — pull the curated feeds, news-search each beat, force-fetch the picks to
clean full text — that spends ZERO model tokens. The only unavoidable model work is WRITING
the briefing over that pre-fetched text.

So this builder does exactly that: deterministic per-beat gather → force-fetch → ONE tool-less
writer call (the same synthesizer prompt the pipeline uses, fed real article text as findings)
→ a deterministic section-completeness check → at most ONE repair call. The writer never holds
a search or fetch tool, so it cannot write from a snippet — the anti-hallucination guarantee is
structural, not prompted. Selected side-by-side with the pipeline via a preset's `engine:
briefing` flag; the existing `daily_news` preset (engine `pipeline`) is untouched.
"""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

import structlog

from jbrain.agent.contracts import WebSource
from jbrain.agent.loop import ToolContext
from jbrain.agent.spawn import _ChildResult
from jbrain.llm import LlmRouter
from jbrain.llm.errors import LlmStreamTruncatedError
from jbrain.llm.promptfile import load_prompt
from jbrain.llm.slot_roles import SlotRole
from jbrain.llm.types import LlmTurn, ReasoningChunk, TextChunk, UserMessage
from jbrain.web.feeds import FeedClient
from jbrain.web.fetch import WebFetcher, WebFetchError
from jbrain.web.search import SearxngClient, WebSearchError

log = structlog.get_logger()

_PROMPTS = Path(__file__).parent / "prompts"
# The writer IS the pipeline's synthesizer — the same, proven "write the report from findings +
# outline + numbered sources, cite [^n]" contract — just fed deterministically-gathered article
# text instead of sub-agent findings. Reused, not forked, so writing quality tracks the pipeline.
_SYNTH = load_prompt(_PROMPTS / "deep_research_synthesize.prompt")
_TASK = "agent.turn"
# The writer's output ceiling. Sized WELL above the ~2-4k tokens a six-section briefing actually
# needs because the `agent.turn` task can be routed to a HYBRID REASONER (gpt-oss, Nemotron): those
# models spend part — sometimes all — of the output budget in a `<think>` channel BEFORE emitting
# any visible briefing text. A tight cap starves the visible answer: the model burns the whole
# budget thinking, hits `max_tokens`, and returns an empty briefing (the chars=0 failure this
# builder now detects and refuses loudly, below). A generous cap gives the reasoning room to finish
# and still leave the briefing; a non-thinking model just stops at `end_turn` far under it, so the
# larger ceiling costs nothing there. Both the initial write and the one repair pass use it.
_WRITER_MAX_TOKENS = 32000

# The builder's OWN progress timeline. It rides in the ToolProgressEvent so the PWA draws THESE
# stages instead of the old research pipeline's eight:
# the two deterministic, model-free steps (feeds+search, then force-fetch) are shown as their own
# phases so the owner sees the zero-token gather happening, then the streamed writer.
BRIEFING_PHASES: tuple[str, ...] = ("Gather", "Read", "Write")
# The writer's draft and thinking go out as deltas, in order, the way a chat turn's do
# (DEVELOPMENT.md rule 4). They are batched for at most this long so a fast decode costs the live
# turn a frame every 50 ms rather than one per token; nothing is re-sent, so the frame count is
# all a long write costs (owner, 2026-12-30: "disallow the chunked path", which retired the
# half-second whole-draft and thinking-tail snapshots the PWA used to stitch and pace).
DELTA_S = 0.05


class DeltaBuffer:
    """The writer's unsent draft and thinking, due once `DELTA_S` has passed since the last
    frame."""

    def __init__(self) -> None:
        self._at = 0.0
        self.draft: list[str] = []
        self.reasoning: list[str] = []

    def add(self, piece: str, *, reasoning: bool) -> None:
        (self.reasoning if reasoning else self.draft).append(piece)

    def take(self, *, force: bool = False) -> tuple[str | None, str | None] | None:
        """The pending `(draft, reasoning)` deltas, or None when nothing is due."""
        if not (self.draft or self.reasoning):
            return None
        now = time.monotonic()
        if not force and now - self._at < DELTA_S:
            return None
        self._at = now
        draft, reasoning = "".join(self.draft), "".join(self.reasoning)
        self.draft, self.reasoning = [], []
        return draft or None, reasoning or None


# The builder's progress callback: `(step, label, draft_delta, reasoning_delta, restart)`, where
# `step` is the 1-based index into BRIEFING_PHASES, `label` is the human status line, the deltas
# are what the writer added to its draft and thinking since the last call (None for the
# deterministic phases), and `restart` says the writer began again (the repair pass), so what was
# shown of the earlier draft is cleared. The caller turns each call into a ToolProgressEvent.
ProgressFn = Callable[[int, str, "str | None", "str | None", bool], None]

# Per-article text handed to the writer. News is inverted-pyramid — the who/what/when is up top —
# so a few thousand chars carries the facts without ballooning the writer's context (the one
# thing that sets wall-clock on the single local model).
_BRIEF_BODY_CHARS = 3000
# Bounded concurrency for the force-fetch step (network I/O, off the model budget) so the summary
# beats' articles open in parallel instead of serially, without stampeding the fetch tiers.
_FETCH_CONCURRENCY = 6


# The spoken briefing's rules about what NOT to say, which override the shared synthesizer system
# prompt (written for research reports, where naming a gap or closing on a Scope note is honest).
# Read aloud, those turn into a running list of what the briefing doesn't have, and the local
# Qwen models followed them literally: a week of briefings carried "the sources gathered did not
# include a launch window", "one gap to flag: no new SpaceX reporting", "one note on sourcing"
# and a spoken Scope note. Qwen weighs the end of a long prompt most, so a short reminder repeats
# the core rule after the article text.
_SPOKEN_RULES = (
    "SPOKEN BRIEFING RULES — these override the system prompt wherever they differ. In"
    " particular, IGNORE its rules to keep an empty section's heading and say so, to say plainly"
    " what could not be established or confirmed, to add or split sections, and to close with a"
    " Scope note.\n"
    "- Report ONLY what the articles below contain. Never tell the listener what is missing: no"
    " sentence about what the sources did not include, what was not found, which topics had no"
    " news, or what you cannot tell him (no launch window, no weather alert, no SpaceX news, no"
    " market numbers). When something isn't in the articles, say nothing about it.\n"
    "- The topics the objective lists (SpaceX, launches, weather alerts, markets, and so on) are"
    " what to INCLUDE when the articles carry them. They are not a checklist to account for.\n"
    '- No commentary about the sourcing or the briefing itself: no "one note on sourcing", "one'
    ' gap to flag", "housekeeping notes", "the coverage is centered on Britain", "to be'
    ' clear", or mentions of "the sources gathered" or "this run". Put status and'
    ' single-source caveats inside the story\'s own sentence ("is scheduled for", "according to'
    ' a single Forbes report").\n'
    "- Write ONLY the section headings listed above. Do NOT add a Scope note, a production note, or"
    ' an "automated synthesis" line. The briefing ends with the sign-off.\n'
)
_SPOKEN_REMINDER = (
    "\nREMINDER: report what the articles say, and stay silent about anything they don't cover."
    " No gap notes, no sourcing notes, no Scope note. End on the sign-off."
)

# The lead-in of a Scope or production note written as an emphasized paragraph, not a heading.
# The emphasis sits against the word and "Scope" takes a colon or closes the emphasis, so a story's
# `* Scope creep…` bullet or `**Scope of the outage:**` lead-in is never mistaken for one.
_SCOPE_PARA = re.compile(r"^\s*(\*\*|\*|__|_)(scope\s*(:|\1)|production note\b)", re.IGNORECASE)


@dataclass(frozen=True)
class _Beat:
    """One content section's deterministic gather recipe: the news_feed category and the
    news_search query that feed it, and how many articles to open (heavier for the space + AI
    beats, minimal for the strict-admission local beat). `section` must match a heading in the
    preset outline exactly, so the writer's section and this beat's material line up."""

    section: str
    category: str
    query: str
    quota: int


# The six CONTENT beats, mapped to the daily_news section headings. "Good Morning" and "That's
# Your Briefing" carry no beat — the writer composes them from the content per the objective.
_BRIEFING_BEATS: tuple[_Beat, ...] = (
    _Beat("Top National Stories", "national", "top US national news politics government today", 3),
    _Beat(
        "Business & the Economy", "economy", "US markets economy jobs inflation interest rates", 3
    ),
    _Beat("Around the World", "world", "major international world geopolitics news today", 3),
    _Beat("Space Industry", "space", "NASA SpaceX Blue Origin launch space industry news", 5),
    _Beat(
        "Artificial Intelligence & Tech",
        "ai_tech",
        "artificial intelligence AI model release tech news Tesla Musk",
        5,
    ),
    _Beat(
        "Around the Space Coast",
        "local",
        "Titusville Port St. John Brevard County Space Coast Florida news",
        2,
    ),
)


@dataclass(frozen=True)
class _Article:
    """One gathered item: metadata plus the real article `text` (empty until fetched). `read` is
    True once `text` is genuine full article body (from a full-text feed or a successful fetch) —
    the flag the citation registry carries so the writer's source is marked opened, not listed."""

    title: str
    url: str
    published: str
    outlet: str
    text: str
    read: bool


@dataclass(frozen=True)
class BriefingResult:
    """What `build` returns for the caller to persist: the finished spoken briefing, the source
    registry (read=True for opened articles), a synthetic roster (one child per opened article, so
    the stored report's sub-agent count reflects real reads), and whether a repair pass fired."""

    report_md: str
    sources: list[WebSource]
    roster: list[_ChildResult]
    repaired: bool
    # No articles opened for ANY content beat — the caller refuses rather than shipping a hollow
    # "nothing happened anywhere" briefing (the empty-gather parity with the pipeline).
    empty: bool
    # Some (but not all) content beats came back empty — an honest "coverage may be partial" signal
    # the stored report carries, so an infra hiccup that blanked 2 of 6 sections isn't invisible.
    coverage_limited: bool
    # The gather succeeded but the WRITER produced no usable briefing — an empty body, or NOT ONE
    # content section landing even after the repair pass. Distinct from `empty` (nothing gathered):
    # here the day's articles were in hand and the model failed to write over them, typically a
    # hybrid reasoner burning the whole token budget in its `<think>` channel. The caller refuses
    # LOUDLY on this rather than persisting the hollow chars=0 report this used to ship silently.
    writer_failed: bool = False
    # Human-readable diagnosis for the refusal message + the loud log (model stop reason, how the
    # budget split between reasoning and the briefing, and the likely remedy). "" unless failed.
    failure_detail: str = ""


@dataclass(frozen=True)
class _WriteOutcome:
    """One writer turn plus the diagnostics that explain a hollow result. `text` is the visible
    briefing; `stop_reason` is why the model stopped; `output_tokens` is what it spent; and
    `reasoning_chars` is the size of the `<think>` trace the provider split off. A large
    `reasoning_chars` over a near-empty `text` with `stop_reason == "max_tokens"` IS the
    runaway-thinking signature — a hybrid reasoner burning the whole cap before writing anything."""

    text: str
    stop_reason: str | None
    output_tokens: int
    reasoning_chars: int

    @property
    def text_chars(self) -> int:
        return len(self.text)

    @property
    def hit_cap(self) -> bool:
        return self.stop_reason == "max_tokens"

    def diag(self) -> dict[str, object]:
        """The structlog key/values that make a writer failure legible in `logs api`."""
        return {
            "stop_reason": self.stop_reason,
            "output_tokens": self.output_tokens,
            "reasoning_chars": self.reasoning_chars,
            "briefing_chars": self.text_chars,
            "hit_token_cap": self.hit_cap,
        }


def _host(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").removeprefix("www.")
    except ValueError:
        return ""


def _canon(url: str) -> str:
    """A canonical URL key for cross-source dedup — host lowercased (`www.` dropped), trailing
    slash + fragment dropped, and tracking params (utm_*, gclid, fbclid, …) stripped with the rest
    SORTED. The tracking strip is what folds the SAME article surfaced by a feed (which appends
    `?utm_medium=rss`) and by a news search (the bare URL); without it the two survive as
    duplicates and the page is fetched twice and cited twice."""
    try:
        p = urlsplit(url.strip())
        host = (p.hostname or "").lower().removeprefix("www.")
        kept = sorted(
            f"{k}={v}"
            for k, v in parse_qsl(p.query, keep_blank_values=True)
            if not (k.lower().startswith("utm_") or k.lower() in _TRACKING_PARAMS)
        )
        query = "?" + "&".join(kept) if kept else ""
        return f"{host}{p.path.rstrip('/')}{query}"
    except ValueError:
        return url.strip().lower()


# Non-utm tracking params dropped from the dedup key (utm_* is handled by prefix above).
_TRACKING_PARAMS = frozenset({"gclid", "fbclid", "mc_cid", "mc_eid", "igshid", "ref", "cmpid"})


class DailyBriefingBuilder:
    """Build a daily news briefing deterministically-gather-first, single-writer. Dependencies are
    the same on-box clients the tools use; any may be None in a headless/test build (the gather
    just yields fewer candidates), so the builder degrades rather than failing."""

    def __init__(
        self,
        router: LlmRouter,
        *,
        feeds: FeedClient | None = None,
        searxng: SearxngClient | None = None,
        fetcher: WebFetcher | None = None,
    ) -> None:
        self._router = router
        self._feeds = feeds
        self._searxng = searxng
        self._fetcher = fetcher

    async def build(
        self,
        ctx: ToolContext,
        *,
        question: str,
        objective: str,
        sections: list[str],
        progress: ProgressFn | None = None,
    ) -> BriefingResult:
        """Gather each content beat deterministically, force-fetch the picks to real text, write
        the briefing in one call, and repair once if a section heading is missing. `sections` is the
        full preset outline (incl. Good Morning / sign-off); `objective` carries the spoken rules.
        `progress`, if given, is fired at each of the three phases (Gather / Read / Write) — the two
        model-free deterministic steps get a status line, and the streamed writer gets live preview
        text — so the PWA shows the zero-token gather happening and then the briefing written."""

        def _emit(
            step: int,
            label: str,
            draft: str | None = None,
            reasoning: str | None = None,
            restart: bool = False,
        ) -> None:
            if progress is not None:
                progress(step, label, draft, reasoning, restart)

        # 1. GATHER (concurrent, model-free): pull each beat's curated feed + news search, deduped.
        # This spends zero model tokens — feeds and news search are plain network I/O — so it is a
        # phase in its own right, shown to the owner rather than hidden inside "researching".
        _emit(1, "Pulling curated feeds and searching the day's news")
        candidate_lists = await asyncio.gather(*(self._candidates(b) for b in _BRIEFING_BEATS))
        # 2. READ (concurrent, model-free, globally bounded): force-fetch the picks to real text.
        # Beats share ONE fetch semaphore so total concurrent fetches are bounded globally (not
        # per-beat), since each fetch can escalate to the slow solver tier — 6 beats × a per-beat
        # limit would be a 6× stampede on the box. `to_read` counts the picks we'll actually try.
        to_read = sum(
            min(len(c), b.quota * 3) for b, c in zip(_BRIEFING_BEATS, candidate_lists, strict=True)
        )
        _emit(2, f"Reading {to_read} article{'' if to_read == 1 else 's'}")
        sem = asyncio.Semaphore(_FETCH_CONCURRENCY)
        bundles = await asyncio.gather(
            *(
                self._open_beat(b, cands, sem)
                for b, cands in zip(_BRIEFING_BEATS, candidate_lists, strict=True)
            )
        )
        by_section: dict[str, list[_Article]] = {
            beat.section: arts for beat, arts in zip(_BRIEFING_BEATS, bundles, strict=True)
        }
        # Build the citation registry + the writer's findings block from the opened articles.
        articles = [a for arts in bundles for a in arts]
        sources = [WebSource(url=a.url, title=a.title, read=True) for a in articles]
        index = {id(a): i + 1 for i, a in enumerate(articles)}  # [^n] is positional over sources
        empty_beats = [s for s, arts in by_section.items() if not arts]
        roster = [
            _ChildResult(
                label=(a.title or a.url)[:60],
                persona="research_fetch",
                summary=a.text,
                ok=True,
                session_id="",
                web_sources=(WebSource(url=a.url, title=a.title, read=True),),
            )
            for a in articles
        ]
        # A totally-empty gather (every beat blanked — SearXNG down AND feeds down/absent) must NOT
        # ship a fluent "nothing happened anywhere today" briefing; the caller refuses on `empty`.
        # A partial blank flags coverage_limited so the stored report says so honestly.
        if not articles:
            log.warning("daily_briefing.empty_gather")
            return BriefingResult(
                report_md="",
                sources=[],
                roster=roster,
                repaired=False,
                empty=True,
                coverage_limited=True,
            )
        # 3. WRITE — one tool-less call over the real text, STREAMED. The writer cannot search or
        # fetch, so it can only spend the provided article bodies (the structural anti-snippet
        # guarantee); its output is streamed into the progress preview so the PWA renders it live.
        # A beat that gathered nothing is left out of the outline entirely: telling the listener a
        # section is empty is the absence commentary the spoken briefing must not carry.
        outline = [s for s in sections if s not in empty_beats]
        prompt = _writer_prompt(question, objective, outline, by_section, index)
        write_label = "Writing the briefing"
        _emit(3, write_label)
        on_stream = lambda draft, reasoning: _emit(3, write_label, draft, reasoning)  # noqa: E731
        outcome = await self._write(prompt, on_stream=on_stream)
        # 4. Deterministic completeness check over HEADING LINES (not the whole body — a section's
        # words appear in prose too, which would blind a substring test), normalized so `&`≡"and"
        # (the TTS objective spells symbols out, so the writer renders `Business and the Economy`).
        content_sections = [b.section for b in _BRIEFING_BEATS if b.section not in empty_beats]
        missing = _missing_sections(outcome.text, content_sections)
        repaired = False
        if missing:
            log.info("daily_briefing.repairing", missing=missing, **outcome.diag())
            _emit(3, write_label, restart=True)
            outcome = await self._write(prompt + _repair_note(missing), on_stream=on_stream)
            repaired = True
            missing = _missing_sections(outcome.text, content_sections)
            if missing:  # one bounded repair only — don't loop; log the residual for diagnosis
                log.warning("daily_briefing.repair_incomplete", missing=missing, **outcome.diag())
        report = _strip_scope(outcome.text)
        # 5. LOUD failure gate. The gather worked (`articles` is non-empty), but if the writer came
        # back with an empty body — or with NOT ONE content heading even after the repair — there is
        # no briefing to ship. This used to slip through as a persisted chars=0 report that looked
        # "built"; now it fails loudly: an error-level log with the full token/stop-reason detail,
        # and a `writer_failed` result the caller refuses on (so the owner sees a real error, not a
        # blank report). All-missing is the runaway-reasoning signature; empty body is the same.
        writer_failed = (not report.strip()) or len(missing) == len(content_sections)
        failure_detail = ""
        if writer_failed:
            failure_detail = _writer_failure_detail(outcome, len(articles))
            log.error(
                "daily_briefing.writer_produced_no_briefing",
                articles=len(articles),
                missing_sections=missing,
                repaired=repaired,
                writer_max_tokens=_WRITER_MAX_TOKENS,
                remedy=failure_detail,
                **outcome.diag(),
            )
        log.info(
            "daily_briefing.built",
            articles=len(articles),
            repaired=repaired,
            empty_beats=empty_beats,
            chars=len(report),
            writer_failed=writer_failed,
        )
        return BriefingResult(
            report_md=report,
            sources=sources,
            roster=roster,
            repaired=repaired,
            empty=False,
            coverage_limited=bool(empty_beats),
            writer_failed=writer_failed,
            failure_detail=failure_detail,
        )

    async def _open_beat(
        self, beat: _Beat, candidates: list[_Article], sem: asyncio.Semaphore
    ) -> list[_Article]:
        """One beat's opened articles: force-fetch the pre-gathered candidate picks (concurrently,
        under the SHARED `sem`) to real text — skipping a full-text feed item, whose body is already
        in hand. Returns up to `beat.quota` with text. Candidate gather is now a distinct earlier
        phase (`_candidates`), so this is purely the READ step."""

        async def _open(cand: _Article) -> _Article | None:
            if cand.read and cand.text.strip():
                return replace(cand, text=cand.text[:_BRIEF_BODY_CHARS])  # full-text feed: no fetch
            if self._fetcher is None:
                return None
            async with sem:
                try:
                    result = await self._fetcher.fetch(cand.url)
                except WebFetchError as exc:
                    log.info("daily_briefing.fetch_skipped", url=cand.url, error=repr(exc))
                    return None
                except Exception as exc:  # noqa: BLE001 - an off-contract raise (e.g. a malformed
                    # feed link) skips that one lead rather than sinking the whole concurrent run.
                    log.warning("daily_briefing.fetch_error", url=cand.url, error=repr(exc))
                    return None
            text = (result.full_text or result.text or "").strip()
            if not text:
                return None
            return replace(cand, text=text[:_BRIEF_BODY_CHARS], read=True)

        # Try more candidates than the quota so fetch failures don't starve the section, but keep
        # only the first `quota` that opened — order preserves the deterministic candidate ranking.
        opened = await asyncio.gather(*(_open(c) for c in candidates[: beat.quota * 3]))
        return [a for a in opened if a is not None][: beat.quota]

    async def _candidates(self, beat: _Beat) -> list[_Article]:
        """Deduped candidate articles for a beat: the curated feed items FIRST (full-text feeds put
        real body in hand for free), then news-search leads. Both filtered to the day by their
        source. A client that errors or is absent simply contributes nothing (best-effort)."""
        out: list[_Article] = []
        seen: set[str] = set()
        if self._feeds is not None:
            try:
                items = await self._feeds.fetch_category(
                    beat.category, since="day", limit=beat.quota * 3
                )
            except Exception:  # noqa: BLE001 - a feed hiccup never sinks the beat
                log.warning("daily_briefing.feed_failed", category=beat.category, exc_info=True)
                items = []
            for it in items:
                key = _canon(it.url)
                if not key or key in seen:
                    continue
                seen.add(key)
                out.append(
                    _Article(
                        title=it.title,
                        url=it.url,
                        published=it.published,
                        outlet=it.source or _host(it.url),
                        text=it.body,
                        read=it.has_full_body,
                    )
                )
        if self._searxng is not None:
            try:
                hits = await self._searxng.search_news(
                    beat.query, time_range="day", limit=beat.quota * 3
                )
            except WebSearchError as exc:
                log.info("daily_briefing.news_search_failed", query=beat.query, error=repr(exc))
                hits = []
            except Exception as exc:  # noqa: BLE001 - search is best-effort; an off-contract raise
                # contributes nothing rather than crashing the whole concurrent gather.
                log.warning("daily_briefing.news_search_error", query=beat.query, error=repr(exc))
                hits = []
            for h in hits:
                key = _canon(h.url)
                if not key or key in seen:
                    continue
                seen.add(key)
                out.append(
                    _Article(
                        title=h.title,
                        url=h.url,
                        published=h.published,
                        outlet=_host(h.url),
                        text="",
                        read=False,
                    )
                )
        return out

    async def _write(
        self,
        user_text: str,
        *,
        on_stream: Callable[[str | None, str | None], None] | None = None,
    ) -> _WriteOutcome:
        """One writer turn through the LLM adapter (never a provider SDK directly, invariant #1),
        using the pipeline's synthesizer system prompt. STREAMED so the caller can surface the
        briefing being written live: `on_stream`, if given, receives `(draft_delta,
        reasoning_delta)`, what each channel added since the last call, at most every `DELTA_S`
        and once more at the end. The thinking streams too: the frozen empty Write pane the owner
        saw was the writer thinking for minutes with its `<think>` trace discarded. Usage is
        recorded once at the router from the closing turn (the streamed chunks carry none), so
        accounting is unchanged. Returns a `_WriteOutcome` with the text AND the stop-reason /
        token diagnostics, so `build` can tell a hollow briefing apart from a real one and log
        why."""
        parts: list[str] = []
        reason_parts: list[str] = []
        pending = DeltaBuffer()
        final: LlmTurn | None = None
        loop = asyncio.get_running_loop()
        # Text held back by the batch window goes out when the window closes, not with the next
        # chunk, which a model pausing to think may not send for a while.
        later: asyncio.TimerHandle | None = None

        def _flush(*, force: bool = False) -> None:
            nonlocal later
            if on_stream is None:
                return
            due = pending.take(force=force)
            if due is not None:
                if later is not None:
                    later.cancel()
                    later = None
                on_stream(*due)
            elif later is None and not force:
                later = loop.call_later(DELTA_S, _held)

        def _held() -> None:
            nonlocal later
            later = None
            _flush(force=True)

        # The window's timer never outlives the write: fired after a raise, it would put a stray
        # delta on the turn's shared progress queue for the next tool call's drain to claim.
        try:
            try:
                async for part in self._router.converse_stream(
                    _TASK,
                    system=_SYNTH.render(),
                    messages=[UserMessage(text=user_text)],
                    max_tokens=_WRITER_MAX_TOKENS,
                    # A scheduled background write: never jerv's interactive slot.
                    slot_role=SlotRole.SCHEDULED,
                ):
                    if isinstance(part, TextChunk | ReasoningChunk):
                        if not part.text:
                            continue
                        thinking = isinstance(part, ReasoningChunk)
                        (reason_parts if thinking else parts).append(part.text)
                        pending.add(part.text, reasoning=thinking)
                        _flush()
                    elif isinstance(part, LlmTurn):
                        final = part
            except LlmStreamTruncatedError:
                # Cut mid-draft. The router cannot recover a round whose text already streamed, so
                # the partial draft is all there is — keep it and let the caller's `writer_failed`
                # diagnostic gate judge it, which is the loud, actionable path this module built
                # for exactly this. Raising instead would bypass that gate with a raw exception.
                if not "".join(parts).strip():
                    raise
                log.warning("daily_briefing.writer_truncated", chars=len("".join(parts)))
            _flush(force=True)
        finally:
            if later is not None:
                later.cancel()
        # The closing turn carries the authoritative text; fall back to the streamed accumulation
        # if it's empty. The tool's result, not a last frame, carries it to the screen.
        report = (final.text if final and final.text.strip() else "".join(parts)).strip()
        streamed_reason = "".join(reason_parts)
        # The closing turn's `reasoning` is the authoritative full trace; prefer it for the diag
        # count, falling back to the streamed accumulation when the provider only streamed it.
        full_reason = (final.reasoning if final and final.reasoning else streamed_reason) or ""
        return _WriteOutcome(
            text=report,
            stop_reason=final.stop_reason if final else None,
            output_tokens=final.usage.output_tokens if final else 0,
            reasoning_chars=len(full_reason),
        )


def _writer_prompt(
    question: str,
    objective: str,
    sections: list[str],
    by_section: dict[str, list[_Article]],
    index: dict[int, int],
) -> str:
    """The single writer prompt: the spoken-format objective, the fixed outline, the real article
    text grouped by section (each tagged with its [^n]), and the numbered SOURCES the writer cites
    against. Mirrors the pipeline synthesizer's message shape so the reused system prompt fits."""
    parts: list[str] = []
    if objective.strip():
        parts.append(f"OBJECTIVE — produce THIS:\n{objective.strip()}\n")
    parts.append(f"Question:\n{question}\n")
    outline = "\n".join(f"- {s}" for s in sections)
    parts.append(
        "Write the briefing using EXACTLY these section headings, in order (`## Heading`):\n"
        f"{outline}\n"
    )
    parts.append(
        "Base every factual claim ONLY on the article text below — do NOT use outside knowledge —"
        " and cite it with [^n] against the SOURCES list. Get the STATUS/TENSE right: a scheduled"
        " launch or an announced plan is NOT a completed event. Synthesize each story neutrally"
        " across the sources given. Write the Good Morning greeting and the sign-off from the"
        " material.\n"
    )
    parts.append(_SPOKEN_RULES)
    lines: list[str] = ["Article text by section:"]
    for section, arts in by_section.items():
        if not arts:
            continue
        lines.append(f"\n### {section}")
        for a in arts:
            n = index[id(a)]
            when = a.published or "no date"
            lines.append(f"\n[^{n}] {a.title} — {a.outlet}, {when}\n{a.text}")
    parts.append("\n".join(lines))
    srcs = "\n".join(
        f"[^{index[id(a)]}] {a.title or a.url} — {a.url}"
        for arts in by_section.values()
        for a in arts
    )
    if srcs:
        parts.append("\nSOURCES — cite with these exact numbers:\n" + srcs)
    parts.append(_SPOKEN_REMINDER)
    return "\n".join(parts)


def _normalize_heading(text: str) -> str:
    """A heading matched loosely: `&`→"and", non-alphanumerics dropped, lowercased. So the section
    `Business & the Economy` matches the writer's TTS rendering `Business and the Economy`, and a
    stray colon/emphasis in the heading line doesn't cause a false miss."""
    return re.sub(r"[^a-z0-9]+", "", text.lower().replace("&", "and"))


def _missing_sections(report: str, sections: list[str]) -> list[str]:
    """The content sections whose heading is absent — checked against MARKDOWN HEADING LINES only
    (a section's words appear in prose too, so a whole-body substring test is blind to a dropped
    heading), normalized so `&`≡"and". A section is present if its normalized name is a substring
    of some heading line's normalized text."""
    heads = [_normalize_heading(ln) for ln in report.splitlines() if ln.lstrip().startswith("#")]
    return [s for s in sections if not any(_normalize_heading(s) in h for h in heads)]


def _writer_failure_detail(outcome: _WriteOutcome, articles: int) -> str:
    """The human-readable diagnosis carried on the loud log and the refusal: what the writer spent
    and the concrete remedy. Distinguishes the two failure shapes — a hybrid reasoner running away
    in its `<think>` channel (reasoning ate the budget) versus a plain truncation — because the fix
    differs (route/effort vs. a bigger cap)."""
    stem = (
        f"the writer produced no usable briefing over {articles} gathered article(s) "
        f"(stop={outcome.stop_reason}, output_tokens={outcome.output_tokens}, "
        f"reasoning_chars={outcome.reasoning_chars}, briefing_chars={outcome.text_chars})."
    )
    runaway = outcome.hit_cap and outcome.reasoning_chars > max(outcome.text_chars, 1)
    if runaway:
        return (
            f"{stem} The model spent the entire {_WRITER_MAX_TOKENS}-token budget on its reasoning "
            "channel before writing the briefing — a hybrid reasoner running away in <think>. The "
            "writer rides the `agent.turn` task: route it to a non-thinking / faster model or "
            "lower its reasoning effort in LLM Settings, or raise the writer token budget further."
        )
    if outcome.hit_cap:
        return f"{stem} The writer hit the token ceiling before finishing — raise the budget."
    return f"{stem} The model returned an empty draft (stopped early); check the gateway logs."


def _repair_note(missing: list[str]) -> str:
    """Appended to the writer prompt for the one repair pass when a section heading was dropped.
    Only sections that HAVE articles are ever required, so the note asks for their stories rather
    than an "it's empty" line."""
    names = ", ".join(f'"{s}"' for s in missing)
    return (
        f"\n\nYOUR PREVIOUS DRAFT OMITTED these required sections: {names}. Rewrite the FULL"
        " briefing with EVERY section heading present and in order, and report the stories from"
        " that section's articles above under each one."
    )


def _strip_scope(report: str) -> str:
    """Drop a Scope note. The shared synthesizer system prompt asks every report to close with one,
    but in a briefing read aloud it is spoken provenance about "the sources gathered", the meta
    commentary the owner asked to be rid of. The prompt says so too; this catches a model that
    writes one anyway, as a heading (`## Scope`, `## Scope note`, running to the next heading) or
    as a bold or italic lead-in paragraph (`**Scope:** …`, `*Production note …*`, running to the
    next blank line)."""
    out: list[str] = []
    mode = ""
    for line in report.splitlines():
        if line.lstrip().startswith("#"):
            mode = "heading" if _normalize_heading(line) in ("scope", "scopenote") else ""
        elif mode != "heading" and _SCOPE_PARA.match(line):
            mode = "para"
        elif mode == "para" and not line.strip():
            mode = ""
            continue  # the paragraph's own closing blank goes with it
        if not mode:
            out.append(line)
    return "\n".join(out).rstrip()
