"""The phone's own alarms are gone from the database (0373), and the drop can be undone."""

import importlib.util
from pathlib import Path

import pytest
import sqlalchemy
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text

from tests.conftest import docker_available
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

_MIGRATION = Path(__file__).parents[2] / "migrations" / "versions" / "0373_drop_owner_alarms.py"
_NAMES = {"owner_alarms", "owner_alarm_version", "owner_alarms_guard", "owner_alarms_lock"}


def _left(conn: sqlalchemy.Connection) -> set[str]:
    rows = conn.execute(
        text(
            "SELECT relname FROM pg_class WHERE relnamespace = 'app'::regnamespace"
            " UNION ALL SELECT proname FROM pg_proc WHERE pronamespace = 'app'::regnamespace"
        )
    )
    return set(rows.scalars()) & _NAMES


def test_the_drop_can_be_undone_and_redone(
    database_url: str,  # noqa: F811
    _pg_cluster: _Cluster,  # noqa: F811
) -> None:
    spec = importlib.util.spec_from_file_location("migration_0373_pg", _MIGRATION)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    dbname = database_url.rsplit("/", 1)[-1]
    engine = sqlalchemy.create_engine(_admin_url(_pg_cluster, dbname, driver="psycopg"))
    try:
        with engine.begin() as conn, Operations.context(MigrationContext.configure(conn)):
            assert _left(conn) == set()
            module.downgrade()
            assert _left(conn) == _NAMES
            forced = conn.execute(
                text(
                    "SELECT relforcerowsecurity FROM pg_class"
                    " WHERE oid = 'app.owner_alarms'::regclass"
                )
            )
            assert forced.scalar_one() is True
            # A row in it: the drop takes the table whatever it holds.
            conn.execute(text("INSERT INTO app.owner_alarms (kind, minute) VALUES ('alarm', 1)"))
            module.upgrade()
            assert _left(conn) == set()
    finally:
        engine.dispose()
