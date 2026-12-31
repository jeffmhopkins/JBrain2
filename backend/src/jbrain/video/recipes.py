"""Video recipes: a page Jerv can render without writing HTML (HTML_VIDEO_PLAN.md §5).

`build_recipe` fills one of six templates from the chat's asset manifest, so "here are four
photos and this MP3" needs no page from the model at all. Every page is a HyperFrames
composition: a root that declares its length and size, timed `.clip` scenes, `<audio>` for the
track and the narration, and one paused GSAP timeline the renderer seeks frame by frame.

Seeking, not playing, shapes the code. A worker may render frame 900 before frame 10, so
nothing reacts to the previous frame: smoothing reads a window of past audio frames instead
of keeping state, and every "random" layout comes from a seeded generator here in Python.

Each scene carries `data-scene` (and `data-asset` / `data-text`), so `outline_from_html` can
describe a recipe's video exactly and a free-form page roughly, without returning the page.

Pure: no I/O. Owner text goes only into HTML text or attributes, escaped; scripts carry only
numbers and fixed words.
"""

from __future__ import annotations

import html as htmllib
import json
import math
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from html.parser import HTMLParser
from string import Template
from typing import Any, TypeGuard

from jbrain.video import finish, page_root, puppets
from jbrain.video import narration as speech
from jbrain.video.mix import CROSSFADE_S, SEAM_JOIN_S

RECIPES: tuple[str, ...] = (
    "slideshow",
    "title_card",
    "lyrics",
    "spectrum",
    "parallax",
    "chart_story",
    "puppet",
)

MIN_SECONDS = 5.0
MAX_SECONDS = 900.0
# The longest a video runs on the track's length alone; longer must be asked for (plan §5).
# video_assets spreads narration over the same span; a recipe of any other length places the
# lines again over its own (`_spoken`), so a line never starts past the end or is cut short.
AUTO_CAP_S = 180.0
DEFAULT_S = 60.0
TITLE_CARD_S = 8.0
CHART_STEP_S = 6.0
MIN_SHOT_S = 1.5
# A blend asked for by length: up to 8 s, for slow music where a long dissolve is the point.
MIN_BLEND_S = 0.2
MAX_BLEND_S = 8.0
PAN_SCALE = 1.14
AUDIO_FADE_S = 2.0
# Plays of one track at most: a 9 s loop still fills the longest video (MAX_SECONDS).
MAX_REPEATS = 100
# Silence after the last narration line when a video's length is the narration's own.
NARRATION_TAIL_S = 1.0
TITLE_S = 3.0
FPS = 30

MAX_TEXT = 300
MAX_TITLE = 140
MAX_LINES = 300
MAX_STEPS = 20
MAX_LABELS = 12
MAX_OUTLINE_TEXT = 80

SANS = '"Noto Sans","DejaVu Sans",sans-serif'
SERIF = '"DejaVu Serif",serif'

_COLOR = re.compile(
    r"^(?:#[0-9a-fA-F]{3,8}|[a-zA-Z]{3,24}|(?:rgb|rgba|hsl|hsla)\(\s*[0-9.,%\s/+-]{1,60}\))$"
)
_ASSET = re.compile(r"""assets/([A-Za-z0-9][A-Za-z0-9._-]{0,127})""")


class RecipeError(ValueError):
    """A recipe cannot be built from these params; the message is a sentence for the model."""


@dataclass(frozen=True)
class RecipePage:
    html: str
    duration_s: float
    outline: list[dict[str, object]]


# ---------------------------------------------------------------------------------------------
# Small helpers


def _esc(text: str) -> str:
    return htmllib.escape(text, quote=True)


def _r(x: float) -> float:
    return round(x, 3)


def _num(x: float) -> str:
    text = f"{x:.3f}".rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


def _js(data: object) -> str:
    return json.dumps(data, separators=(",", ":"))


class _Lcg:
    """A seeded generator: the same page every build, and the renderer never sees a random."""

    def __init__(self, seed: int) -> None:
        self.state = seed & 0xFFFFFFFF

    def next(self) -> float:
        self.state = (1664525 * self.state + 1013904223) & 0xFFFFFFFF
        return self.state / 0x100000000

    def between(self, lo: float, hi: float) -> float:
        return lo + (hi - lo) * self.next()


@dataclass(frozen=True)
class _Frame:
    w: int
    h: int
    u: float  # 1% of the short side, in px: type and spacing scale with the frame

    @property
    def portrait(self) -> bool:
        return self.h > self.w


@dataclass(frozen=True)
class _Assets:
    pictures: dict[str, dict[str, Any]]
    clips: dict[str, dict[str, Any]]
    track: dict[str, Any] | None
    narration: list[dict[str, Any]]
    # The songs that follow the track, in order, when the video outruns it.
    more_tracks: tuple[dict[str, Any], ...] = ()
    # The owner's saved puppets the caller looked up by id, for the puppet recipe.
    cast: Mapping[str, puppets.Puppet] = field(default_factory=dict)


def _songs(track: dict[str, Any] | None, more: object) -> list[tuple[str, float]]:
    """(name, seconds) of the track and each song after it."""
    if track is None:
        return []
    listed = more if isinstance(more, list | tuple) else []
    after = [
        (str(t["name"]), _track_s(t))
        for t in listed
        if isinstance(t, dict) and isinstance(t.get("name"), str) and _track_s(t) > 0
    ]
    # The track always plays first, even unmeasured (the caller fills in its length).
    return [(str(track["name"]), _track_s(track)), *after]


def _bar_s(song: dict[str, Any]) -> float:
    bpm = float(song.get("bpm") or 0)
    return 240.0 / bpm if bpm > 0 else 2.0


def _songs_s(assets: _Assets) -> float:
    """How long the track and the songs after it play in turn: each join crosses inside the
    music, so the fades between them (`body_s`, where measured) are not heard. It leans short
    by a bar of each song and a second a join, since the mix moves both sides of a crossing to
    a bar: a last song cut a moment early fades out, where one that ran out would be played
    again from its top."""
    songs = [assets.track, *assets.more_tracks] if assets.track is not None else []
    total = 0.0
    for i, song in enumerate(songs):
        seconds = _track_s(song)
        body = _floats(song.get("body_s"))
        start = min(max(0.0, body[0]), seconds) if len(body) == 2 else 0.0
        end = min(max(start, body[1]), seconds) if len(body) == 2 else seconds
        total += (end if i < len(songs) - 1 else seconds) - (start if i > 0 else 0.0)
        if i > 0:
            # The mix moves both sides of a join onto a bar: a bar of each song.
            total -= CROSSFADE_S + _bar_s(songs[i - 1]) + _bar_s(song) + SEAM_JOIN_S
    return max(0.0, total)


def _assets(manifest: dict[str, object] | None) -> _Assets:
    m: dict[str, Any] = dict(manifest or {})

    def named(key: str) -> dict[str, dict[str, Any]]:
        listed = m.get(key) or []
        if not isinstance(listed, list):
            raise RecipeError(f"The manifest's {key} is not a list; gather the assets again.")
        out: dict[str, dict[str, Any]] = {}
        for entry in listed:
            if isinstance(entry, dict) and isinstance(entry.get("name"), str):
                out[entry["name"]] = entry
        return out

    track = m.get("track")
    narration = list(named("narration").values())
    more = m.get("more_tracks")
    return _Assets(
        named("pictures"),
        named("clips"),
        track if isinstance(track, dict) and track.get("name") else None,
        narration,
        tuple(
            t
            for t in more
            if isinstance(t, dict) and isinstance(t.get("name"), str) and _track_s(t) > 0
        )
        if isinstance(more, list)
        else (),
    )


def _finite(value: object) -> TypeGuard[int | float]:
    return isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)


def _floats(values: object) -> list[float]:
    if not isinstance(values, list):
        return []
    return [float(v) for v in values if _finite(v)]


def _track_s(track: dict[str, Any] | None) -> float:
    if track is None:
        return 0.0
    d = track.get("duration_s")
    return float(d) if isinstance(d, int | float) and d > 0 else 0.0


def _bars_ok(track: dict[str, Any] | None) -> bool:
    """Whether the track has a bar grid to cut on. Its confidence is not asked: on a steady
    four-on-the-floor track every beat is as loud as the next, so which beat starts the bar is
    a guess (0.2 on the box's own 122 BPM synthwave), but a cut every four beats still lands
    on a beat, and that reads far better than an even spread that ignores the music."""
    if track is None:
        return False
    return len(_floats(track.get("downbeats"))) >= 2


# ---------------------------------------------------------------------------------------------
# Params


class _Params:
    """The model's params for one recipe, read once each, with a sentence for every misuse."""

    def __init__(self, recipe: str, params: dict[str, object], allowed: Sequence[str]) -> None:
        if not isinstance(params, dict):
            raise RecipeError(f"params for {recipe} must be an object.")
        unknown = sorted(k for k in params if k not in allowed)
        if unknown:
            raise RecipeError(
                f"{recipe} does not take {', '.join(unknown)}; "
                f"its params are {', '.join(sorted(allowed))}."
            )
        self.recipe = recipe
        self.p = params

    def has(self, key: str) -> bool:
        return self.p.get(key) is not None

    def text(self, key: str, *, limit: int = MAX_TEXT, required: bool = False) -> str:
        value = self.p.get(key)
        if value is None:
            if required:
                raise RecipeError(f"{self.recipe} needs {key}, a short piece of text.")
            return ""
        if not isinstance(value, str):
            raise RecipeError(f"{key} must be text.")
        value = " ".join(value.split())
        if required and not value:
            raise RecipeError(f"{self.recipe} needs {key}, a short piece of text.")
        if len(value) > limit:
            raise RecipeError(f"{key} is over {limit} characters; shorten it.")
        return value

    def choice(self, key: str, options: Sequence[str], default: str) -> str:
        value = self.p.get(key)
        if value is None:
            return default
        if value not in options:
            raise RecipeError(f"{key} must be one of {', '.join(options)}.")
        return str(value)

    def flag(self, key: str, default: bool) -> bool:
        value = self.p.get(key)
        if value is None:
            return default
        if not isinstance(value, bool):
            raise RecipeError(f"{key} must be true or false.")
        return value

    def seconds(self) -> float | None:
        value = self.p.get("seconds")
        if value is None:
            return None
        if not _finite(value):
            raise RecipeError("seconds must be a number.")
        if not MIN_SECONDS <= value <= MAX_SECONDS:
            raise RecipeError(
                f"seconds must be between {MIN_SECONDS:g} and {MAX_SECONDS:g}; got {value:g}."
            )
        return float(value)

    def number(self, key: str, lo: float, hi: float) -> float | None:
        value = self.p.get(key)
        if value is None:
            return None
        if not _finite(value):
            raise RecipeError(f"{key} must be a number.")
        if not lo <= value <= hi:
            raise RecipeError(f"{key} must be between {lo:g} and {hi:g}; got {value:g}.")
        return float(value)


def _length(
    p: _Params, assets: _Assets, default: float, *, narration: bool = False, songs: bool = False
) -> tuple[float, bool]:
    """The video's length, and whether it was asked for (so a picture count may not stretch
    it). With narration on, an untold length stretches to the last line's end, and a told one
    too short for the lines one after another is refused: a line is never dropped or cut. A
    told length the lines fit in places them again over it (`_spoken`)."""
    asked = p.seconds()
    spoken = _narration_end(assets) if narration else 0.0
    if asked is not None:
        need = _narration_span(assets) if narration else 0.0
        if need > asked + 0.05:
            raise RecipeError(
                f"The narration needs {need:.1f} s, its lines one after another, more than "
                f"seconds={asked:g}; give at least {math.ceil(need + NARRATION_TAIL_S):d} "
                "seconds, fewer or shorter lines, or narration=false."
            )
        return _r(asked), True
    if songs and assets.more_tracks and _track_s(assets.track) > 0:
        # Songs given to follow the track are meant to be heard: a show of pictures runs
        # through them all, as they play once the mix has crossed each join inside the music.
        # So does a visualizer, whose bars read the master out of every song (`video.master`).
        # A title card stays on the track.
        length = max(MIN_SECONDS, min(_songs_s(assets), MAX_SECONDS))
    elif (track_s := _track_s(assets.track)) > 0:
        length = max(MIN_SECONDS, min(track_s, AUTO_CAP_S))
    else:
        length = default
    if spoken:
        length = min(MAX_SECONDS, max(length, spoken + NARRATION_TAIL_S))
    return _r(length), False


def _lines(assets: _Assets) -> list[tuple[int, dict[str, Any], float, float]]:
    """(index, entry, suggested start, duration) of each narration line that has both."""
    out: list[tuple[int, dict[str, Any], float, float]] = []
    for i, line in enumerate(assets.narration):
        start, dur = line.get("suggested_start_s"), line.get("duration_s")
        if _finite(start) and _finite(dur) and dur > 0:
            out.append((i, line, max(0.0, float(start)), float(dur)))
    return out


def _narration_end(assets: _Assets) -> float:
    """When the last narration line stops, at its suggested start."""
    return max((start + dur for _, _, start, dur in _lines(assets)), default=0.0)


def _narration_span(assets: _Assets) -> float:
    """The shortest length every line fits in, one after another."""
    return speech.span_s([dur for _, _, _, dur in _lines(assets)])


def _spoken(
    assets: _Assets, length: float, *, asked: bool
) -> list[tuple[int, dict[str, Any], float, float]]:
    """Each line at its start in this video. video_assets placed them over the track's length
    (capped at AUTO_CAP_S); a video of another length, or one that ends before a line does,
    places them again over its own on the same beats and bars. Lines that cannot fit together
    are refused, never trimmed."""
    lines = _lines(assets)
    if not lines:
        return []
    track = assets.track
    assumed = min(_track_s(track), AUTO_CAP_S) if _track_s(track) > 0 else None
    end = max(start + dur for _, _, start, dur in lines)
    moved = asked or end > length + 0.01 or (assumed is not None and abs(assumed - length) > 0.05)
    if not moved:
        return lines
    durations = [dur for _, _, _, dur in lines]
    need = speech.span_s(durations)
    if need > length + 0.01:
        raise RecipeError(
            f"The narration needs {need:.1f} s, its lines one after another, more than this "
            f"{length:g} s video; make it longer, use fewer or shorter lines, or narration=false."
        )
    conf = track.get("downbeat_confidence") if track is not None else None
    starts = speech.suggest_starts(
        durations,
        total_s=length,
        beats=_floats(track.get("beats")) if track is not None else [],
        downbeats=_floats(track.get("downbeats")) if track is not None else [],
        confidence=float(conf) if _finite(conf) else 0.0,
    )
    return [(i, line, start, dur) for (i, line, _, dur), start in zip(lines, starts, strict=True)]


def _color_or_picture(p: _Params, key: str, assets: _Assets) -> tuple[str, str]:
    """("picture", name) / ("color", css) / ("", "") for a background-like param."""
    value = p.p.get(key)
    if value is None:
        return "", ""
    if isinstance(value, str) and value in assets.pictures:
        return "picture", value
    if isinstance(value, str) and _COLOR.match(value.strip()):
        return "color", value.strip()
    names = ", ".join(list(assets.pictures)[:6]) or "none gathered"
    raise RecipeError(
        f"{key} must be a picture in the manifest ({names}) or a CSS color like #20242c."
    )


# Two colors in one string: "purple and cyan", "#a855f7 to #22d3ee", "red, blue" (a comma
# inside rgb(...) is not a separator).
_TWO_COLORS = re.compile(r"\s+(?:and|to)\s+|\s*,\s*(?![^()]*\))", re.IGNORECASE)


def _colors(p: _Params, key: str) -> tuple[str, str] | None:
    """One color, or two for a blend: the owner says "purple and cyan" and means both."""
    value = p.p.get(key)
    if value is None:
        return None
    parts = value if isinstance(value, list) else None
    if isinstance(value, str):
        parts = [v for v in _TWO_COLORS.split(value.strip()) if v]
    if not parts or len(parts) > 2:
        raise RecipeError(
            f'{key} must be one or two CSS colors, like #8ad8ff or "purple and cyan".'
        )
    for part in parts:
        if not isinstance(part, str) or not _COLOR.match(part.strip()):
            raise RecipeError(
                f'{key} must be one or two CSS colors, like #8ad8ff or "purple and cyan".'
            )
    first, last = parts[0].strip(), parts[-1].strip()
    return first, last


# ---------------------------------------------------------------------------------------------
# Time grids


def _grid(track: dict[str, Any] | None, cut_on: str, length: float) -> list[float]:
    """Cut points for `cut_on`, carried past the analysis' last one at its last spacing so a
    video longer than its track still cuts in time."""
    if track is None or cut_on == "even":
        return []
    times = _floats(track.get("beats" if cut_on == "beat" else "downbeats"))
    if cut_on == "4bars":
        times = times[::4]
    times = sorted(t for t in times if t >= 0)
    if len(times) < 2:
        return []
    step = times[-1] - times[-2]
    if step > 0.05:
        while times[-1] + step < length:
            times.append(times[-1] + step)
    return times


def _shares(length: float, caps: Sequence[float]) -> list[float]:
    """Each shot's share of `length`: equal, except that a shot capped below its share (a clip
    shorter than it) gets its cap and the others split what it leaves."""
    shares = [0.0] * len(caps)
    free = list(range(len(caps)))
    left = length
    while free:
        even = left / len(free)
        over = [i for i in free if caps[i] < even]
        if not over:
            for i in free:
                shares[i] = even
            break
        for i in over:
            shares[i] = caps[i]
            left -= caps[i]
            free.remove(i)
    return shares


def _cuts(
    count: int,
    length: float,
    grid: list[float],
    min_len: float,
    caps: Sequence[float] | None = None,
) -> list[float]:
    """Each shot's start: its share of what is left, moved to the nearest grid point that keeps
    every shot at least `min_len` long and no longer than its cap."""
    caps = list(caps) if caps is not None else [math.inf] * count
    shares = _shares(length, caps)
    starts = [0.0]
    for i in range(1, count):
        prev = starts[-1]
        ideal = prev + (length - prev) * shares[i - 1] / (sum(shares[i - 1 :]) or 1.0)
        lo = max(prev + min_len, length - sum(caps[i:]))
        hi = min(length - min_len * (count - i), prev + caps[i - 1])
        if lo > hi:
            lo = hi = min(max(ideal, prev + min_len), length - min_len * (count - i))
        near = [g for g in grid if lo <= g <= hi]
        starts.append(min(near, key=lambda g: abs(g - ideal)) if near else min(max(ideal, lo), hi))
    return [_r(s) for s in starts]


def _cut_on(p: _Params, track: dict[str, Any] | None) -> str:
    default = "bar" if _bars_ok(track) else "even"
    cut_on = p.choice("cut_on", ("bar", "beat", "4bars", "even"), default)
    if cut_on != "even":
        key = "beats" if cut_on == "beat" else "downbeats"
        if track is None or len(_floats(track.get(key))) < 2:
            raise RecipeError(
                f"cut_on {cut_on} needs a track with {key}; gather one, or use cut_on even."
            )
    return cut_on


# ---------------------------------------------------------------------------------------------
# Audio


def _audio(
    assets: _Assets, length: float, *, narration: bool, asked: bool = False
) -> tuple[str, list[tuple[float, float]]]:
    """The `<audio>` elements: the track from 0, faded when the video stops before it does,
    and each narration line, which plays whole at its start (`_spoken`). The levels, the
    ducking under each line and the limiter are the mix's, written at build time
    (`video.mix`), so the track plays at unity here."""
    parts: list[str] = []
    spoken: list[tuple[float, float]] = []
    if narration:
        for i, line, start, dur in _spoken(assets, length, asked=asked):
            spoken.append((start, dur))
            text = line.get("text") if isinstance(line.get("text"), str) else ""
            parts.append(
                f'<audio id="n{i + 1}" src="assets/{_esc(line["name"])}" data-scene="narration"'
                f' data-asset="{_esc(line["name"])}" data-text="{_esc(str(text)[:MAX_TEXT])}"'
                f' data-start="{_num(start)}" data-duration="{_num(dur)}" data-volume="1"'
                ' data-audio-group="voiceover"></audio>'
            )
    track = assets.track
    if track is not None:
        songs = _songs(track, assets.more_tracks)
        parts.insert(0, _track_tags([(n, s or length) for n, s in songs], length))
    return "".join(parts), spoken


def _track_tags(songs: list[tuple[str, float]], length: float) -> str:
    """The track from 0 s, then each song after it, back to back and round again for as long
    as the video outruns them, the last play faded when the video stops before it does. The
    mix overlaps each join with the play before inside the music, past both songs' fades
    (`video.mix._crossfade`), so a join never dips through a fade-out and a fade-in."""
    tags: list[str] = []
    at, n = 0.0, 0
    while at < length - 0.05 and n < MAX_REPEATS:
        name, track_s = songs[n % len(songs)]
        plays = min(length - at, track_s)
        last = at + track_s >= length - 0.05 or n + 1 == MAX_REPEATS
        fade = (
            f' data-fade-out="{_num(min(AUDIO_FADE_S, plays / 4))}"'
            if last and track_s > plays + 0.05
            else ""
        )
        tags.append(
            f'<audio id="{"track" if n == 0 else f"track{n + 1}"}" src="assets/{_esc(name)}"'
            f' data-scene="track" data-asset="{_esc(name)}" data-start="{_num(at)}"'
            f' data-duration="{_num(plays)}" data-volume="1"{fade}></audio>'
        )
        at, n = _r(at + plays), n + 1
    return "".join(tags)


def with_track(page: str, manifest: dict[str, Any] | None) -> tuple[str, bool]:
    """The page with the chat's track added from 0 s when it plays no audio of its own.

    A hand-written page that forgets its `<audio>` renders silent although the owner gave a
    track (it happened on the box: a song video came out mute), and a silent music video is
    never what was asked. A page that plays any audio, or names the track at all, is left as
    written, so one that wants silence or its own mix keeps it."""
    track = (manifest or {}).get("track")
    if not isinstance(track, dict) or not isinstance(track.get("name"), str):
        return page, False
    name = track["name"]
    if re.search(r"<audio\b", page, re.IGNORECASE) or f"assets/{name}" in page:
        return page, False
    root = page_root.find_root(page)
    if root is None:
        return page, False
    track_s = _track_s(track)
    length = root.seconds() or track_s
    if length <= 0:
        return page, False
    songs = _songs(track, (manifest or {}).get("more_tracks"))
    audio = _track_tags([(n, s or length) for n, s in songs], length)
    return page[: root.end] + audio + page[root.end :], True


def _narration_flag(p: _Params, assets: _Assets) -> bool:
    on = p.flag("narration", bool(assets.narration))
    if on and not assets.narration:
        raise RecipeError("narration is on but the manifest has no narration lines.")
    return on


# ---------------------------------------------------------------------------------------------
# The page shell

_SHELL = Template(
    """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=$w, height=$h">
<script src="vendor/gsap.min.js"></script>
<style>
html,body{margin:0;background:#000}
#root{position:relative;width:${w}px;height:${h}px;overflow:hidden;background:$bg;color:#fff;
font-family:$sans}
.clip,.shot,.f,.k{position:absolute;inset:0}
.clip,.shot{overflow:hidden}
.k img,.k video{position:absolute;left:0;top:0;width:100%;height:100%;object-fit:cover}
#fin{position:absolute;inset:0;background:#000;opacity:0;pointer-events:none}
$css
</style>
</head><body>
<div id="root" data-composition-id="main" data-recipe="$recipe" data-start="0"
 data-duration="$dur" data-width="$w" data-height="$h">
$body
<div id="fin"></div>
</div>
<script>
window.__timelines=window.__timelines||{};
const tl=gsap.timeline({paused:true}),D=$dur,A=window.JBAudio||null;
$js
tl.fromTo('#fin',{opacity:0},{opacity:1,duration:$fin,ease:'power1.in'},D-$fin);
tl.to({},{duration:D},0);
window.__timelines.main=tl;
</script>
</body></html>
"""
)


def _shell(
    recipe: str, f: _Frame, dur: float, *, css: str, body: str, js: str, bg: str = "#000"
) -> str:
    return _SHELL.substitute(
        w=f.w,
        h=f.h,
        bg=bg,
        sans=SANS,
        css=css,
        recipe=recipe,
        dur=_num(dur),
        body=body,
        js=js,
        fin=_num(min(1.2, dur * 0.1)),
    )


def _px(x: float) -> str:
    return f"{x:.1f}px"


# Captions and titles share one look: white type lifted off any photo by a soft shadow and a
# scrim, which reads on snow as well as on night.
def _type_css(f: _Frame) -> str:
    u = f.u
    return (
        f".cap{{position:absolute;left:8%;right:8%;bottom:{_px(7 * u)};text-align:center;"
        f"font-weight:600;font-size:{_px(4.2 * u)};line-height:1.28;text-wrap:balance;"
        f"text-shadow:0 {_px(0.2 * u)} {_px(0.4 * u)} rgba(0,0,0,.75),0 0 {_px(2.4 * u)} "
        "rgba(0,0,0,.55)}"
        ".scrim{position:absolute;left:0;right:0;bottom:0;height:42%;"
        "background:linear-gradient(to bottom,rgba(0,0,0,0),rgba(0,0,0,.6))}"
        ".tw{position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;"
        "justify-content:center;background:radial-gradient(ellipse at center,"
        "rgba(0,0,0,.5),rgba(0,0,0,0) 70%)}"
        f".tw h1{{margin:0;max-width:84%;text-align:center;font-family:{SERIF};font-weight:600;"
        f"font-size:{_px(8.4 * u)};line-height:1.1;letter-spacing:.01em;text-wrap:balance;"
        f"text-shadow:0 {_px(0.3 * u)} {_px(3 * u)} rgba(0,0,0,.6)}}"
        f".tw i{{display:block;width:{_px(12 * u)};height:{_px(0.32 * u)};margin-top:"
        f"{_px(2.6 * u)};background:#fff;opacity:.85}}"
    )


def _title_block(title: str, length: float) -> tuple[str, str]:
    """The opening title over the first shot: rises in, holds, and fades before 3 s."""
    if not title:
        return "", ""
    dur = _r(min(TITLE_S, length))
    out = _r(max(0.9, dur - 0.6))
    body = (
        f'<div id="ttl" class="clip" data-scene="title" data-text="{_esc(title)}" '
        f'data-start="0" data-duration="{_num(dur)}"><div class="tw"><h1>{_esc(title)}</h1>'
        "<i></i></div></div>"
    )
    js = (
        "tl.fromTo('#ttl h1',{opacity:0,y:30},{opacity:1,y:0,duration:1,ease:'power3.out'},.2);"
        "tl.fromTo('#ttl i',{scaleX:0},{scaleX:1,duration:.9,ease:'power3.inOut'},.5);"
        f"tl.to('#ttl .tw',{{opacity:0,duration:.6,ease:'power1.in'}},{_num(out)});"
    )
    return body, js


# ---------------------------------------------------------------------------------------------
# Slideshow and parallax


def _order(p: _Params, assets: _Assets, *, clips_ok: bool) -> list[str]:
    known = dict(assets.pictures)
    if clips_ok:
        known.update(assets.clips)
    value = p.p.get("order")
    if value is None:
        order = list(assets.pictures) + (list(assets.clips) if clips_ok else [])
    else:
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise RecipeError("order must be a list of manifest names like p1.jpg.")
        order = [str(v) for v in value]
        missing = [n for n in order if n not in known]
        if missing:
            raise RecipeError(
                f"order names {', '.join(missing[:4])}, which the manifest does not have; "
                f"it has {', '.join(list(known)[:8]) or 'nothing'}."
            )
        if len(set(order)) != len(order):
            raise RecipeError("order names a picture twice; each one is shown once.")
    if not order:
        raise RecipeError(f"{p.recipe} needs pictures; gather them with video_assets first.")
    return order


def _captions(p: _Params, order: list[str]) -> list[str]:
    value = p.p.get("captions")
    if value is None:
        return [""] * len(order)
    if isinstance(value, list):
        if len(value) > len(order):
            raise RecipeError(
                f"captions has {len(value)} entries for {len(order)} shots; one per shot at most."
            )
        out: list[str] = []
        for v in value:
            if v is not None and not isinstance(v, str):
                raise RecipeError("each caption must be text or null.")
            out.append(" ".join((v or "").split()))
        out += [""] * (len(order) - len(out))
    elif isinstance(value, dict):
        stray = [k for k in value if k not in order]
        if stray:
            raise RecipeError(f"captions names {', '.join(stray[:4])}, which is not in the order.")
        out = []
        for name in order:
            v = value.get(name)
            if v is not None and not isinstance(v, str):
                raise RecipeError("each caption must be text or null.")
            out.append(" ".join((v or "").split()))
    else:
        raise RecipeError("captions must be a list aligned with order, or {name: text}.")
    for c in out:
        if len(c) > MAX_TEXT:
            raise RecipeError(f"a caption is over {MAX_TEXT} characters; shorten it.")
    return out


@dataclass(frozen=True)
class _Shots:
    starts: list[float]
    ends: list[float]
    xf: float
    asked: bool


_TOP_XF = {"cut": 0.0, "crossfade": 1.0, "zoom": 0.8, "push": 0.7}


def _shots(
    p: _Params,
    assets: _Assets,
    order: list[str],
    transition: str,
    *,
    narration: bool,
    blend: float | None = None,
) -> tuple[float, _Shots]:
    count = len(order)
    length, asked = _length(p, assets, DEFAULT_S, narration=narration, songs=True)
    need = count * MIN_SHOT_S
    if need > length:
        if asked:
            raise RecipeError(
                f"{count} pictures need at least {need:g} s at {MIN_SHOT_S:g} s each; "
                "give more seconds or fewer pictures."
            )
        length = _r(need)
    top = _TOP_XF[transition] if blend is None else blend
    # A clip's shot is no longer than the clip, counting half a blend on each side that has
    # one (a shot shows from half a blend before its cut to half a blend after the next), so
    # it never holds a frozen last frame. The first and last shots blend on one side only.
    caps = [
        max(MIN_SHOT_S, _clip_s(assets.clips[n]) - top / 2 * ((i > 0) + (i < count - 1)))
        if n in assets.clips
        else math.inf
        for i, n in enumerate(order)
    ]
    if sum(caps) < length:
        total = sum(caps)
        if asked:
            raise RecipeError(
                f"The clips run {total:.1f} s in all, short of seconds={length:g}; add "
                "pictures, give fewer seconds, or leave seconds out."
            )
        if total < MIN_SECONDS - 0.05:
            raise RecipeError(
                f"The clips run {total:.1f} s in all, and a video runs at least "
                f"{MIN_SECONDS:g} s; add pictures or a longer clip."
            )
        need = _narration_span(assets) if narration else 0.0
        if need > total + 0.01:
            raise RecipeError(
                f"The clips run {total:.1f} s in all, too short for the narration's "
                f"{need:.1f} s; add pictures, use fewer or shorter lines, or narration=false."
            )
        length = _r(total)
    cut_on = _cut_on(p, assets.track)
    starts = _cuts(count, length, _grid(assets.track, cut_on, length), MIN_SHOT_S, caps)
    shortest = min([b - a for a, b in zip(starts, [*starts[1:], length], strict=True)])
    if blend is not None and blend > 0.5 * shortest:
        raise RecipeError(
            f"crossfade_s {blend:g} is over half the shortest shot ({shortest:.1f} s); give "
            "more seconds, fewer pictures, cut_on 4bars or even, or a shorter crossfade_s (a short "
            "clip cannot hold a long one)."
        )
    xf = (
        _r(blend)
        if blend is not None
        else (_r(max(0.12, min(top, 0.35 * shortest))) if top else 0.0)
    )
    # The transition is centered on the cut, so the music's bar lands mid-blend.
    clip_starts = [0.0] + [_r(max(0.0, s - xf / 2)) for s in starts[1:]]
    ends = [_r(min(length, s + xf)) for s in clip_starts[1:]] + [length]
    return length, _Shots(clip_starts, ends, xf, asked)


def _clip_s(entry: dict[str, Any]) -> float:
    d = entry.get("duration_s")
    return float(d) if _finite(d) and d > 0 else math.inf


def _ken_burns(i: int, motion: str, rng: _Lcg) -> list[float] | None:
    """(scale, xPercent, yPercent) from and to, alternating in and out, panning no further
    than the zoom leaves room for so an edge never shows. `pan` holds one scale and only
    slides, all one way, for music a zoom would fight: a long dissolve between two pictures
    sliding opposite ways reads as a ghost, while one direction reads as one camera move."""
    if motion == "none":
        return None
    if motion == "pan":
        room = (PAN_SCALE - 1) / 2 * 100 * 0.9
        dx = room
        dy = rng.between(-0.15, 0.15) * room
        return [_r(PAN_SCALE), _r(-dx), _r(-dy), _r(PAN_SCALE), _r(dx), _r(dy)]
    lo, hi = (1.04, 1.12) if motion == "gentle" else (1.08, 1.24)
    s0, s1 = (lo, hi) if i % 2 == 0 else (hi, lo)
    room = (lo - 1) / 2 * 100 * 0.9
    angle = rng.between(0, 2 * math.pi)
    dx, dy = math.cos(angle) * room, math.sin(angle) * room * 0.6
    return [_r(s0), _r(-dx), _r(-dy), _r(s1), _r(dx), _r(dy)]


def _object_position(f: _Frame, entry: dict[str, Any]) -> str:
    # A portrait photo cropped into a wide frame keeps its upper part, where faces usually are.
    w, h = entry.get("width"), entry.get("height")
    if isinstance(w, int | float) and isinstance(h, int | float) and h > w and not f.portrait:
        return ' style="object-position:50% 30%"'
    return ""


_SHOW_JS = """const X=$xf,T='$transition',S=$shots,Z=$zoom,st=document.getElementById('stage');
S.forEach((s,i)=>{const q='#s'+i,f=q+' .f';
if(s[4]>=0){if(s[0]>0){gsap.set(q,{autoAlpha:0});tl.set(q,{autoAlpha:1},s[0]);}
if(s[4]<D)tl.set(q,{autoAlpha:0},s[4]);}
if(i===0)tl.fromTo(f,{opacity:0},{opacity:1,duration:.8,ease:'power1.out'},0);
else if(T==='crossfade')tl.fromTo(f,{opacity:0},{opacity:1,duration:X,ease:'power1.inOut'},s[0]);
else if(T==='zoom')tl.fromTo(f,{opacity:0,scale:1.14},{opacity:1,scale:1,duration:X,
ease:'power2.out'},s[0]);
else if(T==='push'){tl.fromTo(f,{xPercent:100},{xPercent:0,duration:X,ease:'power3.inOut'},s[0]);
tl.fromTo('#s'+(i-1)+' .f',{xPercent:0},{xPercent:-30,duration:X,ease:'power3.inOut',
immediateRender:false},s[0]);}
$layers
if(s[3]>=0)tl.fromTo(q+' .cap',{opacity:0,y:$capy},{opacity:1,y:0,duration:.7,
ease:'power2.out'},s[0]+s[3]);});
if($pulse&&A&&A.beats.length)tl.eventCallback('onUpdate',()=>{
const p=Math.exp(-5*A.beatPhase(tl.time()));
st.style.transform='scale('+(1+.014*p).toFixed(4)+')';});
"""

_KB_JS = (
    "if(s[2])tl.fromTo(q+' .k',{scale:s[2][0],xPercent:s[2][1],yPercent:s[2][2]},"
    "{scale:s[2][3],xPercent:s[2][4],yPercent:s[2][5],duration:s[1],ease:'sine.inOut'},s[0]);"
)

# Depth: the blurred back layer drifts a little, the framed picture more, the dust most, all
# the same way, which is how near things move past a moving camera.
_PARALLAX_JS = (
    "const d=s[2];tl.fromTo(q+' .bk',{scale:1.2,xPercent:d*1.5},{scale:1.2+.08*Z,"
    "xPercent:-d*1.5,duration:s[1],ease:'sine.inOut'},s[0]);"
    "tl.fromTo(q+' .fg',{scale:1,xPercent:d*4.5,yPercent:d*.6},{scale:1+.07*Z,xPercent:-d*4.5,"
    "yPercent:-d*.6,duration:s[1],ease:'sine.inOut'},s[0]);"
)


def _slideshow(
    recipe: str, params: dict[str, object], assets: _Assets, f: _Frame
) -> tuple[str, float]:
    parallax = recipe == "parallax"
    allowed = ["order", "transition", "cut_on", "motion", "captions", "title", "narration"]
    allowed += ["beat_pulse", "seconds", "crossfade_s"] + ([] if parallax else ["fit"])
    p = _Params(recipe, params, allowed)
    order = _order(p, assets, clips_ok=not parallax)
    transition = p.choice("transition", ("crossfade", "cut", "push", "zoom"), "crossfade")
    motion = p.choice("motion", ("none", "gentle", "strong", "pan"), "gentle")
    fit = "cover" if parallax else p.choice("fit", ("cover", "contain"), "cover")
    captions = _captions(p, order)
    title = p.text("title", limit=MAX_TITLE)
    pulse = p.flag("beat_pulse", False)
    blend = p.number("crossfade_s", MIN_BLEND_S, MAX_BLEND_S)
    if blend is not None and transition == "cut":
        raise RecipeError("crossfade_s needs a blend; leave it out for transition cut.")
    narration = _narration_flag(p, assets)
    length, shots = _shots(p, assets, order, transition, narration=narration, blend=blend)

    rng = _Lcg(len(order) * 7919 + int(length * 10))
    u = f.u
    body: list[str] = ['<div id="stage" style="position:absolute;inset:0">']
    data: list[list[Any]] = []
    for i, name in enumerate(order):
        start, end = shots.starts[i], shots.ends[i]
        dur = _r(end - start)
        cap = captions[i]
        cap_at = -1.0
        if cap:
            cap_at = _r(min(max(0.5, shots.xf), dur * 0.3))
            if i == 0 and title:
                cap_at = _r(min(TITLE_S + 0.2, dur * 0.6))
        is_clip = name in assets.clips
        src = f"assets/{_esc(name)}"
        text_attr = f' data-text="{_esc(cap)}"' if cap else ""
        if is_clip:
            # HyperFrames times a <video> by its own data-start and never by a timed wrapper's,
            # so the video carries the shot's window and its wrapper stays untimed. Nothing
            # then hides the wrapper's scrim and caption outside that window, so the script
            # does, from the end it is given (the shot's fifth number): hidden up front by
            # gsap.set, since a timeline set at 0 does not render at frame 0.
            dur = _r(min(dur, _clip_s(assets.clips[name])))
            media = (
                f'<video id="v{i}" src="{src}" muted playsinline data-scene="clip" '
                f'data-asset="{_esc(name)}"{text_attr} data-start="{_num(start)}" '
                f'data-duration="{_num(dur)}" data-media-start="0"></video>'
            )
            layers, motion_data = f'<div class="k">{media}</div>', None
        elif parallax:
            layers = (
                f'<div class="k bk">{_blurred(src)}</div>'
                f'<div class="k fg">{_framed(f, assets.pictures[name], src)}</div>'
            )
            motion_data = 0.0 if motion == "none" else (1.0 if i % 2 == 0 else -1.0)
            if motion == "strong":
                motion_data *= 1.6
        else:
            pos = _object_position(f, assets.pictures[name])
            inner = (
                f'{_blurred(src)}<img src="{src}" class="c">'
                if fit == "contain"
                else f'<img src="{src}"{pos}>'
            )
            layers = f'<div class="k">{inner}</div>'
            motion_data = _ken_burns(i, motion, rng)
        cap_html = f'<div class="scrim"></div><div class="cap">{_esc(cap)}</div>' if cap else ""
        if is_clip:
            body.append(
                f'<div id="s{i}" class="shot"><div class="f">{layers}{cap_html}</div></div>'
            )
        else:
            body.append(
                f'<div id="s{i}" class="clip" data-scene="picture" data-asset="{_esc(name)}"'
                f'{text_attr} data-start="{_num(start)}" data-duration="{_num(dur)}">'
                f'<div class="f">{layers}{cap_html}</div></div>'
            )
        data.append([start, dur, motion_data or 0, cap_at, _r(start + dur) if is_clip else -1])
    body.append("</div>")
    title_html, title_js = _title_block(title, length)
    audio, _ = _audio(assets, length, narration=narration, asked=shots.asked)
    css = _type_css(f) + (
        ".k .b{position:absolute;inset:0;background:center/cover;transform:scale(1.15);"
        f"filter:blur({_px(2.4 * u)}) brightness(.5)}}"
        ".k img.c{object-fit:contain}"
    )
    if parallax:
        css += (
            ".fg img{position:absolute;object-fit:cover;"
            f"box-shadow:0 {_px(1.6 * u)} {_px(5 * u)} rgba(0,0,0,.6);"
            f"border-radius:{_px(0.5 * u)}}}"
            f".dust{{position:absolute;border-radius:50%;background:radial-gradient("
            "circle,rgba(255,255,255,.55),rgba(255,255,255,0) 70%)}"
        )
        dust_html, dust_js = _dust(f, length, rng)
        body.append(dust_html)
    else:
        dust_js = ""
    js = (
        Template(_SHOW_JS).substitute(
            xf=_num(shots.xf),
            transition=transition,
            shots=_js(data),
            layers=_PARALLAX_JS if parallax else _KB_JS,
            capy=_num(1.6 * u),
            pulse="true" if pulse else "false",
            zoom="0" if motion == "pan" else "1",
        )
        + title_js
        + dust_js
    )
    page = _shell(recipe, f, length, css=css, body="\n".join(body) + title_html + audio, js=js)
    return page, length


def _blurred(src: str) -> str:
    # A CSS background, not a second <img>: HyperFrames reads two <img> of one file at one
    # time as the same media discovered twice.
    return f'<div class="b" style="background-image:url({src})"></div>'


def _framed(f: _Frame, entry: dict[str, Any], src: str) -> str:
    """The parallax foreground: the whole picture, framed at 80% of the frame, sized from the
    manifest so its shadow hugs the picture rather than a letterbox."""
    w, h = entry.get("width"), entry.get("height")
    aspect = w / h if isinstance(w, int | float) and isinstance(h, int | float) and h > 0 else 1.5
    box_w, box_h = f.w * 0.8, f.h * 0.8
    pw, ph = (box_w, box_w / aspect) if box_w / aspect <= box_h else (box_h * aspect, box_h)
    left, top = (f.w - pw) / 2, (f.h - ph) / 2
    return (
        f'<img src="{src}" style="left:{left:.0f}px;top:{top:.0f}px;width:{pw:.0f}px;'
        f'height:{ph:.0f}px">'
    )


def _dust(f: _Frame, length: float, rng: _Lcg) -> tuple[str, str]:
    dots: list[str] = []
    moves: list[list[float]] = []
    for i in range(14):
        size = rng.between(0.8, 3.2) * f.u
        x, y = rng.between(0, f.w), rng.between(0, f.h)
        alpha = rng.between(0.15, 0.45)
        dots.append(
            f'<i id="d{i}" class="dust" style="left:{x:.0f}px;top:{y:.0f}px;width:{size:.0f}px;'
            f'height:{size:.0f}px;opacity:{alpha:.2f}"></i>'
        )
        moves.append([_r(rng.between(-0.12, 0.12) * f.w), _r(rng.between(-0.05, 0.05) * f.h)])
    body = (
        f'<div id="dl" class="clip" data-start="0" data-duration="{_num(length)}">'
        + "".join(dots)
        + "</div>"
    )
    js = (
        f"{_js(moves)}.forEach((m,i)=>tl.fromTo('#d'+i,{{x:0,y:0}},{{x:m[0],y:m[1],"
        "duration:D,ease:'none'},0));"
    )
    return body, js


# ---------------------------------------------------------------------------------------------
# Title card

_TITLE_STYLES = ("clean", "bold", "cinematic")


def _background(
    kind: str, value: str, assets: _Assets, f: _Frame, length: float, *, dim: float = 0.55
) -> tuple[str, str, str]:
    """(body, js, root background) for a picture or color background with a slow push-in."""
    if kind == "picture":
        pos = _object_position(f, assets.pictures[value])
        body = (
            f'<div id="bg" class="clip" data-scene="background" data-asset="{_esc(value)}" '
            f'data-start="0" data-duration="{_num(length)}"><div class="k" id="bgp">'
            f'<div class="k" id="bgk"><img src="assets/{_esc(value)}"{pos} '
            f'style="filter:brightness({dim})"></div></div></div>'
        )
        js = (
            "tl.fromTo('#bgk',{scale:1.04},{scale:1.14,duration:D,ease:'sine.inOut'},0);"
            "tl.fromTo('#bg .k img',{opacity:0},{opacity:1,duration:1,ease:'power1.out'},0);"
        )
        return body, js, "#000"
    if kind == "color":
        return "", "", _esc(value)
    return "", "", "radial-gradient(ellipse at 50% 40%,#1d2634 0%,#0b0e14 60%,#050608 100%)"


def _title_card(params: dict[str, object], assets: _Assets, f: _Frame) -> tuple[str, float]:
    p = _Params("title_card", params, ["title", "subtitle", "background", "style", "seconds"])
    title = p.text("title", limit=MAX_TITLE, required=True)
    subtitle = p.text("subtitle", limit=MAX_TEXT)
    style = p.choice("style", _TITLE_STYLES, "clean")
    kind, value = _color_or_picture(p, "background", assets)
    length, _ = _length(p, assets, TITLE_CARD_S)
    u = f.u
    bg_body, bg_js, root_bg = _background(kind, value, assets, f, length, dim=0.5)
    words = "".join(f'<span class="w">{_esc(w)}</span> ' for w in title.split()).strip()
    sub = f'<p id="sub">{_esc(subtitle)}</p>' if subtitle else ""
    fam, weight, size, track = {
        "clean": (SANS, 600, 8.0, "-.005em"),
        "bold": (SANS, 800, 11.0, "-.02em"),
        "cinematic": (SERIF, 500, 7.4, ".14em"),
    }[style]
    upper = "text-transform:uppercase;" if style != "clean" else ""
    css = (
        "#card{position:absolute;inset:0;display:flex;flex-direction:column;"
        "align-items:center;justify-content:center;text-align:center}"
        f"#card h1{{margin:0;max-width:86%;font-family:{fam};font-weight:{weight};"
        f"font-size:{_px(size * u)};line-height:1.08;letter-spacing:{track};{upper}"
        f"text-wrap:balance;text-shadow:0 {_px(0.4 * u)} {_px(4 * u)} rgba(0,0,0,.55)}}"
        ".w{display:inline-block}"
        f"#rule{{width:{_px(10 * u)};height:{_px(0.35 * u)};margin:{_px(3 * u)} 0;"
        f"background:{'#ffcf5a' if style == 'bold' else '#fff'};opacity:.9}}"
        f"#sub{{margin:0;max-width:76%;font-family:{fam};font-weight:400;"
        f"font-size:{_px(3.2 * u)};letter-spacing:.18em;text-transform:uppercase;opacity:.82;"
        f"text-wrap:balance;text-shadow:0 {_px(0.2 * u)} {_px(1.6 * u)} rgba(0,0,0,.6)}}"
        f".lb{{position:absolute;left:0;right:0;height:{_px(f.h * 0.11)};background:#000}}"
    )
    bars = (
        '<div class="lb" id="lbt" style="top:0"></div><div class="lb" id="lbb" style="bottom:0">'
        "</div>"
        if style == "cinematic"
        else ""
    )
    body = (
        bg_body + f'<div id="tc" class="clip" data-scene="title" data-text="{_esc(title)}" '
        f'data-start="0" data-duration="{_num(length)}"><div id="card"><h1>{words}</h1>'
        f'<div id="rule"></div>{sub}</div>{bars}</div>'
    )
    hold = _r(max(2.0, length - 1.4))
    if style == "bold":
        intro = (
            "tl.fromTo('#card .w',{opacity:0,y:60,scale:.9},{opacity:1,y:0,scale:1,"
            "duration:.6,ease:'back.out(1.6)',stagger:.09},.25);"
        )
    elif style == "cinematic":
        intro = (
            "tl.fromTo('#lbt',{yPercent:-100},{yPercent:0,duration:1.2,ease:'power2.out'},0);"
            "tl.fromTo('#lbb',{yPercent:100},{yPercent:0,duration:1.2,ease:'power2.out'},0);"
            "tl.fromTo('#card h1',{opacity:0,scale:1.06},{opacity:1,scale:1,duration:2.4,"
            "ease:'power2.out'},.5);"
        )
    else:
        intro = (
            "tl.fromTo('#card .w',{opacity:0,y:28},{opacity:1,y:0,duration:.9,"
            "ease:'power3.out',stagger:.06},.3);"
        )
    js = (
        bg_js
        + intro
        + "tl.fromTo('#rule',{scaleX:0},{scaleX:1,duration:1,ease:'power3.inOut'},.8);"
        + (
            "tl.fromTo('#sub',{opacity:0,y:16},{opacity:.82,y:0,duration:1,ease:'power2.out'},1.2);"
            if subtitle
            else ""
        )
        + f"tl.to('#card',{{opacity:0,y:-12,duration:.9,ease:'power1.in'}},{_num(hold)});"
    )
    audio, _ = _audio(assets, length, narration=False)
    return _shell("title_card", f, length, css=css, body=body + audio, js=js, bg=root_bg), length


# ---------------------------------------------------------------------------------------------
# Lyrics


def _lyric_lines(p: _Params) -> list[tuple[str, float | None]]:
    value = p.p.get("lines")
    if not isinstance(value, list) or not value:
        raise RecipeError(
            "lyrics needs lines: a list of strings, or of {text, at} with at in seconds."
        )
    if len(value) > MAX_LINES:
        raise RecipeError(f"lyrics takes at most {MAX_LINES} lines.")
    out: list[tuple[str, float | None]] = []
    for i, item in enumerate(value, 1):
        at: object = None
        if isinstance(item, dict):
            text, at = item.get("text"), item.get("at")
        else:
            text = item
        if not isinstance(text, str) or not text.strip():
            raise RecipeError(f"line {i} has no text.")
        text = " ".join(text.split())
        if len(text) > MAX_TEXT:
            raise RecipeError(f"line {i} is over {MAX_TEXT} characters; split it.")
        if at is not None and (not _finite(at) or at < 0):
            raise RecipeError(f"line {i}'s at must be a number of seconds.")
        out.append((text, float(at) if at is not None else None))
    return out


def _place_lines(
    lines: list[tuple[str, float | None]], length: float, grid: list[float]
) -> list[float]:
    """Each line's start: a timed line where it says; untimed ones spread between their
    neighbors and moved onto the nearest bar."""
    n = len(lines)
    starts: list[float | None] = [at for _, at in lines]
    prev_t = -1.0
    for i, at in enumerate(starts):
        if at is None:
            continue
        if at >= length:
            raise RecipeError(f"line {i + 1} is at {at:g} s, past the video's end at {length:g} s.")
        if at <= prev_t:
            raise RecipeError(f"line {i + 1}'s at is not after the line before it.")
        prev_t = at
    lead = min(1.0, length * 0.05)
    i = 0
    while i < n:
        if starts[i] is not None:
            i += 1
            continue
        j = i
        while j < n and starts[j] is None:
            j += 1
        left = starts[i - 1] if i > 0 else None
        right = starts[j] if j < n else length
        assert right is not None
        k = j - i
        if left is None:
            slots = [lead + (right - lead) * m / k for m in range(k)]
        else:
            slots = [left + (right - left) * m / (k + 1) for m in range(1, k + 1)]
        for m, ideal in enumerate(slots):
            starts[i + m] = ideal
        i = j
    placed = [s for s in starts if s is not None]
    gaps = [b - a for a, b in zip(placed, [*placed[1:], length], strict=True)]
    if min(gaps) < 0.8:
        raise RecipeError(
            f"{n} lines in {length:g} s leave under a second for some; give more seconds "
            "or timed lines."
        )
    if grid:
        for idx, (_, at) in enumerate(lines):
            if at is not None:
                continue
            lo = placed[idx - 1] + 0.8 if idx else 0.0
            hi = placed[idx + 1] - 0.8 if idx + 1 < n else length - 1.0
            near = [g for g in grid if lo <= g <= hi and abs(g - placed[idx]) <= 1.5 * gaps[idx]]
            if near:
                placed[idx] = min(near, key=lambda g: abs(g - placed[idx]))
    return [_r(s) for s in placed]


_LYRIC_STYLE = {
    "clean": (SANS, 700, 6.2, "center", "center", "none"),
    "bold": (SANS, 800, 8.0, "left", "flex-end", "uppercase"),
    "cinematic": (SERIF, 500, 5.4, "center", "flex-end", "none"),
}


def _lyrics(params: dict[str, object], assets: _Assets, f: _Frame) -> tuple[str, float]:
    p = _Params("lyrics", params, ["lines", "background", "style", "seconds"])
    lines = _lyric_lines(p)
    style = p.choice("style", _TITLE_STYLES, "clean")
    pictures = _lyric_backgrounds(p, assets)
    length, _ = _length(p, assets, DEFAULT_S)
    grid = _grid(assets.track, "bar", length) if _bars_ok(assets.track) else []
    starts = _place_lines(lines, length, grid)
    u = f.u
    fam, weight, size, align, justify, case = _LYRIC_STYLE[style]
    pad_b = 16 if style == "bold" else 14 if style == "cinematic" else 0
    css = (
        f".ly{{position:absolute;inset:0;display:flex;flex-direction:column;"
        f"justify-content:{justify};align-items:{'flex-start' if align == 'left' else 'center'};"
        f"padding:0 8% {pad_b}% 8%;box-sizing:border-box}}"
        f".ly p{{margin:0;max-width:{'78%' if align == 'left' else '88%'};text-align:{align};"
        f"font-family:{fam};font-weight:{weight};font-size:{_px(size * u)};line-height:1.18;"
        f"text-transform:{case};text-wrap:balance;text-shadow:0 {_px(0.3 * u)} "
        f"{_px(0.6 * u)} rgba(0,0,0,.6),0 0 {_px(3.2 * u)} rgba(0,0,0,.5)}}"
        ".w{display:inline-block}"
        ".blob{position:absolute;border-radius:50%}"
        f".lb{{position:absolute;left:0;right:0;height:{_px(f.h * 0.1)};background:#000}}"
        ".shade{position:absolute;inset:0;background:rgba(0,0,0,.42)}"
    )
    body: list[str] = []
    js: list[str] = []
    if pictures:
        kind_count = len(pictures)
        if kind_count * MIN_SHOT_S > length + 0.05:
            raise RecipeError(
                f"{kind_count} backgrounds need at least {kind_count * MIN_SHOT_S:g} s at "
                f"{MIN_SHOT_S:g} s each, longer than this {length:g} s video; use at most "
                f"{int(length // MIN_SHOT_S)}."
            )
        starts_bg = _cuts(kind_count, length, grid, MIN_SHOT_S) if kind_count > 1 else [0.0]
        xf = 1.2
        for i, name in enumerate(pictures):
            s = 0.0 if i == 0 else _r(max(0.0, starts_bg[i] - xf / 2))
            e = length if i == kind_count - 1 else _r(starts_bg[i + 1] + xf / 2)
            body.append(
                f'<div id="b{i}" class="clip" data-scene="background" data-asset="{_esc(name)}" '
                f'data-start="{_num(s)}" data-duration="{_num(e - s)}"><div class="f"><div '
                f'class="k"><img src="assets/{_esc(name)}"></div></div></div>'
            )
            js.append(
                f"tl.fromTo('#b{i} .f',{{opacity:0}},{{opacity:1,duration:{xf},"
                f"ease:'power1.inOut'}},{_num(s)});"
                f"tl.fromTo('#b{i} .k',{{scale:{1.04 if i % 2 else 1.12}}},"
                f"{{scale:{1.12 if i % 2 else 1.04},duration:{_num(e - s)},ease:'sine.inOut'}},"
                f"{_num(s)});"
            )
        body.append('<div class="shade"></div>')
    else:
        body.append(_blobs(f))
        js.append(_blobs_js(length))
    if style == "cinematic":
        body.append('<div class="lb" style="top:0"></div><div class="lb" style="bottom:0"></div>')
    timing: list[list[float]] = []
    body.append('<div id="lyr" style="position:absolute;inset:0">')
    for i, (text, _) in enumerate(lines):
        start = starts[i]
        nxt = starts[i + 1] if i + 1 < len(lines) else min(length, start + 6.0)
        end = _r(max(start + 0.6, nxt - 0.12))
        dur = _r(end - start)
        words = "".join(f'<span class="w">{_esc(w)}</span> ' for w in text.split()).strip()
        body.append(
            f'<div id="l{i}" class="clip" data-scene="line" data-text="{_esc(text)}" '
            f'data-start="{_num(start)}" data-duration="{_num(dur)}"><div class="ly">'
            f"<p>{words}</p></div></div>"
        )
        stagger = _r(min(0.09, dur * 0.35 / max(1, len(text.split()))))
        timing.append([start, dur, stagger])
    body.append("</div>")
    js.append(
        f"{_js(timing)}.forEach((l,i)=>{{const q='#l'+i;"
        f"tl.fromTo(q+' .w',{{opacity:0,y:{_num(2 * u)}}},{{opacity:1,y:0,duration:.5,"
        "ease:'power2.out',stagger:l[2]},l[0]);"
        f"if(l[1]>1)tl.to(q+' p',{{opacity:0,y:{_num(-1.4 * u)},duration:.3,ease:'power1.in'}},"
        "l[0]+l[1]-.3);});"
        "const ly=document.getElementById('lyr');"
        "if(A&&A.beats.length)tl.eventCallback('onUpdate',()=>{const t=tl.time();"
        "const p=Math.exp(-6*A.beatPhase(t));"
        "ly.style.transform='scale('+(1+.01*p).toFixed(4)+')';});"
    )
    audio, _ = _audio(assets, length, narration=False)
    page = _shell(
        "lyrics",
        f,
        length,
        css=css,
        body="\n".join(body) + audio,
        js="".join(js),
        bg="#07080c",
    )
    return page, length


def _lyric_backgrounds(p: _Params, assets: _Assets) -> list[str]:
    value = p.p.get("background")
    if value is None:
        return []
    names = value if isinstance(value, list) else [value]
    if all(isinstance(v, str) and v in assets.pictures for v in names) and names:
        return [str(v) for v in names]
    known = ", ".join(list(assets.pictures)[:6]) or "none gathered"
    raise RecipeError(f"background must name pictures in the manifest ({known}).")


def _blobs(f: _Frame) -> str:
    """Three soft color fields over a near-black ground: a moving background with no photo."""
    size = max(f.w, f.h) * 0.9
    colors = ("rgba(64,96,200,.55)", "rgba(150,60,170,.45)", "rgba(20,150,160,.4)")
    spots = ((0.15, 0.2), (0.75, 0.6), (0.45, 0.85))
    return "".join(
        f'<div id="o{i}" class="blob" style="left:{x * f.w - size / 2:.0f}px;'
        f"top:{y * f.h - size / 2:.0f}px;width:{size:.0f}px;height:{size:.0f}px;"
        f'background:radial-gradient(circle,{c},rgba(0,0,0,0) 62%)"></div>'
        for i, (c, (x, y)) in enumerate(zip(colors, spots, strict=True))
    )


def _blobs_js(length: float) -> str:
    out: list[str] = []
    for i, period in enumerate((17.0, 23.0, 29.0)):
        reps = max(0, math.floor(length / (period / 2)) - 1)
        dx, dy = ((14, -9), (-12, 10), (9, 12))[i]
        out.append(
            f"tl.fromTo('#o{i}',{{xPercent:0,yPercent:0}},{{xPercent:{dx},yPercent:{dy},"
            f"duration:{period / 2:g},ease:'sine.inOut',repeat:{reps},yoyo:true}},0);"
        )
    return "".join(out)


# ---------------------------------------------------------------------------------------------
# Spectrum

# Stateless smoothing: a peak held over the last few frames with an exponential release, then
# resampled from 16 bands to n bars with a cosine blend and a 3-tap blur across neighbors.
_SPECTRUM_JS = """const cv=document.getElementById('cv'),cx=cv.getContext('2d'),W=$w,H=$h,U=$u,
ST='$style',C1=$c1,C2=$c2,NB=$bars,bgp=document.getElementById('bgp');
function bands(t){const o=new Array(16).fill(0);if(!A)return o;
for(let k=0;k<9;k++){const b=A.bandsAt(t-k/30),d=Math.pow(.8,k);
for(let j=0;j<16;j++){const v=db(b[j])*d;if(v>o[j])o[j]=v;}}return o;}
function db(v){return Math.min(1,Math.max(0,1+20*Math.log10(Math.max(v,1e-6))/36));}
function bars(t,n){const b=bands(t),r=new Array(n);for(let i=0;i<n;i++){
const x=i/(n-1)*15,a=Math.floor(x),c=Math.min(15,a+1),m=(1-Math.cos((x-a)*Math.PI))/2;
r[i]=b[a]*(1-m)+b[c]*m;}const s=r.slice();for(let i=0;i<n;i++){
s[i]=.25*r[Math.max(0,i-1)]+.5*r[i]+.25*r[Math.min(n-1,i+1)];
s[i]=.03+.97*Math.pow(Math.min(1,s[i]),1.5);}return s;}
function grad(y0,y1){const g=cx.createLinearGradient(0,y0,0,y1);
g.addColorStop(0,C1);g.addColorStop(1,C2);return g;}
function draw(t){const lv=A?A.rmsAt(t):0,p=A&&A.beats.length?Math.exp(-5*A.beatPhase(t)):0;
cx.clearRect(0,0,W,H);cx.shadowColor=C1;cx.shadowBlur=U*(1.2+2.2*lv);
if(ST==='bars'){const v=bars(t,NB),x0=W*.1,bw=W*.8/NB,base=H*.66,mh=H*.42;
cx.fillStyle=grad(base-mh,base);for(let i=0;i<NB;i++){const hh=v[i]*mh;
cx.beginPath();cx.roundRect(x0+i*bw+bw*.18,base-hh,bw*.64,hh,bw*.32);cx.fill();}
cx.shadowBlur=0;cx.globalAlpha=.16;for(let i=0;i<NB;i++){const hh=v[i]*mh*.32;
cx.beginPath();cx.roundRect(x0+i*bw+bw*.18,base+U*.8,bw*.64,hh,bw*.32);cx.fill();}
cx.globalAlpha=1;}
else if(ST==='ring'){const v=bars(t,NB/2),r0=Math.min(W,H)*.2*(1+.04*p),cxx=W/2,cy=H/2,
rot=t*.08;cx.strokeStyle=C1;cx.lineCap='round';cx.lineWidth=2*Math.PI*r0/NB*.55;
for(let i=0;i<NB;i++){const k=i<NB/2?i:NB-1-i,a=rot+i/NB*2*Math.PI-Math.PI/2,
l=U*1.2+v[k]*Math.min(W,H)*.2,c=Math.cos(a),s=Math.sin(a);cx.beginPath();
cx.moveTo(cxx+c*(r0+U),cy+s*(r0+U));cx.lineTo(cxx+c*(r0+U+l),cy+s*(r0+U+l));cx.stroke();}
cx.shadowBlur=0;cx.globalAlpha=.1+.35*lv;cx.fillStyle=C2;cx.beginPath();
cx.arc(cxx,cy,r0*.92,0,2*Math.PI);cx.fill();cx.globalAlpha=1;}
else{const mid=H*.5,amp=H*.24*(.85+.25*p),v=bars(t,64);cx.lineCap='round';
[[1,0,1,C1],[1.6,2.1,.55,C2],[2.3,4.2,.32,C2]].forEach(([fq,ph,al,co])=>{
cx.globalAlpha=al;cx.strokeStyle=co;cx.lineWidth=U*(al===1?.45:.3);cx.beginPath();
for(let i=0;i<=240;i++){const x=i/240*W,k=i/240*63,a=Math.floor(k),b=Math.min(63,a+1),
e=v[a]+(v[b]-v[a])*(k-a),y=mid+Math.sin(i/240*Math.PI*6*fq+t*2.2*fq+ph)*e*amp*
Math.sin(Math.PI*i/240);if(i)cx.lineTo(x,y);else cx.moveTo(x,y);}cx.stroke();});
cx.globalAlpha=1;}
if(bgp)bgp.style.transform='scale('+(1+.015*p).toFixed(4)+')';}
draw(0);tl.eventCallback('onUpdate',()=>draw(tl.time()));
"""


def _spectrum(params: dict[str, object], assets: _Assets, f: _Frame) -> tuple[str, float]:
    p = _Params("spectrum", params, ["style", "background", "color", "title", "seconds"])
    if assets.track is None:
        raise RecipeError(
            "spectrum needs a track; gather one with video_assets audio=..., then try again."
        )
    style = p.choice("style", ("bars", "ring", "wave"), "bars")
    kind, value = _color_or_picture(p, "background", assets)
    color = _colors(p, "color")
    title = p.text("title", limit=MAX_TITLE)
    length, _ = _length(p, assets, DEFAULT_S, songs=True)
    u = f.u
    bg_body, bg_js, root_bg = _background(kind, value, assets, f, length, dim=0.42)
    c1, c2 = color or ("#8ad8ff", "#b48cff")
    css = (
        "#cv{position:absolute;left:0;top:0}"
        f"#st{{position:absolute;left:6%;bottom:{_px(6 * u)};max-width:70%;font-weight:700;"
        f"font-size:{_px(4.4 * u)};letter-spacing:.01em;text-shadow:0 {_px(0.2 * u)} "
        f"{_px(2 * u)} rgba(0,0,0,.6)}}"
        f"#st:after{{content:'';display:block;width:{_px(6 * u)};height:{_px(0.3 * u)};"
        f"margin-top:{_px(1.4 * u)};background:{_esc(c1)}}}"
    )
    title_html = f'<div id="st">{_esc(title)}</div>' if title else ""
    text_attr = f' data-text="{_esc(title)}"' if title else ""
    body = (
        bg_body + f'<div id="vz" class="clip" data-scene="spectrum"{text_attr} data-start="0" '
        f'data-duration="{_num(length)}"><canvas id="cv" width="{f.w}" height="{f.h}"></canvas>'
        f"{title_html}</div>"
    )
    js = (
        bg_js
        + Template(_SPECTRUM_JS).substitute(
            w=f.w,
            h=f.h,
            u=_num(u),
            style=style,
            c1=_js(c1),
            c2=_js(c2),
            bars=56 if style == "bars" else 120,
        )
        + (
            "tl.fromTo('#st',{opacity:0,y:20},{opacity:1,y:0,duration:1,ease:'power2.out'},.6);"
            if title
            else ""
        )
    )
    audio, _ = _audio(assets, length, narration=False)
    return _shell("spectrum", f, length, css=css, body=body + audio, js=js, bg=root_bg), length


# ---------------------------------------------------------------------------------------------
# Chart story


@dataclass(frozen=True)
class _Step:
    title: str
    labels: list[str]
    values: list[float]
    unit: str
    note: str


def _steps(p: _Params) -> list[_Step]:
    value = p.p.get("steps")
    if not isinstance(value, list) or not value:
        raise RecipeError(
            "chart_story needs steps: a list of {title, labels, values, unit?, note?}."
        )
    if len(value) > MAX_STEPS:
        raise RecipeError(f"chart_story takes at most {MAX_STEPS} steps.")
    out: list[_Step] = []
    for i, step in enumerate(value, 1):
        if not isinstance(step, dict):
            raise RecipeError(f"step {i} must be an object with title, labels and values.")
        stray = sorted(k for k in step if k not in ("title", "labels", "values", "unit", "note"))
        if stray:
            raise RecipeError(
                f"step {i} has {', '.join(stray)}; a step takes title, labels, values, unit, note."
            )
        labels, values = step.get("labels"), step.get("values")
        if not isinstance(labels, list) or not all(isinstance(x, str) for x in labels):
            raise RecipeError(f"step {i}'s labels must be a list of text.")
        if not isinstance(values, list) or not all(
            isinstance(x, int | float) and not isinstance(x, bool) for x in values
        ):
            raise RecipeError(f"step {i}'s values must be a list of numbers.")
        if not labels or len(labels) != len(values):
            raise RecipeError(f"step {i} needs one value per label.")
        if len(labels) > MAX_LABELS:
            raise RecipeError(f"step {i} has over {MAX_LABELS} bars; split it into two steps.")
        if any(float(v) < 0 for v in values) or not all(math.isfinite(float(v)) for v in values):
            raise RecipeError(f"step {i}'s values must be zero or more.")

        def field(key: str, limit: int, n: int = i, s: dict[str, Any] = step) -> str:
            v = s.get(key)
            if v is None:
                return ""
            if not isinstance(v, str) or len(v) > limit:
                raise RecipeError(f"step {n}'s {key} must be text of at most {limit} characters.")
            return " ".join(v.split())

        out.append(
            _Step(
                field("title", MAX_TITLE),
                [" ".join(str(x).split())[:40] for x in labels],
                [float(v) for v in values],
                field("unit", 12),
                field("note", MAX_TEXT),
            )
        )
    return out


def _fmt(v: float) -> str:
    return f"{v:,.0f}" if v == int(v) else f"{v:,.1f}"


_CHART_JS = """const CS=$steps;
function ease(x){x=Math.min(1,Math.max(0,x));return 1-Math.pow(1-x,3);}
function fmt(v,d){return v.toLocaleString('en-US',{minimumFractionDigits:d,
maximumFractionDigits:d});}
const R=CS.map((c,i)=>c[2].map((_,j)=>[document.getElementById('r'+i+'_'+j),
document.getElementById('v'+i+'_'+j)]));
const U=CS.map((_,i)=>document.querySelector('#c'+i+' svg').getAttribute('data-unit'));
function draw(t){CS.forEach((c,i)=>{if(t<c[0]-.1||t>c[0]+c[1]+.1)return;
c[2].forEach((b,j)=>{const p=ease((t-c[0]-.45-j*.09)/1.15),el=R[i][j];
el[0].setAttribute('width',Math.max(.01,b[0]*p).toFixed(2));
el[1].setAttribute('x',($lx+b[0]*p+$pad).toFixed(2));
el[1].textContent=fmt(b[1]*p,c[3])+U[i];});});}
CS.forEach((c,i)=>{const q='#c'+i;
tl.fromTo(q+' .f',{opacity:0},{opacity:1,duration:i?.6:.8,ease:'power1.inOut'},c[0]);
tl.fromTo(q+' h2',{opacity:0,y:24},{opacity:1,y:0,duration:.8,ease:'power3.out'},c[0]+.15);
tl.fromTo(q+' .nt',{opacity:0},{opacity:.85,duration:.8,ease:'power1.out'},c[0]+1.6);});
draw(0);tl.eventCallback('onUpdate',()=>draw(tl.time()));
"""


def _chart_story(params: dict[str, object], assets: _Assets, f: _Frame) -> tuple[str, float]:
    p = _Params("chart_story", params, ["steps", "seconds", "narration"])
    steps = _steps(p)
    narration = _narration_flag(p, assets)
    length, asked = _length(p, assets, CHART_STEP_S * len(steps), narration=narration)
    if length < len(steps) * 3.0:
        if asked:
            raise RecipeError(
                f"{len(steps)} steps need at least {len(steps) * 3:g} s; give more seconds."
            )
        length = _r(len(steps) * 3.0)
    grid = _grid(assets.track, "bar", length) if _bars_ok(assets.track) else []
    cuts = _cuts(len(steps), length, grid, 3.0)
    xf = 0.6
    u = f.u
    font = 2.7 * u
    cw = f.w * 0.84
    ch = f.h * (0.5 if f.portrait else 0.56)
    css = (
        "#bgc{position:absolute;inset:0;background:radial-gradient(ellipse at 30% 20%,"
        "#1c2433 0%,#0c0f16 65%)}"
        ".ch{position:absolute;inset:0;padding:0 8%;display:flex;flex-direction:column;"
        "justify-content:center}"
        f".ch h2{{margin:0 0 {_px(3.2 * u)};font-family:{SERIF};font-weight:600;"
        f"font-size:{_px(5.4 * u)};line-height:1.12;text-wrap:balance}}"
        f".ch svg text{{font-family:{SANS};font-size:{_px(font)};fill:#e8ecf3}}"
        ".ch svg .vl{font-weight:700}"
        f".nt{{margin-top:{_px(3 * u)};max-width:90%;font-size:{_px(3 * u)};line-height:1.35;"
        "color:#c9d2e0;text-wrap:pretty}"
    )
    body = ['<div id="bgc"></div>']
    data: list[list[Any]] = []
    longest = max(len(label) for s in steps for label in s.labels)
    lx = min(cw * 0.36, longest * font * 0.56 + font)
    pad = font * 0.6
    value_room = font * 5.5
    for i, s in enumerate(steps):
        start = 0.0 if i == 0 else _r(max(0.0, cuts[i] - xf / 2))
        end = length if i == len(steps) - 1 else _r(cuts[i + 1] + xf / 2)
        n = len(s.labels)
        row = min(ch / n, 9 * u)
        bar_h = row * 0.62
        top = max(s.values) or 1.0
        decimals = 0 if all(v == int(v) for v in s.values) else 1
        unit = s.unit if s.unit in ("%",) else (" " + s.unit if s.unit else "")
        rows: list[str] = []
        bars: list[list[float]] = []
        for j, (label, v) in enumerate(zip(s.labels, s.values, strict=True)):
            y = j * row
            w = (cw - lx - value_room) * v / top
            hot = v == top
            rows.append(
                f'<text x="{lx - pad:.1f}" y="{y + row / 2:.1f}" text-anchor="end" '
                f'dominant-baseline="middle">{_esc(label)}</text>'
                f'<rect id="r{i}_{j}" x="{lx:.1f}" y="{y + (row - bar_h) / 2:.1f}" width="0.01" '
                f'height="{bar_h:.1f}" rx="{bar_h * 0.18:.1f}" '
                f'fill="{"#ffc65c" if hot else "#6fa8ff"}" opacity="{1 if hot else 0.85}"/>'
                f'<text id="v{i}_{j}" class="vl" x="{lx + pad:.1f}" y="{y + row / 2:.1f}" '
                f'dominant-baseline="middle">0</text>'
            )
            bars.append([_r(w), v])
        svg_h = row * n
        note = f'<p class="nt">{_esc(s.note)}</p>' if s.note else ""
        body.append(
            f'<div id="c{i}" class="clip" data-scene="chart" data-text="{_esc(s.title)}" '
            f'data-start="{_num(start)}" data-duration="{_num(end - start)}"><div class="f">'
            f'<div class="ch"><h2>{_esc(s.title)}</h2><svg data-unit="{_esc(unit)}" '
            f'width="{cw:.0f}" height="{svg_h:.0f}" '
            f'viewBox="0 0 {cw:.0f} {svg_h:.0f}">{"".join(rows)}</svg>{note}</div></div></div>'
        )
        data.append([start, _r(end - start), bars, decimals])
    js = Template(_CHART_JS).substitute(steps=_js(data), lx=_num(lx), pad=_num(pad))
    audio, _ = _audio(assets, length, narration=narration, asked=asked)
    page = _shell(
        "chart_story", f, length, css=css, body="\n".join(body) + audio, js=js, bg="#0c0f16"
    )
    return page, length


# ---------------------------------------------------------------------------------------------
# Puppet: a full-frame talking character (PUPPETS_PLAN.md §4)


def _puppet(params: dict[str, object], assets: _Assets, f: _Frame) -> tuple[str, float]:
    p = _Params("puppet", params, ["puppet", "background", "title", "seconds"])
    names = {**assets.cast, **puppets.builtins()}
    key = params.get("puppet") or "tom"
    if not isinstance(key, str) or key not in names:
        raise RecipeError(puppets.unknown_puppet(key))
    if not assets.narration:
        raise RecipeError("puppet speaks the narration; gather narration lines first.")
    try:
        puppets.check_voice(names[key], assets.narration)
    except puppets.PresenterError as exc:
        raise RecipeError(str(exc)) from None
    title = p.text("title", limit=MAX_TITLE)
    kind, value = _color_or_picture(p, "background", assets)
    # Its length is the narration's own (plus the tail), or the track's, never a silent minute.
    length, asked = _length(p, assets, MIN_SECONDS, narration=True)
    bg_body, bg_js, root_bg = _background(kind, value, assets, f, length, dim=0.7)
    audio, _ = _audio(assets, length, narration=True, asked=asked)
    u = f.u
    css = (
        f"#stage{{position:absolute;left:0;right:0;top:auto;bottom:0;height:{78 if title else 92}%;"
        "display:flex;"
        "justify-content:center}#stage .pp{height:100%;aspect-ratio:0.85}"
        f"#ttl{{position:absolute;left:0;right:0;top:{_px(5 * u)};margin:0;text-align:center;"
        f"font-weight:700;font-size:{_px(5.4 * u)};text-shadow:0 {_px(0.3 * u)} {_px(2 * u)}"
        " rgba(0,0,0,.5)}"
    )
    puppet = names[key]
    body = (
        bg_body
        + f'<div id="stage" class="clip" data-scene="puppet" data-text="{_esc(puppet.name)}"'
        f' data-start="0" data-duration="{_num(length)}"><div class="pp">'
        + puppets.rig_for_page(puppet.rig, "pp1")
        + "</div></div>"
        + (
            f'<h1 id="ttl" data-scene="title" data-text="{_esc(title)}" data-start="0"'
            f' data-duration="{_num(length)}">{_esc(title)}</h1>'
            if title
            else ""
        )
        + audio
    )
    page = _shell("puppet", f, length, css=css, body=body, js=bg_js, bg=root_bg)
    lines = puppets.spoken_lines(page, {"narration": assets.narration})
    script = puppets.mount_script(puppet, "pp1", lines, length)
    return puppets.place(page, "", script), length


# ---------------------------------------------------------------------------------------------
# Public API

_BUILDERS: dict[str, Callable[[dict[str, object], _Assets, _Frame], tuple[str, float]]] = {
    "title_card": _title_card,
    "lyrics": _lyrics,
    "spectrum": _spectrum,
    "chart_story": _chart_story,
    "puppet": _puppet,
}


def build_recipe(
    recipe: str,
    params: dict[str, object],
    manifest: dict[str, object] | None,
    *,
    width: int,
    height: int,
    cast: Mapping[str, puppets.Puppet] | None = None,
) -> RecipePage:
    """The page for `recipe`, filled from `params` and the chat's asset manifest. `cast` is
    the owner's saved puppets, by id, that a presenter or the puppet recipe may name."""
    if recipe not in RECIPES:
        raise RecipeError(f"There is no {recipe!r} recipe; the recipes are {', '.join(RECIPES)}.")
    if not (64 <= width <= 4096 and 64 <= height <= 4096):
        raise RecipeError("The video size must be between 64 and 4096 pixels a side.")
    frame = _Frame(width, height, min(width, height) / 100)
    assets = replace(_assets(manifest), cast=dict(cast or {}))
    if params is not None and not isinstance(params, dict):
        raise RecipeError(f"params for {recipe} must be an object.")
    params = dict(params or {})
    look = params.pop("finish", None)
    presenter = params.pop("presenter", None)
    if recipe in ("slideshow", "parallax"):
        page, length = _slideshow(recipe, params, assets, frame)
    else:
        page, length = _BUILDERS[recipe](params, assets, frame)
    if presenter is not None:
        if recipe == "puppet":
            raise RecipeError("puppet is already a talking character; it takes no presenter.")
        try:
            page = puppets.with_presenter(
                page, presenter, {"narration": assets.narration}, assets.cast
            )
        except (puppets.PresenterError, puppets.RigError) as exc:
            raise RecipeError(str(exc)) from None
    if look is not None:
        page = _with_finish(page, look)
    return RecipePage(html=page, duration_s=length, outline=outline_from_html(page))


def _with_finish(page: str, look: object) -> str:
    """Every recipe takes `finish`, the look the renderer applies as it encodes: written on
    the root as the page's own `data-finish`, so a hand-tuned draft keeps it."""
    if not isinstance(look, dict):
        raise RecipeError('finish must be an object, e.g. {"grade": "warm", "grain": 0.2}.')
    try:
        attr = finish.attribute(look)
    except finish.FinishError as exc:
        raise RecipeError(f"{exc}.") from None
    at = page.index('<div id="root"') + len("<div")
    return page[:at] + attr + page[at:]


class _Outliner(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root_s: float | None = None
        self.recipe = ""
        self.scenes: list[dict[str, Any]] = []
        # The open timed elements, so text and asset references land in the scene they sit in.
        self.stack: list[tuple[str, dict[str, Any] | None]] = []
        self.counts: dict[str, int] = {}
        self.in_script = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: v or "" for k, v in attrs}
        self.counts[tag] = self.counts.get(tag, 0) + 1
        self.in_script = tag in ("script", "style")
        scene: dict[str, Any] | None = None
        if "data-composition-id" in a and self.root_s is None:
            self.root_s = _float(a.get("data-duration"))
            self.recipe = a.get("data-recipe", "")
        elif "data-start" in a and (start := _float(a.get("data-start"))) is not None:
            scene = {
                "start": start,
                "dur": _float(a.get("data-duration")),
                "what": (a.get("data-scene") or _what(tag, a))[:40],
                "asset": a.get("data-asset", ""),
                "text": a.get("data-text", ""),
                "marked": "data-scene" in a,
                "words": [],
            }
            self.scenes.append(scene)
        for value in (a.get("src", ""), a.get("href", "")):
            if (m := _ASSET.match(value)) is not None:
                for _, open_scene in reversed(self.stack):
                    if open_scene is not None and not open_scene["asset"]:
                        open_scene["asset"] = m.group(1)
                        break
                if scene is not None and not scene["asset"]:
                    scene["asset"] = m.group(1)
        if tag not in _VOID:
            self.stack.append((tag, scene))

    def handle_endtag(self, tag: str) -> None:
        self.in_script = False
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                return

    def handle_data(self, data: str) -> None:
        if self.in_script or not data.strip():
            return
        for _, scene in reversed(self.stack):
            if scene is not None:
                scene["words"].append(data.strip())
                return


_VOID = frozenset({"img", "br", "hr", "meta", "link", "input", "source", "wbr", "col", "track"})


def _float(v: str | None) -> float | None:
    try:
        x = float(v or "")
    except ValueError:
        return None
    return x if math.isfinite(x) else None


def _what(tag: str, a: dict[str, str]) -> str:
    if tag in ("img", "video", "audio"):
        return {"img": "picture", "video": "clip", "audio": "audio"}[tag]
    return f"{tag}#{a['id']}" if a.get("id") else tag


def _parse(html: str) -> _Outliner:
    parser = _Outliner()
    parser.feed(html)
    parser.close()
    return parser


def outline_from_html(html: str) -> list[dict[str, object]]:
    """The scenes of any HyperFrames page, in time order: a recipe's from its `data-scene`
    marks, a free-form page's from its timed elements, at most 200."""
    parsed = _parse(html)
    marked = any(s["marked"] for s in parsed.scenes)
    total = parsed.root_s
    out: list[dict[str, object]] = []
    for s in parsed.scenes:
        if marked and not s["marked"]:
            continue
        dur = s["dur"]
        end = s["start"] + dur if dur is not None else (total if total is not None else s["start"])
        item: dict[str, object] = {"start_s": _r(s["start"]), "end_s": _r(end), "what": s["what"]}
        if s["asset"]:
            item["asset"] = s["asset"]
        # Only a data-text label, capped: a free-form page's body text is the page itself,
        # which read_video must never hand back.
        if s["text"]:
            item["text"] = " ".join(s["text"].split())[:MAX_OUTLINE_TEXT].rstrip()
        out.append(item)
    out.sort(key=lambda x: float(str(x["start_s"])))
    return out[:200]


def nearest_recipe(html: str) -> str:
    """The recipe a free-form page is closest to, for the model to fall back on."""
    parsed = _parse(html)
    if parsed.recipe in RECIPES:
        return parsed.recipe
    lowered = html.lower()
    pictures = len({n for n in _ASSET.findall(html) if _is_pic(n)})
    if parsed.counts.get("svg", 0) and parsed.counts.get("rect", 0) >= 3:
        return "chart_story"
    if "bandsat" in lowered or "__hfaudio" in lowered:
        return "spectrum"
    if pictures >= 2:
        return "parallax" if "blur(" in lowered and "parallax" in lowered else "slideshow"
    texty = [s for s in parsed.scenes if s["words"] and not s["asset"]]
    if len(texty) >= 3:
        return "lyrics"
    return "slideshow" if pictures == 1 and len(parsed.scenes) > 2 else "title_card"


def _is_pic(name: str) -> bool:
    return name.lower().rsplit(".", 1)[-1] in ("jpg", "jpeg", "png", "webp", "gif", "avif")
