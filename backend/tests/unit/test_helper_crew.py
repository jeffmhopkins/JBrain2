"""Helpers that run beside jerv (docs/plans/JERV_HELPERS_PLAN.md): the turn's crew, the
non-blocking spawn and `wait_subagents`, the loop's end-of-turn join, and the crew closing with
the turn. No model or database: fakes and the loop's own test seams."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import pytest

from jbrain.agent import spawn as spawn_mod
from jbrain.agent.contracts import (
    DoneEvent,
    SubagentDoneEvent,
    SubagentSpawnedEvent,
    ToolViewEvent,
)
from jbrain.agent.crew import HelperCrew
from jbrain.agent.loop import AgentLoop, AgentResult, ToolContext, _Live, _with_live
from jbrain.agent.spawn import SpawnService
from jbrain.agent.tree import TreeState
from jbrain.llm import LlmTurn, LlmUsage, TextChunk, ToolCall, ToolResultMessage, UserMessage
from tests.unit.test_agent_loop import OWNER, make_tool, registry_with, stream_router_with
from tests.unit.test_spawn import (
    _FakeLoop,
    _FakeRouter,
    _FakeRunLog,
    _FakeSessions,
    _FakeTranscript,
)

# --- the crew on its own ------------------------------------------------------------


async def _value(v: str, gate: asyncio.Event | None = None) -> str:
    if gate is not None:
        await gate.wait()
    return v


async def test_collect_returns_each_finished_helper_once_in_start_order() -> None:
    crew = HelperCrew()
    crew.start("a", "A", _value("ra"))
    crew.start("b", "B", _value("rb"))
    assert await crew.collect() == [("a", "ra"), ("b", "rb")]
    assert crew.uncollected() == []
    assert await crew.collect() == []


async def test_collect_first_returns_as_soon_as_one_is_done() -> None:
    crew = HelperCrew()
    gate = asyncio.Event()
    crew.start("slow", "Slow", _value("rs", gate))
    crew.start("fast", "Fast", _value("rf"))
    assert await crew.collect(first=True) == [("fast", "rf")]
    assert crew.running() == ["slow"]
    gate.set()
    assert await crew.collect() == [("slow", "rs")]


async def test_collect_ignores_ids_it_never_started() -> None:
    crew = HelperCrew()
    crew.start("a", "A", _value("ra"))
    assert await crew.collect(["nope"]) == []
    assert await crew.collect(["a", "nope"]) == [("a", "ra")]


async def test_aclose_cancels_running_helpers_and_waits_for_them() -> None:
    crew = HelperCrew()
    settled: list[str] = []

    async def _long() -> str:
        try:
            await asyncio.sleep(60)
        finally:
            settled.append("closed")
        return "never"

    crew.start("x", "X", _long())
    await asyncio.sleep(0)
    await crew.aclose()
    assert settled == ["closed"]
    assert crew.running() == []
    # A cancelled helper has no result to hand back.
    assert await crew.collect() == []


# --- the spawn service in crew mode ---------------------------------------------------


@pytest.fixture
def service(monkeypatch: pytest.MonkeyPatch) -> SpawnService:
    _FakeLoop.calls = []
    monkeypatch.setattr(spawn_mod, "AgentLoop", _FakeLoop)
    return SpawnService(
        router=_FakeRouter("local", "gufo"),  # type: ignore[arg-type]
        registry=object(),  # type: ignore[arg-type]
        sessions=_FakeSessions(),  # type: ignore[arg-type]
        runlog=_FakeRunLog(),  # type: ignore[arg-type]
        transcript=_FakeTranscript(),  # type: ignore[arg-type]
    )


def _crew_ctx(crew: HelperCrew, captured: list) -> ToolContext:
    from jbrain.agent.agents import JERV_TOOLS
    from jbrain.db.session import SessionContext

    return ToolContext(
        session=SessionContext(principal_id="p1", principal_kind="owner"),
        scopes=(),
        agent_session_id="parent-sess",
        depth=0,
        agent_tools=JERV_TOOLS,
        tree=TreeState(),
        run_id="parent-run",
        emit_event=captured.append,
        crew=crew,
    )


_TWO = {
    "tasks": [
        {"persona": "research", "brief": "a", "label": "Alpha"},
        {"persona": "research", "brief": "b", "label": "Beta"},
    ]
}


async def test_spawn_in_a_chat_turn_returns_at_once_with_helper_ids(
    service: SpawnService,
) -> None:
    crew = HelperCrew(call_id="spawn-1")
    captured: list = []
    out = await service.spawn_fan(_crew_ctx(crew, captured), _TWO)
    assert "Started 2 helpers" in out and "wait_subagents" in out
    assert "sess-1: Alpha" in out and "sess-2: Beta" in out
    assert set(crew.helpers) == {"sess-1", "sess-2"}
    await crew.collect()
    await crew.aclose()


async def test_helper_events_carry_the_spawn_call_id_after_it_returned(
    service: SpawnService,
) -> None:
    crew = HelperCrew(call_id="spawn-1")
    captured: list = []
    await service.spawn_fan(_crew_ctx(crew, captured), _TWO)
    # A later call is dispatching by the time the helpers report.
    crew.call_id = "other-call"
    await crew.collect()
    stamped = [e for e in captured if hasattr(e, "tool_call_id")]
    assert stamped and {e.tool_call_id for e in stamped} == {"spawn-1"}
    assert any(isinstance(e, SubagentDoneEvent) for e in captured)
    assert any(isinstance(e, ToolViewEvent) for e in captured)


async def test_wait_returns_summaries_once_then_says_nothing_new(service: SpawnService) -> None:
    crew = HelperCrew(call_id="spawn-1")
    ctx = _crew_ctx(crew, [])
    await service.spawn_fan(ctx, _TWO)
    first = await service.wait_helpers(ctx, {})
    assert "summary for sess-1" in first and "summary for sess-2" in first
    # The spawn call carries the roster card; the wait adds no second one.
    assert getattr(first, "view", None) is None
    again = await service.wait_helpers(ctx, {})
    assert again.startswith("No unread helper results")


async def test_wait_without_helpers_says_so(service: SpawnService) -> None:
    assert "nothing to wait for" in await service.wait_helpers(_crew_ctx(HelperCrew(), []), {})


async def test_one_semaphore_caps_helpers_across_every_fan_of_the_turn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    live = 0
    peak = 0

    class _SlowLoop(_FakeLoop):
        async def run(self, **kw: Any) -> AgentResult:
            nonlocal live, peak
            live += 1
            peak = max(peak, live)
            await asyncio.sleep(0.01)
            live -= 1
            return await super().run(**kw)

    monkeypatch.setattr(spawn_mod, "AgentLoop", _SlowLoop)
    svc = SpawnService(
        router=_FakeRouter("local", "gufo"),  # type: ignore[arg-type]
        registry=object(),  # type: ignore[arg-type]
        sessions=_FakeSessions(),  # type: ignore[arg-type]
        runlog=_FakeRunLog(),  # type: ignore[arg-type]
    )
    crew = HelperCrew()
    ctx = _crew_ctx(crew, [])
    tasks = [{"persona": "research", "brief": f"q{i}", "label": f"L{i}"} for i in range(3)]
    await svc.spawn_fan(ctx, {"tasks": tasks})
    await svc.spawn_fan(ctx, {"tasks": tasks})
    await crew.collect()
    assert peak == 3


async def test_a_serial_engine_blocks_the_fan_instead(monkeypatch: pytest.MonkeyPatch) -> None:
    """A helper beside jerv is a second stream on the device, so an engine that cannot decode
    two at once runs the fan as it always did: blocking, one child at a time."""
    monkeypatch.setattr(spawn_mod, "AgentLoop", _FakeLoop)
    svc = SpawnService(
        router=_FakeRouter("local", "standard"),  # type: ignore[arg-type]
        registry=object(),  # type: ignore[arg-type]
        sessions=_FakeSessions(),  # type: ignore[arg-type]
        runlog=_FakeRunLog(),  # type: ignore[arg-type]
    )
    crew = HelperCrew()
    out = await svc.spawn_fan(_crew_ctx(crew, []), _TWO)
    assert out.startswith("Sub-agent results")
    assert crew.helpers == {}


async def test_gufo_runs_the_crew_beside_jerv(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(spawn_mod, "AgentLoop", _FakeLoop)
    svc = SpawnService(
        router=_FakeRouter("local", "gufo"),  # type: ignore[arg-type]
        registry=object(),  # type: ignore[arg-type]
        sessions=_FakeSessions(),  # type: ignore[arg-type]
        runlog=_FakeRunLog(),  # type: ignore[arg-type]
    )
    crew = HelperCrew()
    out = await svc.spawn_fan(_crew_ctx(crew, []), _TWO)
    assert "Started 2 helpers" in out
    await crew.collect()


async def test_a_helper_that_fails_around_its_run_degrades(
    service: SpawnService, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _broken(*_a: Any, **_k: Any) -> Any:
        raise RuntimeError("router down")

    monkeypatch.setattr(service, "_run_child", _broken)
    crew = HelperCrew(call_id="spawn-1")
    captured: list = []
    ctx = _crew_ctx(crew, captured)
    await service.spawn_fan(ctx, _TWO)
    out = await service.wait_helpers(ctx, {})
    assert "[FAILED]" in out and "router down" in out
    assert any(isinstance(e, SubagentDoneEvent) and not e.ok for e in captured)


async def test_collect_skips_a_helper_that_raised() -> None:
    async def _boom() -> str:
        raise RuntimeError("x")

    crew = HelperCrew()
    crew.start("bad", "Bad", _boom())
    crew.start("ok", "Ok", _value("r"))
    assert await crew.collect() == [("ok", "r")]
    # Read once all the same, so it never holds the turn's answer.
    assert crew.uncollected() == []


async def test_a_helper_with_no_result_costs_one_join_not_every_step() -> None:
    async def _cancelled_fan(arguments: dict, ctx: ToolContext) -> str:
        assert ctx.crew is not None

        async def _gone() -> str:
            raise asyncio.CancelledError

        ctx.crew.start("h1", "Gone", _gone())
        return "Started 1 helper"

    turns = [
        LlmTurn("", (ToolCall("c1", "fan", {}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("A.", (), "end_turn", LlmUsage(1, 1)),
        LlmTurn("B.", (), "end_turn", LlmUsage(1, 1)),
        LlmTurn("C.", (), "end_turn", LlmUsage(1, 1)),
    ]
    router, fake = stream_router_with(turns)
    loop = AgentLoop(router, registry_with(make_tool("fan", _cancelled_fan)))
    _ = [
        e
        async for e in loop.run_stream(
            session=OWNER, scopes=(), conversation=[UserMessage(text="go")], tree=TreeState()
        )
    ]
    assert len(fake.stream_calls) == 3


def test_only_jerv_holds_the_helper_tools() -> None:
    from jbrain.agent.agents import AGENTS
    from jbrain.agent.toolregistry import NEVER_DEFAULT

    assert {"spawn_subagent", "wait_subagents"} <= NEVER_DEFAULT
    holders = {name for name, a in AGENTS.items() if a.tools and "wait_subagents" in a.tools}
    assert holders == {"jerv"}


# --- the loop: crew lifecycle, the join, live events ---------------------------------


@dataclass(frozen=True)
class _Result:
    label: str
    summary: str


def _fan_tool(gate: asyncio.Event | None = None, seen: list | None = None):  # noqa: ANN202
    async def _fan(arguments: dict, ctx: ToolContext) -> str:
        if seen is not None:
            seen.append(ctx.crew)
        if ctx.crew is None:
            return "blocking fan"
        sink = ctx.emit_event
        call = ctx.crew.call_id

        async def _helper() -> _Result:
            if gate is not None:
                await gate.wait()
            await asyncio.sleep(0)
            if sink is not None:
                sink(
                    SubagentDoneEvent(
                        tool_call_id=call,
                        child_id="h1",
                        ok=True,
                        stop_reason="end_turn",
                        summary="pump specs",
                        tree_spent=0,
                        tree_budget=0,
                    )
                )
            return _Result("Pumps", "HELPER FINDINGS: all three hold 100% at 5F")

        ctx.crew.start("h1", "Pumps", _helper())
        return "Started 1 helper"

    return _fan


async def test_a_root_chat_turn_gets_a_crew_and_others_do_not() -> None:
    seen: list = []
    turns = [
        LlmTurn("", (ToolCall("c1", "fan", {}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("done", (), "end_turn", LlmUsage(1, 1)),
    ]
    cases: list[dict[str, Any]] = [
        {"tree": TreeState()},
        {"tree": None},
        {"tree": TreeState(), "depth": 1},
        {"tree": TreeState(), "buffer_retry": True},
    ]
    for kw in cases:
        router, _ = stream_router_with(list(turns))
        loop = AgentLoop(router, registry_with(make_tool("fan", _fan_tool(seen=seen))))
        _ = [
            e
            async for e in loop.run_stream(
                session=OWNER, scopes=(), conversation=[UserMessage(text="go")], **kw
            )
        ]
    assert isinstance(seen[0], HelperCrew)
    assert seen[1:] == [None, None, None]


async def test_stop_while_the_answer_waits_on_helpers_cancels_them() -> None:
    gate = asyncio.Event()
    seen: list = []
    turns = [
        LlmTurn("", (ToolCall("c1", "fan", {}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("Partial.", (), "end_turn", LlmUsage(1, 1)),
        LlmTurn("never", (), "end_turn", LlmUsage(1, 1)),
    ]
    router, fake = stream_router_with(turns)
    loop = AgentLoop(router, registry_with(make_tool("fan", _fan_tool(gate=gate, seen=seen))))

    async def _drive() -> None:
        async for _e in loop.run_stream(
            session=OWNER, scopes=(), conversation=[UserMessage(text="go")], tree=TreeState()
        ):
            pass

    task = asyncio.ensure_future(_drive())
    for _ in range(50):
        await asyncio.sleep(0)
        if len(fake.stream_calls) >= 2:
            break
    await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    crew = seen[0]
    assert crew.helpers["h1"].task.cancelled()
    assert len(fake.stream_calls) == 2


async def test_an_answer_with_unread_helpers_waits_for_them_and_writes_again() -> None:
    turns = [
        LlmTurn("", (ToolCall("c1", "fan", {}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("Partial answer.", (), "end_turn", LlmUsage(1, 1)),
        LlmTurn(" With the helper's findings.", (), "end_turn", LlmUsage(1, 1)),
    ]
    router, fake = stream_router_with(turns)
    loop = AgentLoop(router, registry_with(make_tool("fan", _fan_tool())))
    rounds: list = []
    events = [
        e
        async for e in loop.run_stream(
            session=OWNER,
            scopes=(),
            conversation=[UserMessage(text="go")],
            tree=TreeState(),
            on_round=rounds.append,
        )
    ]
    done = [e for e in events if isinstance(e, SubagentDoneEvent)]
    assert done and done[0].tool_call_id == "c1"
    assert [e for e in events if isinstance(e, DoneEvent)][-1].stop_reason == "end_turn"
    assert len(fake.stream_calls) == 3
    sent = fake.stream_calls[2]["messages"]
    # The findings come back as a tool result, never in the owner's voice.
    assert not any(isinstance(m, UserMessage) and "HELPER FINDINGS" in m.text for m in sent)
    results = [m for m in sent if isinstance(m, ToolResultMessage)]
    assert any("HELPER FINDINGS" in r.content for m in results for r in m.results)
    assert "Partial answer." in str(sent)
    # The wait is a recorded round, so a reopened chat replays the whole answer.
    assert [r.calls[0].name for r in rounds if r.calls][-1] == "wait_subagents"
    assert any(r.text == "Partial answer." for r in rounds)
    joins = [e for e in events if e.type == "tool_call" and e.name == "wait_subagents"]
    assert joins and joins[0].id.startswith("join_") and len(joins[0].id) <= 40
    assert "continue from where you stopped" in str(sent)


async def test_helpers_already_read_do_not_hold_the_answer() -> None:
    crew_seen: list = []

    async def _wait(arguments: dict, ctx: ToolContext) -> str:
        assert ctx.crew is not None
        got = await ctx.crew.collect()
        return f"read {len(got)}"

    turns = [
        LlmTurn("", (ToolCall("c1", "fan", {}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("", (ToolCall("c2", "wait", {}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("Answer.", (), "end_turn", LlmUsage(1, 1)),
    ]
    router, fake = stream_router_with(turns)
    loop = AgentLoop(
        router,
        registry_with(make_tool("fan", _fan_tool(seen=crew_seen)), make_tool("wait", _wait)),
    )
    events = [
        e
        async for e in loop.run_stream(
            session=OWNER, scopes=(), conversation=[UserMessage(text="go")], tree=TreeState()
        )
    ]
    assert len(fake.stream_calls) == 3
    # The helper reported while `wait` was dispatching, still under its spawn call.
    done = [e for e in events if isinstance(e, SubagentDoneEvent)]
    assert done and done[0].tool_call_id == "c1"


async def test_stopping_the_turn_cancels_its_helpers() -> None:
    gate = asyncio.Event()
    seen: list = []
    turns = [
        LlmTurn("", (ToolCall("c1", "fan", {}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("Answer.", (), "end_turn", LlmUsage(1, 1)),
    ]
    router, _ = stream_router_with(turns)
    loop = AgentLoop(router, registry_with(make_tool("fan", _fan_tool(gate=gate, seen=seen))))
    stream = loop.run_stream(
        session=OWNER, scopes=(), conversation=[UserMessage(text="go")], tree=TreeState()
    )
    async for e in stream:
        if e.type == "tool_result":
            break
    await stream.aclose()
    crew = seen[0]
    assert isinstance(crew, HelperCrew)
    assert crew.running() == []
    assert crew.helpers["h1"].task.cancelled()


# --- merging helper events into a model round -------------------------------------------


async def test_with_live_interleaves_queue_events_with_the_model_stream() -> None:
    q: asyncio.Queue[Any] = asyncio.Queue()
    release = asyncio.Event()

    async def _parts() -> AsyncIterator[Any]:
        yield TextChunk("one")
        await release.wait()
        yield TextChunk("two")

    ev = SubagentSpawnedEvent(child_id="h1", persona="research", label="L", depth=1)
    out: list[Any] = []
    async for part in _with_live(_parts(), q):
        out.append(part)
        if len(out) == 1:
            q.put_nowait(("progress", 1, None, None))  # a dispatch's tuple is not forwarded
            q.put_nowait(ev)
        elif len(out) == 2:
            release.set()
    assert isinstance(out[0], TextChunk)
    assert isinstance(out[1], _Live) and out[1].event is ev
    assert isinstance(out[2], TextChunk) and out[2].text == "two"


async def test_with_live_puts_back_an_event_it_took_but_did_not_pass_on() -> None:
    q: asyncio.Queue[Any] = asyncio.Queue()

    async def _parts() -> AsyncIterator[Any]:
        yield TextChunk("one")
        yield TextChunk("two")

    gen = _with_live(_parts(), q)
    assert isinstance(await gen.__anext__(), TextChunk)
    ev = SubagentSpawnedEvent(child_id="h1", persona="research", label="L", depth=1)
    q.put_nowait(ev)
    await asyncio.sleep(0)
    await gen.aclose()
    assert q.get_nowait() is ev
