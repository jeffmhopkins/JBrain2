"""Migration 0220 against real Postgres: `llm_engine_effort` is owner-only and jmolt-denied
(CLAUDE.md rule 3) — the mandatory per-new-table RLS isolation test.

The owner's settings screen writes under its own principal and the router reads under the
system context (`queue.SYSTEM_CTX`, principal `worker`); both are owners, so both must see the
same rows — that is why the table has no principal column. A capability-token principal and
jmolt's nightly context (owner kind, `auth_context='jmolt'`) must see nothing and write nothing.
"""

from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain.agent.jmolt_night import jmolt_run_context
from jbrain.auth import service
from jbrain.auth.repo import SqlAuthRepo
from jbrain.db.session import SessionContext, scoped_session
from jbrain.queue import SYSTEM_CTX
from jbrain.settings_store import SqlSettingsStore
from tests.conftest import docker_available
from tests.integration.test_rls import database_url  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

NON_OWNER = SessionContext(principal_kind="capability_token", domain_scopes=("general",))
FLASH = "flash-next"


@pytest.fixture
async def maker(database_url: str) -> AsyncIterator[async_sessionmaker]:  # noqa: F811
    engine: AsyncEngine = create_async_engine(database_url, poolclass=NullPool)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


async def _owner(maker: async_sessionmaker) -> SessionContext:
    await service.rotate_owner_key(SqlAuthRepo(maker))
    async with scoped_session(maker, SessionContext(principal_kind="owner")) as session:
        pid = (
            await session.execute(text("SELECT id FROM app.principals WHERE kind = 'owner'"))
        ).scalar()
        # The database is per module, so each test starts from an empty table.
        await session.execute(text("DELETE FROM app.llm_engine_effort"))
    return SessionContext(principal_id=str(pid), principal_kind="owner")


async def _count(maker: async_sessionmaker, ctx: SessionContext) -> int:
    async with scoped_session(maker, ctx) as session:
        return (
            await session.execute(text("SELECT count(*) FROM app.llm_engine_effort"))
        ).scalar_one()


async def test_the_owner_writes_and_the_routers_system_context_reads(
    maker: async_sessionmaker,
) -> None:
    owner = await _owner(maker)
    store = SqlSettingsStore(maker)
    await store.set_llm_engine_efforts(
        owner,
        {(FLASH, "tier", "medium"): "low", (FLASH, "task", "agent.turn"): "high"},
    )
    # The router's read, under a different owner principal, sees the owner's rows.
    efforts = await store.llm_engine_efforts(SYSTEM_CTX)
    assert efforts.resolve(FLASH, "agent.turn", "medium") == ("high", "task")
    assert efforts.resolve(FLASH, "wiki.rewrite", "medium") == ("low", "tier")

    # An upsert replaces in place; None deletes; one transaction for the batch.
    await store.set_llm_engine_efforts(
        owner, {(FLASH, "task", "agent.turn"): None, (FLASH, "tier", "medium"): "none"}
    )
    efforts = await store.llm_engine_efforts(owner)
    assert dict(efforts.rows) == {(FLASH, "tier", "medium"): "none"}


async def test_the_replay_toggle_rides_the_same_read(maker: async_sessionmaker) -> None:
    owner = await _owner(maker)
    store = SqlSettingsStore(maker)
    # Never set: on, which is what every box read before the toggle existed.
    assert (await store.llm_engine_efforts(SYSTEM_CTX)).replays(FLASH)
    await store.set_llm_engine_replay(owner, FLASH, False)
    assert not (await store.llm_engine_efforts(SYSTEM_CTX)).replays(FLASH)
    await store.set_llm_engine_replay(owner, FLASH, True)
    assert (await store.llm_engine_efforts(SYSTEM_CTX)).replays(FLASH)


async def test_a_non_owner_sees_nothing_and_cannot_write(maker: async_sessionmaker) -> None:
    owner = await _owner(maker)
    store = SqlSettingsStore(maker)
    await store.set_llm_engine_efforts(owner, {(FLASH, "tier", "high"): "high"})

    assert await _count(maker, NON_OWNER) == 0
    assert (await store.llm_engine_efforts(NON_OWNER)).rows == {}
    with pytest.raises(ProgrammingError):
        await store.set_llm_engine_efforts(NON_OWNER, {(FLASH, "tier", "low"): "none"})
    # A delete RLS hides from is a silent no-op, never a write.
    await store.set_llm_engine_efforts(NON_OWNER, {(FLASH, "tier", "high"): None})

    assert dict((await store.llm_engine_efforts(owner)).rows) == {(FLASH, "tier", "high"): "high"}


async def test_jmolts_context_sees_nothing_and_cannot_write(maker: async_sessionmaker) -> None:
    owner = await _owner(maker)
    assert owner.principal_id is not None
    jmolt = jmolt_run_context(owner.principal_id)
    store = SqlSettingsStore(maker)
    await store.set_llm_engine_efforts(owner, {(FLASH, "tier", "high"): "high"})

    assert await _count(maker, jmolt) == 0
    with pytest.raises(ProgrammingError):
        await store.set_llm_engine_efforts(jmolt, {(FLASH, "task", "agent.turn"): "none"})
    assert dict((await store.llm_engine_efforts(owner)).rows) == {(FLASH, "tier", "high"): "high"}


def _intruders(owner: SessionContext) -> list[SessionContext]:
    assert owner.principal_id is not None
    return [NON_OWNER, jmolt_run_context(owner.principal_id)]


async def test_an_intruder_cannot_overwrite_an_existing_row(maker: async_sessionmaker) -> None:
    """The ON CONFLICT DO UPDATE path, on a key the owner already set: the conflicting row is
    invisible to the intruder, so the upsert's insert half is what the policy sees — and
    refuses. Either way the owner's level must survive."""
    owner = await _owner(maker)
    store = SqlSettingsStore(maker)
    await store.set_llm_engine_efforts(owner, {(FLASH, "task", "agent.turn"): "high"})
    for intruder in _intruders(owner):
        with pytest.raises(ProgrammingError):
            await store.set_llm_engine_efforts(intruder, {(FLASH, "task", "agent.turn"): "none"})
    assert dict((await store.llm_engine_efforts(owner)).rows) == {
        (FLASH, "task", "agent.turn"): "high"
    }


async def test_an_intruder_cannot_delete_a_row(maker: async_sessionmaker) -> None:
    owner = await _owner(maker)
    store = SqlSettingsStore(maker)
    await store.set_llm_engine_efforts(owner, {(FLASH, "tier", "medium"): "low"})
    for intruder in _intruders(owner):
        # RLS hides the row, so the DELETE matches nothing: a silent no-op, never a removal.
        await store.set_llm_engine_efforts(intruder, {(FLASH, "tier", "medium"): None})
        async with scoped_session(maker, intruder) as session:
            gone = await session.execute(text("DELETE FROM app.llm_engine_effort"))
        assert gone.rowcount == 0  # type: ignore[attr-defined]
    assert dict((await store.llm_engine_efforts(owner)).rows) == {(FLASH, "tier", "medium"): "low"}


async def test_the_checks_refuse_an_unknown_engine_scope_or_level(
    maker: async_sessionmaker,
) -> None:
    owner = await _owner(maker)
    for engine, scope, effort in (
        ("standard", "task", "low"),
        ("flash-next", "model", "low"),
        ("flash-next", "task", "xhigh"),
    ):
        with pytest.raises(DBAPIError):
            async with scoped_session(maker, owner) as session:
                await session.execute(
                    text(
                        "INSERT INTO app.llm_engine_effort (engine, scope, key, effort)"
                        " VALUES (:engine, :scope, 'agent.turn', :effort)"
                    ),
                    {"engine": engine, "scope": scope, "effort": effort},
                )
    assert await _count(maker, owner) == 0


async def test_migration_0325_admits_gufo_rows_and_still_refuses_an_unknown_engine(
    maker: async_sessionmaker,
) -> None:
    """Gufo serves one model like the Pooled engine, so it carries levels too; the CHECK stays
    a CHECK for any other name."""
    owner = await _owner(maker)
    store = SqlSettingsStore(maker)
    await store.set_llm_engine_efforts(owner, {("gufo", "task", "agent.turn"): "low"})
    efforts = await store.llm_engine_efforts(SYSTEM_CTX)
    assert efforts.resolve("gufo", "agent.turn", "medium") == ("low", "task")
    with pytest.raises(DBAPIError):
        await store.set_llm_engine_efforts(owner, {("standard", "task", "agent.turn"): "low"})
    # Gufo's rows sit under the same firewall: a non-owner sees none of them.
    assert (await store.llm_engine_efforts(NON_OWNER)).rows == {}


async def test_the_kv_type_setting_round_trips_and_drops_what_the_entry_does_not_offer(
    maker: async_sessionmaker,
) -> None:
    from jbrain.llm import local_catalog

    owner = await _owner(maker)
    store = SqlSettingsStore(maker)
    gufo = local_catalog.GUFO_QWEN4_ID
    try:
        assert await store.llm_local_kv_types(SYSTEM_CTX) == {}
        assert await store.set_llm_local_kv_type(owner, model_id=gufo, kv_type="f16") == {
            gufo: "f16"
        }
        # The worker reads it under the system context, and the engine read prices by it.
        assert await store.llm_local_kv_types(SYSTEM_CTX) == {gufo: "f16"}
        local_catalog.set_kv_type_selection({})
        await store.llm_local_engine_effective(SYSTEM_CTX)
        assert local_catalog.kv_type(local_catalog.get(gufo)) == "f16"  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            await store.set_llm_local_kv_type(owner, model_id=gufo, kv_type="q4_0")
        with pytest.raises(ValueError):
            await store.set_llm_local_kv_type(owner, model_id="qwen4-35b-a3b-q8e", kv_type="f16")
        # A stale row (a type the entry no longer offers, an unknown id) reads as nothing.
        await store.upsert(owner, "llm_local_kv_types", {gufo: "q4_0", "gone": "f16"})
        assert await store.llm_local_kv_types(SYSTEM_CTX) == {}
        await store.set_llm_local_kv_type(owner, model_id=gufo, kv_type=None)
        assert await store.llm_local_kv_types(SYSTEM_CTX) == {}
    finally:
        local_catalog.set_kv_type_selection({})


async def test_the_checkpoint_memory_setting_round_trips_and_drops_what_the_entry_does_not_offer(
    maker: async_sessionmaker,
) -> None:
    from jbrain.llm import local_catalog

    owner = await _owner(maker)
    store = SqlSettingsStore(maker)
    gufo = local_catalog.GUFO_QWEN4_ID
    try:
        assert await store.llm_local_cache_ram(SYSTEM_CTX) == {}
        # 0 is a choice (off), not an unset row.
        assert await store.set_llm_local_cache_ram(owner, model_id=gufo, gb=0) == {gufo: 0}
        assert await store.llm_local_cache_ram(SYSTEM_CTX) == {gufo: 0}
        local_catalog.set_cache_ram_selection({})
        await store.llm_local_engine_effective(SYSTEM_CTX)
        assert local_catalog.served_cache_ram_gb(local_catalog.get(gufo)) == 0  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            await store.set_llm_local_cache_ram(owner, model_id=gufo, gb=7)
        with pytest.raises(ValueError):
            await store.set_llm_local_cache_ram(owner, model_id="qwen4-35b-a3b-q8e", gb=5)
        await store.upsert(owner, "llm_local_cache_ram", {gufo: 7, "gone": 5})
        assert await store.llm_local_cache_ram(SYSTEM_CTX) == {}
        await store.set_llm_local_cache_ram(owner, model_id=gufo, gb=None)
        assert await store.llm_local_cache_ram(SYSTEM_CTX) == {}
        # A non-owner reads no setting.
        await store.set_llm_local_cache_ram(owner, model_id=gufo, gb=5)
        assert await store.llm_local_cache_ram(NON_OWNER) == {}
        await store.set_llm_local_cache_ram(owner, model_id=gufo, gb=None)
    finally:
        local_catalog.set_cache_ram_selection({})
