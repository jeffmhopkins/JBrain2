from datetime import UTC, datetime
from typing import Any

import pytest

from jbrain.agent import context_view, slot_usage
from jbrain.agent.contracts import SubagentUsageEvent, UsageEvent
from jbrain.agent.session import AgentSessionInfo
from jbrain.llm import kv_conversation, local_catalog
from jbrain.llm.slot_roles import QWEN4_POOL, SlotRole

NOW = datetime(2026, 12, 5, tzinfo=UTC)
SERVED = "qwen4-35b-a3b"


class FakeStore:
    def __init__(self, holders: dict[SlotRole, str] | None = None) -> None:
        self.holders = holders or {}

    def pair_holdings(self, served: str) -> dict[SlotRole, str]:
        return {
            SlotRole.INTERACTIVE: "recent_conversation",
            SlotRole.INTERACTIVE_ALT: "warm_prefix",
        }

    def pair_holders(self, served: str) -> dict[SlotRole, str]:
        return self.holders

    def last_disk_events(self, served: str) -> dict[SlotRole, dict[str, object]]:
        return {SlotRole.SCHEDULED: {"kind": "saved", "at": 1000.0, "tokens": 411_000}}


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
    # The chat pair's holder comes from the disk store; a single-slot role's from the record
    # the chat's own turns leave. An emptied slot holds nobody's chat.
    slot_usage.note_holder("scheduled", "sess-1")
    slot_usage.note_holder("research", "sess-1")
    slot_usage.note_holder("jcode", "sess-1")
    research = QWEN4_POOL.slot(SlotRole.RESEARCH)
    held = {
        QWEN4_POOL.slot(SlotRole.INTERACTIVE): 188_000,
        QWEN4_POOL.slot(SlotRole.SCHEDULED): 421_000,
        research: 479_000,
        QWEN4_POOL.slot(SlotRole.INGEST): 22_500,
    }
    out = await context_view.pool_view(
        "sess-1",
        SERVED,
        QWEN4_POOL,
        _slots(held, busy=research),
        FakeStore({SlotRole.INTERACTIVE: "sess-1", SlotRole.INTERACTIVE_ALT: "sess-2"}),  # type: ignore[arg-type]
    )
    rows = {r.role: r for r in out.slots}
    assert out.n_ctx == QWEN4_POOL.n_ctx
    assert {r for r, row in rows.items() if row.mine} == {"interactive", "scheduled", "research"}
    assert rows["research"].busy and not rows["scheduled"].busy
    assert rows["research"].used == 479_000
    assert rows["jcode"].used == 0 and not rows["jcode"].mine
    assert rows["interactive"].holds == "recent_conversation"
    assert rows["scheduled"].disk is not None and rows["scheduled"].disk.kind == "saved"
    assert rows["ingest"].disk is None


async def test_pool_view_survives_an_unreadable_slots_read() -> None:
    async def down(served: str) -> list[dict[str, Any]]:
        raise RuntimeError("engine down")

    out = await context_view.pool_view("sess-1", SERVED, QWEN4_POOL, down, None)
    assert len(out.slots) == QWEN4_POOL.n_slots
    assert all(r.used is None and not r.busy for r in out.slots)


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
                "model": "qwen4-35b-a3b",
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
    assert scheduled.model == local_catalog.get("qwen4-35b-a3b").label  # type: ignore[union-attr]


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
