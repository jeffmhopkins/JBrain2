"""The video's sound mix, set at build time from measured loudness (AUDIO_MIXING_PLAN.md).

HyperFrames already runs a full mixer at render (volume lanes, buses, a master fx chain with
a compressor and a true-peak limiter), so nothing here processes audio. Instead every audio
file is measured once with ffmpeg's EBU R128 meter, and the page's `<audio>` elements are
given the attributes that mix them to one target:

- **Gain staging.** Each narration line and each music bed is gained to the target loudness;
  the page's own `data-volume` stays as a trim on top of that.
- **Riding.** A bed whose short-term loudness climbs over the target is faded down there
  ahead of time and back up after (and lifted a little where it sags), as a volume lane. A
  live AGC could only react; the whole track is known, so the ramps start early.
- **Ducking.** Under each narration line the bed sits `DUCK_LU` below the voice, with the
  depth worked out from both measurements rather than one fixed level for every track.
- **Buses and the master.** Narration plays through a `voiceover` bus (rumble cut, gentle
  compressor), and the whole mix through a glue compressor and a true-peak limiter at
  `CEILING_DBTP`, which holds even when a page sets its own volumes.

A page opts out whole with `data-mix="off"` on its root, and an element that already has its
own `data-automation` keeps that lane. `measure_file` is also how the api reads the finished
render's loudness back (`audio_check`).
"""

from __future__ import annotations

import asyncio
import hashlib
import html as htmlmod
import json
import math
import re
import tempfile
from collections import OrderedDict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import structlog

from jbrain.media import AV_FORMATS, INPUT_PROTOCOLS, run_media_proc
from jbrain.music.levels import body_span, clock
from jbrain.video import page_root

log = structlog.get_logger(__name__)

# The program loudness every mix aims at: right for a phone and for JShare, close to the
# Apple and podcast norms. -14 (YouTube) leaves less room; -23 (broadcast) plays quiet.
TARGET_LUFS = -16.0
CEILING_DBTP = -1.0
# How far the bed sits under the voice while anyone speaks.
DUCK_LU = 12.0
# A duck never lighter than this, so the dip is heard even under a bed already quiet enough,
# and never deeper than the floor, so music under a long read never vanishes.
MIN_DUCK_DB = -4.0
MAX_DUCK_DB = -30.0
# The duck when the bed could not be measured: the 0.35 the recipes used before this.
FALLBACK_DUCK_DB = -9.0
# The window riding holds a bed in, around the target; and how far it may lift.
RIDE_OVER_LU = 1.5
RIDE_UNDER_LU = 4.0
MAX_LIFT_DB = 6.0
MAX_CUT_DB = -18.0
# Below this (absolute, as measured) a passage is silence or a fade, never lifted.
SILENCE_LUFS = -50.0
# Ramp speeds. Falls are applied backward in time, so a cut or duck is in place when the loud
# passage or the line begins; rises run forward, so it recovers after.
RIDE_FALL_DB_S = 4.0
RIDE_RISE_DB_S = 3.0
DUCK_FALL_DB_S = 40.0
DUCK_RISE_DB_S = 15.0
# Lines closer than this stay ducked between them, so the bed doesn't pump between sentences.
DUCK_JOIN_S = 1.5
# A bed shorter than this is a sound effect: measured or not, it is left as written.
MIN_BED_S = 6.0
# Crossfades between beds laid back to back (a track repeated to fill a longer video, or one
# song after another). A song fades in and out on its own, so a plain join dips to silence for
# as long as both fades take; instead the earlier bed stops where its fade-out would begin and
# the later one starts where its fade-in has finished, the two overlapping by the crossfade on
# equal-power curves, so the level holds through the seam. A page sets the overlap with
# `data-crossfade="<seconds>"` on the later bed, or keeps its join as written with "off"; a bed
# it starts earlier on purpose (more than `SEAM_JOIN_S` before the other ends) is its own mix.
CROSSFADE_S = 4.0
MIN_CROSSFADE_S = 0.5
MAX_CROSSFADE_S = 15.0
SEAM_JOIN_S = 1.0
# Plays the mix adds at most so a chain of repeats reaches its end (`_crossfade`).
MAX_ADDED_PLAYS = 60
# The most of either song a seam passes over as fade; more under the body is quiet music.
MAX_FADE_S = 20.0
# Less than this skipped on both sides is no fade: a seamless loop (`make_loop`) joins as is, and
# a crossfade would only move its bars.
NO_FADE_S = 0.5
# A song whose body is shorter than this is a short loop: crossing inside it would cost most of
# each play, so its joins stay as written.
MIN_SEAM_BODY_S = 3 * CROSSFADE_S
# The bottom of a crossfade's curve: silent, as a lane point HyperFrames can multiply by.
XFADE_FLOOR_DB = -60.0
# Static gain clamps: HyperFrames' data-volume tops out at 3.98 (+12 dB).
MAX_GAIN_DB = 12.0
MIN_GAIN_DB = -24.0
MAX_VOLUME = 3.98
# A lane is simplified to points within this of the curve, and HyperFrames takes 512 a lane.
LANE_TOLERANCE_DB = 0.5
MAX_LANE_POINTS = 512
# Past this a coarser lane would lose the shape it was simplified to keep.
MAX_LANE_TOLERANCE_DB = 3.0
VOICE_GROUPS = frozenset({"voiceover", "voice", "narration", "vo"})
# A finished render is judged against the target with these margins.
CHECK_LU = 1.5
CHECK_SHORT_OVER_LU = 4.0

STEP_S = 0.1  # ffmpeg's ebur128 frame log, one line per 100 ms
_MEASURE_TIMEOUT_S = 180.0
# Read no further than this: past any video's 900 s and a trim into its file, and a 100 MB file
# of low-bitrate audio could otherwise log a line per 100 ms for hours into memory.
MAX_MEASURE_S = 1800.0
# ffmpeg's integrated reading when nothing passed its gate (under 400 ms, or near silence).
_UNGATED_LUFS = -70.0
# The static gain never lifts a file's true peak past the ceiling by more than this: the
# limiter can catch a few dB, not a quiet but spiky file pushed 12 dB into it. A page's own
# trim and a ride's lift come on top, and the master limiter is what holds those.
PEAK_HEADROOM_DB = 6.0
_CACHE_MAX = 64
MEASURE_AT_ONCE = 4

GLUE_CHAIN = {
    "version": 1,
    "nodes": [
        {
            "type": "compressor",
            "id": "jbmix-glue",
            "label": "Glue",
            "params": {"threshold": -10, "ratio": 2, "attack": 30, "release": 300, "knee": 6},
        },
        {
            "type": "truepeak",
            "id": "jbmix-ceiling",
            "label": "Ceiling",
            "params": {"ceiling": CEILING_DBTP, "lookahead": 3, "release": 80},
        },
    ],
}
VOICE_CHAIN = {
    "version": 1,
    "nodes": [
        {"type": "highpass", "id": "jbmix-rumble", "label": "Rumble", "params": {"frequency": 80}},
        {
            "type": "compressor",
            "id": "jbmix-even",
            "label": "Even out",
            "params": {"threshold": -20, "ratio": 3, "attack": 10, "release": 150},
        },
    ],
}


class LoudnessError(RuntimeError):
    pass


@dataclass(frozen=True)
class Loudness:
    """One file's EBU R128 reading: integrated loudness, range and true peak, and the
    short-term (3 s) loudness every 100 ms, `short[i]` ending at (i + 1) * STEP_S."""

    integrated: float
    lra: float
    true_peak: float
    short: np.ndarray = field(repr=False)

    @property
    def seconds(self) -> float:
        return len(self.short) * STEP_S

    def max_short(self) -> tuple[float, float]:
        """The loudest 3 s and the time its window starts."""
        if not len(self.short):
            return -math.inf, 0.0
        i = int(np.argmax(self.short))
        return float(self.short[i]), max(0.0, (i + 1) * STEP_S - 3.0)


# ---- measuring -----------------------------------------------------------------------------

_FRAME = re.compile(r"\bt:\s*([0-9.]+)\s+TARGET:.*?\bS:\s*(-?[0-9.]+|-inf|nan)", re.IGNORECASE)
_INTEGRATED = re.compile(r"^\s*I:\s*(-?[0-9.]+|-inf)\s*LUFS", re.MULTILINE)
_LRA = re.compile(r"^\s*LRA:\s*(-?[0-9.]+)\s*LU\s*$", re.MULTILINE)
_PEAK = re.compile(r"^\s*Peak:\s*(-?[0-9.]+|-inf)\s*dBFS", re.MULTILINE)


def _num(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        return -math.inf
    return value if math.isfinite(value) else -math.inf


def parse_ebur128(stderr: str) -> Loudness:
    """ffmpeg's `ebur128=peak=true:framelog=verbose` log, read into a `Loudness`."""
    summary = stderr.rfind("Summary:")
    if summary < 0:
        raise LoudnessError("ffmpeg gave no loudness summary")
    tail = stderr[summary:]
    integrated = _INTEGRATED.search(tail)
    lra = _LRA.search(tail)
    peak = _PEAK.search(tail)
    if integrated is None:
        raise LoudnessError("ffmpeg's loudness summary has no integrated loudness")
    short = [_num(m.group(2)) for m in _FRAME.finditer(stderr[:summary])]
    level = _num(integrated.group(1))
    # ffmpeg logs -120.7 for a window it has no signal for yet; read it as silence.
    values = np.array(short, dtype=np.float64)
    values[values < -100] = -math.inf
    return Loudness(
        integrated=level if level > _UNGATED_LUFS else -math.inf,
        lra=_num(lra.group(1)) if lra else 0.0,
        true_peak=_num(peak.group(1)) if peak else -math.inf,
        short=values,
    )


def _measure_cmd(src: Path) -> list[str]:
    return [
        "ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-loglevel", "verbose",
        *INPUT_PROTOCOLS, *AV_FORMATS, "-t", f"{MAX_MEASURE_S:g}", "-i", str(src),
        "-vn", "-map", "0:a:0?",
        "-af", "ebur128=peak=true:framelog=verbose", "-f", "null", "-",
    ]  # fmt: skip


async def measure_file(path: Path) -> Loudness | None:
    """A file's loudness, or None when it has no audio. Cancel-safe (`run_media_proc`)."""
    try:
        code, _, err = await run_media_proc(_measure_cmd(path), timeout_s=_MEASURE_TIMEOUT_S)
    except (OSError, TimeoutError) as exc:
        raise LoudnessError(f"ffmpeg did not finish: {type(exc).__name__}") from None
    text = err.decode("utf-8", "replace")
    if code != 0 and "does not contain any stream" in text:  # a video with no sound
        return None
    if code != 0:
        raise LoudnessError(f"ffmpeg could not read the audio: {text.strip()[-200:]}")
    if "Summary:" not in text:
        return None
    return parse_ebur128(text)


_cache: OrderedDict[str, Loudness | None] = OrderedDict()


async def measure_bytes(data: bytes) -> Loudness | None:
    """`measure_file` for bytes in memory, remembered by content: a draft, its strip and its
    full render all build the same project, and a 10-minute track takes seconds to read."""
    key = hashlib.sha256(data).hexdigest()
    if key in _cache:
        _cache.move_to_end(key)
        return _cache[key]
    try:
        with tempfile.TemporaryDirectory(prefix="jbrain-mix-") as tmp:
            src = Path(tmp) / "audio"
            await asyncio.to_thread(src.write_bytes, data)
            result = await measure_file(src)
    except OSError as exc:  # a full scratch disk costs this file its reading, not the build
        raise LoudnessError(f"could not stage the audio: {type(exc).__name__}") from None
    _remember(key, result)
    return result


async def measure_stored(sha: str, path: Path) -> Loudness | None:
    """`measure_file` for a stored blob, remembered by its sha like `measure_bytes`."""
    if sha in _cache:
        _cache.move_to_end(sha)
        return _cache[sha]
    result = await measure_file(path)
    _remember(sha, result)
    return result


def _remember(key: str, result: Loudness | None) -> None:
    _cache[key] = result
    while len(_cache) > _CACHE_MAX:
        _cache.popitem(last=False)


# ---- the page ------------------------------------------------------------------------------

_AUDIO_TAG = re.compile(r"<audio\b[^>]*>", re.IGNORECASE)
_ATTR = re.compile(r"""\s([\w:.-]+)(?:\s*=\s*("[^"]*"|'[^']*'|[^\s"'>]+))?""")
_GROUP_TAG = re.compile(r"<hf-audio-group\b[^>]*>", re.IGNORECASE)


def _attrs(tag: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for m in _ATTR.finditer(tag):
        raw = m.group(2) or ""
        # Unquoted, as in `data-volume=0.5/>`, the slash closes the tag and isn't the value's.
        raw = raw[1:-1] if raw[:1] in ("'", '"') else raw.rstrip("/")
        out.setdefault(m.group(1).lower(), htmlmod.unescape(raw))
    return out


def _set_attr(tag: str, name: str, value: str) -> str:
    """`tag` with `name` set to `value`, replacing the attribute where it already is."""
    quoted = f'{name}="{htmlmod.escape(value, quote=True)}"'
    pattern = re.compile(
        rf"""(\s){re.escape(name)}(?:\s*=\s*("[^"]*"|'[^']*'|[^\s"'>]+))?(?=[\s/>])""",
        re.IGNORECASE,
    )
    if pattern.search(tag):
        return pattern.sub(lambda m: m.group(1) + quoted, tag, count=1)
    # Right after the tag's name, so the rest of the tag reads exactly as the page wrote it.
    name_end = re.match(r"<[\w-]+", tag)
    at = name_end.end() if name_end else len(tag) - 1
    return f"{tag[:at]} {quoted}{tag[at:]}"


def _drop_attr(tag: str, name: str) -> str:
    pattern = re.compile(
        rf"""\s{re.escape(name)}(?:\s*=\s*("[^"]*"|'[^']*'|[^\s"'>]+))?(?=[\s/>])""",
        re.IGNORECASE,
    )
    return pattern.sub("", tag)


def _float(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        out = float(value.strip())
    except ValueError:
        return None
    return out if math.isfinite(out) else None


def _db(volume: float) -> float:
    return 20 * math.log10(volume) if volume > 0 else -math.inf


def _volume(db: float) -> float:
    return 10 ** (db / 20)


@dataclass
class _Clip:
    tag: str
    span: tuple[int, int]
    attrs: dict[str, str]
    loud: Loudness | None
    voice: bool
    start: float | None
    length: float | None
    media_start: float
    volume: float
    # Seconds of crossfade at the clip's start and end (`_crossfade`).
    xf_in: float = 0.0
    xf_out: float = 0.0


@dataclass(frozen=True)
class MixReport:
    """What the mix did, one line per element, for the log and the tests."""

    lines: tuple[str, ...]
    changed: bool


def _clips(
    page: str, visible: str, root_end: int, loudness: Mapping[str, Loudness | None]
) -> list[_Clip]:
    """The `<audio>` elements inside the root: audio plays only from there, and a tag before it
    left in place keeps the root's offsets true when it is rewritten."""
    clips: list[_Clip] = []
    for m in _AUDIO_TAG.finditer(visible, root_end):
        tag = page[m.start() : m.end()]
        a = _attrs(tag)
        src = a.get("src", "")
        loud = loudness.get(src)
        start = _float(a.get("data-start", "0"))
        # HyperFrames reads data-playback-start as the same trim.
        media_start = _float(a.get("data-media-start") or a.get("data-playback-start")) or 0.0
        length = _float(a.get("data-duration"))
        if length is None and loud is not None:
            length = max(0.0, loud.seconds - media_start)
        volume = _float(a.get("data-volume"))
        clips.append(
            _Clip(
                tag=tag,
                span=(m.start(), m.end()),
                attrs=a,
                loud=loud,
                voice=a.get("data-audio-group", "").lower() in VOICE_GROUPS,
                start=start,
                length=length,
                media_start=media_start,
                volume=1.0 if volume is None else max(0.0, volume),
            )
        )
    return clips


def _static_db(loud: Loudness | None, target: float) -> float:
    if loud is None or not math.isfinite(loud.integrated):
        return 0.0
    gain = target - loud.integrated
    if math.isfinite(loud.true_peak):
        gain = min(gain, CEILING_DBTP + PEAK_HEADROOM_DB - loud.true_peak)
    return min(MAX_GAIN_DB, max(MIN_GAIN_DB, gain))


def _slew(values: np.ndarray, fall_db_s: float, rise_db_s: float) -> np.ndarray:
    """`values` limited to these ramp speeds without ever going above them: rises run
    forward (a recovery after), falls backward (a dip already in place when it is needed)."""
    out = values.copy()
    up, down = rise_db_s * STEP_S, fall_db_s * STEP_S
    for i in range(1, len(out)):
        out[i] = min(out[i], out[i - 1] + up)
    for i in range(len(out) - 2, -1, -1):
        out[i] = min(out[i], out[i + 1] + down)
    return out


def _short_at(loud: Loudness, times: np.ndarray) -> np.ndarray:
    """The bed's short-term loudness centered on each file time (a reading covers the 3 s
    before it ends, so the one ending 1.5 s later is the one around t)."""
    idx = np.clip(np.round((times + 1.5) / STEP_S).astype(int) - 1, 0, len(loud.short) - 1)
    return loud.short[idx]


def ride_db(loud: Loudness, static: float, target: float, times: np.ndarray) -> np.ndarray:
    """The gain riding adds at each clip time: down where the bed runs over the window,
    a little up where it sags, nothing over silence."""
    raw = _short_at(loud, times)
    level = raw + static
    gain = np.zeros_like(times)
    over = level > target + RIDE_OVER_LU
    gain[over] = np.maximum(MAX_CUT_DB, target + RIDE_OVER_LU - level[over])
    under = (level < target - RIDE_UNDER_LU) & (raw > SILENCE_LUFS)
    gain[under] = np.minimum(MAX_LIFT_DB, target - RIDE_UNDER_LU - level[under])
    if len(gain) > 10:
        # Each side of the curve eased toward its 1 s average, so one loud frame makes a
        # shallow dip, not a full cut, and one quiet frame no full lift.
        # Edge-padded, so a bed loud from its first frame is held from its first frame.
        avg = np.convolve(np.pad(gain, (5, 4), mode="edge"), np.ones(10) / 10, mode="valid")
        gain = np.where(gain < 0, np.maximum(gain, avg), np.minimum(gain, avg))
    return _slew(gain, RIDE_FALL_DB_S, RIDE_RISE_DB_S)


def _join(spans: list[tuple[float, float]]) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    for start, end in sorted(spans):
        if out and start - DUCK_JOIN_S <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], end))
        else:
            out.append((start, end))
    return out


def duck_db(
    spans: list[tuple[float, float, float]],
    times: np.ndarray,
    bed_level: np.ndarray | None,
) -> np.ndarray:
    """The duck at each clip time. `spans` are (start, end, voice loudness) in clip time;
    `bed_level` is the bed's loudness there after its gain and ride, None when unmeasured."""
    duck = np.zeros_like(times)
    voices = sorted(spans)
    for start, end in _join([(s, e) for s, e, _ in voices]):
        inside = (times >= start) & (times < end)
        if not inside.any():
            continue
        if bed_level is None:
            depth = FALLBACK_DUCK_DB
        else:
            voice = max(v for s, e, v in voices if s < end and e > start)
            level = bed_level[inside]
            level = level[np.isfinite(level)]
            loudest = float(level.max()) if len(level) else -math.inf
            depth = min(MIN_DUCK_DB, (voice - DUCK_LU) - loudest)
        duck[inside] = max(MAX_DUCK_DB, depth)
    return _slew(duck, DUCK_FALL_DB_S, DUCK_RISE_DB_S)


def _simplify(times: np.ndarray, db: np.ndarray, tolerance: float) -> list[int]:
    """Ramer-Douglas-Peucker on the gain curve: the indices to keep."""
    keep = {0, len(db) - 1}
    stack = [(0, len(db) - 1)]
    while stack:
        a, b = stack.pop()
        if b - a < 2:
            continue
        t = times[a + 1 : b]
        line = db[a] + (db[b] - db[a]) * (t - times[a]) / (times[b] - times[a])
        err = np.abs(db[a + 1 : b] - line)
        i = int(np.argmax(err))
        if err[i] > tolerance:
            keep.add(a + 1 + i)
            stack += [(a, a + 1 + i), (a + 1 + i, b)]
    return sorted(keep)


def lane_points(times: np.ndarray, db: np.ndarray) -> list[dict[str, float]]:
    """A volume lane for the gain curve, within HyperFrames' 512 points."""
    if not len(db) or float(np.max(np.abs(db))) < LANE_TOLERANCE_DB:
        return []
    tolerance = LANE_TOLERANCE_DB
    keep = _simplify(times, db, tolerance)
    while len(keep) > MAX_LANE_POINTS and tolerance < MAX_LANE_TOLERANCE_DB:
        tolerance *= 1.25
        keep = _simplify(times, db, tolerance)
    if len(keep) > MAX_LANE_POINTS:
        # A curve this busy has no shape to keep: evenly spaced points, ends included.
        keep = sorted(set(np.linspace(0, len(db) - 1, MAX_LANE_POINTS).round().astype(int)))
    return [{"t": round(float(times[i]), 2), "v": round(_volume(float(db[i])), 4)} for i in keep]


def bed_body(loud: Loudness) -> tuple[float, float]:
    """Where a measured bed's music has faded in and starts to fade out, in file seconds. Its
    whole length when it has no body to speak of. A short-term reading covers the 3 s before
    it ends, so the curve is moved back 1.5 s to sit on the music it heard; the meter reads
    nothing until its first 3 s are in, so those frames take its first reading, and a body
    that runs to the last reading runs to the file's end."""
    short = np.array(loud.short, dtype=np.float64)
    finite = np.flatnonzero(np.isfinite(short))
    first = int(finite[0]) if finite.size else 0
    if 0 < first <= round(3.0 / STEP_S):
        short[:first] = short[first]
    span = body_span(short, STEP_S)
    if span is None:
        return 0.0, loud.seconds
    start, end = span
    start = 0.0 if start <= (first + 1) * STEP_S else max(0.0, start - 1.5)
    end = loud.seconds if end >= loud.seconds - STEP_S else max(0.0, end - 1.5)
    return start, end


def audio_attrs(page: str) -> list[dict[str, str]]:
    """The attributes of each `<audio>` element inside the page's root, in page order: what
    the renderer plays, as `_clips` finds it."""
    root = page_root.find_root(page)
    if root is None:
        return []
    return [c.attrs for c in _clips(page, page_root.visible(page), root.end, {})]


def _rate(c: _Clip) -> float:
    return _float(c.attrs.get("data-playback-rate")) or 1.0


def _seam_length(b: _Clip) -> float | None:
    """The crossfade `b` asks for, CROSSFADE_S when it asks for none, None for "off"."""
    raw = b.attrs.get("data-crossfade", "").strip().lower()
    if raw in ("off", "none", "no", "false"):
        return None
    asked = _float(raw)
    if asked is None:
        return CROSSFADE_S
    return min(MAX_CROSSFADE_S, max(MIN_CROSSFADE_S, asked))


def _bar_at_or_before(bars: Sequence[float], t: float, floor: float) -> float:
    """The last bar line at or before `t` and not before `floor`; `t` when none is."""
    best = [b for b in bars if floor <= b <= t + 1e-6]
    return best[-1] if best else t


def _bar_at_or_after(bars: Sequence[float], t: float, ceiling: float) -> float:
    best = [b for b in bars if t - 1e-6 <= b <= ceiling]
    return best[0] if best else t


_CLOSE_AUDIO = re.compile(r"\s*</audio\s*>", re.IGNORECASE)


def _again(page: str, b: _Clip, n: int, start: float, length: float) -> _Clip | None:
    """One more play of `b`'s file from its top, right after it: how a chain whose repeats
    lost time to their crossfades still reaches the end the page wrote. A new element right
    after `b`'s (a zero-width span the rewrite fills); None when `b` has no closing tag to
    put it after, since it would land inside `b`."""
    if b.span[0] == b.span[1]:
        at = b.span[1]  # itself an added play, closed in its own tag
    elif (close := _CLOSE_AUDIO.match(page, b.span[1])) is not None:
        at = close.end()
    else:
        return None
    base = re.sub(r"-again\d+$", "", b.attrs.get("id", "track"))
    tag = _set_attr(b.tag, "id", f"{base}-again{n}")
    for name in ("data-automation", "data-media-start", "data-playback-start", "data-fade-in"):
        tag = _drop_attr(tag, name)
    tag = _set_attr(_set_attr(tag, "data-start", f"{start:.2f}"), "data-duration", f"{length:.2f}")
    fade = b.attrs.get("data-fade-out")
    if fade is not None:
        # The page's last play faded at its end; this one is the last play now.
        tag = _set_attr(tag, "data-fade-out", fade)
    if not tag.endswith("</audio>"):
        tag += "</audio>"
    return _Clip(
        tag=tag,
        span=(at, at),
        attrs=_attrs(tag),
        loud=b.loud,
        voice=False,
        start=start,
        length=length,
        media_start=0.0,
        volume=b.volume,
    )


def _crossfade(page: str, clips: list[_Clip], bars: Mapping[str, Sequence[float]]) -> list[str]:
    """Overlap every pair of beds laid back to back so they crossfade inside their music, not
    through both songs' fades (owner, 2026-12-28: a repeated track left long quiet stretches
    at each repeat). The first bed's fade-in and the last one's fade-out, the video's own start
    and end, are left as the songs wrote them. Where a file's bar lines are known (`bars`,
    by src) both sides of a seam start on a bar, so the two plays are in step through it.

    Each seam plays less of the songs than the page laid end to end, so a chain that comes up
    short of where the page had its music end gets one more play of its last file. Edits the
    clips and their tags in place, and appends any added play to `clips`."""
    long_srcs = {
        c.attrs.get("src") for c in clips if not c.voice and (c.length or 0.0) >= MIN_BED_S
    }
    beds = sorted(
        (
            c
            for c in clips
            if not c.voice
            and c.start is not None
            and c.length
            and "data-automation" not in c.attrs
            # A sound effect at a join is not one of the songs it joins.
            and (c.length >= MIN_BED_S or c.attrs.get("src") in long_srcs)
        ),
        key=lambda c: c.start or 0.0,
    )
    # Found on the page as written, then worked in order: a bed cut short moves the next seam.
    pairs = [
        (a, b)
        for a, b in zip(beds, beds[1:], strict=False)
        if a.start is not None
        and a.length is not None
        and b.start is not None
        and abs(b.start - (a.start + a.length)) <= SEAM_JOIN_S
    ]
    nexts = {id(a) for a, _ in pairs}
    # Where each play's music ended as the page wrote it: what a chain must still reach.
    written_end = {id(c): (c.start or 0.0) + (c.length or 0.0) for c in beds}
    moved: set[int] = set()  # plays that now end before they did, by a seam or a shift
    lines: list[str] = []
    added = 0
    while pairs:
        a, b = pairs.pop(0)
        said = _seam(a, b, bars)
        if _seam_length(b) is None:
            lines.append(
                f"{b.attrs.get('id', '?')}: data-crossfade=off, its join with"
                f" {a.attrs.get('id', '?')} left as written"
            )
        if said is None and b.start is not None and a.start is not None and a.length:
            # No crossfade here; if an earlier seam moved `a`, `b` follows it straight on
            # rather than leaving a hole where the page had none.
            gap = b.start - (a.start + a.length)
            if id(a) in moved and gap > 0.05:
                _shift(b, -gap)
                moved.add(id(b))
        elif said is not None:
            lines.append(said)
            moved.update((id(a), id(b)))
        if b.start is None or b.length is None:
            continue
        short = written_end.get(id(b), 0.0) - (b.start + b.length)
        if short <= SEAM_JOIN_S or id(b) in nexts or b.loud is None:
            continue
        if short < MIN_BED_S and b.media_start + b.length >= b.loud.seconds - 0.1:
            # A few seconds short, it already plays to its own ending: better heard whole than
            # cut for a moment of its intro again.
            lines.append(
                f"{b.attrs.get('id', '?')}: plays to its own end, {short:.1f} s before the page's"
            )
            continue
        if added >= MAX_ADDED_PLAYS:
            lines.append(
                f"{b.attrs.get('id', '?')}: the music ends {short:.1f} s before the page had it"
            )
            continue
        more = _again(page, b, added + 1, b.start + b.length, short)
        if more is None:
            continue
        added += 1
        clips.append(more)
        written_end[id(more)] = b.start + b.length + short
        nexts.add(id(b))
        pairs.append((b, more))
        lines.append(f"{more.attrs.get('id')}: one more play, so the music reaches its end")
    return lines


def _shift(b: _Clip, by: float) -> None:
    """`b` moved by `by` seconds and lengthened by as much, so it still ends where it did (as
    far as its file runs)."""
    if b.start is None or b.length is None:
        return
    # Unmeasured, its file's length is unknown, so it keeps the length the page gave it.
    length = b.length if b.loud is None else min(b.length - by, b.loud.seconds - b.media_start)
    b.start, b.length = b.start + by, max(0.0, length)
    b.tag = _set_attr(
        _set_attr(b.tag, "data-start", f"{b.start:.2f}"), "data-duration", f"{b.length:.2f}"
    )


def _seam(a: _Clip, b: _Clip, bars: Mapping[str, Sequence[float]]) -> str | None:
    """Crossfade `b` in from `a`, editing both; what was done, or None when this join can't be
    one (turned off, unmeasured, played at another rate, too little music)."""
    name_a, name_b = a.attrs.get("id", "?"), b.attrs.get("id", "?")
    want = _seam_length(b)
    if want is None:
        return None
    if a.loud is None or b.loud is None or not len(a.loud.short) or not len(b.loud.short):
        return None
    if abs(_rate(a) - 1.0) > 1e-6 or abs(_rate(b) - 1.0) > 1e-6:
        return None
    if a.start is None or a.length is None or b.start is None or b.length is None:
        return None
    a_end = a.media_start + a.length
    a_body, b_body = bed_body(a.loud), bed_body(b.loud)
    # A stretch longer than MAX_FADE_S under the body is the song's own quiet music, not a fade.
    a_cut = max(min(a_end, a_body[1]), a_end - MAX_FADE_S)
    b_in = min(max(b.media_start, b_body[0]), b.media_start + MAX_FADE_S)
    if a_end - a_cut < NO_FADE_S and b_in - b.media_start < NO_FADE_S:
        return None  # no fade on either side: a seamless loop's join, already right
    if min(a_body[1] - a_body[0], b_body[1] - b_body[0]) < MIN_SEAM_BODY_S:
        return None  # too little music to cross inside: the join stays as written
    x = min(want, (a_cut - a.media_start) / 3)
    bars_a, bars_b = bars.get(a.attrs.get("src", ""), ()), bars.get(b.attrs.get("src", ""), ())
    if bars_a and bars_b:
        # The crossfade starts on a bar in both: the earlier play is cut a bar line plus the
        # crossfade in, and the later one starts at the first bar past its fade-in.
        a_cut = _bar_at_or_before(bars_a, a_cut - x, a.media_start + x) + x
        b_in = _bar_at_or_after(bars_b, b_in, b.loud.seconds - 2 * x)
    plays_a = a_cut - a.media_start
    b_start = a.start + plays_a - x
    b_len = min(b.start + b.length - b_start, b.loud.seconds - b_in)
    if b_len < x + MIN_CROSSFADE_S or x < MIN_CROSSFADE_S:
        return None
    skipped_out, skipped_in = a_end - a_cut, b_in - b.media_start
    a.length, a.xf_out = plays_a, x
    a.tag = _drop_attr(_set_attr(a.tag, "data-duration", f"{plays_a:.2f}"), "data-fade-out")
    b.start, b.media_start, b.length, b.xf_in = b_start, b_in, b_len, x
    tag = _drop_attr(_drop_attr(b.tag, "data-fade-in"), "data-playback-start")
    tag = _set_attr(tag, "data-start", f"{b_start:.2f}")
    tag = _set_attr(tag, "data-media-start", f"{b_in:.2f}")
    b.tag = _set_attr(tag, "data-duration", f"{b_len:.2f}")
    return (
        f"{name_b}: crossfades in from {name_a} over {x:g} s at {clock(b_start)},"
        f" past {name_a}'s {skipped_out:.1f} s fade-out and its own {skipped_in:.1f} s fade-in"
    )


def crossfade_db(times: np.ndarray, length: float, xf_in: float, xf_out: float) -> np.ndarray:
    """The equal-power ramps a clip's crossfades add: up over its first `xf_in` seconds, down
    over its last `xf_out`. Power sums to one through a seam, so the level holds."""
    gain = np.ones_like(times)
    if xf_in > 0:
        rising = times < xf_in
        gain[rising] = np.sin(0.5 * np.pi * times[rising] / xf_in)
    if xf_out > 0:
        falling = times > length - xf_out
        gain[falling] *= np.cos(0.5 * np.pi * (times[falling] - (length - xf_out)) / xf_out)
    with np.errstate(divide="ignore"):
        return np.maximum(XFADE_FLOOR_DB, 20 * np.log10(np.clip(gain, 0.0, 1.0)))


def _chain(chain: dict[str, Any]) -> str:
    return json.dumps(chain, separators=(",", ":"))


def mix_page(
    page: str,
    loudness: Mapping[str, Loudness | None],
    *,
    target: float = TARGET_LUFS,
    bars: Mapping[str, Sequence[float]] | None = None,
) -> tuple[str, MixReport]:
    """The page with its mix written in. `loudness` maps an `<audio>` src (as the page writes
    it) to that file's reading, None where it could not be read; `bars` maps a src to its bar
    lines in file seconds, where they are known, so a crossfade lands on the bar. Pure, so
    tests need no ffmpeg."""
    visible = page_root.visible(page)
    root = page_root.find_root(page)
    if root is None:
        return page, MixReport((), False)
    root_tag, root_attrs = root.tag, root.attrs
    if root_attrs.get("data-mix", "").strip().lower() == "off":
        return page, MixReport(("data-mix=off: left as written",), False)
    clips = _clips(page, visible, root.end, loudness)
    lines: list[str] = []
    new_tags: dict[int, str] = {}

    voices: list[tuple[float, float, float]] = []  # composition time, voice loudness
    for i, c in enumerate(clips):
        if not c.voice:
            continue
        gain = _static_db(c.loud, target)
        volume = min(MAX_VOLUME, c.volume * _volume(gain))
        if c.loud is not None:
            new_tags[i] = _set_attr(c.tag, "data-volume", f"{volume:.3f}")
            lines.append(f"{c.attrs.get('id', '?')}: voice {gain:+.1f} dB")
        if c.start is None or not c.length or volume <= 0:
            continue  # a muted line is heard by nobody, so nothing ducks for it
        if c.loud is None:
            level = target  # unread, taken as on target
        elif math.isfinite(c.loud.integrated):
            level = c.loud.integrated + _db(volume)
        else:
            continue  # read, and silent
        voices.append((c.start, c.start + c.length, level))

    lines += _crossfade(page, clips, bars or {})
    # A short play of a file the page also plays at length is a tail of that music, not a
    # sound effect, and is gained like the rest of it.
    long_srcs = {c.attrs.get("src") for c in clips if not c.voice and (c.length or 0) >= MIN_BED_S}
    for i, c in enumerate(clips):
        if c.xf_in or c.xf_out or c.span[0] == c.span[1]:
            new_tags[i] = c.tag
    for i, c in enumerate(clips):
        if c.voice:
            continue
        name = c.attrs.get("id", "?")
        # An added play is the music, however short: it is gained like the play before it.
        crossfaded = (
            bool(c.xf_in or c.xf_out) or c.span[0] == c.span[1] or c.attrs.get("src") in long_srcs
        )
        if c.length is None or c.start is None or (c.length < MIN_BED_S and not crossfaded):
            continue
        tag = c.tag
        gain = _static_db(c.loud, target)
        if c.loud is not None:
            volume = min(MAX_VOLUME, c.volume * _volume(gain))
            tag = _set_attr(tag, "data-volume", f"{volume:.3f}")
            gain = _db(volume / c.volume) if c.volume > 0 else gain
        if "data-automation" in c.attrs:
            new_tags[i] = tag
            lines.append(f"{name}: bed {gain:+.1f} dB, its own lane kept")
            continue
        times = np.arange(0.0, c.length + STEP_S / 2, STEP_S)
        rate = _float(c.attrs.get("data-playback-rate")) or 1.0
        curve = np.zeros_like(times)
        bed_level: np.ndarray | None = None
        if c.loud is not None and len(c.loud.short) and abs(rate - 1.0) < 1e-6:
            curve = ride_db(c.loud, gain, target, times + c.media_start)
            bed_level = _short_at(c.loud, times + c.media_start) + gain + curve
            bed_level += _db(c.volume)
        spans = [
            (s - c.start, e - c.start, v)
            for s, e, v in voices
            if e > c.start and s < c.start + c.length
        ]
        duck = duck_db(spans, times, bed_level) if spans else np.zeros_like(times)
        if crossfaded:
            duck = duck + crossfade_db(times, c.length, c.xf_in, c.xf_out)
        points = lane_points(times, curve + duck)
        if points:
            if points[0]["t"] > 0:
                points.insert(0, {"t": 0.0, "v": points[0]["v"]})
            lane = {"version": 1, "lanes": [{"target": "volume", "points": points}]}
            tag = _set_attr(tag, "data-automation", _chain(lane))
        new_tags[i] = tag
        ride = f", ride to {float(curve.min()):+.1f} dB" if curve.min() < -LANE_TOLERANCE_DB else ""
        ducked = f", ducked under {len(spans)} line(s)" if spans else ""
        lines.append(f"{name}: bed {gain:+.1f} dB{ride}{ducked}")

    out = page
    # From the page's end back, so each edit leaves the offsets before it true; an added play
    # sits at its bed's end, after the bed itself, and each one after the play it follows.
    for i in sorted(new_tags, key=lambda i: (clips[i].span, i), reverse=True):
        a, b = clips[i].span
        out = out[:a] + new_tags[i] + out[b:]

    insert = ""
    groups = {c.attrs.get("data-audio-group", "") for c in clips if c.voice}
    have = {_attrs(m.group(0)).get("id", "") for m in _GROUP_TAG.finditer(visible)}
    for group in sorted(g for g in groups if g and g not in have):
        insert += (
            f'<hf-audio-group id="{htmlmod.escape(group, quote=True)}"'
            f' data-fx-chain="{htmlmod.escape(_chain(VOICE_CHAIN), quote=True)}"></hf-audio-group>'
        )
        lines.append(f"{group}: voice bus")
    new_root = root_tag
    if "data-fx-chain" not in root_attrs and clips:
        new_root = _set_attr(root_tag, "data-fx-chain", _chain(GLUE_CHAIN))
        lines.append(f"master: glue compressor, true-peak ceiling {CEILING_DBTP:g} dBTP")
    out = out[: root.start] + new_root + insert + out[root.end :]
    return out, MixReport(tuple(lines), out != page)


async def apply_mix(
    page: str,
    files: dict[str, bytes],
    *,
    stored: Mapping[str, tuple[str, Path]] | None = None,
    bars: Mapping[str, Sequence[float]] | None = None,
) -> tuple[str, MixReport]:
    """`mix_page` with every `<audio>` file the project holds measured (cached by content).
    `stored` maps a project path to its blob's (sha, file) where the bytes are already on
    disk: ffmpeg reads that file rather than a copy staged from memory. A file ffmpeg cannot
    read is mixed unmeasured: still bussed, ducked and limited."""
    visible = page_root.visible(page)
    root = page_root.find_root(page)
    srcs: list[str] = []
    for m in _AUDIO_TAG.finditer(visible, root.end if root else len(visible)):
        src = _attrs(page[m.start() : m.end()]).get("src", "")
        if src not in srcs and src in files:
            srcs.append(src)
    # A long video has dozens of narration lines: read a few at once, not all, since each is
    # its own ffmpeg beside a render that may be using every core.
    gate = asyncio.Semaphore(MEASURE_AT_ONCE)

    async def one(src: str) -> Loudness | None:
        async with gate:
            try:
                if stored is not None and src in stored:
                    return await measure_stored(*stored[src])
                return await measure_bytes(files[src])
            except LoudnessError as exc:
                log.warning("video.mix_unmeasured", src=src, error=str(exc))
                return None

    loudness = dict(zip(srcs, await asyncio.gather(*(one(s) for s in srcs)), strict=True))
    out, report = mix_page(page, loudness, bars=bars)
    if report.lines:
        log.info("video.mix", lines=list(report.lines))
    return out, report


def audio_check(loud: Loudness | None, *, target: float = TARGET_LUFS) -> dict[str, Any] | None:
    """A finished render's sound, as the card and `video_status` show it. `ok` is False with
    a short note per problem when it is off target, too loud anywhere, or over the ceiling."""
    if loud is None or not math.isfinite(loud.integrated):
        return None
    loudest, at = loud.max_short()
    notes: list[str] = []
    if abs(loud.integrated - target) > CHECK_LU:
        notes.append(f"overall {loud.integrated:.1f} LUFS, aiming for {target:g}")
    if math.isfinite(loudest) and loudest > target + CHECK_SHORT_OVER_LU:
        notes.append(f"loud at {int(at // 60)}:{int(at % 60):02d} ({loudest:.1f} LUFS)")
    if loud.true_peak > CEILING_DBTP + 0.5:
        notes.append(f"peaks at {loud.true_peak:.1f} dBTP, over {CEILING_DBTP:g}")
    return {
        "lufs": round(loud.integrated, 1),
        "true_peak_dbtp": round(loud.true_peak, 1) if math.isfinite(loud.true_peak) else None,
        "lra": round(loud.lra, 1),
        "loudest_lufs": round(loudest, 1) if math.isfinite(loudest) else None,
        "loudest_at_s": round(at, 1),
        "target_lufs": target,
        "ok": not notes,
        "notes": notes,
    }
