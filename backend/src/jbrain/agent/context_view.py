"""What the composer's Context sheet shows: every slot of the engine's shared KV pool with its
live fill, which of them hold the open chat, each slot's last trip to or from disk, and every
prompt cache saved on the SSD named by the chat it belongs to.

Assembled from three live sources, each read best-effort so one that is down blanks its part of
the sheet rather than the sheet: llama-server's `/slots` (fill and busy), the api's disk store
(its slot map — each slot's state, role, conversation and last use — the disk events, the file
listing), and the owner's own sessions (titles and turn counts, matched to a conversation file
by hashing each session id the way the store does). A slot is this chat's only when it holds
this chat's conversation: a warm slot is the next conversation's, never this one's.
"""

import asyncio
import contextlib
import time
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from typing import Any

import structlog
from pydantic import BaseModel

from jbrain.agent.compact_override import CompactOverride
from jbrain.agent.history_replay import (
    EXACT_OVERHEAD_TOKENS,
    OVERRIDE_MAX_FRACTION,
    compact_levels,
)
from jbrain.agent.session import AgentSessionInfo
from jbrain.llm import engine as engines
from jbrain.llm import kv_conversation, local_catalog
from jbrain.llm.kv_prefix import KvPrefixStore
from jbrain.llm.slot_roles import KvPool

log = structlog.get_logger()


class SlotDiskOut(BaseModel):
    # "restored": the slot was loaded from a file. "saved": a file was written from it.
    kind: str
    at: float | None = None
    tokens: int | None = None


class ContextSlotOut(BaseModel):
    slot: int
    # The role occupying the slot now ("free" when none: slots float).
    role: str
    label: str
    # The occupant role's cap (the pool's largest for a free slot).
    cap: int
    # Tokens the slot holds now (llama-server's cached prompt), or null when `/slots` is down.
    used: int | None = None
    # llama-server is decoding in it, or (for a conversation) the slot map holds it claimed or
    # tended: either way the idle timeout cannot release it now.
    busy: bool = False
    # What it holds: "warm_prefix", "recent_conversation" (the newest conversation slot),
    # "older_conversation", or null for a free slot.
    holds: str | None = None
    # The slot holds the open chat: its conversation is this chat's and it is not empty. A
    # warm slot never is.
    mine: bool = False
    disk: SlotDiskOut | None = None
    # The slot map's state: "free", "warm" or "conversation".
    state: str = "free"
    # Wall-clock seconds of its last use, or null when unused since the api started.
    last_used: float | None = None
    # Whose conversation it holds: "this chat", "another chat", or null (warm, free, keyless).
    owner: str | None = None
    # The title of the chat whose conversation it holds, when the key is one of the viewer's
    # chats; null otherwise (a keyless call, a sub-agent run, a warm or free slot).
    title: str | None = None


class ContextStreamOut(BaseModel):
    """One stream that ran on an engine whose sessions float (Gufo): a chat, a sub-agent, a
    plan, a creature or a background job, from the box's record of its model calls."""

    # "this chat", "helper" (a sub-agent this chat started) or "other".
    whose: str
    # What the owner reads: a helper's task, a chat's title, a job's label.
    title: str
    # What kind of stream: "Chat", "Sub-agent", a creature's name, a job's label.
    kind: str
    # The newest call's prompt, and how much of it the engine's prompt cache served.
    prompt: int | None = None
    cached: int | None = None
    calls: int = 0
    running: bool = False
    last_used: float = 0.0


class EngineCacheOut(BaseModel):
    """Gufo's own K/V and prompt cache, from its `/metrics`. Its sessions share one block of
    K/V memory, and an idle session keeps its prompt there until a new request needs the
    room, so most of the block can read held while nothing runs."""

    # The shared session state, what sessions hold of it, and what of that idle sessions hold
    # (Gufo frees it on demand).
    shared_bytes: int | None = None
    held_bytes: int | None = None
    idle_bytes: int | None = None
    # The RAM prefix cache's budget (`--cache-ram-bytes`).
    ram_bytes: int | None = None
    # Prompt tokens served from cache since the engine started, out of all it was sent.
    reused_tokens: int | None = None
    prompt_tokens: int | None = None
    # Whether the engine saves prompts to the SSD: on Gufo, its disk tier, which holds the
    # keeper's primed prefixes only (`llm/gufo_cache.py`).
    disk_tier: bool = False


class ContextPoolOut(BaseModel):
    n_ctx: int
    slots: list[ContextSlotOut]
    # The owner's idle timeout as applied now, so the sheet can show each idle conversation
    # slot's time left; null without a store.
    idle_timeout_s: float | None = None
    # The server's wall clock when read: `last_used` is on it, and the phone's may drift.
    now: float = 0.0
    # False on an engine whose sessions float (Gufo): no slot is placed for a chat, so none
    # reads as this chat's, none is kept warm and none is released on idle.
    pins_slots: bool = True
    # On a floating engine only: every stream that ran on it lately, and its own cache.
    streams: list[ContextStreamOut] = []
    engine_cache: EngineCacheOut | None = None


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
    # False when this chat's engine saves nothing to the SSD (Gufo today): every file listed
    # is another engine's, and none of it serves this chat.
    engine_disk_tier: bool = True
    total_bytes: int
    budget_bytes: int
    engines: list[DiskEngineOut] = []
    conversations_enabled: bool = True
    conversations: list[DiskConversationOut]
    prefixes: list[DiskPrefixOut]


class CompactionOut(BaseModel):
    """Where this chat stands against its compaction levels (`history_replay.compact_levels`):
    past `suggest` the sheet offers Compact now, past `force` the next turn compacts anyway,
    and either trims to `keep`. `prompt` is the chat slot's fill after its last turn. The
    owner may set `suggest` and `force` from the sheet; `*_default` are the levels the window
    alone gives, `*_custom` whether the owner's own is in force, and `max_level` the highest
    the box takes for this window."""

    window: int
    prompt: int
    suggest: int
    force: int
    keep: int
    suggest_default: int = 0
    force_default: int = 0
    suggest_custom: bool = False
    force_custom: bool = False
    max_level: int = 0


class ContextViewOut(BaseModel):
    model: ContextModelOut | None = None
    pool: ContextPoolOut | None = None
    disk: ContextDiskOut | None = None
    # Local routes only: the cloud path replays against its own fixed budget instead.
    compaction: CompactionOut | None = None


def compaction_view(
    session: AgentSessionInfo, window: int, override: CompactOverride | None = None
) -> CompactionOut | None:
    """The chat's own slot fill against the levels for `window`. The interactive figure is the
    chat's own prompt; a plan step or a research child filling another slot is not what
    compaction trims. A chat stored before per-slot fill falls back to its headline."""
    if session.agent != "jerv":
        # Only jerv's history replays (`api/agent.py`), so only its chats compact.
        return None
    levels = compact_levels(window, override)
    default = compact_levels(window)
    if levels.keep < EXACT_OVERHEAD_TOKENS:
        # A small window (32k, 64k) compacts by the replay budget instead (`advance_floor`),
        # where these levels and Compact now do not apply.
        return None
    return CompactionOut(
        window=window,
        prompt=session.chat_prompt,
        suggest=levels.suggest,
        force=levels.force,
        keep=levels.keep,
        suggest_default=default.suggest,
        force_default=default.force,
        suggest_custom=override is not None and override.suggest is not None,
        force_custom=override is not None and override.force is not None,
        max_level=int(window * OVERRIDE_MAX_FRACTION),
    )


SlotsReader = Callable[[str], Awaitable[list[dict[str, Any]]]]
# Every conversation key's chat title, in one read; a key that is not one of the viewer's
# chats is left out.
TitleReader = Callable[[list[str]], Awaitable[Mapping[str, str]]]


async def pool_view(
    session_id: str,
    served_model: str,
    pool: KvPool,
    read_slots: SlotsReader | None,
    store: KvPrefixStore | None,
    titles_of: TitleReader | None = None,
) -> ContextPoolOut:
    live: dict[int, dict[str, Any]] = {}
    if read_slots is not None:
        try:
            for s in await read_slots(served_model):
                if isinstance(s, dict) and isinstance(s.get("id"), int):
                    live[s["id"]] = s
        except Exception:  # noqa: BLE001 — a down engine blanks the fill, not the sheet
            log.warning("context_view.slots_unread", model=served_model, exc_info=True)
    slot_rows = [] if store is None else store.slot_rows(served_model)
    by_slot = {slot: r for r in slot_rows if isinstance(slot := r.get("slot"), int)}
    labels = {r.role.value: r for r in pool.reservations}
    conversations = [r for r in slot_rows if r.get("state") == "conversation"]
    newest = max(conversations, key=_last_used, default=None)
    titles: Mapping[str, str] = {}
    keys = sorted({k for r in conversations if isinstance(k := r.get("key"), str)})
    if titles_of is not None and keys:
        try:
            titles = await titles_of(keys)
        except Exception:  # noqa: BLE001 — a missing title falls back to the role's label
            log.warning("context_view.titles_unread", exc_info=True)
    rows: list[ContextSlotOut] = []
    for i in range(pool.n_slots):
        state = live.get(i)
        used: int | None = None
        busy = False
        if state is not None:
            n = state.get("n_prompt_tokens")
            used = n if isinstance(n, int) else 0
            busy = bool(state.get("is_processing"))
        mapped = by_slot.get(i, {})
        role = mapped.get("role")
        reservation = labels.get(role) if isinstance(role, str) else None
        slot_state = str(mapped.get("state") or "free")
        key = mapped.get("key")
        holds: str | None = None
        owner: str | None = None
        if slot_state == "warm":
            # A warm slot holds a role's bare prefix, ready for the NEXT conversation: it is
            # nobody's chat, whichever chat ran the role last.
            holds = "warm_prefix"
            mine = False
        elif slot_state == "conversation":
            holds = "recent_conversation" if mapped is newest else "older_conversation"
            # The server never releases a conversation a call claims or a tender is working
            # on (`SlotMap.idle_conversations`), decoding or not: it is not in the queue.
            busy = busy or bool(mapped.get("claimed")) or bool(mapped.get("tending"))
            # An emptied slot holds nobody's chat, whoever ran in it last.
            mine = key == session_id and used != 0
            owner = "this chat" if key == session_id else "another chat"
        else:
            mine = False
        disk = mapped.get("disk")
        last_used = mapped.get("last_used")
        rows.append(
            ContextSlotOut(
                slot=i,
                role=reservation.role.value if reservation is not None else "free",
                label=reservation.label if reservation is not None else "Free",
                cap=reservation.cap_tokens if reservation is not None else pool.max_cap,
                used=used,
                busy=busy,
                holds=holds,
                mine=mine,
                disk=SlotDiskOut.model_validate(disk) if isinstance(disk, dict) else None,
                state=slot_state,
                last_used=float(last_used) if isinstance(last_used, (int, float)) else None,
                owner=owner,
                title=titles.get(key) if isinstance(key, str) and owner is not None else None,
            )
        )
    return ContextPoolOut(
        n_ctx=pool.n_ctx,
        slots=rows,
        idle_timeout_s=None if store is None else store.idle_timeout_s,
        now=time.time(),
        pins_slots=local_catalog.pins_slots(served_model),
    )


def stream_rows(
    session_id: str,
    streams: Sequence[Mapping[str, Any]],
    helpers: Iterable[str],
    titles: Mapping[str, str] | None = None,
) -> list[ContextStreamOut]:
    """`model_calls.streams` as the sheet lists them: this chat's own turns, the sub-agents
    it started, and everything else on the engine. A chat's or sub-agent's calls carry
    `ref` "chat:<session id>"; a sub-agent's `subject` is its parent's title, so the helper's
    own task (`purpose`) is what names it."""
    mine = f"chat:{session_id}"
    children = {f"chat:{h}" for h in helpers}
    rows: list[ContextStreamOut] = []
    for s in streams:
        ref = str(s.get("ref") or "")
        whose = "this chat" if ref == mine else "helper" if ref in children else "other"
        kind = str(s.get("kind") or "") or str(s.get("who") or "") or str(s.get("label") or "")
        if whose == "helper" or kind == "Sub-agent":
            title = str(s.get("purpose") or s.get("subject") or s.get("label") or "")
            if whose == "other" and s.get("subject"):
                # Another chat's helper: its parent's title says whose it is.
                kind = f"Helper in {s.get('subject')}"
        else:
            title = (titles or {}).get(ref.removeprefix("chat:"), "") if ref else ""
            title = title or str(s.get("subject") or s.get("who") or s.get("label") or "")
        rows.append(
            ContextStreamOut(
                whose=whose,
                title=title or "Untitled",
                kind=kind,
                prompt=_int_or_none(s.get("input_tokens")),
                cached=_int_or_none(s.get("cached_tokens")),
                calls=int(s.get("calls") or 0),
                running=bool(s.get("running")),
                last_used=float(s.get("last_used") or 0.0),
            )
        )
    # This chat first, then its helpers, each newest first, then the rest as read.
    order = {"this chat": 0, "helper": 1, "other": 2}
    return sorted(rows, key=lambda r: (order[r.whose], not r.running, -r.last_used))


# How far back the sheet lists a floating engine's streams: an hour of a busy chat's turns is
# about what Gufo's RAM cache and its idle sessions can still hold.
STREAMS_WINDOW_S = 3600.0

# How long each floating part may take before the sheet goes without it.
FLOATING_READ_TIMEOUT_S = 2.5

# (served model, refs to list first) -> `model_calls.streams` rows.
StreamsReader = Callable[[str, tuple[str, ...]], Awaitable[list[dict[str, Any]]]]
HelpersReader = Callable[[], Awaitable[set[str]]]
MetricsReader = Callable[[str], Awaitable[str]]


async def add_floating(
    pool: ContextPoolOut,
    session_id: str,
    served_model: str,
    *,
    read_streams: StreamsReader | None,
    read_helpers: HelpersReader | None,
    read_metrics: MetricsReader | None,
    read_titles: TitleReader | None = None,
) -> None:
    """Fill a floating engine's streams and cache gauges into `pool`, each best-effort and
    each bounded: the sheet polls every few seconds, and an engine slow to answer `/metrics`
    mid-prefill must blank its part, not hold the whole sheet."""

    async def streams() -> None:
        helpers: set[str] = set()
        if read_helpers is not None:
            try:
                helpers = await read_helpers()
            except Exception:  # noqa: BLE001 — without them a helper lists as another stream
                log.warning("context_view.helpers_unread", exc_info=True)
        assert read_streams is not None
        first = (f"chat:{session_id}", *(f"chat:{h}" for h in sorted(helpers)))
        found = await read_streams(served_model, first)
        titles: Mapping[str, str] = {}
        # A chat's calls name it by the title it had then (none in its first turn); its title
        # now is the chat's own. A helper is named by its task instead.
        ids = sorted(
            {
                ref.removeprefix("chat:")
                for s in found
                if (ref := str(s.get("ref") or "")).startswith("chat:")
                and s.get("kind") != "Sub-agent"
            }
        )
        if read_titles is not None and ids:
            try:
                titles = await read_titles(ids)
            except Exception:  # noqa: BLE001 — a missing title falls back to the call's
                log.warning("context_view.stream_titles_unread", exc_info=True)
        pool.streams = stream_rows(session_id, found, helpers, titles)

    async def metrics() -> None:
        assert read_metrics is not None
        entry = local_catalog.get(local_catalog.id_for_served(served_model) or "")
        ram = int(local_catalog.served_cache_ram_gb(entry) * 1024**3) if entry is not None else None
        disk = entry is not None and entry.cache_disk_gb > 0
        pool.engine_cache = engine_cache(
            await read_metrics(served_model), ram or None, disk_tier=disk
        )

    async def bounded(part: Callable[[], Awaitable[None]], what: str) -> None:
        try:
            await asyncio.wait_for(part(), FLOATING_READ_TIMEOUT_S)
        except Exception:  # noqa: BLE001 — a slow or down reader blanks its part only
            log.warning(f"context_view.{what}_unread", model=served_model, exc_info=True)

    parts = []
    if read_streams is not None:
        parts.append(bounded(streams, "streams"))
    if read_metrics is not None:
        parts.append(bounded(metrics, "metrics"))
    await asyncio.gather(*parts)


def engine_cache(
    metrics_text: str, ram_bytes: int | None, *, disk_tier: bool = False
) -> EngineCacheOut:
    """Gufo's `/metrics` gauges the sheet shows. A gauge the build does not export stays
    None, so the sheet says nothing rather than zero."""
    v: dict[str, float] = {}
    for line in metrics_text.splitlines():
        if not line or line.startswith("#"):
            continue
        name, _, value = line.strip().partition(" ")
        with contextlib.suppress(ValueError):
            v[name.split("{")[0]] = float(value)

    def got(name: str) -> int | None:
        n = v.get(name)
        return int(n) if n is not None else None

    return EngineCacheOut(
        shared_bytes=got("gufo_shared_state_bytes"),
        held_bytes=got("gufo_shared_state_charged_bytes"),
        idle_bytes=got("gufo_shared_state_reclaimable_bytes"),
        ram_bytes=ram_bytes,
        reused_tokens=got("gufo_prefix_cache_hits_total"),
        prompt_tokens=got("gufo_prefix_cache_queries_total"),
        disk_tier=disk_tier,
    )


def _last_used(row: Mapping[str, object]) -> float:
    value = row.get("last_used")
    return float(value) if isinstance(value, (int, float)) else 0.0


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
        engine_disk_tier=engine is None or engines.parse(engine) in engines.DISK_CACHE,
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
