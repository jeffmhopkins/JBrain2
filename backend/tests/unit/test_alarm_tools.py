"""jerv's alarm tool (alarms/tools.py) and when an alarm next rings (alarms/repo.py)."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from jbrain.agent.loop import INSIDE_TOOLS, ToolContext
from jbrain.agent.remindertools import owner_turn, reminder_depth
from jbrain.alarms.repo import Alarm, TooMany, next_ring
from jbrain.alarms.tools import build_alarm_handlers, days_words, parse_days, parse_time
from jbrain.db.session import SessionContext

OWNER = SessionContext(principal_id="p", principal_kind="owner")
NOW = datetime(2026, 12, 22, 23, 0, tzinfo=UTC)  # 6 pm Tuesday in New York
AID = "3f2a9c1e-0000-4000-8000-000000000001"

BASE = Alarm(
    id=AID,
    kind="alarm",
    label="",
    minute=390,
    days=0,
    zone="America/New_York",
    duration_s=None,
    fire_at=None,
    ring_at=None,
    sound="beacon",
    snooze_min=10,
    enabled=True,
    session_id=None,
    last_event=None,
    last_event_at=None,
    version=1,
    deleted_at=None,
    updated_at=NOW,
)


@pytest.mark.parametrize(
    ("raw", "minute"),
    [
        ("6:30", 390),
        ("6:30am", 390),
        ("6:30 PM", 1110),
        ("18:45", 1125),
        ("7pm", 1140),
        ("12am", 0),
        ("12:15pm", 735),
        ("0:05", 5),
    ],
)
def test_times(raw: str, minute: int) -> None:
    assert parse_time(raw) == minute


@pytest.mark.parametrize("raw", ["", "25:00", "6:75", "13pm", "noonish", "0am"])
def test_bad_times(raw: str) -> None:
    assert parse_time(raw) is None


@pytest.mark.parametrize(
    ("raw", "mask"),
    [
        ("weekdays", 31),
        ("weekends", 96),
        ("every day", 127),
        ("", 0),
        ("mon,wed,fri", 0b10101),
        ("Saturday Sunday", 96),
        ("tue", 2),
    ],
)
def test_days(raw: str, mask: int) -> None:
    assert parse_days(raw) == mask
    assert parse_days("someday") is None


def test_day_words() -> None:
    assert [days_words(m) for m in (0, 31, 96, 127, 0b10101)] == [
        "once",
        "weekdays",
        "weekends",
        "every day",
        "Mon, Wed, Fri",
    ]


def test_next_ring_for_alarms_and_timers() -> None:
    # 6:30 am New York is 11:30 UTC; tonight is past, so tomorrow (Wednesday).
    daily = replace(BASE, days=127)
    assert next_ring(daily, NOW) == datetime(2026, 12, 23, 11, 30, tzinfo=UTC)
    # A one-off rings at the moment it was set for, then never again: not every morning after.
    once = replace(BASE, ring_at=datetime(2026, 12, 23, 11, 30, tzinfo=UTC))
    assert next_ring(once, NOW) == datetime(2026, 12, 23, 11, 30, tzinfo=UTC)
    assert next_ring(once, NOW + timedelta(days=1)) is None
    weekends = replace(BASE, days=96)
    assert next_ring(weekends, NOW) == datetime(2026, 12, 26, 11, 30, tzinfo=UTC)
    assert next_ring(replace(BASE, enabled=False), NOW) is None
    timer = replace(BASE, kind="timer", minute=None, duration_s=60, fire_at=NOW + timedelta(60))
    assert next_ring(timer, NOW) == NOW + timedelta(60)
    assert next_ring(replace(timer, fire_at=NOW - timedelta(seconds=1)), NOW) is None


@pytest.fixture(autouse=True)
def _owners_turn() -> Any:
    token = owner_turn.set(True)
    yield
    owner_turn.reset(token)


class _Repo:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.rows: list[Alarm] = [BASE]
        self.full = False

    async def create_alarm(self, ctx: SessionContext, **kw: Any) -> Alarm:
        if self.full:
            raise TooMany
        self.calls.append(("alarm", kw))
        return replace(BASE, minute=kw["minute"], days=kw["days"], label=kw["label"])

    async def create_timer(self, ctx: SessionContext, **kw: Any) -> Alarm:
        self.calls.append(("timer", kw))
        return replace(BASE, kind="timer", minute=None, duration_s=kw["seconds"])

    async def live(self, ctx: SessionContext) -> list[Alarm]:
        return self.rows

    async def get(self, ctx: SessionContext, alarm_id: str) -> Alarm | None:
        return next((a for a in self.rows if a.id.startswith(alarm_id)), None) if alarm_id else None

    async def update(self, ctx: SessionContext, alarm_id: str, **kw: Any) -> Alarm | None:
        self.calls.append(("update", kw))
        return replace(
            BASE, **{k: v for k, v in kw.items() if k in ("minute", "days", "label", "enabled")}
        )

    async def delete(self, ctx: SessionContext, alarm_id: str) -> bool:
        self.calls.append(("delete", {"id": alarm_id}))
        return True


def _ctx(
    scopes: tuple[str, ...] = ("general",), zone: str | None = "America/Chicago"
) -> ToolContext:
    return ToolContext(session=OWNER, scopes=scopes, timezone=zone, agent_session_id="chat-1")


async def _call(
    repo: _Repo, ctx: ToolContext | None = None, owner_zone: Any = None, **args: Any
) -> str:
    tool = build_alarm_handlers(repo, owner_zone)["alarm"]  # type: ignore[arg-type]
    return str(await tool(args, ctx or _ctx()))


async def test_set_an_alarm_in_the_owners_zone_from_this_chat() -> None:
    repo = _Repo()
    out = await _call(repo, action="set", at="6:30am", days="weekdays", label="Work")
    assert "6:30 am, weekdays" in out
    kind, kw = repo.calls[0]
    assert kind == "alarm"
    assert (kw["minute"], kw["days"], kw["zone"], kw["label"], kw["session_id"]) == (
        390,
        31,
        "America/Chicago",
        "Work",
        "chat-1",
    )


async def test_start_a_timer() -> None:
    repo = _Repo()
    out = await _call(repo, action="timer", minutes=12, label="Pizza")
    assert "12 min" in out
    assert repo.calls[0][1]["seconds"] == 720


@pytest.mark.parametrize(
    "args",
    [
        {"action": "set"},
        {"action": "set", "at": "6:30", "days": "someday"},
        {"action": "timer"},
        {"action": "timer", "minutes": 2000},
        {"action": "nap"},
        {"action": "delete", "id": "ffffffff"},
        {"action": "change", "id": "3f2a9c1e"},
    ],
)
async def test_refusals_say_what_is_needed(args: dict[str, Any]) -> None:
    repo = _Repo()
    await _call(repo, **args)
    assert [c for c in repo.calls if c[0] != "update"] == []


async def test_list_change_switch_delete() -> None:
    repo = _Repo()
    assert "3f2a9c1e: alarm at 6:30 am, once" in await _call(repo, action="list")
    assert "Changed it" in await _call(repo, action="change", id="3f2a9c1e", at="7:00")
    assert repo.calls[-1] == ("update", {"enabled": True, "minute": 420})
    await _call(repo, action="off", id="3f2a9c1e")
    assert repo.calls[-1] == ("update", {"enabled": False})
    await _call(repo, action="delete", id="3f2a9c1e")
    assert repo.calls[-1] == ("delete", {"id": AID})


async def test_a_timers_time_cannot_change() -> None:
    repo = _Repo()
    repo.rows = [replace(BASE, kind="timer", minute=None, duration_s=60, fire_at=NOW)]
    out = await _call(repo, action="change", id="3f2a9c1e", at="7:00")
    assert "can't change" in out


async def test_a_full_list_is_refused() -> None:
    repo = _Repo()
    repo.full = True
    assert "50" in await _call(repo, action="set", at="6:30")


@pytest.mark.parametrize(
    ("raw", "mask"),
    [
        ("mon-fri", 31),
        ("Mon – Fri", 31),
        ("monday to friday", 31),
        ("fri-mon", 0b1110001),
        ("weekday", 31),
        ("every weekday", 31),
        ("tuesday and thursday", 0b1010),
        ("mondays", 1),
        ("every monday", 1),
    ],
)
def test_day_ranges_and_words(raw: str, mask: int) -> None:
    assert parse_days(raw) == mask


@pytest.mark.parametrize("raw", ["month", "mon-someday", "mon,fry"])
def test_a_typo_is_not_a_day(raw: str) -> None:
    assert parse_days(raw) is None


async def test_the_confirmation_says_when_it_next_rings() -> None:
    out = await _call(_Repo(), action="set", at="6:30am", days="weekdays")
    assert "next rings" in out and "America/Chicago" in out


async def test_a_turn_without_a_zone_uses_the_owners_setting() -> None:
    repo = _Repo()

    async def owner_zone(ctx: SessionContext) -> str:
        return "Europe/Paris"

    await _call(repo, _ctx(zone=None), owner_zone, action="set", at="6:30")
    assert repo.calls[0][1]["zone"] == "Europe/Paris"


async def test_a_bad_zone_falls_back_to_new_york() -> None:
    repo = _Repo()

    async def owner_zone(ctx: SessionContext) -> str:
        return "Mars/Olympus"

    await _call(repo, _ctx(zone="Nope/Nowhere"), owner_zone, action="set", at="6:30")
    assert repo.calls[0][1]["zone"] == "America/New_York"


async def test_a_firewalled_chat_leaves_the_label_off() -> None:
    repo = _Repo()
    out = await _call(repo, _ctx(scopes=("health",)), action="set", at="6:30", label="Blood test")
    assert repo.calls[0][1]["label"] == ""
    assert "label was left off" in out


async def test_renaming_leaves_the_switch_alone() -> None:
    repo = _Repo()
    await _call(repo, action="change", id="3f2a9c1e", label="Gym")
    assert repo.calls[-1] == ("update", {"label": "Gym"})


@pytest.mark.parametrize("minutes", ["nan", "inf", True])
async def test_a_timer_needs_a_real_length(minutes: Any) -> None:
    repo = _Repo()
    await _call(repo, action="timer", minutes=minutes)
    assert repo.calls == []


async def test_not_the_owners_turn_may_only_set_a_one_off_or_a_timer() -> None:
    repo = _Repo()
    token = owner_turn.set(False)
    try:
        assert "Only the owner" in await _call(repo, action="set", at="6:30", days="weekdays")
        await _call(repo, action="set", at="6:30")
        await _call(repo, action="timer", minutes=5)
        assert [c[0] for c in repo.calls] == ["alarm", "timer"]
        # BASE was set by no chat: this turn can't touch it.
        for action in ("change", "off", "delete"):
            out = await _call(repo, action=action, id="3f2a9c1e", at="7:00")
            assert "Only the owner" in out
        repo.rows = [replace(BASE, session_id="chat-1")]
        await _call(repo, action="off", id="3f2a9c1e")
        assert repo.calls[-1] == ("update", {"enabled": False})
        assert "Only the owner" in await _call(
            repo, action="change", id="3f2a9c1e", days="weekdays"
        )
    finally:
        owner_turn.reset(token)


async def test_a_reminders_turn_is_not_the_owners() -> None:
    repo = _Repo()
    token = reminder_depth.set(1)
    try:
        assert "Only the owner" in await _call(repo, action="set", at="6:30", days="daily")
    finally:
        reminder_depth.reset(token)


async def test_an_owner_turn_that_read_outside_text_is_not_trusted() -> None:
    repo = _Repo()
    ctx = _ctx()
    ctx.outside_reads.append("web_fetch")
    out = await _call(repo, ctx, action="set", at="6:30", days="weekdays")
    assert "Only the owner" in out
    assert "Only the owner" in await _call(repo, ctx, action="off", id="3f2a9c1e")
    assert repo.calls == []


async def test_untrusted_never_touches_a_repeating_alarm_even_from_its_own_chat() -> None:
    repo = _Repo()
    repo.rows = [replace(BASE, days=31, session_id="chat-1")]
    token = reminder_depth.set(1)
    try:
        tries: list[dict[str, Any]] = [
            {"action": "off"},
            {"action": "delete"},
            {"action": "change", "at": "7:00"},
        ]
        for args in tries:
            assert "Only the owner" in await _call(repo, None, None, id="3f2a9c1e", **args)
    finally:
        reminder_depth.reset(token)
    assert repo.calls == []


async def test_untrusted_sets_only_a_few() -> None:
    repo = _Repo()
    later = datetime(2100, 1, 1, tzinfo=UTC)
    waiting = [replace(BASE, id=f"{i}" * 8, session_id="chat-1", ring_at=later) for i in range(3)]
    # One that already rang waits no more and doesn't count.
    repo.rows = [*waiting, replace(BASE, id="9" * 8, session_id="chat-1")]
    token = reminder_depth.set(1)
    try:
        assert "only the owner can set more" in await _call(repo, action="timer", minutes=5)
        assert "only the owner can set more" in await _call(repo, action="set", at="6:30")
        # Nor can it switch the rung one back on to get past the limit.
        assert "only the owner can set more" in await _call(
            repo, None, None, action="on", id="99999999"
        )
    finally:
        reminder_depth.reset(token)
    assert repo.calls == []
    # The owner's own turn has no such limit.
    await _call(repo, action="timer", minutes=5)
    assert [c[0] for c in repo.calls] == ["timer"]


async def test_a_huge_timer_is_refused_not_a_crash() -> None:
    repo = _Repo()
    assert "24 hours" in await _call(repo, action="timer", minutes=1e308)
    assert repo.calls == []


def test_the_alarm_tool_does_not_mark_its_own_turn_as_outside() -> None:
    # The loop marks a turn as having read outside text before a tool outside this set runs;
    # were `alarm` outside it, the owner's own first call would already be untrusted.
    assert "alarm" in INSIDE_TOOLS
