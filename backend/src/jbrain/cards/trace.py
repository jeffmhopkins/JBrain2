"""A scan's working, step by step, for the owner to watch and read back.

The screen used to say "Reading the cards" for the whole run and then fill in, so a slow
scan looked stuck and a strange match had no why behind it (owner, 2026-12-28: "We need to not
hide reasoning traces and the process and status of all that's going on"). Each step here is
one thing the box did (pull stills from a clip, read a frame, zoom in on a number, look a card
up), with the model's thinking as it streams. The job writes the list onto the stack as it
grows, at most once a `every_s`, and it stays there after the scan. The thinking also goes out
live as each step writes it (`cards/live.py`): the stored list is the record, and a screen
never re-reads it for the thinking of a step still running (DEVELOPMENT.md rule 4).
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

import structlog

from jbrain.cards.live import StepFeed
from jbrain.llm import live
from jbrain.llm.types import ReasoningChunk, StreamPart

log = structlog.get_logger()

StepKind = Literal["frames", "read", "zoom", "match", "graded", "done", "stopped"]
StepState = Literal["active", "done", "failed"]

# A step's thinking is kept to its end: the conclusion is what explains a read, and a frame of
# many cards would otherwise put a long stack's whole trace past what a poll should carry.
MAX_REASONING_CHARS = 8000
MAX_DETAIL_CHARS = 300
# A long clip is hundreds of steps, written whole once a second and polled whole every two:
# past this much thinking in all, a finished step keeps only its last `KEPT_DONE_CHARS`.
MAX_TOTAL_REASONING_CHARS = 200_000
KEPT_DONE_CHARS = 1500

Flush = Callable[[list[dict[str, Any]]], Awaitable[None]]


def _clean(text: str) -> str:
    """Postgres jsonb refuses a NUL, and the thinking is text a printed card can steer: a
    stray control character must not wedge the scan's writes."""
    return "".join(ch for ch in text if ch.isprintable() or ch in "\n\t")


def _tail(text: str, limit: int) -> str:
    return text if len(text) <= limit else "…" + text[-(limit - 1) :]


def card_label(name: str | None, number: str | None) -> str:
    """How a step names a card, and how the screen finds the steps behind one."""
    return " ".join(p for p in (name or "Unnamed card", number) if p)


@dataclass
class Step:
    kind: StepKind
    title: str
    cards: list[str] = field(default_factory=list)
    detail: str | None = None
    reasoning: str = ""
    state: StepState = "active"
    started_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    ms: int | None = None
    _t0: float = field(default_factory=time.perf_counter, repr=False)

    def think(self, text: str) -> None:
        self.reasoning = _tail(self.reasoning + _clean(text), MAX_REASONING_CHARS)

    def fail(self, detail: str) -> None:
        self.state = "failed"
        self.detail = _clean(detail)[:MAX_DETAIL_CHARS]

    def end(self, detail: str | None = None) -> None:
        if detail is not None:
            self.detail = _clean(detail)[:MAX_DETAIL_CHARS]

    def as_json(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "title": _clean(self.title),
            "cards": [_clean(c) for c in self.cards],
            "detail": self.detail,
            "reasoning": self.reasoning,
            "state": self.state,
            "started_at": self.started_at,
            "ms": self.ms,
        }


class ScanTrace:
    """The steps so far. `flush` stores them; without one the trace is only kept in memory
    (a debug scan, a test)."""

    def __init__(
        self, flush: Flush | None = None, *, every_s: float = 1.0, feed: StepFeed | None = None
    ) -> None:
        self.steps: list[Step] = []
        self._flush = flush
        self._feed = feed
        self._every_s = every_s
        self._last = 0.0

    def as_json(self) -> list[dict[str, Any]]:
        return [s.as_json() for s in self.steps]

    def _trim(self) -> None:
        total = sum(len(s.reasoning) for s in self.steps)
        for step in self.steps:
            if total <= MAX_TOTAL_REASONING_CHARS:
                return
            if step.state != "active" and len(step.reasoning) > KEPT_DONE_CHARS:
                total -= len(step.reasoning) - KEPT_DONE_CHARS
                step.reasoning = _tail(step.reasoning, KEPT_DONE_CHARS)

    async def flush(self, *, force: bool = False) -> None:
        """Store the steps so far. Best effort: the trace explains the scan, and a write that
        fails must never be what fails it."""
        if self._flush is None:
            return
        now = time.monotonic()
        if not force and now - self._last < self._every_s:
            return
        self._last = now
        self._trim()
        try:
            await self._flush(self.as_json())
        except Exception:  # noqa: BLE001 - a lost write costs a view, never the scan
            log.warning("cards.trace_flush_failed", exc_info=True)

    @contextlib.asynccontextmanager
    async def step(
        self, kind: StepKind, title: str, cards: Sequence[str] = ()
    ) -> AsyncIterator[Step]:
        """One step, open while the block runs. Every model call inside it streams its
        thinking into the step. A step the block marked failed stays failed; one the block
        raised out of reads failed with the error, and the error goes on up."""
        step = Step(kind, title, list(cards))
        index = len(self.steps)
        self.steps.append(step)
        await self.flush(force=True)
        feed = self._feed

        async def heard(part: StreamPart) -> None:
            if isinstance(part, ReasoningChunk) and part.text:
                text = _clean(part.text)
                step.think(text)
                if feed is not None:
                    feed.push(index, text)
                    await feed.flush(index)
                await self.flush()

        try:
            with live.watching(heard):
                yield step
        except asyncio.CancelledError:
            step.fail("canceled")
            raise
        except Exception as exc:
            step.fail(str(exc) or type(exc).__name__)
            raise
        finally:
            if step.state == "active":
                step.state = "done"
            step.ms = round((time.perf_counter() - step._t0) * 1000)
            if feed is not None:
                await feed.flush(index, force=True)
            await self.flush(force=True)

    async def note(self, kind: StepKind, title: str, detail: str | None = None) -> None:
        """A step that is over as soon as it is said: the scan's last word."""
        step = Step(kind, title, detail=detail, state="failed" if kind == "stopped" else "done")
        step.ms = 0
        self.steps.append(step)
        await self.flush(force=True)
