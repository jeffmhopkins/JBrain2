"""The nightly review pass and the weekly report, on their own loop in the web process.

Each night between `NIGHT_START_HOUR` and `NIGHT_END_HOUR` owner-local, the pass reads every
conversation with turns from before today that no review covers yet, oldest first, one at a
time, and stores each verdict as it lands, so a restart or the morning cutoff loses at most
the conversation in hand. It steps aside while jmolt holds the box for its night and starts
nothing new once it does. On Monday, once the week's conversations are all read (or the
night is over), it writes the week's report into a new chat and notifies the owner.

It runs only on a local model: the conversations it reads hold the owner's health, finance
and location data, so a route that resolves off the box skips the night instead of sending
a week of transcripts to a cloud model.
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import json
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Final
from zoneinfo import ZoneInfo

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain import model_calls
from jbrain.agent.agents import agent_for
from jbrain.agent.chat_shares import sensitivity_reasons
from jbrain.agent.reflexion import SENSITIVE_SCOPES
from jbrain.agent.session import AgentSessionRepo
from jbrain.agent.toolregistry import ToolRegistry
from jbrain.agent.transcript_store import AgentTranscript
from jbrain.auth.owner import owner_principal_id
from jbrain.db.session import SessionContext
from jbrain.llm import LlmRouter
from jbrain.notify import Notification, NotifyBus, notify_owner
from jbrain.settings_store import SqlSettingsStore
from jbrain.toolreview import report as report_mod
from jbrain.toolreview.judge import PROMPT, TASK, Judgment, Stopped, judge
from jbrain.toolreview.render import build_turns, clip, turn_blocks
from jbrain.toolreview.render import windows as make_windows
from jbrain.toolreview.repo import REPORT_ORIGIN, Conversation, Report, ReviewRow, ToolReviewRepo
from jbrain.toolreview.rules import Call, Turn, rule_flags
from jbrain.toolreview.scrub import Scrubber

log = structlog.get_logger()

ENABLED_KEY: Final = "tool_review_enabled"
NIGHT_START_HOUR: Final = 1
NIGHT_END_HOUR: Final = 7
TICK_SECONDS: Final = 300.0
# Only the last week and a day is ever reviewed: the first night on a box with months of
# chats would otherwise spend weeks on history no report will cover.
LOOKBACK: Final = timedelta(days=8)
_TOOL_LINE_CHARS: Final = 200
_OFFERED_MAX: Final = 150
_STORED_CHARS: Final = 2_000
# Who the weekly report's chat is filed under: a persona with no mail, no knowledge base and no
# write tools, because the owner replying "fix P1" there makes the model read the report,
# which quotes untrusted text, as its own earlier answer.
REPORT_AGENT: Final = "teacher"
_SRC_ROOT: Final = Path(__file__).resolve().parents[1]
_REPO_PREFIX: Final = "backend/src/jbrain"


@dataclass
class Status:
    """What the last pass did, for the debug status read. In memory: a restart forgets it,
    and the stored reviews are the durable record."""

    running: bool = False
    last_started: str = ""
    last_finished: str = ""
    last_outcome: str = ""
    reviewed: int = 0
    failed: int = 0
    last_error: str = ""
    last_report_week: str = ""
    skipped_reason: str = ""

    def as_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


@dataclass(frozen=True)
class PassResult:
    reviewed: int = 0
    failed: int = 0
    stopped: str = "done"


def local_midnight(tz: str, day: date) -> datetime:
    return datetime.combine(day, time(0), tzinfo=ZoneInfo(tz)).astimezone(UTC)


def last_full_week(local_today: date) -> tuple[date, date]:
    """The Monday-to-Sunday week before the one `local_today` falls in."""
    this_monday = local_today - timedelta(days=local_today.weekday())
    return this_monday - timedelta(days=7), this_monday - timedelta(days=1)


def is_sensitive(conv: Conversation) -> bool:
    """Whether the conversation ever touched firewalled data: its scopes, any step's
    domain-tagged source or tool in ANY of its turns (not only this stretch's) or its spawn
    family's (sub-agents hand back firewalled data as untagged prose), an earlier
    review's finding, or (for a note's conversation) the note's own domain."""
    if conv.prior_sensitive or conv.note_domain in SENSITIVE_SCOPES:
        return True
    steps = [*conv.earlier_tools, *(t.tools for t in conv.turns)]
    return bool(sensitivity_reasons([*conv.domain_scopes, *conv.linked_scopes], steps))


def tool_sources(registry: ToolRegistry | None) -> dict[str, list[str]]:
    """Each tool's sidecar and handler module as repo paths, so a pattern can point at code."""
    if registry is None:
        return {}
    sidecars = {p.stem: p for p in _SRC_ROOT.rglob("*.tool")}
    out: dict[str, list[str]] = {}
    for name in registry.names():
        paths: list[str] = []
        if (sidecar := sidecars.get(name)) is not None:
            paths.append(f"{_REPO_PREFIX}/{sidecar.relative_to(_SRC_ROOT).as_posix()}")
        handler = registry.get(name).handler
        module = inspect.getmodule(handler) or inspect.getmodule(type(handler))
        if module is not None and module.__name__.startswith("jbrain."):
            rel = module.__name__.removeprefix("jbrain.").replace(".", "/")
            paths.append(f"{_REPO_PREFIX}/{rel}.py")
        out[name] = paths
    return out


def _first_line(text: str) -> str:
    line = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
    return clip(line, _TOOL_LINE_CHARS)


def conversation_context(
    conv: Conversation, turns: Sequence[Turn], registry: ToolRegistry | None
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
            description = ""
            if registry is not None and name in registry:
                description = _first_line(registry.get(name).toolfile.description)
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
    registry: ToolRegistry | None = None
    notify: NotifyBus | None = None
    status: Status = field(default_factory=Status)
    _task: asyncio.Task[Any] | None = None
    # One report written at a time: the night's own report, a run-now's and a debug rewrite
    # would otherwise each deliver a chat for the same week.
    _report_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    # Weeks found with nothing to report, so the daytime tick stops asking every five minutes.
    _empty_weeks: set[date] = field(default_factory=set)

    def busy(self) -> bool:
        return self._task is not None and not self._task.done()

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
        return bool(await self.settings_store.night_hold_names(ctx))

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
        turns = build_turns(conv.turns, first_call=conv.first_call)
        flags = rule_flags(turns)
        calls = {c.n: c for t in turns for c in t.calls}
        sensitive = is_sensitive(conv)
        verdict, summary, error = "clean", "", ""
        findings: list[dict[str, Any]] = []
        dismissed: list[int] = []
        try:
            with model_calls.about(
                activity=model_calls.JOBS,
                kind="Tool-use review",
                subject=conv.agent if sensitive else (conv.title or conv.agent),
                ref=f"session:{conv.session_id}",
                purpose="Reviewing a conversation's tool calls",
            ):
                judgment = await judge(
                    self.router,
                    context=conversation_context(conv, turns, self.registry),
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
        self, ctx: SessionContext, *, before: datetime, deadline: datetime | None = None
    ) -> PassResult:
        """Review every pending stretch written before `before`, oldest first, until done,
        past `deadline`, or jmolt takes the box."""
        model = await self.local_model()
        if model is None:
            self.status.skipped_reason = f"{TASK} does not resolve to a local model"
            return PassResult(stopped="not_local")
        reviewed = failed = 0
        stop_reason = ""

        async def should_stop() -> bool:
            nonlocal stop_reason
            if deadline is not None and datetime.now(UTC) >= deadline:
                stop_reason = "deadline"
            elif await self._held(ctx):
                stop_reason = "night_hold"
            elif await self.settings_store.get(ctx, ENABLED_KEY, True) is not True:
                stop_reason = "disabled"
            elif await self.local_model() is None:
                # The route left the box: every remaining read would fail and spend an attempt
                # on an operator setting rather than on an unreadable conversation.
                stop_reason = "not_local"
            return bool(stop_reason)

        for pending in await self.repo.pending(ctx, before=before, since=before - LOOKBACK):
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
            # A week found empty may have just gained its first reviews (a run-now after a
            # skipped night), so its report is due again.
            self._empty_weeks.clear()
            self.status.reviewed, self.status.failed = reviewed, failed
        return PassResult(reviewed, failed)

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
        and, when `deliver`, post it as a new chat and notify the owner. None when `skip_empty`
        and the week has no reviews (a box that only just started reviewing), or when
        `skip_empty` and another writer got to the week first."""
        async with self._report_lock:
            if skip_empty and await self.repo.report(ctx, week_start) is not None:
                return None
            return await self._build_report(
                ctx, week_start, tz, deliver=deliver, skip_empty=skip_empty
            )

    async def _build_report(
        self, ctx: SessionContext, week_start: date, tz: str, *, deliver: bool, skip_empty: bool
    ) -> Report | None:
        week_end = week_start + timedelta(days=6)
        start = local_midnight(tz, week_start)
        end = local_midnight(tz, week_end + timedelta(days=1))
        rows = await self.repo.reviews_between(ctx, start, end)
        if skip_empty and not rows:
            self._empty_weeks.add(week_start)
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
            sources=tool_sources(self.registry),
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
                report, session_id=await self._deliver(ctx, week_start, week_end, body, this)
            )
            await self.repo.save_report(ctx, report)
        self.status.last_report_week = week_start.isoformat()
        return report

    async def _deliver(
        self,
        ctx: SessionContext,
        week_start: date,
        week_end: date,
        body: str,
        stats: report_mod.WeekStats,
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
        notify_owner(
            self.notify,
            Notification(
                kind="task_run",
                title="Tool-use review ready",
                body=f"{stats.findings} mistakes in {stats.calls} tool calls across "
                f"{stats.conversations} conversations.",
                ref=session.id,
            ),
        )
        return session.id

    async def _night(
        self, ctx: SessionContext, tz: str, local_today: date, remaining: timedelta
    ) -> None:
        """Tonight's pass, given how long is left until the night's end."""
        self.status.running = True
        self.status.last_started = datetime.now(UTC).isoformat()
        self.status.reviewed = self.status.failed = 0
        self.status.skipped_reason = ""
        try:
            deadline = datetime.now(UTC) + remaining
            result = await self.review_pass(
                ctx, before=local_midnight(tz, local_today), deadline=deadline
            )
            self.status.last_outcome = result.stopped
            await self._maybe_report(ctx, tz, local_today)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 — a failed night is logged and retried
            log.warning("tool_review.night_failed", error=repr(exc))
            self.status.last_error = repr(exc)[:500]
        finally:
            self.status.running = False
            self.status.last_finished = datetime.now(UTC).isoformat()

    async def _maybe_report(
        self, ctx: SessionContext, tz: str, local_today: date, now: datetime | None = None
    ) -> None:
        """Write last week's report once its conversations are all read, or once the night
        that should have read them is over."""
        week_start, week_end = last_full_week(local_today)
        if week_start in self._empty_weeks or await self.repo.report(ctx, week_start) is not None:
            return
        cutoff = local_midnight(tz, week_end + timedelta(days=1))
        local_now = (now or datetime.now(UTC)).astimezone(ZoneInfo(tz))
        caught_up = await self.repo.pending_count(ctx, before=cutoff, since=cutoff - LOOKBACK) == 0
        if caught_up or local_now.hour >= NIGHT_END_HOUR or local_now.date() > local_today:
            await self.build_report(ctx, week_start, tz, skip_empty=True)

    async def tick(self, now: datetime | None = None) -> bool:
        """Start tonight's pass if it is time. True when a pass was launched."""
        if self.busy():
            return False
        ctx = await self.owner_ctx()
        if ctx is None or await self.settings_store.get(ctx, ENABLED_KEY, True) is not True:
            return False
        tz = await self.settings_store.owner_timezone(ctx) or "UTC"
        now = now or datetime.now(UTC)
        local = now.astimezone(ZoneInfo(tz))
        if not NIGHT_START_HOUR <= local.hour < NIGHT_END_HOUR:
            if local.hour >= NIGHT_END_HOUR:
                # A night that never ran (box off, disabled, jmolt all night) still owes Monday
                # its report: written from whatever was read.
                await self._maybe_report(ctx, tz, local.date(), now)
            return False
        if await self._held(ctx):
            return False
        before = local_midnight(tz, local.date())
        if await self.repo.pending_count(ctx, before=before, since=before - LOOKBACK) == 0:
            await self._maybe_report(ctx, tz, local.date(), now)
            return False
        # In UTC: two datetimes sharing one zone subtract as wall clocks, an hour off on the
        # nights the clocks change.
        end = datetime.combine(local.date(), time(NIGHT_END_HOUR), tzinfo=ZoneInfo(tz))
        self.launch(self._night(ctx, tz, local.date(), end.astimezone(UTC) - now))
        return True

    def launch(self, work: Any) -> bool:
        """Run `work` (a coroutine) as the single in-flight pass; False if one is running."""
        if self.busy():
            work.close()
            return False
        self._task = asyncio.create_task(work)
        return True

    async def run_now(self) -> bool:
        """The debug "run now": today's pass over everything before now, ignoring the window
        and the deadline, then last week's report if it is due."""
        ctx = await self.owner_ctx()
        if ctx is None:
            return False
        tz = await self.settings_store.owner_timezone(ctx) or "UTC"
        local_today = datetime.now(UTC).astimezone(ZoneInfo(tz)).date()

        async def _work() -> None:
            self.status.running = True
            self.status.last_started = datetime.now(UTC).isoformat()
            self.status.skipped_reason = ""
            try:
                result = await self.review_pass(ctx, before=datetime.now(UTC))
                self.status.last_outcome = result.stopped
                await self._maybe_report(ctx, tz, local_today)
            except Exception as exc:  # noqa: BLE001 — surfaced on the status read
                log.warning("tool_review.run_now_failed", error=repr(exc))
                self.status.last_error = repr(exc)[:500]
            finally:
                self.status.running = False
                self.status.last_finished = datetime.now(UTC).isoformat()

        return self.launch(_work())

    async def report_now(self, week_start: date, *, deliver: bool) -> bool:
        """The debug "write this week's report now", run in the background like a pass, with
        its outcome on the status. False when a pass is running."""
        ctx = await self.owner_ctx()
        if ctx is None:
            return False
        tz = await self.settings_store.owner_timezone(ctx) or "UTC"

        async def _work() -> None:
            self.status.running = True
            self.status.last_started = datetime.now(UTC).isoformat()
            try:
                await self.build_report(ctx, week_start, tz, deliver=deliver)
                self.status.last_outcome = "report"
            except Exception as exc:  # noqa: BLE001 — surfaced on the status read
                log.warning("tool_review.report_now_failed", error=repr(exc))
                self.status.last_error = repr(exc)[:500]
            finally:
                self.status.running = False
                self.status.last_finished = datetime.now(UTC).isoformat()

        return self.launch(_work())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._task


async def run_tool_review_loop(runner: ToolReviewRunner, interval: float = TICK_SECONDS) -> None:
    """Drive `tick` forever; a tick blip is logged and swallowed."""
    try:
        while True:
            try:
                await runner.tick()
            except Exception as exc:  # noqa: BLE001 — the tick must not kill the loop
                log.warning("tool_review.tick_error", error=repr(exc))
            await asyncio.sleep(interval)
    finally:
        await runner.stop()
