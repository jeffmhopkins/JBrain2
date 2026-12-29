"""The devices the owner watches on the home Wi-Fi, and their history (migration 0423).

Location data behind the location firewall: every query runs on a full-owner session, and a
narrowed one (an agent's, a device key's) sees nothing. Only devices the owner added are
ever written here.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.db.session import SessionContext, scoped_session

# A phone asleep or on the edge of the Wi-Fi misses a check or two; five minutes rides that
# out. An always-on device can be told a minute.
DEFAULT_OFFLINE_AFTER_S = 300
# Two checks' worth: a wait shorter than that turns one missed check into a departure.
MIN_OFFLINE_AFTER_S = 60
# What the sidecar answers for in one request.
MAX_DEVICES = 64

_COLS = (
    "id, name, mac, host(last_ip) AS last_ip, offline_after_s, notify_offline, notify_online,"
    " online, state_since, last_seen_at, created_at"
)


class DuplicateDeviceError(ValueError):
    """That MAC is already watched."""


class TooManyDevicesError(ValueError):
    """The watch list is full (`MAX_DEVICES`)."""


@dataclass(frozen=True)
class Device:
    id: str
    name: str
    mac: str
    last_ip: str | None
    offline_after_s: int
    # A push when it leaves the Wi-Fi, and when it is back on it: each its own switch.
    notify_offline: bool
    notify_online: bool
    # None until the first check after it was added.
    online: bool | None
    state_since: datetime | None
    last_seen_at: datetime | None
    created_at: datetime


@dataclass(frozen=True)
class Span:
    """One stretch online. `offline_at` is when it was last seen (when it really left);
    `closed_at` is when the box decided so, a wait later. Both None while still online."""

    online_at: datetime
    last_seen_at: datetime
    offline_at: datetime | None
    closed_at: datetime | None


def _device(row: object) -> Device:
    r = row._mapping  # type: ignore[attr-defined]
    return Device(
        id=str(r["id"]),
        name=r["name"],
        mac=r["mac"],
        last_ip=r["last_ip"],
        offline_after_s=int(r["offline_after_s"]),
        notify_offline=bool(r["notify_offline"]),
        notify_online=bool(r["notify_online"]),
        online=r["online"],
        state_since=r["state_since"],
        last_seen_at=r["last_seen_at"],
        created_at=r["created_at"],
    )


def _uuid(value: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(value)
    except ValueError:
        return None


class SqlLanDevices:
    def __init__(self, maker: async_sessionmaker[AsyncSession]) -> None:
        self._maker = maker

    async def list(self, ctx: SessionContext) -> list[Device]:
        async with scoped_session(self._maker, ctx) as s:
            rows = await s.execute(text(f"SELECT {_COLS} FROM app.lan_devices ORDER BY name, id"))
            return [_device(r) for r in rows]

    async def get(self, ctx: SessionContext, device_id: str) -> Device | None:
        did = _uuid(device_id)
        if did is None:
            return None
        async with scoped_session(self._maker, ctx) as s:
            row = (
                await s.execute(
                    text(f"SELECT {_COLS} FROM app.lan_devices WHERE id = :id"), {"id": did}
                )
            ).first()
            return _device(row) if row else None

    async def add(
        self,
        ctx: SessionContext,
        *,
        name: str,
        mac: str,
        offline_after_s: int = DEFAULT_OFFLINE_AFTER_S,
        notify_offline: bool = True,
        notify_online: bool = True,
    ) -> Device:
        try:
            async with scoped_session(self._maker, ctx) as s:
                count = (await s.execute(text("SELECT count(*) FROM app.lan_devices"))).scalar()
                if (count or 0) >= MAX_DEVICES:
                    raise TooManyDevicesError(f"at most {MAX_DEVICES} devices can be watched")
                row = (
                    await s.execute(
                        text(
                            "INSERT INTO app.lan_devices"
                            " (name, mac, offline_after_s, notify_offline, notify_online)"
                            f" VALUES (:name, :mac, :wait, :off, :on) RETURNING {_COLS}"
                        ),
                        {
                            "name": name,
                            "mac": mac,
                            "wait": offline_after_s,
                            "off": notify_offline,
                            "on": notify_online,
                        },
                    )
                ).one()
                return _device(row)
        except IntegrityError as exc:
            if "lan_devices_mac_key" in str(exc.orig):
                raise DuplicateDeviceError("that device is already watched") from exc
            raise

    async def update(
        self,
        ctx: SessionContext,
        device_id: str,
        *,
        name: str | None = None,
        offline_after_s: int | None = None,
        notify_offline: bool | None = None,
        notify_online: bool | None = None,
    ) -> Device | None:
        did = _uuid(device_id)
        if did is None:
            return None
        async with scoped_session(self._maker, ctx) as s:
            row = (
                await s.execute(
                    text(
                        "UPDATE app.lan_devices SET name = COALESCE(:name, name),"
                        " offline_after_s = COALESCE(:wait, offline_after_s),"
                        " notify_offline = COALESCE(:off, notify_offline),"
                        " notify_online = COALESCE(:on, notify_online)"
                        f" WHERE id = :id RETURNING {_COLS}"
                    ),
                    {
                        "id": did,
                        "name": name,
                        "wait": offline_after_s,
                        "off": notify_offline,
                        "on": notify_online,
                    },
                )
            ).first()
            return _device(row) if row else None

    async def remove(self, ctx: SessionContext, device_id: str) -> bool:
        """Stop watching it; its history goes with it (ON DELETE CASCADE)."""
        did = _uuid(device_id)
        if did is None:
            return False
        async with scoped_session(self._maker, ctx) as s:
            row = (
                await s.execute(
                    text("DELETE FROM app.lan_devices WHERE id = :id RETURNING id"), {"id": did}
                )
            ).first()
            return row is not None

    async def spans(
        self,
        ctx: SessionContext,
        device_id: str,
        *,
        since: datetime,
        until: datetime | None = None,
        limit: int = 500,
    ) -> list[Span]:
        """Its stretches online that were still going at or after `since` and, with `until`,
        began before it, newest first."""
        did = _uuid(device_id)
        if did is None:
            return []
        async with scoped_session(self._maker, ctx) as s:
            rows = await s.execute(
                text(
                    "SELECT online_at, last_seen_at, offline_at, closed_at"
                    " FROM app.lan_device_spans WHERE device_id = :id"
                    " AND (offline_at IS NULL OR offline_at >= :since)"
                    " AND (CAST(:until AS timestamptz) IS NULL OR online_at < :until)"
                    " ORDER BY online_at DESC LIMIT :limit"
                ),
                {"id": did, "since": since, "until": until, "limit": limit},
            )
            return [Span(*r) for r in rows]

    async def seen(self, ctx: SessionContext, device: Device, *, ip: str, at: datetime) -> None:
        """It answered: extend its open stretch, or open one if it was offline or new."""
        async with scoped_session(self._maker, ctx) as s:
            await s.execute(
                text(
                    "UPDATE app.lan_devices SET last_ip = CAST(:ip AS inet), last_seen_at = :at,"
                    " online = true,"
                    " state_since = CASE WHEN online IS TRUE THEN state_since ELSE :at END"
                    " WHERE id = :id"
                ),
                {"id": uuid.UUID(device.id), "ip": ip, "at": at},
            )
            if device.online:
                done = await s.execute(
                    text(
                        "UPDATE app.lan_device_spans SET last_seen_at = :at"
                        " WHERE device_id = :id AND closed_at IS NULL RETURNING id"
                    ),
                    {"id": uuid.UUID(device.id), "at": at},
                )
                if done.first() is not None:
                    return
            # Only for a device still watched: one removed mid-check has nothing to extend.
            await s.execute(
                text(
                    "INSERT INTO app.lan_device_spans (device_id, online_at, last_seen_at)"
                    " SELECT id, :at, :at FROM app.lan_devices WHERE id = :id"
                    " ON CONFLICT DO NOTHING"
                ),
                {"id": uuid.UUID(device.id), "at": at},
            )

    async def gone(self, ctx: SessionContext, device: Device, *, at: datetime) -> None:
        """It counts as offline now: close its stretch at when it was last seen."""
        async with scoped_session(self._maker, ctx) as s:
            await s.execute(
                # Offline since it was last seen, not since the box decided a wait later.
                text(
                    "UPDATE app.lan_devices SET online = false,"
                    " state_since = COALESCE(last_seen_at, :at) WHERE id = :id"
                ),
                {"id": uuid.UUID(device.id), "at": at},
            )
            await s.execute(
                text(
                    "UPDATE app.lan_device_spans SET offline_at = last_seen_at, closed_at = :at"
                    " WHERE device_id = :id AND closed_at IS NULL"
                ),
                {"id": uuid.UUID(device.id), "at": at},
            )

    async def first_absent(self, ctx: SessionContext, device: Device, *, at: datetime) -> None:
        """A new device that didn't answer its first check: offline from now, no history."""
        async with scoped_session(self._maker, ctx) as s:
            await s.execute(
                text(
                    "UPDATE app.lan_devices SET online = false, state_since = :at"
                    " WHERE id = :id AND online IS NULL"
                ),
                {"id": uuid.UUID(device.id), "at": at},
            )


def online_seconds(spans: list[Span], start: datetime, end: datetime) -> float:
    """How long the spans cover between `start` and `end`. A stretch still open runs to
    `end`; a closed one ends when the device was last seen."""
    total = 0.0
    for s in spans:
        stop = s.offline_at or end
        lo, hi = max(s.online_at, start), min(stop, end)
        if hi > lo:
            total += (hi - lo).total_seconds()
    return total
