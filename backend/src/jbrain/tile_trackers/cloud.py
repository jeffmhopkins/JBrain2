"""Download the owner's Tiles and their keys from Tile's account API.

Signing in returns, for each tracker on the account, its tile_uuid, name and auth_key; with
those the box recognizes the owner's Tiles over Bluetooth (`jbrain.tile_trackers.ids`) and
can later ring them, with no cloud call. The endpoints and headers are the ones pytile and
tile-ble-ha use (Tile has no public API). Nothing here stores anything: the caller decides.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, cast

import httpx

API = "https://production.tile-api.com/api/v1"
APP_ID = "ios-tile-production"
APP_VERSION = "2.89.1.4774"
_HEADERS = {
    "User-Agent": "Tile/4774 CFNetwork/1312 Darwin/21.0.0",
    "tile_api_version": "1.0",
    "tile_app_id": APP_ID,
    "tile_app_version": APP_VERSION,
}
_TIMEOUT = httpx.Timeout(15.0)


class TileAuthError(Exception):
    """Tile refused the email and password."""


class TileRequestError(Exception):
    """Tile could not be reached, or answered in a shape we don't know."""


@dataclass(frozen=True, slots=True)
class LinkedTile:
    tile_uuid: str
    name: str
    archetype: str
    auth_key: str

    def as_row(self) -> dict[str, str]:
        return {
            "tile_uuid": self.tile_uuid,
            "name": self.name,
            "archetype": self.archetype,
            "auth_key": self.auth_key,
        }


async def fetch_tiles(
    email: str, password: str, *, transport: httpx.AsyncBaseTransport | None = None
) -> list[LinkedTile]:
    """Sign in and return every tracker on the account that has a key. A Tile Label has no
    details (Tile answers 412) and is skipped, as is any one tracker whose details fail."""
    client_uuid = str(uuid.uuid4())
    headers = {**_HEADERS, "tile_client_uuid": client_uuid}
    # One client for the whole exchange: the session Tile grants is a cookie on it.
    async with httpx.AsyncClient(
        base_url=API, headers=headers, timeout=_TIMEOUT, transport=transport
    ) as c:
        await _call(
            c,
            "PUT",
            f"/clients/{client_uuid}",
            data={"app_id": APP_ID, "app_version": APP_VERSION, "locale": "en-US"},
        )
        await _call(
            c,
            "POST",
            f"/clients/{client_uuid}/sessions",
            data={"email": email, "password": password},
            sign_in=True,
        )
        states = await _call(c, "GET", "/tiles/tile_states")
        try:
            ids = [str(s["tile_id"]) for s in cast(list[dict[str, Any]], states["result"])]
        except (KeyError, TypeError) as exc:
            raise TileRequestError("Tile's list of trackers came back in an unknown shape") from exc
        out: list[LinkedTile] = []
        for tile_id in ids:
            try:
                raw = cast(dict[str, Any], (await _call(c, "GET", f"/tiles/{tile_id}"))["result"])
            except (TileAuthError, TileRequestError, KeyError, TypeError):
                # One Tile's details refused (one shared from another account): skip it.
                continue
            key = raw.get("auth_key")
            if not isinstance(key, str) or not key:
                continue
            out.append(
                LinkedTile(
                    tile_uuid=str(raw.get("tile_uuid") or tile_id),
                    name=str(raw.get("name") or "Tile"),
                    archetype=str(raw.get("archetype") or ""),
                    auth_key=key,
                )
            )
        return out


async def _call(
    c: httpx.AsyncClient, method: str, path: str, *, sign_in: bool = False, **kw: Any
) -> dict[str, Any]:
    try:
        resp = await c.request(method, path, **kw)
    except httpx.HTTPError as exc:
        raise TileRequestError(f"couldn't reach Tile ({type(exc).__name__})") from exc
    # Only the sign-in's refusal is about the password; a 401/403 anywhere else is Tile
    # refusing the box (an old app version, a blocked address), which a new password won't fix.
    if resp.status_code in (401, 403) and sign_in:
        raise TileAuthError(
            "Tile didn't accept that email and password. It needs your Tile app password,"
            " which is separate from a Life360 one."
        )
    if resp.status_code in (401, 403):
        raise TileRequestError(f"Tile refused the box's request ({resp.status_code})")
    if resp.status_code >= 400:
        raise TileRequestError(f"Tile answered {resp.status_code}")
    try:
        body = resp.json()
    except ValueError as exc:
        raise TileRequestError("Tile answered with something that isn't JSON") from exc
    if not isinstance(body, dict):
        raise TileRequestError("Tile answered in an unknown shape")
    return cast(dict[str, Any], body)
