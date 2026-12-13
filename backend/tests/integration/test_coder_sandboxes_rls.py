"""Migration 0280 against real Postgres: `coder_sandboxes` is owner-only (CLAUDE.md rule 3),
and its two pre-owner lookups go through SECURITY DEFINER functions.

The owner round-trips create (the chat row with `agent='coder'` and the sandbox row in one
transaction), get, list, running, touch, revoke, restart and state changes through
`SandboxRepo`; a non-owner principal sees zero rows and cannot write. The model-token lookup
resolves a running session's hash from a context with no principal at all, and nothing once
the session is revoked; the sweep's function sees every row. A stopped session restarts with a
fresh token hash. The owner's Coder settings round-trip, and a stored value out of bounds
reads as the default.

Migration 0292 (C2b): `network_mode` defaults to `code` and admits only off/code/web;
`extra_hosts` admits only lowercase host names or leading-dot suffixes, at most 16, no NULLs,
since it reaches coder-egress's Squid config; both lookups return them; a non-owner cannot
change them; the owner's Code host list round-trips and reads as the default when malformed.
"""

from __future__ import annotations

import hashlib
import itertools
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain.auth import service
from jbrain.auth.repo import SqlAuthRepo
from jbrain.coder import netmode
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


async def test_a_stopped_session_restarts_with_a_fresh_token(maker: async_sessionmaker) -> None:
    owner = await _owner_id(maker)
    ctx = owner_ctx(owner)
    repo = SandboxRepo(maker)
    old = new_token()
    await _create(repo, owner, "restart0000", old)
    # Only a stopped row restarts.
    assert await repo.restart(ctx, "restart0000", token_hash(new_token())) is None
    await repo.mark_running(ctx, "restart0000", "10.230.0.40")
    first = await repo.get(ctx, "restart0000")
    assert first is not None and first.started_at is not None
    await repo.revoke(ctx, "restart0000", state="stopped", reason="idle")

    fresh = new_token()
    row = await repo.restart(ctx, "restart0000", token_hash(fresh))
    assert row is not None and row.state == "creating" and row.stopped_reason is None
    # The stop's generation stays (its relay secret is already a new one); the sweep's
    # create timeout and the idle clock run from now.
    assert row.relay_generation == 1 and row.started_at is not None
    assert row.started_at >= first.started_at
    assert row.last_owner_activity_at >= first.last_owner_activity_at
    await repo.mark_running(ctx, "restart0000", "10.230.0.41")
    assert await repo.by_token(old) is None
    found = await repo.by_token(fresh)
    assert found is not None and found.sid == "restart0000"

    # A non-owner cannot restart anything.
    await repo.revoke(ctx, "restart0000", state="stopped", reason="owner")
    assert await repo.restart(NON_OWNER, "restart0000", token_hash(new_token())) is None
    still = await repo.get(ctx, "restart0000")
    assert still is not None and still.state == "stopped"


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


# --- network modes (0292, C2b) ---------------------------------------------------------------


async def test_network_mode_and_hosts_roundtrip_and_reach_both_lookups(
    maker: async_sessionmaker,
) -> None:
    owner = await _owner_id(maker)
    ctx = owner_ctx(owner)
    repo = SandboxRepo(maker)
    token = new_token()
    await _create(repo, owner, "netmode0001", token)
    row = await repo.get(ctx, "netmode0001")
    assert row is not None and (row.network_mode, row.extra_hosts) == ("code", ())

    changed = await repo.set_network(ctx, "netmode0001", "off", (".example.org", "x.io"))
    assert changed is not None
    assert (changed.network_mode, changed.extra_hosts) == ("off", (".example.org", "x.io"))
    assert await repo.set_network(ctx, "missing0000", "off", ()) is None

    await repo.mark_running(ctx, "netmode0001", "10.230.0.40")
    found = await repo.by_token(token)
    assert found is not None
    assert (found.network_mode, found.extra_hosts) == ("off", (".example.org", "x.io"))
    (swept,) = [r for r in await repo.sweep_rows() if r.sid == "netmode0001"]
    assert (swept.network_mode, swept.extra_hosts) == ("off", (".example.org", "x.io"))
    # Both lookups carry the repo URL: its host is on a Code session's list.
    assert found.repo_url == swept.repo_url == URL

    await repo.insert(
        ctx,
        sid="netmode0002",
        owner_id=owner,
        repo_url=URL,
        branch="main",
        model="m",
        model_token_hash=token_hash(new_token()),
        turn_open_until=None,
        network_mode="web",
        extra_hosts=("github.com",),
    )
    made = await repo.get(ctx, "netmode0002")
    assert made is not None and (made.network_mode, made.extra_hosts) == ("web", ("github.com",))


_CHECK_SIDS = itertools.count(1)


@pytest.mark.parametrize(
    ("mode", "hosts"),
    [
        ("open", []),
        ("", []),
        ("code", ["1.2.3.4"]),
        ("code", ["*.github.com"]),
        ("code", ["GitHub.com"]),
        ("code", [".com"]),
        ("code", ["github.com,evil.com"]),
        ("code", ["github.com\nhttp_access allow all"]),
        ("code", ["github.com", None]),
        ("code", [f"h{i}.example.org" for i in range(17)]),
    ],
)
async def test_the_network_columns_check_their_shapes(
    maker: async_sessionmaker, mode: str, hosts: list[str | None]
) -> None:
    owner = await _owner_id(maker)
    repo = SandboxRepo(maker)
    sid = f"netcheck{next(_CHECK_SIDS):03d}"
    await _create(repo, owner, sid, new_token())
    with pytest.raises(DBAPIError):
        async with scoped_session(maker, owner_ctx(owner)) as session:
            await session.execute(
                text(
                    "UPDATE app.coder_sandboxes SET network_mode = :m, extra_hosts = :h"
                    " WHERE sid = :sid"
                ),
                {"m": mode, "h": hosts, "sid": sid},
            )


async def test_a_non_owner_cannot_change_a_session_s_network(maker: async_sessionmaker) -> None:
    owner = await _owner_id(maker)
    repo = SandboxRepo(maker)
    await _create(repo, owner, "netrls00001", new_token())
    assert await repo.set_network(NON_OWNER, "netrls00001", "web", ()) is None
    async with scoped_session(maker, NON_OWNER) as session:
        await session.execute(
            text("UPDATE app.coder_sandboxes SET network_mode = 'web' WHERE sid = 'netrls00001'")
        )
    row = await repo.get(owner_ctx(owner), "netrls00001")
    assert row is not None and row.network_mode == "code"


async def test_the_owner_s_code_host_list_roundtrips(maker: async_sessionmaker) -> None:
    owner = await _owner_id(maker)
    ctx = owner_ctx(owner)
    store = SqlSettingsStore(maker)
    assert await store.coder_code_hosts(ctx) == netmode.DEFAULT_CODE_HOSTS
    await store.set_coder_code_hosts(ctx, (".pypi.org", "github.com"))
    assert await store.coder_code_hosts(ctx) == (".pypi.org", "github.com")
    # A stored value that no longer validates reads narrow (empty), never as the default.
    for junk in (["*.evil.com"], "github.com", 5):
        await store.upsert(ctx, "coder_code_hosts", junk)
        assert await store.coder_code_hosts(ctx) == ()


async def test_the_desktop_switch_roundtrips_rides_a_restart_and_reaches_the_token_lookup(
    maker: async_sessionmaker,
) -> None:
    """Migration 0295 (C6b): `desktop` defaults off, is set at create, switched only by a
    restart (and only when one is asked for), and read by the token lookup the coder route
    uses to allow the desktop's tools. A non-owner switches nothing."""
    owner = await _owner_id(maker)
    ctx = owner_ctx(owner)
    repo = SandboxRepo(maker)
    await _create(repo, owner, "desktop0001", new_token())
    plain = await repo.get(ctx, "desktop0001")
    assert plain is not None and plain.desktop is False

    made = await repo.insert(
        ctx,
        sid="desktop0002",
        owner_id=owner,
        repo_url=URL,
        branch="main",
        model="m",
        model_token_hash=token_hash(new_token()),
        turn_open_until=None,
        desktop=True,
    )
    assert made.desktop is True

    await repo.revoke(ctx, "desktop0002", state="stopped", reason="owner")
    kept = await repo.restart(ctx, "desktop0002", token_hash(new_token()))
    assert kept is not None and kept.desktop is True
    await repo.revoke(ctx, "desktop0002", state="stopped", reason="owner")
    assert await repo.restart(NON_OWNER, "desktop0002", token_hash(new_token()), False) is None
    token = new_token()
    off = await repo.restart(ctx, "desktop0002", token_hash(token), False)
    assert off is not None and off.desktop is False
    await repo.revoke(ctx, "desktop0002", state="stopped", reason="owner")
    token = new_token()
    on = await repo.restart(ctx, "desktop0002", token_hash(token), True)
    assert on is not None and on.desktop is True

    await repo.mark_running(ctx, "desktop0002", "10.230.0.42")
    found = await repo.by_token(token)
    assert found is not None and found.desktop is True
