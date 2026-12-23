"""The reasoning level a task runs at ON a given engine, separate from its Standard pick.

While Flash-Next serves, every local call is remapped onto it and, by default, carries the
effort its Standard pick would have (FLASH_NEXT_ENGINE_PLAN §4c) — a level chosen for gpt-oss
or Grok. The owner sets Flash-Next's own levels here, per task and per tier (the settings
screen's role groups), in `app.llm_engine_effort` rather than in `llm_task_overrides`, so no
write to one can disturb the other and switching back to Standard restores every pick as it was.

Resolution on an engine: ONE level for every task (`level_on`), the owner's pick or, unset, the
model's own default. The per-task and per-tier rows are no longer read: the engine's model is
fast enough that its recommended level suits every task, and a lighter one only bought a worse
title or click (owner, 2026-12-23). A per-call `effort_override` (an agent turn's picked level,
GrowBot's dial) is applied by the router AFTER this and still wins.

The same card holds one more per-engine choice: whether the engine's model is shown its own
earlier thinking on each step (`EngineEfforts.replays`). It rides this cache so the router
reads both with one load.

Pure data and a cache; the SQL lives in `settings_store` (RLS-scoped, like every other read
the router makes).
"""

import time
import weakref
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Literal

from jbrain.llm import engine as engines
from jbrain.llm import local_catalog

Scope = Literal["task", "tier"]
SCOPES: tuple[Scope, ...] = ("task", "tier")

# Every level any engine may honor, in the order the screen offers them. The DB CHECK is this
# same set; which subset an engine takes comes from its model (`levels_for`).
ALL_LEVELS: tuple[str, ...] = ("none", "low", "medium", "high")

RowKey = tuple[str, str, str]  # (engine, scope, key)

# The tier-scoped row that holds an engine's one level. A row rather than a settings key, so it
# rides the same table, firewall and cache as every level before it, with no migration.
ONE_LEVEL_KEY = "all"


def levels_for(engine: engines.Engine) -> tuple[str, ...]:
    """The levels `engine`'s sole model honors, or () for an engine with no sole model or no
    thinking channel (Standard serves a roster, so a level cannot mean one thing there).

    Read off the catalog so the choices cannot drift from what the adapter sends: the keys of
    `thinking_effort_map` are the levels a hybrid's template is given, and "none" is real only
    on a hybrid, where it turns thinking off through the toggle."""
    model = local_catalog.sole_model(engine)
    if model is None or not model.supports_reasoning:
        return ()
    honored = set(model.thinking_effort_map)
    if model.hybrid_thinking:
        honored.add("none")
    return tuple(level for level in ALL_LEVELS if level in honored)


def model_default(engine: engines.Engine) -> str | None:
    """The level, in OUR terms, `engine`'s sole model runs at when a call sends no level — what
    an unset task really gets. The template's own default (`template_default_effort`) mapped
    back through `thinking_effort_map`: Qwen3.8's `xhigh` reads as our `high`. None when the
    catalog does not say, or the default has no level of ours."""
    model = local_catalog.sole_model(engine)
    if model is None or not model.template_default_effort:
        return None
    ours = [k for k, v in model.thinking_effort_map.items() if v == model.template_default_effort]
    return ours[0] if ours else None


def replay_supported(engine: engines.Engine) -> bool:
    """Whether `engine`'s sole model can be shown its own earlier thinking: its chat template
    renders a replayed trace (`LocalModel.preserves_reasoning`). Whether it IS shown is the
    owner's toggle on top (`EngineEfforts.replays`)."""
    model = local_catalog.sole_model(engine)
    return model is not None and model.preserves_reasoning


@dataclass(frozen=True)
class EngineEfforts:
    """Every stored level, keyed (engine, scope, key), and the engines whose owner turned the
    replay of earlier thinking off."""

    rows: Mapping[RowKey, str] = field(default_factory=dict)
    # Stored as the engines turned OFF, so absent means on: the default, and what a box saved
    # before the toggle existed reads with no migration.
    replay_off: frozenset[str] = frozenset()

    def level(self, engine: str, scope: Scope, key: str) -> str | None:
        return self.rows.get((engine, scope, key))

    def replays(self, engine: str) -> bool:
        """Whether the owner lets `engine`'s model see its own earlier thinking: on unless
        turned off. The catalog's template gate still applies on top."""
        return engine not in self.replay_off

    def one(self, engine: str) -> str | None:
        """The owner's one level for every task on `engine`, or None: the model's default."""
        return self.level(engine, "tier", ONE_LEVEL_KEY)


EMPTY = EngineEfforts()


def level_on(efforts: EngineEfforts | None, engine: engines.Engine) -> str | None:
    """The level every call on `engine` carries: the owner's pick, else the model's own default
    put on the wire as a level, so a task that used to run light (a title, a click) thinks as
    the model recommends, and a warm-up renders the same leading tokens as the turn it primes.
    None only for a model with no levels to send. A stored level the model no longer takes (the
    owner switched models) reads as unset."""
    levels = levels_for(engine)
    if not levels:
        return None
    picked = efforts.one(engine) if efforts is not None else None
    return picked if picked in levels else model_default(engine)


# Short for the same reason as the engine read (`engine.ACTIVE_ENGINE_TTL_S`): the worker sees
# an owner's change only through expiry, and a burst of calls should cost one read, not one each.
ENGINE_EFFORT_TTL_S = 5.0

_LIVE: "weakref.WeakSet[EngineEffortCache]" = weakref.WeakSet()


class EngineEffortCache:
    """The stored levels, read through the settings store and trusted for `ttl_s` seconds, so a
    routed call does not hit the database each time. A failed read keeps the last value (EMPTY
    before any read): a settings hiccup must fall back to today's effort, never fail a call."""

    def __init__(
        self,
        load: Callable[[], Awaitable[EngineEfforts]],
        *,
        ttl_s: float = ENGINE_EFFORT_TTL_S,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._load = load
        self._ttl_s = ttl_s
        self._clock = clock
        self._value = EMPTY
        self._read_at: float | None = None
        # Bumped by every invalidate. A read that began before one may have seen the rows
        # before the write, so it must not be stored as fresh — it would hide the owner's
        # change for a whole TTL.
        self._generation = 0
        _LIVE.add(self)

    async def get(self) -> EngineEfforts:
        now = self._clock()
        if self._read_at is None or now - self._read_at >= self._ttl_s:
            started = self._generation
            try:
                value = await self._load()
            except Exception:  # noqa: BLE001 — keep the last value; retry after the TTL
                if started == self._generation:
                    self._read_at = now
                return self._value
            if started != self._generation:
                # Invalidated mid-read: answer this call with what it read, but leave the
                # cache stale so the next call reads again.
                return value
            self._value = value
            self._read_at = now
        return self._value

    def invalidate(self) -> None:
        self._generation += 1
        self._read_at = None


def invalidate_cached() -> None:
    """Expire every in-process cache, so the owner's write is seen by this process's next call
    rather than up to `ENGINE_EFFORT_TTL_S` later. Other processes catch up by expiry."""
    for cache in list(_LIVE):
        cache.invalidate()
