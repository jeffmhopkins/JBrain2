"""What the composer's Context sheet shows: every slot of the engine's shared KV pool with its
live fill, which of them hold the open chat, each slot's last trip to or from disk, and every
prompt cache saved on the SSD named by the chat it belongs to.

Assembled from four live sources, each read best-effort so one that is down blanks its part of
the sheet rather than the sheet: llama-server's `/slots` (fill and busy), the api's disk store
(the chat pair's holders, the disk events, the file listing), this process's slot holder record
(`slot_usage.holder_of`), and the owner's own sessions (titles and turn counts, matched to a
conversation file by hashing each session id the way the store does).
"""

import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any

import structlog
from pydantic import BaseModel

from jbrain.agent.history_replay import EXACT_OVERHEAD_TOKENS, compact_levels
from jbrain.agent.session import AgentSessionInfo
from jbrain.agent.slot_usage import holder_of
from jbrain.llm import engine as engines
from jbrain.llm import kv_conversation, local_catalog
from jbrain.llm.kv_prefix import KvPrefixStore
from jbrain.llm.slot_roles import KvPool, SlotRole

log = structlog.get_logger()


class SlotDiskOut(BaseModel):
    # "restored": the slot was loaded from a file. "saved": a file was written from it.
    kind: str
    at: float | None = None
    tokens: int | None = None


class ContextSlotOut(BaseModel):
    slot: int
    role: str
    label: str
    cap: int
    # Tokens the slot holds now (llama-server's cached prompt), or null when `/slots` is down.
    used: int | None = None
    busy: bool = False
    # For a chat pair slot: what it holds ("recent_conversation", "warm_prefix", ...).
    holds: str | None = None
    # The slot holds the open chat: its last turn in this slot was the chat's, and it is not empty.
    mine: bool = False
    disk: SlotDiskOut | None = None


class ContextPoolOut(BaseModel):
    n_ctx: int
    slots: list[ContextSlotOut]


class ContextModelOut(BaseModel):
    label: str
    engine: str | None = None
    reasoning_effort: str | None = None


class DiskConversationOut(BaseModel):
    title: str
    agent: str | None = None
    turns: int | None = None
    tokens: int | None = None
    bytes: int
    saved_at: float | None = None
    mine: bool = False
    engine: str | None = None


class DiskPrefixOut(BaseModel):
    label: str
    role: str | None = None
    tokens: int | None = None
    bytes: int
    last_used: float
    # What the expanded row shows. The about fields are None for a file saved before the box
    # wrote descriptions, until its prefix is primed again.
    model: str
    engine: str
    retired: bool = False
    checkpoints: bool = False
    slot: int | None = None
    reasoning_effort: str | None = None
    tools: int | None = None
    system_chars: int | None = None
    system_head: str | None = None


class DiskEngineOut(BaseModel):
    # The budget holds per engine, so each gets its own bar; `current` is the one this chat
    # runs on, whose share is the headline.
    engine: str
    bytes: int
    budget_bytes: int
    current: bool = False


class ContextDiskOut(BaseModel):
    total_bytes: int
    budget_bytes: int
    engines: list[DiskEngineOut] = []
    conversations_enabled: bool = True
    conversations: list[DiskConversationOut]
    prefixes: list[DiskPrefixOut]


class CompactionOut(BaseModel):
    """Where this chat stands against its compaction levels (`history_replay.compact_levels`):
    past `suggest` the sheet offers Compact now, past `force` the next turn compacts anyway,
    and either trims to `keep`. `prompt` is the chat slot's fill after its last turn."""

    window: int
    prompt: int
    suggest: int
    force: int
    keep: int


class ContextViewOut(BaseModel):
    model: ContextModelOut | None = None
    pool: ContextPoolOut | None = None
    disk: ContextDiskOut | None = None
    # Local routes only: the cloud path replays against its own fixed budget instead.
    compaction: CompactionOut | None = None


def compaction_view(session: AgentSessionInfo, window: int) -> CompactionOut | None:
    """The chat's own slot fill against the levels for `window`. The interactive figure is the
    chat's own prompt; a plan step or a research child filling another slot is not what
    compaction trims. A chat stored before per-slot fill falls back to its headline."""
    if session.agent != "jerv":
        # Only jerv's history replays (`api/agent.py`), so only its chats compact.
        return None
    levels = compact_levels(window)
    if levels.keep < EXACT_OVERHEAD_TOKENS:
        # A small window (32k, 64k) compacts by the replay budget instead (`advance_floor`),
        # where these levels and Compact now do not apply.
        return None
    fill = session.context_slots.get(SlotRole.INTERACTIVE.value)
    used = fill.get("used") if isinstance(fill, dict) else None
    prompt = used if isinstance(used, int) else (session.context_tokens or 0)
    return CompactionOut(
        window=window,
        prompt=prompt,
        suggest=levels.suggest,
        force=levels.force,
        keep=levels.keep,
    )


SlotsReader = Callable[[str], Awaitable[list[dict[str, Any]]]]


async def pool_view(
    session_id: str,
    served_model: str,
    pool: KvPool,
    read_slots: SlotsReader | None,
    store: KvPrefixStore | None,
) -> ContextPoolOut:
    live: dict[int, dict[str, Any]] = {}
    if read_slots is not None:
        try:
            for s in await read_slots(served_model):
                if isinstance(s, dict) and isinstance(s.get("id"), int):
                    live[s["id"]] = s
        except Exception:  # noqa: BLE001 — a down engine blanks the fill, not the sheet
            log.warning("context_view.slots_unread", model=served_model, exc_info=True)
    holdings = {} if store is None else store.pair_holdings(served_model)
    pair_holders = {} if store is None else store.pair_holders(served_model)
    disk_events = {} if store is None else store.last_disk_events(served_model)
    rows: list[ContextSlotOut] = []
    for r in pool.reservations:
        state = live.get(r.slot)
        used: int | None = None
        busy = False
        if state is not None:
            n = state.get("n_prompt_tokens")
            used = n if isinstance(n, int) else 0
            busy = bool(state.get("is_processing"))
        holder = pair_holders.get(r.role) if pool.in_pair(r.role) else holder_of(r.role.value)
        event = disk_events.get(r.role)
        rows.append(
            ContextSlotOut(
                slot=r.slot,
                role=r.role.value,
                label=r.label,
                cap=r.cap_tokens,
                used=used,
                busy=busy,
                holds=holdings.get(r.role),
                # An emptied slot holds nobody's chat, whoever ran in it last.
                mine=holder == session_id and used != 0,
                disk=None if event is None else SlotDiskOut.model_validate(event),
            )
        )
    return ContextPoolOut(n_ctx=pool.n_ctx, slots=rows)


def disk_view(
    session_id: str,
    listing: Mapping[str, Any],
    sessions: Sequence[AgentSessionInfo],
    pool: KvPool | None,
    engine: str | None = None,
) -> ContextDiskOut:
    by_key = {kv_conversation.key_hash(s.id): s for s in sessions}
    mine_key = kv_conversation.key_hash(session_id)
    labels = {} if pool is None else {r.role.value: r.label for r in pool.reservations}
    conversations: list[DiskConversationOut] = []
    prefixes: list[DiskPrefixOut] = []
    for f in listing.get("files", []):
        size = int(f.get("bytes") or 0)
        tokens = f.get("tokens") if isinstance(f.get("tokens"), int) else None
        if f.get("kind") == "conversation":
            key = f.get("key")
            info = by_key.get(key) if isinstance(key, str) else None
            saved_at = f.get("saved_at")
            conversations.append(
                DiskConversationOut(
                    # A file keyed by no listed chat (a deleted one, or a loop like growbot's
                    # whose key isn't a session id) still costs budget, so it keeps a row.
                    title=(info.title or "Untitled chat")
                    if info is not None
                    else "Other conversation",
                    agent=None if info is None else info.agent,
                    turns=None if info is None else info.turn_count,
                    tokens=tokens,
                    bytes=size,
                    saved_at=saved_at if isinstance(saved_at, (int, float)) else f.get("mtime"),
                    mine=key == mine_key,
                    engine=_engine_label(f.get("engine")) if f.get("engine") else None,
                )
            )
        else:
            role = f.get("role") if isinstance(f.get("role"), str) else None
            label = labels.get(role, role.replace("_", " ").capitalize()) if role else None
            retired = bool(f.get("retired"))
            prefixes.append(
                DiskPrefixOut(
                    label=f"{label} prefix" if label else "Prompt prefix",
                    role=role,
                    tokens=tokens,
                    bytes=size,
                    last_used=float(f.get("mtime") or time.time()),
                    model=_model_label(str(f.get("model") or "")),
                    engine=_engine_label(f.get("engine")),
                    retired=retired,
                    checkpoints=bool(f.get("checkpoints")),
                    slot=_int_or_none(f.get("slot")),
                    reasoning_effort=_str_or_none(f.get("reasoning_effort")),
                    tools=_int_or_none(f.get("tools")),
                    system_chars=_int_or_none(f.get("system_chars")),
                    system_head=_str_or_none(f.get("system_head")),
                )
            )
    # Newest first: the file the box would keep longest is the one most recently used.
    conversations.sort(key=lambda c: c.saved_at or 0, reverse=True)
    prefixes.sort(key=lambda p: p.last_used, reverse=True)
    budget = int(listing.get("budget_bytes") or 0)
    by_engine = listing.get("by_engine") or {}
    current = _engine_label(engine) if engine else None
    engine_rows = [
        DiskEngineOut(
            engine=_engine_label(name),
            bytes=int(b),
            budget_bytes=budget,
            current=_engine_label(name) == current,
        )
        for name, b in by_engine.items()
    ]
    engine_rows.sort(key=lambda e: (not e.current, -e.bytes))
    return ContextDiskOut(
        total_bytes=int(listing.get("total_bytes") or 0),
        budget_bytes=budget,
        engines=engine_rows,
        conversations_enabled=bool(listing.get("conversations_enabled", True)),
        conversations=conversations,
        prefixes=prefixes,
    )


def _model_label(model_id: str) -> str:
    """A model folder's catalog label; a folder the catalog no longer lists keeps its id."""
    entry = local_catalog.get(model_id)
    return entry.label if entry is not None else model_id


def _engine_label(engine: object) -> str:
    return engines.LABEL.get(engines.parse(engine), str(engine))


def _int_or_none(v: object) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def _str_or_none(v: object) -> str | None:
    return v if isinstance(v, str) else None
