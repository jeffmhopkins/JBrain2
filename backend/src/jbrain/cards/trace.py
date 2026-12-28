"""A scan's working, step by step, for the owner to watch and read back.

The screen used to say "Reading the cards" for the whole run and then fill in, so a slow
scan looked stuck and a strange match had no why behind it (owner, 2026-12-28: "We need to not
hide reasoning traces and the process and status of all that's going on"). Each step here is
one thing the box did (pull stills from a clip, read a frame, zoom in on a number, look a card
up), with the model's thinking as it streams. The job writes the list onto the stack as it
grows, at most once a `every_s`, and it stays there after the scan.
"""

from __future__ import annotations

import contextlib
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

from jbrain.llm import live
from jbrain.llm.types import ReasoningChunk, StreamPart

StepKind = Literal["frames", "read", "zoom", "match", "done", "stopped"]
StepState = Literal["active", "done", "failed"]

# A step's thinking is kept to its end: the conclusion is what explains a read, and a frame of
# many cards would otherwise put a long stack's whole trace past what a poll should carry.
MAX_REASONING_CHARS = 8000
MAX_DETAIL_CHARS = 300

Flush = Callable[[list[dict[str, Any]]], Awaitable[None]]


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
        joined = self.reasoning + text
        if len(joined) > MAX_REASONING_CHARS:
            joined = "…" + joined[-(MAX_REASONING_CHARS - 1) :]
        self.reasoning = joined

    def fail(self, detail: str) -> None:
        self.state = "failed"
        self.detail = detail[:MAX_DETAIL_CHARS]

    def end(self, detail: str | None = None) -> None:
        if detail is not None:
            self.detail = detail[:MAX_DETAIL_CHARS]

    def as_json(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "title": self.title,
            "cards": list(self.cards),
            "detail": self.detail,
            "reasoning": self.reasoning,
            "state": self.state,
            "started_at": self.started_at,
            "ms": self.ms,
        }


class ScanTrace:
    """The steps so far. `flush` stores them; without one the trace is only kept in memory
    (a debug scan, a test)."""

    def __init__(self, flush: Flush | None = None, *, every_s: float = 1.0) -> None:
        self.steps: list[Step] = []
        self._flush = flush
        self._every_s = every_s
        self._last = 0.0

    def as_json(self) -> list[dict[str, Any]]:
        return [s.as_json() for s in self.steps]

    async def flush(self, *, force: bool = False) -> None:
        if self._flush is None:
            return
        now = time.monotonic()
        if not force and now - self._last < self._every_s:
            return
        self._last = now
        await self._flush(self.as_json())

    @contextlib.asynccontextmanager
    async def step(
        self, kind: StepKind, title: str, cards: Sequence[str] = ()
    ) -> AsyncIterator[Step]:
        """One step, open while the block runs. Every model call inside it streams its
        thinking into the step. A step the block marked failed stays failed; one the block
        raised out of reads failed with the error, and the error goes on up."""
        step = Step(kind, title, list(cards))
        self.steps.append(step)
        await self.flush(force=True)

        async def heard(part: StreamPart) -> None:
            if isinstance(part, ReasoningChunk) and part.text:
                step.think(part.text)
                await self.flush()

        try:
            with live.watching(heard):
                yield step
        except Exception as exc:
            step.fail(str(exc) or type(exc).__name__)
            raise
        finally:
            if step.state == "active":
                step.state = "done"
            step.ms = round((time.perf_counter() - step._t0) * 1000)
            await self.flush(force=True)

    async def note(self, kind: StepKind, title: str, detail: str | None = None) -> None:
        """A step that is over as soon as it is said: the scan's last word."""
        step = Step(kind, title, detail=detail, state="failed" if kind == "stopped" else "done")
        step.ms = 0
        self.steps.append(step)
        await self.flush(force=True)
