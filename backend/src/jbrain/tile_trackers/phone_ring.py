"""The box's half of a ring from the phone (TILE_TRACKERS_PLAN.md T4).

The channel key is HMAC(auth_key, randA ‖ channel data ‖ prefix ‖ token), and the same key
derives the Tile's tracking seed (`ids.py`). Were the phone to choose randA and the token, one
request spelling the seed's input would hand back the seed, and with it every ID the Tile will
ever broadcast. So the box picks both: random, for one device and one Tile, used once and only
for a short while. A message led by 14 random bytes of the box's can't be steered to any other
input.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from dataclasses import dataclass

# The phone finds the Tile (up to 15 s), waits for a link (up to 35 s), then lists its
# services and reads its info before it opens the channel.
CHALLENGE_TTL_S = 120.0
RAND_A_BYTES = 14
TOKEN_BYTES = 4
# One phone rings a few Tiles at most; this bounds what a misbehaving one can pile up.
MAX_OPEN = 32


@dataclass(frozen=True)
class Challenge:
    rand_a: bytes
    token: bytes
    expires: float


class RingChallenges:
    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        rand: Callable[[int], bytes] = os.urandom,
    ) -> None:
        self._clock = clock
        self._rand = rand
        self._open: dict[tuple[str, str], Challenge] = {}

    def issue(self, device_id: str, tile_id: str) -> Challenge:
        now = self._clock()
        self._open = {k: c for k, c in self._open.items() if c.expires > now}
        if len(self._open) >= MAX_OPEN:
            self._open.pop(min(self._open, key=lambda k: self._open[k].expires))
        c = Challenge(self._rand(RAND_A_BYTES), self._rand(TOKEN_BYTES), now + CHALLENGE_TTL_S)
        # A new find replaces the last one for this Tile: only the latest link is being rung.
        self._open[(device_id, tile_id)] = c
        return c

    def take(self, device_id: str, tile_id: str) -> Challenge | None:
        c = self._open.pop((device_id, tile_id), None)
        if c is None or c.expires <= self._clock():
            return None
        return c
