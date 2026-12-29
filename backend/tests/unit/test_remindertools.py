"""jerv's `reminder` tool: when a reminder is for, what it refuses, and what fires."""

from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from jbrain.agent import remindertools
from jbrain.agent.loop import ToolContext, ToolOutput
from jbrain.agent.remindertools import (
    MAX_DEPTH,
    MAX_PENDING_PER_CHAT,
    MAX_SERIES_PER_CHAT,
    MAX_TURNS_PER_DAY,
    Reminder,
    _parse_at,
    _repeat_from,
    _until,
    _when_from,
    build_reminder_handlers,
    every_words,
    next_occurrence,
    owner_turn,
    reminder_depth,
    repeat_words,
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
        self,
        ctx,
        session_id,
        *,
        domain_code,
        message,
        fire_at,
        prompt="",
        depth=0,
        every_minutes=None,
        times=None,
    ) -> Reminder:
        rid = f"{len(self.rows):08d}-uuid"
        series = every_minutes is not None and times is not None
        row = Reminder(
            id=rid,
            session_id=session_id,
            message=message,
            fire_at=fire_at,
            prompt=prompt,
            depth=depth,
            series_id=rid if series else None,
            every_minutes=every_minutes,
            repeat_count=times,
            repeat_anchor=fire_at if series else None,
        )
        self.rows.append(row)
        return row

    async def turns_since(self, ctx, session_id, since) -> int:
        return self.turns_today

    async def open_series(self, ctx, session_id) -> int:
        return sum(1 for r in await self.pending(ctx, session_id) if r.repeats)

    async def cancel_series(self, ctx, session_id, series_id) -> bool:
        hit = False
        for i, r in enumerate(self.rows):
            if r.series_id == series_id and r.canceled_at is None and r.fired_at is None:
                self.rows[i] = replace(r, canceled_at=NOW)
                hit = True
        return hit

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
    for n in range(MAX_PENDING_PER_CHAT):
        await tool({"message": f"x{n}", "in_minutes": 5}, _ctx())
    assert "already has" in await tool({"message": "x", "in_minutes": 5}, _ctx())
    repo.visible = False
    assert "can't be reached" in await tool({"action": "list"}, _ctx())


@pytest.mark.asyncio
@pytest.mark.usefixtures("frozen")
async def test_the_same_reminder_twice_is_set_once() -> None:
    repo = FakeRepo()
    tool = build_reminder_handlers(repo)["reminder"]  # type: ignore[arg-type]
    await tool({"message": "Starship hourly update", "at": "12:00"}, _ctx())
    twin = await tool({"message": "  starship   HOURLY update", "at": "12:00"}, _ctx())
    assert "already set for 12:00" in twin and "id is 00000000" in twin
    assert len(repo.rows) == 1
    # Another time, or other words at the same time, are different reminders.
    await tool({"message": "Starship hourly update", "at": "13:00"}, _ctx())
    await tool({"message": "Take the pizza out", "at": "12:00"}, _ctx())
    assert len(repo.rows) == 3
    # The same words with other follow-up work are a different reminder.
    await tool({"message": "Starship hourly update", "at": "12:00", "prompt": "check X"}, _ctx())
    assert len(repo.rows) == 4
    # Once the first is canceled, the same one can be set again.
    await tool({"action": "cancel", "id": "00000000"}, _ctx())
    again = await tool({"message": "Starship hourly update", "at": "12:00"}, _ctx())
    assert isinstance(again, ToolOutput) and len(repo.rows) == 5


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


def test_a_repeat_needs_both_halves_within_bounds() -> None:
    assert _repeat_from({}) is None
    assert _repeat_from({"every_minutes": 60, "times": 8}) == (60, 8)
    assert _repeat_from({"every_minutes": 60.0, "times": "3"}) == (60, 3)
    assert "both" in str(_repeat_from({"every_minutes": 60}))
    assert "both" in str(_repeat_from({"times": 3}))
    assert "15 to 1440" in str(_repeat_from({"every_minutes": 5, "times": 3}))
    assert "15 to 1440" in str(_repeat_from({"every_minutes": 2000, "times": 3}))
    assert "2 to 24" in str(_repeat_from({"every_minutes": 60, "times": 1}))
    too_many = str(_repeat_from({"every_minutes": 60, "times": 25}))
    assert "2 to 24" in too_many and "don't promise" in too_many
    assert "whole numbers" in str(_repeat_from({"every_minutes": 7.5, "times": 3}))
    assert "whole numbers" in str(_repeat_from({"every_minutes": True, "times": 3}))
    assert "whole numbers" in str(_repeat_from({"every_minutes": "hourly", "times": 3}))


def test_every_reads_like_a_person() -> None:
    assert every_words(15) == "every 15 min"
    assert every_words(60) == "every 1 h"
    assert every_words(90) == "every 1 h 30 min"
    assert every_words(1440) == "every day"


def _series(index: int = 0, count: int = 4) -> Reminder:
    return Reminder(
        id="r",
        session_id="chat-1",
        message="m",
        fire_at=NOW + timedelta(hours=index),
        series_id="s",
        every_minutes=60,
        repeat_count=count,
        repeat_index=index,
        repeat_anchor=NOW,
    )


def test_the_next_occurrence_keeps_the_cadence_and_skips_what_passed() -> None:
    hour = timedelta(hours=1)
    # On time: the next slot.
    assert next_occurrence(_series(0), NOW) == (1, NOW + hour)
    # A turn that ran ten minutes late still goes on the hour.
    assert next_occurrence(_series(0), NOW + timedelta(minutes=10)) == (1, NOW + hour)
    # One that ran two and a half hours late skips the two slots it missed.
    assert next_occurrence(_series(0), NOW + timedelta(hours=2, minutes=30)) == (3, NOW + 3 * hour)
    # The last one has no next, nor does a run so late the series is over.
    assert next_occurrence(_series(3), NOW + 3 * hour) is None
    assert next_occurrence(_series(0), NOW + 5 * hour) is None
    # A one-off has none.
    assert next_occurrence(Reminder(id="r", session_id="c", message="m", fire_at=NOW), NOW) is None
    assert repeat_words(_series(2)) == "every 1 h, 3 of 4"
    assert repeat_words(Reminder(id="r", session_id="c", message="m", fire_at=NOW)) == ""


@pytest.fixture
def owners_turn() -> Iterator[None]:
    token = owner_turn.set(True)
    yield
    owner_turn.reset(token)


@pytest.mark.asyncio
@pytest.mark.usefixtures("frozen")
async def test_an_unattended_turn_cannot_start_a_series() -> None:
    """A scheduled task or plan step leaves the flag unset, so it reads as unattended."""
    repo = FakeRepo()
    tool = build_reminder_handlers(repo)["reminder"]  # type: ignore[arg-type]
    refused = await tool({"message": "x", "every_minutes": 60, "times": 3}, _ctx())
    assert "Only the owner's own turn" in refused
    assert repo.rows == []
    # A one-off still sets there.
    assert "set for" in await tool({"message": "x", "in_minutes": 5}, _ctx())


@pytest.mark.asyncio
@pytest.mark.usefixtures("frozen", "owners_turn")
async def test_set_list_and_cancel_a_repeating_reminder() -> None:
    repo = FakeRepo()
    tool = build_reminder_handlers(repo)["reminder"]  # type: ignore[arg-type]

    made = await tool(
        {"message": "Launch update", "at": "12:00", "every_minutes": 60, "times": 5}, _ctx()
    )
    assert isinstance(made, ToolOutput)
    assert "first at 12:00" in made and "every 1 h, 5 in all" in made and "last at 16:00" in made
    assert "don't set another" in made
    assert made.result_brief == "every 1 h ×5, from 12:00"
    row = repo.rows[0]
    assert (row.every_minutes, row.repeat_count, row.repeat_anchor) == (60, 5, row.fire_at)

    assert "(repeats every 1 h, 1 of 5)" in await tool({"action": "list"}, _ctx())
    stopped = await tool({"action": "cancel", "id": "0000"}, _ctx())
    assert "Stopped the repeating reminder (every 1 h)" in stopped


@pytest.mark.asyncio
@pytest.mark.usefixtures("frozen", "owners_turn")
async def test_a_series_is_canceled_by_its_first_id_after_that_one_ran() -> None:
    repo = FakeRepo()
    tool = build_reminder_handlers(repo)["reminder"]  # type: ignore[arg-type]
    await tool({"message": "Launch update", "every_minutes": 60, "times": 3}, _ctx())
    first = repo.rows[0]
    # The first has run and the second, a new row of the same series, is open.
    repo.rows[0] = replace(first, fired_at=NOW)
    repo.rows.append(replace(first, id="ffffffff-uuid", repeat_index=1))
    assert "00000000" in await tool({"action": "list"}, _ctx())
    stopped = await tool({"action": "cancel", "id": "00000000"}, _ctx())
    assert "Stopped the repeating reminder" in stopped
    assert repo.rows[1].canceled_at is not None


@pytest.mark.asyncio
@pytest.mark.usefixtures("frozen", "owners_turn")
async def test_a_repeat_with_no_start_begins_one_gap_from_now() -> None:
    repo = FakeRepo()
    tool = build_reminder_handlers(repo)["reminder"]  # type: ignore[arg-type]
    await tool({"message": "Stretch", "every_minutes": 30, "times": 3}, _ctx())
    assert repo.rows[0].fire_at == NOW + timedelta(minutes=30)


@pytest.mark.asyncio
@pytest.mark.usefixtures("frozen", "owners_turn")
async def test_a_repeat_is_held_to_its_limits() -> None:
    repo = FakeRepo()
    tool = build_reminder_handlers(repo)["reminder"]  # type: ignore[arg-type]
    # Bad numbers are refused before anything is stored.
    assert "15 to 1440" in await tool({"message": "x", "every_minutes": 1, "times": 3}, _ctx())
    # A daily one 24 times would end past 30 days when it starts 8 days out.
    far = {"message": "x", "in_minutes": 8 * 24 * 60, "every_minutes": 1440, "times": 24}
    too_far = await tool(far, _ctx())
    assert "past 30 days" in too_far and "don't promise" in too_far
    assert repo.rows == []
    # A reminder's own turn can't start one, however shallow.
    token = reminder_depth.set(0)
    try:
        refused = await tool({"message": "x", "every_minutes": 60, "times": 3}, _ctx())
        assert "Only the owner's own turn" in refused and "don't promise" in refused
    finally:
        reminder_depth.reset(token)
    for n in range(MAX_SERIES_PER_CHAT):
        await tool({"message": f"x{n}", "every_minutes": 60, "times": 3}, _ctx())
    assert "repeating reminders" in await tool(
        {"message": "x", "every_minutes": 60, "times": 3}, _ctx()
    )
    # A one-off still sets beside them.
    assert "set for" in await tool({"message": "x", "in_minutes": 5}, _ctx())


@pytest.mark.asyncio
@pytest.mark.usefixtures("frozen")
async def test_a_long_prompt_past_a_day_is_pointed_at_future_task() -> None:
    repo = FakeRepo()
    tool = build_reminder_handlers(repo)["reminder"]  # type: ignore[arg-type]
    day = 24 * 60
    work = {"message": "Renewal", "prompt": "x" * 201}
    refused = await tool({**work, "in_minutes": day + 1}, _ctx())
    assert "future_task" in refused and repo.rows == []
    two_lines = {"message": "Renewal", "prompt": "search it\nthen tell the owner"}
    assert "future_task" in await tool({**two_lines, "in_minutes": day + 1}, _ctx())
    # Within a day, or one line past it, it is still a reminder.
    assert "set for" in await tool({**work, "in_minutes": day}, _ctx())
    one_line = {"message": "Renewal", "prompt": "x" * 200, "in_minutes": day + 1}
    assert "set for" in await tool(one_line, _ctx())
