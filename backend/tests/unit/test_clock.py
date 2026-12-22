"""The agent clock: the ambient date/time block and the `current_time` tool."""

import asyncio
import uuid
from datetime import UTC, datetime

import pytest

from jbrain.agent.agents import JERV_TOOLS
from jbrain.agent.clock import (
    _CLOCK_FRAME,
    UNTIL_DONE_MAX_S,
    WAIT_MAX_SECONDS,
    Pending,
    build_clock_handlers,
    now_block,
    unless_news,
    until_done_seconds,
)
from jbrain.agent.crew import HelperCrew
from jbrain.agent.loop import ToolContext, ToolOutput
from jbrain.db.session import SessionContext

FIXED = datetime(2026, 6, 19, 18, 30, tzinfo=UTC)  # a Friday


def _ctx(tz: str | None) -> ToolContext:
    session = SessionContext(principal_id="p", principal_kind="owner")
    return ToolContext(session=session, scopes=(), timezone=tz)


def test_now_block_is_data_framed_and_names_the_day() -> None:
    block = now_block(None, now=FIXED)
    assert block.startswith(_CLOCK_FRAME)
    # Friday in UTC, with the zone labeled.
    assert "Friday, June 19, 2026, 18:30 (UTC)" in block


def test_now_block_localizes_to_the_owner_zone() -> None:
    # 18:30 UTC is 03:30 the next day (Saturday) in Tokyo (+9).
    block = now_block("Asia/Tokyo", now=FIXED)
    assert "Saturday, June 20, 2026, 03:30 (Asia/Tokyo)" in block


def test_now_block_falls_back_to_utc_for_an_unknown_zone() -> None:
    block = now_block("Mars/Phobos", now=FIXED)
    assert "(UTC)" in block


@pytest.mark.asyncio
async def test_current_time_uses_the_owner_zone_by_default() -> None:
    handler = build_clock_handlers()["current_time"]
    out = await handler({}, _ctx("America/New_York"))
    assert "(America/New_York)" in out


@pytest.mark.asyncio
async def test_current_time_converts_to_a_requested_zone() -> None:
    handler = build_clock_handlers()["current_time"]
    out = await handler({"timezone": "Europe/London"}, _ctx("America/New_York"))
    assert "(Europe/London)" in out


@pytest.mark.asyncio
async def test_current_time_reports_an_unknown_requested_zone_in_utc() -> None:
    handler = build_clock_handlers()["current_time"]
    out = await handler({"timezone": "Nowhere/Bogus"}, _ctx("America/New_York"))
    assert "isn't a known IANA timezone" in out and "(UTC)" in out


@pytest.mark.asyncio
async def test_wait_pauses_for_the_asked_seconds(monkeypatch: pytest.MonkeyPatch) -> None:
    slept: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        slept.append(seconds)

    monkeypatch.setattr("jbrain.agent.clock.asyncio.sleep", fake_sleep)
    out = await build_clock_handlers()["wait"]({"seconds": 40}, _ctx(None))
    assert slept == [40]
    assert isinstance(out, ToolOutput)
    assert "Waited 40 seconds" in out
    assert out.result_brief == "40s"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("raw", "expected"),
    [(0, 1), (-5, 1), (9999, WAIT_MAX_SECONDS), ("12.7", 12), ("soon", 1), ("inf", 1)],
)
async def test_wait_clamps_what_it_is_given(
    monkeypatch: pytest.MonkeyPatch, raw: object, expected: int
) -> None:
    slept: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        slept.append(seconds)

    monkeypatch.setattr("jbrain.agent.clock.asyncio.sleep", fake_sleep)
    await build_clock_handlers()["wait"]({"seconds": raw}, _ctx(None))
    assert slept == [expected]


@pytest.mark.asyncio
async def test_wait_is_cut_short_by_a_stop() -> None:
    """A Stop cancels the dispatch task; the pause must end then, not at its full length."""

    async def long_wait() -> None:
        await build_clock_handlers()["wait"]({"seconds": 120}, _ctx(None))

    task = asyncio.create_task(long_wait())
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=1)


def test_jerv_holds_the_wait_tool() -> None:
    assert "wait" in JERV_TOOLS


_CHAT = uuid.UUID("11111111-2222-3333-4444-555555555555")


def _turn(*, crew: HelperCrew | None = None) -> ToolContext:
    session = SessionContext(principal_id="p", principal_kind="owner")
    return ToolContext(
        session=session, scopes=(), timezone=None, agent_session_id=str(_CHAT), crew=crew
    )


@pytest.mark.asyncio
async def test_an_owner_note_ends_the_wait() -> None:
    """The owner's mid-turn note sets the crew's stir; jerv reads it now, not in two minutes."""
    crew = HelperCrew()
    task = asyncio.ensure_future(build_clock_handlers()["wait"]({"seconds": 120}, _turn(crew=crew)))
    await asyncio.sleep(0)
    crew.stir.set()
    out = await asyncio.wait_for(task, timeout=1)
    assert "Stopped waiting" in out and "news came in" in out
    assert isinstance(out, ToolOutput) and out.result_brief == "news"


@pytest.mark.asyncio
async def test_news_already_in_ends_the_wait_before_it_starts() -> None:
    crew = HelperCrew()
    crew.stir.set()
    out = await asyncio.wait_for(
        build_clock_handlers()["wait"]({"seconds": 120}, _turn(crew=crew)), timeout=1
    )
    assert "after 0 of 120 seconds" in out


@pytest.mark.asyncio
async def test_a_render_the_chat_started_ends_the_wait_and_says_how() -> None:
    ended = asyncio.Event()
    asked: list[uuid.UUID] = []

    def watch(chat: uuid.UUID) -> list[Pending]:
        asked.append(chat)
        return [Pending(ended=ended, outcome=lambda: "the track X you started is finished.")]

    wait = build_clock_handlers([watch])["wait"]
    task = asyncio.ensure_future(wait({"seconds": 120}, _turn(crew=HelperCrew())))
    await asyncio.sleep(0)
    ended.set()
    out = await asyncio.wait_for(task, timeout=1)
    assert asked == [_CHAT]
    assert "the track X you started is finished." in out
    assert "News came in" not in out
    assert isinstance(out, ToolOutput) and out.result_brief == "render ended"


@pytest.mark.asyncio
async def test_a_wait_with_nothing_ending_it_runs_its_length() -> None:
    def watch(_chat: uuid.UUID) -> list[Pending]:
        return [Pending(ended=asyncio.Event(), outcome=lambda: "never")]

    out = await build_clock_handlers([watch])["wait"]({"seconds": 1}, _turn(crew=HelperCrew()))
    assert "Waited 1 seconds" in out


@pytest.mark.asyncio
async def test_a_stop_ends_a_watched_wait() -> None:
    crew = HelperCrew()
    task = asyncio.ensure_future(build_clock_handlers()["wait"]({"seconds": 120}, _turn(crew=crew)))
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=1)
    # Nothing it waited on is left behind to fire into a turn that is over.
    assert not crew.stir.is_set()


@pytest.mark.asyncio
async def test_a_wait_outside_a_chat_watches_no_renders() -> None:
    def watch(_chat: uuid.UUID) -> list[Pending]:
        raise AssertionError("no chat, so no renders to ask about")

    session = SessionContext(principal_id="p", principal_kind="owner")
    ctx = ToolContext(session=session, scopes=(), timezone=None, agent_session_id="not-a-uuid")
    out = await build_clock_handlers([watch])["wait"]({"seconds": 1}, ctx)
    assert "Waited 1 seconds" in out


@pytest.mark.asyncio
async def test_unless_news_gives_back_what_it_held_for() -> None:
    async def answer() -> str:
        return "yes"

    assert await unless_news(_turn(crew=HelperCrew()), answer()) == (True, "yes")
    # No crew (a helper's own turn, a non-streaming turn): nothing to wake it, so it just waits.
    assert await unless_news(_turn(), answer()) == (True, "yes")


@pytest.mark.asyncio
async def test_unless_news_lets_an_owner_note_through_and_leaves_the_work_running() -> None:
    crew = HelperCrew()
    work = asyncio.Event()

    async def slow() -> str:
        await work.wait()
        return "late"

    behind = asyncio.ensure_future(slow())

    async def watched() -> str:
        await asyncio.wait({behind})
        return "late"

    held = asyncio.ensure_future(unless_news(_turn(crew=crew), watched()))
    await asyncio.sleep(0)
    crew.stir.set()
    assert await asyncio.wait_for(held, timeout=1) == (False, None)
    assert not behind.done()
    work.set()
    assert await behind == "late"


@pytest.mark.asyncio
async def test_unless_news_with_news_already_in_does_not_start_the_wait() -> None:
    crew = HelperCrew()
    crew.stir.set()
    started: list[bool] = []

    async def never() -> str:
        started.append(True)
        return "x"

    assert await unless_news(_turn(crew=crew), never()) == (False, None)
    assert started == []


@pytest.mark.parametrize(
    ("raw", "expected"), [(None, 0), ("soon", 0), (-3, 0), (90, 90), (99999, UNTIL_DONE_MAX_S)]
)
def test_a_status_wait_is_clamped_to_half_an_hour(raw: object, expected: int) -> None:
    assert until_done_seconds(raw) == expected
