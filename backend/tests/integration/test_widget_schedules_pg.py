"""Widget schedules against real Postgres (WIDGET_HELPERS_PLAN.md §2, W2): setting one under the
chat's own firewall, the lane's claim moving each next run on in its own transaction so a second
claim takes none of them, the failing streak, and the shape CHECKs.

The schedule is columns of `chat_widgets`, so it rides that table's `has_domain_scope` policy: a
health chat's schedule is neither set nor cleared through a general read.
"""

from datetime import timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker

from jbrain.agent.session import AgentSessionRepo, read_context
from jbrain.agent.widgets import WidgetRefused, WidgetRepo
from jbrain.agent.widgetschedule import parse
from jbrain.db.session import scoped_session
from tests.conftest import docker_available
from tests.integration.test_chat_widgets_pg import (  # noqa: F401
    NOW,
    _chat,
    _owner,
    _save,
    repo,
    sessions,
)
from tests.integration.test_rls import UNSCOPED, database_url  # noqa: F401
from tests.integration.test_turn_attachments_rls import maker  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

WEEKDAYS_7 = parse({"freq": "weekdays", "times": ["07:00"]}, "America/New_York")


async def test_a_schedule_is_set_and_cleared_only_under_its_chats_firewall(
    repo: WidgetRepo,  # noqa: F811
    sessions: AgentSessionRepo,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    pid, owner = await _owner(maker)
    session_id, health, domain = await _chat(repo, sessions, owner, ("health",))
    made = (await _save(repo, health, session_id, domain)).widget
    for other in (read_context(pid, ("general",)), read_context(pid, ("finance",)), UNSCOPED):
        assert await repo.set_schedule(other, session_id, made.id, WEEKDAYS_7, now=NOW) is None
    done = await repo.set_schedule(health, session_id, made.id, WEEKDAYS_7, now=NOW)
    assert done is not None and done.schedule == WEEKDAYS_7.stored()
    assert done.next_run_at == WEEKDAYS_7.next_after(NOW)
    later = NOW + timedelta(days=9)
    for other in (read_context(pid, ("general",)), read_context(pid, ("finance",)), UNSCOPED):
        seen = await repo.claim_scheduled(other, now=later, limit=50)
        assert made.id not in {w.id for w, _ in seen}
    for other in (read_context(pid, ("general",)), UNSCOPED):
        assert await repo.set_schedule(other, session_id, made.id, None, now=NOW) is None
        assert await repo.record_scheduled(other, made.id, ok=False) == 0
    kept = await repo.get(health, session_id, made.id)
    assert kept is not None and kept.schedule is not None and kept.schedule_failures == 0
    cleared = await repo.set_schedule(health, session_id, made.id, None, now=NOW)
    assert cleared is not None and cleared.schedule is None and cleared.next_run_at is None


async def test_only_a_running_widget_is_scheduled(
    repo: WidgetRepo,  # noqa: F811
    sessions: AgentSessionRepo,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    _, owner = await _owner(maker)
    session_id, ctx, domain = await _chat(repo, sessions, owner, ())
    asked = (await _save(repo, ctx, session_id, domain, outright=False)).widget
    with pytest.raises(WidgetRefused, match="waits for the owner's OK"):
        await repo.set_schedule(ctx, session_id, asked.id, WEEKDAYS_7, now=NOW)


async def test_a_claim_moves_each_next_run_on_and_a_second_claim_takes_none(
    repo: WidgetRepo,  # noqa: F811
    sessions: AgentSessionRepo,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    _, owner = await _owner(maker)
    session_id, ctx, domain = await _chat(repo, sessions, owner, ())
    one = (await _save(repo, ctx, session_id, domain, name="one")).widget
    two = (await _save(repo, ctx, session_id, domain, name="two")).widget
    for w in (one, two):
        await repo.set_schedule(ctx, session_id, w.id, WEEKDAYS_7, now=NOW)
    due_at = WEEKDAYS_7.next_after(NOW)
    assert due_at is not None
    mine = {one.id, two.id}
    # Not yet due: nothing.
    early = await repo.claim_scheduled(owner, now=due_at - timedelta(seconds=1), limit=5)
    assert not [w for w, _ in early if w.id in mine]
    # A day later: each due one is claimed with the latest slot already passed (a day's missed
    # slot is not run in turn), and moved on from now.
    later = due_at + timedelta(days=1, hours=1)
    got = await repo.claim_scheduled(owner, now=later, limit=5, skip=frozenset({two.id}))
    claimed = [(w, due) for w, due in got if w.id in mine]
    assert [(w.id, due) for w, due in claimed] == [(one.id, due_at + timedelta(days=1))]
    moved = await repo.get(ctx, session_id, one.id)
    assert moved is not None and moved.next_run_at == WEEKDAYS_7.next_after(later)
    again = await repo.claim_scheduled(owner, now=later, limit=5, skip=frozenset({two.id}))
    assert not [w for w, _ in again if w.id in mine]
    # The skipped one is still due for the next tick.
    rest = await repo.claim_scheduled(owner, now=later, limit=5)
    assert [w.id for w, _ in rest if w.id in mine] == [two.id]


async def test_a_schedule_that_no_longer_reads_is_cleared_not_run(
    repo: WidgetRepo,  # noqa: F811
    sessions: AgentSessionRepo,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    _, owner = await _owner(maker)
    session_id, ctx, domain = await _chat(repo, sessions, owner, ())
    made = (await _save(repo, ctx, session_id, domain, name="broken")).widget
    async with scoped_session(maker, ctx) as session:
        await session.execute(
            text(
                'UPDATE app.chat_widgets SET schedule = \'{"freq": "hourly"}\','
                " next_run_at = :at WHERE id = :id"
            ),
            {"at": NOW, "id": made.id},
        )
    got = await repo.claim_scheduled(owner, now=NOW, limit=5)
    assert not [w for w, _ in got if w.id == made.id]
    after = await repo.get(ctx, session_id, made.id)
    assert after is not None and after.schedule is None and after.next_run_at is None


async def test_the_failing_streak_grows_and_resets(
    repo: WidgetRepo,  # noqa: F811
    sessions: AgentSessionRepo,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    _, owner = await _owner(maker)
    session_id, ctx, domain = await _chat(repo, sessions, owner, ())
    made = (await _save(repo, ctx, session_id, domain, name="flaky")).widget
    assert await repo.record_scheduled(ctx, made.id, ok=False) == 1
    assert await repo.record_scheduled(ctx, made.id, ok=False) == 2
    assert await repo.record_scheduled(ctx, made.id, ok=True) == 0


async def test_the_shape_checks(
    repo: WidgetRepo,  # noqa: F811
    sessions: AgentSessionRepo,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    _, owner = await _owner(maker)
    session_id, ctx, domain = await _chat(repo, sessions, owner, ())
    made = (await _save(repo, ctx, session_id, domain, name="checked")).widget
    for bad in (
        "UPDATE app.chat_widgets SET next_run_at = now(), schedule = NULL WHERE id = :id",
        "UPDATE app.chat_widgets SET schedule = '[1]' WHERE id = :id",
        "UPDATE app.chat_widgets SET schedule = jsonb_build_object('x', repeat('a', 2000))"
        " WHERE id = :id",
    ):
        with pytest.raises(IntegrityError):
            async with scoped_session(maker, ctx) as session:
                await session.execute(text(bad), {"id": made.id})


async def test_after_downtime_the_latest_passed_slot_runs_not_the_oldest(
    repo: WidgetRepo,  # noqa: F811
    sessions: AgentSessionRepo,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    _, owner = await _owner(maker)
    session_id, ctx, domain = await _chat(repo, sessions, owner, ())
    made = (await _save(repo, ctx, session_id, domain, name="twice-a-day")).widget
    spec = parse({"freq": "daily", "times": ["07:00", "09:00"]}, "UTC")
    # Set the evening before: the next slot is 07:00.
    evening = NOW.replace(hour=22, minute=0)
    await repo.set_schedule(ctx, session_id, made.id, spec, now=evening)
    seven = (evening + timedelta(days=1)).replace(hour=7, minute=0)
    # The box was down until 9:30: 9:00 is claimed (30 min late), not 7:00 (2.5 h late).
    got = await repo.claim_scheduled(owner, now=seven.replace(hour=9, minute=30), limit=50)
    assert [due for w, due in got if w.id == made.id] == [seven.replace(hour=9)]


async def test_the_tasks_page_lists_a_scheduled_widget_only_under_its_firewall(
    repo: WidgetRepo,  # noqa: F811
    sessions: AgentSessionRepo,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    pid, owner = await _owner(maker)
    session_id, health, domain = await _chat(repo, sessions, owner, ("health",))
    made = (await _save(repo, health, session_id, domain, name="walled-tasks")).widget
    plain = (await _save(repo, health, session_id, domain, name="unscheduled")).widget
    assert await repo.set_schedule(health, session_id, made.id, WEEKDAYS_7, now=NOW) is not None
    listed = {w.id: (title, agent) for w, title, agent in await repo.standing(owner)}
    assert made.id in listed and plain.id not in listed
    assert listed[made.id][1]  # the chat's agent, for opening it
    for other in (read_context(pid, ("general",)), UNSCOPED):
        assert made.id not in {w.id for w, _, _ in await repo.standing(other)}
