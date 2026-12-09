"""`/api/jcontrol/*`: Settings → Connections → JControl, pairing the box with the owner's PCs.

docs/plans/JCONTROL_PLAN.md. Pairing is here and only here: it is the owner's setup, and a
pair the model could start is one a web page could talk it into. Two routers over the
sidecar client:

- `router` — the owner (`OwnerDep`): `GET /jcontrol` (the installed JControl and each PC
  served, with whether it is paired), `POST /jcontrol/discover` (the PCs offering to pair
  now), `POST /jcontrol/pair`, `POST /jcontrol/forget`, `POST /jcontrol/update` (check
  for a newer JControl release now), and `GET`/`PUT /jcontrol/access`: whether Jerv may use
  JControl at all (off keeps every pairing; the tool is then neither offered nor run), and
  whether it may only look or also act (`write`, off by default).
- `debug_router` — a debug token (`DebugDep`): the same read, so a session can see why a
  pairing is stuck with no terminal (CLAUDE.md #10). Pairing stays the owner's: it ends in
  an Approve on the PC anyway, and a debug token should not start one.

Nothing here looks at a screen; that is Jerv's `jcontrol` tool alone. A box with no
sidecar, or one not up yet, answers 503 with why, never a 500.
"""

from __future__ import annotations

import uuid
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from jbrain.agent.jcontroltools import PROPOSAL_KIND
from jbrain.api.deps import DebugDep, OwnerDep, SettingsDep
from jbrain.api.notes import ctx_for
from jbrain.api.settings import get_settings_store
from jbrain.jcontrol.sidecar import JControlError, JControlSidecar
from jbrain.settings_store import (
    JCONTROL_ENABLED_KEY,
    JCONTROL_TEXT_KEY,
    JCONTROL_WRITE_KEY,
)

router = APIRouter(prefix="/jcontrol", tags=["jcontrol"])
debug_router = APIRouter(prefix="/debug/jcontrol")


class PcIn(BaseModel):
    # The sidecar checks the name again (printable, no leading "-"); this bounds the body.
    pc: str = Field(min_length=1, max_length=63)


class AccessIn(BaseModel):
    # Either or both; one left out keeps its value.
    enabled: bool | None = None
    write: bool | None = None
    # Text Jerv wants to type that the owner didn't write: an approval card, or straight in.
    text: Literal["ask", "allow"] | None = None


class GrantIn(BaseModel):
    # From an approval card: let its chat type without a card for a while, or (None) for
    # the rest of the chat. Only the two lengths the card offers. The chat is the card's
    # own, read from the stored proposal, never named by the caller.
    proposal_id: str = Field(min_length=1, max_length=64)
    minutes: Literal[5, 30] | None = None


def _sidecar(request: Request, settings: Any) -> JControlSidecar:
    return JControlSidecar(request.app.state.jcontrol_secrets, settings.jcontrol_url)


async def _ask(call: Any) -> dict[str, Any]:
    try:
        return await call
    except JControlError as exc:
        # The sidecar's own refusals (a bad name, a PC that won't pair) keep their status so
        # the card can show them; anything else is the sidecar being missing or down.
        status = exc.status if exc.status is not None and 400 <= exc.status < 500 else 503
        if status == 401:
            status = 503
        raise HTTPException(status_code=status, detail=str(exc)) from exc


@router.get("")
async def state(request: Request, settings: SettingsDep, _o: OwnerDep) -> dict[str, Any]:
    return await _ask(_sidecar(request, settings).state())


@router.post("/discover")
async def discover(request: Request, settings: SettingsDep, _o: OwnerDep) -> dict[str, Any]:
    return await _ask(_sidecar(request, settings).discover())


@router.post("/pair")
async def pair(request: Request, settings: SettingsDep, _o: OwnerDep, body: PcIn) -> dict[str, Any]:
    return await _ask(_sidecar(request, settings).pair(body.pc))


@router.post("/forget")
async def forget(
    request: Request, settings: SettingsDep, _o: OwnerDep, body: PcIn
) -> dict[str, Any]:
    return await _ask(_sidecar(request, settings).forget(body.pc))


@router.post("/update")
async def update(request: Request, settings: SettingsDep, _o: OwnerDep) -> dict[str, Any]:
    return await _ask(_sidecar(request, settings).update())


async def _access(store: Any, ctx: Any) -> dict[str, Any]:
    return {
        "enabled": await store.jcontrol_enabled(ctx),
        "write": await store.jcontrol_write(ctx),
        "text": "allow" if await store.get(ctx, JCONTROL_TEXT_KEY, "ask") == "allow" else "ask",
    }


@router.get("/access")
async def access(request: Request, principal: OwnerDep) -> dict[str, Any]:
    # The store, not the sidecar: the switches must read and flip with the sidecar down.
    return await _access(get_settings_store(request), ctx_for(principal))


@router.put("/access")
async def set_access(request: Request, principal: OwnerDep, body: AccessIn) -> dict[str, Any]:
    ctx = ctx_for(principal)
    store = get_settings_store(request)
    if body.enabled is not None:
        await store.upsert(ctx, JCONTROL_ENABLED_KEY, body.enabled)
    if body.write is not None:
        await store.upsert(ctx, JCONTROL_WRITE_KEY, body.write)
    if body.text is not None:
        await store.upsert(ctx, JCONTROL_TEXT_KEY, body.text)
    return await _access(store, ctx)


@router.post("/grant", status_code=204)
async def grant(request: Request, principal: OwnerDep, body: GrantIn) -> None:
    """The owner's "for 5 min / 30 min / this chat" on an approval card. Owner-only, like
    every switch here: the model can stage a card, never answer one."""
    ctx = ctx_for(principal)
    try:
        uuid.UUID(body.proposal_id)
        proposal, _ = await request.app.state.agent_proposals.load(ctx, body.proposal_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="no such approval card") from None
    if proposal.kind != PROPOSAL_KIND or not proposal.session_id:
        raise HTTPException(status_code=404, detail="not a JControl card from a chat")
    # Only from a card still waiting: a settled one is no answer to anything now.
    if proposal.status != "staged":
        raise HTTPException(status_code=409, detail="that card is already settled")
    await get_settings_store(request).grant_jcontrol_text(ctx, proposal.session_id, body.minutes)


@debug_router.get("")
async def debug_state(request: Request, settings: SettingsDep, _d: DebugDep) -> dict[str, Any]:
    return await _ask(_sidecar(request, settings).state())
