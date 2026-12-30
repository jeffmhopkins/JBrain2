"""The bot's camera (docs/plans/MINECRAFT_BOT_PLAN.md §B3): a small voxel ray caster that
draws a `look`'s view, the box of blocks the bot read around itself, as a picture.

The game server has no camera and Bedrock has no Linux client, so the box draws its own
frames. Two cameras: `pov` from the bot's eyes along its facing, and `chase` behind and
above it, pulled in to open air underground and with what stands between it and the
bot cut away, so a strip mine shows the bot, not stone. Faces are drawn with Bedrock's own
block textures where the box has them (`textures.Atlas`), and in the flat colors the
wrapper sent with the view where it doesn't.

All of it is numpy over every pixel at once: each ray steps through the grid (DDA) until
it meets a solid block or leaves the box, where it draws sky or ground. It runs off the
event loop (`render_bytes` is sync; callers use `asyncio.to_thread`).
"""

from __future__ import annotations

import io
import math
from dataclasses import dataclass
from typing import Any

import numpy as np
from PIL import Image

from jbrain.minecraft.textures import SIZE, Atlas

POV_SIZE = (384, 216)
CHASE_SIZE = (640, 360)
FOV_DEG = 70.0
EYE = 1.62
# A block the view has no color for: a neutral stone gray, never a hole.
UNKNOWN = (128, 128, 128)
OPEN = frozenset({"air", "cave_air", "void_air", "light_block"})
# Seen through with a tint, not stopped at.
TINTED = {"water": (48, 90, 200), "flowing_water": (48, 90, 200)}
TINT = 0.35
# Light on a face by its side: tops brightest, as the game shades them. This is the sky's
# share; the sun's comes on top, on the faces turned to it and only where it reaches.
SIDE_LIGHT = {0: 0.8, 1: 1.0, 2: 0.65}
BOTTOM_LIGHT = 0.5
SKY_SHARE = 0.85
SUN_SHARE = 0.3
MOON_SHARE = 0.18
# Corners closed in by the blocks around them go darker, as the game's smooth lighting
# does: each of the up-to-three neighbors takes this much off. Not so much that a tunnel,
# closed in at every corner, goes too dark to work in.
AO_STEP = 0.1
# Night never goes dark: the renderer has no torch light, and night work must still show.
NIGHT_FLOOR = 0.6
SKY_DAY = np.array([132, 182, 240], np.float32)
SKY_NIGHT = np.array([46, 58, 104], np.float32)
GROUND = np.array([70, 62, 54], np.float32)
# Distance haze toward the sky's color: near blocks keep their contrast, far ones fade, so
# depth reads at a glance.
FOG = 0.018
# Block edges drawn a little darker: flat colors alone give no sense of size or distance.
EDGE = 0.06
EDGE_LIGHT = 0.82
# Entities by kind, drawn as one- or two-block boxes in their floor cell.
BOT_COLOR = (40, 110, 220)
ENTITY_COLORS = {
    "player": (220, 180, 60),
    "zombie": (60, 140, 70),
    "skeleton": (200, 200, 200),
    "creeper": (90, 200, 80),
    "spider": (70, 50, 50),
}
ENTITY_DEFAULT = (200, 90, 160)
CHASE_BACK = 6.0
CHASE_UP = 3.5
# Everything from the bot's feet up that stands between the chase camera and the bot is
# cut away (a tree, a wall, a tunnel's roof), stopping this short of the bot itself.
CUTAWAY_SHORT = 0.8
MARGIN = 0.35
CHASE_MIN = 1.5


@dataclass(frozen=True)
class Grid:
    """A view decoded: `idx[x, y, z]` into `colors`, `kind[x, y, z]` 0 open, 1 solid,
    2 tinted, and the box's corner."""

    idx: np.ndarray
    kind: np.ndarray
    colors: np.ndarray
    tints: np.ndarray
    origin: tuple[int, int, int]
    # How many of `colors` are the view's palette; the rest are entities'.
    blocks: int


def decode_runs(runs: str, pal_chars: str, total: int) -> np.ndarray:
    """The run string back to palette indexes, y-major then z then x."""
    out = np.empty(total, np.int32)
    i = n = 0
    while i < len(runs):
        c = pal_chars.find(runs[i])
        if c < 0:
            raise ValueError("a run names no palette entry")
        i += 1
        j = i
        while j < len(runs) and (runs[j].isdigit() or "a" <= runs[j] <= "z"):
            j += 1
        count = int(runs[i:j], 36) if j > i else 1
        if n + count > total:
            raise ValueError("the runs overfill the box")
        out[n : n + count] = c
        n += count
        i = j
    if n != total:
        raise ValueError("the runs don't fill the box")
    return out


PAL = "".join(chr(c) for c in range(32, 127) if not (chr(c).isdigit() or "a" <= chr(c) <= "z"))
PAL = PAL.replace('"', "").replace("\\", "")


def grid(view: dict[str, Any]) -> Grid:
    sx, sy, sz = view["s"]
    flat = decode_runs(view["r"], PAL, sx * sy * sz)
    idx = flat.reshape(sy, sz, sx).transpose(2, 0, 1).copy()
    names = list(view["p"])
    colors = view.get("c") or [None] * len(names)
    clear = view.get("clear") or [False] * len(names)
    n = len(names)
    # Room after the palette for the entities' own colors.
    extra = [BOT_COLOR, ENTITY_DEFAULT, *ENTITY_COLORS.values()]
    table = np.array([tuple(c) if c else UNKNOWN for c in colors] + extra, np.float32)
    tints = np.zeros_like(table)
    kinds = np.ones(n + len(extra), np.uint8)
    for i, name in enumerate(names):
        if name in OPEN or clear[i]:
            kinds[i] = 0
        elif name in TINTED:
            kinds[i] = 2
            tints[i] = TINTED[name]
    kind = kinds[idx]
    o = view["o"]
    g = Grid(idx, kind, table, tints, (o[0], o[1], o[2]), n)
    _place_entities(g, view, n, with_bot=False)
    return g


def place_bot(g: Grid, view: dict[str, Any]) -> None:
    """The bot's own body, for a camera outside it (placed after the camera is)."""
    _place_entities(g, {"bot": view["bot"]}, len(view["p"]), with_bot=True)


def _place_entities(g: Grid, view: dict[str, Any], base: int, with_bot: bool) -> None:
    keys = list(ENTITY_COLORS)

    def put(x: float, y: float, z: float, color: int, tall: int) -> None:
        cx, cy, cz = (math.floor(v) - o for v, o in zip((x, y, z), g.origin, strict=True))
        for dy in range(tall):
            p = (cx, cy + dy, cz)
            if all(0 <= p[k] < g.idx.shape[k] for k in range(3)) and g.kind[p] == 0:
                g.idx[p] = color
                g.kind[p] = 1

    for e in view.get("ents") or []:
        k = e.get("k")
        color = base + 2 + keys.index(k) if k in ENTITY_COLORS else base + 1
        put(e["x"], e["y"], e["z"], color, 1 if k == "spider" else 2)
    if with_bot:
        b = view["bot"]
        put(b["x"], b["y"], b["z"], base, 2)


def _brightness(tick: int) -> float:
    # 0 is sunrise in Bedrock's day clock, 6000 noon, 12000 sunset, 18000 midnight.
    day = 0.5 + 0.5 * math.sin((tick % 24_000) / 24_000 * 2 * math.pi)
    return NIGHT_FLOOR + (1 - NIGHT_FLOOR) * min(1.0, day * 1.6)


def _norm(v: np.ndarray) -> np.ndarray:
    n = np.linalg.norm(v)
    return v / n if n > 1e-9 else v


def _flat_dir(d: list[float]) -> np.ndarray:
    f = np.array([d[0], 0.0, d[2]], np.float64)
    return _norm(f) if np.linalg.norm(f) > 1e-6 else np.array([0.0, 0.0, 1.0])


def _first_solid(g: Grid, start: np.ndarray, end: np.ndarray) -> float:
    """How far along start→end the first solid cell is, 0..1 (1: none in the way)."""
    steps = max(2, int(np.linalg.norm(end - start) * 4))
    for i in range(1, steps + 1):
        p = start + (end - start) * (i / steps)
        c = tuple(int(math.floor(p[k])) - g.origin[k] for k in range(3))
        if all(0 <= c[k] < g.idx.shape[k] for k in range(3)) and g.kind[c] == 1:
            return (i - 1) / steps
    return 1.0


def camera(g: Grid, view: dict[str, Any], kind: str) -> tuple[np.ndarray, np.ndarray, float]:
    """The camera's eye, its forward direction, and (for `chase`) how far the bot is."""
    b = view["bot"]
    feet = np.array([b["x"], b["y"], b["z"]], np.float64)
    if kind == "pov":
        return feet + [0, EYE, 0], _norm(np.array(b["d"], np.float64)), 0.0
    head = feet + [0, EYE, 0]
    # Back at head height first, then up: in a tunnel or a house the camera stops at the
    # first wall each way, a little short of it, so it is always in open air.
    back = head - _flat_dir(b["d"]) * CHASE_BACK
    behind = head + (back - head) * max(0.0, _first_solid(g, head, back) - MARGIN / CHASE_BACK)
    high = behind + [0, CHASE_UP, 0]
    eye = behind + (high - behind) * max(0.0, _first_solid(g, behind, high) - MARGIN / CHASE_UP)
    look = _norm(feet + [0, 1.0, 0] - eye)
    return eye, look, float(np.linalg.norm(feet + [0, 1.0, 0] - eye))


def _rays(forward: np.ndarray, size: tuple[int, int]) -> np.ndarray:
    w, h = size
    up = np.array([0.0, 1.0, 0.0])
    right = np.cross(forward, up)
    if np.linalg.norm(right) < 1e-6:
        right = np.array([1.0, 0.0, 0.0])
    right = _norm(right)
    true_up = np.cross(right, forward)
    half = math.tan(math.radians(FOV_DEG) / 2)
    xs = (np.arange(w) + 0.5) / w * 2 - 1
    ys = 1 - (np.arange(h) + 0.5) / h * 2
    u, v = np.meshgrid(xs * half, ys * half * h / w)
    d = forward[None, None, :] + u[..., None] * right + v[..., None] * true_up
    return d / np.linalg.norm(d, axis=-1, keepdims=True)


@dataclass(frozen=True)
class Hits:
    """Per pixel: the palette index hit (-1 for none), the axis of the face it entered
    (0 x, 1 y, 2 z) and the ray's step along it (+1: the face looks down that axis'
    negative side), the distance, and the tint picked up through water on the way."""

    index: np.ndarray
    axis: np.ndarray
    sign: np.ndarray
    dist: np.ndarray
    tint: np.ndarray
    tint_w: np.ndarray
    # The grid cell hit, in the box's own coordinates (-1 for none).
    cell: np.ndarray


def cast(
    g: Grid, eye: np.ndarray, dirs: np.ndarray, bot_dist: float = 0.0, cut_y: float | None = None
) -> Hits:
    """Every ray at once through the grid."""
    h, w, _ = dirs.shape
    d = dirs.reshape(-1, 3)
    n = d.shape[0]
    o = np.asarray(g.origin, np.float64)
    shape = np.asarray(g.idx.shape)
    local = eye - o
    cell = np.floor(local).astype(np.int64)[None, :].repeat(n, 0)
    step = np.where(d >= 0, 1, -1).astype(np.int64)
    with np.errstate(divide="ignore"):
        inv = np.where(np.abs(d) > 1e-12, 1.0 / np.abs(d), np.inf)
    nxt = np.where(d >= 0, cell + 1 - local, local - cell)
    t_max = nxt * inv
    t_delta = inv
    hit = np.full(n, -1, np.int64)
    axis = np.zeros(n, np.int64)
    sign = np.zeros(n, np.int64)
    dist = np.full(n, np.inf)
    hit_cell = np.full((n, 3), -1, np.int64)
    tint = np.zeros((n, 3), np.float32)
    tint_w = np.zeros(n, np.float32)
    alive = np.ones(n, bool)
    t = np.zeros(n)
    last_axis = np.ones(n, np.int64)
    max_steps = int(shape.sum() * 2 + 8)
    eye_inside = bool(np.all((local >= 0) & (local < shape)))
    for _ in range(max_steps):
        if not alive.any():
            break
        inside = np.all((cell >= 0) & (cell < shape), axis=1)
        # A ray that starts outside the box may enter it later; one that was inside and
        # leaves is done.
        if eye_inside:
            alive &= inside
        live = alive & inside
        if live.any():
            li = np.nonzero(live)[0]
            c = cell[li]
            k = g.kind[c[:, 0], c[:, 1], c[:, 2]]
            ix = g.idx[c[:, 0], c[:, 1], c[:, 2]]
            if cut_y is not None:
                # Whole blocks, by how far their middle is from the camera.
                near = np.linalg.norm(c + o + 0.5 - eye, axis=1) < bot_dist - CUTAWAY_SHORT
                # Never the bot or a mob: only blocks are cut away.
                cut = (c[:, 1] + o[1] >= cut_y) & near & (ix < g.blocks)
                k = np.where(cut, 0, k)
            water = k == 2
            if water.any():
                wi = li[water]
                fresh = tint_w[wi] == 0
                tint[wi[fresh]] = g.tints[ix[water][fresh]]
                tint_w[wi[fresh]] = TINT
            solid = k == 1
            if solid.any():
                si = li[solid]
                hit[si] = ix[solid]
                axis[si] = last_axis[si]
                sign[si] = step[si, last_axis[si]]
                dist[si] = t[si]
                hit_cell[si] = c[solid]
                alive[si] = False
        a = np.argmin(t_max, axis=1)
        rows = np.arange(n)
        t = t_max[rows, a]
        cell[rows, a] += step[rows, a]
        t_max[rows, a] += t_delta[rows, a]
        last_axis = a
        if not eye_inside:
            # Far past the box with nothing hit: give up on that ray.
            alive &= t < float(shape.max() * 4 + np.linalg.norm(local))
    return Hits(
        hit.reshape(h, w),
        axis.reshape(h, w),
        sign.reshape(h, w),
        dist.reshape(h, w),
        tint.reshape(h, w, 3),
        tint_w.reshape(h, w),
        hit_cell.reshape(h, w, 3),
    )


def sun(tick: int) -> tuple[np.ndarray, float]:
    """Toward the light that's up, and its share: the sun by day, the moon by night. It
    crosses east to west (+x to -x) with the day clock, a little to the south."""
    a = (tick % 24_000) / 24_000 * 2 * math.pi
    # +z is south: the tilt sets north and south walls apart.
    d = np.array([math.cos(a), math.sin(a), 0.3])
    if d[1] < 0:
        # Below the horizon: the moon is opposite, and dimmer.
        return _norm(np.array([-d[0], -d[1], d[2]])), MOON_SHARE * min(1.0, -d[1] / 0.1)
    # Faded in and out at the horizon, so the light doesn't jump at sunrise and sunset.
    return _norm(d), SUN_SHARE * min(1.0, d[1] / 0.1)


def _solid_at(pad: np.ndarray, c: np.ndarray) -> np.ndarray:
    """Whether each cell is solid, from the grid padded one open cell all round (so a
    neighbor just outside the box reads as open with no bounds check)."""
    return pad[c[:, 0] + 1, c[:, 1] + 1, c[:, 2] + 1]


# Per hit axis, the face's two own axes.
_TANGENTS = np.array([[1, 2], [0, 2], [0, 1]])


def occlusion(g: Grid, hits: Hits, frac: np.ndarray) -> np.ndarray:
    """Per pixel, 1 for an open corner down to 1 - 3*AO_STEP for a closed one, blended
    across the face from its four corners. The bot and the mobs are left unshaded, so
    they stand out from the blocks they stand among."""
    got = (hits.index >= 0) & (hits.index < g.blocks)
    out = np.ones(hits.index.shape, np.float32)
    if not got.any():
        return out
    cell = hits.cell[got]
    axis = hits.axis[got]
    rows = np.arange(len(axis))
    # The open cell the face looks into.
    front = cell.copy()
    front[rows, axis] -= hits.sign[got]
    t = _TANGENTS[axis]
    eye3 = np.eye(3, dtype=np.int64)
    e1, e2 = eye3[t[:, 0]], eye3[t[:, 1]]
    f = frac[got]
    f1, f2 = f[rows, t[:, 0]], f[rows, t[:, 1]]
    pad = np.pad(g.kind == 1, 1)
    total = np.zeros(len(axis), np.float32)
    s2s = {dv: _solid_at(pad, front + dv * e2) for dv in (-1, 1)}
    for du in (-1, 1):
        s1 = _solid_at(pad, front + du * e1)
        w1 = f1 if du > 0 else 1 - f1
        for dv in (-1, 1):
            s2 = s2s[dv]
            corner = _solid_at(pad, front + du * e1 + dv * e2)
            closed = np.where(s1 & s2, 3, s1.astype(int) + s2 + corner)
            w = w1 * (f2 if dv > 0 else 1 - f2)
            total += w * (1 - AO_STEP * closed)
    out[got] = total
    return out


def shadowed(g: Grid, starts: np.ndarray, toward: np.ndarray) -> np.ndarray:
    """Whether a solid block stands between each start and the light; out of the box is
    open sky. Every ray at once, as `cast` does."""
    n = len(starts)
    o = np.asarray(g.origin, np.float64)
    shape = np.asarray(g.kind.shape)
    local = starts - o
    cell = np.floor(local).astype(np.int64)
    step = np.where(toward >= 0, 1, -1).astype(np.int64)
    with np.errstate(divide="ignore"):
        inv = np.where(np.abs(toward) > 1e-12, 1.0 / np.abs(toward), np.inf)
    nxt = np.where(toward >= 0, cell + 1 - local, local - cell)
    # Never 0 * inf: an axis the ray doesn't move along is never stepped.
    t_max = np.where(np.isinf(inv), np.inf, nxt * inv)
    out = np.zeros(n, bool)
    alive = np.ones(n, bool)
    rows = np.arange(n)
    for _ in range(int(shape.sum()) + 2):
        a = np.argmin(t_max, axis=1)
        cell[rows, a] += step[a]
        t_max[rows, a] += inv[a]
        inside = np.all((cell >= 0) & (cell < shape), axis=1)
        alive &= inside
        if not alive.any():
            break
        c = np.clip(cell, 0, shape - 1)
        blocked = alive & (g.kind[c[:, 0], c[:, 1], c[:, 2]] == 1)
        out |= blocked
        alive &= ~blocked
    return out


def _face_textures(view: dict[str, Any], g: Grid, atlas: Atlas | None) -> np.ndarray:
    """Per color table entry, its (top, side, bottom) atlas indexes, -1 for flat color."""
    out = np.full((len(g.colors), 3), -1, np.int64)
    if atlas is None:
        return out
    for i, name in enumerate(view["p"]):
        got = atlas.lookup(name)
        if got is not None:
            out[i] = got
    return out


def _texels(
    atlas: Atlas,
    faces: np.ndarray,
    hit: np.ndarray,
    axis: np.ndarray,
    sign: np.ndarray,
    frac: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Each pixel's texel and whether it has one. Tops and bottoms are laid on x and z,
    sides on the face's own horizontal axis and y, upright and left to right as one faces
    them, so a furnace's front isn't drawn mirrored on half its sides."""
    face = np.where(axis == 1, np.where(sign < 0, 0, 2), 1)
    ti = faces[np.clip(hit, 0, None), face]
    has = (hit >= 0) & (ti >= 0)
    fx, fy, fz = frac[..., 0], frac[..., 1], frac[..., 2]
    u = np.where(axis == 0, np.where(sign < 0, 1 - fz, fz), np.where(sign > 0, 1 - fx, fx))
    v = np.where(axis == 1, fz, 1 - fy)
    ui = np.clip((u * SIZE).astype(np.int64), 0, SIZE - 1)
    vi = np.clip((v * SIZE).astype(np.int64), 0, SIZE - 1)
    tex = atlas.tex[np.clip(ti, 0, None), vi, ui] if len(atlas.tex) else np.zeros((*hit.shape, 3))
    return tex.astype(np.float32), has


def render(view: dict[str, Any], kind: str = "pov", atlas: Atlas | None = None) -> Image.Image:
    """A view as a picture from `camera`, textured where `atlas` has a block's faces."""
    if kind not in ("pov", "chase"):
        raise ValueError("camera is pov or chase")
    g = grid(view)
    faces = _face_textures(view, g, atlas)
    eye, forward, bot_dist = camera(g, view, kind)
    # A wall at its back and a roof at its head leave the chase camera inside the bot's
    # own cells: then it draws from there without the body in the way.
    if kind == "chase" and bot_dist > CHASE_MIN:
        place_bot(g, view)
    size = POV_SIZE if kind == "pov" else CHASE_SIZE
    dirs = _rays(forward, size)
    cut = math.floor(view["bot"]["y"]) if kind == "chase" else None
    hits = cast(g, eye, dirs, bot_dist, cut)
    hit, axis, sign, dist = hits.index, hits.axis, hits.sign, hits.dist
    tick = int(view.get("t") or 0)
    light = _brightness(tick)
    sky = SKY_NIGHT + (SKY_DAY - SKY_NIGHT) * (light - NIGHT_FLOOR) / (1 - NIGHT_FLOOR)
    below = dirs[..., 1] < 0
    out = np.where(below[..., None], GROUND * light, sky).astype(np.float32)
    got = hit >= 0
    side = np.choose(axis, [SIDE_LIGHT[0], SIDE_LIGHT[1], SIDE_LIGHT[2]])
    side = np.where((axis == 1) & (sign > 0), BOTTOM_LIGHT, side)
    point = eye[None, None, :] + dirs * np.where(got, dist, 0)[..., None]
    frac = point - np.floor(point)
    side = side * SKY_SHARE * occlusion(g, hits, frac) + _direct(g, hits, point, tick)
    near = (frac < EDGE) | (frac > 1 - EDGE)
    # An edge on either of the face's own two axes (the hit axis is always at 0 or 1).
    ax = np.arange(3)[None, None, :] != axis[..., None]
    edge = np.any(near & ax, axis=-1)
    color = g.colors[np.clip(hit, 0, None)]
    if atlas is not None:
        tex, has = _texels(atlas, faces, hit, axis, sign, frac)
        color = np.where(has[..., None], tex, color)
        # A texture shows its own block's size; the darker edge is for flat colors.
        edge &= ~has
    side = np.where(edge, side * EDGE_LIGHT, side)
    base = color * (side * light)[..., None]
    fog = 1 - np.exp(-FOG * np.where(got, dist, 0))
    shaded = base * (1 - fog[..., None]) + sky * fog[..., None]
    out = np.where(got[..., None], shaded, out)
    out = out * (1 - hits.tint_w[..., None]) + hits.tint * hits.tint_w[..., None]
    return Image.fromarray(np.clip(out, 0, 255).astype(np.uint8), "RGB")


def _direct(g: Grid, hits: Hits, point: np.ndarray, tick: int) -> np.ndarray:
    """The sun's (or moon's) light on each face turned to it that nothing shades."""
    toward, share = sun(tick)
    got = hits.index >= 0
    normal = np.zeros((*hits.index.shape, 3))
    rows, cols = np.nonzero(got)
    normal[rows, cols, hits.axis[got]] = -hits.sign[got]
    facing = np.clip(normal @ toward, 0, None)
    lit = got & (facing > 0)
    out = np.zeros(hits.index.shape)
    if lit.any():
        # Off the face a little, so the ray starts in the open cell it looks into.
        starts = point[lit] + normal[lit] * 1e-3
        out[lit] = share * facing[lit] * ~shadowed(g, starts, toward)
    return out


def render_bytes(
    view: dict[str, Any], kind: str = "pov", fmt: str = "PNG", atlas: Atlas | None = None
) -> bytes:
    img = render(view, kind, atlas)
    buf = io.BytesIO()
    img.save(buf, fmt, **({"quality": 85} if fmt == "JPEG" else {}))
    return buf.getvalue()
