import asyncio
import time
from datetime import UTC, datetime
from typing import Any

import pytest

from jbrain.agent import context_view, slot_usage
from jbrain.agent.contracts import SubagentUsageEvent, UsageEvent
from jbrain.agent.session import AgentSessionInfo
from jbrain.llm import engine as engines
from jbrain.llm import kv_conversation, local_catalog
from jbrain.llm.slot_roles import QWEN4_POOL

pytestmark = pytest.mark.usefixtures("legacy_engines")

NOW = datetime(2026, 12, 5, tzinfo=UTC)
SERVED = "qwen4-35b-a3b-q8e"


class FakeStore:
    """The disk store's per-slot rows, as `KvPrefixStore.slot_rows` gives them."""

    def __init__(self, rows: list[dict[str, object]], idle_timeout_s: float = 12 * 3600) -> None:
        self.rows = rows
        self.idle_timeout_s = idle_timeout_s

    def slot_rows(self, served: str) -> list[dict[str, object]]:
        return self.rows


def _slots(held: dict[int, int], busy: int | None = None) -> Any:
    async def read(served: str) -> list[dict[str, Any]]:
        return [
            {"id": i, "n_prompt_tokens": held.get(i, 0), "is_processing": i == busy}
            for i in range(QWEN4_POOL.n_slots)
        ]

    return read


@pytest.fixture(autouse=True)
def _clear_holders(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(slot_usage, "_holders", {})


async def test_pool_view_marks_the_slots_holding_this_chat() -> None:
    # A conversation slot is this chat's when its key is. A warm slot is never this chat's,
    # even when this chat's turn was the role's last (jerv's warm slot holds the bare prefix
    # for the NEXT chat). An emptied slot holds nobody's chat.
    slot_usage.note_holder("scheduled", "sess-1")
    slot_usage.note_holder("interactive", "sess-1")
    disk = {"kind": "saved", "at": 1000.0, "tokens": 411_000}
    rows = [
        {"slot": 0, "state": "warm", "role": "interactive", "key": None, "last_used": 5.0},
        {
            "slot": 1,
            "state": "conversation",
            "role": "interactive",
            "key": "sess-1",
            "last_used": 30.0,
        },
        {
            "slot": 2,
            "state": "conversation",
            "role": "research",
            "key": "sess-2",
            "last_used": 20.0,
        },
        {
            "slot": 3,
            "state": "warm",
            "role": "scheduled",
            "key": None,
            "last_used": 10.0,
            "disk": disk,
        },
        {"slot": 4, "state": "conversation", "role": "jcode", "key": "sess-1", "last_used": 1.0},
    ]
    held = {0: 44_000, 1: 188_000, 2: 479_000, 3: 421_000}
    out = await context_view.pool_view(
        "sess-1",
        SERVED,
        QWEN4_POOL,
        _slots(held, busy=2),
        FakeStore(rows),  # type: ignore[arg-type]
    )
    by_slot = {r.slot: r for r in out.slots}
    assert out.n_ctx == QWEN4_POOL.n_ctx
    assert len(out.slots) == QWEN4_POOL.n_slots
    assert {i for i, r in by_slot.items() if r.mine} == {1}
    assert by_slot[1].holds == "recent_conversation" and by_slot[1].owner == "this chat"
    assert by_slot[2].holds == "older_conversation" and by_slot[2].owner == "another chat"
    assert by_slot[2].busy and by_slot[2].used == 479_000 and by_slot[2].role == "research"
    assert by_slot[0].holds == "warm_prefix" and not by_slot[0].mine, "jerv's warm slot"
    assert by_slot[0].owner is None and not by_slot[3].mine
    assert by_slot[3].disk is not None and by_slot[3].disk.kind == "saved"
    assert not by_slot[4].mine, "an emptied slot holds nobody's chat"
    assert by_slot[5].state == "free" and by_slot[5].role == "free" and by_slot[5].holds is None
    assert by_slot[5].cap == QWEN4_POOL.max_cap


async def test_pool_view_survives_an_unreadable_slots_read() -> None:
    async def down(served: str) -> list[dict[str, Any]]:
        raise RuntimeError("engine down")

    out = await context_view.pool_view("sess-1", SERVED, QWEN4_POOL, down, None)
    assert len(out.slots) == QWEN4_POOL.n_slots
    assert all(r.used is None and not r.busy for r in out.slots)


async def test_pool_view_carries_the_idle_timeout_the_clock_and_each_chats_title() -> None:
    # The sheet counts an idle conversation's time left from these: the timeout as applied
    # now, and the server's clock, which `last_used` is on.
    rows = [
        {"slot": 0, "state": "warm", "role": "interactive", "key": None, "last_used": 5.0},
        {"slot": 1, "state": "conversation", "role": "interactive", "key": "sess-1"},
        {"slot": 2, "state": "conversation", "role": "interactive", "key": "sess-2"},
        {"slot": 3, "state": "conversation", "role": "research", "key": "not-a-chat"},
    ]
    asked: list[list[str]] = []

    async def titles_of(keys: list[str]) -> dict[str, str]:
        asked.append(sorted(keys))
        known = {"sess-1": "Slot plans", "sess-2": "Garden layout"}
        return {k: known[k] for k in keys if k in known}

    before = time.time()
    out = await context_view.pool_view(
        "sess-1",
        SERVED,
        QWEN4_POOL,
        _slots({1: 10, 2: 10, 3: 10}),
        FakeStore(rows, idle_timeout_s=6 * 3600),  # type: ignore[arg-type]
        titles_of,
    )
    assert out.idle_timeout_s == 6 * 3600
    assert before <= out.now <= time.time()
    by_slot = {r.slot: r for r in out.slots}
    assert by_slot[1].title == "Slot plans" and by_slot[2].title == "Garden layout"
    assert by_slot[3].title is None, "an unreadable key falls back to the role's label"
    assert by_slot[0].title is None, "a warm slot is nobody's chat"
    assert asked == [["not-a-chat", "sess-1", "sess-2"]], "every key in one read"


async def test_pool_view_titles_fall_back_when_the_read_fails() -> None:
    rows = [{"slot": 1, "state": "conversation", "role": "interactive", "key": "sess-1"}]

    async def down(keys: list[str]) -> dict[str, str]:
        raise RuntimeError("db down")

    out = await context_view.pool_view(
        "sess-1",
        SERVED,
        QWEN4_POOL,
        _slots({1: 10}),
        FakeStore(rows),  # type: ignore[arg-type]
        down,
    )
    assert out.slots[1].title is None and out.slots[1].owner == "this chat"


async def test_pool_view_counts_a_claimed_or_tended_conversation_as_busy() -> None:
    # The server never releases a conversation slot a call claims or a tender is working on,
    # though llama-server may not be decoding in it: the queue must not offer it as idle.
    rows = [
        {"slot": 0, "state": "conversation", "role": "interactive", "key": "a", "claimed": True},
        {"slot": 1, "state": "conversation", "role": "interactive", "key": "b", "tending": True},
        {"slot": 2, "state": "conversation", "role": "interactive", "key": "c"},
        {"slot": 3, "state": "warm", "role": "interactive", "key": None, "claimed": True},
    ]
    out = await context_view.pool_view(
        "sess-1",
        SERVED,
        QWEN4_POOL,
        _slots({0: 10, 1: 10, 2: 10, 3: 10}),
        FakeStore(rows),  # type: ignore[arg-type]
    )
    by_slot = {r.slot: r for r in out.slots}
    assert by_slot[0].busy and by_slot[1].busy
    assert not by_slot[2].busy, "an unclaimed, untended conversation is idle"
    assert not by_slot[3].busy, "a warm slot's claim is not the queue's business"


async def test_pool_view_without_a_store_has_no_timeout() -> None:
    out = await context_view.pool_view("sess-1", SERVED, QWEN4_POOL, _slots({}), None)
    assert out.idle_timeout_s is None and all(r.title is None for r in out.slots)
    assert out.pins_slots


async def test_pool_view_says_when_the_engine_places_no_slot_for_a_chat() -> None:
    # Gufo's sessions float: the sheet must not read its empty slot map as "0 of this chat".
    gufo = local_catalog.engine_models(engines.GUFO)[0]
    assert gufo.kv_pool is not None
    out = await context_view.pool_view(
        "sess-1", gufo.served_model, gufo.kv_pool, _slots({0: 4096}), None
    )
    assert not out.pins_slots


def _info(sid: str, title: str, turns: int) -> AgentSessionInfo:
    return AgentSessionInfo(
        sid, title, "active", ("general",), (), NOW, NOW, agent="jerv", turn_count=turns
    )


def test_disk_view_names_files_by_their_chat_and_role() -> None:
    listing = {
        "total_bytes": 9_000,
        "budget_bytes": 40_000,
        "files": [
            {
                "kind": "conversation",
                "key": kv_conversation.key_hash("sess-1"),
                "bytes": 5_000,
                "tokens": 152_000,
                "saved_at": 2000.0,
                "mtime": 2000.0,
            },
            {
                "kind": "conversation",
                "key": kv_conversation.key_hash("gone"),
                "bytes": 1_000,
                "tokens": 9_000,
                "saved_at": 3000.0,
                "mtime": 3000.0,
            },
            {
                "kind": "conversation",
                "key": kv_conversation.key_hash("sess-2"),
                "bytes": 2_000,
                "tokens": 40_000,
                "saved_at": 1000.0,
                "mtime": 1000.0,
            },
            {
                "kind": "prefix",
                "model": "qwen4-35b-a3b-q8e",
                "engine": "flash-next",
                "role": "scheduled",
                "bytes": 1_000,
                "tokens": 31_000,
                "mtime": 500.0,
                "checkpoints": True,
                "slot": 2,
                "tools": 12,
                "system_head": "You run the owner's plans.",
                "system_chars": 18_000,
            },
            {
                "kind": "prefix",
                "model": "gpt-oss-120b",
                "engine": "standard",
                "retired": True,
                "role": None,
                "bytes": 1_000,
                "tokens": None,
                "mtime": 600.0,
            },
        ],
        "by_engine": {"standard": 1_000, "flash-next": 8_000},
        "conversations_enabled": False,
    }
    out = context_view.disk_view(
        "sess-1",
        listing,
        [_info("sess-1", "Saturday", 14), _info("sess-2", "", 3)],
        QWEN4_POOL,
        "flash-next",
    )
    assert [c.title for c in out.conversations] == [
        "Other conversation",
        "Saturday",
        "Untitled chat",
    ]
    mine = out.conversations[1]
    assert mine.mine and mine.turns == 14 and mine.agent == "jerv" and mine.tokens == 152_000
    assert [p.label for p in out.prefixes] == ["Prompt prefix", "Scheduled tasks prefix"]
    assert out.total_bytes == 9_000 and out.budget_bytes == 40_000
    # The budget holds per engine: this chat's engine leads, each against its own allowance.
    assert [(e.engine, e.bytes, e.current) for e in out.engines] == [
        ("Pooled", 8_000, True),
        ("Standard", 1_000, False),
    ]
    assert out.conversations_enabled is False
    retired, scheduled = out.prefixes
    assert retired.retired and retired.model == "gpt-oss-120b" and retired.engine == "Standard"
    assert scheduled.slot == 2 and scheduled.tools == 12 and scheduled.checkpoints
    assert scheduled.system_head == "You run the owner's plans."
    assert scheduled.model == local_catalog.get("qwen4-35b-a3b-q8e").label  # type: ignore[union-attr]


def test_a_tally_with_a_session_notes_it_as_each_slots_holder() -> None:
    tally = slot_usage.SlotUsageTally("sess-9")
    tally.feed(UsageEvent(input_tokens=1, output_tokens=1, context_window=10, slot="scheduled"))
    tally.feed(SubagentUsageEvent(child_id="c", used=5, context_window=10))
    assert slot_usage.holder_of("scheduled") == "sess-9"
    assert slot_usage.holder_of("research") == "sess-9"
    assert slot_usage.holder_of("jcode") is None


def test_compaction_reads_the_chat_slot_against_the_levels_for_its_window() -> None:
    from dataclasses import replace

    from jbrain.agent.history_replay import compact_levels

    info = AgentSessionInfo(
        "s",
        "t",
        "active",
        (),
        (),
        NOW,
        NOW,
        agent="jerv",
        context_tokens=500_000,
        context_slots={
            "interactive": {"used": 400_000, "window": 1_048_576},
            "research": {"used": 450_000, "window": 524_288},
        },
    )
    out = context_view.compaction_view(info, 1_048_576)
    assert out is not None
    levels = compact_levels(1_048_576)
    assert (out.prompt, out.suggest, out.force, out.keep) == (
        400_000,
        levels.suggest,
        levels.force,
        levels.keep,
    )
    # A chat stored before per-slot fill falls back to its headline figure.
    bare = replace(info, context_slots={})
    fallback = context_view.compaction_view(bare, 1_048_576)
    assert fallback is not None and fallback.prompt == 500_000


def test_a_small_window_has_no_compaction_card() -> None:
    info = AgentSessionInfo("s", "t", "active", (), (), NOW, NOW, agent="jerv")
    assert context_view.compaction_view(info, 65_536) is None
    assert context_view.compaction_view(info, 262_144) is not None


def test_only_a_jerv_chat_has_a_compaction_card() -> None:
    info = AgentSessionInfo("s", "t", "active", (), (), NOW, NOW, agent="curator")
    assert context_view.compaction_view(info, 1_048_576) is None


def test_stream_rows_name_this_chat_its_helpers_and_the_rest() -> None:
    # A sub-agent's subject is its parent chat's title, so its own task names it; another
    # chat's helper says whose it is.
    rows = context_view.stream_rows(
        "sess-1",
        [
            {"ref": "", "caller": "creature", "who": "Dave", "label": "think", "running": True,
             "last_used": 50.0},
            {"ref": "chat:kid-9", "kind": "Sub-agent", "subject": "Taxes", "purpose": "1099s",
             "last_used": 40.0},
            {"ref": "chat:kid-1", "kind": "Sub-agent", "subject": "Sky", "purpose": "ISS passes",
             "input_tokens": 28_000, "cached_tokens": 27_000, "calls": 4, "last_used": 30.0},
            {"ref": "chat:sess-1", "kind": "Chat", "subject": "Sky", "input_tokens": 61_000,
             "cached_tokens": 57_000, "calls": 3, "last_used": 20.0},
            {"ref": "", "kind": "", "label": "writing a wiki article", "last_used": 10.0},
        ],
        {"kid-1"},
    )  # fmt: skip
    assert [(r.whose, r.title, r.kind) for r in rows] == [
        ("this chat", "Sky", "Chat"),
        ("helper", "ISS passes", "Sub-agent"),
        ("other", "Dave", "Dave"),
        ("other", "1099s", "Helper in Taxes"),
        ("other", "writing a wiki article", "writing a wiki article"),
    ]
    assert rows[0].prompt == 61_000 and rows[0].cached == 57_000 and rows[0].calls == 3
    assert rows[2].running is True and rows[2].prompt is None


def test_engine_cache_reads_gufos_gauges_and_leaves_missing_ones_unknown() -> None:
    text = (
        "# HELP gufo_shared_state_bytes x\n"
        "gufo_shared_state_bytes 19966984192\n"
        "gufo_shared_state_charged_bytes 17538534732\n"
        "gufo_shared_state_reclaimable_bytes 17486053376\n"
        'gufo_slot_prompt_tokens_total{slot="0"} 964217\n'
        "gufo_prefix_cache_hits_total 33076368\n"
        "not a number here\n"
    )
    cache = context_view.engine_cache(text, 16 * 1024**3)
    assert cache.shared_bytes == 19_966_984_192 and cache.held_bytes == 17_538_534_732
    assert cache.idle_bytes == 17_486_053_376 and cache.reused_tokens == 33_076_368
    assert cache.prompt_tokens is None and cache.ram_bytes == 16 * 1024**3
    assert cache.disk_tier is False


async def test_add_floating_fills_what_it_can_read() -> None:
    gufo = "qwen4-35b-a3b-q8e-gufo"
    pool = context_view.ContextPoolOut(n_ctx=1, slots=[], pins_slots=False)

    asked: list[tuple[str, ...]] = []

    async def streams(served: str, first: tuple[str, ...]) -> list[dict[str, Any]]:
        asked.append(first)
        return [
            {"ref": "chat:sess-1", "kind": "Chat", "subject": "", "last_used": 1.0},
            {"ref": "chat:kid-1", "kind": "Sub-agent", "purpose": "ISS", "last_used": 1.0},
        ]

    async def titles(ids: list[str]) -> dict[str, str]:
        assert ids == ["sess-1"], "a helper is named by its task, never looked up"
        return {"sess-1": "Sky now"}

    async def no_helpers() -> set[str]:
        raise RuntimeError("db down")

    async def no_metrics(served: str) -> str:
        raise RuntimeError("engine down")

    await context_view.add_floating(
        pool,
        "sess-1",
        gufo,
        read_streams=streams,
        read_helpers=no_helpers,
        read_metrics=no_metrics,
        read_titles=titles,
    )
    # The chat's first turn ran before it had a title: its title now is the chat's.
    assert [(s.whose, s.title) for s in pool.streams] == [
        ("this chat", "Sky now"),
        ("other", "ISS"),
    ]
    assert asked == [("chat:sess-1",)] and pool.engine_cache is None

    async def broken(served: str, first: tuple[str, ...]) -> list[dict[str, Any]]:
        raise RuntimeError("db down")

    async def metrics(served: str) -> str:
        return "gufo_shared_state_bytes 10\n"

    fresh = context_view.ContextPoolOut(n_ctx=1, slots=[], pins_slots=False)
    await context_view.add_floating(
        fresh, "sess-1", gufo, read_streams=broken, read_helpers=None, read_metrics=metrics
    )
    assert fresh.streams == []
    entry = local_catalog.get(local_catalog.id_for_served(gufo) or "")
    assert entry is not None and fresh.engine_cache is not None
    # Qwen4 on Gufo runs with its RAM cache off and its disk tier on (owner, 2026-12-21).
    assert entry.cache_ram_gb == 0 and fresh.engine_cache.ram_bytes is None
    assert fresh.engine_cache.disk_tier is True


def test_disk_view_says_when_this_chats_engine_saves_nothing_to_the_ssd() -> None:
    listing: dict[str, Any] = {"files": [], "budget_bytes": 1, "by_engine": {"flash-next": 5}}
    on_gufo = context_view.disk_view("s", listing, [], None, engines.GUFO)
    assert on_gufo.engine_disk_tier is False
    assert context_view.disk_view("s", listing, [], None, engines.FLASH_NEXT).engine_disk_tier
    assert context_view.disk_view("s", listing, [], None).engine_disk_tier


async def test_add_floating_goes_without_a_part_that_is_slow(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Gufo can answer /metrics late mid-prefill; the sheet polls every 3 s and must not wait.
    monkeypatch.setattr(context_view, "FLOATING_READ_TIMEOUT_S", 0.05)
    pool = context_view.ContextPoolOut(n_ctx=1, slots=[], pins_slots=False)

    async def slow(served: str) -> str:
        await asyncio.sleep(10)
        return ""

    async def streams(served: str, first: tuple[str, ...]) -> list[dict[str, Any]]:
        return [{"ref": "chat:s", "kind": "Chat", "subject": "Sky", "last_used": 1.0}]

    started = time.monotonic()
    await context_view.add_floating(
        pool, "s", "qwen4-35b-a3b-q8e-gufo", read_streams=streams, read_helpers=None,
        read_metrics=slow,
    )  # fmt: skip
    assert time.monotonic() - started < 2
    assert [s.title for s in pool.streams] == ["Sky"] and pool.engine_cache is None
