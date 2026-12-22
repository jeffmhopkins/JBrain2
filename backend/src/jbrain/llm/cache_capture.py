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

Such a call still takes a session while it runs, so under pressure it can still push an
idle conversation out; what it no longer does is stay behind afterwards.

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
    reasoning_effort: str | None = None,
) -> str:
    """What a checkpoint of the call's start depends on (Gufo's "what breaks reuse"): the
    model, the system prompt, the tools, the response schema and the reasoning effort, which
    the template renders into the prompt."""
    h = hashlib.sha256()
    for part in (
        model,
        system,
        json.dumps([[t.name, t.description, t.input_schema] for t in tools], sort_keys=True),
        json.dumps(json_schema, sort_keys=True),
        reasoning_effort or "",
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

    def forget(self, key: str) -> None:
        self._captured.pop(key, None)

    @contextlib.contextmanager
    def scoped(
        self,
        role: SlotRole,
        provider: str,
        model: str,
        *,
        system: str,
        tools: Sequence[LlmTool] = (),
        json_schema: dict[str, Any] | None = None,
        reasoning_effort: str | None = None,
    ) -> Iterator[None]:
        """Around one send: a one-off on Gufo past its prefix's capture goes without capture;
        every other call is left as it was. A capturing send that fails gives its window back,
        or the prefix would go uncached for a whole window behind a call that never landed."""
        if (
            role not in THROWAWAY_ROLES
            or provider != local_catalog.LOCAL_PROVIDER
            or not local_catalog.self_caches(model)
        ):
            yield
            return
        key = prefix_key(model, system, tools, json_schema, reasoning_effort)
        keep = self.capture(key)
        token = _capture.set(None if keep else False)
        try:
            yield
        except BaseException:
            if keep:
                self.forget(key)
            raise
        finally:
            _capture.reset(token)


def apply(payload: dict[str, Any]) -> None:
    """Put the scope's choice on the wire. Only False is sent: capturing is Gufo's default."""
    if _capture.get() is False:
        payload["cache_capture"] = False
