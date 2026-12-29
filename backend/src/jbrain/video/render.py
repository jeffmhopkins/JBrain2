"""Render a chat's video page to an MP4 on the `videorender` sidecar (HTML_VIDEO_PLAN.md §6).

`build_project` turns a page and its asset manifest into the project layout the v1 contract
fixes: every asset fetched through the BlobStore (rule 2) into `assets/`, and, when there is
a track, `audio/audio-data.js` and `vendor/jb-audio.js` with their script tags first in the
page's head, always `vendor/jb-fx.js`, which a page loads itself, and `vendor/jb-puppet.js`
when the page names it (a puppet recipe or presenter). A page that reaches for
the internet is refused here, before the sidecar sees it.

`VideoRenderService` runs the render as an api background task: the CPU work is the sidecar's,
and the api only polls it. Unlike music's jobs these survive a restart in the row itself, which
records the sidecar's job id, so the boot sweep can re-attach a render the sidecar still has
or say plainly that the box restarted under it. One render runs at a time, the sidecar's own
limit, and at most one more waits behind it; a request past that is refused at once. A queued
render holds only what names its bytes: the project is fetched and packed once it holds the
renderer, so two queued 1 GB projects never sit in memory together.

**Where the bytes come from.** This layer never takes a blob sha from its caller. A page comes
in as a draft id, checked against the chat, or as page text the service stores itself; assets
come in only as a manifest id, a row only V2's `video_assets` resolver writes, after resolving
every picture, clip and track under the chat's own read context. A caller that could name a
sha could otherwise render any blob on the box into a video it can watch. A re-render reuses
its source row's page and manifest, which this service recorded.

Errors on a row are one short sentence per kind of failure; the sidecar's own detail is logged.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import io
import json
import re
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import structlog
from PIL import Image, UnidentifiedImageError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain import blob_refs
from jbrain.db.session import SessionContext, scoped_session
from jbrain.models.agent import AgentSession
from jbrain.models.pad import NAME
from jbrain.models.video import (
    GeneratedVideo,
    GeneratedVideoRepo,
    VideoAssetsRepo,
    VideoDraftRepo,
)
from jbrain.notify import Notification, NotifyBus, notify_owner
from jbrain.storage import BlobStore
from jbrain.video import finish, page_root, puppets
from jbrain.video.audio_data import (
    AUDIO_DATA_PATH,
    DOWNBEAT_TRUST,
    JB_AUDIO_PATH,
    JB_FX_PATH,
    jb_audio_js,
    jb_fx_js,
)
from jbrain.video.master import master_data
from jbrain.video.mix import LoudnessError, apply_mix, audio_check, measure_file
from jbrain.video.recipes import with_track
from jbrain.videorender import (
    MAX_PROJECT_BYTES,
    MAX_SNAPSHOTS,
    QUALITIES,
    SPLICE_BASE,
    RenderJob,
    VideoRenderClient,
    VideoRenderError,
    pack_project,
    remote_references,
)

log = structlog.get_logger(__name__)

MAX_HTML_BYTES = 2 * 1024 * 1024
# Per audio or video file (plan §7); pictures are held to 40 MP where they are taken in.
MAX_ASSET_BYTES = 100 * 1024 * 1024
# Every picture, clip, narration line and the track together fit under this, so it binds only
# if one of those caps is raised; the sidecar's own ceiling is 2,000 files.
MAX_ENTRIES = 256
# Renders this process holds at once: the one on the renderer and one waiting.
MAX_LIVE = 2
QUEUE_WAIT_S = 600.0
POLL_S = 1.0
# A status poll that fails transiently is retried this many times, backing off, before the
# render is given up: a sidecar busy encoding can miss one answer without losing the video.
STATUS_RETRIES = 5
MAX_BACKOFF_S = 30.0
NOTIFY_KIND = "video_ready"

# The sidecar's own render timeout (deploy/videorender/server.py `_run_job`): 300 s plus 20 s
# per declared second of video, at most 900 s of it, a minute when the page declares none.
# The api waits that long plus a margin for the poster and the hand-off, so a sidecar that
# hangs without ever ending the job cannot hold the renderer for good.
SIDECAR_BASE_S = 300.0
SIDECAR_S_PER_VIDEO_S = 20.0
SIDECAR_MAX_VIDEO_S = 900.0
SIDECAR_DEFAULT_VIDEO_S = 60.0
FOLLOW_MARGIN_S = 300.0
MAX_FOLLOW_S = SIDECAR_BASE_S + SIDECAR_S_PER_VIDEO_S * SIDECAR_MAX_VIDEO_S + FOLLOW_MARGIN_S

# What a row says, one sentence per kind of failure.
RESTARTED = "the box restarted mid-render"
FAILED = "the renderer could not make this video"
UNREACHABLE = "the video renderer did not answer"
BUSY = "the renderer stayed busy with something else; ask again once it is free"
TOO_LONG = "the render ran past its time limit and was stopped"
CANCELLED = "the render was cancelled"
STOPPED = "the render was stopped before it finished"
CRASHED = "the render stopped on an unexpected error"
REFUSED = "the renderer refused the project"
QUEUE_FULL = "two videos are already rendering or waiting; ask again once one is done"
ALREADY = "a full-quality copy of this video is already rendering"

# The chat's recent videos a span looks through for the earlier render to splice into.
SPLICE_SCAN = 50
# Draft span clips this process made, by id, so their length is checked against the span and
# not the page; a restart forgets them (no column holds the span), and only a flag misfires.
CLIP_MEMORY = 256

# The live progress card's filmstrip: stills of the page at evenly spaced times, taken by the
# sidecar's snapshot command beside the render. The render streams its frames straight into
# FFmpeg, so there is no rendered frame on disk to show; the page is deterministic, so a
# snapshot at a time is the frame the render makes there. One snapshot call, at its ceiling.
STRIP_STILLS = MAX_SNAPSHOTS
STRIP_WIDTH = 384
STRIP_QUALITY = 70
# The snapshot call holds the packed project in the api until it answers (seconds, at most the
# sidecar's 240 s) and unpacks a second copy on the sidecar's scratch disk; past this a strip
# is not worth that, and the render goes on without one. 64 MB left a long video bare (the
# 11-minute briefing of 2026-12-22, with 39 narration WAVs, a track and a picture per card,
# never asked for a still); one render holds the renderer at a time, so this is one copy.
STRIP_MAX_PROJECT_BYTES = 512 * 1024 * 1024
# A strip refused for a busy check slot (409) is asked again this often for as long as the
# render runs: a check_video that overlapped the render's start cost its card every picture.
# An unreachable sidecar or a 5xx is tried STRIP_TRIES times in all; a timeout (504) is final,
# since the same page beside the same render would only keep a Chrome busy that long again.
STRIP_RETRY_S = 10.0
STRIP_TRIES = 3

_SCRIPTS = f'<script src="{AUDIO_DATA_PATH}"></script><script src="{JB_AUDIO_PATH}"></script>'

# A manifest name becomes a path in the project: one plain file name, nothing that climbs.
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_SHA = re.compile(r"^[0-9a-f]{64}$")
_HEAD = re.compile(r"<head(?:\s[^>]*)?>", re.IGNORECASE)
_HTML = re.compile(r"<html(?:\s[^>]*)?>", re.IGNORECASE)
_SCRIPT = re.compile(r"<script\b", re.IGNORECASE)


# An element listing pictures by asset name, `data-shots="p1.png p2.png"`, filled with one
# full-frame shot per name at build time, so a slideshow is one line in the page, not a
# hand-copied block per picture.
_SHOTS = re.compile(
    r"""(<[A-Za-z][\w-]*\b[^>]*?\sdata-shots\s*=\s*(["'])(.*?)\2[^>]*>)""", re.DOTALL
)
_SHOT = (
    '<div class="jbfx-shot" style="position:absolute;inset:0;overflow:hidden">'
    '<img src="assets/{name}"{depth} alt="" style="width:100%;height:100%;object-fit:cover;'
    'display:block"></div>'
)

# A picture marked data-depth gets a depth map made at build time (JBFX.depthParallax reads it).
# Each map costs the OCR sidecar ~0.3-1 s of CPU, so a page gets at most this many.
DepthFn = Callable[[bytes], Awaitable[bytes]]
MAX_DEPTH_MAPS = 12
# Under their own folder: a manifest name cannot hold a slash, so no asset can collide.
DEPTH_DIR = "assets/_depth/"
# A map is a few seconds of CPU at most; past this the sidecar is stuck, and the render waiting
# on it holds the renderer, so the rest of the page plays flat instead.
DEPTH_DEADLINE_S = 90.0
# The sidecar decodes the whole picture before shrinking it, so a huge one could exhaust it.
MAX_DEPTH_BYTES = 25 * 1024 * 1024
_IMG_TAG = re.compile(r"<img\b[^>]*>", re.IGNORECASE)
_QUOTED = re.compile(r""""[^"]*"|'[^']*'""")
_ATTR = re.compile(r"""\s([\w:.-]+)(?:\s*=\s*("[^"]*"|'[^']*'|[^\s"'>]+))?""")
_BODY_END = re.compile(r"</body\s*>", re.IGNORECASE)


def _probing() -> bool:
    # Imported here: the api package imports this module at startup.
    from jbrain.api.debug_video import probe_running  # noqa: PLC0415

    return probe_running()


class VideoProjectError(ValueError):
    """The page or its assets cannot make a project. The message is fit for Jerv or the card."""


class VideoBusyError(VideoProjectError):
    """The renderer has as much queued as it takes; the route answers 409."""


class _Stopped(Exception):
    """A render ended for a reason the row states in `message`; `detail` goes to the log, and
    a lint refusal's finding from it to the row too (`lint_refusal`)."""

    def __init__(self, message: str, detail: str = "") -> None:
        super().__init__(detail or message)
        self.message = message


def inject_audio_scripts(html: str) -> str:
    """The two audio scripts, first in the head: the page's own scripts read `window.__audio`
    and `JBAudio` as they load, so these must run before any of them."""
    head = _HEAD.search(html)
    first_script = _SCRIPT.search(html)
    if head is not None and (first_script is None or head.end() <= first_script.start()):
        at = head.end()
    elif first_script is not None:
        at = first_script.start()
    elif (root := _HTML.search(html)) is not None:
        at = root.end()
    else:
        at = 0
    return html[:at] + _SCRIPTS + html[at:]


def declared_seconds(html: str) -> float:
    """The page's declared length as the sidecar times it: a minute when it declares none,
    capped as it caps it (`check_project` refuses a page past the cap)."""
    seconds = page_root.declared_seconds(html)
    return min(SIDECAR_DEFAULT_VIDEO_S if seconds is None else seconds, SIDECAR_MAX_VIDEO_S)


def follow_limit_for(html: str) -> float:
    """How long the api follows a render of `html` before giving it up."""
    return SIDECAR_BASE_S + SIDECAR_S_PER_VIDEO_S * declared_seconds(html) + FOLLOW_MARGIN_S


def strip_times(seconds: float, count: int = STRIP_STILLS) -> list[float]:
    """The middle of each of `count` equal spans: a still at 0 s is often a blank first frame,
    and one at the very end can fall past the last frame the page draws."""
    if seconds <= 0:
        return []
    return [round((k + 0.5) * seconds / count, 3) for k in range(count)]


def strip_thumb(png: bytes) -> str | None:
    """A snapshot as a small JPEG data URI for the chat; None for bytes that are no picture."""
    try:
        with Image.open(io.BytesIO(png)) as image:
            image.thumbnail((STRIP_WIDTH, STRIP_WIDTH))
            out = io.BytesIO()
            image.convert("RGB").save(out, "JPEG", quality=STRIP_QUALITY)
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError):
        return None
    return "data:image/jpeg;base64," + base64.b64encode(out.getvalue()).decode("ascii")


@dataclass(frozen=True)
class RenderStrip:
    """What the progress card shows beside the frame count: the render's frame rate, so it can
    say where in the video the render is, and the stills taken so far, by time."""

    fps: int
    stills: tuple[tuple[float, str], ...] = ()


def expand_shots(html: str, manifest: dict[str, Any] | None) -> str:
    """`html` with every data-shots list filled with its pictures, each name checked against
    the manifest's pictures so a typo fails the check rather than rendering a blank shot."""
    pictures = {
        str(p.get("name")) for p in (manifest or {}).get("pictures") or [] if isinstance(p, dict)
    }

    def fill(match: re.Match[str]) -> str:
        names = match.group(3).split()
        if not names:
            raise VideoProjectError("a data-shots list names no pictures")
        unknown = [n for n in names if n not in pictures]
        if unknown:
            raise VideoProjectError(
                "data-shots names " + ", ".join(unknown[:3]) + ", which is not one of the"
                " video's pictures (use the names video_assets lists, like p1.png)"
            )
        depth = " data-depth" if "data-depth" in _attrs(match.group(1)) else ""
        return match.group(1) + "".join(_SHOT.format(name=n, depth=depth) for n in names)

    out, n = _SHOTS.subn(fill, html)
    if n < html.count("data-shots"):
        raise VideoProjectError(
            'a data-shots list must be written data-shots="p1.png p2.png", in quotes, on the'
            " element that holds the shots"
        )
    return out


def _attrs(tag: str) -> dict[str, tuple[int, int, str]]:
    """A tag's attributes: lower-cased name -> (start, end, unquoted value). Read from a copy
    with every quoted value blanked, so text inside one (an alt saying "data-depth") is never
    taken for an attribute; the values come from the tag itself."""
    blank = _QUOTED.sub(lambda m: m.group(0)[0] + " " * (len(m.group(0)) - 2) + m.group(0)[-1], tag)
    head = re.match(r"<[\w-]*", blank)
    start = head.end() if head else 0
    found: dict[str, tuple[int, int, str]] = {}
    for m in _ATTR.finditer(blank, start):
        value = tag[m.start(2) : m.end(2)].strip("\"'") if m.group(2) else ""
        found.setdefault(m.group(1).lower(), (m.start(), m.end(), value))
    return found


def _depth_picture(tag: str, pictures: set[str]) -> str | None:
    attrs = _attrs(tag)
    src = attrs.get("src", (0, 0, ""))[2]
    name = src.removeprefix("assets/")
    if "data-depth" in attrs and src.startswith("assets/") and name in pictures:
        return name
    return None


async def add_depth(
    html: str, files: dict[str, bytes], depth: DepthFn | None, pictures: set[str]
) -> str:
    """`html` with every picture marked data-depth pointed at a depth map added to `files`,
    and the maps loaded hidden at the end of the page so the renderer waits for them. A
    picture whose map could not be made keeps its bare mark, and the parallax plays it flat:
    depth is a flourish, never a reason for a video to fail."""
    wanted = [
        name
        for tag in _IMG_TAG.finditer(html)
        if (name := _depth_picture(tag.group(0), pictures))
        and len(files.get(f"assets/{name}", b"")) <= MAX_DEPTH_BYTES
    ]
    if not wanted or depth is None:
        return html
    maps: dict[str, str] = {}
    try:
        async with asyncio.timeout(DEPTH_DEADLINE_S):
            for name in list(dict.fromkeys(wanted))[:MAX_DEPTH_MAPS]:
                png = await depth(files[f"assets/{name}"])
                path = f"{DEPTH_DIR}{name}.png"
                files[path] = png
                maps[name] = path
    # One failure stops the rest: a sidecar that is down or stuck would fail each in turn,
    # each a timeout long, with the renderer held all the while.
    except Exception as exc:  # noqa: BLE001 - any failure leaves the pictures flat
        log.info("video.depth_failed", made=len(maps), error=repr(exc))

    def point(tag: re.Match[str]) -> str:
        name = _depth_picture(tag.group(0), pictures)
        if name not in maps:
            return tag.group(0)
        start, end, _ = _attrs(tag.group(0))["data-depth"]
        return f'{tag.group(0)[:start]} data-depth="{maps[name]}"{tag.group(0)[end:]}'

    html = _IMG_TAG.sub(point, html)
    if not maps:
        return html
    hidden = "".join(
        f'<img data-depth-map="{p}" src="{p}" alt="" style="display:none">' for p in maps.values()
    )
    end = _BODY_END.search(html)
    return html[: end.start()] + hidden + html[end.start() :] if end else html + hidden


def _helper() -> bytes:
    try:
        return jb_audio_js()
    except OSError as exc:
        raise VideoProjectError("the jb-audio helper is not installed in this build") from exc


def _fx() -> bytes:
    try:
        return jb_fx_js()
    except OSError as exc:
        raise VideoProjectError("the jb-fx helper library is not installed in this build") from exc


def _entries(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for key in ("pictures", "clips", "narration"):
        listed = manifest.get(key) or []
        if not isinstance(listed, list):
            raise VideoProjectError(f"the manifest's {key} is not a list")
        entries.extend(listed)
    track = manifest.get("track")
    if track:
        entries.append(track)
    more = manifest.get("more_tracks") or []
    if not isinstance(more, list):
        raise VideoProjectError("the manifest's more_tracks is not a list")
    entries.extend(more)
    if len(entries) > MAX_ENTRIES:
        raise VideoProjectError(f"a video takes at most {MAX_ENTRIES} assets")
    for entry in entries:
        if not isinstance(entry, dict):
            raise VideoProjectError("a manifest entry is not an object")
    return entries


async def _size(blobs: BlobStore, sha: object) -> int | None:
    """A stored blob's size without reading it; None when it is not stored."""
    if not isinstance(sha, str) or not _SHA.match(sha) or not await blobs.exists(sha):
        return None
    try:
        return (await asyncio.to_thread(blobs.path_for(sha).stat)).st_size
    except OSError:
        return None


@dataclass(frozen=True)
class _Part:
    path: str
    sha256: str
    size: int
    what: str


async def _part(blobs: BlobStore, path: str, sha: object, what: str) -> _Part:
    size = await _size(blobs, sha)
    if size is None:
        raise VideoProjectError(f"{what} is no longer stored")
    if size > MAX_ASSET_BYTES:
        raise VideoProjectError(f"{what} is over 100 MB")
    return _Part(path, str(sha), size, what)


def _check_page(html: str) -> None:
    if len(html.encode()) > MAX_HTML_BYTES:
        raise VideoProjectError("the page is over 2 MB")
    root = page_root.find_root(html)
    seconds = root.seconds() if root is not None else None
    if seconds is not None and seconds > SIDECAR_MAX_VIDEO_S:
        raise VideoProjectError(
            f"the page declares data-duration {seconds:g} s, and a video runs at most"
            f" {SIDECAR_MAX_VIDEO_S:g} s ({SIDECAR_MAX_VIDEO_S / 60:g} minutes); shorten it"
        )
    size = root.size() if root is not None else None
    if size is not None and (size[0] % 2 or size[1] % 2):
        raise VideoProjectError(
            f"the page's root declares {size[0]}x{size[1]}, and the encoder needs both sides"
            " even; make data-width and data-height even numbers"
        )
    try:
        finish.check_page(html)
    except finish.FinishError as exc:
        raise VideoProjectError(str(exc)) from None
    remote = remote_references(html)
    if remote:
        raise VideoProjectError(
            "the page references the internet, which the renderer cannot reach: "
            + ", ".join(remote[:3])
        )


async def check_project(
    html: str, manifest: dict[str, Any] | None, blobs: BlobStore
) -> list[_Part]:
    """Everything `build_project` would refuse, found without reading an asset: the files the
    project takes from the BlobStore, each stat'd, with their total held under 1 GB."""
    _check_page(html)
    expand_shots(html, manifest)
    manifest = manifest or {}
    parts: list[_Part] = []
    seen: set[str] = set()
    for entry in _entries(manifest):
        name = entry.get("name")
        if not isinstance(name, str) or not _NAME.match(name):
            raise VideoProjectError(f"asset name {name!r} is not a plain file name")
        if name in seen:
            raise VideoProjectError(f"two assets are both named {name}")
        seen.add(name)
        parts.append(await _part(blobs, f"assets/{name}", entry.get("sha256"), f"asset {name}"))
    track = manifest.get("track")
    if track:
        sha = track.get("audio_data_sha256")
        parts.append(await _part(blobs, AUDIO_DATA_PATH, sha, "the track's audio data"))
    if sum(p.size for p in parts) > MAX_PROJECT_BYTES:
        raise VideoProjectError("the project is over 1 GB")
    return parts


async def build_project(
    html: str,
    manifest: dict[str, Any] | None,
    blobs: BlobStore,
    *,
    jb_audio: bytes | None = None,
    jb_fx: bytes | None = None,
    depth: DepthFn | None = None,
    step: Callable[[], None] | None = None,
) -> dict[str, bytes]:
    """The project's files (path -> bytes), laid out as the v1 contract says (with the puppet
    helper when the page loads it). `jb_audio` and `jb_fx` override the packaged helpers, for
    tests and for a build that ships them elsewhere;
    `depth` makes the depth maps for pictures marked data-depth (None leaves them flat).
    `step` is called between the build's long steps and may raise to stop it there: a render
    stopped while it packs frees the renderer at the next one, not after the whole build."""
    tick = step or (lambda: None)
    parts = await check_project(html, manifest, blobs)
    files: dict[str, bytes] = {}
    stored: dict[str, tuple[str, Path]] = {}
    total = 0
    for part in parts:
        tick()
        # Checked again as it is read: the stat above may be minutes old by now.
        size = (await _part(blobs, part.path, part.sha256, part.what)).size
        if total + size > MAX_PROJECT_BYTES:
            raise VideoProjectError("the project is over 1 GB")
        data = await blobs.get(part.sha256)
        if len(data) > MAX_ASSET_BYTES:
            raise VideoProjectError(f"{part.what} is over 100 MB")
        total += len(data)
        files[part.path] = data
        stored[part.path] = (part.sha256, blobs.path_for(part.sha256))
    tick()
    html, _ = with_track(expand_shots(html, manifest), manifest)
    pictures = {str(p.get("name")) for p in (manifest or {}).get("pictures") or []}
    html = await add_depth(html, files, depth, pictures)
    tick()
    html, _ = await apply_mix(html, files, stored=stored, bars=_track_bars(manifest))
    tick()
    # Read after the mix, which moves the joins: the reactions follow what is heard.
    master = await master_data(html, manifest, files, blobs, stored=stored)
    if master is not None:
        files[AUDIO_DATA_PATH] = master
    tick()
    if manifest and manifest.get("track"):
        files[JB_AUDIO_PATH] = jb_audio if jb_audio is not None else _helper()
        html = inject_audio_scripts(html)
    files[JB_FX_PATH] = jb_fx if jb_fx is not None else _fx()
    if puppets.JB_PUPPET_PATH in html:
        files[puppets.JB_PUPPET_PATH] = puppets.jb_puppet_js()
    files["index.html"] = page_root.canonical_root(html).encode()
    return files


def _track_bars(manifest: dict[str, Any] | None) -> dict[str, list[float]]:
    """Each of the chat's songs' bar lines (its beats when it has too few bars), by the src a
    page plays it as, so the mix lands a crossfade on the bar."""
    songs = [(manifest or {}).get("track"), *((manifest or {}).get("more_tracks") or [])]
    found: dict[str, list[float]] = {}
    for track in songs:
        if not isinstance(track, dict) or not isinstance(track.get("name"), str):
            continue
        # Bars only when it is sure which beat starts them; a beat is still a safe place to
        # cross.
        trusted = float(track.get("downbeat_confidence") or 0.0) >= DOWNBEAT_TRUST
        for key in ("downbeats", "beats") if trusted else ("beats",):
            times = track.get(key)
            if isinstance(times, list) and len(times) >= 2:
                with contextlib.suppress(TypeError, ValueError):
                    found[f"assets/{track['name']}"] = [float(t) for t in times]
                break
    return found


@dataclass
class _Live:
    """What this process knows of a render beyond its row."""

    done: asyncio.Event
    ctx: SessionContext
    notify: bool
    # The chat that started it, so that chat's `wait` ends when the render does.
    chat: uuid.UUID | None = None
    # How it ended, once `done` is set: True made, False failed or stopped.
    ok: bool | None = None
    html_sha256: str = ""
    manifest: dict[str, Any] | None = field(default=None, repr=False)
    fps: int = 30
    quality: str = "draft"
    job_id: str | None = None
    queued: bool = True
    cancelled: bool = False
    strip: tuple[tuple[float, str], ...] = ()
    # The snapshot call filling `strip`: it holds the packed project, so it is canceled when
    # the render ends. That frees the api's copy; the sidecar's snapshot runs on to its own end
    # in the spare slot it was given, so it never stands in check_video's way.
    strip_task: asyncio.Task[None] | None = field(default=None, repr=False)
    # A span render (`SpanPlan`): the seconds asked for, and the earlier render's file it is
    # spliced into (None renders the span as a clip of its own).
    span: tuple[float, float] | None = None
    base_sha256: str | None = None
    span_note: str = ""
    # The seconds the card's stills are of: the span, until the sidecar renders a splice whole.
    # A splice's stills wait on `planned`, the sidecar's word on which it came to.
    strip_span: tuple[float, float] | None = None
    planned: asyncio.Event = field(default_factory=asyncio.Event, repr=False)

    def note_plan(self, job: RenderJob) -> None:
        if self.planned.is_set() or self.base_sha256 is None:
            return
        if job.span_note:
            self.strip_span = None
        elif job.span is None:
            return
        self.planned.set()


@dataclass(frozen=True)
class SpanPlan:
    """What a span ask comes to. `span` None renders the page whole; `base_sha256` None
    renders the span alone as a clip. `note` is the sentence for the model either way."""

    span: tuple[float, float] | None = None
    base_sha256: str | None = None
    base_id: uuid.UUID | None = None
    note: str = ""


def check_span(span: tuple[float, float], seconds: float | None) -> tuple[float, float]:
    """The asked span, inside the page's declared length, or a sentence saying what to fix."""
    if seconds is None:
        raise VideoProjectError(
            "a span needs the page's root to declare data-duration, so its seconds mean"
            " something; give the root data-duration with check_video edits"
        )
    start, end = (round(float(t), 3) for t in span)
    if not 0 <= start < end:
        raise VideoProjectError("a span is [from_s, to_s] with 0 <= from_s < to_s")
    if start >= seconds:
        raise VideoProjectError(f"the span starts at {start:g} s, past the page's {seconds:g} s")
    return start, min(end, seconds)


def _asset_keys(manifest: dict[str, Any] | None) -> dict[str, tuple[object, object]]:
    found: dict[str, tuple[object, object]] = {}
    for key in ("pictures", "clips", "narration"):
        for entry in (manifest or {}).get(key) or []:
            if isinstance(entry, dict):
                found[str(entry.get("name"))] = (entry.get("sha256"), None)
    return found


def _track_key(manifest: dict[str, Any] | None) -> tuple[object, ...] | None:
    track = (manifest or {}).get("track")
    if not isinstance(track, dict):
        return None
    more = tuple(
        (t.get("name"), t.get("sha256"))
        for t in (manifest or {}).get("more_tracks") or []
        if isinstance(t, dict)
    )
    return (track.get("name"), track.get("sha256"), track.get("audio_data_sha256"), more)


def assets_kept(old: dict[str, Any] | None, new: dict[str, Any] | None) -> bool:
    """Whether every asset the earlier render played is still the same bytes under the same
    name, and the track the same track. A new picture is fine (only the span can show it);
    a replaced one, or another track, changes frames or sound outside the span."""
    if _track_key(old) != _track_key(new):
        return False
    kept = _asset_keys(new)
    return all(kept.get(name) == key for name, key in _asset_keys(old).items())


# The pad file a draft follows, kept in the draft's stored page as a comment after </html> (one
# before the doctype would put the page in quirks mode). video_drafts has no column for it, and
# the page goes wherever the draft does, so no migration is needed to carry it. Here, beside
# the render, because a span's earlier video must be of the same pad file's page.
_SOURCE_MARK = re.compile(rf"\n<!-- jbrain pad: ({NAME.pattern}) -->\n?\Z")


def page_source(stored: str) -> tuple[str, str | None]:
    """A stored page as the pad holds it, and the pad file its draft follows (None if none).
    Only the last mark is the api's own (`with_source` writes it after stripping the rest);
    marks before it were typed into the page, and are dropped with it, never read."""
    found = _SOURCE_MARK.search(stored)
    source = found.group(1) if found else None
    while found:
        stored = stored[: found.start()]
        found = _SOURCE_MARK.search(stored)
    return stored, source


def with_source(page: str, source: str | None) -> str:
    """The page to store for a draft that follows `source`; a mark the text already carried,
    typed in by the model, is never kept."""
    page = page_source(page)[0]
    return f"{page}\n<!-- jbrain pad: {source} -->\n" if source else page


# Root attributes that shape every frame or the whole sound: a change to one shows outside any
# span, so the earlier video no longer matches the page there.
_WHOLE_VIDEO = ("data-composition-id", "data-width", "data-height", "data-finish", "data-mix")


def _root_look(page: str) -> dict[str, object]:
    root = page_root.find_root(page)
    if root is None:
        return {}
    look: dict[str, object] = {k: root.attrs.get(k, "").strip() for k in _WHOLE_VIDEO}
    look["data-duration"] = root.seconds()
    with contextlib.suppress(ValueError):
        # The same finish written with other spacing or key order is the same look.
        look["data-finish"] = json.loads(str(look["data-finish"]) or "null")
    return look


def root_misfit(old_page: str, new_page: str) -> str:
    """The root attributes the page changed that the whole video shows, or "" for none."""
    old, new = _root_look(old_page), _root_look(new_page)
    changed = [k for k in (*_WHOLE_VIDEO, "data-duration") if old.get(k) != new.get(k)]
    return ", ".join(changed)


def splice_misfit(row: GeneratedVideo, *, width: int, height: int, fps: int, seconds: float) -> str:
    """Why `row` cannot be the earlier render a span is spliced into, or "" when it can."""
    if row.status != "ready" or not (row.source_sha256 or row.blob_sha256):
        return f"video {row.id} is not a finished video"
    if row.quality != "standard":
        return f"video {row.id} is a draft, and a span splices into a full-quality video"
    if (row.width, row.height, row.fps) != (width, height, fps):
        return f"video {row.id} is {row.width}x{row.height} at {row.fps} fps and this page is not"
    if row.duration_s is None or abs(row.duration_s - seconds) > 0.5 / fps:
        return f"video {row.id} runs {row.duration_s or 0:g} s and the page {seconds:g} s"
    return ""


# The finding runs to the CLI's "Run hyperframes lint" trailer, its diagnostic line or a blank
# line, whichever comes first: never into the diagnostic's JSON, which names work paths.
_LINT_REFUSAL = re.compile(
    r"Cannot render: [^.]*\.\s*(.+?)(?:\s*Run hyperframes lint|\s*@hf-diagnostic|\n\s*\n|$)",
    re.S,
)


def lint_refusal(detail: str) -> str | None:
    """The finding HyperFrames' strict lint refused the page for, from the render's output:
    the model fixes a page it can read the reason for, where "could not make" alone left it
    guessing (a puppet page, 2026-12-29)."""
    found = _LINT_REFUSAL.search(detail)
    if found is None:
        return None
    return " ".join(found.group(1).split())[:300] or None


def _row_message(exc: BaseException) -> str:
    if isinstance(exc, VideoProjectError):
        return str(exc)
    if isinstance(exc, _Stopped):
        why = lint_refusal(str(exc)) if exc.message == FAILED else None
        return f"{FAILED}: its lint refused the page. {why}" if why else exc.message
    if isinstance(exc, VideoRenderError):
        if exc.status == 404:
            return RESTARTED  # the sidecar lost the job: it was recreated under the render
        if exc.status == 409:
            return BUSY
        if exc.status is None or exc.status >= 500:
            return UNREACHABLE
        return FAILED
    return CRASHED


def _check_quality(quality: str) -> None:
    if quality not in QUALITIES:
        raise VideoProjectError(f"quality must be one of {sorted(QUALITIES)}")


def _transient(exc: VideoRenderError) -> bool:
    return exc.status is None or exc.status >= 500


_NOT_REFUSED = (401, 403, 404, 409)


def refused(exc: VideoRenderError) -> bool:
    """A refusal of the project itself (too long, too big), which a retry cannot change. A 409
    is a busy slot, a 404 a lost job and a 401 or 403 the api's own credentials: none is the
    page's to fix."""
    return exc.status is not None and 400 <= exc.status < 500 and exc.status not in _NOT_REFUSED


class VideoRenderService:
    def __init__(
        self,
        maker: async_sessionmaker[AsyncSession],
        blobs: BlobStore,
        client: VideoRenderClient,
        *,
        notify: NotifyBus | None = None,
        videos: GeneratedVideoRepo | None = None,
        assets: VideoAssetsRepo | None = None,
        drafts: VideoDraftRepo | None = None,
        poll_s: float = POLL_S,
        queue_wait_s: float = QUEUE_WAIT_S,
        follow_limit_s: float | None = None,
        jb_audio: bytes | None = None,
        depth: DepthFn | None = None,
        strip_retry_s: float = STRIP_RETRY_S,
    ) -> None:
        self._maker = maker
        self._blobs = blobs
        self._client = client
        self._notify = notify
        self._videos = videos or GeneratedVideoRepo()
        self._assets = assets or VideoAssetsRepo()
        self._drafts = drafts or VideoDraftRepo()
        self._poll_s = poll_s
        self._strip_retry_s = strip_retry_s
        self._queue_wait_s = queue_wait_s
        # Overrides the per-page limit, for tests.
        self._follow_limit_s = follow_limit_s
        self._jb_audio = jb_audio
        # Public so check_video's build makes the same maps the render will.
        self.depth = depth
        # The sidecar renders one job at a time; holding this is holding the renderer.
        self._lock = asyncio.Lock()
        # When the holder will have let the renderer go, pushed on as it makes progress: a
        # render queued behind a 14-minute one waits it out, not a flat ten minutes.
        self._held_until = 0.0
        self._live: dict[uuid.UUID, _Live] = {}
        self._clips: dict[uuid.UUID, tuple[float, float]] = {}
        # Requests between their queue check and their row: they count against the queue.
        self._admitting = 0
        # (source video, quality) pairs a full-quality ask is preparing, held from before its
        # first await so two quick taps on one draft cannot both pass the duplicate check.
        self._rerendering: set[tuple[str, str]] = set()
        self._tasks: set[asyncio.Task[None]] = set()

    @property
    def enabled(self) -> bool:
        return self._client.enabled

    def live(self, video_id: uuid.UUID) -> dict[str, object] | None:
        """This process's view of a render, for the debug route."""
        live = self._live.get(video_id)
        if live is None:
            return None
        return {"queued": live.queued, "job_id": live.job_id, "notify": live.notify}

    def ended(self, video_id: uuid.UUID) -> asyncio.Event | None:
        """Set once the render stops running here; None when it is not running here."""
        live = self._live.get(video_id)
        return live.done if live is not None else None

    def strip(self, video_id: uuid.UUID) -> RenderStrip | None:
        """The live card's frame rate and filmstrip, while this process is following the
        render; None once it is not."""
        live = self._live.get(video_id)
        if live is None:
            return None
        return RenderStrip(fps=live.fps, stills=live.strip)

    async def _manifest(
        self, session: AsyncSession, manifest_id: uuid.UUID | None, chat: uuid.UUID | None
    ) -> dict[str, Any] | None:
        if manifest_id is None:
            return None
        found = await self._assets.get(session, manifest_id)
        # A chat renders only its own chat's assets, and no chat matches no manifest.
        if found is None or chat is None or found.agent_session_id != chat:
            raise VideoProjectError("the chat's video assets are gone")
        return found.manifest

    async def _read_page(self, sha: str) -> str:
        size = await _size(self._blobs, sha)
        if size is None:
            raise VideoProjectError("the page is no longer stored")
        if size > MAX_HTML_BYTES:
            raise VideoProjectError("the page is over 2 MB")
        return (await self._blobs.get(sha)).decode("utf-8", errors="replace")

    async def start_render(
        self,
        ctx: SessionContext,
        *,
        agent_session_id: uuid.UUID,
        width: int,
        height: int,
        draft_id: uuid.UUID | None = None,
        html: str | None = None,
        manifest_id: uuid.UUID | None = None,
        fps: int = 30,
        quality: str = "draft",
        title: str = "",
        recipe: str | None = None,
        notify_when_done: bool = False,
        span: tuple[float, float] | None = None,
        into_video_id: uuid.UUID | None = None,
    ) -> GeneratedVideo:
        """Check the project, record a `rendering` row and start the render in the background.

        `span` renders only those seconds of the page. At standard quality it is spliced into
        the earlier render, `into_video_id` or else the chat's newest that fits (`SpanPlan`),
        and with none that fits the page renders whole; as a draft it is a clip of its own.
        `span_note` says afterwards which it came to.

        The page is exactly one of `draft_id` (the chat's own draft, whose manifest is used
        unless `manifest_id` names another of the chat's) or `html`, page text this stores.
        A recipe's page is passed as `html` with `recipe` naming it. A project that cannot be
        built raises `VideoProjectError` and records nothing; a full queue raises
        `VideoBusyError`; everything after the row lands on the row."""
        if (draft_id is None) == (html is None):
            raise VideoProjectError("give the page as a draft or as page text, not both")
        _check_quality(quality)
        async with self._admit():
            async with scoped_session(self._maker, ctx) as session:
                if draft_id is not None:
                    draft = await self._drafts.get(
                        session, draft_id, agent_session_id=agent_session_id
                    )
                    if draft is None:
                        raise VideoProjectError("the chat's video draft is gone")
                    page_sha: str | None = draft.html_sha256
                    manifest_id = manifest_id or draft.manifest_id
                else:
                    page_sha = None
                manifest = await self._manifest(session, manifest_id, agent_session_id)
            page = html if html is not None else await self._read_page(page_sha or "")
            parts = await check_project(page, manifest, self._blobs)
            plan = SpanPlan()
            if span is not None:
                plan = await self._plan_span(
                    ctx,
                    page,
                    check_span(span, page_root.declared_seconds(page)),
                    quality=quality,
                    chat=agent_session_id,
                    manifest=manifest,
                    size=(width, height, fps),
                    into=into_video_id,
                    project_bytes=sum(p.size for p in parts),
                )
            if page_sha is None:
                page_sha = await self._blobs.put(page.encode())
            return await self._record(
                ctx,
                html_sha256=page_sha,
                manifest=manifest,
                manifest_id=manifest_id,
                agent_session_id=agent_session_id,
                width=width,
                height=height,
                fps=fps,
                quality=quality,
                title=title,
                recipe=recipe,
                notify=notify_when_done,
                plan=plan,
            )

    async def _plan_span(
        self,
        ctx: SessionContext,
        page: str,
        span: tuple[float, float],
        *,
        quality: str,
        chat: uuid.UUID,
        manifest: dict[str, Any] | None,
        size: tuple[int, int, int],
        into: uuid.UUID | None,
        project_bytes: int,
    ) -> SpanPlan:
        clock = f"{span[0]:g}-{span[1]:g} s"
        if quality == "draft":
            return SpanPlan(span=span, note=f"a draft clip of {clock} alone")
        seconds = page_root.declared_seconds(page) or 0.0
        width, height, fps = size
        why = "this chat has no full-quality video of this page's size and length to splice into"
        # Videos that fit but cannot be told to be this page's: one alone is spliced into, but
        # of two same-shape shorts in a chat, guessing would splice a span of one into the other.
        unsure: list[SpanPlan] = []
        async with scoped_session(self._maker, ctx) as session:
            if into is not None:
                found = await self._videos.get(session, into)
                rows = [found] if found is not None and found.agent_session_id == chat else []
                if not rows:
                    why = f"video {into} is not one of this chat's videos"
            else:
                rows = await self._videos.in_chat(session, chat, limit=SPLICE_SCAN)
            shaped = False
            for row in rows:
                misfit = splice_misfit(row, width=width, height=height, fps=fps, seconds=seconds)
                # Past the shape, the newest video of this page's shape says why it did not fit.
                says = into is not None or (not misfit and not shaped)
                shaped = shaped or not misfit
                if not misfit:
                    misfit = await self._assets_misfit(session, row, chat, manifest)
                kin = into is not None
                if not misfit:
                    misfit, same = await self._page_misfit(row, page, named=kin)
                    kin = kin or same
                if not misfit:
                    base = row.source_sha256 or row.blob_sha256 or ""
                    base_size = await _size(self._blobs, base)
                    if base_size is None:
                        misfit = f"video {row.id}'s file is no longer stored"
                    elif project_bytes + base_size > MAX_PROJECT_BYTES:
                        misfit = f"video {row.id} and the project together are over 1 GB"
                    else:
                        plan = SpanPlan(
                            span=span,
                            base_sha256=base,
                            base_id=row.id,
                            note=f"{clock} rendered and spliced into a copy of video {row.id}",
                        )
                        if kin:
                            return plan
                        unsure.append(plan)
                        continue
                if says:
                    why = misfit
        if len(unsure) == 1:
            return unsure[0]
        if unsure:
            ids = ", ".join(str(p.base_id) for p in unsure[:3])
            why = (
                f"{len(unsure)} earlier videos fit ({ids}) and none is known to be this page's;"
                " pass into_video_id to name the one to splice into"
            )
        return SpanPlan(note=f"rendered whole: {why}")

    async def _page_misfit(
        self, row: GeneratedVideo, page: str, *, named: bool
    ) -> tuple[str, bool]:
        """Why `row`'s page rules it out as the earlier render of `page` ("" if it does not),
        and whether it is known to be the same page: the same text, or a draft of the same
        pad file. One the model named is taken as this page's unless its root differs."""
        try:
            old = await self._read_page(row.html_sha256)
        except VideoProjectError:
            return f"video {row.id}'s page is no longer stored", False
        old_source, source = page_source(old)[1], page_source(page)[1]
        if not named and old_source and source and old_source != source:
            return f"video {row.id} is of another page (the pad file {old_source})", False
        if changed := root_misfit(old, page):
            return (
                f"the page's root changed {changed} since video {row.id}, and every frame"
                " shows that",
                False,
            )
        return "", old == page or (source is not None and source == old_source)

    async def _assets_misfit(
        self,
        session: AsyncSession,
        row: GeneratedVideo,
        chat: uuid.UUID,
        manifest: dict[str, Any] | None,
    ) -> str:
        try:
            old = await self._manifest(session, row.manifest_id, chat)
        except VideoProjectError:
            return f"video {row.id}'s assets are gone"
        if not assets_kept(old, manifest):
            return f"video {row.id} played assets or a track this page no longer has"
        return ""

    def clip_span(self, video_id: uuid.UUID) -> tuple[float, float] | None:
        """The span a draft clip rendered alone, while this process remembers it."""
        return self._clips.get(video_id)

    def span_note(self, video_id: uuid.UUID) -> str:
        """What a span ask came to, while this process follows the render."""
        live = self._live.get(video_id)
        return live.span_note if live is not None else ""

    async def rerender(
        self, ctx: SessionContext, video_id: str, *, quality: str = "standard"
    ) -> GeneratedVideo | None:
        """The same page and assets again, at `quality`, as a new video. None for an id the
        context cannot see. The owner asked from the card and may leave it, so it notifies."""
        _check_quality(quality)
        try:
            key = (str(uuid.UUID(str(video_id))), quality)
        except ValueError:
            return None
        if key in self._rerendering:
            raise VideoBusyError(ALREADY)
        self._rerendering.add(key)
        try:
            return await self._rerender(ctx, video_id, quality)
        finally:
            self._rerendering.discard(key)

    async def _rerender(
        self, ctx: SessionContext, video_id: str, quality: str
    ) -> GeneratedVideo | None:
        async with self._admit():
            async with scoped_session(self._maker, ctx) as session:
                source = await self._videos.get(session, video_id)
                if source is None:
                    return None
                for other in await self._videos.rendering(session):
                    if (other.html_sha256, other.manifest_id, other.quality) == (
                        source.html_sha256,
                        source.manifest_id,
                        quality,
                    ) and other.id != source.id:
                        raise VideoBusyError(ALREADY)
                manifest = await self._manifest(
                    session, source.manifest_id, source.agent_session_id
                )
            page = await self._read_page(source.html_sha256)
            await check_project(page, manifest, self._blobs)
            return await self._record(
                ctx,
                html_sha256=source.html_sha256,
                manifest=manifest,
                manifest_id=source.manifest_id,
                agent_session_id=source.agent_session_id,
                width=source.width,
                height=source.height,
                fps=source.fps,
                quality=quality,
                title=source.title,
                recipe=source.recipe,
                notify=True,
            )

    @contextlib.asynccontextmanager
    async def _admit(self) -> AsyncIterator[None]:
        if not self._client.enabled:
            raise VideoProjectError("video rendering is not configured on this box")
        if len(self._live) + self._admitting >= MAX_LIVE:
            raise VideoBusyError(QUEUE_FULL)
        self._admitting += 1
        try:
            yield
        finally:
            self._admitting -= 1

    async def _record(
        self,
        ctx: SessionContext,
        *,
        html_sha256: str,
        manifest: dict[str, Any] | None,
        manifest_id: uuid.UUID | None,
        agent_session_id: uuid.UUID | None,
        width: int,
        height: int,
        fps: int,
        quality: str,
        title: str,
        recipe: str | None,
        notify: bool,
        plan: SpanPlan | None = None,
    ) -> GeneratedVideo:
        async with scoped_session(self._maker, ctx) as session:
            row = await self._videos.insert(
                session,
                html_sha256=html_sha256,
                width=width,
                height=height,
                fps=fps,
                quality=quality,
                agent_session_id=agent_session_id,
                manifest_id=manifest_id,
                title=title,
                recipe=recipe,
            )
        live = _Live(
            done=asyncio.Event(),
            ctx=ctx,
            notify=notify,
            chat=agent_session_id,
            html_sha256=html_sha256,
            manifest=manifest,
            fps=fps,
            quality=quality,
            span=plan.span if plan else None,
            base_sha256=plan.base_sha256 if plan else None,
            span_note=plan.note if plan else "",
            strip_span=plan.span if plan else None,
        )
        self._live[row.id] = live
        if plan is not None and plan.span is not None and plan.base_sha256 is None:
            self._clips[row.id] = plan.span
            while len(self._clips) > CLIP_MEMORY:
                del self._clips[next(iter(self._clips))]
        self._spawn(self._run(row.id, live))
        return row

    async def wait(self, video_id: uuid.UUID | str, timeout_s: float) -> bool:
        """Wait up to `timeout_s` for a render; True once it is no longer running here. A wait
        that runs out marks the render for a notification when it does finish, since the tool
        that asked has moved on."""
        key = video_id if isinstance(video_id, uuid.UUID) else uuid.UUID(str(video_id))
        live = self._live.get(key)
        if live is None:
            return True
        try:
            await asyncio.wait_for(live.done.wait(), timeout=max(0.0, timeout_s))
        except TimeoutError:
            live.notify = True
            return False
        return True

    def running_for(self, chat: uuid.UUID) -> list[tuple[uuid.UUID, _Live]]:
        """The renders `chat` started that are still going here, for its `wait` to end on."""
        return [(k, v) for k, v in self._live.items() if v.chat == chat and not v.done.is_set()]

    async def cancel(self, video_id: uuid.UUID) -> None:
        """Stop a render this process runs (its row is being deleted): nothing more is stored
        for it."""
        live = self._live.get(video_id)
        if live is None:
            return
        live.notify, live.cancelled = False, True
        if live.job_id is not None:
            with contextlib.suppress(VideoRenderError):
                await self._client.delete(live.job_id)
        elif live.queued:
            # Still waiting for the renderer: give its queue slot back now, not when it
            # finally takes the lock only to find itself canceled.
            self._live.pop(video_id, None)
            live.done.set()

    async def stop(self, ctx: SessionContext, video_id: uuid.UUID) -> bool:
        """Stop a render and keep its row, failed as stopped: the agent that started it saw
        it was the wrong one. False when it was no longer rendering (it finished, or failed,
        first). No one is notified; the card shows the stop as it polls."""
        live = self._live.get(video_id)
        notify = live.notify if live is not None else False
        await self.cancel(video_id)
        async with scoped_session(self._maker, ctx) as session:
            stopped = await self._videos.fail_rendering(
                session, video_id, error=STOPPED, at=datetime.now(UTC)
            )
        if not stopped and live is not None:
            # It finished first and is kept: its owner still hears it is ready.
            live.notify = notify
        return stopped

    def _spawn(self, coro: Any) -> None:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _set(self, ctx: SessionContext, video_id: uuid.UUID, **values: object) -> None:
        async with scoped_session(self._maker, ctx) as session:
            await self._videos.update_outcome(session, video_id, **values)

    def _hold(self, seconds: float) -> None:
        self._held_until = max(self._held_until, time.monotonic() + seconds)

    async def _start_job(self, project: bytes, live: _Live) -> RenderJob:
        """Start the sidecar job, waiting out a 409 (a debug probe holds it) for as long as the
        queue waits. A busy job nothing here follows is an orphan (a render whose status and
        delete both went unanswered), and it is dropped once seen twice, or every render after
        it would read BUSY until the api restarts."""
        deadline = time.monotonic() + self._queue_wait_s
        orphan: str | None = None
        while True:
            if live.cancelled:
                raise _Stopped(CANCELLED)
            try:
                return await self._client.start(
                    project, fps=live.fps, quality=live.quality, span=live.span
                )
            except VideoRenderError as exc:
                if refused(exc):
                    # Its words say what to change, where FAILED would send the model to check
                    # a page that lints.
                    raise VideoProjectError(f"{REFUSED}: {exc}") from exc
                if exc.status != 409 or time.monotonic() + self._poll_s > deadline:
                    raise
            busy = await self._untracked_busy()
            if busy is not None and busy == orphan:
                log.warning("video.orphan_job", job_id=busy)
                with contextlib.suppress(VideoRenderError):
                    await self._client.delete(busy)
                busy = None
            orphan = busy
            self._hold(self._queue_wait_s)
            await asyncio.sleep(self._poll_s)

    async def _untracked_busy(self) -> str | None:
        """The sidecar's busy job when no render here and no debug probe can own it."""
        if _probing():
            return None
        try:
            busy = (await self._client.health()).get("busy_job")
        except VideoRenderError:
            return None
        if not isinstance(busy, str) or not busy:
            return None
        return None if any(v.job_id == busy for v in self._live.values()) else busy

    def _step(self, live: _Live) -> Callable[[], None]:
        def step() -> None:
            if live.cancelled:
                raise _Stopped(CANCELLED, "stopped while its project was built")
            self._hold(self._queue_wait_s)

        return step

    async def _pack(self, live: _Live) -> tuple[bytes, float, float]:
        """The project, fetched now that this render holds the renderer, how long to follow
        it, and the video's declared length. A stop stops it between steps."""
        step = self._step(live)
        html = await self._read_page(live.html_sha256)
        files = await build_project(
            html, live.manifest, self._blobs, jb_audio=self._jb_audio, depth=self.depth, step=step
        )
        if live.base_sha256 is not None:
            # The earlier render's own file: the sidecar keeps nothing between jobs.
            if await _size(self._blobs, live.base_sha256) is None:
                raise VideoProjectError("the earlier video a span splices into is gone")
            files[SPLICE_BASE] = await self._blobs.get(live.base_sha256)
            step()
        try:
            packed = await asyncio.to_thread(pack_project, files)
        except VideoRenderError as exc:
            raise VideoProjectError(str(exc)) from exc
        del files
        step()
        limit = self._follow_limit_s if self._follow_limit_s is not None else follow_limit_for(html)
        return packed, limit, declared_seconds(html)

    async def _take_strip(self, live: _Live, project: bytes, seconds: float) -> None:
        """Fill the live card's filmstrip. A nicety beside the render: any failure here only
        leaves the card without pictures, and the render's end cancels it."""
        if live.base_sha256 is not None:
            await live.planned.wait()
        # A span job renders only its span, so the card's stills are of that, timed from it.
        span = live.strip_span
        start, seconds = (span[0], span[1] - span[0]) if span else (0, seconds)
        times = [round(start + t, 3) for t in strip_times(seconds)]
        if not times:
            return
        if len(project) > STRIP_MAX_PROJECT_BYTES:
            log.info("video.strip_skipped", error="project too large", size=len(project))
            return
        log.info("video.strip_asked", size=len(project))
        failures = 0
        while True:
            try:
                # `spare`: the sidecar refuses it unless a check slot stays free, so
                # check_video's lint and stills never wait on a picture for the progress card.
                stills = await self._client.snapshots(project, times, spare=True)
                break
            except VideoRenderError as exc:
                if exc.status != 409:
                    failures += 1
                    final = exc.status is not None and (exc.status < 500 or exc.status == 504)
                    if final or failures >= STRIP_TRIES:
                        log.info("video.strip_skipped", error=str(exc), tries=failures)
                        return
            except Exception as exc:  # noqa: BLE001 - a nicety: no failure here reaches the render
                log.info("video.strip_skipped", error=str(exc))
                return
            await asyncio.sleep(self._strip_retry_s)
        try:
            thumbs = await asyncio.to_thread(lambda: [(t, strip_thumb(png)) for t, png in stills])
        except Exception as exc:  # noqa: BLE001 - a nicety: no failure here reaches the render
            log.info("video.strip_skipped", error=str(exc))
            return
        live.strip = tuple(
            sorted((round(t - start, 3), uri) for t, uri in thumbs if uri is not None)
        )

    async def _queue(self, live: _Live) -> None:
        """Take the renderer, waiting while its holder makes progress: TimeoutError once it
        has made none for the queue's wait, or when this render was stopped meanwhile."""
        deadline = time.monotonic() + self._queue_wait_s
        while True:
            wait = max(deadline, self._held_until) - time.monotonic()
            try:
                await asyncio.wait_for(self._lock.acquire(), timeout=max(0.0, wait))
                break
            except TimeoutError:
                if live.cancelled or time.monotonic() >= self._held_until:
                    raise
        self._held_until = time.monotonic() + self._queue_wait_s

    async def _run(self, video_id: uuid.UUID, live: _Live) -> None:
        queued_at = time.monotonic()
        try:
            try:
                await self._queue(live)
            except TimeoutError:
                if live.cancelled:
                    # Stopped while it waited: the row already says so.
                    await self._ended(video_id, live, ok=False)
                    return
                minutes = max(1, round((time.monotonic() - queued_at) / 60))
                await self._fail(
                    live,
                    video_id,
                    f"another video held the renderer for {minutes} minute"
                    f"{'s' if minutes != 1 else ''} without progress; ask again once it is done",
                )
                return
            try:
                # Holding the renderer: a cancel from here on goes through the job.
                live.queued = False
                if live.cancelled:
                    await self._ended(video_id, live, ok=False)
                    return
                project, limit_s, seconds = await self._pack(live)
                job = await self._start_job(project, live)
                # Started first, so the stills never hold back the render itself.
                live.strip_task = asyncio.create_task(self._take_strip(live, project, seconds))
                del project
                live.job_id, live.queued = job.id, False
                until = time.monotonic() + limit_s
                # Following ends by `until`; the output's fetch beats on as it streams.
                self._hold(limit_s + self._queue_wait_s)
                await self._drive(video_id, live, job, until=until)
            finally:
                # Also on shutdown, which cancels this task past `_ended`.
                if live.strip_task is not None:
                    live.strip_task.cancel()
                self._lock.release()
        except Exception as exc:  # noqa: BLE001 - a render that dies must not read as running
            await self._failed(live, video_id, exc)

    async def _drive(
        self, video_id: uuid.UUID, live: _Live, job: RenderJob, *, until: float
    ) -> None:
        """Follow a started job to its end. Whatever stops it short, the sidecar's job is
        deleted: a failed job left there would hold its scratch disk, and a running one the
        renderer."""
        try:
            if not live.cancelled:
                await self._set(live.ctx, video_id, sidecar_job_id=job.id)
                final = await self._follow(video_id, live, job, until=until)
                if final is not None and not live.cancelled:
                    if final.state != "done":
                        reason = CANCELLED if final.state == "cancelled" else FAILED
                        raise _Stopped(reason, final.error)
                    await self._finish(video_id, live, final)
                    return
        except Exception:
            with contextlib.suppress(VideoRenderError):
                await self._client.delete(job.id)
            raise
        with contextlib.suppress(VideoRenderError):
            await self._client.delete(job.id)
        await self._ended(video_id, live, ok=False)

    async def _status(self, job_id: str) -> RenderJob:
        for attempt in range(STATUS_RETRIES + 1):
            try:
                return await self._client.status(job_id)
            except VideoRenderError as exc:
                if not _transient(exc) or attempt == STATUS_RETRIES:
                    raise
                log.info("video.status_retry", job_id=job_id, attempt=attempt + 1, error=str(exc))
            await asyncio.sleep(min(MAX_BACKOFF_S, self._poll_s * 2 ** (attempt + 1)))
        raise AssertionError("unreachable")

    async def _follow(
        self, video_id: uuid.UUID, live: _Live, job: RenderJob, *, until: float
    ) -> RenderJob | None:
        """Poll the sidecar until the job ends, keeping the row's progress current. None when
        the render was canceled under it."""
        seen = (-1, -1)
        while job.state == "running":
            live.note_plan(job)
            if live.cancelled:
                return None
            if time.monotonic() > until:
                raise _Stopped(TOO_LONG, f"followed past the limit, at frame {job.done}")
            if (job.done, job.total) != seen:
                seen = (job.done, job.total)
                progress = min(0.99, job.done / job.total) if job.total else 0.0
                await self._set(
                    live.ctx,
                    video_id,
                    frames_done=job.done,
                    frames_total=job.total,
                    progress=progress,
                )
            await asyncio.sleep(self._poll_s)
            job = await self._status(job.id)
        return None if live.cancelled else job

    async def _store(self, chunks: AsyncIterator[bytes]) -> tuple[str, int]:
        size = 0

        async def counted() -> AsyncIterator[bytes]:
            nonlocal size
            async for chunk in chunks:
                size += len(chunk)
                self._hold(self._queue_wait_s)
                yield chunk

        return await self._blobs.put_stream(counted()), size

    async def _finish(self, video_id: uuid.UUID, live: _Live, job: RenderJob) -> None:
        if live.span is not None and job.span_note:
            # The sidecar found the earlier video unfit after all; the row is the whole page.
            log.info("video.span_rendered_whole", video_id=str(video_id), why=job.span_note)
        blob, size = await self._store(self._client.stream_output(job.id))
        # The sidecar re-encoded a render too heavy to stream; its own file is the download.
        # Losing it costs the download its full quality, not the video: the stream plays.
        source: tuple[str, int] | tuple[None, None] = (None, None)
        if job.source_bytes is not None:
            try:
                source = await self._store(self._client.stream_source(job.id))
            except VideoRenderError as exc:
                log.warning("video.no_original", video_id=str(video_id), error=str(exc))
        poster: str | None = None
        try:
            poster = await self._blobs.put(await self._client.poster(job.id))
        except VideoRenderError:
            log.info("video.no_poster", video_id=str(video_id))
        stored = (blob, source[0], poster)
        sound = await self._sound(video_id, blob)
        if live.cancelled:
            await self._release(live.ctx, stored)
            raise _Stopped(CANCELLED, "deleted while its output was fetched")
        try:
            gone = await self._commit(
                live, video_id, job, size, blob, source, poster, stored, sound
            )
        except BaseException:
            # The row was never pointed at these bytes (a cancel landed during a refetch, or
            # the refetch came back different), so they are this render's alone to free.
            with contextlib.suppress(Exception):
                await self._release(live.ctx, stored)
            raise
        if gone:
            await self._release(live.ctx, stored)
            raise _Stopped(CANCELLED, "deleted while its output was fetched")
        # The video is in the BlobStore now; the sidecar's copy only takes its scratch disk.
        with contextlib.suppress(VideoRenderError):
            await self._client.delete(job.id)
        await self._ended(video_id, live, ok=True)

    async def _commit(
        self,
        live: _Live,
        video_id: uuid.UUID,
        job: RenderJob,
        size: int,
        blob: str,
        source: tuple[str | None, int | None],
        poster: str | None,
        stored: tuple[str | None, ...],
        sound: dict[str, Any] | None = None,
    ) -> bool:
        """Point the row at the stored blobs; True when the video was deleted under the fetch,
        so nothing will name these bytes and the caller frees them."""
        async with scoped_session(self._maker, live.ctx) as session:
            # Each blob's lock from here through the commit: a delete freeing identical bytes
            # either finished before (so the file is checked for, and fetched again) or waits
            # and then finds this row holding them.
            await blob_refs.lock_blobs(session, stored)
            # Locked and still rendering: a stop's failed write either landed first (this
            # finds nothing) or waits for this commit and then finds the video ready.
            row = await self._videos.rendering_for_update(session, video_id)
            if row is None or live.cancelled:
                return True
            blob = await self._refetch(blob, lambda: self._client.stream_output(job.id))
            if source[0] is not None:
                again = await self._refetch(source[0], lambda: self._client.stream_source(job.id))
                source = (again, source[1])
            if poster is not None and not await self._blobs.exists(poster):
                poster = None
            await self._videos.update_outcome(
                session,
                video_id,
                status="ready",
                blob_sha256=blob,
                poster_sha256=poster,
                size_bytes=size,
                source_sha256=source[0],
                source_size_bytes=source[1],
                # Frames over frame rate is the rendered length exactly; no ffprobe needed.
                duration_s=round(job.total / row.fps, 3) if job.total else None,
                frames_done=job.total,
                frames_total=job.total,
                progress=1.0,
                error=None,
                audio_check=sound,
                finished_at=datetime.now(UTC),
            )
        return False

    async def _sound(self, video_id: uuid.UUID, blob: str) -> dict[str, Any] | None:
        """The finished video's loudness against the mix's target, read from the stored file.
        A reading that fails costs the card its sound line, never the video."""
        try:
            return audio_check(await measure_file(self._blobs.path_for(blob)))
        except LoudnessError as exc:
            log.warning("video.no_audio_check", video_id=str(video_id), error=str(exc))
            return None

    async def _refetch(self, sha: str, fetch: Callable[[], AsyncIterator[bytes]]) -> str:
        """`sha` as stored, fetched again if a delete freed it between the put and the lock.
        The sidecar still holds the job, so the same bytes come back under the same digest."""
        if await self._blobs.exists(sha):
            return sha
        again, _ = await self._store(fetch())
        if again != sha:
            raise _Stopped(FAILED, "the output changed when it was fetched again")
        return again

    async def _release(self, ctx: SessionContext, shas: tuple[str | None, ...]) -> None:
        """Unlink what a canceled render stored, unless something else holds the bytes. The
        check runs owner-wide, not under the chat's narrowed scope: that scope would hide a
        health or finance attachment holding identical bytes (blob_refs.blob_referenced)."""
        async with scoped_session(self._maker, replace(ctx, owner_scoped=False)) as session:
            await blob_refs.free_unreferenced(session, self._blobs, shas)

    async def _failed(self, live: _Live, video_id: uuid.UUID, exc: BaseException) -> None:
        """End a render that raised: the row gets its kind of failure, the log the detail. A
        canceled render's row is being deleted, so nothing is written for it."""
        if live.cancelled:
            await self._ended(video_id, live, ok=False)
            return
        message = _row_message(exc)
        if message == CRASHED:
            log.warning("video.render_crashed", video_id=str(video_id), exc_info=exc)
        else:
            log.info("video.render_failed", video_id=str(video_id), why=message, detail=str(exc))
        await self._fail(live, video_id, message)

    async def _fail(self, live: _Live, video_id: uuid.UUID, error: str) -> None:
        with contextlib.suppress(Exception):
            await self._set(
                live.ctx,
                video_id,
                status="failed",
                error=error[:500],
                finished_at=datetime.now(UTC),
            )
        await self._ended(video_id, live, ok=False)

    async def _ended(self, video_id: uuid.UUID, live: _Live, *, ok: bool) -> None:
        live.ok = ok
        live.done.set()
        self._live.pop(video_id, None)
        if live.strip_task is not None:
            live.strip_task.cancel()
        if not live.notify:
            return
        title, ref = "", ""
        with contextlib.suppress(Exception):
            async with scoped_session(self._maker, live.ctx) as session:
                row = await self._videos.get(session, video_id)
            if row is not None:
                title = row.title
                ref = str(row.agent_session_id or "")
        named = f": {title}" if title else ""
        notify_owner(
            self._notify,
            Notification(
                kind=NOTIFY_KIND,
                title=f"Video ready{named}" if ok else f"Video failed{named}",
                body="Your video has finished rendering." if ok else "The render did not finish.",
                ref=ref,
            ),
        )

    async def _crew_sessions(
        self, session: AsyncSession, ids: set[uuid.UUID | None]
    ) -> set[uuid.UUID]:
        """Which of `ids` are sub-agent sessions (they have a parent chat)."""
        wanted = {i for i in ids if i is not None}
        if not wanted:
            return set()
        rows = await session.execute(
            select(AgentSession.id).where(
                AgentSession.id.in_(wanted), AgentSession.parent_session_id.is_not(None)
            )
        )
        return {r for (r,) in rows.all()}

    async def boot_sweep(self, ctx: SessionContext) -> dict[str, int]:
        """Run once at api start on the owner's context: re-attach each `rendering` row whose
        sidecar job still exists, and mark the rest failed. Ops -> Update recreates the
        sidecar too, so a fail is the usual outcome, and it says why. A job the sidecar is busy
        with that no row names (the api died between starting it and saving its id) is
        deleted, or it would hold the renderer against every render after it."""
        counts = {"reattached": 0, "failed": 0, "untracked": 0}
        async with scoped_session(self._maker, ctx) as session:
            rows = await self._videos.rendering(session)
            # A builder's video (a sub-agent's session) never notifies the owner: jerv places
            # it (BUILDER_AGENTS_PLAN B4c), and its title is a web-steered child's words.
            crew = await self._crew_sessions(session, {r.agent_session_id for r in rows})
        tracked: set[str] = set()
        for row in rows:
            job: RenderJob | None = None
            if row.sidecar_job_id and self._client.enabled:
                # Every named job is spoken for, whatever its status read says, so the
                # untracked-job sweep below can never delete one of these.
                tracked.add(row.sidecar_job_id)
                # One read, not the patient retry: api start waits on this sweep, and the
                # usual silence is the sidecar being recreated by the same Update.
                try:
                    job = await self._client.status(row.sidecar_job_id)
                except VideoRenderError as exc:
                    if exc.status == 404:
                        job = None  # the sidecar was recreated: the job is gone
                    else:
                        # Unanswered even after retries: assume it still runs and follow
                        # it; following fails the row properly if it is truly gone.
                        job = RenderJob(
                            id=row.sidecar_job_id,
                            state="running",
                            stage="",
                            done=row.frames_done or 0,
                            total=row.frames_total or 0,
                            error="",
                            elapsed_s=0.0,
                            size_bytes=None,
                        )
            # The tool that asked is long gone, so a re-attached render notifies, unless a
            # builder made it.
            live = _Live(
                done=asyncio.Event(),
                ctx=ctx,
                notify=row.agent_session_id not in crew,
                chat=row.agent_session_id,
                job_id=None,
                queued=False,
                fps=row.fps or 30,
            )
            if job is None or job.state not in ("running", "done"):
                live.notify = False
                message = RESTARTED
                if job is not None:
                    message = CANCELLED if job.state == "cancelled" else FAILED
                    log.info("video.sweep_failed", video_id=str(row.id), detail=job.error)
                    with contextlib.suppress(VideoRenderError):
                        await self._client.delete(job.id)
                await self._fail(live, row.id, message)
                counts["failed"] += 1
                continue
            live.job_id = job.id
            tracked.add(job.id)
            self._live[row.id] = live
            self._spawn(self._reattach(row.id, live, job))
            counts["reattached"] += 1
        counts["untracked"] = await self._drop_untracked(tracked)
        if rows or counts["untracked"]:
            log.info("video.boot_sweep", **counts)
        return counts

    async def _drop_untracked(self, tracked: set[str]) -> int:
        if not self._client.enabled:
            return 0
        try:
            busy = (await self._client.health()).get("busy_job")
        except VideoRenderError:
            return 0
        if not isinstance(busy, str) or not busy or busy in tracked:
            return 0
        log.warning("video.untracked_job", job_id=busy)
        with contextlib.suppress(VideoRenderError):
            await self._client.delete(busy)
        return 1

    async def _reattach(self, video_id: uuid.UUID, live: _Live, job: RenderJob) -> None:
        # The sidecar has been at it for `elapsed_s` already; its page is not re-read, so the
        # longest limit any page gets stands in for this one's.
        until = time.monotonic() + max(FOLLOW_MARGIN_S, MAX_FOLLOW_S - job.elapsed_s)
        if self._follow_limit_s is not None:
            until = time.monotonic() + self._follow_limit_s
        try:
            async with self._lock:
                self._held_until = until + self._queue_wait_s
                await self._drive(video_id, live, job, until=until)
        except Exception as exc:  # noqa: BLE001 - a render that dies must not read as running
            await self._failed(live, video_id, exc)

    async def sidecar_state(self, job_id: str | None) -> str | None:
        """The sidecar's word on a job, for the debug route: its state, `gone`, or the error."""
        if not job_id:
            return None
        try:
            return (await self._client.status(job_id)).state
        except VideoRenderError as exc:
            return "gone" if exc.status == 404 else f"unreachable: {exc}"

    async def close(self) -> None:
        """Stop polling at shutdown. Rows stay `rendering` with their job id on purpose: the
        next boot sweep re-attaches them if the sidecar outlived this process."""
        for task in list(self._tasks):
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
