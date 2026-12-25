"""Owner-notification fan-out for the self-hosted push feed.

The native owner app holds one SSE connection per device to the notifications stream and
posts a local Android notification per event; server-side subsystems publish here (the
`notify_owner` helper). It is the OWNER's own device talking to the OWNER's own server,
so events carry their title/body directly with no fetch round-trip.

Each subscriber gets a bounded queue, and on overflow the oldest event is dropped, so one
slow or stuck connection can neither stall the others nor grow memory without bound.

With a store (`notify.outbox`), a published event is written first and fanned out with the
sequence number it was stored under, so a phone that was offline catches up from the outbox
on reconnect instead of losing it (docs/archive/OWNER_NOTIFICATIONS_PLAN.md N1). The write
happens on the bus's own task: `publish` stays synchronous and never waits on the database,
because a reminder's ping must not be late behind a slow commit.
"""

import asyncio
import contextlib
from dataclasses import dataclass, replace
from typing import Protocol

import structlog

log = structlog.get_logger()

# Past this many events waiting for the store, new ones skip it and fan out live only: a
# database outage must not grow memory without bound.
_PENDING_MAX = 1000
# A write that takes longer than this is given up on and the event goes out unstored: a hung
# connection must not hold back a reminder.
_STORE_TIMEOUT_S = 5.0


@dataclass(frozen=True)
class Notification:
    """One owner notification. `kind` routes the app's handling (and the tap target);
    `ref` is an opaque id the app deep-links to (e.g. a session id); `title`/`body` are
    shown as-is on the device."""

    kind: str
    title: str
    body: str
    ref: str = ""
    # The phone's channel (`notify.channels.CHANNELS`); "" = the kind's default.
    channel: str = ""
    # What a tap opens, `<screen>[:<id>]` (e.g. `chat:<session id>`); "" = from `ref`.
    open: str = ""
    # A newer event with the same key replaces the older one on the phone.
    collapse: str = ""
    # Hide the body on the lock screen (a chat that reads a firewalled domain).
    private: bool = False
    # A hint to the phone's app, not a note for the owner. Never stored or shown: a phone that
    # missed it catches up on reconnect.
    signal: bool = False
    # Shown on the phone only, never bridged to a watch: a watch talk's reply would ping the watch
    # the owner just heard it on (owner, 2026-12-25). Not stored: a replayed note is bridged.
    local: bool = False
    # Set by the store: the outbox sequence number (0 = never stored) and the row's id.
    seq: int = 0
    id: str = ""


class OutboxStore(Protocol):
    async def append(self, note: Notification) -> Notification:
        """Store `note` and return it with its `seq` and `id` filled."""
        ...


class NotifyBus:
    def __init__(self, maxsize: int = 128, store: OutboxStore | None = None):
        self._subscribers: set[asyncio.Queue[Notification]] = set()
        self._maxsize = maxsize
        self._store = store
        self._pending: asyncio.Queue[Notification] = asyncio.Queue(maxsize=_PENDING_MAX)
        self._running = False
        self._current: Notification | None = None

    def subscribe(self) -> "asyncio.Queue[Notification]":
        q: asyncio.Queue[Notification] = asyncio.Queue(maxsize=self._maxsize)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: "asyncio.Queue[Notification]") -> None:
        self._subscribers.discard(q)

    def publish_live(self, note: Notification) -> None:
        """Out to the streams open now and never stored: a test, which a phone that connects
        later has no use for, and which must not crowd real ones out of the outbox."""
        self._fan_out(_unstored(note))

    def publish(self, note: Notification) -> None:
        if self._store is None or note.signal:
            self._fan_out(note)
            return
        # No writer running (before start-up finishes, or after shutdown stopped it): straight
        # out, unstored, rather than into a queue nobody drains.
        if not self._running:
            self._fan_out(_unstored(note))
            return
        try:
            self._pending.put_nowait(note)
        except asyncio.QueueFull:
            self._fan_out(_unstored(note))

    async def run(self) -> None:
        """Store then fan out each published event, for the app's lifetime. A failed or slow
        write still fans out (unstored, `seq` 0), so a live phone hears it either way."""
        self._running = True
        try:
            while True:
                note = await self._pending.get()
                self._current = note
                stored = _unstored(note)
                if self._store is not None:
                    try:
                        stored = await asyncio.wait_for(
                            self._store.append(note), timeout=_STORE_TIMEOUT_S
                        )
                    except Exception:
                        log.warning("notify.store_failed", kind=note.kind, exc_info=True)
                self._current = None
                self._fan_out(stored)
        finally:
            self._running = False
            if self._current is not None:
                self._fan_out(_unstored(self._current))
                self._current = None
            while not self._pending.empty():
                self._fan_out(_unstored(self._pending.get_nowait()))

    def _fan_out(self, note: Notification) -> None:
        for q in self._subscribers:
            if q.full():
                with contextlib.suppress(asyncio.QueueEmpty):
                    q.get_nowait()  # drop the oldest to make room
            with contextlib.suppress(asyncio.QueueFull):
                q.put_nowait(note)

    @property
    def subscriber_count(self) -> int:
        return len(self._subscribers)


def _unstored(note: Notification) -> Notification:
    """What goes out when the store didn't take an event: routed like a stored one, and kept
    off the lock screen when it opens a chat, since nothing checked that chat's firewall."""
    from jbrain.notify.channels import routed  # channels imports this module

    note = routed(note)
    if note.open.startswith("chat:"):
        return replace(note, private=True)
    return note


def notify_owner(bus: NotifyBus | None, note: Notification) -> None:
    """Publish `note` to the owner's connected devices — the reusable entry point any
    subsystem calls to raise a notification. A None bus (unconfigured) is a no-op, and a
    publish never raises, so a notification can never break the flow that raised it."""
    if bus is None:
        return
    with contextlib.suppress(Exception):
        bus.publish(note)
