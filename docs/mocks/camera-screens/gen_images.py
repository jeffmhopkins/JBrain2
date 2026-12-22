"""Draws the mock's placeholder camera stills: one wide panorama per camera (its whole pan
travel), cropped at several pan positions so the history reads as one camera turning.
No real photos; everything is drawn here."""

import pathlib
import random

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

OUT = pathlib.Path(__file__).parent / "img"
OUT.mkdir(exist_ok=True)
PW, PH = 3200, 1000  # panorama: the whole pan travel
FW, FH = 1280, 720  # a still, 16:9 like the Pan v3's
random.seed(7)


def vgrad(d, box, top, bot):
    x0, y0, x1, y1 = box
    for y in range(y0, y1):
        t = (y - y0) / max(1, y1 - y0 - 1)
        c = tuple(int(top[i] + (bot[i] - top[i]) * t) for i in range(3))
        d.line([(x0, y), (x1, y)], fill=c)


def porch():
    im = Image.new("RGB", (PW, PH))
    d = ImageDraw.Draw(im)
    vgrad(d, (0, 0, PW, 430), (120, 150, 178), (196, 204, 206))
    # far tree line
    x = 0
    while x < PW:
        w = random.randint(80, 220)
        h = random.randint(70, 170)
        d.ellipse([x, 430 - h, x + w, 430 + 40], fill=(58, 74, 60))
        x += int(w * 0.6)
    # houses across the street
    for hx in (300, 1250, 2300):
        d.rectangle([hx, 320, hx + 380, 470], fill=(150, 140, 128))
        d.polygon([(hx - 20, 320), (hx + 190, 230), (hx + 400, 320)], fill=(84, 72, 66))
        for wx in (hx + 50, hx + 260):
            d.rectangle([wx, 360, wx + 70, 420], fill=(70, 86, 100))
    d.rectangle([0, 470, PW, 560], fill=(72, 74, 78))  # street
    for sx in range(0, PW, 160):
        d.rectangle([sx, 512, sx + 80, 518], fill=(170, 160, 120))
    d.rectangle([0, 560, PW, 600], fill=(160, 158, 150))  # sidewalk
    vgrad(d, (0, 600, PW, PH), (92, 120, 74), (64, 92, 52))  # lawn
    # path to the gate
    d.polygon([(1500, 600), (1700, 600), (1980, PH), (1240, PH)], fill=(150, 140, 124))
    # fence and gate
    for fx in range(0, PW, 46):
        if 1480 < fx < 1720:
            continue
        d.rectangle([fx, 560, fx + 26, 640], fill=(214, 210, 200))
    d.rectangle([0, 585, 1480, 595], fill=(200, 196, 186))
    d.rectangle([1720, 585, PW, 595], fill=(200, 196, 186))
    d.rectangle([1480, 552, 1500, 650], fill=(190, 186, 176))
    d.rectangle([1700, 552, 1720, 650], fill=(190, 186, 176))
    # parked car in the driveway (right)
    d.rounded_rectangle([2480, 470, 2900, 600], 30, fill=(122, 30, 36))
    d.rounded_rectangle([2560, 410, 2820, 490], 26, fill=(100, 24, 30))
    d.rectangle([2580, 422, 2800, 480], fill=(60, 74, 88))
    for wx in (2540, 2780):
        d.ellipse([wx, 560, wx + 90, 650], fill=(22, 22, 24))
    # mailbox (left)
    d.rectangle([780, 520, 792, 640], fill=(60, 50, 44))
    d.rounded_rectangle([740, 490, 840, 530], 14, fill=(40, 44, 50))
    # porch rail and post in front
    d.rectangle([0, 880, PW, 905], fill=(222, 218, 208))
    for rx in range(0, PW, 70):
        d.rectangle([rx, 905, rx + 22, PH], fill=(214, 210, 200))
    d.rectangle([600, 0, 660, PH], fill=(226, 222, 212))
    d.rectangle([2950, 0, 3010, PH], fill=(226, 222, 212))
    return im


def living():
    im = Image.new("RGB", (PW, PH))
    d = ImageDraw.Draw(im)
    vgrad(d, (0, 0, PW, 640), (150, 136, 118), (124, 112, 98))  # wall
    vgrad(d, (0, 640, PW, PH), (112, 82, 58), (84, 60, 42))  # floor
    for fx in range(-400, PW + 400, 120):
        d.line([(fx, 640), (fx + (fx - PW / 2) * 0.5, PH)], fill=(96, 70, 50), width=3)
    # window with daylight
    d.rectangle([420, 140, 980, 520], fill=(206, 214, 216))
    d.rectangle([420, 140, 980, 520], outline=(230, 226, 216), width=18)
    d.line([(700, 140), (700, 520)], fill=(230, 226, 216), width=14)
    d.rectangle([360, 110, 430, 600], fill=(150, 120, 96))  # curtain
    d.rectangle([970, 110, 1040, 600], fill=(150, 120, 96))
    # couch
    d.rounded_rectangle([1250, 430, 2100, 720], 40, fill=(70, 88, 104))
    d.rounded_rectangle([1250, 560, 2100, 760], 40, fill=(80, 100, 118))
    d.rounded_rectangle([1210, 500, 1330, 770], 36, fill=(66, 84, 100))
    d.rounded_rectangle([2020, 500, 2140, 770], 36, fill=(66, 84, 100))
    # rug and a sleeping dog on it
    d.ellipse([1150, 800, 2250, 980], fill=(150, 120, 90))
    d.ellipse([1520, 820, 1820, 920], fill=(196, 160, 110))
    d.ellipse([1760, 808, 1880, 890], fill=(186, 150, 102))
    d.polygon([(1830, 812), (1870, 790), (1862, 830)], fill=(150, 118, 80))
    # lamp
    d.rectangle([2300, 330, 2312, 720], fill=(40, 38, 36))
    d.polygon([(2230, 250), (2380, 250), (2350, 340), (2260, 340)], fill=(226, 206, 160))
    d.ellipse([2250, 700, 2360, 740], fill=(40, 38, 36))
    # TV on a stand
    d.rectangle([2560, 480, 3060, 520], fill=(66, 50, 38))
    d.rectangle([2600, 520, 3020, 720], fill=(78, 58, 42))
    d.rectangle([2580, 200, 3040, 470], fill=(20, 22, 26))
    d.rectangle([2595, 215, 3025, 455], fill=(36, 44, 58))
    # picture frame
    d.rectangle([1500, 180, 1840, 380], fill=(60, 52, 44))
    d.rectangle([1520, 200, 1820, 360], fill=(120, 140, 130))
    return im


def finish(crop, label, stamp, night=False):
    arr = np.asarray(crop.resize((FW, FH), Image.LANCZOS)).astype(np.float32)
    if night:
        g = arr.mean(axis=2, keepdims=True) * 0.55
        arr = np.repeat(g, 3, axis=2) * np.array([0.92, 1.0, 0.96])
    yy, xx = np.mgrid[0:FH, 0:FW]
    r = np.sqrt(((xx - FW / 2) / (FW / 2)) ** 2 + ((yy - FH / 2) / (FH / 2)) ** 2)
    arr *= (1 - 0.28 * np.clip(r - 0.35, 0, 1))[..., None]
    arr += np.random.default_rng(len(stamp)).normal(0, 5, arr.shape)
    im = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(0.7))
    d = ImageDraw.Draw(im)
    try:
        f = ImageFont.truetype("DejaVuSansMono.ttf", 26)
    except OSError:
        f = ImageFont.load_default()
    d.text((22, 18), f"{label}  {stamp}", fill=(240, 240, 240), font=f, stroke_width=2, stroke_fill=(0, 0, 0))
    return im


def still(pano, pan_pct, tilt_pct=50):
    cw, ch = 1600, 900
    x = int((PW - cw) * pan_pct / 100)
    y = int((PH - ch) * (100 - tilt_pct) / 100)
    return pano.crop((x, y, x + cw, y + ch))


P, L = porch(), living()
P.resize((1600, 500)).save(OUT / "porch-range.jpg", quality=84)
L.resize((1600, 500)).save(OUT / "living-range.jpg", quality=84)
shots = [
    ("porch-now", P, 48, 40, "PORCH", "2026-12-22 14:32:08", False),
    ("porch-gate", P, 46, 20, "PORCH", "2026-12-22 14:02:51", False),
    ("porch-drive", P, 92, 45, "PORCH", "2026-12-22 13:47:10", False),
    ("porch-left", P, 10, 50, "PORCH", "2026-12-22 09:15:33", False),
    ("porch-night", P, 50, 45, "PORCH", "2026-12-21 22:41:02", True),
    ("living-now", L, 40, 30, "LIVING ROOM", "2026-12-22 14:30:44", False),
    ("living-couch", L, 38, 15, "LIVING ROOM", "2026-12-22 12:10:19", False),
    ("living-tv", L, 95, 50, "LIVING ROOM", "2026-12-22 08:55:02", False),
]
for name, pano, pan, tilt, label, stamp, night in shots:
    finish(still(pano, pan, tilt), label, stamp, night).save(OUT / f"{name}.jpg", quality=82)
print("ok")
