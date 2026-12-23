"""Cheap checks of a finished render that need no model: what `video_status` flags before jerv
watches it (docs/plans/HTML_VIDEO_PLAN.md §V2 `video_status`). Each is a fact the server already
has or one short ffmpeg pass over the low-res stream's first and last seconds, so a render that
came out silent, too loud, short or black at an end is named before anyone looks at it."""

from __future__ import annotations

import re
from collections import OrderedDict
from pathlib import Path
from typing import Any

import structlog

from jbrain.media import AV_FORMATS, INPUT_PROTOCOLS, run_media_proc

log = structlog.get_logger()

# The span read at each end, and how long black must last there to count: a fade from or to
# black takes well under a second, a page whose first shot never showed takes the whole span.
END_WINDOW_S = 2.0
MIN_BLACK_S = 1.0
# A rendered length this far off the page's declared length is a page that ended early.
LENGTH_SLACK_S = 0.5
# Quieter than this overall is a video with no sound worth the name.
SILENT_LUFS = -50.0
_TIMEOUT_S = 30.0
_BLACK = re.compile(r"black_start:\s*([\d.]+)\s+black_end:\s*([\d.]+)")
_cache: OrderedDict[str, tuple[float, float]] = OrderedDict()
_CACHE_SIZE = 64


def _black_cmd(path: Path, *, at_end: bool) -> list[str]:
    seek = ["-sseof", f"-{END_WINDOW_S:g}"] if at_end else []
    return [
        "ffmpeg", "-nostdin", "-hide_banner", "-nostats", *INPUT_PROTOCOLS, *AV_FORMATS,
        *seek, "-t", f"{END_WINDOW_S:g}", "-i", str(path), "-an",
        "-vf", f"scale=160:-2,blackdetect=d={MIN_BLACK_S / 2:g}:pix_th=0.10",
        "-f", "null", "-",
    ]  # fmt: skip


def black_spans(text: str) -> list[tuple[float, float]]:
    return [(float(a), float(b)) for a, b in _BLACK.findall(text)]


def black_at_ends(
    spans_start: list[tuple[float, float]],
    spans_end: list[tuple[float, float]],
    *,
    window_end: float,
) -> tuple[float, float]:
    """Seconds of black that open the first window and close the last one."""
    opening = next((b - a for a, b in spans_start if a <= 0.05), 0.0)
    closing = next((b - a for a, b in spans_end if b >= window_end - 0.2), 0.0)
    return round(opening, 2), round(closing, 2)


async def black_ends(sha: str, path: Path, duration: float) -> tuple[float, float] | None:
    """Seconds of black at the start and at the end of a stored video, remembered by its sha
    (a render never changes); None when ffmpeg cannot read it, which costs only this flag."""
    if sha in _cache:
        _cache.move_to_end(sha)
        return _cache[sha]
    found: list[list[tuple[float, float]]] = []
    for at_end in (False, True):
        try:
            code, _, err = await run_media_proc(
                _black_cmd(path, at_end=at_end), timeout_s=_TIMEOUT_S
            )
        except (OSError, TimeoutError) as exc:
            log.info("video.qc_black_failed", error=type(exc).__name__)
            return None
        if code != 0:
            log.info("video.qc_black_failed", error=err.decode("utf-8", "replace")[-200:])
            return None
        found.append(black_spans(err.decode("utf-8", "replace")))
    result = black_at_ends(found[0], found[1], window_end=min(END_WINDOW_S, duration))
    _cache[sha] = result
    while len(_cache) > _CACHE_SIZE:
        _cache.popitem(last=False)
    return result


def red_flags(
    audio: dict[str, Any] | None,
    *,
    duration: float | None,
    declared: float | None,
    black: tuple[float, float] | None,
) -> list[str]:
    """Short sentences, one per problem found without watching: sound, length, black ends."""
    flags: list[str] = []
    lufs = audio.get("lufs") if audio else None
    if audio is None or (isinstance(lufs, int | float) and lufs < SILENT_LUFS):
        flags.append("it is silent (no sound was measured); fine only if it is meant to be")
    elif audio.get("ok") is False:
        flags.extend(str(note) for note in audio.get("notes") or [])
    if duration is not None and declared is not None and abs(duration - declared) > LENGTH_SLACK_S:
        flags.append(f"it runs {duration:g} s, but its page declares {declared:g} s")
    if black is not None:
        opening, closing = black
        if opening >= MIN_BLACK_S:
            flags.append(f"the first {opening:g} s are black")
        if closing >= MIN_BLACK_S:
            flags.append(f"the last {closing:g} s are black")
    return flags
