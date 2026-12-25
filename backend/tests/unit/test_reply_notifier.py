"""Replies from chats the owner has written in (notify/replies.py): which ended turns ping the
phone, what the ping says, and that one turn never pings twice."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from jbrain.agent.item_edits import EDIT_PLACED
from jbrain.agent.run_bus import RunEvent
from jbrain.db.session import SessionContext
from jbrain.notify import Notification, NotifyBus, replies
from jbrain.notify.replies import ReplyNotifier, TurnEnd, reply_notification

SID = "8f1c6f2e-6f7a-4d1b-9a5e-2c3b4d5e6f70"
NOW = datetime(2026, 12, 22, 22, 30, tzinfo=UTC)
END = TurnEnd(
    title="Vet appointment",
    origin="pwa",
    scopes=("general",),
    owner_wrote=True,
    answer="Booked for Tuesday at 3.",
    answer_seq=4,
    answered_at=NOW - timedelta(seconds=3),
    continuation=None,
    stop_reason="done",
)


def test_a_finished_turn_in_a_chat_you_wrote_in_pings_with_the_answer() -> None:
    note = reply_notification(SID, END, now=NOW)
    assert note is not None
    assert (note.kind, note.channel, note.title, note.body) == (
        "reply",
        "replies",
        "Vet appointment",
        "Booked for Tuesday at 3.",
    )
    assert (note.open, note.collapse, note.private) == (f"chat:{SID}", f"reply:{SID}", False)


@pytest.mark.parametrize(
    "change",
    [
        {"owner_wrote": False},
        {"origin": "panel"},
        {"origin": "task"},
        {"origin": "tool_review"},
        {"origin": "debug"},
        {"answer": EDIT_PLACED},
        {"continuation": {"reminder": "call the vet", "fire_at": "x"}},
        {"answered_at": NOW - timedelta(minutes=5)},
        {"answered_at": None},
        {"answer": "", "stop_reason": "done"},
    ],
    ids=[
        "never-wrote",
        "desk-panel",
        "task-chat",
        "tool-review",
        "debug",
        "edit-placed",
        "reminder-turn",
        "stale",
        "no-answer",
        "empty",
    ],
)
def test_quiet_turns(change: dict) -> None:
    assert reply_notification(SID, replace(END, **change), now=NOW) is None


def test_a_plan_step_still_pings() -> None:
    assert reply_notification(SID, replace(END, continuation={"step": 2, "of": 5}), now=NOW)


def test_a_watch_talks_reply_stays_on_the_phone() -> None:
    # Bridged to the watch, it would ping the wrist that just heard the answer spoken.
    note = reply_notification(SID, replace(END, origin="watch"), now=NOW)
    assert note is not None and note.local
    phone = reply_notification(SID, END, now=NOW)
    assert phone is not None and not phone.local


def test_a_firewalled_chat_is_private_on_the_lock_screen() -> None:
    note = reply_notification(SID, replace(END, scopes=("general", "health")), now=NOW)
    assert note is not None and note.private


def test_a_failed_turn_with_no_answer_says_why() -> None:
    note = reply_notification(SID, replace(END, answer="", stop_reason="turn_timeout"), now=NOW)
    assert note is not None and note.body == "jerv stopped: turn_timeout"


@pytest.mark.parametrize("reason", ["budget", "context_overflow", "stranded", "max_steps"])
def test_other_real_failures_say_so(reason: str) -> None:
    note = reply_notification(SID, replace(END, answer="", stop_reason=reason), now=NOW)
    assert note is not None and note.body == f"jerv stopped: {reason}"


@pytest.mark.parametrize(
    "reason",
    ["stopped", "deferred", "done", None, "resumed"],
)
def test_an_empty_turn_that_did_not_fail_stays_quiet(reason: str | None) -> None:
    assert reply_notification(SID, replace(END, answer="", stop_reason=reason), now=NOW) is None


def test_the_left_out_origins_are_the_real_ones() -> None:
    from jbrain.agent.session import TASK_ORIGIN
    from jbrain.api.debug import DEBUG_ORIGIN
    from jbrain.toolreview.repo import REPORT_ORIGIN

    assert {TASK_ORIGIN, REPORT_ORIGIN, DEBUG_ORIGIN, "panel"} <= replies._NOT_OWNER_ORIGINS  # noqa: SLF001


def test_a_long_answer_is_cut_at_a_word() -> None:
    note = reply_notification(SID, replace(END, answer="word " * 200), now=NOW)
    assert note is not None
    assert len(note.body) <= 281 and note.body.endswith("…")


def test_the_answer_shows_as_plain_words_not_markdown() -> None:
    answer = (
        "You're **near the park** now.\n\n- see [the map](https://example.com/m)\n"
        "- `two` minutes out\n\n```\nraw\n```"
    )
    note = reply_notification(SID, replace(END, answer=answer), now=NOW)
    assert note is not None
    assert note.body == "You're near the park now. see the map. two minutes out."


def test_an_answer_that_is_only_a_link_still_pings() -> None:
    note = reply_notification(SID, replace(END, answer="https://example.com/x"), now=NOW)
    assert note is not None and note.body == "https://example.com/x"


def test_an_unnamed_chat_is_titled_jerv() -> None:
    note = reply_notification(SID, replace(END, title=""), now=NOW)
    assert note is not None and note.title == "jerv"


async def test_one_turn_never_pings_twice(monkeypatch: pytest.MonkeyPatch) -> None:
    async def read(maker, ctx, session_id):  # type: ignore[no-untyped-def]
        return replace(END, answered_at=datetime.now(UTC))

    monkeypatch.setattr(replies, "read_turn_end", read)
    bus = NotifyBus()
    q = bus.subscribe()
    notifier = ReplyNotifier(None, None, bus, None)  # type: ignore[arg-type]
    ctx = SessionContext(principal_id="p", principal_kind="owner")
    event = RunEvent("p", SID, "run-1", "ended")
    await notifier.consider(ctx, event)
    await notifier.consider(ctx, event)
    sent: list[Notification] = []
    while not q.empty():
        sent.append(q.get_nowait())
    assert [n.body for n in sent] == ["Booked for Tuesday at 3."]


async def test_a_failed_read_loses_one_ping_not_the_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    async def boom(maker, ctx, session_id):  # type: ignore[no-untyped-def]
        raise RuntimeError("db down")

    monkeypatch.setattr(replies, "read_turn_end", boom)
    bus = NotifyBus()
    q = bus.subscribe()
    notifier = ReplyNotifier(None, None, bus, None)  # type: ignore[arg-type]
    await notifier.consider(
        SessionContext(principal_id="p", principal_kind="owner"), RunEvent("p", SID, "r", "ended")
    )
    assert q.empty()


@pytest.mark.parametrize("reason", ["awaiting_owner", "awaiting_approval"])
def test_a_turn_waiting_on_you_goes_to_needs_you(reason: str) -> None:
    note = reply_notification(SID, replace(END, stop_reason=reason), now=NOW)
    assert note is not None and (note.kind, note.channel) == ("needs_you", "needs_you")
    blank = reply_notification(SID, replace(END, answer="", stop_reason=reason), now=NOW)
    assert blank is not None and blank.body == "jerv is waiting for you"


async def _sent_with(monkeypatch: pytest.MonkeyPatch, end: TurnEnd, enabled) -> list[Notification]:  # type: ignore[no-untyped-def]
    async def read(maker, ctx, session_id):  # type: ignore[no-untyped-def]
        return replace(end, answered_at=datetime.now(UTC))

    monkeypatch.setattr(replies, "read_turn_end", read)
    bus = NotifyBus()
    q = bus.subscribe()
    notifier = ReplyNotifier(None, None, bus, None, enabled=enabled)  # type: ignore[arg-type]
    ctx = SessionContext(principal_id="p", principal_kind="owner")
    await notifier.consider(ctx, RunEvent("p", SID, "run-1", "ended"))
    sent: list[Notification] = []
    while not q.empty():
        sent.append(q.get_nowait())
    return sent


async def test_the_owners_switch_stops_answers_but_not_questions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def off(ctx: SessionContext) -> bool:
        return False

    assert await _sent_with(monkeypatch, END, off) == []
    asked = await _sent_with(monkeypatch, replace(END, stop_reason="awaiting_owner"), off)
    assert [n.channel for n in asked] == ["needs_you"]


async def test_a_switch_that_cant_be_read_leaves_answers_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def broken(ctx: SessionContext) -> bool:
        raise RuntimeError("db down")

    assert [n.channel for n in await _sent_with(monkeypatch, END, broken)] == ["replies"]


class _Raw:
    def __init__(self, raw: object) -> None:
        self.raw = raw

    async def get(self, ctx: object, key: str, default: object) -> object:
        assert key == "notify_replies"
        return default if self.raw is None else self.raw


@pytest.mark.parametrize(("raw", "on"), [(None, True), (True, True), (False, False), ("x", True)])
async def test_answer_pings_are_on_until_turned_off(raw: object, on: bool) -> None:
    from jbrain.settings_store import SqlSettingsStore

    assert await SqlSettingsStore.notify_replies(_Raw(raw), None) is on  # type: ignore[arg-type]
