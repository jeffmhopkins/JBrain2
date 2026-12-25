"""jerv gets no position while the owner's location switch is off or paused (api/agent.py)."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from jbrain.api.agent import _location_note
from jbrain.db.session import SessionContext
from jbrain.locations.appsource import Sharing
from tests.unit.fakes import FakeAppSource

OWNER = SessionContext(principal_id="o", principal_kind="owner")


def _request(source: object) -> object:
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(location_app_source=source)))


@pytest.mark.asyncio
async def test_on_leaves_the_turn_alone() -> None:
    assert await _location_note(_request(FakeAppSource()), OWNER) is None  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_off_and_paused_say_so() -> None:
    now = datetime.now(UTC)
    off = FakeAppSource(state=Sharing("off", None, now))
    assert "turned location sharing off" in (await _location_note(_request(off), OWNER))  # type: ignore[arg-type,operator]
    until = now + timedelta(hours=2)
    paused = FakeAppSource(state=Sharing("paused", until, now, last_pause_from=now))
    note = await _location_note(_request(paused), OWNER)  # type: ignore[arg-type]
    assert note is not None and until.isoformat(timespec="minutes") in note


@pytest.mark.asyncio
async def test_an_unreadable_switch_counts_as_not_on() -> None:
    class Broken:
        async def sharing(self, ctx: SessionContext, now: datetime) -> Sharing:
            raise RuntimeError("db down")

    assert await _location_note(_request(Broken()), OWNER) is not None  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_the_now_tools_say_the_switch_and_the_past_ones_answer() -> None:
    from jbrain.agent.locationtools import _NOW_TOOLS, _paused_now

    async def answer(arguments: dict, ctx: object) -> str:
        return "you are at Home"

    held = _paused_now(answer, None)  # type: ignore[arg-type]
    paused = SimpleNamespace(location_note="paused until 18:00")
    assert await held({}, paused) == "paused until 18:00"  # type: ignore[arg-type]
    assert await held({}, SimpleNamespace(location_note=None)) == "you are at Home"  # type: ignore[arg-type]
    assert {"where_was_i", "nearby_now", "home_status", "where_is"} <= _NOW_TOOLS
    assert "location_history" not in _NOW_TOOLS and "time_at_place" not in _NOW_TOOLS


@pytest.mark.asyncio
async def test_the_handlers_hold_the_now_tools() -> None:
    from jbrain.agent.locationtools import build_location_handlers
    from jbrain.agent.loop import ToolContext

    handlers = build_location_handlers(None, None, None)  # type: ignore[arg-type]
    ctx = ToolContext(
        session=SessionContext(principal_id="o", principal_kind="owner"),
        scopes=(),
        location_note="off",
    )
    # Never reaches a repo: the switch answers first.
    assert await handlers["where_was_i"]({}, ctx) == "off"


@pytest.mark.asyncio
async def test_a_task_with_no_turn_note_still_reads_the_switch() -> None:
    from jbrain.agent.locationtools import _paused_now

    async def answer(arguments: dict, ctx: object) -> str:
        return "you are at Home"

    now = datetime.now(UTC)
    paused = FakeAppSource(
        state=Sharing("paused", now + timedelta(hours=1), now, last_pause_from=now)
    )
    ctx = SimpleNamespace(location_note=None, session=OWNER)
    out = await _paused_now(answer, paused)({}, ctx)  # type: ignore[arg-type]
    assert "paused location sharing" in out

    class Broken:
        async def sharing(self, ctx: SessionContext, now: datetime) -> Sharing:
            raise RuntimeError("db down")

    assert "couldn't check" in await _paused_now(answer, Broken())({}, ctx)  # type: ignore[arg-type]
    on = await _paused_now(answer, FakeAppSource())({}, ctx)  # type: ignore[arg-type]
    assert on == "you are at Home"
