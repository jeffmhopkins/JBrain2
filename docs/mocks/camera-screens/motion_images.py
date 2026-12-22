"""Draws the motion mocks' stills over gen_images.py's porch and living-room panoramas: a
person at the gate, a box on the path, a car in the street, a cat on the lawn, a person at
night, the dog on the couch. Prints each object's box as percents of the still, which
gen_motion.py uses for the overlays."""

import gen_images as G
from PIL import ImageDraw

CROP_W, CROP_H = 1600, 900
SCALE = G.FW / CROP_W


def person(d, x, feet, h, shirt=(150, 96, 60), legs=(40, 44, 60)):
    w = h * 0.3
    d.ellipse([x + w * 0.3, feet - h, x + w * 0.7, feet - h * 0.84], fill=(206, 170, 140))
    d.rounded_rectangle([x + w * 0.1, feet - h * 0.84, x + w * 0.9, feet - h * 0.45], 10, fill=shirt)
    d.rectangle([x + w * 0.18, feet - h * 0.45, x + w * 0.46, feet], fill=legs)
    d.rectangle([x + w * 0.54, feet - h * 0.45, x + w * 0.82, feet], fill=legs)
    return (x, feet - h, x + w, feet)


def package(d, x, y):
    d.rectangle([x, y, x + 100, y + 70], fill=(176, 132, 84))
    d.rectangle([x, y, x + 100, y + 14], fill=(150, 110, 70))
    d.rectangle([x + 44, y, x + 56, y + 70], fill=(206, 190, 150))
    return (x, y, x + 100, y + 70)


def car(d, x, y, col=(60, 84, 120)):
    d.rounded_rectangle([x, y, x + 380, y + 90], 26, fill=col)
    d.rounded_rectangle([x + 70, y - 50, x + 300, y + 10], 22, fill=tuple(c - 20 for c in col))
    d.rectangle([x + 90, y - 40, x + 280, y], fill=(150, 170, 186))
    for wx in (x + 40, x + 280):
        d.ellipse([wx, y + 60, wx + 70, y + 130], fill=(22, 22, 24))
    return (x, y - 50, x + 380, y + 130)


def cat(d, x, y):
    d.ellipse([x, y, x + 90, y + 40], fill=(70, 66, 62))
    d.ellipse([x + 70, y - 20, x + 110, y + 18], fill=(70, 66, 62))
    d.polygon([(x + 74, y - 14), (x + 80, y - 34), (x + 88, y - 16)], fill=(70, 66, 62))
    d.polygon([(x + 94, y - 16), (x + 102, y - 34), (x + 106, y - 12)], fill=(70, 66, 62))
    d.line([(x, y + 18), (x - 40, y - 10)], fill=(70, 66, 62), width=9)
    return (x - 40, y - 34, x + 110, y + 40)


def shot(pano, pan, tilt, draw, name, label, stamp, night=False):
    im = pano.copy()
    box = draw(ImageDraw.Draw(im))
    x0 = int((G.PW - CROP_W) * pan / 100)
    y0 = int((G.PH - CROP_H) * (100 - tilt) / 100)
    G.finish(im.crop((x0, y0, x0 + CROP_W, y0 + CROP_H)), label, stamp, night).save(
        G.OUT / f"{name}.jpg", quality=82
    )
    bx = [(box[0] - x0) * SCALE / G.FW * 100, (box[1] - y0) * SCALE / G.FH * 100,
          (box[2] - x0) * SCALE / G.FW * 100, (box[3] - y0) * SCALE / G.FH * 100]
    print(name, "left %.1f top %.1f w %.1f h %.1f" % (bx[0], bx[1], bx[2] - bx[0], bx[3] - bx[1]))


shot(G.P, 48, 40, lambda d: person(d, 1560, 700, 290), "porch-person", "PORCH", "2026-12-22 14:41:09")
shot(G.P, 48, 40, lambda d: package(d, 1580, 760), "porch-package", "PORCH", "2026-12-22 14:42:30")
shot(G.P, 48, 40, lambda d: car(d, 1050, 500), "porch-car", "PORCH", "2026-12-22 13:20:47")
shot(G.P, 48, 40, lambda d: cat(d, 1080, 720), "porch-cat", "PORCH", "2026-12-22 11:05:13")
shot(G.P, 48, 40, lambda d: person(d, 1640, 820, 330, (60, 60, 64), (30, 30, 34)), "porch-night-person",
     "PORCH", "2026-12-21 23:12:40", night=True)


def dog_on_couch(d):
    d.ellipse([1150, 800, 2250, 980], fill=(150, 120, 90))
    d.ellipse([1500, 520, 1800, 610], fill=(196, 160, 110))
    d.ellipse([1740, 490, 1850, 570], fill=(186, 150, 102))
    d.polygon([(1800, 494), (1840, 470), (1832, 512)], fill=(150, 118, 80))
    return (1500, 470, 1850, 610)


shot(G.L, 40, 30, dog_on_couch, "living-dog-couch", "LIVING ROOM", "2026-12-22 12:58:04")
