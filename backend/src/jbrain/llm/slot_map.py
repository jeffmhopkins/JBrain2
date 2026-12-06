"""Which slot of a pooled engine holds what, and where the next call goes.

The warm slot pool (docs/plans/WARM_SLOT_POOL_PLAN.md, owner 2026-12-06). The pooled engine
serves `KvPool.n_slots` slots over one shared KV pool, and no role owns a slot id: each slot is

- **free**: nothing this process needs (erased, never used, or content nobody claims),
- **warm**: a role's bare prefix (or, for a role without a stable one, its last one-shot),
  ready for that role's next call,
- **conversation**: one conversation key's live context, with its role and last use.

Placing a call for role R and key K, in order (`SlotMap.place`):

1. a slot already holding K's conversation takes it;
2. else an idle warm slot of R: a keyed call claims it as K's conversation, and a stable-prefix
   R is due a re-warm in another slot; a keyless call just runs there;
3. else an idle free slot, known-empty ones first;
4. else the oldest idle conversation slot is reclaimed (its holder saves it first when dirty);
5. else every slot is busy: the caller waits (`None`).

This generalises the chat pair (owner, 2026-10-06), which did exactly this for jerv with two
fixed slots. When the pool guard needs cells it frees idle slots in `eviction_order`: free
slots that still hold something, conversations oldest-first by last use, then warm slots by
role `eviction_rank`. Busy (claimed) slots are never offered.

The map lives in the api's disk store (`KvPrefixStore`), the only placer: the worker asks it
over the internal network (`jbrain.llm.slot_broker`). It is RAM only; after an api restart
every slot reads free with unknown content. The guard frees such a slot first when it needs
cells, and a call placed there overwrites it, but the keeper's background re-warms never pick
or erase one (it may hold a conversation from before the restart) — the conversation files
are what bring a chat's context back.

Pure and synchronous: every method runs to completion on the event loop, so a decision is
never interleaved with another.
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Final, Literal, Protocol

from jbrain.llm.slot_roles import KvPool, SlotRole

# A claim nothing released (a worker that died mid-call, a lost release) stops counting after
# this. Long, because a brokered worker call holds its claim for the whole generation; a claim
# released in a `finally` never needs it.
CLAIM_TTL_S: Final = 900.0

# A conversation slot idle this long is saved (when dirty) and freed by the keeper's tick. The
# owner's setting (`settings_store.LLM_SLOT_IDLE_TIMEOUT_MIN_KEY`) overrides it.
DEFAULT_IDLE_TIMEOUT_S: Final = 12 * 3600.0


class SlotState(StrEnum):
    FREE = "free"
    WARM = "warm"
    CONVERSATION = "conversation"


@dataclass
class SlotEntry:
    state: SlotState = SlotState.FREE
    role: SlotRole | None = None
    key: str | None = None
    # Warm: the prefix fingerprint it holds (None: unknown). A fresh conversation: the warm
    # prefix it was claimed holding, until its first turn.
    fingerprint: str | None = None
    # Known to hold nothing. A free slot that is not empty holds content nobody claims.
    empty: bool = False
    # What the slot holds is not known to this process at all: every slot after an api
    # restart (the engine may still hold a live conversation there), until a call, a restore,
    # a prime or an erase tells it. The keeper's background work never erases such a slot.
    unknown: bool = True
    # A conversation claimed and not yet used by a turn of its key: what the slot holds is
    # still what it held before (`fingerprint`, or stale content when `prior_stale`).
    fresh: bool = False
    prior_stale: bool = False
    last_used: float = 0.0
    used_at: float | None = None
    claims: int = 0
    claimed_at: float = 0.0
    # The keeper is re-warming, priming or releasing it: never placed into, never
    # re-targeted. `tending_for` is the role a re-warm is putting there.
    tending: bool = False
    tending_for: SlotRole | None = None

    def claimed(self, now: float) -> bool:
        return self.claims > 0 and now - self.claimed_at < CLAIM_TTL_S

    def idle(self, now: float) -> bool:
        return not self.claimed(now) and not self.tending


PlacedFrom = Literal["held", "warm", "free", "reclaimed"]


@dataclass(frozen=True)
class Placement:
    slot: int
    came_from: PlacedFrom
    # A stable-prefix role's warm slot became a conversation: that role is due a re-warm.
    rewarm: bool = False
    # The conversation a reclaimed slot held (rule 4), for its holder to save.
    reclaimed_key: str | None = None


@dataclass(frozen=True)
class SlotView:
    """What a pool guard needs from the map for one decision: the order to free idle slots in,
    each slot's cap (its occupant role's), and its role for the log. Plain data, so the worker
    can receive it from the api with a placement."""

    order: tuple[int, ...]
    caps: Mapping[int, int]
    roles: Mapping[int, str]

    def to_json(self) -> dict[str, object]:
        return {
            "order": list(self.order),
            "caps": {str(k): v for k, v in self.caps.items()},
            "roles": {str(k): v for k, v in self.roles.items()},
        }

    @classmethod
    def from_json(cls, raw: object) -> SlotView | None:
        if not isinstance(raw, Mapping):
            return None
        order, caps, roles = raw.get("order"), raw.get("caps"), raw.get("roles")
        if not isinstance(order, list) or not isinstance(caps, Mapping):
            return None
        try:
            return cls(
                order=tuple(int(s) for s in order),
                caps={int(k): int(v) for k, v in caps.items()},
                roles={int(k): str(v) for k, v in (roles or {}).items()}
                if isinstance(roles, Mapping)
                else {},
            )
        except (TypeError, ValueError):
            return None


class SlotPlacer(Protocol):
    """Where a router gets its slot: the api's store directly, the worker's over the broker.
    `place` returns None to send the call unpinned (no pool, or the placer is unreachable) and
    raises `KvPoolBusyError` when every slot stayed busy past `wait_s`."""

    async def place(
        self, served_model: str, role: SlotRole, key: str | None, *, wait_s: float
    ) -> int | None: ...

    async def release(self, served_model: str, slot: int) -> None: ...


class SlotMap:
    def __init__(self, pool: KvPool) -> None:
        self.pool = pool
        self.entries = [SlotEntry() for _ in range(pool.n_slots)]

    # ---- placement ---------------------------------------------------------------------

    def place(self, role: SlotRole, key: str | None, now: float) -> Placement | None:
        """Choose and claim a slot for a call (rules 1-5 in the module docstring)."""
        if key is not None:
            held = self._holding(key)
            if held is not None:
                entry = self.entries[held]
                entry.role = role
                self._claim(entry, now)
                return Placement(held, "held")
        stable = self.pool.stable(role)
        warm = self._idle_warm(role, now)
        if warm is not None:
            entry = self.entries[warm]
            if key is not None:
                self._to_conversation(entry, role, key, prior_fp=entry.fingerprint, stale=False)
            self._claim(entry, now)
            return Placement(warm, "warm", rewarm=key is not None and stable)
        came_from: PlacedFrom = "free"
        reclaimed_key: str | None = None
        slot = self._idle_free(now)
        if slot is None:
            slot = self._oldest_idle_conversation(now)
            if slot is None:
                return None
            came_from = "reclaimed"
            reclaimed_key = self.entries[slot].key
        entry = self.entries[slot]
        stale = not entry.empty or came_from == "reclaimed"
        if key is not None:
            self._to_conversation(entry, role, key, prior_fp=None, stale=stale)
        elif self.warm_slot(role) is None:
            # A keyless call of a role with no warm slot leaves its prompt here: the role's
            # next one-shot reuses it.
            self._reset(entry, SlotState.WARM, role)
            entry.empty = False
        else:
            self._reset(entry, SlotState.FREE, role)
            entry.empty = False
        self._claim(entry, now)
        return Placement(slot, came_from, rewarm=False, reclaimed_key=reclaimed_key)

    def claim_exact(self, slot: int, now: float) -> None:
        """A call pinned to a slot it did not get from `place` (the keeper's prime)."""
        self._claim(self.entries[slot], now)

    def release(self, slot: int, now: float) -> None:
        entry = self.entries[slot]
        entry.claims = max(0, entry.claims - 1)
        entry.last_used = now
        entry.used_at = time.time()

    def _claim(self, entry: SlotEntry, now: float) -> None:
        # The call overwrites whatever was there: from here on this process knows the slot.
        entry.unknown = False
        entry.claims = (entry.claims if entry.claimed(now) else 0) + 1
        entry.claimed_at = now
        entry.last_used = now
        entry.used_at = time.time()

    def _holding(self, key: str) -> int | None:
        return next(
            (
                i
                for i, e in enumerate(self.entries)
                if e.state is SlotState.CONVERSATION and e.key == key
            ),
            None,
        )

    def _idle_warm(self, role: SlotRole, now: float) -> int | None:
        return next(
            (
                i
                for i, e in enumerate(self.entries)
                if e.state is SlotState.WARM and e.role is role and e.idle(now)
            ),
            None,
        )

    def _idle_free(self, now: float, *, known_only: bool = False) -> int | None:
        free = [
            i
            for i, e in enumerate(self.entries)
            if e.state is SlotState.FREE and e.idle(now) and not (known_only and e.unknown)
        ]
        # Known-empty first: a restore into one needs no erase, and nothing is lost. Content
        # nobody knows goes last: it may be a conversation from before an api restart.
        return min(
            free,
            key=lambda i: (not self.entries[i].empty, self.entries[i].unknown, i),
            default=None,
        )

    def _oldest_idle_conversation(self, now: float) -> int | None:
        idle = [
            i
            for i, e in enumerate(self.entries)
            if e.state is SlotState.CONVERSATION and e.idle(now)
        ]
        return min(idle, key=lambda i: self.entries[i].last_used, default=None)

    @staticmethod
    def _reset(entry: SlotEntry, state: SlotState, role: SlotRole | None) -> None:
        entry.state = state
        entry.role = role
        entry.key = None
        entry.fingerprint = None
        entry.fresh = False
        entry.prior_stale = False

    @staticmethod
    def _to_conversation(
        entry: SlotEntry, role: SlotRole, key: str, *, prior_fp: str | None, stale: bool
    ) -> None:
        entry.state = SlotState.CONVERSATION
        entry.role = role
        entry.key = key
        entry.fingerprint = prior_fp
        entry.fresh = True
        entry.prior_stale = stale

    # ---- what happened to a slot --------------------------------------------------------

    def note_turn(self, slot: int, key: str | None, fingerprint: str | None, now: float) -> None:
        """A request ran in `slot`. A keyed one makes the slot its conversation's for real; a
        keyless one in a warm slot leaves that identity's prefix there."""
        entry = self.entries[slot]
        entry.empty = False
        entry.unknown = False
        entry.last_used = now
        entry.used_at = time.time()
        if entry.state is SlotState.CONVERSATION and key is not None and entry.key == key:
            entry.fresh = False
            entry.prior_stale = False
            entry.fingerprint = None
        elif entry.state is SlotState.WARM and key is None:
            entry.fingerprint = fingerprint

    def note_prefix(self, slot: int, role: SlotRole | None, fingerprint: str | None) -> None:
        """A prefix was restored or primed into `slot`. A claimed conversation keeps its claim
        and now holds that prefix; anything else becomes `role`'s warm slot, and any other
        warm slot of that role goes back to free, so a role keeps one."""
        entry = self.entries[slot]
        entry.empty = False
        entry.unknown = False
        if entry.state is SlotState.CONVERSATION:
            entry.fingerprint = fingerprint
            entry.prior_stale = False
            return
        if role is None:
            self._reset(entry, SlotState.FREE, None)
            return
        for other, e in enumerate(self.entries):
            if other != slot and e.state is SlotState.WARM and e.role is role and not e.claims:
                self._reset(e, SlotState.FREE, role)
        self._reset(entry, SlotState.WARM, role)
        entry.fingerprint = fingerprint

    def note_content_unknown(self, slot: int) -> None:
        """What the slot holds is no longer known (a failed or partial restore)."""
        entry = self.entries[slot]
        entry.empty = False
        if entry.state is SlotState.CONVERSATION and entry.fresh:
            entry.prior_stale = True
        elif entry.state is SlotState.WARM:
            entry.fingerprint = None
        elif entry.state is SlotState.FREE and not entry.claims:
            entry.unknown = True

    def note_read_empty(self, slot: int) -> None:
        """A `/slots` read shows the slot idle and holding nothing: a slot of unknown content
        (an api restart) is known-empty after all, and background work may use it."""
        entry = self.entries[slot]
        if entry.state is SlotState.FREE and entry.unknown and not entry.claims:
            entry.unknown = False
            entry.empty = True

    def note_erased(self, slot: int) -> None:
        """The slot was erased. A call claiming it keeps its claim and its conversation (a
        restore erases the slot it is about to fill); otherwise the slot is free."""
        entry = self.entries[slot]
        entry.empty = True
        entry.unknown = False
        if entry.claims:
            entry.prior_stale = False
            if entry.state is SlotState.CONVERSATION:
                entry.fingerprint = None
            return
        self._reset(entry, SlotState.FREE, None)

    def note_reloaded(self) -> None:
        """The model was reloaded: every slot is empty. Claims stay until their calls end."""
        for entry in self.entries:
            entry.unknown = False
            if entry.claims:
                entry.empty = True
                entry.prior_stale = False
                continue
            self._reset(entry, SlotState.FREE, None)
            entry.empty = True

    def release_warm(self, slot: int, fingerprint: str | None) -> None:
        """The keeper primed another persona's prefix into `slot` only to save it: free it,
        unless something claimed the slot since."""
        entry = self.entries[slot]
        if entry.state is SlotState.WARM and entry.fingerprint == fingerprint and not entry.claims:
            self._reset(entry, SlotState.FREE, None)

    def free_slot(self, slot: int) -> None:
        """The slot's content was handed back (saved and erased, or given up on)."""
        self._reset(self.entries[slot], SlotState.FREE, None)

    # ---- reads -------------------------------------------------------------------------

    def warm_slot(self, role: SlotRole) -> int | None:
        """`role`'s warm slot, the one with a known prefix first."""
        warm = [
            i for i, e in enumerate(self.entries) if e.state is SlotState.WARM and e.role is role
        ]
        return min(warm, key=lambda i: (self.entries[i].fingerprint is None, i), default=None)

    def slots_of(self, role: SlotRole) -> list[int]:
        return [i for i, e in enumerate(self.entries) if e.role is role]

    def rewarm_due(self, role: SlotRole) -> bool:
        """A stable-prefix role with no warm slot, and none being tended."""
        if not self.pool.stable(role):
            return False
        return self.warm_slot(role) is None and not any(
            e.tending and e.tending_for is role for e in self.entries
        )

    def rewarm_target(self, now: float) -> int | None:
        """Where a re-warm or a prime goes: an idle free slot whose content is known, else the
        oldest idle conversation slot (whose holder saves it first). Never a slot of unknown
        content: background work does not guess what a slot from before a restart holds."""
        free = self._idle_free(now, known_only=True)
        return free if free is not None else self._oldest_idle_conversation(now)

    def free_target(self, now: float) -> int | None:
        """Where a keyless direct request would land now: an idle free slot, unknown content
        last (it is a real request, which overwrites whatever is there anyway)."""
        return self._idle_free(now)

    def begin_tending(self, slot: int, role: SlotRole | None = None) -> None:
        entry = self.entries[slot]
        entry.tending = True
        entry.tending_for = role

    def end_tending(self, slot: int) -> None:
        entry = self.entries[slot]
        entry.tending = False
        entry.tending_for = None

    def idle_conversations(self, timeout_s: float, now: float) -> list[int]:
        """Conversation slots idle past `timeout_s`, oldest first."""
        idle = [
            i
            for i, e in enumerate(self.entries)
            if e.state is SlotState.CONVERSATION and e.idle(now) and now - e.last_used > timeout_s
        ]
        return sorted(idle, key=lambda i: self.entries[i].last_used)

    def scratch_slots(self, n: int, now: float) -> list[int]:
        """`n` slots a probe may overwrite: idle free ones, then the oldest idle conversations.
        Never a warm slot."""
        free = sorted(
            (i for i, e in enumerate(self.entries) if e.state is SlotState.FREE and e.idle(now)),
            key=lambda i: (not self.entries[i].empty, i),
        )
        conversations = sorted(
            (
                i
                for i, e in enumerate(self.entries)
                if e.state is SlotState.CONVERSATION and e.idle(now)
            ),
            key=lambda i: self.entries[i].last_used,
        )
        return (free + conversations)[:n]

    def eviction_order(self, now: float) -> list[int]:
        """Idle slots in the order the pool guard frees them: free slots still holding
        something, conversations oldest-first by last use, then warm slots by role rank."""
        idle = [i for i, e in enumerate(self.entries) if e.idle(now)]

        def rank(i: int) -> tuple[int, float]:
            e = self.entries[i]
            if e.state is SlotState.FREE:
                return (0, e.last_used)
            if e.state is SlotState.CONVERSATION:
                return (1, e.last_used)
            return (2, self.pool.reservation(e.role).eviction_rank if e.role else -1)

        return sorted(idle, key=rank)

    def cap_of(self, slot: int) -> int:
        role = self.entries[slot].role
        return self.pool.max_cap if role is None else self.pool.cap(role)

    def view(self, now: float) -> SlotView:
        return SlotView(
            order=tuple(self.eviction_order(now)),
            caps={i: self.cap_of(i) for i in range(len(self.entries))},
            roles={i: e.role.value for i, e in enumerate(self.entries) if e.role is not None},
        )

    def replaceable(self, slot: int, fingerprint: str | None, *, background: bool) -> bool:
        """Whether an OCCUPIED slot may be erased so `fingerprint`'s prefix is restored over it:
        its content is not anything a caller still wants. Free content nobody claims, and a
        conversation claimed over stale content, always are. A warm prefix (or a conversation
        claimed from one and not yet used) only for a turn of ANOTHER known identity, whose
        prompt diverges at its first token and would overwrite it anyway — never for the
        keeper's background re-warm. A conversation that has run is never replaced."""
        entry = self.entries[slot]
        if entry.state is SlotState.FREE:
            # Unknown content (before an api restart) only for a turn about to run there,
            # whose own prompt overwrites it anyway.
            return not entry.empty and not (background and entry.unknown)
        if entry.state is SlotState.CONVERSATION and not entry.fresh:
            return False
        if entry.state is SlotState.CONVERSATION and entry.prior_stale:
            return True
        return (
            not background
            and fingerprint is not None
            and entry.fingerprint is not None
            and entry.fingerprint != fingerprint
        )
