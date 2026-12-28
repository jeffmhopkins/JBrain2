"""Tile sightings against real Postgres: RLS isolation per CLAUDE.md rule 3 (migration 0406).

Where the owner's Tiles were heard is location data, so the table takes the location firewall:
only a full owner reads or writes it. A location-scoped read, a general one, a device key and an
unscoped session see nothing and can write nothing. The visit merge and the unlink's forget run
here too, since both are SQL.
"""

import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import pytest
from sqlalchemy import CursorResult, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker

from jbrain.agent.location_pass import NAME_SCOPES
from jbrain.db.session import SessionContext, device_context, scoped_session
from jbrain.settings_store import SqlSettingsStore
from jbrain.tile_trackers.sightings import Heard, LinkedTiles, SqlSightings
from tests.conftest import docker_available
from tests.integration.test_location_rls import _device, maker  # noqa: F401
from tests.integration.test_rls import OWNER, UNSCOPED, database_url, scoped_owner  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

NOW = datetime(2026, 12, 27, 20, 0, tzinfo=UTC)


def _heard(tile: str, *, source: str = "box", at: datetime = NOW, **kw: object) -> Heard:
    return Heard(tile_uuid=tile, source=source, at=at, **kw)  # pyright: ignore[reportArgumentType]


async def test_only_a_full_owner_sees_or_writes_sightings(
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    store = SqlSightings(maker)
    tile = uuid.uuid4().hex
    await store.record(OWNER, _heard(tile, rssi=-70, place_name="Near the box"))

    assert [r.place_name for r in (await store.recent(OWNER, [tile]))[tile]] == ["Near the box"]
    dev_pid, dev_sid = await _device(maker, "phone")
    others: list[SessionContext] = [
        scoped_owner("location"),
        scoped_owner("general"),
        UNSCOPED,
        device_context(dev_pid, dev_sid),
    ]
    for ctx in others:
        assert await store.recent(ctx, [tile]) == {}, ctx
        with pytest.raises(DBAPIError):
            await store.record(ctx, _heard(uuid.uuid4().hex))
        # Their forget, update or delete is a no-op, not a change to the owner's history.
        await store.forget(ctx)
        async with scoped_session(maker, ctx) as s:
            for sql in (
                "UPDATE app.tile_sightings SET heard = 99 WHERE tile_uuid = :t",
                "DELETE FROM app.tile_sightings WHERE tile_uuid = :t",
            ):
                done = cast(CursorResult[Any], await s.execute(text(sql), {"t": tile}))
                assert done.rowcount == 0, (ctx, sql)
    assert tile in await store.recent(OWNER, [tile])


async def test_a_visit_merges_and_a_gap_starts_a_new_one(
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    store = SqlSightings(maker)
    tile = uuid.uuid4().hex
    await store.record(OWNER, _heard(tile, rssi=-80))
    await store.record(OWNER, _heard(tile, rssi=-60, at=NOW + timedelta(minutes=4)))
    await store.record(OWNER, _heard(tile, rssi=-75, at=NOW + timedelta(minutes=6)))
    await store.record(OWNER, _heard(tile, rssi=-90, at=NOW + timedelta(hours=2)))
    phone = _heard(tile, source="phone", lat=40.0, lon=-75.0, accuracy_m=9.0, rssi=-85)
    await store.record(OWNER, phone)

    rows = (await store.recent(OWNER, [tile]))[tile]
    assert [(r.source, r.heard) for r in rows] == [("box", 1), ("box", 3), ("phone", 1)]
    merged = rows[1]
    assert merged.first_at == NOW and merged.last_at == NOW + timedelta(minutes=6)
    assert merged.best_rssi == -60 and merged.last_rssi == -75


async def test_forget_keeps_only_the_tiles_still_linked(
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    store = SqlSightings(maker)
    tile, kept = uuid.uuid4().hex, uuid.uuid4().hex
    await store.record(OWNER, _heard(tile))
    await store.record(OWNER, _heard(kept))
    await store.forget(OWNER, keep=[kept])
    assert list(await store.recent(OWNER, [tile, kept])) == [kept]
    await store.forget(OWNER)
    assert await store.recent(OWNER, [tile]) == {}
    async with scoped_session(maker, OWNER) as s:
        assert (await s.execute(text("SELECT count(*) FROM app.tile_sightings"))).scalar() == 0


async def test_jervs_widened_read_sees_the_tiles_and_a_narrowed_chat_does_not(
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    # `where_are_my_tiles` reads as `agent/locationtools._jerv_gate` widens a turn once its
    # Location switch allows it: the full owner, names held to general + location. The chat's
    # own narrowed session, which the gate replaces, must still see nothing.
    store = SqlSightings(maker)
    settings = SqlSettingsStore(maker)
    tile = uuid.uuid4().hex
    await settings.set_tile_trackers(
        OWNER, [{"tile_uuid": tile, "name": "Keys", "archetype": "", "auth_key": "k"}]
    )
    await store.record(OWNER, _heard(tile, place_name="Near the box"))
    linked = LinkedTiles(settings, store)

    widened = replace(OWNER, owner_scoped=False, domain_scopes=NAME_SCOPES)
    ((name, visits),) = await linked.whereabouts(widened)
    assert name == "Keys" and [v.place_name for v in visits] == ["Near the box"]
    for narrowed in (scoped_owner(*NAME_SCOPES), scoped_owner("general")):
        # The settings row is the owner's (`is_owner`), so the Tile is listed; its visit is
        # what the sightings table's firewall hides.
        assert await linked.whereabouts(narrowed) == [("Keys", [])], narrowed
    await settings.set_tile_trackers(OWNER, [])
    await store.forget(OWNER)
