"""Chat reminders against real Postgres: RLS isolation per CLAUDE.md rule 3, and the claims.

A reminder carries the tool-artifact firewall (`has_domain_scope` on its stamped domain): a
health chat's reminder text is invisible to a general read, a scoped principal cannot stamp an
out-of-scope domain, and jerv's empty-scoped chat round-trips its own 'general' reminders. The
notify and turn claims each take a reminder once.

A future task (migration 0358) is a row of the same table with `kind = 'task'`: it rides the
same firewall, and every reminder path skips it, so no ping or reminder turn ever takes one.
"""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import async_sessionmaker

from jbrain.agent.futuretasktools import FutureTaskRepo
from jbrain.agent.remindertools import Reminder, ReminderRepo, TooManySeries
from jbrain.agent.session import AgentSessionRepo, read_context
from jbrain.db.session import SessionContext, scoped_session
from tests.conftest import docker_available
from tests.integration.test_rls import OWNER, UNSCOPED, database_url  # noqa: F401
from tests.integration.test_turn_attachments_rls import (  # noqa: F401
    _owner_principal,
    _session,
    maker,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

NOW = datetime(2026, 12, 19, 16, 0, tzinfo=UTC)


@pytest.fixture
def sessions(maker: async_sessionmaker) -> AgentSessionRepo:  # noqa: F811
    return AgentSessionRepo(maker)


@pytest.fixture
def repo(maker: async_sessionmaker, sessions: AgentSessionRepo) -> ReminderRepo:  # noqa: F811
    return ReminderRepo(maker, sessions)


async def test_reminder_domain_firewall(
    repo: ReminderRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    pid = await _owner_principal(maker)
    owner = SessionContext(principal_id=pid, principal_kind="owner")
    session_id = await _session(sessions, owner, ("health",))
    resolved = await repo.session_context(owner, session_id)
    assert resolved is not None
    health, domain = resolved
    assert domain == "health"
    await repo.create(health, session_id, domain_code=domain, message="Take the pill", fire_at=NOW)

    assert [r.message for r in await repo.pending(health, session_id)] == ["Take the pill"]
    assert await repo.pending(read_context(pid, ("general",)), session_id) == []
    assert await repo.pending(read_context(pid, ("finance",)), session_id) == []
    assert await repo.pending(UNSCOPED, session_id) == []
    general = read_context(pid, ("general",))
    # Other tests' general reminders share the database; none of this health chat's shows.
    assert session_id not in {r.session_id for r in await repo.due_turns(general, now=NOW)}
    assert session_id not in {r.session_id for r in await repo.claim_notify(general, now=NOW)}
    # The full owner context the firing loop runs under reaches every domain.
    assert [r.session_id for r in await repo.due_turns(owner, now=NOW)].count(session_id) == 1
    # The Chats list's timer counts follow the same firewall.
    assert session_id not in await repo.summary(general)
    assert (await repo.summary(owner))[session_id] == (1, NOW)


async def test_scoped_principal_cannot_stamp_out_of_scope_domain(
    repo: ReminderRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    pid = await _owner_principal(maker)
    owner = SessionContext(principal_id=pid, principal_kind="owner")
    session_id = await _session(sessions, owner, ("general",))
    with pytest.raises(ProgrammingError):
        await repo.create(
            read_context(pid, ("general",)),
            session_id,
            domain_code="health",
            message="x",
            fire_at=NOW,
        )


async def test_an_out_of_scope_context_cannot_cancel_or_claim(
    repo: ReminderRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    pid = await _owner_principal(maker)
    owner = SessionContext(principal_id=pid, principal_kind="owner")
    session_id = await _session(sessions, owner, ("health",))
    health = read_context(pid, ("health",))
    made = await repo.create(health, session_id, domain_code="health", message="m", fire_at=NOW)
    general = read_context(pid, ("general",))
    assert not await repo.cancel(general, session_id, made.id)
    assert not await repo.claim_turn(general, made.id, now=NOW)
    assert [r.id for r in await repo.pending(health, session_id)] == [made.id]


async def test_jerv_chat_reminder_lifecycle(
    repo: ReminderRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    pid = await _owner_principal(maker)
    owner = SessionContext(principal_id=pid, principal_kind="owner")
    session_id = await _session(sessions, owner, ())
    resolved = await repo.session_context(owner, session_id)
    assert resolved is not None
    ctx, domain = resolved
    assert domain == "general"

    later = await repo.create(
        ctx, session_id, domain_code=domain, message="later", fire_at=NOW + timedelta(hours=1)
    )
    soon = await repo.create(
        ctx,
        session_id,
        domain_code=domain,
        message="soon",
        fire_at=NOW - timedelta(seconds=5),
        prompt="Retry the images",
        depth=1,
    )
    assert (soon.prompt, soon.depth) == ("Retry the images", 1)
    assert soon.created_at is not None
    assert [r.message for r in await repo.pending(ctx, session_id)] == ["soon", "later"]
    assert (await repo.summary(owner))[session_id] == (2, soon.fire_at)

    # The owner-wide claims see other tests' reminders in the shared database: count this chat's.
    def mine(rows: list[Reminder]) -> list[str]:
        return [r.id for r in rows if r.session_id == session_id]

    # Announced once, and only what is due.
    assert mine(await repo.claim_notify(owner, now=NOW)) == [soon.id]
    assert mine(await repo.claim_notify(owner, now=NOW)) == []
    # Notified but not yet run: still pending, still cancelable, and due for its turn.
    assert mine(await repo.due_turns(owner, now=NOW)) == [soon.id]
    assert await repo.claim_turn(owner, soon.id, now=NOW)
    assert not await repo.claim_turn(owner, soon.id, now=NOW)
    assert mine(await repo.due_turns(owner, now=NOW)) == []
    assert not await repo.cancel(ctx, session_id, soon.id)
    assert await repo.turns_since(ctx, session_id, NOW - timedelta(days=1)) == 1
    assert await repo.turns_since(ctx, session_id, NOW + timedelta(seconds=1)) == 0
    # A turn that could not start is handed back and claimable again.
    await repo.release_turn(owner, soon.id)
    assert mine(await repo.due_turns(owner, now=NOW)) == [soon.id]
    assert await repo.claim_turn(owner, soon.id, now=NOW)

    assert await repo.cancel(ctx, session_id, later.id)
    assert not await repo.cancel(ctx, session_id, later.id)
    assert await repo.pending(ctx, session_id) == []
    # Run and canceled reminders leave the chat's timer count.
    assert session_id not in await repo.summary(owner)
    # A canceled reminder never announces.
    assert mine(await repo.claim_notify(owner, now=NOW + timedelta(hours=2))) == []


async def test_snooze_moves_a_pending_reminder_and_rearms_its_ping(
    repo: ReminderRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    pid = await _owner_principal(maker)
    owner = SessionContext(principal_id=pid, principal_kind="owner")
    session_id = await _session(sessions, owner, ("health",))
    health = read_context(pid, ("health",))
    due = await repo.create(
        health, session_id, domain_code="health", message="m", fire_at=NOW - timedelta(minutes=1)
    )
    assert due.id in {r.id for r in await repo.claim_notify(owner, now=NOW)}

    # Out of scope: the health reminder is invisible, so nothing moves.
    assert (
        await repo.snooze(read_context(pid, ("general",)), session_id, due.id, minutes=5, now=NOW)
        is None
    )

    # Already due: five minutes from now, not from its passed time, and the phone pings again.
    moved = await repo.snooze(health, session_id, due.id, minutes=5, now=NOW)
    assert moved is not None
    assert moved.fire_at == NOW + timedelta(minutes=5)
    assert moved.notified_at is None
    # A turn read as due before the snooze cannot start it early.
    assert not await repo.claim_turn(owner, due.id, now=NOW)
    later = await repo.snooze(health, session_id, due.id, minutes=5, now=NOW)
    assert later is not None and later.fire_at == NOW + timedelta(minutes=10)

    far = await repo.create(
        health, session_id, domain_code="health", message="far", fire_at=NOW + timedelta(days=30)
    )
    with pytest.raises(ValueError):
        await repo.snooze(health, session_id, far.id, minutes=5, now=NOW)

    # The edit sheet's absolute time: firewalled the same way, and it re-arms the ping.
    at = NOW + timedelta(hours=3)
    assert (
        await repo.reschedule(
            read_context(pid, ("general",)), session_id, due.id, fire_at=at, now=NOW
        )
        is None
    )
    set_to = await repo.reschedule(health, session_id, due.id, fire_at=at, now=NOW)
    assert set_to is not None and set_to.fire_at == at and set_to.notified_at is None
    with pytest.raises(ValueError):
        await repo.reschedule(health, session_id, due.id, fire_at=NOW, now=NOW)
    with pytest.raises(ValueError):
        await repo.reschedule(health, session_id, due.id, fire_at=NOW + timedelta(days=31), now=NOW)

    assert await repo.cancel(health, session_id, due.id)
    assert await repo.snooze(health, session_id, due.id, minutes=5, now=NOW) is None


async def test_one_chats_reminder_cannot_be_moved_or_canceled_through_another(
    repo: ReminderRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    pid = await _owner_principal(maker)
    owner = SessionContext(principal_id=pid, principal_kind="owner")
    mine = await _session(sessions, owner, ("general",))
    other = await _session(sessions, owner, ("general",))
    general = read_context(pid, ("general",))
    made = await repo.create(
        general, mine, domain_code="general", message="m", fire_at=NOW + timedelta(hours=1)
    )
    assert await repo.snooze(general, other, made.id, minutes=5, now=NOW) is None
    assert not await repo.cancel(general, other, made.id)
    assert [r.fire_at for r in await repo.pending(general, mine)] == [made.fire_at]


async def test_a_series_opens_its_next_occurrence_once_when_a_turn_is_claimed(
    repo: ReminderRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    pid = await _owner_principal(maker)
    owner = SessionContext(principal_id=pid, principal_kind="owner")
    session_id = await _session(sessions, owner, ("health",))
    health = read_context(pid, ("health",))
    hour = timedelta(hours=1)
    first = await repo.create(
        health,
        session_id,
        domain_code="health",
        message="hourly",
        fire_at=NOW,
        prompt="check",
        every_minutes=60,
        times=3,
    )
    assert first.series_id == first.id and first.repeat_anchor == NOW
    assert await repo.open_series(health, session_id) == 1

    assert await repo.claim_turn(owner, first.id, now=NOW)
    [second] = await repo.pending(health, session_id)
    assert (second.repeat_index, second.fire_at, second.series_id) == (1, NOW + hour, first.id)
    assert (second.prompt, second.every_minutes, second.repeat_count) == ("check", 60, 3)
    # A series' turns don't count against the one-off daily cap.
    assert await repo.turns_since(health, session_id, NOW - timedelta(days=1)) == 0

    # A turn handed back and claimed again finds its next one already there.
    await repo.release_turn(owner, first.id)
    assert await repo.claim_turn(owner, first.id, now=NOW)
    assert [r.id for r in await repo.pending(health, session_id)] == [second.id]

    # A snoozed occurrence keeps the cadence: the one after is still on the hour.
    moved = await repo.snooze(health, session_id, second.id, minutes=10, now=NOW + hour)
    assert moved is not None
    assert await repo.claim_turn(owner, second.id, now=NOW + hour + timedelta(minutes=10))
    [third] = await repo.pending(health, session_id)
    assert (third.repeat_index, third.fire_at) == (2, NOW + 2 * hour)
    # The last one opens nothing.
    assert await repo.claim_turn(owner, third.id, now=NOW + 2 * hour)
    assert await repo.pending(health, session_id) == []
    assert await repo.open_series(health, session_id) == 0


async def test_canceling_a_series_open_occurrence_ends_it(
    repo: ReminderRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    pid = await _owner_principal(maker)
    owner = SessionContext(principal_id=pid, principal_kind="owner")
    session_id = await _session(sessions, owner, ("general",))
    general = read_context(pid, ("general",))
    made = await repo.create(
        general,
        session_id,
        domain_code="general",
        message="m",
        fire_at=NOW,
        every_minutes=15,
        times=4,
    )
    assert await repo.cancel(general, session_id, made.id)
    assert not await repo.claim_turn(owner, made.id, now=NOW)
    assert await repo.pending(general, session_id) == []


async def test_a_held_series_still_announces_and_keeps_one_waiting_turn(
    repo: ReminderRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    """The announcement opens the next one, so a turn held back (a busy chat, the night hold)
    does not silence the series; a newer announcement supersedes an older one still waiting;
    and canceling an open one ends the whole series."""
    pid = await _owner_principal(maker)
    owner = SessionContext(principal_id=pid, principal_kind="owner")
    session_id = await _session(sessions, owner, ("general",))
    general = read_context(pid, ("general",))
    hour = timedelta(hours=1)
    first = await repo.create(
        general,
        session_id,
        domain_code="general",
        message="hourly",
        fire_at=NOW,
        every_minutes=60,
        times=4,
    )

    def mine(rows: list[Reminder]) -> list[str]:
        return [r.id for r in rows if r.session_id == session_id]

    def indexes(rows: list[Reminder]) -> list[int]:
        return [r.repeat_index for r in rows]

    assert mine(await repo.claim_notify(owner, now=NOW)) == [first.id]
    assert indexes(await repo.pending(general, session_id)) == [0, 1]
    assert await repo.open_series(general, session_id) == 1
    second = (await repo.pending(general, session_id))[1]
    # The second is announced while the first's turn still waits: it opens the third and
    # supersedes the first, so a long hold leaves one waiting turn, not a pile.
    assert mine(await repo.claim_notify(owner, now=NOW + hour)) == [second.id]
    assert indexes(await repo.pending(general, session_id)) == [1, 2]
    assert not await repo.claim_turn(owner, first.id, now=NOW + hour)
    # The second's turn runs and opens nothing more: the third is open, not yet announced.
    assert await repo.claim_turn(owner, second.id, now=NOW + hour)
    [third] = await repo.pending(general, session_id)
    assert third.repeat_index == 2
    assert await repo.cancel(general, session_id, third.id)
    assert await repo.pending(general, session_id) == []


async def test_a_series_is_ended_by_its_id_whichever_occurrence_is_open(
    repo: ReminderRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    pid = await _owner_principal(maker)
    owner = SessionContext(principal_id=pid, principal_kind="owner")
    session_id = await _session(sessions, owner, ("general",))
    other = await _session(sessions, owner, ("general",))
    general = read_context(pid, ("general",))
    first = await repo.create(
        general,
        session_id,
        domain_code="general",
        message="m",
        fire_at=NOW,
        every_minutes=60,
        times=3,
    )
    assert await repo.claim_turn(owner, first.id, now=NOW)
    assert first.series_id is not None
    assert not await repo.cancel_series(general, other, first.series_id)
    assert await repo.cancel_series(general, session_id, first.series_id)
    assert await repo.pending(general, session_id) == []
    assert not await repo.cancel_series(general, session_id, first.series_id)


async def test_moving_a_series_first_one_moves_the_series(
    repo: ReminderRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    pid = await _owner_principal(maker)
    owner = SessionContext(principal_id=pid, principal_kind="owner")
    session_id = await _session(sessions, owner, ("general",))
    general = read_context(pid, ("general",))
    first = await repo.create(
        general,
        session_id,
        domain_code="general",
        message="m",
        fire_at=NOW + timedelta(hours=1),
        every_minutes=60,
        times=3,
    )
    # A snooze keeps the cadence; setting a new time moves the series.
    snoozed = await repo.snooze(general, session_id, first.id, minutes=5, now=NOW)
    assert snoozed is not None and snoozed.repeat_anchor == NOW + timedelta(hours=1)
    tomorrow = NOW + timedelta(days=1)
    moved = await repo.reschedule(general, session_id, first.id, fire_at=tomorrow, now=NOW)
    assert moved is not None and moved.repeat_anchor == tomorrow
    assert await repo.claim_turn(owner, first.id, now=tomorrow)
    [second] = await repo.pending(general, session_id)
    assert (second.repeat_index, second.fire_at) == (1, tomorrow + timedelta(hours=1))


async def test_a_chat_holds_only_so_many_series(
    repo: ReminderRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    pid = await _owner_principal(maker)
    owner = SessionContext(principal_id=pid, principal_kind="owner")
    session_id = await _session(sessions, owner, ("general",))
    general = read_context(pid, ("general",))
    for _ in range(3):
        await repo.create(
            general,
            session_id,
            domain_code="general",
            message="m",
            fire_at=NOW + timedelta(hours=1),
            every_minutes=60,
            times=3,
        )
    with pytest.raises(TooManySeries):
        await repo.create(
            general,
            session_id,
            domain_code="general",
            message="m",
            fire_at=NOW + timedelta(hours=1),
            every_minutes=60,
            times=3,
        )
    # A one-off is not a series.
    await repo.create(general, session_id, domain_code="general", message="m", fire_at=NOW)


async def test_a_held_turn_steps_aside_for_a_newer_due_one(
    repo: ReminderRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    """Without announcements between (no tick ran), a late turn whose next occurrence is due
    too is taken back so the newer one runs instead."""
    pid = await _owner_principal(maker)
    owner = SessionContext(principal_id=pid, principal_kind="owner")
    session_id = await _session(sessions, owner, ("general",))
    general = read_context(pid, ("general",))
    hour = timedelta(hours=1)
    first = await repo.create(
        general,
        session_id,
        domain_code="general",
        message="m",
        fire_at=NOW,
        every_minutes=60,
        times=3,
    )
    assert await repo.claim_turn(owner, first.id, now=NOW)
    [second] = await repo.pending(general, session_id)
    await repo.release_turn(owner, first.id)
    assert not await repo.claim_turn(owner, first.id, now=NOW + hour)
    assert [r.id for r in await repo.pending(general, session_id)] == [second.id]
    assert await repo.claim_turn(owner, second.id, now=NOW + hour)


@pytest.fixture
def tasks(maker: async_sessionmaker, sessions: AgentSessionRepo) -> FutureTaskRepo:  # noqa: F811
    return FutureTaskRepo(maker, sessions)


async def _task(
    tasks: FutureTaskRepo,
    ctx: SessionContext,
    session_id: str,
    domain: str,
    *,
    propose: bool = False,
    fire_at: datetime = NOW - timedelta(minutes=1),
    every_minutes: int | None = None,
    times: int | None = None,
) -> Reminder:
    """A future task due at NOW, booked as if a day earlier so the lead check passes."""
    booked = await tasks.book(
        ctx,
        session_id,
        domain_code=domain,
        title="Check the renewal",
        note="search it",
        fire_at=fire_at,
        late_until=fire_at + timedelta(hours=1),
        now=NOW - timedelta(days=1),
        propose=propose,
        every_minutes=every_minutes,
        times=times,
    )
    return booked.task


async def test_a_future_task_rides_the_reminder_firewall(
    tasks: FutureTaskRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    pid = await _owner_principal(maker)
    owner = SessionContext(principal_id=pid, principal_kind="owner")
    session_id = await _session(sessions, owner, ("health",))
    resolved = await tasks.chat(owner, session_id)
    assert resolved is not None
    health, domain, policy = resolved
    assert (domain, policy) == ("health", "yes")
    made = await _task(tasks, health, session_id, domain)
    assert (made.kind, made.title, made.set_by) == ("task", "Check the renewal", "turn")

    assert [t.id for t in await tasks.pending(health, session_id)] == [made.id]
    for other in (read_context(pid, ("general",)), read_context(pid, ("finance",)), UNSCOPED):
        assert await tasks.pending(other, session_id) == []
        assert not await tasks.cancel(other, session_id, made.id)
    # A non-owner principal can't resolve the chat, and can't count the box either.
    token = SessionContext(principal_kind="capability_token", domain_scopes=("health",))
    assert await tasks.chat(token, session_id) is None

    # A general chat's count still sees the health chat's task: read under the owner's whole
    # context, yet only the number comes back.
    general_chat = await _session(sessions, owner, ("general",))
    general = read_context(pid, ("general",))
    counts = await tasks.counts(general, general_chat, now=NOW - timedelta(days=1))
    assert counts.box >= 1 and counts.chat == 0
    assert await tasks.pending(general, session_id) == []


async def test_a_scoped_principal_cannot_stamp_a_task_out_of_scope(
    tasks: FutureTaskRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    pid = await _owner_principal(maker)
    owner = SessionContext(principal_id=pid, principal_kind="owner")
    session_id = await _session(sessions, owner, ("general",))
    with pytest.raises(ProgrammingError):
        await _task(tasks, read_context(pid, ("general",)), session_id, "health")


async def test_reminder_paths_never_see_a_future_task(
    repo: ReminderRepo,
    tasks: FutureTaskRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    """claim_notify, due_turns, claim_turn, turns_since, the per-chat pending count and the
    reminder tool's list and cancel all skip a task row, an unapproved proposal included."""
    pid = await _owner_principal(maker)
    owner = SessionContext(principal_id=pid, principal_kind="owner")
    session_id = await _session(sessions, owner, ("general",))
    general = read_context(pid, ("general",))
    booked = await _task(tasks, general, session_id, "general")
    ask_chat = await _session(sessions, owner, ("general",))
    asked = await _task(tasks, general, ask_chat, "general", propose=True)
    assert asked.awaiting_approval
    task_ids = {booked.id, asked.id}

    assert not task_ids & {r.id for r in await repo.claim_notify(owner, now=NOW)}
    assert not task_ids & {r.id for r in await repo.due_turns(owner, now=NOW)}
    for tid in task_ids:
        assert not await repo.claim_turn(owner, tid, now=NOW)
    # The per-chat pending count and the reminder tool's list read `pending`.
    assert await repo.pending(general, session_id) == []
    assert await repo.pending(general, ask_chat) == []
    assert session_id not in await repo.summary(owner)
    # The reminder tool's cancel, and the strip's snooze and move.
    assert not await repo.cancel(general, session_id, booked.id)
    assert await repo.snooze(general, session_id, booked.id, minutes=5, now=NOW) is None
    later = NOW + timedelta(hours=2)
    assert await repo.reschedule(general, session_id, booked.id, fire_at=later, now=NOW) is None
    # A task's turn that ran is not one of the chat's reminder turns.
    async with scoped_session(maker, owner) as session:
        await session.execute(
            text("UPDATE app.chat_reminders SET fired_at = :now WHERE id = :id"),
            {"now": NOW, "id": booked.id},
        )
    assert await repo.turns_since(general, session_id, NOW - timedelta(days=1)) == 0
    # And still none of it moved: the task reads back as it was booked.
    assert [t.id for t in await tasks.pending(general, ask_chat)] == [asked.id]


async def test_a_repeating_task_and_a_repeating_reminder_count_apart(
    repo: ReminderRepo,
    tasks: FutureTaskRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    pid = await _owner_principal(maker)
    owner = SessionContext(principal_id=pid, principal_kind="owner")
    session_id = await _session(sessions, owner, ("general",))
    general = read_context(pid, ("general",))
    made = await _task(
        tasks,
        general,
        session_id,
        "general",
        fire_at=NOW + timedelta(hours=1),
        every_minutes=60,
        times=3,
    )
    assert made.series_id == made.id
    assert await repo.open_series(general, session_id) == 0
    assert not await repo.cancel_series(general, session_id, made.id)
    for _ in range(3):
        await repo.create(
            general,
            session_id,
            domain_code="general",
            message="m",
            fire_at=NOW + timedelta(hours=1),
            every_minutes=60,
            times=3,
        )
    assert await repo.open_series(general, session_id) == 3
    assert (await tasks.counts(general, session_id, now=NOW)).chat == 1


async def test_the_chats_future_task_settings_stay_the_owners(
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    pid = await _owner_principal(maker)
    owner = SessionContext(principal_id=pid, principal_kind="owner")
    session_id = await _session(sessions, owner, ("general",))
    info = await sessions.get(owner, session_id)
    assert info is not None
    assert (info.future_tasks_policy, info.future_tasks_listed) == ("yes", True)
    token = SessionContext(principal_kind="capability_token", domain_scopes=("general",))
    for ctx in (UNSCOPED, token):
        async with scoped_session(maker, ctx) as session:
            seen = await session.execute(
                text("SELECT future_tasks_policy FROM app.agent_sessions WHERE id = :id"),
                {"id": session_id},
            )
            assert seen.first() is None
            wrote = await session.execute(
                text(
                    "UPDATE app.agent_sessions SET future_tasks_policy = 'never',"
                    " future_tasks_listed = false WHERE id = :id"
                ),
                {"id": session_id},
            )
            assert wrote.rowcount == 0  # type: ignore[attr-defined]
    info = await sessions.get(owner, session_id)
    assert info is not None
    assert (info.future_tasks_policy, info.future_tasks_listed) == ("yes", True)
    # The CHECK holds the policy to its three words.
    with pytest.raises(Exception, match="future_tasks_policy"):
        async with scoped_session(maker, owner) as session:
            await session.execute(
                text("UPDATE app.agent_sessions SET future_tasks_policy = 'always' WHERE id = :id"),
                {"id": session_id},
            )


async def test_a_health_chats_ask_is_read_and_answered_only_under_health(
    tasks: FutureTaskRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    """The chat's card routes (`/sessions/{id}/future-tasks/...`) run under the chat's own
    narrowed context: a narrower or another domain's sees no booking and can answer none."""
    pid = await _owner_principal(maker)
    owner = SessionContext(principal_id=pid, principal_kind="owner")
    session_id = await _session(sessions, owner, ("health",))
    health = read_context(pid, ("health",))
    asked = await _task(
        tasks, health, session_id, "health", propose=True, fire_at=NOW + timedelta(days=1)
    )
    token = SessionContext(principal_kind="capability_token", domain_scopes=("health",))
    then = NOW - timedelta(days=1)
    for other in (read_context(pid, ("general",)), read_context(pid, ("finance",)), UNSCOPED):
        assert await tasks.booking(other, session_id, asked.id) == []
        assert await tasks.approve(other, session_id, asked.id, now=then) is None
        assert not await tasks.decline(other, session_id, asked.id)
    assert await tasks.booking(token, session_id, asked.id) == []
    assert not await tasks.decline(token, session_id, asked.id)

    [row] = await tasks.booking(health, session_id, asked.id)
    assert row.awaiting_approval and row.prompt == "search it"
    done = await tasks.approve(health, session_id, asked.id, now=then)
    assert done is not None and done.approved_at is not None
    # Another chat's id never reaches this booking, even under the right scope.
    elsewhere = await _session(sessions, owner, ("health",))
    assert await tasks.booking(health, elsewhere, asked.id) == []
    assert await tasks.cancel(health, session_id, asked.id)


async def test_a_series_booking_reads_as_all_its_runs(
    tasks: FutureTaskRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    pid = await _owner_principal(maker)
    owner = SessionContext(principal_id=pid, principal_kind="owner")
    session_id = await _session(sessions, owner, ("general",))
    general = read_context(pid, ("general",))
    made = await _task(
        tasks,
        general,
        session_id,
        "general",
        fire_at=NOW + timedelta(hours=1),
        every_minutes=60,
        times=3,
    )
    assert made.series_id == made.id
    rows = await tasks.booking(general, session_id, made.id)
    assert [r.id for r in rows] == [made.id]
    assert await tasks.cancel(general, session_id, made.id)


async def test_the_settings_tab_writes_the_chats_two_controls_and_only_the_owner_can(
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    pid = await _owner_principal(maker)
    owner = SessionContext(principal_id=pid, principal_kind="owner")
    session_id = await _session(sessions, owner, ("general",))
    await sessions.set_future_tasks(owner, session_id, policy="ask")
    await sessions.set_future_tasks(owner, session_id, listed=False)
    info = await sessions.get(owner, session_id)
    assert info is not None
    assert (info.future_tasks_policy, info.future_tasks_listed) == ("ask", False)
    with pytest.raises(ValueError, match="policy"):
        await sessions.set_future_tasks(owner, session_id, policy="always")
    token = SessionContext(principal_kind="capability_token", domain_scopes=("general",))
    for ctx in (UNSCOPED, token):
        await sessions.set_future_tasks(ctx, session_id, policy="never", listed=True)
    info = await sessions.get(owner, session_id)
    assert info is not None
    assert (info.future_tasks_policy, info.future_tasks_listed) == ("ask", False)
    # Nothing to write is a no-op, not an empty UPDATE.
    await sessions.set_future_tasks(owner, session_id)
