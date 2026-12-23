"""The tool-use review as two workflow actions, run by the worker.

`review_tool_use` reads every conversation stretch from the last eight days that no review
covers yet, oldest first, and stores each verdict as it lands. Its schedule is the owner's to
set on Ops -> Automations (seeded nightly at 01:00 owner-local), as are its on/off switch and
run-now. One job reviews for at most `SLICE`, since the worker runs one job at a time and
reclaims a job whose lock is ten minutes old; it then queues its own continuation, carrying
the night's deadline, until the queue is empty, the deadline passes, or the route leaves the
box. The job that ends the chain writes last week's report if it is still missing.

`write_tool_review_report` (re)writes one week's report from the reviews already stored and
posts it as a chat; run-now on Ops rewrites last week's.

It runs only on a local model: the conversations it reads hold the owner's health, finance
and location data, so a route that resolves off the box skips the run instead of sending a
week of transcripts to a cloud model.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Final
from zoneinfo import ZoneInfo

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain import model_calls, queue
from jbrain.agent.agents import agent_for
from jbrain.agent.chat_shares import sensitivity_reasons
from jbrain.agent.reflexion import SENSITIVE_SCOPES
from jbrain.agent.session import AgentSessionRepo
from jbrain.agent.toolfile import load_tool
from jbrain.agent.transcript_store import AgentTranscript
from jbrain.auth.owner import owner_principal_id
from jbrain.db.session import SessionContext, scoped_session
from jbrain.llm import LlmRouter
from jbrain.settings_store import SqlSettingsStore
from jbrain.toolreview import report as report_mod
from jbrain.toolreview.judge import PROMPT, TASK, Judgment, Stopped, judge
from jbrain.toolreview.render import WINDOW_CHARS, build_turns, clip, turn_blocks
from jbrain.toolreview.render import windows as make_windows
from jbrain.toolreview.repo import REPORT_ORIGIN, Conversation, Report, ReviewRow, ToolReviewRepo
from jbrain.toolreview.rules import Call, Turn, rule_flags
from jbrain.toolreview.scrub import Scrubber
from jbrain.workflow.registry import ActionSpec
from jbrain.workflow.runlog import enqueue_continuation

log = structlog.get_logger()

REVIEW_ACTION: Final = "review_tool_use"
REPORT_ACTION: Final = "write_tool_review_report"
# The triggers migration 0318 seeds for the two actions.
REVIEW_TRIGGER_ID: Final = "00000000-0000-0000-0000-000000120002"
REPORT_TRIGGER_ID: Final = "00000000-0000-0000-0000-000000120004"
# Only the last week and a day is ever reviewed: the first run on a box with months of chats
# would otherwise spend weeks on history no report will cover.
LOOKBACK: Final = timedelta(days=8)
# A chat touched in the last half hour may still be going; it waits for the next run.
QUIET: Final = timedelta(minutes=30)
# How long a run (its whole chain of jobs) may keep reviewing after it starts.
RUN_BUDGET: Final = timedelta(hours=6)
# One job's share: it starts no new stretch after this, and a stretch is cut to at most two of
# the judge's windows, so one job holds the worker (which runs one job at a time, note intake
# included) for minutes, not the night. Only a single turn bigger than that runs longer.
SLICE: Final = timedelta(minutes=4)
STRETCH_WINDOWS: Final = 2
_TOOL_LINE_CHARS: Final = 200
_OFFERED_MAX: Final = 150
_STORED_CHARS: Final = 2_000
# Who the weekly report's chat is filed under: a persona with no mail, no knowledge base and no
# write tools, because the owner replying "fix P1" there makes the model read the report,
# which quotes untrusted text, as its own earlier answer.
REPORT_AGENT: Final = "teacher"
_SRC_ROOT: Final = Path(__file__).resolve().parents[1]
_REPO_PREFIX: Final = "backend/src/jbrain"

REVIEW_SPEC: Final = ActionSpec(
    name=REVIEW_ACTION,
    version=1,
    handler=REVIEW_ACTION,
    domain_optional=True,
    mutating=True,  # stores review rows, and the run that ends the chain posts a report chat
    cost_class="expensive",  # a local model read per conversation stretch
    description="Review the last week's agent conversations for tool-calling mistakes, on the "
    "local model; writes last week's report when it is due.",
    category="maintenance",
)
REPORT_SPEC: Final = ActionSpec(
    name=REPORT_ACTION,
    version=1,
    handler=REPORT_ACTION,
    domain_optional=True,
    mutating=True,
    cost_class="standard",  # one local writer call
    description="Rewrite last week's tool-use report from the stored reviews and post it as a "
    "chat.",
    category="maintenance",
)

ProgressFn = Callable[[str], Awaitable[None]]
Enqueue = Callable[[str, dict[str, Any]], Awaitable[object]]


@dataclass(frozen=True)
class PassResult:
    reviewed: int = 0
    failed: int = 0
    # "done" (nothing left), "slice" (this job's share is spent), "deadline", "box_hold",
    # "disabled" (switched off on Ops) or "not_local".
    stopped: str = "done"


def local_midnight(tz: str, day: date) -> datetime:
    return datetime.combine(day, time(0), tzinfo=ZoneInfo(tz)).astimezone(UTC)


def last_full_week(local_today: date) -> tuple[date, date]:
    """The Monday-to-Sunday week before the one `local_today` falls in."""
    this_monday = local_today - timedelta(days=local_today.weekday())
    return this_monday - timedelta(days=7), this_monday - timedelta(days=1)


def cut_stretch(conv: Conversation, max_windows: int = STRETCH_WINDOWS) -> Conversation:
    """The stretch cut at the last whole turn whose transcript still packs into `max_windows`
    of the judge's windows (always at least one turn, which may itself need more). The turns
    after the cut stay unreviewed, so the queue hands them back as the conversation's next
    stretch, with this one's summary as context."""
    turns = build_turns(conv.turns, first_call=conv.first_call)
    flags = rule_flags(turns)
    # The same packing `render.windows` does, block by block, counting windows as it goes.
    count, size, keep = 0, 0, 0
    for turn in turns:
        for block in turn_blocks([turn], flags):
            length = min(len(block), WINDOW_CHARS)
            if count == 0 or size + length + 1 > WINDOW_CHARS:
                count, size = count + 1, 0
            size += length + 1
        if keep and count > max_windows:
            break
        keep += 1
    if keep == len(turns):
        return conv
    through = turns[keep - 1].seq
    kept = [t for t in conv.turns if t.seq <= through]
    stamps = [t.created_at for t in kept if t.created_at is not None]
    return replace(
        conv,
        through_seq=through,
        turns=kept,
        activity_at=max(stamps) if stamps else conv.activity_at,
    )


def is_sensitive(conv: Conversation) -> bool:
    """Whether the conversation ever touched firewalled data: its scopes, any step's
    domain-tagged source or tool in ANY of its turns (not only this stretch's) or its spawn
    family's (sub-agents hand back firewalled data as untagged prose), an earlier
    review's finding, or (for a note's conversation) the note's own domain."""
    if conv.prior_sensitive or conv.note_domain in SENSITIVE_SCOPES:
        return True
    steps = [*conv.earlier_tools, *(t.tools for t in conv.turns)]
    return bool(sensitivity_reasons([*conv.domain_scopes, *conv.linked_scopes], steps))


@dataclass(frozen=True)
class ToolDoc:
    """What the review knows of one tool: its model-facing description's first line and the
    repo paths of its sidecar and handler, so a pattern can point at code."""

    description: str
    paths: tuple[str, ...]


# A tool's handler is bound in a name-to-callable dict (`"add_list_item": add_list_item_tool`);
# a value that is another string literal is a label table, not a binding.
_BINDING: Final = re.compile(r'"([a-z][a-z0-9_]*)":[ \t]*(?!await\b)[A-Za-z_][\w.]*[ \t]*[,(]')


def load_tool_docs(root: Path = _SRC_ROOT) -> dict[str, ToolDoc]:
    """Every `.tool` sidecar under `root`, read from disk. The worker that runs the review
    has no chat tool registry (that lives in the web process with every handler's
    dependencies), and a description and a path are all the review needs."""
    bindings: dict[str, str] = {}
    # The agent package only: elsewhere the same names key decoys (the crisis drill) and
    # lookup tables, and a wrong pointer is worse than none.
    for module in sorted((root / "agent").glob("*.py")):
        try:
            source = module.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for name in _BINDING.findall(source):
            bindings.setdefault(name, f"{_REPO_PREFIX}/{module.relative_to(root).as_posix()}")
    docs: dict[str, ToolDoc] = {}
    for sidecar in sorted(root.rglob("*.tool")):
        try:
            toolfile = load_tool(sidecar)
        except Exception:  # noqa: BLE001 — one bad sidecar costs its description, not the review
            continue
        name = toolfile.spec.name
        paths = [f"{_REPO_PREFIX}/{sidecar.relative_to(root).as_posix()}"]
        if (handler := bindings.get(name)) is not None:
            paths.append(handler)
        docs[name] = ToolDoc(_first_line(toolfile.description), tuple(paths))
    return docs


def tool_sources(docs: Mapping[str, ToolDoc]) -> dict[str, list[str]]:
    return {name: list(doc.paths) for name, doc in docs.items()}


def _first_line(text: str) -> str:
    line = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
    return clip(line, _TOOL_LINE_CHARS)


def conversation_context(
    conv: Conversation, turns: Sequence[Turn], docs: Mapping[str, ToolDoc]
) -> str:
    """What the reviewer needs to know beyond the transcript: who the agent was, the tools
    it used as they were described to it, and what else it could have reached for."""
    profile = agent_for(conv.agent)
    lines = [f"Persona: {conv.agent}" + (" (a sub-agent)" if conv.parent_session_id else "")]
    if conv.title:
        lines.append(f"Title: {clip(conv.title, 120)}")
    used = sorted({c.name for t in turns for c in t.calls})
    if used:
        lines.append("Tools it used, as described to it:")
        for name in used:
            description = doc.description if (doc := docs.get(name)) is not None else ""
            lines.append(f"- {name}: {description or '(no longer registered)'}")
    if profile.tools is None:
        lines.append("It was offered every knowledge tool in its scope.")
    else:
        others = sorted(profile.tools - set(used))[:_OFFERED_MAX]
        if others:
            lines.append("Other tools it was offered: " + ", ".join(others))
    if conv.prior_summary:
        lines.append(f"Earlier in this conversation (already reviewed): {conv.prior_summary}")
    return "\n".join(lines)


def finding_dicts(
    judgment: Judgment, calls: Mapping[int, Call], sensitive: bool
) -> list[dict[str, Any]]:
    """Findings as stored. A firewalled conversation keeps only the category, tool and
    position: the model's sentences and the call's arguments would quote its data."""
    out: list[dict[str, Any]] = []
    for finding in judgment.findings:
        row = finding.as_dict()
        if sensitive:
            row["what_happened"] = row["should_have"] = ""
        elif (call := calls.get(finding.call)) is not None:
            # Kept longer than the report shows: the report masks first and clips after, so a
            # clip never cuts an address or a number into a fragment the masks miss.
            row["args"] = clip(
                json.dumps(call.args, ensure_ascii=False, default=str), _STORED_CHARS
            )
            row["result"] = clip(call.summary, _STORED_CHARS)
        out.append(row)
    return out


@dataclass
class ToolReviewRunner:
    maker: async_sessionmaker[AsyncSession]
    router: LlmRouter
    repo: ToolReviewRepo
    settings_store: SqlSettingsStore
    sessions: AgentSessionRepo
    transcript: AgentTranscript
    docs: Mapping[str, ToolDoc] = field(default_factory=dict)

    async def owner_ctx(self) -> SessionContext | None:
        pid = await owner_principal_id(self.maker)
        if pid is None:
            return None
        return SessionContext(principal_id=str(pid), principal_kind="owner")

    async def local_model(self) -> str | None:
        """The served local model the review runs on, or None when its route leaves the box."""
        provider, model = await self.router.effective_spec(TASK)
        return model if provider == "local" else None

    async def _held(self, ctx: SessionContext) -> bool:
        # A render or a jmolt night holding the box: the worker claims no new job then, and a
        # job in hand steps aside at its next check rather than contend for the model.
        return bool(await self.settings_store.box_hold_names(ctx))

    async def review_one(
        self,
        ctx: SessionContext,
        conv: Conversation,
        model: str,
        should_stop: Callable[[], Awaitable[bool]] | None = None,
    ) -> ReviewRow:
        """Rule pass, then the model's read, for one conversation stretch. A failed read is
        stored as an `error` row, so the stretch is retried another night; a read `should_stop`
        cut short raises `Stopped` and stores nothing."""
        # Judged over every turn loaded, before a cut: the turns left for the next stretch are
        # this conversation's too.
        sensitive = is_sensitive(conv)
        conv = cut_stretch(conv)
        turns = build_turns(conv.turns, first_call=conv.first_call)
        flags = rule_flags(turns)
        calls = {c.n: c for t in turns for c in t.calls}
        verdict, summary, error = "clean", "", ""
        findings: list[dict[str, Any]] = []
        dismissed: list[int] = []
        try:
            with model_calls.about(
                activity=model_calls.JOBS,
                kind="Tool-use review",
                # Quoted: a reviewed chat's title read bare as where the call came from, and
                # a Coder chat's ("Coder: <repo>") passed for a Coder call (owner, 2026-12-16).
                subject=_quoted(conv.agent if sensitive else (conv.title or conv.agent)),
                ref=f"session:{conv.session_id}",
                purpose="Reviewing the tool calls in this chat",
            ):
                judgment = await judge(
                    self.router,
                    context=conversation_context(conv, turns, self.docs),
                    windows=make_windows(turn_blocks(turns, flags)),
                    call_tools={n: c.name for n, c in calls.items()},
                    should_stop=should_stop,
                )
            verdict, summary = judgment.verdict, judgment.summary
            findings = finding_dicts(judgment, calls, sensitive)
            dismissed = sorted(judgment.dismissed)
            if sensitive:
                summary = ""
        except (asyncio.CancelledError, Stopped):
            raise
        except Exception as exc:  # noqa: BLE001 — one unreadable conversation never ends the night
            log.warning("tool_review.conversation_failed", session=conv.session_id, error=repr(exc))
            verdict, error = "error", repr(exc)[:500]
        row = ReviewRow(
            session_id=conv.session_id,
            agent=conv.agent,
            title="" if sensitive else conv.title,
            parent_session_id=conv.parent_session_id,
            from_seq=conv.from_seq,
            through_seq=conv.through_seq,
            activity_at=conv.activity_at,
            turns=len(turns),
            calls=len(calls),
            failed_calls=sum(1 for c in calls.values() if not c.ok),
            # A failed call's flag quotes its error text, which can quote the data it read; a
            # guardrail stop's detail is only the stop reason, so it stays.
            flags=[
                {**f.as_dict(), "detail": ""}
                if sensitive and f.code != "turn_limit"
                else f.as_dict()
                for f in flags
            ],
            findings=findings,
            dismissed=dismissed,
            verdict=verdict,
            summary=summary,
            sensitive=sensitive,
            model=model,
            prompt_version=PROMPT.version,
            error=error,
            attempts=conv.attempts + 1,
        )
        await self.repo.save(ctx, row)
        return row

    async def review_pass(
        self,
        ctx: SessionContext,
        *,
        before: datetime,
        deadline: datetime | None = None,
        slice_end: datetime | None = None,
        enabled: Callable[[], Awaitable[bool]] | None = None,
    ) -> PassResult:
        """Review pending stretches written before `before`, oldest first, until none is
        left, `slice_end` passes (checked between stretches only, so a stretch in hand is
        finished), `deadline` passes, the box is held, or the route leaves the box (each
        checked between windows too, and a read they cut short stores nothing)."""
        model = await self.local_model()
        if model is None:
            return PassResult(stopped="not_local")
        reviewed = failed = 0
        stop_reason = ""

        async def should_stop() -> bool:
            nonlocal stop_reason
            if deadline is not None and datetime.now(UTC) >= deadline:
                stop_reason = "deadline"
            elif await self._held(ctx):
                stop_reason = "box_hold"
            elif enabled is not None and not await enabled():
                stop_reason = "disabled"
            elif await self.local_model() is None:
                # The route left the box: every remaining read would fail and spend an attempt
                # on an operator setting rather than on an unreadable conversation.
                stop_reason = "not_local"
            return bool(stop_reason)

        for pending in await self.repo.pending(ctx, before=before, since=before - LOOKBACK):
            if slice_end is not None and datetime.now(UTC) >= slice_end:
                return PassResult(reviewed, failed, "slice")
            if await should_stop():
                return PassResult(reviewed, failed, stop_reason)
            conv = await self.repo.load(ctx, pending)
            if conv is None:
                continue
            try:
                row = await self.review_one(ctx, conv, model, should_stop)
            except Stopped:
                return PassResult(reviewed, failed, stop_reason or "stopped")
            reviewed += row.verdict != "error"
            failed += row.verdict == "error"
        return PassResult(reviewed, failed)

    async def run_review(
        self,
        payload: Mapping[str, Any],
        *,
        enqueue: Enqueue,
        progress: ProgressFn | None = None,
        now: datetime | None = None,
        enabled: Callable[[], Awaitable[bool]] | None = None,
    ) -> PassResult:
        """One job of a run: a slice of review, then either the run's next job or, at the
        chain's end, last week's report if it is still missing."""
        now = now or datetime.now(UTC)
        ctx = await self.owner_ctx()
        if ctx is None:
            return PassResult(stopped="no_owner")
        deadline = _deadline(payload, now)
        result = await self.review_pass(
            ctx, before=now - QUIET, deadline=deadline, slice_end=now + SLICE, enabled=enabled
        )
        if progress is not None:
            await progress(f"{result.reviewed} reviewed, {result.failed} failed ({result.stopped})")
        if result.stopped in ("slice", "box_hold"):
            # A held box claims no job, so the continuation waits in the queue until the hold
            # lifts and then finds the deadline it carries.
            await enqueue(REVIEW_ACTION, {"until": deadline.isoformat()})
            return result
        if result.stopped == "disabled":
            return result
        if result.stopped == "not_local":
            log.info("tool_review.skipped", reason=f"{TASK} does not resolve to a local model")
        tz = await self.settings_store.owner_timezone(ctx) or "UTC"
        local_today = now.astimezone(ZoneInfo(tz)).date()
        await self.build_report(ctx, last_full_week(local_today)[0], tz, skip_empty=True)
        return result

    async def run_report(self, payload: Mapping[str, Any], *, now: datetime | None = None) -> None:
        """Rewrite one week's report: the Monday in `week` (any day of it is snapped back), or
        last week's; delivered as a chat unless `deliver` is false."""
        ctx = await self.owner_ctx()
        if ctx is None:
            return
        tz = await self.settings_store.owner_timezone(ctx) or "UTC"
        local_today = (now or datetime.now(UTC)).astimezone(ZoneInfo(tz)).date()
        week = _date(payload.get("week")) or last_full_week(local_today)[0]
        week -= timedelta(days=week.weekday())
        await self.build_report(ctx, week, tz, deliver=payload.get("deliver") is not False)

    async def build_report(
        self,
        ctx: SessionContext,
        week_start: date,
        tz: str,
        *,
        deliver: bool = True,
        skip_empty: bool = False,
    ) -> Report | None:
        """Write the report for the week starting `week_start` (owner-local Monday), store it,
        and, when `deliver`, post it as a new chat (the web process announces it). None when
        `skip_empty` and the week has no reviews (a box that only just started reviewing) or
        already has its report."""
        if skip_empty and await self.repo.report(ctx, week_start) is not None:
            return None
        return await self._build_report(ctx, week_start, tz, deliver=deliver, skip_empty=skip_empty)

    async def _build_report(
        self, ctx: SessionContext, week_start: date, tz: str, *, deliver: bool, skip_empty: bool
    ) -> Report | None:
        week_end = week_start + timedelta(days=6)
        start = local_midnight(tz, week_start)
        end = local_midnight(tz, week_end + timedelta(days=1))
        rows = await self.repo.reviews_between(ctx, start, end)
        if skip_empty and not rows:
            return None
        last_rows = await self.repo.reviews_between(ctx, start - timedelta(days=7), start)
        ranked = report_mod.patterns(rows)
        this = report_mod.week_stats(rows)
        last = report_mod.week_stats(last_rows) if last_rows else None
        scrub = Scrubber(await self.repo.person_names(ctx))
        prose: dict[str, Any] | None = None
        model = await self.local_model()
        if ranked and model is not None:
            try:
                with model_calls.about(
                    activity=model_calls.JOBS,
                    kind="Tool-use review",
                    subject=f"week of {week_start:%b %-d}",
                    ref=f"tool-review:{week_start.isoformat()}",
                    purpose="Writing the weekly tool-use report",
                ):
                    prose = await report_mod.router_writer(self.router)(
                        report_mod.writer_input(this, last, ranked, scrub)
                    )
            except Exception as exc:  # noqa: BLE001 — the numbers ship without the prose
                log.warning("tool_review.writer_failed", error=repr(exc))
        body = report_mod.render(
            week_start=week_start,
            week_end=week_end,
            rows=rows,
            last_rows=last_rows,
            ranked=ranked,
            prose=prose,
            sources=tool_sources(self.docs),
            model=model or "",
            scrub=scrub,
        )
        report = Report(
            week_start=week_start,
            week_end=week_end,
            body_md=body,
            stats={**this.as_dict(), "patterns": len(ranked)},
            session_id=None,
            created_at=datetime.now(UTC),
        )
        # Stored before it is delivered: a delivery that worked followed by a save that failed
        # would post the same week again on every tick.
        await self.repo.save_report(ctx, report)
        if deliver:
            report = replace(
                report, session_id=await self._deliver(ctx, week_start, week_end, body)
            )
            await self.repo.save_report(ctx, report)
        return report

    async def _deliver(
        self,
        ctx: SessionContext,
        week_start: date,
        week_end: date,
        body: str,
    ) -> str:
        title = f"Tool-use review: {week_start:%b %-d} – {week_end:%b %-d}"
        session = await self.sessions.create(
            ctx, domain_scopes=[], title=title, agent=REPORT_AGENT, origin=REPORT_ORIGIN
        )
        await self.transcript.record_exchange(
            ctx,
            session_id=session.id,
            run_id=None,
            user_text=f"Weekly tool-use review, {week_start:%b %-d} – {week_end:%b %-d}.",
            assistant_text=body,
            tools=[],
        )
        return session.id


def _deadline(payload: Mapping[str, Any], now: datetime) -> datetime:
    """The run's deadline: carried by a continuation, else `RUN_BUDGET` from now. A stored
    deadline further out than a fresh run's could be is not trusted."""
    raw = payload.get("until")
    if isinstance(raw, str):
        try:
            until = datetime.fromisoformat(raw)
        except ValueError:
            until = None
        if until is not None and until.tzinfo is not None:
            return min(until, now + RUN_BUDGET)
    return now + RUN_BUDGET


def _date(raw: Any) -> date | None:
    if isinstance(raw, str):
        try:
            return date.fromisoformat(raw)
        except ValueError:
            return None
    return None


def review_handler(runner: ToolReviewRunner) -> Callable[..., Awaitable[object]]:
    """The worker's `review_tool_use` handler."""

    async def enqueue(kind: str, payload: dict[str, Any]) -> object:
        return await enqueue_continuation(runner.maker, queue.SYSTEM_CTX, kind, payload)

    async def enabled() -> bool:
        # The Automations card's switch: off stops a run already in flight at its next
        # check, as well as the nightly fire.
        async with scoped_session(runner.maker, queue.SYSTEM_CTX) as session:
            on = (
                await session.execute(
                    text("SELECT enabled FROM app.triggers WHERE id = :id"),
                    {"id": REVIEW_TRIGGER_ID},
                )
            ).scalar_one_or_none()
        return on is not False

    async def handle(payload: dict[str, Any], *, progress: ProgressFn) -> None:
        await runner.run_review(payload, enqueue=enqueue, progress=progress, enabled=enabled)

    return handle


def report_handler(runner: ToolReviewRunner) -> Callable[..., Awaitable[object]]:
    """The worker's `write_tool_review_report` handler."""

    async def handle(payload: dict[str, Any]) -> None:
        await runner.run_report(payload)

    return handle


def tool_review_handlers(runner: ToolReviewRunner) -> dict[str, Callable[..., Awaitable[object]]]:
    return {REVIEW_ACTION: review_handler(runner), REPORT_ACTION: report_handler(runner)}


def _quoted(name: str) -> str:
    """A chat's name as a quotation, cut inside the quotes so the row's own 200-character cap
    never eats the closing one; nothing for no name, so the outer scope's subject stands."""
    if not name:
        return ""
    return f"“{name if len(name) <= 190 else name[:189] + '…'}”"
