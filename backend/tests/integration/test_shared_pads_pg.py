"""Migration 0356 against real Postgres: shared pads are reached only by a context that says who
is asking (the mandatory RLS isolation test, rule 3). The owner's own routes see every pad; a
Jerv chat sees only the pads it holds a grant on while it may; every other context, owner or
not, sees none and writes none."""

import dataclasses
import uuid
from collections.abc import AsyncIterator
from typing import Any, cast

import pytest
from sqlalchemy import CursorResult, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain.agent.jmolt_night import jmolt_run_context
from jbrain.auth import service
from jbrain.auth.repo import SqlAuthRepo
from jbrain.db.session import SessionContext, scoped_session
from jbrain.models.shared_pads import (
    MAX_PADS,
    MAX_VERSIONS,
    OWNER,
    SharedPadError,
    SharedPadNotFound,
    SharedPadRepo,
    jerv_pad_context,
    owner_pad_context,
)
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


async def _chat(
    maker: async_sessionmaker,
    owner: SessionContext,
    *,
    agent: str = "jerv",
    scopes: tuple[str, ...] = (),
) -> Any:
    async with scoped_session(maker, owner) as s:
        return (
            await s.execute(
                text(
                    "INSERT INTO app.agent_sessions"
                    " (id, principal_id, agent, domain_scopes, origin)"
                    " VALUES (gen_random_uuid(), CAST(:pid AS uuid), :agent, :scopes, 'pwa')"
                    " RETURNING id"
                ),
                {"pid": owner.principal_id, "agent": agent, "scopes": list(scopes)},
            )
        ).scalar()


async def _pad(maker: async_sessionmaker, owner: SessionContext, name: str, body: str) -> Any:
    async with scoped_session(maker, owner_pad_context(owner)) as s:
        return await repo.create(s, name, body, writer=OWNER)


async def _allow(
    maker: async_sessionmaker, owner: SessionContext, chat: Any, pad: Any, mode: Any
) -> None:
    async with scoped_session(maker, owner_pad_context(owner)) as s:
        await repo.set_switch(s, chat, True)
        await repo.set_grant(s, chat, pad, mode)


async def _visible(maker: async_sessionmaker, ctx: SessionContext) -> int:
    async with scoped_session(maker, ctx) as s:
        return (await s.execute(text("SELECT count(*) FROM app.shared_pads"))).scalar_one()


async def test_the_owner_routes_write_version_restore_rename_and_delete(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    pad = await _pad(maker, owner, "House projects", "# House\n")
    async with scoped_session(maker, owner_pad_context(owner)) as s:
        assert await repo.write(s, pad, "# House\nroof\n", writer=OWNER, expect=1) == 2
        with pytest.raises(SharedPadError, match="changed since version 1"):
            await repo.write(s, pad, "x", writer=OWNER, expect=1)
        assert await repo.restore(s, pad, 1, writer=OWNER) == 3
        assert await repo.body(s, pad) == "# House\n"
        assert await repo.change(s, pad, writer=OWNER, name="Home  projects") == 4
        assert await repo.change(s, pad, writer=OWNER, top_lines=3) == 5
        with pytest.raises(SharedPadError, match="0 to 40"):
            await repo.change(s, pad, writer=OWNER, top_lines=41)
        got = await repo.get(s, pad)
        assert got is not None
        assert (got.name, got.top_lines, got.version, got.last_kind) == (
            "Home projects",
            3,
            5,
            "top",
        )
        assert [v.kind for v in await repo.history(s, pad)] == [
            "top",
            "rename",
            "restore",
            "edit",
            "create",
        ]
        assert await repo.change(s, pad, writer=OWNER, deleted=True) == 6
        assert await repo.list(s) == []
        assert [p.id for p in await repo.list(s, deleted=True)] == [pad]
        await repo.change(s, pad, writer=OWNER, deleted=False)
        assert [p.name for p in await repo.list(s)] == ["Home projects"]
        assert (await repo.by_name(s, "home PROJECTS")) is not None


async def test_names_sizes_versions_and_the_cap(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    pad = await _pad(maker, owner, "Gift ideas", "")
    with pytest.raises(SharedPadError, match="already exists"):
        await _pad(maker, owner, "gift IDEAS", "")
    with pytest.raises(SharedPadError, match="letters, digits"):
        await _pad(maker, owner, "-bad", "")
    with pytest.raises(SharedPadError, match="at most 64 KB"):
        await _pad(maker, owner, "Big", "x" * 64_001)
    async with scoped_session(maker, owner_pad_context(owner)) as s:
        for n in range(MAX_VERSIONS + 5):
            await repo.write(s, pad, f"v{n}", writer=OWNER)
        kept = await repo.history(s, pad)
    assert len(kept) == MAX_VERSIONS
    assert kept[0].version == MAX_VERSIONS + 6
    for n in range(MAX_PADS - 1):
        await _pad(maker, owner, f"Pad {n}", "")
    with pytest.raises(SharedPadError, match="already 12"):
        await _pad(maker, owner, "One too many", "")
    async with scoped_session(maker, owner) as s:
        task = (
            await s.execute(
                text(
                    "INSERT INTO app.tasks (principal_id, prompt) VALUES (CAST(:p AS uuid), 'x')"
                    " RETURNING id"
                ),
                {"p": owner.principal_id},
            )
        ).scalar()
    async with scoped_session(maker, owner_pad_context(owner)) as s:
        task_pad = await repo.create(s, "One too many", "", writer=OWNER, task_id=task)
        assert task_pad not in [p.id for p in await repo.list(s)]
        assert [p.id for p in await repo.list(s, tasks=True)] == [task_pad]
    chat = await _chat(maker, owner)
    with pytest.raises(SharedPadError, match="not given to a chat"):
        await _allow(maker, owner, chat, task_pad, "edit")


async def test_no_context_but_the_owner_routes_and_a_granted_chat_sees_a_pad(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    await _pad(maker, owner, "House projects", "secret")
    chat = await _chat(maker, owner)
    assert await _visible(maker, owner_pad_context(owner)) == 1
    for ctx in (
        owner,
        dataclasses.replace(owner, agent_role="helper", agent_session_id=str(chat)),
        dataclasses.replace(owner, agent_role="curator", agent_session_id=str(chat)),
        SessionContext(principal_kind="capability_token", agent_role="owner"),
        dataclasses.replace(jmolt_run_context(owner.principal_id), agent_role="owner"),
        jerv_pad_context(owner, chat),
    ):
        assert await _visible(maker, ctx) == 0, ctx
        with pytest.raises(DBAPIError):
            async with scoped_session(maker, ctx) as s:
                await s.execute(text("INSERT INTO app.shared_pads (name) VALUES ('Sneaky')"))


async def test_a_chat_reads_and_writes_only_as_its_grant_allows(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    house = await _pad(maker, owner, "House projects", "roof\n")
    gifts = await _pad(maker, owner, "Gift ideas", "socks\n")
    chat, other = await _chat(maker, owner), await _chat(maker, owner)
    await _allow(maker, owner, chat, house, "edit")
    await _allow(maker, owner, chat, gifts, "read")
    jerv = jerv_pad_context(owner, chat)
    async with scoped_session(maker, jerv) as s:
        assert {p.name for p in await repo.list(s)} == {"House projects", "Gift ideas"}
        assert await repo.grants(s, chat) == {house: "edit", gifts: "read"}
        assert await repo.write(s, house, "roof\ngutters\n", writer=str(chat)) == 2
    with pytest.raises(DBAPIError):
        async with scoped_session(maker, jerv) as s:
            await repo.write(s, gifts, "nothing", writer=str(chat))
    async with scoped_session(maker, jerv_pad_context(owner, other)) as s:
        assert await repo.list(s) == []
        assert await repo.grants(s, chat) == {}
    # A grant is the owner's to write, and so is turning pads on.
    for sql in (
        "UPDATE app.shared_pad_grants SET mode = 'edit'",
        "DELETE FROM app.shared_pad_grants",
    ):
        async with scoped_session(maker, jerv) as s:
            await s.execute(text(sql))
        assert (await _grants_of(maker, owner, chat)) == {house: "edit", gifts: "read"}
    with pytest.raises(DBAPIError):
        async with scoped_session(maker, jerv) as s:
            await s.execute(
                text(
                    "INSERT INTO app.shared_pad_grants (agent_session_id, pad_id, mode)"
                    " VALUES (:c, :p, 'edit')"
                ),
                {"c": other, "p": house},
            )
    for ctx in (jerv, owner):
        with pytest.raises(SharedPadError, match="Only the owner"):
            async with scoped_session(maker, ctx) as s:
                await repo.set_switch(s, other, True)
    # Switched off, deleted, or moved past `general`, the grant reaches nothing.
    async with scoped_session(maker, owner_pad_context(owner)) as s:
        await repo.change(s, gifts, writer=OWNER, deleted=True)
    async with scoped_session(maker, jerv) as s:
        assert [p.name for p in await repo.list(s)] == ["House projects"]
    async with scoped_session(maker, owner) as s:
        await s.execute(
            text("UPDATE app.agent_sessions SET domain_scopes = '{health}' WHERE id = :c"),
            {"c": chat},
        )
    assert await _visible(maker, jerv) == 0
    async with scoped_session(maker, owner) as s:
        await s.execute(
            text("UPDATE app.agent_sessions SET domain_scopes = '{general}' WHERE id = :c"),
            {"c": chat},
        )
    assert await _visible(maker, jerv) == 1
    async with scoped_session(maker, owner_pad_context(owner)) as s:
        await repo.set_switch(s, chat, False)
    assert await _visible(maker, jerv) == 0


async def _grants_of(maker: async_sessionmaker, owner: SessionContext, chat: Any) -> dict:
    async with scoped_session(maker, owner_pad_context(owner)) as s:
        return await repo.grants(s, chat)


async def test_only_a_root_jerv_chat_without_a_link_may_switch_pads_on(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    curator = await _chat(maker, owner, agent="curator")
    health = await _chat(maker, owner, scopes=("health",))
    for chat in (curator, health):
        with pytest.raises(SharedPadError, match="may not use shared pads"):
            async with scoped_session(maker, owner_pad_context(owner)) as s:
                await repo.set_switch(s, chat, True)
    shared, on = await _chat(maker, owner), await _chat(maker, owner)
    link = (
        "INSERT INTO app.chat_share_links (token_hash, session_id, principal_id)"
        " VALUES (:h, :c, CAST(:p AS uuid))"
    )
    async with scoped_session(maker, owner) as s:
        await s.execute(text(link), {"h": uuid.uuid4().hex, "c": shared, "p": owner.principal_id})
    with pytest.raises(SharedPadError, match="may not use shared pads"):
        async with scoped_session(maker, owner_pad_context(owner)) as s:
            await repo.set_switch(s, shared, True)
    async with scoped_session(maker, owner_pad_context(owner)) as s:
        await repo.set_switch(s, on, True)
        assert await repo.switch(s, on) is True
    with pytest.raises(DBAPIError, match="before sharing it"):
        async with scoped_session(maker, owner) as s:
            await s.execute(text(link), {"h": uuid.uuid4().hex, "c": on, "p": owner.principal_id})


async def test_jerv_makes_a_pad_only_for_a_chat_with_pads_on_and_gets_edit_on_it(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    chat, off = await _chat(maker, owner), await _chat(maker, owner)
    async with scoped_session(maker, owner_pad_context(owner)) as s:
        await repo.set_switch(s, chat, True)
    async with scoped_session(maker, jerv_pad_context(owner, chat)) as s:
        pad = await repo.create(s, "Garden 2027", "# Beds\n", writer=str(chat))
        assert await repo.grants(s, chat) == {pad: "edit"}
        (first,) = await repo.history(s, pad)
        assert (first.writer, first.kind) == (str(chat), "create")
    with pytest.raises(SharedPadError, match="may not make shared pads"):
        async with scoped_session(maker, jerv_pad_context(owner, off)) as s:
            await repo.create(s, "Nope", "", writer=str(off))
    with pytest.raises(SharedPadError, match="already exists"):
        async with scoped_session(maker, jerv_pad_context(owner, chat)) as s:
            await repo.create(s, "garden 2027", "", writer=str(chat))
    for ctx in (owner, dataclasses.replace(owner, agent_role="helper", agent_session_id=str(chat))):
        with pytest.raises(DBAPIError):
            async with scoped_session(maker, ctx) as s:
                await s.execute(text("SELECT app.shared_pad_create('Sneaky', '')"))
    async with scoped_session(maker, owner_pad_context(owner)) as s:
        assert [c.id for c in await repo.chats(s, pad)] == [chat]


async def test_no_chat_deletes_a_row_forges_a_writer_or_mark_or_rewinds_a_pad(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    house = await _pad(maker, owner, "House projects", "roof\n")
    gifts = await _pad(maker, owner, "Gift ideas", "socks\n")
    chat = await _chat(maker, owner)
    await _allow(maker, owner, chat, house, "edit")
    await _allow(maker, owner, chat, gifts, "read")
    jerv = jerv_pad_context(owner, chat)
    for pad in (house, gifts):
        async with scoped_session(maker, jerv) as s:
            for sql in (
                "DELETE FROM app.shared_pad_versions WHERE pad_id = :p",
                "DELETE FROM app.shared_pads WHERE id = :p",
            ):
                gone = await s.execute(text(sql), {"p": pad})
                assert cast(CursorResult[Any], gone).rowcount == 0
    assert await _visible(maker, owner_pad_context(owner)) == 2
    for writer in (OWNER, str(uuid.uuid4())):
        with pytest.raises(DBAPIError, match="names the chat"):
            async with scoped_session(maker, jerv) as s:
                await repo.write(s, house, "forged", writer=writer)
    with pytest.raises(DBAPIError, match="one version at a time"):
        async with scoped_session(maker, jerv) as s:
            await s.execute(
                text("UPDATE app.shared_pads SET version = 1 WHERE id = :p"), {"p": house}
            )
    # A change that leaves the text alone keeps its marks (migration 0360).
    with pytest.raises(DBAPIError, match="set by the box"):
        async with scoped_session(maker, jerv) as s:
            await repo.write(
                s, house, None, writer=str(chat), kind="rename", name="Roof", marks=[{"x": 1}]
            )
    async with scoped_session(maker, jerv) as s:
        await repo.write(s, house, "roof\ngutters\n", writer=str(chat))
        cleared = await s.execute(
            text("UPDATE app.shared_pad_versions SET marks = '[]' WHERE pad_id = :p"),
            {"p": house},
        )
        assert cast(CursorResult[Any], cleared).rowcount == 0
    async with scoped_session(maker, owner_pad_context(owner)) as s:
        # A rename keeps the text as it stands, written in the same lock.
        await repo.change(s, house, writer=OWNER, name="Home")
        assert await repo.body(s, house) == "roof\ngutters\n"
        assert await repo.change(s, house, writer=OWNER, name="Home") is None
        assert await repo.change(s, house, writer=OWNER, deleted=False) is None


async def test_a_live_link_cant_be_moved_onto_a_chat_with_pads_on(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    shared, on = await _chat(maker, owner), await _chat(maker, owner)
    async with scoped_session(maker, owner) as s:
        await s.execute(
            text(
                "INSERT INTO app.chat_share_links (token_hash, session_id, principal_id)"
                " VALUES (:h, :c, CAST(:p AS uuid))"
            ),
            {"h": uuid.uuid4().hex, "c": shared, "p": owner.principal_id},
        )
    async with scoped_session(maker, owner_pad_context(owner)) as s:
        await repo.set_switch(s, on, True)
    with pytest.raises(DBAPIError, match="before sharing it"):
        async with scoped_session(maker, owner) as s:
            await s.execute(
                text("UPDATE app.chat_share_links SET session_id = :on WHERE session_id = :c"),
                {"on": on, "c": shared},
            )


async def test_every_change_is_its_version_and_jerv_deletes_but_never_undeletes(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    pad = await _pad(maker, owner, "House projects", "roof\n")
    chat = await _chat(maker, owner)
    await _allow(maker, owner, chat, pad, "edit")
    jerv = jerv_pad_context(owner, str(chat).upper())
    with pytest.raises(DBAPIError, match="changed without a version"):
        async with scoped_session(maker, jerv) as s:
            await s.execute(
                text(
                    "UPDATE app.shared_pads SET body = 'silent', version = version + 1"
                    " WHERE id = :p"
                ),
                {"p": pad},
            )
    with pytest.raises(DBAPIError, match="own change"):
        async with scoped_session(maker, jerv) as s:
            await s.execute(
                text(
                    "UPDATE app.shared_pads SET body = 'real', version = version + 1 WHERE id = :p"
                ),
                {"p": pad},
            )
            await s.execute(
                text(
                    "INSERT INTO app.shared_pad_versions (pad_id, version, body, writer, kind)"
                    " VALUES (:p, 2, 'fake', :w, 'edit')"
                ),
                {"p": pad, "w": str(chat)},
            )
    async with scoped_session(maker, jerv) as s:
        assert await repo.change(s, pad, writer=str(chat), deleted=True) == 2
    assert await _visible(maker, jerv) == 0
    with pytest.raises(SharedPadNotFound):
        async with scoped_session(maker, jerv) as s:
            await repo.change(s, pad, writer=str(chat), deleted=False)
    async with scoped_session(maker, owner_pad_context(owner)) as s:
        (gone,) = await repo.list(s, deleted=True)
        assert (gone.last_writer, gone.last_kind) == (str(chat), "delete")


async def test_a_switch_and_a_link_at_the_same_moment_cant_both_land(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    import asyncio

    chat = await _chat(maker, owner)
    switched = asyncio.Event()

    async def switch_on() -> None:
        async with scoped_session(maker, owner_pad_context(owner)) as s:
            await repo.set_switch(s, chat, True)
            switched.set()
            await asyncio.sleep(0.5)

    async def share() -> None:
        await switched.wait()
        async with scoped_session(maker, owner) as s:
            await s.execute(
                text(
                    "INSERT INTO app.chat_share_links (token_hash, session_id, principal_id)"
                    " VALUES (:h, :c, CAST(:p AS uuid))"
                ),
                {"h": uuid.uuid4().hex, "c": chat, "p": owner.principal_id},
            )

    results = await asyncio.gather(switch_on(), share(), return_exceptions=True)
    assert results[0] is None
    assert isinstance(results[1], DBAPIError) and "before sharing it" in str(results[1])


async def test_history_names_the_chats_that_wrote_by_title(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    chat = await _chat(maker, owner)
    async with scoped_session(maker, owner) as s:
        await s.execute(
            text("UPDATE app.agent_sessions SET title = 'Roof repair quotes' WHERE id = :id"),
            {"id": chat},
        )
    async with scoped_session(maker, owner_pad_context(owner)) as s:
        titles = await repo.writer_titles(s, [str(chat), OWNER, str(uuid.uuid4()), "task:x"])
    assert titles == {str(chat): "Roof repair quotes"}


async def test_the_owner_undoes_one_version_and_later_changes_and_marks_stay(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    pad = await _pad(maker, owner, "House projects", "roof\n")
    mark = {"from": 2, "to": 2, "at": "2026-12-22"}
    async with scoped_session(maker, owner_pad_context(owner)) as s:
        assert await repo.write(s, pad, "roof\nguards\n", writer=OWNER, marks=[mark]) == 2
        assert await repo.write(s, pad, "roof\nguards\nkitchen\n", writer=OWNER) == 3
        assert await repo.write(s, pad, "plan\nroof\nguards\nkitchen\n", writer=OWNER) == 4
        assert await repo.undo(s, pad, 3, writer=OWNER) == 5
        now = await repo.text(s, pad)
    assert now is not None
    assert now.body == "plan\nroof\nguards\n"
    assert [(m["from"], m["to"]) for m in now.marks] == [(3, 3)]
