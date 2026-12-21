"""The turn's one render queue and the crew's render caps (jbrain.agent.renderqueue, B4a)."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any, cast

import pytest

from jbrain.agent.loop import ToolContext
from jbrain.agent.renderqueue import (
    BUILDER_RENDERS,
    CREW_RENDERS,
    VIDEO_COST,
    admit_render,
    render_turn,
)
from jbrain.agent.tree import TreeState


@dataclass
class _Ctx:
    tree: TreeState | None = None
    depth: int = 1
    agent_session_id: str | None = "child-a"
    emit_progress: Any = None
    said: list[str] = field(default_factory=list)


def _ctx(**kw: Any) -> ToolContext:
    ctx = _Ctx(**kw)
    if ctx.emit_progress is None:
        ctx.emit_progress = lambda _done, _total, _preview, text: ctx.said.append(text)
    return cast(ToolContext, ctx)


def test_without_a_tree_nothing_is_capped() -> None:
    ctx = _ctx(tree=None)
    assert all(admit_render(ctx, "generate_image") is None for _ in range(50))


def test_jervs_own_renders_are_never_capped() -> None:
    tree = TreeState()
    ctx = _ctx(tree=tree, depth=0, agent_session_id="jerv")
    assert all(admit_render(ctx, "generate_image") is None for _ in range(50))
    assert tree.crew_renders == 0


def test_a_builder_stops_at_its_cap_and_a_refusal_costs_nothing() -> None:
    tree = TreeState()
    ctx = _ctx(tree=tree)
    for _ in range(BUILDER_RENDERS):
        assert admit_render(ctx, "generate_image") is None
    refused = admit_render(ctx, "generate_music")
    assert refused is not None and f"at most {BUILDER_RENDERS} renders" in refused
    assert refused.startswith("Nothing was rendered")
    assert tree.renders_by["child-a"] == BUILDER_RENDERS
    assert tree.crew_renders == BUILDER_RENDERS


def test_the_crew_cap_holds_across_builders() -> None:
    tree = TreeState()
    a, b = _ctx(tree=tree, agent_session_id="a"), _ctx(tree=tree, agent_session_id="b")
    for _ in range(BUILDER_RENDERS):
        assert admit_render(a, "edit_image") is None
    for _ in range(CREW_RENDERS - BUILDER_RENDERS):
        assert admit_render(b, "generate_image") is None
    refused = admit_render(b, "generate_image")
    assert refused is not None and f"crew makes at most {CREW_RENDERS}" in refused
    assert tree.renders_by["b"] == CREW_RENDERS - BUILDER_RENDERS


def test_a_video_counts_as_three() -> None:
    tree = TreeState()
    ctx = _ctx(tree=tree)
    for _ in range(BUILDER_RENDERS // VIDEO_COST):
        assert admit_render(ctx, "make_video") is None
    left = BUILDER_RENDERS - (BUILDER_RENDERS // VIDEO_COST) * VIDEO_COST
    assert left < VIDEO_COST
    assert admit_render(ctx, "make_video") is not None
    # What is left still fits a picture.
    assert all(admit_render(ctx, "generate_image") is None for _ in range(left))


@pytest.mark.asyncio
async def test_renders_run_one_at_a_time_in_order_and_a_waiter_says_its_place() -> None:
    tree = TreeState()
    ran: list[str] = []
    gate = asyncio.Event()
    ctxs = [_ctx(tree=tree, agent_session_id=n) for n in ("first", "second", "third")]

    async def _render(ctx: ToolContext, name: str) -> None:
        async with render_turn(ctx, "generate_image"):
            ran.append(f"{name}+")
            if name == "first":
                await gate.wait()
            ran.append(f"{name}-")

    tasks = []
    for ctx, name in zip(ctxs, ("first", "second", "third"), strict=True):
        tasks.append(asyncio.create_task(_render(ctx, name)))
        await asyncio.sleep(0)
    assert ran == ["first+"] and tree.render_waiting == 2
    assert cast(_Ctx, ctxs[0]).said == []
    assert cast(_Ctx, ctxs[1]).said == ["Queued 1st for a render"]
    assert cast(_Ctx, ctxs[2]).said == ["Queued 2nd for a render"]
    gate.set()
    await asyncio.gather(*tasks)
    assert ran == ["first+", "first-", "second+", "second-", "third+", "third-"]
    assert tree.render_waiting == 0 and not tree.render_lock.locked()


@pytest.mark.asyncio
async def test_a_cancelled_waiter_leaves_the_line() -> None:
    tree = TreeState()
    gate = asyncio.Event()

    async def _hold() -> None:
        async with render_turn(_ctx(tree=tree), "generate_image"):
            await gate.wait()

    holder = asyncio.create_task(_hold())
    await asyncio.sleep(0)

    async def _wait() -> None:
        async with render_turn(_ctx(tree=tree), "generate_image"):
            raise AssertionError("a cancelled waiter never renders")

    waiter = asyncio.create_task(_wait())
    await asyncio.sleep(0)
    assert tree.render_waiting == 1
    waiter.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiter
    assert tree.render_waiting == 0
    gate.set()
    await holder
    assert not tree.render_lock.locked()
    async with render_turn(_ctx(tree=tree), "generate_image"):
        assert tree.render_lock.locked()


@pytest.mark.asyncio
async def test_a_failed_render_frees_the_slot() -> None:
    tree = TreeState()
    with pytest.raises(RuntimeError):
        async with render_turn(_ctx(tree=tree), "generate_image"):
            raise RuntimeError("boom")
    assert not tree.render_lock.locked()


@pytest.mark.parametrize(
    ("n", "word"),
    [
        (1, "1st"),
        (2, "2nd"),
        (3, "3rd"),
        (4, "4th"),
        (11, "11th"),
        (12, "12th"),
        (13, "13th"),
        (21, "21st"),
    ],
)
def test_places_read_as_ordinals(n: int, word: str) -> None:
    from jbrain.agent.renderqueue import _ordinal

    assert _ordinal(n) == word
