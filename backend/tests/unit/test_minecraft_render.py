"""The bot's camera (MINECRAFT_BOT_PLAN §B3): the ray caster draws a look's view."""

from __future__ import annotations

import io
from typing import Any

import numpy as np
import pytest
from PIL import Image

from jbrain.minecraft import render

B36 = "0123456789abcdefghijklmnopqrstuvwxyz"
NAMES = ["air", "stone", "grass_block", "oak_log", "water", "glass"]
COLORS: list[list[int] | None] = [None, [125, 125, 125], [95, 159, 53], [109, 85, 50], None, None]


def _b36(n: int) -> str:
    out = ""
    while n:
        out = B36[n % 36] + out
        n //= 36
    return out


def _encode(ids: list[int]) -> str:
    runs, i = "", 0
    while i < len(ids):
        j = i
        while j < len(ids) and ids[j] == ids[i]:
            j += 1
        runs += render.PAL[ids[i]] + (_b36(j - i) if j - i > 1 else "")
        i = j
    return runs


def _view(block: Any, *, t: int = 6000, d: list[float] | None = None, y: float = 64) -> dict:
    """A 21 x 13 x 21 box around (0, 64, 0), `block(x, y, z)` giving each palette index."""
    o, s = [-10, 58, -10], [21, 13, 21]
    ids = [
        block(o[0] + x, o[1] + yy, o[2] + z)
        for yy in range(s[1])
        for z in range(s[2])
        for x in range(s[0])
    ]
    return {
        "o": o,
        "s": s,
        "p": NAMES,
        "r": _encode(ids),
        "c": COLORS,
        "clear": [False, False, False, False, False, True],
        "bot": {"x": 0.5, "y": y, "z": 0.5, "d": d or [0.0, 0.0, -1.0]},
        "ents": [],
        "t": t,
    }


def _flat(x: int, y: int, z: int) -> int:
    if y < 63:
        return 1
    if y == 63:
        return 2
    return 3 if (x, z) == (0, -5) and y < 67 else 0


def _png(view: dict, camera: str) -> np.ndarray:
    raw = render.render_bytes(view, camera)
    return np.asarray(Image.open(io.BytesIO(raw)).convert("RGB")).astype(int)


def _near(px: np.ndarray, rgb: tuple[int, int, int], tol: int = 60) -> bool:
    return bool(np.abs(px - np.array(rgb)).sum() < tol)


def test_the_pov_sees_sky_above_the_ground_and_the_log_ahead() -> None:
    img = _png(_view(_flat), "pov")
    assert img.shape == (render.POV_SIZE[1], render.POV_SIZE[0], 3)
    top, bottom, mid = img[2, 2], img[-3, 2], img[img.shape[0] // 2 - 5, img.shape[1] // 2]
    assert top[2] > top[0] and top[2] > 150  # daytime sky
    assert bottom[1] > bottom[0] and bottom[1] > bottom[2]  # grass
    assert _near(mid, (109, 85, 50), 90)  # the log straight ahead


def test_the_chase_camera_shows_the_bot_and_pulls_in_underground() -> None:
    def bot_color_share(img: np.ndarray) -> float:
        # The bot's blue, however its faces are lit.
        r, g, b = img[..., 0], img[..., 1], img[..., 2]
        return float(np.mean((b > r + 60) & (b > g + 30) & (r < 90)))

    assert bot_color_share(_png(_view(_flat), "chase")) > 0.005

    # Deep in stone with a 1 x 2 tunnel: the camera can't go behind and up, so it comes
    # in close, and the stone over the bot's head is cut away.
    def tunnel(x: int, y: int, z: int) -> int:
        return 0 if x == 0 and z <= 2 and y in (64, 65) else 1

    img = _png(_view(tunnel), "chase")
    assert bot_color_share(img) > 0.01


def test_night_dims_but_never_goes_dark() -> None:
    day = _png(_view(_flat, t=6000), "pov").mean()
    night = _png(_view(_flat, t=18000), "pov").mean()
    assert night < day
    assert night > day * 0.4


def test_water_tints_and_glass_is_seen_through() -> None:
    clear = _png(_view(lambda x, y, z: 5 if y == 63 else _flat(x, y, z)), "pov")
    wet = _png(_view(lambda x, y, z: 4 if y == 63 else _flat(x, y, z)), "pov")
    # Through glass, the stone under it; through water, the same stone tinted blue.
    assert _near(clear[-3, 2], (100, 100, 100), 150)
    assert wet[-3, 2][2] > clear[-3, 2][2]


def test_entities_draw_in_their_cells() -> None:
    view = _view(_flat)
    view["ents"] = [{"k": "zombie", "x": 0.5, "y": 64, "z": -3.5}]
    img = _png(view, "pov")
    zombie = render.ENTITY_COLORS["zombie"]
    assert np.mean(np.abs(img - np.array(zombie)).sum(-1) < 70) > 0.005


@pytest.mark.parametrize(
    "runs",
    [render.PAL[1] + "z", render.PAL[1] + "zzzz", "0" + render.PAL[1], render.PAL[50]],
)
def test_runs_that_dont_fill_the_box_are_refused(runs: str) -> None:
    with pytest.raises(ValueError):
        render.decode_runs(runs, render.PAL[:6], 100)


def test_an_unknown_camera_is_refused() -> None:
    with pytest.raises(ValueError):
        render.render(_view(_flat), "drone")
