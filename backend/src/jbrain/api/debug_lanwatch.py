"""`/api/debug/lan/*`: whether the box can see a device on the home network, no terminal.

docs/plans/LAN_DEVICES_PLAN.md wave 1, the proof before anything is built on it: given a
device's Wi-Fi (MAC) address, does the host-networked `lanwatch` sidecar find it answering
on the LAN, and on which address. The sidecar answers only for the addresses asked about
(every other device is a count), and nothing here is stored.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from jbrain.api.deps import DebugDep, SettingsDep
from jbrain.lanwatch import sidecar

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
