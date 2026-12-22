"""Which on-box LLM engine serves local calls: Gufo, the only one left.

There were three (docs/plans/FLASH_NEXT_ENGINE_PLAN.md §4d, docs/plans/GUFO_ENGINE_PLAN.md
§2): the standard llama-swap + llama-server gateway, the Pooled (Flash-Next) llama.cpp build
and Gufo, each in its own compose service. The owner retired all but Gufo (2026-12-21), so
`SELECTABLE` holds Gufo alone. The two retired names stay in `ENGINES` only so a stale stored
value, a catalog entry that is a weights base and never serves (`qwen4-35b-a3b-q8e`), and the
llama.cpp code Wave 2 deletes still parse; nothing starts, lists, offers or routes to them.

Two settings, never an `.env` flag (the owner has no shell): the DESIRED engine
(`settings_store.LLM_LOCAL_ENGINE_KEY`, read by the update script through `jbrain.cli
local-engine`) and the EFFECTIVE one (`LLM_LOCAL_ENGINE_EFFECTIVE_KEY`), written by whatever
actually starts an engine. Both read and write through `selectable`, so a box that stored a
retired engine reads Gufo without a migration.
"""

import contextlib
import os
import time
import weakref
from collections.abc import Awaitable, Callable, Iterable, Mapping
from typing import Literal

Engine = Literal["standard", "flash-next", "gufo"]

STANDARD: Engine = "standard"
FLASH_NEXT: Engine = "flash-next"
# Gufo (GUFO_ENGINE_PLAN): a C++/HIP server for Strix Halo that serves Qwen4 with its own
# prefix cache and no slot pinning, so pinning and slot work are gated off for its entries
# (`LocalModel.pins_slots`).
GUFO: Engine = "gufo"
ENGINES: tuple[Engine, ...] = (STANDARD, FLASH_NEXT, GUFO)
DEFAULT_ENGINE: Engine = GUFO

# The engines a switch may start, a setting may hold and the api reports. Gufo alone (owner,
# 2026-12-21): the standard gateway and the Pooled engine are retired.
SELECTABLE: frozenset[Engine] = frozenset({GUFO})

# Compose service per engine. Each carries the `local-llm` network alias so a client never
# needs to know which is up; the service NAME is what start/stop/logs address.
SERVICE: Mapping[Engine, str] = {STANDARD: "local-llm", FLASH_NEXT: "flash-next", GUFO: "gufo"}

# llama-swap config per engine, under the shared models root. Separate files so the standard
# gateway never renders (and tries to load) a model its build cannot serve, and vice versa.
CONFIG_FILE: Mapping[Engine, str] = {
    STANDARD: "llama-swap.yaml",
    FLASH_NEXT: "llama-swap.flash-next.yaml",
    GUFO: "llama-swap.gufo.yaml",
}


# Docker states in which an engine container holds (or is about to re-take) its memory. The
# one predicate shared — by value — with the supervisor (`gateway.ENGINE_UP_STATES`),
# deploy/local-engine.sh `_le_running` and the perplexity job. `restarting` counts: a
# crash-looping engine re-allocates on every loop, so it is stopped before the other starts.
UP_STATES = frozenset({"running", "paused", "restarting", "removing"})


# The engines whose prompt cache reaches the SSD. Gufo's disk tier stays off until a request
# can opt out of it (GUFO_ENGINE_PLAN G4): it would persist firewalled-domain chats too.
DISK_CACHE: frozenset[Engine] = frozenset({STANDARD, FLASH_NEXT})


# What the owner reads for each engine — one spelling for the snapshot, the 409s and the
# switch's box events.
LABEL: Mapping[Engine, str] = {STANDARD: "Standard", FLASH_NEXT: "Pooled", GUFO: "Gufo"}


def blocked_reason(own: Engine, active: Engine) -> str | None:
    """Why a model of engine `own` cannot be loaded while `active` serves, or None when it
    can. The one text the settings snapshot's `blocked_reason`, the load route's 409 and
    residency's refusal all carry, so the PWA never shows a bare status code."""
    if own == active:
        return None
    return f"Runs on the {LABEL[own]} engine — switch engines to load it"


def holds_memory(state: str) -> bool:
    return state in UP_STATES


def parse(value: object) -> Engine:
    """A stored or supplied engine name, falling back to the default for anything unknown —
    a malformed setting must never leave the box with no engine to start."""
    for engine in ENGINES:
        if value == engine:
            return engine
    return DEFAULT_ENGINE


def selectable(value: object) -> Engine:
    """A stored or supplied engine as one that can run: a retired engine's name, like anything
    unknown, reads as the default, so a box that last ran a retired engine comes back on Gufo."""
    engine = parse(value)
    return engine if engine in SELECTABLE else DEFAULT_ENGINE


def config_path(root: str, engine: Engine) -> str:
    return os.path.join(root, CONFIG_FILE[engine])


def models_for(
    engine: Engine, models: Iterable[Mapping[str, object]]
) -> list[Mapping[str, object]]:
    """The manifest dicts (catalog entries) the given engine serves. An entry without an
    `engine` key predates the field and belongs to the standard gateway."""
    return [m for m in models if parse(m.get("engine", STANDARD)) == engine]


# How long a read of the engine setting is trusted. Short, because the F2 debug route and the
# F3 switch flip engines on a live api with no restart, and the worker process sees a flip only
# through expiry; long enough that a restore loop or a burst of loads costs one settings read.
ACTIVE_ENGINE_TTL_S = 5.0


class ActiveEngine:
    """The EFFECTIVE engine (the one actually up), read from the settings store and cached for
    `ttl_s` seconds.

    One per process, shared by everything that must agree on which gateway is running —
    residency's admission gate, the kv-prefix store's launch-line resolution and the jcode
    proxy's model list. A failed read keeps the last known value (the default before any
    read): a settings hiccup must not flip which engine the box believes it is running."""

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
