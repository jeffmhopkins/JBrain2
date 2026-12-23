"""The retired family map is gone from the database (0369), and location history is not."""

import importlib.util
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
import sqlalchemy
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain.db.session import device_context, scoped_session
from tests.conftest import docker_available
from tests.integration.test_device_scope_firewall_pg import WHEN, _count, _device
from tests.integration.test_rls import (  # noqa: F401
    _admin_url,
    _Cluster,
    _pg_cluster,
    database_url,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

_MIGRATION = Path(__file__).parents[2] / "migrations" / "versions" / "0369_drop_family_map.py"
_TABLES = {"view_scope", "family_group", "place_share", "fcm_token", "view_audit"}
_FUNCTIONS = {"viewer_may_see", "visible_subjects"}
_POLICIES = {"location_fixes_view_scope", "events_device_geofence_read"}


@pytest.fixture
async def maker(database_url: str) -> AsyncIterator[async_sessionmaker]:  # noqa: F811
    engine: AsyncEngine = create_async_engine(database_url, poolclass=NullPool)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


def _left(conn: sqlalchemy.Connection) -> set[str]:
    """Every name the family map had that the database still holds."""
    rows = conn.execute(
        text(
            "SELECT relname FROM pg_class WHERE relnamespace = 'app'::regnamespace"
            "  AND relkind = 'r'"
            " UNION ALL SELECT proname FROM pg_proc WHERE pronamespace = 'app'::regnamespace"
            " UNION ALL SELECT polname FROM pg_policy"
        )
    )
    return set(rows.scalars()) & (_TABLES | _FUNCTIONS | _POLICIES)


async def test_the_drop_keeps_location_history_and_can_be_undone(
    maker: async_sessionmaker,
    database_url: str,  # noqa: F811
    _pg_cluster: _Cluster,  # noqa: F811
) -> None:
    pid, sid = await _device(maker, "phone")
    async with scoped_session(maker, device_context(pid, sid)) as s:
        await s.execute(
            text(
                "INSERT INTO app.location_fixes"
                " (subject_id, principal_id, captured_at, latitude, longitude)"
                " VALUES (:s, :p, :t, 40.0, -74.0)"
            ),
            {"s": sid, "p": pid, "t": WHEN},
        )
    spec = importlib.util.spec_from_file_location("migration_0369_pg", _MIGRATION)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    dbname = database_url.rsplit("/", 1)[-1]
    engine = sqlalchemy.create_engine(_admin_url(_pg_cluster, dbname, driver="psycopg"))
    try:
        with engine.begin() as conn, Operations.context(MigrationContext.configure(conn)):
            assert _left(conn) == set()
            module.downgrade()
            assert _left(conn) == _TABLES | _FUNCTIONS | _POLICIES
            forced = conn.execute(
                text("SELECT relname FROM pg_class WHERE relrowsecurity AND relforcerowsecurity")
            )
            assert set(forced.scalars()) >= _TABLES
            # A family of two and its rows: the drop must take them without a cascade.
            conn.execute(
                text(
                    "WITH g AS (INSERT INTO app.family_group (name) VALUES ('f') RETURNING id)"
                    " INSERT INTO app.view_scope (group_id, member_subject_id)"
                    " SELECT id, cast(:s AS uuid) FROM g"
                ),
                {"s": sid},
            )
            conn.execute(
                text(
                    "INSERT INTO app.view_audit (target_subject_id, path)"
                    " VALUES (cast(:s AS uuid), 'history')"
                ),
                {"s": sid},
            )
            module.upgrade()
            assert _left(conn) == set()
    finally:
        engine.dispose()
    assert await _count(maker, device_context(pid, sid), "location_fixes") == 1
