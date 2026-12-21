"""What Gufo keeps of each call: on disk, only the prefixes the warm keeper primes; in its
sessions, the owner's conversations ahead of automated work.

With its RAM cache off (owner, 2026-12-21), Gufo holds a conversation in two places: the live
state its session keeps between turns, and the disk tier. The owner wanted the disk to hold
prefixes, as the pooled engine's prefix store did, and not conversations, so a request writes
its checkpoints to disk only inside `priming()`: the keeper's persona primes, whose whole prompt
is a persona's prefix. Every other request says `cache_persist: false`.

When a request needs room, Gufo reclaims idle sessions' state. Patch 0010's
`cache_sacrificial: true` marks a session to go first, so automated work (scheduled tasks,
background jobs, sub-agents, the keeper's own primes) gives up its state before a chat the owner
is in. What a call is for comes from `model_calls.about`, the scope its work started under.

Both fields are Gufo's alone and sent only to a model that hands out its own sessions; Gufo
ignores neither, and a pinned llama-server model never sees them.
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterator
from contextvars import ContextVar
from typing import Any

from jbrain import model_calls
from jbrain.llm import local_catalog

# Kinds of work whose sessions nothing continues once they end, whatever their activity.
SACRIFICIAL_KINDS = frozenset({"Sub-agent"})

_priming: ContextVar[bool] = ContextVar("jbrain_llm_gufo_priming", default=False)


@contextlib.contextmanager
def priming() -> Iterator[None]:
    """Around a keeper prime: its checkpoints go to the disk tier, its session goes first."""
    token = _priming.set(True)
    try:
        yield
    finally:
        _priming.reset(token)


def sacrificial(about: model_calls.About) -> bool:
    """Whether a call made under `about` may lose its session state before any other: anything
    but a chat, a game or a Coder session the owner works in. A call under no scope is
    background work by elimination: every owner-facing surface names itself."""
    if _priming.get():
        return True
    return about.activity in ("", model_calls.JOBS) or about.kind in SACRIFICIAL_KINDS


def apply(payload: dict[str, Any]) -> None:
    """Put this call's cache policy on a request bound for a self-caching (Gufo) model."""
    if local_catalog.pins_slots(str(payload.get("model", ""))):
        return
    payload["cache_persist"] = _priming.get()
    if sacrificial(model_calls.current()):
        payload["cache_sacrificial"] = True
