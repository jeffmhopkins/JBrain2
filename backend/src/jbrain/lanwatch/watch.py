"""The watched devices' check, every `INTERVAL_S`, and what a change does.

One check asks the `lanwatch` sidecar about every watched device at the address it last
answered on (a unicast nudge each), then sweeps the LAN only for the ones it didn't find
there (a new DHCP lease, or a device just added). A device that answers is online; one that
hasn't answered for its own `offline_after_s` is offline, with its stretch closed at when it
was last seen. A check the sidecar couldn't run changes nothing: a box that can't see the
network must never announce that everyone left.

A device that goes offline or comes back raises a push when its `notify` switch is on, saying
when the box noticed and when it was last seen, so the owner can read the delay. The first
check after a device is added only learns its state, and says nothing.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import structlog

from jbrain.db.session import SessionContext
from jbrain.lanwatch.devices import Device, SqlLanDevices
from jbrain.lanwatch.sidecar import LanwatchError
from jbrain.notify.bus import Notification, NotifyBus, notify_owner

log = structlog.get_logger()

# Each check takes ~10 s (20 s when it also sweeps), so 30 s apart keeps the online push
# within a minute of the phone joining.
INTERVAL_S = 30.0
KIND = "lan_device"


class Presence(Protocol):
    async def presence(
        self, macs: list[str], hints: list[str] | None = None, *, sweep: bool = True
    ) -> dict[str, Any]: ...


@dataclass(frozen=True)
class Change:
    device: Device
    # "online" or "offline".
    transition: str
    noticed_at: datetime
    # When it was last seen: for "offline", when it really left.
    last_seen_at: datetime | None


def _answers(result: dict[str, Any]) -> dict[str, str]:
    """mac -> the address it answered on, for each device present."""
    out: dict[str, str] = {}
    for row in result.get("devices") or []:
        if isinstance(row, dict) and row.get("present") and isinstance(row.get("ip"), str):
            out[str(row.get("mac"))] = row["ip"]
    return out


async def look(sidecar: Presence, devices: Sequence[Device]) -> dict[str, str]:
    """Which devices answer now, mac -> address. Raises LanwatchError if it couldn't look."""
    found: dict[str, str] = {}
    known = [d for d in devices if d.last_ip]
    if known:
        found = _answers(
            await sidecar.presence(
                [d.mac for d in known], [d.last_ip for d in known if d.last_ip], sweep=False
            )
        )
    missing = [d for d in devices if d.mac not in found]
    if missing:
        found |= _answers(
            await sidecar.presence(
                [d.mac for d in missing], [d.last_ip for d in missing if d.last_ip], sweep=True
            )
        )
    return found


async def check_once(
    store: SqlLanDevices, sidecar: Presence, ctx: SessionContext, *, now: datetime | None = None
) -> list[Change]:
    devices = await store.list(ctx)
    if not devices:
        return []
    try:
        found = await look(sidecar, devices)
    except LanwatchError as exc:
        log.warning("lan.check_failed", error=str(exc))
        return []
    now = now or datetime.now(UTC)
    changes: list[Change] = []
    for d in devices:
        ip = found.get(d.mac)
        if ip is not None:
            await store.seen(ctx, d, ip=ip, at=now)
            if d.online is False:
                changes.append(Change(d, "online", now, now))
        elif d.online is None:
            await store.first_absent(ctx, d, at=now)
        elif d.online and (
            d.last_seen_at is None or (now - d.last_seen_at).total_seconds() >= d.offline_after_s
        ):
            await store.gone(ctx, d, at=now)
            changes.append(Change(d, "offline", now, d.last_seen_at))
    return changes


def _clock(at: datetime, zone: ZoneInfo) -> str:
    return at.astimezone(zone).strftime("%-I:%M:%S %p")


def note_for(change: Change, tz: str | None) -> Notification:
    try:
        zone = ZoneInfo(tz or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        zone = ZoneInfo("UTC")
    name = change.device.name
    noticed = _clock(change.noticed_at, zone)
    if change.transition == "online":
        title, body = f"{name} is on the Wi-Fi", f"The box noticed at {noticed}."
    else:
        seen = _clock(change.last_seen_at, zone) if change.last_seen_at else "unknown"
        title = f"{name} left the Wi-Fi"
        body = f"Last seen at {seen}. The box noticed at {noticed}."
    # No collapse key: the owner testing it wants to see both the leaving and the coming back.
    return Notification(kind=KIND, title=title, body=body)


def announce(bus: NotifyBus | None, changes: Sequence[Change], tz: str | None) -> None:
    for c in changes:
        log.info("lan.device_changed", device_id=c.device.id, transition=c.transition)
        if c.device.notify:
            notify_owner(bus, note_for(c, tz))


async def run_loop(
    store: SqlLanDevices,
    sidecar: Callable[[], Presence | None],
    owner_ctx: Callable[[], Awaitable[SessionContext | None]],
    *,
    bus: NotifyBus | None,
    timezone: Callable[[SessionContext], Awaitable[str | None]],
    on_changes: Callable[[SessionContext, list[Change]], Awaitable[None]] | None = None,
    interval: float = INTERVAL_S,
) -> None:
    """Check forever. A blip is logged and the next check goes on."""
    while True:
        try:
            ctx = await owner_ctx()
            car = sidecar()
            if ctx is not None and car is not None:
                changes = await check_once(store, car, ctx)
                if changes:
                    announce(bus, changes, await timezone(ctx))
                    if on_changes is not None:
                        await on_changes(ctx, changes)
        except Exception as exc:  # noqa: BLE001 - one bad check must not end the watching
            log.warning("lan.loop_error", error=repr(exc))
        await asyncio.sleep(interval)
