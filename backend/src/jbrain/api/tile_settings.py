"""Tile tracker settings: the owner's Tile (Life360) sign-in, and the Tiles it links.

`POST /settings/tiles/link` signs in to Tile with the email and password given, or with the
stored pair when the body leaves them out (a refresh), and keeps each tracker's name and auth
key. The pair is stored like the box's other credentials (owner-only `app.settings`, and the
password and keys are rows the debug SQL console cannot read), so the box can sign in again
without asking. Stored only after Tile accepts it, so a typo never replaces a working pair.
The GET shows the email, whether a password is saved, and the linked Tiles by name; it never
returns the password or a key. `DELETE` forgets the sign-in and every Tile.
Owner-gated by `OwnerDep` on every route, on top of the store's owner-only RLS.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Protocol, cast

import httpx
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from jbrain.api.deps import OwnerDep, PrincipalInfo
from jbrain.api.notes import ctx_for
from jbrain.api.settings import SettingsStoreDep
from jbrain.db.session import SessionContext
from jbrain.settings_store import SqlSettingsStore
from jbrain.tile_trackers import ids as tile_ids
from jbrain.tile_trackers.cloud import TileAuthError, TileRequestError, fetch_tiles
from jbrain.tile_trackers.ring import TileRinger, outcome_text
from jbrain.tile_trackers.sightings import place_out, signal_out

router = APIRouter()


class _Sightings(Protocol):
    async def recent(self, ctx: SessionContext, tile_uuids: list[str]) -> dict[str, list[Any]]: ...

    async def forget(self, ctx: SessionContext, keep: list[str] | None = None) -> None: ...


def _sightings(request: Request) -> _Sightings:
    return cast(_Sightings, request.app.state.tile_sightings)


class LinkedTileOut(BaseModel):
    # The Tile's own UUID, which the Ring button names; not a secret (it is in no advert).
    id: str
    name: str
    archetype: str


class TilesOut(BaseModel):
    email: str
    password_present: bool
    linked: bool
    tiles: list[LinkedTileOut]


class TileLinkIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Both absent = sign in again with the stored pair.
    email: str | None = Field(default=None, max_length=254)
    password: str | None = Field(default=None, max_length=256)


async def _status(principal: PrincipalInfo, store: SqlSettingsStore) -> TilesOut:
    ctx = ctx_for(principal)
    email, password = await store.tile_credentials(ctx)
    rows = await store.tile_trackers(ctx)
    return TilesOut(
        email=email,
        password_present=bool(password),
        linked=bool(rows),
        tiles=[
            LinkedTileOut(id=r["tile_uuid"], name=r["name"], archetype=r["archetype"]) for r in rows
        ],
    )


@router.get("/settings/tiles")
async def read_tile_settings(principal: OwnerDep, store: SettingsStoreDep) -> TilesOut:
    return await _status(principal, store)


@router.post("/settings/tiles/link")
async def link_tiles(
    body: TileLinkIn, request: Request, principal: OwnerDep, store: SettingsStoreDep
) -> TilesOut:
    ctx = ctx_for(principal)
    stored_email, stored_password = await store.tile_credentials(ctx)
    typed = (body.email or "").strip()
    email = typed or stored_email
    # The saved password belongs to the saved email: a new account needs its own.
    password = body.password or (stored_password if email == stored_email else "")
    if not email or not password:
        raise HTTPException(400, "Enter your Tile email and password.")
    transport = cast(
        httpx.AsyncBaseTransport | None, getattr(request.app.state, "tile_transport", None)
    )
    try:
        tiles = await fetch_tiles(email, password, transport=transport)
    except TileAuthError as exc:
        raise HTTPException(400, str(exc)) from exc
    except TileRequestError as exc:
        raise HTTPException(502, str(exc)) from exc
    if not tiles:
        # Keep what was linked: an account with no keyed Tiles is more likely the wrong one.
        raise HTTPException(400, "Signed in, but that account has no Tiles the box can use.")
    await store.set_tile_credentials(ctx, email, password)
    await store.set_tile_trackers(ctx, [t.as_row() for t in tiles])
    await _sightings(request).forget(ctx, keep=[t.tile_uuid for t in tiles])
    return await _status(principal, store)


class TileOut(BaseModel):
    id: str
    name: str
    archetype: str
    # From `app.tile_sightings` (TILE_TRACKERS_PLAN.md T2), behind its location firewall.
    # The shape is the one agreed with the Location screen.
    last_heard: dict[str, object] | None = None
    signal: dict[str, object] | None = None
    recent: list[dict[str, object]] = Field(default_factory=list)


class TileListOut(BaseModel):
    tiles: list[TileOut]


@router.get("/tile-trackers")
async def list_tiles(request: Request, principal: OwnerDep, store: SettingsStoreDep) -> TileListOut:
    """The owner's linked Tiles for the Location screen: where and when each was last heard,
    its signal while the box or phone hears it now, and its last few visits. No key and no
    sign-in, ever. Not under /tiles, which is the map's tile server."""
    ctx = ctx_for(principal)
    rows = await store.tile_trackers(ctx)
    seen = await _sightings(request).recent(ctx, [r["tile_uuid"] for r in rows])
    now = datetime.now(UTC)
    out: list[TileOut] = []
    for r in rows:
        visits = seen.get(r["tile_uuid"], [])
        out.append(
            TileOut(
                id=r["tile_uuid"],
                name=r["name"],
                archetype=r["archetype"],
                last_heard=place_out(visits[0]) if visits else None,
                signal=signal_out(visits, now),
                recent=[place_out(v) for v in visits],
            )
        )
    return TileListOut(tiles=out)


class RingOut(BaseModel):
    status: str
    message: str


@router.post("/tile-trackers/{tile_id}/ring")
async def ring_tile(tile_id: str, request: Request, principal: OwnerDep) -> RingOut:
    """Ring one of the owner's Tiles from the box's Bluetooth (TILE_TRACKERS_PLAN.md T4):
    found by a short scan, then rung over its own key. Takes about 20 seconds."""
    ringer = cast(TileRinger | None, getattr(request.app.state, "tile_ringer", None))
    if ringer is None:
        raise HTTPException(503, "Ringing isn't available on this box.")
    out = await ringer.ring(ctx_for(principal), tile_id)
    if out.status == "not_linked":
        raise HTTPException(404, out.detail)
    return RingOut(status=out.status, message=outcome_text(out))


@router.delete("/settings/tiles")
async def unlink_tiles(request: Request, principal: OwnerDep, store: SettingsStoreDep) -> TilesOut:
    ctx = ctx_for(principal)
    # History first, so a failure part-way leaves the Tiles linked rather than a history
    # with nothing linked to it.
    await _sightings(request).forget(ctx)
    await store.set_tile_credentials(ctx, "", "")
    await store.set_tile_trackers(ctx, [])
    tile_ids.private_ids.cache_clear()
    return await _status(principal, store)
