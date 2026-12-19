"""The agent clock: the ambient date/time block and the `current_time` tool."""

import asyncio
from datetime import UTC, datetime

import pytest

from jbrain.agent.agents import JERV_TOOLS
from jbrain.agent.clock import _CLOCK_FRAME, WAIT_MAX_SECONDS, build_clock_handlers, now_block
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
