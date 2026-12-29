"""The watched devices' check, every `INTERVAL_S`, and what a change does.

One check asks the `lanwatch` sidecar about every watched device at the address it last
answered on (a unicast nudge each), then sweeps the LAN only for the ones it didn't find
there (a new DHCP lease, or a device just added). A device that answers is online; one that
hasn't answered for its own `offline_after_s` is offline, with its stretch closed at when it
was last seen. A check the sidecar couldn't run changes nothing: a box that can't see the
network must never announce that everyone left.

Coming back is also watched for fast (`run_fast_loop`): about every 2 s the devices that are
offline are asked about at their last address alone, with a short settle, so the push lands
within a few seconds of the phone rejoining (owner, 2026-12-29: "within a couple seconds of a
device coming back online"), typically 2-4 s. Going offline stays slow on purpose, since a
sleeping phone misses checks. Both share one lock, which the round lets go between its
unicast and its sweep, and each re-reads the devices under it before writing, so a change is
applied, pushed and woken on once.

A device that goes offline or comes back raises a push when its `notify` switch is on, saying
when the box noticed and when it was last seen, so the owner can read the delay. The first
check after a device is added only learns its state, and says nothing.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import structlog

from jbrain.db.session import SessionContext
from jbrain.lanwatch.devices import Device, SqlLanDevices
from jbrain.lanwatch.sidecar import BUSY_STATUS, LanwatchError
from jbrain.notify.bus import Notification, NotifyBus, notify_owner

log = structlog.get_logger()

# Checks start 30 s apart (one takes ~10 s, ~20 s when it also sweeps), which keeps the
# online push within a minute of the phone joining.
INTERVAL_S = 30.0
# How often a device already offline is swept for, in case it came back on a new address (the
# fast lane only asks at its last one). A /24 sweep is ~250 broadcasts, and a phone's address
# on the house's network rarely changes, so this stays slow.
SWEEP_EVERY_S = 300.0
# The fast lane: how often it looks at the offline devices, and how long the sidecar waits for
# their answers. A device back on the Wi-Fi answers the kernel's first broadcast ARP within a
# second; the 30 s round keeps the full 10 s for one dozing.
FAST_INTERVAL_S = 2.0
FAST_SETTLE_S = 1.5
KIND = "lan_device"


class Busy(Exception):
    """The sidecar was running another check (the owner's discover) past its wait: this
    round is skipped, which is not the box failing to see the Wi-Fi."""


async def sharing_allows(source: Any, ctx: SessionContext, now: datetime) -> bool:
    """The owner's location sharing switch, as the Tile listener's: whether the household is
    home is location data, so nothing on the LAN is looked at while it is paused. No source
    on the box is "paused": the check fails closed."""
    if source is None:
        return False
    return bool((await source.sharing(ctx, now)).allows(now))


class Presence(Protocol):
    async def presence(
        self,
        macs: list[str],
        hints: list[str] | None = None,
        *,
        sweep: bool = True,
        settle: float | None = None,
        wait: bool = True,
    ) -> dict[str, Any]: ...


@dataclass(frozen=True)
class Change:
    device: Device
    # "online" or "offline".
    transition: str
    noticed_at: datetime
    # When it was last seen: for "offline", when it really left.
    last_seen_at: datetime | None


@dataclass(frozen=True)
class WatchStatus:
    """How the last check went, for the Home network screen: "ok" (it looked), "failed" (the
    sidecar couldn't), or "paused" (location sharing is off, so nothing is checked).
    `checked_at` is the last check that looked, so a failure can say since when."""

    state: str
    at: datetime
    checked_at: datetime | None


def _answers(result: dict[str, Any]) -> dict[str, str]:
    """mac -> the address it answered on, for each device present."""
    out: dict[str, str] = {}
    for row in result.get("devices") or []:
        if isinstance(row, dict) and row.get("present") and isinstance(row.get("ip"), str):
            out[str(row.get("mac"))] = row["ip"]
    return out


async def _unicast(sidecar: Presence, devices: Sequence[Device]) -> dict[str, str]:
    """Which devices answer at the address they last answered on, mac -> address."""
    known = [d for d in devices if d.last_ip]
    if not known:
        return {}
    return _answers(
        await sidecar.presence(
            [d.mac for d in known], [d.last_ip for d in known if d.last_ip], sweep=False
        )
    )


async def _sweep(
    sidecar: Presence, devices: Sequence[Device], found: dict[str, str], *, sweep_all: bool
) -> dict[str, str]:
    """The devices the unicast missed that are worth a sweep, found anywhere on the LAN.

    A device that was online and just missed its unicast is swept for at once (a new DHCP
    lease is the likely reason), as is one never checked. One already offline (a phone
    away all day, a wrong MAC) is swept for only when `sweep_all`: otherwise it would
    broadcast across the house on every check for as long as it stays away. Coming back on
    its old address it is still found at once, by the unicast and the fast lane."""
    missing = [d for d in devices if d.mac not in found and (sweep_all or d.online is not False)]
    if not missing:
        return {}
    return _answers(
        await sidecar.presence(
            [d.mac for d in missing], [d.last_ip for d in missing if d.last_ip], sweep=True
        )
    )


async def _apply(
    store: SqlLanDevices, ctx: SessionContext, d: Device, ip: str | None, now: datetime
) -> Change | None:
    if ip is not None:
        await store.seen(ctx, d, ip=ip, at=now)
        return Change(d, "online", now, now) if d.online is False else None
    if d.online is None:
        await store.first_absent(ctx, d, at=now)
    elif d.online and (
        d.last_seen_at is None or (now - d.last_seen_at).total_seconds() >= d.offline_after_s
    ):
        await store.gone(ctx, d, at=now)
        return Change(d, "offline", now, d.last_seen_at)
    return None


async def check_once(
    store: SqlLanDevices,
    sidecar: Presence,
    ctx: SessionContext,
    *,
    now: datetime | None = None,
    sweep_all: bool = True,
    lock: asyncio.Lock | None = None,
) -> list[Change] | None:
    """The changes this check found, or None when it couldn't look at the network.

    `lock` is shared with the fast lane, and let go between the unicast and the sweep, so
    the fast lane is never blind for a whole round. The devices are read again before
    anything is written, so a return the fast lane applied in that gap is not applied
    (and pushed) twice."""
    lock = lock or asyncio.Lock()
    try:
        async with lock:
            devices = await store.list(ctx)
            if not devices:
                return []
            found = await _unicast(sidecar, devices)
        async with lock:
            found |= await _sweep(sidecar, devices, found, sweep_all=sweep_all)
            return await _apply_all(store, ctx, await store.list(ctx), found, now)
    except LanwatchError as exc:
        if exc.status == BUSY_STATUS:
            raise Busy(str(exc)) from exc
        log.warning("lan.check_failed", error=str(exc))
        return None


async def _apply_all(
    store: SqlLanDevices,
    ctx: SessionContext,
    devices: Sequence[Device],
    found: dict[str, str],
    now: datetime | None,
) -> list[Change]:
    now = now or datetime.now(UTC)
    changes: list[Change] = []
    for d in devices:
        # One device's write failing (removed mid-check, say) must not cost the others
        # their change: each is committed on its own, so a lost push is never resent.
        try:
            change = await _apply(store, ctx, d, found.get(d.mac), now)
        except Exception as exc:  # noqa: BLE001 - the rest of the check still counts
            log.warning("lan.device_write_failed", device_id=d.id, error=repr(exc))
            continue
        if change is not None:
            changes.append(change)
    return changes


async def fast_once(
    store: SqlLanDevices,
    sidecar: Presence,
    ctx: SessionContext,
    *,
    allowed: Callable[[SessionContext, datetime], Awaitable[bool]] | None = None,
    now: datetime | None = None,
) -> list[Change] | None:
    """The fast lane's look: the offline devices with a known address, asked about there
    alone, without queueing behind another check. Only a device answering changes anything;
    one still away is the 30 s round's to judge. None when it couldn't look; Busy when the
    sidecar was running another check."""
    away = [d for d in await store.list(ctx) if d.online is False and d.last_ip]
    if not away:
        return []
    if allowed is not None and not await allowed(ctx, datetime.now(UTC)):
        return []
    try:
        found = _answers(
            await sidecar.presence(
                [d.mac for d in away],
                [d.last_ip for d in away if d.last_ip],
                sweep=False,
                settle=FAST_SETTLE_S,
                wait=False,
            )
        )
    except LanwatchError as exc:
        if exc.status == BUSY_STATUS:
            raise Busy(str(exc)) from exc
        # Every 2 s while the sidecar is down: the 30 s round already warns about it.
        log.debug("lan.fast_failed", error=str(exc))
        return None
    now = now or datetime.now(UTC)
    changes: list[Change] = []
    for d in away:
        ip = found.get(d.mac)
        if ip is None:
            continue
        try:
            change = await _apply(store, ctx, d, ip, now)
        except Exception as exc:  # noqa: BLE001 - the rest of the look still counts
            log.warning("lan.device_write_failed", device_id=d.id, error=repr(exc))
            continue
        if change is not None:
            changes.append(change)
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
    allowed: Callable[[SessionContext, datetime], Awaitable[bool]] | None = None,
    on_changes: Callable[[SessionContext, list[Change]], Awaitable[None]] | None = None,
    on_status: Callable[[WatchStatus], None] | None = None,
    interval: float = INTERVAL_S,
    clock: Callable[[], float] = time.monotonic,
    lock: asyncio.Lock | None = None,
) -> None:
    """Check forever. A blip is logged and the next check goes on.

    `allowed` is the owner's location sharing switch, as the Tile listener's: whether the
    household is home is location data, so while sharing is paused nothing is checked,
    recorded or pushed. `lock` is shared with the fast lane: a round waits for its look to
    finish, never the other way round."""
    lock = lock or asyncio.Lock()
    swept = float("-inf")
    checked_at: datetime | None = None
    last_state: str | None = None

    reported = False

    def report(state: str) -> None:
        nonlocal reported, last_state
        reported = True
        last_state = state
        if on_status is not None:
            on_status(WatchStatus(state, datetime.now(UTC), checked_at))

    while True:
        started = clock()
        reported = False
        try:
            ctx = await owner_ctx()
            car = sidecar()
            ok = ctx is not None and car is not None
            if ok and allowed is not None and ctx is not None:
                ok = await allowed(ctx, datetime.now(UTC))
                if not ok:
                    report("paused")
            if ok and ctx is not None and car is not None:
                sweep_all = started - swept >= SWEEP_EVERY_S
                try:
                    changes = await check_once(store, car, ctx, sweep_all=sweep_all, lock=lock)
                except Busy:
                    log.info("lan.check_skipped_busy")
                    # The sidecar answered, busy with the owner's discover: the watch is
                    # still alive, so a screen open on it must not read the round as stale.
                    if last_state == "ok":
                        report("ok")
                    await asyncio.sleep(max(1.0, interval - (clock() - started)))
                    continue
                if changes is not None:
                    checked_at = datetime.now(UTC)
                report("failed" if changes is None else "ok")
                # Only a check that looked counts as the sweep; a failed one tries again next.
                if sweep_all and changes is not None:
                    swept = started
                if changes:
                    announce(bus, changes, await timezone(ctx))
                    if on_changes is not None:
                        await on_changes(ctx, changes)
        except Exception as exc:  # noqa: BLE001 - one bad check must not end the watching
            log.warning("lan.loop_error", error=repr(exc))
            # Said, so the screen doesn't go on showing the last good check as current. A
            # hook that throws after the round already reported (the push, the tasks) only
            # logs: the check itself still looked.
            if not reported:
                report("failed")
        await asyncio.sleep(max(1.0, interval - (clock() - started)))


async def run_fast_loop(
    store: SqlLanDevices,
    sidecar: Callable[[], Presence | None],
    owner_ctx: Callable[[], Awaitable[SessionContext | None]],
    *,
    bus: NotifyBus | None,
    timezone: Callable[[SessionContext], Awaitable[str | None]],
    lock: asyncio.Lock,
    allowed: Callable[[SessionContext, datetime], Awaitable[bool]] | None = None,
    on_changes: Callable[[SessionContext, list[Change]], Awaitable[None]] | None = None,
    interval: float = FAST_INTERVAL_S,
    clock: Callable[[], float] = time.monotonic,
) -> None:
    """Look for the offline devices coming back, a tick every `interval`, forever. A tick
    that finds the 30 s round (or the sidecar) busy is skipped, and it never reports the
    watch's status: the round alone says whether the box can see the Wi-Fi."""
    while True:
        started = clock()
        try:
            if not lock.locked():
                changes: list[Change] | None = None
                ctx: SessionContext | None = None
                async with lock:
                    ctx = await owner_ctx()
                    car = sidecar()
                    if ctx is not None and car is not None:
                        try:
                            changes = await fast_once(store, car, ctx, allowed=allowed)
                        except Busy:
                            changes = None
                if changes and ctx is not None:
                    announce(bus, changes, await timezone(ctx))
                    if on_changes is not None:
                        await on_changes(ctx, changes)
        except Exception as exc:  # noqa: BLE001 - one bad look must not end the watching
            log.warning("lan.fast_error", error=repr(exc))
        # Ticks start `interval` apart, so a look's own 1.5 s doesn't stretch them to 3.5 s.
        await asyncio.sleep(max(0.0, interval - (clock() - started)))
