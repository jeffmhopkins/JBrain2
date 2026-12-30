"""`/api/lan-devices/*`: the devices the owner watches on the home Wi-Fi, for the screen.

docs/plans/LAN_DEVICES_PLAN.md L3, binding mock docs/mocks/lan-devices/c-timeline-lanes.html:
the Home network screen's lanes and comings and goings (`GET`), a device's week (`GET
/{id}/spans`), adding one by MAC (`POST`), its name, wait and push (`PATCH`), and Stop
watching, which deletes its history (`DELETE`). Owner only: whether the household's phones
are home is location data, and the store's rows sit behind the location firewall, so a
narrowed session would see nothing anyway.

`POST /discover` is the one route that names devices the owner hasn't chosen: the "On the
network now" picker. It sweeps the LAN once when the owner opens the picker and shows the
answer once; the box keeps no list of it. Its reverse lookups go through the house's resolver,
which is the home DNS, so they may show in AdGuard's query log. It is refused while the owner's
location sharing is off, as the watch itself rests then.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import unicodedata
from collections.abc import AsyncGenerator, Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator

from jbrain.api.deps import OwnerDep, SettingsDep
from jbrain.api.notes import ctx_for
from jbrain.db.session import SessionContext
from jbrain.lanwatch import sidecar
from jbrain.lanwatch.devices import (
    DEFAULT_OFFLINE_AFTER_S,
    MIN_OFFLINE_AFTER_S,
    Device,
    DuplicateDeviceError,
    Span,
    SqlLanDevices,
    TooManyDevicesError,
    online_seconds,
)
from jbrain.lanwatch.events import LanEvents
from jbrain.lanwatch.mac import normal_mac
from jbrain.lanwatch.watch import sharing_allows

router = APIRouter(prefix="/lan-devices", tags=["lan-devices"])

_DAY = timedelta(days=1)
RANGES = {"24h": _DAY, "7d": 7 * _DAY}
# A device's page reads a week; a month is plenty for any later view, and bounds the read.
MAX_HISTORY = 31 * _DAY
MAX_WAIT_S = 86400
# A comment down a quiet stream this often, under Caddy's and the tunnel's idle cuts.
HEARTBEAT_S = 25.0
# A stream ends after this and the screen reopens it (as api/rpg_games.py does): a
# forgotten tab, or a token revoked meanwhile, doesn't hold a stream for good.
STREAM_S = 30 * 60.0


def store_of(request: Request) -> SqlLanDevices:
    store = getattr(request.app.state, "lan_devices", None)
    if store is None:
        raise HTTPException(503, "the device watch hasn't started on this box")
    return store


def private_mac(mac: str) -> bool:
    """The locally administered bit, which a phone's per-network private address sets."""
    return bool(int(mac[:2], 16) & 0x02)


_NOT_IN_A_NAME = frozenset({"Cc", "Cs", "Co"})


def _clean_name(v: str) -> str:
    v = " ".join(v.split())
    if not v:
        raise ValueError("a name is needed")
    # A name reaches pushes and a task's prompt; a control character has no place in one.
    # Only control, surrogate and private-use code points are refused, so an emoji joined
    # with a zero-width joiner still makes a name.
    if any(unicodedata.category(c) in _NOT_IN_A_NAME for c in v):
        raise ValueError("a name without control characters")
    return v


class DeviceIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    mac: str
    offline_after_s: int = Field(
        default=DEFAULT_OFFLINE_AFTER_S, ge=MIN_OFFLINE_AFTER_S, le=MAX_WAIT_S
    )
    # A push when it leaves the Wi-Fi, and when it is back on it; both on unless said.
    notify_offline: bool | None = None
    notify_online: bool | None = None
    # The one switch an older PWA still sends: both ways at once, unless one is named.
    notify: bool | None = None

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        return _clean_name(v)

    def pushes(self) -> tuple[bool, bool]:
        """(notify_offline, notify_online) for a new device."""
        off, on = _each_way(self.notify_offline, self.notify_online, self.notify)
        return (True if off is None else off), (True if on is None else on)

    @field_validator("mac")
    @classmethod
    def _mac(cls, v: str) -> str:
        mac = normal_mac(v)
        if mac is None:
            raise ValueError("a hardware address like aa:bb:cc:dd:ee:ff")
        return mac


class DevicePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=60)
    offline_after_s: int | None = Field(default=None, ge=MIN_OFFLINE_AFTER_S, le=MAX_WAIT_S)
    notify_offline: bool | None = None
    notify_online: bool | None = None
    notify: bool | None = None

    @field_validator("name")
    @classmethod
    def _name(cls, v: str | None) -> str | None:
        return None if v is None else _clean_name(v)

    def pushes(self) -> tuple[bool | None, bool | None]:
        """(notify_offline, notify_online) to change; None leaves that way as it is."""
        return _each_way(self.notify_offline, self.notify_online, self.notify)


def _each_way(
    offline: bool | None, online: bool | None, both: bool | None
) -> tuple[bool | None, bool | None]:
    return (both if offline is None else offline), (both if online is None else online)


def span_json(s: Span) -> dict[str, Any]:
    return {
        "online_at": s.online_at,
        "last_seen_at": s.last_seen_at,
        "offline_at": s.offline_at,
        "closed_at": s.closed_at,
    }


def _now() -> datetime:
    # One seam, so tests can pin the clock their fixture stretches are measured against.
    return datetime.now(UTC)


def device_json(d: Device, spans: list[Span], now: datetime, since: datetime) -> dict[str, Any]:
    """A device with its state, its last day's and week's time online (from `spans`, read
    a week back), and its stretches still going at or after `since`."""
    return {
        "id": d.id,
        "name": d.name,
        "mac": d.mac,
        "private": private_mac(d.mac),
        "last_ip": d.last_ip,
        "offline_after_s": d.offline_after_s,
        "notify_offline": d.notify_offline,
        "notify_online": d.notify_online,
        # For a PWA cached from before the two switches, which reads one.
        "notify": d.notify_offline or d.notify_online,
        "online": d.online,
        "state_since": d.state_since,
        "last_seen_at": d.last_seen_at,
        "created_at": d.created_at,
        "online_s_24h": round(online_seconds(spans, now - _DAY, now)),
        "online_s_7d": round(online_seconds(spans, now - 7 * _DAY, now)),
        "spans": [span_json(s) for s in spans if s.offline_at is None or s.offline_at >= since],
    }


def watch_json(request: Request) -> dict[str, Any] | None:
    """How the watch's last check went (lanwatch.watch.WatchStatus), or None before one."""
    st = getattr(request.app.state, "lan_watch_status", None)
    if st is None:
        return None
    return {"state": st.state, "at": st.at, "checked_at": st.checked_at}


async def _with_week(
    store: SqlLanDevices, ctx: Any, d: Device, now: datetime, since: datetime
) -> dict[str, Any]:
    return device_json(d, await store.spans(ctx, d.id, since=now - 7 * _DAY), now, since)


@router.get("")
async def list_devices(
    request: Request,
    principal: OwnerDep,
    range: Literal["24h", "7d"] = "24h",  # noqa: A002 - the query parameter's name
) -> dict[str, Any]:
    """Every watched device with its stretches over the range asked, for the lanes."""
    store = store_of(request)
    ctx = ctx_for(principal)
    now = _now()
    since = now - RANGES[range]
    devices = [await _with_week(store, ctx, d, now, since) for d in await store.list(ctx)]
    return {"now": now, "range": range, "devices": devices, "watch": watch_json(request)}


async def stream_events(
    events: LanEvents,
    is_disconnected: Callable[[], Awaitable[bool]],
    *,
    heartbeat_s: float = HEARTBEAT_S,
    stream_s: float = STREAM_S,
) -> AsyncGenerator[bytes, None]:
    """SSE frames for one screen until it goes or `stream_s` passes: an opening comment (it
    flushes the headers past a buffering proxy), each event, and a heartbeat comment when
    quiet. A subscriber the broadcaster dropped for falling behind gets its stream ended,
    and reconnects. Subscribed here, inside the generator, so a response never iterated
    never holds one of the places."""
    q = events.subscribe()
    if q is None:
        return
    loop = asyncio.get_running_loop()
    deadline = loop.time() + stream_s
    try:
        yield b": connected\n\n"
        while not await is_disconnected():
            left = deadline - loop.time()
            if left <= 0:
                return
            try:
                event = await asyncio.wait_for(q.get(), timeout=min(heartbeat_s, left))
            except TimeoutError:
                yield b": heartbeat\n\n"
                continue
            if event is None:
                return
            yield f"data: {json.dumps(event)}\n\n".encode()
    finally:
        events.unsubscribe(q)


@router.get("/events")
async def device_events(request: Request, principal: OwnerDep) -> StreamingResponse:
    """The watch's changes as they happen, for the open screens to re-read on (owner only).
    An event names a device and which way it went, or the watch's new status; nothing else."""
    events = getattr(request.app.state, "lan_events", None)
    if events is None:
        raise HTTPException(503, "the device watch hasn't started on this box")
    if events.full:
        raise HTTPException(429, "as many screens are following the watch as it allows")
    return StreamingResponse(
        stream_events(events, request.is_disconnected),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("", status_code=201)
async def add_device(request: Request, principal: OwnerDep, body: DeviceIn) -> dict[str, Any]:
    """Watch a device by its MAC. Its history starts at its first check."""
    off, on = body.pushes()
    try:
        d = await store_of(request).add(
            ctx_for(principal),
            name=body.name,
            mac=body.mac,
            offline_after_s=body.offline_after_s,
            notify_offline=off,
            notify_online=on,
        )
    except (DuplicateDeviceError, TooManyDevicesError) as exc:
        raise HTTPException(409, str(exc)) from exc
    now = _now()
    return device_json(d, [], now, now)


@router.patch("/{device_id}")
async def change_device(
    request: Request, principal: OwnerDep, device_id: str, body: DevicePatch
) -> dict[str, Any]:
    store = store_of(request)
    ctx = ctx_for(principal)
    off, on = body.pushes()
    d = await store.update(
        ctx,
        device_id,
        name=body.name,
        offline_after_s=body.offline_after_s,
        notify_offline=off,
        notify_online=on,
    )
    if d is None:
        raise HTTPException(404, "no such watched device")
    now = _now()
    return await _with_week(store, ctx, d, now, now - _DAY)


@router.delete("/{device_id}", status_code=204)
async def remove_device(request: Request, principal: OwnerDep, device_id: str) -> None:
    """Stop watching it and delete its history. A task that named it stays, and never fires
    until it is pointed at another device."""
    if not await store_of(request).remove(ctx_for(principal), device_id):
        raise HTTPException(404, "no such watched device")


@router.get("/{device_id}/spans")
async def device_spans(
    request: Request,
    principal: OwnerDep,
    device_id: str,
    since: Annotated[datetime | None, Query()] = None,
) -> dict[str, Any]:
    """Its stretches online still going at or after `since` (a week back by default, at
    most a month), newest first."""
    store = store_of(request)
    ctx = ctx_for(principal)
    if await store.get(ctx, device_id) is None:
        raise HTTPException(404, "no such watched device")
    now = _now()
    start = since if since is not None else now - 7 * _DAY
    if start.tzinfo is None:
        start = start.replace(tzinfo=UTC)
    start = max(start, now - MAX_HISTORY)
    spans = await store.spans(ctx, device_id, since=start)
    return {"now": now, "since": start, "spans": [span_json(s) for s in spans]}


def _ip(value: object) -> str | None:
    if not isinstance(value, str) or len(value) > 45:
        return None
    try:
        return str(ipaddress.ip_address(value))
    except ValueError:
        return None


def _hostname(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    name = "".join(c for c in value if c.isprintable()).strip()[:64]
    return name or None


def discovered(result: dict[str, Any], watched: dict[str, str]) -> dict[str, Any]:
    """The sidecar's answer in the picker's shape, each row marked with the watched device
    it already is. Anything malformed is dropped, not passed on."""
    rows = []
    raw = result.get("devices")
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        mac = normal_mac(item.get("mac"))
        ip = _ip(item.get("ip"))
        if mac is None or ip is None:
            continue
        rows.append(
            {
                "ip": ip,
                "mac": mac,
                "private": private_mac(mac),
                "hostname": _hostname(item.get("hostname")),
                "watched": watched.get(mac),
            }
        )
    lan = result.get("lan")
    return {
        "devices": rows,
        "address": _ip(lan.get("address")) if isinstance(lan, dict) else None,
        "gateway": _ip(result.get("gateway")),
    }


async def require_sharing(request: Request, ctx: SessionContext) -> None:
    """409 while the owner's location sharing is off: the same switch the watch rests on."""
    source = getattr(request.app.state, "location_app_source", None)
    if not await sharing_allows(source, ctx, _now()):
        raise HTTPException(409, "location sharing is off")


async def discover_now(
    request: Request, settings: Any, ctx: Any, sharing_ctx: SessionContext | None = None
) -> dict[str, Any]:
    """`sharing_ctx` is whose sharing switch decides; the caller's own by default."""
    store = store_of(request)
    await require_sharing(request, sharing_ctx or ctx)
    try:
        result = await sidecar.for_app(request.app.state, settings).discover()
    except sidecar.LanwatchError as exc:
        raise HTTPException(exc.status or 503, str(exc)) from exc
    watched = {d.mac: d.id for d in await store.list(ctx)}
    return discovered(result, watched)


@router.post("/discover")
async def discover(request: Request, settings: SettingsDep, principal: OwnerDep) -> dict[str, Any]:
    """Who is on the home Wi-Fi right now (~10 s), for the "On the network now" picker.

    The one route that names devices the owner hasn't chosen. Acceptable because the owner
    asks for it by opening the picker and sees it once; the box keeps no list of it (its
    reverse lookups may show in the home DNS's query log)."""
    return await discover_now(request, settings, ctx_for(principal))
