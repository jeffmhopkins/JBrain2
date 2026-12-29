"""Jerv's `cast_to_tv`: a picture (or a few words) on one of the house's TVs, once the owner says
so (JPANEL_CAST_PLAN.md "Jerv's tool"; owner, 2026-12-20: "cast this image to my parents TV
should be all I have to say, and the approval … one-time or for the length of the conversation
… for that specific television").

A thin handler over `cast.service.CastService`, the same send the owner's Cast screen and the
debug console use, so the TV gate (idle or off, never over a show), the record and the week's
keep are one implementation. The frame is drawn when the tool is called and kept as a chat
image, so the card shows the owner exactly what the TV will get.

Each cast waits on an approval card in the chat unless the owner already answered one for that
TV with "This chat", or switched that TV (or every TV) on in the chat's Settings
(`SqlSettingsStore.cast_granted`, per chat AND per TV, so a grant for one set never reaches
another). `web`-classed like `panel_notify`: opt-in and jerv-only; the card is
the gate, not the policy, because what it guards is a screen in a room others share.

A YouTube link (`youtube`) is cast differently: the TV's own YouTube app plays it, live streams
included, so the box never fetches the video. Only its id leaves the tool, and the card's still
is YouTube's thumbnail and title (`web.youtube_card`, the same two fixed hosts the chat's link
cards use).
"""

from __future__ import annotations

import asyncio
import math
import re
import shutil
import tempfile
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import structlog
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.agent.attachments import TurnAttachmentRepo
from jbrain.agent.chat_images import (
    ImageTooLarge,
    UndecodableImage,
    chat_image_view,
    persist_chat_image,
    resolve_source,
)
from jbrain.agent.contracts import ProposalRef
from jbrain.agent.jcontroltools import card_scope
from jbrain.agent.loop import ToolContext, ToolHandler, ToolOutput
from jbrain.agent.proposals import (
    LeafExecutor,
    LeafRefused,
    NodeRow,
    NodeSpec,
    ProposalRepo,
    ProposalRow,
    ProposalSpec,
)
from jbrain.agent.sandbox_inputs import ALL_KIND_TOOLS, ArtifactFiles, artifact_files
from jbrain.cameras.config import CameraConfig, find_camera
from jbrain.cast import briefing as B
from jbrain.cast import clip as K
from jbrain.cast import frame as F
from jbrain.cast.screens import NOT_SEEN_YET
from jbrain.cast.service import (
    BODY_MAX,
    LIVE_SECONDS_MAX,
    SECONDS_MAX,
    SECONDS_MIN,
    SENDER_LABELS,
    TITLE_MAX,
    YOUTUBE_SECONDS_MAX,
    CastRefused,
    CastService,
    CastView,
)
from jbrain.db.session import SessionContext, scoped_session
from jbrain.external.research_corpus import (
    ReportRecord,
    fetch_report,
    latest_report_id,
    list_reports,
    list_reports_for_session,
)
from jbrain.jpanel.notice import NoticeRefused
from jbrain.models.images import GeneratedImageRepo
from jbrain.models.video import VideoAssetsRepo
from jbrain.storage import BlobStore
from jbrain.stream import (
    ChannelVideo,
    StreamError,
    channel_ref,
    list_channel_streams,
    search_live,
)
from jbrain.web.youtube_card import YouTubeCardFetcher, YouTubeUnavailable, valid_id, video_id_of

log = structlog.get_logger()

#: Dropped from the registry when the service is not wired (a test registry, a worker).
OPTIONAL_CAST_TOOL = frozenset({"cast_to_tv"})
CAST_PROPOSAL_KIND = "cast"
CAST_OP = "cast_frame"
#: The chat image the frame is kept as, so the card and the chat can show it.
PROVENANCE_CAST = "cast"
SECONDS_DEFAULT = 60
#: How far back `status` and `stop` look: more notices than are ever up at once.
LIVE_LOOKBACK = 20
_UP = frozenset({"shown", "woke"})
#: Said by the owner, never part of a TV's name: "my parents' TV" names the set "Parents".
_FILLER = frozenset({"the", "my", "our", "tv", "television", "screen", "s"})

Granted = Callable[[SessionContext, str | None, str], Awaitable[bool]]
#: The owner's cameras, read per call (`cameras.config.load_cameras` over the settings store).
Cameras = Callable[[SessionContext], Awaitable[list[CameraConfig]]]
#: A camera's live picture, until the owner says stop, or this (LAN_CAMERAS_PLAN.md W3d).
LIVE_SECONDS_DEFAULT = 300
#: The stream name the sidecar is sent is built from this; a stored card is checked again.
_CAMERA_ID = re.compile(r"^[A-Za-z0-9_-]{1,60}$")
Meta = Callable[[], Awaitable[str]]
Speak = Callable[[str], Awaitable[bytes]]
#: An announcement is a few sentences, not a reading.
SAY_MAX_CHARS = 1000
#: The most a picture or track may be to cast: these are read into memory.
MEDIA_MAX_BYTES = 512 * 1024 * 1024
#: The most a video may be to cast (deploy/cast/media.py MAX_BYTES): about half an hour of a
#: 1080p render at full quality. It is never read into memory, only streamed from disk.
VIDEO_MAX_BYTES = 2 * 1024 * 1024 * 1024
_PICTURE_EXT = frozenset({"png", "jpg", "jpeg", "webp", "gif", "bmp"})
_SOUND_EXT = frozenset({"mp3", "wav", "m4a", "aac", "ogg", "oga", "flac", "opus"})
_VIDEO_EXT = frozenset({"mp4", "mov", "webm", "mkv", "m4v"})


#: How the card and the TV's record name a video oEmbed couldn't title.
YOUTUBE_FALLBACK_TITLE = "A YouTube video"


def youtube_id(link: str) -> str | None:
    """The video id in a YouTube link or a bare id; None for a channel, a search, anything
    else."""
    return video_id_of(link)


#: How long asking YouTube what is live may take before the tool says it didn't answer. A flat
#: listing answers in about a second; a stall past this is YouTube or the network, not the page.
LIVE_LOOKUP_S = 25.0
NOTHING_LIVE_MATCHES = "Not cast: nothing live on YouTube matches"
LIVE_MATCHES = "Not cast yet: live on YouTube now for"
#: The most live streams a lookup lists back for the model to choose from.
LIVE_LIST_MAX = 6
LiveLister = Callable[[str], list[ChannelVideo]]
#: A link rather than words: a scheme, or a host and path ("vimeo.com/1"). "BBC News 24/7" and
#: "Dr. Phil" are words.
_URLISH = re.compile(r"^(\w+://|[\w-]+(\.[\w-]+)+/)")


def _live_lines(videos: list[ChannelVideo]) -> str:
    return "\n".join(
        f"- {v.title or 'Untitled'}{f' · {v.channel}' if v.channel else ''} · {v.url}"
        for v in videos
    )


async def find_live(target: str, *, streams: LiveLister, search: LiveLister) -> ChannelVideo | str:
    """What `target` names as live on YouTube now: the one stream a channel is broadcasting
    (`@NASA`, its link, its /live page), or a list to choose from when the channel runs several
    or `target` is words ("NASA space flight") that fit any channel. A string is the tool's
    answer as it is: the list, "nothing is live", or why YouTube couldn't be asked."""
    target = " ".join(target.split())
    ref = channel_ref(target)
    if ref is None and (not target or target.startswith("@") or _URLISH.match(target)):
        return (
            "Not cast: that isn't a YouTube video, channel or search. Give the video's link, the"
            " channel (@handle or its link) to cast what it is streaming now, or a few words to"
            " find live streams."
        )
    try:
        if ref is not None:
            found = await asyncio.wait_for(asyncio.to_thread(streams, ref), LIVE_LOOKUP_S)
        else:
            found = await asyncio.wait_for(asyncio.to_thread(search, target), LIVE_LOOKUP_S)
    except TimeoutError:
        return (
            f"Not cast: YouTube didn't answer within {LIVE_LOOKUP_S:g} s when asked what is live."
            " Try once more; if it fails again, tell the owner."
        )
    except StreamError as exc:
        log.info("cast.live_lookup_failed", target=target, error=str(exc))
        if ref is not None:
            return (
                f"Not cast: YouTube wouldn't list {ref}'s streams: there may be no such channel,"
                " it may never stream, or YouTube refused just now. Check the channel's handle"
                " (web_search it) or tell the owner."
            )
        return f"Not cast: YouTube couldn't be searched just now ({exc}). Tell the owner."
    live = [v for v in found if v.live_status == "is_live" and valid_id(v.video_id)]
    if ref is not None:
        if len(live) == 1:
            return live[0]
        if live:
            return (
                f"Not cast yet: {ref} has {len(live)} streams live now:\n"
                f"{_live_lines(live[:LIVE_LIST_MAX])}\nCast the one the owner means by giving"
                " its link as `youtube`; ask the owner only if their words fit more than one."
            )
        upcoming = [v for v in found if v.live_status == "is_upcoming"]
        soon = f" Coming up:\n{_live_lines(upcoming[:3])}" if upcoming else ""
        return f"Not cast: nothing is live on {ref} right now.{soon} Tell the owner."
    if not live:
        return f'{NOTHING_LIVE_MATCHES} "{target}" right now. Tell the owner.'
    return (
        f'{LIVE_MATCHES} "{target}" (title · channel · link):\n'
        f"{_live_lines(live[:LIVE_LIST_MAX])}\nThese come from any channel. Cast the one from"
        " the channel the owner named by giving its link as `youtube`. When their words fit"
        " two channels equally, ask which they mean."
    )


def _youtube_seconds(raw: Any) -> int | str:
    if raw is None:
        return YOUTUBE_SECONDS_MAX
    try:
        return max(SECONDS_MIN, min(YOUTUBE_SECONDS_MAX, int(raw)))
    except (TypeError, ValueError):
        return f"`seconds` must be a whole number ({SECONDS_MIN}-{YOUTUBE_SECONDS_MAX})."


def clip_words(view: CastView) -> tuple[str, bool]:
    """How the one TV took a clip cast to loop: it plays again each time it ends, so no end
    is promised but the box's ceiling."""
    said, shown = outcome_words(view)
    if not view.tvs or view.tvs[0].outcome not in _UP or _unseen(view):
        return said, shown
    hours = view.seconds / 3600
    limit = f"{hours:g} h" if hours >= 1 else f"{round(view.seconds / 60)} min"
    name = view.tvs[0].name
    return (
        f"It's playing on {name} on a loop: it starts over each time it ends, until it is"
        f" stopped (cast_to_tv stop), or for {limit} at most. No reminder is needed to keep it"
        " going.",
        True,
    )


def youtube_words(view: CastView, loop: bool = False) -> tuple[str, bool]:
    """How the one TV took a YouTube cast: it plays until it ends (or, looping, until it is
    stopped), so no time is promised."""
    if not view.tvs or view.tvs[0].outcome not in _UP or _unseen(view):
        return outcome_words(view)
    tv = view.tvs[0]
    said = f"It's playing on {tv.name} in the TV's YouTube app."
    if tv.outcome == "woke":
        said = (
            f"{tv.name} was off; the cast woke it and it's playing in the TV's YouTube app. The"
            " TV stays on afterwards until its remote or its sleep timer turns it off."
        )
    hours = view.seconds / 3600
    limit = f"{hours:g} h" if hours >= 1 else f"{round(view.seconds / 60)} min"
    if loop:
        said += " It starts over each time it ends, until it is stopped."
    return f"{said} The box takes it down after {limit} if it is still on.", True


async def youtube_still(
    fetcher: YouTubeCardFetcher | None, video_id: str
) -> tuple[str, str, bytes | None]:
    """The video's title, channel and thumbnail for the card. Best-effort: a video oEmbed won't
    describe (embedding off, YouTube unreachable) still plays in the TV's app, under a plain
    title."""
    if fetcher is None:
        return YOUTUBE_FALLBACK_TITLE, "", None
    try:
        meta = await fetcher.meta(video_id)
        thumb = await fetcher.thumbnail(video_id)
    except YouTubeUnavailable:
        return YOUTUBE_FALLBACK_TITLE, "", None
    if meta is None:
        return YOUTUBE_FALLBACK_TITLE, "", thumb
    title = meta.title.encode()[:TITLE_MAX].decode(errors="ignore").strip()
    return title or YOUTUBE_FALLBACK_TITLE, meta.author, thumb


def _live_seconds(raw: Any) -> int | str:
    if raw is None:
        return LIVE_SECONDS_DEFAULT
    try:
        return max(SECONDS_MIN, min(LIVE_SECONDS_MAX, int(raw)))
    except (TypeError, ValueError):
        return f"`seconds` must be a whole number ({SECONDS_MIN}-{LIVE_SECONDS_MAX})."


def live_words(view: CastView) -> tuple[str, bool]:
    """How the one TV took a camera's live picture."""
    if not view.tvs or view.tvs[0].outcome not in _UP or _unseen(view):
        return outcome_words(view)
    tv = view.tvs[0]
    mins = round(view.seconds / 60)
    said = f"The camera is live on {tv.name} for {mins} min, a few seconds behind real time."
    if tv.outcome == "woke":
        said = (
            f"{tv.name} was off; the cast woke it and the camera is live there for {mins} min."
            " The TV stays on afterwards until its remote or its sleep timer turns it off."
        )
    return f"{said} Use stop to take it down sooner.", True


async def live_cast(
    casts: CastService,
    tv_id: str,
    camera_id: str,
    camera_name: str,
    frame: bytes,
    seconds: int,
    replace: bool,
) -> CastView:
    if not _CAMERA_ID.fullmatch(camera_id):
        raise CastRefused("bad_field", field="camera")
    # An update takes the place of the box's own cast there: a live one by its record (so
    # that TV leaves it), anything else of ours as a plain replace.
    old = next((v for v in casts.live_now() if tv_id in v.casts), None) if replace else None
    return await casts.live(
        sender="jerv",
        camera_id=camera_id,
        camera_name=camera_name,
        poster=frame,
        seconds=seconds,
        tv_ids=[tv_id],
        replace=old.notice_id if old else (True if replace else None),
    )


def media_kind(name: str) -> str | None:
    """What a fetched artifact file is, by the name `sandbox_inputs` gave it."""
    for prefix, kind in (("img-", "picture"), ("music-", "sound"), ("video-", "video")):
        if name.startswith(prefix):
            return kind
    ext = name.rpartition(".")[2].lower()
    if ext in _PICTURE_EXT:
        return "picture"
    if ext in _SOUND_EXT:
        return "sound"
    if ext in _VIDEO_EXT:
        return "video"
    return None


async def fetch_media(
    fetch: ArtifactFiles, ctx: ToolContext, ref: str
) -> tuple[str, bytes | Path] | str:
    """One chat artifact as `(picture | sound | video, its bytes, or a video's file)`, or why
    not. A video stays on disk, up to VIDEO_MAX_BYTES; a picture or a track is read, up to
    MEDIA_MAX_BYTES."""
    got = await fetch(ctx, ref, VIDEO_MAX_BYTES)
    if isinstance(got, str):
        return got.removeprefix("artifacts: ")
    if len(got) != 1:
        return f"{ref} is several files; give one picture, track or video."
    name, path = got[0]
    kind = media_kind(name)
    if kind is None:
        return f"{ref} is not a picture, a track or a video."
    if kind == "video":
        return kind, path
    try:
        size = (await asyncio.to_thread(path.stat)).st_size
        if size > MEDIA_MAX_BYTES:
            mb, cap = -(-size // 2**20), MEDIA_MAX_BYTES // 2**20
            return f"{ref} is {mb} MB, over the {cap} MB a {kind} can be."
        return kind, await asyncio.to_thread(path.read_bytes)
    except OSError:
        return f"{ref}'s file is missing from the box."


def cast_artifacts(state: Any) -> ArtifactFiles:
    """The chat-artifact finder over the app's repos, reaching what `run_python`'s does."""
    return artifact_files(
        maker=state.session_maker,
        blobs=state.blob_store,
        images=state.agent_image_repo,
        music=state.generated_music_repo,
        videos=state.generated_video_repo,
        assets=VideoAssetsRepo(),
        attachments=state.turn_attachments,
    )


def _clip_words(exc: K.ClipError) -> str:
    return f"Not cast: the clip couldn't be made ({exc})."


def _words(name: str) -> tuple[str, ...]:
    """A TV name as the words that tell it apart, each without a plural or possessive s."""
    words = re.findall(r"[a-z0-9]+", name.lower())
    return tuple(w.removesuffix("s") or w for w in words if w not in _FILLER)


def match_tv(tvs: list[dict[str, Any]], wanted: str) -> dict[str, Any] | str:
    """The one TV `wanted` names (its id, its name, or the owner's words for it), or why not."""
    by_id = [t for t in tvs if str(t.get("id")) == wanted]
    if by_id:
        return by_id[0]
    exact = [t for t in tvs if str(t.get("name") or "").casefold() == wanted.casefold()]
    if len(exact) == 1:
        return exact[0]
    want = set(_words(wanted))
    if want:
        same = [t for t in tvs if set(_words(str(t.get("name") or ""))) == want]
        if len(same) == 1:
            return same[0]
        near = [t for t in tvs if want <= set(_words(str(t.get("name") or "")))]
        if len(near) == 1:
            return near[0]
    names = ", ".join(repr(str(t.get("name") or t.get("id"))) for t in tvs) or "none"
    return f"No one TV is called {wanted!r}. The TVs the box can see: {names}."


def listing(tvs: list[dict[str, Any]]) -> str:
    if not tvs:
        return "The box can't see any TVs right now."
    lines = [f"- {t.get('name') or t.get('id')}: {_state_words(t)}{_volume_words(t)}" for t in tvs]
    return "The house's TVs, and whether each would take a cast now:\n" + "\n".join(lines)


def _volume_words(tv: dict[str, Any]) -> str:
    reading = tv.get("reading") or {}
    level = reading.get("volume_level")
    if not isinstance(level, (int, float)) or isinstance(level, bool):
        return ""
    muted = ", muted" if reading.get("volume_muted") else ""
    return f"; volume {round(float(level) * 100)}{muted}"


def _state_words(tv: dict[str, Any]) -> str:
    state, why = str(tv.get("state") or "unknown"), str(tv.get("why") or "")
    if state == "idle":
        return "on and idle (would take it)"
    if state == "standby":
        return "off (a cast would wake it, and it stays on afterwards)"
    if state == "busy":
        return f"in use ({why}), won't take it"
    return f"not reachable ({why or 'unknown'})"


def outcome_words(view: CastView) -> tuple[str, bool]:
    """How the one TV took it, as the model should relay it, and whether it showed."""
    if not view.tvs:
        return "Nothing was cast.", False
    tv = view.tvs[0]
    if _unseen(view):
        return (
            f"It was sent to {tv.name}, but the TV hasn't shown it playing yet. Don't say it's"
            " up: ask the owner to look at the TV, and cast it again if it isn't there.",
            True,
        )
    if tv.outcome == "shown":
        return f"It's showing on {tv.name} for {view.seconds} s.", True
    if tv.outcome == "woke":
        return (
            f"{tv.name} was off; the cast woke it and it's showing for {view.seconds} s. The TV"
            " stays on afterwards until its remote or its sleep timer turns it off.",
            True,
        )
    if tv.outcome == "skipped":
        return f"{tv.name} didn't take it: {tv.why}. Nothing was cast.", False
    return f"Casting to {tv.name} failed: {tv.why}.", False


def _unseen(view: CastView) -> bool:
    return bool(view.tvs) and view.tvs[0].why == NOT_SEEN_YET


def refusal_words(exc: CastRefused) -> str:
    x = exc.extra
    if exc.reason == "too_long":
        return f"Not cast: `{x.get('field')}` is over {x.get('max_bytes')} bytes. Shorten it."
    if exc.reason == "bad_picture":
        return "Not cast: that picture can't be read."
    detail = ", ".join(f"{k}={v}" for k, v in x.items())
    return f"Not cast: {exc.reason}" + (f" ({detail})" if detail else "") + "."


def _seconds(raw: Any) -> int | str:
    if raw is None:
        return SECONDS_DEFAULT
    try:
        return max(SECONDS_MIN, min(SECONDS_MAX, int(raw)))
    except (TypeError, ValueError):
        return f"`seconds` must be a whole number ({SECONDS_MIN}-{SECONDS_MAX})."


async def _send(
    casts: CastService,
    tv_id: str,
    title: str,
    body: str,
    frame: bytes,
    seconds: int,
    meta: str,
    replace: bool = False,
) -> CastView:
    # The frame was drawn whole when the tool ran, so the send only holds it to the screen.
    return await casts.send(
        sender="jerv",
        title=title or "A picture from Jerv",
        body=body,
        picture=None,
        tv_ids=[tv_id],
        seconds=seconds,
        meta=meta,
        frame=frame,
        replace=replace,
    )


Up = list[tuple[CastView, int, frozenset[str]]]


def live(views: list[CastView], now: datetime, busy: set[str] | None = None) -> Up:
    """The notices still up, newest first, each with the seconds it has left and the TVs it is
    still on: not taken down, inside its time, and on at least one TV. A TV counts for a notice
    only if no newer one went to it since (an update takes an older one's place, and a later
    cast means the screen had moved on), and, given `busy` (the TVs the sidecar reads as
    showing something now), only if it is still showing something."""
    out: Up = []
    taken: set[str] = set()
    for v in sorted(views, key=lambda v: v.created_at, reverse=True):
        left = round(v.seconds - (now - v.created_at).total_seconds())
        went = {t.tv_id for t in v.tvs if t.outcome in _UP}
        on = went - taken
        if busy is not None:
            on &= busy
        taken |= went
        if v.stopped_at is None and left > 0 and on:
            out.append((v, left, frozenset(on)))
    return out


def tv_players(tvs: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Each TV's player, from the sidecar's reading, as `player_words` reads it."""
    out = {}
    for t in tvs:
        r = t.get("reading") or {}
        out[str(t.get("id"))] = {
            "player_state": r.get("player_state"),
            "position": r.get("media_position"),
            "duration": r.get("media_duration"),
            "loop": r.get("looping") is True,
        }
    return out


def busy_tvs(tvs: list[dict[str, Any]]) -> set[str]:
    return {str(t["id"]) for t in tvs if t.get("state") == "busy"}


async def live_now(casts: CastService, tvs: list[dict[str, Any]]) -> Up | str:
    try:
        views = await casts.history(LIVE_LOOKBACK)
    except Exception as exc:  # noqa: BLE001 - the record is a DB read; say so, not a trace
        log.warning("cast.history_failed", error=repr(exc))
        return "What the box has up can't be read right now. Tell the owner."
    return live(views, datetime.now(UTC), busy_tvs(tvs))


def up_words(up: Up, players: dict[str, dict[str, Any]] | None = None) -> str:
    if not up:
        return "Nothing the box cast is up on any TV now."
    lines = []
    for v, left, tvs_on in up:
        on = ", ".join(t.name or t.tv_id for t in v.tvs if t.tv_id in tvs_on)
        who = SENDER_LABELS.get(v.sender, v.sender)
        lines.append(f"- “{v.title}” on {on}, from {who}, {left} s left (notice {v.id[:8]})")
        played = [player_words(players.get(t, {})) for t in sorted(tvs_on)] if players else []
        if any(played):
            lines[-1] += "; " + ", ".join(p for p in played if p)
    return "Up now (stop takes one down):\n" + "\n".join(lines)


async def take_down(
    casts: CastService, tvs: list[dict[str, Any]], wanted: str, notice: str
) -> str | ToolOutput:
    """Take a notice down: the one named, or the newest up on the TV named. No card: it only
    ever quits the box's own cast, and only while it is still on the screen (the sidecar
    checks), so it can't touch what anyone else is watching."""
    up = await live_now(casts, tvs)
    if isinstance(up, str):
        return up
    notice = notice.strip().lower()
    only: list[str] | None = None
    if notice:
        pick = [v for v, _, _ in up if v.id.startswith(notice)]
        if len(pick) != 1:
            return f"No one notice {notice!r} is up now.\n\n{up_words(up)}"
        view = pick[0]
    elif wanted:
        tv = match_tv(tvs, wanted)
        if isinstance(tv, str):
            return tv
        tv_id = str(tv["id"])
        on = [(v, tvs_on) for v, _, tvs_on in up if tv_id in tvs_on]
        if not on:
            return f"Nothing the box cast is up on {tv.get('name') or 'that TV'} now."
        view, tvs_on = on[0]
        # The TV named, not every TV the notice went to.
        only = None if tvs_on == {tv_id} else [tv_id]
    else:
        return f"Name the `tv` or the `notice` to take down.\n\n{up_words(up)}"
    try:
        stopped = await casts.stop(view.id, tv_ids=only) or {}
    except Exception as exc:  # noqa: BLE001 - a DB write; say so, not a trace
        log.warning("cast.stop_failed", notice=view.id, error=repr(exc))
        return "It couldn't be taken down right now. Tell the owner."
    names = {t.tv_id: t.name for t in view.tvs}
    gone = [names.get(k, k) for k, ok in stopped.items() if ok]
    moved = [names.get(k, k) for k, ok in stopped.items() if not ok]
    said = f"Took “{view.title}” down from {', '.join(gone)}." if gone else ""
    if moved:
        said += f" {', '.join(moved)} had already moved on to something else, so it was left alone."
    return ToolOutput(said.strip() or "Nothing was left up to take down.", result_brief="stopped")


def _volume_arg(raw: Any, name: str, low: int) -> int | str | None:
    if raw is None or raw == "":
        return None
    wrong = f"`{name}` must be a whole number ({low} to 100)."
    # A bool is an int to Python, and 0.5 truncated would silence the TV.
    if isinstance(raw, bool):
        return wrong
    try:
        number = float(raw)
    except (TypeError, ValueError):
        return wrong
    if not number.is_integer() or not low <= number <= 100:
        return wrong
    return int(number)


_VOLUME_WHY = {
    "not_ours": "the box's cast is no longer on its screen, so its volume isn't the box's to"
    " change",
    "fixed": "that TV's volume is fixed: only its own remote moves it",
    "busy": "a cast to it is still starting; try again in a few seconds",
    "no_answer": "the TV didn't confirm the change",
}


async def turn_volume(
    casts: CastService, tvs: list[dict[str, Any]], wanted: str, level: Any, change: Any
) -> str | ToolOutput:
    """Read or set a TV's volume (0-100), only while the box's own cast is up there. No card,
    like stop: it never touches a TV showing anyone else's show (the sidecar checks the cast
    is still on the screen), and the volume is the set's own, so it reaches a YouTube video
    in the TV's app too."""
    to = _volume_arg(level, "level", 0)
    by = _volume_arg(change, "change", -100)
    if isinstance(to, str):
        return to
    if isinstance(by, str):
        return by
    if to is not None and by is not None:
        return "Give `level` or `change`, not both."
    if not wanted:
        return "Name the `tv` whose volume to read or change."
    tv = match_tv(tvs, wanted)
    if isinstance(tv, str):
        return tv
    tv_id, tv_name = str(tv["id"]), str(tv.get("name") or "that TV")
    up = await live_now(casts, tvs)
    if isinstance(up, str):
        return up
    on = [v for v, _, tvs_on in up if tv_id in tvs_on]
    if not on:
        return (
            f"Nothing the box cast is up on {tv_name}, so its volume isn't the box's to read or"
            " change; the TV's remote does that."
        )
    view = on[0]
    try:
        now = await casts.volume(view.id, tv_id, None)
        if now is None:
            return f"Nothing the box cast is up on {tv_name} now."
        if to is None and by is None:
            if now.volume is None:
                return f"{tv_name}'s volume can't be read right now."
            return ToolOutput(
                f"{tv_name}'s volume is {now.volume} out of 100.", result_brief=f"{now.volume}"
            )
        if by is not None:
            if now.volume is None:
                return (
                    f"{tv_name}'s volume can't be read right now, so it can't be changed by {by}."
                )
            to = max(0, min(100, now.volume + by))
        assert to is not None
        out = await casts.volume(view.id, tv_id, to)
    except HTTPException as exc:
        return f"The TVs can't be reached right now ({exc.detail}). The volume is unchanged."
    except Exception as exc:  # noqa: BLE001 - a DB read; say so, not a trace
        log.warning("cast.volume_failed", notice=view.id, error=repr(exc))
        return "The volume couldn't be changed right now. Tell the owner."
    if out is None or not out.set:
        why = _VOLUME_WHY.get(out.why if out else "", "it wasn't changed")
        return ToolOutput(
            f"{tv_name}'s volume is unchanged: {why}.", result_brief="volume unchanged"
        )
    was = f" from {now.volume}" if now.volume is not None else ""
    return ToolOutput(f"Set {tv_name}'s volume{was} to {to} out of 100.", result_brief=f"{to}")


#: The remote's actions, by the op the sidecar takes.
REMOTE_OPS = {
    "pause": "pause",
    "resume": "play",
    "seek": "seek",
    "mute": "mute",
    "unmute": "unmute",
    "loop": "loop",
    "unloop": "unloop",
}
_CLOCK = re.compile(r"^(-)?(?:(\d+):)?(\d{1,2}):(\d{2})$")
_REMOTE_WHY = {
    "not_ours": "the box's cast is no longer on its screen, so it isn't the box's to control",
    "cant_pause": "what's playing there can't be paused",
    "cant_seek": "what's playing there can't be moved through (a still, or a live stream)",
    "fixed": "that TV's sound is fixed: only its own remote mutes it",
    "busy": "a cast to it is still starting; try again in a few seconds",
    "no_answer": "the TV didn't confirm it",
    "refused": "the TV's player turned it down",
    "cant_loop": "only a YouTube video, or a video or track cast with loop, loops; not a live"
    " stream",
}


def clock_seconds(raw: Any) -> float | str | None:
    """Seconds from a number or a clock ("1:23", "1:02:03", "-0:30"), or why not."""
    if raw is None or raw == "":
        return None
    wrong = "a time is seconds (90) or a clock (1:30, 1:02:03)."
    if isinstance(raw, bool):
        return wrong
    if isinstance(raw, (int, float)):
        value = float(raw)
    else:
        text = str(raw).strip()
        m = _CLOCK.fullmatch(text)
        if m:
            hours, mins, secs = int(m.group(2) or 0), int(m.group(3)), int(m.group(4))
            if secs >= 60 or (m.group(2) and mins >= 60):
                return wrong
            value = hours * 3600 + mins * 60 + secs
            value = -value if m.group(1) else value
        else:
            try:
                value = float(text)
            except ValueError:
                return wrong
    if not math.isfinite(value) or abs(value) > 86400:
        return wrong
    return value


def clock_words(seconds: float | None) -> str:
    if seconds is None:
        return "?"
    whole = int(seconds)
    h, rest = divmod(whole, 3600)
    m, sec = divmod(rest, 60)
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


def player_words(player: dict[str, Any]) -> str:
    """Where the player is, in the owner's words: "playing at 1:40 of 10:00"."""
    state = str(player.get("player_state") or "").lower()
    if state not in ("playing", "paused", "buffering"):
        return ""
    at, end = player.get("position"), player.get("duration")
    if not isinstance(at, (int, float)):
        return state
    if not isinstance(end, (int, float)):
        end = None
    looping = ", on a loop" if player.get("loop") is True else ""
    return f"{state} at {clock_words(at)}" + (f" of {clock_words(end)}" if end else "") + looping


async def press_remote(
    casts: CastService, tvs: list[dict[str, Any]], wanted: str, action: str, args: dict[str, Any]
) -> str | ToolOutput:
    """The remote for the box's own cast: pause, resume, seek (`to` a time, or `by` a jump),
    mute, unmute, and loop or unloop a YouTube video or a clip cast to loop. No card, like
    stop: only while that cast is still on the screen."""
    op = REMOTE_OPS[action]
    seconds: float | None = None
    if action == "seek":
        to, by = clock_seconds(args.get("to")), clock_seconds(args.get("by"))
        if isinstance(to, str) or isinstance(by, str):
            return f"`to` / `by`: {to if isinstance(to, str) else by}"
        if (to is None) == (by is None):
            return "For seek, give `to` (a time from the start) or `by` (a jump, -30 back), one."
        if to is not None and to < 0:
            return "`to` is a time from the start, not below 0; give `by` to go back."
        op, seconds = ("seek", to) if to is not None else ("jump", by)
    if not wanted:
        return f"Name the `tv` to {action}."
    tv = match_tv(tvs, wanted)
    if isinstance(tv, str):
        return tv
    tv_id, tv_name = str(tv["id"]), str(tv.get("name") or "that TV")
    up = await live_now(casts, tvs)
    if isinstance(up, str):
        return up
    on = [v for v, _, tvs_on in up if tv_id in tvs_on]
    if not on:
        return (
            f"Nothing the box cast is up on {tv_name}, so it isn't the box's to control; the TV's"
            " remote does that."
        )
    view = on[0]
    try:
        out = await casts.control(view.id, tv_id, op, seconds)
    except HTTPException as exc:
        return f"The TVs can't be reached right now ({exc.detail}). Nothing was changed."
    except Exception as exc:  # noqa: BLE001 - a DB read; say so, not a trace
        log.warning("cast.control_failed", notice=view.id, error=repr(exc))
        return "The TV couldn't be controlled right now. Tell the owner."
    if out is None or not out.done:
        why = _REMOTE_WHY.get(out.why if out else "", "it wasn't done")
        return ToolOutput(f"Not done on {tv_name}: {why}.", result_brief=f"{action} refused")
    where = player_words(out.player)
    done = {
        "pause": "Paused",
        "resume": "Resumed",
        "seek": "Moved",
        "mute": "Muted",
        "unmute": "Unmuted",
        "loop": "Looping",
        "unloop": "Stopped looping",
    }[action]
    return ToolOutput(
        f"{done} “{view.title}” on {tv_name}" + (f"; it's {where}." if where else "."),
        result_brief=action,
    )


async def _play(
    casts: CastService,
    tv_id: str,
    title: str,
    frame: bytes,
    sound: bytes | None,
    film: bytes | Path | None,
    replace: bool = False,
    hold_s: int | None = None,
    loop: bool = False,
) -> CastView:
    return await play_clip(
        casts,
        sender="jerv",
        title=title or "A video from Jerv",
        frame=frame,
        sound=sound,
        film=film,
        tv_ids=[tv_id],
        replace=replace,
        hold_s=hold_s,
        loop=loop,
    )


async def play_clip(
    casts: CastService,
    *,
    sender: str,
    title: str,
    frame: bytes,
    sound: bytes | None,
    film: bytes | Path | None,
    tv_ids: list[str],
    replace: bool = False,
    hold_s: int | None = None,
    loop: bool = False,
) -> CastView:
    """A video (`film`, best a file, which is never read into memory) or `frame` held under
    `sound`, made into the TVs' clip and cast to `tv_ids`: jerv's tool and the video card's
    Cast button both come here. `loop` starts it over each time it ends, until it is stopped.
    Raises `K.ClipError` when the clip can't be made."""
    # A video's clip is a file as big as the video, kept only until the TVs have their copies,
    # and removed off the loop: unlinking gigabytes is not free.
    tmp = await asyncio.to_thread(tempfile.mkdtemp, prefix="jbrain-cast-")
    try:
        clip: bytes | Path
        if film is not None:
            made = await K.video(film, Path(tmp))
            clip, seconds = made.path, made.seconds
            size = (await asyncio.to_thread(clip.stat)).st_size
        else:
            still = await K.still_with_sound(frame, sound or b"", hold_s)
            clip, seconds, size = still.data, still.seconds, len(still.data)
        if size > VIDEO_MAX_BYTES:
            raise K.ClipError(
                f"it comes to {size // 2**20} MB, over the {VIDEO_MAX_BYTES // 2**20} MB a TV takes"
            )
        return await casts.play(
            sender=sender,
            title=title,
            poster=frame,
            clip=clip,
            clip_seconds=seconds,
            tv_ids=tv_ids,
            replace=replace,
            loop=loop,
        )
    finally:
        await asyncio.to_thread(shutil.rmtree, tmp, True)


#: The tool that writes the daily briefing (agent/news_briefing.py), preferred by "latest".
_BRIEFING_TOOL = "news_briefing"
#: The pace the phone's player estimates by (`reportSections.ts` WORDS_PER_SECOND).
_WORDS_PER_S = 2.6


async def find_report(
    maker: async_sessionmaker[AsyncSession], ref: str, session_id: str | None, principal_id: str
) -> ReportRecord | None:
    """The report a `briefing` names: a library id (or exact question), or "latest" — the newest
    briefing this chat wrote, else the newest anywhere (the daily one runs in its own session),
    else this chat's newest report, else the library's newest."""
    if ref.lower() not in ("latest", "last", "newest"):
        return await fetch_report(maker, ref, principal_id=principal_id)
    mine = await list_reports_for_session(
        maker, session_id=session_id or "", limit=10, principal_id=principal_id
    )
    pick = next((r.id for r in mine if r.tool == _BRIEFING_TOOL), None)
    pick = pick or await latest_report_id(maker, tool=_BRIEFING_TOOL, principal_id=principal_id)
    if pick is None and mine:
        pick = mine[0].id
    if pick is None:
        rows, _ = await list_reports(maker, limit=1, principal_id=principal_id)
        pick = rows[0].id if rows else None
    return await fetch_report(maker, pick, principal_id=principal_id) if pick else None


def briefing_minutes(stories: list[B.Story]) -> int:
    words = sum(len(s.words.split()) for s in stories)
    return max(1, round(words / _WORDS_PER_S / 60))


def chapter_words(briefings: B.BriefingCasts | None, up: Up) -> str:
    """For each briefing the box has up, where each story starts, so a skip is a seek."""
    if briefings is None:
        return ""
    lines = []
    for view, _left, _on in up:
        job = briefings.for_notice(view.id)
        if job is None or not job.chapters:
            continue
        starts = ", ".join(
            f"{k + 1} {t} {clock_words(at)}"
            for k, (t, at) in enumerate(zip(job.titles, job.chapters, strict=False))
        )
        lines.append(f"“{view.title}” is a briefing; seek `to` a story's start: {starts}.")
    return "\n".join(lines)


def briefing_refusal(reason: str) -> str:
    return {
        "nothing_to_say": "that report has nothing to read aloud",
        "too_long": f"read aloud it runs past the {K.MAX_SECONDS // 60} minutes a TV plays",
        "tts_unavailable": "the box can't speak right now",
        "too_many_stories": f"it has more than the {B.MAX_STORIES} stories a TV briefing takes",
    }.get(reason, reason)


def build_cast_handlers(
    casts: CastService,
    *,
    maker: async_sessionmaker[AsyncSession],
    blobs: BlobStore,
    images: GeneratedImageRepo,
    attachments: TurnAttachmentRepo,
    granted: Granted,
    meta: Meta,
    proposals: ProposalRepo | None,
    fetch: ArtifactFiles | None = None,
    speak: Speak | None = None,
    youtube: YouTubeCardFetcher | None = None,
    cameras: Cameras | None = None,
    live_streams: LiveLister = list_channel_streams,
    live_search: LiveLister = search_live,
    briefings: B.BriefingCasts | None = None,
) -> dict[str, ToolHandler]:
    """`granted` is the owner's "This chat" on an earlier card for that TV, or the chat's
    Settings switch for it, read per call;
    `meta` is the frame's top line ("Jerv · via jbrain · 13:05"); `proposals` stages the card;
    `fetch` reads a chat artifact (a track or video to play), `speak` says `say` aloud, and
    `youtube` titles a YouTube link's card, `cameras` names the cameras a live picture
    can come from, and `live_streams` / `live_search` ask YouTube what a channel, or a few
    words, has live now (blocking listers, run off the loop), and `briefings` reads a report
    aloud on a TV (`cast.briefing`)."""

    async def stage_card(
        ctx: ToolContext, tv_id: str, tv_name: str, label: str, preview: dict[str, Any]
    ) -> str | ToolOutput:
        pid = ctx.session.principal_id
        if proposals is None or not pid:
            return (
                f"Not cast: casting to {tv_name} needs the owner's approval, and it can't be put"
                " to them here."
            )
        node = NodeSpec(id=str(uuid.uuid4()), type="leaf", op=CAST_OP, label=label, preview=preview)
        domain, stager = card_scope(ctx)
        spec = ProposalSpec(
            kind="cast",  # = CAST_PROPOSAL_KIND; a literal so the CHECK test sees it
            domain=domain,
            title=label,
            nodes=[node],
            provenance={"source": "chat"},
            session_id=ctx.agent_session_id,
        )
        try:
            prop_id = await proposals.stage(stager, principal_id=pid, spec=spec)
        except Exception as exc:  # noqa: BLE001 - "internal error" tells the model nothing
            log.warning("cast.stage_failed", tv=tv_id, error=repr(exc))
            return (
                f"Not cast: casting to {tv_name} needs the owner's approval and the card couldn't"
                " be made. Don't retry; tell the owner."
            )
        return ToolOutput(
            f"Not cast yet: it is on an approval card in the chat ({label}). It goes to"
            f" {tv_name} when the owner approves, and you hear the outcome then. Don't stage it"
            " again; stop here and tell the owner it is waiting on their approval.",
            proposal=ProposalRef(proposal_id=prop_id, kind=CAST_PROPOSAL_KIND),
            result_brief="waiting on approval",
        )

    async def _unknown(video_id: str) -> bool:
        if youtube is None:
            return False
        try:
            return await youtube.meta(video_id) is None
        except YouTubeUnavailable:
            return False  # an outage says nothing about the video

    async def cast_youtube(
        arguments: dict[str, Any],
        ctx: ToolContext,
        tv_id: str,
        tv_name: str,
        state: str,
        replace: bool,
    ) -> str | ToolOutput:
        if any(arguments.get(k) for k in ("artifact", "image_id", "attachment_id", "say")):
            return (
                "A YouTube video plays as it is: give `youtube` alone, without a picture or `say`."
            )
        seconds = _youtube_seconds(arguments.get("seconds"))
        if isinstance(seconds, str):
            return seconds
        loop = arguments.get("loop") is True
        raw = str(arguments.get("youtube") or "")
        video_id = youtube_id(raw)
        if video_id is None:
            # A channel or a few words: what is live there now, in this one call.
            live = await find_live(raw, streams=live_streams, search=live_search)
            if isinstance(live, str):
                return live
            video_id = live.video_id
        elif video_id == raw.strip() and video_id.isalpha() and await _unknown(video_id):
            # A one-word name can look like an id ("SkyNewsLive" is 11 letters). One YouTube
            # has no video under is searched as words, and the matches go back to pick from;
            # any other answer (none live, an outage) casts it as the id it may still be, since
            # oEmbed also misses a real video whose embedding is off.
            live = await find_live(raw, streams=live_streams, search=live_search)
            if isinstance(live, str) and live.startswith(LIVE_MATCHES):
                return (
                    f"{live}\nIf {video_id} was a video id, not a name, cast"
                    f" youtube.com/watch?v={video_id} instead."
                )
        found_title, author, thumb = await youtube_still(youtube, video_id)
        title = str(arguments.get("title") or "").strip() or found_title
        if len(title.encode()) > TITLE_MAX:
            return f"`title` is at most {TITLE_MAX} bytes."
        top = await meta()
        body = f"{author} · on YouTube" if author else "On YouTube"
        try:
            frame = await asyncio.to_thread(F.render, title, body, thumb, meta=top)
        except F.FrameError:
            frame = await asyncio.to_thread(F.render, title, body, None, meta=top)
        try:
            row = await persist_chat_image(
                maker,
                ctx.session,
                blobs,
                images,
                data=frame,
                provenance=PROVENANCE_CAST,
                model="cast",
                prompt=title,
            )
        except (UndecodableImage, ImageTooLarge):
            return "Not cast: the frame couldn't be kept."
        if await granted(ctx.session, ctx.agent_session_id, tv_id):
            try:
                view = await casts.youtube(
                    sender="jerv",
                    title=title,
                    poster=frame,
                    video_id=video_id,
                    seconds=seconds,
                    tv_ids=[tv_id],
                    replace=replace,
                    loop=loop,
                )
            except CastRefused as exc:
                return ToolOutput(refusal_words(exc), result_brief=f"refused: {exc.reason}")
            except HTTPException as exc:
                return f"The TVs can't be reached right now ({exc.detail}). Nothing was cast."
            said, shown = youtube_words(view, loop)
            return ToolOutput(
                said,
                view=chat_image_view(row) if arguments.get("show") is True else None,
                result_brief="shown" if shown else "not shown",
            )
        label = f"Update what's on {tv_name}" if replace else f"Play YouTube on {tv_name}"
        return await stage_card(
            ctx,
            tv_id,
            tv_name,
            label,
            {
                "tv_id": tv_id,
                "tv_name": tv_name,
                "woke": state == "standby",
                "image": str(row.id),
                "title": title,
                "body": f"{title} · {body}",
                "text": body,
                "seconds": seconds,
                "meta": top,
                # Read again when the owner approves (`cast_executor`): the id is all that
                # goes to the TV.
                "youtube": video_id,
                "replace": replace,
                **({"loop": True} if loop else {}),
            },
        )

    async def cast_camera(
        arguments: dict[str, Any],
        ctx: ToolContext,
        tv_id: str,
        tv_name: str,
        state: str,
        replace: bool,
    ) -> str | ToolOutput:
        if any(arguments.get(k) for k in ("artifact", "image_id", "attachment_id", "say")):
            return "A camera plays live as it is: give `camera` alone, without a picture or `say`."
        if cameras is None:
            return "Not cast: no cameras are set up on this box."
        wanted = str(arguments.get("camera") or "").strip()
        found = find_camera(await cameras(ctx.session), wanted)
        if found is None:
            names = ", ".join(repr(c.name) for c in await cameras(ctx.session)) or "none"
            return f"No camera called {wanted!r}. The cameras are: {names}."
        seconds = _live_seconds(arguments.get("seconds"))
        if isinstance(seconds, str):
            return seconds
        top = await meta()
        title = f"{found.name} · live"
        frame = await asyncio.to_thread(F.render, title, "Live from the camera", None, meta=top)
        try:
            row = await persist_chat_image(
                maker,
                ctx.session,
                blobs,
                images,
                data=frame,
                provenance=PROVENANCE_CAST,
                model="cast",
                prompt=title,
            )
        except (UndecodableImage, ImageTooLarge):
            return "Not cast: the frame couldn't be kept."
        # Always on a card, whatever "This chat" or the chat's Settings allowed for the TV:
        # that grant was given for pictures and words, and a live camera (an indoor one, say)
        # is more than that, while the model naming it may have been steered by a page it read.
        mins = round(seconds / 60)
        label = f"Update what's on {tv_name}" if replace else f"Cast {found.name} live to {tv_name}"
        return await stage_card(
            ctx,
            tv_id,
            tv_name,
            label,
            {
                "tv_id": tv_id,
                "tv_name": tv_name,
                "woke": state == "standby",
                "image": str(row.id),
                "title": title,
                "body": f"{found.name} camera, live, for {mins} min",
                "text": "Live from the camera",
                "seconds": seconds,
                "meta": top,
                # Read again when the owner approves (`cast_executor`): the stream is named
                # from the id alone.
                "camera": found.id,
                "camera_name": found.name,
                "replace": replace,
            },
        )

    async def cast_briefing(
        arguments: dict[str, Any], ctx: ToolContext, tv_id: str, tv_name: str, state: str
    ) -> str | ToolOutput:
        others = ("artifact", "image_id", "attachment_id", "say", "youtube", "camera")
        if any(arguments.get(k) for k in others):
            return "A briefing plays as it is: give `briefing` alone, without a picture or `say`."
        if briefings is None:
            return "Not cast: reports can't be read aloud on a TV from this box."
        ref = str(arguments.get("briefing") or "").strip()
        try:
            report = await find_report(
                maker, ref, ctx.agent_session_id, ctx.session.principal_id or ""
            )
        except Exception as exc:  # noqa: BLE001 - a DB read; say so, not a trace
            log.warning("cast.briefing_report_failed", error=repr(exc))
            return "The report library can't be read right now. Tell the owner."
        if report is None:
            return (
                f"No report found for {ref!r}. Give a report's id from list_research_reports, or"
                " `latest` for the newest briefing."
            )
        found = B.stories(report.report_md)
        if not found:
            return "Not cast: that report has nothing to read aloud."
        title = report.question.encode()[:TITLE_MAX].decode(errors="ignore") or "News briefing"
        mins = briefing_minutes(found)
        frame = await asyncio.to_thread(briefings.slide, title, found, 0)
        try:
            row = await persist_chat_image(
                maker,
                ctx.session,
                blobs,
                images,
                data=frame,
                provenance=PROVENANCE_CAST,
                model="cast",
                prompt=title,
            )
        except (UndecodableImage, ImageTooLarge):
            return "Not cast: the frame couldn't be kept."
        if await granted(ctx.session, ctx.agent_session_id, tv_id):
            try:
                briefings.start(report_md=report.report_md, title=title, tv_id=tv_id, sender="jerv")
            except CastRefused as exc:
                return f"Not cast: {briefing_refusal(exc.reason)}."
            return ToolOutput(
                f"Getting the briefing ready for {tv_name}: the box is reading its {len(found)}"
                f" stories aloud (about {mins} min), so it starts there in a few minutes. Tell"
                " the owner. Once it is up, `status` lists where each story starts, so skipping"
                " a story is a seek `to` its start.",
                view=chat_image_view(row) if arguments.get("show") is True else None,
                result_brief="getting ready",
            )
        return await stage_card(
            ctx,
            tv_id,
            tv_name,
            f"Play the briefing on {tv_name}",
            {
                "tv_id": tv_id,
                "tv_name": tv_name,
                "woke": state == "standby",
                "image": str(row.id),
                "title": title,
                "body": f"{title} · {len(found)} stories, about {mins} min, read aloud",
                "text": "",
                "seconds": SECONDS_DEFAULT,
                "meta": "",
                # Read again by id when the owner approves (`cast_executor`).
                "briefing": report.id,
            },
        )

    async def cast_to_tv(arguments: dict[str, Any], ctx: ToolContext) -> str | ToolOutput:
        try:
            tvs = list((await casts.tvs()).get("tvs") or [])
        except HTTPException as exc:
            return f"The TVs can't be reached right now ({exc.detail}). Tell the owner."
        action = str(arguments.get("action") or "cast").strip().lower()
        wanted = str(arguments.get("tv") or "").strip()
        if action == "status":
            up = await live_now(casts, tvs)
            if isinstance(up, str):
                return up
            chapters = chapter_words(briefings, up)
            return ToolOutput(
                listing(tvs)
                + "\n\n"
                + up_words(up, tv_players(tvs))
                + (f"\n{chapters}" if chapters else ""),
                result_brief=f"{len(up)} up now",
            )
        if action == "stop":
            return await take_down(casts, tvs, wanted, str(arguments.get("notice") or ""))
        if action == "volume":
            return await turn_volume(
                casts, tvs, wanted, arguments.get("level"), arguments.get("change")
            )
        if action in REMOTE_OPS:
            return await press_remote(casts, tvs, wanted, action, arguments)
        if action not in ("cast", "update"):
            return (
                "`action` is cast (the default), update, status, stop, volume, pause, resume,"
                " seek, mute, unmute, loop or unloop."
            )
        if action == "update" and not wanted:
            return "Name the `tv` to update."
        if not wanted:
            return ToolOutput(listing(tvs), result_brief=f"{len(tvs)} TVs")
        tv = match_tv(tvs, wanted)
        if isinstance(tv, str):
            return tv
        tv_id, tv_name = str(tv["id"]), str(tv.get("name") or "TV")
        state = str(tv.get("state") or "unknown")
        replace = False
        if action == "update":
            up = await live_now(casts, tvs)
            if isinstance(up, str):
                return up
            # In its place, if the box has something up there; else an ordinary cast.
            replace = any(tv_id in tvs_on for _, _, tvs_on in up)
        if not replace and state not in ("idle", "standby"):
            # The sidecar's gate would skip it anyway; saying so now spares the owner a card.
            return (
                f"Not cast: {tv_name} is {_state_words(tv)}. A cast never goes over something"
                " on screen. Tell the owner rather than retrying."
            )
        if str(arguments.get("briefing") or "").strip():
            return await cast_briefing(arguments, ctx, tv_id, tv_name, state)
        if str(arguments.get("youtube") or "").strip():
            return await cast_youtube(arguments, ctx, tv_id, tv_name, state, replace)
        if str(arguments.get("camera") or "").strip():
            return await cast_camera(arguments, ctx, tv_id, tv_name, state, replace)
        title = str(arguments.get("title") or "").strip()
        body = str(arguments.get("body") or "").strip()
        if len(title.encode()) > TITLE_MAX or len(body.encode()) > BODY_MAX:
            return f"`title` is at most {TITLE_MAX} bytes and `body` {BODY_MAX}."
        if body and not title:
            return "`body` goes under a `title`: give one."
        image_id = str(arguments.get("image_id") or "")
        attachment_id = str(arguments.get("attachment_id") or "")
        picture: bytes | None = None
        if image_id and attachment_id:
            return "Give image_id or attachment_id, not both."
        if image_id or attachment_id:
            found = await resolve_source(
                image_id,
                attachment_id,
                session_ctx=ctx.session,
                agent_session_id=ctx.agent_session_id,
                blobs=blobs,
                repo=images,
                attachments=attachments,
                maker=maker,
            )
            if isinstance(found, str):
                return found
            picture = found[0]
        artifact = str(arguments.get("artifact") or "").strip()
        say = str(arguments.get("say") or "").strip()
        sound: bytes | None = None
        film: bytes | Path | None = None
        if artifact:
            if picture is not None:
                return "Give the picture as `artifact` or as image_id/attachment_id, not both."
            if fetch is None:
                return "Not cast: chat artifacts can't be read here."
            got = await fetch_media(fetch, ctx, artifact)
            if isinstance(got, str):
                return got
            kind, data = got
            if isinstance(data, Path):
                film = data
            elif kind == "picture":
                picture = data
            else:
                sound = data
        if say:
            if len(say) > SAY_MAX_CHARS:
                return f"`say` is at most {SAY_MAX_CHARS} characters."
            if sound is not None or film is not None:
                return "`say` is its own sound: give it or a track or video, not both."
        if film is not None and (picture is not None or title or say):
            return "A video plays as it is: give it alone, without a picture, words or `say`."
        if picture is None and not title and sound is None and film is None and not say:
            return "Give a picture, a track or a video to cast (artifact or image_id), or a title."
        if film is None and picture is None and not title:
            # Something to look at while it plays: the words, or a plain card.
            title, body = ("From Jerv", say) if say else ("Now playing", body)
            body = body.encode()[:BODY_MAX].decode(errors="ignore")
        seconds = _seconds(arguments.get("seconds"))
        if isinstance(seconds, str):
            return seconds
        loop = arguments.get("loop") is True
        if loop and film is None and sound is None and not say:
            return "`loop` is for a video or a track (or a YouTube video): a still doesn't end."
        # A picture under speech or a track stays up for `seconds` when it is given, not just
        # while the sound runs; a video plays as it is.
        hold = seconds if arguments.get("seconds") is not None and film is None else None
        if say:
            if speak is None:
                return "Not cast: the box can't speak right now. Cast it without `say`."
            try:
                sound = await speak(say)
            except NoticeRefused:
                return "Not cast: the box can't speak right now. Cast it without `say`."
        top = await meta()
        try:
            if film is not None:
                frame = await asyncio.to_thread(F.take, await K.first_frame(film))
            elif title:
                # With words, the box's notice layouts; a picture alone fills the screen.
                frame = await asyncio.to_thread(F.render, title, body, picture, meta=top)
            else:
                frame = await asyncio.to_thread(F.take, picture or b"")
        except F.FrameError:
            return "Not cast: that picture can't be read."
        except K.ClipError:
            return "Not cast: that video can't be read."
        runs: float | None = None
        if sound is not None or film is not None:
            runs = await K.duration(film if film is not None else sound or b"")
            if runs is None:
                return "Not cast: that sound or video can't be read."
            if film is None:
                # A still's clip opens on its picture alone, then holds it past the sound.
                runs = max(runs + K.LEAD_IN_S, hold or 0)
        try:
            row = await persist_chat_image(
                maker,
                ctx.session,
                blobs,
                images,
                data=frame,
                provenance=PROVENANCE_CAST,
                model="cast",
                prompt=title or f"Cast to {tv_name}",
            )
        except (UndecodableImage, ImageTooLarge):
            return "Not cast: the frame couldn't be kept."

        if await granted(ctx.session, ctx.agent_session_id, tv_id):
            try:
                if runs is None:
                    view = await _send(casts, tv_id, title, body, frame, seconds, top, replace)
                else:
                    view = await _play(casts, tv_id, title, frame, sound, film, replace, hold, loop)
            except K.ClipError as exc:
                return _clip_words(exc)
            except CastRefused as exc:
                return ToolOutput(refusal_words(exc), result_brief=f"refused: {exc.reason}")
            except HTTPException as exc:
                return f"The TVs can't be reached right now ({exc.detail}). Nothing was cast."
            said, shown = clip_words(view) if loop else outcome_words(view)
            # The frame stays out of the chat unless asked: it is mostly an artifact the chat
            # already shows, and a copy per cast is noise (owner, 2026-12-20).
            return ToolOutput(
                said,
                view=chat_image_view(row) if arguments.get("show") is True else None,
                result_brief="shown" if shown else "not shown",
            )

        if replace:
            label = f"Update what's on {tv_name}"
        elif film is not None:
            label = f"Play a video on {tv_name}"
        elif say:
            label = f"Say this on {tv_name}"
        elif sound is not None:
            label = f"Cast to {tv_name}, with sound"
        else:
            label = f"Cast to {tv_name}"
        if loop and runs is not None:
            # The owner approves a repeat for hours, so the card says so.
            label += ", on a loop"
        return await stage_card(
            ctx,
            tv_id,
            tv_name,
            label,
            {
                "tv_id": tv_id,
                "tv_name": tv_name,
                "woke": state == "standby",
                "image": str(row.id),
                "title": title,
                "body": say or (title if not body else f"{title} · {body}"),
                "text": body,
                "seconds": seconds,
                "meta": top,
                # Sound or motion, read again when the owner approves (`cast_executor`).
                "sound": artifact if sound is not None and not say else "",
                "video": artifact if film is not None else "",
                "say": say,
                "runs_s": round(runs) if runs is not None else None,
                "hold_s": hold if runs is not None else None,
                # In place of what the box has up there; the sidecar checks it is still ours.
                "replace": replace,
                **({"loop": True} if loop and runs is not None else {}),
            },
        )

    return {"cast_to_tv": cast_to_tv}


def cast_executor(
    casts: CastService,
    *,
    maker: async_sessionmaker[AsyncSession],
    blobs: BlobStore,
    images: GeneratedImageRepo,
    fetch: ArtifactFiles | None = None,
    speak: Speak | None = None,
    cameras: Cameras | None = None,
    briefings: B.BriefingCasts | None = None,
) -> LeafExecutor:
    """Cast an approved card's frame. The card is stored data, so its frame is read back from
    the chat image it names (owner-only, under the enacting owner's session) and drawn through
    `frame.take` again on the way out. A TV that has since become busy is skipped by the
    sidecar's own gate, and the leaf is held with its words rather than reported cast."""

    async def execute(ctx: SessionContext, proposal: ProposalRow, node: NodeRow) -> None:
        if node.op != CAST_OP:
            return
        if proposal.kind != CAST_PROPOSAL_KIND:
            raise LeafRefused("not a cast card")
        p = node.preview
        tv_id, image_id = str(p.get("tv_id") or ""), str(p.get("image") or "")
        if not tv_id or not image_id:
            raise LeafRefused("no TV or no picture on the card")
        async with scoped_session(maker, ctx) as s:
            row = await images.get(s, image_id)
        if row is None:
            raise LeafRefused("the picture on the card is gone")
        frame = await blobs.get(row.blob_sha256)
        seconds = _seconds(p.get("seconds"))
        title = str(p.get("title") or "")
        sound_ref, video_ref = str(p.get("sound") or ""), str(p.get("video") or "")
        say = str(p.get("say") or "")
        replace = p.get("replace") is True
        camera_id = str(p.get("camera") or "")
        if camera_id:
            # The card is stored data: only a camera the owner still has goes live, under
            # the name it has now.
            camera = next(
                (c for c in (await cameras(ctx) if cameras else []) if c.id == camera_id),
                None,
            )
            if camera is None:
                raise LeafRefused("the camera on the card is no longer set up")
            live_s = _live_seconds(p.get("seconds"))
            try:
                view = await live_cast(
                    casts,
                    tv_id,
                    camera.id,
                    camera.name,
                    frame,
                    live_s if isinstance(live_s, int) else LIVE_SECONDS_DEFAULT,
                    replace,
                )
            except CastRefused as exc:
                raise LeafRefused(refusal_words(exc)) from None
            except HTTPException as exc:
                raise LeafRefused(f"the TVs can't be reached ({exc.detail})") from None
            said, shown = live_words(view)
            if not shown:
                raise LeafRefused(said)
            return
        briefing = str(p.get("briefing") or "")
        if briefing:
            await _enact_briefing(ctx, tv_id, briefing)
            return
        video_id = str(p.get("youtube") or "")
        if video_id:
            loop = p.get("loop") is True
            await _enact_youtube(tv_id, title, frame, video_id, p.get("seconds"), replace, loop)
            return
        if sound_ref or video_ref or say:
            hold = _seconds(p.get("hold_s")) if p.get("hold_s") is not None else None
            await _enact_clip(
                ctx,
                proposal,
                tv_id,
                title,
                frame,
                sound_ref,
                video_ref,
                say,
                replace,
                hold if isinstance(hold, int) and not video_ref else None,
                p.get("loop") is True,
            )
            return
        try:
            view = await _send(
                casts,
                tv_id,
                str(p.get("title") or ""),
                str(p.get("text") or ""),
                frame,
                seconds if isinstance(seconds, int) else SECONDS_DEFAULT,
                str(p.get("meta") or ""),
                replace,
            )
        except CastRefused as exc:
            raise LeafRefused(refusal_words(exc)) from None
        except HTTPException as exc:
            raise LeafRefused(f"the TVs can't be reached ({exc.detail})") from None
        said, shown = outcome_words(view)
        if not shown:
            raise LeafRefused(said)

    async def _enact_briefing(ctx: SessionContext, tv_id: str, report_id: str) -> None:
        if briefings is None:
            raise LeafRefused("reports can't be read aloud on a TV from this box")
        try:
            uuid.UUID(report_id)
        except ValueError:
            raise LeafRefused("the card's report is not a report id") from None
        report = await fetch_report(maker, report_id, principal_id=ctx.principal_id or "")
        if report is None:
            raise LeafRefused("the report on the card is gone")
        title = report.question.encode()[:TITLE_MAX].decode(errors="ignore")
        try:
            # It starts reading now and goes up in a few minutes; the card's answer is that.
            briefings.start(report_md=report.report_md, title=title, tv_id=tv_id, sender="jerv")
        except CastRefused as exc:
            raise LeafRefused(briefing_refusal(exc.reason)) from None

    async def _enact_youtube(
        tv_id: str,
        title: str,
        frame: bytes,
        video_id: str,
        raw_seconds: Any,
        replace: bool,
        loop: bool = False,
    ) -> None:
        # The card is stored data: only a well-formed id ever reaches the sidecar.
        if not valid_id(video_id):
            raise LeafRefused("the card's YouTube video is not a video id")
        seconds = _youtube_seconds(raw_seconds)
        try:
            view = await casts.youtube(
                sender="jerv",
                title=title or YOUTUBE_FALLBACK_TITLE,
                poster=frame,
                video_id=video_id,
                seconds=seconds if isinstance(seconds, int) else YOUTUBE_SECONDS_MAX,
                tv_ids=[tv_id],
                replace=replace,
                loop=loop,
            )
        except CastRefused as exc:
            raise LeafRefused(refusal_words(exc)) from None
        except HTTPException as exc:
            raise LeafRefused(f"the TVs can't be reached ({exc.detail})") from None
        said, shown = youtube_words(view, loop)
        if not shown:
            raise LeafRefused(said)

    async def _enact_clip(
        ctx: SessionContext,
        proposal: ProposalRow,
        tv_id: str,
        title: str,
        frame: bytes,
        sound_ref: str,
        video_ref: str,
        say: str,
        replace: bool,
        hold: int | None,
        loop: bool = False,
    ) -> None:
        sound: bytes | None = None
        film: bytes | Path | None = None
        if say:
            if speak is None:
                raise LeafRefused("the box can't speak right now")
            try:
                sound = await speak(say[:SAY_MAX_CHARS])
            except NoticeRefused:
                raise LeafRefused("the box can't speak right now") from None
        else:
            if fetch is None:
                raise LeafRefused("chat artifacts can't be read here")
            # As the chat it came from would read it: the card is stored data, so the ref is
            # resolved again, under the enacting owner, never trusted as bytes.
            chat = ToolContext(
                session=ctx,
                scopes=(),
                agent_session_id=proposal.session_id,
                agent_tools=ALL_KIND_TOOLS,
            )
            ref = video_ref or sound_ref
            got = await fetch_media(fetch, chat, ref)
            if isinstance(got, str):
                raise LeafRefused(got)
            kind, data = got
            if kind != ("video" if video_ref else "sound"):
                raise LeafRefused(f"{ref} is not the {kind} the card named")
            if isinstance(data, Path):
                film = data
            else:
                sound = data
        try:
            view = await _play(casts, tv_id, title, frame, sound, film, replace, hold, loop)
        except K.ClipError as exc:
            raise LeafRefused(f"the clip couldn't be made ({exc})") from None
        except CastRefused as exc:
            raise LeafRefused(refusal_words(exc)) from None
        except HTTPException as exc:
            raise LeafRefused(f"the TVs can't be reached ({exc.detail})") from None
        said, shown = outcome_words(view)
        if not shown:
            raise LeafRefused(said)

    return execute
