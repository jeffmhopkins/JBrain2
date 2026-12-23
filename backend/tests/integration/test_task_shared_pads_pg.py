"""A scheduled task's run and shared pads against real Postgres (docs/archive/SHARED_PADS_PLAN.md
S4, migration 0364): the run's lapsing grants, the task's own pad given to that run's chat
alone while the task has it on and for half an hour, and only the owner renaming or deleting
it. The isolation test CLAUDE.md rule 3 asks of the policy change."""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain.agent import chat_shares
from jbrain.agent.loop import ToolContext
from jbrain.agent.padtools import build_pad_handlers
from jbrain.agent.task_pads import TaskPads
from jbrain.auth import service
from jbrain.auth.repo import SqlAuthRepo
from jbrain.db.session import SessionContext, scoped_session
from jbrain.models.shared_pads import (
    OWNER,
    SharedPadRepo,
    jerv_pad_context,
    owner_pad_context,
    task_pad_name,
)
from jbrain.tasks.allowances import TaskAllowances
from jbrain.tasks.allowances import parse as parse_allowances
from tests.conftest import docker_available
from tests.integration.test_rls import database_url  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

repo = SharedPadRepo()


@pytest.fixture
async def maker(database_url: str) -> AsyncIterator[async_sessionmaker]:  # noqa: F811
    engine: AsyncEngine = create_async_engine(database_url, poolclass=NullPool)
    m = async_sessionmaker(engine, expire_on_commit=False)
    await service.rotate_owner_key(SqlAuthRepo(m))
    yield m
    async with scoped_session(m, SessionContext(principal_kind="owner", agent_role=OWNER)) as s:
        await s.execute(text("DELETE FROM app.shared_pads"))
        await s.execute(text("DELETE FROM app.tasks"))
    await engine.dispose()


@pytest.fixture
async def owner(maker: async_sessionmaker) -> SessionContext:
    async with scoped_session(maker, SessionContext(principal_kind="owner")) as s:
        pid = (
            await s.execute(
                text("SELECT id FROM app.principals WHERE kind = 'owner' AND revoked_at IS NULL")
            )
        ).scalar()
    return SessionContext(principal_id=str(pid), principal_kind="owner")


async def _chat(maker: async_sessionmaker, owner: SessionContext) -> uuid.UUID:
    async with scoped_session(maker, owner) as s:
        return (
            await s.execute(
                text(
                    "INSERT INTO app.agent_sessions"
                    " (id, principal_id, agent, domain_scopes, origin)"
                    " VALUES (gen_random_uuid(), CAST(:pid AS uuid), 'jerv', '{}', 'task')"
                    " RETURNING id"
                ),
                {"pid": owner.principal_id},
            )
        ).scalar_one()


async def _on(maker: async_sessionmaker, owner: SessionContext, *chats: uuid.UUID) -> None:
    async with scoped_session(maker, owner_pad_context(owner)) as s:
        for chat in chats:
            await repo.set_switch(s, chat, True)


async def _task(
    maker: async_sessionmaker,
    owner: SessionContext,
    allowances: dict[str, Any],
    agent: str = "jerv",
) -> uuid.UUID:
    async with scoped_session(maker, owner) as s:
        return (
            await s.execute(
                text(
                    "INSERT INTO app.tasks (principal_id, name, prompt, agent, allowances)"
                    " VALUES (CAST(:pid AS uuid), 'Morning briefing!', 'brief me', :agent,"
                    " CAST(:allow AS jsonb)) RETURNING id"
                ),
                {"pid": owner.principal_id, "allow": json.dumps(allowances), "agent": agent},
            )
        ).scalar_one()


async def _run(
    maker: async_sessionmaker,
    owner: SessionContext,
    task: uuid.UUID,
    chat: uuid.UUID,
    *,
    ago: int = 0,
) -> None:
    async with scoped_session(maker, owner) as s:
        await s.execute(
            text(
                "INSERT INTO app.task_runs (task_id, principal_id, session_id, started_at)"
                " VALUES (:t, CAST(:pid AS uuid), :c, now() - make_interval(mins => :ago))"
            ),
            {"t": task, "pid": owner.principal_id, "c": chat, "ago": ago},
        )


async def _sees(
    maker: async_sessionmaker, owner: SessionContext, chat: uuid.UUID, pad: Any
) -> bool:
    async with scoped_session(maker, jerv_pad_context(owner, chat)) as s:
        return await repo.get(s, pad) is not None


def _info(task: uuid.UUID, allowances: dict[str, Any]) -> Any:
    class Info:
        id = str(task)
        name = "Morning briefing!"
        agent = "jerv"
        timezone = None

    info = Info()
    info.allowances = parse_allowances(allowances)  # type: ignore[attr-defined]
    return info


async def test_a_task_pad_reaches_only_its_runs_chat_while_on_and_for_half_an_hour(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    task = await _task(maker, owner, {"task_pad": True})
    async with scoped_session(maker, owner_pad_context(owner)) as s:
        pad = (await repo.ensure_task_pad(s, task, "Morning briefing!")).id
        assert (await repo.ensure_task_pad(s, task, "x")).id == pad
    run_chat = await _chat(maker, owner)
    other = await _chat(maker, owner)
    stale = await _chat(maker, owner)
    await _run(maker, owner, task, run_chat)
    await _run(maker, owner, task, stale, ago=31)
    # Every chat's switch is on, so only the run, its window and the task's switch decide.
    assert not await _sees(maker, owner, run_chat, pad)
    await _on(maker, owner, run_chat, other, stale)
    assert await _sees(maker, owner, run_chat, pad)
    assert not await _sees(maker, owner, other, pad)
    assert not await _sees(maker, owner, stale, pad)
    async with scoped_session(maker, jerv_pad_context(owner, run_chat)) as s:
        assert await repo.write(s, pad, "ran once\n", writer=str(run_chat)) == 2
    # A grant row for a task's pad is still refused, whoever asks.
    async with scoped_session(maker, owner_pad_context(owner)) as s:
        with pytest.raises(Exception, match="(?i)not given to a chat"):
            await repo.set_grant(s, other, pad, "edit")
    # Off: no run reaches it, its text kept for when it is on again.
    async with scoped_session(maker, owner) as s:
        await s.execute(
            text("UPDATE app.tasks SET allowances = '{\"task_pad\": false}' WHERE id = :t"),
            {"t": task},
        )
    assert not await _sees(maker, owner, run_chat, pad)


async def test_a_run_writes_its_task_pad_but_only_the_owner_renames_or_deletes_it(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    task = await _task(maker, owner, {"task_pad": True})
    async with scoped_session(maker, owner_pad_context(owner)) as s:
        pad = (await repo.ensure_task_pad(s, task, "Morning briefing!")).id
    chat = await _chat(maker, owner)
    await _run(maker, owner, task, chat)
    await _on(maker, owner, chat)
    for name, deleted in (("Other", None), (None, True)):
        with pytest.raises(Exception, match="(?i)only by the owner"):
            async with scoped_session(maker, jerv_pad_context(owner, chat)) as s:
                await repo.change(s, pad, writer=str(chat), name=name, deleted=deleted)
    async with scoped_session(maker, owner_pad_context(owner)) as s:
        assert await repo.change(s, pad, writer=OWNER, name="Briefing notes")
        # Never among the chats' pads, and never counted in their twelve.
        assert [p.id for p in await repo.list(s)] == []
        assert [p.id for p in await repo.list(s, tasks=True)] == [pad]


async def test_a_runs_grants_lapse_and_the_owners_own_pick_does_not(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    chat = await _chat(maker, owner)
    async with scoped_session(maker, owner_pad_context(owner)) as s:
        pad = await repo.create(s, "House projects", "roof\n", writer=OWNER)
        await repo.set_switch(s, chat, True)
        await repo.set_grant(s, chat, pad, "edit", seconds=60)
    assert await _sees(maker, owner, chat, pad)
    async with scoped_session(maker, owner_pad_context(owner)) as s:
        await s.execute(
            text("UPDATE app.shared_pad_grants SET expires_at = now() - interval '1 second'")
        )
    assert not await _sees(maker, owner, chat, pad)
    async with scoped_session(maker, owner_pad_context(owner)) as s:
        assert await repo.grants(s, chat) == {}
        assert [c.id for c in await repo.chats(s, pad)] == []
        # The owner's own pick replaces the lapsed one and never lapses.
        await repo.set_grant(s, chat, pad, "read")
    assert await _sees(maker, owner, chat, pad)


async def test_a_run_opens_its_pads_uses_shared_task_and_closes_its_switch(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    async with scoped_session(maker, owner_pad_context(owner)) as s:
        house = await repo.create(s, "House projects", "roof\n", writer=OWNER)
        gifts = await repo.create(s, "Gift ideas", "kite\n", writer=OWNER)
        gone = await repo.create(s, "Old", "x\n", writer=OWNER)
        await repo.change(s, gone, writer=OWNER, deleted=True)
    allow = {
        "task_pad": True,
        "shared_pads": {str(house): "read", str(gifts): "edit", str(gone): "edit"},
    }
    task = await _task(maker, owner, allow)
    chat = await _chat(maker, owner)
    await _run(maker, owner, task, chat)
    pads = TaskPads(maker)
    opened = await pads.open(owner, _info(task, allow), str(chat))
    assert opened is not None
    granted, brief = opened
    assert "shared:task is this task's own pad" in brief
    assert "- House projects · Read" in brief and "Old" not in brief
    assert "makes no new one" in brief
    tools = build_pad_handlers(maker)
    ctx = ToolContext(session=owner, scopes=(), agent_session_id=str(chat), shared_pads=granted)
    wrote = await tools["pad_write"](
        {"name": "shared:task", "content": "did the roof\n", "append": True}, ctx
    )
    assert "now version 2" in str(wrote)
    assert "did the roof" in str(await tools["pad_read"]({"name": "shared:task"}, ctx))
    refused = await tools["pad_edit"](
        {"name": "shared:House projects", "edits": [{"find": "roof", "replace": "r"}]}, ctx
    )
    assert "Read on shared pad House projects" in str(refused)
    assert "only the owner can" in str(await tools["pad_delete"]({"name": "shared:task"}, ctx))
    renamed = await tools["shared_pads"]({"action": "rename", "pad": "task", "to": "x"}, ctx)
    assert "only the owner can" in str(renamed)
    # Edit lets a run change a pad's text, never delete, rename or make one.
    gift = {"name": "shared:Gift ideas", "content": "kite, yoyo\n", "append": True}
    assert "now version 2" in str(await tools["pad_write"](gift, ctx))
    for refused in (
        await tools["pad_delete"]({"name": "shared:Gift ideas"}, ctx),
        await tools["shared_pads"]({"action": "rename", "pad": "Gift ideas", "to": "x"}, ctx),
    ):
        assert "A task's run doesn't" in str(refused)
    made = await tools["pad_write"]({"name": "shared:Brand new", "content": "x\n"}, ctx)
    assert "makes no shared pads" in str(made).lower() or "run makes no" in str(made)
    await pads.close(owner, str(chat))
    async with scoped_session(maker, owner_pad_context(owner)) as s:
        assert await repo.switch(s, chat) is False
        own = await repo.task_pad(s, task)
    assert own is not None and own.name == task_pad_name("Morning briefing!")
    assert own.name == "Morning briefing"


async def test_a_task_that_uses_no_pads_opens_none(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    task = await _task(maker, owner, {})
    chat = await _chat(maker, owner)
    assert await TaskPads(maker).open(owner, _info(task, {}), str(chat)) is None
    assert TaskAllowances().hidden_tools() >= {"shared_pads"}


async def test_a_task_pad_is_refused_to_another_tasks_run_a_curators_and_once_deleted(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    mine = await _task(maker, owner, {"task_pad": True})
    theirs = await _task(maker, owner, {"task_pad": True})
    curated = await _task(maker, owner, {"task_pad": True}, agent="curator")
    async with scoped_session(maker, owner_pad_context(owner)) as s:
        pad = (await repo.ensure_task_pad(s, mine, "Mine")).id
        cur = (await repo.ensure_task_pad(s, curated, "Curated")).id
    run_theirs = await _chat(maker, owner)
    run_cur = await _chat(maker, owner)
    run_mine = await _chat(maker, owner)
    await _run(maker, owner, theirs, run_theirs)
    await _run(maker, owner, curated, run_cur)
    await _run(maker, owner, mine, run_mine)
    await _on(maker, owner, run_theirs, run_cur, run_mine)
    assert not await _sees(maker, owner, run_theirs, pad)
    assert not await _sees(maker, owner, run_cur, cur)
    assert await _sees(maker, owner, run_mine, pad)
    # Only the owner deletes it, and then no run reaches it; saving the task brings it back.
    async with scoped_session(maker, owner_pad_context(owner)) as s:
        await repo.change(s, pad, writer=OWNER, deleted=True)
    assert not await _sees(maker, owner, run_mine, pad)
    async with scoped_session(maker, owner_pad_context(owner)) as s:
        back = await repo.ensure_task_pad(s, mine, "Mine")
    assert back.id == pad and back.deleted_at is None
    assert await _sees(maker, owner, run_mine, pad)


async def test_a_live_runs_chat_makes_no_pads_and_a_lapsed_edit_grant_writes_nothing(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    task = await _task(maker, owner, {})
    chat, later = await _chat(maker, owner), await _chat(maker, owner)
    await _run(maker, owner, task, chat)
    await _run(maker, owner, task, later, ago=31)
    async with scoped_session(maker, owner_pad_context(owner)) as s:
        pad = await repo.create(s, "House projects", "roof\n", writer=OWNER)
        await repo.set_switch(s, chat, True)
        await repo.set_switch(s, later, True)
        await repo.set_grant(s, chat, pad, "edit", seconds=60)
    with pytest.raises(Exception, match="(?i)makes no shared pads"):
        async with scoped_session(maker, jerv_pad_context(owner, chat)) as s:
            await repo.create(s, "Mine", "x\n", writer=str(chat))
    # Past its run's half hour, a task's chat the owner carries on in is an ordinary chat.
    async with scoped_session(maker, jerv_pad_context(owner, later)) as s:
        assert await repo.create(s, "Mine", "x\n", writer=str(later))
    async with scoped_session(maker, owner_pad_context(owner)) as s:
        await s.execute(
            text("UPDATE app.shared_pad_grants SET expires_at = now() - interval '1 second'")
        )
    with pytest.raises(Exception):  # noqa: B017 — refused, as for a pad never given
        async with scoped_session(maker, jerv_pad_context(owner, chat)) as s:
            await repo.write(s, pad, "gone\n", writer=str(chat))


async def test_a_chat_that_ever_had_pads_says_so_when_shared(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    chat, never = await _chat(maker, owner), await _chat(maker, owner)
    await _on(maker, owner, chat)
    async with scoped_session(maker, owner_pad_context(owner)) as s:
        await repo.set_switch(s, chat, False)
    assert await chat_shares.share_sensitivity(maker, owner, str(chat)) == ["shared pads"]
    assert await chat_shares.share_sensitivity(maker, owner, str(never)) == []
    # Nothing but the switch sets or clears it.
    async with scoped_session(maker, owner) as s:
        await s.execute(
            text("UPDATE app.agent_sessions SET shared_pads_at = NULL WHERE id = :c"), {"c": chat}
        )
    assert await chat_shares.share_sensitivity(maker, owner, str(chat)) == ["shared pads"]


async def test_closing_a_run_ends_its_switch_and_drops_its_lapsing_grants(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    async with scoped_session(maker, owner_pad_context(owner)) as s:
        house = await repo.create(s, "House projects", "roof\n", writer=OWNER)
    allow = {"task_pad": True, "shared_pads": {str(house): "edit"}}
    task = await _task(maker, owner, allow)
    chat = await _chat(maker, owner)
    await _run(maker, owner, task, chat)
    pads = TaskPads(maker)
    assert await pads.open(owner, _info(task, allow), str(chat)) is not None
    async with scoped_session(maker, owner_pad_context(owner)) as s:
        own = await repo.task_pad(s, task)
    assert own is not None and await _sees(maker, owner, chat, own.id)
    await pads.close(owner, str(chat))
    # The switch is off, so the task's own pad is closed too, inside its half hour.
    assert not await _sees(maker, owner, chat, own.id)
    assert not await _sees(maker, owner, chat, house)
    async with scoped_session(maker, owner_pad_context(owner)) as s:
        left = await s.execute(
            text("SELECT count(*) FROM app.shared_pad_grants WHERE agent_session_id = :c"),
            {"c": chat},
        )
    assert left.scalar() == 0
