"""Telling the open Home network screens that the watch moved (docs/plans/LAN_DEVICES_PLAN.md
L5).

The owner, 2026-12-29: "instead of doing fast polling every two seconds … do this via push, at
least for the pushing out to the UI aspect". Each applied change (from the 30 s round, the
fast lane or a sighting) and each change of the watch's own status is published here, and
`GET /api/lan-devices/events` streams it to every screen that is open. An event says only
which device moved and which way; the screen re-reads the list for the rest, so an event
dropped or coalesced costs nothing but a re-read.

In process: the api runs one process, and the watch runs in it. Each subscriber has a small
queue, and one that falls that far behind (a phone on a dying link) is dropped rather than
held: its stream ends, and the screen reconnects and re-reads. At most MAX_SUBSCRIBERS
streams are open at once (a screen per open tab or phone, and the owner has a few): past
that a new one is a 429, so a client that reopens in a loop can't hold a queue apiece.
"""

from __future__ import annotations

import asyncio
from typing import Any

# A screen re-reads on each event, so a handful queued is already more than it needs.
QUEUE_MAX = 16
MAX_SUBSCRIBERS = 16


class LanEvents:
    def __init__(self, maxsize: int = QUEUE_MAX, cap: int = MAX_SUBSCRIBERS) -> None:
        self._subscribers: set[asyncio.Queue[dict[str, Any] | None]] = set()
        self._maxsize = maxsize
        self._cap = cap
        self._state: str | None = None

    @property
    def listening(self) -> int:
        return len(self._subscribers)

    @property
    def full(self) -> bool:
        return len(self._subscribers) >= self._cap

    def subscribe(self) -> asyncio.Queue[dict[str, Any] | None] | None:
        """A queue of this stream's events, or None when MAX_SUBSCRIBERS are open already."""
        if self.full:
            return None
        q: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue(maxsize=self._maxsize)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[dict[str, Any] | None]) -> None:
        self._subscribers.discard(q)

    def publish(self, event: dict[str, Any]) -> None:
        for q in list(self._subscribers):
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                # Too slow to keep up: emptied, told to end (None), and let go.
                self._subscribers.discard(q)
                while not q.empty():
                    q.get_nowait()
                q.put_nowait(None)

    def change(self, device_id: str, transition: str) -> None:
        self.publish({"type": "change", "device_id": device_id, "transition": transition})

    def status(self, state: str) -> None:
        """The watch's status, published only when it differs from the last one: every round
        reports, and a screen has nothing to re-read for "ok" after "ok"."""
        if state == self._state:
            return
        self._state = state
        self.publish({"type": "status", "state": state})
