"""jerv light's hand-off (agent/handoff.py): a new jerv chat with the owner's words, and a jerv
turn run there in the background like a reminder's (WATCH_APP_PLAN.md W1)."""

import asyncio
from types import SimpleNamespace
from typing import Any, cast

import pytest

from jbrain.agent import handoff
from jbrain.agent.agents import HANDOFF_TOOL, JERV_TOOLS
from jbrain.agent.handoff import (
    FAILED,
    HANDOFF_NOTE,
    MAX_REQUEST_CHARS,
    MAX_WAITING,
    NOT_STARTED,
    HandoffRunner,
    build_handoff_handlers,
    handoff_title,
)
from jbrain.agent.live_turn import _LiveTurn
from jbrain.agent.loop import ToolContext, ToolOutput
from jbrain.db.session import SessionContext
from jbrain.llm import UserMessage

PID = "00000000-0000-0000-0000-0000000000aa"


class _Sessions:
    def __init__(self) -> None:
        self.made: list[dict[str, Any]] = []

    async def create(self, ctx: SessionContext, **kw: Any) -> SimpleNamespace:
        self.made.append({"ctx": ctx, **kw})
        return SimpleNamespace(id=f"chat-{len(self.made)}")


class _Runlog:
    def __init__(self) -> None:
        self.started: list[dict[str, Any]] = []
        self.finished: list[dict[str, Any]] = []

    async def start(self, ctx: SessionContext, **kw: Any) -> str:
        self.started.append(kw)
        return f"run-{len(self.started)}"

    def bound(self, ctx: SessionContext, run_id: str) -> str:
        return f"recorder:{run_id}"

    async def finish(self, ctx: SessionContext, run_id: str, **kw: Any) -> None:
        self.finished.append({"run_id": run_id, **kw})


class _Transcript:
    def __init__(self) -> None:
        self.users: list[dict[str, Any]] = []
        self.answers: list[dict[str, Any]] = []

    async def record_user(self, ctx: SessionContext, **kw: Any) -> str:
        self.users.append(kw)
        return "turn-1"

    async def record_answer(self, ctx: SessionContext, **kw: Any) -> None:
        self.answers.append(kw)


class _Executor:
    def __init__(self, *, fail: bool = False) -> None:
        self.calls: list[dict[str, Any]] = []
        self.fail = fail
        self.release = asyncio.Event()
        self.release.set()

    async def run_turn(self, **kw: Any) -> SimpleNamespace:
        self.calls.append(kw)
        await self.release.wait()
        if self.fail:
            raise RuntimeError("model down")
        return SimpleNamespace(
            result=SimpleNamespace(
                text="Here's a plan for Saturday.", stop_reason="end_turn", steps=3, cost_tokens=99
            ),
            tools=[{"name": "web_search"}],
            reasoning="thought",
        )


def _runner(**kw: Any) -> tuple[HandoffRunner, _Sessions, _Runlog, _Transcript, _Executor]:
    sessions, runlog, transcript = _Sessions(), _Runlog(), _Transcript()
    executor = kw.pop("executor", _Executor())
    runner = HandoffRunner(
        sessions=cast(Any, sessions),
        executor=cast(Any, executor),
        runlog=cast(Any, runlog),
        transcript=cast(Any, transcript),
        live_turns=kw.pop("live_turns", {}),
        **kw,
    )
    return runner, sessions, runlog, transcript, executor


async def _settled(runner: HandoffRunner) -> None:
    await asyncio.gather(*list(runner._turns))  # noqa: SLF001


async def test_a_hand_off_opens_a_new_jerv_chat_with_the_owners_words() -> None:
    runner, sessions, runlog, transcript, executor = _runner()
    words = "Plan a day trip to St. Augustine this Saturday with the girls."
    made = await runner.hand_off(PID, words)
    await _settled(runner)

    [chat] = sessions.made
    assert chat["agent"] == "jerv"
    assert chat["origin"] == "pwa"  # his own chat in the app, not the Desk panel's
    assert chat["domain_scopes"] == []
    assert chat["ctx"] == SessionContext(principal_id=PID, principal_kind="owner")
    assert made.session_id == "chat-1" and made.title == chat["title"] == handoff_title(words)
    assert transcript.users == [{"session_id": "chat-1", "run_id": "run-1", "user_text": words}]

    [call] = executor.calls
    assert call["profile"].name == "jerv"
    assert call["profile"].tools == JERV_TOOLS  # full jerv, every normal approval
    assert call["agent_session_id"] == "chat-1"
    assert call["read_scopes"] == ()
    assert call["read_ctx"].owner_scoped and call["read_ctx"].domain_scopes == ()
    assert call["root_tree"] is True
    messages = call["conversation"]
    assert all(isinstance(m, UserMessage) for m in messages)
    assert [m.text for m in messages[1:]] == [HANDOFF_NOTE, words]

    [answer] = transcript.answers
    assert answer["assistant_text"] == "Here's a plan for Saturday."
    assert answer["tools"] == [{"name": "web_search"}]
    assert runlog.finished[0]["status"] == "done"
    assert runner.live_turns == {}


async def test_the_chat_reads_busy_while_its_turn_runs() -> None:
    executor = _Executor()
    executor.release.clear()
    runner, *_ = _runner(executor=executor)
    made = await runner.hand_off(PID, "Research standing desks under 400 dollars.")
    await asyncio.sleep(0)
    [live] = runner.live_turns.values()
    assert isinstance(live, _LiveTurn)
    assert live.session_id == made.session_id and not live.done
    executor.release.set()
    await _settled(runner)
    assert runner.live_turns == {}


@pytest.mark.parametrize("words", ["", "   ", "x" * (MAX_REQUEST_CHARS + 1)])
async def test_an_empty_or_oversized_request_is_refused(words: str) -> None:
    runner, sessions, *_ = _runner()
    with pytest.raises(handoff.HandoffRefused):
        await runner.hand_off(PID, words)
    assert sessions.made == []


async def test_at_most_a_few_hand_offs_run_at_once() -> None:
    executor = _Executor()
    executor.release.clear()
    runner, sessions, *_ = _runner(executor=executor)
    for n in range(MAX_WAITING):
        await runner.hand_off(PID, f"request {n}")
    with pytest.raises(handoff.HandoffRefused):
        await runner.hand_off(PID, "one too many")
    assert len(sessions.made) == MAX_WAITING
    executor.release.set()
    await _settled(runner)


async def test_a_full_box_waits_and_then_says_so_in_the_chat() -> None:
    busy = {f"other-{n}": _LiveTurn(session_id=f"s{n}") for n in range(2)}
    runner, _s, runlog, transcript, executor = _runner(
        live_turns=busy, max_concurrent=2, start_wait_s=0.05, poll_s=0.01
    )
    await runner.hand_off(PID, "Compare three robot vacuums.")
    await _settled(runner)
    assert executor.calls == []
    assert transcript.answers[0]["assistant_text"] == NOT_STARTED
    assert runlog.finished[0]["stop_reason"] == "busy"
    assert set(runner.live_turns) == set(busy)


async def test_it_starts_once_a_place_frees() -> None:
    other = _LiveTurn(session_id="s0")
    runner, _s, _r, transcript, executor = _runner(
        live_turns={"other": other}, max_concurrent=1, poll_s=0.01
    )
    await runner.hand_off(PID, "Find a plumber open on Sunday.")
    await asyncio.sleep(0.03)
    assert executor.calls == []
    other.done = True
    await _settled(runner)
    assert len(executor.calls) == 1
    assert transcript.answers[0]["assistant_text"] == "Here's a plan for Saturday."


async def test_a_failed_turn_leaves_a_line_in_the_chat() -> None:
    runner, _s, runlog, transcript, _e = _runner(executor=_Executor(fail=True))
    await runner.hand_off(PID, "Book a table for four.")
    await _settled(runner)
    assert transcript.answers[0]["assistant_text"] == FAILED
    assert runlog.finished[0]["status"] == "error"
    assert runner.live_turns == {}


async def test_drain_stops_a_running_hand_off() -> None:
    executor = _Executor()
    executor.release.clear()
    runner, *_ = _runner(executor=executor)
    await runner.hand_off(PID, "Write a long letter.")
    await asyncio.sleep(0)
    await runner.drain()
    assert runner._turns == set()  # noqa: SLF001
    assert runner.live_turns == {}


def test_a_long_request_is_named_by_its_first_words() -> None:
    title = handoff_title("Plan a two week road trip " * 10)
    assert title.endswith("…") and len(title) <= handoff.TITLE_CHARS + 1
    assert not title[:-1].endswith(" ")
    assert handoff_title("  Short\nask ") == "Short ask"


# --- the tool ---------------------------------------------------------------------------


def _ctx(kind: str = "owner") -> ToolContext:
    return ToolContext(session=SessionContext(principal_id=PID, principal_kind=kind), scopes=())


async def test_the_tool_is_named_as_the_persona_grants_it() -> None:
    assert set(build_handoff_handlers(lambda: None)) == {HANDOFF_TOOL}


async def test_the_tool_passes_the_words_and_names_the_chat() -> None:
    runner, sessions, *_ = _runner()
    tool = build_handoff_handlers(lambda: runner)[HANDOFF_TOOL]
    out = await tool({"request": "Plan my trip to Denver."}, _ctx())
    await _settled(runner)
    assert isinstance(out, ToolOutput) and not out.failed
    assert '"Plan my trip to Denver."' in out
    assert out.result_brief == "passed on: Plan my trip to Denver."
    assert sessions.made[0]["ctx"].principal_id == PID


async def test_the_tool_refuses_without_a_runner_or_an_owner() -> None:
    assert "isn't available" in await build_handoff_handlers(lambda: None)[HANDOFF_TOOL](
        {"request": "x"}, _ctx()
    )
    runner, sessions, *_ = _runner()
    tool = build_handoff_handlers(lambda: runner)[HANDOFF_TOOL]
    assert "Only the owner" in await tool({"request": "x"}, _ctx("intake_link"))
    refused = await tool({"request": ""}, _ctx())
    assert isinstance(refused, ToolOutput) and refused.failed
    assert sessions.made == []


async def test_stop_in_the_app_ends_the_turn_and_keeps_what_it_said() -> None:
    executor = _Executor()
    executor.release.clear()
    runner, _s, runlog, transcript, _e = _runner(executor=executor)
    await runner.hand_off(PID, "Summarize the news.")
    await asyncio.sleep(0)
    [live] = runner.live_turns.values()
    assert isinstance(live, _LiveTurn) and live.task is not None
    live.task.cancel()  # what the chat's Stop does: the turn itself, not the runner
    await _settled(runner)
    assert runlog.finished[0]["stop_reason"] == "stopped"
    assert transcript.answers[0]["assistant_text"] == handoff.STOPPED


async def test_the_turn_reads_the_owners_timezone() -> None:
    class _Store:
        async def owner_timezone(self, ctx: SessionContext) -> str:
            return "America/New_York"

    runner, _s, _r, _t, executor = _runner(settings_store=cast(Any, _Store()))
    await runner.hand_off(PID, "What's on this weekend?")
    await _settled(runner)
    assert executor.calls[0]["timezone"] == "America/New_York"
