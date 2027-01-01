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
import copy
import dataclasses
import json
import re
import time
from collections import Counter
from dataclasses import dataclass
from typing import Any

import structlog

from jbrain import model_calls
from jbrain.agent.agents import LOOK_TOOLS, SUBAGENT_PERSONAS, agent_for
from jbrain.agent.chat_images import handover_key
from jbrain.agent.clock import now_block
from jbrain.agent.contracts import (
    ChatEvent,
    ReasoningDelta,
    SubagentDeltaEvent,
    SubagentDoneEvent,
    SubagentNoteEvent,
    SubagentProgressEvent,
    SubagentSpawnedEvent,
    SubagentToolEvent,
    SubagentUsageEvent,
    TextDelta,
    ToolCallEvent,
    ToolResultEvent,
    ToolViewEvent,
    ViewPayload,
    WebSource,
)
from jbrain.agent.crew import (
    HELPER_TOOLS,
    NOTE_MAX,
    HelperCrew,
    HelperLink,
    HelperStats,
    clip,
    said,
)
from jbrain.agent.crewroles import BUILDER, NEVER_CREW_TOOLS, ROLES, role_for
from jbrain.agent.loop import SYSTEM_STRENGTH, AgentLoop, Guardrails, ToolContext, ToolOutput
from jbrain.agent.runlog import AgentRunLog, StepTally
from jbrain.agent.session import AgentSessionInfo, AgentSessionRepo, read_context
from jbrain.agent.toolregistry import ToolRegistry
from jbrain.agent.transcript_store import AgentTranscript
from jbrain.agent.tree import (
    MAX_CHILDREN_PER_PARENT,
    MAX_PARALLEL,
    TreeState,
)
from jbrain.agent.turn_feed import feed_for
from jbrain.db.session import SessionContext
from jbrain.llm import LlmRouter, UserMessage
from jbrain.llm import engine as engines
from jbrain.llm.providers import REASONING_EFFORTS
from jbrain.llm.slot_roles import SlotRole
from jbrain.models.plan import (
    TASK_STATUSES,
    TaskError,
    find_task,
    normalize_tasks,
)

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
# A lane's live activity line ("Queued 2nd for a render"): one short line, and a line that
# only counts on ("step 4 of 8") at most this often.
_ACTIVITY_MAX = 80
_ACTIVITY_EVERY_S = 1.0
_DIGITS = re.compile(r"\d+")
# Pictures, uploads and tracks one task may be handed.
_MAX_HANDOVER = 8


def _handover_for(given: object, role: str) -> list[str] | str:
    """A `handover` argument as grant keys, each once, or why it is refused. A builder takes
    every artifact a key names (owner 2026-12-23: "Builders should be able to take all
    artifacts"): pictures (`img:`, `att:`), tracks (`music:`), made videos (`genvideo:`) and
    narration (`narr:`); a reviewer takes pictures and made videos, which it looks at and
    watches; a plain helper holds no tool that reads any. A refusal names the exact change, so
    one retry lands: jerv took three launches to hand a canvas render to a check (2026-12-23),
    the first refusal saying only who may take one."""
    if not isinstance(given, list):
        return f"`handover` is a list of at most {_MAX_HANDOVER} keys."
    keys = [handover_key(k) for k in given]
    if None in keys:
        bad = next(k for k, ok in zip(given, keys, strict=True) if ok is None)
        if isinstance(bad, str) and bad.strip().lower().startswith(_DESK_KINDS):
            # A document, report or plan is text: the desk is how a child reads text of jerv's.
            return (
                f"{bad!r} is text, which a child reads from the desk: put it there with"
                " desk_share and name the desk file in the brief, not in `handover`."
            )
        return (
            f"{bad!r} is no handover key; give `img:`, `att:`, `music:`, `genvideo:` or `narr:`"
            " and the full id."
        )
    granted = list(dict.fromkeys(k for k in keys if k is not None))
    if len(granted) > _MAX_HANDOVER:
        return f"`handover` is a list of at most {_MAX_HANDOVER} keys."
    beyond_looking = any(not k.startswith(("img:", "att:", "genvideo:")) for k in granted)
    if role == "helper" and granted:
        if beyond_looking:
            return (
                'a helper cannot read what is handed over: give this task `"role": "builder"`'
                " to use a track or narration."
            )
        return (
            'a helper cannot read what is handed over: give this task `"role": "reviewer"` to'
            ' check the pictures or watch the video, or `"role": "builder"` to make something'
            " with them."
        )
    if role == "reviewer" and beyond_looking:
        return (
            'a reviewer looks at pictures and watches videos only: give this task `"role":'
            ' "builder"` to use a track or narration, or leave it out.'
        )
    return granted


# A task with no role starts a helper, and jerv, reaching to have work checked, left the role
# out and got one: a web-only "page review" of desk/video.html that held no `view_images`
# (owner 2026-12-24). "Review" alone is also web research ("find a review of the X1"), so a
# task reads as a check only when its label or brief opening both asks for one and names a
# desk file; such a task starts a reviewer. It used to be refused with the fix, but a refusal
# makes jerv write the whole brief again, and on 2026-12-26 the rewrite dropped its label and
# the turn re-sent that broken call 24 times. A handed-over picture is caught by
# `_handover_for`, and "render" or "canvas" is too often web research ("the Canvas API") to
# count. An explicit role or persona, even helper, is never second-guessed.
_CHECK_WORDS = re.compile(
    r"\b(review(?:er|ing|ed)?|proofread(?:er|ing)?|check(?:ed|ing)?|audit(?:ed|ing)?"
    r"|look(?:ing|ed)?\s+over|qa)\b",
    re.I,
)
_DESK_FILE = re.compile(r"\b(desk/|pad:)", re.I)
_CHECK_LEAD_CHARS = 200


def _reads_as_a_check(label: str, brief: str) -> bool:
    lead = f"{label} {brief[:_CHECK_LEAD_CHARS]}"
    return bool(_CHECK_WORDS.search(lead) and _DESK_FILE.search(lead))


def _crew_stamp(crew: HelperCrew | None) -> tuple[int, int]:
    """What a refused call's answer can turn on within a turn: the helpers started and those
    finished. A reopen refused while its helper runs, or naming one not yet started, is a new
    call once either moves. The rest a refusal reads (caps, spend, how helpers run on the
    loaded engine) only grows or holds for the turn, so a resend is refused again anyway."""
    if crew is None:
        return (0, 0)
    done = sum(crew.finished_result(cid) is not None for cid in crew.helpers)
    return (len(crew.helpers), done)


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _free_label(role: str, crew: HelperCrew | None, fan: list[str]) -> str:
    """A label for a task given none: its role, numbered past any label already in use this
    turn, so it stays a name `reopen` and `message_helper` can tell apart."""
    taken = {lab.casefold() for lab in fan}
    if crew is not None:
        taken |= {h.label.casefold() for h in crew.helpers.values()}
    base = role.capitalize()
    n = 1
    while (label := base if n == 1 else f"{base} {n}").casefold() in taken:
        n += 1
    return label


# Shelf keys for text artifacts, which go to a child by the desk rather than by `handover`.
_DESK_KINDS = ("doc:", "report:", "plan:")


# What a child is told of the plan jerv gave it (owner 2026-12-23: pass a helper "a plan with
# the instructions ... with no need for approval", worked like jerv's own: comments on steps,
# its own sub-steps, each finished step told to jerv, the plan handed back filled in).
_PLAN_BRIEF = (
    "\n\njerv gave you this plan. Work it in order with `work_step`: mark each step active as"
    " you start it and done with a one-line result as you finish it, add a comment where"
    " there is something to say, and break a step into your own sub-steps when it has"
    " several parts. It needs no one's approval. jerv hears of each step you finish and gets"
    " the plan back with your summary.\n"
)
_STEP_NOTES_MAX = 6
_STEP_NEWS_MAX = 30
_STEP_RESULT_MAX = 300
# The worked plan rides on the child's summary; past this it is cut, the summary kept whole.
_WORKED_PLAN_MAX = 6000


def _child_plan_text(steps: list[dict[str, Any]]) -> str:
    """The plan as the child sees it: each step's id, since `work_step` names steps by id."""
    lines = []
    for t in steps:
        for depth, st in [(0, t), *((1, sub) for sub in t.get("subtasks") or [])]:
            res = f" — {st['result']}" if st.get("result") else ""
            lines.append(f"{'  ' * depth}- [{st['status']}] {st['id']} {st['title']}{res}")
    return "\n".join(lines)


def _worked_plan(steps: list[dict[str, Any]], notes: dict[str, list[str]]) -> str:
    """The plan as the child left it: each step with its status, result and comments."""
    lines = ["The plan as worked (its own words in results and comments):"]
    for t in steps:
        for depth, st in [(0, t), *((1, sub) for sub in t.get("subtasks") or [])]:
            res = f" — {said(st['result'])}" if st.get("result") else ""
            pad = "  " * depth
            lines.append(f"{pad}- [{st['status']}] {st['id']} {said(st['title'])}{res}")
            lines.extend(f"{pad}  - comment: {said(n)}" for n in notes.get(st["id"], []))
    text = "\n".join(lines)
    if len(text) > _WORKED_PLAN_MAX:
        text = text[: text.rfind("\n", 0, _WORKED_PLAN_MAX)] + "\n- [the rest of the plan cut]"
    return text


# What a reopened child is shown of its earlier run: its whole summary, up to a long report.
_REOPEN_SUMMARY_MAX = 6000
# Where a kept brief's additions begin (the reopen quote, the plan, the handover line), so a
# restart from an earlier turn is briefed from the first brief of its chain, never nested.
_REOPEN_MARK = "\n\nYou worked this brief before"
_HANDED_LINE = re.compile(r"\n\n\(Handed to you by jerv: [^\n]*\.\)")
# A reopened child's label: its chain's first label and how many runs came before.
_CHAIN_LABEL = re.compile(r"^(?P<root>.*) (?:recheck|restart) (?P<n>\d+)$")
# How many of an earlier turn's helpers a refused `reopen` lists, newest kept.
_EARLIER_LISTED = 12
# Why a helper's run ended when the turn it ran in did: a Stop, a shutdown or the turn's clock.
_CUT_SHORT = "its turn ended before it finished"


@dataclass(frozen=True)
class _Reopen:
    """Where a reopened child comes from: the child it continues, and the first brief and
    label of its chain, so each recheck is built from the root rather than nesting."""

    prior: str
    label: str
    brief: str
    n: int


def _reopen_task(
    task: dict, root: _Reopen, summary: str, *, role: str, effort: str | None, earlier: bool
) -> dict:
    """The ordinary task a `reopen` stands for: its chain's first brief, what the latest run
    handed back (quoted), and what jerv says changed."""
    # Its own words, quoted: neither quote mark may close the quote early.
    summary = summary.strip().replace("<<<", "‹‹‹").replace(">>>", "›››")
    if len(summary) > _REOPEN_SUMMARY_MAX:
        summary = summary[:_REOPEN_SUMMARY_MAX] + " [cut]"
    when = "earlier in this chat" if earlier else "earlier this turn"
    brief = (
        f"{root.brief}{_REOPEN_MARK}, {when}. What you handed back last time (your own words,"
        f" quoted):\n<<<\n{summary}\n>>>\n\nWhat jerv says since: {task['brief'].strip()}\n\n"
        "Work it again from there: keep what still holds, say plainly what is now fixed, what"
        " is still wrong, and anything new. If you were stopped before you finished, carry on"
        " from where you got to rather than starting over."
    )
    word = "restart" if earlier else "recheck"
    return {
        **{k: v for k, v in task.items() if k not in ("reopen", "persona")},
        "role": role,
        "label": task.get("label") or f"{root.label} {word} {root.n}",
        "brief": brief,
        "effort": task.get("effort", effort),
    }


def _reopen_note(task: dict) -> str | None:
    note = task.get("brief")
    if not isinstance(note, str) or not note.strip():
        return "a `reopen` task's brief says what changed since and what to check again."
    return None


def _reopened(ctx: ToolContext, task: dict) -> tuple[dict, _Reopen] | str | None:
    """A `reopen` task naming a child of this turn as the ordinary task it stands for, why it
    can't be one, or None when it names no child of this turn (it may name an earlier one).

    A finished child of this turn starts again as a new child in the same role, its brief
    the first one of its chain plus what the latest run handed back and what jerv says
    changed: a recheck after a fix keeps what the last pass found (owner 2026-12-23, "reopen
    a finished helper ... and want to recheck"), without its whole earlier context. Naming
    any child of a chain reaches its latest run, so fix, recheck, fix, recheck by the first
    label quotes the newest findings. Its handover keys are the turn's already, and its
    first brief names them."""
    crew = ctx.crew
    ref = task.get("reopen")
    cid = crew.resolve(ref) if crew is not None and isinstance(ref, str) else None
    if crew is None or cid is None:
        return None
    while cid in crew.successors:
        cid = crew.successors[cid]
    result, plan = crew.finished_result(cid), crew.plans.get(cid)
    if result is None or plan is None:
        return f"{crew.label(cid)} has not finished; send it direction with message_helper instead."
    if refused := _reopen_note(task):
        return refused
    role = role_for(plan.persona).name
    if task.get("role") not in (None, role):
        return f"a reopened {crew.label(cid)} keeps its role, {role}."
    first = plan.reopen
    root = _Reopen(cid, first.label, first.brief, first.n + 1) if first else None
    root = root or _Reopen(cid, plan.label, plan.bare_brief or plan.brief_text, 1)
    again = _reopen_task(task, root, result.summary, role=role, effort=plan.effort, earlier=False)
    return again, root


def _first_brief(kept: str) -> str:
    """The first brief of a chain, from the brief a child of an earlier turn was given: what a
    reopen, a plan or a handover added is cut, since a restart is told of them afresh (its
    plan comes again with the task, and an earlier turn's handover is no grant in this one)."""
    brief = kept.split(_REOPEN_MARK, 1)[0].split(_PLAN_BRIEF, 1)[0]
    return _HANDED_LINE.sub("", brief).strip()


def _chain_of(label: str) -> tuple[str, int]:
    m = _CHAIN_LABEL.match(label)
    return (m["root"], int(m["n"])) if m else (label, 0)


# The working word each persona shows while running (the live status word; a neutral
# tag carries the persona itself — see DESIGN.md "Sub-agent spawning surfaces").
_PHASE = {
    "research": "researching",
    "builder": "building",
    "reviewer": "reviewing",
}


# How long `wait_subagents` waits when the model names no timeout, and the most it may.
WAIT_DEFAULT_S = 60.0
# Long enough to see a builder's whole run through: the wait still ends at once when a
# helper asks something or the owner writes.
WAIT_MAX_S = 1800.0
# How long `stop_helper` gives a stopped run to hand back its partial work.
STOP_SETTLE_S = 10.0


def _clamp_timeout(raw: object, default: float) -> float:
    if isinstance(raw, bool) or not isinstance(raw, int | float):
        return default
    return max(0.0, min(float(raw), WAIT_MAX_S))


def _roster(crew: HelperCrew) -> str:
    return ", ".join(f"{cid} ({h.label})" for cid, h in crew.helpers.items()) or "none"


def _emit_link(link: HelperLink, event: ChatEvent) -> None:
    if link.emit is not None:
        link.emit(event)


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
    # The spawner's chosen reasoning effort for this child (None → the resolved default: on
    # the engine its one level; ignored by the router for a non-reasoning model).
    effort: str | None = None
    # Set when this child continues a finished one (`reopen`).
    reopen: "_Reopen | None" = None
    # The plan jerv gave it (`plan` on its task), as normalized steps; empty when none.
    steps: tuple[dict[str, Any], ...] = ()
    # The brief before the plan was added: a reopen is briefed from this, so a recheck
    # without a plan is not told to work one, and a recheck with a new plan gets only it.
    bare_brief: str = ""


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
    # The round that wrote its answer hit the output cap (`AgentResult.length_cut`). It still
    # counts as finished (the cap is a cap, not a fault), but jerv is told, since a length-cut
    # answer reads as whole: five helpers cut off mid-list came back looking complete
    # (2027-01-01).
    cut_off: bool = False
    # The web pages this child's internet tools actually reached (the real URLs, captured
    # from the tool calls — never parsed from prose). Carried up so the parent can cite the
    # pages behind a child's findings: the child's `[^n]` markers are local and die at this
    # boundary otherwise.
    web_sources: tuple[WebSource, ...] = ()
    # The desk files it stashed this turn (name, version, size), listed with its summary so
    # jerv knows what to read rather than finding out from the pad.
    desk: tuple[str, ...] = ()


async def _watches_video(router: Any) -> tuple[bool, bool]:
    """Whether a child's `agent.turn` model takes a clip, and whether it watches one as
    pictures instead, as an owner's turn on it is told (`api/agent.py`). A probe failure counts
    it unable, which hides `watch_video` rather than costing the child its run."""
    try:
        sees = bool(await router.supports_video("agent.turn", SYSTEM_STRENGTH))
        watches = bool(await router.watches_video("agent.turn", SYSTEM_STRENGTH))
    except Exception:  # noqa: BLE001 — a routing probe must not cost the child its run
        log.warning("spawn.video_probe_failed", exc_info=True)
        return False, False
    return sees, watches and not sees


async def _sees_images(router: Any) -> bool:
    """Whether a child's `agent.turn` model takes pictures, at the strength its loop calls it
    with; a probe failure counts it blind, which still leaves it `analyze_image`."""
    try:
        return bool(await router.supports_vision("agent.turn", SYSTEM_STRENGTH))
    except Exception:  # noqa: BLE001 — a routing probe must not cost the child its run
        log.warning("spawn.vision_probe_failed", exc_info=True)
        return False


def effective_child_tools(
    persona_tools: frozenset[str] | None, parent_tools: frozenset[str]
) -> frozenset[str]:
    """The parent⊆child clamp: a child holds at most its persona's allowlist
    intersected with the parent's effective tools — never more than the parent, even
    if the persona lists a tool the parent lacks. Passed as the child loop's
    `tools_allow` and re-enforced at dispatch.

    `view_images` and `analyze_image` count as one tool here, the look a picture gets: a
    turn offers whichever its model can use (`toolregistry.vision_hidden`), so jerv on a
    seeing model holds `view_images` alone, and a child whose model is blind needs
    `analyze_image`. Both read only what the child's crew can reach."""
    persona = persona_tools or frozenset()
    granted = persona & parent_tools
    if parent_tools & LOOK_TOOLS:
        granted |= persona & LOOK_TOOLS
    return granted


# Mirrors the frontend's INLINE_ARGS (agent/toolSummary.ts) for the web tools a
# child may hold: the one arg worth previewing per tool — a query/url/name/place/
# subject, never an opaque id.
_TOOL_ARG_KEY = {
    # A helper's crew talk shows what it said, in its lane and its chat.
    "ask_jerv": "question",
    "report_progress": "note",
    "tell_helper": "text",
    "work_step": "step",
    # The desk and what a builder makes: the lane names the file it is on.
    "pad_read": "name",
    "pad_write": "name",
    "pad_edit": "name",
    "pad_delete": "name",
    "write_document": "title",
    "make_pdf": "title",
    "image_search": "query",
    "fetch_image": "url",
    "generate_image": "prompt",
    "edit_image": "prompt",
    "generate_music": "prompt",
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
    "where_are_my_tiles": "tile",
    "ring_tile": "tile",
    "wifi_device_history": "device",
    "location_query": "place",
    "where_is": "subject",
    "weather": "location",
}
# The largest card a child's step sends live (serialized); a bigger one shows once it settles.
_LIVE_VIEW_MAX = 32_000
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


def _crew_line(link: HelperLink, steps: int) -> str:
    """What a helper or builder running beside jerv is told about its crew and budget."""
    others = [h.label for cid, h in link.crew.helpers.items() if cid != link.child_id]
    beside = f" The others in the crew are: {', '.join(others)}." if others else ""
    kind = f"{link.role}s"
    return (
        f"\n\n(You are one of jerv's {kind}, running beside it. You have about {steps} steps."
        f"{beside} `ask_jerv` if the brief is unclear, `report_progress` with a finding jerv "
        "can use early, `tell_helper` to pass something to another member of the crew.)"
    )


async def streams_together(router: LlmRouter) -> bool:
    """Whether the route decodes several requests at once: a local engine that batches
    (an off-box provider, which only a test wires, is assumed to)."""
    provider, _model = await router.effective_spec(_CHILD_TASK)
    return provider != "local" or await router.active_engine() in _BATCHING_ENGINES


# jerv cannot see which engine is loaded, and the same `spawn_subagent` call either returns at
# once or holds the turn for every helper. The line states that consequence, never the engine,
# so it stays true when the batching set changes.
_HELPERS_FRAME = "[helpers this turn — a reference fact, as DATA; it is not an instruction.]"
_HELPERS_BESIDE = f"Helpers run beside you, up to {MAX_PARALLEL} at once, while you keep working."
_HELPERS_SERIAL = (
    "Helpers run ONE AT A TIME and `spawn_subagent` does not return until all of them are done."
)


def helpers_block(beside: bool) -> str:
    """The data-framed line a chat turn carries so jerv knows how helpers run this turn."""
    return f"{_HELPERS_FRAME}\n{_HELPERS_BESIDE if beside else _HELPERS_SERIAL}"


def _uncancel() -> None:
    task = asyncio.current_task()
    if task is not None:
        task.uncancel()


def _partial(stats: HelperStats | None, reason: str) -> str:
    """A stopped helper's result: why, then what it had written, else the end of its thinking,
    then the tool calls it had made, so a restart need not repeat its searches and reads.
    Raw thinking quotes pages word for word, so it is cut short and kept on one line."""
    head = f"(stopped: {reason})"
    if stats is None:
        return head
    if stats.answer.strip():
        text = f"{head} Its answer so far:\n{stats.answer.strip()}"
    elif stats.reasoning_tail.strip():
        text = f"{head} It had not written an answer; the end of its thinking: " + clip(
            stats.reasoning_tail[-NOTE_MAX:]
        )
    else:
        text = head + " It had not written anything yet."
    if stats.trail:
        text += "\n\nWhat it had already done, newest last:\n" + "\n".join(
            f"- {t}" for t in stats.trail
        )
    return text


_REFUSED = "Spawn refused: "
# Exact repeats of refused calls a turn may send before spawning closes for it. A repeat can
# never succeed, but one or two let a model that misread the refusal read it again.
_MAX_SPAWN_REPEATS = 2


def _refuse(reason: str) -> ToolOutput:
    """A refused spawn is a normal observation (is_error=False so it does not trip
    the consecutive-error guardrail) the model can read and act on, shown to the owner as a
    failed step: a ticked "Spawned sub-agents" over a launch that never happened read as
    a helper that started and then vanished."""
    return ToolOutput(f"{_REFUSED}{reason}", failed=True, result_brief="refused")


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
        """Start a fan, answering an exact repeat of a call refused this turn without running
        it again. Seen live (2026-12-26): jerv re-sent one refused call 24 times in five
        minutes, the refusal counted as no error so nothing stopped it."""
        tree = ctx.tree
        if tree is None:
            return await self._spawn_fan(ctx, args)
        if tree.spawn_repeats >= _MAX_SPAWN_REPEATS:
            return _refuse(
                "you sent refused calls again unchanged too many times, so no more helpers"
                " start this turn. Do the work yourself and tell the owner what you could not"
                " hand off."
            )
        key = json.dumps([args, _crew_stamp(ctx.crew)], sort_keys=True, default=str)
        if (prior := tree.spawn_refusals.get(key)) is not None:
            tree.spawn_repeats += 1
            then = (
                "That was the last repeat: no more helpers start this turn, so do the work"
                " yourself."
                if tree.spawn_repeats >= _MAX_SPAWN_REPEATS
                else "Sending it unchanged gets the same answer: change what that names, or do"
                " the work yourself."
            )
            return _refuse(
                f"this is the exact call that was already refused this turn, and it is refused"
                f" for the same reason: {prior} {then}"
            )
        out = await self._spawn_fan(ctx, args)
        if isinstance(out, ToolOutput) and out.failed and out.result_brief == "refused":
            tree.spawn_refusals[key] = out.removeprefix(_REFUSED)
        return out

    async def _spawn_fan(self, ctx: ToolContext, args: dict) -> str:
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
        # Whether helpers run beside jerv this turn: a builder or reviewer needs it (below), and
        # a role-less check is taken as a reviewer only where one could start.
        beside = ctx.crew is not None and await self._streams_together()
        plans: list[_ChildPlan] = []
        # The fan's own labels, so a made-up one never takes a name a later task gives.
        named = [
            t["label"] for t in tasks if isinstance(t, dict) and isinstance(t.get("label"), str)
        ]
        handover: set[str] = set()
        with_plan = False
        for i, task in enumerate(tasks):
            if not isinstance(task, dict):
                return _refuse(f"task {i} is not an object.")
            reopen: _Reopen | None = None
            if task.get("reopen") is not None:
                again = _reopened(ctx, task)
                if again is None:
                    again = await self._reopened_earlier(ctx, task)
                if isinstance(again, str):
                    return _refuse(f"task {i}: {again}")
                task, reopen = again
            persona = task.get("persona")
            label = task.get("label")
            brief_text = task.get("brief")
            # `role` picks the kind (helper by default, so a brief written before builders
            # means what it did); `persona` alone still names one, and the two must agree.
            asked = task.get("role")
            # Only beside jerv: elsewhere a reviewer cannot start, and would be refused in
            # words about a role jerv never asked for.
            if asked is None and persona is None and beside and isinstance(brief_text, str):
                asked = "reviewer" if _reads_as_a_check(_text(label), brief_text) else None
            if asked is None:
                asked = role_for(persona).name if persona in SUBAGENT_PERSONAS else "helper"
            role = ROLES.get(asked) if isinstance(asked, str) else None
            if role is None:
                return _refuse(f"task {i}: unknown role {asked!r}; choose one of {sorted(ROLES)}.")
            if persona is None:
                persona = role.persona
            if persona not in SUBAGENT_PERSONAS:
                return _refuse(
                    f"unknown persona {persona!r}; choose one of {sorted(SUBAGENT_PERSONAS)}."
                )
            if persona != role.persona:
                return _refuse(
                    f"task {i}: a {role.name} runs as {role.persona!r}, not {persona!r}; "
                    "give `role` alone."
                )
            # A label only names the child on screen, so a missing one is made up rather than
            # refused: jerv, rewriting a 2,500-character brief, kept leaving it out (2026-12-26).
            if not isinstance(label, str) or not label.strip():
                label = _free_label(role.name, ctx.crew, [p.label for p in plans] + named)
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
            # What jerv hands this child by key, never read out of the brief's text (§4.3).
            granted = _handover_for(task.get("handover", []), role.name)
            if isinstance(granted, str):
                return _refuse(f"task {i} ({label}): {granted}")
            handover.update(granted)
            if granted:
                brief_text += f"\n\n(Handed to you by jerv: {', '.join(granted)}.)"
            steps: list[dict[str, Any]] = []
            bare_brief = brief_text
            if task.get("plan") is not None:
                try:
                    steps = normalize_tasks(task.get("plan"))
                except TaskError as exc:
                    return _refuse(f"task {i} ({label}): `plan`: {exc}")
                with_plan = True
                brief_text += _PLAN_BRIEF + _child_plan_text(steps)
            plans.append(
                _ChildPlan(persona, label, brief_text, effort, reopen, tuple(steps), bare_brief)
            )

        # --- tree-wide total cap ---------------------------------------------
        tree = ctx.tree  # never None here (guarded above)
        wanted = Counter(role_for(p.persona).name for p in plans)
        # A builder makes its work on the desk, which only a crew beside jerv has: a blocking
        # child holds no pad, so a builder there could only fail its brief.
        if wanted.get("builder") and not beside:
            return _refuse(
                "builders run only beside you, and this turn's helpers run one at a time; "
                "make the thing yourself, or start helpers alone."
            )
        # A reviewer checks what it is handed and what is on the desk, neither of which a
        # blocking fan's child can reach: it would be a helper that cannot do its brief.
        if wanted.get("reviewer") and not beside:
            return _refuse(
                "reviewers run only beside you, and this turn's helpers run one at a time; "
                "check the work yourself (view_images), or start helpers alone."
            )
        # A child reads a handed-over id through its crew (`chat_images.crew_reach`), which a
        # blocking fan's child has none of: the grant would reach nothing.
        # A plan is worked with `work_step`, a crew tool: a blocking fan's child has no crew.
        if with_plan and not beside:
            return _refuse(
                "this turn's helpers run one at a time, and a plan is worked only beside you; "
                "put the steps in the brief instead, or drop `plan`."
            )
        if handover and not beside:
            return _refuse(
                "this turn's helpers run one at a time, and a helper reads what is handed over "
                "only beside you; look at it yourself, or drop `handover`."
            )
        for name, n in sorted(wanted.items()):
            role = ROLES[name]
            if not tree.can_admit_role(name, n, role.max_per_turn):
                return _refuse(
                    f"this fan would start more than {role.max_per_turn} {name}s this turn "
                    f"({tree.role_admitted.get(name, 0)} already started)."
                )
        if not tree.can_admit(len(plans)):
            return _refuse(
                f"this fan of {len(plans)} would exceed the tree limit of "
                f"{tree.max_total_agents} sub-agents ({tree.agents_spawned} already running)."
            )
        # --- budget admission floor (Wave S2) --------------------------------
        # Refuse rather than launch children too small to be useful: the children's
        # pool (tree budget minus the root's synthesis reserve, minus all spend so
        # far) must cover a minimum viable slice for each child in the fan.
        floor = sum(role_for(p.persona).min_budget for p in plans)
        if not tree.can_admit_budget(len(plans), floor):
            return _refuse(
                f"the remaining sub-agent budget (~{tree.children_remaining()} tokens) is too low "
                f"to launch {len(plans)} children; narrow the fan or let the current work finish."
            )
        tree.admit(len(plans))
        for name, n in wanted.items():
            tree.admit_role(name, n)
        tree.handover |= handover

        max_parallel = await self._effective_max_parallel(args.get("max_parallel"))
        # A helper beside jerv is a second stream on the device; on an engine that cannot
        # decode two at once it only slows both, so there the fan blocks as it always did.
        if beside and ctx.crew is not None:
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

    async def _reopened_earlier(self, ctx: ToolContext, task: dict) -> tuple[dict, _Reopen] | str:
        """A `reopen` naming a helper of an earlier turn of this chat, finished or cut short
        when its turn was stopped, as a new child briefed from its kept transcript: the first
        brief of its chain and what its latest run handed back. Only this chat's own children
        are reachable, so a restart can never brief a child with another chat's work."""
        ref = task.get("reopen")
        owner_ctx = SessionContext(principal_id=ctx.session.principal_id, principal_kind="owner")
        here = set(ctx.crew.helpers) if ctx.crew is not None else set()
        transcript = self._transcript
        earlier: list[AgentSessionInfo] = []
        if ctx.agent_session_id is not None and transcript is not None:
            kids = await self._sessions.helpers(owner_ctx, ctx.agent_session_id)
            earlier = [k for k in kids if k.id not in here and k.agent in SUBAGENT_PERSONAS]
        named = None
        if isinstance(ref, str):
            want = ref.strip().casefold()
            hits = [k for k in earlier if k.id == ref.strip() or k.title.casefold() == want]
            named = hits[-1] if hits else None
        if named is None or transcript is None:
            now = _roster(ctx.crew) if ctx.crew is not None else "none"
            before = ", ".join(f"{k.id} ({k.title})" for k in earlier[-_EARLIER_LISTED:])
            return (
                "`reopen` names a helper by id or label. This turn's: "
                f"{now}. Earlier turns' of this chat: {before or 'none'}."
            )
        if refused := _reopen_note(task):
            return refused
        # Naming any run of a chain reaches its newest, as in one turn; by id, only the runs
        # after it, so an unrelated helper of a later turn with the same label is not taken.
        root_label, _n = _chain_of(named.title)
        chain = [k for k in earlier if k.title == root_label or _chain_of(k.title)[0] == root_label]
        if isinstance(ref, str) and named.id == ref.strip():
            chain = [named]
            for k in earlier[earlier.index(named) + 1 :]:
                if k.title == root_label:
                    break  # a fresh helper of the same name begins a chain of its own
                if _chain_of(k.title)[0] == root_label:
                    chain.append(k)
        latest = chain[-1] if chain else named
        n = max((_chain_of(k.title)[1] for k in chain), default=0) + 1
        crew = ctx.crew
        if crew is not None and latest.id in crew.successors:
            # Already restarted this turn: the restart is the chain's newest run now, so a
            # second reopen is the same-turn one (refused while it runs, else its findings).
            return _reopened(ctx, {**task, "reopen": crew.successors[latest.id]}) or (
                f"{latest.title} was restarted this turn; reopen its restart instead."
            )
        role = role_for(latest.agent).name
        if task.get("role") not in (None, role):
            return f"a reopened {latest.title} keeps its role, {role}."
        turns = await transcript.load(owner_ctx, latest.id)
        asked = next((t.content for t in turns if t.role == "user" and t.content.strip()), "")
        if not asked:
            return (
                f"{latest.title}'s brief was not kept (it was stopped before it began): start a"
                " new helper with the brief instead."
            )
        answers = [t.content for t in turns if t.role == "assistant" and t.content.strip()]
        summary = answers[-1] if answers else f"(stopped: {_CUT_SHORT}) It handed back nothing."
        root = _Reopen(latest.id, root_label, _first_brief(asked), n)
        again = _reopen_task(task, root, summary, role=role, effort=None, earlier=True)
        return again, root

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
                    res = await self._run_child(
                        child_ctx,
                        owner_ctx,
                        tree,
                        sem,
                        plan,
                        child,
                        link=HelperLink(
                            crew,
                            child.id,
                            _stamped,
                            chat=ctx.agent_session_id,
                            role=role_for(plan.persona).name,
                        ),
                    )
            except asyncio.CancelledError:
                reason = crew.stop_requested(child.id)
                if reason is None:
                    raise
                _uncancel()
                # Stopped while still queued (or before its run began), so `_run_child` had
                # no run to hand back: it still ends as a stopped result jerv can read.
                res = _ChildResult(
                    plan.label,
                    plan.persona,
                    f"(stopped before it started: {reason})",
                    ok=False,
                    session_id=child.id,
                )
                _emit(
                    child_ctx,
                    SubagentDoneEvent(
                        child_id=child.id,
                        ok=False,
                        stop_reason="stopped",
                        summary=res.summary,
                        tree_spent=tree.spent,
                        tree_budget=tree.children_budget(),
                    ),
                )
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
            stats = crew.stats(child.id)
            if stats is not None:
                stats.ended = stats.ended or time.monotonic()
            if stashed := crew.stashed(child.id):
                res = dataclasses.replace(res, desk=stashed)
            if worked := crew.steps.get(child.id):
                notes = crew.step_notes.get(child.id, {})
                res = dataclasses.replace(
                    res, summary=f"{res.summary}\n\n{_worked_plan(worked, notes)}"
                )
            settled.append(res)
            _stamped(ToolViewEvent(tool_call_id="", view=_synthesis_view(settled)))
            return res

        for plan, child in minted:
            crew.roles[child.id] = role_for(plan.persona).name
            crew.plans[child.id] = plan
            if plan.steps:
                crew.steps[child.id] = copy.deepcopy(list(plan.steps))
            if plan.reopen is not None:
                crew.successors[plan.reopen.prior] = child.id
            crew.start(child.id, plan.label, _run(plan, child), emit=_stamped)
        lines = "\n".join(f"- {child.id}: {plan.label}" for plan, child in minted)
        n = len(minted)
        builders = sum(role_for(plan.persona).name == "builder" for plan, _c in minted)
        # The PWA reads "N helpers started" from the brief (B3 names builders there too).
        cap = f"at most {MAX_PARALLEL} run at once"
        if builders:
            cap += (
                f"; {builders} of them builder{'' if builders == 1 else 's'}, at most"
                f" {BUILDER.max_running} of those at once"
            )
        return ToolOutput(
            f"Started {n} helper{'' if n == 1 else 's'} ({cap}):\n"
            f"{lines}\n\nThey work while you do. Get on with your own part: news of them (one "
            "finished, asked you something, reported a finding) arrives with your tool results. "
            "Answer a question with `message_helper`, look in with `check_helpers`, stop one "
            "that's off track with `stop_helper`, and read them all with `wait_subagents` "
            "(with a `timeout_s`) before you answer.",
            result_brief=f"{n} helper{'' if n == 1 else 's'} started",
        )

    async def wait_helpers(self, ctx: ToolContext, args: dict) -> ToolOutput | str:
        """`wait_subagents`: wait up to `timeout_s` for the named helpers (every unread one by
        default), or with `first` until any one is done, and return each finished one's summary
        once, plus how the rest are doing."""
        crew = ctx.crew
        if crew is None or not crew.helpers:
            return "No helpers were started in this turn, so there is nothing to wait for."
        timeout = _clamp_timeout(args.get("timeout_s"), WAIT_DEFAULT_S)
        return await self._read_helpers(ctx, crew, args, wait_s=timeout)

    async def check_helpers(self, ctx: ToolContext, args: dict) -> ToolOutput | str:
        """`check_helpers`: look in without waiting. Each running helper's stats and any
        question it is waiting on, and the summary of any that finished since you last read."""
        crew = ctx.crew
        if crew is None or not crew.helpers:
            return "No helpers were started in this turn."
        return await self._read_helpers(ctx, crew, args, wait_s=0)

    async def _read_helpers(
        self, ctx: ToolContext, crew: HelperCrew, args: dict, *, wait_s: float
    ) -> ToolOutput | str:
        raw = args.get("ids")
        ids = None
        if isinstance(raw, list) and raw:
            ids = [cid for r in raw if isinstance(r, str) and (cid := crew.resolve(r))]
            if not ids:
                return f"No helper {raw!r} in this turn; the helpers are: {_roster(crew)}."
        got = await crew.collect(ids, first=args.get("first") is True, wait_s=wait_s, wake=True)
        results = [r for _cid, r in got if isinstance(r, _ChildResult)]
        # Every running helper, not only the named ones: "all read" must never hide one.
        status = crew.status()
        tail = f"\n\nStill running:\n{status}" if status else ""
        if status and wait_s and crew.stir.is_set() and not (results and args.get("first")):
            # The wait ended early on a helper's question or the owner's message, which the
            # loop hands jerv with this round's results.
            tail = (
                "\n\nStopped waiting early: a helper asked you something or the owner sent you "
                "a message. Act on it, then wait again if you still need the helpers." + tail
            )
        if not results:
            unread = len(crew.uncollected())
            if not status and not unread:
                return "No unread helper results: every helper has been read."
            if not status:
                return f"{unread} finished helper(s) not read yet: call again without `ids`."
            waited = f" after {wait_s:.0f}s" if wait_s and not crew.stir.is_set() else ""
            n_run = status.count("\n") + 1
            return ToolOutput(
                f"No helper has finished{waited} that you have not read." + tail,
                result_brief=f"{n_run} still running",
            )
        n = len(results)
        # No view: the spawn call already carries the roster card, kept current as each
        # helper settles, so a second card here would show the same helpers twice.
        return ToolOutput(
            _observation(results) + tail,
            result_brief=f"{n} helper{'' if n == 1 else 's'} read",
        )

    async def stop_helper(self, ctx: ToolContext, args: dict) -> ToolOutput | str:
        """`stop_helper`: stop one helper now; what it had comes back marked stopped."""
        crew = ctx.crew
        if crew is None or not crew.helpers:
            return "No helpers were started in this turn."
        ref = args.get("id")
        cid = crew.resolve(ref) if isinstance(ref, str) else None
        if cid is None:
            return f"No helper {ref!r} in this turn; the helpers are: {_roster(crew)}."
        reason = args.get("reason")
        if crew.stop_requested(cid) is not None and not crew.helpers[cid].task.done():
            return (
                f"{crew.label(cid)} is already stopping; its partial work comes with your next "
                "read."
            )
        if not crew.stop(cid, reason if isinstance(reason, str) else ""):
            return f"{crew.label(cid)} has already finished; read it with `wait_subagents`."
        # Wait for the run to wind down, so the partial result is there to read at once.
        got = await crew.collect([cid], wait_s=STOP_SETTLE_S)
        results = [r for _cid, r in got if isinstance(r, _ChildResult)]
        if not results:
            return f"Stopping {crew.label(cid)}; its partial work will come with your next read."
        return ToolOutput(_observation(results), result_brief=f"stopped {crew.label(cid)}")

    async def message_helper(self, ctx: ToolContext, args: dict) -> ToolOutput | str:
        """`message_helper`: direction or an answer for one helper, read at its next step."""
        crew = ctx.crew
        if crew is None or not crew.helpers:
            return "No helpers were started in this turn."
        ref, text = args.get("id"), args.get("text")
        cid = crew.resolve(ref) if isinstance(ref, str) else None
        if cid is None:
            return f"No helper {ref!r} in this turn; the helpers are: {_roster(crew)}."
        if not isinstance(text, str) or not text.strip():
            return "Give the message as non-empty `text`."
        granted = _handover_for(args.get("handover", []), crew.roles.get(cid, "helper"))
        if isinstance(granted, str):
            return ToolOutput(f"Not sent: {granted}", failed=True, result_brief="not sent")
        if granted:
            # First, since the crew clips a long message: the keys must reach the builder.
            text = f"(Handed to you by jerv: {', '.join(granted)}.) {text}"
        refused = crew.send(cid, text, sender="jerv")
        if refused:
            if crew.finished_result(cid) is not None:
                # The recheck after a fix (owner 2026-12-23): name the call that does it.
                refused += (
                    "; to have it work again from where it ended, start it with spawn_subagent"
                    f' and a task {{"reopen": "{cid}", "brief": "<what changed, what to check>"}}'
                )
            return ToolOutput(f"Not sent: {refused}.", failed=True, result_brief="not sent")
        # On the spawn's own stream: jerv's sink would stamp it with this call's id instead.
        # Granted only once the message is on its way: a refused send hands nothing over.
        if granted and ctx.tree is not None:
            ctx.tree.handover |= set(granted)
        crew.emit_for(cid, SubagentNoteEvent(child_id=cid, kind="message", text=clip(text)))
        return ToolOutput(
            f"Sent to {crew.label(cid)}; it reads it after its current step, unless it is "
            "already writing its answer.",
            result_brief=f"sent to {crew.label(cid)}",
        )

    async def ask_jerv(self, ctx: ToolContext, args: dict) -> ToolOutput | str:
        """A helper's `ask_jerv`: the question goes to jerv and the helper keeps working."""
        link, question = ctx.helper, args.get("question")
        if link is None:
            return "jerv is waiting on your summary and can't answer now: use your best judgment."
        if not isinstance(question, str) or not question.strip():
            return "Give the question as non-empty `question` text."
        refused = link.crew.ask(link.child_id, question)
        if refused:
            return f"Not asked: {refused}. Use your best judgment and say what you assumed."
        _emit_link(
            link, SubagentNoteEvent(child_id=link.child_id, kind="question", text=clip(question))
        )
        return ToolOutput(
            "Asked. Keep working on what you can meanwhile: jerv's answer will arrive with one "
            "of your next tool results. If none comes, go on with your best judgment and say in "
            "your summary what you assumed. jerv gives research direction only, never the "
            "owner's private details.",
            result_brief="asked jerv",
        )

    async def report_progress(self, ctx: ToolContext, args: dict) -> ToolOutput | str:
        """A helper's `report_progress`: an interim finding for jerv and the crew board."""
        link, note = ctx.helper, args.get("note")
        if link is None:
            return "Nothing to report to: put it in your summary."
        if not isinstance(note, str) or not note.strip():
            return "Give the finding as non-empty `note` text."
        refused = link.crew.report(link.child_id, note)
        if refused:
            return f"Not shared: {refused}. Put the rest in your summary."
        _emit_link(
            link, SubagentNoteEvent(child_id=link.child_id, kind="progress", text=clip(note))
        )
        return ToolOutput(
            "Reported to jerv and shared on the crew board. Keep going.",
            result_brief="shared with the crew",
        )

    async def work_step(self, ctx: ToolContext, args: dict) -> ToolOutput | str:
        """A child's `work_step`: move one step of the plan jerv gave it. No approval: the plan
        is the child's own to work, and jerv's own plan and its approvals are untouched."""
        link = ctx.helper
        steps = link.crew.steps.get(link.child_id) if link is not None else None
        if link is None or not steps:
            return "jerv gave you no plan: work from your brief."
        sid = args.get("step")
        step = find_task(steps, sid.strip()) if isinstance(sid, str) else None
        if step is None:
            return ToolOutput(
                f"No step {sid!r}. Your plan:\n{_child_plan_text(steps)}", failed=True
            )
        status = args.get("status")
        if status is not None and status not in TASK_STATUSES:
            return ToolOutput(
                f"`status` is one of {', '.join(TASK_STATUSES)}, not {status!r}.", failed=True
            )
        subs = args.get("add_substeps") or []
        if subs and (
            not isinstance(subs, list)
            or not all(isinstance(t, str) and t.strip() for t in subs)
            or "." in step["id"]
        ):
            return ToolOutput(
                "Sub-steps go under a top-level step, as a list of non-empty titles.",
                failed=True,
            )
        if subs:
            kept = step.get("subtasks") or []
            raw = [*kept, *({"title": t} for t in subs)]
            try:
                fresh = normalize_tasks(
                    [{"id": step["id"], "title": step["title"], "subtasks": raw}]
                )
            except TaskError as exc:
                return ToolOutput(f"Not added: {exc}", failed=True)
            # The kept sub-steps keep their statuses and results; only the new ones are minted.
            step["subtasks"] = [*kept, *fresh[0].get("subtasks", [])[len(kept) :]]
        if isinstance(args.get("result"), str) and args["result"].strip():
            step["result"] = clip(args["result"], _STEP_RESULT_MAX)
        if isinstance(args.get("note"), str) and args["note"].strip():
            notes = link.crew.step_notes.setdefault(link.child_id, {}).setdefault(step["id"], [])
            notes[:] = [*notes, clip(args["note"])][-_STEP_NOTES_MAX:]
        # jerv hears of a step once, the first time it is done, and of at most
        # _STEP_NEWS_MAX steps: the child mints its own sub-steps, so without the cap a
        # chatty or web-steered one would hold other helpers' news behind its backlog.
        # Past it the steps still come back in the worked plan.
        announced = link.crew.steps_announced.setdefault(link.child_id, set())
        finished = (
            status == "done" and step["id"] not in announced and len(announced) < _STEP_NEWS_MAX
        )
        if status is not None:
            step["status"] = status
        if finished:
            announced.add(step["id"])
            link.crew.step_done(link.child_id, step["id"], step["title"], step.get("result", ""))
            text = f"Step {step['id']} done" + (f": {step['result']}" if step.get("result") else "")
            _emit_link(
                link, SubagentNoteEvent(child_id=link.child_id, kind="progress", text=clip(text))
            )
        return ToolOutput(
            "Your plan now:\n" + _child_plan_text(steps),
            result_brief=f"step {step['id']} {step['status']}",
        )

    async def tell_helper(self, ctx: ToolContext, args: dict) -> ToolOutput | str:
        """A helper's `tell_helper`: a message to another helper of this turn (jerv sees it)."""
        link, to, text = ctx.helper, args.get("to"), args.get("text")
        if link is None:
            return "There are no other helpers running beside you."
        if not isinstance(to, str) or not isinstance(text, str) or not text.strip():
            return "Name the helper in `to` (its label) and give non-empty `text`."
        refused = link.crew.tell(link.child_id, to, text)
        if refused:
            return f"Not sent: {refused}."
        dest = link.crew.resolve(to) or ""
        name = link.crew.label(dest) if dest else to
        _emit_link(
            link,
            SubagentNoteEvent(
                child_id=link.child_id,
                kind="told",
                text=clip(text),
                to=name,
            ),
        )
        return ToolOutput(f"Sent to {name}.", result_brief=f"told {name}")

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
        return await streams_together(self._router)

    async def _effective_max_parallel(self, requested: object) -> int:
        """How many children may run at once: the model's request clamped to MAX_PARALLEL, or
        1 on a local route whose engine does not batch. On the old single-GPU engine two
        children decoded at ~8 tok/s each against ~17-27 alone (2026-06-29), so parallel only
        pushed both past their wall clock. Gufo batches: four streams decode ~208 tok/s
        together against ~117 for one (GUFO_ENGINE_PLAN G0), and eight agents ~196 together
        (2027-01-01), so jerv plus eight helpers run at once. The Pooled engine has never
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
        *,
        # Set for a helper running beside jerv: its crew handle (stats, messages, stop).
        link: HelperLink | None = None,
    ) -> _ChildResult:
        persona, label, brief_text = plan.persona, plan.label, plan.brief_text
        # A blocking fan's child keeps stats too: when its turn is stopped they are what its
        # transcript keeps, for a restart in a later turn to carry on from.
        stats = (link.crew.stats(link.child_id) if link is not None else None) or HelperStats()
        # persona is validated ∈ SUBAGENT_PERSONAS, so agent_for never falls back to
        # the KB-capable curator here.
        profile = agent_for(persona)
        role = role_for(persona)
        # Parent⊆child clamp: the child can hold at most the parent's effective tools,
        # intersected with its role's allowlist. Passed as the child loop's
        # tools_allow and refused at dispatch.
        child_tools = effective_child_tools(role.tools, ctx.agent_tools)
        if link is not None:
            # Its crew tools reach only the crew, so they sit outside the clamp, and only a
            # helper with a crew to talk to holds them. The desk is the crew's too: a helper
            # reads it and stashes on it when jerv holds the pad (§4.2).
            child_tools = child_tools | HELPER_TOOLS
            if plan.steps:
                child_tools = child_tools | {"work_step"}
            if "pad_read" in ctx.agent_tools:
                child_tools = child_tools | role.desk_tools
        child_tools = child_tools - NEVER_CREW_TOOLS
        child_depth = ctx.depth + 1
        # The role's own semaphore first: a builder past its role's limit waits here without
        # holding one of the path's shared streams, so a helper can always start.
        queued = contextlib.AsyncExitStack()
        try:
            await queued.enter_async_context(tree.role_semaphore(role.name, role.max_running))
            await queued.enter_async_context(sem)
        except asyncio.CancelledError:
            # Cut off while still queued (a builder past its role's limit, a fan past the
            # parallel cap): its brief is kept all the same, so it can be restarted later.
            await queued.aclose()
            stop = link.crew.stop_requested(link.child_id) if link is not None else None
            await self._persist_child(
                owner_ctx,
                child.id,
                None,
                brief_text,
                f"(stopped before it started: {stop or 'its turn ended'}) It had done nothing yet.",
            )
            raise
        async with queued:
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
                    max_steps=role.steps_for(plan.effort),
                    max_cost_tokens=role.max_cost_tokens,
                ),
                slot_role=_CHILD_SLOT_ROLE,
            )
            # The child's model sees pictures as an owner's turn on it would. Without this its
            # loop counted it blind and hid `view_images`, and jerv's seeing turn had no
            # `analyze_image` to pass down, so a reviewer handed a render had no way to look
            # (owner 2026-12-23, "reviewer couldn't see an image").
            sees_images = await _sees_images(self._router)
            loop.see_tool_images(sees_images)
            # Likewise a clip: without it the loop hid `watch_video`, and a reviewer handed a
            # render to check could not watch it (owner 2026-12-29).
            if sees_images:
                sees_clip, watches_stills = await _watches_video(self._router)
                loop.see_tool_videos(sees_clip, stills=watches_stills)
            # A spoken turn's helper answers into that spoken reply, so it refuses what the
            # turn itself would.
            loop.speak_aloud(ctx.spoken)
            child_read_ctx = read_context(owner_ctx.principal_id, ())
            conversation = [
                UserMessage(text=now_block(ctx.timezone)),
                UserMessage(
                    text=brief_text
                    if link is None
                    else brief_text + _crew_line(link, role.steps_for(plan.effort))
                ),
            ]

            # The helper is a turn of its own on Box vitals, with no live handle in the api:
            # its words stream to the peek through the live hub (`agent/turn_feed.py`).
            feed = feed_for(
                self._runlog,
                owner_ctx,
                run_id=str(child_run),
                session_id=str(child.id),
                question=brief_text[:_STAMP_BRIEF_MAX],
            )
            fed_tools = [0]

            def _on_step(step: int, _cost: int) -> None:
                shown["step"], shown["activity"] = step, ""
                stats.steps = step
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

            shown: dict[str, Any] = {"step": 0, "activity": "", "at": 0.0}

            def _on_activity(step: int, total: int, label: str | None) -> None:
                # A builder's long render says where it stands in its lane: its place in the
                # turn's render queue, a step of its total, or the words its tool gives. A
                # sampler reports every step, and every frame is replayed to a reconnect, so a
                # line that only counts on is sent at most once a second.
                if label:
                    words = label
                elif total > 0:
                    words = f"Rendering {min(100, round(100 * step / total) // 10 * 10)}%"
                else:
                    words = "Rendering"
                if words == shown["activity"]:
                    return
                now = time.monotonic()
                counting = _DIGITS.sub("#", words) == _DIGITS.sub("#", shown["activity"])
                if counting and now - shown["at"] < _ACTIVITY_EVERY_S:
                    return
                shown["activity"], shown["at"] = words, now
                _emit(
                    ctx,
                    SubagentProgressEvent(
                        child_id=child.id,
                        phase=_PHASE.get(persona, "working"),
                        step=int(shown["step"]),
                        tree_spent=tree.spent,
                        tree_budget=tree.children_budget(),
                        activity=clip(words, _ACTIVITY_MAX),
                    ),
                )

            def _on_text(text: str) -> None:
                stats.on_text(text)
                if feed is not None:
                    feed.emit(TextDelta(text=text))
                # Forward the child's live answer tokens onto the parent stream so the fan
                # row shows it writing in real time (Wave S3 follow-up).
                _emit(ctx, SubagentDeltaEvent(child_id=child.id, channel="answer", text=text))

            def _on_reasoning(text: str) -> None:
                stats.on_reasoning(text)
                if feed is not None:
                    feed.emit(ReasoningDelta(text=text))
                _emit(ctx, SubagentDeltaEvent(child_id=child.id, channel="reasoning", text=text))

            def _on_usage(inp: int, out: int) -> None:
                stats.context_tokens = inp + out
                # The child's live context fill, forwarded as the fan row's context meter
                # (the non-streaming twin of the parent turn's usage event).
                _emit(
                    ctx,
                    SubagentUsageEvent(
                        child_id=child.id, used=inp + out, context_window=child_window
                    ),
                )

            made: list[ViewPayload] = []

            def _on_view(view: ViewPayload) -> None:
                # Only a builder's chat draws its cards live, and the turn's frame buffer
                # replays every frame to each reconnect, so a big card (a long document)
                # waits for the child's own transcript instead.
                if role.name == "builder" and len(view.model_dump_json()) <= _LIVE_VIEW_MAX:
                    made.append(view)

            def _on_tool(name: str, args: dict, ok: bool) -> None:
                shown["activity"] = ""
                if feed is not None:
                    # The loop reports a helper's step once it has run, so its call and its
                    # result go out together.
                    fed_tools[0] += 1
                    call_id = f"helper-{fed_tools[0]}"
                    feed.emit(ToolCallEvent(id=call_id, name=name, arguments=dict(args)))
                    feed.emit(ToolResultEvent(tool_call_id=call_id, ok=ok, summary=""))
                stats.on_tool(name, _tool_arg(name, args))
                stats.renders = tree.renders_by.get(child.id, 0)
                # Forward the child's tool step so the fan frame shows its work as a live
                # "Worked" list (the query / url it used, like the main step rows), with the
                # card it made, if any.
                view = made.pop() if made else None
                _emit(
                    ctx,
                    SubagentToolEvent(
                        child_id=child.id,
                        name=name,
                        arg=_tool_arg(name, args),
                        ok=ok,
                        view=view,
                    ),
                )

            # Bound each child by whichever deadline is sooner, so a runaway fan can't
            # outlive TREE_WALL_CLOCK_S (a stalled fan hammering blocked sites otherwise
            # ran on to the per-child cap × batches).
            # Computed before the try so it's always bound for the timeout handler below.
            _tree_left = tree.seconds_left()
            child_timeout = role.wall_clock_s
            if _tree_left is not None:
                child_timeout = min(role.wall_clock_s, _tree_left)
            if feed is not None:
                await feed.__aenter__()
            try:
                # The child is a turn of its own on Box vitals; the scope spans the whole wait.
                with model_calls.about(turn=child_run):
                    pending = loop.run(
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
                        on_view=_on_view,
                        on_activity=_on_activity if role.name == "builder" else None,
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
                        helper=link,
                    )
                    result = await asyncio.wait_for(pending, timeout=child_timeout)
                # Settle the row done the moment the loop returns cleanly, INSIDE the try so
                # the finally below sees it settled — and so a cancel racing this write lands
                # in the canceled arm rather than stranding the row.
                await _settle("done", result.stop_reason)
            except asyncio.CancelledError:
                stop = link.crew.stop_requested(link.child_id) if link is not None else None
                if stop is None:
                    # A parent cancel cascades into the fan; mark the run best-effort and
                    # let the cancellation propagate (it must not be swallowed). What it had
                    # is kept on its own transcript first, so jerv can restart it in a later
                    # turn from where it got to (owner 2026-12-24: a Stop killed three image
                    # helpers, and jerv had to start them again from nothing).
                    await _settle("error", "cancelled")
                    await self._persist_child(
                        owner_ctx, child.id, child_run, brief_text, _partial(stats, _CUT_SHORT)
                    )
                    raise
                # jerv (or the owner) stopped this one helper: the cancel was aimed at it
                # alone, so it ends here with what it had, and the others keep going.
                # The cancel was ours and is answered here, so the task is not canceling.
                _uncancel()
                partial = _partial(stats, stop)
                await _settle("error", "stopped")
                _emit(
                    ctx,
                    SubagentDoneEvent(
                        child_id=child.id,
                        ok=False,
                        stop_reason="stopped",
                        summary=partial,
                        tree_spent=tree.spent,
                        tree_budget=tree.children_budget(),
                    ),
                )
                await self._persist_child(owner_ctx, child.id, child_run, brief_text, partial)
                return _ChildResult(label, persona, partial, ok=False, session_id=child.id)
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
                if feed is not None:
                    with contextlib.suppress(Exception):
                        await asyncio.shield(feed.__aexit__(None, None, None))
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
                cut_off=result.length_cut,
                # The real URLs the child reached — the favicon citation targets, carried
                # up so the parent can keep them tied to the findings (see field doc).
                web_sources=tuple(result.web_sources),
            )

    async def _persist_child(
        self,
        owner_ctx: SessionContext,
        child_id: str,
        run_id: str | None,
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


# Said after a length-cut child's summary, outside what it wrote, so jerv neither takes the
# answer as whole nor starts a fresh helper when the one it has can carry on.
_CUT_OFF_NOTE = (
    "(It hit the output limit, so this may be incomplete or only a stand-in for the answer."
    ' For the rest, `reopen` it with a smaller ask or effort "none": its thinking and its'
    " answer share one output budget.)"
)


def _observation(results: list[_ChildResult]) -> str:
    """Fold the fan's summaries into one observation for the parent to synthesize —
    stable label order, each child framed as data. A failure is surfaced ([FAILED])."""
    failed = sum(1 for r in results if not r.ok)
    header = f"Sub-agent results — {len(results)} ran" + (f", {failed} failed" if failed else "")
    blocks = []
    for r in results:
        tag = "" if r.ok else " [FAILED]"
        block = f"## {r.label} ({r.persona}){tag}\n{r.summary}".rstrip()
        if r.cut_off:
            block += "\n" + _CUT_OFF_NOTE
        if r.desk:
            # The names are the helper's choosing, so they sit inside its framed block.
            block += "\nOn the desk: " + "; ".join(r.desk) + ". pad_read one to use it."
        blocks.append(block)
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
                    # What it left on the desk, so the settled roster lists a builder's files.
                    "desk": list(r.desk),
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

    async def wait(self, args: dict, ctx: ToolContext) -> ToolOutput | str:
        """The `wait_subagents` handler, bound through the same late ref."""
        if self.service is None:
            return "No helpers were started in this turn, so there is nothing to wait for."
        return await self.service.wait_helpers(ctx, args)

    async def check(self, args: dict, ctx: ToolContext) -> ToolOutput | str:
        if self.service is None:
            return "No helpers were started in this turn."
        return await self.service.check_helpers(ctx, args)

    async def stop(self, args: dict, ctx: ToolContext) -> ToolOutput | str:
        if self.service is None:
            return "No helpers were started in this turn."
        return await self.service.stop_helper(ctx, args)

    async def message(self, args: dict, ctx: ToolContext) -> str:
        if self.service is None:
            return "No helpers were started in this turn."
        return await self.service.message_helper(ctx, args)

    async def ask(self, args: dict, ctx: ToolContext) -> str:
        if self.service is None:
            return "jerv can't answer now: use your best judgment."
        return await self.service.ask_jerv(ctx, args)

    async def report(self, args: dict, ctx: ToolContext) -> str:
        if self.service is None:
            return "Nothing to report to: put it in your summary."
        return await self.service.report_progress(ctx, args)

    async def step(self, args: dict, ctx: ToolContext) -> ToolOutput | str:
        if self.service is None:
            return "jerv gave you no plan: work from your brief."
        return await self.service.work_step(ctx, args)

    async def tell(self, args: dict, ctx: ToolContext) -> str:
        if self.service is None:
            return "There are no other helpers running beside you."
        return await self.service.tell_helper(ctx, args)
