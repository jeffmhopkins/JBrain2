"""A turn with no live handle in the api, streamed to the screens that watch it
(REAL_STREAMING_PLAN.md S5).

A chat turn runs in the api and writes its events straight into the turn's SSE
(`agent/live_turn.py`). A note's pass runs in the worker, and a task or a helper runs with no
`_LiveTurn` of its own, so until this their words reached a screen only once the transcript
was written, and the note surface and the vitals peek re-read it every two to five seconds.

Each such turn now publishes its chat events through the live hub (`live_hub.py`) under
`turn:<run>`: the event frames exactly as the turn's SSE would carry them, opened by a header
naming its chat and closed by an end mark, both SSE comments a client never sees. The api taps
the hub and keeps a mirror of each turn it heard from the start (`RemoteTurns`): a `_LiveTurn`
fed those frames and an accumulator fed their events, so `GET /chat/runs/{run}/stream` and the
session's `live-run` serve it exactly as they serve a chat turn, and the run bus announces it,
so an open chat attaches. A route reads the chat under the caller's own scope before it serves
a mirror: NOTIFY is beneath RLS, and a note's chat may read a firewalled domain.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
import uuid
from collections.abc import Callable
from typing import Any

import structlog
from pydantic import TypeAdapter, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.agent.contracts import ChatEvent
from jbrain.agent.live_turn import _LiveTurn
from jbrain.agent.run_bus import RunBus, announce
from jbrain.agent.transcript_accumulator import TranscriptAccumulator
from jbrain.db.session import SessionContext
from jbrain.live_hub import LIVE_S, LivePublisher, Slice, units

log = structlog.get_logger()

PREFIX = "turn:"
_HEAD = ": turn "
_END = ": end"
_ALIVE = ": alive"
# A feed that has said nothing for this long (a long tool, a cold model load) says it is still
# there, so a mirror can tell a quiet turn from one whose process died.
ALIVE_S = 20.0
# A mirror that hears nothing for this long, not even that, ends: the process running the
# turn died under it (an Ops → Update, a killed worker), and its screen reads the transcript.
SILENT_S = 90.0
# The api looks for silent mirrors this often.
SWEEP_S = 30.0
# A mirror is dropped this long after its turn began, whatever it hears, as an open model call
# is (`model_calls.STALE_AFTER`).
STALE_S = 2 * 3600.0
# A finished mirror stays this long, so a screen that asked just before the end still finds it
# and is told the turn is done rather than 404ed onto a transcript not yet written.
DONE_KEEP_S = 60.0
# The most turns mirrored at once: a note's pass, a task, a few helpers.
MAX_TURNS = 32
# A frame is one event; anything longer than this off the channel is not one of ours.
_MAX_PENDING = 4 << 20

_EVENT: TypeAdapter[Any] = TypeAdapter(ChatEvent)


def key(run_id: str) -> str:
    return f"{PREFIX}{run_id}"


class TurnFeed:
    """The writer's half, around one turn: `emit` is the executor's `on_event` sink, and a
    pump publishes what it buffered every LIVE_S. Best effort like the hub: a failed publish
    costs the live view, never the turn."""

    def __init__(
        self,
        maker: async_sessionmaker[AsyncSession],
        ctx: SessionContext,
        *,
        run_id: str,
        session_id: str,
        question: str = "",
    ) -> None:
        self._publisher = LivePublisher(maker, ctx, key(run_id), 0)
        self._head = {
            "session": str(session_id),
            "principal": str(ctx.principal_id),
            "question": question,
        }
        self._sent = 0
        self._stop = asyncio.Event()
        self._pump: asyncio.Task[None] | None = None
        self._clock = time.monotonic
        self._pushed = self._clock()

    def _push(self, text: str) -> None:
        self._publisher.push(self._sent, text)
        self._sent += units(text)
        self._pushed = self._clock()

    def emit(self, event: Any) -> None:
        """Best effort, like the rest of the feed: a model can cut a surrogate pair, which
        pydantic refuses to serialize, and that must cost a frame, never the turn."""
        try:
            frame = f"data: {event.model_dump_json()}\n\n"
        except Exception as exc:  # noqa: BLE001 — the live view is a nicety; the transcript is the record
            log.warning("turn_feed.emit_failed", error=repr(exc))
            return
        self._push(frame)

    async def _run(self) -> None:
        while not self._stop.is_set():
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._stop.wait(), LIVE_S)
            if self._clock() - self._pushed >= ALIVE_S:
                self._push(f"{_ALIVE}\n\n")
            await self._publisher.flush(force=True)

    async def __aenter__(self) -> TurnFeed:
        self._push(f"{_HEAD}{json.dumps(self._head, ensure_ascii=False)}\n\n")
        self._pump = asyncio.create_task(self._run())
        return self

    async def __aexit__(self, *_exc: object) -> None:
        # The pump finishes the publish it is in rather than being canceled mid-NOTIFY, which
        # would lose a slice and break every mirror of the turn on the gap.
        self._stop.set()
        if self._pump is not None:
            with contextlib.suppress(Exception):
                await self._pump
        # The end names the chat again, so an api that joined midway (it restarted) still
        # tells an open chat the turn is over.
        self._push(f"{_END} {json.dumps(self._head, ensure_ascii=False)}\n\n")
        await self._publisher.flush(force=True)


def feed_for(
    runlog: object, ctx: SessionContext, *, run_id: str, session_id: str, question: str = ""
) -> TurnFeed | None:
    """A feed on the run log's own database, or None for a run log that has none (a test's
    fake), which leaves the turn unstreamed as before."""
    maker = getattr(runlog, "maker", None)
    if maker is None:
        return None
    return TurnFeed(maker, ctx, run_id=run_id, session_id=session_id, question=question)


class _Mirror:
    """One turn heard off the hub: its text so far, cut into frames as each completes."""

    def __init__(self, run_id: str, now: float) -> None:
        self.run_id = run_id
        self.started = now
        self.heard = now
        # A slice went missing: the mirror serves no more, but still listens for the end.
        self.broken = False
        self.told_end = False
        self.live: _LiveTurn | None = None
        self.principal = ""
        self._units = 0
        self._pending = ""

    def take(self, piece: Slice, bus: RunBus | None, now: float) -> None:
        self.heard = now
        if self.done:
            if self.broken and not self.told_end and _orphan_end(piece.text) is not None:
                self._tell_end(bus)
            return
        if piece.offset + units(piece.text) <= self._units:
            return
        if piece.offset != self._units:
            # A slice lost (the LISTEN dropped): what follows cannot be placed, so the mirror's
            # streams end and its screens follow the record. The turn itself runs on, so its
            # end is told only when it comes.
            self.broken = True
            if self.live is None:
                self.live = _LiveTurn()
            self.live.finish()
            if _orphan_end(piece.text) is not None:
                self._tell_end(bus)
            return
        self._units += units(piece.text)
        self._pending += piece.text
        if len(self._pending) > _MAX_PENDING:
            self.end(bus)
            return
        *frames, self._pending = self._pending.split("\n\n")
        for frame in frames:
            self._frame(frame, bus)
            if self.done:
                return

    @property
    def done(self) -> bool:
        return self.live is not None and self.live.done

    @property
    def awaits_end(self) -> bool:
        """Stopped serving after a lost slice, while the turn itself may still be running."""
        return self.broken and not self.told_end

    def _frame(self, frame: str, bus: RunBus | None) -> None:
        if self.live is None:
            # The header comes first or the turn was joined midway, and is not mirrored.
            self._open(frame, bus)
            return
        if frame == _END or frame.startswith(f"{_END} "):
            self.end(bus)
            return
        if not frame.startswith("data: "):
            return
        try:
            event = _EVENT.validate_json(frame[len("data: ") :])
        except ValidationError:
            return
        # No await between the two, so a live-run snapshot and its frame index always agree.
        if self.live.acc is not None:
            self.live.acc.feed(event)
        self.live.emit(f"data: {event.model_dump_json()}\n\n".encode())

    def _open(self, frame: str, bus: RunBus | None) -> None:
        if not frame.startswith(_HEAD):
            self.live = _LiveTurn()
            self.live.finish()
            return
        try:
            head = json.loads(frame[len(_HEAD) :])
            session = str(uuid.UUID(str(head["session"])))
            principal = str(head["principal"])
            question = head.get("question", "")
        except (ValueError, KeyError, TypeError):
            self.live = _LiveTurn()
            self.live.finish()
            return
        self.live = _LiveTurn(session)
        self.live.acc = TranscriptAccumulator()
        self.live.question = question if isinstance(question, str) else ""
        self.live.kind = "remote"
        self.principal = principal
        announce(bus, principal, session, self.run_id, "started")

    def end(self, bus: RunBus | None) -> None:
        if self.live is None:
            self.live = _LiveTurn()
        if not self.live.done:
            self.live.finish()
        self._tell_end(bus)

    def _tell_end(self, bus: RunBus | None) -> None:
        if self.told_end or self.live is None or not self.live.session_id:
            return
        self.told_end = True
        announce(bus, self.principal, self.live.session_id, self.run_id, "ended")


def _orphan_end(text: str) -> tuple[str, str] | None:
    """The chat and principal an end mark names, when `text` ends with one: a turn the api
    joined midway is not mirrored, but its end is still told."""
    if not text.endswith("\n\n"):
        return None
    last = text[:-2].rsplit("\n\n", 1)[-1]
    if not last.startswith(f"{_END} "):
        return None
    try:
        head = json.loads(last[len(_END) + 1 :])
        return str(uuid.UUID(str(head["session"]))), str(head["principal"])
    except (ValueError, KeyError, TypeError):
        return None


class RemoteTurns:
    """The api's half: a mirror of each turn the hub carries, from its first slice."""

    def __init__(
        self, bus: RunBus | None = None, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._bus = bus
        self._clock = clock
        self._turns: dict[str, _Mirror] = {}
        self._sweeper: asyncio.Task[None] | None = None

    def start(self) -> None:
        """Look for silent mirrors for the app's life, so a turn whose process died ends on
        its screens without waiting for another turn to come along."""
        if self._sweeper is None or self._sweeper.done():
            self._sweeper = asyncio.create_task(self._sweep_forever())

    async def _sweep_forever(self) -> None:
        while True:
            await asyncio.sleep(SWEEP_S)
            try:
                self._sweep(self._clock())
            except Exception:
                # One bad sweep must not stop the rest: silent turns would never end.
                log.exception("turn_feed.sweep_failed")

    async def close(self) -> None:
        if self._sweeper is not None:
            self._sweeper.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._sweeper
        for mirror in self._turns.values():
            mirror.end(self._bus)

    def hear(self, piece: Slice) -> None:
        try:
            run_id = str(uuid.UUID(piece.key[len(PREFIX) :]))
        except ValueError:
            return
        now = self._clock()
        mirror = self._turns.get(run_id)
        if mirror is None:
            if piece.offset != 0:
                if (ended := _orphan_end(piece.text)) is not None:
                    announce(self._bus, ended[1], ended[0], run_id, "ended")
                return
            self._sweep(now)
            mirror = _Mirror(run_id, now)
            self._turns[run_id] = mirror
        mirror.take(piece, self._bus, now)

    def _sweep(self, now: float) -> None:
        for run_id, mirror in list(self._turns.items()):
            idle = now - mirror.heard
            if now - mirror.started > STALE_S:
                self._drop(run_id)
                continue
            if idle > SILENT_S and (not mirror.done or mirror.awaits_end):
                # Its worker stopped sending, even the keepalive: the turn is over. Kept a
                # while as a finished turn, like one that ended on its own.
                mirror.end(self._bus)
                mirror.heard = now
                continue
            if mirror.done and not mirror.awaits_end and idle > DONE_KEEP_S:
                self._drop(run_id)
        while len(self._turns) >= MAX_TURNS:
            # Turns whose end is told go first, then the longest-running.
            run_id = next(
                (r for r, m in self._turns.items() if m.done and not m.awaits_end),
                next(iter(self._turns)),
            )
            self._drop(run_id)

    def _drop(self, run_id: str) -> None:
        """Forget a mirror. One that lost a slice of a turn still running is not told ended:
        its real end mark is, when it comes (`hear`'s orphan path)."""
        mirror = self._turns.pop(run_id)
        if not mirror.awaits_end:
            mirror.end(self._bus)

    def get(self, run_id: str) -> _LiveTurn | None:
        mirror = self._turns.get(run_id)
        return None if mirror is None or mirror.live is None else _known(mirror.live)

    def for_session(self, session_id: str) -> tuple[str, _LiveTurn] | None:
        """The session's mirrored turn still running, newest first."""
        for run_id, mirror in reversed(self._turns.items()):
            live = mirror.live
            if live is not None and live.session_id == session_id and not live.done:
                return run_id, live
        return None


def _known(live: _LiveTurn) -> _LiveTurn | None:
    """A mirror with a chat to check the caller against; one that never had a header has none."""
    return live if live.session_id else None
