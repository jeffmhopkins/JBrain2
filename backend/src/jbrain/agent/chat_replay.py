"""A jerv chat's replayed history and a turn's replay record, built from stored rows alone.

/chat and a plan step that runs inside its chat (`agent/continuation.py`, on an engine whose
cache follows content rather than slots) must send the same prompt for the same history, or the
second diverges from the first and the engine re-reads from there. Both build it here.
"""

import base64
import json
from bisect import bisect_left
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import structlog

from jbrain.agent import history_replay
from jbrain.agent.attachment_content import HISTORY_IMAGE_MARKER, anchored_image_content
from jbrain.agent.attachments import AttachmentInfo
from jbrain.agent.compact_override import CompactOverride
from jbrain.agent.inline_video import (
    INLINE_VIDEO_BUDGET_TOKENS,
    InlineClip,
    InlineVideos,
    carry_video_budget,
    clip_note,
)
from jbrain.agent.session import AgentSessionRepo
from jbrain.agent.transcript_accumulator import TranscriptAccumulator
from jbrain.agent.transcript_store import AgentTranscript, chunked_cut, trim_carried
from jbrain.db.session import SessionContext
from jbrain.llm import LlmImage, LlmMessage, LlmVideo, UserMessage
from jbrain.storage import BlobStore

log = structlog.get_logger()

# A turn whose last prompt came within this of the window replays cut, not whole (`wire_record`):
# the follow-up's own messages and the answer must still fit.
FULL_HEADROOM_TOKENS = 32_768
# The per-turn replay record's ceiling. It holds thinking, arguments and the turn's own blocks (the
# results stay in `tools`); a turn past this replays from its prose.
MAX_WIRE_CHARS = 2_000_000
# Tool pictures and clips one prompt replays, in bytes. The engine refuses a request body over
# 128 MiB (`--max-request-bytes`), and base64 adds a third.
MAX_REPLAYED_MEDIA_BYTES = 72 * 1024 * 1024


async def tool_media(blobs: BlobStore, digests: Sequence[str]) -> dict[str, str]:
    """The stored tool pictures and clips an exact replay shows again, base64 by digest, from
    `digests` newest first. One that cannot be read is left out, and its result replays without
    its media. Past `MAX_REPLAYED_MEDIA_BYTES` the oldest go in halves (`chunked_cut`): dropped
    one at a time, every new picture would move the cut and cost another full re-read."""
    out: dict[str, str] = {}
    sizes: list[int] = []
    for sha in reversed(digests):
        try:
            data = await blobs.get(sha)
        except Exception:  # noqa: BLE001 - missing media costs one re-read, not the turn
            log.warning("agent.tool_media_unread", sha=sha, exc_info=True)
            continue
        out[sha] = base64.b64encode(data).decode()
        sizes.append(len(data))
    for sha in list(out)[: chunked_cut(sizes, MAX_REPLAYED_MEDIA_BYTES, chunks=2)]:
        del out[sha]
    return out


async def replayed_history(
    transcript: AgentTranscript,
    sessions: AgentSessionRepo,
    blobs: BlobStore,
    ctx: SessionContext,
    session_id: str,
    *,
    exact: bool = False,
    context_window: int | None = None,
    pending_chars: int = 0,
    compact_now: bool = False,
    override: CompactOverride | None = None,
    can_see_images: bool = False,
    can_see_video: bool = False,
    may_compact: bool = True,
    before_seq: int | None = None,
) -> tuple[list[history_replay.Entry], bool] | None:
    """The transcript-built history, with the replay boundary moved (and stored) first so
    every render after this one agrees on it, and whether this render moved it. None when
    anything can't be read: the caller then runs without it rather than failing. `exact` (a
    local route) replays each recorded turn exactly as it was sent (`history_replay.build`) and
    compacts against `context_window`, the turn's slot cap; `pending_chars` is the turn's own new
    text, which the stored rows do not hold yet; `compact_now` is the owner's Compact now;
    `override` the owner's own levels; `can_see_images` and `can_see_video` whether the turn model
    is shown the pictures and clips earlier results returned. `may_compact` off gives None for a
    chat due for compaction: only a turn may move the boundary."""
    try:
        turns = await transcript.load(ctx, session_id, with_wire=True)
        # An edit's rerun answers from the chat as it stood before the edited message, which
        # stays stored until that answer is recorded in its place.
        if before_seq is not None:
            turns = [t for t in turns if t.seq < before_seq]
        floor = await sessions.replay_floor(ctx, session_id)
        moved = history_replay.advance_floor(
            turns,
            floor,
            exact=exact,
            context_window=context_window,
            pending_chars=pending_chars,
            compact_now=compact_now,
            override=override,
        )
        if moved != floor and not may_compact:
            return None
        if moved != floor:
            await sessions.advance_replay_floor(ctx, session_id, moved)
            log.info("agent.replay_floor_advanced", session=session_id, floor=moved)
        digests = (
            history_replay.media_digests(turns, moved, images=can_see_images, videos=can_see_video)
            if exact
            else []
        )
        media = await tool_media(blobs, digests)
        return history_replay.build(turns, moved, exact=exact, media=media), moved != floor
    except Exception:  # noqa: BLE001 - a turn must never fail on its history
        log.warning("agent.history_replay_unread", session=session_id, exc_info=True)
        return None


# An earlier turn's pictures and clips as the message placed right after it: (note, images,
# videos), keyed by that turn's index in the history.
Anchor = tuple[str, tuple[LlmImage, ...], tuple[LlmVideo, ...]]


def history_messages(
    entries: Sequence[history_replay.Entry], anchored: Mapping[int, Anchor] | None = None
) -> list[LlmMessage]:
    """The replayed history as /chat sends it: each turn's messages, its `anchored` pictures and
    clips (`carried_media`), then its tail (a replayed turn's own blocks came after its anchor)."""
    anchors = anchored or {}
    out: list[LlmMessage] = []
    for i, entry in enumerate(entries):
        out.extend(entry.messages)
        anchor = anchors.get(i)
        if anchor is not None:
            note, images, videos = anchor
            out.append(UserMessage(text=note, images=images, videos=videos))
        out.extend(entry.tail)
    return out


@dataclass(frozen=True)
class CarriedMedia:
    """The owner's earlier pictures and clips a turn keeps in view, placed at their own turns."""

    anchored: dict[int, Anchor]
    # Pictures whose turn the history does not hold: /chat shows them on the turn's own message.
    unanchored: list[AttachmentInfo]
    # What the anchors left of the image cap, for those.
    image_budget: int


async def carried_media(
    transcript: AgentTranscript,
    blobs: BlobStore,
    inline_videos: InlineVideos | None,
    ctx: SessionContext,
    session_id: str,
    history: Sequence[tuple[str, str]],
    *,
    cap: int,
    context_window: int | None,
    can_see_video: bool,
    already: frozenset[str] = frozenset(),
) -> CarriedMedia:
    """Keep the chat's earlier images (and clips) in view (docs/reference/ASSISTANT.md), each
    ANCHORED at its own turn of `history` (`(role, text)` per entry) as a byte-stable message:
    the engine's prefix cache matches a media chunk by content and position, so an anchored
    picture is read once and then rides the cached prefix. /chat and a plan step run inside its
    chat (`agent/continuation.py`) both place them here, so the two prompts agree through every
    picture. `ctx` is the session's attachment context; `already` the ids attached this turn;
    `cap` how many pictures stay in view."""
    recent = trim_carried(await transcript.recent_image_turns(ctx, session_id), cap)
    image_budget = cap
    unanchored: list[AttachmentInfo] = []
    # The PWA's history entry for an image turn carries an id-reference suffix the stored
    # message lacks, so a caption-less photo's raw text is "". Index the history ONCE under
    # both keys (the text before the marker, and the verbatim text) so a long or adversarial
    # history can't turn the matching into an event-loop-stalling scan (review, 2026-08-23).
    decorated_index: dict[str, list[int]] = {}
    exact_index: dict[str, list[int]] = {}
    for i, (role, content) in enumerate(history):
        if role != "user":
            continue
        at = content.find(HISTORY_IMAGE_MARKER)
        if at >= 0:
            decorated_index.setdefault(content[:at], []).append(i)
        exact_index.setdefault(content, []).append(i)

    def _claim(content: str, floor: int) -> int | None:
        # The first unclaimed occurrence at or after the floor, a decorated (image-bearing)
        # entry before a plain one with the same words, so a picture binds to its true turn.
        for index_map in (decorated_index, exact_index):
            positions = index_map.get(content)
            if positions:
                at = bisect_left(positions, floor)
                if at < len(positions):
                    return positions[at]
        return None

    # Oldest-first with a forward floor: the oldest match never moves as the chat grows, so an
    # anchor keeps its place render over render (newest-first drifted it onto each repeat of
    # the same words). A turn whose images are all excluded still consumes its entry.
    anchored: dict[int, Anchor] = {}
    floor = 0
    for content, infos in recent:
        claimed = _claim(content, floor)
        if claimed is not None:
            floor = claimed + 1
        infos = [info for info in infos if info.id not in already]
        if not infos:
            continue
        if claimed is None:
            unanchored.extend(infos)
            continue
        anchor_images, anchor_note = await anchored_image_content(
            blobs, infos, image_budget=image_budget
        )
        if len(anchor_images) < len(infos):
            # The budget starved this anchor: the overflow goes to the fallback, which shares
            # the budget, and a starved anchor changes bytes between renders (one re-read).
            unanchored.extend(infos[len(anchor_images) :])
            log.info(
                "chat.anchor_budget_starved",
                anchored=len(anchor_images),
                dropped_to_fallback=len(infos) - len(anchor_images),
            )
        if not anchor_images:
            continue
        image_budget -= len(anchor_images)
        anchored[claimed] = (anchor_note, tuple(anchor_images), ())
    if inline_videos is not None and can_see_video:
        # An earlier clip stays in view at its own turn under its own budget scaled to the
        # context, and past it the oldest go in halves (`chunked_cut`), never one per turn. A
        # clip whose turn cannot be matched is not carried: on the volatile tail it would be
        # re-read every turn, and its id is still in the history text.
        video_floor = 0
        matched: list[tuple[int, AttachmentInfo, int]] = []
        for content_text, video_infos in await transcript.recent_video_turns(ctx, session_id):
            claimed = _claim(content_text, video_floor)
            if claimed is None:
                continue
            video_floor = claimed + 1
            for info in video_infos:
                if info.id in already:
                    continue
                # Budgeted on the cached charge, so a long chat never fetches the clips the
                # cut would throw away; a clip never built at its own turn is not carried.
                tokens = await inline_videos.built_tokens(ctx, info)
                if tokens is not None:
                    matched.append((claimed, info, tokens))
        cut = chunked_cut(
            [tokens for _, _, tokens in matched], carry_video_budget(context_window), chunks=2
        )
        placed: dict[int, list[InlineClip]] = {}
        for claimed, info, _tokens in matched[cut:]:
            clip = await inline_videos.clip(ctx, info, budget=INLINE_VIDEO_BUDGET_TOKENS)
            if clip is not None:
                placed.setdefault(claimed, []).append(clip)
        for claimed, clips in placed.items():
            note, anchor_images, anchor_videos = anchored.get(claimed, ("", (), ()))
            anchored[claimed] = (
                "\n\n".join(p for p in (note, clip_note(clips)) if p),
                anchor_images,
                (*anchor_videos, *(c.video for c in clips)),
            )
    return CarriedMedia(anchored=anchored, unanchored=unanchored, image_budget=image_budget)


async def wire_record(
    blobs: BlobStore,
    acc: TranscriptAccumulator,
    turn_input: dict[str, list[str]] | None,
    *,
    agent: str,
    stop_reason: str,
    context_used: int | None,
    context_window: int | None,
    exact: bool = True,
) -> dict[str, Any] | None:
    """The turn as the model was sent it, for the exact replay — kept only for the persona
    whose history replays it (jerv), and only within `MAX_WIRE_CHARS`. A turn that ended at
    the slot's ceiling (overflowed, or within `FULL_HEADROOM_TOKENS` of the window) is marked
    `full`: replayed whole it would overflow every follow-up, so the replay cuts it instead.
    The pictures and clips its results showed the model go to the blob store, which the wire
    names by digest, so the next turn shows them again; only on the `exact` (local) route, the one
    that replays them: a prose replay's media is neither kept nor named."""
    if agent != "jerv":
        return None
    wire = acc.wire(turn_input)
    if wire is None:
        return None
    if not exact:
        wire.pop("images", None)
        wire.pop("videos", None)
    near_full = (
        context_used is not None
        and context_window is not None
        and context_used >= context_window - FULL_HEADROOM_TOKENS
    )
    if stop_reason == "context_overflow" or near_full:
        wire["full"] = True
    if len(json.dumps(wire)) > MAX_WIRE_CHARS:
        return None
    for data in acc.tool_media_blobs().values() if exact else ():
        try:
            await blobs.put(data)
        except Exception:  # noqa: BLE001 - the replay shows a result whose media is gone without it
            log.warning("agent.tool_media_unstored", exc_info=True)
    return wire
