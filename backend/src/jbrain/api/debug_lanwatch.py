"""`/api/debug/lan/*`: the home network's watched devices, operable with no terminal.

docs/plans/LAN_DEVICES_PLAN.md. `POST /presence` is L1's proof: given a device's Wi-Fi (MAC)
address, does the host-networked `lanwatch` sidecar find it answering on the LAN, and on
which address (the sidecar answers only for the addresses asked about; nothing is stored).
`/devices` is L2's: the devices the owner watches, their state and history, and adding,
changing or removing one, so a session holding the token can set a test up and read it.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, field_validator

from jbrain.api.deps import DebugDep, SettingsDep
from jbrain.db.session import SessionContext
from jbrain.lanwatch import sidecar
from jbrain.lanwatch.devices import (
    MIN_OFFLINE_AFTER_S,
    DuplicateDeviceError,
    SqlLanDevices,
    TooManyDevicesError,
    online_seconds,
)
from jbrain.lanwatch.mac import normal_mac

router = APIRouter(prefix="/debug/lan")


class PresenceIn(BaseModel):
    macs: list[str] = Field(min_length=1, max_length=16)
    hints: list[str] = Field(default_factory=list, max_length=16)
    # False nudges only `hints`, as the minute check does.
    sweep: bool = True


@router.post("/presence")
async def lan_presence(
    request: Request, settings: SettingsDep, _p: DebugDep, body: PresenceIn
) -> dict[str, Any]:
    """Nudge the home network and say whether each MAC answered (~10 s)."""
    request.state.debug_detail = f"lan presence x{len(body.macs)}"
    try:
        return await sidecar.for_app(request.app.state, settings).presence(
            body.macs, body.hints, sweep=body.sweep
        )
    except sidecar.LanwatchError as exc:
        raise HTTPException(exc.status or 503, str(exc)) from exc


_OWNER_CTX = SessionContext(principal_id="debug-console", principal_kind="owner")
_DAY = timedelta(days=1)


def _store(request: Request) -> SqlLanDevices:
    store = getattr(request.app.state, "lan_devices", None)
    if store is None:
        raise HTTPException(503, "the device watch hasn't started on this box")
    return store


def _clean_name(v: str) -> str:
    v = " ".join(v.split())
    if not v:
        raise ValueError("a name is needed")
    return v


class DeviceIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    mac: str
    offline_after_s: int = Field(default=300, ge=MIN_OFFLINE_AFTER_S, le=86400)
    notify: bool = False

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        return _clean_name(v)

    @field_validator("mac")
    @classmethod
    def _mac(cls, v: str) -> str:
        mac = normal_mac(v)
        if mac is None:
            raise ValueError("a hardware address like aa:bb:cc:dd:ee:ff")
        return mac


class DevicePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=60)
    offline_after_s: int | None = Field(default=None, ge=MIN_OFFLINE_AFTER_S, le=86400)
    notify: bool | None = None

    @field_validator("name")
    @classmethod
    def _name(cls, v: str | None) -> str | None:
        return None if v is None else _clean_name(v)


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
                "notify": d.notify,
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
    try:
        d = await _store(request).add(
            _OWNER_CTX,
            name=body.name,
            mac=body.mac,
            offline_after_s=body.offline_after_s,
            notify=body.notify,
        )
    except (DuplicateDeviceError, TooManyDevicesError) as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"id": d.id, "name": d.name, "mac": d.mac}


@router.patch("/devices/{device_id}")
async def lan_change_device(
    request: Request, _p: DebugDep, device_id: str, body: DevicePatch
) -> dict[str, Any]:
    request.state.debug_detail = "lan change device"
    d = await _store(request).update(
        _OWNER_CTX,
        device_id,
        name=body.name,
        offline_after_s=body.offline_after_s,
        notify=body.notify,
    )
    if d is None:
        raise HTTPException(404, "no such watched device")
    return {"id": d.id, "name": d.name, "offline_after_s": d.offline_after_s, "notify": d.notify}


@router.delete("/devices/{device_id}", status_code=204)
async def lan_remove_device(request: Request, _p: DebugDep, device_id: str) -> None:
    """Stop watching it. Its history is deleted with it."""
    request.state.debug_detail = "lan remove device"
    if not await _store(request).remove(_OWNER_CTX, device_id):
        raise HTTPException(404, "no such watched device")
