"""The basemap proxy: the cache, the cache-first service, and the style rewrite that keeps
every URL the phone sees on this box. The upstream HTTP fetch is faked — CI never reaches a
real map host."""

import json
import os
import time

from jbrain.tiles import ASSET_MAX_AGE, FsMapCache, MapService, retire_old_tile_sets, valid_tile

UP = "https://maps.example"
_PBF = b"\x1a\x02vector-tile"

_TILEJSON = {
    "tilejson": "3.0.0",
    "tiles": [f"{UP}/planet/20261220/{{z}}/{{x}}/{{y}}.pbf"],
    "minzoom": 0,
    "maxzoom": 14,
}


def _style(**extra: object) -> dict[str, object]:
    style: dict[str, object] = {
        "version": 8,
        "sources": {
            "openmaptiles": {"type": "vector", "url": f"{UP}/planet"},
            "ne2_shaded": {
                "type": "raster",
                "tiles": [f"{UP}/natural_earth/ne2sr/{{z}}/{{x}}/{{y}}.png"],
                "tileSize": 256,
                "maxzoom": 6,
            },
        },
        "glyphs": f"{UP}/fonts/{{fontstack}}/{{range}}.pbf",
        "sprite": f"{UP}/sprites/ofm_f384/ofm",
        "layers": [
            {"id": "background", "type": "background"},
            {"id": "relief", "type": "raster", "source": "ne2_shaded"},
            {"id": "water", "type": "fill", "source": "openmaptiles"},
        ],
    }
    style.update(extra)
    return style


class FakeFetcher:
    def __init__(self, routes: dict[str, bytes | None] | None = None) -> None:
        self.routes = routes if routes is not None else {}
        self.calls: list[str] = []

    async def fetch(self, url: str) -> bytes | None:
        self.calls.append(url)
        if url in self.routes:
            return self.routes[url]
        return _PBF if url.endswith((".pbf", ".png", ".json")) else None


def _upstream(style: dict[str, object] | None = None) -> FakeFetcher:
    body = json.dumps(style or _style()).encode()
    return FakeFetcher(
        {
            f"{UP}/styles/dark": body,
            f"{UP}/styles/positron": body,
            f"{UP}/planet": json.dumps(_TILEJSON).encode(),
        }
    )


def _service(tmp_path, fetcher: FakeFetcher, upstream: str = UP) -> MapService:  # noqa: ANN001
    return MapService(
        FsMapCache(tmp_path),
        fetcher,
        upstream=upstream,
        styles={"dark": "dark", "light": "positron"},
    )


def test_valid_tile_bounds() -> None:
    assert valid_tile(0, 0, 0, 14)
    assert valid_tile(2, 3, 3, 14)  # 2^2 = 4 → x/y in 0..3
    assert not valid_tile(2, 4, 0, 14)  # x out of grid
    assert not valid_tile(15, 0, 0, 14)  # zoom over max
    assert not valid_tile(-1, 0, 0, 14)


async def test_fs_cache_round_trips_with_age(tmp_path) -> None:  # noqa: ANN001
    cache = FsMapCache(tmp_path)
    assert await cache.get("v/3/1/2.pbf") is None
    await cache.put("v/3/1/2.pbf", _PBF)
    hit = await cache.get("v/3/1/2.pbf")
    assert hit is not None and hit[0] == _PBF and hit[1] < 60


async def test_style_points_every_url_back_at_the_box(tmp_path) -> None:  # noqa: ANN001
    svc = _service(tmp_path, _upstream())
    raw = await svc.style("dark")
    assert raw is not None
    style = json.loads(raw)
    assert UP not in raw.decode()
    assert style["sources"]["openmaptiles"] == {
        "type": "vector",
        "tiles": ["/api/tiles/v/{z}/{x}/{y}.pbf"],
        "minzoom": 0,
        "maxzoom": 14,
    }
    assert style["sources"]["ne2_shaded"]["tiles"] == ["/api/tiles/relief/{z}/{x}/{y}.png"]
    assert style["glyphs"] == "/api/tiles/fonts/{fontstack}/{range}.pbf"
    assert style["sprite"] == "/api/tiles/sprites/ofm_f384/ofm"
    assert [layer["id"] for layer in style["layers"]] == ["background", "relief", "water"]


async def test_an_unknown_source_is_dropped_with_its_layers(tmp_path) -> None:  # noqa: ANN001
    # A third-party source in the upstream style must never reach the phone.
    style = _style()
    sources = style["sources"]
    assert isinstance(sources, dict)
    sources["ads"] = {"type": "raster", "tiles": ["https://elsewhere.example/{z}/{x}/{y}.png"]}
    layers = style["layers"]
    assert isinstance(layers, list)
    layers.append({"id": "ad", "type": "raster", "source": "ads"})
    style["glyphs"] = "https://elsewhere.example/fonts/{fontstack}/{range}.pbf"
    style["sprite"] = "https://elsewhere.example/sprite"
    raw = await _service(tmp_path, _upstream(style)).style("dark")
    assert raw is not None
    out = json.loads(raw)
    assert "elsewhere" not in raw.decode()
    assert "ads" not in out["sources"]
    assert "ad" not in [layer["id"] for layer in out["layers"]]
    assert "glyphs" not in out and "sprite" not in out


async def test_the_light_scheme_reads_its_own_style(tmp_path) -> None:  # noqa: ANN001
    fetcher = _upstream()
    svc = _service(tmp_path, fetcher)
    assert await svc.style("light") is not None
    assert f"{UP}/styles/positron" in fetcher.calls
    assert await svc.style("sepia") is None


async def test_a_vector_tile_uses_the_tilejson_template_then_the_cache(tmp_path) -> None:  # noqa: ANN001
    fetcher = _upstream()
    svc = _service(tmp_path, fetcher)
    assert await svc.vector(5, 1, 1) == _PBF
    assert f"{UP}/planet/20261220/5/1/1.pbf" in fetcher.calls
    before = len(fetcher.calls)
    assert await svc.vector(5, 1, 1) == _PBF
    assert len(fetcher.calls) == before  # served from disk


async def test_tiles_past_the_vector_max_zoom_are_never_fetched(tmp_path) -> None:  # noqa: ANN001
    fetcher = _upstream()
    svc = _service(tmp_path, fetcher)
    await svc.style("dark")
    fetcher.calls.clear()
    assert await svc.vector(15, 0, 0) is None
    assert await svc.vector(2, 9, 0) is None  # x outside the 2^2 grid
    assert await svc.relief(7, 0, 0) is None
    assert fetcher.calls == []


async def test_bad_font_and_sprite_names_are_refused(tmp_path) -> None:  # noqa: ANN001
    fetcher = _upstream()
    svc = _service(tmp_path, fetcher)
    assert await svc.glyphs("../../etc", "0-255") is None
    assert await svc.glyphs("Noto Sans Regular", "0-255/x") is None
    assert await svc.sprite("../secrets.json") is None
    assert await svc.sprite("ofm_f384/ofm.svg") is None
    assert fetcher.calls == []


async def test_fonts_and_sprites_are_proxied(tmp_path) -> None:  # noqa: ANN001
    fetcher = _upstream()
    svc = _service(tmp_path, fetcher)
    assert await svc.glyphs("Noto Sans Regular", "0-255") == _PBF
    assert f"{UP}/fonts/Noto%20Sans%20Regular/0-255.pbf" in fetcher.calls
    assert await svc.sprite("ofm_f384/ofm@2x.png") == _PBF
    assert f"{UP}/sprites/ofm_f384/ofm@2x.png" in fetcher.calls
    assert await svc.relief(3, 2, 3) == _PBF


async def test_an_old_copy_is_refreshed_and_kept_when_the_refresh_fails(tmp_path) -> None:  # noqa: ANN001
    fetcher = _upstream()
    svc = _service(tmp_path, fetcher)
    url = f"{UP}/natural_earth/ne2sr/3/2/3.png"
    fetcher.routes[url] = b"old"
    assert await svc.relief(3, 2, 3) == b"old"
    path = tmp_path / "relief" / "3" / "2" / "3.png"
    stale = time.time() - ASSET_MAX_AGE - 60
    os.utime(path, (stale, stale))
    fetcher.routes[url] = None  # the upstream is down
    assert await svc.relief(3, 2, 3) == b"old"
    fetcher.routes[url] = b"new"
    assert await svc.relief(3, 2, 3) == b"new"


async def test_disabled_when_no_upstream(tmp_path) -> None:  # noqa: ANN001
    fetcher = _upstream()
    svc = _service(tmp_path, fetcher, upstream="")
    assert svc.enabled is False
    assert await svc.style("dark") is None
    assert await svc.vector(5, 1, 1) is None
    assert fetcher.calls == []


async def test_upstream_failure_returns_none_and_caches_nothing(tmp_path) -> None:  # noqa: ANN001
    fetcher = FakeFetcher({f"{UP}/styles/dark": None})
    svc = _service(tmp_path, fetcher)
    assert await svc.style("dark") is None
    assert await svc.vector(5, 1, 1) is None
    assert list(tmp_path.iterdir()) == []


async def test_an_unreadable_style_is_none(tmp_path) -> None:  # noqa: ANN001
    fetcher = FakeFetcher({f"{UP}/styles/dark": b"<html>not json"})
    assert await _service(tmp_path, fetcher).style("dark") is None


class BrokenCache:
    """A cache whose disk I/O always fails — e.g. a root-owned volume the
    non-root app can't write (the bug that once blanked the basemap)."""

    async def get(self, key: str) -> tuple[bytes, float] | None:
        raise PermissionError("cache dir unreadable")

    async def put(self, key: str, data: bytes) -> None:
        raise PermissionError("cache dir unwritable")


async def test_unwritable_cache_still_serves_the_asset() -> None:
    fetcher = _upstream()
    svc = MapService(BrokenCache(), fetcher, upstream=UP, styles={"dark": "dark"})
    assert await svc.relief(3, 2, 3) == _PBF


def test_retiring_old_tile_sets_keeps_only_the_live_one(tmp_path) -> None:  # noqa: ANN001
    # The CARTO caches held its "API key required" stamp as if it were the map.
    (tmp_path / "ofm" / "v").mkdir(parents=True)
    (tmp_path / "ofm" / "v" / "keep.pbf").write_bytes(_PBF)
    (tmp_path / "1a2b3c4d" / "16" / "1").mkdir(parents=True)
    (tmp_path / "1a2b3c4d" / "16" / "1" / "2.png").write_bytes(b"stamp")
    (tmp_path / "stray.tmp").write_bytes(b"x")
    removed = retire_old_tile_sets(tmp_path)
    assert sorted(removed) == ["1a2b3c4d", "stray.tmp"]
    assert [p.name for p in tmp_path.iterdir()] == ["ofm"]
    assert (tmp_path / "ofm" / "v" / "keep.pbf").exists()
    assert retire_old_tile_sets(tmp_path / "missing") == []
