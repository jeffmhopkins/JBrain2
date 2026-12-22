import asyncio
import time
from datetime import UTC, datetime
from typing import Any

import pytest

from jbrain.agent import context_view, slot_usage
from jbrain.agent.contracts import SubagentUsageEvent, UsageEvent
from jbrain.agent.session import AgentSessionInfo
from jbrain.llm import local_catalog
from jbrain.llm.slot_roles import QWEN4_POOL

NOW = datetime(2026, 12, 5, tzinfo=UTC)
SERVED = "qwen4-35b-a3b-q8e-gufo"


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


async def test_pool_view_reads_each_slots_fill_off_the_engine() -> None:
    out = await context_view.pool_view(SERVED, QWEN4_POOL, _slots({0: 44_000, 2: 479_000}, busy=2))
    by_slot = {r.slot: r for r in out.slots}
    assert out.n_ctx == QWEN4_POOL.n_ctx
    assert len(out.slots) == QWEN4_POOL.n_slots
    assert by_slot[2].busy and by_slot[2].used == 479_000
    assert by_slot[0].used == 44_000 and not by_slot[0].busy
    assert by_slot[1].used == 0 and by_slot[1].cap == QWEN4_POOL.max_cap
    # Gufo's sessions float: the sheet must not read the slots as a chat's own.
    assert not out.pins_slots


async def test_pool_view_survives_an_unreadable_slots_read() -> None:
    async def down(served: str) -> list[dict[str, Any]]:
        raise RuntimeError("engine down")

    out = await context_view.pool_view(SERVED, QWEN4_POOL, down)
    assert len(out.slots) == QWEN4_POOL.n_slots
    assert all(r.used is None and not r.busy for r in out.slots)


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
    # Qwen4 on Gufo keeps one long chat's checkpoint in RAM, and its disk tier on.
    assert fresh.engine_cache.ram_bytes == int(entry.cache_ram_gb * 1024**3) > 0
    assert fresh.engine_cache.disk_tier is True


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
