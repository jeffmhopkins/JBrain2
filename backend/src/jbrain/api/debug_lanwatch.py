"""`/api/debug/lan/*`: the home network's watched devices, operable with no terminal.

docs/plans/LAN_DEVICES_PLAN.md. `POST /presence` is L1's proof: given a device's Wi-Fi (MAC)
address, does the host-networked `lanwatch` sidecar find it answering on the LAN, and on
which address (the sidecar answers only for the addresses asked about; nothing is stored).
`/devices` is L2's: the devices the owner watches, their state and history, and adding,
changing or removing one, so a session holding the token can set a test up and read it.
`POST /discover` is the owner's "On the network now" picker's twin (api/lan_devices.py): every
device answering on the LAN now, the one read that names devices nobody chose. It is there so
a session can confirm the picker's sweep on the real box; the box keeps no list of it (its
reverse lookups may show in the home DNS's query log), and it is refused while location
sharing is off, as `/presence` is.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from jbrain.api.deps import DebugDep, SettingsDep
from jbrain.api.lan_devices import DeviceIn, DevicePatch, discover_now, require_sharing, store_of
from jbrain.auth.owner import owner_principal_id
from jbrain.db.session import SessionContext
from jbrain.lanwatch import sidecar
from jbrain.lanwatch.devices import (
    DuplicateDeviceError,
    TooManyDevicesError,
    online_seconds,
)
from jbrain.lanwatch.mac import normal_mac

__all__ = ["DeviceIn", "DevicePatch", "router"]

router = APIRouter(prefix="/debug/lan")


class PresenceIn(BaseModel):
    macs: list[str] = Field(min_length=1, max_length=16)
    hints: list[str] = Field(default_factory=list, max_length=16)
    # False nudges only `hints`, as the 30 s check does.
    sweep: bool = True
    # The sidecar's wait for answers: 10 s as the 30 s check, ~1.5 s as the fast lane's look
    # at offline devices. None keeps the sidecar's own.
    settle: float | None = Field(default=None, ge=0.5, le=10)


@router.post("/presence")
async def lan_presence(
    request: Request, settings: SettingsDep, _p: DebugDep, body: PresenceIn
) -> dict[str, Any]:
    """Nudge the home network and say whether each MAC answered (~10 s, or `settle`)."""
    request.state.debug_detail = f"lan presence x{len(body.macs)}"
    await require_sharing(request, await _sharing_ctx(request))
    try:
        return await sidecar.for_app(request.app.state, settings).presence(
            body.macs, body.hints, sweep=body.sweep, settle=body.settle
        )
    except sidecar.LanwatchError as exc:
        raise HTTPException(exc.status or 503, str(exc)) from exc


class SeenIn(BaseModel):
    macs: list[str] = Field(min_length=1, max_length=16)
    # The cursor of the last answer, or 0 for whatever was heard since the MACs were asked.
    since: int = Field(default=0, ge=0)
    timeout: float = Field(default=25.0, ge=0, le=25)


@router.post("/seen")
async def lan_seen(
    request: Request, settings: SettingsDep, _p: DebugDep, body: SeenIn
) -> dict[str, Any]:
    """Has the sidecar's listener heard these devices arrive (DHCP or ARP from their MAC)?
    A long poll of up to `timeout` s; ask with the phone's Wi-Fi off, then turn it on.
    Only a watched device's MAC: asking registers it with the listener for a minute, and the
    listener keeps nothing about a MAC the owner didn't choose."""
    request.state.debug_detail = f"lan seen x{len(body.macs)}"
    await require_sharing(request, await _sharing_ctx(request))
    watched = {d.mac for d in await _store(request).list(_OWNER_CTX)}
    macs = []
    for m in body.macs:
        mac = normal_mac(m)
        if mac is None:
            raise HTTPException(422, f"not a hardware address: {m}")
        if mac not in watched:
            raise HTTPException(422, f"not a watched device's address: {m}")
        macs.append(mac)
    try:
        return await sidecar.for_app(request.app.state, settings).seen(
            macs, body.since, body.timeout
        )
    except sidecar.LanwatchError as exc:
        raise HTTPException(exc.status or 503, str(exc)) from exc


_OWNER_CTX = SessionContext(principal_id="debug-console", principal_kind="owner")
_DAY = timedelta(days=1)


_store = store_of


async def _sharing_ctx(request: Request) -> SessionContext:
    """The owner's own context, whose location sharing switch decides: the console's
    principal is not a user, so it has no switch of its own."""
    maker = getattr(request.app.state, "session_maker", None)
    pid = await owner_principal_id(maker) if maker is not None else None
    if pid is None:
        raise HTTPException(409, "there is no owner on this box yet")
    return SessionContext(principal_id=str(pid), principal_kind="owner")


@router.get("/devices")
async def lan_devices(request: Request, _p: DebugDep) -> dict[str, Any]:
    """Every watched device: its state, the last day's uptime, and its newest stretches."""
    request.state.debug_detail = "lan devices"
    store = _store(request)
    now = datetime.now(UTC)
    out = []
    for d in await store.list(_OWNER_CTX):
        spans = await store.spans(_OWNER_CTX, d.id, since=now - 7 * _DAY)
        out.append(
            {
                "id": d.id,
                "name": d.name,
                "mac": d.mac,
                "last_ip": d.last_ip,
                "offline_after_s": d.offline_after_s,
                "notify_offline": d.notify_offline,
                "notify_online": d.notify_online,
                "online": d.online,
                "state_since": d.state_since,
                "last_seen_at": d.last_seen_at,
                "online_s_24h": round(online_seconds(spans, now - _DAY, now)),
                "online_s_7d": round(online_seconds(spans, now - 7 * _DAY, now)),
                "spans": [
                    {
                        "online_at": s.online_at,
                        "last_seen_at": s.last_seen_at,
                        "offline_at": s.offline_at,
                        "closed_at": s.closed_at,
                    }
                    for s in spans[:20]
                ],
            }
        )
    return {"devices": out, "now": now}


@router.post("/devices", status_code=201)
async def lan_add_device(request: Request, _p: DebugDep, body: DeviceIn) -> dict[str, Any]:
    """Watch a device by its MAC. Its first check only learns its state."""
    request.state.debug_detail = "lan add device"
    off, on = body.pushes()
    try:
        d = await _store(request).add(
            _OWNER_CTX,
            name=body.name,
            mac=body.mac,
            offline_after_s=body.offline_after_s,
            notify_offline=off,
            notify_online=on,
        )
    except (DuplicateDeviceError, TooManyDevicesError) as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"id": d.id, "name": d.name, "mac": d.mac}


@router.patch("/devices/{device_id}")
async def lan_change_device(
    request: Request, _p: DebugDep, device_id: str, body: DevicePatch
) -> dict[str, Any]:
    request.state.debug_detail = "lan change device"
    off, on = body.pushes()
    d = await _store(request).update(
        _OWNER_CTX,
        device_id,
        name=body.name,
        offline_after_s=body.offline_after_s,
        notify_offline=off,
        notify_online=on,
    )
    if d is None:
        raise HTTPException(404, "no such watched device")
    return {
        "id": d.id,
        "name": d.name,
        "offline_after_s": d.offline_after_s,
        "notify_offline": d.notify_offline,
        "notify_online": d.notify_online,
    }


@router.delete("/devices/{device_id}", status_code=204)
async def lan_remove_device(request: Request, _p: DebugDep, device_id: str) -> None:
    """Stop watching it. Its history is deleted with it."""
    request.state.debug_detail = "lan remove device"
    if not await _store(request).remove(_OWNER_CTX, device_id):
        raise HTTPException(404, "no such watched device")


@router.post("/discover")
async def lan_discover(request: Request, settings: SettingsDep, _p: DebugDep) -> dict[str, Any]:
    """Who answers on the home network now (~10 s), as the picker shows it. Never stored."""
    request.state.debug_detail = "lan discover"
    return await discover_now(request, settings, _OWNER_CTX, await _sharing_ctx(request))
