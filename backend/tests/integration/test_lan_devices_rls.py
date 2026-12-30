"""Watched home-network devices against real Postgres: RLS isolation per CLAUDE.md rule 3
(migration 0423), and the history SQL.

Whether a household's phones are home is location data, so both tables take the location
firewall: only a full owner reads or writes them. A location-scoped read, a general one, a
device key and an unscoped session see nothing and can write nothing.
"""

from datetime import UTC, datetime, timedelta
from typing import Any, cast

import pytest
from sqlalchemy import CursorResult, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker

from jbrain.agent.lantools import build_lan_handlers
from jbrain.agent.loop import ToolContext, ToolOutput
from jbrain.db.session import SessionContext, device_context, scoped_session
from jbrain.lanwatch.devices import (
    MAX_DEVICES,
    DuplicateDeviceError,
    SqlLanDevices,
    TooManyDevicesError,
    online_seconds,
)
from jbrain.lanwatch.watch import WatchStatus
from tests.conftest import docker_available
from tests.integration.test_location_rls import _device, maker  # noqa: F401
from tests.integration.test_rls import OWNER, UNSCOPED, database_url, scoped_owner  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

NOW = datetime(2026, 12, 29, 1, 0, tzinfo=UTC)


async def test_only_a_full_owner_sees_or_writes_devices(
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    store = SqlLanDevices(maker)
    d = await store.add(OWNER, name="Jeff's Pixel", mac="6a:00:00:00:00:01", notify_online=False)
    await store.seen(OWNER, d, ip="192.168.1.54", at=NOW)
    dev_pid, dev_sid = await _device(maker, "phone")
    others: list[SessionContext] = [
        scoped_owner("location"),
        scoped_owner("general"),
        UNSCOPED,
        device_context(dev_pid, dev_sid),
    ]
    for ctx in others:
        assert await store.list(ctx) == [], ctx
        assert await store.spans(ctx, d.id, since=NOW - timedelta(days=1)) == [], ctx
        with pytest.raises(DBAPIError):
            await store.add(ctx, name="x", mac="6a:00:00:00:00:02")
        assert await store.remove(ctx, d.id) is False
        async with scoped_session(maker, ctx) as s:
            for sql in (
                "UPDATE app.lan_devices SET name = 'x' WHERE id = :id",
                "UPDATE app.lan_device_spans SET last_seen_at = now() WHERE device_id = :id",
                "DELETE FROM app.lan_device_spans WHERE device_id = :id",
            ):
                done = cast(CursorResult[Any], await s.execute(text(sql), {"id": d.id}))
                assert done.rowcount == 0, (ctx, sql)
    kept = await store.get(OWNER, d.id)
    assert kept is not None and kept.name == "Jeff's Pixel"
    assert len(await store.spans(OWNER, d.id, since=NOW - timedelta(days=1))) == 1


async def test_a_stretch_opens_extends_closes_and_goes_with_the_device(
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    store = SqlLanDevices(maker)
    d = await store.add(OWNER, name="TV", mac="00:11:22:33:44:55", offline_after_s=60)
    with pytest.raises(DuplicateDeviceError):
        await store.add(OWNER, name="TV again", mac="00:11:22:33:44:55")
    await store.seen(OWNER, d, ip="192.168.1.30", at=NOW)
    d = await store.get(OWNER, d.id)
    assert d is not None and d.online and d.last_ip == "192.168.1.30" and d.state_since == NOW
    await store.seen(OWNER, d, ip="192.168.1.30", at=NOW + timedelta(seconds=30))
    await store.gone(OWNER, d, at=NOW + timedelta(seconds=120))
    d = await store.get(OWNER, d.id)
    # Offline since it was last seen, not since the box decided.
    assert d is not None and d.online is False and d.state_since == NOW + timedelta(seconds=30)
    await store.seen(OWNER, d, ip="192.168.1.31", at=NOW + timedelta(seconds=300))
    spans = await store.spans(OWNER, d.id, since=NOW - timedelta(days=1))
    assert [(s.online_at, s.offline_at, s.closed_at) for s in spans] == [
        (NOW + timedelta(seconds=300), None, None),
        (NOW, NOW + timedelta(seconds=30), NOW + timedelta(seconds=120)),
    ]
    assert online_seconds(spans, NOW, NOW + timedelta(seconds=330)) == 60
    # `until` keeps a stretch that began after the window out of it.
    before = await store.spans(
        OWNER, d.id, since=NOW - timedelta(days=1), until=NOW + timedelta(seconds=300)
    )
    assert [s.online_at for s in before] == [NOW]
    # New devices push both ways; each switch then changes on its own.
    assert d.notify_offline and d.notify_online
    changed = await store.update(OWNER, d.id, name="Living room TV", notify_offline=False)
    assert changed is not None and changed.name == "Living room TV"
    assert (changed.notify_offline, changed.notify_online) == (False, True)
    assert changed.offline_after_s == 60
    assert await store.remove(OWNER, d.id) is True
    async with scoped_session(maker, OWNER) as s:
        left = await s.execute(
            text("SELECT count(*) FROM app.lan_device_spans WHERE device_id = :id"), {"id": d.id}
        )
        assert left.scalar() == 0


async def test_a_new_device_that_never_answered(
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    store = SqlLanDevices(maker)
    d = await store.add(OWNER, name="Printer", mac="00:11:22:33:44:66")
    assert d.online is None
    await store.first_absent(OWNER, d, at=NOW)
    got = await store.get(OWNER, d.id)
    assert got is not None and got.online is False and got.state_since == NOW
    assert await store.spans(OWNER, d.id, since=NOW - timedelta(days=1)) == []
    assert await store.get(OWNER, "not-a-uuid") is None
    assert await store.update(OWNER, "not-a-uuid", name="x") is None
    assert await store.remove(OWNER, "not-a-uuid") is False
    assert await store.spans(OWNER, "not-a-uuid", since=NOW) == []


async def test_two_overlapping_checks_keep_one_open_stretch(
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    store = SqlLanDevices(maker)
    d = await store.add(OWNER, name="Tablet", mac="00:11:22:33:44:77", offline_after_s=60)
    # Both checks read it offline before either wrote: the second opens nothing new.
    await store.seen(OWNER, d, ip="192.168.1.40", at=NOW)
    await store.seen(OWNER, d, ip="192.168.1.40", at=NOW + timedelta(seconds=5))
    spans = await store.spans(OWNER, d.id, since=NOW - timedelta(days=1))
    assert [s.online_at for s in spans] == [NOW]
    await store.remove(OWNER, d.id)
    # A device removed mid-check gets no stretch, and no error.
    await store.seen(OWNER, d, ip="192.168.1.40", at=NOW + timedelta(seconds=10))


async def test_the_wait_floor_and_the_cap(
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    store = SqlLanDevices(maker)
    with pytest.raises(DBAPIError):
        await store.add(OWNER, name="Too eager", mac="00:11:22:33:44:88", offline_after_s=30)
    for d in await store.list(OWNER):
        await store.remove(OWNER, d.id)
    for i in range(MAX_DEVICES):
        await store.add(OWNER, name=f"Device {i}", mac=f"02:00:00:00:00:{i:02x}")
    with pytest.raises(TooManyDevicesError):
        await store.add(OWNER, name="One more", mac="02:00:00:00:01:00")


async def test_the_brain_chats_wifi_reads_follow_the_firewall(
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    """The chat tools (agent/lantools.py) on the real store: a chat holding `location` reads
    the devices as the full owner; one without it is refused, and its own narrowed session
    could read nothing anyway."""
    store = SqlLanDevices(maker)
    for old in await store.list(OWNER):
        await store.remove(OWNER, old.id)
    d = await store.add(OWNER, name="Brain Pixel", mac="6a:00:00:00:00:07")
    await store.seen(OWNER, d, ip="192.168.1.57", at=datetime.now(UTC))
    now = datetime.now(UTC)
    # The api's watch has looked just now, so the state now is known.
    handlers = build_lan_handlers(store, status=lambda: WatchStatus("ok", now, now))
    location = scoped_owner("general", "location")
    chat = ToolContext(session=location, scopes=("general", "location"))
    out = await handlers["wifi_devices"]({}, chat)
    assert "Brain Pixel: online since" in out
    out = await handlers["wifi_device_history"]({"device": "brain pixel"}, chat)
    assert isinstance(out, ToolOutput) and not out.failed and out.startswith("Brain Pixel, ")
    general = ToolContext(session=scoped_owner("general"), scopes=("general",))
    for name in ("wifi_devices", "wifi_device_history"):
        out = await handlers[name]({"device": "brain pixel"}, general)
        assert (
            isinstance(out, ToolOutput)
            and out.failed
            and "Location isn't available in this chat" in out
        )
    # The gate is what widens the session: the chat's own narrowed one sees no device.
    assert await store.list(location) == []
