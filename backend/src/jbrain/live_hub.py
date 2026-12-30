"""Model text crossing from the process that writes it to the api's open streams (DEVELOPMENT.md
rule 4, REAL_STREAMING_PLAN.md).

Chat streams because its turn runs in the api process and writes straight into the open SSE
(`agent/live_turn.py`). Work that runs anywhere else (the meal estimate and a card scan in the
worker, a note's pass, a task, a helper, and every model call the router narrates) reached its
screen only through the database, written every second or two and polled, so it landed in
lumps (owner, 2026-12-29: "very slow and stuttered").

The boundary is crossed with Postgres NOTIFY, the one channel every process and the api already
share. A writer publishes each slice of its text under a key, on an RLS-scoped session, about
twenty times a second; the api holds one LISTEN connection and fans the slices out to the
streams that subscribed, each of which reads its row under the caller's own scope before it
subscribes, because NOTIFY sits beneath RLS. Nothing here is a source of truth: the stored row
is still written as before, and is the record a screen reads when it opens and when the work
ends. A screen that loses the stream reconnects rather than falling back to polling.

The keys: `<meal id>` for an estimate (`food/estimate.py`), `cards:<stack>:<scan>:<step>`
(`cards/live.py`), `turn:<run>` for a turn with no live handle in the api (`agent/turn_feed.py`)
and `call:<turn>:<id>` for a model call's text (`model_calls.py`). The channel keeps the name it
had when the meal sheet was its only reader.

A slice carries its offset into the key's text, in UTF-16 units as the screen's JavaScript
counts them, so a subscriber can tell a repeat from a gap. The stored text trails the live one,
so a screen that opens midway is sent the stored snapshot and then the hub's recent slices of
that run, which carry it from wherever the snapshot stops.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from jbrain.db.session import SessionContext, scoped_session

log = structlog.get_logger()

CHANNEL = "food_estimate_live"
# Chat's deltas arrive as the model writes them; a slice every 50 ms reads the same through
# the shared word fade and costs the box twenty one-row transactions a second.
LIVE_S = 0.05
# NOTIFY refuses a payload of 8000 bytes or more; a slice is split well under it.
MAX_PAYLOAD_BYTES = 7000
# The api retries a lost LISTEN connection after this long; a screen reconnects meanwhile.
RELISTEN_S = 2.0
# How long a new subscriber waits for the LISTEN before it is told to try again later.
READY_S = 5.0
# A quiet LISTEN connection is probed this often, so one the network dropped without a word
# is noticed and reopened rather than trusted.
HEARTBEAT_S = 30.0
# What the hub remembers of each key's current run, so a screen opened (or reconnected)
# midway is replayed what the stored text has not caught up to. A meal's whole account fits
# (`analyze.MAX_TRACE`).
RECENT_CHARS = 48_000
# A model call's line shows its newest few hundred characters (`model_calls._TAIL_MAX`), and a
# turn's mirror (`agent/turn_feed.py`) keeps its own frames, so those keys keep only a tail.
RECENT_CHARS_UNDER = {"call:": 2_000, "turn:": 0}
# Every running call and turn keeps a key, beside the meals and card steps, so the hub
# remembers more keys than the box has calls running at once.
RECENT_KEYS = 256


@dataclass(frozen=True)
class Slice:
    key: str
    run: int
    offset: int
    text: str
    # The key's text is whole: a model call settled (`model_calls.py`). Carries no text.
    end: bool = False

    def payload(self) -> str:
        raw: dict[str, Any] = {"m": self.key, "r": self.run, "o": self.offset, "t": self.text}
        if self.end:
            raw["e"] = 1
        return json.dumps(raw, ensure_ascii=False, separators=(",", ":"))

    def wire(self) -> dict[str, Any]:
        """What a screen is sent: its own key, so no id."""
        return {"type": "delta", "run": self.run, "offset": self.offset, "text": self.text}


def units(text_: str) -> int:
    """`text_`'s length as the screen counts it: JavaScript strings are UTF-16, so an emoji is
    two there and one here, and every offset on the wire is in the screen's units."""
    # surrogatepass: a lone surrogate (a pair cut by a model) counts as the one unit it is in
    # JavaScript, rather than raising here.
    return len(text_.encode("utf-16-le", "surrogatepass")) // 2


def split(piece: Slice) -> list[Slice]:
    """`piece` as slices each small enough for one NOTIFY, in order. Cut between code points,
    so never inside a surrogate pair."""
    if len(piece.payload().encode()) <= MAX_PAYLOAD_BYTES or len(piece.text) <= 1:
        return [piece]
    half = len(piece.text) // 2
    head = Slice(piece.key, piece.run, piece.offset, piece.text[:half])
    tail = Slice(piece.key, piece.run, piece.offset + units(head.text), piece.text[half:])
    return split(head) + split(tail)


def parse(payload: str) -> Slice | None:
    """A slice off the channel, or None for anything malformed: the channel is the database's,
    so what arrives on it is checked rather than trusted."""
    try:
        raw = json.loads(payload)
        run, offset, text_ = raw["r"], raw["o"], raw["t"]
        if not isinstance(run, int) or isinstance(run, bool):
            return None
        if not isinstance(offset, int) or isinstance(offset, bool) or offset < 0:
            return None
        if not isinstance(text_, str):
            return None
        return Slice(str(raw["m"]), run, offset, text_, end=raw.get("e") == 1)
    except (ValueError, KeyError, TypeError, OverflowError):
        return None


def _matches(wanted: str, key: str) -> bool:
    return key == wanted or (wanted.endswith(":") and key.startswith(wanted))


class LivePublisher:
    """The writer's half: buffers a key's new text and publishes it at most every `every`
    seconds (LIVE_S). Best effort throughout: a failed publish is logged once and costs only
    the live view, never the work, which the stored row still carries."""

    def __init__(
        self,
        maker: async_sessionmaker[AsyncSession],
        ctx: SessionContext,
        key: str,
        run: int,
        clock: Callable[[], float] = time.monotonic,
        every: float = LIVE_S,
    ):
        self._maker = maker
        self._every = every
        self._ctx = ctx
        self._key = key
        self._run = run
        self._clock = clock
        self._offset: int | None = None
        self._buf: list[str] = []
        self._last = 0.0
        self._warned = False

    def push(self, offset: int, piece: str) -> None:
        if not piece:
            return
        if self._offset is None:
            self._offset = offset
        self._buf.append(piece)

    async def flush(self, *, force: bool = False) -> None:
        if not self._buf or self._offset is None:
            return
        now = self._clock()
        if not force and now - self._last < self._every:
            return
        self._last = now
        whole = Slice(self._key, self._run, self._offset, "".join(self._buf))
        self._offset += units(whole.text)
        self._buf = []
        await self._publish(split(whole))

    async def end(self) -> None:
        """Publish what is buffered, then the mark that the text is whole. A key that never
        had any text sends no mark."""
        if self._offset is None:
            return
        await self.flush(force=True)
        await self._publish([Slice(self._key, self._run, self._offset, "", end=True)])

    async def _publish(self, pieces: list[Slice]) -> None:
        try:
            # On the work's RLS-scoped session like every other write of the job, though
            # pg_notify reads no table: one path for the worker's database use, not two.
            async with scoped_session(self._maker, self._ctx) as session:
                for piece in pieces:
                    await session.execute(
                        text("SELECT pg_notify(:channel, :payload)"),
                        {"channel": CHANNEL, "payload": piece.payload()},
                    )
        except Exception as exc:  # noqa: BLE001 — the live view is a nicety; the row is the record
            if not self._warned:
                self._warned = True
                log.warning("live.publish_failed", key=self._key, error=repr(exc))


@dataclass
class _Recent:
    run: int
    slices: deque[Slice] = field(default_factory=deque)
    chars: int = 0


class LiveHub:
    """The api's half: one LISTEN connection, fanned out to each subscribed stream's bounded
    queue and to each tap. A slow stream loses its oldest slices (it sees the gap by offset
    and the stored row fills it), and the listener never blocks on a subscriber.

    `start()` keeps the LISTEN up for the app's life, so the hub has heard a key from its first
    slice and can replay it (`recent`) to a screen opened halfway through. Without it the
    connection opens with the first subscriber and closes with the last."""

    def __init__(self, engine: AsyncEngine, maxsize: int = 512):
        self._engine = engine
        self._maxsize = maxsize
        self._subscribers: dict[asyncio.Queue[Slice], str] = {}
        self._taps: list[tuple[str, Callable[[Slice], None]]] = []
        self._recent: dict[str, _Recent] = {}
        self._task: asyncio.Task[None] | None = None
        self._listening = asyncio.Event()
        self._persistent = False
        self._closed = False

    @property
    def closed(self) -> bool:
        return self._closed

    def start(self) -> None:
        self._persistent = True
        self._ensure()

    def _ensure(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._listen())

    def subscribe(self, key: str) -> asyncio.Queue[Slice]:
        """A queue of `key`'s slices, or of every key under it when it ends in `:` (a card
        scan's steps). The caller has already read the row under its own RLS scope: this hub
        never checks, because NOTIFY is beneath RLS."""
        q: asyncio.Queue[Slice] = asyncio.Queue(maxsize=self._maxsize)
        self._subscribers[q] = key
        self._ensure()
        return q

    def tap(self, prefix: str, on_slice: Callable[[Slice], None]) -> None:
        """Hand every slice under `prefix` to `on_slice` as it is heard, in order and never
        dropped: the api's own mirror of the worker's turns (`agent/turn_feed.py`), which must
        see every frame. `on_slice` runs on the listener, so it must not block or raise."""
        self._taps.append((prefix, on_slice))

    def unsubscribe(self, q: asyncio.Queue[Slice]) -> None:
        self._subscribers.pop(q, None)

    @property
    def subscriber_count(self) -> int:
        return len(self._subscribers)

    def recent_under(self, prefix: str) -> list[Slice]:
        """What this hub heard of every key under `prefix`, each key's slices oldest first."""
        return [
            p for key, kept in self._recent.items() if key.startswith(prefix) for p in kept.slices
        ]

    def recent(self, key: str, run: int) -> list[Slice]:
        """What this hub heard of `key`'s run `run`, oldest first."""
        kept = self._recent.get(key)
        return list(kept.slices) if kept is not None and kept.run == run else []

    async def ready(self, wait_s: float = READY_S) -> bool:
        """Whether the LISTEN is in place, waiting up to `wait_s` for it."""
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._listening.wait(), wait_s)
        return self._listening.is_set()

    def _remember(self, piece: Slice) -> None:
        cap = next(
            (n for p, n in RECENT_CHARS_UNDER.items() if piece.key.startswith(p)), RECENT_CHARS
        )
        if cap <= 0:
            return
        kept = self._recent.get(piece.key)
        if kept is not None and piece.run < kept.run:
            return
        if kept is None or piece.run > kept.run:
            kept = _Recent(piece.run)
        # Re-inserted, so the dict's order is least recently heard first.
        self._recent.pop(piece.key, None)
        self._recent[piece.key] = kept
        kept.slices.append(piece)
        kept.chars += len(piece.text)
        while kept.chars > cap and len(kept.slices) > 1:
            kept.chars -= len(kept.slices.popleft().text)
        while len(self._recent) > RECENT_KEYS:
            self._recent.pop(next(iter(self._recent)))

    def deliver(self, payload: str) -> None:
        piece = parse(payload)
        if piece is None:
            return
        self._remember(piece)
        for prefix, on_slice in self._taps:
            if piece.key.startswith(prefix):
                try:
                    on_slice(piece)
                except Exception as exc:  # noqa: BLE001 — one tap's fault must not stop the fan-out
                    log.warning("live.tap_failed", key=piece.key, error=repr(exc))
        for q, key in list(self._subscribers.items()):
            if not _matches(key, piece.key):
                continue
            if q.full():
                with contextlib.suppress(asyncio.QueueEmpty):
                    q.get_nowait()
            with contextlib.suppress(asyncio.QueueFull):
                q.put_nowait(piece)

    def _wanted(self) -> bool:
        return self._persistent or bool(self._subscribers)

    async def _listen(self) -> None:
        while True:
            try:
                await self._hold()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — a dropped LISTEN is retried; screens reconnect
                log.warning("live.listen_failed", error=repr(exc))
            self._listening.clear()
            if not self._wanted():
                return
            await asyncio.sleep(RELISTEN_S)

    async def _hold(self) -> None:
        # The driver connection, outside any transaction: Postgres delivers a notification to
        # a session only between transactions, and LISTEN reads no table for RLS to scope.
        async with self._engine.connect() as conn:
            raw = await conn.get_raw_connection()
            driver: Any = raw.driver_connection
            lost = asyncio.Event()

            def on_notify(_conn: object, _pid: int, _channel: str, payload: str) -> None:
                self.deliver(payload)

            def on_close(_conn: object) -> None:
                lost.set()

            await driver.add_listener(CHANNEL, on_notify)
            driver.add_termination_listener(on_close)
            self._listening.set()
            loop = asyncio.get_running_loop()
            probed = loop.time()
            try:
                while self._wanted() and not lost.is_set():
                    with contextlib.suppress(TimeoutError):
                        await asyncio.wait_for(lost.wait(), timeout=RELISTEN_S)
                    if loop.time() - probed >= HEARTBEAT_S and not lost.is_set():
                        probed = loop.time()
                        try:
                            await asyncio.wait_for(driver.execute("SELECT 1"), timeout=RELISTEN_S)
                        except Exception:
                            lost.set()
                            raise
            finally:
                with contextlib.suppress(Exception):
                    driver.remove_termination_listener(on_close)
                # UNLISTEN over a lost socket could wait on it for good and hold up the relisten;
                # the invalidate below drops the listener with the connection anyway.
                if not lost.is_set():
                    with contextlib.suppress(Exception):
                        await asyncio.wait_for(
                            driver.remove_listener(CHANNEL, on_notify), timeout=RELISTEN_S
                        )
                if lost.is_set():
                    # Never back into the pool: the socket under it is gone.
                    with contextlib.suppress(Exception):
                        await conn.invalidate()
            if lost.is_set():
                raise ConnectionError("the LISTEN connection closed")

    async def close(self) -> None:
        self._closed = True
        self._persistent = False
        self._subscribers.clear()
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._task
