"""The parts of a whole-answer call as they arrive, for whoever is narrating it.

Every provider call goes over the streaming wire now, `complete` and `converse` included:
before, only `converse_stream` did, and the vitals page could see the model start writing
only on that path. A tool-use review, a wiki rewrite or a vision caption read "reading the
prompt… written 0" for its whole run, because nothing told the row the prompt was read until
the answer was whole (owner, 2026-12-16: "force all calls through the same streaming path").

`complete` and `converse` still return one finished result, so their parts reach the router
through this context rather than their return value. A context variable and not a keyword:
every scripted test client implements the two methods without it, and none of them should
have to learn a parameter only the real adapters speak.
"""

from __future__ import annotations

import contextlib
from collections.abc import Awaitable, Callable, Iterator
from contextvars import ContextVar

import structlog

from jbrain.llm.types import StreamPart

log = structlog.get_logger()

PartSink = Callable[[StreamPart], Awaitable[None]]

_sink: ContextVar[PartSink | None] = ContextVar("jbrain_llm_live_sink", default=None)
# The caller's own watch, kept apart from `_sink`: the router sets `_sink` around every call it
# makes, so a caller that set it too would be shadowed for exactly the calls it wanted to see.
_watch: ContextVar[PartSink | None] = ContextVar("jbrain_llm_live_watch", default=None)


@contextlib.contextmanager
def listening(sink: PartSink) -> Iterator[None]:
    """Hand every part an adapter streams inside the block to `sink`."""
    token = _sink.set(sink)
    try:
        yield
    finally:
        _sink.reset(token)


@contextlib.contextmanager
def watching(sink: PartSink) -> Iterator[None]:
    """Hand `sink` every part of every call made inside the block, alongside the router's own
    narration: how a job shows its owner the model's thinking as it is written."""
    token = _watch.set(sink)
    try:
        yield
    finally:
        _watch.reset(token)


async def heard(part: StreamPart) -> None:
    """One part arrived. Narration only: a sink that fails costs a reading, never the call."""
    for sink in (_sink.get(), _watch.get()):
        if sink is None:
            continue
        try:
            await sink(part)
        except Exception:  # noqa: BLE001 - narration must never break the call it reads
            log.debug("llm.live_sink_failed", exc_info=True)
