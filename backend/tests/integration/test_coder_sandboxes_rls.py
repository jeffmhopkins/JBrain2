"""Migration 0280 against real Postgres: `coder_sandboxes` is owner-only (CLAUDE.md rule 3),
and its two pre-owner lookups go through SECURITY DEFINER functions.

The owner round-trips create (the chat row with `agent='coder'` and the sandbox row in one
transaction), get, list, running, touch, revoke and state changes through `SandboxRepo`; a
non-owner principal sees zero rows and cannot write. The model-token lookup resolves a
running session's hash from a context with no principal at all, and nothing once the session
is revoked; the sweep's function sees every row. The owner's Coder settings round-trip, and a
stored value out of bounds reads as the default.
"""

from __future__ import annotations

import hashlib
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain.auth import service
from jbrain.auth.repo import SqlAuthRepo
from jbrain.coder.secrets import new_token, token_hash
from jbrain.coder.sessions import SandboxRepo, owner_ctx
from jbrain.db.session import SessionContext, scoped_session
from jbrain.settings_store import CoderSettings, SqlSettingsStore
from tests.conftest import docker_available
from tests.integration.test_rls import database_url  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

NON_OWNER = SessionContext(principal_kind="capability_token", domain_scopes=("general",))
URL = "https://github.com/acme/app.git"


@pytest.fixture
async def maker(database_url: str) -> AsyncIterator[async_sessionmaker]:  # noqa: F811
    engine: AsyncEngine = create_async_engine(database_url, poolclass=NullPool)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


async def _owner_id(maker: async_sessionmaker) -> str:
    await service.rotate_owner_key(SqlAuthRepo(maker))
    async with scoped_session(maker, SessionContext(principal_kind="owner")) as session:
        pid = (
            await session.execute(text("SELECT id FROM app.principals WHERE kind = 'owner'"))
        ).scalar()
    return str(pid)


async def _create(repo: SandboxRepo, owner: str, sid: str, token: str) -> None:
    await repo.insert(
        owner_ctx(owner),
        sid=sid,
        owner_id=owner,
        repo_url=URL,
        branch="main",
        model="qwen3.8-flash-next",
        model_token_hash=token_hash(token),
        turn_open_until=datetime.now(UTC) + timedelta(minutes=5),
    )


async def test_owner_lifecycle_roundtrips(maker: async_sessionmaker) -> None:
    owner = await _owner_id(maker)
    ctx = owner_ctx(owner)
    repo = SandboxRepo(maker)
    token = new_token()
    await _create(repo, owner, "abcdefghijk", token)

    row = await repo.get(ctx, "abcdefghijk")
    assert row is not None and row.state == "creating" and row.relay_generation == 0
    async with scoped_session(maker, ctx) as session:
        agent = (
            await session.execute(
                text("SELECT agent, domain_scopes FROM app.agent_sessions WHERE id = :id"),
                {"id": row.session_id},
            )
        ).one()
    assert agent.agent == "coder" and list(agent.domain_scopes) == []

    assert await repo.mark_running(ctx, "abcdefghijk", "10.230.0.40") == 1
    # Only a `creating` row moves: a launch whose row a stop took first is told so.
    assert await repo.mark_running(ctx, "abcdefghijk", "10.230.0.41") == 0
    await repo.touch(ctx, "abcdefghijk")
    running = await repo.get(ctx, "abcdefghijk")
    assert running is not None and running.state == "running"
    assert running.gateway_ip == "10.230.0.40" and running.started_at is not None
    assert [r.sid for r in await repo.list(ctx)] == ["abcdefghijk"]

    # The gateway's token resolves from a context with no principal, while running only.
    found = await repo.by_token(token)
    assert found is not None and (found.sid, found.owner_id, found.state) == (
        "abcdefghijk",
        owner,
        "running",
    )
    assert await repo.by_token(new_token()) is None
    assert await repo.by_token("malformed") is None

    swept = await repo.sweep_rows()
    assert [(r.sid, r.state) for r in swept] == [("abcdefghijk", "running")]

    await repo.revoke(ctx, "abcdefghijk", state="stopped", reason="owner")
    stopped = await repo.get(ctx, "abcdefghijk")
    assert stopped is not None and stopped.relay_generation == 1
    assert stopped.gateway_ip is None and stopped.turn_open_until is None
    assert await repo.by_token(token) is None

    # A stop outside the lock must not turn a delete back into `stopped`.
    await repo.set_state(ctx, "abcdefghijk", "deleting")
    await repo.revoke(ctx, "abcdefghijk", state="stopped", reason="late", only_live=True)
    late = await repo.get(ctx, "abcdefghijk")
    assert late is not None and late.state == "deleting" and late.relay_generation == 1

    await repo.set_state(ctx, "abcdefghijk", "deleted")
    assert await repo.list(ctx) == [] and await repo.sweep_rows() == []


async def test_non_owner_sees_nothing_and_cannot_write(maker: async_sessionmaker) -> None:
    owner = await _owner_id(maker)
    repo = SandboxRepo(maker)
    await _create(repo, owner, "secret00000", new_token())

    async with scoped_session(maker, NON_OWNER) as session:
        count = (await session.execute(text("SELECT count(*) FROM app.coder_sandboxes"))).scalar()
    assert count == 0
    assert await repo.get(NON_OWNER, "secret00000") is None

    with pytest.raises(DBAPIError):
        async with scoped_session(maker, NON_OWNER) as session:
            await session.execute(
                text(
                    "INSERT INTO app.coder_sandboxes (sid, owner_id, repo_url, branch, model)"
                    " VALUES ('sneaky00000', cast(:o AS uuid), 'https://x.org/a', 'main', 'm')"
                ),
                {"o": owner},
            )

    async with scoped_session(maker, NON_OWNER) as session:
        await session.execute(
            text("UPDATE app.coder_sandboxes SET state = 'deleting' WHERE sid = 'secret00000'")
        )
    row = await repo.get(owner_ctx(owner), "secret00000")
    assert row is not None and row.state == "creating"


async def test_the_table_checks_its_own_shapes(maker: async_sessionmaker) -> None:
    owner = await _owner_id(maker)
    ctx = owner_ctx(owner)
    for sid, state, digest in (
        ("BADSID", "creating", hashlib.sha256(b"x").digest()),
        ("abcdefghijk", "flying", hashlib.sha256(b"x").digest()),
        ("abcdefghijk", "creating", b"short"),
    ):
        with pytest.raises(DBAPIError):
            async with scoped_session(maker, ctx) as session:
                await session.execute(
                    text(
                        "INSERT INTO app.coder_sandboxes"
                        " (sid, owner_id, state, repo_url, branch, model, model_token_hash)"
                        " VALUES (:sid, cast(:o AS uuid), :st, 'https://x.org/a', 'main', 'm', :h)"
                    ),
                    {"sid": sid, "o": owner, "st": state, "h": digest},
                )


async def test_coder_settings_roundtrip_and_bounds(maker: async_sessionmaker) -> None:
    owner = await _owner_id(maker)
    ctx = owner_ctx(owner)
    store = SqlSettingsStore(maker)
    assert await store.coder_settings(ctx) == CoderSettings()
    await store.set_coder_settings(ctx, CoderSettings(max_live=3, memory_gb=24))
    assert await store.coder_settings(ctx) == CoderSettings(max_live=3, memory_gb=24)
    await store.upsert(ctx, "coder_max_live", 99)
    await store.upsert(ctx, "coder_disk_gb", True)
    got = await store.coder_settings(ctx)
    assert got.max_live == 2 and got.disk_gb == 20 and got.memory_gb == 24
