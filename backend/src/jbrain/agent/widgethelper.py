"""A widget's research helper at work (WIDGET_HELPERS_PLAN.md §3.2-3.6, W2b): one sub-agent run in
the widget's own helper chat, then one tool-less fill into the widget's declared shape, then the
snapshot its code reads.

The run is the `research` persona narrowed to the web (`HELPER_TOOLS`), with no pad, files,
control values, transcript, memory or location: its only input is the approved block, framed by
`prompts/widget_research_frame.prompt`. It runs in a child session of the widget's chat (*Stock
card's helper*), never in the chat itself, so the owner can keep talking there; each run is a
run of that child, so it streams live to whoever opens it and its steps and reasoning stay to be
read after.

Helper runs take turns with future tasks: one model run of either kind at a time, only with two
places free under the box's turn cap, and none under jmolt's night hold (`why_not`). A run that
can't start is skipped, and the widget's closing run draws from the last good snapshot, which the
code sees as stale. A failed fill gets one repair call; a second failure keeps the old snapshot.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

import structlog

from jbrain import model_calls
from jbrain.agent import widgetgather, widgetresearch
from jbrain.agent.agents import AgentProfile, agent_for
from jbrain.agent.briefs import FEED_TAG, neutralize_boundary
from jbrain.agent.live_turn import _LiveTurn, counts_toward_agent_cap
from jbrain.agent.loop import AgentResult
from jbrain.agent.run_bus import RunBus, announce
from jbrain.agent.session import read_context
from jbrain.agent.transcript_accumulator import TranscriptAccumulator
from jbrain.agent.widgetresearch import FillError, Page, Research
from jbrain.agent.widgets import Widget, WidgetRepo, widget_domain
from jbrain.db.session import SessionContext
from jbrain.llm import UserMessage
from jbrain.llm.promptfile import load_prompt
from jbrain.tasks.runner import ExecutedTurn

if TYPE_CHECKING:
    from jbrain.agent.runlog import AgentRunLog
    from jbrain.agent.session import AgentSessionRepo
    from jbrain.agent.transcript_store import AgentTranscript
    from jbrain.llm.router import LlmRouter
    from jbrain.settings_store import SqlSettingsStore
    from jbrain.tasks.runner import LoopTurnExecutor

log = structlog.get_logger()

HELPER_AGENT: Final = "research"
HELPER_TOOLS: Final = frozenset({"web_search", "web_fetch", "news", "current_time"})
FILL_TASK: Final = "widget.research_fill"
# Places that must be free under the turn cap before a helper starts, as for a future task.
FREE_PLACES: Final = 2
FINDINGS_CHARS: Final = 12_000
# The runs a helper's chat keeps, each with its steps and thinking, to be read after it ended.
KEEP_RUNS: Final = 14
# The widgets whose helper runs now, in this process: what any card of it says, not only the
# card the Update now answered.
_RESEARCHING: set[str] = set()
# The helper chat a running research is streaming into, by widget: the widget's row learns its
# chat only when the run is kept, so a first run (or one after a re-scope made a new chat) would
# otherwise offer no chat, or the deleted one, to watch live.
_LIVE_CHAT: dict[str, str] = {}


def is_researching(widget_id: str) -> bool:
    return widget_id in _RESEARCHING


def live_chat(widget_id: str) -> str | None:
    """The chat a running research streams into, or None when none runs."""
    return _LIVE_CHAT.get(widget_id)


FILL_MAX_TOKENS: Final = 4_000
# Write-ups are long: up to `widgetresearch.TEXT_BUDGET` characters of them a fill (about 6,000
# tokens), with room for the JSON, the short fields and the note around them.
FILL_TEXT_MAX_TOKENS: Final = 12_000

_FRAME = load_prompt(Path(__file__).parent / "prompts" / "widget_research_frame.prompt")
_FILL = load_prompt(Path(__file__).parent / "widget_research_fill.prompt")


def helper_profile() -> AgentProfile:
    """The research persona narrowed to the web, at the shared step cap, with no extra grants."""
    return replace(
        agent_for(HELPER_AGENT),
        tools=HELPER_TOOLS,
        extra_tools=frozenset(),
        budget_multiplier=1,
        # Pinned, not left to the effort's guardrails: the card told the owner this bound.
        turn_steps=widgetresearch.MAX_STEPS,
        turn_cost_tokens=widgetresearch.MAX_COST_TOKENS,
    )


def frame(widget: Widget, research: Research) -> str:
    queries = "; ".join(research.queries) if research.queries else "none given"
    return _FRAME.render(
        title=widget.shown_title,
        brief=research.brief,
        shape=widgetresearch.shape_words(research),
        rows=research.rows,
        queries=queries,
    )


def fill_tokens(research: Research) -> int:
    has_text = any(f.type == "text" for f in research.fields)
    return FILL_TEXT_MAX_TOKENS if has_text else FILL_MAX_TOKENS


def fill_text(research: Research, findings: str, pages: list[Page], problem: str = "") -> str:
    # A fixed run's findings are the pages' own text, which the box gathered and capped.
    cap = widgetgather.GATHER_CHARS if research.mode == "fixed" else FINDINGS_CHARS
    fenced = neutralize_boundary(findings[:cap])
    listed = neutralize_boundary(widgetresearch.numbered(pages))
    redo = f"\nThe last fill was refused: {problem} Fix it.\n" if problem else ""
    return (
        f"What the widget needs: {research.brief}\n"
        f"Rows: at most {research.rows}. Each row: {widgetresearch.shape_words(research)}.\n"
        f'<{FEED_TAG} kind="findings">\n{fenced}\n</{FEED_TAG}>\n'
        f'<{FEED_TAG} kind="pages">\n{listed}\n</{FEED_TAG}>{redo}'
    )


@dataclass
class ResearchRunner:
    widgets: WidgetRepo
    sessions: AgentSessionRepo
    executor: LoopTurnExecutor
    runlog: AgentRunLog
    transcript: AgentTranscript
    router: LlmRouter
    live_turns: dict[str, object]
    max_concurrent: int = 4
    settings_store: SqlSettingsStore | None = None
    # Whether a future task's turn is running: the two kinds take turns.
    tasks_running: Callable[[], bool] = lambda: False
    runs: RunBus | None = None
    clock: Callable[[], datetime] = lambda: datetime.now(UTC)
    # A fixed helper's gather: the box's own search and fetch, no model.
    searcher: widgetgather.Searcher | None = None
    fetcher: widgetgather.Fetcher | None = None
    _busy: bool = False

    @property
    def running(self) -> bool:
        return self._busy

    def _free_places(self) -> int:
        live = sum(1 for lt in self.live_turns.values() if counts_toward_agent_cap(lt))
        return self.max_concurrent - live

    async def why_not(self, owner_ctx: SessionContext) -> str | None:
        """Why a helper can't start now, in the box's words, or None when it can. The hold is
        read first: nothing awaits after the in-process checks, so a caller that sets `_busy`
        on None knows no future task started in between."""
        store = self.settings_store
        if store is not None:
            with contextlib.suppress(Exception):
                if await store.widget_helpers_paused(owner_ctx):
                    return "helpers are paused"
            with contextlib.suppress(Exception):
                if await store.night_hold_names(owner_ctx):
                    return "the night hold is on"
        if self._busy:
            return "another widget's helper is running"
        if self.tasks_running():
            return "a future task is running"
        if self._free_places() < FREE_PLACES:
            return "the box is busy with chats"
        return None

    async def research(
        self,
        owner_ctx: SessionContext,
        scoped: SessionContext,
        widget: Widget,
        *,
        tz: str | None = None,
    ) -> str:
        """Run the widget's helper once and keep what it found: `done`, `failed`, `none` (no
        block), `refused` (not allowed, or its chat left the general domain), or `deferred`
        (it couldn't start now)."""
        spec = widgetresearch.stored(widget.research)
        if spec is None:
            return "none"
        if not widget.approved:
            # A new widget's block is only asked for until the owner's Allow.
            return "refused"
        if await self.why_not(owner_ctx) is not None:
            return "deferred"
        # Taken before the first await below, so a second caller sees it.
        self._busy = True
        _RESEARCHING.add(widget.id)
        try:
            return await self._research(owner_ctx, scoped, widget, spec, tz)
        finally:
            self._busy = False
            _RESEARCHING.discard(widget.id)
            _LIVE_CHAT.pop(widget.id, None)

    async def _research(
        self,
        owner_ctx: SessionContext,
        scoped: SessionContext,
        widget: Widget,
        spec: Research,
        tz: str | None,
    ) -> str:
        pid = owner_ctx.principal_id
        parent = await self.sessions.get(owner_ctx, widget.session_id)
        domain = widget_domain(parent.domain_scopes) if parent is not None else None
        if parent is None or domain is None or (domain != "general" and spec.mode != "fixed"):
            # Checked again at every run: a chat re-scoped into a firewall since the save gets
            # no searching model inside it, only the owner's own fixed queries.
            return "refused"
        if spec.mode == "fixed" and (self.searcher is None or self.fetcher is None):
            return "refused"
        child, scopes = await self._helper_session(owner_ctx, widget, parent.domain_scopes)
        _LIVE_CHAT[widget.id] = child
        profile = helper_profile()
        run_id = await self.runlog.start(
            owner_ctx, session_id=child, prompt_version=profile.version
        )
        asked = frame(widget, spec)
        live = _LiveTurn(session_id=child)
        live.question = asked
        self.live_turns[run_id] = live
        announce(self.runs, pid, child, run_id, "started")
        acc = TranscriptAccumulator()
        live.acc = acc
        status, stop_reason, steps, cost = "error", "error", 0, 0
        error: str | None = None
        findings, tools, reasoning = "", [], ""
        try:
            with model_calls.about(
                activity=model_calls.JOBS,
                kind="Widget",
                ref=f"widget:{widget.id}",
                purpose=f"Researching for {widget.shown_title}",
                turn=run_id,
            ):
                # Its own task, held on the live turn before anything awaits, so the owner's
                # Stop in the helper's chat cancels it from the first moment it shows as live.
                turn_task = asyncio.ensure_future(
                    self._gather(owner_ctx, child, run_id, asked, spec)
                    if spec.mode == "fixed"
                    else self._turn(owner_ctx, child, run_id, asked, profile, scopes, tz, acc, live)
                )
            live.task = turn_task
            async with asyncio.timeout(widgetresearch.WALL_SECONDS):
                executed = await turn_task
            findings, tools, reasoning = executed.result.text, executed.tools, executed.reasoning
            status, stop_reason = "done", executed.result.stop_reason
            steps, cost = executed.result.steps, executed.result.cost_tokens
        except TimeoutError:
            error, stop_reason = "the helper ran past its time", "timeout"
        except asyncio.CancelledError:
            current = asyncio.current_task()
            if current is not None and current.cancelling() > 0:
                raise
            error, stop_reason = "the owner stopped the helper", "cancelled"
        except Exception as exc:  # noqa: BLE001 — a failed run keeps the old snapshot
            log.warning("widget.research_failed", widget_id=widget.id, error=repr(exc))
            error = "the helper's run failed"
        finally:
            if not tools:
                findings, tools, reasoning = acc.answer_text, acc.tool_steps(), acc.reasoning_text
            # Off the cap first: an await below may be cut by a second cancel.
            live.done = True
            live.finish()
            self.live_turns.pop(run_id, None)
            announce(self.runs, pid, child, run_id, "ended")
            with contextlib.suppress(Exception):
                await self.transcript.record_answer(
                    owner_ctx,
                    session_id=child,
                    run_id=run_id,
                    assistant_text=findings,
                    tools=tools,
                    reasoning=reasoning,
                )
            with contextlib.suppress(Exception):
                await self.runlog.finish(
                    owner_ctx,
                    run_id,
                    status=status,
                    stop_reason=stop_reason,
                    step_count=steps,
                    cost_tokens=cost,
                )
            # After the run is closed: a cut await here costs only a longer window.
            with contextlib.suppress(Exception):
                await self.transcript.keep_last_runs(owner_ctx, child, KEEP_RUNS)
        now = self.clock()
        if error is None:
            pages = widgetresearch.gathered(tools)
            if not pages:
                error = "the helper read no pages"
            else:
                try:
                    filled, thought = await self._fill(
                        widget, spec, findings, pages, local_only=domain != "general"
                    )
                except FillError as exc:
                    error = f"the fill was refused twice: {exc}"
                except Exception as exc:  # noqa: BLE001 — a failed fill keeps the old snapshot
                    log.warning("widget.research_fill_failed", widget_id=widget.id, error=repr(exc))
                    error = "the fill call failed"
                else:
                    snap = widgetresearch.snapshot(filled, now=now, run_id=run_id)
                    # The fill's thinking, kept with its run to be read after it ended: it was
                    # never streamed, so it is never shown as if live.
                    snap["fill_reasoning"] = thought[: widgetresearch.FILL_REASONING_CHARS]
                    await self._keep(
                        owner_ctx, scoped, widget, spec, widgetresearch.fits(snap), child
                    )
                    return "done"
        await self._keep(
            owner_ctx,
            scoped,
            widget,
            spec,
            widgetresearch.failed_snapshot(
                widget.research_snapshot, now=now, run_id=run_id, error=error
            ),
            child,
        )
        return "failed"

    async def _keep(
        self,
        owner_ctx: SessionContext,
        scoped: SessionContext,
        widget: Widget,
        spec: Research,
        snap: dict[str, Any],
        child: str,
    ) -> None:
        """The run's result, kept only while the widget still has the block it ran for: a block
        changed or the widget deleted mid-run gets nothing, and a helper chat made for a widget
        that's gone goes too."""
        kept = await self.widgets.record_research(
            # The row's own dict, not a re-parse of it: the guard must match what the row holds.
            scoped,
            widget.id,
            snap,
            helper_session_id=child,
            block=widget.research,
        )
        if not kept and child != widget.research_session_id:
            # A chat made by this run that no widget now points at would be stranded.
            with contextlib.suppress(Exception):
                await self.sessions.delete(owner_ctx, child)

    async def _fill(
        self,
        widget: Widget,
        spec: Research,
        findings: str,
        pages: list[Page],
        *,
        local_only: bool = False,
    ) -> tuple[widgetresearch.Filled, str]:
        """One tool-less call into the widget's shape, checked by the box; one repair. With the
        call's own reasoning, when its model splits one out. A firewalled widget's fill reads
        its pages on the box's own engine only (`local_only`)."""
        schema = widgetresearch.fill_schema(spec)
        problem = ""
        for attempt in range(2):
            with model_calls.about(
                activity=model_calls.JOBS,
                kind="Widget",
                ref=f"widget:{widget.id}",
                purpose=f"Filling {widget.shown_title}'s research",
            ):
                result = await self.router.complete(
                    FILL_TASK,
                    system=_FILL.render(),
                    user_text=fill_text(spec, findings, pages, problem),
                    json_schema=schema,
                    max_tokens=fill_tokens(spec),
                    local_only=local_only,
                )
            parsed = result.parsed
            if parsed is None and result.text:
                with contextlib.suppress(ValueError):
                    parsed = json.loads(result.text)
            try:
                return widgetresearch.check_fill(spec, parsed, pages), result.reasoning or ""
            except FillError as exc:
                if attempt == 1:
                    raise
                problem = str(exc)
        raise AssertionError("unreachable")

    async def _gather(
        self, owner_ctx: SessionContext, child: str, run_id: str, asked: str, spec: Research
    ) -> ExecutedTurn:
        """A fixed run: the box's own search and fetch, shaped as a turn so the fill and the
        helper's chat read it the same. No model runs here."""
        assert self.searcher is not None and self.fetcher is not None
        with contextlib.suppress(Exception):
            await self.transcript.record_user(
                owner_ctx, session_id=child, run_id=run_id, user_text=asked
            )
        got = await widgetgather.gather(spec, self.searcher, self.fetcher)
        read = f"Read {len(got.tools)} page{'' if len(got.tools) == 1 else 's'}."
        return ExecutedTurn(
            result=AgentResult(
                text=got.findings or read,
                stop_reason="end_turn",
                steps=len(got.tools),
                cost_tokens=0,
            ),
            tools=got.tools,
        )

    async def _turn(
        self,
        owner_ctx: SessionContext,
        child: str,
        run_id: str,
        asked: str,
        profile: AgentProfile,
        scopes: tuple[str, ...],
        tz: str | None,
        acc: TranscriptAccumulator,
        live: _LiveTurn,
    ) -> ExecutedTurn:
        with contextlib.suppress(Exception):
            await self.transcript.record_user(
                owner_ctx, session_id=child, run_id=run_id, user_text=asked
            )
        return await self.executor.run_turn(
            profile=profile,
            read_ctx=read_context(owner_ctx.principal_id, scopes),
            read_scopes=scopes,
            conversation=[UserMessage(text=asked)],
            timezone=tz,
            recorder=self.runlog.bound(owner_ctx, run_id),
            agent_session_id=child,
            acc=acc,
            on_event=lambda ev: live.emit(f"data: {ev.model_dump_json()}\n\n".encode()),
            root_tree=True,
        )

    async def _helper_session(
        self, owner_ctx: SessionContext, widget: Widget, parent_scopes: Sequence[str]
    ) -> tuple[str, tuple[str, ...]]:
        """The widget's helper chat (made on its first run) and the scopes it reads under: its
        widget's chat's own, as they are now."""
        scopes = tuple(parent_scopes)
        if widget.research_session_id is not None:
            found = await self.sessions.get(owner_ctx, widget.research_session_id)
            if found is not None and set(found.domain_scopes) == set(scopes):
                return found.id, scopes
            if found is not None:
                # The widget's chat was re-scoped since: its helper's runs go in a chat stamped
                # as the widget's is now, never one an old domain's chats can search.
                with contextlib.suppress(Exception):
                    await self.sessions.delete(owner_ctx, found.id)
        made = await self.sessions.create(
            owner_ctx,
            domain_scopes=scopes,
            title=f"{widget.shown_title}'s helper"[:120],
            agent=HELPER_AGENT,
            parent_session_id=widget.session_id,
            depth=1,
            no_memory=True,
        )
        return made.id, scopes
