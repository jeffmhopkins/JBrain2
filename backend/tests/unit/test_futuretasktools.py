"""jerv's `future_task` tool: who schedules and who only asks, every booking limit's words, and
list and cancel. The repo's SQL is covered against real Postgres in
tests/integration/test_future_tasks_pg.py; here a fake applies the same limit checks."""

from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from jbrain.agent import futuretasktools
from jbrain.agent.futuretasktools import (
    MAX_OPEN_BOX,
    MAX_OPEN_PER_CHAT,
    Booked,
    BookingRefused,
    Counts,
    _series_from,
    build_future_task_handlers,
    check_caps,
    check_when,
    future_task_run,
    may_schedule,
    owner_wide,
)
from jbrain.agent.loop import ToolContext, ToolOutput
from jbrain.agent.remindertools import Reminder, owner_turn, reminder_depth
from jbrain.db.session import SessionContext

# 16:00 UTC is 11:00 in New York (EST).
NOW = datetime(2026, 12, 19, 16, 0, tzinfo=UTC)
LATER = "2026-12-24T09:00"


class FakeRepo:
    def __init__(self, policy: str = "yes") -> None:
        self.rows: list[Reminder] = []
        self.policy = policy
        self.visible = True
        self.box_others = 0
        self.booked: list[dict] = []

    async def chat(self, ctx: SessionContext, session_id: str):
        return (ctx, "general", self.policy) if self.visible else None

    def _open(self) -> list[Reminder]:
        return [r for r in self.rows if r.canceled_at is None and r.fired_at is None]

    async def book(self, ctx, session_id, *, now, propose, **kw) -> Booked:
        check_when(
            kw["fire_at"],
            now,
            every_minutes=kw.get("every_minutes"),
            times=kw.get("times"),
            propose=propose,
        )
        mine = self._open()
        asks = sum(1 for r in mine if r.awaiting_approval)
        check_caps(
            Counts(chat=len(mine), box=len(mine) + self.box_others, chat_asks=asks),
            propose=propose,
        )
        self.booked.append({"propose": propose, **kw})
        rid = f"{len(self.rows):08d}-uuid"
        series = bool(kw.get("every_minutes"))
        row = Reminder(
            id=rid,
            session_id=session_id,
            message=kw["title"],
            fire_at=kw["fire_at"],
            prompt=kw["note"],
            kind="task",
            title=kw["title"],
            set_by=kw["set_by"],
            proposed_at=now if propose else None,
            late_until=kw["late_until"],
            series_id=rid if series else None,
            every_minutes=kw.get("every_minutes"),
            repeat_count=kw.get("times"),
            repeat_anchor=kw["fire_at"] if series else None,
        )
        self.rows.append(row)
        return Booked(row, len(mine) + self.box_others + 1, len(mine) + 1)

    async def pending(self, ctx, session_id) -> list[Reminder]:
        return self._open()

    async def cancel(self, ctx, session_id, task_id) -> bool:
        for i, r in enumerate(self.rows):
            if r.id == task_id and r.canceled_at is None:
                self.rows[i] = replace(r, canceled_at=NOW)
                return True
        return False


def _ctx(session_id: str | None = "chat-1") -> ToolContext:
    session = SessionContext(principal_id="p", principal_kind="owner")
    return ToolContext(
        session=session, scopes=(), timezone="America/New_York", agent_session_id=session_id
    )


@pytest.fixture
def frozen(monkeypatch: pytest.MonkeyPatch) -> None:
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):  # type: ignore[override]
            return NOW if tz is None else NOW.astimezone(tz)

    monkeypatch.setattr(futuretasktools, "datetime", Clock)


@pytest.fixture
def owners_turn() -> Iterator[None]:
    token = owner_turn.set(True)
    yield
    owner_turn.reset(token)


def _tool(repo: FakeRepo):
    return build_future_task_handlers(repo)["future_task"]  # type: ignore[arg-type]


def _set(**kw) -> dict:
    return {"title": "Check the renewal", "note": "web_search application 4471", "at": LATER, **kw}


@pytest.mark.asyncio
@pytest.mark.usefixtures("frozen", "owners_turn")
async def test_the_owners_turn_books_at_once() -> None:
    repo = FakeRepo()
    tool = _tool(repo)
    made = await tool(_set(), _ctx())
    assert isinstance(made, ToolOutput)
    assert "booked" in made and "Thu 24 Dec, 09:00" in made
    # The box-wide count crosses the firewall only as a refusal at the cap, never in a receipt.
    assert "of 50" not in made
    [row] = repo.rows
    assert row.proposed_at is None and row.set_by == "owner_turn"
    # The ping words are the title; the default late window is six hours.
    assert row.message == "Check the renewal"
    assert row.late_until == row.fire_at + timedelta(hours=6)

    listed = await tool({"action": "list"}, _ctx())
    assert "00000000" in listed and "1 of 3" in listed and "Check the renewal" in listed
    canceled = await tool({"action": "cancel", "id": "0000"}, _ctx())
    assert "Canceled the future task" in canceled
    assert "No future tasks" in await tool({"action": "list"}, _ctx())


@pytest.mark.asyncio
@pytest.mark.usefixtures("frozen")
async def test_any_other_turn_only_proposes() -> None:
    """A reminder's turn, a plan step, a Task run or a relay leaves `owner_turn` unset."""
    repo = FakeRepo()
    made = await _tool(repo)(_set(), _ctx())
    assert "Proposed future task" in made and "only the owner's own turn" in made
    assert repo.rows[0].awaiting_approval and repo.rows[0].set_by == "turn"
    listed = await _tool(repo)({"action": "list"}, _ctx())
    assert "waiting for the owner's OK" in listed


@pytest.mark.asyncio
@pytest.mark.usefixtures("frozen", "owners_turn")
async def test_ask_first_proposes_even_in_the_owners_turn() -> None:
    repo = FakeRepo(policy="ask")
    made = await _tool(repo)(_set(), _ctx())
    assert "this chat asks first" in made
    assert repo.rows[0].awaiting_approval


@pytest.mark.asyncio
@pytest.mark.usefixtures("frozen", "owners_turn")
async def test_never_refuses() -> None:
    repo = FakeRepo(policy="never")
    refused = await _tool(repo)(_set(), _ctx())
    assert "turned future tasks off" in refused and "reminder" in refused
    assert repo.rows == []


@pytest.mark.asyncio
@pytest.mark.usefixtures("frozen", "owners_turn")
async def test_an_owner_turn_that_read_outside_text_only_proposes() -> None:
    """A hostile page read in the owner's own turn can't book an unwatched turn outright."""
    repo = FakeRepo()
    tainted = _ctx()
    tainted.outside_reads.append("web_fetch")
    made = await _tool(repo)(_set(), tainted)
    assert "Proposed" in made and "this turn's web_fetch call" in made
    assert repo.rows[0].awaiting_approval and repo.rows[0].set_by == "owner_turn"
    # The same turn before it read anything books at once.
    clean = await _tool(FakeRepo())(_set(), _ctx())
    assert "booked" in clean


@pytest.mark.asyncio
@pytest.mark.usefixtures("frozen", "owners_turn")
@pytest.mark.parametrize(
    ("reads", "words"),
    [
        (["history"], "outside text read earlier in this chat"),
        (["attachments"], "an attached file"),
        (["history", "attachments"], "earlier in this chat and an attached file"),
        (["widget_ask"], "a widget's Ask Dave message, written when the widget was saved"),
    ],
)
async def test_the_ask_names_where_the_outside_text_came_from(reads: list[str], words: str) -> None:
    """A seed from history or a file isn't this turn's read, and the ask says which it was."""
    tainted = _ctx()
    tainted.outside_reads.extend(reads)
    made = await _tool(FakeRepo())(_set(), tainted)
    assert words in made and "this turn" not in made


def test_who_may_schedule() -> None:
    assert not may_schedule("yes")
    token = owner_turn.set(True)
    try:
        assert may_schedule("yes")
        assert not may_schedule("yes", read_outside=True)
        assert not may_schedule("ask")
        assert not may_schedule("never")
        depth = reminder_depth.set(0)
        assert not may_schedule("yes")
        reminder_depth.reset(depth)
        run = future_task_run.set(True)
        assert not may_schedule("yes")
        future_task_run.reset(run)
    finally:
        owner_turn.reset(token)


@pytest.mark.asyncio
@pytest.mark.usefixtures("frozen", "owners_turn")
async def test_the_lead_and_horizon_edges() -> None:
    repo = FakeRepo()
    tool = _tool(repo)
    at = (NOW + timedelta(minutes=14)).isoformat()
    assert "at least 15 minutes" in await tool(_set(at=at), _ctx())
    assert "booked" in await tool(_set(at=(NOW + timedelta(minutes=15)).isoformat()), _ctx())
    year = NOW + timedelta(days=365)
    assert "booked" in await tool(_set(at=year.isoformat()), _ctx())
    over = (year + timedelta(minutes=1)).isoformat()
    assert "at most a year" in await tool(_set(at=over), _ctx())


@pytest.mark.asyncio
@pytest.mark.usefixtures("frozen")
async def test_an_ask_needs_an_hour_of_lead() -> None:
    repo = FakeRepo()
    soon = (NOW + timedelta(minutes=59)).isoformat()
    refused = await _tool(repo)(_set(at=soon), _ctx())
    assert "at least an hour" in refused and "plain reminder" in refused
    assert "Proposed" in await _tool(repo)(_set(at=(NOW + timedelta(hours=1)).isoformat()), _ctx())


@pytest.mark.asyncio
@pytest.mark.usefixtures("frozen", "owners_turn")
async def test_the_fourth_in_a_chat_and_the_fifty_first_on_the_box_are_refused() -> None:
    repo = FakeRepo()
    tool = _tool(repo)
    for _ in range(MAX_OPEN_PER_CHAT):
        assert "booked" in await tool(_set(), _ctx())
    fourth = await tool(_set(), _ctx())
    assert "already has 3 future tasks" in fourth and "Cancel one first" in fourth

    repo = FakeRepo()
    repo.box_others = MAX_OPEN_BOX - 1
    last = await _tool(repo)(_set(), _ctx())
    assert "booked" in last and "of 50" not in last
    full = await _tool(repo)(_set(), _ctx())
    assert "already has 50 future tasks" in full and "Tasks page" in full


@pytest.mark.asyncio
@pytest.mark.usefixtures("frozen")
async def test_one_open_ask_per_chat() -> None:
    repo = FakeRepo()
    assert "Proposed" in await _tool(repo)(_set(), _ctx())
    second = await _tool(repo)(_set(), _ctx())
    assert "waiting for the owner's OK" in second


@pytest.mark.asyncio
@pytest.mark.usefixtures("frozen", "owners_turn")
async def test_a_repeat_books_as_one_with_its_late_window_inside_its_gap() -> None:
    repo = FakeRepo()
    made = await _tool(repo)(_set(every_minutes=60, times=3, late_hours=6), _ctx())
    assert "every 1 h, 3 runs in all (the last at Thu 24 Dec, 11:00)" in made
    [row] = repo.rows
    assert row.late_until == row.fire_at + timedelta(hours=1)
    listed = await _tool(repo)({"action": "list"}, _ctx())
    assert "every 1 h, run 1 of 3" in listed
    canceled = await _tool(repo)({"action": "cancel", "id": row.id[:8]}, _ctx())
    assert "the rest of its series" in canceled


@pytest.mark.asyncio
@pytest.mark.usefixtures("frozen", "owners_turn")
async def test_a_repeat_must_end_inside_the_year() -> None:
    repo = FakeRepo()
    start = (NOW + timedelta(days=1)).isoformat()
    week = 7 * 24 * 60
    # Ten weekly runs end well inside the year; six 90-day ones end past it, five don't.
    assert "booked" in await _tool(repo)(_set(at=start, every_minutes=week, times=10), _ctx())
    ninety = 90 * 24 * 60
    refused = await _tool(repo)(_set(at=start, every_minutes=ninety, times=6), _ctx())
    assert "last run would be more than a year" in refused
    assert "booked" in await _tool(repo)(_set(at=start, every_minutes=ninety, times=5), _ctx())


@pytest.mark.parametrize(
    ("arguments", "needle"),
    [
        ({"every_minutes": 60}, "needs both"),
        ({"every_minutes": "x", "times": 2}, "whole numbers"),
        ({"every_minutes": True, "times": 2}, "whole numbers"),
        ({"every_minutes": 59, "times": 2}, "an hour to 90"),
        ({"every_minutes": 90 * 24 * 60 + 1, "times": 2}, "an hour to 90"),
        ({"every_minutes": 60, "times": 1}, "2 to 10"),
        ({"every_minutes": 60, "times": 11}, "2 to 10"),
    ],
)
def test_a_repeat_is_held_to_its_bounds(arguments: dict, needle: str) -> None:
    got = _series_from(arguments)
    assert isinstance(got, str) and needle in got


def test_a_repeat_at_its_bounds_is_fine() -> None:
    assert _series_from({}) is None
    assert _series_from({"every_minutes": 60, "times": 2}) == (60, 2)
    assert _series_from({"every_minutes": 90 * 24 * 60, "times": 10.0}) == (129600, 10)


@pytest.mark.asyncio
@pytest.mark.usefixtures("frozen", "owners_turn")
@pytest.mark.parametrize(
    ("arguments", "needle"),
    [
        ({"title": ""}, "needs a short title"),
        ({"title": "x" * 81}, "under 80"),
        ({"note": " "}, "needs the note"),
        ({"note": "x" * 2001}, "under 2000"),
        ({"at": ""}, "set needs at"),
        ({"at": "whenever"}, "Couldn't read"),
        ({"late_hours": 0}, "1 to 24"),
        ({"late_hours": 25}, "1 to 24"),
        ({"late_hours": "soon"}, "1 to 24"),
        ({"every_minutes": 30, "times": 3}, "an hour to 90"),
    ],
)
async def test_set_refuses_what_it_cannot_book(arguments: dict, needle: str) -> None:
    repo = FakeRepo()
    got = await _tool(repo)(_set(**arguments), _ctx())
    assert needle in got
    assert repo.rows == []


@pytest.mark.asyncio
@pytest.mark.usefixtures("frozen")
async def test_list_cancel_and_the_odd_cases() -> None:
    repo = FakeRepo()
    tool = _tool(repo)
    assert "has none" in await tool(_set(), _ctx(None))
    repo.visible = False
    assert "can't be reached" in await tool(_set(), _ctx())
    repo.visible = True
    assert "must be set, list or cancel" in await tool({"action": "edit"}, _ctx())
    assert "needs the future task's id" in await tool({"action": "cancel"}, _ctx())
    assert "No open future task" in await tool({"action": "cancel", "id": "abc"}, _ctx())
    repo.rows = [
        Reminder(id="aa000000-1", session_id="chat-1", message="m", fire_at=NOW, title="a"),
        Reminder(id="aa000000-2", session_id="chat-1", message="m", fire_at=NOW, title="b"),
    ]
    assert "more than one" in await tool({"action": "cancel", "id": "aa"}, _ctx())

    async def lost(*_a) -> bool:
        return False

    repo.cancel = lost  # type: ignore[method-assign]
    assert "already ran" in await tool({"action": "cancel", "id": "aa000000-1"}, _ctx())


def test_the_box_count_reads_the_owners_whole_box_and_nothing_else_can() -> None:
    narrowed = SessionContext(
        principal_id="p", principal_kind="owner", domain_scopes=("general",), owner_scoped=True
    )
    wide = owner_wide(narrowed)
    assert (wide.principal_id, wide.principal_kind, wide.owner_scoped) == ("p", "owner", False)
    assert wide.domain_scopes == ()
    with pytest.raises(BookingRefused):
        owner_wide(SessionContext(principal_id="p", principal_kind="member"))
    with pytest.raises(BookingRefused):
        owner_wide(SessionContext(principal_kind="owner"))


def _view(out: object) -> dict:
    assert isinstance(out, ToolOutput) and out.view is not None
    assert out.view.view == "future_task"
    return out.view.data


@pytest.mark.asyncio
@pytest.mark.usefixtures("frozen", "owners_turn")
async def test_the_receipt_card_carries_the_booking_and_never_the_box_count() -> None:
    repo = FakeRepo()
    repo.box_others = 30
    data = _view(await _tool(repo)(_set(), _ctx()))
    [row] = repo.rows
    assert data["state"] == "scheduled"
    assert data["session_id"] == "chat-1" and data["task_id"] == row.id
    assert data["title"] == "Check the renewal"
    assert data["fire_at"] == row.fire_at.isoformat()
    assert (data["chat_open"], data["chat_max"]) == (1, MAX_OPEN_PER_CHAT)
    # A domain chat's card must not learn what the other domains booked.
    assert 31 not in data.values() and "box_open" not in data
    assert "every_minutes" not in data and "note" not in data


@pytest.mark.asyncio
@pytest.mark.usefixtures("frozen", "owners_turn")
async def test_a_repeats_receipt_names_its_cadence_runs_and_last_run() -> None:
    repo = FakeRepo()
    data = _view(await _tool(repo)(_set(every_minutes=7 * 24 * 60, times=3), _ctx()))
    [row] = repo.rows
    assert data["task_id"] == row.series_id
    assert (data["every_minutes"], data["times"]) == (7 * 24 * 60, 3)
    assert data["last_at"] == (row.fire_at + timedelta(days=14)).isoformat()


@pytest.mark.asyncio
@pytest.mark.usefixtures("frozen")
async def test_the_ask_card_carries_the_whole_note_and_why_it_asks() -> None:
    data = _view(await _tool(FakeRepo())(_set(), _ctx()))
    assert data["state"] == "asking" and data["reason"] == "not_owner"
    assert data["note"] == "web_search application 4471"
    token = owner_turn.set(True)
    try:
        asked = _view(await _tool(FakeRepo(policy="ask"))(_set(), _ctx()))
        assert asked["reason"] == "ask_first"
        ctx = _ctx()
        ctx.outside_reads.append("web_fetch")
        read = _view(await _tool(FakeRepo())(_set(), ctx))
        assert read["reason"] == "outside"
    finally:
        owner_turn.reset(token)


@pytest.mark.asyncio
@pytest.mark.usefixtures("frozen", "owners_turn")
@pytest.mark.parametrize(
    ("arguments", "limit"),
    [
        ({"at": (NOW + timedelta(minutes=5)).isoformat()}, "soon"),
        ({"at": (NOW + timedelta(days=400)).isoformat()}, "far"),
    ],
)
async def test_a_refusal_card_names_the_limit(arguments: dict, limit: str) -> None:
    data = _view(await _tool(FakeRepo())(_set(**arguments), _ctx()))
    assert data["state"] == "refused" and data["limit"] == limit
    assert data["title"] == "Check the renewal" and "task_id" not in data


@pytest.mark.asyncio
@pytest.mark.usefixtures("frozen", "owners_turn")
async def test_the_fourth_in_a_chat_is_a_refusal_card_at_the_chat_cap() -> None:
    repo = FakeRepo()
    for _ in range(MAX_OPEN_PER_CHAT):
        await _tool(repo)(_set(), _ctx())
    data = _view(await _tool(repo)(_set(), _ctx()))
    assert data["limit"] == "chat"
    repo = FakeRepo()
    repo.box_others = MAX_OPEN_BOX
    assert _view(await _tool(repo)(_set(), _ctx()))["limit"] == "box"


def test_owner_words_speak_to_the_owner() -> None:
    assert futuretasktools.owner_words(BookingRefused("x", "chat")).startswith("This chat")
    assert "Expired" in futuretasktools.owner_words(futuretasktools.ProposalExpired("x"))
    assert futuretasktools.owner_words(BookingRefused("as it was")) == "as it was"


@pytest.mark.asyncio
@pytest.mark.usefixtures("frozen", "owners_turn")
async def test_one_turn_that_hits_one_limit_again_shows_one_card_not_several() -> None:
    # On the box one turn tried four bookings against one full chat and stacked four cards.
    repo = FakeRepo()
    for _ in range(MAX_OPEN_PER_CHAT):
        await _tool(repo)(_set(), _ctx())
    ctx = _ctx()
    first = await _tool(repo)(_set(), ctx)
    again = await _tool(repo)(_set(), ctx)
    assert isinstance(first, ToolOutput) and _view(first)["limit"] == "chat"
    assert isinstance(again, ToolOutput) and again.view is None
    assert again.result_brief == "not booked" and "already has this turn's card" in again
    # A new turn starts over: its first refusal shows its card.
    assert _view(await _tool(repo)(_set(), _ctx()))["limit"] == "chat"


@pytest.mark.parametrize(
    ("text", "repeats", "refused"),
    [
        ("Run widget run snow-watch and report", True, True),
        ("Refresh the snow widget, then book the next block", False, True),
        ("widget run boone-snow, then future_task set the next one", False, True),
        # One run that reports back stays a future task's job.
        ("Run the snow widget once and tell Jeff what it says", False, False),
        ("Check the renewal price", True, False),
        ("Update the budget widget figures in my notes", True, False),
        ("Update me on widget sales", True, False),
        ("Rerun the snow widget and then book a follow-up", False, True),
    ],
)
def test_a_widget_rerun_on_a_cadence_is_spotted(text: str, repeats: bool, refused: bool) -> None:
    assert futuretasktools.widget_refresh(text, repeats=repeats) is refused


@pytest.mark.asyncio
@pytest.mark.usefixtures("frozen", "owners_turn")
async def test_a_repeat_that_reruns_a_widget_is_sent_to_the_widget_schedule() -> None:
    repo = FakeRepo()
    out = await _tool(repo)(
        _set(note="widget run snow-watch and say what changed", every_minutes=360, times=6),
        _ctx(),
    )
    assert isinstance(out, ToolOutput) and out.result_brief == "not booked" and out.view is None
    assert "widget schedule" in out
