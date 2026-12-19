"""A jerv chat's replayed history and a turn's replay record, built from stored rows alone.

/chat and a plan step that runs inside its chat (`agent/continuation.py`, on an engine whose
cache follows content rather than slots) must send the same prompt for the same history, or the
second diverges from the first and the engine re-reads from there. Both build it here.
"""

import base64
import json
from typing import Any

import structlog

from jbrain.agent import history_replay
from jbrain.agent.compact_override import CompactOverride
from jbrain.agent.session import AgentSessionRepo
from jbrain.agent.transcript_accumulator import TranscriptAccumulator
from jbrain.agent.transcript_store import AgentTranscript
from jbrain.db.session import SessionContext
from jbrain.llm import LlmMessage
from jbrain.storage import BlobStore

log = structlog.get_logger()

# A turn whose last prompt came within this of the window replays cut, not whole (`wire_record`):
# the follow-up's own messages and the answer must still fit.
FULL_HEADROOM_TOKENS = 32_768
# The per-turn replay record's ceiling. It holds thinking, arguments and the turn's own blocks (the
# results stay in `tools`); a turn past this replays from its prose.
MAX_WIRE_CHARS = 2_000_000


async def tool_images(
    blobs: BlobStore, digests: set[str], *, can_see_images: bool
) -> dict[str, str]:
    """The stored tool pictures an exact replay shows again, base64 by digest. None for a route that
    cannot see: it was never shown them. One that cannot be read is left out, and its result
    replays without its pictures."""
    if not can_see_images or not digests:
        return {}
    out: dict[str, str] = {}
    for sha in sorted(digests):
        try:
            data = await blobs.get(sha)
        except Exception:  # noqa: BLE001 - a missing picture costs one re-read, not the turn
            log.warning("agent.tool_image_unread", sha=sha, exc_info=True)
            continue
        out[sha] = base64.b64encode(data).decode()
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
) -> tuple[list[history_replay.Entry], bool] | None:
    """The transcript-built history, with the replay boundary moved (and stored) first so
    every render after this one agrees on it, and whether this render moved it. None when
    anything can't be read: the caller then runs without it rather than failing. `exact` (a
    local route) replays each recorded turn exactly as it was sent (`history_replay.build`) and
    compacts against `context_window`, the turn's slot cap; `pending_chars` is the turn's own new
    text, which the stored rows do not hold yet; `compact_now` is the owner's Compact now;
    `override` the owner's own levels; `can_see_images` whether the turn model is shown the
    pictures earlier results returned."""
    try:
        turns = await transcript.load(ctx, session_id, with_wire=True)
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
        if moved != floor:
            await sessions.advance_replay_floor(ctx, session_id, moved)
            log.info("agent.replay_floor_advanced", session=session_id, floor=moved)
        images = (
            await tool_images(
                blobs,
                history_replay.image_digests(turns, moved),
                can_see_images=can_see_images,
            )
            if exact
            else {}
        )
        return history_replay.build(turns, moved, exact=exact, images=images), moved != floor
    except Exception:  # noqa: BLE001 - a turn must never fail on its history
        log.warning("agent.history_replay_unread", session=session_id, exc_info=True)
        return None


def history_messages(entries: list[history_replay.Entry]) -> list[LlmMessage]:
    """The replayed history as the conversation /chat sends for a chat that carries no image
    or clip of the owner's (those are anchored between a turn's messages and its tail)."""
    out: list[LlmMessage] = []
    for entry in entries:
        out.extend(entry.messages)
        out.extend(entry.tail)
    return out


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
    The pictures its results showed the model go to the blob store, which the wire names by
    digest, so the next turn shows them again; only on the `exact` (local) route, the one
    that replays them: a prose replay's pictures are neither kept nor named."""
    if agent != "jerv":
        return None
    wire = acc.wire(turn_input)
    if wire is None:
        return None
    if not exact:
        wire.pop("images", None)
    near_full = (
        context_used is not None
        and context_window is not None
        and context_used >= context_window - FULL_HEADROOM_TOKENS
    )
    if stop_reason == "context_overflow" or near_full:
        wire["full"] = True
    if len(json.dumps(wire)) > MAX_WIRE_CHARS:
        return None
    for data in acc.tool_image_blobs().values() if "images" in wire else ():
        try:
            await blobs.put(data)
        except Exception:  # noqa: BLE001 - the replay shows a result whose picture is gone without it
            log.warning("agent.tool_image_unstored", exc_info=True)
    return wire
