"""How the pictures of one set differ, so ten from one idea read as a series (DESIGN.md
"Theming", owner 2026-12-29: "10 images that are all in a series, but all are different, so
that they are distinguishable").

The owner picks one thing that changes from picture to picture: its main color, the time of
day, the season or the look. Each picture gets its own value of it, spread across the list so
a set of four is as far apart as a set of ten. "None" keeps the older lighting takes. Colors
come from a fixed wheel or from the theme's own five accent colors.

A nightly set turns the list a little each night (`turn`), so tonight's colors aren't last
night's and a set still never repeats inside itself.
"""

from __future__ import annotations

import colorsys
from dataclasses import dataclass
from typing import Final, Literal

Vary = Literal["color", "time", "season", "look", "none"]
Palette = Literal["wheel", "theme"]
VARIES: Final[tuple[Vary, ...]] = ("color", "time", "season", "look", "none")

# The theme colors that are accents. The rest are grounds and words, which name one gray.
_ACCENT_KEYS: Final = ("steel", "green", "amber", "rose", "violet")


@dataclass(frozen=True)
class Take:
    """One picture's difference: what the phone shows under it, the hue of its preview
    swatch (None for no color), and the words added to the prompt."""

    label: str
    hue: int | None
    phrase: str


# Ordered so neighbors are far apart on the wheel: a set of four, taken evenly, is too.
_WHEEL: Final = (
    ("deep teal", 190),
    ("violet", 265),
    ("ember orange", 22),
    ("moss green", 105),
    ("midnight blue", 225),
    ("rose", 340),
    ("amber", 42),
    ("slate blue", 210),
    ("crimson", 355),
    ("jade", 160),
)
_TIME: Final = (
    ("dawn", 30, "at dawn"),
    ("morning", 45, "in clear morning light"),
    ("noon", 200, "at bright noon"),
    ("golden hour", 35, "at golden hour"),
    ("dusk", 15, "at dusk"),
    ("blue hour", 225, "at blue hour"),
    ("night", 235, "at night"),
    ("moonlit", 215, "under moonlight"),
    ("first light", 20, "at first light"),
    ("deep night", 245, "in deep night"),
)
_SEASON: Final = (
    ("early spring", 120, "in early spring"),
    ("summer", 90, "in high summer"),
    ("autumn", 30, "in autumn"),
    ("winter", 205, "in winter"),
    ("spring rain", 150, "in spring rain"),
    ("late summer", 60, "in late summer"),
    ("late autumn", 20, "in late autumn"),
    ("snowfall", 200, "in falling snow"),
    ("thaw", 170, "at the thaw"),
    ("midsummer", 80, "at midsummer"),
)
_LOOK: Final = (
    ("paper cut", "as layered paper cut"),
    ("watercolor", "in watercolor"),
    ("glass", "as colored glass"),
    ("low poly", "in low poly"),
    ("ink wash", "in ink wash"),
    ("soft 3D", "in soft 3D render"),
    ("pastel", "in pastel chalk"),
    ("woodcut", "as a woodcut print"),
    ("neon line", "in glowing neon line"),
    ("felt", "in felt and fabric"),
)
# "None": one idea, ten lighting takes, the set's look before series (owner, 2026-12-25).
LIGHT_TAKES: Final = (
    "in soft early-morning light",
    "at dusk with a warm glow",
    "under a clear night sky",
    "wrapped in gentle mist",
    "seen from high above",
    "close up and intimate",
    "wide, open and calm",
    "in muted, quiet colors",
    "in deep, rich colors",
    "with light falling in soft rays",
)


def color_name(hex_color: str) -> tuple[str, int]:
    """A plain name a picture model knows for a theme color, and its hue."""
    r, g, b = (int(hex_color[i : i + 2], 16) / 255 for i in (1, 3, 5))
    h, lum, s = colorsys.rgb_to_hls(r, g, b)
    hue = round(h * 360) % 360
    if s < 0.15:
        base = "silver gray" if lum > 0.6 else "slate gray"
    else:
        names = (
            (15, "red"),
            (40, "orange"),
            (55, "gold"),
            (70, "yellow"),
            (90, "lime green"),
            (150, "green"),
            (185, "teal"),
            (200, "cyan"),
            (225, "sky blue"),
            (250, "blue"),
            (262, "indigo"),
            (290, "violet"),
            (320, "purple"),
            (353, "pink"),
            (361, "red"),
        )
        base = next(n for top, n in names if hue < top)
    if lum > 0.72:
        base = f"pale {base}"
    elif lum < 0.3:
        base = f"deep {base}"
    return base, hue


def _theme_colors(colors: dict[str, str]) -> list[tuple[str, int]]:
    out: list[tuple[str, int]] = []
    for key in _ACCENT_KEYS:
        if key in colors:
            name, hue = color_name(colors[key])
            if all(name != n for n, _ in out):
                out.append((name, hue))
    # Ten from five: each again, darker, so a set of ten never repeats a picture. A theme whose
    # accents share a name is topped up from the wheel.
    deeper = [(f"deep {n}" if not n.startswith("deep ") else f"dark {n[5:]}", h) for n, h in out]
    out += deeper + list(_WHEEL)
    # Kept once by name: a "teal" and a "deep teal" accent would otherwise both bring a
    # "deep teal".
    named = {n: (n, h) for n, h in reversed(out)}
    return [named[n] for n in dict.fromkeys(n for n, _ in out)][: len(_WHEEL)]


def series(
    vary: Vary,
    count: int,
    *,
    turn: int = 0,
    palette: Palette = "wheel",
    colors: dict[str, str] | None = None,
) -> list[Take]:
    """Each picture's take, in order. Evenly spread over the list, so four are as far apart
    as ten, and turned by `turn` places."""
    takes: list[Take]
    if vary == "color":
        pairs = _theme_colors(colors or {}) if palette == "theme" else list(_WHEEL)
        takes = [Take(n, h, f"in {n} tones") for n, h in pairs]
    elif vary == "time":
        takes = [Take(n, h, p) for n, h, p in _TIME]
    elif vary == "season":
        takes = [Take(n, h, p) for n, h, p in _SEASON]
    elif vary == "look":
        takes = [Take(n, None, p) for n, p in _LOOK]
    else:
        takes = [Take("", None, p) for p in LIGHT_TAKES]
    size = len(takes)
    count = max(1, count)
    return [takes[(turn + i * size // count) % size] for i in range(count)]


def night_turn(day_ordinal: int) -> int:
    """How far tonight's set turns the list: three places a night, so neighbors' colors
    differ and the cycle comes back around only every ten nights."""
    return (day_ordinal * 3) % 10


# Every fixed take, longest first so one that ends another is tried first ("idea_of").
ALL_TAKES: Final = tuple(
    sorted(
        {p for _n, _h, p in _TIME}
        | {p for _n, _h, p in _SEASON}
        | {p for _n, p in _LOOK}
        | set(LIGHT_TAKES),
        key=len,
        reverse=True,
    )
)
