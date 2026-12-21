"""One render at a time per turn, jerv's and its builders' alike (BUILDER_AGENTS_PLAN.md B4).

The shared render core already refuses a render that will not fit beside the language model;
what it cannot do is keep two of a turn's renders from racing each other to that check, or a
crew of builders from spending the turn's GPU time on drafts. So every render tool takes the
turn's queue first: one render at a time in order of asking, a call that waits saying where it
stands, and a cap on what the crew renders (`BUILDER_RENDERS` a builder, `CREW_RENDERS` all
of them, a video counted as `VIDEO_COST`). jerv's own renders queue but are never capped: the
owner asked for them. A turn with no tree (a call made outside a chat turn) has no queue.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from jbrain.agent.loop import ToolContext

BUILDER_RENDERS = 8
CREW_RENDERS = 12
VIDEO_COST = 3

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
    a refusal costs nothing and a render that fails later still spent its turn."""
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
            f"Nothing was rendered: the crew makes at most {CREW_RENDERS} renders a turn and has"
            " made them. Hand back what you have and say what is left to render."
        )
    tree.renders_by[who] = mine + cost
    tree.crew_renders += cost
    return None


@asynccontextmanager
async def render_turn(ctx: ToolContext) -> AsyncIterator[None]:
    """Hold the turn's one render slot for the body, saying where a waiting call stands. A
    cancel (its child stopped, or Stop) leaves the line without holding anyone up."""
    tree = ctx.tree
    if tree is None:
        yield
        return
    if tree.render_lock.locked() and ctx.emit_progress is not None:
        ctx.emit_progress(0, 0, None, f"Queued {_ordinal(tree.render_waiting + 1)} for a render")
    tree.render_waiting += 1
    try:
        await tree.render_lock.acquire()
    finally:
        tree.render_waiting -= 1
    try:
        yield
    finally:
        tree.render_lock.release()
