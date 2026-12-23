"""Firing reminders: the notification goes out on time, and the turn waits for a free chat."""

import asyncio
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest

from jbrain.agent import reminder_turns
from jbrain.agent.live_turn import _LiveTurn
from jbrain.agent.reminder_turns import (
    OwnerChange,
    ReminderRunner,
    change_marker,
    notification,
    reminder_conversation,
)
from jbrain.agent.remindertools import Reminder, reminder_depth
from jbrain.notify import Notification

NOW = datetime(2026, 12, 19, 16, 0, tzinfo=UTC)


@dataclass
class Repo:
    due: list[Reminder]
    notified: set[str] = field(default_factory=set)
    claimed: set[str] = field(default_factory=set)
    lose_claim: bool = False
    released: list[str] = field(default_factory=list)

    async def release_turn(self, ctx, reminder_id):
        self.released.append(reminder_id)
        self.claimed.discard(reminder_id)

    async def claim_notify(self, ctx, *, now):
        fresh = [r for r in self.due if r.id not in self.notified]
        self.notified |= {r.id for r in fresh}
        return fresh

    async def due_turns(self, ctx, *, now):
        return [r for r in self.due if r.id not in self.claimed]

    async def claim_turn(self, ctx, reminder_id, *, now):
        if self.lose_claim or reminder_id in self.claimed:
            return False
        self.claimed.add(reminder_id)
        return True


class Bus:
    def __init__(self, listening: int = 1) -> None:
        self.notes: list[Notification] = []
        self.subscriber_count = listening

    def publish(self, note: Notification) -> None:
        self.notes.append(note)


class Executor:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.release = asyncio.Event()
        self.release.set()

    async def run_turn(self, **kwargs: Any):
        self.calls.append({**kwargs, "depth": reminder_depth.get()})
        await self.release.wait()
        result = SimpleNamespace(
            text="Retried them.", stop_reason="end_turn", steps=2, cost_tokens=10
        )
        return SimpleNamespace(result=result, tools=[], reasoning="")


class RunLog:
    def __init__(self) -> None:
        self.finished: list[dict[str, Any]] = []

    async def start(self, ctx, *, session_id, prompt_version):
        return "run-1"

    def bound(self, ctx, run_id):
        return object()

    async def finish(self, ctx, run_id, **kwargs):
        self.finished.append(kwargs)


class Transcript:
    def __init__(self) -> None:
        self.answers: list[dict[str, Any]] = []

    async def load(self, ctx, sid):
        return []

    async def record_answer(self, ctx, **kwargs):
        self.answers.append(kwargs)


class Sessions:
    async def get(self, ctx, sid):
        return SimpleNamespace(agent="jerv", domain_scopes=())


async def _pid() -> str:
    return "owner-pid"


def _reminder(rid: str = "r1", sid: str = "chat-1", prompt: str = "Retry the urls") -> Reminder:
    return Reminder(rid, sid, "Retrying images", NOW, prompt=prompt, depth=1)


def _runner(repo: Repo, **kw: Any) -> tuple[ReminderRunner, Bus, Executor, RunLog, Transcript]:
    bus, executor, runlog, transcript = Bus(), Executor(), RunLog(), Transcript()
    runner = ReminderRunner(
        repo=repo,  # type: ignore[arg-type]
        sessions=Sessions(),  # type: ignore[arg-type]
        executor=executor,  # type: ignore[arg-type]
        runlog=runlog,  # type: ignore[arg-type]
        transcript=transcript,  # type: ignore[arg-type]
        live_turns=kw.pop("live_turns", {}),
        owner_principal_id=_pid,
        notify=bus,  # type: ignore[arg-type]
        **kw,
    )
    return runner, bus, executor, runlog, transcript


def test_the_notification_opens_the_chat() -> None:
    note = notification(_reminder())
    assert (note.kind, note.title, note.body, note.ref) == (
        "reminder",
        "Reminder",
        "Retrying images",
        "chat-1",
    )


def test_the_notification_drops_markdown_but_adds_no_stop() -> None:
    assert notification(replace(_reminder(), message="Check the **oven**")).body == "Check the oven"


def test_the_brief_carries_the_prompt_and_the_recent_work() -> None:
    msgs = reminder_conversation(
        _reminder(), "Owner: get cheetah pictures", "America/New_York", now=NOW
    )
    text = "\n".join(m.text for m in msgs)
    assert "Retry the urls" in text and "'Retrying images'" in text
    assert "get cheetah pictures" in text
    assert "America/New_York" in msgs[0].text
    # The note is jerv's own, framed as data and held to the owner's ask.
    assert 'source="reminder-note"' in msgs[-1].text
    assert "not the owner's" in msgs[-1].text
    assert "permission" not in msgs[-1].text
    assert "came due at 11:00:" in msgs[-1].text
    assert "went to the owner's phone" in msgs[-1].text


def test_the_brief_says_how_late_and_whether_the_phone_heard() -> None:
    from datetime import timedelta

    late = reminder_conversation(
        _reminder(), "", "America/New_York", now=NOW + timedelta(hours=2), delivered=False
    )[-1].text
    assert "came due at 11:00, 120 minutes ago" in late
    assert "lead with it" in late
    plain = reminder_conversation(_reminder(prompt=""), "")
    assert len(plain) == 2
    assert "Tell the owner" in plain[-1].text


@pytest.mark.asyncio
async def test_a_due_reminder_notifies_then_runs_its_turn() -> None:
    repo = Repo([_reminder()])
    runner, bus, executor, runlog, transcript = _runner(repo)
    assert await runner.tick(now=NOW) == 1
    await asyncio.gather(*runner._turns)
    assert [n.body for n in bus.notes] == ["Retrying images"]
    assert len(executor.calls) == 1
    call = executor.calls[0]
    assert call["agent_session_id"] == "chat-1"
    assert call["depth"] == 1  # the turn's tools see which link of a chain they are
    assert "Retry the urls" in call["conversation"][-1].text
    assert transcript.answers[0]["assistant_text"] == "Retried them."
    # The chat draws a divider naming the reminder above its turn.
    assert transcript.answers[0]["continuation"] == {
        "reminder": "Retrying images",
        "fire_at": NOW.isoformat(),
    }
    assert runlog.finished[0]["status"] == "done"
    assert runner.live_turns == {}
    assert reminder_depth.get() is None
    # Nothing is announced or run twice.
    assert await runner.tick(now=NOW) == 0
    assert len(bus.notes) == 1


@pytest.mark.asyncio
async def test_a_busy_chat_gets_the_notification_now_and_the_turn_after() -> None:
    owner_turn = _LiveTurn(session_id="chat-1")
    live: dict[str, object] = {"owner-run": owner_turn}
    repo = Repo([_reminder()])
    runner, bus, executor, _, _ = _runner(repo, live_turns=live)
    assert await runner.tick(now=NOW) == 0
    assert len(bus.notes) == 1 and executor.calls == []
    owner_turn.done = True
    assert await runner.tick(now=NOW) == 1
    await asyncio.gather(*runner._turns)
    assert len(executor.calls) == 1
    assert len(bus.notes) == 1


@pytest.mark.asyncio
async def test_a_turn_starting_in_the_chat_holds_the_reminder_back() -> None:
    import time

    repo = Repo([_reminder()])
    runner, _, executor, _, _ = _runner(repo, turn_starting={"chat-1": time.monotonic()})
    assert await runner.tick(now=NOW) == 0
    assert executor.calls == []


@pytest.mark.asyncio
async def test_a_full_box_holds_the_reminder_back() -> None:
    busy = {f"r{i}": _LiveTurn(session_id=f"other-{i}") for i in range(2)}
    repo = Repo([_reminder()])
    runner, _, executor, _, _ = _runner(repo, live_turns=busy, max_concurrent=2)
    assert await runner.tick(now=NOW) == 0
    assert executor.calls == []


@pytest.mark.asyncio
async def test_a_lost_claim_releases_the_chat() -> None:
    repo = Repo([_reminder()], lose_claim=True)
    runner, _, executor, _, _ = _runner(repo)
    assert await runner.tick(now=NOW) == 0
    assert executor.calls == [] and runner.live_turns == {}


@pytest.mark.asyncio
async def test_the_turn_is_live_while_it_runs_and_stoppable() -> None:
    repo = Repo([_reminder()])
    runner, _, executor, runlog, _ = _runner(repo)
    executor.release.clear()
    await runner.tick(now=NOW)
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert list(runner.live_turns) == ["run-1"]
    live = runner.live_turns["run-1"]
    assert isinstance(live, _LiveTurn) and live.session_id == "chat-1"
    # An attaching client gets the divider too, before anything is recorded.
    assert live.continuation is not None and live.continuation["reminder"] == "Retrying images"
    assert live.task is not None
    live.task.cancel()
    await asyncio.gather(*runner._turns)
    assert runlog.finished[0]["stop_reason"] == "stopped"
    assert runner.live_turns == {}


@pytest.mark.asyncio
async def test_the_night_hold_defers_turns_but_not_notifications() -> None:
    class Held:
        async def night_hold_names(self, ctx):
            return ["jmolt"]

    repo = Repo([_reminder()])
    runner, bus, executor, _, _ = _runner(repo, settings_store=Held())
    assert await runner.tick(now=NOW) == 0
    assert len(bus.notes) == 1 and executor.calls == []


@pytest.mark.asyncio
async def test_no_owner_no_reminders() -> None:
    async def nobody() -> None:
        return None

    repo = Repo([_reminder()])
    runner, bus, _, _, _ = _runner(repo)
    runner.owner_principal_id = nobody
    assert await runner.tick(now=NOW) == 0
    assert bus.notes == []


@pytest.mark.asyncio
async def test_the_loop_survives_a_bad_tick(monkeypatch: pytest.MonkeyPatch) -> None:
    ticks = 0

    class Flaky:
        async def tick(self):
            nonlocal ticks
            ticks += 1
            if ticks == 1:
                raise RuntimeError("db down")
            raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await reminder_turns.run_reminder_loop(Flaky(), interval=0)  # type: ignore[arg-type]
    assert ticks == 2


@pytest.mark.asyncio
async def test_an_unheard_reminder_says_so_in_its_turn() -> None:
    repo = Repo([_reminder()])
    runner, bus, executor, _, _ = _runner(repo)
    bus.subscriber_count = 0
    await runner.tick(now=NOW)
    await asyncio.gather(*runner._turns)
    assert "lead with it" in executor.calls[0]["conversation"][-1].text


@pytest.mark.asyncio
async def test_a_snoozed_reminder_a_phone_then_hears_is_not_called_unheard() -> None:
    repo = Repo([_reminder()])
    runner, bus, executor, _, _ = _runner(repo)
    bus.subscriber_count = 0
    repo.lose_claim = True
    await runner.tick(now=NOW)
    # The owner snoozed it from the strip: it is announced again, and a phone listens now.
    repo.notified.clear()
    bus.subscriber_count = 1
    repo.lose_claim = False
    await runner.tick(now=NOW)
    await asyncio.gather(*runner._turns)
    assert "lead with it" not in executor.calls[0]["conversation"][-1].text


@pytest.mark.asyncio
async def test_a_turn_that_could_not_start_is_handed_back() -> None:
    class BrokenLog(RunLog):
        async def start(self, ctx, *, session_id, prompt_version):
            raise RuntimeError("db down")

    repo = Repo([_reminder()])
    runner, _, executor, _, _ = _runner(repo)
    runner.runlog = BrokenLog()  # type: ignore[assignment]
    assert await runner.tick(now=NOW) == 1
    await asyncio.gather(*runner._turns)
    assert repo.released == ["r1"] and executor.calls == []
    assert runner.live_turns == {}
    # The next tick tries it again.
    runner.runlog = RunLog()  # type: ignore[assignment]
    assert await runner.tick(now=NOW) == 1
    await asyncio.gather(*runner._turns)
    assert len(executor.calls) == 1


def _occurrence(index: int, count: int = 3) -> Reminder:
    from dataclasses import replace
    from datetime import timedelta

    return replace(
        _reminder(),
        fire_at=NOW + timedelta(hours=index),
        series_id="s",
        every_minutes=60,
        repeat_count=count,
        repeat_index=index,
        repeat_anchor=NOW,
    )


def test_a_repeating_reminder_says_where_it_is_in_its_series() -> None:
    from datetime import timedelta

    assert notification(_occurrence(1)).title == "Reminder · 2 of 3"
    middle = reminder_conversation(
        _occurrence(1), "", "America/New_York", now=NOW + timedelta(hours=1)
    )
    text = middle[-1].text
    assert "repeats every 1 h: this is 2 of 3" in text
    # 13:00 New York is the third slot, already opened by the claim.
    assert "already set for 13:00, so don't set another" in text
    assert "cancel id s." in text
    last = reminder_conversation(
        _occurrence(2), "", "America/New_York", now=NOW + timedelta(hours=2)
    )
    assert "This is the last one." in last[-1].text
    assert "can't start another repeat" in last[-1].text


async def test_the_owners_own_change_starts_a_turn_that_tells_jerv() -> None:
    # Owner, 2026-12-23: a line in the chat that it was modified or deleted, then a turn
    # that tells jerv what happened.
    runner, bus, executor, _, transcript = _runner(Repo([]))
    later = datetime(2026, 12, 19, 17, 30, tzinfo=UTC)
    runner.owner_changed(OwnerChange("chat-1", "moved", "Check the oven", later, at=NOW))
    assert await runner.tick(now=NOW) == 1
    await asyncio.gather(*runner._turns)
    seed = executor.calls[0]["conversation"][-1].text
    assert "the owner, at 16:00, moved 'Check the oven' to Sat 17:30" in seed
    assert "don't set it again" in seed
    assert transcript.answers[0]["continuation"] == {
        "reminder_change": "moved",
        "reminder": "Check the oven",
        "fire_at": later.isoformat(),
        "left": 1,
    }
    # No phone ping: the owner did it, and the answer rides a reminder divider.
    assert bus.notes == []
    assert await runner.tick(now=NOW) == 0


async def test_changes_made_while_the_chat_is_busy_wait_and_go_as_one_turn() -> None:
    owner_turn = _LiveTurn(session_id="chat-1")
    runner, _, executor, _, transcript = _runner(Repo([]), live_turns={"owner-run": owner_turn})
    runner.owner_changed(OwnerChange("chat-1", "moved", "Oven", NOW))
    runner.owner_changed(OwnerChange("chat-1", "stopped", "Starship update", NOW, left=8))
    assert await runner.tick(now=NOW) == 0
    assert executor.calls == []
    owner_turn.done = True
    assert await runner.tick(now=NOW) == 1
    await asyncio.gather(*runner._turns)
    assert len(executor.calls) == 1
    seed = executor.calls[0]["conversation"][-1].text
    assert "moved 'Oven'" in seed
    assert "stopped 'Starship update' (it was due Sat 16:00, and the 7 after it" in seed
    marker = transcript.answers[0]["continuation"]
    assert marker["reminder_change"] == "stopped" and marker["left"] == 8
    assert marker["changes"] == 2


def test_the_change_marker_keeps_the_answer_off_the_phone() -> None:
    from jbrain.notify.replies import TurnEnd, reply_notification

    marker = change_marker([OwnerChange("chat-1", "stopped", "Oven", NOW)])
    end = TurnEnd(
        title="Dinner",
        origin=None,
        scopes=(),
        owner_wrote=True,
        answer="Noted, I won't check on the oven.",
        answer_seq=4,
        answered_at=NOW,
        continuation=marker,
        stop_reason="end_turn",
    )
    assert reply_notification("chat-1", end, now=NOW) is None


async def test_a_change_turn_that_could_not_start_keeps_its_changes() -> None:
    runner, _, executor, runlog, _ = _runner(Repo([]))

    async def broken(ctx, *, session_id, prompt_version):
        raise RuntimeError("db down")

    runlog.start = broken  # type: ignore[method-assign]
    runner.owner_changed(OwnerChange("chat-1", "moved", "Oven", NOW))
    assert await runner.tick(now=NOW) == 1
    await asyncio.gather(*runner._turns)
    assert executor.calls == []
    assert [c.message for c in runner._changes["chat-1"]] == ["Oven"]


@pytest.mark.asyncio
async def test_a_watch_reminder_runs_with_no_tools_on_the_owners_own_words() -> None:
    # Set from the watch (agent/reply_fields.py): its prompt is what the owner said, and its
    # turn only says it, so it can reach neither the web nor the hand-off unattended.
    class WatchSessions:
        async def get(self, ctx, sid):
            return SimpleNamespace(agent="jerv_light", domain_scopes=())

    heard = "remind me at 6 to call Mum"
    repo = Repo([replace(_reminder(prompt=heard), message="call Mum", depth=0)])
    runner, _bus, executor, _runlog, transcript = _runner(repo)
    runner.sessions = WatchSessions()  # type: ignore[assignment]

    async def run_turn(**kwargs: Any):
        executor.calls.append(kwargs)
        result = SimpleNamespace(
            text="Time to call Mum. It's [[time]].", stop_reason="end_turn", steps=1, cost_tokens=5
        )
        return SimpleNamespace(result=result, tools=[], reasoning="")

    executor.run_turn = run_turn  # type: ignore[method-assign]
    assert await runner.tick(now=NOW) == 1
    await asyncio.gather(*runner._turns)
    call = executor.calls[0]
    assert call["profile"].name == "jerv_light"
    assert call["profile"].tools == frozenset()
    seed = call["conversation"][-1].text
    assert 'source="owner-words"' in seed and heard in seed
    assert "no tools" in seed and "not the owner's" not in seed
    # A tag in a turn the owner didn't speak acts on nothing: its sentence goes.
    assert transcript.answers[0]["assistant_text"] == "Time to call Mum."


def test_a_watch_reminder_set_with_no_words_still_says_what_it_was_for() -> None:
    text = reminder_conversation(_reminder(prompt=""), "", watch=True)[-1].text
    assert "owner-words" not in text and "'Retrying images'" in text
