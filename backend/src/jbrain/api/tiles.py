"""The basemap proxy endpoints (the owner's maps).

The maps' MapLibre layer loads its style from here, and the style points every tile, font
and sprite back here too, so map data reaches the phone only from this box — never a
third-party map host. The scheme (`dark`/`light`) selects the style. Owner only: every
fetch spends the box's upstream requests and cache disk, and no guest has a map. An
anonymous request 401s and any other kind 403s; an unknown scheme, a miss, a disabled
map or an out-of-range tile 404s so the map degrades to the schematic.
"""

from typing import cast

from fastapi import APIRouter, Depends, Request, Response

from jbrain.api.deps import owner_only
from jbrain.tiles import SCHEMES, MapService

router = APIRouter(prefix="/tiles", dependencies=[Depends(owner_only)])

# Map data is stable; let the browser and service worker hold it so a pan back doesn't
# re-hit the proxy. 30 days, like a hashed asset but not immutable.
_CACHE_CONTROL = "private, max-age=2592000"
# The style names the week's tile build, so the phone rereads it daily.
_STYLE_CACHE_CONTROL = "private, max-age=86400"


def get_map_service(request: Request) -> MapService:
    return cast(MapService, request.app.state.map_service)


def _serve(data: bytes | None, media_type: str, cache_control: str = _CACHE_CONTROL) -> Response:
    if data is None:
        return Response(status_code=404)
    return Response(content=data, media_type=media_type, headers={"Cache-Control": cache_control})


@router.get("/style/{scheme}.json")
async def style(request: Request, scheme: str) -> Response:
    if scheme not in SCHEMES:
        return Response(status_code=404)
    data = await get_map_service(request).style(scheme)
    return _serve(data, "application/json", _STYLE_CACHE_CONTROL)


@router.get("/v/{z}/{x}/{y}.pbf")
async def vector(request: Request, z: int, x: int, y: int) -> Response:
    return _serve(await get_map_service(request).vector(z, x, y), "application/x-protobuf")


@router.get("/relief/{z}/{x}/{y}.png")
async def relief(request: Request, z: int, x: int, y: int) -> Response:
    return _serve(await get_map_service(request).relief(z, x, y), "image/png")


@router.get("/fonts/{fontstack}/{glyph_range}.pbf")
async def glyphs(request: Request, fontstack: str, glyph_range: str) -> Response:
    data = await get_map_service(request).glyphs(fontstack, glyph_range)
    return _serve(data, "application/x-protobuf")


@router.get("/sprites/{path:path}")
async def sprite(request: Request, path: str) -> Response:
    data = await get_map_service(request).sprite(path)
    return _serve(data, "image/png" if path.endswith(".png") else "application/json")
