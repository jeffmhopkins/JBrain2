"""Which calls Gufo may keep in its prompt cache.

Gufo keeps every finished call twice: its session's live state stays in the shared K/V pool
until a request needs the room, and its checkpoints stay in the RAM cache. A one-off (a
title, an inbox triage label, an image read) is never continued, yet it pushed a chat's warm
state out of both tiers just as a chat turn would (owner, 2026-12-20: "reserve which one
leaves first"). Gufo has no pin or priority, but it takes `cache_capture: false` per request:
reuse a matching checkpoint, keep nothing new.

Sent on every one-off, that would also stop the role's shared prefix (its system prompt and
schema) from ever being cached, so the first call of each prefix captures as usual, and so does
one every `RECAPTURE_S` after it, which keeps the prefix in the cache while the cache still
drops the rest (the same ten minutes the keeper reprimes jerv's prefix on, `warm_keeper`).
That capture keeps its own tail too, one call's worth per prefix per window.

A context variable and not a keyword, for `live`'s reason: every scripted test client
implements `complete` and `converse` without it. Streamed calls are chats and agent loops,
whose next turn continues them, so they are never scoped.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import time
from collections.abc import Callable, Iterator, Sequence
from contextvars import ContextVar
from typing import Any, Final

from jbrain.llm import local_catalog
from jbrain.llm.slot_roles import SlotRole
from jbrain.llm.types import LlmTool

# Roles whose calls nothing ever continues.
THROWAWAY_ROLES: Final = frozenset({SlotRole.SMALL})

RECAPTURE_S: Final = 600.0

# Prefixes remembered at once: a handful of one-off prompts exist, so this only bounds a leak.
_MAX_PREFIXES: Final = 256

_capture: ContextVar[bool | None] = ContextVar("jbrain_llm_cache_capture", default=None)


def prefix_key(
    model: str,
    system: str,
    tools: Sequence[LlmTool] = (),
    json_schema: dict[str, Any] | None = None,
) -> str:
    """What a checkpoint of the call's start depends on (Gufo's "what breaks reuse"): the
    model, the system prompt, the tools and the response schema."""
    h = hashlib.sha256()
    for part in (
        model,
        system,
        json.dumps([[t.name, t.description, t.input_schema] for t in tools], sort_keys=True),
        json.dumps(json_schema, sort_keys=True),
    ):
        h.update(part.encode())
        h.update(b"\0")
    return h.hexdigest()


class CaptureGate:
    """Decides, per call, whether a one-off on a self-caching engine keeps its state."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._captured: dict[str, float] = {}

    def capture(self, key: str) -> bool:
        now = self._clock()
        last = self._captured.get(key)
        if last is not None and now - last < RECAPTURE_S:
            return False
        if len(self._captured) >= _MAX_PREFIXES:
            self._captured.pop(min(self._captured, key=self._captured.__getitem__))
        self._captured[key] = now
        return True

    def decide(
        self,
        role: SlotRole,
        provider: str,
        model: str,
        *,
        system: str,
        tools: Sequence[LlmTool] = (),
        json_schema: dict[str, Any] | None = None,
    ) -> bool | None:
        """Once per call, before its first send: False for a one-off on Gufo past its prefix's
        capture, None (leave the request as it was) for every other call. A re-ask of the same
        call reuses the answer rather than asking again, so it is never counted as a capture."""
        if (
            role not in THROWAWAY_ROLES
            or provider != local_catalog.LOCAL_PROVIDER
            or local_catalog.pins_slots(model)
        ):
            return None
        return None if self.capture(prefix_key(model, system, tools, json_schema)) else False


@contextlib.contextmanager
def scoped(capture: bool | None) -> Iterator[None]:
    """Around each send of one call, with the call's `decide`."""
    token = _capture.set(capture)
    try:
        yield
    finally:
        _capture.reset(token)


def apply(payload: dict[str, Any]) -> None:
    """Put the scope's choice on the wire. Only False is sent: capturing is Gufo's default."""
    if _capture.get() is False:
        payload["cache_capture"] = False
