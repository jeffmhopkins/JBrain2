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

from typing import cast

import httpx
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from jbrain.api.deps import OwnerDep, PrincipalInfo
from jbrain.api.notes import ctx_for
from jbrain.api.settings import SettingsStoreDep
from jbrain.settings_store import SqlSettingsStore
from jbrain.tile_trackers import ids as tile_ids
from jbrain.tile_trackers.cloud import TileAuthError, TileRequestError, fetch_tiles

router = APIRouter()


class LinkedTileOut(BaseModel):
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
        tiles=[LinkedTileOut(name=r["name"], archetype=r["archetype"]) for r in rows],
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
    return await _status(principal, store)


class TileOut(BaseModel):
    id: str
    name: str
    archetype: str
    # Filled by the sightings wave (TILE_TRACKERS_PLAN.md T2) behind the location firewall;
    # the shape is agreed with the Location screen now so it can render names before then.
    last_heard: dict[str, object] | None = None
    signal: dict[str, object] | None = None
    recent: list[dict[str, object]] = Field(default_factory=list)


class TileListOut(BaseModel):
    tiles: list[TileOut]


@router.get("/tile-trackers")
async def list_tiles(principal: OwnerDep, store: SettingsStoreDep) -> TileListOut:
    """The owner's linked Tiles for the Location screen. No key and no sign-in, ever. Not
    under /tiles, which is the map's tile server."""
    rows = await store.tile_trackers(ctx_for(principal))
    return TileListOut(
        tiles=[TileOut(id=r["tile_uuid"], name=r["name"], archetype=r["archetype"]) for r in rows]
    )


@router.delete("/settings/tiles")
async def unlink_tiles(principal: OwnerDep, store: SettingsStoreDep) -> TilesOut:
    ctx = ctx_for(principal)
    await store.set_tile_credentials(ctx, "", "")
    await store.set_tile_trackers(ctx, [])
    tile_ids.private_ids.cache_clear()
    return await _status(principal, store)
