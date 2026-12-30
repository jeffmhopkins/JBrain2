"""jerv's `make_video`, `video_status`, `check_video` and `read_video` tools: a chat's video,
rendered from HTML on the `videorender` sidecar (docs/plans/HTML_VIDEO_PLAN.md §5). `video_assets`
(agent/videoassettools.py) gathers what they render; this module never takes an asset or a
page by sha. A page comes in as text, a recipe, or a draft of the same chat, and assets only
as the chat's own current manifest, so the render layer's rule (`jbrain.video.render`) holds
from the model's side too.

`make_video` hands the render to `VideoRenderService` and returns at once with the card, which
follows the render live and becomes the player when it lands; the service notifies the owner
then. The turn is free meanwhile: `video_status` says where a render is, and jerv waits with
`wait` between checks when it wants the finished video before going on. A tool that waited
itself either held the turn for the whole render or handed over mid-render on a promise ("I'll
watch it once it's done") the model could not keep.

`check_video` is the authoring loop for a free-form page: store it as a draft, lint it and take
stills. It sets no count of revisions, drafts or stills: the owner wants jerv to decide when a
page has been looked at enough (2026-12-20), and the turn's own tool budget is what ends a loop.
`make_video` renders whatever draft exists. `read_video` gives an outline and a fresh draft of a
stored video, never the page itself, which would pour thousands of tokens back into context.
A draft follows one pad file, the only copy of its page (`page_source`), so an edit made one
way is never undone by a revision made the other.

Every failure is a sentence for the model.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
import time
import uuid
from collections import deque
from collections.abc import Callable
from html.parser import HTMLParser
from typing import TYPE_CHECKING, Any

import structlog
from sqlalchemy import select

from jbrain.agent.chat_images import model_view
from jbrain.agent.clock import (
    NEWS_CAME_IN,
    Pending,
    Watch,
    until_done_seconds,
    until_ended,
)
from jbrain.agent.loop import ToolContext, ToolHandler, ToolOutput
from jbrain.agent.narrationjobs import NarrationJobs, where
from jbrain.agent.padtools import (
    PAD_SOURCE,
    EditError,
    apply_edits,
    chat_of,
    has_pad,
    scope_of,
)
from jbrain.agent.renderqueue import admit_render, refund_render
from jbrain.db.session import scoped_session
from jbrain.models.agent import AgentSession
from jbrain.models.pad import NAME, PadError, PadRepo
from jbrain.models.video import (
    GeneratedVideo,
    GeneratedVideoRepo,
    VideoAssets,
    VideoAssetsRepo,
    VideoDraft,
    VideoDraftRepo,
)
from jbrain.storage import BlobStore
from jbrain.video import page_root, puppets, qc
from jbrain.video.audio_data import gl_transitions, jb_fx_reference
from jbrain.video.puppet_store import PuppetRepo
from jbrain.video.recipes import (
    RECIPES,
    RecipeError,
    build_recipe,
    outline_from_html,
    with_track,
)
from jbrain.video.render import (
    MAX_HTML_BYTES,
    VideoBusyError,
    VideoProjectError,
    VideoRenderService,
    build_project,
    page_source,
    refused,
    with_source,
)
from jbrain.video.view import video_view
from jbrain.videorender import (
    MAX_SNAPSHOTS,
    VideoRenderClient,
    VideoRenderError,
    draft_size,
    pack_project,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

log = structlog.get_logger()

# Every page is built at full size, so the card's "Render full quality" of a draft (the same
# page) is full size too; the sidecar renders a draft at a third of that size each way.
_SIZES = {"landscape": (1920, 1080), "portrait": (1080, 1920), "square": (1080, 1080)}
_ASPECTS = {"16:9": "landscape", "9:16": "portrait", "1:1": "square"}
_HOUR_S = 3600.0
MIN_SNAPSHOTS = 3
DEFAULT_SNAPSHOTS = 4
_MAX_FINDINGS = 12
_MAX_SCENES = 40
_PREFIX_MIN = 8
# How long stop_video waits to say the renderer is free: a stop lands between build steps.
STOP_SETTLE_S = 5.0
_RECENT_SCAN = 500
_HEX_PREFIX = re.compile(r"^[0-9a-f-]+$")
_NO_CHAT = "Videos are made in a chat; this turn has none, so nothing was made."
_NO_DRAFT = (
    "No draft with that id is in this chat. video_assets with no arguments lists the chat's"
    " drafts by draft_id."
)
# Seconds of render per second of video, as measured on the box: standard ~1.3 s
# (deploy/videorender/server.py), a draft about a third of that.
_RENDER_S_PER_S = {"standard": 1.3, "draft": 0.45}


class _Invalid(ValueError):
    """A bad argument; the message is the sentence the model gets."""


def _chat(ctx: ToolContext) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(ctx.agent_session_id)) if ctx.agent_session_id else None
    except ValueError:
        return None


def _text(arguments: dict, key: str) -> str:
    value = arguments.get(key)
    return value.strip() if isinstance(value, str) else ""


def _quality(arguments: dict) -> str:
    quality = _text(arguments, "quality").lower() or "standard"
    if quality not in ("standard", "draft"):
        raise _Invalid(
            "quality must be standard or draft (a third the size, for a quick review first)."
        )
    return quality


def _size(arguments: dict) -> tuple[int, int]:
    aspect = _text(arguments, "aspect").lower() or "landscape"
    aspect = _ASPECTS.get(aspect, aspect)
    if aspect not in _SIZES:
        raise _Invalid("aspect must be landscape (16:9), portrait (9:16) or square.")
    return _SIZES[aspect]


def declared_size(html: str) -> tuple[int, int] | None:
    """The size a page's composition root declares, which is the size it renders at."""
    size = page_root.declared_size(html)
    if size is None:
        return None
    width, height = size
    return (width, height) if 64 <= width <= 4096 and 64 <= height <= 4096 else None


def _recipe(arguments: dict) -> tuple[str, dict[str, object]]:
    recipe = _text(arguments, "recipe").lower()
    if recipe not in RECIPES:
        raise _Invalid(f"There is no recipe {recipe!r}; use one of {', '.join(RECIPES)}.")
    params = arguments.get("params")
    # Some models send an object argument as its JSON text.
    if isinstance(params, str) and params.strip():
        try:
            params = json.loads(params)
        except ValueError:
            raise _Invalid("params must be an object of the recipe's options.") from None
    if params is None or params == "":
        params = {}
    if not isinstance(params, dict):
        raise _Invalid("params must be an object of the recipe's options.")
    return recipe, params


def _span(arguments: dict) -> tuple[float, float] | None:
    """`span` as [from_s, to_s]; a model may send it as its JSON text."""
    raw = arguments.get("span")
    if raw is None or raw in ("", []):
        return None
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            raw = None
    if (
        not isinstance(raw, list)
        or len(raw) != 2
        or not all(isinstance(t, int | float) and not isinstance(t, bool) for t in raw)
        or not 0 <= raw[0] < raw[1]
    ):
        raise _Invalid("span must be [from_s, to_s], two times in seconds with from_s < to_s.")
    return float(raw[0]), float(raw[1])


# What a model writes in draft_id when it has none yet (it sent "none" beside a new page,
# tool-use review 2026-12-21): read as no draft_id rather than as a bad one.
_NO_DRAFT_WORDS = frozenset({"none", "null", "nil", "new", "undefined", "n/a", "-", "0", "false"})


def without_placeholder_draft(arguments: dict) -> dict:
    raw = arguments.get("draft_id")
    if isinstance(raw, str) and raw.strip().lower() in _NO_DRAFT_WORDS:
        return {k: v for k, v in arguments.items() if k != "draft_id"}
    return arguments


def _draft_wanted(arguments: dict) -> str:
    wanted = _text(arguments, "draft_id").lower()
    if len(wanted) < _PREFIX_MIN or not _HEX_PREFIX.match(wanted):
        raise _Invalid(
            "draft_id must be a draft id a check_video or read_video result gave, or its first"
            " 8+ characters."
        )
    return wanted


async def find_chat_draft(
    session: AsyncSession, drafts: VideoDraftRepo, wanted: str, chat: uuid.UUID
) -> VideoDraft | str:
    """The chat's draft by full id or a unique prefix, as video ids are taken."""
    try:
        key = uuid.UUID(wanted)
    except ValueError:
        key = None
    if key is not None:
        return await drafts.get(session, key, agent_session_id=chat) or _NO_DRAFT
    matches = [
        d
        for d in await drafts.in_chat(session, chat, limit=_RECENT_SCAN)
        if str(d.id).startswith(wanted)
    ]
    if len(matches) > 1:
        return f"{len(matches)} drafts in this chat start {wanted}; give more of the id."
    return matches[0] if matches else _NO_DRAFT


def declared_duration(html: str) -> float | None:
    return page_root.declared_seconds(html)


def _render_estimate(quality: str) -> str:
    per = _RENDER_S_PER_S.get(quality, _RENDER_S_PER_S["standard"])
    return f"about {per:g} s for every second of video at {quality} quality"


def _clock(seconds: float | None) -> str:
    if seconds is None:
        return "unknown length"
    whole = round(seconds)
    return f"{whole // 60}:{whole % 60:02d}"


def snapshot_times(arguments: dict, duration: float) -> list[float]:
    """The stills' times: the model's own, else four spread over the video, each kept inside
    it so a still never lands past the end.

    A count outside 3 to 8 is fitted rather than refused: the tool-use review saw 1 and 12
    times sent, each refusal costing a whole check_video round (2026-12-21). Too many keep an
    even spread from first to last; too few are topped up from the default spread."""
    raw = arguments.get("at")
    last = max(0.0, duration - 0.05)
    spread = [round(duration * (i + 0.5) / DEFAULT_SNAPSHOTS, 2) for i in range(4)]
    if raw is None or raw == []:
        return spread
    if not isinstance(raw, list) or not all(
        isinstance(t, int | float) and not isinstance(t, bool) for t in raw
    ):
        raise _Invalid("at must be a list of times in seconds.")
    # Sorted and deduplicated first: clamping folds every time past the end onto one frame.
    times = sorted({round(min(max(0.0, float(t)), last), 2) for t in raw})
    if len(times) > MAX_SNAPSHOTS:
        step = (len(times) - 1) / (MAX_SNAPSHOTS - 1)
        return [times[round(i * step)] for i in range(MAX_SNAPSHOTS)]
    for t in spread:
        if len(times) >= MIN_SNAPSHOTS:
            break
        if t not in times:
            times.append(t)
    return sorted(times)


# HyperFrames warnings about how its Studio editor would show a page, not how it renders: one
# per nested shot, image or timed element, they made up 270 of the lines a week of real videos
# read back on every revision (2026-12-17). Counted in one line, never listed.
_ADVISORY = frozenset(
    {
        "nested_structure_needs_subcomposition",
        "timeline_track_too_dense",
        "duplicate_media_discovery_risk",
        "studio_missing_editable_id",
        "composition_file_too_large",
    }
)


def _findings(report: dict[str, object]) -> tuple[int, int, list[str]]:
    listed = report.get("findings")
    found = [f for f in listed if isinstance(f, dict)] if isinstance(listed, list) else []
    errors = [f for f in found if str(f.get("severity", "error")) == "error"]
    warnings = [f for f in found if f not in errors]
    advisory = [f for f in warnings if isinstance(f.get("code"), str) and f["code"] in _ADVISORY]
    shown = [f for f in warnings if f not in advisory]
    lines = []
    for finding in (errors + shown)[:_MAX_FINDINGS]:
        what = str(finding.get("message") or finding.get("code") or "a finding")
        code = finding.get("code")
        label = f"{finding.get('severity', 'error')}" + (f" {code}" if code else "")
        where = f" (line {finding['line']})" if finding.get("line") else ""
        lines.append(f"- {label}{where}: {what[:200]}")
    if advisory:
        codes = ", ".join(sorted({str(f["code"]) for f in advisory}))
        lines.append(
            f"- {len(advisory)} advisory warning{'s' if len(advisory) != 1 else ''} about the"
            f" HyperFrames editor, not the video ({codes}): ignore them."
        )
    return len(errors), len(warnings), lines


# Helpers pages keep redefining though every project ships vendor/jb-fx.js: the page's own
# name for one, and the JBFX helper that already does it.
_JBFX_SAME = {
    "lerp": "lerp",
    "mix": "mix",
    "clamp": "clamp",
    "ease": "ease",
    "easeOut": "ease",
    "easeIn": "ease",
    "easeInOut": "ease",
    "smoothstep": "ease",
    "fbm": "fbm",
    "noise": "noise2",
    "vnoise": "noise1",
    "noise1": "noise1",
    "noise2": "noise2",
    "hash1": "hash",
    "graticule": "graticule",
    "oscilloscope": "oscilloscope",
    "scope": "oscilloscope",
    "scopeTrace": "oscilloscope",
    "kenBurns": "slides",
    "beatPulse": "pulse",
    "shake": "shake",
    "screenShake": "shake",
    "cameraShake": "shake",
    "rgbSplit": "chromatic",
    "chromaticAberration": "chromatic",
    "glitch": "chromatic",
    "lightLeak": "lightLeak",
    "filmGrain": "filmLook",
    "letterbox": "letterbox",
    "parallax": "parallax",
    "colorGrade": "grade",
    "splitText": "kinetic",
    "splitChars": "kinetic",
    "splitWords": "kinetic",
    "karaoke": "karaoke",
}
_OWN_FUNCTION = re.compile(
    r"(?:\bfunction\s+([A-Za-z_$][\w$]*)\s*\(|\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*"
    r"(?:function\b|\([^)]*\)\s*=>|[A-Za-z_$][\w$]*\s*=>))"
)


def jbfx_hint(page: str) -> str | None:
    """A gentle line, never an error, for a page that rebuilds what JBFX already has: its own
    lerp, ease, noise, scope or Ken Burns, or spectrum bars drawn from `bandsAt` by hand."""
    found: dict[str, None] = {}
    for match in _OWN_FUNCTION.finditer(page):
        helper = _JBFX_SAME.get(match.group(1) or match.group(2))
        if helper:
            found[helper] = None
    if "bandsAt(" in page and "JBFX.spectrum" not in page and re.search(r"fillRect|\.rect\(", page):
        found["spectrum"] = None
    if not found:
        return None
    names = ", ".join(f"JBFX.{name}" for name in found)
    return (
        f"Hint (not an error): JBFX already has {', '.join(found)}; use {names} from"
        " vendor/jb-fx.js rather than redefining them."
    )


# A "gl:Name" transition, or the name a glCut call is given (no prefix there).
_GL_CUT = re.compile(
    r"""["'`]gl:([A-Za-z]\w*)|glCut\([^)]*?\bname:\s*["'`](?:gl:)?([A-Za-z]\w*)""", re.I
)


def gl_cut_hint(page: str) -> str | None:
    """A line for a page naming a shader cut jb-gl.js lacks: it would quietly crossfade."""
    known = {name.lower(): name for name in gl_transitions()}
    named = (a or b for a, b in _GL_CUT.findall(page))
    unknown = dict.fromkeys(m for m in named if m.lower() not in known)
    if not unknown:
        return None
    return (
        f"Hint (not an error): no shader cut is called {', '.join(unknown)}, so"
        f" {'it crossfades' if len(unknown) == 1 else 'they crossfade'}. The gl: cuts are"
        f" {', '.join(sorted(known.values()))}."
    )


_VOID = frozenset(
    "area base br col embed hr img input link meta source track wbr".split()  # noqa: SIM905
)
_PICTURE = frozenset(("img", "video", "canvas"))


class _PictureClips(HTMLParser):
    """The page's timed `class="clip"` elements that hold a picture: (id, start, end)."""

    def __init__(self) -> None:
        super().__init__()
        self.clips: list[tuple[str, float, float]] = []
        self._open: list[tuple[str, tuple[str, float, float] | None, list[bool]]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: v or "" for k, v in attrs}
        if tag in _PICTURE:
            for _, clip, seen in self._open:
                if clip:
                    seen[0] = True
        if tag in _VOID:
            return
        clip = None
        if "clip" in a.get("class", "").split() and "data-composition-id" not in a:
            try:
                start, dur = float(a["data-start"]), float(a["data-duration"])
                clip = (a.get("id") or tag, start, start + dur)
            except (KeyError, ValueError):
                pass
        self._open.append((tag, clip, [False]))

    def handle_endtag(self, tag: str) -> None:
        # `<br/>` arrives as a start and an end tag, and a stray `</b>` matches nothing: either
        # would otherwise pop every open clip before its picture is seen.
        if tag in _VOID or all(t != tag for t, _, _ in self._open):
            return
        while self._open:
            open_tag, clip, seen = self._open.pop()
            if clip and seen[0]:
                self.clips.append(clip)
            if open_tag == tag:
                return


def crossfade_gap_hint(page: str) -> str | None:
    """A line for a page whose picture clips meet end to end: a clip hides at the end of its
    window, so a next picture fading in from 0 there shows the backdrop, a dip to black."""
    if not re.search(r"(?:opacity|autoAlpha)\s*:\s*0(?![.\d])", page):
        return None
    parser = _PictureClips()
    parser.feed(page)
    parser.close()
    clips = sorted(parser.clips, key=lambda c: c[1])
    meets = [
        b[0] for a, b in zip(clips, clips[1:], strict=False) if a[2] - 0.02 <= b[1] < a[2] + 0.5
    ]
    if not meets:
        return None
    shown = ", ".join(f"#{n}" for n in meets[:3]) + (" and more" if len(meets) > 3 else "")
    return (
        f"Hint (not an error): picture clips meet end to end ({shown} starts as the one before"
        " it ends). A clip disappears at the end of its window, so if the next picture fades"
        " in there the cut dips to the backdrop. For a crossfade, run each clip's window on"
        " to the next one's start + fade, or let JBFX.slides time the shots."
    )


def _names(manifest: dict[str, Any] | None) -> list[str]:
    manifest = manifest or {}
    names = []
    for key in ("pictures", "clips", "narration"):
        for entry in manifest.get(key) or []:
            if isinstance(entry, dict) and entry.get("name"):
                names.append(str(entry["name"]))
    for track in [manifest.get("track"), *(manifest.get("more_tracks") or [])]:
        if isinstance(track, dict) and track.get("name"):
            names.append(str(track["name"]))
    return names


def _scene(scene: dict[str, object]) -> str:
    def seconds(key: str) -> str:
        value = scene.get(key)
        return f"{float(value):.1f}" if isinstance(value, int | float) else "?"

    line = f"- {seconds('start_s')}-{seconds('end_s')} s: {scene.get('what', 'scene')}"
    if scene.get("asset"):
        line += f" ({scene['asset']})"
    if scene.get("text"):
        line += f' "{str(scene["text"])[:80]}"'
    return line


def _rendered(
    row: GeneratedVideo,
    *,
    can_watch: bool = False,
    card: bool = True,
    crew: bool = False,
    draft_id: uuid.UUID | None = None,
    flags: list[str] | None = None,
) -> ToolOutput:
    """The sentence for a render where it now stands. `card` is False for a status check: the
    chat already shows make_video's card, which follows the render by itself. `crew` is a
    builder's render: the owner is not notified of it, and jerv places it. `draft_id` is the
    chat's draft holding the page, named when a failure sends the model back to it. `flags`
    are a status check's automatic checks of a made video (`jbrain.video.qc`), None unchecked."""
    size = brief_size = f"{row.width}x{row.height}"
    if row.quality == "draft":
        small = "x".join(str(side) for side in draft_size(row.width, row.height))
        size, brief_size = f"a {small} draft of the {size} page", f"{small} draft"
    if row.status == "ready":
        made = (
            f"Video made by the crew (video_id {row.id}, {_clock(row.duration_s)}, {size},"
            f" {row.quality}). It is not a card in the owner's chat: the owner finds it on the"
            " chat's Artifacts shelf, marked by its builder, and can play, download and share"
            " it there"
            if crew
            else f"Video made and shown (video_id {row.id}, {_clock(row.duration_s)}, {size},"
            f" {row.quality}). The owner can play, download and share it from the card"
        )
        text = (
            made
            + ("; its card also offers Render full quality" if row.quality == "draft" else "")
            + (
                # The owner saw renders reported done that were broken (2026-12-23): looking
                # first is the step, not an offer.
                ". Before you say it is done, watch it with watch_video at its defaults, then"
                " fix what looks or sounds wrong (or say what you could not); skip the watch"
                " only when the owner asked not to wait. Do not paste a link."
                if can_watch and flags is not None
                else ". You can watch it with watch_video to check how it came out; do not"
                " paste a link."
                if can_watch
                else ". You cannot watch it: describe it from what you asked for, and do not"
                " paste a link."
            )
            + (_checked(row.audio_check, flags) if flags is not None else "")
            + (
                " To change it, check_video its page again and make_video the new draft."
                if crew
                else " To change it, read_video gives a draft to edit"
                + (
                    f", or make_video recipe={row.recipe} again with other params."
                    if row.recipe
                    else "."
                )
            )
        )
        brief = f"{_clock(row.duration_s)} · {brief_size}"
    elif row.status == "rendering":
        frames = f"{row.frames_done} of {row.frames_total} frames" if row.frames_total else ""
        text = (
            f"Video {row.id} is rendering{f' ({frames})' if frames else ''}. "
            + (
                "A builder's video notifies no one: it lands on the chat's Artifacts shelf when"
                " it is done"
                if crew
                else "Its card in the chat follows the render and becomes the player when it is"
                " done, and the owner is notified then"
            )
            + f". It renders on its own, {_render_estimate(row.quality)}: carry on with"
            " anything else the ask needs. To see where it is, call"
            f" video_status video_id={row.id}; to have the finished video before going on,"
            " call video_status with wait_s to wait until it is done. Don't call make_video"
            " again for it."
        )
        brief = "rendering"
    else:
        why = (row.error or "the renderer could not make it").rstrip(".")
        text = f"Video {row.id} failed: {why}." + (
            f" It was the {row.recipe} recipe: make_video recipe={row.recipe} again with"
            " changed params."
            if row.recipe
            else f" Its page is draft_id {draft_id}: check_video it to see the lint findings"
            " and stills."
            if draft_id
            else f" read_video video_id={row.id} gives a draft of its page to check_video."
        )
        brief = "failed"
    # A render that failed is a failed step on the strip (red), though the call itself worked.
    return ToolOutput(
        text,
        view=video_view(row) if card else None,
        result_brief=brief,
        failed=brief == "failed",
    )


def _checked(audio: dict[str, Any] | None, flags: list[str]) -> str:
    sound = ""
    if audio and isinstance(audio.get("lufs"), int | float):
        peak = audio.get("true_peak_dbtp")
        sound = f" Sound: {audio['lufs']:g} LUFS (aiming for {audio.get('target_lufs', -16):g})" + (
            f", peaks {peak:g} dBTP." if isinstance(peak, int | float) else "."
        )
    if not flags:
        return sound + " The automatic checks (sound, length, black start or end) found nothing."
    return sound + " The automatic checks found: " + "; ".join(flags) + ". Fix or flag each one."


class StillsLog:
    """Each chat's events in the last hour (`watch_video`'s watches). In memory: a restart
    forgets an hour's count at worst. A chat's entry goes once its hour has passed and a read
    never makes one, so the log holds only chats with an event this hour rather than every
    chat the box has seen."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self.times: dict[uuid.UUID, deque[float]] = {}
        self._clock = clock

    def this_hour(self, chat: uuid.UUID) -> int:
        times = self.times.get(chat)
        if times is None:
            return 0
        while times and times[0] < self._clock() - _HOUR_S:
            times.popleft()
        if not times:
            del self.times[chat]
        return len(times)

    def add(self, chat: uuid.UUID) -> None:
        self.times.setdefault(chat, deque()).append(self._clock())


async def _settled(ended: asyncio.Event) -> bool:
    try:
        await asyncio.wait_for(ended.wait(), timeout=STOP_SETTLE_S)
    except TimeoutError:
        return False
    return True


def _start_failed(exc: VideoProjectError, *, crew: bool = False) -> str:
    if isinstance(exc, VideoBusyError):
        then = "Say so in your summary." if crew else "Tell the owner."
        return f"Nothing was started: {exc}. {then}"
    return f"The video could not be started: {exc}."


def video_watch(service: VideoRenderService) -> Watch:
    """A chat's videos still rendering, for its `wait` to end on when one does."""

    def pending(chat: uuid.UUID) -> list[Pending]:
        return [
            Pending(ended=live.done, outcome=lambda vid=vid, live=live: _ended(vid, live.ok))
            for vid, live in service.running_for(chat)
        ]

    return pending


def _ended(video_id: uuid.UUID, ok: bool | None) -> str:
    short = str(video_id)[:8]
    if ok:
        return f"the video {short} you started has finished rendering; video_status has it."
    return (
        f"the video {short} you started did not finish (it failed, was stopped or deleted);"
        " video_status says what it can."
    )


def build_video_make_handlers(
    *,
    service: VideoRenderService,
    client: VideoRenderClient,
    blobs: BlobStore,
    maker: async_sessionmaker[AsyncSession],
    assets: VideoAssetsRepo,
    drafts: VideoDraftRepo,
    videos: GeneratedVideoRepo,
    pad: PadRepo | None = None,
    narrations: NarrationJobs | None = None,
    puppet_repo: PuppetRepo | None = None,
) -> dict[str, ToolHandler]:
    """main.py builds these only when the videorender sidecar is configured, so a box without
    it drops them all from the registry."""
    pad_files = pad or PadRepo()
    saved_puppets = puppet_repo or PuppetRepo(maker)

    async def cast_for(ctx: ToolContext, *names: object) -> dict[str, puppets.Puppet]:
        """The owner's saved puppets a page names, by id, drafts too: generate_puppet hands
        back a draft's id for a video. Tom and Scout, a short id or a typo are left for the
        page's own check to name."""
        found: dict[str, puppets.Puppet] = {}
        for name in {n for n in names if isinstance(n, str)}:
            if name in puppets.builtins() or not puppets.is_saved_id(name):
                continue
            stored = await saved_puppets.get(ctx.session, name)
            if stored is not None:
                found[name] = stored.puppet
        return found

    async def recipe_cast(
        ctx: ToolContext, recipe: str, params: dict[str, object]
    ) -> dict[str, puppets.Puppet]:
        return await cast_for(
            ctx,
            puppets.wanted(params.get("presenter")),
            params.get("puppet") if recipe == "puppet" else None,
        )

    def pad_name(ctx: ToolContext, name: str) -> str | None:
        """Where a page the tool puts in the pad goes: a builder's pad is the desk, in jerv's
        chat, so its page goes under desk/. None for a turn that holds no pad."""
        if not has_pad(ctx) or chat_of(ctx) is None:
            return None
        return f"desk/{name}" if ctx.depth > 0 else name

    async def pad_text(ctx: ToolContext, name: str) -> str | None:
        pad_chat = chat_of(ctx)
        if not has_pad(ctx) or pad_chat is None:
            return None
        async with scoped_session(maker, ctx.session) as session:
            return await pad_files.get(session, pad_chat, name, scope=scope_of(ctx))

    async def to_pad(ctx: ToolContext, name: str, page: str, by: str, *, keep: bool = False) -> str:
        """Put a draft's page in its pad file, so the model reads and edits the real text
        instead of recalling it, and one copy is all there is; the sentence says what changed.
        With `keep`, a file already there is left as it is: it may hold the model's fixes."""
        pad_chat = chat_of(ctx)
        if not has_pad(ctx) or pad_chat is None:
            return ""
        try:
            async with scoped_session(maker, ctx.session) as session:
                there = await pad_files.get(session, pad_chat, name, scope=scope_of(ctx))
                if there == page:
                    return ""
                if keep and there is not None:
                    return (
                        f" The pad file {name} is kept as it is, with changes made there; the"
                        " draft holds them."
                    )
                version = await pad_files.put(
                    session, pad_chat, name, page, by, scope=scope_of(ctx)
                )
        except PadError as exc:
            return f" Its page could not be put in the pad file {name}: {exc}"
        older = (
            f" (version {version}; pad_read diff={version - 1} shows what it replaced)"
            if version > 1
            else ""
        )
        return f" The pad file {name} now holds this page{older}."

    def follow(source: str, draft_id: uuid.UUID) -> str:
        return (
            f" To revise it, pad_edit {source} and call check_video draft_id={str(draft_id)[:8]}"
            " again (no html needed: it reads that file); make_video renders it."
        )

    async def current_manifest(ctx: ToolContext, chat: uuid.UUID) -> VideoAssets | None:
        async with scoped_session(maker, ctx.session) as session:
            return await assets.latest(session, chat)

    async def make_video_tool(arguments: dict, ctx: ToolContext) -> str:
        arguments = without_placeholder_draft(arguments)
        chat = _chat(ctx)
        if chat is None:
            return _NO_CHAT
        has_recipe, has_draft = bool(_text(arguments, "recipe")), bool(_text(arguments, "draft_id"))
        if has_recipe == has_draft:
            return (
                "make_video needs exactly one of recipe (with optional params) or draft_id"
                " (a page check_video stored), not both or neither."
            )
        recipe: str | None = None
        params: dict[str, object] = {}
        draft: uuid.UUID | None = None
        wanted = ""
        try:
            quality = _quality(arguments)
            span = _span(arguments)
            if span is not None and not has_draft:
                raise _Invalid(
                    "span goes with draft_id: it re-renders part of a page you revised. A"
                    " recipe renders whole."
                )
            if has_recipe:
                width, height = _size(arguments)
                recipe, params = _recipe(arguments)
            else:
                width, height = 0, 0
                wanted = _draft_wanted(arguments)
        except _Invalid as exc:
            return str(exc)
        title = _text(arguments, "title")
        html: str | None = None
        manifest_id: uuid.UUID | None = None
        if wanted:
            # A draft renders at the size its page declares: an aspect argument cannot change
            # a page's layout, only mislabel it.
            async with scoped_session(maker, ctx.session) as session:
                found = await find_chat_draft(session, drafts, wanted, chat)
            if isinstance(found, str):
                return found
            draft = found.id
            try:
                page, source = page_source(await _page(blobs, found.html_sha256))
            except VideoProjectError as exc:
                return _start_failed(exc, crew=ctx.depth > 0)
            there = await pad_text(ctx, source) if source else None
            if there is not None and page_source(there)[0] != page:
                # The pad file is the draft's page: rendering the stored copy would quietly
                # render an older page than the one the model has since edited.
                return (
                    f"Nothing was started: the pad file {source} has changes check_video has"
                    f" not stored, so draft {draft} would render an older page. Call"
                    f" check_video draft_id={str(draft)[:8]} first (no html needed), then"
                    " make_video it."
                )
            size = declared_size(page)
            if size is None:
                return (
                    "The draft's page declares no size: give its composition root data-width"
                    " and data-height (64 to 4096 pixels) with check_video edits, then render it."
                )
            width, height = size
        into: uuid.UUID | None = None
        if span is not None and (wanted_into := _text(arguments, "into_video_id").lower()):
            async with scoped_session(maker, ctx.session) as session:
                base = await find_chat_video(session, videos, wanted_into, chat)
            if isinstance(base, str):
                return base
            into = base.id
        if recipe is not None:
            manifest = await current_manifest(ctx, chat)
            manifest_id = manifest.id if manifest else None
            cast = await recipe_cast(ctx, recipe, params)
            try:
                html = build_recipe(
                    recipe,
                    params,
                    manifest.manifest if manifest else None,
                    width=width,
                    height=height,
                    cast=cast,
                ).html
            except RecipeError as exc:
                return str(exc)
            recipe_title = params.get("title")
            title = title or (recipe_title if isinstance(recipe_title, str) else "")
        # A video holds the renderer for minutes: it counts as several renders against a
        # builder's caps. It renders on the video sidecar's own queue, so it takes no slot in
        # the turn's render queue, and `make_video` returns as it starts.
        tree = ctx.tree
        if (
            ctx.depth > 0
            and tree is not None
            and any(service.live(v) is not None for v in tree.crew_videos)
        ):
            return (
                "Nothing was started: the crew renders one video at a time and one is still"
                " rendering. Check it with video_status, and start this one when it is done."
            )
        if narrations is not None and (speaking := narrations.speaking(chat)) is not None:
            # Rendered now, the video would be minutes of work without the narration it is for.
            return (
                f"Nothing was started: {where(speaking, narrations.seconds(speaking))} Its lines"
                " are not in the manifest yet. `wait` ends when they land; then call"
                " video_assets with nothing for their lengths and render after."
            )
        if refused := admit_render(ctx, "make_video"):
            return refused
        try:
            row = await service.start_render(
                ctx.session,
                agent_session_id=chat,
                draft_id=draft,
                html=html,
                manifest_id=manifest_id,
                width=width,
                height=height,
                quality=quality,
                title=(title or "Video")[:200],
                recipe=recipe,
                # The owner hears of jerv's videos; a builder's is jerv's to place and tell of.
                notify_when_done=ctx.depth == 0,
                span=span,
                into_video_id=into,
            )
        except VideoProjectError as exc:
            refund_render(ctx, "make_video")
            return _start_failed(exc, crew=ctx.depth > 0)
        if ctx.depth > 0 and tree is not None:
            tree.crew_videos.append(row.id)
        made = _rendered(row, crew=ctx.depth > 0, draft_id=draft)
        if span is None or not (note := service.span_note(row.id)):
            return made
        return ToolOutput(
            f"The span: {note}. {made}", view=made.view, result_brief=made.result_brief
        )

    async def chat_video(arguments: dict, ctx: ToolContext) -> GeneratedVideo | str:
        chat = _chat(ctx)
        if chat is None:
            return _NO_CHAT
        wanted = _text(arguments, "video_id").lower()
        if len(wanted) < _PREFIX_MIN or not _HEX_PREFIX.match(wanted):
            return "video_id must be a video id from this chat, or its first 8+ characters."
        async with scoped_session(maker, ctx.session) as session:
            return await find_chat_video(session, videos, wanted, chat, crew=ctx.depth == 0)

    async def video_status_tool(arguments: dict, ctx: ToolContext) -> ToolOutput | str:
        row = await chat_video(arguments, ctx)
        if isinstance(row, str):
            return row
        wait_s = until_done_seconds(arguments.get("wait_s", 0))
        ended = service.ended(row.id) if row.status == "rendering" and wait_s else None
        if ended is not None:
            if ctx.emit_progress is not None:
                ctx.emit_progress(0, 0, None, "Waiting for the video to finish")
            if await until_ended(ctx, ended, wait_s) == "news":
                return ToolOutput(NEWS_CAME_IN, result_brief="news came in")
            async with scoped_session(maker, ctx.session) as session:
                ended_row = await videos.get(session, row.id)
            if ended_row is None or ended_row.status == "rendering":
                # A stop or delete ends the render a moment before its row says so.
                return ToolOutput(
                    f"The render of video {row.id} has ended; call video_status again (no"
                    " wait_s) for how it ended.",
                    result_brief="ended",
                )
            row = ended_row
        draft_id: uuid.UUID | None = None
        chat = _chat(ctx)
        if row.status == "failed" and not row.recipe and chat is not None:
            async with scoped_session(maker, ctx.session) as session:
                pages = await drafts.in_chat(session, chat, limit=_RECENT_SCAN)
            draft_id = next((d.id for d in pages if d.html_sha256 == row.html_sha256), None)
        return _rendered(
            row,
            can_watch="watch_video" in ctx.agent_tools,
            card=False,
            # A builder's video, whether the builder or jerv asks after it.
            crew=ctx.depth > 0 or row.agent_session_id != chat,
            draft_id=draft_id,
            flags=await made_flags(row) if row.status == "ready" else None,
        )

    async def made_flags(row: GeneratedVideo) -> list[str]:
        """What a made video's automatic checks find; a check that cannot run is skipped, as
        the flags are a head start on watching it, never a verdict."""
        declared = None
        if clip := service.clip_span(row.id):
            # A draft clip of a span runs the span, not the page.
            declared = round(clip[1] - clip[0], 3)
        else:
            with contextlib.suppress(VideoProjectError):
                declared = declared_duration(page_source(await _page(blobs, row.html_sha256))[0])
        black = None
        if row.blob_sha256 and row.duration_s and await blobs.exists(row.blob_sha256):
            black = await qc.black_ends(
                row.blob_sha256, blobs.path_for(row.blob_sha256), row.duration_s
            )
        return qc.red_flags(
            row.audio_check, duration=row.duration_s, declared=declared, black=black
        )

    async def stop_video_tool(arguments: dict, ctx: ToolContext) -> ToolOutput | str:
        row = await chat_video(arguments, ctx)
        if isinstance(row, str):
            return row
        if row.status == "rendering":
            ended = service.ended(row.id)
            if await service.stop(ctx.session, row.id):
                # A stop that lands mid-build takes effect at the build's next step.
                freed = ended is None or await _settled(ended)
                return ToolOutput(
                    f"Stopped the render of video {row.id}; nothing of it was kept. Its card"
                    " in the chat now says it was stopped. Start the one you want with"
                    " make_video; "
                    + (
                        "the renderer is free for it now."
                        if freed
                        else "the renderer frees as soon as the step it was on ends, and a"
                        " render started now waits for it."
                    ),
                    result_brief="stopped",
                )
            # It ended on its own while the stop went in: say how.
            async with scoped_session(maker, ctx.session) as session:
                row = await videos.get(session, row.id) or row
        if row.status == "ready":
            return (
                f"Video {row.id} had already finished, so there was nothing to stop; it is"
                " kept. Say so in your reply if it is not the one to keep; its card has no"
                " delete button, so do not tell the owner to delete it there."
            )
        return f"Video {row.id} is not rendering ({row.error or 'it failed'}): nothing to stop."

    async def check_video_tool(arguments: dict, ctx: ToolContext) -> str:
        arguments = without_placeholder_draft(arguments)
        chat = _chat(ctx)
        if chat is None:
            return _NO_CHAT
        # Set by the pad wrapper alone: the pad file `html` was read from.
        given = arguments.get(PAD_SOURCE)
        from_pad = given if isinstance(given, str) and NAME.fullmatch(given) else None
        modes = [k for k in ("html", "draft_id", "recipe") if arguments.get(k)]
        if arguments.get("reference") is True:
            if modes:
                return "reference goes alone: it answers the JBFX reference and stores nothing."
            return ToolOutput(jb_fx_reference(), result_brief="JBFX reference")
        # draft_id with html is a revision that replaces the draft's whole page, so a page kept
        # in the pad ("pad:video.html") revises its draft without being typed out again.
        replacing = set(modes) == {"draft_id", "html"}
        if len(modes) != 1 and not replacing:
            return (
                "check_video needs exactly one of html (a new page), draft_id (a draft again from"
                " its pad file, or with edits or html to fix it), or recipe with params (a"
                " recipe's page as a draft)."
            )
        mode = "draft_id" if replacing else modes[0]
        edits = arguments.get("edits")
        if edits and (mode != "draft_id" or replacing):
            return (
                "edits go with a draft_id alone: they change a stored draft's page. To replace"
                " the page, give draft_id and html instead."
            )
        presenter = arguments.get("presenter")
        if presenter is not None and (mode != "draft_id" or replacing):
            return (
                "presenter goes with a draft_id (and its edits, if any): it adds a puppet to a"
                " stored draft's page. A recipe takes it in its params."
            )
        manifest = await current_manifest(ctx, chat)
        manifest_id = manifest.id if manifest else None
        source: str | None = None
        notes: list[str] = []
        try:
            if mode == "draft_id":
                async with scoped_session(maker, ctx.session) as session:
                    found = await find_chat_draft(session, drafts, _draft_wanted(arguments), chat)
                if isinstance(found, str):
                    return found
                key = found.id
                try:
                    page, source = page_source(await _page(blobs, found.html_sha256))
                except VideoProjectError as exc:
                    return f"The draft's page cannot be read: {exc}."
                if replacing:
                    page = arguments["html"] if isinstance(arguments["html"], str) else ""
                    if not page.strip():
                        return "html must be the page's text."
                    if from_pad and from_pad != source:
                        if source:
                            notes.append(
                                f"The draft now follows the pad file {from_pad}, not {source}."
                            )
                        source = from_pad
                else:
                    # The pad file is the page: edits land on it as it now stands, so a
                    # pad_edit made since the last check is never rolled back.
                    there = await pad_text(ctx, source) if source else None
                    if there is not None:
                        page = there
                    elif not edits and presenter is None:
                        return (
                            f"Draft {key} has no pad file to read"
                            + (f" ({source} is not in the pad)" if source else "")
                            + ": give edits to change its page, or html to replace it."
                        )
                    if edits:
                        page = apply_edits(page, edits, "page")
                    if presenter is not None:
                        # The lip-sync cues ride the manifest: the chat's, or the draft's own.
                        cues_from = manifest.manifest if manifest else None
                        if cues_from is None and found.manifest_id is not None:
                            async with scoped_session(maker, ctx.session) as session:
                                own = await assets.get(session, found.manifest_id)
                            if own is not None and own.agent_session_id == chat:
                                cues_from = own.manifest
                        try:
                            page = puppets.add_presenter(
                                page,
                                presenter,
                                cues_from,
                                await cast_for(ctx, puppets.wanted(presenter)),
                            )
                        except (puppets.PresenterError, puppets.RigError) as exc:
                            return f"{exc} Nothing was changed."
                if len(page.encode()) > MAX_HTML_BYTES:
                    return (
                        f"{'Those edits take' if edits else 'That takes'} the page over 2 MB;"
                        " nothing was changed."
                    )
                sha = await blobs.put(with_source(page, source).encode())
                async with scoped_session(maker, ctx.session) as session:
                    draft = await drafts.revise(
                        session,
                        key,
                        agent_session_id=chat,
                        html_sha256=sha,
                        manifest_id=manifest_id,
                    )
                if draft is None:
                    return _NO_DRAFT
                if manifest is None and draft.manifest_id is not None:
                    # The chat has no current manifest row visible, so the draft keeps its own.
                    async with scoped_session(maker, ctx.session) as session:
                        own = await assets.get(session, draft.manifest_id)
                    manifest = own if own is not None and own.agent_session_id == chat else None
            else:
                if mode == "html":
                    page = arguments["html"] if isinstance(arguments["html"], str) else ""
                    if not page.strip():
                        return "html must be the page's text."
                    source = from_pad
                else:
                    width, height = _size(arguments)
                    recipe, params = _recipe(arguments)
                    cast = await recipe_cast(ctx, recipe, params)
                    try:
                        page = build_recipe(
                            recipe,
                            params,
                            manifest.manifest if manifest else None,
                            width=width,
                            height=height,
                            cast=cast,
                        ).html
                    except RecipeError as exc:
                        return str(exc)
                    # One file per recipe, so trying recipes does not fill the pad: a new try
                    # is a new version of it.
                    source = pad_name(
                        ctx, f"recipe-{re.sub(r'[^A-Za-z0-9._-]', '-', recipe)[:40]}.html"
                    )
                if len(page.encode()) > MAX_HTML_BYTES:
                    return "The page is over 2 MB; make it smaller (no inline media)."
                sha = await blobs.put(with_source(page, source).encode())
                async with scoped_session(maker, ctx.session) as session:
                    draft = await drafts.create(
                        session, agent_session_id=chat, html_sha256=sha, manifest_id=manifest_id
                    )
        except (_Invalid, EditError) as exc:
            return str(exc)
        head = f"Draft {draft.id} stored" + (f", from the pad file {source}." if source else ".")
        if source:
            head += await to_pad(ctx, source, page, f"check_video {str(draft.id)[:8]}")
        head += "".join(f" {note}" for note in notes)
        if with_track(page, manifest.manifest if manifest else None)[1]:
            head += (
                " The page played no audio, so the chat's track plays from 0 s"
                ' (`<audio id="track">` is added at render); give the page its own `<audio>`'
                " to change that."
            )
        try:
            files = await build_project(
                page, manifest.manifest if manifest else None, blobs, depth=service.depth
            )
            # Off the loop: a project of long clips tars up to 1 GB.
            packed = await asyncio.to_thread(pack_project, files)
        except (VideoProjectError, VideoRenderError) as exc:
            return f"{head} It cannot become a video yet: {exc}."
        del files
        try:
            report = await client.lint(packed)
        except VideoRenderError as exc:
            log.info("agent.check_video.lint_failed", error=str(exc))
            if refused(exc):
                return (
                    f"{head} The renderer refused it: {exc}. Change the page: as it is, it"
                    " fails the same way every time."
                )
            return f"{head} The renderer could not lint it ({exc}); try again in a moment."
        errors, warnings, lines = _findings(report)
        duration = declared_duration(page)
        parts = [
            head,
            f"The page declares {duration:g} s." if duration else "The page declares no length.",
        ]
        if lines:
            parts.append(f"Lint: {errors} error(s), {warnings} warning(s):\n" + "\n".join(lines))
        else:
            parts.append("Lint is clean.")
        # What jb-fx.js could not do as written (the sidecar hears it from the page's console):
        # the page still renders, but with a default where the model asked for something else.
        listed = report.get("jbfx_issues")
        issues = [str(i)[:240] for i in listed[:_MAX_FINDINGS]] if isinstance(listed, list) else []
        if issues:
            parts.append(
                "JBFX issues (each fell back to what it names; fix the page, and see"
                " check_video reference=true for every helper's options):\n"
                + "\n".join(f"- {i}" for i in issues)
            )
        for hint in (jbfx_hint(page), gl_cut_hint(page), crossfade_gap_hint(page)):
            if hint:
                parts.append(hint)
        images: list = []
        if errors:
            parts.append(
                f"Fix them in {source} with pad_edit, then check_video draft_id={str(draft.id)[:8]}"
                " again, before taking stills."
                if source
                else "Fix them with check_video draft_id + edits before taking stills."
            )
        else:
            try:
                times = snapshot_times(arguments, duration or 10.0)
            except _Invalid as exc:
                return f"{head} {exc}"
            try:
                stills = await client.snapshots(packed, times)
            except VideoRenderError as exc:
                log.info("agent.check_video.snapshots_failed", error=str(exc))
                parts.append(f"The stills could not be taken ({exc}).")
            else:
                taken = ", ".join(f"{t:g}" for t, _ in stills)
                if ctx.can_see_images:
                    images = [v for _, png in stills if (v := model_view(png)) is not None]
                    parts.append(f"Stills at {taken} s are attached, in order: look at them.")
                else:
                    parts.append(
                        f"Stills were taken at {taken} s, but this model cannot see pictures;"
                        " go by the lint findings."
                    )
        if not errors:
            # The renderer refuses a page with lint errors, so make_video is offered only once
            # the page lints clean (the model rendered a broken draft on 2026-12-17).
            parts.append(
                "Next: make_video with this draft_id."
                + (follow(source, draft.id) if source else " Or check_video draft_id + edits.")
            )
        brief = f"{errors} errors" if errors else "lint clean"
        if issues:
            brief += f" · {len(issues)} JBFX issues"
        if images:
            brief += f" · {len(images)} stills"
        return ToolOutput("\n".join(parts), result_brief=brief, images=tuple(images))

    async def read_video_tool(arguments: dict, ctx: ToolContext) -> str:
        chat = _chat(ctx)
        if chat is None:
            return _NO_CHAT
        wanted = _text(arguments, "video_id").lower()
        if len(wanted) < _PREFIX_MIN or not _HEX_PREFIX.match(wanted):
            return "video_id must be a video id from this chat, or its first 8+ characters."
        async with scoped_session(maker, ctx.session) as session:
            row = await find_chat_video(session, videos, wanted, chat)
            if isinstance(row, str):
                return row
            found = await assets.get(session, row.manifest_id) if row.manifest_id else None
            manifest = found.manifest if found and found.agent_session_id == chat else None
        try:
            page = page_source(await _page(blobs, row.html_sha256))[0]
        except VideoProjectError as exc:
            return f"Video {row.id}'s page cannot be read: {exc}."
        # Keyed by the video, so reading it again is a new version of one file, not another
        # file filling the pad; a file already there may hold fixes, and the draft takes them.
        source = pad_name(ctx, f"video-{str(row.id)[:8]}.html")
        there = await pad_text(ctx, source) if source else None
        held = there if there is not None else page
        sha = await blobs.put(with_source(held, source).encode()) if source else row.html_sha256
        async with scoped_session(maker, ctx.session) as session:
            draft = await drafts.create(
                session,
                agent_session_id=chat,
                html_sha256=sha,
                manifest_id=row.manifest_id if manifest is not None else None,
                origin="read",
            )
        scenes = outline_from_html(page)
        lines = [
            f"Video {row.id}: {row.title or 'untitled'}, {row.status},"
            f" {_clock(row.duration_s or declared_duration(page))}, {row.width}x{row.height},"
            f" {row.quality}, recipe {row.recipe or 'none (a free-form page)'}.",
            f"Outline ({len(scenes)} scene{'s' if len(scenes) != 1 else ''}):",
            *(_scene(s) for s in scenes[:_MAX_SCENES]),
        ]
        if len(scenes) > _MAX_SCENES:
            lines.append(f"- ... and {len(scenes) - _MAX_SCENES} more")
        names = _names(manifest)
        lines.append("Assets: " + (", ".join(names) if names else "none"))
        if source:
            said = await to_pad(ctx, source, page, f"read_video {str(row.id)[:8]}", keep=True)
            held_by = (
                f"Draft {draft.id} holds its page, which is the pad file {source} (the page"
                " itself is not shown here)." + said + follow(source, draft.id)
            )
        else:
            held_by = (
                f"Draft {draft.id} holds its page: revise it with check_video draft_id + edits"
                " and render it with make_video. The page itself is not shown here."
            )
        lines.append(
            held_by
            + (
                f" For a {row.recipe} video, make_video recipe={row.recipe} with changed params"
                " is simpler."
                if row.recipe
                else ""
            )
        )
        return ToolOutput("\n".join(lines), result_brief=f"{len(scenes)} scenes")

    return {
        "make_video": make_video_tool,
        "video_status": video_status_tool,
        "stop_video": stop_video_tool,
        "check_video": check_video_tool,
        "read_video": read_video_tool,
    }


async def _page(blobs: BlobStore, sha: str) -> str:
    if not await blobs.exists(sha):
        raise VideoProjectError("the page is no longer stored")
    data = await blobs.get(sha)
    if len(data) > MAX_HTML_BYTES:
        raise VideoProjectError("the page is over 2 MB")
    return data.decode("utf-8", errors="replace")


async def find_chat_video(
    session: AsyncSession,
    videos: GeneratedVideoRepo,
    wanted: str,
    chat: uuid.UUID,
    *,
    crew: bool = False,
) -> GeneratedVideo | str:
    """The chat's video by full id or prefix. RLS makes every row the owner's; the chat check
    keeps another chat's video a miss, as its drafts are. With `crew` (jerv's own turn), a
    video its builders made in their sessions is the chat's too: it is how jerv checks on and
    watches one (BUILDER_AGENTS_PLAN B4c)."""
    miss = "No video with that id is in this chat."
    ours = {chat}
    crew_read = not crew

    async def _ours(row: GeneratedVideo) -> bool:
        nonlocal crew_read
        if row.agent_session_id not in ours and not crew_read:
            # Read only when a row is not the chat's own: most lookups never need it.
            crew_read = True
            rows = await session.execute(
                select(AgentSession.id).where(AgentSession.parent_session_id == chat)
            )
            ours.update(r for (r,) in rows.all())
        return row.agent_session_id in ours

    try:
        key = uuid.UUID(wanted)
    except ValueError:
        key = None
    if key is not None:
        row = await videos.get(session, key)
        return row if row is not None and await _ours(row) else miss
    matches = [
        r
        for r in await videos.recent(session, limit=_RECENT_SCAN)
        if str(r.id).startswith(wanted) and await _ours(r)
    ]
    if not matches:
        return miss
    if len(matches) > 1:
        return f"{len(matches)} videos in this chat start {wanted}; give more of the id."
    return matches[0]
