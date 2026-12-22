"""What a render is doing when it isn't sampling: the words its card shows.

A track's first sampling step can be minutes away (owner, 2026-12-22: the card sat on "Waiting
for the music model" for five minutes while ComfyUI loaded the text encoder and ACE-Step's
planner wrote 2,400 tokens). The layers that know (the render core's gate, ComfyUI's socket,
YuE2's job poll) sit several calls below the one that owns the card, so they report through a
sink the owner sets in its task's context rather than through every signature between them.
With no sink set, a report goes nowhere: a render with no card costs nothing.
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterator
from contextvars import ContextVar
from typing import Protocol

import structlog

log = structlog.get_logger()


class StageSink(Protocol):
    @property
    def started(self) -> bool:
        """The model's first sampling step has run: a stage from before it is stale."""
        ...

    def stage(self, label: str, done: int, total: int, *, before_start: bool) -> None: ...

    def load(self, loaded_gb: float, of_gb: float) -> None: ...


_sink: ContextVar[StageSink | None] = ContextVar("render_stage_sink", default=None)


@contextlib.contextmanager
def reporting(sink: StageSink) -> Iterator[None]:
    """Route every report made in this task (and the tasks it starts) to `sink`."""
    token = _sink.set(sink)
    try:
        yield
    finally:
        _sink.reset(token)


def report(label: str, *, done: int = 0, total: int = 0, before_start: bool = False) -> None:
    """Say what the render is doing now, with its own count when the stage has one (the
    planner's tokens). `before_start` marks a stage that only happens before the first sampling
    step, so a late one (a load reading after sampling began) doesn't overwrite the steps."""
    sink = _sink.get()
    if sink is None or (before_start and sink.started):
        return
    try:
        sink.stage(label, done, total, before_start=before_start)
    except Exception:  # noqa: BLE001 - a card's words must never fail the render
        log.warning("render_stage.report_failed", exc_info=True)


def report_load(loaded_gb: float, of_gb: float) -> None:
    """How much of the model's weights are in memory so far, before its first step."""
    sink = _sink.get()
    if sink is None or sink.started:
        return
    try:
        sink.load(loaded_gb, of_gb)
    except Exception:  # noqa: BLE001
        log.warning("render_stage.report_failed", exc_info=True)
