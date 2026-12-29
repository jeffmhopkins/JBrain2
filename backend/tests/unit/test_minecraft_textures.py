"""Bedrock's block textures for the bot's camera (MINECRAFT_BOT_PLAN §B3): the atlas a
sidecar zip becomes, and how the api gets and keeps one. Pictures here are synthetic
16 x 16s, never Mojang's."""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pytest
from PIL import Image

from jbrain.minecraft import client as mc_client
from jbrain.minecraft import render, textures
from jbrain.storage import FsBlobStore

SETTINGS: Any = type("S", (), {"minecraft_url": "http://mc", "minecraft_token": "t"})()


def _png(rgba: tuple[int, int, int, int], size: tuple[int, int] = (16, 16), fmt="PNG") -> bytes:
    buf = io.BytesIO()
    Image.new("RGBA", size, rgba).save(buf, fmt)
    return buf.getvalue()


def _zip(blocks: dict[str, Any], terrain: dict[str, Any], files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        # Mojang's files carry // comments.
        zf.writestr("blocks.json", "// header\n" + json.dumps(blocks))
        zf.writestr("terrain_texture.json", json.dumps({"texture_data": terrain}))
        for name, data in files.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _t(path: Any) -> dict[str, Any]:
    return {"textures": path}


def _rgb(a: textures.Atlas, block: str, face: int) -> tuple[int, ...]:
    got = a.lookup(block)
    assert got is not None
    return tuple(int(v) for v in a.tex[got[face]].reshape(-1, 3).mean(0).round())


def test_faces_come_from_blocks_json_through_terrain_texture() -> None:
    data = _zip(
        {
            "stone": {"textures": "stone"},
            "oak_log": {"textures": {"up": "log_top", "down": "log_top", "side": "log"}},
            "furnace": {"textures": {"up": "top", "down": "top", "east": "front"}},
            "half": {"textures": {"up": "stone"}},
            "nothing": {"textures": "nowhere"},
            "format_version": "1.1",
        },
        {
            "stone": _t("textures/blocks/stone"),
            "log_top": _t(["textures/blocks/log_top", "textures/blocks/other"]),
            "log": _t("textures/blocks/log"),
            "top": _t("textures/blocks/stone"),
            "front": _t("textures/blocks/front"),
            "nowhere": _t("textures/blocks/missing"),
        },
        {
            "blocks/stone.png": _png((100, 100, 100, 255)),
            "blocks/log_top.png": _png((200, 160, 100, 255)),
            "blocks/log.tga": _png((90, 60, 30, 255), fmt="TGA"),
            "blocks/front.png": _png((10, 20, 30, 255)),
        },
    )
    a = textures.build(data)
    assert a.sha256 == hashlib.sha256(data).hexdigest()
    assert _rgb(a, "stone", 0) == _rgb(a, "stone", 1) == (100, 100, 100)
    assert _rgb(a, "oak_log", 0) == (200, 160, 100)
    assert _rgb(a, "oak_log", 1) == (90, 60, 30)  # a .tga
    assert _rgb(a, "furnace", 1) == (10, 20, 30)
    # One face known: the others take it, never a hole.
    assert _rgb(a, "half", 2) == (100, 100, 100)
    assert a.lookup("nothing") is None and a.lookup("format_version") is None
    # The same file is one picture however many faces use it.
    assert len(a.tex) == 4


def test_carried_textures_win_and_gray_foliage_is_tinted() -> None:
    gray = _png((150, 150, 150, 255))
    data = _zip(
        {
            "grass": {
                "textures": {"up": "grass_top", "side": "dirt", "down": "dirt"},
                "carried_textures": {"up": "grass_carried_top", "side": "grass_side_c"},
            },
            "oak_leaves": {"textures": "leaves"},
            "spruce_leaves": {"textures": "leaves"},
            "vine": {"textures": "vine"},
            "stone": {"textures": "gray"},
        },
        {
            "grass_top": _t("textures/blocks/gray"),
            "grass_carried_top": _t("textures/blocks/green"),
            "grass_side_c": _t({"path": "textures/blocks/side", "overlay_color": "#00ff00"}),
            "dirt": _t("textures/blocks/dirt"),
            "leaves": _t("textures/blocks/gray"),
            "vine": _t("textures/blocks/gray"),
            "gray": _t("textures/blocks/gray"),
        },
        {
            "blocks/gray.png": gray,
            "blocks/green.png": _png((60, 140, 40, 255)),
            # The overlay's alpha marks where grass is: a top half, over dirt.
            "blocks/side.png": _side(),
            "blocks/dirt.png": _png((120, 80, 50, 255)),
        },
    )
    a = textures.build(data)
    assert a.lookup("grass_block") == a.lookup("grass")  # renamed in the game
    assert _rgb(a, "grass_block", 0) == (60, 140, 40)  # carried: already green
    side = a.tex[a.lookup("grass")[1]]  # type: ignore[index]
    assert tuple(side[0, 0]) == (0, 200, 0) and tuple(side[15, 0]) == (200, 200, 200)
    assert _rgb(a, "grass", 2) == (120, 80, 50)  # no carried bottom: the world's
    oak, spruce = _rgb(a, "oak_leaves", 0), _rgb(a, "spruce_leaves", 0)
    assert oak[1] > oak[0] and spruce[1] > spruce[0] and oak != spruce
    assert _rgb(a, "vine", 0)[1] > _rgb(a, "vine", 0)[0]
    assert _rgb(a, "stone", 0) == (150, 150, 150)  # not foliage: left gray


def _side() -> bytes:
    im = Image.new("RGBA", (16, 16), (200, 200, 200, 0))
    for y in range(8):
        for x in range(16):
            im.putpixel((x, y), (200, 200, 200, 255))
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def test_holes_flipbooks_and_odd_sizes() -> None:
    holes = Image.new("RGBA", (16, 16), (0, 0, 0, 0))
    for x in range(16):
        holes.putpixel((x, 0), (100, 200, 100, 255))
    buf = io.BytesIO()
    holes.save(buf, "PNG")
    flip = Image.new("RGBA", (16, 48), (0, 0, 255, 255))
    for y in range(16):
        for x in range(16):
            flip.putpixel((x, y), (255, 0, 0, 255))
    fb = io.BytesIO()
    flip.save(fb, "PNG")
    data = _zip(
        {
            "leafy": {"textures": "holes"},
            "lava": {"textures": "flip"},
            "big": {"textures": "big"},
            "clear": {"textures": "clear"},
            "junk": {"textures": "junk"},
        },
        {
            "holes": _t("textures/blocks/holes"),
            "flip": _t("textures/blocks/flip"),
            "big": _t("textures/blocks/big"),
            "clear": _t("textures/blocks/clear"),
            "junk": _t("textures/blocks/junk"),
        },
        {
            "blocks/holes.png": buf.getvalue(),
            "blocks/flip.png": fb.getvalue(),
            "blocks/big.png": _png((5, 6, 7, 255), (32, 32)),
            "blocks/clear.png": _png((0, 0, 0, 0)),
            "blocks/junk.png": b"not a picture",
        },
    )
    a = textures.build(data)
    leafy = a.tex[a.lookup("leafy")[0]]  # type: ignore[index]
    assert tuple(leafy[0, 0]) == (100, 200, 100)
    assert tuple(leafy[8, 8]) == (55, 110, 55)  # a hole: its color, darker
    assert _rgb(a, "lava", 0) == (255, 0, 0)  # the first frame only
    assert a.tex.shape[1:] == (16, 16, 3) and _rgb(a, "big", 0) == (5, 6, 7)
    assert a.lookup("clear") is None and a.lookup("junk") is None


@pytest.mark.parametrize(
    "data",
    [
        b"not a zip",
        _zip({}, {}, {})[:-30],
    ],
    # A zip carries the second it was made, so its bytes as an id differ between xdist
    # workers collecting a moment apart, and the run refuses to start.
    ids=["not a zip", "truncated"],
)
def test_a_bad_zip_is_refused(data: bytes) -> None:
    with pytest.raises(ValueError):
        textures.build(data)


def test_a_zip_without_bedrocks_json_is_refused() -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("blocks.json", "[]")
        zf.writestr("terrain_texture.json", "{}")
    with pytest.raises(ValueError, match="Bedrock"):
        textures.build(buf.getvalue())
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("other.json", "{}")
    with pytest.raises(ValueError, match=r"blocks\.json"):
        textures.build(buf.getvalue())


def test_a_textured_render_draws_texels_and_drops_the_flat_edges() -> None:
    from tests.unit.test_minecraft_render import _flat, _view

    checker = Image.new("RGBA", (16, 16))
    for y in range(16):
        for x in range(16):
            checker.putpixel((x, y), (250, 20, 20, 255) if (x + y) % 2 else (20, 20, 250, 255))
    buf = io.BytesIO()
    checker.save(buf, "PNG")
    a = textures.build(
        _zip(
            {"grass": {"textures": "c"}},
            {"c": _t("textures/blocks/c")},
            {"blocks/c.png": buf.getvalue()},
        )
    )
    view = _view(_flat, d=[0.0, -0.7, -0.7])
    flat = np.asarray(render.render(view, "pov")).astype(int)
    tex = np.asarray(render.render(view, "pov", a)).astype(int)
    ground = tex[-40:, :]
    # The checker's red and blue both show on the grass; flat, it's all green.
    assert (ground[..., 0] > ground[..., 2] + 60).mean() > 0.2
    assert (ground[..., 2] > ground[..., 0] + 60).mean() > 0.2
    assert (flat[-40:, :, 1] > flat[-40:, :, 0]).mean() > 0.9
    # Blocks it has no texture for stay flat: the log ahead.
    assert render.render_bytes(view, "pov", "PNG", a).startswith(b"\x89PNG")


@pytest.fixture
def sidecar(monkeypatch: pytest.MonkeyPatch):
    replies: dict[str, httpx.Response] = {}
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return replies.get(request.url.path, httpx.Response(404, json={"detail": "no"}))

    monkeypatch.setattr(mc_client, "_transport", httpx.MockTransport(handler))
    monkeypatch.setattr(textures, "_cache", None)
    monkeypatch.setattr(textures, "_bad", {})
    return seen, replies


async def test_the_atlas_is_fetched_once_and_kept_by_digest(sidecar, tmp_path: Path) -> None:
    seen, replies = sidecar
    data = _zip(
        {"stone": {"textures": "s"}},
        {"s": _t("textures/blocks/s")},
        {"blocks/s.png": _png((1, 2, 3, 255))},
    )
    sha = hashlib.sha256(data).hexdigest()
    blobs = FsBlobStore(tmp_path)
    # No set kept, or the sidecar down: flat colors, never an error.
    assert await textures.atlas(SETTINGS, blobs) is None
    replies["/status"] = httpx.Response(200, json={"textures": {"state": "missing"}})
    assert await textures.atlas(SETTINGS, blobs) is None
    replies["/status"] = httpx.Response(200, json={"textures": {"state": "ok", "sha256": sha}})
    replies["/bot/textures"] = httpx.Response(200, content=data)
    a = await textures.atlas(SETTINGS, blobs)
    assert a is not None and a.lookup("stone") is not None and await blobs.exists(sha)
    seen.clear()
    assert await textures.atlas(SETTINGS, blobs) is a
    assert seen == ["/status"]  # built once, in memory
    # A fresh api: read back from storage, not the sidecar.
    textures._cache = None
    seen.clear()
    assert (await textures.atlas(SETTINGS, blobs)) is not None
    assert seen == ["/status"]


async def test_a_set_that_changed_mid_fetch_or_is_broken_draws_flat(
    sidecar, tmp_path: Path
) -> None:
    _, replies = sidecar
    blobs = FsBlobStore(tmp_path)
    replies["/status"] = httpx.Response(200, json={"textures": {"state": "ok", "sha256": "a" * 64}})
    replies["/bot/textures"] = httpx.Response(200, content=b"other bytes")
    assert await textures.atlas(SETTINGS, blobs) is None
    junk = b"not a zip"
    sha = hashlib.sha256(junk).hexdigest()
    replies["/status"] = httpx.Response(200, json={"textures": {"state": "ok", "sha256": sha}})
    replies["/bot/textures"] = httpx.Response(200, content=junk)
    assert await textures.atlas(SETTINGS, blobs) is None
    # A digest that isn't one never names a path.
    replies["/status"] = httpx.Response(200, json={"textures": {"state": "ok", "sha256": "../x"}})
    replies["/bot/textures"] = httpx.Response(200, content=junk)
    assert await textures.atlas(SETTINGS, blobs) is None


def test_aliases_come_after_the_id_and_some_leaves_keep_their_own_color() -> None:
    gray = _png((150, 150, 150, 255))
    a = textures.build(
        _zip(
            {
                "seaLantern": {"textures": "g"},
                "grass_block": {"textures": "g"},
                "grass": {"textures": "other"},
                "pale_oak_leaves": {"textures": "g"},
            },
            {"g": _t("textures/blocks/g"), "other": _t("textures/blocks/o")},
            {"blocks/g.png": gray, "blocks/o.png": _png((1, 1, 1, 255))},
        )
    )
    assert a.lookup("sea_lantern") is not None
    assert _rgb(a, "grass_block", 0) != (1, 1, 1)  # its own entry wins
    assert _rgb(a, "pale_oak_leaves", 0) == (150, 150, 150)


def test_oversized_or_misshapen_json_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    data = _zip({"s": {"textures": "s"}}, {}, {})
    monkeypatch.setattr(textures, "JSON_MAX_BYTES", 10)
    with pytest.raises(ValueError, match="too big"):
        textures.build(data)
    monkeypatch.setattr(textures, "JSON_MAX_BYTES", 10**6)
    monkeypatch.setattr(textures, "UNPACKED_MAX_BYTES", 10)
    with pytest.raises(ValueError, match="unpacks"):
        textures.build(data)
    monkeypatch.setattr(textures, "UNPACKED_MAX_BYTES", 10**6)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("blocks.json", "{}")
        zf.writestr("terrain_texture.json", "[1, 2]")
    with pytest.raises(ValueError, match="Bedrock"):
        textures.build(buf.getvalue())


def test_each_face_gets_its_picture_and_sides_read_unmirrored() -> None:
    """A block's top, bottom and sides from each side, with a side picture whose left
    half is red and right half blue: whichever way the camera faces it, red is left."""
    from tests.unit.test_minecraft_render import _view

    half = Image.new("RGBA", (16, 16), (20, 20, 240, 255))
    for y in range(16):
        for x in range(8):
            half.putpixel((x, y), (240, 20, 20, 255))
    hb = io.BytesIO()
    half.save(hb, "PNG")
    a = textures.build(
        _zip(
            {"oak_log": {"textures": {"up": "t", "down": "b", "side": "s"}}},
            {
                "t": _t("textures/blocks/t"),
                "b": _t("textures/blocks/b"),
                "s": _t("textures/blocks/s"),
            },
            {
                "blocks/t.png": _png((20, 240, 20, 255)),
                "blocks/b.png": _png((240, 240, 20, 255)),
                "blocks/s.png": hb.getvalue(),
            },
        )
    )

    def log_at(cell: tuple[int, int, int]):
        return lambda x, y, z: 3 if (x, y, z) == cell else 0

    # Bot at (0.5, 64, 0.5), eye 65.62. A log 3 away each way, at eye height.
    for d, cell in (
        ([0.0, 0.0, -1.0], (0, 65, -3)),
        ([0.0, 0.0, 1.0], (0, 65, 3)),
        ([1.0, 0.0, 0.0], (3, 65, 0)),
        ([-1.0, 0.0, 0.0], (-3, 65, 0)),
    ):
        img = np.asarray(render.render(_view(log_at(cell), d=d), "pov", a)).astype(int)
        row = img[img.shape[0] // 2]
        cols = np.nonzero(np.abs(row - row[0]).sum(axis=1) > 40)[0]
        left, right = row[cols[2]], row[cols[-3]]
        assert left[0] > left[2] and right[2] > right[0], d
    up = np.asarray(render.render(_view(log_at((0, 62, 0)), d=[0, -1, 0.01]), "pov", a))
    mid = up[up.shape[0] // 2, up.shape[1] // 2].astype(int)
    assert mid[1] > mid[0] + 60  # looking down: the green top
    down = np.asarray(render.render(_view(log_at((0, 68, 0)), d=[0, 1, 0.01]), "pov", a))
    mid = down[down.shape[0] // 2, down.shape[1] // 2].astype(int)
    assert mid[0] > mid[2] + 60 and mid[1] > mid[2] + 60  # looking up: the yellow bottom


async def test_a_refetch_keeps_the_kept_set_and_a_bad_set_isnt_rebuilt(
    sidecar, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen, replies = sidecar
    blobs = FsBlobStore(tmp_path)
    data = _zip(
        {"stone": {"textures": "s"}},
        {"s": _t("textures/blocks/s")},
        {"blocks/s.png": _png((1, 2, 3, 255))},
    )
    sha = hashlib.sha256(data).hexdigest()
    replies["/status"] = httpx.Response(
        200, json={"textures": {"state": "fetching", "sha256": sha}}
    )
    replies["/bot/textures"] = httpx.Response(200, content=data)
    assert await textures.atlas(SETTINGS, blobs) is not None
    junk = b"PK not really"
    bad = hashlib.sha256(junk).hexdigest()
    replies["/status"] = httpx.Response(200, json={"textures": {"state": "ok", "sha256": bad}})
    replies["/bot/textures"] = httpx.Response(200, content=junk)
    calls: list[int] = []
    real = textures.build
    monkeypatch.setattr(textures, "build", lambda d: calls.append(1) or real(d))
    assert await textures.atlas(SETTINGS, blobs) is None
    assert await textures.atlas(SETTINGS, blobs) is None
    assert calls == [1]


async def test_a_damaged_kept_copy_is_replaced_and_a_bad_set_is_retried_later(
    sidecar, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen, replies = sidecar
    blobs = FsBlobStore(tmp_path)
    data = _zip(
        {"stone": {"textures": "s"}},
        {"s": _t("textures/blocks/s")},
        {"blocks/s.png": _png((1, 2, 3, 255))},
    )
    sha = hashlib.sha256(data).hexdigest()
    await blobs.put(data)
    blobs.path_for(sha).write_bytes(b"damaged")
    replies["/status"] = httpx.Response(200, json={"textures": {"state": "ok", "sha256": sha}})
    replies["/bot/textures"] = httpx.Response(200, content=data)
    assert await textures.atlas(SETTINGS, blobs) is not None
    assert await blobs.get(sha) == data
    # A set that failed to build is tried again once the retry time has passed.
    textures._cache = None
    textures._bad[sha] = -(10**9)
    assert await textures.atlas(SETTINGS, blobs) is not None
    # A status the sidecar can't give (a 5xx, a non-JSON body) is flat colors too.
    replies["/status"] = httpx.Response(500, text="boom")
    assert await textures.atlas(SETTINGS, blobs) is None
    replies["/status"] = httpx.Response(200, text="not json")
    assert await textures.atlas(SETTINGS, blobs) is None
