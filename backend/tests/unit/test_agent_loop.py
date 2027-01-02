"""The agent loop: tool dispatch, the result feedback cycle, and every guardrail
(step / cost / consecutive-error caps), driven by the fake adapter and fake
tools — no real model, no database."""

import asyncio
import contextlib
import hashlib
import json
from collections.abc import AsyncIterator
from typing import Any

import pytest
import structlog
import structlog.testing

from jbrain.agent.contracts import (
    ChatEvent,
    DoneEvent,
    EntityRef,
    GeneralKnowledgeEvent,
    JobEnqueuedEvent,
    LoopStoppedEvent,
    NoteSource,
    ProposalRef,
    ReasoningDelta,
    ReasoningReclassify,
    SubagentSpawnedEvent,
    TextDelta,
    ToolCallDelta,
    ToolCallEvent,
    ToolProgressEvent,
    ToolResultEvent,
    ToolSpec,
    ToolViewEvent,
    UsageEvent,
    VerdictEvent,
    ViewPayload,
    WebSource,
)
from jbrain.agent.loop import (
    AWAITING_APPROVAL,
    HELD_RESULT,
    NOTHING_GATHERED_DIRECTIVE,
    SUPERVISED_MAX_COST_TOKENS,
    SUPERVISED_MAX_STEPS,
    SYSTEM_PROMPT,
    SYSTEM_VERSION,
    AgentLoop,
    DeferredRef,
    Guardrails,
    JobRef,
    ToolContext,
    ToolOutput,
    _ArgsStream,
    _ProseBreaks,
    guardrails_for_effort,
    is_computation,
    outside_seed,
)
from jbrain.agent.toolfile import ToolFile
from jbrain.agent.toolregistry import RegisteredTool, ToolHandler, ToolRegistry
from jbrain.agent.transcript_accumulator import TranscriptAccumulator
from jbrain.agent.tree import TreeState
from jbrain.db.session import SessionContext
from jbrain.llm import (
    AssistantMessage,
    FakeLlmClient,
    LlmImage,
    LlmMessage,
    LlmRouter,
    LlmTurn,
    LlmUsage,
    LlmVideo,
    TextChunk,
    ToolCall,
    ToolCallChunk,
    ToolResult,
    ToolResultMessage,
    UserMessage,
    slot_roles,
)
from jbrain.llm.errors import LlmToolArgumentsError
from jbrain.llm.slot_roles import SlotRole, video_tokens_charge
from jbrain.models.note_conversation import state_for_stop

OWNER = SessionContext(principal_kind="owner")


def make_tool(
    name: str, handler: ToolHandler, *, permission: str = "read", mutating: bool = False
) -> RegisteredTool:
    spec = ToolSpec(
        name=name,
        version=1,
        params={"type": "object"},
        permission=permission,  # type: ignore[arg-type]
        mutating=mutating,
    )
    return RegisteredTool(
        toolfile=ToolFile(spec=spec, description=f"the {name} tool"), handler=handler
    )


async def search(arguments: dict, ctx: ToolContext) -> str:
    return f"found: {arguments.get('q', '')}"


async def boom(arguments: dict, ctx: ToolContext) -> str:
    raise RuntimeError("nope")


async def search_sourced(arguments: dict, ctx: ToolContext) -> ToolOutput:
    return ToolOutput("found 1", (NoteSource(note_id="n1", domain="general", snippet="hi"),))


async def web_sourced(arguments: dict, ctx: ToolContext) -> ToolOutput:
    return ToolOutput(
        "web results",
        web_sources=(WebSource(url="https://x.example/a", title="A page"),),
    )


async def propose_sourced(arguments: dict, ctx: ToolContext) -> ToolOutput:
    return ToolOutput("staged it", proposal=ProposalRef(proposal_id="p9", kind="correction"))


async def view_tool(arguments: dict, ctx: ToolContext) -> ToolOutput:
    return ToolOutput(
        "the list",
        view=ViewPayload(view="list_card", data={"title": "Groceries"}),
    )


async def job_tool(arguments: dict, ctx: ToolContext) -> ToolOutput:
    return ToolOutput("queued the export", job=JobRef(job_id="j7", summary="exporting your notes"))


async def halting_tool(arguments: dict, ctx: ToolContext) -> ToolOutput:
    # `ask_owner`'s shape: no job, no card, the turn simply ends here
    # (AGENT_INGEST_CONVERSATION_PLAN W3 — "record an open question on this thread and
    # stop", enforced by the loop because prose obligations are not enforcement).
    return ToolOutput("recorded the question", halt="awaiting_owner")


async def deferred_tool(arguments: dict, ctx: ToolContext) -> ToolOutput:
    return ToolOutput(
        "Analyzing the full video — I'll report back when it's done.",
        view=ViewPayload(view="task_status", data={"result_id": "r1", "state": "running"}),
        deferred=DeferredRef(job_id="j1", result_id="r1", session_id="s1"),
    )


def router_with(turns: list[LlmTurn]) -> tuple[LlmRouter, FakeLlmClient]:
    fake = FakeLlmClient(turns=turns)
    return LlmRouter({"local": fake}, {"agent.turn": ("local", "test-model")}), fake


def registry_with(*tools: RegisteredTool) -> ToolRegistry:
    return ToolRegistry(list(tools))


async def run(loop: AgentLoop, scopes: tuple[str, ...] = ("general",)) -> Any:
    return await loop.run(
        session=OWNER, scopes=scopes, conversation=[UserMessage(text="what do I know?")]
    )


def test_system_prompt_pinned_to_its_version() -> None:
    """The system prompt carries the data/instruction boundary (a safety policy):
    editing it must be a deliberate version bump, like every .prompt file."""
    digest = hashlib.sha256(SYSTEM_PROMPT.encode()).hexdigest()
    assert (SYSTEM_VERSION, digest) == (
        "agent-system-v17",
        "ec29b41013ee3ac10b052f54acbeb23f286a7f7d127a5a45258ed45f59b2a569",
    )


def test_system_prompt_states_current_truth_arbitration() -> None:
    """v3: the agent must treat the entity graph (kept current by supersession +
    review) as the arbiter of truth, not raw note prose — the disposition behind
    the retrieval tools' currency overlay."""
    assert "arbiter of what is true today" in SYSTEM_PROMPT
    assert "read_entity to confirm" in SYSTEM_PROMPT
    assert "a superseded or retracted claim as if it were current" in SYSTEM_PROMPT


def test_system_prompt_routes_owner_attributes_straight_to_me() -> None:
    """v7: an owner self-attribute ("my birthday") is one read_entity on the Me
    entity whose id is handed to the turn — not a note search, not relate."""
    assert "scalar edges on Me" in SYSTEM_PROMPT
    assert "Don't search notes for an owner attribute first" in SYSTEM_PROMPT
    assert "ambient reference fact" in SYSTEM_PROMPT


async def test_answers_immediately_without_tools() -> None:
    router, _ = router_with([LlmTurn("here you go", (), "end_turn", LlmUsage(1, 1))])
    result = await run(AgentLoop(router, registry_with(make_tool("search", search))))
    assert result.text == "here you go"
    assert result.stop_reason == "end_turn"
    assert result.steps == 1


async def test_hidden_tools_provider_removes_a_tool_from_the_offer() -> None:
    # A runtime outage (ComfyUI down) hides a tool for the turn: it never reaches the model.
    router, fake = router_with([LlmTurn("ok", (), "end_turn", LlmUsage(1, 1))])

    async def hide() -> frozenset[str]:
        return frozenset({"genimage"})

    loop = AgentLoop(
        router,
        registry_with(make_tool("search", search), make_tool("genimage", search)),
        hidden_tools_provider=hide,
    )
    await run(loop)
    offered = {t.name for t in fake.converse_calls[0]["tools"]}
    assert offered == {"search"}  # genimage hidden this turn


async def test_hidden_tools_probe_failure_degrades_to_hiding_nothing() -> None:
    # The provider is best-effort: one that raises must not break the turn or drop a tool.
    router, fake = router_with([LlmTurn("ok", (), "end_turn", LlmUsage(1, 1))])

    async def boom_provider() -> frozenset[str]:
        raise RuntimeError("probe down")

    loop = AgentLoop(
        router,
        registry_with(make_tool("search", search), make_tool("genimage", search)),
        hidden_tools_provider=boom_provider,
    )
    await run(loop)
    offered = {t.name for t in fake.converse_calls[0]["tools"]}
    assert offered == {"search", "genimage"}


async def test_runs_a_tool_then_answers() -> None:
    turns = [
        LlmTurn("", (ToolCall("c1", "search", {"q": "x"}),), "tool_use", LlmUsage(10, 5)),
        LlmTurn("the answer", (), "end_turn", LlmUsage(8, 3)),
    ]
    router, fake = router_with(turns)
    result = await run(AgentLoop(router, registry_with(make_tool("search", search))))
    assert result.text == "the answer"
    assert result.stop_reason == "end_turn"
    assert result.steps == 2
    assert result.cost_tokens == 26
    # The loop fed the tool result back on the second turn.
    assert isinstance(fake.converse_calls[1]["messages"][-1], ToolResultMessage)
    assert fake.converse_calls[1]["messages"][-1].results[0].content == "found: x"


async def test_on_usage_reports_each_model_calls_fill() -> None:
    # Two model calls (a tool turn, then the answer): on_usage fires per call with that
    # call's prompt + output — the per-step context fill the sub-agent fan's meter reads.
    turns = [
        LlmTurn("", (ToolCall("c1", "search", {"q": "x"}),), "tool_use", LlmUsage(10, 5)),
        LlmTurn("the answer", (), "end_turn", LlmUsage(8, 3)),
    ]
    router, _ = router_with(turns)
    seen: list[tuple[int, int]] = []
    await AgentLoop(router, registry_with(make_tool("search", search))).run(
        session=OWNER,
        scopes=("general",),
        conversation=[UserMessage(text="hi")],
        on_usage=lambda inp, out: seen.append((inp, out)),
    )
    assert seen == [(10, 5), (8, 3)]


async def test_only_in_scope_tools_are_offered() -> None:
    health = make_tool("read_lab", search)
    object.__setattr__(health.toolfile.spec, "domains", ["health"])  # health-only
    router, fake = router_with([LlmTurn("ok", (), "end_turn", LlmUsage(1, 1))])
    await run(
        AgentLoop(router, registry_with(make_tool("search", search), health)), scopes=("general",)
    )
    offered = {t.name for t in fake.converse_calls[0]["tools"]}
    assert offered == {"search"}  # the health tool was hidden from a general session


def test_guardrails_for_effort_widens_the_step_cap() -> None:
    # A model set to think harder earns a deeper tool budget; low/none/non-reasoning
    # keep the default 20.
    assert guardrails_for_effort("high").max_steps == 60
    assert guardrails_for_effort("medium").max_steps == 50
    assert guardrails_for_effort("low").max_steps == 20
    assert guardrails_for_effort("none").max_steps == 20
    assert guardrails_for_effort(None).max_steps == 20
    # Default scale=1 leaves the cost/error caps at the shared defaults.
    assert guardrails_for_effort("high").max_cost_tokens == Guardrails().max_cost_tokens
    assert guardrails_for_effort("high").max_consecutive_tool_errors == 3


def test_guardrails_for_effort_scales_both_caps_per_agent() -> None:
    # A persona's budget_multiplier widens BOTH the step cap and the cost budget
    # together (the archivist runs at 4), so a long mailbox cleanup isn't cut off
    # mid-chain. The error cap stays fixed — a wedged chain still bails fast.
    g = guardrails_for_effort("high", scale=4)
    assert g.max_steps == 240
    assert g.max_cost_tokens == Guardrails().max_cost_tokens * 4
    assert g.max_consecutive_tool_errors == 3
    # The scale applies to the default step cap too, not only the effort tiers.
    assert guardrails_for_effort(None, scale=4).max_steps == 80
    assert guardrails_for_effort("medium", scale=4).max_steps == 200


def test_guardrails_for_effort_supervised_lifts_the_ceilings() -> None:
    # A supervised turn (a foreground client is watching it stream and can Stop it) earns the
    # large finite backstop, independent of effort — so a long step isn't cut off mid-work.
    g = guardrails_for_effort("none", supervised=True)
    assert g.max_steps == SUPERVISED_MAX_STEPS
    assert g.max_cost_tokens == SUPERVISED_MAX_COST_TOKENS
    # The supervised ceilings dominate every persona's scaled default, so `scale` is NOT
    # applied on top of them — high effort + a 4× persona still lands on the flat ceilings.
    scaled = guardrails_for_effort("high", scale=4, supervised=True)
    assert scaled.max_steps == SUPERVISED_MAX_STEPS
    assert scaled.max_cost_tokens == SUPERVISED_MAX_COST_TOKENS
    # Still FINITE, and the consecutive-error cap is untouched — a wedged run still bails.
    assert g.max_consecutive_tool_errors == 3
    assert g.max_steps > guardrails_for_effort("high", scale=4).max_steps


async def test_max_steps_guardrail_stops_a_tool_loop() -> None:
    # The model always asks for a tool; the step cap must stop it.
    forever = [LlmTurn("", (ToolCall("c", "search", {}),), "tool_use", LlmUsage(1, 1))]
    router, _ = router_with(forever)
    loop = AgentLoop(
        router, registry_with(make_tool("search", search)), guardrails=Guardrails(max_steps=3)
    )
    result = await run(loop)
    assert result.stop_reason == "max_steps"
    assert result.steps == 3


async def test_run_streams_text_and_reasoning_to_callbacks() -> None:
    # With on_text/on_reasoning, run() drives the streaming model path and forwards each
    # chunk live (the sub-agent fan uses this to show a child working), while still
    # returning the same settled answer.
    turns = [LlmTurn("the answer", (), "end_turn", LlmUsage(1, 1))]
    router, _ = router_with(turns)
    loop = AgentLoop(router, registry_with())
    text: list[str] = []
    result = await loop.run(
        session=OWNER,
        scopes=("general",),
        conversation=[UserMessage(text="q")],
        on_text=text.append,
    )
    assert "".join(text) == "the answer"
    assert result.text == "the answer"


async def test_run_accumulates_tool_steps_and_reasoning_for_persistence() -> None:
    # A spawned child runs this non-streaming loop; its tool steps + reasoning ride out on
    # AgentResult in the SAME shape the streamed parent turn stores, so the spawn service can
    # record them to the child's own transcript (replay + debug SQL) — they were dropped before.
    turns = [
        LlmTurn(
            "",
            (ToolCall("c1", "search_sourced", {"q": "x"}),),
            "tool_use",
            LlmUsage(1, 1),
            reasoning="let me look",
        ),
        LlmTurn("the answer", (), "end_turn", LlmUsage(1, 1), reasoning="done"),
    ]
    router, _ = router_with(turns)
    loop = AgentLoop(router, registry_with(make_tool("search_sourced", search_sourced)))
    result = await run(loop)

    assert result.text == "the answer"
    # Reasoning accumulates across every step, not just the final turn.
    assert result.reasoning == "let me lookdone"
    assert len(result.tool_steps) == 1
    step = result.tool_steps[0]
    assert step["id"] == "c1"
    assert step["name"] == "search_sourced"
    assert step["ok"] is True
    assert step["args"] == {"q": "x"}
    assert step["summary"] == "found 1"
    assert step["sources"] == [{"note_id": "n1", "domain": "general", "snippet": "hi"}]
    # The call falls after the turn's thinking streamed (reasoning_offset), before any prose.
    assert step["reasoning_offset"] == len("let me look")
    assert step["text_offset"] == 0


async def test_persisted_tool_step_carries_web_sources_and_view() -> None:
    # web_sources / view / proposal / entities surfaced by a step are folded in too, so a
    # reopened child replays favicon citations and rich views — not just the plain result.
    turns = [
        LlmTurn("", (ToolCall("c1", "web_sourced", {}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("", (ToolCall("c2", "view_tool", {}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("done", (), "end_turn", LlmUsage(1, 1)),
    ]
    router, _ = router_with(turns)
    loop = AgentLoop(
        router,
        registry_with(make_tool("web_sourced", web_sourced), make_tool("view_tool", view_tool)),
    )
    result = await run(loop)

    steps = {s["name"]: s for s in result.tool_steps}
    assert steps["web_sourced"]["web_sources"] == [
        {"url": "https://x.example/a", "title": "A page", "read": False}
    ]
    assert steps["view_tool"]["view"]["view"] == "list_card"


async def test_a_run_reports_each_steps_card_before_the_step() -> None:
    """A caller streaming a child (the crew's fan) hears each card as its step lands, so a
    working builder's chat shows it as it is made (BUILDER_AGENTS_PLAN B3b)."""
    turns = [
        LlmTurn("", (ToolCall("c1", "view_tool", {}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("", (ToolCall("c2", "web_sourced", {}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("done", (), "end_turn", LlmUsage(1, 1)),
    ]
    router, _ = router_with(turns)
    loop = AgentLoop(
        router,
        registry_with(make_tool("web_sourced", web_sourced), make_tool("view_tool", view_tool)),
    )
    heard: list[str] = []
    await loop.run(
        session=OWNER,
        scopes=("general",),
        conversation=[UserMessage(text="make it")],
        on_view=lambda v: heard.append(f"view:{v.view}"),
        on_tool=lambda name, _a, _ok: heard.append(f"tool:{name}"),
    )
    assert heard == ["view:list_card", "tool:view_tool", "tool:web_sourced"]


async def test_a_tools_own_progress_reaches_the_runs_activity_hook() -> None:
    """A child's render reports where it stands (BUILDER_AGENTS_PLAN B4c): `emit_progress`
    reaches `on_activity`, without the preview; with no hook a tool reports nothing."""

    async def rendering(arguments: dict, ctx: ToolContext) -> str:
        if ctx.emit_progress is not None:
            ctx.emit_progress(0, 0, None, "Queued 2nd for a render")
            ctx.emit_progress(3, 8, "data:image/png;base64,AA", None)
        return "done"

    def _turns() -> list[LlmTurn]:
        return [
            LlmTurn("", (ToolCall("c1", "rendering", {}),), "tool_use", LlmUsage(1, 1)),
            LlmTurn("ok", (), "end_turn", LlmUsage(1, 1)),
        ]

    heard: list[tuple[int, int, str | None]] = []
    router, _ = router_with(_turns())
    loop = AgentLoop(router, registry_with(make_tool("rendering", rendering)))
    await loop.run(
        session=OWNER,
        scopes=("general",),
        conversation=[UserMessage(text="paint")],
        on_activity=lambda step, total, label: heard.append((step, total, label)),
    )
    assert heard == [(0, 0, "Queued 2nd for a render"), (3, 8, None)]
    router, _ = router_with(_turns())
    quiet = AgentLoop(router, registry_with(make_tool("rendering", rendering)))
    assert (await run(quiet)).text == "ok"


async def test_persisted_step_summary_is_capped() -> None:
    # A child can read a 60k-char transcript; the STORED step summary is capped so the
    # trace stays bounded, while the model still saw the full result in-context this turn.
    big = "z" * 10_000

    async def huge(arguments: dict, ctx: ToolContext) -> str:
        return big

    turns = [
        LlmTurn("", (ToolCall("c1", "huge", {}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("ok", (), "end_turn", LlmUsage(1, 1)),
    ]
    router, _ = router_with(turns)
    loop = AgentLoop(router, registry_with(make_tool("huge", huge)))
    result = await run(loop)

    summary = result.tool_steps[0]["summary"]
    assert summary.endswith("[truncated]")
    assert len(summary) < len(big)


async def test_child_tool_step_text_offset_is_zero_before_the_final_answer() -> None:
    # The persisted child `content` is its FINAL answer; a tool call in an earlier turn (even
    # one that emitted preamble prose the final content doesn't carry) precedes that answer,
    # so its split point is 0 — not an offset past the end of the shown content.
    turns = [
        LlmTurn("Let me start. ", (ToolCall("c1", "search", {}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("Final answer", (), "end_turn", LlmUsage(1, 1)),
    ]
    router, _ = router_with(turns)
    loop = AgentLoop(router, registry_with(make_tool("search", search)))
    result = await run(loop)

    assert result.text == "Final answer"
    assert result.tool_steps[0]["text_offset"] == 0


async def test_forced_final_answer_carries_tool_steps_and_reasoning() -> None:
    # A capped sub-agent lands its answer via the forced-final synthesis path; that path must
    # still emit the run's tool steps + full reasoning, not only the happy end_turn path.
    turns = [
        LlmTurn("", (ToolCall("c1", "search", {"q": "a"}),), "tool_use", LlmUsage(1, 1), "r1"),
        LlmTurn("", (ToolCall("c2", "search", {"q": "b"}),), "tool_use", LlmUsage(1, 1), "r2"),
        LlmTurn("synthesized", (), "end_turn", LlmUsage(1, 1), "rf"),  # the forced final
    ]
    router, _ = router_with(turns)
    loop = AgentLoop(
        router, registry_with(make_tool("search", search)), guardrails=Guardrails(max_steps=2)
    )
    result = await loop.run(
        session=OWNER,
        scopes=("general",),
        conversation=[UserMessage(text="q")],
        force_final_answer=True,
    )

    assert result.stop_reason == "max_steps"
    assert result.text == "synthesized"
    assert [s["name"] for s in result.tool_steps] == ["search", "search"]
    assert result.reasoning == "r1r2rf"


async def test_force_final_answer_synthesizes_on_step_exhaustion() -> None:
    # A child that keeps tool-calling hits max_steps; with force_final_answer the loop
    # makes one final no-tools turn so the caller gets a real answer, not an empty one.
    turns = [
        LlmTurn("", (ToolCall("c", "search", {}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("", (ToolCall("c", "search", {}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("here is what I found", (), "end_turn", LlmUsage(1, 1)),  # the forced final
    ]
    router, fake = router_with(turns)
    loop = AgentLoop(
        router, registry_with(make_tool("search", search)), guardrails=Guardrails(max_steps=2)
    )
    result = await loop.run(
        session=OWNER,
        scopes=("general",),
        conversation=[UserMessage(text="q")],
        force_final_answer=True,
    )
    assert result.stop_reason == "max_steps"
    assert result.text == "here is what I found"
    # The forced final turn was made with NO tools offered, and at NONE effort (the
    # synthesis is mechanical — any thinking there caused a long apparent stall on box).
    assert fake.converse_calls[-1]["tools"] == []
    assert fake.converse_calls[-1]["reasoning_effort"] == "none"
    # …and it carries an explicit "synthesize as prose, no tool calls" directive as the
    # last user turn, so gpt-oss writes an answer instead of emitting its next search as
    # text (which surfaced as a raw {"query": …} child answer on the box).
    last_msg = fake.converse_calls[-1]["messages"][-1]
    assert isinstance(last_msg, UserMessage) and "no more tools" in last_msg.text.lower()


async def test_force_final_answer_synthesizes_on_cost_budget() -> None:
    # A force_final_answer child that trips its per-child TOKEN cap mid-tool-call used to
    # early-return the capped turn's empty text — surfaced as "(no answer; stopped: budget)"
    # (the iTTP cross-check). Now it makes the same one tool-free synthesis turn the step cap
    # does, so the caller gets a real answer while the stop reason stays "budget" (telemetry
    # still shows WHY it was cut, and the fan reads a budget-capped-but-answered child as ok).
    turns = [
        LlmTurn("", (ToolCall("c", "search", {}),), "tool_use", LlmUsage(10, 10)),  # trips the cap
        LlmTurn("here is what I found", (), "end_turn", LlmUsage(1, 1)),  # the forced final
    ]
    router, fake = router_with(turns)
    loop = AgentLoop(
        router, registry_with(make_tool("search", search)), guardrails=Guardrails(max_cost_tokens=5)
    )
    result = await loop.run(
        session=OWNER,
        scopes=("general",),
        conversation=[UserMessage(text="q")],
        force_final_answer=True,
    )
    assert result.stop_reason == "budget"  # still flagged budget-capped…
    assert result.text == "here is what I found"  # …but no longer an empty "(no answer)"
    assert fake.converse_calls[-1]["tools"] == []  # the synthesis turn was offered no tools
    last_msg = fake.converse_calls[-1]["messages"][-1]
    assert isinstance(last_msg, UserMessage) and "no more tools" in last_msg.text.lower()


async def test_force_final_answer_synthesizes_on_tree_budget_exhaustion() -> None:
    # The same guarantee when a child is cut by the SHARED tree pool rather than its own
    # token cap: it synthesizes from what it gathered instead of dying silently (the
    # cross-check-killed-mid-search failure mode), with the stop reason preserved.
    turns = [
        LlmTurn("", (ToolCall("c", "search", {}),), "tool_use", LlmUsage(10, 10)),  # drains pool
        LlmTurn("partial findings", (), "end_turn", LlmUsage(1, 1)),  # the forced final
    ]
    router, fake = router_with(turns)
    loop = AgentLoop(router, registry_with(make_tool("search", search)))
    tree = TreeState(tree_budget=20, root_reserve=5)  # children pool 15; one 20-tok call drains it
    result = await loop.run(
        session=OWNER,
        scopes=(),
        conversation=[UserMessage(text="hi")],
        depth=1,
        tree=tree,
        force_final_answer=True,
    )
    assert result.stop_reason == "tree_budget_exhausted"  # still flagged pool-exhausted…
    assert result.text == "partial findings"  # …but the child's work isn't lost
    assert fake.converse_calls[-1]["tools"] == []


async def test_force_final_answer_recovers_an_empty_final_turn() -> None:
    # gpt-oss occasionally returns an EMPTY end_turn (a 0-token completion) after a
    # productive tool chain — the loop used to accept it as the answer, surfacing
    # "(no answer; stopped: end_turn)" and wasting the whole chain (the TTP cross-check:
    # 21 tools, then an empty final). A force_final_answer child now routes an empty
    # natural end through the same forced-final synthesis so it lands on a real answer.
    turns = [
        LlmTurn("", (ToolCall("c", "search", {}),), "tool_use", LlmUsage(1, 1)),  # a real tool step
        LlmTurn("", (), "end_turn", LlmUsage(0, 0)),  # the empty final turn (the bug)
        LlmTurn("here is what I found", (), "end_turn", LlmUsage(1, 1)),  # the forced final
    ]
    router, fake = router_with(turns)
    loop = AgentLoop(
        router, registry_with(make_tool("search", search)), guardrails=Guardrails(max_steps=6)
    )
    result = await loop.run(
        session=OWNER,
        scopes=("general",),
        conversation=[UserMessage(text="q")],
        force_final_answer=True,
    )
    assert result.text == "here is what I found"  # not an empty "(no answer)"
    assert result.stop_reason == "end_turn"
    assert fake.converse_calls[-1]["tools"] == []  # the forced-final synthesis turn, no tools
    last_msg = fake.converse_calls[-1]["messages"][-1]
    assert isinstance(last_msg, UserMessage) and "no more tools" in last_msg.text.lower()


async def test_a_child_cut_off_before_any_tool_is_not_told_to_use_what_it_gathered() -> None:
    # 2027-01-01: helpers briefed to write 1,000 numbers with no tools thought through the
    # whole output cap, then the forced final told them to answer "from what you have already
    # gathered above" with nothing above, and two refused as research agents. A child with no
    # tool step behind it is asked only to write the answer now.
    turns = [
        LlmTurn("", (), "max_tokens", LlmUsage(1, 16384)),
        LlmTurn("7382\n149", (), "end_turn", LlmUsage(1, 1)),
    ]
    router, fake = router_with(turns)
    result = await AgentLoop(router, registry_with(make_tool("search", search))).run(
        session=OWNER,
        scopes=("general",),
        conversation=[UserMessage(text="write the numbers")],
        force_final_answer=True,
    )
    assert result.text == "7382\n149"
    assert result.stop_reason == "max_tokens"  # the caller still learns why the chain ended
    assert result.length_cut is False  # ...but the answer it got was written whole
    last_msg = fake.converse_calls[-1]["messages"][-1]
    assert isinstance(last_msg, UserMessage) and last_msg.text == NOTHING_GATHERED_DIRECTIVE
    assert "gathered" not in last_msg.text.lower()
    assert fake.converse_calls[-1]["tools"] == []


async def test_a_forced_final_cut_mid_answer_is_marked_length_cut() -> None:
    # The synthesis runs under the same output cap; a child capped on steps whose synthesis is
    # then cut keeps "max_steps" as its stop, so the cut has to ride on its own flag.
    turns = [
        LlmTurn("", (ToolCall("c", "search", {}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("half the li", (), "max_tokens", LlmUsage(1, 1)),
    ]
    router, fake = router_with(turns)
    loop = AgentLoop(
        router, registry_with(make_tool("search", search)), guardrails=Guardrails(max_steps=1)
    )
    result = await loop.run(
        session=OWNER,
        scopes=("general",),
        conversation=[UserMessage(text="q")],
        force_final_answer=True,
    )
    assert result.stop_reason == "max_steps"
    assert result.length_cut is True
    last_msg = fake.converse_calls[-1]["messages"][-1]
    assert isinstance(last_msg, UserMessage) and last_msg.text != NOTHING_GATHERED_DIRECTIVE


async def test_a_length_cut_answer_round_is_marked_length_cut() -> None:
    router, _ = router_with([LlmTurn("half a sen", (), "max_tokens", LlmUsage(1, 1))])
    result = await AgentLoop(router, registry_with()).run(
        session=OWNER, scopes=("general",), conversation=[UserMessage(text="q")]
    )
    assert result.length_cut is True


async def test_root_turn_keeps_an_empty_end_turn_unchanged() -> None:
    # The empty-final recovery is scoped to sub-agents (force_final_answer). The root turn's
    # empty end_turn is the user-facing turn, handled upstream — the loop must NOT inject a
    # synthesis retry there (that would double a legitimately-empty root turn's cost).
    router, fake = router_with([LlmTurn("", (), "end_turn", LlmUsage(1, 1))])
    loop = AgentLoop(router, registry_with(make_tool("search", search)))
    result = await loop.run(
        session=OWNER, scopes=("general",), conversation=[UserMessage(text="q")]
    )
    assert result.text == ""  # returned as-is
    assert result.stop_reason == "end_turn"
    assert len(fake.converse_calls) == 1  # no forced-final retry on the root path


async def test_soft_landing_nudges_a_child_to_finish_before_the_cap() -> None:
    # A few steps before the hard cap, a force-final-eligible run (a sub-agent) is asked
    # to wrap up — so it can land on end_turn instead of being force-cut at max_steps.
    # With max_steps=5 the warning fires at step 5-3=2 (3rd converse); the model then
    # stops calling tools and answers, so the run ends clean rather than truncated.
    turns = [
        LlmTurn("", (ToolCall("c", "search", {}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("", (ToolCall("c", "search", {}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("here is my answer", (), "end_turn", LlmUsage(1, 1)),  # complies with the nudge
    ]
    router, fake = router_with(turns)
    loop = AgentLoop(
        router, registry_with(make_tool("search", search)), guardrails=Guardrails(max_steps=5)
    )
    result = await loop.run(
        session=OWNER,
        scopes=("general",),
        conversation=[UserMessage(text="q")],
        force_final_answer=True,
    )
    # It ended cleanly on its own (end_turn), NOT force-cut at the cap (max_steps).
    assert result.stop_reason == "end_turn"
    assert result.text == "here is my answer"
    # The 3rd converse (index 2, where the nudge fires) carried the budget warning as its
    # last user turn; the earlier converses did not.
    assert isinstance(fake.converse_calls[2]["messages"][-1], UserMessage)
    assert "out of tool-call budget" in fake.converse_calls[2]["messages"][-1].text.lower()
    assert all(
        not (isinstance(m, UserMessage) and "budget" in m.text.lower())
        for m in fake.converse_calls[0]["messages"]
    )


async def test_consecutive_tool_errors_guardrail() -> None:
    forever = [LlmTurn("", (ToolCall("c", "boom", {}),), "tool_use", LlmUsage(1, 1))]
    router, _ = router_with(forever)
    loop = AgentLoop(
        router,
        registry_with(make_tool("boom", boom)),
        guardrails=Guardrails(max_consecutive_tool_errors=2),
    )
    result = await run(loop)
    assert result.stop_reason == "too_many_errors"


async def failing_quietly(arguments: dict, ctx: ToolContext) -> ToolOutput:
    return ToolOutput("the site said 429", failed=True, result_brief="nothing saved")


async def test_a_failed_output_shows_failed_but_is_not_an_error() -> None:
    # A save the site refused: the owner's row must not tick, but a run of retries is the
    # model working the problem, not a broken tool, so it must not stop the turn.
    turns = [
        LlmTurn("", (ToolCall("c1", "save", {}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("", (ToolCall("c2", "save", {}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("gave up", (), "end_turn", LlmUsage(1, 1)),
    ]
    router, _ = stream_router_with(turns)
    loop = AgentLoop(
        router,
        registry_with(make_tool("save", failing_quietly)),
        guardrails=Guardrails(max_consecutive_tool_errors=2),
    )
    events = await collect(loop)
    results = [e for e in events if isinstance(e, ToolResultEvent)]
    assert [r.ok for r in results] == [False, False]
    assert results[0].result_brief == "nothing saved" and results[0].failed
    done = [e for e in events if isinstance(e, DoneEvent)]
    assert done and done[0].stop_reason == "end_turn"


async def test_cost_budget_guardrail() -> None:
    forever = [LlmTurn("", (ToolCall("c", "search", {}),), "tool_use", LlmUsage(10, 10))]
    router, _ = router_with(forever)
    loop = AgentLoop(
        router, registry_with(make_tool("search", search)), guardrails=Guardrails(max_cost_tokens=5)
    )
    result = await run(loop)
    assert result.stop_reason == "budget"


async def test_unknown_tool_is_a_recoverable_error() -> None:
    turns = [
        LlmTurn("", (ToolCall("c1", "ghost", {}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("recovered", (), "end_turn", LlmUsage(1, 1)),
    ]
    router, fake = router_with(turns)
    result = await run(AgentLoop(router, registry_with(make_tool("search", search))))
    assert result.text == "recovered"
    fed_back = fake.converse_calls[1]["messages"][-1].results[0]
    assert fed_back.is_error and "tool not available" in fed_back.content


async def test_a_tool_outside_the_allowlist_is_refused_at_dispatch() -> None:
    """The allowlist is a dispatch-time boundary, not just visibility: a model that
    names a registered tool it was NOT granted is refused, never run — so a
    knowledge agent can't reach a web tool it wasn't allowlisted (the #9 guard)."""
    calls: list[str] = []

    async def web_handler(arguments: dict, ctx: ToolContext) -> str:
        calls.append("ran")
        return "should never run"

    turns = [
        LlmTurn("", (ToolCall("c1", "web_search", {}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("done", (), "end_turn", LlmUsage(1, 1)),
    ]
    router, fake = router_with(turns)
    registry = registry_with(
        make_tool("search", search), make_tool("web_search", web_handler, permission="web")
    )
    # allow=None (the default knowledge agent) never admits the web tool.
    result = await AgentLoop(router, registry).run(
        session=OWNER, scopes=("general",), conversation=[UserMessage(text="hi")]
    )
    assert result.text == "done"
    assert calls == []  # the handler never ran
    fed_back = fake.converse_calls[1]["messages"][-1].results[0]
    assert fed_back.is_error and "tool not available" in fed_back.content


async def test_buffer_retry_path_honors_persona_prompt_and_allowlist() -> None:
    """The buffered (reflexion) produce-step must use the selected agent's prompt
    and tool allowlist, exactly like the live-stream path."""
    router, fake = router_with([LlmTurn("a plain answer", (), "end_turn", LlmUsage(1, 1))])
    registry = registry_with(
        make_tool("search", search), make_tool("web_search", search, permission="web")
    )
    events = [
        ev
        async for ev in AgentLoop(router, registry).run_stream(
            session=OWNER,
            scopes=("general",),
            conversation=[UserMessage(text="hi")],
            buffer_retry=True,
            system="PERSONA PROMPT",
            tools_allow=frozenset({"web_search"}),
        )
    ]
    assert any(e.type == "done" for e in events)
    # The buffered path goes through converse (not converse_stream).
    assert fake.converse_calls[0]["system"] == "PERSONA PROMPT"
    assert {t.name for t in fake.converse_calls[0]["tools"]} == {"web_search"}


# --- run_stream (streaming twin) --------------------------------------------


def stream_router_with(
    turns: list[LlmTurn], stream_chunks: list[list[str]] | None = None
) -> tuple[LlmRouter, FakeLlmClient]:
    fake = FakeLlmClient(turns=turns, stream_chunks=stream_chunks or [])
    return LlmRouter({"local": fake}, {"agent.turn": ("local", "test-model")}), fake


def stream_router_local(
    turns: list[LlmTurn],
    stream_chunks: list[list[str]] | None = None,
    model: str = "gpt-oss-120b",
) -> tuple[LlmRouter, FakeLlmClient]:
    """A router pinned to a local provider — by default gpt-oss, the harmony route whose
    tool-call rounds can leak analysis onto the content channel."""
    fake = FakeLlmClient(turns=turns, stream_chunks=stream_chunks or [])
    # Pin agent.turn so the task route (local) wins over the prompt's strength tier — otherwise
    # the tier would resolve to the default cloud model and the local client wouldn't be hit.
    return (
        LlmRouter(
            {"local": fake},
            {"agent.turn": ("local", model)},
            pinned=frozenset({"agent.turn"}),
        ),
        fake,
    )


async def collect(
    loop: AgentLoop, scopes: tuple[str, ...] = ("general",), message: str = "what do I know?"
) -> list[ChatEvent]:
    return [
        event
        async for event in loop.run_stream(
            session=OWNER, scopes=scopes, conversation=[UserMessage(text=message)]
        )
    ]


async def _progress_tool(arguments: dict, ctx: ToolContext) -> str:
    # A tool that reports progress mid-execution: an image-gen step+preview tick, then
    # a multi-phase tool's text label tick (analyze_video's pattern).
    assert ctx.emit_progress is not None
    ctx.emit_progress(5, 20, "data:image/jpeg;base64,AAA", None)
    ctx.emit_progress(0, 0, None, "Analyzing frame 12/30")
    return "rendered"


async def test_run_stream_interleaves_tool_progress_before_the_result() -> None:
    turns = [
        LlmTurn("", (ToolCall("c1", "render", {}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("done", (), "end_turn", LlmUsage(1, 1)),
    ]
    router, _ = stream_router_with(turns)
    loop = AgentLoop(router, registry_with(make_tool("render", _progress_tool)))
    events = await collect(loop)

    progress = [e for e in events if isinstance(e, ToolProgressEvent)]
    assert [(p.step, p.total, p.preview, p.label) for p in progress] == [
        (5, 20, "data:image/jpeg;base64,AAA", None),
        (0, 0, None, "Analyzing frame 12/30"),
    ]
    assert all(p.tool_call_id == "c1" for p in progress)
    # Every progress tick lands BEFORE the tool's result (it streamed while running).
    last_progress = max(i for i, e in enumerate(events) if isinstance(e, ToolProgressEvent))
    first_result = next(i for i, e in enumerate(events) if isinstance(e, ToolResultEvent))
    assert last_progress < first_result


async def test_run_stream_deferred_tool_ends_the_turn() -> None:
    # A single scripted turn calls the deferred tool. The loop must stream the
    # task_status view and finish with stop_reason="deferred" WITHOUT calling the model
    # again — only one turn is scripted, so a second model call would exhaust the fake
    # and raise. This is the turn-ending contract (DEFERRED_TOOL_CALLS_PLAN.md P2).
    turns = [LlmTurn("", (ToolCall("c1", "defer", {}),), "tool_use", LlmUsage(1, 1))]
    router, _ = stream_router_with(turns)
    loop = AgentLoop(router, registry_with(make_tool("defer", deferred_tool)))
    events = await collect(loop)

    views = [e for e in events if isinstance(e, ToolViewEvent)]
    assert len(views) == 1 and views[0].view.view == "task_status"
    done = [e for e in events if isinstance(e, DoneEvent)]
    assert len(done) == 1 and done[0].stop_reason == "deferred"
    # The turn ended on the deferral: exactly one tool call, no second model turn.
    assert sum(isinstance(e, ToolCallEvent) for e in events) == 1
    assert done[0] is events[-1]  # nothing trails the terminal done for a jerv-style turn


async def test_run_stream_a_halting_tool_ends_the_turn_with_its_own_reason() -> None:
    # `ask_owner` "and stop". Only ONE model turn is scripted, so a second model call
    # would exhaust the fake and raise — that is the assertion that matters: nothing the
    # model would have done after asking gets a chance to run. The stop reason is the
    # tool's own, because the note conversation reads it back to decide the thread is
    # `waiting_on_owner` rather than `settled` (plan constraint 6).
    turns = [LlmTurn("", (ToolCall("c1", "ask", {}),), "tool_use", LlmUsage(1, 1))]
    router, _ = stream_router_with(turns)
    loop = AgentLoop(router, registry_with(make_tool("ask", halting_tool, permission="mutate")))
    events = await collect(loop)

    done = [e for e in events if isinstance(e, DoneEvent)]
    assert len(done) == 1 and done[0].stop_reason == "awaiting_owner"
    assert sum(isinstance(e, ToolCallEvent) for e in events) == 1
    # The call's own result still reaches the transcript: what the turn already did
    # stands, it is only what comes AFTER that is refused.
    results = [e for e in events if isinstance(e, ToolResultEvent)]
    assert len(results) == 1 and results[0].ok is True


@pytest.mark.parametrize("streaming", [True, False])
async def test_a_plan_draft_holds_the_rest_of_its_round(streaming: bool) -> None:
    # Owner, 2026-12-15: nothing is worked before the plan is approved. A call sent beside
    # `plan` in the same message gets a "not run" result and never reaches its handler.
    ran: list[str] = []

    async def drafts(arguments: dict, ctx: ToolContext) -> ToolOutput:
        return ToolOutput("saved the draft", halt=AWAITING_APPROVAL)

    async def works(arguments: dict, ctx: ToolContext) -> str:
        ran.append("work")
        return "did the work"

    calls = (ToolCall("c1", "draft", {}), ToolCall("c2", "work", {}))
    turns = [LlmTurn("", calls, "tool_use", LlmUsage(1, 1))]
    registry = registry_with(
        make_tool("draft", drafts, permission="mutate"),
        make_tool("work", works, permission="mutate"),
    )
    if streaming:
        router, _ = stream_router_with(turns)
        events = await collect(AgentLoop(router, registry))
        done = [e for e in events if isinstance(e, DoneEvent)]
        assert done[0].stop_reason == AWAITING_APPROVAL
        results = [e for e in events if isinstance(e, ToolResultEvent)]
        assert [r.ok for r in results] == [True, False]
        assert results[1].summary == HELD_RESULT
    else:
        router, _ = router_with(turns)
        result = await run(AgentLoop(router, registry))
        assert result.stop_reason == AWAITING_APPROVAL
    assert ran == []


async def test_a_halting_tool_ends_the_non_streaming_turn_too() -> None:
    # The note conversation drives run_stream, but "the turn stops here" is the property
    # the tool exists for — a property of the LOOP, not of which entry point a caller
    # happened to pick. One scripted turn again: a second model call would raise.
    turns = [LlmTurn("", (ToolCall("c1", "ask", {}),), "tool_use", LlmUsage(1, 1))]
    router, _ = router_with(turns)
    loop = AgentLoop(router, registry_with(make_tool("ask", halting_tool, permission="mutate")))

    result = await run(loop)

    assert result.stop_reason == "awaiting_owner"
    assert result.steps == 1


async def test_run_stream_cancels_an_in_flight_tool_when_the_turn_is_cancelled() -> None:
    # The tool dispatch runs as its own task while the loop drains its live events. A
    # turn canceled mid-tool (an explicit Stop) must propagate INTO that task — else a
    # spawn_subagent fan's children keep grinding the GPU long after the parent ended.
    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def blocks(arguments: dict, ctx: ToolContext) -> str:
        started.set()
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            cancelled.set()
            raise
        return "never"

    turns = [LlmTurn("", (ToolCall("c1", "blocks", {}),), "tool_use", LlmUsage(1, 1))]
    router, _ = stream_router_with(turns)
    loop = AgentLoop(router, registry_with(make_tool("blocks", blocks)))

    async def drive() -> None:
        async for _event in loop.run_stream(
            session=OWNER, scopes=("general",), conversation=[UserMessage(text="go")]
        ):
            pass

    task = asyncio.ensure_future(drive())
    await asyncio.wait_for(started.wait(), timeout=1)
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
    # The in-flight tool saw the cancellation (its own task was canceled, not just the
    # loop's await) — so a sub-agent fan dispatched here would tear down its children.
    await asyncio.wait_for(cancelled.wait(), timeout=1)
    assert cancelled.is_set()


async def test_run_stream_emits_no_progress_for_a_silent_tool() -> None:
    # A tool that never calls emit_progress yields no ToolProgressEvent — the
    # interleave is invisible to every existing tool.
    turns = [
        LlmTurn("", (ToolCall("c1", "search", {}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("done", (), "end_turn", LlmUsage(1, 1)),
    ]
    router, _ = stream_router_with(turns)
    loop = AgentLoop(router, registry_with(make_tool("search", search)))
    events = await collect(loop)
    assert not any(isinstance(e, ToolProgressEvent) for e in events)


async def test_run_stream_emits_usage_when_a_context_window_is_given() -> None:
    # With a context window, each model turn rides a UsageEvent the PWA's meter
    # reads — here a two-step turn emits one per step, carrying that step's prompt
    # (the context-fill numerator) and the window denominator.
    turns = [
        LlmTurn("checking", (ToolCall("c1", "search", {}),), "tool_use", LlmUsage(1000, 50)),
        LlmTurn("done", (), "end_turn", LlmUsage(1800, 20)),
    ]
    router, _ = stream_router_with(turns)
    loop = AgentLoop(router, registry_with(make_tool("search", search)))
    events = [
        event
        async for event in loop.run_stream(
            session=OWNER,
            scopes=("general",),
            conversation=[UserMessage(text="what do I know?")],
            context_window=32768,
        )
    ]
    usage = [e for e in events if isinstance(e, UsageEvent)]
    # A new chat's first step opens on an estimate (see the test below); then one per step.
    assert usage[1:] == [
        UsageEvent(input_tokens=1000, output_tokens=50, context_window=32768, slot="interactive"),
        UsageEvent(input_tokens=1800, output_tokens=20, context_window=32768, slot="interactive"),
    ]


async def test_a_tool_sees_the_window_and_the_fill_of_the_step_before_it() -> None:
    # read_pdf sizes a read to the room left: it needs the window, the chat's fill to start
    # from, and each finished step's prompt and output.
    seen: list[tuple[int | None, int]] = []

    async def peek(args: dict, ctx: ToolContext) -> str:
        seen.append((ctx.context.window, ctx.context.used))
        return "ok"

    turns = [
        LlmTurn("", (ToolCall("c1", "peek", {}),), "tool_use", LlmUsage(1000, 50)),
        LlmTurn("", (ToolCall("c2", "peek", {}),), "tool_use", LlmUsage(1800, 20)),
        LlmTurn("done", (), "end_turn", LlmUsage(2000, 5)),
    ]
    router, _ = stream_router_with(turns)
    loop = AgentLoop(router, registry_with(make_tool("peek", peek)))
    async for _ in loop.run_stream(
        session=OWNER,
        scopes=("general",),
        conversation=[UserMessage(text="read it")],
        context_window=32768,
        context_seed=700,
    ):
        pass
    assert seen == [(32768, 1050), (32768, 1820)]


async def test_a_new_chats_first_step_shows_its_prompt_before_it_streams() -> None:
    # A new chat has no earlier fill to start the meter from, and a base of 0 read as
    # "780 of 1M" for the whole first step of a 51k prompt. The step now opens on the
    # estimated prompt, system prompt and tool schemas included, before any text streams.
    turns = [LlmTurn("hello", (), "end_turn", LlmUsage(52_000, 5))]
    router, _ = stream_router_with(turns)
    loop = AgentLoop(router, registry_with(make_tool("search", search)))
    events = [
        event
        async for event in loop.run_stream(
            session=OWNER,
            scopes=("general",),
            conversation=[UserMessage(text="Hi")],
            context_window=1_000_000,
        )
    ]
    first = next(i for i, e in enumerate(events) if isinstance(e, UsageEvent))
    assert not any(isinstance(e, TextDelta) for e in events[:first])
    opening = events[first]
    assert isinstance(opening, UsageEvent)
    assert opening.output_tokens == 0
    # More than the owner's two characters: the system prompt and tools are in it.
    assert opening.input_tokens > 500
    assert [e for e in events if isinstance(e, UsageEvent)][-1].input_tokens == 52_000


async def test_only_the_first_step_is_estimated_even_without_usage() -> None:
    # A provider that reports no usage leaves the real figure at 0; later steps must not
    # re-estimate, or the meter would jump between the estimate and the output each step.
    turns = [
        LlmTurn("", (ToolCall("c1", "search", {}),), "tool_use", LlmUsage(0, 0)),
        LlmTurn("done", (), "end_turn", LlmUsage(0, 0)),
    ]
    router, _ = stream_router_with(turns)
    loop = AgentLoop(router, registry_with(make_tool("search", search)))
    usage = [
        e
        async for e in loop.run_stream(
            session=OWNER,
            scopes=("general",),
            conversation=[UserMessage(text="Hi")],
            context_window=1_000_000,
        )
        if isinstance(e, UsageEvent)
    ]
    assert [e.input_tokens > 0 for e in usage] == [True, False, False]


async def test_a_follow_up_keeps_its_real_fill_as_the_base() -> None:
    # A later turn starts from the fill the last turn measured, never from an estimate.
    turns = [LlmTurn("hello", (), "end_turn", LlmUsage(52_000, 5))]
    router, _ = stream_router_with(turns)
    loop = AgentLoop(router, registry_with())
    usage = [
        e
        async for e in loop.run_stream(
            session=OWNER,
            scopes=("general",),
            conversation=[UserMessage(text="and then?")],
            context_window=1_000_000,
            context_seed=51_000,
        )
        if isinstance(e, UsageEvent)
    ]
    assert [e.input_tokens for e in usage] == [52_000]


async def test_an_unresolvable_route_skips_the_first_step_estimate() -> None:
    turns = [LlmTurn("hello", (), "end_turn", LlmUsage(52_000, 5))]
    router, _ = stream_router_with(turns)

    async def broken(*_a: object, **_k: object) -> tuple[str, str]:
        raise RuntimeError("no route")

    router.effective_spec = broken  # type: ignore[method-assign]
    loop = AgentLoop(router, registry_with())
    usage = [
        e
        async for e in loop.run_stream(
            session=OWNER,
            scopes=("general",),
            conversation=[UserMessage(text="Hi")],
            context_window=1_000_000,
        )
        if isinstance(e, UsageEvent)
    ]
    assert [e.input_tokens for e in usage] == [52_000]


async def test_usage_names_the_slot_the_loop_is_pinned_to() -> None:
    # A plan step's loop runs in the scheduled slot; its usage says so, so the meter files the
    # fill under that slot instead of the chat's.
    turns = [LlmTurn("done", (), "end_turn", LlmUsage(500, 5))]
    router, _ = stream_router_with(turns)
    loop = AgentLoop(router, registry_with(), slot_role=SlotRole.SCHEDULED)
    events = [
        event
        async for event in loop.run_stream(
            session=OWNER,
            scopes=("general",),
            conversation=[UserMessage(text="next step")],
            context_window=1_000_000,
        )
    ]
    assert {e.slot for e in events if isinstance(e, UsageEvent)} == {"scheduled"}


async def test_run_stream_emits_a_live_running_estimate_while_it_streams(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # As a step STREAMS, the meter should climb — the loop emits a throttled running count
    # (the last-known REAL prompt size + tokens generated so far) between the coarse
    # end-of-step events. Drive the throttle clock so a tick fires per chunk, then assert an
    # intermediate UsageEvent lands BEFORE the exact end-of-step one, and the exact one closes.
    import jbrain.agent.loop as loop_mod

    clock = iter([100.0, 101.0, 102.0, 103.0, 104.0, 105.0, 106.0, 107.0])
    monkeypatch.setattr(loop_mod.time, "monotonic", lambda: next(clock))

    router, _ = stream_router_with(
        [LlmTurn("hello world", (), "end_turn", LlmUsage(1234, 7))],
        stream_chunks=[["hello ", "world"]],
    )
    loop = AgentLoop(router, registry_with(make_tool("search", search)))
    usage = [
        e
        async for e in loop.run_stream(
            session=OWNER,
            scopes=("general",),
            conversation=[UserMessage(text="hi")],
            context_window=32768,
            context_seed=1000,  # the prior turn's fill — the live base, never a char estimate
        )
        if isinstance(e, UsageEvent)
    ]
    # A live tick rode the stream: its input is the SEEDED real base (1000, not a char
    # estimate, and never dipping below it), output is a running count. The exact end-of-step
    # event still closes and corrects both to the real 1234/7.
    assert len(usage) >= 2
    assert usage[-1] == UsageEvent(
        input_tokens=1234, output_tokens=7, context_window=32768, slot="interactive"
    )
    live = usage[0]
    assert live.context_window == 32768
    assert live.input_tokens == 1000  # the seeded real base, held until the exact event lands
    assert live.output_tokens > 0  # running generated-token count


async def test_run_stream_omits_usage_without_a_context_window() -> None:
    # The default (no window): the stream is byte-for-byte what it was before — no
    # UsageEvent — so existing callers/tests are untouched.
    loop = AgentLoop(router_with([])[0], registry_with(make_tool("search", search)))
    events = await collect(loop)
    assert not any(isinstance(e, UsageEvent) for e in events)


async def test_run_stream_streams_text_then_done() -> None:
    router, _ = stream_router_with(
        [LlmTurn("here you go", (), "end_turn", LlmUsage(1, 1))],
        stream_chunks=[["here ", "you go"]],
    )
    events = await collect(AgentLoop(router, registry_with(make_tool("search", search))))
    # A zero-retrieval substantive answer now carries the neutral general-knowledge
    # label after `done` (its own dedicated test covers the gating; here it just
    # rides at the tail of the otherwise-mechanical stream).
    assert events == [
        TextDelta(text="here "),
        TextDelta(text="you go"),
        DoneEvent(stop_reason="end_turn"),
        GeneralKnowledgeEvent(),
    ]


async def test_run_stream_emits_reasoning_before_answer() -> None:
    # A reasoning-capable turn streams its thinking trace; the loop relays it as a
    # ReasoningDelta ahead of the answer text, never folding it into the answer.
    router, _ = stream_router_with(
        [LlmTurn("the answer", (), "end_turn", LlmUsage(1, 1), reasoning="let me think")],
        stream_chunks=[["the answer"]],
    )
    events = await collect(AgentLoop(router, registry_with(make_tool("search", search))))
    assert events[0] == ReasoningDelta(text="let me think")
    assert events[1] == TextDelta(text="the answer")
    # The reasoning text never leaks into the answer deltas.
    assert all(e.text != "let me think" for e in events if isinstance(e, TextDelta))


async def test_run_stream_emits_tool_call_and_result_around_dispatch() -> None:
    turns = [
        LlmTurn(
            "let me check", (ToolCall("c1", "search", {"q": "x"}),), "tool_use", LlmUsage(10, 5)
        ),
        LlmTurn("the answer", (), "end_turn", LlmUsage(8, 3)),
    ]
    router, _ = stream_router_with(turns, stream_chunks=[["let me ", "check"], ["the answer"]])
    events = await collect(AgentLoop(router, registry_with(make_tool("search", search))))
    # `search` here surfaces no sources (a plain str), so the grounding corpus is
    # empty; the substantive answer therefore tails with the neutral general-
    # knowledge label after `done`.
    assert events == [
        TextDelta(text="let me "),
        TextDelta(text="check"),
        # The call's arguments show as they are written, before the call itself runs.
        ToolCallDelta(index=0, name="search", text='{"q": "x"}', chars=10),
        ToolCallEvent(id="c1", name="search", arguments={"q": "x"}),
        ToolResultEvent(tool_call_id="c1", ok=True, summary="found: x"),
        # The stretch after a tool round starts its own paragraph (`_ProseBreaks`).
        TextDelta(text="\n\nthe answer"),
        DoneEvent(stop_reason="end_turn"),
        GeneralKnowledgeEvent(),
    ]


async def test_run_stream_starts_a_new_paragraph_after_each_tool_round() -> None:
    """Qwen writes "…the manifest." then calls a tool, then "**Roughly 190 hours**". Glued, the
    full stop has no space after it, so read-aloud held the first stretch until the next one
    ended, and the bubble showed one run-on paragraph. The model's own round text, which the
    next round is sent, is left as it wrote it."""
    turns = [
        LlmTurn("I'll check.", (ToolCall("c1", "search", {"q": "a"}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("Found it.\n", (ToolCall("c2", "search", {"q": "b"}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("**Done.**", (), "end_turn", LlmUsage(1, 1)),
    ]
    router, fake = stream_router_with(
        turns, stream_chunks=[["I'll check."], ["Found it.\n"], ["**Done.**"]]
    )
    events = await collect(AgentLoop(router, registry_with(make_tool("search", search))))
    acc = TranscriptAccumulator()
    for e in events:
        acc.feed(e)
    assert acc.answer_text == "I'll check.\n\nFound it.\n\n\n**Done.**"
    sent = [m for m in fake.stream_calls[2]["messages"] if isinstance(m, AssistantMessage)]
    assert [m.text for m in sent[-2:]] == ["I'll check.", "Found it.\n"]


def test_prose_breaks_only_between_stretches_of_answer() -> None:
    prose = _ProseBreaks()
    prose.mark()  # nothing written yet: a turn that opens with a tool gets no leading break
    assert prose.text("Hi.") == "Hi."
    assert prose.text(" More") == " More"  # the same round runs on as the model wrote it
    prose.mark()
    # Exactly one break, whatever the round opens with, so the replay can take it off again.
    assert prose.text(" ") == "\n\n "
    assert prose.text("Next") == "Next"
    prose.mark()
    assert prose.text("\nAfter") == "\n\n\nAfter"


async def test_run_stream_reclassifies_a_leaked_tool_round_analysis_on_the_local_route() -> None:
    # The local gpt-oss harmony route can emit a tool-call round's ANALYSIS on the content
    # channel (seen after a tool result in a multi-tool turn). That content is leaked thinking,
    # not the answer — it streams live (so the answer never stalls) but a ReasoningReclassify
    # then moves it out of the answer and into the thinking trace once the tool call is known.
    turns = [
        LlmTurn(
            "We produced the report. Now call write_plan_result, then confirm.",
            (ToolCall("c1", "search", {"q": "x"}),),
            "tool_use",
            LlmUsage(10, 5),
        ),
        LlmTurn("Step 3 done — generated the comparison.", (), "end_turn", LlmUsage(8, 3)),
    ]
    router, _ = stream_router_local(
        turns,
        stream_chunks=[
            ["We produced the report. Now call write_plan_result, then confirm."],
            ["Step 3 done — generated the comparison."],
        ],
    )
    events = await collect(AgentLoop(router, registry_with(make_tool("search", search))))
    # The leaked round streams live as answer, THEN a reclassify names it for relocation.
    reclassified = [e.text for e in events if isinstance(e, ReasoningReclassify)]
    assert reclassified == ["We produced the report. Now call write_plan_result, then confirm."]
    # Folding the stream to the persisted transcript, the leak lands in the thinking trace and
    # the answer is only the final, genuine reply — never glued in front of it.
    acc = TranscriptAccumulator()
    for e in events:
        acc.feed(e)
    assert acc.answer_text == "Step 3 done — generated the comparison."
    assert "write_plan_result" not in acc.answer_text
    assert "Now call write_plan_result" in acc.reasoning_text


async def test_run_stream_keeps_a_think_tag_models_narration_in_the_answer() -> None:
    """Qwen Flash-Next puts its thinking on reasoning_content, so the text it writes between
    tools is narration meant for the owner. Reclassifying it (the gpt-oss treatment) made the
    answer he was reading vanish into the trace each time the model went back to thinking."""
    turns = [
        LlmTurn(
            "Found two orders — checking the older one.",
            (ToolCall("c1", "search", {"q": "x"}),),
            "tool_use",
            LlmUsage(10, 5),
            reasoning="which order",
        ),
        LlmTurn(" It is order 18758819.", (), "end_turn", LlmUsage(8, 3)),
    ]
    router, _ = stream_router_local(
        turns,
        stream_chunks=[
            ["Found two orders — checking the older one."],
            [" It is order 18758819."],
        ],
        model="test-gufo-flash",
    )
    events = await collect(AgentLoop(router, registry_with(make_tool("search", search))))
    assert not any(isinstance(e, ReasoningReclassify) for e in events)
    acc = TranscriptAccumulator()
    for e in events:
        acc.feed(e)
    assert acc.answer_text == "Found two orders — checking the older one.\n\n It is order 18758819."


async def test_run_still_hides_a_think_tag_sub_agents_tool_round_text() -> None:
    """A sub-agent's narration would be glued into the result its parent synthesizes, so the
    keep-narration rule is the owner-facing turn's alone."""
    turns = [
        LlmTurn(
            "Now search the follow-up.",
            (ToolCall("c1", "search", {"q": "x"}),),
            "tool_use",
            LlmUsage(10, 5),
        ),
        LlmTurn("Here are the URLs.", (), "end_turn", LlmUsage(8, 3)),
    ]
    router, _ = stream_router_local(
        turns,
        stream_chunks=[["Now search the follow-up."], ["Here are the URLs."]],
        model="test-gufo-flash",
    )
    reasoning: list[str] = []
    result = await AgentLoop(router, registry_with(make_tool("search", search))).run(
        session=OWNER,
        scopes=("general",),
        conversation=[UserMessage(text="scout this")],
        on_text=lambda _t: None,
        on_reasoning=reasoning.append,
    )
    assert result.text == "Here are the URLs."
    assert "Now search the follow-up" in "".join(reasoning)


async def test_run_stream_streams_the_final_answer_live_on_the_local_route() -> None:
    # The reported bug: on the local route the answer used to arrive as one lump because the
    # whole round was buffered. Now each content chunk of the final (non-tool) round streams
    # as its own TextDelta, so the answer renders token-by-token like the thinking trace.
    turns = [LlmTurn("the whole answer", (), "end_turn", LlmUsage(1, 1))]
    router, _ = stream_router_local(turns, stream_chunks=[["the ", "whole ", "answer"]])
    events = await collect(AgentLoop(router, registry_with(make_tool("search", search))))
    text_deltas = [e.text for e in events if isinstance(e, TextDelta)]
    assert text_deltas == ["the ", "whole ", "answer"]
    # No reclassify on a clean final-answer round.
    assert not any(isinstance(e, ReasoningReclassify) for e in events)


async def test_run_routes_a_leaked_tool_round_analysis_to_reasoning_on_the_local_route() -> None:
    # The sub-agent path (run, streamed to the fan via on_text/on_reasoning) reclassifies a
    # local tool-call round's content the same way run_stream does for the root turn. A
    # non-reasoning local model like the coder narrates between tools on the CONTENT channel
    # (it has no reasoning_content channel of its own), so without this its inter-tool thinking
    # would show as the child's answer, not its thinking — the coder-vs-gpt-oss gap in the fan.
    turns = [
        LlmTurn(
            "Great — that page confirms the launch. Now search the follow-up.",
            (ToolCall("c1", "search", {"q": "x"}),),
            "tool_use",
            LlmUsage(10, 5),
        ),
        LlmTurn("Here are the three best URLs.", (), "end_turn", LlmUsage(8, 3)),
    ]
    router, _ = stream_router_local(
        turns,
        stream_chunks=[
            ["Great — that page confirms the launch. Now search the follow-up."],
            ["Here are the three best URLs."],
        ],
    )
    loop = AgentLoop(router, registry_with(make_tool("search", search)))
    text: list[str] = []
    reasoning: list[str] = []
    result = await loop.run(
        session=OWNER,
        scopes=("general",),
        conversation=[UserMessage(text="scout this")],
        on_text=text.append,
        on_reasoning=reasoning.append,
    )
    # The final round IS the answer — it streams to on_text and returns as the result.
    assert "".join(text) == "Here are the three best URLs."
    assert result.text == "Here are the three best URLs."
    # The tool-round narration surfaces as the child's thinking, never its answer …
    assert "Now search the follow-up" in "".join(reasoning)
    assert "Now search the follow-up" not in "".join(text)
    # … and it is folded into the persisted reasoning trace so the child's transcript matches.
    assert "Now search the follow-up" in result.reasoning


async def test_run_stream_tool_result_carries_structured_sources() -> None:
    turns = [
        LlmTurn("", (ToolCall("c1", "search", {}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("done", (), "end_turn", LlmUsage(1, 1)),
    ]
    router, _ = stream_router_with(turns)
    events = await collect(AgentLoop(router, registry_with(make_tool("search", search_sourced))))
    result = next(e for e in events if isinstance(e, ToolResultEvent))
    assert result.summary == "found 1"
    assert result.sources == [NoteSource(note_id="n1", domain="general", snippet="hi")]


async def test_run_stream_tool_result_carries_web_sources() -> None:
    turns = [
        LlmTurn("", (ToolCall("c1", "web_search", {}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("done", (), "end_turn", LlmUsage(1, 1)),
    ]
    router, _ = stream_router_with(turns)
    events = await collect(AgentLoop(router, registry_with(make_tool("web_search", web_sourced))))
    result = next(e for e in events if isinstance(e, ToolResultEvent))
    assert result.web_sources == [WebSource(url="https://x.example/a", title="A page")]


async def test_run_stream_tool_result_carries_a_staged_proposal() -> None:
    turns = [
        LlmTurn("", (ToolCall("c1", "propose", {}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("done", (), "end_turn", LlmUsage(1, 1)),
    ]
    router, _ = stream_router_with(turns)
    events = await collect(AgentLoop(router, registry_with(make_tool("propose", propose_sourced))))
    result = next(e for e in events if isinstance(e, ToolResultEvent))
    assert result.proposal == ProposalRef(proposal_id="p9", kind="correction")


async def test_run_stream_emits_a_tool_view_after_its_result() -> None:
    turns = [
        LlmTurn("", (ToolCall("c1", "read_list", {}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("done", (), "end_turn", LlmUsage(1, 1)),
    ]
    router, _ = stream_router_with(turns)
    events = await collect(AgentLoop(router, registry_with(make_tool("read_list", view_tool))))
    # The view rides as its own event, right after the result it belongs to.
    types = [type(e).__name__ for e in events]
    assert types.index("ToolViewEvent") == types.index("ToolResultEvent") + 1
    view = next(e for e in events if isinstance(e, ToolViewEvent))
    assert view.tool_call_id == "c1" and view.view.view == "list_card"
    assert view.view.data == {"title": "Groceries"}


async def test_run_stream_emits_job_enqueued_when_a_tool_defers() -> None:
    turns = [
        LlmTurn("", (ToolCall("c1", "export", {}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("on it", (), "end_turn", LlmUsage(1, 1)),
    ]
    router, _ = stream_router_with(turns)
    events = await collect(AgentLoop(router, registry_with(make_tool("export", job_tool))))
    # The deferred-job event rides right after the result of the tool that enqueued it.
    types = [type(e).__name__ for e in events]
    assert types.index("JobEnqueuedEvent") == types.index("ToolResultEvent") + 1
    job = next(e for e in events if isinstance(e, JobEnqueuedEvent))
    assert job.job_id == "j7" and job.summary == "exporting your notes"


async def test_run_stream_no_job_event_when_tool_enqueues_nothing() -> None:
    turns = [
        LlmTurn("", (ToolCall("c1", "search", {}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("done", (), "end_turn", LlmUsage(1, 1)),
    ]
    router, _ = stream_router_with(turns)
    events = await collect(AgentLoop(router, registry_with(make_tool("search", search_sourced))))
    assert not any(isinstance(e, JobEnqueuedEvent) for e in events)


async def test_run_stream_no_view_when_tool_has_none() -> None:
    turns = [
        LlmTurn("", (ToolCall("c1", "search", {}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("done", (), "end_turn", LlmUsage(1, 1)),
    ]
    router, _ = stream_router_with(turns)
    events = await collect(AgentLoop(router, registry_with(make_tool("search", search_sourced))))
    assert not any(isinstance(e, ToolViewEvent) for e in events)


async def test_run_stream_tool_error_surfaces_in_result_event() -> None:
    turns = [
        LlmTurn("", (ToolCall("c1", "boom", {}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("recovered", (), "end_turn", LlmUsage(1, 1)),
    ]
    router, _ = stream_router_with(turns)
    events = await collect(AgentLoop(router, registry_with(make_tool("boom", boom))))
    result = next(e for e in events if isinstance(e, ToolResultEvent))
    # A raised exception becomes a recoverable, ACTIONABLE observation — it names the tool and
    # says what to do next, and does NOT leak the raw exception string ("nope") to the model.
    assert result.ok is False
    assert "boom" in result.summary and "did not run" in result.summary
    assert "nope" not in result.summary
    # The stream still settles cleanly after a recovered tool error. (The
    # substantive "recovered" answer retrieved nothing, so a neutral
    # general-knowledge label tails after the terminal done.)
    assert events[-2] == DoneEvent(stop_reason="end_turn")
    assert isinstance(events[-1], GeneralKnowledgeEvent)


async def test_run_stream_tool_error_echoes_a_call_example_when_the_tool_has_one() -> None:
    # A raised error on a tool that authored call examples echoes the first one — self-teaching
    # the exact argument shape (a raised error is often a malformed-args call).
    spec = ToolSpec(name="boomex", version=1, params={"type": "object"}, permission="read")
    tool = RegisteredTool(
        toolfile=ToolFile(spec=spec, description="the boomex tool", examples=({"q": "hi"},)),
        handler=boom,
    )
    turns = [
        LlmTurn("", (ToolCall("c1", "boomex", {}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("ok", (), "end_turn", LlmUsage(1, 1)),
    ]
    router, _ = stream_router_with(turns)
    events = await collect(AgentLoop(router, registry_with(tool)))
    result = next(e for e in events if isinstance(e, ToolResultEvent))
    assert result.ok is False
    assert "Example call:" in result.summary and '{"q": "hi"}' in result.summary


async def test_run_stream_max_steps_guardrail_emits_done() -> None:
    forever = [LlmTurn("", (ToolCall("c", "search", {}),), "tool_use", LlmUsage(1, 1))]
    router, _ = stream_router_with(forever)
    loop = AgentLoop(
        router, registry_with(make_tool("search", search)), guardrails=Guardrails(max_steps=2)
    )
    events = await collect(loop)
    assert events[-1] == DoneEvent(stop_reason="max_steps")
    # Two model turns, each emitting one tool_call + tool_result before the cap.
    assert sum(isinstance(e, ToolCallEvent) for e in events) == 2


async def test_run_stream_cost_budget_emits_done() -> None:
    forever = [LlmTurn("", (ToolCall("c", "search", {}),), "tool_use", LlmUsage(10, 10))]
    router, _ = stream_router_with(forever)
    loop = AgentLoop(
        router, registry_with(make_tool("search", search)), guardrails=Guardrails(max_cost_tokens=5)
    )
    events = await collect(loop)
    assert events[-1] == DoneEvent(stop_reason="budget")


async def test_run_stream_records_model_and_tool_steps() -> None:
    steps: list[tuple[str, str, bool]] = []

    class Recorder:
        async def step(self, *, idx: int, kind: str, name: str, ok: bool, cost_tokens: int) -> None:
            steps.append((kind, name, ok))

    turns = [
        LlmTurn("", (ToolCall("c1", "search", {"q": "x"}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("done", (), "end_turn", LlmUsage(1, 1)),
    ]
    router, _ = stream_router_with(turns)
    loop = AgentLoop(router, registry_with(make_tool("search", search)), recorder=Recorder())
    await collect(loop)
    assert steps == [
        ("model", "converse", True),
        ("tool", "search", True),
        ("model", "converse", True),
    ]


async def test_recorder_logs_model_and_tool_steps() -> None:
    steps: list[tuple[str, str, bool]] = []

    class Recorder:
        async def step(self, *, idx: int, kind: str, name: str, ok: bool, cost_tokens: int) -> None:
            steps.append((kind, name, ok))

    turns = [
        LlmTurn("", (ToolCall("c1", "search", {"q": "x"}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("done", (), "end_turn", LlmUsage(1, 1)),
    ]
    router, _ = router_with(turns)
    loop = AgentLoop(router, registry_with(make_tool("search", search)), recorder=Recorder())
    await run(loop)
    assert steps == [
        ("model", "converse", True),
        ("tool", "search", True),
        ("model", "converse", True),
    ]


# --- Reflexion (Loop 1) verify-and-annotate, default mode (b) ----------------


async def search_cholesterol(arguments: dict, ctx: ToolContext) -> ToolOutput:
    """A read that surfaces a source whose snippet the answer can (mis)ground in."""
    return ToolOutput(
        "found it",
        (NoteSource(note_id="n1", domain="health", snippet="cholesterol reading is elevated"),),
    )


async def stage_correction(arguments: dict, ctx: ToolContext) -> ToolOutput:
    return ToolOutput("staged it", proposal=ProposalRef(proposal_id="p1", kind="correction"))


async def stage_correction_sourced(arguments: dict, ctx: ToolContext) -> ToolOutput:
    """A mutating tool that also surfaces a source — so the turn is critique-worthy
    via the mutation AND has a non-empty corpus for the grounding check to run."""
    return ToolOutput(
        "staged it",
        (NoteSource(note_id="n1", domain="general", snippet="cholesterol reading is elevated"),),
        proposal=ProposalRef(proposal_id="p1", kind="correction"),
    )


async def find_me(arguments: dict, ctx: ToolContext) -> ToolOutput:
    """A graph answer: find_entity surfaces the owner entity with its aliases (the
    real-world name forms) and ZERO note sources — the bug case."""
    return ToolOutput(
        "- Me [person] (general)",
        entities=(
            EntityRef(
                entity_id="e1",
                label="Me",
                domain="general",
                aliases=["Jeffrey Mark Hopkins", "Jeff"],
            ),
        ),
    )


def _entity_turns() -> list[LlmTurn]:
    return [
        LlmTurn("", (ToolCall("c1", "find_entity", {}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("answer", (), "end_turn", LlmUsage(1, 1)),
    ]


def _sourced_turns() -> list[LlmTurn]:
    return [
        LlmTurn("", (ToolCall("c1", "search", {}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("answer", (), "end_turn", LlmUsage(1, 1)),
    ]


async def test_non_critique_turn_emits_no_verdict_and_streams_identically() -> None:
    # A greeting: no sources, no mutation, general scope only — the stream is
    # exactly what it was before reflexion (no tail verdict).
    router, _ = stream_router_with(
        [LlmTurn("hello there", (), "end_turn", LlmUsage(1, 1))],
        stream_chunks=[["hello ", "there"]],
    )
    events = await collect(AgentLoop(router, registry_with(make_tool("search", search))))
    assert events == [
        TextDelta(text="hello "),
        TextDelta(text="there"),
        DoneEvent(stop_reason="end_turn"),
    ]
    assert not any(isinstance(e, VerdictEvent) for e in events)


async def test_ungrounded_critique_turn_emits_a_verdict_after_done() -> None:
    # The turn surfaced a source (critique-worthy) but the answer's claim grounds
    # in nothing the source said → a tail VerdictEvent after DoneEvent.
    router, _ = stream_router_with(
        _sourced_turns(),
        stream_chunks=[[""], ["the roof needs replacing soon"]],
    )
    events = await collect(
        AgentLoop(router, registry_with(make_tool("search", search_cholesterol)))
    )
    assert isinstance(events[-2], DoneEvent)
    verdict = events[-1]
    assert isinstance(verdict, VerdictEvent)
    assert verdict.passed is False
    assert any("not grounded" in i for i in verdict.issues)
    # The structured field carries the verbatim ungrounded answer sentence (the PWA
    # anchors its inline flag against this), not the prose-prefixed issue string.
    assert verdict.ungrounded_claims == ["the roof needs replacing soon"]


async def test_grounded_critique_turn_emits_no_verdict() -> None:
    # Same critique-worthy turn, but the answer grounds in the source → a clean
    # pass, so no verdict is emitted (nothing to annotate).
    router, _ = stream_router_with(
        _sourced_turns(),
        stream_chunks=[[""], ["your cholesterol reading is elevated"]],
    )
    events = await collect(
        AgentLoop(router, registry_with(make_tool("search", search_cholesterol)))
    )
    assert isinstance(events[-1], DoneEvent)
    assert not any(isinstance(e, VerdictEvent) for e in events)


async def test_touching_a_sensitive_source_makes_the_turn_critique_worthy() -> None:
    # The turn surfaced a health-domain source → touched_sensitive → critique-worthy,
    # so an ungrounded answer (it ignored the cholesterol snippet) surfaces a verdict.
    router, _ = stream_router_with(
        _sourced_turns(),
        stream_chunks=[[""], ["the roof needs replacing soon"]],
    )
    events = await collect(
        AgentLoop(router, registry_with(make_tool("search", search_cholesterol))),
        scopes=("health",),
    )
    assert isinstance(events[-1], VerdictEvent) and events[-1].passed is False


async def test_held_sensitive_scope_without_retrieval_labels_general_knowledge() -> None:
    # A broadly-scoped (Full Brain) session that retrieved nothing: no sources, no
    # entities, no mutation. The touched-sensitive trigger does not fire (nothing
    # sensitive was actually touched) and the empty-corpus guard keeps grounding
    # unverifiable — so NO amber verdict (#226: don't cry wolf). But the answer is a
    # substantive claim from the model's own knowledge, so it now carries the neutral
    # general-knowledge provenance label instead of passing silently.
    router, _ = stream_router_with(
        [LlmTurn("the roof needs replacing", (), "end_turn", LlmUsage(1, 1))],
        stream_chunks=[["the roof needs replacing"]],
    )
    events = await collect(
        AgentLoop(router, registry_with(make_tool("search", search))),
        scopes=("general", "health", "finance", "location"),
    )
    assert not any(isinstance(e, VerdictEvent) for e in events)
    assert isinstance(events[-2], DoneEvent)
    assert isinstance(events[-1], GeneralKnowledgeEvent)


async def test_zero_retrieval_substantive_turn_labels_general_knowledge() -> None:
    # "What does Jeff stand for?" answered from the model's own world knowledge — no
    # tools, no sources, no entities. The answer makes a substantive claim, so a
    # single neutral GeneralKnowledgeEvent rides after done, and NO amber verdict.
    router, _ = stream_router_with(
        [LlmTurn("Jeff is a short form of Jeffrey.", (), "end_turn", LlmUsage(1, 1))],
        stream_chunks=[["Jeff is a short form of Jeffrey."]],
    )
    events = await collect(AgentLoop(router, registry_with(make_tool("search", search))))
    assert isinstance(events[-2], DoneEvent)
    assert isinstance(events[-1], GeneralKnowledgeEvent)
    assert not any(isinstance(e, VerdictEvent) for e in events)
    # Exactly one label — the two signals never co-occur on a turn.
    assert sum(isinstance(e, GeneralKnowledgeEvent) for e in events) == 1


async def test_general_knowledge_label_suppressed_for_a_non_kb_agent() -> None:
    # The same zero-retrieval substantive turn, but with general_knowledge_label=False
    # (a non-KB agent like jerv/teacher): no "not your notes" chip — there are no notes
    # to contrast with — yet the answer still streams and `done` still closes the turn.
    router, _ = stream_router_with(
        [LlmTurn("Jeff is a short form of Jeffrey.", (), "end_turn", LlmUsage(1, 1))],
        stream_chunks=[["Jeff is a short form of Jeffrey."]],
    )
    loop = AgentLoop(router, registry_with(make_tool("search", search)))
    events = [
        ev
        async for ev in loop.run_stream(
            session=OWNER,
            scopes=("general",),
            conversation=[UserMessage(text="what is jeff?")],
            general_knowledge_label=False,
        )
    ]
    assert isinstance(events[-1], DoneEvent)
    assert not any(isinstance(e, GeneralKnowledgeEvent) for e in events)


async def test_greeting_emits_no_general_knowledge_label() -> None:
    # A pure greeting (no substantive claim) retrieved nothing, but it carries no
    # checkable knowledge — so it stays silent: no label, no verdict.
    router, _ = stream_router_with(
        [LlmTurn("hello there!", (), "end_turn", LlmUsage(1, 1))],
        stream_chunks=[["hello there!"]],
    )
    events = await collect(AgentLoop(router, registry_with(make_tool("search", search))))
    assert isinstance(events[-1], DoneEvent)
    assert not any(isinstance(e, GeneralKnowledgeEvent) for e in events)
    assert not any(isinstance(e, VerdictEvent) for e in events)


async def test_graph_answered_turn_labels_no_general_knowledge() -> None:
    # The "What is my name?" turn grounded in retrieved entity aliases (non-empty
    # corpus) — neither the neutral label (that's zero-retrieval only) nor the amber
    # verdict (it grounded). The bubble shows nothing.
    router, _ = stream_router_with(
        _entity_turns(),
        stream_chunks=[[""], ["Your name is Jeffrey Mark Hopkins (Jeff)."]],
    )
    events = await collect(AgentLoop(router, registry_with(make_tool("find_entity", find_me))))
    assert isinstance(events[-1], DoneEvent)
    assert not any(isinstance(e, (GeneralKnowledgeEvent, VerdictEvent)) for e in events)


async def test_retrieved_ungrounded_turn_shows_verdict_not_general_knowledge() -> None:
    # A genuinely ungrounded RETRIEVED claim still flags amber (verdict), never the
    # neutral label — the two are mutually exclusive and retrieval picks the verdict.
    router, _ = stream_router_with(
        _sourced_turns(),
        stream_chunks=[[""], ["the roof needs replacing soon"]],
    )
    events = await collect(
        AgentLoop(router, registry_with(make_tool("search", search_cholesterol)))
    )
    assert isinstance(events[-1], VerdictEvent) and events[-1].passed is False
    assert not any(isinstance(e, GeneralKnowledgeEvent) for e in events)


async def test_a_staged_mutation_makes_the_turn_critique_worthy() -> None:
    # A staged proposal carries a write → critique-worthy even in general scope. The
    # tool also surfaces a source (a non-empty corpus), so the ungrounded answer is
    # actually checkable and flags.
    router, _ = stream_router_with(
        [
            LlmTurn("", (ToolCall("c1", "correct", {}),), "tool_use", LlmUsage(1, 1)),
            LlmTurn("unrelated prose", (), "end_turn", LlmUsage(1, 1)),
        ],
        stream_chunks=[[""], ["the unrelated prose stands alone"]],
    )
    events = await collect(
        AgentLoop(
            router,
            registry_with(
                make_tool("correct", stage_correction_sourced, permission="mutate", mutating=True)
            ),
        )
    )
    assert any(isinstance(e, VerdictEvent) for e in events)


async def test_graph_answered_turn_grounds_against_entity_aliases() -> None:
    # The headline fix: "What is my name?" answered "Jeffrey Mark Hopkins (Jeff)"
    # straight from the entity graph — entities surfaced (critique-worthy via entity
    # evidence), zero note sources. The answer grounds against the entity's aliases,
    # so NO VerdictEvent is emitted (it was being falsely flagged "not in your
    # notes" when grounding ran against an empty note-only corpus).
    router, _ = stream_router_with(
        _entity_turns(),
        stream_chunks=[[""], ["Your name is Jeffrey Mark Hopkins (Jeff)."]],
    )
    events = await collect(AgentLoop(router, registry_with(make_tool("find_entity", find_me))))
    assert isinstance(events[-1], DoneEvent)
    assert not any(isinstance(e, VerdictEvent) for e in events)


async def read_birthdate(arguments: dict, ctx: ToolContext) -> ToolOutput:
    """read_entity surfacing the owner subject with a current fact whose VALUE the
    answer quotes (a birth date) — the screenshot bug: the fact text must be in the
    grounding corpus or "born in 1986" falsely flags "not in your notes"."""
    return ToolOutput(
        "Me [Person] (general)\nfacts:\n- birthDate: Jeff's birth date is 1986-03-19",
        entities=(
            EntityRef(
                entity_id="e1",
                label="Me",
                domain="general",
                aliases=["Jeff"],
                facts=["Jeff's birth date is 1986-03-19"],
            ),
        ),
    )


async def test_graph_answer_citing_a_surfaced_entity_grounds() -> None:
    # The screenshot case verbatim: "What year was I born?" answered from the read
    # entity's birthDate fact, with a 【^1】 marker citing that surfaced entity. The
    # rephrased date ("March 19, 1986" vs the fact's ISO "1986-03-19") can't reach the
    # token-overlap bar, but the citation resolves to source #1 — so it grounds by
    # attribution and NO VerdictEvent / GeneralKnowledgeEvent is emitted (it was being
    # falsely flagged "not in your notes").
    router, _ = stream_router_with(
        [
            LlmTurn("", (ToolCall("c1", "read_entity", {}),), "tool_use", LlmUsage(1, 1)),
            LlmTurn("answer", (), "end_turn", LlmUsage(1, 1)),
        ],
        stream_chunks=[[""], ["You were born in 1986 — specifically on March 19, 1986 【^1】."]],
    )
    events = await collect(
        AgentLoop(router, registry_with(make_tool("read_entity", read_birthdate)))
    )
    assert isinstance(events[-1], DoneEvent)
    assert not any(isinstance(e, VerdictEvent) for e in events)
    assert not any(isinstance(e, GeneralKnowledgeEvent) for e in events)


async def test_graph_answer_reusing_fact_tokens_grounds_without_a_citation() -> None:
    # Even uncited, a fact-value answer grounds when it reuses the fact's tokens: the
    # read entity's fact statement is now in the corpus, so "Your birth date is
    # 1986-03-19" overlaps it. (Before the fix the corpus held only name + aliases.)
    router, _ = stream_router_with(
        [
            LlmTurn("", (ToolCall("c1", "read_entity", {}),), "tool_use", LlmUsage(1, 1)),
            LlmTurn("answer", (), "end_turn", LlmUsage(1, 1)),
        ],
        stream_chunks=[[""], ["Your birth date is 1986-03-19."]],
    )
    events = await collect(
        AgentLoop(router, registry_with(make_tool("read_entity", read_birthdate)))
    )
    assert isinstance(events[-1], DoneEvent)
    assert not any(isinstance(e, VerdictEvent) for e in events)


async def test_graph_answer_naming_an_unretrieved_entity_still_flags() -> None:
    # The entity corpus does not paper over genuine hallucination: a name NOT among
    # any retrieved entity/note (here the answer claims a different person) fails
    # grounding and still surfaces a verdict.
    router, _ = stream_router_with(
        _entity_turns(),
        stream_chunks=[[""], ["Your name is Napoleon Bonaparte."]],
    )
    events = await collect(AgentLoop(router, registry_with(make_tool("find_entity", find_me))))
    assert isinstance(events[-2], DoneEvent)
    assert isinstance(events[-1], VerdictEvent) and events[-1].passed is False


async def test_verdict_rides_after_done_on_a_budget_stop() -> None:
    # A non-end_turn terminal (budget cap) still routes through the verdict tail. The
    # first (cheap) step surfaces the health source — touched_sensitive, non-empty
    # corpus — then the next step trips the budget cap mid-stream.
    router, _ = stream_router_with(
        [
            LlmTurn("", (ToolCall("c1", "search", {}),), "tool_use", LlmUsage(1, 1)),
            LlmTurn("over budget", (ToolCall("c2", "search", {}),), "tool_use", LlmUsage(10, 10)),
        ],
        stream_chunks=[[""], ["the roof needs replacing"]],
    )
    loop = AgentLoop(
        router,
        registry_with(make_tool("search", search_cholesterol)),
        guardrails=Guardrails(max_cost_tokens=5),
    )
    events = await collect(loop, scopes=("health",))
    assert isinstance(events[-2], DoneEvent) and events[-2].stop_reason == "budget"
    assert isinstance(events[-1], VerdictEvent)


# --- Reflexion (Loop 1) opt-in buffer-then-retry, mode (a) -------------------


async def collect_buffered(
    loop: AgentLoop, scopes: tuple[str, ...] = ("general",)
) -> list[ChatEvent]:
    return [
        event
        async for event in loop.run_stream(
            session=OWNER,
            scopes=scopes,
            conversation=[UserMessage(text="what do I know?")],
            buffer_retry=True,
        )
    ]


async def test_buffer_retry_off_by_default_streams_live_with_no_retry() -> None:
    # The default path makes one streaming call; the buffered path is opt-in only.
    router, fake = stream_router_with(
        [LlmTurn("the roof needs replacing", (), "end_turn", LlmUsage(1, 1))],
        stream_chunks=[["the roof needs replacing"]],
    )
    await collect(AgentLoop(router, registry_with(make_tool("search", search))), scopes=("health",))
    assert len(fake.stream_calls) == 1 and fake.converse_calls == []


async def test_buffer_retry_adopts_a_strictly_improving_reproduce() -> None:
    # mode (a): a critique-worthy turn whose first answer is ungrounded is
    # re-produced; the grounded retry strictly improves, so it is the one streamed.
    # Each produce runs the same tool (surfacing the cholesterol snippet); the
    # first answer ignores it (ungrounded), the second grounds in it.
    tool_use = LlmTurn("", (ToolCall("c1", "search", {}),), "tool_use", LlmUsage(1, 1))
    router, fake = stream_router_with(
        [
            tool_use,
            LlmTurn("the roof needs replacing", (), "end_turn", LlmUsage(1, 1)),
            tool_use,
            LlmTurn("your cholesterol reading is elevated", (), "end_turn", LlmUsage(1, 1)),
        ],
    )
    events = await collect_buffered(
        AgentLoop(router, registry_with(make_tool("search", search_cholesterol)))
    )
    # The kept (second) attempt's text is what streamed; it grounds → no verdict.
    text = "".join(e.text for e in events if isinstance(e, TextDelta))
    assert text == "your cholesterol reading is elevated"
    assert not any(isinstance(e, VerdictEvent) for e in events)
    # Re-produce happened via the non-streaming converse path (2 produce-steps,
    # 2 converse calls each).
    assert len(fake.converse_calls) == 4 and fake.stream_calls == []


async def test_buffer_retry_annotates_when_no_retry_improves() -> None:
    # Both attempts surface the cholesterol source (critique-worthy, non-empty
    # corpus) but stay ungrounded (no strict improvement) → the incumbent stands and
    # a verdict annotates it. The cap stops the loop; the user saw a spinner.
    tool_use = LlmTurn("", (ToolCall("c1", "search", {}),), "tool_use", LlmUsage(1, 1))
    router, _ = stream_router_with(
        [
            tool_use,
            LlmTurn("the roof needs replacing", (), "end_turn", LlmUsage(1, 1)),
            tool_use,
            LlmTurn("the roof needs replacing", (), "end_turn", LlmUsage(1, 1)),
            tool_use,
            LlmTurn("the roof needs replacing", (), "end_turn", LlmUsage(1, 1)),
        ],
    )
    events = await collect_buffered(
        AgentLoop(router, registry_with(make_tool("search", search_cholesterol))),
        scopes=("health",),
    )
    assert isinstance(events[-1], VerdictEvent) and events[-1].passed is False


async def test_buffer_retry_non_critique_turn_does_not_retry() -> None:
    # A greeting in general scope is not critique-worthy → produced once, streamed,
    # no reflect loop and no verdict.
    router, fake = stream_router_with(
        [LlmTurn("hello there", (), "end_turn", LlmUsage(1, 1))],
    )
    events = await collect_buffered(AgentLoop(router, registry_with(make_tool("search", search))))
    assert "".join(e.text for e in events if isinstance(e, TextDelta)) == "hello there"
    assert not any(isinstance(e, VerdictEvent) for e in events)
    assert not any(isinstance(e, GeneralKnowledgeEvent) for e in events)  # a greeting: no label
    assert len(fake.converse_calls) == 1  # produced once, no retry


async def test_buffer_retry_zero_retrieval_substantive_turn_labels_general_knowledge() -> None:
    # The buffered path mirrors the live path's tail: a zero-retrieval substantive
    # answer (not critique-worthy, so produced once with no retry) still carries the
    # neutral general-knowledge label after done.
    router, fake = stream_router_with(
        [LlmTurn("Jeff is a short form of Jeffrey.", (), "end_turn", LlmUsage(1, 1))],
    )
    events = await collect_buffered(AgentLoop(router, registry_with(make_tool("search", search))))
    assert isinstance(events[-2], DoneEvent)
    assert isinstance(events[-1], GeneralKnowledgeEvent)
    assert not any(isinstance(e, VerdictEvent) for e in events)
    assert len(fake.converse_calls) == 1  # produced once, no retry


async def test_buffer_retry_replays_reasoning_of_the_kept_attempt() -> None:
    # The buffered (non-streaming) path emits the kept turn's reasoning as a single
    # ReasoningDelta ahead of the answer — the buffered twin of the live stream.
    router, _ = stream_router_with(
        [LlmTurn("the answer", (), "end_turn", LlmUsage(1, 1), reasoning="let me think")],
    )
    events = await collect_buffered(AgentLoop(router, registry_with(make_tool("search", search))))
    assert events[0] == ReasoningDelta(text="let me think")
    assert any(isinstance(e, TextDelta) and e.text == "the answer" for e in events)


async def test_buffer_retry_replays_buffered_tool_events_of_the_kept_attempt() -> None:
    # The buffered produce-step buffers tool_call / tool_result / view events; the
    # kept attempt's are replayed in order as the live stream (no discarded draft).
    router, _ = stream_router_with(
        [
            LlmTurn("", (ToolCall("c1", "read_list", {}),), "tool_use", LlmUsage(1, 1)),
            LlmTurn("your cholesterol reading is elevated", (), "end_turn", LlmUsage(1, 1)),
        ],
    )
    events = await collect_buffered(
        AgentLoop(router, registry_with(make_tool("read_list", view_tool))), scopes=("health",)
    )
    types = [type(e).__name__ for e in events]
    # The buffered tool events stream in the same order the live path would emit.
    assert types.index("ToolCallEvent") < types.index("ToolResultEvent")
    assert types.index("ToolViewEvent") == types.index("ToolResultEvent") + 1
    assert "DoneEvent" in types


async def test_buffer_retry_respects_the_cost_guardrail_across_attempts() -> None:
    # A tiny per-turn budget: the first (cheap) step surfaces the sensitive source
    # (critique-worthy, non-empty corpus), then the next step exhausts the budget, so
    # the cost cap caps the retries (no unbounded reproduce). NOT the
    # self-improvement budget — the ordinary per-turn guardrail.
    router, fake = stream_router_with(
        [
            LlmTurn("", (ToolCall("c1", "search", {}),), "tool_use", LlmUsage(1, 1)),
            LlmTurn(
                "the roof needs replacing",
                (ToolCall("c2", "search", {}),),
                "tool_use",
                LlmUsage(10, 10),
            ),
        ],
    )
    loop = AgentLoop(
        router,
        registry_with(make_tool("search", search_cholesterol)),
        guardrails=Guardrails(max_cost_tokens=5),
    )
    events = await collect_buffered(loop, scopes=("health",))
    # The answer still streams + annotates, but the exhausted budget stopped any
    # reproduce after the first attempt — one produce-step (two converse calls), not
    # a retry loop.
    assert any(isinstance(e, VerdictEvent) for e in events)
    assert len(fake.converse_calls) == 2


async def test_buffer_retry_graph_answer_grounds_against_entity_aliases() -> None:
    # The buffered path threads entities through too: a graph answer grounds against
    # the entity aliases (critique-worthy via entity evidence, non-empty corpus), so
    # it passes on the first attempt — no retry, no verdict.
    router, fake = stream_router_with(
        [
            LlmTurn("", (ToolCall("c1", "find_entity", {}),), "tool_use", LlmUsage(1, 1)),
            LlmTurn("Your name is Jeffrey Mark Hopkins (Jeff).", (), "end_turn", LlmUsage(1, 1)),
        ],
    )
    events = await collect_buffered(
        AgentLoop(router, registry_with(make_tool("find_entity", find_me)))
    )
    assert not any(isinstance(e, VerdictEvent) for e in events)
    assert len(fake.converse_calls) == 2  # produced once, no retry


# --- shared tree budget (Wave S2) -------------------------------------------


async def test_run_charges_the_tree_and_a_child_stops_on_the_children_pool() -> None:
    # A child (depth >= 1) stops when total tree spend reaches the children's pool,
    # leaving the root reserve intact. Each model call here costs 20 tokens.
    forever = [LlmTurn("", (ToolCall("c", "search", {}),), "tool_use", LlmUsage(10, 10))]
    router, _ = router_with(forever)
    loop = AgentLoop(router, registry_with(make_tool("search", search)))
    tree = TreeState(tree_budget=100, root_reserve=25)  # children pool = 75
    result = await loop.run(
        session=OWNER,
        scopes=(),
        conversation=[UserMessage(text="hi")],
        depth=1,
        tree=tree,
    )
    assert result.stop_reason == "tree_budget_exhausted"
    assert tree.spent >= 75  # the children's pool
    assert tree.spent < 100  # but the child never touched the root's reserve


async def test_root_spends_the_whole_pool_including_its_reserve() -> None:
    # The root (depth 0) may spend the entire budget — only it can dip into the
    # reserve, so it can always run far enough to synthesize.
    forever = [LlmTurn("", (ToolCall("c", "search", {}),), "tool_use", LlmUsage(10, 10))]
    router, _ = router_with(forever)
    loop = AgentLoop(router, registry_with(make_tool("search", search)))
    tree = TreeState(tree_budget=100, root_reserve=25)
    result = await loop.run(
        session=OWNER,
        scopes=(),
        conversation=[UserMessage(text="hi")],
        depth=0,
        tree=tree,
    )
    assert result.stop_reason == "tree_budget_exhausted"
    assert tree.spent >= 100  # spent the reserve too


async def test_a_clean_end_turn_still_charges_the_tree_but_does_not_trip_the_budget() -> None:
    # end_turn is decided before the budget check, so a turn that finishes naturally
    # returns end_turn even with a tiny pool — and its one call is still charged.
    router, _ = router_with([LlmTurn("answer", (), "end_turn", LlmUsage(5, 5))])
    loop = AgentLoop(router, registry_with(make_tool("search", search)))
    tree = TreeState(tree_budget=4, root_reserve=1)
    result = await loop.run(
        session=OWNER,
        scopes=(),
        conversation=[UserMessage(text="hi")],
        depth=1,
        tree=tree,
    )
    assert result.stop_reason == "end_turn"
    assert tree.spent == 10


async def test_run_stream_charges_the_tree_and_stops_on_budget() -> None:
    # The streaming (root) path shares the same accounting as run().
    forever = [LlmTurn("", (ToolCall("c", "search", {}),), "tool_use", LlmUsage(10, 10))]
    router, _ = stream_router_with(forever)
    loop = AgentLoop(router, registry_with(make_tool("search", search)))
    tree = TreeState(tree_budget=100, root_reserve=25)
    events = [
        event
        async for event in loop.run_stream(
            session=OWNER,
            scopes=(),
            conversation=[UserMessage(text="hi")],
            depth=0,
            tree=tree,
        )
    ]
    done = [e for e in events if isinstance(e, DoneEvent)]
    assert done and done[-1].stop_reason == "tree_budget_exhausted"
    assert tree.spent >= 100


# --- generalized live-event channel (Wave S2) -------------------------------


async def _event_emitting_tool(arguments: dict, ctx: ToolContext) -> str:
    # A tool whose work is itself a stream of events (the spawn handler's pattern)
    # pushes whole ChatEvents onto the turn's live channel.
    assert ctx.emit_event is not None
    ctx.emit_event(SubagentSpawnedEvent(child_id="ch1", persona="research", label="L", depth=1))
    return "fanned out"


async def test_run_stream_forwards_handler_events_with_the_call_id_injected() -> None:
    turns = [
        LlmTurn("", (ToolCall("c1", "fan", {}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("done", (), "end_turn", LlmUsage(1, 1)),
    ]
    router, _ = stream_router_with(turns)
    loop = AgentLoop(router, registry_with(make_tool("fan", _event_emitting_tool)))
    events = [
        event
        async for event in loop.run_stream(
            session=OWNER, scopes=(), conversation=[UserMessage(text="go")]
        )
    ]
    spawned = [e for e in events if isinstance(e, SubagentSpawnedEvent)]
    assert len(spawned) == 1
    assert spawned[0].child_id == "ch1"
    assert spawned[0].tool_call_id == "c1"  # the loop anchored it to the dispatching call
    # It streamed live — before the tool's own result event.
    s_idx = next(i for i, e in enumerate(events) if isinstance(e, SubagentSpawnedEvent))
    r_idx = next(i for i, e in enumerate(events) if isinstance(e, ToolResultEvent))
    assert s_idx < r_idx


async def test_batch_run_has_no_event_sink() -> None:
    # The non-streaming path (children run on it) has no live channel — emit_event is
    # None, so a grandchild's fan is not surfaced live (documented v1 limit).
    captured: list[ToolContext] = []

    async def _capture(arguments: dict, ctx: ToolContext) -> str:
        captured.append(ctx)
        return "ok"

    turns = [
        LlmTurn("", (ToolCall("c1", "probe", {}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("done", (), "end_turn", LlmUsage(1, 1)),
    ]
    router, _ = router_with(turns)
    loop = AgentLoop(router, registry_with(make_tool("probe", _capture)))
    await loop.run(session=OWNER, scopes=(), conversation=[UserMessage(text="go")])
    assert captured and captured[0].emit_event is None


async def test_a_halting_tool_ends_the_BUFFERED_turn_too() -> None:
    # The THIRD dispatch loop, and the one the halt did not reach. `/chat` selects the
    # buffered producer whenever the owner has reflexion buffer-retry on — and the
    # owner's reply into a note thread IS a `/chat` turn — so "the turn stops here" was
    # a property of which entry point a caller happened to pick, which is exactly what
    # the plan says it must not be.
    #
    # One scripted turn, as the other two halt tests do: a second model call would
    # exhaust the fake and raise. Without the halt the loop carried on for up to 19 more
    # steps of `correct_fact`, `merge_entities` and `prefs_write` against a note it had
    # just told the owner it could not read.
    turns = [LlmTurn("", (ToolCall("c1", "ask", {}),), "tool_use", LlmUsage(1, 1))]
    router, _ = stream_router_with(turns)
    loop = AgentLoop(router, registry_with(make_tool("ask", halting_tool, permission="mutate")))

    events = await collect_buffered(loop)

    done = [e for e in events if isinstance(e, DoneEvent)]
    assert len(done) == 1 and done[0].stop_reason == "awaiting_owner"
    assert sum(isinstance(e, ToolCallEvent) for e in events) == 1
    # What the turn already did stands; only what comes after is refused.
    results = [e for e in events if isinstance(e, ToolResultEvent)]
    assert len(results) == 1 and results[0].ok is True


async def test_a_halted_buffered_turn_is_never_re_produced() -> None:
    # The other half, and the sharper one. `reflect` re-runs the PRODUCER, so a halted
    # turn that stayed critique-worthy would re-dispatch every side-effecting write the
    # halt exists to stop — a second `ask_owner` overwriting the first question, a second
    # staged Proposal, the graph written again — for a turn whose entire point is that
    # nothing more happens until Jeff answers.
    #
    # The turn is made maximally retryable, so nothing but the halt can be what stops
    # the second produce: the tool surfaces a SOURCE and is `mutate`-classed (both
    # critique-worthy triggers), and the model's text is ungrounded against that source,
    # which is precisely the shape `test_buffer_retry_adopts_a_strictly_improving_reproduce`
    # re-produces. Two scripted turns: a re-produce would consume the second.
    async def ask_and_cite(arguments: dict, ctx: ToolContext) -> ToolOutput:
        return ToolOutput(
            "recorded the question",
            (NoteSource(note_id="n1", domain="health", snippet="cholesterol reading is elevated"),),
            halt="awaiting_owner",
        )

    turn = LlmTurn(
        "the roof needs replacing", (ToolCall("c1", "ask", {}),), "tool_use", LlmUsage(1, 1)
    )
    router, fake = stream_router_with([turn, turn])
    loop = AgentLoop(router, registry_with(make_tool("ask", ask_and_cite, permission="mutate")))

    events = await collect_buffered(loop)

    assert [e.stop_reason for e in events if isinstance(e, DoneEvent)] == ["awaiting_owner"]
    # ONE produce-step: the tool ran once, so the question was asked once and the writes
    # a real `ask_owner` turn made were not made twice.
    assert sum(isinstance(e, ToolCallEvent) for e in events) == 1
    assert len(fake.converse_calls) == 1


async def test_a_provider_length_cut_is_not_reported_as_a_clean_stop() -> None:
    # The FIFTH truncation, and the only one that used to leave the loop wearing
    # `end_turn`'s clothes. `max_steps`, the cost budget, consecutive tool errors and the
    # wall clock all carry their own reason out; a provider LENGTH cut did not — both
    # adapters map it to `max_tokens` (`llm/anthropic.py`, `llm/openai_compat.py`) and
    # this branch collapsed everything that was not `tool_use`-with-calls into
    # `end_turn`. It matters because `models/note_conversation.state_for_stop` reads the
    # string: `end_turn` alone lands a note conversation in `settled`, which is the ONE
    # state its whole-note sweep fires on (plan constraint 6). A turn cut off mid-sentence
    # — or mid-tool-call, which is exactly this branch when `tool_calls` is empty — must
    # never claim its writes are complete.
    turns = [LlmTurn("half a sen", (), "max_tokens", LlmUsage(1, 1))]
    router, _ = stream_router_with(turns)
    loop = AgentLoop(router, registry_with())
    events = await collect(loop)

    done = [e for e in events if isinstance(e, DoneEvent)]
    assert len(done) == 1 and done[0].stop_reason == "max_tokens"
    assert state_for_stop(done[0].stop_reason) == "failed"


async def test_a_tool_use_round_with_no_tool_calls_is_not_a_clean_stop() -> None:
    # The other shape this branch swallows, and the one the first fix's own comment named
    # without guarding: the provider said `tool_use` and not one call survived — the
    # content blocks never arrived (Anthropic) or the deltas did not (openai-compatible).
    # The round is a fragment; the one thing it is not is a model that chose to stop.
    turns = [LlmTurn("", (), "tool_use", LlmUsage(1, 1))]
    router, _ = stream_router_with(turns)
    loop = AgentLoop(router, registry_with())
    events = await collect(loop)

    done = [e for e in events if isinstance(e, DoneEvent)]
    assert len(done) == 1 and done[0].stop_reason == "empty_tool_use"
    assert state_for_stop(done[0].stop_reason) == "failed"


async def test_run_classifies_a_length_cut_the_same_way_run_stream_does() -> None:
    # `run_stream`'s docstring claims guardrail accounting is identical to `run`, and for
    # one commit it was not: the stop-reason fix landed on the streaming path only, so a
    # sub-agent (which drives `run`) still laundered a length cut into `end_turn`. One
    # `_round_stop` now classifies all three natural-end sites, and this is the pin that
    # keeps them from drifting apart again.
    turns = [LlmTurn("half a sen", (), "max_tokens", LlmUsage(1, 1))]
    router, _ = stream_router_with(turns)
    loop = AgentLoop(router, registry_with())

    result = await loop.run(
        session=OWNER, scopes=("general",), conversation=[UserMessage(text="q")]
    )

    assert result.stop_reason == "max_tokens"
    assert state_for_stop(result.stop_reason) == "failed"


async def test_a_length_cut_mid_tool_call_is_still_not_a_clean_stop() -> None:
    # The dangerous shape: the provider cut the output while the model was emitting tool
    # calls, so `stop_reason` is `max_tokens` and `tool_calls` may be a PREFIX of what the
    # model meant to send. The loop does not dispatch them (the branch is
    # `!= "tool_use"`), and the turn must report the cut rather than a clean end — a note
    # conversation that settled here would hand a partial ledger to a note-scoped sweep.
    turns = [LlmTurn("", (ToolCall("c1", "noop", {}),), "max_tokens", LlmUsage(1, 1))]
    router, _ = stream_router_with(turns)
    loop = AgentLoop(router, registry_with(make_tool("noop", deferred_tool)))
    events = await collect(loop)

    done = [e for e in events if isinstance(e, DoneEvent)]
    assert len(done) == 1 and done[0].stop_reason == "max_tokens"
    assert sum(isinstance(e, ToolCallEvent) for e in events) == 0


# --- The tool-call log ------------------------------------------------------


def _tool_call_lines(entries: list) -> list[dict]:
    return [e for e in entries if e.get("event") == "agent.tool_call"]


async def test_every_tool_call_is_logged_with_its_duration() -> None:
    """One structured line per call — the surface that answers "did the model use the tool,
    and what did it cost?" without opening the database."""
    turns = [
        LlmTurn("", (ToolCall("c1", "search", {"q": "x"}),), "tool_use", LlmUsage(10, 5)),
        LlmTurn("the answer", (), "end_turn", LlmUsage(8, 3)),
    ]
    router, _ = router_with(turns)
    with structlog.testing.capture_logs() as entries:
        await run(AgentLoop(router, registry_with(make_tool("search", search))))
    (line,) = _tool_call_lines(entries)
    assert line["tool"] == "search"
    assert line["ok"] is True
    assert line["duration_ms"] >= 0
    assert line["result_chars"] == len("found: x")


async def test_the_log_line_names_the_arguments_without_quoting_them() -> None:
    """The domain firewall is enforced in Postgres and would be worth nothing if the same
    owner text landed in an unscoped container log. The line carries the SHAPE — which
    argument names, how big — and the verbatim values go to the scoped store instead."""
    secret = "my cardiologist's address"
    turns = [
        LlmTurn("", (ToolCall("c1", "search", {"q": secret}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("done", (), "end_turn", LlmUsage(1, 1)),
    ]
    router, _ = router_with(turns)
    with structlog.testing.capture_logs() as entries:
        await run(AgentLoop(router, registry_with(make_tool("search", search))))
    (line,) = _tool_call_lines(entries)
    assert line["args"] == ["q"]
    assert line["args_chars"] > 0
    assert secret not in json.dumps(line)


async def test_a_failing_tool_is_logged_as_a_call_too() -> None:
    """Otherwise the log answers "which tools worked" rather than "which were tried", and
    the interesting case — the model reaching for something that broke — is the one missing."""
    turns = [
        LlmTurn("", (ToolCall("c1", "boom", {}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("recovered", (), "end_turn", LlmUsage(1, 1)),
    ]
    router, _ = router_with(turns)
    with structlog.testing.capture_logs() as entries:
        await run(AgentLoop(router, registry_with(make_tool("boom", boom))))
    (line,) = _tool_call_lines(entries)
    assert line["tool"] == "boom" and line["ok"] is False


async def test_a_turn_with_no_tool_call_logs_none() -> None:
    """The other half of "did the model use the tool": an absent line is the signal."""
    router, _ = router_with([LlmTurn("straight answer", (), "end_turn", LlmUsage(1, 1))])
    with structlog.testing.capture_logs() as entries:
        await run(AgentLoop(router, registry_with(make_tool("search", search))))
    assert _tool_call_lines(entries) == []


async def test_the_duration_reaches_the_stream_and_the_persisted_step() -> None:
    """A duration in a log line alone is gone by the time anyone asks. It also rides the
    tool_result event, so the PWA's Worked block and the stored turn both carry it."""
    turns = [
        LlmTurn("", (ToolCall("c1", "search", {"q": "x"}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("done", (), "end_turn", LlmUsage(1, 1)),
    ]
    router, _ = router_with(turns)
    loop = AgentLoop(router, registry_with(make_tool("search", search)))
    events = [
        event
        async for event in loop.run_stream(
            session=OWNER, scopes=("general",), conversation=[UserMessage(text="hi")]
        )
    ]
    results = [e for e in events if isinstance(e, ToolResultEvent)]
    assert len(results) == 1
    assert results[0].duration_ms >= 0


async def test_a_refused_tool_is_logged_too() -> None:
    """A model naming a tool it was never offered is either a slip worth noticing or an
    injection worth investigating. A refusal that leaves no line makes both invisible."""
    turns = [
        LlmTurn("", (ToolCall("c1", "web_fetch", {"url": "x"}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("sorry", (), "end_turn", LlmUsage(1, 1)),
    ]
    router, _ = router_with(turns)
    # A registry holding only `search`, so `web_fetch` is refused at dispatch.
    with structlog.testing.capture_logs() as entries:
        await run(AgentLoop(router, registry_with(make_tool("search", search))))
    (line,) = _tool_call_lines(entries)
    assert line["tool"] == "web_fetch" and line["ok"] is False
    assert any(e.get("event") == "agent.tool_refused" for e in entries)


# --- the computed-number tail (SHOW_THE_WORKING_PLAN follow-up) -------------------
# The bug this closes was found on the owner's box: `calculate` returned the right
# number and the sentence under it carried a figure that traced to nothing. The turn
# surfaced no source and staged no mutation, so EVERY Loop-1 arm read false and the
# answer was never verified at all. These go through the real loop, because the pure
# verifier passing says nothing about whether the turn ever reaches it.


async def calc_tool(arguments: dict, ctx: ToolContext) -> ToolOutput:
    """A stand-in for `calculate`: what matters to the loop is the `code_run` view,
    which is how a computing tool is recognized without a name list to drift."""
    return ToolOutput(
        "2*pi*33*122 + 2*pi*33**2\nexact:   10230*pi\ndecimal: 32138.49285",
        view=ViewPayload(
            view="code_run",
            surface="inline",
            data={"language": "expression", "code": "2*pi*33*122", "result": "10230*pi"},
        ),
        result_brief="10230*pi",
    )


def _computed_turns() -> list[LlmTurn]:
    return [
        LlmTurn(
            "",
            (ToolCall("c1", "calculate", {"expression": "2*pi*33*122"}),),
            "tool_use",
            LlmUsage(1, 1),
        ),
        LlmTurn("answer", (), "end_turn", LlmUsage(1, 1)),
    ]


async def test_a_number_that_traces_to_nothing_is_flagged_after_done() -> None:
    """The live failure, end to end: 32138.49285 came from the tool, 252.7 came from
    nowhere. The turn has no sources at all, so this is exactly the case that used to
    return unverified."""
    router, _ = stream_router_with(
        _computed_turns(),
        stream_chunks=[[""], ["that is 32138.49285 mm², or about 252.7 cm²"]],
    )
    events = await collect(AgentLoop(router, registry_with(make_tool("calculate", calc_tool))))
    assert isinstance(events[-2], DoneEvent)
    verdict = events[-1]
    assert isinstance(verdict, VerdictEvent)
    assert verdict.passed is False
    assert any("252.7" in i for i in verdict.issues)
    assert verdict.ungrounded_claims == ["252.7"]


async def test_an_answer_whose_numbers_all_trace_is_clean() -> None:
    """Rounding the tool's own answer is the same number said plainly, not a new claim —
    a verifier that flagged this would fire on nearly every correct turn."""
    router, _ = stream_router_with(
        _computed_turns(),
        stream_chunks=[[""], ["the area is 32138.49 mm²"]],
    )
    events = await collect(AgentLoop(router, registry_with(make_tool("calculate", calc_tool))))
    assert not any(isinstance(e, VerdictEvent) for e in events)


async def test_a_turn_that_computed_nothing_is_left_alone() -> None:
    """The trigger is `code_run`, not "the answer has numbers in it". A turn that never
    computed may quote a figure from memory; that is a grounding question, not this one."""
    router, _ = stream_router_with(
        [LlmTurn("about 355 ml", (), "end_turn", LlmUsage(1, 1))],
        stream_chunks=[["about 355 ml"]],
    )
    events = await collect(AgentLoop(router, registry_with(make_tool("search", search))))
    assert not any(isinstance(e, VerdictEvent) for e in events)


# --- Preserved thinking within a turn (FLASH_NEXT_ENGINE_PLAN) ----------------------


def _thinking_tool_turns() -> list[LlmTurn]:
    return [
        LlmTurn(
            "",
            (ToolCall("c1", "search", {"q": "x"}),),
            "tool_use",
            LlmUsage(10, 5),
            reasoning="I should search for x first.",
        ),
        LlmTurn("the answer", (), "end_turn", LlmUsage(8, 3), reasoning="Got it."),
    ]


async def test_run_carries_each_tool_steps_reasoning_into_the_next_round() -> None:
    router, fake = router_with(_thinking_tool_turns())
    await run(AgentLoop(router, registry_with(make_tool("search", search))))
    step = fake.converse_calls[1]["messages"][1]
    assert isinstance(step, AssistantMessage)
    assert step.reasoning == "I should search for x first."


async def test_run_stream_carries_each_tool_steps_reasoning_into_the_next_round() -> None:
    router, fake = stream_router_local(_thinking_tool_turns(), model="test-gufo-flash")
    await collect(AgentLoop(router, registry_with(make_tool("search", search))))
    step = fake.stream_calls[1]["messages"][1]
    assert isinstance(step, AssistantMessage)
    assert step.reasoning == "I should search for x first."


async def test_buffered_turn_carries_each_tool_steps_reasoning_into_the_next_round() -> None:
    router, fake = stream_router_with(_thinking_tool_turns())
    await collect_buffered(AgentLoop(router, registry_with(make_tool("search", search))))
    step = fake.converse_calls[1]["messages"][1]
    assert isinstance(step, AssistantMessage)
    assert step.reasoning == "I should search for x first."


async def test_prose_history_reaches_the_model_without_reasoning() -> None:
    # History given as prose (a cloud route's replay) carries no trace; only the turn in
    # flight's own steps do, and they all sit after the newest user message.
    router, fake = router_with(_thinking_tool_turns())
    await AgentLoop(router, registry_with(make_tool("search", search))).run(
        session=OWNER,
        scopes=("general",),
        conversation=[
            UserMessage(text="earlier"),
            AssistantMessage(text="earlier answer"),
            UserMessage(text="now"),
        ],
    )
    messages = fake.converse_calls[1]["messages"]
    assert messages[1] == AssistantMessage(text="earlier answer")
    traced = [i for i, m in enumerate(messages) if isinstance(m, AssistantMessage) and m.reasoning]
    assert traced == [3]


async def test_a_folded_tool_round_is_not_replayed_as_reasoning_twice() -> None:
    # A sub-agent's hidden tool-round narration is folded onto `reasoning` for the persisted
    # trace; it already replays as the step's `text`, so the step message must not repeat it.
    turns = [
        LlmTurn(
            "Now search.",
            (ToolCall("c1", "search", {"q": "x"}),),
            "tool_use",
            LlmUsage(10, 5),
            reasoning="Plan: search.",
        ),
        LlmTurn("done", (), "end_turn", LlmUsage(8, 3)),
    ]
    router, fake = stream_router_local(
        turns, stream_chunks=[["Now search."], ["done"]], model="test-gufo-flash"
    )
    await AgentLoop(router, registry_with(make_tool("search", search))).run(
        session=OWNER,
        scopes=("general",),
        conversation=[UserMessage(text="scout")],
        on_text=lambda _t: None,
        on_reasoning=lambda _r: None,
    )
    step = fake.stream_calls[1]["messages"][1]
    assert step == AssistantMessage(
        text="Now search.",
        tool_calls=turns[0].tool_calls,
        reasoning="Plan: search.",
        reasoning_model="test-gufo-flash",
    )


async def test_each_step_names_the_model_that_thought_it() -> None:
    router, fake = router_with(_thinking_tool_turns())
    await run(AgentLoop(router, registry_with(make_tool("search", search))))
    assert fake.converse_calls[1]["messages"][1].reasoning_model == "test-model"


async def test_reasoning_that_merely_ends_with_the_text_is_kept_whole() -> None:
    # Nothing was folded (no hidden round): a trace that happens to end with the step's own
    # words is the model's channel as-is and must not be trimmed.
    turns = [
        LlmTurn(
            "Now search.",
            (ToolCall("c1", "search", {"q": "x"}),),
            "tool_use",
            LlmUsage(10, 5),
            reasoning="I will say: Now search.",
        ),
        LlmTurn("done", (), "end_turn", LlmUsage(8, 3)),
    ]
    router, fake = router_with(turns)
    await run(AgentLoop(router, registry_with(make_tool("search", search))))
    assert fake.converse_calls[1]["messages"][1].reasoning == "I will say: Now search."


def test_the_prompt_capture_shows_what_a_step_thought() -> None:
    from jbrain.agent.loop import _prompt_message

    step = AssistantMessage(text="ok", reasoning="x" * 42)
    assert _prompt_message(step)["content"] == "[reasoning: 42 chars]\nok"
    assert _prompt_message(AssistantMessage(text="ok"))["content"] == "ok"


async def test_replayed_thinking_is_not_billed_against_the_cost_guardrail(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Step 2's prompt re-reads step 1's ~10k-token trace. Billed, that alone blows a 5k budget;
    # it is the turn's own earlier output, so the loop must carry on to the answer.
    from jbrain.llm import prefill

    monkeypatch.setattr(prefill, "_ratio", {})
    turns = [
        LlmTurn(
            "",
            (ToolCall("c1", "search", {"q": "x"}),),
            "tool_use",
            LlmUsage(100, 10),
            reasoning="x" * 37_000,
        ),
        LlmTurn("", (ToolCall("c2", "search", {"q": "y"}),), "tool_use", LlmUsage(10_100, 10)),
        LlmTurn("the answer", (), "end_turn", LlmUsage(10_200, 10)),
    ]
    router, fake = stream_router_local(turns, model="test-gufo-flash")
    result = await AgentLoop(
        router,
        registry_with(make_tool("search", search)),
        guardrails=Guardrails(max_cost_tokens=5_000),
    ).run(session=OWNER, scopes=("general",), conversation=[UserMessage(text="q")])
    assert fake.converse_calls[1]["replay_reasoning"] is True
    assert result.stop_reason == "end_turn"
    assert result.text == "the answer"


async def test_a_cached_prompt_is_not_billed_against_the_cost_guardrail() -> None:
    # A long chat re-sends ~150k tokens a round, nearly all from the server's cache. Billing
    # them ended the pig-mud video turn on `budget` right after its render; only the fresh
    # read and the written tokens count.
    turns = [
        LlmTurn(
            "",
            (ToolCall(f"c{i}", "search", {"q": str(i)}),),
            "tool_use",
            LlmUsage(150_000 + i, 50, cached_tokens=149_000),
        )
        for i in range(3)
    ] + [LlmTurn("the answer", (), "end_turn", LlmUsage(150_500, 50, cached_tokens=150_000))]
    router, _ = stream_router_local(turns)
    result = await AgentLoop(
        router,
        registry_with(make_tool("search", search)),
        guardrails=Guardrails(max_cost_tokens=10_000),
    ).run(session=OWNER, scopes=("general",), conversation=[UserMessage(text="q")])
    assert result.stop_reason == "end_turn"
    assert result.text == "the answer"


async def test_fresh_prompt_reads_still_spend_the_cost_guardrail() -> None:
    # The backstop still bites on what the server really reads: an uncached round is billed.
    step = LlmTurn("", (ToolCall("c1", "search", {"q": "x"}),), "tool_use", LlmUsage(6_000, 10))
    router, _ = stream_router_local([step, step, LlmTurn("never", (), "end_turn", LlmUsage(1, 1))])
    result = await AgentLoop(
        router,
        registry_with(make_tool("search", search)),
        guardrails=Guardrails(max_cost_tokens=10_000),
    ).run(session=OWNER, scopes=("general",), conversation=[UserMessage(text="q")])
    assert result.stop_reason == "budget"


async def test_a_budget_warning_does_not_stop_the_earlier_steps_replaying() -> None:
    # The warning is a user message, but every step keeps its thinking on the wire
    # (`preserve_thinking=true`): dropping it behind a user message is what re-rendered history
    # differently and cost the engine its cache.
    from jbrain.agent.loop import BUDGET_WARNING_DIRECTIVE

    step = LlmTurn(
        "", (ToolCall("c1", "search", {"q": "x"}),), "tool_use", LlmUsage(1, 1), reasoning="hmm"
    )
    router, fake = stream_router_local(
        [step, step, step, LlmTurn("done", (), "end_turn", LlmUsage(1, 1))],
        model="test-gufo-flash",
    )
    await AgentLoop(
        router, registry_with(make_tool("search", search)), guardrails=Guardrails(max_steps=4)
    ).run(
        session=OWNER,
        scopes=("general",),
        conversation=[UserMessage(text="q")],
        force_final_answer=True,
    )
    assert fake.converse_calls[1]["messages"][-1] == UserMessage(text=BUDGET_WARNING_DIRECTIVE)
    assert [c["replay_reasoning"] for c in fake.converse_calls[:3]] == [False, True, True]


async def test_an_arithmetic_verdict_says_it_is_one() -> None:
    """The PWA picks the flag's reason and anchor by `kind`: a bare number is not an answer
    sentence, and "not in your notes" is the wrong thing to say about it."""
    router, _ = stream_router_with(
        _computed_turns(),
        stream_chunks=[[""], ["that is 32138.49285 mm², or about 252.7 cm²"]],
    )
    events = await collect(AgentLoop(router, registry_with(make_tool("calculate", calc_tool))))
    verdict = events[-1]
    assert isinstance(verdict, VerdictEvent)
    assert verdict.kind == "arithmetic"


# --- the `[=n]` marker is handed to the model, not counted by it -------------------
# Observed on the box: `calculate` with a date expression (the wrong tool, but it returned
# 0 rather than failing), then `run_python` with the real answer — and the model cited the
# python figure as `[=1]`, which opened the calculate call's working.


def _code_run_tool(outcomes: list[bool]) -> ToolHandler:
    """A computing tool whose successive calls pass or fail in the given order."""

    async def handler(arguments: dict, ctx: ToolContext) -> ToolOutput:
        ok = outcomes.pop(0)
        return ToolOutput(
            "result" if ok else "Traceback: NameError",
            view=ViewPayload(view="code_run", surface="inline", data={"ok": ok}),
        )

    return handler


def _three_computations() -> list[LlmTurn]:
    return [
        LlmTurn(
            "",
            (
                ToolCall("c1", "calculate", {}),
                ToolCall("c2", "run_python", {}),
                ToolCall("c3", "run_python", {}),
            ),
            "tool_use",
            LlmUsage(1, 1),
        ),
        LlmTurn("82 days", (), "end_turn", LlmUsage(1_234, 56)),
    ]


def _computing_registry() -> ToolRegistry:
    return registry_with(
        make_tool("calculate", _code_run_tool([True])),
        make_tool("run_python", _code_run_tool([False, True])),
    )


def _model_saw(messages: list[Any]) -> dict[str, str]:
    """The tool results as the MODEL read them, by call id."""
    (results,) = [m for m in messages if isinstance(m, ToolResultMessage)]
    return {r.tool_call_id: r.content for r in results.results}


async def test_each_computation_result_names_its_marker_and_a_failed_run_takes_none() -> None:
    router, fake = stream_router_with(_three_computations())
    loop = AgentLoop(router, _computing_registry())
    events = [
        ev
        async for ev in loop.run_stream(
            session=OWNER,
            scopes=("general",),
            conversation=[UserMessage(text="how long until christmas?")],
            cite_computations=True,
        )
    ]
    model = _model_saw(fake.stream_calls[1]["messages"])
    # The wrong-tool `calculate` still SUCCEEDED, so it is computation 1 — and the model is
    # told so, rather than left to count.
    assert model["c1"].endswith("as [=1] (exactly that marker).")
    # A run that failed has no figure to cite: no marker, and it does not take a number.
    assert "[=" not in model["c2"]
    assert model["c3"].endswith("as [=2] (exactly that marker).")
    # The instruction is the model's alone: the step the owner opens shows the tool's text.
    summaries = {e.tool_call_id: e.summary for e in events if isinstance(e, ToolResultEvent)}
    assert all("[=" not in summary for summary in summaries.values())
    # The persisted view carries the index the model was given, for the PWA to resolve by.
    views = {e.tool_call_id: e.view.data for e in events if isinstance(e, ToolViewEvent)}
    assert views["c1"]["computation_index"] == 1
    assert "computation_index" not in views["c2"]
    assert views["c3"]["computation_index"] == 2


async def test_each_round_is_reported_as_the_model_read_it_marker_included() -> None:
    # The transcript replays a round exactly as sent: the result as the model read it is the
    # step's summary plus this model-only suffix (docs/reference/PROMPT_CACHE.md).
    from jbrain.agent.transcript_accumulator import RoundRecord

    router, fake = stream_router_with(_three_computations())
    rounds: list[RoundRecord] = []
    events = [
        ev
        async for ev in AgentLoop(router, _computing_registry()).run_stream(
            session=OWNER,
            scopes=("general",),
            conversation=[UserMessage(text="how long until christmas?")],
            cite_computations=True,
            on_round=rounds.append,
        )
    ]
    model = _model_saw(fake.stream_calls[1]["messages"])
    summaries = {e.tool_call_id: e.summary for e in events if isinstance(e, ToolResultEvent)}
    tool_round, answer = rounds
    assert [c.id for c in tool_round.calls] == ["c1", "c2", "c3"]
    assert {i: summaries[i] + tool_round.suffixes.get(i, "") for i in model} == model
    assert answer.text == "82 days" and not answer.calls
    # Each round carries its call's real counts, which size the next turn's prompt.
    assert (tool_round.input_tokens, answer.input_tokens, answer.output_tokens) == (1, 1_234, 56)


async def test_no_marker_note_unless_the_turn_cites_computations() -> None:
    """A task run, another persona, a buffered or plain stream without the flag: nothing."""
    router, fake = stream_router_with(_three_computations())
    events = await collect(AgentLoop(router, _computing_registry()))
    assert all("[=" not in c for c in _model_saw(fake.stream_calls[1]["messages"]).values())
    views = [e.view.data for e in events if isinstance(e, ToolViewEvent)]
    assert all("computation_index" not in v for v in views)


async def test_a_child_run_gets_no_marker_note() -> None:
    """A spawned sub-agent runs through `run()` at depth > 0: its markers would render
    nowhere, and its persona prompt does not define them."""
    router, fake = router_with(_three_computations())
    await AgentLoop(router, _computing_registry()).run(
        session=OWNER,
        scopes=("general",),
        conversation=[UserMessage(text="how long until christmas?")],
        depth=1,
    )
    assert all("[=" not in c for c in _model_saw(fake.converse_calls[1]["messages"]).values())


async def test_buffer_retry_hands_the_model_its_marker_too() -> None:
    router, fake = stream_router_with(_three_computations())
    loop = AgentLoop(router, _computing_registry())
    [
        ev
        async for ev in loop.run_stream(
            session=OWNER,
            scopes=("general",),
            conversation=[UserMessage(text="how long until christmas?")],
            buffer_retry=True,
            cite_computations=True,
        )
    ]
    model = _model_saw(fake.converse_calls[1]["messages"])
    assert model["c3"].endswith("as [=2] (exactly that marker).")


async def test_a_tool_with_no_code_run_view_takes_no_marker() -> None:
    router, fake = stream_router_with(
        [
            LlmTurn("", (ToolCall("c1", "search", {}),), "tool_use", LlmUsage(1, 1)),
            LlmTurn("ok", (), "end_turn", LlmUsage(1, 1)),
        ]
    )
    loop = AgentLoop(router, registry_with(make_tool("search", search)))
    [
        ev
        async for ev in loop.run_stream(
            session=OWNER,
            scopes=("general",),
            conversation=[UserMessage(text="q")],
            cite_computations=True,
        )
    ]
    assert "[=" not in _model_saw(fake.stream_calls[1]["messages"])["c1"]


# --- each web page is handed its `[^n]` marker -------------------------------------
# Observed on the box (2027-01-01): a news search listed six unread rows, then two pages
# were fetched and read; jerv cited the two it read as [^1] and [^2], and the chat resolved
# those to the first two search rows, one of them a snippet it never opened.


async def _mixed_sources(arguments: dict, ctx: ToolContext) -> ToolOutput:
    return ToolOutput(
        "mixed",
        (NoteSource(note_id="n1", domain="general", snippet="hi"),),
        web_sources=(
            WebSource(url="https://x.example/a", title="A", read=False),
            WebSource(url="https://x.example/b", title="B", read=False),
        ),
    )


async def _one_page(arguments: dict, ctx: ToolContext) -> ToolOutput:
    return ToolOutput("page", web_sources=(WebSource(url="https://x.example/b", title="B"),))


def _web_turns() -> list[LlmTurn]:
    return [
        LlmTurn(
            "",
            (
                ToolCall("c1", "search", {}),
                ToolCall("c2", "lister", {}),
                ToolCall("c3", "reader", {}),
            ),
            "tool_use",
            LlmUsage(1, 1),
        ),
        LlmTurn("done", (), "end_turn", LlmUsage(1, 1)),
    ]


def _web_registry() -> ToolRegistry:
    return registry_with(
        make_tool("search", search),
        make_tool("lister", _mixed_sources),
        make_tool("reader", _one_page),
    )


async def test_each_web_result_names_its_pages_markers_in_the_pwa_numbering() -> None:
    router, fake = stream_router_with(_web_turns())
    events = [
        ev
        async for ev in AgentLoop(router, _web_registry()).run_stream(
            session=OWNER,
            scopes=("general",),
            conversation=[UserMessage(text="news?")],
            cite_sources=True,
        )
    ]
    model = _model_saw(fake.stream_calls[1]["messages"])
    assert "[^" not in model["c1"]
    # The note takes [^1] (the PWA numbers a call's notes before its web sources).
    assert model["c2"].endswith("markers:\n[^2] https://x.example/a\n[^3] https://x.example/b")
    # The fetched page is a new position even though a search row named the same address.
    assert model["c3"].endswith("this turn's answer as [^4] (exactly that marker).")
    summaries = [e.summary for e in events if isinstance(e, ToolResultEvent)]
    assert all("[^" not in summary for summary in summaries)


async def test_no_source_markers_unless_the_turn_cites_sources() -> None:
    router, fake = stream_router_with(_web_turns())
    await collect(AgentLoop(router, _web_registry()))
    assert all("[^" not in c for c in _model_saw(fake.stream_calls[1]["messages"]).values())


def test_is_computation_is_the_rule_the_pwa_numbers_by() -> None:
    assert is_computation(ViewPayload(view="code_run", data={"ok": True}))
    # A view with no `ok` at all is not a failure.
    assert is_computation(ViewPayload(view="code_run", data={}))
    assert not is_computation(ViewPayload(view="code_run", data={"ok": False}))
    assert not is_computation(ViewPayload(view="list_card", data={}))
    assert not is_computation(None)


# --- the notes-grounding verdict belongs to a knowledge-base agent ------------------


async def test_a_kb_blind_agent_gets_no_notes_grounding_verdict() -> None:
    """The same ungrounded, sourced turn that flags on curator stays silent with the
    persona's KB bit off: "not in your notes" means nothing to an agent that reads none."""
    router, _ = stream_router_with(
        _sourced_turns(),
        stream_chunks=[[""], ["the roof needs replacing soon"]],
    )
    loop = AgentLoop(router, registry_with(make_tool("search", search_cholesterol)))
    events = [
        ev
        async for ev in loop.run_stream(
            session=OWNER,
            scopes=("general",),
            conversation=[UserMessage(text="what do I know?")],
            general_knowledge_label=False,
        )
    ]
    assert isinstance(events[-1], DoneEvent)
    assert not any(isinstance(e, VerdictEvent) for e in events)


async def test_a_kb_blind_agent_gets_no_notes_grounding_verdict_on_buffer_retry() -> None:
    tool_use = LlmTurn("", (ToolCall("c1", "search", {}),), "tool_use", LlmUsage(1, 1))
    router, fake = stream_router_with(
        [tool_use, LlmTurn("the roof needs replacing", (), "end_turn", LlmUsage(1, 1))] * 3,
    )
    loop = AgentLoop(router, registry_with(make_tool("search", search_cholesterol)))
    events = [
        ev
        async for ev in loop.run_stream(
            session=OWNER,
            scopes=("health",),
            conversation=[UserMessage(text="what do I know?")],
            buffer_retry=True,
            general_knowledge_label=False,
        )
    ]
    assert isinstance(events[-1], DoneEvent)
    assert not any(isinstance(e, VerdictEvent) for e in events)
    # A pass verdict improves on nothing, so no retry is spent chasing a grounding the
    # agent cannot have: one produce-step, two converse calls.
    assert len(fake.converse_calls) == 2


async def test_a_kb_blind_agent_gets_no_arithmetic_verdict_either() -> None:
    """The owner's ruling: a KB-blind surface (jerv) shows no reflexion ⚠ at all, and
    nothing but the PWA reads the tail verdict — so it is not computed for such an agent."""
    router, _ = stream_router_with(
        _computed_turns(),
        stream_chunks=[[""], ["that is 32138.49285 mm², or about 252.7 cm²"]],
    )
    loop = AgentLoop(router, registry_with(make_tool("calculate", calc_tool)))
    events = [
        ev
        async for ev in loop.run_stream(
            session=OWNER,
            scopes=(),
            conversation=[UserMessage(text="area?")],
            general_knowledge_label=False,
        )
    ]
    assert isinstance(events[-1], DoneEvent)
    assert not any(isinstance(e, VerdictEvent) for e in events)


# ---- pictures a tool returns (a JControl screenshot) ride its result on a vision route ----


def _picture_tool() -> RegisteredTool:
    async def shot(args: dict, ctx: ToolContext) -> ToolOutput:
        return ToolOutput(f"seen={ctx.can_see_images}", images=(LlmImage("image/png", "aGk="),))

    return make_tool("shot", shot)


@pytest.mark.parametrize("can_see", [True, False])
async def test_a_tools_pictures_reach_the_model_only_when_it_can_see(can_see: bool) -> None:
    turns = [
        LlmTurn("", (ToolCall("c1", "shot", {}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("done", (), "end_turn", LlmUsage(1, 1)),
    ]
    router, fake = router_with(turns)
    loop = AgentLoop(router, registry_with(_picture_tool()))
    loop.see_tool_images(can_see)
    await run(loop)
    fed_back = fake.converse_calls[1]["messages"][-1].results[0]
    assert fed_back.content == f"seen={can_see}"
    assert len(fed_back.images) == (1 if can_see else 0)


async def test_a_clip_a_tool_shows_is_kept_for_replay_beside_its_pictures() -> None:
    async def watch(args: dict, ctx: ToolContext) -> ToolOutput:
        return ToolOutput("watched", videos=(LlmVideo("video/mp4", "aGk=", 3.0),))

    calls = (ToolCall("c1", "shot", {}), ToolCall("c2", "peek", {}))
    turns = [
        LlmTurn("", calls, "tool_use", LlmUsage(1, 1)),
        LlmTurn("done", (), "end_turn", LlmUsage(1, 1)),
    ]
    router, _ = stream_router_with(turns)
    loop = AgentLoop(router, registry_with(_picture_tool(), make_tool("peek", watch)))
    loop.see_tool_images(True)
    loop.see_tool_videos(True)
    rounds: list[Any] = []
    opened: list[Any] = []
    async for _ in loop.run_stream(
        session=OWNER,
        scopes=("general",),
        conversation=[UserMessage(text="look")],
        on_round=rounds.append,
        on_calls=opened.append,
    ):
        pass
    assert set(rounds[0].images) == {"c1"}
    assert rounds[0].videos == {"c2": (LlmVideo("video/mp4", "aGk=", 3.0),)}
    # The tool round is announced as its calls start; the answer has none to announce.
    assert [o.calls for o in opened] == [calls]


async def test_a_round_cut_partway_keeps_what_its_finished_calls_showed() -> None:
    from jbrain.agent.transcript_accumulator import TranscriptAccumulator

    async def hang(args: dict, ctx: ToolContext) -> str:
        await asyncio.Event().wait()
        return ""

    calls = (ToolCall("c1", "shot", {}), ToolCall("c2", "hang", {}))
    router, _ = stream_router_with([LlmTurn("", calls, "tool_use", LlmUsage(1, 1))])
    loop = AgentLoop(router, registry_with(_picture_tool(), make_tool("hang", hang)))
    loop.see_tool_images(True)
    acc = TranscriptAccumulator()

    async def drive() -> None:
        async for event in loop.run_stream(
            session=OWNER,
            scopes=("general",),
            conversation=[UserMessage(text="look")],
            on_round=acc.record_round,
            on_calls=acc.open_round,
        ):
            acc.feed(event)

    with pytest.raises(TimeoutError):
        await asyncio.wait_for(drive(), 0.2)
    wire = acc.wire()
    assert wire is not None and set(wire["images"]) == {"c1"}


async def test_clips_watched_on_earlier_turns_leave_this_turns_watching_alone() -> None:
    seen: list[int] = []

    async def watch(args: dict, ctx: ToolContext) -> str:
        seen.append(ctx.riding_video_tokens)
        return "ok"

    clip = LlmVideo("video/mp4", "aGk=", 60.0)
    earlier: list[LlmMessage] = [
        UserMessage(text="mine", videos=(clip,)),
        AssistantMessage(text="", tool_calls=(ToolCall("p1", "peek", {}),)),
        ToolResultMessage(results=(ToolResult("p1", "watched", videos=(clip, clip)),)),
        UserMessage(text="again"),
    ]
    turns = [
        LlmTurn("", (ToolCall("c1", "peek", {}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("done", (), "end_turn", LlmUsage(1, 1)),
    ]
    router, _ = stream_router_with(turns)
    loop = AgentLoop(router, registry_with(make_tool("peek", watch)))
    async for _ in loop.run_stream(session=OWNER, scopes=("general",), conversation=earlier):
        pass
    assert seen == [slot_roles.video_tokens_charge(60.0)]


async def test_watch_video_is_offered_to_a_route_that_watches_as_pictures() -> None:
    router, _ = router_with([])
    loop = AgentLoop(router, registry_with())
    assert "watch_video" in await loop._hidden()
    loop.see_tool_videos(False, stills=True)
    hidden = await loop._hidden()
    assert "watch_video" not in hidden and "analyze_video" in hidden


@pytest.mark.parametrize("can_watch", [True, False])
async def test_a_tools_clip_reaches_the_model_only_when_it_takes_video(can_watch: bool) -> None:
    async def clip(args: dict, ctx: ToolContext) -> ToolOutput:
        video = LlmVideo("video/x-matroska", "aGk=", seconds=4.0)
        return ToolOutput(f"video={ctx.can_see_video}", videos=(video,))

    turns = [
        LlmTurn("", (ToolCall("c1", "clip", {}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("done", (), "end_turn", LlmUsage(1, 1)),
    ]
    router, fake = router_with(turns)
    loop = AgentLoop(router, registry_with(make_tool("clip", clip)))
    loop.see_tool_videos(can_watch)
    await run(loop)
    fed_back = fake.converse_calls[1]["messages"][-1].results[0]
    assert fed_back.content == f"video={can_watch}"
    assert len(fed_back.videos) == (1 if can_watch else 0)


async def test_a_tool_sees_the_charge_of_the_clips_the_turn_already_carries() -> None:
    seen: list[int] = []

    async def watch(args: dict, ctx: ToolContext) -> str:
        seen.append(ctx.riding_video_tokens)
        return "watched"

    turns = [
        LlmTurn("", (ToolCall("c1", "watch_video", {}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("done", (), "end_turn", LlmUsage(1, 1)),
    ]
    router, _ = router_with(turns)
    loop = AgentLoop(router, registry_with(make_tool("watch_video", watch)))
    loop.see_tool_videos(True)
    clip = LlmVideo("video/x-matroska", "aGk=", seconds=20.0)
    await loop.run(
        session=OWNER, scopes=("general",), conversation=[UserMessage(text="q", videos=(clip,))]
    )
    assert seen == [video_tokens_charge(20.0)]


@pytest.mark.parametrize("can_watch", [True, False])
async def test_watch_video_is_offered_only_to_a_loop_that_takes_video(can_watch: bool) -> None:
    async def watch(args: dict, ctx: ToolContext) -> str:
        return "watched"

    router, fake = router_with([LlmTurn("done", (), "end_turn", LlmUsage(1, 1))])
    loop = AgentLoop(router, registry_with(make_tool("watch_video", watch)))
    loop.see_tool_videos(can_watch)
    await run(loop)
    offered = [t.name for t in fake.converse_calls[0]["tools"]]
    assert ("watch_video" in offered) is can_watch


async def test_a_streamed_chat_step_asks_to_fill_its_slot() -> None:
    # A 4-page SVG comic was cut at 16,384 tokens of thinking with no answer: the owner's chat
    # step asks the router to run to its slot's room (granted only on a pooled, placed call).
    router, _ = stream_router_with([LlmTurn("done", (), "end_turn", LlmUsage(1, 1))])
    seen: list[object] = []
    original = router.converse_stream

    def spy(task: str, **kw: Any) -> Any:
        seen.append(kw.get("fill_slot"))
        return original(task, **kw)

    router.converse_stream = spy  # type: ignore[method-assign]
    await collect(AgentLoop(router, registry_with()))
    assert seen == [True]


class _CutArgsClient(FakeLlmClient):
    """Streams the first `cuts` rounds as a tool call whose arguments never finish, raising as
    the openai-compatible adapter does when the output cap lands inside them."""

    def __init__(self, cuts: int, **kw: Any) -> None:
        super().__init__(**kw)
        self._cuts = cuts

    async def converse_stream(self, **kw: Any) -> AsyncIterator[Any]:  # type: ignore[override]
        if len(self.stream_calls) < self._cuts:
            self.stream_calls.append(dict(kw))
            yield TextChunk(text="writing it")
            yield ToolCallChunk(index=0, name="run_python", text='{"code": "print(')
            raise LlmToolArgumentsError("local: streamed tool_call arguments were not JSON")
        async for part in super().converse_stream(**kw):
            yield part


def _cut_router(cuts: int, turns: list[LlmTurn]) -> tuple[LlmRouter, _CutArgsClient]:
    fake = _CutArgsClient(cuts, turns=turns)
    return LlmRouter({"local": fake}, {"agent.turn": ("local", "test-model")}), fake


async def test_a_round_cut_off_inside_a_tool_call_is_retried_with_a_note() -> None:
    """Owner, 2026-12-17: a plan step's 35 minutes of work failed on one tool call the output
    cap cut off mid-arguments. The round is tried again, told to write in smaller pieces."""
    router, fake = _cut_router(1, [LlmTurn("made it", (), "end_turn", LlmUsage(10, 3))])
    steps: list[tuple[str, bool, int]] = []

    class Recorder:
        async def step(self, *, idx: int, kind: str, name: str, ok: bool, cost_tokens: int) -> None:
            steps.append((kind, ok, cost_tokens))

    events = await collect(AgentLoop(router, registry_with(), recorder=Recorder()))
    assert LoopStoppedEvent(retrying=True, cause="cut_off") in events
    assert ReasoningReclassify(text="writing it") in events
    assert DoneEvent(stop_reason="end_turn") in events
    nudge = fake.stream_calls[1]["messages"][-1]
    assert isinstance(nudge, UserMessage) and "smaller calls" in nudge.text
    assert fake.stream_calls[1]["messages"][:-1] == fake.stream_calls[0]["messages"]
    # What the cut round wrote is charged (~4 chars a token), though its usage never arrived.
    assert steps[0] == ("model", False, len('writing it{"code": "print(') // 4)
    acc = TranscriptAccumulator()
    for e in events:
        acc.feed(e)
    assert acc.answer_text == "made it"


async def test_a_second_cut_off_round_ends_the_turn_with_the_error() -> None:
    router, fake = _cut_router(2, [])
    events: list[ChatEvent] = []
    with pytest.raises(LlmToolArgumentsError):
        async for e in AgentLoop(router, registry_with()).run_stream(
            session=OWNER, scopes=("general",), conversation=[UserMessage(text="go")]
        ):
            events.append(e)
    assert [e for e in events if isinstance(e, LoopStoppedEvent)] == [
        LoopStoppedEvent(retrying=True, cause="cut_off"),
        LoopStoppedEvent(retrying=False, cause="cut_off"),
    ]
    assert len(fake.stream_calls) == 2


async def test_a_watched_background_turn_asks_for_the_chats_room() -> None:
    router, _ = stream_router_with([LlmTurn("done", (), "end_turn", LlmUsage(1, 1))])
    seen: list[object] = []
    original = router.converse_stream

    def spy(task: str, **kw: Any) -> Any:
        seen.append(kw.get("owner_watching"))
        return original(task, **kw)

    router.converse_stream = spy  # type: ignore[method-assign]
    await collect(AgentLoop(router, registry_with(), owner_watching=True))
    await collect(AgentLoop(router, registry_with()))
    assert seen == [True, False]


def test_tool_argument_slices_are_batched_per_call() -> None:
    """A long argument is one token a frame from the model; the PWA gets it a few times a
    second, each slice with the call's true length, and a new call shows at once."""
    now = [0.0]
    stream = _ArgsStream(clock=lambda: now[0])
    first = stream.feed(ToolCallChunk(index=0, name="canvas", text='{"html": "'))
    assert first == [ToolCallDelta(index=0, name="canvas", text='{"html": "', chars=10)]
    assert stream.feed(ToolCallChunk(index=0, name="canvas", text="<h1>")) == []
    assert stream.feed(ToolCallChunk(index=0, name="canvas", text="Hi")) == []
    now[0] = 0.3
    assert stream.feed(ToolCallChunk(index=0, name="canvas", text="</h1>")) == [
        ToolCallDelta(index=0, name="canvas", text="<h1>Hi</h1>", chars=21)
    ]
    assert stream.feed(ToolCallChunk(index=0, name="canvas", text='"}')) == []
    # The next call flushes what the last one held, then opens its own.
    assert stream.feed(ToolCallChunk(index=1, name="show", text="{}")) == [
        ToolCallDelta(index=0, name="canvas", text='"}', chars=23),
        ToolCallDelta(index=1, name="show", text="{}", chars=2),
    ]
    assert stream.flush() == []


async def test_a_looped_round_is_retried_once_with_a_note() -> None:
    """Owner, 2026-12-15: a round the router stops for looping runs again once, with a note
    to the model; its looped text goes to the thinking trace and is never stored as a round."""
    turns = [
        LlmTurn("la la la", (), "repetition", LlmUsage(10, 5)),
        LlmTurn("the song", (), "end_turn", LlmUsage(10, 3)),
    ]
    router, fake = stream_router_with(turns, stream_chunks=[["la la la"], ["the song"]])
    rounds: list[Any] = []
    loop = AgentLoop(router, registry_with())
    events = [
        e
        async for e in loop.run_stream(
            session=OWNER,
            scopes=("general",),
            conversation=[UserMessage(text="sing")],
            on_round=rounds.append,
        )
    ]
    assert ReasoningReclassify(text="la la la") in events
    assert LoopStoppedEvent(retrying=True) in events
    assert DoneEvent(stop_reason="end_turn") in events
    # Only the retried call carries the note; the stored rounds are the answer alone.
    first, second = fake.stream_calls[0]["messages"], fake.stream_calls[1]["messages"]
    assert second[:-1] == first
    assert isinstance(second[-1], UserMessage) and "stuck repeating" in second[-1].text
    assert [r.text for r in rounds] == ["the song"]
    acc = TranscriptAccumulator()
    for e in events:
        acc.feed(e)
    assert acc.answer_text == "the song"


async def test_a_plan_call_padded_with_empty_subtasks_is_stopped_and_retried() -> None:
    """Owner, 2026-12-16: a plan call that kept appending empty sub-tasks t1.19, t1.20, ...
    is stopped before it runs, like a looped round, and the round is tried again."""
    padding = [{"id": f"t1.{n}", "title": "", "status": "todo"} for n in range(1, 40)]
    runaway = {"tasks": [{"id": "t1", "title": "Get the photos", "subtasks": padding}]}
    turns = [
        LlmTurn("", (ToolCall("c1", "plan", runaway),), "tool_use", LlmUsage(10, 5)),
        LlmTurn("the plan", (), "end_turn", LlmUsage(10, 3)),
    ]
    router, fake = stream_router_with(turns)
    events = await collect(AgentLoop(router, registry_with()))
    assert LoopStoppedEvent(retrying=True) in events
    assert DoneEvent(stop_reason="end_turn") in events
    assert not [e for e in events if isinstance(e, ToolResultEvent)]
    assert "stuck repeating" in fake.stream_calls[1]["messages"][-1].text


async def test_a_second_loop_in_a_turn_ends_it() -> None:
    turns = [
        LlmTurn("", (), "repetition", LlmUsage(10, 5)),
        LlmTurn("", (), "repetition", LlmUsage(10, 5)),
    ]
    router, fake = stream_router_with(turns)
    events = await collect(AgentLoop(router, registry_with()))
    assert [e for e in events if isinstance(e, LoopStoppedEvent)] == [
        LoopStoppedEvent(retrying=True),
        LoopStoppedEvent(retrying=False),
    ]
    assert DoneEvent(stop_reason="repetition") in events
    assert len(fake.stream_calls) == 2


@pytest.mark.parametrize(
    "guardrails",
    [Guardrails(max_steps=1), Guardrails(max_cost_tokens=15)],
    ids=["last-step", "over-budget"],
)
async def test_a_loop_with_no_room_to_retry_ends_the_turn(guardrails: Guardrails) -> None:
    router, fake = stream_router_with([LlmTurn("", (), "repetition", LlmUsage(10, 5))])
    events = await collect(AgentLoop(router, registry_with(), guardrails=guardrails))
    assert [e for e in events if isinstance(e, LoopStoppedEvent)] == [
        LoopStoppedEvent(retrying=False)
    ]
    assert DoneEvent(stop_reason="repetition") in events
    assert len(fake.stream_calls) == 1


async def test_a_sub_agent_round_cut_on_a_loop_lands_on_the_forced_final() -> None:
    # Every call is watched now (#2433), so a whole-answer child round can end on a loop; its
    # text is the loop, never the child's answer.
    turns = [
        LlmTurn("wait wait wait", (), "repetition", LlmUsage(1, 1)),
        LlmTurn("synthesized", (), "end_turn", LlmUsage(1, 1)),
    ]
    router, _ = router_with(turns)
    result = await AgentLoop(router, registry_with()).run(
        session=OWNER,
        scopes=("general",),
        conversation=[UserMessage(text="q")],
        force_final_answer=True,
    )
    assert result.text == "synthesized"


async def test_a_buffered_round_cut_on_a_loop_is_thinking_not_the_answer() -> None:
    router, _ = stream_router_with(
        [LlmTurn("wait wait wait", (), "repetition", LlmUsage(1, 1))],
    )
    events = await collect_buffered(AgentLoop(router, registry_with()))
    assert not any(isinstance(e, TextDelta) for e in events)
    assert any(isinstance(e, ReasoningDelta) and e.text == "wait wait wait" for e in events)


async def test_a_turn_is_marked_once_it_reads_outside_text() -> None:
    """`read_outside` is what keeps a page read in an owner turn from booking a future task
    outright: an inside tool leaves it unset, any other tool sets it for the rest of the turn."""
    seen: list[tuple[str, bool]] = []

    def probe(name: str) -> ToolHandler:
        async def handler(arguments: dict, ctx: ToolContext) -> str:
            seen.append((name, ctx.read_outside))
            return "ok"

        return handler

    turns = [
        LlmTurn("", (ToolCall("c1", "current_time", {}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("", (ToolCall("c2", "future_task", {}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("", (ToolCall("c3", "web_fetch", {}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("", (ToolCall("c4", "future_task", {}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("done", (), "end_turn", LlmUsage(1, 1)),
    ]
    router, _ = router_with(turns)
    tools = [make_tool(n, probe(n)) for n in ("current_time", "future_task", "web_fetch")]
    await run(AgentLoop(router, registry_with(*tools)))
    assert seen == [
        ("current_time", False),
        ("future_task", False),
        ("web_fetch", True),
        ("future_task", True),
    ]


@pytest.mark.parametrize("buffer_retry", [False, True])
async def test_a_turn_starts_marked_when_its_seed_says_it_read_outside(buffer_retry: bool) -> None:
    """A page an earlier turn read replays into this one, so /chat seeds the mark: even an
    inside tool, the turn's first, sees it set, on the streamed and the buffered path."""
    seen: list[bool] = []

    async def handler(arguments: dict, ctx: ToolContext) -> str:
        seen.append(ctx.read_outside)
        return "ok"

    turns = [
        LlmTurn("", (ToolCall("c1", "future_task", {}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("done", (), "end_turn", LlmUsage(1, 1)),
    ]
    router, _ = stream_router_with(turns)
    loop = AgentLoop(router, registry_with(make_tool("future_task", handler)))
    async for _ in loop.run_stream(
        session=OWNER,
        scopes=("general",),
        conversation=[UserMessage(text="book it")],
        buffer_retry=buffer_retry,
        outside_seed=["history"],
    ):
        pass
    assert seen == [True]


def _replayed(*names: str) -> list[tuple[str, list[LlmMessage]]]:
    """One earlier turn, its answer having called `names`."""
    calls = tuple(ToolCall(f"c{i}", n, {}) for i, n in enumerate(names))
    return [
        ("user", [UserMessage(text="earlier")]),
        (
            "assistant",
            [
                AssistantMessage(tool_calls=calls),
                ToolResultMessage(results=tuple(ToolResult(c.id, "r") for c in calls)),
                AssistantMessage(text="answer"),
            ],
        ),
    ]


def _turns_back(tool: str, back: int) -> list[tuple[str, list[LlmMessage]]]:
    """A chat whose turn `back` from the latest called `tool`, the rest only plain answers."""
    turns = [_replayed() for _ in range(5)]
    turns[-back] = _replayed(tool)
    return [e for t in turns for e in t]


def test_outside_seed_marks_a_replayed_outside_result() -> None:
    assert outside_seed(
        _replayed("current_time", "web_fetch"), text_history=["user"], attachments=False
    ) == ["history"]


@pytest.mark.parametrize(
    ("tool", "back", "seed"),
    [
        ("web_search", 4, []),
        ("web_fetch", 2, ["history"]),
        ("web_fetch", 3, ["history"]),
        ("weather", 1, []),
        ("generate_image", 1, []),
        ("gmail_read", 1, ["history"]),
        ("external_video", 1, ["history"]),
        ("desktop", 1, ["history"]),
        ("save_file", 1, ["history"]),
        ("plan", 1, ["history"]),
        ("jcontrol", 1, ["history"]),
        ("fetch_image", 1, ["history"]),
    ],
)
def test_outside_seed_looks_back_three_turns_at_outside_text(
    tool: str, back: int, seed: list[str]
) -> None:
    """Only a tool that hands back text an outsider wrote counts, and only in the last three
    turns: an old page has been answered over, and the weather was never anyone's words."""
    assert outside_seed(_turns_back(tool, back), text_history=[], attachments=False) == seed


def test_outside_seed_leaves_a_clean_history_unseeded() -> None:
    # Only inside tools, and no earlier calls at all: nothing outside reached the turn.
    assert (
        outside_seed(_replayed("current_time", "reminder"), text_history=[], attachments=False)
        == []
    )
    assert outside_seed([], text_history=[], attachments=False) == []
    assert outside_seed(None, text_history=[], attachments=False) == []


def test_outside_seed_marks_a_text_history_whose_calls_cant_be_seen() -> None:
    assert outside_seed(None, text_history=["user", "assistant"], attachments=False) == ["history"]
    # Its window is three turns too: an answer older than that, then only the owner's words.
    old = ["user", "assistant", "user", "user", "user"]
    assert outside_seed(None, text_history=old, attachments=False) == []


def test_outside_seed_marks_an_owners_attachment() -> None:
    assert outside_seed([], text_history=[], attachments=True) == ["attachments"]
    assert outside_seed([], text_history=[], attachments=False, widget_ask=True) == ["widget_ask"]
    assert outside_seed(_replayed("web_fetch"), text_history=[], attachments=True) == [
        "history",
        "attachments",
    ]


async def test_a_web_call_carrying_the_owners_fix_is_refused_at_dispatch() -> None:
    """2026-12-23: jerv reasoned past its prompt and web-searched the owner's coordinates.
    The loop refuses that call whatever the model thought (agent/position_gate.py)."""
    calls: list[str] = []

    async def web_handler(arguments: dict, ctx: ToolContext) -> str:
        calls.append(arguments["query"])
        return "results"

    turns = [
        LlmTurn(
            "",
            (ToolCall("c1", "web_search", {"query": "gas near 35.2271, -80.843"}),),
            "tool_use",
            LlmUsage(1, 1),
        ),
        LlmTurn(
            "",
            (ToolCall("c2", "web_search", {"query": "gas Cocoa FL"}),),
            "tool_use",
            LlmUsage(1, 1),
        ),
        LlmTurn("done", (), "end_turn", LlmUsage(1, 1)),
    ]
    router, _ = stream_router_with(turns)
    registry = registry_with(make_tool("web_search", web_handler, permission="web"))
    events = [
        ev
        async for ev in AgentLoop(router, registry).run_stream(
            session=OWNER,
            scopes=("general",),
            conversation=[UserMessage(text="nearest gas?")],
            tools_allow=frozenset({"web_search"}),
            here=(35.22710, -80.84310),
        )
    ]
    assert any(e.type == "done" for e in events)
    assert calls == ["gas Cocoa FL"]
    results = [e for e in events if isinstance(e, ToolResultEvent)]
    assert [r.ok for r in results] == [False, True]


@pytest.mark.parametrize("spoken", [True, False])
async def test_a_spoken_turn_tells_its_tools(spoken: bool) -> None:
    seen: list[bool] = []

    async def probe(arguments: dict, ctx: ToolContext) -> str:
        seen.append(ctx.spoken)
        return "ok"

    turns = [
        LlmTurn("", (ToolCall("c1", "probe", {}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("done", (), "end_turn", LlmUsage(1, 1)),
    ]
    router, _ = router_with(turns)
    loop = AgentLoop(router, registry_with(make_tool("probe", probe)))
    loop.speak_aloud(spoken)
    await run(loop)
    assert seen == [spoken]


@pytest.mark.parametrize(
    ("spoken", "owner_voice", "seen_voice"),
    [(True, True, True), (True, False, False), (False, True, False)],
)
async def test_only_a_spoken_turn_carries_the_owners_voice(
    spoken: bool, owner_voice: bool, seen_voice: bool
) -> None:
    seen: list[bool] = []

    async def probe(arguments: dict, ctx: ToolContext) -> str:
        seen.append(ctx.owner_voice)
        return "ok"

    turns = [
        LlmTurn("", (ToolCall("c1", "probe", {}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("done", (), "end_turn", LlmUsage(1, 1)),
    ]
    router, _ = router_with(turns)
    loop = AgentLoop(router, registry_with(make_tool("probe", probe)))
    loop.speak_aloud(spoken, owner_voice=owner_voice)
    await run(loop)
    assert seen == [seen_voice]


def test_outside_seed_marks_a_replayed_ask_dave_turn_in_its_window() -> None:
    """A widget's Ask Dave message replays as Dave's words, not the owner's, for as long as an
    outside read would (WIDGETS_PLAN.md §5b)."""
    replayed = [("user", ()), ("assistant", ())]
    seed = outside_seed(replayed, text_history=[], attachments=False, marked=[True, False])
    assert seed == ["widget_ask"]
    old = [("user", ()), ("assistant", ()), *[("user", ()), ("assistant", ())] * 3]
    marked = [True, *[False] * 7]
    assert outside_seed(old, text_history=[], attachments=False, marked=marked) == []


async def test_a_turn_that_reads_health_is_held_to_the_box(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Brain chats hold the medical history and the statistics by default (owner, 2026-12-28):
    # every model call of a turn that reads a firewalled domain, or may read the statistics,
    # carries local_only beside the loop's slot pin, and its tools are told so (`on_box`) for
    # their own model calls. Any other turn's call is exactly as before.
    from jbrain.agent.health_pass import HealthStatsPass

    turns = [LlmTurn("done", (), "end_turn", LlmUsage(5, 5))]
    cases = (
        (("general", "health"), SlotRole.SCHEDULED, None, True),
        (("general", "finance"), None, None, True),
        (("general",), None, HealthStatsPass(allowed=True), True),
        (("general",), None, HealthStatsPass(allowed=False, food=True), False),
        (("general",), None, None, False),
    )
    for scopes, slot, health, held in cases:
        seen: list[dict[str, Any]] = []
        router, _ = stream_router_with(list(turns))
        real = router.converse_stream

        def spy(*a: Any, _real: Any = real, _seen: Any = seen, **kw: Any) -> Any:
            _seen.append(kw)
            return _real(*a, **kw)

        monkeypatch.setattr(router, "converse_stream", spy)
        loop = AgentLoop(router, registry_with(), slot_role=slot)
        loop.allow_health_stats(health)
        _ = [
            e
            async for e in loop.run_stream(
                session=OWNER,
                scopes=scopes,
                conversation=[UserMessage(text="hi")],
                context_window=1_000_000,
            )
        ]
        assert (seen[0].get("local_only") is True) is held, scopes
        assert ("slot_role" in seen[0]) is (slot is not None)


async def own_records(arguments: dict, ctx: ToolContext) -> ToolOutput:
    return ToolOutput("12h at the workshop", result_brief="12h", own_data=True)


async def test_an_answer_read_off_the_owners_records_is_not_labeled_general_knowledge() -> None:
    # A figure read off the owner's location trail: the tool surfaced no note, so the corpus is
    # empty, but "from general knowledge" would tell the owner the opposite of where it came from.
    turns = [
        LlmTurn("", (ToolCall("c1", "trail", {}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("You have been there 12 hours.", (), "end_turn", LlmUsage(1, 1)),
    ]
    router, _ = stream_router_with(turns)
    events = await collect(AgentLoop(router, registry_with(make_tool("trail", own_records))))
    assert isinstance(events[-1], DoneEvent)
    assert not any(isinstance(e, GeneralKnowledgeEvent) for e in events)


async def test_a_search_that_found_nothing_still_labels_general_knowledge() -> None:
    # The KB agent searches first; found nothing, it answers from its own knowledge, which is
    # just what the label is for. Only a tool that read the owner's records lifts it.
    turns = [
        LlmTurn("", (ToolCall("c1", "search", {"q": "jeff"}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("Jeff is a short form of Jeffrey.", (), "end_turn", LlmUsage(1, 1)),
    ]
    router, _ = stream_router_with(turns)
    events = await collect(AgentLoop(router, registry_with(make_tool("search", search))))
    assert isinstance(events[-1], GeneralKnowledgeEvent)


async def test_a_buffered_answer_read_off_the_owners_records_is_not_labeled() -> None:
    router, _ = router_with(
        [
            LlmTurn("", (ToolCall("c1", "trail", {}),), "tool_use", LlmUsage(1, 1)),
            LlmTurn("You have been there 12 hours.", (), "end_turn", LlmUsage(1, 1)),
        ]
    )
    events = await collect_buffered(
        AgentLoop(router, registry_with(make_tool("trail", own_records)))
    )
    assert any(isinstance(e, ToolResultEvent) and e.ok for e in events)
    assert not any(isinstance(e, GeneralKnowledgeEvent) for e in events)


async def test_a_buffered_answer_with_no_lookup_is_still_labeled_general_knowledge() -> None:
    router, _ = router_with(
        [LlmTurn("Jeff is a short form of Jeffrey.", (), "end_turn", LlmUsage(1, 1))]
    )
    events = await collect_buffered(AgentLoop(router, registry_with(make_tool("search", search))))
    assert isinstance(events[-1], GeneralKnowledgeEvent)
