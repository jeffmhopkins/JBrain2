"""Server-side basemap proxy + cache (the owner's maps).

The phone's maps fetch everything from THIS box (`/api/tiles/...`), never a third-party
map host: the proxy fetches an asset from the upstream once, caches it on disk, and
serves later requests locally. The upstream therefore sees only the server's coarse
requests (tied to the server IP), never the owner's device — a deliberate, bounded
relaxation of L1 ("no tiles leave the box"), recorded in docs/archive/PHASE7_LOCATION_PLAN.md.

The upstream is OpenFreeMap: vector tiles drawn on the phone by MapLibre, so the map
stays sharp past the last tile zoom, and no key. It replaced CARTO's raster tiles in
December 2026, when CARTO began stamping "API key required" on every keyless tile.
Vector tiles stop at zoom 14 (one tile is a couple of kilometers across), so the upstream
learns less about where the owner looks than a street-level raster tile told it.

What the phone asks for is a closed set, each validated before any disk or network
touch: a style per scheme (rewritten so every URL in it points back here), the vector
tiles, the low-zoom shaded relief, the label fonts, and the icon sprite.

File I/O goes through `MapCache` (CLAUDE.md rule 2). An empty upstream disables the
map (the screens fall back to the on-box schematic).
"""

from __future__ import annotations

import asyncio
import json
import re
import shutil
import time
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import quote

import httpx
import structlog

log = structlog.get_logger()

_TIMEOUT = 15.0
_DAY = 86400.0
# Tiles, fonts and sprites change at most weekly upstream; a month keeps the box quiet
# while still picking up map edits. A failed refresh serves the stale copy.
ASSET_MAX_AGE = 30 * _DAY
# The style names the current tile build, which the upstream rolls weekly.
STYLE_MAX_AGE = _DAY

# The cache directory under `tile_cache_dir`; anything else there is a retired tile set.
CACHE_DIR_NAME = "ofm"

# The phone's two schemes and the upstream style each one draws.
SCHEMES = ("dark", "light")

# The vector source's layers come from this zoom; MapLibre over-zooms past it.
_DEFAULT_VECTOR_MAX_ZOOM = 14
# The shaded relief exists only at low zoom.
_RELIEF_MAX_ZOOM = 6

_FONTSTACK = re.compile(r"^[A-Za-z0-9 ,_-]{1,120}$")
_GLYPH_RANGE = re.compile(r"^\d{1,5}-\d{1,5}$")
_SPRITE = re.compile(r"^[a-z0-9_]{1,40}/[a-z0-9_]{1,40}(@2x)?\.(json|png)$")
_SPRITE_BASE = re.compile(r"^[a-z0-9_]{1,40}/[a-z0-9_]{1,40}$")

# Where the rewritten style points the phone. Origin-relative: the client prefixes its
# own origin, because behind the tunnel the api cannot tell the visitor's scheme.
_LOCAL = "/api/tiles"


def valid_tile(z: int, x: int, y: int, max_zoom: int) -> bool:
    """A well-formed slippy-map coordinate: 0 ≤ z ≤ max_zoom and x/y within the
    2^z grid. Rejects out-of-range requests before any disk or network touch."""
    if not (0 <= z <= max_zoom):
        return False
    span = 1 << z
    return 0 <= x < span and 0 <= y < span


class MapCache(Protocol):
    async def get(self, key: str) -> tuple[bytes, float] | None: ...

    async def put(self, key: str, data: bytes) -> None: ...


class FsMapCache:
    """Cached map assets as files, keyed by a relative path the service builds only from
    validated parts. Map data is public (not owner content), so it carries no RLS — the
    endpoint that fills the cache is the owner gate. `get` returns the bytes and their age
    in seconds."""

    def __init__(self, root: str | Path):
        self._root = Path(root)

    async def get(self, key: str) -> tuple[bytes, float] | None:
        return await asyncio.to_thread(self._read, self._root / key)

    async def put(self, key: str, data: bytes) -> None:
        await asyncio.to_thread(self._write, self._root / key, data)

    @staticmethod
    def _read(path: Path) -> tuple[bytes, float] | None:
        try:
            age = time.time() - path.stat().st_mtime
            return path.read_bytes(), age
        except FileNotFoundError:
            return None

    @staticmethod
    def _write(target: Path, data: bytes) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(target.suffix + ".tmp")
        tmp.write_bytes(data)
        tmp.rename(target)  # atomic: a crash never leaves a partial asset served


def retire_old_tile_sets(root: str | Path, keep: str = CACHE_DIR_NAME) -> list[str]:
    """Delete every tile set under `root` but the live one. The CARTO raster caches went
    first: since CARTO began requiring a key, they had been filling with its "API key
    required" stamp, cached as if it were the map. Returns the names removed."""
    base = Path(root)
    removed: list[str] = []
    try:
        children = list(base.iterdir())
    except FileNotFoundError:
        return removed
    for child in children:
        if child.name == keep:
            continue
        if child.is_dir():
            shutil.rmtree(child, ignore_errors=True)
        else:
            child.unlink(missing_ok=True)
        removed.append(child.name)
    return removed


class MapFetcher(Protocol):
    async def fetch(self, url: str) -> bytes | None: ...


class HttpMapFetcher:
    def __init__(self, user_agent: str, transport: httpx.AsyncBaseTransport | None = None):
        self._user_agent = user_agent
        self._transport = transport

    async def fetch(self, url: str) -> bytes | None:
        try:
            async with httpx.AsyncClient(
                timeout=_TIMEOUT, transport=self._transport, follow_redirects=True
            ) as client:
                resp = await client.get(url, headers={"User-Agent": self._user_agent})
                resp.raise_for_status()
                return resp.content
        except Exception as exc:  # noqa: BLE001 - a map miss must degrade, never 500
            log.warning("tiles.fetch_failed", url=url, error=repr(exc))
            return None


class MapService:
    """Cache-first resolution of every map asset. A fresh hit serves from disk; a miss or
    an old copy fetches the upstream once and caches it; a failed fetch serves the old
    copy if there is one. Returns None for anything invalid, disabled, or unreachable —
    the endpoint then 404s and the map degrades rather than erroring."""

    def __init__(
        self,
        cache: MapCache,
        fetcher: MapFetcher,
        *,
        upstream: str,
        styles: dict[str, str],
    ):
        self._cache = cache
        self._fetcher = fetcher
        self._upstream = upstream.rstrip("/")
        self._styles = styles
        # Learned from the upstream style's TileJSON; refreshed with the style.
        self._vector_template: str | None = None
        self._vector_max_zoom = _DEFAULT_VECTOR_MAX_ZOOM

    @property
    def enabled(self) -> bool:
        return bool(self._upstream)

    async def style(self, scheme: str) -> bytes | None:
        name = self._styles.get(scheme)
        if not self._upstream or not name:
            return None
        raw = await self._cached(
            f"styles/{scheme}.json", f"{self._upstream}/styles/{name}", STYLE_MAX_AGE
        )
        if raw is None:
            return None
        try:
            style = json.loads(raw)
            return json.dumps(await self._localize(style)).encode()
        except (ValueError, TypeError, AttributeError) as exc:
            log.warning("tiles.style_unreadable", scheme=scheme, error=repr(exc))
            return None

    async def vector(self, z: int, x: int, y: int) -> bytes | None:
        if not self._upstream or not valid_tile(z, x, y, self._vector_max_zoom):
            return None
        template = self._vector_template or await self._learn_vector_template()
        if template is None:
            return None
        url = template.format(z=z, x=x, y=y)
        return await self._cached(f"v/{z}/{x}/{y}.pbf", url, ASSET_MAX_AGE)

    async def relief(self, z: int, x: int, y: int) -> bytes | None:
        if not self._upstream or not valid_tile(z, x, y, _RELIEF_MAX_ZOOM):
            return None
        url = f"{self._upstream}/natural_earth/ne2sr/{z}/{x}/{y}.png"
        return await self._cached(f"relief/{z}/{x}/{y}.png", url, ASSET_MAX_AGE)

    async def glyphs(self, fontstack: str, glyph_range: str) -> bytes | None:
        if not self._upstream or not _FONTSTACK.match(fontstack):
            return None
        if not _GLYPH_RANGE.match(glyph_range):
            return None
        url = f"{self._upstream}/fonts/{quote(fontstack)}/{glyph_range}.pbf"
        return await self._cached(f"fonts/{fontstack}/{glyph_range}.pbf", url, ASSET_MAX_AGE)

    async def sprite(self, path: str) -> bytes | None:
        if not self._upstream or not _SPRITE.match(path):
            return None
        return await self._cached(
            f"sprites/{path}", f"{self._upstream}/sprites/{path}", ASSET_MAX_AGE
        )

    async def _learn_vector_template(self) -> str | None:
        """Read the vector tiles' URL from a style's TileJSON, for a tile asked before any
        style this run (the phone holds the style in its own cache)."""
        await self.style(SCHEMES[0])
        return self._vector_template

    async def _localize(self, style: dict[str, Any]) -> dict[str, Any]:
        """Point every URL in an upstream style back at this box. A source this proxy
        does not know how to serve is dropped with its layers, so the phone is never
        handed a third-party URL."""
        sources: dict[str, Any] = style.get("sources", {})
        kept: dict[str, Any] = {}
        for name, source in sources.items():
            local = await self._local_source(source)
            if local is not None:
                kept[name] = local
        style["sources"] = kept
        style["layers"] = [
            layer
            for layer in style.get("layers", [])
            if "source" not in layer or layer["source"] in kept
        ]
        if f"{self._upstream}/fonts/" in str(style.get("glyphs", "")):
            style["glyphs"] = f"{_LOCAL}/fonts/{{fontstack}}/{{range}}.pbf"
        else:
            style.pop("glyphs", None)
        sprite = style.get("sprite")
        prefix = f"{self._upstream}/sprites/"
        if isinstance(sprite, str) and sprite.startswith(prefix):
            rest = sprite[len(prefix) :]
            if _SPRITE_BASE.match(rest):
                style["sprite"] = f"{_LOCAL}/sprites/{rest}"
            else:
                style.pop("sprite")
        else:
            style.pop("sprite", None)
        return style

    async def _local_source(self, source: dict[str, Any]) -> dict[str, Any] | None:
        kind = source.get("type")
        if kind == "vector" and str(source.get("url", "")).startswith(self._upstream):
            tilejson = await self._cached("tilejson.json", source["url"], STYLE_MAX_AGE)
            if tilejson is None:
                return None
            meta = json.loads(tilejson)
            tiles = meta.get("tiles") or []
            if not tiles or not str(tiles[0]).startswith(self._upstream):
                return None
            self._vector_template = str(tiles[0])
            self._vector_max_zoom = int(meta.get("maxzoom", _DEFAULT_VECTOR_MAX_ZOOM))
            return {
                "type": "vector",
                "tiles": [f"{_LOCAL}/v/{{z}}/{{x}}/{{y}}.pbf"],
                "minzoom": int(meta.get("minzoom", 0)),
                "maxzoom": self._vector_max_zoom,
            }
        relief = f"{self._upstream}/natural_earth/ne2sr/"
        if kind == "raster" and all(str(t).startswith(relief) for t in source.get("tiles", [None])):
            return {
                "type": "raster",
                "tiles": [f"{_LOCAL}/relief/{{z}}/{{x}}/{{y}}.png"],
                "tileSize": source.get("tileSize", 256),
                "maxzoom": min(int(source.get("maxzoom", _RELIEF_MAX_ZOOM)), _RELIEF_MAX_ZOOM),
            }
        return None

    async def _cached(self, key: str, url: str, max_age: float) -> bytes | None:
        hit = await self._cache_get(key)
        if hit is not None and hit[1] < max_age:
            return hit[0]
        fresh = await self._fetcher.fetch(url)
        if fresh is None:
            return hit[0] if hit is not None else None
        await self._cache_put(key, fresh)
        return fresh

    async def _cache_get(self, key: str) -> tuple[bytes, float] | None:
        """A cache read that degrades to a miss: a broken cache (an unreadable dir) falls
        through to an upstream fetch, never a 500."""
        try:
            return await self._cache.get(key)
        except Exception as exc:  # noqa: BLE001 - a broken cache degrades to a fetch
            log.warning("tiles.cache_get_failed", key=key, error=repr(exc))
            return None

    async def _cache_put(self, key: str, data: bytes) -> None:
        """A cache write that degrades to a no-op: a read-only volume still serves the
        freshly fetched asset. Caching is an optimization, not a precondition."""
        try:
            await self._cache.put(key, data)
        except Exception as exc:  # noqa: BLE001 - failing to cache still serves the asset
            log.warning("tiles.cache_put_failed", key=key, error=repr(exc))
