"""jerv's `watch_video`: watch a chat video in its own context, a span at a time
(docs/plans/HTML_VIDEO_PLAN.md, "Watching a video").

The engine samples every clip at one frame a second (`slot_roles.VIDEO_FPS`) and books each
frame pair at an image's charge whatever its size, because it scales each pair up to its image
token floor. So a rate and a size are both made in the clip: ffmpeg samples the span at the
asked fps, tiles consecutive small frames into one picture (`low` puts 16 in a 4x4 grid,
`medium` 4 in a 2x2, `full` one), and stretches every picture to a second of clip, so the
engine lands on each one. A whole video at low size is then cheap and a few seconds at full
size cost what they must; the model is told the arithmetic so it can choose.

The clip rides the call's result (`ToolOutput.videos`) for this turn only, like a tool's
pictures, and each call, each turn and each chat's hour are bounded. Every failure is a
sentence for the model.
"""

from __future__ import annotations

import base64
import math
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import structlog

from jbrain import media
from jbrain.agent.attachments import TurnAttachmentRepo, is_video_media_type
from jbrain.agent.inline_video import INLINE_VIDEO_BUDGET_TOKENS
from jbrain.agent.loop import ToolContext, ToolHandler, ToolOutput
from jbrain.agent.videomaketools import StillsLog, find_chat_video
from jbrain.db.session import scoped_session
from jbrain.llm import LlmVideo, slot_roles
from jbrain.models.video import GeneratedVideoRepo
from jbrain.storage import BlobStore

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

log = structlog.get_logger()

# size -> (longest edge of one frame, frames per side of a tile). A tile of 4x4 480 px frames
# or 2x2 960 px ones is about 1920x1080, the size one full frame is capped at.
SIZES: dict[str, tuple[int, int]] = {"low": (480, 4), "medium": (960, 2), "full": (1920, 1)}
DEFAULT_SIZE = "low"
MIN_FPS, MAX_FPS, DEFAULT_FPS = 1, 8, 4
# One call's clip, the same ceiling the owner set for a turn's attached clips.
CALL_BUDGET_TOKENS = INLINE_VIDEO_BUDGET_TOKENS
# Every clip of a turn stays in view for its later steps: a whole-video pass and a zoom fit.
TURN_BUDGET_TOKENS = 2 * CALL_BUDGET_TOKENS
MAX_WATCHES_PER_HOUR = 8
# Refuse an oversized upload before reading it, as analyze_video does.
_MAX_SOURCE_BYTES = 500 * 1024 * 1024
_NO_CHAT = "Videos are watched in a chat; this turn has none."
_NO_VIDEO = "No video with that id is in this chat."
_TOO_LARGE = "That video is too large to watch (over 500 MB)."

Transcoder = Callable[..., Awaitable[media.NativeClip]]


class _Invalid(ValueError):
    """A bad argument; the message is the sentence the model gets."""


def frames_in(seconds: float, fps: int) -> int:
    """Frames the fps filter takes from a span: one per 1/fps, plus one it may emit at the end."""
    return math.floor(seconds * fps + 1e-9) + 1


def clip_seconds(seconds: float, fps: int, size: str) -> int:
    """The clip's length as sent: one second per tile."""
    grid = SIZES[size][1]
    return math.ceil(frames_in(seconds, fps) / (grid * grid))


def watch_tokens(seconds: float, fps: int, size: str) -> int:
    return slot_roles.video_tokens_charge(clip_seconds(seconds, fps, size))


def fits_seconds(fps: int, size: str, budget: int = CALL_BUDGET_TOKENS) -> float:
    """The longest span `budget` holds at this rate and size, to a tenth of a second."""
    pairs = budget // slot_roles.IMAGE_TOKENS_CHARGE
    grid = SIZES[size][1]
    # video_tokens_charge books ceil((tiles + 1) / 2) pairs; the span's frames fill the tiles.
    tiles = 2 * pairs - 1
    return max(0.0, math.floor((tiles * grid * grid - 1) / fps * 10) / 10)


def over_budget(seconds: float, fps: int, size: str, budget: int) -> str | None:
    """None when the span fits `budget`, else the refusal that names what does."""
    tokens = watch_tokens(seconds, fps, size)
    if tokens <= budget:
        return None
    if budget < CALL_BUDGET_TOKENS:
        head = (
            f"{seconds:g} s at {size} and {fps} fps costs about {tokens} tokens, and this turn's"
            f" watching has {budget} left"
        )
    else:
        head = (
            f"{seconds:g} s at {size} and {fps} fps costs about {tokens} tokens, over the"
            f" {budget} one watch may use"
        )
    options = ((size, fps), (size, MIN_FPS), ("low", DEFAULT_FPS), ("full", DEFAULT_FPS))
    fit = ", ".join(
        f"{s} at {r} fps {fits_seconds(r, s, budget):g} s" for s, r in dict.fromkeys(options)
    )
    return f"{head}; nothing was watched. What fits: {fit}. Ask for a shorter span or less."


def timing_note(start_s: float, fps: int, size: str, tiles: int) -> str:
    """How a frame of the clip maps back to the video's own time."""
    grid = SIZES[size][1]
    if grid == 1:
        return (
            f"The clip has {tiles} frames, one per second of clip; ignore its own timestamps."
            f" Frame k (from 0) is at {start_s:g} + k/{fps} s of the video."
        )
    per = grid * grid
    return (
        f"The clip has {tiles} frames, one per second of clip; ignore its own timestamps. Each"
        f" frame is a {grid}x{grid} grid of {per} consecutive moments, read left to right, top"
        f" to bottom: cell c (from 0) of frame k is at {start_s:g} + (k*{per} + c)/{fps} s of"
        " the video. Black cells after the last moment are padding."
    )


def _number(arguments: dict, key: str) -> float | None:
    value = arguments.get(key)
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise _Invalid(f"{key} must be a number of seconds.")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise _Invalid(f"{key} must be a number of seconds.") from None
    if not math.isfinite(number) or number < 0:
        raise _Invalid(f"{key} must be a number of seconds, 0 or more.")
    return number


def _fps(arguments: dict) -> int:
    value = arguments.get("fps")
    if value is None or value == "":
        return DEFAULT_FPS
    try:
        number = float(value) if not isinstance(value, bool) else math.nan
    except (TypeError, ValueError):
        number = math.nan
    if not number.is_integer() or not MIN_FPS <= number <= MAX_FPS:
        raise _Invalid(f"fps must be a whole number from {MIN_FPS} to {MAX_FPS}.")
    return int(number)


def _size(arguments: dict) -> str:
    value = arguments.get("size")
    size = value.strip().lower() if isinstance(value, str) and value.strip() else DEFAULT_SIZE
    if size not in SIZES:
        raise _Invalid("size must be low, medium or full.")
    return size


def _span(arguments: dict, duration: float) -> tuple[float, float]:
    start = _number(arguments, "start_s") or 0.0
    end = _number(arguments, "end_s")
    end = duration if end is None else min(end, duration)
    if start >= duration:
        raise _Invalid(f"start_s is past the end: the video is {duration:g} s long.")
    if end <= start:
        raise _Invalid("end_s must be after start_s.")
    return start, end


@dataclass(frozen=True)
class _Source:
    label: str
    data: bytes
    duration: float | None


def build_video_watch_handlers(
    *,
    blobs: BlobStore,
    attachments: TurnAttachmentRepo,
    maker: async_sessionmaker[AsyncSession] | None,
    videos: GeneratedVideoRepo | None,
    transcode: Transcoder = media.transcode_watch_clip,
    probe: Callable[[Path], Awaitable[float | None]] = media.probe_duration_s,
    clock: Callable[[], float] = time.monotonic,
) -> dict[str, ToolHandler]:
    """main.py builds this where ffmpeg can transcode. Without the videorender sidecar
    (`maker`/`videos` None) only attached videos can be watched."""
    watches = StillsLog(clock)

    async def render_source(ctx: ToolContext, chat: uuid.UUID, wanted: str) -> _Source | str:
        if maker is None or videos is None:
            return "This box makes no videos, so only an attached video can be watched."
        async with scoped_session(maker, ctx.session) as session:
            row = await find_chat_video(session, videos, wanted, chat)
        if isinstance(row, str):
            return row
        if row.status != "ready" or not row.blob_sha256:
            return f"Video {row.id} is {row.status}, not ready: there is nothing to watch yet."
        if (row.size_bytes or 0) > _MAX_SOURCE_BYTES:
            return _TOO_LARGE
        try:
            data = await blobs.get(row.blob_sha256)
        except FileNotFoundError:
            return f"Video {row.id}'s file is no longer stored."
        return _Source(f"video {row.id}", data, row.duration_s)

    async def attachment_source(ctx: ToolContext, chat: uuid.UUID, wanted: str) -> _Source | str:
        try:
            uuid.UUID(wanted)
        except ValueError:
            return "source_attachment_id must be the id of a video attached in this chat."
        att_ctx = await attachments.session_read_context(ctx.session, str(chat))
        info = await attachments.get(att_ctx, wanted) if att_ctx is not None else None
        # RLS scopes an attachment by domain, not chat: the chat check keeps it to this one.
        if info is None or info.session_id != str(chat):
            return _NO_VIDEO
        if not is_video_media_type(info.media_type):
            return "That attachment is not a video."
        if info.size_bytes > _MAX_SOURCE_BYTES:
            return _TOO_LARGE
        try:
            data = await blobs.get(info.sha256)
        except FileNotFoundError:
            return "That file is no longer available."
        return _Source(f'"{info.filename}"', data, None)

    async def watch_video_tool(arguments: dict, ctx: ToolContext) -> str:
        chat = _video_chat(ctx)
        if chat is None:
            return _NO_CHAT
        if not ctx.can_see_video:
            return (
                "This model cannot watch video, so nothing was watched. For an attached video"
                " use analyze_video; for a render, check_video's stills."
            )
        video_id = str(arguments.get("video_id") or "").strip().lower()
        attachment_id = str(arguments.get("source_attachment_id") or "").strip()
        if bool(video_id) == bool(attachment_id):
            return (
                "watch_video needs exactly one of video_id (a video made in this chat) or"
                " source_attachment_id (a video attached in this chat)."
            )
        try:
            fps, size = _fps(arguments), _size(arguments)
        except _Invalid as exc:
            return str(exc)
        if watches.this_hour(chat) >= MAX_WATCHES_PER_HOUR:
            return (
                f"This chat has watched {MAX_WATCHES_PER_HOUR} spans this hour, the most it may;"
                " nothing was watched. Answer from what you have seen, and tell the owner."
            )
        if video_id:
            if len(video_id) < 8:
                return "video_id must be a video id from this chat, or its first 8+ characters."
            source = await render_source(ctx, chat, video_id)
        else:
            source = await attachment_source(ctx, chat, attachment_id)
        if isinstance(source, str):
            return source
        async with media.staged_video(source.data) as path:
            duration = source.duration or await probe(path)
            if not duration:
                return f"The length of {source.label} cannot be read, so it cannot be watched."
            try:
                start, end = _span(arguments, duration)
            except _Invalid as exc:
                return str(exc)
            seconds = end - start
            # Clips attached to or carried into this turn ride every step alongside the watches.
            left = TURN_BUDGET_TOKENS - ctx.riding_video_tokens - sum(ctx.watched_video_tokens)
            refusal = over_budget(seconds, fps, size, min(CALL_BUDGET_TOKENS, left))
            if refusal is not None:
                return refusal
            edge, grid = SIZES[size]
            try:
                # The charge comes from the clip ffmpeg makes: never more frames than were checked.
                clip = await transcode(
                    path,
                    start_s=start,
                    seconds=seconds,
                    fps=fps,
                    max_edge=edge,
                    grid=grid,
                    max_frames=clip_seconds(seconds, fps, size),
                )
            except media.TranscodeError as exc:
                log.warning("agent.watch_video.transcode_failed", error=str(exc))
                return f"{source.label} could not be cut for watching ({exc})."
        if clip.data is None:
            return f"{source.label} could not be cut for watching."
        tiles = round(clip.seconds) if clip.seconds else clip_seconds(seconds, fps, size)
        tokens = slot_roles.video_tokens_charge(tiles)
        ctx.watched_video_tokens.append(tokens)
        watches.add(chat)
        text = (
            f"Watching {source.label} from {start:g} to {end:g} s of its {duration:g} s, at {fps}"
            f" fps and {size} size, about {tokens} tokens: the clip is attached, look at it."
            f" {timing_note(start, fps, size, tiles)} You see frames only, no sound. The clip"
            " stays in view for the rest of this turn only, so say what you saw in your answer."
            f" To look closer, watch a few seconds again at full size or a higher fps (at full"
            f" and 4 fps {fits_seconds(DEFAULT_FPS, 'full'):g} s fit one watch)."
        )
        video = LlmVideo(
            media_type=media.NATIVE_VIDEO_MEDIA_TYPE,
            data=base64.b64encode(clip.data).decode("ascii"),
            seconds=float(tiles),
        )
        brief = f"{start:g}-{end:g} s · {size} · {fps} fps"
        return ToolOutput(text, result_brief=brief, videos=(video,))

    return {"watch_video": watch_video_tool}


def _video_chat(ctx: ToolContext) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(ctx.agent_session_id)) if ctx.agent_session_id else None
    except ValueError:
        return None
