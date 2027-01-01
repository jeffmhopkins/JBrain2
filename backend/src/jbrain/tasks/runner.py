"""Executing a task: spawn an agent session under the task's persona/scope, run one
agent turn headless, and record the run + the session it produced.

This mirrors the /chat turn (api/agent.py) without the SSE plumbing: it reuses the
same building blocks — `AgentSessionRepo`, `AgentRunLog`, `AgentTranscript`, the
`agent_for` profile, and the `AgentLoop`. The actual turn is run behind a small
`TurnExecutor` protocol so the runner is unit-testable with a fake; `LoopTurnExecutor`
is the real one that drives `AgentLoop.run`. Each step is fail-closed: a turn that
raises is recorded as an `error` run, never propagated to the scheduler tick.
"""

import asyncio
import contextlib
import re
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

import structlog

from jbrain import model_calls
from jbrain.agent.agents import AgentProfile, agent_for
from jbrain.agent.camera_alerts import MAX_LINE_CHARS, without_links
from jbrain.agent.chat_message_pass import AskBackPass
from jbrain.agent.chat_search_pass import ChatSearchPass
from jbrain.agent.clock import now_block
from jbrain.agent.compaction import InTurnCompaction
from jbrain.agent.contracts import ChatEvent, UsageEvent
from jbrain.agent.health_pass import HealthStatsPass
from jbrain.agent.location_pass import LocationPass
from jbrain.agent.loop import AgentLoop, AgentResult, Guardrails, guardrails_for_effort
from jbrain.agent.owner_notes import OwnerInbox
from jbrain.agent.readtools import canvas_hidden_tools, compose_hidden_tools
from jbrain.agent.reflexion import SENSITIVE_SCOPES
from jbrain.agent.runlog import AgentRunLog, StepTally
from jbrain.agent.session import (
    TASK_ORIGIN,
    AgentSessionInfo,
    AgentSessionRepo,
    read_context,
)
from jbrain.agent.shared_pad_pass import SharedPadPass
from jbrain.agent.slot_usage import SlotFill, SlotUsageTally
from jbrain.agent.toolregistry import ToolRegistry
from jbrain.agent.transcript_accumulator import TranscriptAccumulator
from jbrain.agent.transcript_store import AgentTranscript
from jbrain.agent.tree import TreeState
from jbrain.agent.turn_feed import feed_for
from jbrain.agent.url_provenance import SeenSites
from jbrain.db.session import SessionContext
from jbrain.llm import LlmRouter, UserMessage
from jbrain.llm.slot_roles import SlotRole
from jbrain.locations.turnposition import OwnerTurnPosition
from jbrain.notify import Notification, NotifyBus, notify_owner
from jbrain.tasks.allowances import HEALTH_GROUP, LOCATION_GROUP, WINDOW_S
from jbrain.tasks.attachments import RunAttachments, RunFiles
from jbrain.tasks.repo import TaskInfo, TaskRunInfo, TaskRunRepo

log = structlog.get_logger()

_SUMMARY_LEN = 240
# What a stopped run records as its error. `task_runs.status` has no `stopped` value, and a
# stop is not worth a migration: the run IS unfinished, and the reason reads in the run list.
STOPPED_ERROR = "Stopped before it finished"


_TRIGGER_PURPOSE = {
    "schedule": "Running on its schedule",
    "manual": "Running because you asked",
    "command": "Running on a radio command",
    "place": "Running because you arrived or left",
    "device": "Running because a device came or went",
}


@dataclass(frozen=True)
class ExecutedTurn:
    """One headless task turn's result: the loop outcome (text/stop_reason/steps/cost)
    plus the durable transcript shape — the tool "Worked" steps and the reasoning trace.
    A scheduled task records the SAME assistant-turn record /chat does, so reopening the
    session it produced replays the thinking and tool use (it used to record neither)."""

    result: AgentResult
    tools: list[dict[str, Any]] = field(default_factory=list)
    reasoning: str = ""
    # The turn's context-usage for the PWA meter: `context_used` is the latest UsageEvent's
    # prompt+output (what the live meter shows — the same value /chat persists as
    # `last_context_used`; a ReAct context grows monotonically, so the last step is the fullest),
    # `context_window` the model's window it ran against. Both 0 when the turn emitted no usage.
    # A scheduled task persists these via `record_context` so the meter restores on reopen; a
    # plan continuation files them as the chat's headline only when it ran inside the chat, and
    # otherwise only `context_slots`, its brief not being the chat's prompt. The live path
    # already streams the UsageEvents to a reattached client.
    context_used: int = 0
    context_window: int = 0
    # Each slot the turn engaged → its fill (`SlotUsageTally`), persisted beside the headline.
    context_slots: dict[str, SlotFill] = field(default_factory=dict)


class TurnExecutor(Protocol):
    """Runs one agent turn to completion and returns its result. The real impl drives
    `AgentLoop.run_stream` (the same path /chat takes) and folds the event stream into
    the transcript shape; tests inject a fake to avoid the LLM stack."""

    async def run_turn(
        self,
        *,
        profile: AgentProfile,
        read_ctx: SessionContext,
        read_scopes: Sequence[str],
        conversation: Sequence[object],
        timezone: str | None,
        recorder: object,
        agent_session_id: str,
        acc: TranscriptAccumulator | None = None,
        on_event: Callable[[ChatEvent], None] | None = None,
        supervised: bool = False,
        owners_work: bool = False,
        root_tree: bool = False,
        seen_sites: SeenSites | None = None,
        hidden_tools: frozenset[str] = frozenset(),
        ask_back: AskBackPass | None = None,
        reveal: Collection[str] = (),
        chat_search: ChatSearchPass | None = None,
        shared_pads: SharedPadPass | None = None,
        health_stats: HealthStatsPass | None = None,
        owner_notes: OwnerInbox | None = None,
        outside_seed: Sequence[str] = (),
        location_access: LocationPass | None = None,
    ) -> ExecutedTurn: ...


class TaskChatSearch(Protocol):
    """`ChatSearchAsks.grant_task`: a run's own answered ask to search past chats, and
    `stop`, which ends it."""

    async def grant_task(
        self, ctx: SessionContext, session_id: str, run_id: str, words: str
    ) -> str | None: ...

    async def stop(self, ctx: SessionContext, session_id: str) -> None: ...


class RunPads(Protocol):
    """`agent/task_pads.TaskPads`: a run's shared pads, opened for its own chat, and closed."""

    async def open(
        self, owner_ctx: SessionContext, task: TaskInfo, chat_id: str
    ) -> tuple[SharedPadPass, str] | None: ...

    async def close(self, owner_ctx: SessionContext, chat_id: str) -> None: ...


class RunGrants(Protocol):
    """The per-chat grants an approval card writes (`SqlSettingsStore`), which a task's
    allowances are turned into for the chat each run creates."""

    async def grant_casts(
        self, ctx: SessionContext, chat_id: str, tv_ids: Sequence[str], seconds: int | None = None
    ) -> None: ...


class RunCameras(Protocol):
    """Switch every camera on in a run's own chat for its window (`cameras.chat_switches`),
    what the chat's Settings switches would have done, when the task's Cameras group is on."""

    async def open_for_run(self, ctx: SessionContext, chat_id: str, seconds: float) -> None: ...

    async def close_for_run(self, ctx: SessionContext, chat_id: str) -> None: ...


@dataclass
class LoopTurnExecutor:
    """The production `TurnExecutor`: one ReAct turn through `AgentLoop.run_stream`,
    sized to the agent.turn model's reasoning effort exactly as /chat does. It drives
    the streaming path (not the simpler `run`) precisely so the turn's tool steps and
    reasoning are captured for the transcript via the shared accumulator — the same
    shaping the live /chat turn uses, so the two never drift."""

    router: LlmRouter
    registry: ToolRegistry
    # Scheduled tasks (whichever agent they run as), plan continuations and jmolt night all
    # share the scheduled slot, so they evict each other's prefixes there; a note conversation
    # names the workshop slot. Never the interactive one: a background turn there would evict
    # the jerv prefix the owner's next chat turn reuses.
    slot_role: SlotRole = SlotRole.SCHEDULED
    # Where the owner is for a turn nobody typed (`locations/turnposition.py`): set for the
    # owner's own background turns, left None where no position belongs (drills, notes).
    position: OwnerTurnPosition | None = None
    # A fresh once-per-turn compaction for each turn (agent/compaction.py), for an executor
    # whose turns run long (the Minecraft bot's); None keeps every turn append-only.
    compaction: Callable[[], InTurnCompaction] | None = None

    async def run_turn(
        self,
        *,
        profile: AgentProfile,
        read_ctx: SessionContext,
        read_scopes: Sequence[str],
        conversation: Sequence[object],
        timezone: str | None,
        recorder: object,
        agent_session_id: str,
        acc: TranscriptAccumulator | None = None,
        on_event: Callable[[ChatEvent], None] | None = None,
        supervised: bool = False,
        owners_work: bool = False,
        root_tree: bool = False,
        seen_sites: SeenSites | None = None,
        hidden_tools: frozenset[str] = frozenset(),
        ask_back: AskBackPass | None = None,
        reveal: Collection[str] = (),
        chat_search: ChatSearchPass | None = None,
        shared_pads: SharedPadPass | None = None,
        owner_notes: OwnerInbox | None = None,
        outside_seed: Sequence[str] = (),
        health_stats: HealthStatsPass | None = None,
        location_access: LocationPass | None = None,
    ) -> ExecutedTurn:
        # A persona with its own sizing (`AgentProfile.turn_*`, the Minecraft bot) runs on its
        # own task at its own level; every other turn is sized from agent.turn as before.
        task = profile.turn_task
        effort = profile.turn_effort or await self.router.effective_reasoning_effort(task)
        # The context window the turn runs against — the meter's denominator, resolved exactly
        # as /chat does. Passing it into run_stream is what makes the loop EMIT UsageEvents on
        # this path (the loop suppresses them when the window is None); without it a continuation
        # streamed to a reattached client left the context meter frozen at the last /chat value.
        context_window = await self.router.context_window(task, slot_role=self.slot_role)
        # The loop yields ChatEvents, not the step/cost tallies the run summary needs,
        # so count them as the loop records each step (as /chat does).
        tally = StepTally(recorder)
        # `supervised` lifts the per-turn budget when a foreground PWA client is watching this
        # turn stream (a plan continuation fired while the owner is present). A background task
        # never passes it, so a headless run keeps the ordinary effort-sized budget.
        guardrails = guardrails_for_effort(
            effort, scale=profile.budget_multiplier, supervised=supervised
        )
        if profile.turn_steps is not None:
            guardrails = Guardrails(
                max_steps=profile.turn_steps,
                max_cost_tokens=profile.turn_cost_tokens or Guardrails.max_cost_tokens,
            )
        # The model-gated canvas trio, hidden exactly as /chat and the WarmKeeper's prime hide
        # it. Without this provider the loop hides NOTHING, so a scheduled task or a plan
        # continuation sends a tool array three entries longer than the primed prefix — and
        # because the array is alphabetical, `canvas` sorts fourth, so the divergence lands
        # ~40 tokens into a ~21k-token tool block and re-prefills essentially all of it.
        canvas_hidden = await canvas_hidden_tools(
            self.router, None, (profile.tools or frozenset()) | profile.extra_tools
        )
        loop = AgentLoop(
            self.router,
            self.registry,
            recorder=tally,  # type: ignore[arg-type]
            guardrails=guardrails,
            # A task's switched-off tool groups ride the same provider: the loop builds the
            # tool array once per turn, so this is the one place they can be left out.
            hidden_tools_provider=compose_hidden_tools(canvas_hidden | hidden_tools),
            slot_role=self.slot_role,
            task=task,
            effort_override=profile.turn_effort,
            # A step of a plan the owner approved in chat is their own work, watched or not: it
            # gets the room their chat turn would (`router._output_budget`). A 16k cap cut a
            # figure step off mid-think, unwatched only because the app had not polled in the
            # 15s before it fired, and the plan began the step again (2026-12-23).
            owner_watching=supervised or owners_work,
        )
        # The same tool set /chat offers this model, so a plan step or task extends the prefix
        # the keeper primed (watch_video only for a model that watches video), and the pictures
        # and clips its tools return reach a model that can see them, as in chat.
        sees = await self.router.supports_vision(task)
        loop.see_tool_images(sees)
        if owner_notes is not None:
            # A picture the owner attaches to a message mid-step goes to a model that sees it.
            owner_notes.sees_images = sees
        # A task run's own past-chat pass (its task allows it); every other background turn
        # leaves it None and `search_chats` refuses.
        if chat_search is not None:
            loop.allow_chat_search(chat_search)
        # A task run's shared-pad pass (its task uses pads); every other background turn has
        # none, and a `shared:` name refuses there.
        if shared_pads is not None:
            loop.allow_shared_pads(shared_pads)
        # A task run's health statistics pass (its Without asking switch). Every other
        # background turn leaves it None, and the tools read the chat's own switch.
        if health_stats is not None:
            loop.allow_health_stats(health_stats)
        # A task run reads location only by its own Without asking switch, and a relay never
        # does; every other background turn leaves it None, and the tools read the chat's own
        # switch.
        if location_access is not None:
            loop.allow_location_access(location_access)
        takes_video = sees and await self.router.supports_video(task)
        watches = sees and await self.router.watches_video(task)
        loop.see_tool_videos(takes_video, stills=watches and not takes_video)
        loop.allow_ask_back(ask_back)
        loop.reveal(reveal)
        if self.compaction is not None:
            loop.allow_compaction(self.compaction())
        # `root_tree` seeds this turn as the ROOT of a sub-agent fan (depth 0), exactly as /chat
        # does — the budget sized off the turn's own per-turn cap. Without it `ctx.tree` is None,
        # and `spawn_subagent` refuses with "only available in an interactive owner turn",
        # which broke a plan whose steps fan out. A plan continuation IS an owner-approved
        # turn, so it opts in; a headless scheduled task leaves it False and keeps the
        # no-fan-out behavior.
        tree = TreeState.rooted(guardrails.max_cost_tokens) if root_tree else None
        # A caller that wants to STREAM the turn (a plan continuation) passes its own
        # accumulator — the one it exposes as the reattach snapshot — plus an `on_event`
        # sink that emits each event onto its `_LiveTurn` broker. The default headless
        # task path passes neither and behaves exactly as before.
        if acc is None:
            acc = TranscriptAccumulator()
        # No position rides a background turn, so it answers from the newest fix the box holds,
        # labeled with its age; never one when the switch is off or the scope is missing.
        where = await self.position(read_ctx, read_scopes) if self.position is not None else None
        context_used = 0
        slot_tally = SlotUsageTally(agent_session_id)
        # Closed explicitly, so a consumer error still ends the turn's helpers at once.
        async with contextlib.aclosing(
            loop.run_stream(
                session=read_ctx,
                scopes=read_scopes,
                conversation=conversation,  # type: ignore[arg-type]
                timezone=timezone,
                system=profile.prompt,
                agent_session_id=agent_session_id,
                tools_allow=profile.tools,
                # The "from general knowledge — not your notes" label only makes sense for an
                # agent that reads notes (mirrors /chat). `context_window` IS passed so the meter
                # tracks this turn live.
                general_knowledge_label=profile.reads_knowledge_base,
                context_window=context_window,
                # A continuation, reminder or relay answer lands in the owner's chat, whose
                # bubble resolves `[^n]` like a /chat turn's.
                cite_sources=True,
                tree=tree,
                here=where.here if where is not None else None,
                here_as_of=where.as_of if where is not None else None,
                location_note=where.note if where is not None else None,
                # The URL provenance set to start from instead of scanning `conversation` (a
                # plan continuation's conversation is model-written plan text); None scans it.
                seen_sites=seen_sites,
                # Each round as the model was sent it: a plan step inside its chat is recorded
                # from these (`continuation.InChatSteps`), so the chat's next turn replays it
                # exactly.
                on_round=acc.record_round,
                on_calls=acc.open_round,
                # What the owner types while a plan step runs rides in on its next tool step,
                # as on their own chat turn; a turn nobody watches passes none.
                owner_notes=owner_notes,
                # What the turn read from outside before its first round (a watch wake's brief
                # is a feed's numbers), so a save in it asks rather than goes through.
                outside_seed=outside_seed,
            )
        ) as stream:
            async for event in stream:
                acc.feed(event)
                # Track the latest UsageEvent — the fullest the context got this turn — so the
                # caller can persist the meter seed (the live client already sees the stream).
                if isinstance(event, UsageEvent):
                    context_used = event.input_tokens + event.output_tokens
                slot_tally.feed(event)
                if on_event is not None:
                    on_event(event)
        result = AgentResult(
            text=acc.answer_text,
            stop_reason=acc.stop_reason,
            steps=tally.steps,
            cost_tokens=tally.cost,
        )
        return ExecutedTurn(
            result=result,
            tools=acc.tool_steps(),
            reasoning=acc.reasoning_text,
            context_used=context_used,
            context_window=context_window,
            context_slots=slot_tally.slots,
        )


# The task's own prompt opts into the QUIET/TELL convention by naming it: the word, in capitals.
_OPTS_IN = re.compile(r"\bQUIET\b")
# The answer's leading word, through any bold or code marks a model puts round it.
_LEAD = re.compile(r"[`*_\s]*(QUIET|TELL)\b[`*_]*\s*(:?)")


def answer_tail(text: str, tools: Sequence[dict[str, Any]]) -> str:
    """The answer after the turn's last tool call: what the model said once it had looked,
    without the "Let me check…" written before it. The whole answer for a turn with no
    tools, or one whose tail is blank."""
    offsets = [int(t.get("text_offset") or 0) for t in tools]
    tail = text[min(max(offsets), len(text)) :] if offsets else text
    return tail if tail.strip() else text


def quiet_answer(text: str, *, prompt: str) -> tuple[bool, str | None]:
    """Whether a run asked to stay quiet, and the line to tell (None: the summary, as any run
    is told). Opt-in: only a task
    whose own prompt names `QUIET` (the hourly camera review's says "answer with just QUIET")
    has its answer read for it, so a morning brief that opens "QUIET day on the markets"
    still tells. Then an answer (`answer_tail`) whose first word is `QUIET`, in capitals,
    sends nothing, and one opening `TELL:` is told as the rest, with no links and capped: it
    was written after reading camera pictures anyone can stand in."""
    if not _OPTS_IN.search(prompt):
        return False, None
    lead = _LEAD.match(text)
    if lead is None:
        return False, None
    if lead[1] == "QUIET":
        return True, ""
    if not lead[2]:
        return False, None
    lines = (ln.strip().strip("`*").strip() for ln in text[lead.end() :].splitlines())
    return False, without_links(" ".join(ln for ln in lines if ln))[:MAX_LINE_CHARS]


class _Stopped(Exception):
    """A Stop ended the turn; caught in `TaskRunner.run`, never raised past it."""


class TaskRunner:
    def __init__(
        self,
        *,
        sessions: AgentSessionRepo,
        runlog: AgentRunLog,
        transcript: AgentTranscript,
        runs: TaskRunRepo,
        executor: TurnExecutor,
        notify: NotifyBus | None = None,
        grants: RunGrants | None = None,
        chat_search: TaskChatSearch | None = None,
        files: RunFiles | None = None,
        pads: RunPads | None = None,
        cameras: RunCameras | None = None,
    ):
        self._sessions = sessions
        self._cameras = cameras
        self._files = files
        self._pads = pads
        self._grants = grants
        self._chat_search = chat_search
        self._runlog = runlog
        self._transcript = transcript
        self._runs = runs
        self._executor = executor
        self._notify = notify
        # The in-flight turns, by task id, so a Stop can cancel one. In-process only: tasks
        # run in the web process (scheduler.py), the same process every Stop request lands
        # in. `_stopping` tells a Stop's cancellation apart from the caller's own (shutdown,
        # a dropped "Run now" request), which must still propagate.
        self._active: dict[str, list[asyncio.Future[ExecutedTurn]]] = {}
        self._stopping: set[asyncio.Future[ExecutedTurn]] = set()
        # The chats of the runs in flight.
        self._chats: set[str] = set()

    def is_running(self, task_id: str) -> bool:
        return bool(self._active.get(task_id))

    def holds_chat(self, session_id: str) -> bool:
        """Whether a run is still writing this chat. A run is no live turn, so the
        relay runner asks here before another chat's message starts a turn there."""
        return session_id in self._chats

    def stop(self, task_id: str) -> bool:
        """Cancel every in-flight run of `task_id`. The run then finishes as an `error`
        run carrying `STOPPED_ERROR`, and the scheduler moves on to the next due task.
        False when nothing of that task is running in this process."""
        stopped = False
        for turn in self._active.get(task_id, []):
            # A turn that already finished (its run not yet recorded) can't be canceled, and
            # saying "stopped" for it would contradict the `done` run it records.
            if turn.cancel():
                self._stopping.add(turn)
                stopped = True
        return stopped

    async def _grant(
        self, owner_ctx: SessionContext, task: TaskInfo, chat_id: str, run_id: str, *, trigger: str
    ) -> ChatSearchPass | None:
        """Turn the task's allowances into the grants a card's answer would have written, for
        this run's own chat only and for `WINDOW_S` from now, so the tools' gates stay the only
        gate. Returns the run's past-chat pass when its task allows one. A failed grant costs a
        card (or, for past chats, the search), never the run.

        A scheduled run that starts more than `WINDOW_S` after its slot (the box was down, or
        an earlier task ran long) gets none: a morning routine that would cast at noon asks
        instead. The claim hands the runner the slot it claimed as `next_run_at`."""
        allow = task.allowances
        # Before the late check: a look or move had no card before the chat switches, so a
        # late run keeps them as it always had. The window closes when the run ends.
        if self._cameras is not None and "cameras" not in allow.tools_off:
            try:
                await self._cameras.open_for_run(owner_ctx, chat_id, WINDOW_S)
            except Exception:  # noqa: BLE001 — the run goes on; a look just asks
                log.warning("task.camera_grant_failed", task_id=task.id, exc_info=True)
        slot = task.next_run_at
        late = slot is not None and (datetime.now(UTC) - slot).total_seconds() > WINDOW_S
        if trigger == "schedule" and late:
            log.info("task.grants_skipped_late", task_id=task.id)
            return None
        # A switched-off group's tool is hidden, and a grant nothing can use is noise.
        if self._grants is not None and allow.cast_tvs and "cast" not in allow.tools_off:
            try:
                await self._grants.grant_casts(owner_ctx, chat_id, allow.cast_tvs, seconds=WINDOW_S)
            except Exception:  # noqa: BLE001 — the run goes on; the tool just asks
                log.warning("task.grant_failed", task_id=task.id, exc_info=True)
        if self._chat_search is None or not allow.search_chats or "chats" in allow.tools_off:
            return None
        try:
            ask_id = await self._chat_search.grant_task(
                owner_ctx, chat_id, run_id, f"Allowed by the task {task.name or 'Task'}"
            )
        except Exception:  # noqa: BLE001 — a chat marked Never, or a DB blip: no search
            log.warning("task.chat_search_grant_failed", task_id=task.id, exc_info=True)
            return None
        return ChatSearchPass("conversation", ask_id=ask_id) if ask_id is not None else None

    async def _hand_files(
        self, owner_ctx: SessionContext, task: TaskInfo, chat_id: str
    ) -> RunAttachments | None:
        """Put the task's attachments on the run's chat. A failure costs the run its files,
        logged, never the run: the prompt still stands on its own."""
        if self._files is None:
            return None
        try:
            return await self._files.shelve(
                owner_ctx.principal_id, task.id, task.agent, task.domain_scopes, chat_id
            )
        except Exception:  # noqa: BLE001 — the run goes on without them
            log.warning("task.attachments_failed", task_id=task.id, exc_info=True)
            return None

    async def run(
        self, owner_ctx: SessionContext, task: TaskInfo, *, trigger: str, why: str | None = None
    ) -> TaskRunInfo:
        """Execute one run of `task`. `owner_ctx` must carry the owner's principal id
        (the session/run/transcript are owner-only). Returns the finished run record;
        never raises for an agent failure — that lands as an `error` run. `why` is what set
        it off when the prompt can't know (a place crossing, a device change), read just
        before the prompt."""
        profile = agent_for(task.agent)
        # A non-KB agent (jerv/teacher) runs with empty read scopes: the firewall, not
        # a flag, so even a mis-scoped task touches no owner data.
        read_scopes = tuple(task.domain_scopes) if profile.reads_knowledge_base else ()

        session = await self._sessions.create(
            owner_ctx,
            domain_scopes=list(read_scopes),
            title=task.name or "Task",
            agent=task.agent,
            origin=TASK_ORIGIN,
            # Later chats may find it, as they may one he started; the repo keeps it off for a
            # persona or a scope that is never searchable.
            searchable=True,
        )
        # The food log is the one allowance on by default, so a later turn in the run's chat (a
        # plan step, a reminder) would read it by the chat's own switch with the task's off.
        if not (task.agent == "jerv" and task.allowances.reads_food()):
            try:
                await self._sessions.set_food_log(owner_ctx, session.id, False)
            except Exception:  # noqa: BLE001 — the run's own pass still reads none
                log.warning("task.food_log_off_failed", task_id=task.id, exc_info=True)
        self._chats.add(session.id)
        try:
            return await self._run_in(session, owner_ctx, task, profile, read_scopes, trigger, why)
        finally:
            self._chats.discard(session.id)
            if self._pads is not None and task.agent == "jerv" and task.allowances.uses_pads():
                # Shielded: a run stopped twice must still close the switch it opened.
                await asyncio.shield(self._pads.close(owner_ctx, session.id))
            # A run that could search ends its grant with it, rather than leaving the rest of
            # the window open with nobody using it.
            if self._chat_search is not None and task.allowances.search_chats:
                try:
                    await self._chat_search.stop(owner_ctx, session.id)
                except Exception:  # noqa: BLE001 — the window still closes on its own
                    log.warning("task.chat_search_end_failed", task_id=task.id, exc_info=True)
            # Likewise the cameras: a later turn in the run's chat (a relay, a continuation)
            # asks again, as any chat does.
            if self._cameras is not None:
                try:
                    await self._cameras.close_for_run(owner_ctx, session.id)
                except Exception:  # noqa: BLE001 — the window still closes on its own
                    log.warning("task.camera_close_failed", task_id=task.id, exc_info=True)

    async def _run_in(
        self,
        session: AgentSessionInfo,
        owner_ctx: SessionContext,
        task: TaskInfo,
        profile: AgentProfile,
        read_scopes: tuple[str, ...],
        trigger: str,
        why: str | None = None,
    ) -> TaskRunInfo:
        run_id = await self._runlog.start(
            owner_ctx, session_id=session.id, prompt_version=profile.version
        )
        task_run_id = await self._runs.start(
            owner_ctx,
            task_id=task.id,
            principal_id=owner_ctx.principal_id,
            session_id=session.id,
            run_id=run_id,
            trigger=trigger,
        )
        # Only jerv holds the tools these allow, and the curator's KB reads are scoped by
        # domain_scopes instead; another agent's task ignores a stale document.
        hidden: frozenset[str] = frozenset()
        searches: ChatSearchPass | None = None
        if task.agent == "jerv":
            hidden = task.allowances.hidden_tools()
            searches = await self._grant(owner_ctx, task, session.id, run_id, trigger=trigger)
        read_ctx = read_context(owner_ctx.principal_id, read_scopes)
        # Ground the turn in the current date/time (the same data-framed message /chat
        # prepends) so "today"/"this week" resolve without a tool call.
        conversation = [UserMessage(text=now_block(task.timezone))]
        if why:
            conversation.append(UserMessage(text=why))
        conversation.append(UserMessage(text=task.prompt))
        files = await self._hand_files(owner_ctx, task, session.id)
        if files is not None and files.message:
            conversation.append(UserMessage(text=files.message))
        pads: SharedPadPass | None = None
        if task.agent == "jerv" and self._pads is not None:
            opened = await self._pads.open(owner_ctx, task, session.id)
            if opened is not None:
                pads, brief = opened
                if brief:
                    conversation.append(UserMessage(text=brief))
        recorder = self._runlog.bound(owner_ctx, run_id)

        status = "error"
        summary = tail = ""
        error: str | None = None
        steps = 0
        cost = 0
        stop_reason = "error"
        turn: asyncio.Future[ExecutedTurn] | None = None
        # The run streams to its chat and to Box vitals as a chat turn does
        # (`agent/turn_feed.py`): it has no live handle of its own in the api.
        feed = feed_for(
            self._runlog,
            owner_ctx,
            run_id=str(run_id),
            session_id=str(session.id),
            question=task.prompt,
        )
        if feed is not None:
            await feed.__aenter__()
        try:
            # The turn's task copies this scope, so its rounds and any fan it starts list
            # under the task on Box vitals.
            with model_calls.about(
                activity=model_calls.JOBS,
                kind="Scheduled task",
                subject=task.name,
                ref=f"task:{task.id}",
                purpose=_TRIGGER_PURPOSE.get(trigger, "Running the task"),
                turn=run_id,
                # Health statistics and location read those domains through their tools.
                walled=not SENSITIVE_SCOPES.isdisjoint(read_scopes)
                or HEALTH_GROUP in task.allowances.tools_on
                or LOCATION_GROUP in task.allowances.tools_on,
            ):
                turn = asyncio.ensure_future(
                    self._executor.run_turn(
                        profile=profile,
                        read_ctx=read_ctx,
                        read_scopes=read_scopes,
                        conversation=conversation,
                        timezone=task.timezone,
                        recorder=recorder,
                        agent_session_id=session.id,
                        on_event=feed.emit if feed is not None else None,
                        hidden_tools=hidden,
                        chat_search=searches,
                        shared_pads=pads,
                        health_stats=HealthStatsPass(
                            allowed=HEALTH_GROUP in task.allowances.tools_on,
                            task=True,
                            # Jerv's alone, like location: another agent's task is stored with
                            # no allowances, which read the food log's default on.
                            food=task.agent == "jerv" and task.allowances.reads_food(),
                        ),
                        # Only jerv reads location by this pass; a stale document on
                        # another agent's task opens nothing.
                        location_access=LocationPass(
                            allowed=task.agent == "jerv"
                            and LOCATION_GROUP in task.allowances.tools_on,
                            task=True,
                        ),
                    )
                )
            self._active.setdefault(task.id, []).append(turn)
            try:
                executed = await turn
            except asyncio.CancelledError:
                me = asyncio.current_task()
                # The caller's own cancel (shutdown, a dropped Run now) wins even when a Stop
                # landed too: swallowing it would keep the scheduler loop running past teardown.
                if turn not in self._stopping or (me is not None and me.cancelling()):
                    raise
                # Stopped: the turn's own steps were already logged as it went, so the run
                # keeps what it did; only the unfinished answer is missing.
                log.info("task.run_stopped", task_id=task.id, task_run_id=task_run_id)
                error, stop_reason = STOPPED_ERROR, "stopped"
                raise _Stopped from None
            result = executed.result
            status, summary, steps, cost = "done", result.text, result.steps, result.cost_tokens
            stop_reason = result.stop_reason
            tail = answer_tail(result.text, executed.tools)
            if executed.context_window and executed.context_used:
                with contextlib.suppress(Exception):
                    # Seed the meter for the session this task created, so reopening it shows the
                    # turn's real context fill instead of an empty meter (best-effort).
                    await self._sessions.record_context(
                        owner_ctx,
                        session.id,
                        executed.context_used,
                        executed.context_window,
                        slots=executed.context_slots,
                    )
            with contextlib.suppress(Exception):
                # Record the tool steps and reasoning trace the turn produced, so the
                # session this task created replays its "Worked" / "Thought for Ns"
                # disclosures on reopen exactly as an interactive turn does.
                user_turn = await self._transcript.record_exchange(
                    owner_ctx,
                    session_id=session.id,
                    run_id=run_id,
                    user_text=task.prompt,
                    assistant_text=result.text,
                    tools=executed.tools,
                    reasoning=executed.reasoning,
                )
                if files is not None and files.shelved and self._files is not None:
                    await self._files.bind(
                        owner_ctx.principal_id,
                        task.agent,
                        task.domain_scopes,
                        files,
                        user_turn,
                        session.id,
                    )
        except _Stopped:
            pass
        except Exception as exc:  # noqa: BLE001 — a task failure is a recorded run, not a crash
            log.warning("task.run_failed", task_id=task.id, error=repr(exc))
            error = str(exc)
        finally:
            if turn is not None:
                self._stopping.discard(turn)
                running = self._active.get(task.id, [])
                if turn in running:
                    running.remove(turn)
                if not running:
                    self._active.pop(task.id, None)
            # Last, after the bookkeeping a second cancel must not skip.
            if feed is not None:
                with contextlib.suppress(Exception):
                    await asyncio.shield(feed.__aexit__(None, None, None))

        with contextlib.suppress(Exception):
            await self._runlog.finish(
                owner_ctx,
                run_id,
                status=status,
                stop_reason=stop_reason,
                step_count=steps,
                cost_tokens=cost,
            )
        with contextlib.suppress(Exception):
            await self._runs.finish(
                owner_ctx,
                task_run_id,
                status=status,
                summary=summary[:_SUMMARY_LEN],
                error=error,
                step_count=steps,
                cost_tokens=cost,
            )
        with contextlib.suppress(Exception):
            await self._sessions.touch(owner_ctx, session.id)

        # A finished run that answered QUIET asked for no notification at all.
        quiet, line = quiet_answer(tail, prompt=task.prompt) if status == "done" else (False, None)
        told = summary if line is None else line
        notify = task.notify_push and not quiet

        # Self-hosted delivery: publish a task-ready notification to the owner's connected
        # devices (the native app's SSE stream renders it locally). Content-carrying — it's
        # the owner's own server and device — and best-effort, never breaking the run.
        if notify:
            summary_line = told[:_SUMMARY_LEN].strip() if status == "done" else (error or "")
            notify_owner(
                self._notify,
                Notification(
                    kind="task_run",
                    title=f"Task ready: {task.name}" if task.name else "Task ready",
                    body=summary_line or ("finished" if status == "done" else "failed"),
                    ref=session.id,
                ),
            )

        return TaskRunInfo(
            id=task_run_id,
            task_id=task.id,
            session_id=session.id,
            run_id=run_id,
            status=status,
            trigger=trigger,
            summary=summary[:_SUMMARY_LEN],
            error=error,
            step_count=steps,
            cost_tokens=cost,
            started_at=datetime.now(UTC),
            ended_at=datetime.now(UTC),
        )
