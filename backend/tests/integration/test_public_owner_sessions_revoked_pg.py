"""Migration 0418 ends every owner browser session made while sign-in was public, and nothing
else: a phone's bound session and an intake link's session keep working."""

import importlib.util
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
import sqlalchemy
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain.auth import keys
from jbrain.auth import service as auth_service
from jbrain.auth.repo import SqlAuthRepo
from jbrain.owner_tunnel.devices import SqlOwnerDeviceRepo
from tests.conftest import docker_available
from tests.integration.test_rls import (  # noqa: F401
    OWNER,
    _admin_url,
    _Cluster,
    _pg_cluster,
    database_url,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

_MIGRATION = (
    Path(__file__).resolve().parents[2]
    / "migrations"
    / "versions"
    / "0418_revoke_public_owner_sessions.py"
)


@pytest.fixture
async def maker(database_url: str) -> AsyncIterator[async_sessionmaker]:  # noqa: F811
    engine: AsyncEngine = create_async_engine(database_url, poolclass=NullPool)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


def _admin(url: str, cluster: _Cluster) -> sqlalchemy.Engine:
    return sqlalchemy.create_engine(_admin_url(cluster, url.rsplit("/", 1)[-1], driver="psycopg"))


def _upgrade(url: str, cluster: _Cluster) -> None:
    spec = importlib.util.spec_from_file_location("migration_0418_pg", _MIGRATION)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    engine = _admin(url, cluster)
    try:
        with engine.begin() as conn, Operations.context(MigrationContext.configure(conn)):
            module.upgrade()
    finally:
        engine.dispose()


async def test_owner_browser_sessions_end_and_intake_links_stay(
    maker: async_sessionmaker,
    database_url: str,  # noqa: F811
    _pg_cluster: _Cluster,  # noqa: F811
) -> None:
    repo = SqlAuthRepo(maker)
    key = await auth_service.rotate_owner_key(repo)
    browser = await auth_service.login(repo, key, "Chrome on Android")
    await repo.create_principal("intake_link", keys.hash_key(keys.generate_owner_key()), "link")
    link = keys.generate_session_token()
    # Read as the admin: the principals table is RLS-scoped for the app's role.
    engine = _admin(database_url, _pg_cluster)
    try:
        with engine.begin() as conn:
            link_id = conn.execute(
                sqlalchemy.text("SELECT id FROM app.principals WHERE kind = 'intake_link' LIMIT 1")
            ).scalar_one()
    finally:
        engine.dispose()
    await repo.create_session(str(link_id), keys.hash_token(link), "intake")
    # A confirmed phone and its bound session.
    phone_key = "a" * 64
    phones = SqlOwnerDeviceRepo(maker)
    device = await phones.create("Pixel", phone_key, b"pk")
    assert await phones.confirm(OWNER, device.id)
    phone_id = device.id
    bound = await auth_service.mint_device_owner_session(repo, str(phone_id), "phone: Pixel")
    assert bound is not None

    _upgrade(database_url, _pg_cluster)

    assert await auth_service.authenticate(repo, browser, device=None, internet=False) is None
    phone = await auth_service.authenticate(repo, bound, device=phone_key, internet=True)
    assert phone is not None and phone.kind == "owner"
    kept = await auth_service.authenticate(repo, link, device=None, internet=True)
    assert kept is not None and kept.kind == "intake_link"
    # The owner signs in again at home with the same key.
    fresh = await auth_service.login(repo, key, "laptop")
    assert await auth_service.authenticate(repo, fresh, device=None, internet=False) is not None
