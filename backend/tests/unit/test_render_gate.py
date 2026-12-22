"""The render gate: one holder, direct hand-over, warm-weights first within a bound."""

from __future__ import annotations

import asyncio
import contextvars

import pytest

from jbrain.image_gen.render_gate import GateBusyError, RenderGate


class _Warm:
    def __init__(self) -> None:
        self.key: str | None = None

    def __call__(self) -> str | None:
        return self.key


async def _queue(gate: RenderGate, *keys: str) -> list[asyncio.Task[None]]:
    tasks = []
    for key in keys:
        tasks.append(asyncio.create_task(gate.acquire(key, label=key)))
        await asyncio.sleep(0)
    return tasks


async def _order(gate: RenderGate, tasks: list[asyncio.Task[None]], keys: list[str]) -> list[str]:
    """Release in turn, recording which waiter each hand-over reached."""
    order = []
    pending = dict(zip(tasks, keys, strict=True))
    while pending:
        gate.release()
        for _ in range(3):
            await asyncio.sleep(0)
        done = [t for t in pending if t.done()]
        assert len(done) == 1
        order.append(pending.pop(done[0]))
    return order


async def test_a_free_gate_is_taken_at_once_and_a_held_one_reads_busy() -> None:
    gate = RenderGate()
    assert not gate.busy()
    await gate.acquire("a", label="klein")
    assert gate.locked() and gate.busy() and gate.holder() == "klein"
    with pytest.raises(GateBusyError):
        await gate.acquire("b", wait_s=0)
    gate.release()
    assert not gate.locked() and gate.holder() == ""


async def test_without_a_warm_model_waiters_go_in_order() -> None:
    gate = RenderGate()
    await gate.acquire("x")
    tasks = await _queue(gate, "a", "b", "a")
    assert await _order(gate, tasks, ["a1", "b", "a2"]) == ["a1", "b", "a2"]
    gate.release()


async def test_a_waiter_for_the_warm_weights_goes_ahead_of_one_that_would_swap_them() -> None:
    warm = _Warm()
    gate = RenderGate(warm)
    await gate.acquire("song")
    tasks = await _queue(gate, "picture", "song")
    warm.key = "song"
    assert await _order(gate, tasks, ["picture", "song2"]) == ["song2", "picture"]
    gate.release()


async def test_a_passed_over_waiter_is_passed_at_most_max_passes_times() -> None:
    warm = _Warm()
    warm.key = "song"
    gate = RenderGate(warm, max_passes=2)
    await gate.acquire("song")
    tasks = await _queue(gate, "picture", "song", "song", "song")
    order = await _order(gate, tasks, ["picture", "s1", "s2", "s3"])
    assert order == ["s1", "s2", "picture", "s3"]
    gate.release()


async def test_a_holder_with_no_key_is_never_preferred() -> None:
    warm = _Warm()
    warm.key = "song"
    gate = RenderGate(warm)
    await gate.acquire("song")
    first = asyncio.create_task(gate.acquire(None))
    await asyncio.sleep(0)
    second = asyncio.create_task(gate.acquire("picture"))
    await asyncio.sleep(0)
    assert await _order(gate, [first, second], ["free", "picture"]) == ["free", "picture"]
    gate.release()


async def test_a_bounded_wait_that_runs_out_leaves_the_line() -> None:
    gate = RenderGate()
    await gate.acquire("a")
    with pytest.raises(GateBusyError):
        await gate.acquire("b", wait_s=0.01)
    assert gate.waiting() == 0
    gate.release()
    assert not gate.locked()


async def test_a_bounded_wait_granted_in_time_holds_the_gate() -> None:
    gate = RenderGate()
    await gate.acquire("a")
    waiter = asyncio.create_task(gate.acquire("b", label="b", wait_s=5))
    await asyncio.sleep(0)
    gate.release()
    await waiter
    assert gate.holder() == "b"
    gate.release()


async def test_a_cancelled_waiter_leaves_the_line_and_tells_the_rest() -> None:
    gate = RenderGate()
    await gate.acquire("a", label="song")
    told: list[tuple[int, str]] = []
    first = asyncio.create_task(gate.acquire("b"))
    await asyncio.sleep(0)
    second = asyncio.create_task(gate.acquire("c", on_queue=lambda n, h: told.append((n, h))))
    await asyncio.sleep(0)
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    assert told == [(2, "song"), (1, "song")]
    gate.release()
    await second
    assert gate.locked()
    gate.release()
    assert not gate.busy()


async def test_a_waiter_cancelled_as_it_is_granted_hands_the_gate_on() -> None:
    gate = RenderGate()
    await gate.acquire("a")
    first = asyncio.create_task(gate.acquire("b"))
    await asyncio.sleep(0)
    second = asyncio.create_task(gate.acquire("c", label="c"))
    await asyncio.sleep(0)
    gate.release()
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    await second
    assert gate.holder() == "c"
    gate.release()
    assert not gate.busy()


async def test_waiters_are_told_their_place_and_the_new_holder_on_each_hand_over() -> None:
    gate = RenderGate()
    await gate.acquire("a", label="ACE-Step 1.5")
    told: list[tuple[int, str]] = []
    first = asyncio.create_task(gate.acquire("b", label="FLUX.2 klein 4B"))
    await asyncio.sleep(0)
    second = asyncio.create_task(gate.acquire("c", on_queue=lambda n, h: told.append((n, h))))
    await asyncio.sleep(0)
    gate.release()
    await first
    assert told == [(2, "ACE-Step 1.5"), (1, "FLUX.2 klein 4B")]
    gate.release()
    await second
    gate.release()


async def test_a_listener_that_raises_does_not_break_the_gate() -> None:
    gate = RenderGate()
    await gate.acquire("a")

    def boom(_n: int, _h: str) -> None:
        raise RuntimeError

    waiter = asyncio.create_task(gate.acquire("b", on_queue=boom))
    await asyncio.sleep(0)
    gate.release()
    await waiter
    gate.release()


async def test_hold_releases_on_the_way_out_and_release_of_a_free_gate_raises() -> None:
    gate = RenderGate()
    async with gate.hold("a"):
        assert gate.locked()
    assert not gate.locked()
    with pytest.raises(RuntimeError):
        gate.release()


async def test_a_waiter_whose_place_did_not_change_is_not_told_again() -> None:
    gate = RenderGate()
    await gate.acquire("a", label="song")
    told: list[tuple[int, str]] = []
    first = asyncio.create_task(gate.acquire("b", on_queue=lambda n, h: told.append((n, h))))
    await asyncio.sleep(0)
    behind = asyncio.create_task(gate.acquire("c"))
    await asyncio.sleep(0)
    behind.cancel()
    with pytest.raises(asyncio.CancelledError):
        await behind
    assert told == [(1, "song")]
    gate.release()
    await first
    gate.release()


async def test_a_waiter_cancelled_before_the_release_runs_is_skipped() -> None:
    gate = RenderGate()
    await gate.acquire("a")
    gone = asyncio.create_task(gate.acquire("b"))
    await asyncio.sleep(0)
    nxt = asyncio.create_task(gate.acquire("c", label="c"))
    await asyncio.sleep(0)
    gone.cancel()
    gate.release()
    with pytest.raises(asyncio.CancelledError):
        await gone
    await nxt
    assert gate.holder() == "c"
    gate.release()
    assert not gate.busy()


async def test_a_free_is_never_passed_by_a_render_for_the_warm_weights() -> None:
    warm = _Warm()
    warm.key = "song"
    gate = RenderGate(warm)
    await gate.acquire("song")
    tasks = await _queue(gate, "picture")
    tasks.append(asyncio.create_task(gate.acquire(None)))
    await asyncio.sleep(0)
    tasks += await _queue(gate, "song")
    order = await _order(gate, tasks, ["picture", "free", "song2"])
    assert order == ["picture", "free", "song2"]
    gate.release()


async def test_a_waiter_is_told_in_its_own_context_whoever_moves_the_line() -> None:
    whose: contextvars.ContextVar[str] = contextvars.ContextVar("whose", default="holder")
    seen: list[str] = []
    gate = RenderGate()
    await gate.acquire("a")

    async def wait_as(name: str) -> None:
        whose.set(name)
        await gate.acquire(name, on_queue=lambda _n, _h: seen.append(whose.get()))

    first = asyncio.create_task(wait_as("first"))
    await asyncio.sleep(0)
    second = asyncio.create_task(wait_as("second"))
    await asyncio.sleep(0)
    gate.release()
    await first
    assert seen == ["first", "second", "second"]
    gate.release()
    await second
    gate.release()
