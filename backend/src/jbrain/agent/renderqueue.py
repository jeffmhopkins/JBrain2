"""One render at a time per turn, jerv's and its builders' alike (BUILDER_AGENTS_PLAN.md B4).

The shared render core already refuses a render that will not fit beside the language model;
what it cannot do is keep two of a turn's renders from racing each other to that check, or a
crew of builders from spending the turn's GPU time on drafts. So every render tool takes the
turn's queue first: one render at a time in order of asking, a call that waits saying where it
stands, and a cap on what the crew renders (`BUILDER_RENDERS` a builder, `CREW_RENDERS` all
of them, a video counted as `VIDEO_COST`). jerv's own renders queue but are never capped: the
owner asked for them. A turn with no tree (a call made outside a chat turn) has no queue. A
stem split (`edit_music`'s remix) runs on its own sidecar, not the render core, but on the
same GPU, so it queues and counts too. A video (`make_video`) renders on the video sidecar's
own queue and returns as it starts, so it counts against the caps but takes no slot.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

from jbrain import model_calls
from jbrain.image_gen.render import (
    ModelNotInstalledError,
    NoRoomError,
    RenderValidationError,
)

if TYPE_CHECKING:
    from jbrain.agent.loop import ToolContext

BUILDER_RENDERS = 8
CREW_RENDERS = 12
VIDEO_COST = 3

# The render core's refusals before any GPU work: a render refused there never ran, so it
# hands its place in the caps back.
_NOT_RENDERED = (NoRoomError, ModelNotInstalledError, RenderValidationError)

# What each render tool costs against the crew's caps.
RENDER_COST = {
    "generate_image": 1,
    "edit_image": 1,
    "generate_music": 1,
    "edit_music": 1,
    "make_loop": 1,
    "make_video": VIDEO_COST,
}


def _ordinal(n: int) -> str:
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def admit_render(ctx: ToolContext, tool: str) -> str | None:
    """Why this render may not run (a crew cap reached), or None. Counts it when admitted, so
    a refusal costs nothing; `render_turn` hands the count back for a render that never ran
    (canceled in line, or refused by the render core before any GPU work), and a render that
    failed on the GPU still spent its place."""
    tree = ctx.tree
    if tree is None or ctx.depth == 0:
        return None
    cost = RENDER_COST.get(tool, 1)
    who = ctx.agent_session_id or ""
    mine = tree.renders_by.get(who, 0)
    if mine + cost > BUILDER_RENDERS:
        return (
            f"Nothing was rendered: a builder makes at most {BUILDER_RENDERS} renders a turn"
            f" ({mine} so far, a video counting {VIDEO_COST}). Hand back what you have and say"
            " what is left to render."
        )
    if tree.crew_renders + cost > CREW_RENDERS:
        return (
            f"Nothing was rendered: the crew makes at most {CREW_RENDERS} renders a turn"
            f" ({tree.crew_renders} so far, a video counting {VIDEO_COST}). Hand back what you"
            " have and say what is left to render."
        )
    tree.renders_by[who] = mine + cost
    tree.crew_renders += cost
    return None


def refund_render(ctx: ToolContext, tool: str) -> None:
    """Hand back the cap place of an admitted render that never started."""
    tree = ctx.tree
    if tree is None or ctx.depth == 0:
        return
    cost = RENDER_COST.get(tool, 1)
    who = ctx.agent_session_id or ""
    tree.renders_by[who] = max(0, tree.renders_by.get(who, 0) - cost)
    tree.crew_renders = max(0, tree.crew_renders - cost)


@asynccontextmanager
async def render_turn(ctx: ToolContext, tool: str) -> AsyncIterator[None]:
    """Hold the turn's one render slot for the body (a render `tool` already admitted),
    saying where a waiting call stands. A cancel (its child stopped, or Stop) leaves the line
    without holding anyone up. The render is named on Box vitals as the tool's."""
    with model_calls.about(purpose=render_purpose(tool)):
        async with _held(ctx, tool):
            yield


# What a chat's render is for, as Box vitals says it under the chat's name.
_RENDER_PURPOSE = {
    "generate_image": "jerv painting a picture",
    "edit_image": "jerv editing a picture",
    "generate_music": "jerv writing a song",
    "edit_music": "jerv editing a song",
    "make_loop": "jerv making a loop",
}


def render_purpose(tool: str) -> str:
    """What a chat's render by `tool` is for, in the owner's words."""
    return _RENDER_PURPOSE.get(tool, f"jerv's {tool} tool")


@asynccontextmanager
async def _held(ctx: ToolContext, tool: str) -> AsyncIterator[None]:
    tree = ctx.tree
    if tree is None:
        yield
        return
    if tree.render_lock.locked() and ctx.emit_progress is not None:
        ctx.emit_progress(0, 0, None, f"Queued {_ordinal(tree.render_waiting + 1)} for a render")
    tree.render_waiting += 1
    try:
        await tree.render_lock.acquire()
    except BaseException:
        refund_render(ctx, tool)
        raise
    finally:
        tree.render_waiting -= 1
    try:
        yield
    except _NOT_RENDERED:
        refund_render(ctx, tool)
        raise
    finally:
        tree.render_lock.release()
