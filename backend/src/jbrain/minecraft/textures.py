"""Bedrock's own block textures for the bot's camera (docs/plans/MINECRAFT_BOT_PLAN.md §B3).

The sidecar keeps one pinned `Mojang/bedrock-samples` tag's block textures and the two
JSON files that name them (`deploy/minecraft/textures.py`), as one zip. Here that zip
becomes an `Atlas`: one 16 × 16 picture per face (top, side, bottom) of every block the
game names, so the renderer can draw a face's texel rather than its flat color.

- **Which picture.** `blocks.json` names each block's faces; `terrain_texture.json` turns
  a name into a file. A block's `carried_textures` (the inventory icon's) are preferred
  where they exist, because they come already tinted: in the world, grass, leaves and
  vines are gray and the biome colors them, and a view carries no biome.
- **Tints.** A gray grass, leaves or vine picture that has no carried one is tinted with
  the plains colors, as the wreck spike's `prep_tex.py` does. An `overlay_color` (grass's
  side) tints the part of the picture its alpha marks.
- **Holes.** The camera draws every solid block as a cube, so a leaf's see-through texels
  are filled with its own color, darker, as the inside of a tree reads.

The zip is cached in a storage namespace by its digest (rule 2), and the atlas built from
it in memory; a box without the set renders in flat colors (`atlas` answers None).
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import itertools
import json
import logging
import re
import time
import zipfile
from dataclasses import dataclass
from typing import Any

import numpy as np
from PIL import Image

from jbrain.minecraft import client as mc
from jbrain.storage import BlobStore

log = logging.getLogger(__name__)

NAMESPACE = "minecraft-textures"
SIZE = 16
# Ids the game renamed after `blocks.json`'s keys were set, tried after the id itself.
ALIASES = {
    "grass_block": "grass",
    "sugar_cane": "reeds",
    "sea_lantern": "seaLantern",
    "trip_wire": "tripWire",
    "invisible_bedrock": "invisibleBedrock",
}
GRASS_TINT = (145, 189, 89)
FOLIAGE_TINT = (119, 171, 47)
# Leaves the game draws in their own colors, never the biome's.
UNTINTED_LEAVES = ("pale_oak", "cherry", "azalea")
LEAF_TINTS = {"spruce": (97, 153, 97), "birch": (128, 167, 85), "mangrove": (146, 193, 68)}
# A texel more see-through than this is a hole; holes take the picture's mean, darker.
HOLE_ALPHA = 128
HOLE_LIGHT = 0.55
# A picture whose channels differ by less than this on average is gray, for the biome.
GRAY_SPREAD = 12.0
# Past these a zip is not one the sidecar made.
ZIP_MAX_BYTES = 32 * 1024 * 1024
FILES_MAX = 6000
JSON_MAX_BYTES = 2 * 1024 * 1024
PICTURE_MAX_BYTES = 1024 * 1024
# What the members say they unpack to, all told: a zip can't claim gigabytes.
UNPACKED_MAX_BYTES = 64 * 1024 * 1024
PICTURES_MAX = 8000
PICTURE_MAX_PIXELS = 512 * 512
FACES = ("up", "side", "down")


@dataclass(frozen=True)
class Atlas:
    """`tex[i]` a 16 × 16 RGB picture; `faces[block]` its (top, side, bottom) indexes."""

    tex: np.ndarray
    faces: dict[str, tuple[int, int, int]]
    sha256: str

    def lookup(self, name: str) -> tuple[int, int, int] | None:
        return self.faces.get(name) or self.faces.get(ALIASES.get(name, ""))


def _json(data: bytes) -> Any:
    # Mojang's files carry // comments, which json refuses. None of their strings holds
    # a `//` (no URLs), so cutting each line at one is safe for these two files.
    return json.loads(re.sub(r"//[^\n]*", "", data.decode("utf-8")))


# A face's own key first (over both sources), then what stands in for it.
_EXACT = {"up": ("up",), "down": ("down",), "side": ("side", "east", "north", "south", "west")}
_STAND_IN = {"up": ("side",), "down": ("side",), "side": ()}


def _face_key(src: Any, face: str, exact: bool) -> str | None:
    if isinstance(src, str):
        return src
    if not isinstance(src, dict):
        return None
    for k in (_EXACT if exact else _STAND_IN)[face]:
        if isinstance(src.get(k), str):
            return str(src[k])
    return None


def _path_of(terrain: dict[str, Any], key: str) -> tuple[str, str | None] | None:
    """(file path, overlay color) of a terrain name's first variant."""
    entry = terrain.get(key)
    if not isinstance(entry, dict):
        return None
    t = entry.get("textures")
    if isinstance(t, list):
        t = t[0] if t else None
    if isinstance(t, str):
        return t, None
    if isinstance(t, dict) and isinstance(t.get("path"), str):
        color = t.get("overlay_color") or t.get("tint_color")
        return t["path"], color if isinstance(color, str) else None
    return None


def _hex(color: str) -> tuple[int, int, int] | None:
    m = re.fullmatch(r"#([0-9a-fA-F]{6})", color)
    if not m:
        return None
    v = int(m.group(1), 16)
    return (v >> 16) & 255, (v >> 8) & 255, v & 255


def _biome_tint(block: str) -> tuple[int, int, int] | None:
    if "leaves" in block:
        if any(k in block for k in UNTINTED_LEAVES):
            return None
        for kind, rgb in LEAF_TINTS.items():
            if kind in block:
                return rgb
        return FOLIAGE_TINT
    if any(k in block for k in ("grass", "fern", "vine", "lily_pad")):
        return GRASS_TINT
    return None


def picture(data: bytes, overlay: tuple[int, int, int] | None) -> np.ndarray | None:
    """One file as a 16 × 16 RGBA float picture: a flipbook's first frame, overlay tinted
    where the alpha marks it. None for a file Pillow can't read or that's oversized."""
    try:
        # Only the two formats the set holds: no other Pillow decoder is reachable.
        with Image.open(io.BytesIO(data), formats=["PNG", "TGA"]) as im:
            if im.width * im.height > PICTURE_MAX_PIXELS or im.width < 1:
                return None
            # Flipbooks (water, lava, fire) stack their frames down the picture.
            im = im.convert("RGBA").crop((0, 0, im.width, min(im.width, im.height)))
            if im.size != (SIZE, SIZE):
                im = im.resize((SIZE, SIZE), Image.Resampling.NEAREST)
            a = np.asarray(im, np.float32).copy()
    except (OSError, ValueError, Image.DecompressionBombError):
        return None
    if overlay is not None:
        # Grass's side: the alpha says where the grass is, and the whole face is opaque.
        mask = a[..., 3] > 0
        a[mask, :3] *= np.array(overlay, np.float32) / 255
        a[..., 3] = 255
    return a


def _finish(a: np.ndarray, tint: tuple[int, int, int] | None) -> np.ndarray | None:
    rgb, alpha = a[..., :3], a[..., 3]
    if tint is not None and float(np.mean(np.ptp(rgb, axis=-1))) < GRAY_SPREAD:
        rgb = rgb * (np.array(tint, np.float32) / 255)
    solid = alpha >= HOLE_ALPHA
    if not solid.any():
        return None
    if not solid.all():
        rgb = rgb.copy()
        rgb[~solid] = rgb[solid].mean(axis=0) * HOLE_LIGHT
    return np.clip(rgb, 0, 255).astype(np.uint8)


def build(data: bytes) -> Atlas:
    """The atlas of a sidecar zip. Raises ValueError for a zip that isn't one."""
    if len(data) > ZIP_MAX_BYTES:
        raise ValueError("the textures zip is too big")
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise ValueError("the textures aren't a zip") from exc
    with zf:
        infos = zf.infolist()
        if len(infos) > FILES_MAX:
            raise ValueError("the textures zip holds too many files")
        sizes = {i.filename: i.file_size for i in infos}
        if sum(sizes.values()) > UNPACKED_MAX_BYTES:
            raise ValueError("the textures zip unpacks too big")
        if max(sizes.get("blocks.json", 0), sizes.get("terrain_texture.json", 0)) > JSON_MAX_BYTES:
            raise ValueError("the textures zip's JSON is too big")
        try:
            blocks = _json(zf.read("blocks.json"))
            terrain = _json(zf.read("terrain_texture.json"))
        except (KeyError, ValueError, UnicodeDecodeError, zipfile.BadZipFile) as exc:
            raise ValueError("the textures zip has no readable blocks.json") from exc
        terrain = terrain.get("texture_data") if isinstance(terrain, dict) else None
        if not isinstance(blocks, dict) or not isinstance(terrain, dict):
            raise ValueError("the textures zip's JSON isn't Bedrock's")
        pics: list[np.ndarray] = []
        made: dict[tuple[str, str | None, Any], int] = {}

        def load(path: str, overlay: str | None, tint: Any) -> int:
            key = (path, overlay, tint)
            if key in made:
                return made[key]
            made[key] = -1
            if len(pics) >= PICTURES_MAX:
                return -1
            rel = path.removeprefix("textures/")
            for name in (f"{rel}.png", f"{rel}.tga"):
                if name in sizes and sizes[name] <= PICTURE_MAX_BYTES:
                    a = picture(zf.read(name), _hex(overlay) if overlay else None)
                    done = _finish(a, tint) if a is not None else None
                    if done is not None:
                        made[key] = len(pics)
                        pics.append(done)
                    break
            return made[key]

        faces: dict[str, tuple[int, int, int]] = {}
        for block, entry in blocks.items():
            if not isinstance(entry, dict):
                continue
            got: list[int] = []
            for face in FACES:
                idx = -1
                for exact, (src, tint) in itertools.product(
                    (True, False),
                    (
                        (entry.get("carried_textures"), None),
                        (entry.get("textures"), _biome_tint(block)),
                    ),
                ):
                    key = _face_key(src, face, exact)
                    where = _path_of(terrain, key) if key else None
                    if where is not None:
                        idx = load(where[0], where[1], tint)
                        if idx >= 0:
                            break
                got.append(idx)
            if any(i >= 0 for i in got):
                fill = next(i for i in got if i >= 0)
                up, side, down = (i if i >= 0 else fill for i in got)
                faces[str(block)] = (up, side, down)
    tex = np.stack(pics) if pics else np.zeros((0, SIZE, SIZE, 3), np.uint8)
    return Atlas(tex, faces, hashlib.sha256(data).hexdigest())


_cache: Atlas | None = None
# Sets that wouldn't build, by digest, and when: one isn't rebuilt on every look, but is
# tried again later, so a passing failure (memory, a shutdown) doesn't last till restart.
_bad: dict[str, float] = {}
BAD_RETRY_S = 600.0
_lock = asyncio.Lock()


async def atlas(settings: Any, blobs: BlobStore) -> Atlas | None:
    """The kept set's atlas, or None (no set, the sidecar unreachable, a bad zip): then
    the camera draws flat colors, never fails for it."""
    global _cache
    try:
        status = (await mc.call(settings, "GET", "/status")).get("textures") or {}
    except Exception:  # noqa: BLE001 — no status (a 5xx, a non-JSON body) is flat colors
        return None
    if not isinstance(status, dict):
        return None
    # A digest, not `ok`: during a refetch the sidecar still serves the kept set.
    sha = status.get("sha256")
    if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{64}", sha):
        return None
    if time.monotonic() - _bad.get(sha, -BAD_RETRY_S) < BAD_RETRY_S:
        return None
    if _cache is not None and _cache.sha256 == sha:
        return _cache
    async with _lock:
        if _cache is not None and _cache.sha256 == sha:
            return _cache
        try:
            kept = await blobs.exists(sha)
            data = await blobs.get(sha) if kept else b""
            # A kept copy is checked too: a damaged one is replaced, not kept failing.
            if hashlib.sha256(data).hexdigest() != sha:
                data = await mc.image(settings, "/bot/textures")
                if hashlib.sha256(data).hexdigest() != sha:
                    # Fetched again between the status and the read: next time.
                    return None
                if kept:
                    await blobs.delete(sha)
                await blobs.put(data)
        except Exception as exc:  # noqa: BLE001 — unreachable or unwritable: flat colors
            log.warning("minecraft textures unreachable: %s", exc)
            return None
        try:
            _cache = await asyncio.to_thread(build, data)
        except Exception as exc:  # noqa: BLE001 — a bad set means flat colors, never a failed look
            log.warning("minecraft textures unusable: %s", exc)
            _bad[sha] = time.monotonic()
            return None
        return _cache
