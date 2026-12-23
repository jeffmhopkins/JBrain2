"""LoopTurnExecutor.run_turn's optional streaming sink (`acc` + `on_event`) — the seam that
lets a plan continuation stream its events onto a `_LiveTurn` broker while still folding the
durable transcript shape — and its context-usage accounting (the meter fix): it resolves the
window and passes it into run_stream so the loop EMITS UsageEvents, then returns the fullest
step's usage for the caller to persist. AgentLoop is faked; no LLM, no DB."""

from types import SimpleNamespace

import pytest

import jbrain.tasks.runner as runner_mod
from jbrain.agent.agents import agent_for
from jbrain.agent.contracts import UsageEvent
from jbrain.agent.tree import TreeState
from jbrain.db.session import SessionContext
from jbrain.llm.slot_roles import SlotRole
from jbrain.tasks.runner import LoopTurnExecutor

OWNER = SessionContext(principal_id="11111111-1111-1111-1111-111111111111", principal_kind="owner")


class _Ev:
    """A minimal ChatEvent stand-in: `type` for the accumulator, `model_dump_json` for the
    SSE sink."""

    def __init__(self, kind: str) -> None:
        self.type = kind

    def model_dump_json(self) -> str:
        return f'{{"type": "{self.type}"}}'


class _FakeLoop:
    """Yields a fixed event stream in place of the real ReAct loop, and records the kwargs
    run_turn drove it with (so the test can assert the window was passed through)."""

    seen_kwargs: dict = {}
    init_kwargs: dict = {}

    sees_video: bool | None = None
    watches_stills: bool | None = None
    sees_images: bool | None = None

    def __init__(self, *_a: object, **_k: object) -> None:
        _FakeLoop.init_kwargs = _k

    def see_tool_videos(self, on: bool, *, stills: bool = False) -> None:
        _FakeLoop.sees_video = on
        _FakeLoop.watches_stills = stills

    def see_tool_images(self, on: bool) -> None:
        _FakeLoop.sees_images = on

    def allow_ask_back(self, granted: object) -> None:
        _FakeLoop.ask_back = granted

    def reveal(self, names: object) -> None:
        _FakeLoop.revealed = names

    async def run_stream(self, **kwargs: object):  # type: ignore[no-untyped-def]
        _FakeLoop.seen_kwargs = kwargs
        yield _Ev("text_delta")
        # A real UsageEvent so run_turn's isinstance check captures the fill.
        yield UsageEvent(
            input_tokens=1200, output_tokens=300, context_window=5000, slot="scheduled"
        )
        yield _Ev("done")


class _FakeAcc:
    """A render accumulator that just records what it was fed, so the test doesn't couple to
    real event shapes."""

    def __init__(self) -> None:
        self.fed: list = []

    def feed(self, ev: object) -> None:
        self.fed.append(ev)

    answer_text = "hello"
    stop_reason = "stop"
    reasoning_text = ""

    def tool_steps(self) -> list[dict]:
        return []

    def record_round(self, _round: object) -> None:
        return None

    def open_round(self, _round: object) -> None:
        return None


async def _effort(_key: str) -> str:
    return "medium"


_window_roles: list[object] = []


async def _window(_key: str, slot_role: object = None) -> int:
    _window_roles.append(slot_role)
    return 5000


async def _sees(_key: str) -> bool:
    return True


async def _no_video(_key: str) -> bool:
    return False


def _router(video: bool = False, watches: bool | None = None) -> SimpleNamespace:
    watches = video if watches is None else watches
    return SimpleNamespace(
        effective_reasoning_effort=_effort,
        context_window=_window,
        supports_vision=_sees,
        supports_video=_sees if video else _no_video,
        watches_video=_sees if watches else _no_video,
    )


@pytest.mark.parametrize(("video", "watches"), [(False, False), (True, True), (False, True)])
async def test_a_turn_offers_watch_video_exactly_when_chat_would(
    monkeypatch: pytest.MonkeyPatch, video: bool, watches: bool
) -> None:
    # The keeper primes the tools /chat offers that model: a plan step that hid watch_video on
    # a video model (or showed it elsewhere) would diverge from the prime inside the tools.
    monkeypatch.setattr(runner_mod, "AgentLoop", _FakeLoop)
    executor = LoopTurnExecutor(router=_router(video, watches), registry=object())  # type: ignore[arg-type]
    await executor.run_turn(
        profile=agent_for("jerv"),
        read_ctx=OWNER,
        read_scopes=(),
        conversation=[],
        timezone=None,
        recorder=object(),
        agent_session_id="sess-1",
        acc=_FakeAcc(),  # type: ignore[arg-type]
    )
    assert _FakeLoop.sees_video is video and _FakeLoop.sees_images is True
    # A picture-only model that watches a span as pictures is offered the tool too.
    assert _FakeLoop.watches_stills is (watches and not video)


async def test_a_turns_rounds_reach_its_accumulator(monkeypatch: pytest.MonkeyPatch) -> None:
    # A plan step inside its chat is recorded from its rounds, so the chat's next turn replays it.
    monkeypatch.setattr(runner_mod, "AgentLoop", _FakeLoop)
    executor = LoopTurnExecutor(router=_router(), registry=object())  # type: ignore[arg-type]
    acc = _FakeAcc()
    await executor.run_turn(
        profile=agent_for("jerv"),
        read_ctx=OWNER,
        read_scopes=(),
        conversation=[],
        timezone=None,
        recorder=object(),
        agent_session_id="sess-1",
        acc=acc,  # type: ignore[arg-type]
    )
    assert _FakeLoop.seen_kwargs.get("on_round") == acc.record_round
    assert _FakeLoop.seen_kwargs.get("on_calls") == acc.open_round


@pytest.mark.asyncio
async def test_run_turn_streams_events_to_sink_and_uses_supplied_acc(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With `acc` + `on_event` supplied (the continuation's streaming path): every loop event
    is fed to the CALLER's accumulator (so it can serve as the reattach snapshot) AND handed
    to the sink (so it can emit an SSE frame onto the live-turn broker), in order."""
    monkeypatch.setattr(runner_mod, "AgentLoop", _FakeLoop)
    executor = LoopTurnExecutor(router=_router(), registry=object())  # type: ignore[arg-type]

    acc = _FakeAcc()
    seen: list = []
    executed = await executor.run_turn(
        profile=agent_for("jerv"),
        read_ctx=OWNER,
        read_scopes=(),
        conversation=[],
        timezone=None,
        recorder=object(),
        agent_session_id="sess-1",
        acc=acc,  # type: ignore[arg-type]
        on_event=seen.append,
    )

    # The sink and the caller's acc both saw every event (text_delta, usage, done), in order.
    assert [getattr(e, "type", None) for e in seen] == ["text_delta", "usage", "done"]
    assert [getattr(e, "type", None) for e in acc.fed] == ["text_delta", "usage", "done"]
    # The result is shaped from the SAME accumulator the caller passed.
    assert executed.result.text == "hello"
    assert executed.result.stop_reason == "stop"


@pytest.mark.asyncio
async def test_run_turn_passes_the_window_and_returns_the_context_fill(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The meter fix (Gap #1/#2): run_turn resolves the context window and PASSES it into
    run_stream — which is what makes the loop emit UsageEvents on this (continuation/task) path
    — then returns the fullest step's fill so the caller can persist the meter seed. Without the
    window, the loop suppresses every UsageEvent and a reattached client's meter stays frozen."""
    monkeypatch.setattr(runner_mod, "AgentLoop", _FakeLoop)
    executor = LoopTurnExecutor(router=_router(), registry=object())  # type: ignore[arg-type]

    executed = await executor.run_turn(
        profile=agent_for("jerv"),
        read_ctx=OWNER,
        read_scopes=(),
        conversation=[],
        timezone=None,
        recorder=object(),
        agent_session_id="sess-1",
        acc=_FakeAcc(),  # type: ignore[arg-type]  # stub events don't fit the real accumulator
    )

    # The resolved window was threaded into the loop (so it emits UsageEvents at all)…
    assert _FakeLoop.seen_kwargs.get("context_window") == 5000
    # …and run_turn returned the fullest step's fill (input+output) + the window for the caller
    # (the continuation) to persist via record_context.
    assert executed.context_used == 1500
    assert executed.context_window == 5000
    # …filed under the slot the step ran in, for the meter's expanded list.
    assert executed.context_slots == {"scheduled": {"used": 1500, "window": 5000}}


@pytest.mark.asyncio
async def test_root_tree_seeds_a_rooted_fan_so_spawn_is_allowed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`root_tree=True` (the plan-continuation path) seeds this turn as the ROOT of a sub-agent
    fan — a `TreeState` with a real budget — exactly as /chat does. That non-None `ctx.tree` is
    what lets a plan step call spawn_subagent (which refuses when `ctx.tree is None`). Without
    it a plan whose steps fanned out got 'only available in an interactive owner turn' on every
    step."""
    monkeypatch.setattr(runner_mod, "AgentLoop", _FakeLoop)
    executor = LoopTurnExecutor(router=_router(), registry=object())  # type: ignore[arg-type]

    await executor.run_turn(
        profile=agent_for("jerv"),
        read_ctx=OWNER,
        read_scopes=(),
        conversation=[],
        timezone=None,
        recorder=object(),
        agent_session_id="sess-1",
        acc=_FakeAcc(),  # type: ignore[arg-type]
        root_tree=True,
    )
    tree = _FakeLoop.seen_kwargs.get("tree")
    assert isinstance(tree, TreeState)
    assert tree.tree_budget > 0  # a real fan budget, sized off the turn's own per-turn cap


@pytest.mark.asyncio
async def test_no_root_tree_leaves_the_turn_treeless(monkeypatch: pytest.MonkeyPatch) -> None:
    """The default (a headless scheduled task) passes NO tree, so `ctx.tree` stays None and the
    fan-out tools keep refusing — an autonomous cron turn does not silently gain deep research."""
    monkeypatch.setattr(runner_mod, "AgentLoop", _FakeLoop)
    executor = LoopTurnExecutor(router=_router(), registry=object())  # type: ignore[arg-type]

    await executor.run_turn(
        profile=agent_for("jerv"),
        read_ctx=OWNER,
        read_scopes=(),
        conversation=[],
        timezone=None,
        recorder=object(),
        agent_session_id="sess-1",
        acc=_FakeAcc(),  # type: ignore[arg-type]
    )
    assert _FakeLoop.seen_kwargs.get("tree") is None


@pytest.mark.parametrize(
    ("kwargs", "role"),
    [({}, SlotRole.SCHEDULED), ({"slot_role": SlotRole.WORKSHOP}, SlotRole.WORKSHOP)],
)
@pytest.mark.asyncio
async def test_run_turn_pins_its_slot_role_on_the_loop_and_the_window(
    monkeypatch: pytest.MonkeyPatch, kwargs: dict, role: SlotRole
) -> None:
    """Background turns default to the scheduled slot (tasks, plan continuations, jmolt night)
    and a note conversation names the workshop one; never jerv's interactive slot, whose
    prefix a background turn would otherwise evict on a pooled model."""
    monkeypatch.setattr(runner_mod, "AgentLoop", _FakeLoop)
    _window_roles.clear()
    executor = LoopTurnExecutor(router=_router(), registry=object(), **kwargs)  # type: ignore[arg-type]
    await executor.run_turn(
        profile=agent_for("jerv"),
        read_ctx=OWNER,
        read_scopes=(),
        conversation=[],
        timezone=None,
        recorder=object(),
        agent_session_id="sess-1",
        acc=_FakeAcc(),  # type: ignore[arg-type]
    )
    assert _FakeLoop.init_kwargs.get("slot_role") == role
    assert _window_roles == [role]


async def test_a_background_turn_gets_the_owners_position_from_its_source(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A reminder that says "tell me my position" runs here with no fix sent along, so the
    # executor asks its position source and hands the answer to the loop.
    from datetime import UTC, datetime

    from jbrain.locations.turnposition import TurnPosition

    at = datetime(2026, 12, 23, 16, 45, tzinfo=UTC)
    asked: list[tuple[SessionContext, object]] = []

    async def position(read_ctx: SessionContext, scopes: object) -> TurnPosition:
        asked.append((read_ctx, scopes))
        return TurnPosition(here=(35.2271, -80.8431), as_of=at)

    monkeypatch.setattr(runner_mod, "AgentLoop", _FakeLoop)
    executor = LoopTurnExecutor(router=_router(), registry=object(), position=position)  # type: ignore[arg-type]
    await executor.run_turn(
        profile=agent_for("jerv"),
        read_ctx=OWNER,
        read_scopes=("location",),
        conversation=[],
        timezone=None,
        recorder=object(),
        agent_session_id="sess-1",
        acc=_FakeAcc(),  # type: ignore[arg-type]
    )
    assert asked == [(OWNER, ("location",))]
    assert _FakeLoop.seen_kwargs["here"] == (35.2271, -80.8431)
    assert _FakeLoop.seen_kwargs["here_as_of"] == at
    assert _FakeLoop.seen_kwargs["location_note"] is None


async def test_a_turn_with_no_position_source_gets_none(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runner_mod, "AgentLoop", _FakeLoop)
    executor = LoopTurnExecutor(router=_router(), registry=object())  # type: ignore[arg-type]
    await executor.run_turn(
        profile=agent_for("jerv"),
        read_ctx=OWNER,
        read_scopes=("location",),
        conversation=[],
        timezone=None,
        recorder=object(),
        agent_session_id="sess-1",
        acc=_FakeAcc(),  # type: ignore[arg-type]
    )
    assert _FakeLoop.seen_kwargs["here"] is None and _FakeLoop.seen_kwargs["location_note"] is None


@pytest.mark.parametrize(
    ("kwargs", "watching"),
    [
        ({}, False),
        ({"supervised": True}, True),
        # A plan step's room no longer hangs on whether the app polled in the last 15s: a 16k
        # cap cut one off mid-think and the plan began the step again (2026-12-23).
        ({"owners_work": True}, True),
    ],
)
async def test_the_owners_own_work_gets_the_room_of_a_watched_turn(
    monkeypatch: pytest.MonkeyPatch, kwargs: dict, watching: bool
) -> None:
    monkeypatch.setattr(runner_mod, "AgentLoop", _FakeLoop)
    executor = LoopTurnExecutor(router=_router(), registry=object())  # type: ignore[arg-type]
    await executor.run_turn(
        profile=agent_for("jerv"),
        read_ctx=OWNER,
        read_scopes=(),
        conversation=[],
        timezone=None,
        recorder=object(),
        agent_session_id="sess-1",
        acc=_FakeAcc(),  # type: ignore[arg-type]
        **kwargs,
    )
    assert _FakeLoop.init_kwargs.get("owner_watching") is watching
