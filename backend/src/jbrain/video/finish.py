"""A page's finish: the grade, vignette and grain its root declares as `data-finish`.

The renderer applies them with FFmpeg as it encodes the frames instead of the page drawing
them in Chrome on every frame (HTML_VIDEO_PLAN.md "Finish at the encode"). The sidecar builds
the filters (deploy/videorender/server.py `parse_finish`, `finish_filters`); this is the api's
half: the same rules, so check_video and make_video refuse a finish the sidecar would, with a
sentence the model can act on, before anything is packed.
tests/unit/test_videorender_finish.py holds the two halves to one list of keys, presets and
ranges.
"""

from __future__ import annotations

import contextlib
import json
import math

from jbrain.video import page_root

KEYS = ("grade", "grain", "vignette")
# name -> (low, high). Out of range is clamped by the sidecar, not refused: a grain of 1.4 is
# a strong grain, not a mistake worth a round trip.
GRADE_RANGES: dict[str, tuple[float, float]] = {
    "contrast": (0.0, 3.0),
    "saturation": (0.0, 3.0),
    "brightness": (-1.0, 1.0),
    "warmth": (-1.0, 1.0),
    "tint": (-1.0, 1.0),
    "lift": (-0.5, 0.5),
    "gamma": (0.2, 5.0),
    "gain": (0.2, 3.0),
}
GRADE_CHANNELS = frozenset({"lift", "gamma", "gain"})
# How far from neutral toward the grade's params it goes; out of range is clamped too.
GRADE_STRENGTH_RANGE = (0.0, 1.0)
PRESETS = ("neutral", "warm", "cool", "teal-orange", "mono", "faded", "punchy")
# JBFX.grade's look names, so a page moving its grade here keeps its word.
ALIASES = {"noir": "mono", "vintage": "faded", "vivid": "punchy"}


class FinishError(ValueError):
    """A finish the renderer would refuse; the message says what to write instead."""


def _number(value: object, name: str) -> None:
    if isinstance(value, int | float) and not isinstance(value, bool):
        with contextlib.suppress(OverflowError):  # a 400-digit JSON integer
            if math.isfinite(value):
                return
    raise FinishError(f"finish {name} must be a number")


def _grade(value: object) -> None:
    if isinstance(value, str):
        value = {"preset": value}
    if not isinstance(value, dict):
        raise FinishError("finish grade must be a preset name or an object of grade params")
    preset = value.get("preset")
    if preset is not None and (not isinstance(preset, str) or ALIASES.get(preset, preset)
                               not in PRESETS):  # fmt: skip
        raise FinishError(
            f"finish grade preset {preset!r} is unknown; the presets are {', '.join(PRESETS)}"
        )
    own = ("preset", "strength")
    unknown = sorted(str(k) for k in value if k not in own and k not in GRADE_RANGES)
    if unknown:
        raise FinishError(
            f"finish grade does not take {', '.join(unknown)}; it takes preset, strength, "
            + ", ".join(GRADE_RANGES)
        )
    for name, v in value.items():
        if name == "preset":
            continue
        if name in GRADE_CHANNELS and isinstance(v, list):
            if len(v) != 3:
                raise FinishError(f"finish grade {name} takes one number or three, [r, g, b]")
            for one in v:
                _number(one, f"grade {name}")
        else:
            _number(v, f"grade {name}")


def check(value: object) -> None:
    """Raise FinishError unless `value` is a finish the renderer applies."""
    if not isinstance(value, dict):
        raise FinishError('data-finish must be a JSON object, e.g. {"grade": "warm"}')
    unknown = sorted(str(k) for k in value if k not in KEYS)
    if unknown:
        raise FinishError(
            f"data-finish does not take {', '.join(unknown)}; it takes {', '.join(KEYS)}"
        )
    if value.get("grade") is not None:
        _grade(value["grade"])
    for name in ("grain", "vignette"):
        if name in value:
            _number(value[name], name)


def check_page(page: str) -> None:
    """Raise FinishError when the page's root declares a finish the renderer would refuse."""
    root = page_root.find_root(page)
    text = root.attrs.get("data-finish") if root is not None else None
    if text is None:
        return
    try:
        value = json.loads(text)
    except (ValueError, RecursionError) as exc:
        # Nesting deep enough to exhaust the parser is no finish either.
        raise FinishError(f"data-finish is not JSON: {exc}") from None
    check(value)


def attribute(value: dict[str, object]) -> str:
    """The root attribute for `value` (checked), single-quoted around its JSON."""
    check(value)
    text = json.dumps(value, separators=(",", ":")).replace("&", "&amp;").replace("'", "&#39;")
    return f" data-finish='{text}'"
