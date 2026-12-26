"""Each panel's battery level, end to end and under RLS (migration 0387).

The owner asked for a panel's battery when it checks in, and for the level plotted over time.
The round trip is what is worth testing against real Postgres: what a panel posts with its own
key is what the owner's fleet view and plot show, a quiet stretch is a gap rather than a line,
and a panel cannot write or read its sibling's history.
"""

import time
import uuid
from collections.abc import AsyncIterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from jbrain.auth import service
from jbrain.auth.repo import SqlAuthRepo
from jbrain.config import Settings
from jbrain.db.session import SessionContext, scoped_session
from jbrain.jpanel.battery import RETENTION_DAYS, battery_history, record_battery
from jbrain.main import create_app
from tests.conftest import docker_available
from tests.integration.test_rls import OWNER, database_url  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

ONE = uuid.uuid4()
TWO = uuid.uuid4()
ONE_CTX = SessionContext(principal_id=str(ONE), principal_kind="device_key")
TWO_CTX = SessionContext(principal_id=str(TWO), principal_kind="device_key")


@pytest.fixture
async def maker(database_url: str) -> AsyncIterator[async_sessionmaker[AsyncSession]]:  # noqa: F811
    engine: AsyncEngine = create_async_engine(database_url, poolclass=NullPool)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with scoped_session(sessions, OWNER) as s:
        await s.execute(text("DELETE FROM app.panel_battery"))
        await s.execute(text("DELETE FROM app.endpoint_status"))
        await s.execute(text("DELETE FROM app.principals WHERE kind = 'device_key'"))
        await s.commit()
    yield sessions
    await engine.dispose()


@pytest.fixture
async def two_panels(maker: async_sessionmaker[AsyncSession]) -> async_sessionmaker[AsyncSession]:
    async with scoped_session(maker, OWNER) as s:
        for pid, label in ((ONE, "panel Quorra"), (TWO, "panel Tamsin")):
            await s.execute(
                text(
                    """
                    INSERT INTO app.principals (id, kind, key_hash, label)
                    VALUES (:id, 'device_key', :hash, :label)
                    """
                ),
                {"id": pid, "hash": f"hash-{pid}", "label": label},
            )
        await s.commit()
    return maker


def _report(client: TestClient, key: str, body: dict) -> None:
    client.cookies.clear()
    answer = client.post(
        "/api/endpoint/telemetry", json=body, headers={"Authorization": f"Bearer {key}"}
    )
    assert answer.status_code == 204, answer.text


async def test_the_level_a_panel_reports_is_what_the_owner_sees(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker[AsyncSession],
) -> None:
    owner_key = await service.rotate_owner_key(SqlAuthRepo(maker))
    app = create_app(Settings(secure_cookies=False, database_url=database_url))
    with TestClient(app) as client:

        def login() -> None:
            client.post("/api/auth/session", json={"owner_key": owner_key, "device_label": "t"})

        login()
        quorra = client.post(
            "/api/devices", json={"label": "panel Quorra", "device_role": "jpet"}
        ).json()
        tamsin = client.post(
            "/api/devices", json={"label": "panel Tamsin", "device_role": "jpet"}
        ).json()
        old = client.post("/api/devices", json={"label": "panel Old", "device_role": "jpet"}).json()

        _report(
            client,
            quorra["key"],
            {"version": "0.4.28", "uptime_ms": 1, "batt_pct": 83, "batt_chg": True},
        )
        # No cell on the connector: the panel says so, and nothing is plotted for it.
        _report(
            client,
            tamsin["key"],
            {"version": "0.4.28", "uptime_ms": 1, "batt_pct": -1, "batt_chg": False},
        )
        # Firmware from before the battery was reported must still be accepted.
        _report(client, old["key"], {"version": "0.4.27", "uptime_ms": 1})
        login()

        panels = {p["name"]: p for p in client.get("/api/endpoint/status").json()["panels"]}
        assert panels["Quorra"]["battery_pct"] == 83
        assert panels["Quorra"]["battery_charging"] is True
        for name in ("Tamsin", "Old"):
            assert panels[name]["battery_pct"] is None, name
            assert panels[name]["battery_charging"] is None, name

        q = panels["Quorra"]["device_id"]
        plot = client.get(f"/api/endpoint/panels/{q}/battery?seconds=86400&buckets=48").json()
        assert len(plot["pct"]) == 48
        assert plot["step_ms"] == 1_800_000
        # The newest bucket holds the reading; every other one is a gap, not a zero.
        assert plot["pct"][-1] == 83
        assert plot["charging"][-1] is True
        assert all(v is None for v in plot["pct"][:-1])

        t = panels["Tamsin"]["device_id"]
        empty = client.get(f"/api/endpoint/panels/{t}/battery").json()
        assert all(v is None for v in empty["pct"])

        assert client.get("/api/endpoint/panels/not-a-uuid/battery").status_code == 404
        client.cookies.clear()
        assert client.get(f"/api/endpoint/panels/{q}/battery").status_code == 401


async def test_the_history_runs_across_a_re_flash(
    two_panels: async_sessionmaker[AsyncSession],
) -> None:
    """Every flash mints a fresh key under the same name; the plot is the unit's, not the key's."""
    newer = uuid.uuid4()
    # Half past the hour: the grid's hour-wide buckets end on the hour holding now, so a
    # reading ten minutes old fell in the bucket before it in the first ten minutes of one.
    now = time.time() // 3600 * 3600 - 1800
    async with scoped_session(two_panels, OWNER) as s:
        await s.execute(
            text(
                """
                INSERT INTO app.principals (id, kind, key_hash, label)
                VALUES (:id, 'device_key', 'hash-newer', 'panel Quorra')
                """
            ),
            {"id": newer},
        )
        await s.execute(
            text(
                """
                INSERT INTO app.panel_battery (principal_id, at, pct, charging) VALUES
                (:one, to_timestamp(:now) - interval '3 hours', 90, false),
                (:newer, to_timestamp(:now) - interval '10 minutes', 70, false),
                (:two, to_timestamp(:now) - interval '10 minutes', 10, true)
                """
            ),
            {"one": ONE, "newer": newer, "two": TWO, "now": now},
        )
        await s.commit()
    async with scoped_session(two_panels, OWNER) as s:
        h = await battery_history(s, str(newer), 6 * 3600, 6, now)
    levels = [v for v in h.pct if v is not None]
    assert levels == [90, 70], "both keys of Quorra, and none of Tamsin's"
    assert h.pct[-1] == 70


async def test_a_panel_writes_and_trims_only_its_own_history(
    two_panels: async_sessionmaker[AsyncSession],
) -> None:
    async with scoped_session(two_panels, OWNER) as s:
        await s.execute(
            text(
                """
                INSERT INTO app.panel_battery (principal_id, at, pct) VALUES
                (:one, now() - make_interval(days => :old), 50),
                (:two, now() - make_interval(days => :old), 40)
                """
            ),
            {"one": ONE, "two": TWO, "old": RETENTION_DAYS + 1},
        )
        await s.commit()

    async with scoped_session(two_panels, ONE_CTX) as s:
        await record_battery(s, str(ONE), 77, False)
        await s.commit()

    async with scoped_session(two_panels, OWNER) as s:
        rows = {
            (str(r[0]), int(r[1]))
            for r in (
                await s.execute(text("SELECT principal_id::text, pct FROM app.panel_battery"))
            ).all()
        }
    # Its own stale row went; its sibling's stale row is not its to delete.
    assert rows == {(str(ONE), 77), (str(TWO), 40)}

    # Forging the sibling's level is refused by the policy, not the route.
    with pytest.raises(DBAPIError):
        async with scoped_session(two_panels, ONE_CTX) as s:
            await s.execute(
                text("INSERT INTO app.panel_battery (principal_id, pct) VALUES (:two, 1)"),
                {"two": TWO},
            )
            await s.commit()

    # And the sibling's rows cannot be deleted by asking: RLS hides them from the DELETE.
    async with scoped_session(two_panels, ONE_CTX) as s:
        await s.execute(
            text("DELETE FROM app.panel_battery WHERE principal_id = :two"), {"two": TWO}
        )
        await s.commit()
    async with scoped_session(two_panels, OWNER) as s:
        kept = (
            await s.execute(
                text("SELECT count(*) FROM app.panel_battery WHERE principal_id = :two"),
                {"two": TWO},
            )
        ).scalar_one()
    assert int(kept) == 1

    async with scoped_session(two_panels, ONE_CTX) as s:
        seen = {
            str(r[0])
            for r in (
                await s.execute(text("SELECT principal_id::text FROM app.panel_battery"))
            ).all()
        }
    assert seen == {str(ONE)}, "a panel sees its own history and no other"


async def test_revoking_a_key_takes_its_history_with_it(
    two_panels: async_sessionmaker[AsyncSession],
) -> None:
    async with scoped_session(two_panels, ONE_CTX) as s:
        await record_battery(s, str(ONE), 77, False)
        await s.commit()
    async with scoped_session(two_panels, OWNER) as s:
        await s.execute(text("DELETE FROM app.principals WHERE id = :id"), {"id": ONE})
        await s.commit()
    async with scoped_session(two_panels, OWNER) as s:
        left = (
            await s.execute(
                text("SELECT count(*) FROM app.panel_battery WHERE principal_id = :id"),
                {"id": ONE},
            )
        ).scalar_one()
    assert int(left) == 0


async def test_a_burst_of_reports_keeps_one_row(
    two_panels: async_sessionmaker[AsyncSession],
) -> None:
    for pct in (50, 49, 48):
        async with scoped_session(two_panels, ONE_CTX) as s:
            await record_battery(s, str(ONE), pct, False)
            await s.commit()
    async with scoped_session(two_panels, OWNER) as s:
        rows = (await s.execute(text("SELECT pct FROM app.panel_battery"))).scalars().all()
    assert list(rows) == [50]
