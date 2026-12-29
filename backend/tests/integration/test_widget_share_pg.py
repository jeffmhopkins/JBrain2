"""Migration 0429 against real Postgres: a widget share link reads its one library item, in RLS.

The new table's isolation test (CLAUDE.md rule 3). A visitor runs under `widget_share_context`,
a non-owner, empty-scope principal pinned to one link id. `widget_library_share` is the only
grant it earns: the pinned, unrevoked link's item and no other, and only a `general` one, so a
link row pointing at a health item (which `mint_share` never writes) still reads nothing. It
writes nowhere, and removing the item from the library takes its links with it.
"""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker

from jbrain.agent import widget_shares
from jbrain.agent.widgetlibrary import LibraryRepo
from jbrain.auth import keys
from jbrain.db.session import SessionContext, scoped_session, widget_share_context
from tests.conftest import docker_available
from tests.integration.test_rls import database_url  # noqa: F401
from tests.integration.test_turn_attachments_rls import (  # noqa: F401
    _owner_principal,
    maker,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]


async def _owner(maker: async_sessionmaker) -> SessionContext:  # noqa: F811
    return SessionContext(principal_id=await _owner_principal(maker), principal_kind="owner")


async def _item(maker: async_sessionmaker, owner: SessionContext, domain: str = "general") -> str:  # noqa: F811
    item_id = str(uuid.uuid4())
    async with scoped_session(maker, owner) as s:
        await s.execute(
            text(
                "INSERT INTO app.widget_library (id, domain_code, name, title, code)"
                " VALUES (cast(:id AS uuid), :d, :n, 'Countdown', 'print(1)')"
            ),
            {"id": item_id, "d": domain, "n": f"w-{item_id[:8]}"},
        )
    return item_id


async def _visible(maker: async_sessionmaker, link_id: str) -> set[str]:  # noqa: F811
    async with scoped_session(maker, widget_share_context(link_id)) as s:
        rows = (await s.execute(text("SELECT id FROM app.widget_library"))).all()
    return {str(r.id) for r in rows}


async def test_a_link_reads_only_its_item(maker: async_sessionmaker) -> None:  # noqa: F811
    owner = await _owner(maker)
    repo = LibraryRepo(maker)
    a = await repo.get(owner, await _item(maker, owner))
    b = await _item(maker, owner)
    assert a is not None
    secret, link = await widget_shares.mint_share(maker, owner, a)

    resolved = await widget_shares.resolve_share(maker, secret, count_view=True)
    assert resolved is not None and resolved.id == link.id and resolved.item_id == a.id
    assert await _visible(maker, link.id) == {a.id}
    assert await repo.get(widget_share_context(link.id), b) is None
    got = await repo.get(widget_share_context(link.id), a.id)
    assert got is not None and got.title == "Countdown"
    # The open was counted; the owner's list shows it, and no secret.
    [listed] = await widget_shares.list_shares(maker, owner, a.id)
    assert listed.view_count == 1


async def test_revoked_empty_pin_and_unknown_tokens_read_nothing(
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    owner = await _owner(maker)
    item = await LibraryRepo(maker).get(owner, await _item(maker, owner))
    assert item is not None
    secret, link = await widget_shares.mint_share(maker, owner, item)
    assert await _visible(maker, "") == set()
    assert await widget_shares.resolve_share(maker, "not-a-token") is None
    assert await widget_shares.revoke_share(maker, owner, link.id) is True
    assert await widget_shares.revoke_share(maker, owner, link.id) is False
    assert await widget_shares.resolve_share(maker, secret) is None
    assert await _visible(maker, link.id) == set()
    assert await widget_shares.list_shares(maker, owner, item.id) == []


async def test_a_link_to_a_firewalled_item_reads_nothing(maker: async_sessionmaker) -> None:  # noqa: F811
    owner = await _owner(maker)
    health = await _item(maker, owner, "health")
    # Written by hand: `mint_share` refuses it, and the policy must hold even if it didn't.
    async with scoped_session(maker, owner) as s:
        link_id = (
            await s.execute(
                text(
                    "INSERT INTO app.widget_share_links (token_hash, item_id, principal_id)"
                    " VALUES (:h, cast(:i AS uuid), cast(:p AS uuid)) RETURNING id"
                ),
                {"h": keys.hash_token("x" + health), "i": health, "p": owner.principal_id},
            )
        ).scalar_one()
    assert await _visible(maker, str(link_id)) == set()


async def test_the_share_context_writes_nowhere_and_sees_nothing_else(
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    owner = await _owner(maker)
    item = await LibraryRepo(maker).get(owner, await _item(maker, owner))
    assert item is not None
    _, link = await widget_shares.mint_share(maker, owner, item)
    pinned = widget_share_context(link.id)
    async with scoped_session(maker, pinned) as s:
        for table in ("app.chat_widgets", "app.agent_sessions", "app.notes", "app.mc_share_links"):
            n = (await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one()
            assert n == 0, f"a widget share must not read {table}"
        changed = await s.execute(
            text("UPDATE app.widget_library SET title = 'pwned' WHERE id = cast(:i AS uuid)"),
            {"i": item.id},
        )
        assert changed.rowcount == 0  # type: ignore[attr-defined]
        changed = await s.execute(text("UPDATE app.widget_share_links SET revoked_at = NULL"))
        assert changed.rowcount == 0  # type: ignore[attr-defined]
    with pytest.raises(DBAPIError):
        async with scoped_session(maker, pinned) as s:
            await s.execute(
                text(
                    "INSERT INTO app.widget_share_links (token_hash, item_id, principal_id)"
                    " VALUES (:h, cast(:i AS uuid), cast(:p AS uuid))"
                ),
                {"h": uuid.uuid4().hex, "i": item.id, "p": owner.principal_id},
            )


async def test_removing_the_item_takes_its_links(maker: async_sessionmaker) -> None:  # noqa: F811
    owner = await _owner(maker)
    repo = LibraryRepo(maker)
    item = await repo.get(owner, await _item(maker, owner))
    assert item is not None
    secret, _ = await widget_shares.mint_share(maker, owner, item)
    assert await repo.remove(owner, item.id) is True
    assert await widget_shares.resolve_share(maker, secret) is None
    assert all(link.item_id != item.id for link in await widget_shares.list_shares(maker, owner))
