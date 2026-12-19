"""jerv's `reminder` tool: when a reminder is for, what it refuses, and what fires."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from jbrain.agent import remindertools
from jbrain.agent.loop import ToolContext, ToolOutput
from jbrain.agent.remindertools import (
    MAX_DEPTH,
    MAX_PENDING_PER_CHAT,
    MAX_TURNS_PER_DAY,
    Reminder,
    _parse_at,
    _until,
    _when_from,
    build_reminder_handlers,
    reminder_depth,
)
from jbrain.db.session import SessionContext

NY = ZoneInfo("America/New_York")
# 16:00 UTC is 11:00 in New York (EST).
NOW = datetime(2026, 12, 19, 16, 0, tzinfo=UTC)


class FakeRepo:
    def __init__(self) -> None:
        self.rows: list[Reminder] = []
        self.visible = True
        self.turns_today = 0

    async def session_context(self, ctx: SessionContext, session_id: str):
        return (ctx, "general") if self.visible else None

    async def create(
        self, ctx, session_id, *, domain_code, message, fire_at, prompt="", depth=0
    ) -> Reminder:
        row = Reminder(
            id=f"{len(self.rows):08d}-uuid",
            session_id=session_id,
            message=message,
            fire_at=fire_at,
            prompt=prompt,
            depth=depth,
        )
        self.rows.append(row)
        return row

    async def turns_since(self, ctx, session_id, since) -> int:
        return self.turns_today

    async def pending(self, ctx, session_id) -> list[Reminder]:
        return [r for r in self.rows if r.fired_at is None and r.canceled_at is None]

    async def cancel(self, ctx, session_id, reminder_id) -> bool:
        for i, r in enumerate(self.rows):
            if r.id == reminder_id and r.canceled_at is None:
                self.rows[i] = replace(r, canceled_at=NOW)
                return True
        return False


def _ctx(session_id: str | None = "chat-1") -> ToolContext:
    session = SessionContext(principal_id="p", principal_kind="owner")
    return ToolContext(
        session=session, scopes=(), timezone="America/New_York", agent_session_id=session_id
    )


def test_a_clock_time_is_the_next_one_in_the_owner_zone() -> None:
    assert _parse_at("17:30", NY, NOW) == datetime(2026, 12, 19, 22, 30, tzinfo=UTC)
    assert _parse_at("5:30pm", NY, NOW) == datetime(2026, 12, 19, 22, 30, tzinfo=UTC)
    # 7am has passed today in New York, so it is tomorrow's.
    assert _parse_at("7am", NY, NOW) == datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
    assert _parse_at("12am", NY, NOW) == datetime(2026, 12, 20, 5, 0, tzinfo=UTC)


def test_an_iso_time_without_a_zone_is_the_owner_s() -> None:
    assert _parse_at("2026-12-24T09:00", NY, NOW) == datetime(2026, 12, 24, 14, 0, tzinfo=UTC)
    assert _parse_at("2026-12-24T09:00+00:00", NY, NOW) == datetime(2026, 12, 24, 9, 0, tzinfo=UTC)


@pytest.mark.parametrize("raw", ["25:00", "13pm", "0am", "tomorrow", "9:75"])
def test_an_unreadable_time_is_none(raw: str) -> None:
    assert _parse_at(raw, NY, NOW) is None


@pytest.mark.parametrize(
    ("arguments", "needle"),
    [
        ({}, "Say when"),
        ({"in_minutes": 5, "at": "17:00"}, "not both"),
        ({"in_minutes": "soon"}, "must be a number"),
        ({"in_minutes": True}, "must be a number"),
        ({"in_minutes": 0}, "more than zero"),
        ({"in_minutes": 60 * 24 * 31}, "30 days"),
        ({"at": "2026-12-19T10:00"}, "already passed"),
        ({"at": "2027-03-01T10:00"}, "30 days"),
        ({"at": "whenever"}, "Couldn't read"),
    ],
)
def test_when_refuses_what_it_cannot_honor(arguments: dict, needle: str) -> None:
    got = _when_from(arguments, NY, NOW)
    assert isinstance(got, str)
    assert needle in got


def test_in_minutes_counts_from_now() -> None:
    assert _when_from({"in_minutes": 20}, NY, NOW) == NOW + timedelta(minutes=20)
    assert _when_from({"in_minutes": "1.5"}, NY, NOW) == NOW + timedelta(seconds=90)


def test_until_reads_like_a_person() -> None:
    assert _until(NOW + timedelta(seconds=40), NOW) == "in 40 s"
    assert _until(NOW + timedelta(minutes=20), NOW) == "in 20 min"
    assert _until(NOW + timedelta(hours=3), NOW) == "in 3 h"
    assert _until(NOW + timedelta(hours=3, minutes=5), NOW) == "in 3 h 5 min"
    assert _until(NOW + timedelta(days=4), NOW) == "in 4 days"


@pytest.fixture
def frozen(monkeypatch: pytest.MonkeyPatch) -> None:
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):  # type: ignore[override]
            return NOW if tz is None else NOW.astimezone(tz)

    monkeypatch.setattr(remindertools, "datetime", Clock)


@pytest.mark.asyncio
@pytest.mark.usefixtures("frozen")
async def test_set_list_and_cancel_a_reminder() -> None:
    repo = FakeRepo()
    tool = build_reminder_handlers(repo)["reminder"]  # type: ignore[arg-type]

    made = await tool({"message": "  Take the   pizza out ", "in_minutes": 12}, _ctx())
    assert isinstance(made, ToolOutput)
    assert "11:12" in made and "in 12 min" in made
    assert made.result_brief == "11:12, in 12 min"
    assert repo.rows[0].message == "Take the pizza out"
    assert repo.rows[0].fire_at == NOW + timedelta(minutes=12)

    listed = await tool({"action": "list"}, _ctx())
    assert "00000000" in listed and "Take the pizza out" in listed

    canceled = await tool({"action": "cancel", "id": "0000"}, _ctx())
    assert "Canceled the 11:12 reminder" in canceled
    assert "No reminders" in await tool({"action": "list"}, _ctx())
    assert "No pending reminder" in await tool({"action": "cancel", "id": "0000"}, _ctx())


@pytest.mark.asyncio
@pytest.mark.usefixtures("frozen")
async def test_set_refuses_without_a_chat_a_message_or_room() -> None:
    repo = FakeRepo()
    tool = build_reminder_handlers(repo)["reminder"]  # type: ignore[arg-type]
    assert "belongs to a chat" in await tool({"message": "x", "in_minutes": 1}, _ctx(None))
    assert "needs the message" in await tool({"in_minutes": 1}, _ctx())
    assert "under 300" in await tool({"message": "x" * 301, "in_minutes": 1}, _ctx())
    assert "set, list or cancel" in await tool({"action": "snooze"}, _ctx())
    assert "cancel needs" in await tool({"action": "cancel"}, _ctx())
    for _ in range(MAX_PENDING_PER_CHAT):
        await tool({"message": "x", "in_minutes": 5}, _ctx())
    assert "already has" in await tool({"message": "x", "in_minutes": 5}, _ctx())
    repo.visible = False
    assert "can't be reached" in await tool({"action": "list"}, _ctx())


@pytest.mark.asyncio
@pytest.mark.usefixtures("frozen")
async def test_a_reminder_s_prompt_and_depth_are_kept() -> None:
    repo = FakeRepo()
    tool = build_reminder_handlers(repo)["reminder"]  # type: ignore[arg-type]
    out = await tool(
        {"message": "Retrying images", "in_minutes": 10, "prompt": " Retry the 3 urls "}, _ctx()
    )
    assert "new turn in this chat with your prompt" in out
    assert (repo.rows[0].prompt, repo.rows[0].depth) == ("Retry the 3 urls", 0)
    assert "under 2000" in await tool(
        {"message": "x", "in_minutes": 1, "prompt": "p" * 2001}, _ctx()
    )


@pytest.mark.asyncio
@pytest.mark.usefixtures("frozen")
async def test_a_reminder_turn_can_chain_only_so_far() -> None:
    repo = FakeRepo()
    tool = build_reminder_handlers(repo)["reminder"]  # type: ignore[arg-type]
    token = reminder_depth.set(1)
    try:
        await tool({"message": "again", "in_minutes": 10}, _ctx())
        assert repo.rows[-1].depth == 2
        reminder_depth.set(MAX_DEPTH)
        refused = await tool({"message": "again", "in_minutes": 10}, _ctx())
        assert "can't set another" in refused
        assert len(repo.rows) == 1
    finally:
        reminder_depth.reset(token)


@pytest.mark.asyncio
@pytest.mark.usefixtures("frozen")
async def test_a_chat_that_ran_a_day_of_reminder_turns_sets_no_more() -> None:
    """The bound that holds when a chain is passed through a plan step or a resumed job."""
    repo = FakeRepo()
    repo.turns_today = MAX_TURNS_PER_DAY
    tool = build_reminder_handlers(repo)["reminder"]  # type: ignore[arg-type]
    assert "last day" in await tool({"message": "x", "in_minutes": 5}, _ctx())
    assert repo.rows == []
