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
`food_meals.analysis` is still written exactly as before, and a sheet that loses the stream
falls back to polling it.

A slice carries its offset into the account, so a subscriber can tell a repeat from a gap.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from collections.abc import Callable
from dataclasses import dataclass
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
# The api retries a lost LISTEN connection after this long; a sheet polls meanwhile.
RELISTEN_S = 2.0
# How long a new subscriber waits for the LISTEN before it is told to poll instead.
READY_S = 5.0


@dataclass(frozen=True)
class Slice:
    meal_id: str
    run: int | None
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


def split(piece: Slice) -> list[Slice]:
    """`piece` as slices each small enough for one NOTIFY, in order."""
    if len(piece.payload().encode()) <= MAX_PAYLOAD_BYTES or len(piece.text) <= 1:
        return [piece]
    half = len(piece.text) // 2
    head = Slice(piece.meal_id, piece.run, piece.offset, piece.text[:half])
    tail = Slice(piece.meal_id, piece.run, piece.offset + half, piece.text[half:])
    return split(head) + split(tail)


def parse(payload: str) -> Slice | None:
    try:
        raw = json.loads(payload)
        return Slice(str(raw["m"]), raw.get("r"), int(raw["o"]), str(raw["t"]))
    except (ValueError, KeyError, TypeError):
        return None


class LivePublisher:
    """The worker's half: buffers the account's new text and publishes it at most every
    LIVE_S. Best effort throughout: a failed publish is logged once and costs only the live
    view, never the estimate, which the stored account still carries."""

    def __init__(
        self,
        maker: async_sessionmaker[AsyncSession],
        ctx: SessionContext,
        meal_id: str,
        run: int | None,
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
        self._offset += len(whole.text)
        self._buf = []
        try:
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


class LiveHub:
    """The api's half: one LISTEN connection, fanned out to each subscribed sheet's bounded
    queue. A slow sheet loses its oldest slices (it sees the gap by offset and polls), and the
    listener never blocks on a subscriber. The connection opens with the first subscriber and
    reopens after a drop."""

    def __init__(self, engine: AsyncEngine, maxsize: int = 512):
        self._engine = engine
        self._maxsize = maxsize
        self._subscribers: dict[asyncio.Queue[Slice], str] = {}
        self._task: asyncio.Task[None] | None = None
        self._listening = asyncio.Event()

    def subscribe(self, meal_id: str) -> asyncio.Queue[Slice]:
        """A queue of `meal_id`'s slices. The caller has already read the meal under its own
        RLS scope: this hub never checks, because NOTIFY is beneath RLS."""
        q: asyncio.Queue[Slice] = asyncio.Queue(maxsize=self._maxsize)
        self._subscribers[q] = meal_id
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._listen())
        return q

    def unsubscribe(self, q: asyncio.Queue[Slice]) -> None:
        self._subscribers.pop(q, None)

    @property
    def subscriber_count(self) -> int:
        return len(self._subscribers)

    async def ready(self, wait_s: float = READY_S) -> bool:
        """Whether the LISTEN is in place, waiting up to `wait_s` for it."""
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._listening.wait(), wait_s)
        return self._listening.is_set()

    def deliver(self, payload: str) -> None:
        piece = parse(payload)
        if piece is None:
            return
        for q, meal_id in list(self._subscribers.items()):
            if meal_id != piece.meal_id:
                continue
            if q.full():
                with contextlib.suppress(asyncio.QueueEmpty):
                    q.get_nowait()
            with contextlib.suppress(asyncio.QueueFull):
                q.put_nowait(piece)

    async def _listen(self) -> None:
        while True:
            try:
                await self._hold()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — a dropped LISTEN is retried; sheets poll
                log.warning("food.live_listen_failed", error=repr(exc))
            self._listening.clear()
            if not self._subscribers:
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

            await driver.add_listener(CHANNEL, on_notify)
            driver.add_termination_listener(lambda _c: lost.set())
            self._listening.set()
            try:
                while self._subscribers and not lost.is_set():
                    with contextlib.suppress(TimeoutError):
                        await asyncio.wait_for(lost.wait(), timeout=RELISTEN_S)
            finally:
                with contextlib.suppress(Exception):
                    await driver.remove_listener(CHANNEL, on_notify)
            if lost.is_set():
                raise ConnectionError("the LISTEN connection closed")

    async def close(self) -> None:
        self._subscribers.clear()
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._task
