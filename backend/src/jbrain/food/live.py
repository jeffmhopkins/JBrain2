"""The meal estimate's reasoning, streamed live to the meal sheet (FOOD_TRACKER_PLAN.md F8b).

Chat streams because its turn runs in the api process and writes straight into the open SSE
(`agent/live_turn.py`). The estimate runs in the worker, another container, and until this its
account reached the sheet only through the database: written at most once a second and polled
every two, so it landed in lumps (owner, 2026-12-29: "very slow and stuttered").

The boundary is crossed with Postgres NOTIFY, the one channel the worker and the api already
share. The worker publishes each slice of the account, on the meal's RLS-scoped session, about
twenty times a second; the api holds one LISTEN connection and fans the slices out to the
sheets that subscribed through `GET /api/food/meals/{id}/live`, which reads the meal under the
caller's own scope before it subscribes. Nothing here is a source of truth: the stored
`food_meals.analysis` is still written exactly as before, and is the record a sheet reads when
it opens and when the estimate ends. A sheet that loses the stream reconnects rather than
falling back to polling the stored account (DEVELOPMENT.md rule 4).

A slice carries its offset into the account, in UTF-16 units as the sheet's JavaScript counts
them, so a subscriber can tell a repeat from a gap.
The stored account trails the live one by up to a second, so a sheet that opens mid-estimate
is sent the stored snapshot and then the hub's recent slices of that run, which carry it from
wherever the snapshot stops.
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
# The api retries a lost LISTEN connection after this long; a sheet reconnects meanwhile.
RELISTEN_S = 2.0
# How long a new subscriber waits for the LISTEN before it is told to try again later.
READY_S = 5.0
# A quiet LISTEN connection is probed this often, so one the network dropped without a word
# is noticed and reopened rather than trusted.
HEARTBEAT_S = 30.0
# What the hub remembers of each meal's current run, so a sheet opened (or reconnected)
# mid-estimate is replayed what the stored account, written once a second, has not caught up
# to. The whole account fits (`analyze.MAX_TRACE`); a few meals at once is the most a person
# has estimating.
RECENT_CHARS = 48_000
# A card scan keeps one key per step (`cards/live.py`), so the hub remembers more keys than a
# person has meals estimating at once.
RECENT_MEALS = 64


@dataclass(frozen=True)
class Slice:
    meal_id: str
    run: int
    offset: int
    text: str

    def payload(self) -> str:
        return json.dumps(
            {"m": self.meal_id, "r": self.run, "o": self.offset, "t": self.text},
            ensure_ascii=False,
            separators=(",", ":"),
        )

    def wire(self) -> dict[str, Any]:
        """What a sheet is sent: its own meal, so no id."""
        return {"type": "delta", "run": self.run, "offset": self.offset, "text": self.text}


def units(text_: str) -> int:
    """`text_`'s length as the sheet counts it: JavaScript strings are UTF-16, so an emoji is
    two there and one here, and every offset on the wire is in the sheet's units."""
    # surrogatepass: a lone surrogate (a pair cut by a model) counts as the one unit it is in
    # JavaScript, rather than raising here.
    return len(text_.encode("utf-16-le", "surrogatepass")) // 2


def split(piece: Slice) -> list[Slice]:
    """`piece` as slices each small enough for one NOTIFY, in order. Cut between code points,
    so never inside a surrogate pair."""
    if len(piece.payload().encode()) <= MAX_PAYLOAD_BYTES or len(piece.text) <= 1:
        return [piece]
    half = len(piece.text) // 2
    head = Slice(piece.meal_id, piece.run, piece.offset, piece.text[:half])
    tail = Slice(piece.meal_id, piece.run, piece.offset + units(head.text), piece.text[half:])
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
        return Slice(str(raw["m"]), run, offset, text_)
    except (ValueError, KeyError, TypeError, OverflowError):
        return None


def _matches(wanted: str, key: str) -> bool:
    return key == wanted or (wanted.endswith(":") and key.startswith(wanted))


class LivePublisher:
    """The worker's half: buffers the account's new text and publishes it at most every
    LIVE_S. Best effort throughout: a failed publish is logged once and costs only the live
    view, never the estimate, which the stored account still carries."""

    def __init__(
        self,
        maker: async_sessionmaker[AsyncSession],
        ctx: SessionContext,
        meal_id: str,
        run: int,
        clock: Callable[[], float] = time.monotonic,
    ):
        self._maker = maker
        self._ctx = ctx
        self._meal_id = meal_id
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
        if not force and now - self._last < LIVE_S:
            return
        self._last = now
        whole = Slice(self._meal_id, self._run, self._offset, "".join(self._buf))
        self._offset += units(whole.text)
        self._buf = []
        try:
            # On the meal's RLS-scoped session like every other write of the job, though
            # pg_notify reads no table: one path for the worker's database use, not two.
            async with scoped_session(self._maker, self._ctx) as session:
                for piece in split(whole):
                    await session.execute(
                        text("SELECT pg_notify(:channel, :payload)"),
                        {"channel": CHANNEL, "payload": piece.payload()},
                    )
        except Exception as exc:  # noqa: BLE001 — the live view is a nicety; the row is the record
            if not self._warned:
                self._warned = True
                log.warning("food.live_publish_failed", meal_id=self._meal_id, error=repr(exc))


@dataclass
class _Recent:
    run: int
    slices: deque[Slice] = field(default_factory=deque)
    chars: int = 0


class LiveHub:
    """The api's half: one LISTEN connection, fanned out to each subscribed sheet's bounded
    queue. A slow sheet loses its oldest slices (it sees the gap by offset and the stored
    account fills it), and the listener never blocks on a subscriber.

    `start()` keeps the LISTEN up for the app's life, so the hub has heard a meal's estimate
    from its first slice and can replay it (`recent`) to a sheet opened halfway through.
    Without it the connection opens with the first subscriber and closes with the last."""

    def __init__(self, engine: AsyncEngine, maxsize: int = 512):
        self._engine = engine
        self._maxsize = maxsize
        self._subscribers: dict[asyncio.Queue[Slice], str] = {}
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

    def subscribe(self, meal_id: str) -> asyncio.Queue[Slice]:
        """A queue of `meal_id`'s slices, or of every key under it when it ends in `:` (a card
        scan's steps). The caller has already read the row under its own RLS scope: this hub
        never checks, because NOTIFY is beneath RLS."""
        q: asyncio.Queue[Slice] = asyncio.Queue(maxsize=self._maxsize)
        self._subscribers[q] = meal_id
        self._ensure()
        return q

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

    def recent(self, meal_id: str, run: int) -> list[Slice]:
        """What this hub heard of `meal_id`'s estimate run `run`, oldest first."""
        kept = self._recent.get(meal_id)
        return list(kept.slices) if kept is not None and kept.run == run else []

    async def ready(self, wait_s: float = READY_S) -> bool:
        """Whether the LISTEN is in place, waiting up to `wait_s` for it."""
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._listening.wait(), wait_s)
        return self._listening.is_set()

    def _remember(self, piece: Slice) -> None:
        kept = self._recent.get(piece.meal_id)
        if kept is not None and piece.run < kept.run:
            return
        if kept is None or piece.run > kept.run:
            kept = _Recent(piece.run)
        # Re-inserted, so the dict's order is least recently heard first.
        self._recent.pop(piece.meal_id, None)
        self._recent[piece.meal_id] = kept
        kept.slices.append(piece)
        kept.chars += len(piece.text)
        while kept.chars > RECENT_CHARS and len(kept.slices) > 1:
            kept.chars -= len(kept.slices.popleft().text)
        while len(self._recent) > RECENT_MEALS:
            self._recent.pop(next(iter(self._recent)))

    def deliver(self, payload: str) -> None:
        piece = parse(payload)
        if piece is None:
            return
        self._remember(piece)
        for q, meal_id in list(self._subscribers.items()):
            if not _matches(meal_id, piece.meal_id):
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
            except Exception as exc:  # noqa: BLE001 — a dropped LISTEN is retried; sheets reconnect
                log.warning("food.live_listen_failed", error=repr(exc))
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
