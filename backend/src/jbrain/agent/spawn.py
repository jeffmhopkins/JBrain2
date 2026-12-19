"""The sub-agent spawn service (docs/archive/SUBAGENT_SPAWNING_PLAN.md, Wave S1).

Only `jerv` (the root turn, depth 0) calls the `spawn_subagent` tool; its handler is a
`SpawnRef` that forwards to `SpawnService.spawn_fan`. The service launches a **fan** of
web-sandboxed children as in-request `asyncio.gather` tasks the parent turn awaits
(fan-in model A), collects their summaries in stable label order, and returns them as a
single observation the parent then synthesizes. Children are always **leaves** —
child-initiated nesting and the staged `waves` were removed (JERV_PLANS_AND_TASKS_PLAN
P4): a multi-step job is a `plan`, not a chained fan.

Every safety property here is structural — enforced with no model cooperation:

- **Persona validation** against the closed `SUBAGENT_PERSONAS` set BEFORE
  `agent_for` (which falls back to the KB-capable curator on an unknown name).
- **Parent⊆child clamp:** a child's effective tools = `persona.tools ∩
  parent.agent_tools`, passed as the child loop's `tools_allow` and refused at
  dispatch. Child read scope is empty (jerv-only-root → no domain data, ever).
- **Leaf children:** a child holds no `spawn_subagent` (persona allowlists) and is
  refused by the depth cap anyway — the tree is exactly two levels.
- **Fan/tree caps:** per-fan size, the tree-wide total, and concurrency.
- **Sandbox:** each child session is `no_memory` (and the helper never records an
  episode), and its `ToolContext.here`/`here_as_of` are None (no location).

A refused or failed spawn is a structured observation (never an exception) so the
model self-corrects; a child that errors degrades to an error summary and the rest
of the fan proceeds. A canceled parent turn cascades `CancelledError` into the
gathered children.
"""

import asyncio
import contextlib
import dataclasses
from dataclasses import dataclass

import structlog

from jbrain import model_calls
from jbrain.agent.agents import SUBAGENT_PERSONAS, agent_for
from jbrain.agent.clock import now_block
from jbrain.agent.contracts import (
    ChatEvent,
    SubagentDeltaEvent,
    SubagentDoneEvent,
    SubagentProgressEvent,
    SubagentSpawnedEvent,
    SubagentToolEvent,
    SubagentUsageEvent,
    ToolViewEvent,
    ViewPayload,
    WebSource,
)
from jbrain.agent.crew import HelperCrew
from jbrain.agent.loop import AgentLoop, Guardrails, ToolContext, ToolOutput
from jbrain.agent.runlog import AgentRunLog, StepTally
from jbrain.agent.session import AgentSessionInfo, AgentSessionRepo, read_context
from jbrain.agent.toolregistry import ToolRegistry
from jbrain.agent.transcript_store import AgentTranscript
from jbrain.agent.tree import (
    CHILD_MAX_COST_TOKENS,
    CHILD_WALL_CLOCK_S,
    MAX_CHILDREN_PER_PARENT,
    MAX_PARALLEL,
    TreeState,
    child_steps_for,
)
from jbrain.db.session import SessionContext
from jbrain.llm import LlmRouter, UserMessage
from jbrain.llm import engine as engines
from jbrain.llm.providers import REASONING_EFFORTS
from jbrain.llm.slot_roles import SlotRole

log = structlog.get_logger(__name__)

_TITLE_LEN = 120  # a child session title is a short label; longer is clamped
# The LLM task a child loop runs on (mirrors AgentLoop's default) — consulted to
# detect a local route, which serializes the fan (see _effective_max_parallel).
_CHILD_TASK = "agent.turn"
# Children run on the research slot: a fan of them in the interactive slot
# would evict the jerv prefix the parent turn is about to reuse for its synthesis.
_CHILD_SLOT_ROLE = SlotRole.RESEARCH
# Local engines that decode several requests together, so a parallel fan finishes sooner.
_BATCHING_ENGINES = frozenset({engines.GUFO})

# A child's brief can run long. The call stamp only needs enough to recognize which
# child a row is; the full brief stays in the child's own transcript.
_STAMP_BRIEF_MAX = 400
# The working word each persona shows while running (the live status word; a neutral
# tag carries the persona itself — see DESIGN.md "Sub-agent spawning surfaces").
_PHASE = {
    "research": "researching",
}


def _emit(ctx: ToolContext, event: ChatEvent) -> None:
    """Push a live `subagent_*` event onto the parent turn's stream, if this turn has
    an event sink (only the streaming root turn does — children are leaves and never
    spawn, so there is no nested fan to surface; fan-in model A)."""
    if ctx.emit_event is not None:
        ctx.emit_event(event)


@dataclass(frozen=True)
class _ChildPlan:
    persona: str
    label: str
    brief_text: str
    # The spawner's chosen reasoning effort for this child (None → the child model's
    # resolved default; ignored by the router for a non-reasoning model).
    effort: str | None = None


def _about_child(
    plan: _ChildPlan, child: AgentSessionInfo
) -> contextlib.AbstractContextManager[None]:
    # The parent's scope stays the subject (the chat, or the task that fanned out), so a
    # child's calls list under the work that asked for them, linked to the child's own chat.
    return model_calls.about(kind="Sub-agent", ref=f"chat:{child.id}", purpose=plan.label)


@dataclass(frozen=True)
class _ChildResult:
    label: str
    persona: str
    summary: str
    ok: bool
    # The child's own session id (childId) — carried into the synthesis view so the
    # roster card can deep-link each row to the sub-agent's session on reopen.
    session_id: str
    truncated: bool = False
    # The web pages this child's internet tools actually reached (the real URLs, captured
    # from the tool calls — never parsed from prose). Carried up so the parent can cite the
    # pages behind a child's findings: the child's `[^n]` markers are local and die at this
    # boundary otherwise.
    web_sources: tuple[WebSource, ...] = ()


def effective_child_tools(
    persona_tools: frozenset[str] | None, parent_tools: frozenset[str]
) -> frozenset[str]:
    """The parent⊆child clamp: a child holds at most its persona's allowlist
    intersected with the parent's effective tools — never more than the parent, even
    if the persona lists a tool the parent lacks. Passed as the child loop's
    `tools_allow` and re-enforced at dispatch."""
    return (persona_tools or frozenset()) & parent_tools


# Mirrors the frontend's INLINE_ARGS (agent/toolSummary.ts) for the web tools a
# child may hold: the one arg worth previewing per tool — a query/url/name/place/
# subject, never an opaque id.
_TOOL_ARG_KEY = {
    "search": "query",
    "recall": "query",
    "web_search": "query",
    "web_fetch": "url",
    "gmail_search": "query",
    "gmail_count": "query",
    "gmail_bulk_label": "query",
    "gmail_sender_breakdown": "query",
    "find_entity": "name",
    "lookup_medication": "name",
    "lookup_condition": "name",
    "relate": "relationship",
    "find_when_at": "place",
    "time_at_place": "place",
    "location_query": "place",
    "where_is": "subject",
    "weather": "location",
}
_TOOL_ARG_LEN = 200  # a child tool step's inline preview is short; longer is clamped


def _tool_arg(name: str, args: object) -> str:
    """A short inline preview of a child tool call for the fan's Worked list — the
    searched query, fetched url, or looked-up target, like the main step rows.
    Empty for tools whose only args are opaque ids."""
    key = _TOOL_ARG_KEY.get(name)
    if key and isinstance(args, dict):
        raw = args.get(key)
        if isinstance(raw, str):
            return raw.strip()[:_TOOL_ARG_LEN]
    return ""


def _refuse(reason: str) -> str:
    """A refused spawn is a normal observation (is_error=False so it does not trip
    the consecutive-error guardrail) the model can read and act on."""
    return f"Spawn refused: {reason}"


class SpawnService:
    """Launches and awaits a fan of web-sandboxed children, reusing the agent
    building blocks (the loop, the session repo, the run log) — not the scheduler's
    TaskRunner (which is neither concurrent nor awaited in-request)."""

    def __init__(
        self,
        *,
        router: LlmRouter,
        registry: ToolRegistry,
        sessions: AgentSessionRepo,
        runlog: AgentRunLog,
        transcript: AgentTranscript | None = None,
    ) -> None:
        self._router = router
        self._registry = registry
        self._sessions = sessions
        self._runlog = runlog
        # Optional: when present, each child's brief→result is persisted to its own
        # session transcript so opening the child in the sessions rail replays its work
        # (separate from episodic memory — `no_memory` gates recall, not this display).
        self._transcript = transcript

    async def spawn_fan(self, ctx: ToolContext, args: dict) -> str:
        # --- fail closed without an established tree pool ---------------------
        # The tree counter is the load-bearing total-agents cap (decision #8); it
        # exists only when a root turn seeded one (the interactive /chat turn does,
        # api/agent.py). A caller that never threaded a tree — e.g. the scheduled
        # task runner — must NOT be able to spawn an unbounded fan, so spawning is
        # refused rather than counted against a throwaway counter. This also keeps
        # spawn an owner-initiated-turn action (decision #10).
        if ctx.tree is None:
            return _refuse("sub-agent spawning is only available in an interactive owner turn.")
        # --- depth cap (structural, no model cooperation) ---------------------
        # Only the root (jerv, depth 0) may spawn; a child is always a leaf.
        # Belt-and-suspenders with the persona allowlists.
        if not ctx.tree.can_spawn_at(ctx.depth):
            return _refuse("a sub-agent cannot spawn its own sub-agents; only jerv fans out.")

        # Staged `waves` were removed; say so rather than let a stale call read as a
        # missing `tasks` array.
        if args.get("waves") is not None:
            return _refuse(
                "staged `waves` are no longer supported; send one flat `tasks` fan, or work "
                "a multi-step job as a `plan`."
            )
        tasks = args.get("tasks")
        if not isinstance(tasks, list) or not tasks:
            return _refuse("provide a non-empty `tasks` array (one entry per child).")
        if len(tasks) > MAX_CHILDREN_PER_PARENT:
            return _refuse(
                f"{len(tasks)} children requested; a single fan may launch at most "
                f"{MAX_CHILDREN_PER_PARENT}."
            )

        # --- validate every child up front (persona + brief + effort), reject the
        #     fan on the first bad one so a malformed/injected persona never resolves -
        plans: list[_ChildPlan] = []
        for i, task in enumerate(tasks):
            if not isinstance(task, dict):
                return _refuse(f"task {i} is not an object.")
            persona = task.get("persona")
            label = task.get("label")
            if persona not in SUBAGENT_PERSONAS:
                return _refuse(
                    f"unknown persona {persona!r}; choose one of {sorted(SUBAGENT_PERSONAS)}."
                )
            if not isinstance(label, str) or not label.strip():
                return _refuse(f"task {i} needs a non-empty `label`.")
            brief_text = task.get("brief")
            if not isinstance(brief_text, str) or not brief_text.strip():
                return _refuse(f"task {i} ({label}): the brief must be non-empty text.")
            # Optional per-child reasoning effort the spawner picks (how hard a
            # reasoning-capable child model thinks; ignored for a non-reasoning model
            # by the router). Absent → None, the child's resolved default.
            effort = task.get("effort")
            if effort is not None and effort not in REASONING_EFFORTS:
                return _refuse(
                    f"task {i} ({label}): unknown effort {effort!r}; "
                    f"choose one of {sorted(REASONING_EFFORTS)}."
                )
            plans.append(_ChildPlan(persona, label, brief_text, effort))

        # --- tree-wide total cap ---------------------------------------------
        tree = ctx.tree  # never None here (guarded above)
        if not tree.can_admit(len(plans)):
            return _refuse(
                f"this fan of {len(plans)} would exceed the tree limit of "
                f"{tree.max_total_agents} sub-agents ({tree.agents_spawned} already running)."
            )
        # --- budget admission floor (Wave S2) --------------------------------
        # Refuse rather than launch children too small to be useful: the children's
        # pool (tree budget minus the root's synthesis reserve, minus all spend so
        # far) must cover a minimum viable slice for each child in the fan.
        if not tree.can_admit_budget(len(plans)):
            return _refuse(
                f"the remaining sub-agent budget (~{tree.children_remaining()} tokens) is too low "
                f"to launch {len(plans)} children; narrow the fan or let the current work finish."
            )
        tree.admit(len(plans))

        max_parallel = await self._effective_max_parallel(args.get("max_parallel"))
        # A helper beside jerv is a second stream on the device; on an engine that cannot
        # decode two at once it only slows both, so there the fan blocks as it always did.
        if ctx.crew is not None and await self._streams_together():
            return await self._start_helpers(ctx, ctx.crew, tree, plans)
        results = await self._execute_fan(ctx, tree, plans, max_parallel=max_parallel)
        # The text observation is what the parent synthesizes from; the view is the
        # UI's structured render of the same fan result (the registered
        # `subagent_synthesis` tool-view, DESIGN.md). Both carry the same data.
        return ToolOutput(
            _observation(results),
            view=_synthesis_view(results),
            result_brief=f"{len(results)} agent{'' if len(results) == 1 else 's'}",
        )

    async def _start_helpers(
        self, ctx: ToolContext, crew: HelperCrew, tree: TreeState, plans: list[_ChildPlan]
    ) -> ToolOutput:
        """Start an admitted fan beside the turn and return at once
        (docs/plans/JERV_HELPERS_PLAN.md). The children run under the crew's one semaphore, so
        the parallel cap holds across every fan of the turn, and jerv reads them with
        `wait_subagents`. Each child's events carry this spawn call's id, since they keep
        arriving while later calls run."""
        if crew.semaphore is None:
            crew.semaphore = asyncio.Semaphore(MAX_PARALLEL)
            crew.describe = _observation
        sem = crew.semaphore
        spawn_call = crew.call_id
        sink = ctx.emit_event

        def _stamped(event: ChatEvent) -> None:
            if sink is None:
                return
            if getattr(event, "tool_call_id", None) == "":
                event = event.model_copy(update={"tool_call_id": spawn_call})
            sink(event)

        child_ctx = dataclasses.replace(ctx, emit_event=_stamped)
        owner_ctx = SessionContext(principal_id=ctx.session.principal_id, principal_kind="owner")
        minted = await self._mint(child_ctx, owner_ctx, plans)
        settled: list[_ChildResult] = []

        async def _run(plan: _ChildPlan, child: AgentSessionInfo) -> _ChildResult:
            try:
                with _about_child(plan, child):
                    res = await self._run_child(child_ctx, owner_ctx, tree, sem, plan, child)
            except Exception as exc:  # noqa: BLE001 — a helper failing outside its run degrades
                # `_run_child` degrades a failed run itself; this catches what fails around it
                # (a router read, the run row), which would otherwise surface when jerv waits
                # and take the results already read in that wait down with it.
                log.warning("subagent.helper_failed", label=plan.label, error=repr(exc))
                res = _ChildResult(
                    plan.label, plan.persona, f"ERROR: {exc}", ok=False, session_id=child.id
                )
                _emit(
                    child_ctx,
                    SubagentDoneEvent(
                        child_id=child.id,
                        ok=False,
                        stop_reason="error",
                        summary=res.summary,
                        tree_spent=tree.spent,
                        tree_budget=tree.children_budget(),
                    ),
                )
            settled.append(res)
            _stamped(ToolViewEvent(tool_call_id="", view=_synthesis_view(settled)))
            return res

        for plan, child in minted:
            crew.start(child.id, plan.label, _run(plan, child))
        lines = "\n".join(f"- {child.id}: {plan.label}" for plan, child in minted)
        n = len(minted)
        return ToolOutput(
            f"Started {n} helper{'' if n == 1 else 's'} (at most {MAX_PARALLEL} run at once):\n"
            f"{lines}\n\nThey work while you do. Get on with your own part, then call "
            "`wait_subagents` to read their results before you answer.",
            result_brief=f"{n} helper{'' if n == 1 else 's'} started",
        )

    async def wait_helpers(self, ctx: ToolContext, args: dict) -> ToolOutput | str:
        """`wait_subagents`: block until the named helpers (every unread one by default) are
        done, or with `first` until any one is, and return each finished one's summary once."""
        crew = ctx.crew
        if crew is None or not crew.helpers:
            return "No helpers were started in this turn, so there is nothing to wait for."
        raw = args.get("ids")
        ids = [i for i in raw if isinstance(i, str)] if isinstance(raw, list) else None
        got = await crew.collect(ids, first=args.get("first") is True)
        results = [r for _cid, r in got if isinstance(r, _ChildResult)]
        running = crew.running()
        tail = (
            "\n\nStill running: " + ", ".join(f"{cid} ({crew.label(cid)})" for cid in running)
            if running
            else ""
        )
        if not results:
            return "No unread helper results." + tail
        n = len(results)
        # No view: the spawn call already carries the roster card, kept current as each
        # helper settles, so a second card here would show the same helpers twice.
        return ToolOutput(
            _observation(results) + tail,
            result_brief=f"{n} helper{'' if n == 1 else 's'} read",
        )

    async def _mint(
        self, ctx: ToolContext, owner_ctx: SessionContext, plans: list[_ChildPlan]
    ) -> list[tuple[_ChildPlan, AgentSessionInfo]]:
        """Create and announce every child up front, so the whole roster shows at once, the
        not-yet-started ones as "queued", even when the fan runs serially."""
        minted: list[tuple[_ChildPlan, AgentSessionInfo]] = []
        for plan in plans:
            child = await self._sessions.create(
                owner_ctx,
                domain_scopes=[],
                title=plan.label[:_TITLE_LEN],
                agent=plan.persona,
                parent_session_id=ctx.agent_session_id,
                depth=ctx.depth + 1,
                no_memory=True,
            )
            _emit(
                ctx,
                SubagentSpawnedEvent(
                    child_id=child.id, persona=plan.persona, label=plan.label, depth=ctx.depth + 1
                ),
            )
            minted.append((plan, child))
        return minted

    async def _execute_fan(
        self,
        ctx: ToolContext,
        tree: TreeState,
        plans: list[_ChildPlan],
        *,
        max_parallel: int,
    ) -> list[_ChildResult]:
        """Mint, launch, and await one flat fan of pre-validated, already-admitted
        plans; return the structured results in plan order. This is the single fan
        execution path, so the parent⊆child clamp, the
        `no_memory` / no-location sandbox, and the lineage all apply identically. The
        caller owns validation, admission (`tree.admit`), and folding the results into an
        observation/view."""
        owner_ctx = SessionContext(principal_id=ctx.session.principal_id, principal_kind="owner")
        sem = asyncio.Semaphore(max_parallel)

        # Each child flips from "queued" to its working phase only when it actually starts
        # (inside _run_child's semaphore block).
        minted = await self._mint(ctx, owner_ctx, plans)

        # Collect results in PLAN order as each child settles, and re-emit the
        # roster-so-far as the spawn step's view at every settle. A fan cut short (Stop,
        # error, or turn_timeout) never reaches the final `ToolOutput` view below — so
        # without this, the spawn step persists with NO view and the whole research
        # surface vanishes on reload. The loop stamps the spawn call id (tool_call_id="");
        # the live UI suppresses this view under the live fan, so it only ever surfaces on
        # a reopened transcript — the children that had finished when the turn was cut.
        collected: list[_ChildResult | None] = [None] * len(minted)

        async def _run_and_collect(
            i: int, plan: _ChildPlan, child: AgentSessionInfo
        ) -> _ChildResult:
            with _about_child(plan, child):
                res = await self._run_child(ctx, owner_ctx, tree, sem, plan, child)
            collected[i] = res
            settled = [r for r in collected if r is not None]
            _emit(ctx, ToolViewEvent(tool_call_id="", view=_synthesis_view(settled)))
            return res

        # asyncio.gather, when this task is canceled (a Stop / shutdown), cancels every
        # child AND awaits its cancellation cleanup before propagating — the
        # `_GatheringFuture` resolves only once all children are done — so each child's
        # run-log close (status=canceled) lands inline, not stranded "running". Paired
        # with the loop canceling this dispatched fan (loop.py), a Stop tears the whole
        # tree down cleanly (test_cancelled_child_runlog_settles_inline_not_detached).
        return await asyncio.gather(
            *(_run_and_collect(i, plan, child) for i, (plan, child) in enumerate(minted))
        )

    async def _streams_together(self) -> bool:
        """Whether the route decodes several requests at once: a local engine that batches
        (an off-box provider, which only a test wires, is assumed to)."""
        provider, _model = await self._router.effective_spec(_CHILD_TASK)
        return provider != "local" or await self._router.active_engine() in _BATCHING_ENGINES

    async def _effective_max_parallel(self, requested: object) -> int:
        """How many children may run at once: the model's request clamped to MAX_PARALLEL, or
        1 on a local route whose engine does not batch. On the old single-GPU engine two
        children decoded at ~8 tok/s each against ~17-27 alone (2026-06-29), so parallel only
        pushed both past their wall clock. Gufo batches: four streams decode ~208 tok/s
        together against ~117 for one (GUFO_ENGINE_PLAN G0). The Pooled engine has never
        measured multi-user decode on Qwen4, so it stays serial until it does."""
        n = requested if isinstance(requested, int) and requested >= 1 else MAX_PARALLEL
        return min(n, MAX_PARALLEL) if await self._streams_together() else 1

    async def _run_child(
        self,
        ctx: ToolContext,
        owner_ctx: SessionContext,
        tree: TreeState,
        sem: asyncio.Semaphore,
        plan: _ChildPlan,
        child: AgentSessionInfo,  # pre-minted; its spawned-event was already emitted
    ) -> _ChildResult:
        persona, label, brief_text = plan.persona, plan.label, plan.brief_text
        # persona is validated ∈ SUBAGENT_PERSONAS, so agent_for never falls back to
        # the KB-capable curator here.
        profile = agent_for(persona)
        # Parent⊆child clamp: the child can hold at most the parent's effective tools,
        # intersected with its persona's allowlist. Passed as the child loop's
        # tools_allow and refused at dispatch.
        child_tools = effective_child_tools(profile.tools, ctx.agent_tools)
        child_depth = ctx.depth + 1
        async with sem:
            # Now actually running (the session was minted + announced up front): flip
            # this child from "queued" to its working phase.
            _emit(
                ctx,
                SubagentProgressEvent(
                    child_id=child.id,
                    phase=_PHASE.get(persona, "working"),
                    tree_spent=tree.spent,
                    tree_budget=tree.children_budget(),
                ),
            )
            # The child model's context window — the meter's denominator. Resolved once
            # per child (cheap, cached in the router) so its fill bar reads against the
            # same window the child actually runs with. Resolved BEFORE the run row exists:
            # this is a cancelable await, and a parent cancel landing on it after the row
            # was inserted (but before the guarding try/finally) used to strand the row
            # 'running' with 0 steps — exactly the zombie sub-agent the Runs surface showed.
            child_window = await self._router.context_window(
                _CHILD_TASK, slot_role=_CHILD_SLOT_ROLE
            )
            # Stamp the child's call the same way the parent turn stamps its own, so a
            # research fan's children are legible on the vitals detail surface instead
            # of appearing as unattributed rows under it (migration 0166). Resolved
            # here, alongside the window and BEFORE the run row exists, for the
            # cancellation reason above; it rides the INSERT rather than a second write.
            child_provider, child_model = await self._router.effective_spec(_CHILD_TASK)
            child_run = await self._runlog.start(
                owner_ctx,
                session_id=child.id,
                prompt_version=profile.version,
                kind="subagent",
                parent_run_id=ctx.run_id,
                call_stamp={
                    "provider": child_provider,
                    "model": child_model,
                    "reasoning_effort": plan.effort,
                    "context_window": child_window,
                    "persona": plan.persona,
                    "tools": sorted(child_tools) if child_tools is not None else None,
                    # The child's brief IS its instruction — the parent's own message is
                    # the wrong provenance for a row the parent spawned.
                    "user_message": plan.brief_text[:_STAMP_BRIEF_MAX],
                    "user_message_truncated": len(plan.brief_text) > _STAMP_BRIEF_MAX,
                    "label": plan.label,
                },
            )
            tally = StepTally(self._runlog.bound(owner_ctx, child_run))
            # Once the run row exists it MUST reach a terminal status. `finished` guards a
            # single settle; the try/finally below backstops every path — a cancel at any
            # await, a timeout, or a second cancel racing a terminal finish — so the row can
            # never be left 'running' (the boot/age reaper is the last-resort net beyond it).
            finished = False

            async def _settle(status: str, stop_reason: str) -> None:
                nonlocal finished
                if finished:
                    return
                # Inline (no shield): the only cancellation that reaches a settle here has
                # already been delivered and caught, so this await completes — mirroring the
                # /chat drive_turn finally. Suppressed so a write hiccup never masks the
                # outcome; `finished` flips only on a clean write, so the finally can retry.
                with contextlib.suppress(Exception):
                    await self._runlog.finish(
                        owner_ctx,
                        child_run,
                        status=status,
                        stop_reason=stop_reason,
                        step_count=tally.steps,
                        cost_tokens=tally.cost,
                    )
                    finished = True

            # The same model-gated canvas trio /chat, the prime and the task runner hide. A
            # spawned child runs under `agent.turn` with `agent_for(persona)`, so a jerv child
            # sends jerv's tool array — and without this it would send three MORE entries than
            # the primed prefix, diverging ~40 tokens into the tool block. For a persona whose
            # allowlist holds none of the trio this resolves to no provider at all, so it is
            # byte-identical there rather than merely harmless.
            # Imported here, not at module scope: `readtools` reaches back into this module,
            # and a top-level import closes the cycle at startup.
            from jbrain.agent.readtools import canvas_hidden_tools, compose_hidden_tools

            canvas_hidden = await canvas_hidden_tools(
                self._router, None, profile.tools or frozenset()
            )
            loop = AgentLoop(
                self._router,
                self._registry,
                recorder=tally,  # type: ignore[arg-type]
                hidden_tools_provider=compose_hidden_tools(canvas_hidden),
                # The step cap scales with the child's effort (a high-effort research
                # child gets a long chain to search/read/synthesize); the wall-clock and
                # token caps are generous backstops above it.
                guardrails=Guardrails(
                    max_steps=child_steps_for(plan.effort),
                    max_cost_tokens=CHILD_MAX_COST_TOKENS,
                ),
                slot_role=_CHILD_SLOT_ROLE,
            )
            child_read_ctx = read_context(owner_ctx.principal_id, ())
            conversation = [
                UserMessage(text=now_block(ctx.timezone)),
                UserMessage(text=brief_text),
            ]

            def _on_step(step: int, _cost: int) -> None:
                # Live per-step progress so the UI's budget meter + step count move while
                # the child works (Wave S2 follow-up).
                _emit(
                    ctx,
                    SubagentProgressEvent(
                        child_id=child.id,
                        phase=_PHASE.get(persona, "working"),
                        step=step,
                        tree_spent=tree.spent,
                        tree_budget=tree.children_budget(),
                    ),
                )

            def _on_text(text: str) -> None:
                # Forward the child's live answer tokens onto the parent stream so the fan
                # row shows it writing in real time (Wave S3 follow-up).
                _emit(ctx, SubagentDeltaEvent(child_id=child.id, channel="answer", text=text))

            def _on_reasoning(text: str) -> None:
                _emit(ctx, SubagentDeltaEvent(child_id=child.id, channel="reasoning", text=text))

            def _on_usage(inp: int, out: int) -> None:
                # The child's live context fill, forwarded as the fan row's context meter
                # (the non-streaming twin of the parent turn's usage event).
                _emit(
                    ctx,
                    SubagentUsageEvent(
                        child_id=child.id, used=inp + out, context_window=child_window
                    ),
                )

            def _on_tool(name: str, args: dict, ok: bool) -> None:
                # Forward the child's tool step so the fan frame shows its work as a live
                # "Worked" list (the query / url it used, like the main step rows).
                _emit(
                    ctx,
                    SubagentToolEvent(
                        child_id=child.id, name=name, arg=_tool_arg(name, args), ok=ok
                    ),
                )

            # Bound each child by whichever deadline is sooner, so a runaway fan can't
            # outlive TREE_WALL_CLOCK_S (a stalled fan hammering blocked sites otherwise
            # ran on to the per-child cap × batches).
            # Computed before the try so it's always bound for the timeout handler below.
            _tree_left = tree.seconds_left()
            child_timeout = CHILD_WALL_CLOCK_S
            if _tree_left is not None:
                child_timeout = min(CHILD_WALL_CLOCK_S, _tree_left)
            try:
                result = await asyncio.wait_for(
                    loop.run(
                        session=child_read_ctx,
                        scopes=(),
                        conversation=conversation,
                        timezone=ctx.timezone,
                        system=profile.prompt,
                        agent_session_id=child.id,
                        tools_allow=child_tools,
                        depth=child_depth,
                        tree=tree,
                        run_id=child_run,
                        on_step=_on_step,
                        # Stream the child's live answer/reasoning/tool steps to the fan.
                        on_text=_on_text,
                        on_reasoning=_on_reasoning,
                        on_tool=_on_tool,
                        on_usage=_on_usage,
                        # The spawner's per-child reasoning effort (the router drops it
                        # for a non-reasoning child model).
                        reasoning_effort=plan.effort,
                        # On step exhaustion, synthesize a final answer from what was
                        # gathered rather than returning an empty "(no answer)".
                        force_final_answer=True,
                        # The child starts from the parent's provenance set, not from the
                        # brief: the brief is the parent MODEL's text, so an address it
                        # invented there must not become fetchable by being handed down. A
                        # parent with no set leaves the child to seed from its own
                        # conversation.
                        seen_sites=ctx.seen_sites,
                    ),
                    timeout=child_timeout,
                )
                # Settle the row done the moment the loop returns cleanly, INSIDE the try so
                # the finally below sees it settled — and so a cancel racing this write lands
                # in the canceled arm rather than stranding the row.
                await _settle("done", result.stop_reason)
            except asyncio.CancelledError:
                # A parent cancel cascades into the fan; mark the run best-effort and
                # let the cancellation propagate (it must not be swallowed).
                await _settle("error", "cancelled")
                raise
            except TimeoutError:
                # The per-child wall-clock fired (wait_for canceled the run). One slow
                # child must not stall the fan — degrade it and move on.
                secs = int(child_timeout)
                await _settle("error", "timeout")
                _emit(
                    ctx,
                    SubagentDoneEvent(
                        child_id=child.id,
                        ok=False,
                        stop_reason="timeout",
                        summary=f"(timed out after {secs}s — no answer)",
                        tree_spent=tree.spent,
                        tree_budget=tree.children_budget(),
                    ),
                )
                timeout_summary = f"(timed out after {secs}s — no answer)"
                await self._persist_child(
                    owner_ctx, child.id, child_run, brief_text, timeout_summary
                )
                return _ChildResult(label, persona, timeout_summary, ok=False, session_id=child.id)
            except Exception as exc:  # noqa: BLE001 — a child failure degrades, not crashes
                log.warning("subagent.child_failed", persona=persona, label=label, error=repr(exc))
                await _settle("error", "error")
                _emit(
                    ctx,
                    SubagentDoneEvent(
                        child_id=child.id,
                        ok=False,
                        stop_reason="error",
                        summary=f"ERROR: {exc}",
                        tree_spent=tree.spent,
                        tree_budget=tree.children_budget(),
                    ),
                )
                await self._persist_child(
                    owner_ctx, child.id, child_run, brief_text, f"ERROR: {exc}"
                )
                return _ChildResult(label, persona, f"ERROR: {exc}", ok=False, session_id=child.id)
            finally:
                # Backstop: any await above canceled before reaching a terminal settle (or a
                # second cancel racing one) still closes the row here — inline, since the
                # cancellation was already delivered. The boot/age reaper is the net beyond it.
                if not finished:
                    await _settle("error", "stranded")
            # A child is a success only if it produced a substantive answer. A clean
            # `end_turn`, or a step/budget-limited stop that still SYNTHESIZED an answer
            # (force_final_answer / a budget-cut partial), counts — it's real, just
            # partial. An empty answer or too_many_errors is degraded, surfaced as
            # [FAILED] so the parent doesn't synthesize over an empty block. (AgentResult
            # never carries stop_reason="error"; an exception-failed child returns above.)
            text = result.text.strip()
            # `max_tokens` joins both lists as a CAP, not a fault. It is the provider's
            # output ceiling doing what the step and cost caps do — cutting a child that
            # was still producing — so a length-cut child that nonetheless synthesized a
            # real answer is complete-but-deep like a budget-cut one, and only a
            # length-cut child with NO text is truncated. `agent/loop._round_stop` started
            # reporting it here rather than laundering it into `end_turn`; without this
            # line that fix would have turned every usable length-cut child red.
            _clean_stops = (
                "end_turn",
                "budget",
                "tree_budget_exhausted",
                "max_steps",
                "max_tokens",
            )
            hit_cap = result.stop_reason in (
                "budget",
                "tree_budget_exhausted",
                "max_steps",
                "max_tokens",
            )
            ok = bool(text) and result.stop_reason in _clean_stops
            # "Truncated" (the synthesis card's red ✕) is reserved for a child a cap cut
            # off WITHOUT a usable answer. A capped child that still synthesized a real
            # forced-final answer is complete-but-deep, not truncated — so the card stops
            # crying wolf over good research (the common case now the loop soft-lands
            # before the cap). The parent reads the answer as complete.
            truncated = hit_cap and not text
            summary = text if text else f"(no answer; stopped: {result.stop_reason})"
            _emit(
                ctx,
                SubagentDoneEvent(
                    child_id=child.id,
                    ok=ok,
                    stop_reason=result.stop_reason,
                    summary=summary,
                    tree_spent=tree.spent,
                    tree_budget=tree.children_budget(),
                ),
            )
            await self._persist_child(
                owner_ctx,
                child.id,
                child_run,
                brief_text,
                summary,
                tool_steps=list(result.tool_steps),
                reasoning=result.reasoning,
            )
            return _ChildResult(
                label,
                persona,
                summary,
                ok=ok,
                session_id=child.id,
                truncated=truncated,
                # The real URLs the child reached — the favicon citation targets, carried
                # up so the parent can keep them tied to the findings (see field doc).
                web_sources=tuple(result.web_sources),
            )

    async def _persist_child(
        self,
        owner_ctx: SessionContext,
        child_id: str,
        run_id: str,
        brief: str,
        answer: str,
        *,
        tool_steps: list[dict] | None = None,
        reasoning: str = "",
    ) -> None:
        """Record the child's brief→answer AND its tool steps + reasoning to its own
        transcript, so opening the child in the sessions rail replays its full work — the
        "Worked" list and thinking, not just the answer — and the trace is readable in debug
        SQL. The child loop folds each step into the same persisted shape the streamed parent
        turn uses (`AgentResult.tool_steps`), so it replays through the identical `fromTurn`
        hydration. Gated on a configured store (headless/test callers may omit it) and
        best-effort — a write failure never breaks the fan."""
        if self._transcript is None:
            return
        with contextlib.suppress(Exception):
            await self._transcript.record_exchange(
                owner_ctx,
                session_id=child_id,
                run_id=run_id,
                user_text=brief,
                assistant_text=answer,
                tools=tool_steps or [],
                reasoning=reasoning,
            )


def _observation(results: list[_ChildResult]) -> str:
    """Fold the fan's summaries into one observation for the parent to synthesize —
    stable label order, each child framed as data. A failure is surfaced ([FAILED])."""
    failed = sum(1 for r in results if not r.ok)
    header = f"Sub-agent results — {len(results)} ran" + (f", {failed} failed" if failed else "")
    blocks = []
    for r in results:
        tag = "" if r.ok else " [FAILED]"
        blocks.append(f"## {r.label} ({r.persona}){tag}\n{r.summary}".rstrip())
    return header + "\n\n" + "\n\n".join(blocks)


def _synthesis_view(results: list[_ChildResult]) -> ViewPayload:
    """The registered `subagent_synthesis` tool-view (DESIGN.md): the fan result as a
    neutral structured card — a per-child roster (label, persona, ok, summary) plus a
    ran/failed roll-up — composed by the PWA from the standard primitives, never a
    bespoke panel. Data-only (the model authors nothing here)."""
    return ViewPayload(
        view="subagent_synthesis",
        data={
            "ran": len(results),
            "failed": sum(1 for r in results if not r.ok),
            # Any child cut off on budget makes the whole synthesis partial — the card
            # renders the "research truncated" variant (M7).
            "truncated": any(r.truncated for r in results),
            "children": [
                {
                    "label": r.label,
                    "persona": r.persona,
                    "ok": r.ok,
                    "summary": r.summary,
                    # The child's session id, so the card row can open the sub-agent's
                    # own session (its full transcript) on tap.
                    "session_id": r.session_id,
                }
                for r in results
            ],
        },
    )


class SpawnRef:
    """Late-bound handler for the `spawn_subagent` tool. The handler must reference
    the SpawnService, which in turn needs the very registry being built (it launches
    children on it) — so the registry is built first, then `service` is set. The
    handler only runs at request time, long after build, so the ref is always bound
    by then; an unbound ref (no router configured) refuses cleanly."""

    def __init__(self) -> None:
        self.service: SpawnService | None = None

    async def __call__(self, args: dict, ctx: ToolContext) -> str:
        if self.service is None:
            return _refuse("sub-agent spawning is not available in this configuration.")
        return await self.service.spawn_fan(ctx, args)

    async def wait(self, args: dict, ctx: ToolContext) -> str:
        """The `wait_subagents` handler, bound through the same late ref."""
        if self.service is None:
            return "No helpers were started in this turn, so there is nothing to wait for."
        return await self.service.wait_helpers(ctx, args)
