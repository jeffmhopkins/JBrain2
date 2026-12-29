"""The owner's chat turns running right now, for the background work that yields to them.

`model_calls` holds only open model calls, so between two rounds of an owner turn (while a
tool runs) it reads as idle. The Minecraft bot (docs/plans/MINECRAFT_BOT_PLAN.md §B2) must
wait out the whole turn, tools included, so `/chat` opens a turn here when it starts one and
closes it when the turn settles, and the bot asks before each of its model calls.

In-process: the chat and the bot's goals both run in the api.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable

_running: set[str] = set()
# How often a waiter looks again: an owner turn lasts seconds to minutes, and the bot's
# next step can start a second late.
POLL_S = 1.0


def opened(run_id: str) -> None:
    _running.add(run_id)


def closed(run_id: str) -> None:
    _running.discard(run_id)


def running() -> bool:
    return bool(_running)


async def wait_idle(
    deadline: float,
    *,
    clock: Callable[[], float] = time.monotonic,
    poll_s: float = POLL_S,
) -> bool:
    """Wait while an owner turn runs. True once none does, False if `deadline` (on
    `clock`) passes first."""
    while _running:
        if clock() >= deadline:
            return False
        await asyncio.sleep(poll_s)
    return True


def reset() -> None:
    """Forget every turn (tests)."""
    _running.clear()
