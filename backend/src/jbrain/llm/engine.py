"""Which on-box LLM engine serves local calls: Gufo, the only one left.

There were three (docs/archive/FLASH_NEXT_ENGINE_PLAN.md §4d, docs/plans/GUFO_ENGINE_PLAN.md
§2): the standard llama-swap + llama-server gateway, the Pooled (Flash-Next) llama.cpp build
and Gufo, each in its own compose service. The owner retired all but Gufo (2026-12-21) and the
llama.cpp code went with them (docs/plans/GUFO_ONLY_ENGINE_PLAN.md W2). A stored "standard" or
"flash-next" still reads as Gufo (`parse`), so a box that last ran one needs no migration.

Two settings, never an `.env` flag (the owner has no shell): the DESIRED engine
(`settings_store.LLM_LOCAL_ENGINE_KEY`, read by the update script through `jbrain.cli
local-engine`) and the EFFECTIVE one (`LLM_LOCAL_ENGINE_EFFECTIVE_KEY`), written by whatever
actually starts an engine. Both read and write through `selectable`.
"""

import contextlib
import os
import time
import weakref
from collections.abc import Awaitable, Callable, Iterable, Mapping
from pathlib import Path
from typing import Literal

Engine = Literal["gufo"]

# Which of the two Gufo programs in the engine's image serves (GUFO_ENGINE_PLAN G8): "current",
# the pinned one every box has run, or "next", upstream's main with the same patches, built
# beside it so the two can be compared on the same weights. One runs at a time.
GufoBuild = Literal["current", "next"]
GUFO_BUILDS: tuple[GufoBuild, ...] = ("current", "next")
DEFAULT_GUFO_BUILD: GufoBuild = "current"
GUFO_BINARY: Mapping[GufoBuild, str] = {"current": "gufo", "next": "gufo-next"}
# Written under the models root by deploy/local-engine.sh once the image holds the next build,
# and removed when it does not: the api cannot look inside the engine's image. Its text names
# the source it was built from.
GUFO_NEXT_MARKER = "gufo-next.txt"

# Gufo (GUFO_ENGINE_PLAN): a C++/HIP server for Strix Halo that serves Qwen4 and Flash-Next with
# its own prefix cache and sessions that float, so no call names a slot.
GUFO: Engine = "gufo"
ENGINES: tuple[Engine, ...] = (GUFO,)
DEFAULT_ENGINE: Engine = GUFO

# The engines a switch may start, a setting may hold and the api reports.
SELECTABLE: frozenset[Engine] = frozenset(ENGINES)

# Compose service per engine. It carries the `local-llm` network alias so a client never needs
# to know which is up; the service NAME is what start/stop/logs address.
SERVICE: Mapping[Engine, str] = {GUFO: "gufo"}

# llama-swap config per engine, under the shared models root.
CONFIG_FILE: Mapping[Engine, str] = {GUFO: "llama-swap.gufo.yaml"}


# Docker states in which an engine container holds (or is about to re-take) its memory. The
# one predicate shared — by value — with the supervisor (`gateway.ENGINE_UP_STATES`),
# and deploy/local-engine.sh `_le_running`. `restarting` counts: a
# crash-looping engine re-allocates on every loop, so it is stopped before the other starts.
UP_STATES = frozenset({"running", "paused", "restarting", "removing"})


# What the owner reads for each engine — one spelling for the snapshot, the 409s and the
# switch's box events.
LABEL: Mapping[Engine, str] = {GUFO: "Gufo"}


def holds_memory(state: str) -> bool:
    return state in UP_STATES


def parse(value: object) -> Engine:
    """A stored or supplied engine name as the engine that serves it. Every name reads as Gufo,
    a retired engine's ("standard", "flash-next") and a malformed value alike: a stale setting
    must never leave the box with no engine to start."""
    for engine in ENGINES:
        if value == engine:
            return engine
    return DEFAULT_ENGINE


def selectable(value: object) -> Engine:
    """A stored or supplied engine as one that can run (`parse`)."""
    return parse(value)


def parse_gufo_build(value: object) -> GufoBuild:
    return "next" if value == "next" else DEFAULT_GUFO_BUILD


def gufo_next_source(root: str) -> str | None:
    """What the image's next build was made from, or None when the image does not hold one."""
    try:
        text = (Path(root) / GUFO_NEXT_MARKER).read_text().strip()
    except (OSError, UnicodeDecodeError):
        return None
    return text or None


def served_gufo_build(root: str, chosen: GufoBuild) -> GufoBuild:
    """The build a config may name: the chosen one, unless the image does not hold it. A failed
    build of the next engine must leave the box serving on the current one."""
    return chosen if chosen == DEFAULT_GUFO_BUILD or gufo_next_source(root) else DEFAULT_GUFO_BUILD


def config_path(root: str, engine: Engine) -> str:
    return os.path.join(root, CONFIG_FILE[engine])


def models_for(
    engine: Engine, models: Iterable[Mapping[str, object]]
) -> list[Mapping[str, object]]:
    """The manifest dicts (catalog entries) the given engine serves: never a weights base that
    serves nothing on its own (`LocalModel.serves`)."""
    return [
        m
        for m in models
        if m.get("serves", True) is not False and parse(m.get("engine", GUFO)) == engine
    ]


# How long a read of the engine setting is trusted. Short, because the F2 debug route and the
# F3 switch flip engines on a live api with no restart, and the worker process sees a flip only
# through expiry; long enough that a restore loop or a burst of loads costs one settings read.
ACTIVE_ENGINE_TTL_S = 5.0


class ActiveEngine:
    """The EFFECTIVE engine (the one actually up), read from the settings store and cached for
    `ttl_s` seconds.

    One per process, shared by everything that must agree on which gateway is running —
    residency's admission gate and the code model route. A failed read keeps the last
    known value (the default before any read): a settings hiccup must not flip which engine
    the box believes it is running."""

    def __init__(
        self,
        load: Callable[[], Awaitable[object]],
        *,
        ttl_s: float = ACTIVE_ENGINE_TTL_S,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._load = load
        self._ttl_s = ttl_s
        self._clock = clock
        self._value: Engine = DEFAULT_ENGINE
        self._read_at: float | None = None
        _LIVE.add(self)

    async def get(self) -> Engine:
        now = self._clock()
        if self._read_at is None or now - self._read_at >= self._ttl_s:
            with contextlib.suppress(Exception):
                self._value = selectable(await self._load())
            self._read_at = now
        return self._value

    def last_known(self) -> Engine:
        """The most recent value without a read — for sync code that runs right after an async
        caller refreshed it."""
        return self._value

    def invalidate(self) -> None:
        self._read_at = None


_LIVE: "weakref.WeakSet[ActiveEngine]" = weakref.WeakSet()


def invalidate_cached() -> None:
    """Expire every in-process cache, so a switch made in this process is seen on the next read
    rather than up to `ACTIVE_ENGINE_TTL_S` later. Other processes catch up by expiry."""
    for cache in list(_LIVE):
        cache.invalidate()
