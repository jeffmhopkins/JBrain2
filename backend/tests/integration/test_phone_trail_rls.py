"""Migration 0419 against real Postgres: the trail is owner-only (CLAUDE.md rule 3), survives a
restart of the api, and the worker's prune drops what is past a week."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain import phone_trail
from jbrain.db.session import SessionContext, scoped_session
from jbrain.phone_trail import PhoneTrail
from tests.conftest import docker_available
from tests.integration.test_rls import database_url  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

OWNER = SessionContext(principal_kind="owner")
NON_OWNER = SessionContext(principal_kind="capability_token", domain_scopes=("general",))


@pytest.fixture
async def maker(database_url: str) -> AsyncIterator[async_sessionmaker]:  # noqa: F811
    engine: AsyncEngine = create_async_engine(database_url, poolclass=NullPool)
    made = async_sessionmaker(engine, expire_on_commit=False)
    async with scoped_session(made, OWNER) as session:
        await session.execute(text("DELETE FROM app.phone_trail"))
    yield made
    await engine.dispose()


async def test_a_restarted_api_reads_the_trail_back(maker: async_sessionmaker) -> None:
    at = datetime.now(UTC)
    before = PhoneTrail(maker=maker, ctx=OWNER)
    before.add(
        "phone-1",
        "Pixel",
        [{"at": at, "event": "keyboard.listened", "seq": 3, "fields": {"kept": 2}}],
        app_version=457,
        lost=0,
    )
    before.note("dictate.live_phrase", took_s=1.1)
    await before.settled()

    after = PhoneTrail(maker=maker, ctx=OWNER)
    assert await after.load() == 2
    got = {(ln.device, ln.event): ln for ln in after.read()}
    phone = got[("phone-1", "keyboard.listened")]
    assert (phone.seq, phone.app_version, phone.fields, phone.label) == (
        3,
        457,
        {"kept": 2},
        "Pixel",
    )
    assert got[(phone_trail.BOX, "dictate.live_phrase")].fields == {"took_s": 1.1}


async def test_prune_drops_lines_past_a_week(maker: async_sessionmaker) -> None:
    old = datetime.now(UTC) - phone_trail.RETENTION - timedelta(hours=1)
    trail = PhoneTrail(maker=maker, ctx=OWNER)
    trail.add(
        "p",
        "Pixel",
        [{"at": old, "event": "e.old", "fields": {}}],
        app_version=None,
        lost=0,
        now=old,
    )
    trail.note("e.new")
    await trail.settled()
    assert await phone_trail.prune(maker, OWNER) == 1
    fresh = PhoneTrail(maker=maker, ctx=OWNER)
    await fresh.load()
    assert [ln.event for ln in fresh.read()] == ["e.new"]


async def test_load_reads_only_the_week_and_the_newest_lines_a_phone(
    maker: async_sessionmaker,
) -> None:
    old = datetime.now(UTC) - phone_trail.RETENTION - timedelta(hours=1)
    trail = PhoneTrail(maker=maker, ctx=OWNER)
    trail.add(
        "p",
        "Pixel",
        [{"at": old, "event": "e.old", "fields": {}}],
        app_version=None,
        lost=0,
        now=old,
    )
    now = datetime.now(UTC)
    for i in range(3):
        trail.note(f"e{i}", now=now + timedelta(seconds=i))
    await trail.settled()
    fresh = PhoneTrail(per_phone=2, maker=maker, ctx=OWNER)
    assert await fresh.load() == 2
    assert [ln.event for ln in fresh.read()] == ["e1", "e2"]


async def test_non_owner_sees_nothing_and_cannot_write(maker: async_sessionmaker) -> None:
    trail = PhoneTrail(maker=maker, ctx=OWNER)
    trail.note("e.mine")
    await trail.settled()
    async with scoped_session(maker, NON_OWNER) as session:
        count = (await session.execute(text("SELECT count(*) FROM app.phone_trail"))).scalar()
    assert count == 0
    assert await PhoneTrail(maker=maker, ctx=NON_OWNER).load() == 0
    with pytest.raises(ProgrammingError):
        async with scoped_session(maker, NON_OWNER) as session:
            await session.execute(
                text("INSERT INTO app.phone_trail (device, at, event) VALUES ('x', now(), 'e')")
            )
