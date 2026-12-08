"""The intake store against real Postgres: an intake is kept between messages, a week-old one is
gone, and no principal but the owner reads or writes one (CLAUDE.md rule 3)."""

from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain.db.session import SessionContext, scoped_session
from jbrain.rpg.intake import SqlIntakes
from tests.conftest import docker_available
from tests.integration.test_growbot_rls import NON_OWNERS
from tests.integration.test_rls import OWNER, database_url  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

SYSTEM_OWNER = SessionContext(principal_kind="owner")
TALK = [{"role": "owner", "text": "A pilot"}, {"role": "jerv", "text": "Why\x00 run?"}]


@pytest.fixture
async def maker(database_url: str) -> AsyncIterator[async_sessionmaker]:  # noqa: F811
    engine: AsyncEngine = create_async_engine(database_url, poolclass=NullPool)
    made = async_sessionmaker(engine, expire_on_commit=False)
    async with scoped_session(made, SYSTEM_OWNER) as session:
        await session.execute(text("DELETE FROM app.rpg_intakes"))
    yield made
    await engine.dispose()


async def test_an_intake_is_kept_between_messages(maker: async_sessionmaker) -> None:
    intakes = SqlIntakes(maker)
    number = await intakes.add(OWNER, setting="kestrel_reach", messages=TALK, proposal=None)
    got = await intakes.get(OWNER, number)
    assert got is not None and got.setting == "kestrel_reach" and got.proposal is None
    # jsonb takes no NUL: the store drops it.
    assert got.messages[1]["text"] == "Why run?"
    assert await intakes.save(OWNER, number, messages=TALK * 2, proposal={"name": "Rook"})
    got = await intakes.get(OWNER, number)
    assert got is not None and len(got.messages) == 4 and got.proposal == {"name": "Rook"}
    assert await intakes.delete(OWNER, number)
    assert await intakes.get(OWNER, number) is None
    assert not await intakes.delete(OWNER, number)


async def test_only_one_accept_claims_an_intake(maker: async_sessionmaker) -> None:
    intakes = SqlIntakes(maker)
    number = await intakes.add(OWNER, setting="kestrel_reach", messages=TALK, proposal={"a": 1})
    for ctx in NON_OWNERS:
        assert await intakes.claim(ctx, number) is None, ctx
    claimed = await intakes.claim(OWNER, number)
    assert claimed is not None and claimed.proposal == {"a": 1}
    assert await intakes.claim(OWNER, number) is None


async def test_a_week_old_intake_is_gone(maker: async_sessionmaker) -> None:
    intakes = SqlIntakes(maker)
    old = await intakes.add(OWNER, setting="kestrel_reach", messages=TALK, proposal=None)
    async with scoped_session(maker, OWNER) as session:
        await session.execute(
            text("UPDATE app.rpg_intakes SET updated_at = now() - interval '8 days' WHERE id = :i"),
            {"i": old},
        )
    # Unread before the sweep, and swept by the next new intake.
    assert await intakes.get(OWNER, old) is None
    await intakes.add(OWNER, setting="kestrel_reach", messages=TALK, proposal=None)
    async with scoped_session(maker, OWNER) as session:
        left = await session.execute(
            text("SELECT count(*) FROM app.rpg_intakes WHERE id = :i"), {"i": old}
        )
        assert left.scalar_one() == 0


async def test_an_intake_is_the_owners_alone(maker: async_sessionmaker) -> None:
    intakes = SqlIntakes(maker)
    number = await intakes.add(OWNER, setting="kestrel_reach", messages=TALK, proposal=None)
    for ctx in NON_OWNERS:
        assert await intakes.get(ctx, number) is None, ctx
        assert not await intakes.save(ctx, number, messages=[], proposal=None), ctx
        assert not await intakes.delete(ctx, number), ctx
    got = await intakes.get(OWNER, number)
    assert got is not None and got.messages == [
        {"role": "owner", "text": "A pilot"},
        {"role": "jerv", "text": "Why run?"},
    ]
