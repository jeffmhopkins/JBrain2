"""The disk prefix store on a pooled model (FLASH_NEXT_ENGINE_PLAN §4b, F4): one prefix per
slot ROLE, restored into that role's own slot and never over an occupied one; the patch proven
per save; per-role memos and drift; conversation files around the interactive slot (F4c) with
role prefixes pinned above them in the budget. The gateway is faked; files are real."""

from __future__ import annotations

import asyncio
import dataclasses
import os
import time
from pathlib import Path
from typing import Any, cast

import pytest

from jbrain import box_events
from jbrain.llm import engine as engines
from jbrain.llm import kv_conversation, kv_prefix, llama_swap_config
from jbrain.llm.kv_conversation import ConversationHold, ConversationMeta
from jbrain.llm.kv_pool_guard import KvPoolGuard
from jbrain.llm.kv_prefix import KvPrefixStore
from jbrain.llm.local_gateway import LocalGatewayError
from jbrain.llm.slot_roles import FLASH_NEXT_POOL, SlotRole
from jbrain.llm.types import LlmTool

pytestmark = pytest.mark.usefixtures("legacy_models", "legacy_engines")

FLASH = "qwen3.8-flash-next"
BUILD = "b9999-869034b"
PRIME = 29_000
TOOLS = [LlmTool(name="notes", description="read notes", input_schema={"type": "object"})]
LINE = (
    "llama-server -m /models/qwen3.8-flash-next/x.gguf -c 524288 -np 20 --kv-unified "
    f"--slot-save-path /models/{llama_swap_config.KVSLOT_DIR}/{FLASH} --port 9001"
)


# Where these tests put each role's work. The slot map picks real placements (and the tests
# at the end exercise it); the disk paths only need a slot, so each role keeps the id it had
# in the eleven-slot layout these tests were written against.
AT = {
    SlotRole.INTERACTIVE: 0,
    SlotRole.INGEST: 1,
    SlotRole.SCHEDULED: 2,
    SlotRole.RESEARCH: 3,
    SlotRole.JCODE: 4,
    SlotRole.WORKSHOP: 5,
    SlotRole.PET: 6,
    SlotRole.SMALL: 7,
    SlotRole.BROWSE: 8,
    SlotRole.GROWBOT: 10,
}


def _slots(**held: int) -> list[dict[str, object]]:
    """Every slot idle; `held` maps 's<id>' to that slot's cached token count."""
    return [
        {"id": i, "is_processing": False, "n_prompt_tokens": held.get(f"s{i}", 0)}
        for i in range(FLASH_NEXT_POOL.n_slots)
    ]


class FakeGateway:
    """Save writes the slot file the way llama-server does, and — when `patched` — the
    checkpoint sidecar the patched build writes beside it on every save."""

    def __init__(self, folder: Path, *, patched: bool = True) -> None:
        self.folder = folder
        self.patched = patched
        self.slot_state = _slots()
        self.save_n: int | None = None
        self.restore_n: int | None = None
        self.restore_error: Exception | None = None
        self.saved: list[tuple[int, str]] = []
        self.restored: list[tuple[int, str]] = []
        self.erased: list[int] = []
        self.erase_result: bool | Exception = True
        self.build = BUILD

    async def props(self, served: str) -> dict[str, object]:
        return {"build_info": self.build}

    async def slots(self, served: str) -> list[dict[str, object]]:
        return [dict(s) for s in self.slot_state]

    async def save_slot(self, served: str, slot_id: int, filename: str) -> dict[str, object]:
        self.saved.append((slot_id, filename))
        header = (0).to_bytes(4, "little") * 2 + PRIME.to_bytes(4, "little")
        (self.folder / filename).write_bytes(header + b"\0" * 52)
        if self.patched:
            (self.folder / f"{filename}.ckpt").write_bytes(b"JBCK")
        n = self.save_n
        if n is None:
            n = next(
                (
                    int(cast(int, s["n_prompt_tokens"]))
                    for s in self.slot_state
                    if s["id"] == slot_id
                ),
                0,
            )
        return {"n_saved": n}

    async def erase_slot(self, served: str, slot_id: int) -> bool:
        if isinstance(self.erase_result, Exception):
            raise self.erase_result
        if self.erase_result:
            self.erased.append(slot_id)
            for s in self.slot_state:
                if s["id"] == slot_id:
                    s["n_prompt_tokens"] = 0
        return self.erase_result

    async def restore_slot(self, served: str, slot_id: int, filename: str) -> dict[str, object]:
        self.restored.append((slot_id, filename))
        if self.restore_error is not None:
            raise self.restore_error
        return {"n_restored": self.restore_n if self.restore_n is not None else PRIME}


@pytest.fixture(autouse=True)
def _roomy_disk(monkeypatch: pytest.MonkeyPatch) -> None:
    """The store refuses a save that would leave the volume under 20 GiB free; a test's
    scratch disk is not the box's models volume."""
    monkeypatch.setattr(kv_prefix, "_free_bytes", lambda _folder: 10**13)


@pytest.fixture(autouse=True)
def _quiet_events(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _noop(*_a: object, **_kw: object) -> None:
        return None

    monkeypatch.setattr(box_events, "record", _noop)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    (tmp_path / engines.CONFIG_FILE[engines.FLASH_NEXT]).write_text(
        f"models:\n  {FLASH}:\n    cmd: {LINE}\n"
    )
    (tmp_path / llama_swap_config.KVSLOT_DIR / FLASH).mkdir(parents=True)
    return tmp_path


def _folder(root: Path) -> Path:
    return root / llama_swap_config.KVSLOT_DIR / FLASH


def _record_gate(root: Path, verdict: str, *, build: str = BUILD) -> None:
    """What a slot probe run leaves beside the files (api/debug `_record_restore_gate`)."""
    assert kv_prefix.write_gate_verdict(
        str(_folder(root)),
        {"fingerprint": kv_prefix.gate_fingerprint(LINE, build), "verdict": verdict},
    )


def _store(
    root: Path,
    *,
    patched: bool = True,
    conversations: bool = True,
    budget: int = 40 * 1024**3,
    gate: str | None = "passed",
) -> tuple[KvPrefixStore, FakeGateway]:
    if gate is not None:
        _record_gate(root, gate)
    gw = FakeGateway(_folder(root), patched=patched)
    store = KvPrefixStore(
        gw,  # type: ignore[arg-type]
        str(root),
        engine=engines.FLASH_NEXT,
        conversations=conversations,
        max_store_bytes=budget,
    )
    return store, gw


async def _prime_and_save(store: KvPrefixStore, gw: FakeGateway, role: SlotRole) -> str:
    gw.slot_state = _slots(**{f"s{AT[role]}": PRIME})
    assert await store.save_after_prime(FLASH, "persona", TOOLS, PRIME, role=role, slot=AT[role])
    fp = store.identity_of(FLASH, "persona", TOOLS, None)
    assert fp is not None
    return fp


# ---- per-role fingerprints and slots ------------------------------------------------------


def test_each_roles_effort_moves_its_fingerprint_and_a_shared_identity_shares_the_file(
    root: Path,
) -> None:
    store, _gw = _store(root)
    jerv_low = store.identity_of(FLASH, "persona", TOOLS, "low")
    jerv_high = store.identity_of(FLASH, "persona", TOOLS, "high")
    research = store.identity_of(FLASH, "research base", TOOLS, "low")
    assert len({jerv_low, jerv_high, research}) == 3
    # Scheduled turns send jerv's prefix at the agent task's effort: the same identity, so the
    # same file serves both slots.
    assert store.identity_of(FLASH, "persona", TOOLS, "low") == jerv_low


async def test_a_prime_is_saved_only_from_its_roles_own_slot(root: Path) -> None:
    store, gw = _store(root)
    # The same count in the research slot is a coincidence, not the prime.
    gw.slot_state = _slots(s3=PRIME)
    assert not await store.save_after_prime(
        FLASH, "persona", TOOLS, PRIME, role=SlotRole.INTERACTIVE, slot=AT[SlotRole.INTERACTIVE]
    )
    gw.slot_state = _slots(s0=PRIME, s3=PRIME)
    assert await store.save_after_prime(
        FLASH, "persona", TOOLS, PRIME, role=SlotRole.INTERACTIVE, slot=AT[SlotRole.INTERACTIVE]
    )
    assert [s for s, _ in gw.saved] == [0]


async def test_restore_targets_the_roles_slot(root: Path) -> None:
    store, gw = _store(root)
    await _prime_and_save(store, gw, SlotRole.INTERACTIVE)
    gw.slot_state = _slots(s0=PRIME + 900)  # jerv's slot holds a live conversation
    assert await store.restore_if_lost(
        FLASH, "persona", TOOLS, role=SlotRole.SCHEDULED, slot=AT[SlotRole.SCHEDULED]
    )
    assert [s for s, _ in gw.restored] == [2]


async def test_an_occupied_role_slot_is_never_overwritten(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import jbrain.llm.kv_prefix as mod

    monkeypatch.setattr(mod, "RESTORE_BUSY_INTERVAL_S", 0.0)
    store, gw = _store(root)
    await _prime_and_save(store, gw, SlotRole.INTERACTIVE)
    # Even a few hundred tokens of the role's own traffic is that role's cache.
    gw.slot_state = _slots(s2=300)
    assert not await store.restore_if_lost(
        FLASH, "persona", TOOLS, role=SlotRole.SCHEDULED, slot=AT[SlotRole.SCHEDULED]
    )
    gw.slot_state = _slots()
    gw.slot_state[2]["is_processing"] = True
    gw.slot_state[2]["n_prompt_tokens"] = 0
    store_busy = await store.restore_if_lost(
        FLASH, "persona", TOOLS, role=SlotRole.SCHEDULED, slot=AT[SlotRole.SCHEDULED]
    )
    assert not store_busy
    assert gw.restored == []


async def test_a_role_restore_never_crowds_the_pool(root: Path) -> None:
    store, gw = _store(root)
    await _prime_and_save(store, gw, SlotRole.INTERACTIVE)
    slots = _slots()
    # Research and jcode busy prefilling, each charged its whole cap: the pool is spoken for.
    for busy in (3, 4):
        slots[busy]["is_processing"] = True
        slots[busy]["n_prompt_tokens"] = 1000
        slots[busy]["next_token"] = [{"n_decoded": 0, "n_remain": 4096}]
    slots[1]["n_prompt_tokens"] = 1000
    gw.slot_state = slots
    assert not await store.restore_if_lost(
        FLASH, "persona", TOOLS, role=SlotRole.INTERACTIVE, slot=AT[SlotRole.INTERACTIVE]
    )
    assert store._counters.get("restore_skipped_pool_full") == 1
    assert gw.restored == []


async def test_a_restored_but_unused_slot_is_not_restored_again_until_it_is_erased(
    root: Path,
) -> None:
    store, gw = _store(root)
    await _prime_and_save(store, gw, SlotRole.INTERACTIVE)
    gw.slot_state = _slots()
    assert await store.restore_if_lost(
        FLASH, "persona", TOOLS, role=SlotRole.SCHEDULED, slot=AT[SlotRole.SCHEDULED]
    )
    # Restored-but-unused reads empty, for as long as it stays unused: no re-restore.
    assert not await store.restore_if_lost(
        FLASH, "persona", TOOLS, role=SlotRole.SCHEDULED, slot=AT[SlotRole.SCHEDULED]
    )
    assert not await store.restore_if_lost(
        FLASH, "persona", TOOLS, role=SlotRole.SCHEDULED, slot=AT[SlotRole.SCHEDULED]
    )
    # The pool guard erased it: now it is refilled.
    store.note_slot_erased(FLASH, 2)
    assert await store.restore_if_lost(
        FLASH, "persona", TOOLS, role=SlotRole.SCHEDULED, slot=AT[SlotRole.SCHEDULED]
    )
    assert [s for s, _ in gw.restored] == [2, 2]


async def test_a_role_switch_does_not_read_as_identity_drift(root: Path) -> None:
    store, gw = _store(root)
    await _prime_and_save(store, gw, SlotRole.INTERACTIVE)
    gw.slot_state = _slots(s0=PRIME)
    # A research turn's own prompt has no file; that is not jerv's identity drifting.
    assert not await store.restore_if_lost(
        FLASH, "research base", TOOLS, role=SlotRole.RESEARCH, slot=AT[SlotRole.RESEARCH]
    )
    assert "identity_drift" not in store._counters
    # jerv's own identity moving still says so.
    assert not await store.restore_if_lost(
        FLASH, "persona v2", TOOLS, role=SlotRole.INTERACTIVE, slot=AT[SlotRole.INTERACTIVE]
    )
    assert store._counters.get("identity_drift") == 1


async def test_each_roles_memo_is_retired_by_its_own_turn(root: Path) -> None:
    store, gw = _store(root)
    fp = await _prime_and_save(store, gw, SlotRole.INTERACTIVE)
    gw.slot_state = _slots()
    assert await store.restore_if_lost(
        FLASH, "persona", TOOLS, role=SlotRole.INTERACTIVE, slot=AT[SlotRole.INTERACTIVE]
    )
    assert await store.restore_if_lost(
        FLASH, "persona", TOOLS, role=SlotRole.SCHEDULED, slot=AT[SlotRole.SCHEDULED]
    )
    store.note_agent_turn(
        FLASH, PRIME + 10, fingerprint=fp, role=SlotRole.SCHEDULED, slot=AT[SlotRole.SCHEDULED]
    )
    assert (FLASH, AT[SlotRole.SCHEDULED]) not in store._restored_unused
    assert (FLASH, AT[SlotRole.INTERACTIVE]) in store._restored_unused


# ---- the patch gate --------------------------------------------------------------------------


async def test_a_save_without_its_sidecar_proves_the_build_unpatched(root: Path) -> None:
    store, gw = _store(root, patched=False)
    gw.slot_state = _slots(s0=PRIME)
    assert not await store.save_after_prime(
        FLASH, "persona", TOOLS, PRIME, role=SlotRole.INTERACTIVE, slot=AT[SlotRole.INTERACTIVE]
    )
    assert list(_folder(root).glob("*.kvslot*")) == [], "the unusable file is removed"
    assert store.identity_of(FLASH, "persona", TOOLS, None) is None, "out of the disk layer"
    assert "checkpoint-sidecar patch" in store._ineligible_reason(FLASH)
    assert store._counters.get("patch_absent") == 1


async def test_a_patched_save_admits_the_model(root: Path) -> None:
    store, gw = _store(root, patched=True)
    fp = await _prime_and_save(store, gw, SlotRole.INTERACTIVE)
    assert (_folder(root) / f"{fp}.kvslot.ckpt").exists()


async def test_a_file_without_a_sidecar_is_never_restored(root: Path) -> None:
    store, gw = _store(root)
    fp = await _prime_and_save(store, gw, SlotRole.INTERACTIVE)
    (_folder(root) / f"{fp}.kvslot.ckpt").unlink()
    gw.slot_state = _slots()
    assert not await store.restore_if_lost(
        FLASH, "persona", TOOLS, role=SlotRole.INTERACTIVE, slot=AT[SlotRole.INTERACTIVE]
    )
    assert gw.restored == []


# ---- engine switch and budget ------------------------------------------------------------


def _plant(folder: Path, name: str, size: int, age_s: float) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_bytes(b"\0" * size)
    stamp = time.time() - age_s
    os.utime(path, (stamp, stamp))
    return path


async def test_an_engine_switch_leaves_the_other_engines_files(root: Path) -> None:
    small = _plant(
        root / llama_swap_config.KVSLOT_DIR / "qwen3.5-4b", "a" * 32 + ".kvslot", 64, 9e5
    )
    store, gw = _store(root)
    await _prime_and_save(store, gw, SlotRole.INTERACTIVE)
    store.set_engine(engines.STANDARD)  # the switch back: Flash-Next's line is no longer read
    assert store.identity_of(FLASH, "persona", TOOLS, None) is None
    assert small.exists()
    assert len(list(_folder(root).glob("*.kvslot"))) == 1


async def test_the_budget_evicts_conversations_before_any_role_prefix(root: Path) -> None:
    folder = _folder(root)
    old_prefix = _plant(folder, "b" * 32 + ".kvslot", 500, 9e5)  # oldest file of all
    newer_conv = _plant(folder, kv_conversation.file_name("x", "chat-1"), 500, 10)
    (folder / (newer_conv.name + ".meta")).write_text("{}")
    store, gw = _store(root, budget=1000)
    await _prime_and_save(store, gw, SlotRole.INTERACTIVE)  # ~64 B + sidecar, pushes it over
    assert old_prefix.exists(), "role prefixes are pinned above conversation files"
    assert not newer_conv.exists()
    assert not (folder / (newer_conv.name + ".meta")).exists(), "the claim goes with its file"


async def test_past_the_conversations_role_prefixes_go_by_lru(root: Path) -> None:
    folder = _folder(root)
    oldest = _plant(folder, "c" * 32 + ".kvslot", 700, 9e5)
    newer = _plant(folder, "d" * 32 + ".kvslot", 300, 100)
    store, gw = _store(root, budget=1000)
    await _prime_and_save(store, gw, SlotRole.INTERACTIVE)
    assert not oldest.exists() and newer.exists()


async def test_each_engine_has_its_own_budget(root: Path) -> None:
    """Owner, 2026-10-05: Flash-Next's files and the standard engine's never compete — a
    standard prefix past the budget neither evicts Flash-Next's nor is evicted by its save."""
    folder = _folder(root)
    flash_old = _plant(folder, "e" * 32 + ".kvslot", 600, 9e5)
    standard = _plant(
        root / llama_swap_config.KVSLOT_DIR / "qwen3.5-4b", "f" * 32 + ".kvslot", 900, 9e6
    )
    store, gw = _store(root, budget=1000)
    await _prime_and_save(store, gw, SlotRole.INTERACTIVE)
    assert standard.exists(), "the standard engine's share is under its own budget"
    assert flash_old.exists(), "600 B + the new save fits Flash-Next's own 1000 B"
    state = await store.snapshot()
    by_engine = state["store"]["by_engine"]  # type: ignore[index]
    assert by_engine["standard"] == 900  # type: ignore[index]
    assert 600 < by_engine["flash-next"] <= 1000  # type: ignore[index,operator]
    assert state["store"]["over_budget"] is False  # type: ignore[index]

    big = _plant(folder, "g" * 32 + ".kvslot", 900, 50)  # Flash-Next's share now over
    store._prune_to_budget(keep_path=str(big))
    assert standard.exists(), "Flash-Next's prune never reaches another engine's folder"
    assert not flash_old.exists() and big.exists(), "LRU within Flash-Next's own share"


def test_the_store_budget_and_toggle_apply_live(root: Path) -> None:
    store, _gw = _store(root)
    store.configure(max_store_bytes=7 * 1024**3, conversations=False)
    assert store._max_store_bytes == 7 * 1024**3
    assert store._conversations is False


# ---- conversation decisions (pure) ---------------------------------------------------------


def test_a_saved_conversation_is_restored_on_identity_alone() -> None:
    meta = ConversationMeta(
        base="B", key=kv_conversation.key_hash("chat-A"), n_tokens=900, saved_at=0.0
    )
    assert kv_conversation.restore_decision(meta, "B", "chat-A") == "restore"
    assert kv_conversation.restore_decision(meta, "other base", "chat-A") == "base_mismatch"
    assert kv_conversation.restore_decision(meta, "B", "chat-B") == "key_mismatch"
    assert kv_conversation.restore_decision(None, "B", "chat-A") == "no_file"


def test_a_restore_is_judged_by_what_its_first_request_reused() -> None:
    assert kv_conversation.judge(30_000, 40_000) == "hit"
    assert kv_conversation.judge(6_000, 40_000) == "partial"  # more than the persona alone
    assert kv_conversation.judge(100, 40_000) == "miss"


def test_a_torn_or_foreign_claim_is_never_trusted() -> None:
    good = ConversationMeta("B", "k" * 32, 10, 1.0)
    assert ConversationMeta.from_json(good.to_json()) == good
    assert ConversationMeta.from_json("{") is None
    assert ConversationMeta.from_json('{"v": 1}') is None, "pre-review claims are not trusted"
    assert (
        ConversationMeta.from_json(good.to_json().replace('"n_tokens": 10', '"n_tokens": 0'))
        is None
    )


def test_a_hold_is_saved_only_while_the_slot_still_reads_as_it() -> None:
    hold = ConversationHold("k", "B", input_tokens=1000, output_tokens=200, dirty=True, at=0)
    assert hold.still_in_slot(1000) and hold.still_in_slot(1199)
    assert not hold.still_in_slot(999) and not hold.still_in_slot(5000)
    restored = ConversationHold("k", "B", None, None, dirty=False, at=0)
    assert not restored.still_in_slot(1000)


# ---- conversation save / restore through the store ------------------------------------------


def _turn(
    store: KvPrefixStore,
    gw: FakeGateway,
    key: str,
    n_in: int,
    *,
    cached: int = 0,
    seq: int | None = None,
    tools: tuple[str, ...] = (),
) -> None:
    """One interactive turn as the router reports it, leaving slot 0 holding prompt + answer."""
    fp = store.identity_of(FLASH, "persona", TOOLS, None)
    store.note_conversation_turn(
        FLASH,
        key,
        fingerprint=fp,
        input_tokens=n_in,
        output_tokens=300,
        cached_tokens=cached,
        seq=seq,
        tool_names=tools,
        slot=0,
    )
    gw.slot_state = _slots(s0=n_in + 299)


async def _prepare(store: KvPrefixStore, key: str | None) -> bool:
    restored, _seq = await store.prepare_conversation(FLASH, key, "persona", TOOLS, None, slot=0)
    return restored


def _claim(root: Path, name: str) -> ConversationMeta:
    meta = ConversationMeta.from_json((_folder(root) / f"{name}.meta").read_text())
    assert meta is not None
    return meta


async def test_repurposing_the_slot_saves_the_leaving_conversation_and_it_comes_back(
    root: Path,
) -> None:
    store, gw = _store(root)
    await _prime_and_save(store, gw, SlotRole.INTERACTIVE)  # jerv's own prefix is on disk too
    gw.saved.clear()
    _turn(store, gw, "chat-A", 40_000)
    # Another conversation speaks: chat-A is saved off slot 0 first.
    assert not await _prepare(store, "chat-B")
    assert [s for s, _ in gw.saved] == [0]
    name = gw.saved[0][1]
    assert kv_conversation.is_conversation_file(name)
    claim = _claim(root, name)
    assert claim.key == kv_conversation.key_hash("chat-A") and claim.n_tokens == 40_299
    assert "chat-A" not in (_folder(root) / f"{name}.meta").read_text(), "only a hash on disk"
    _turn(store, gw, "chat-B", 31_000)
    # chat-A speaks again — whatever its message list looks like now: restored first.
    gw.restore_n = 40_299
    assert await _prepare(store, "chat-A")
    assert gw.restored[-1] == (0, name)
    assert store._counters.get("conversation_restored") == 1
    # The keeper's prefix restore must not overwrite the never-used slot meanwhile.
    gw.slot_state = _slots()
    assert not await store.restore_if_lost(
        FLASH, "persona", TOOLS, role=SlotRole.INTERACTIVE, slot=AT[SlotRole.INTERACTIVE]
    )


async def test_the_first_request_after_a_restore_is_judged_and_misses_retire_the_file(
    root: Path,
) -> None:
    store, gw = _store(root)
    _turn(store, gw, "chat-A", 40_000)
    await _prepare(store, "chat-B")
    name = gw.saved[0][1]
    gw.restore_n = 40_299
    for attempt in range(kv_conversation.MISS_LIMIT):
        _turn(store, gw, "chat-B", 31_000)
        assert await _prepare(store, "chat-A")
        _turn(store, gw, "chat-A", 40_000, cached=200)  # reused almost nothing
        await asyncio.gather(*store._tasks)
        if attempt < kv_conversation.MISS_LIMIT - 1:
            assert _claim(root, name).misses == attempt + 1
            await _prepare(store, "chat-B")  # chat-A leaves again: re-saved, streak carried
            assert _claim(root, name).misses == attempt + 1
    assert not (_folder(root) / name).exists(), "dropped after MISS_LIMIT misses in a row"
    assert store._counters.get("conversation_restore_miss") == kv_conversation.MISS_LIMIT
    saves = len(gw.saved)
    await _prepare(store, "chat-B")
    assert len(gw.saved) == saves, "an unhelpful conversation is not written again"


async def test_a_hit_is_counted_and_resets_the_misses(root: Path) -> None:
    store, gw = _store(root)
    _turn(store, gw, "chat-A", 40_000)
    await _prepare(store, "chat-B")
    name = gw.saved[0][1]
    kv_prefix._write_meta(
        str(_folder(root) / name), dataclasses.replace(_claim(root, name), misses=2)
    )
    _turn(store, gw, "chat-B", 31_000)
    gw.restore_n = 40_299
    assert await _prepare(store, "chat-A")
    _turn(store, gw, "chat-A", 41_000, cached=40_100)
    await asyncio.gather(*store._tasks)
    assert store._counters.get("conversation_restore_hit") == 1
    assert _claim(root, name).misses == 0


async def test_the_same_conversation_needs_nothing(root: Path) -> None:
    store, gw = _store(root)
    _turn(store, gw, "chat-A", 40_000)
    assert not await _prepare(store, "chat-A")
    assert gw.saved == [] and gw.restored == []
    assert store._counters.get("conversation_held") == 1


async def test_a_slot_that_moved_on_is_never_saved_under_the_conversations_name(
    root: Path,
) -> None:
    store, gw = _store(root)
    _turn(store, gw, "chat-A", 40_000)
    gw.slot_state = _slots(s0=5_000)  # something else ran in slot 0 since
    await _prepare(store, "chat-B")
    assert gw.saved == []
    assert store._counters.get("conversation_slot_moved") == 1


async def test_a_missing_or_foreign_file_is_not_restored(root: Path) -> None:
    store, gw = _store(root)
    assert not await _prepare(store, "chat-C")
    assert store._counters.get("conversation_no_file") == 1
    assert gw.restored == []


async def test_a_restore_that_returns_the_wrong_count_drops_the_file(root: Path) -> None:
    store, gw = _store(root)
    _turn(store, gw, "chat-A", 40_000)
    await _prepare(store, "chat-B")
    name = gw.saved[0][1]
    gw.restore_n = 12
    assert not await _prepare(store, "chat-A")
    assert not (_folder(root) / name).exists()


async def test_a_failed_restore_is_a_miss_not_a_deletion(root: Path) -> None:
    store, gw = _store(root)
    _turn(store, gw, "chat-A", 40_000)
    await _prepare(store, "chat-B")
    name = gw.saved[0][1]
    gw.restore_error = LocalGatewayError(
        "Unable to restore slot: No available space in KV cache or invalid slot save file"
    )
    assert not await _prepare(store, "chat-A")
    assert (_folder(root) / name).exists()
    assert _claim(root, name).misses == 1


async def test_turning_the_cache_off_deletes_every_conversation_file(root: Path) -> None:
    store, gw = _store(root)
    fp = await _prime_and_save(store, gw, SlotRole.INTERACTIVE)
    _turn(store, gw, "chat-A", 40_000)
    await _prepare(store, "chat-B")
    store.configure(conversations=False)
    assert await store.clear_conversations() == 1
    assert [p.name for p in _folder(root).glob("*.kvslot")] == [f"{fp}.kvslot"], "prefix stays"
    _turn(store, gw, "chat-A", 40_000)
    assert not await _prepare(store, "chat-B")
    assert len(gw.saved) == 2  # the prime and the first conversation; nothing since


async def test_a_deleted_session_loses_its_files_under_every_identity(root: Path) -> None:
    store, gw = _store(root)
    _turn(store, gw, "chat-A", 40_000)
    await _prepare(store, "chat-B")
    _turn(store, gw, "chat-B", 31_000)
    await _prepare(store, "chat-C")
    assert len(list(_folder(root).glob("c-*.kvslot"))) == 2
    assert await store.forget_conversation("chat-A") == 1
    remaining = [_claim(root, p.name).key for p in _folder(root).glob("c-*.kvslot")]
    assert remaining == [kv_conversation.key_hash("chat-B")]


async def test_a_turn_that_ran_a_location_or_mail_tool_never_reaches_disk(root: Path) -> None:
    store, gw = _store(root)
    _turn(store, gw, "chat-A", 40_000)
    await _prepare(store, "chat-B")  # saved before it was tainted
    _turn(store, gw, "chat-B", 31_000)
    gw.restore_n = 40_299
    assert await _prepare(store, "chat-A"), "chat-A's file restores while it is still clean"
    _turn(store, gw, "chat-A", 41_000, tools=("current_location",))
    await asyncio.gather(*store._tasks)
    assert not list(_folder(root).glob("c-*.kvslot")) or all(
        _claim(root, p.name).key != kv_conversation.key_hash("chat-A")
        for p in _folder(root).glob("c-*.kvslot")
    )
    gw.saved.clear()
    _turn(store, gw, "chat-A", 42_000)
    await _prepare(store, "chat-B")
    assert gw.saved == [], "a tainted conversation is never saved again"


async def test_a_claim_from_a_superseded_request_is_ignored(root: Path) -> None:
    store, gw = _store(root)
    _restored, mine = await store.prepare_conversation(
        FLASH, "chat-A", "persona", TOOLS, None, slot=0
    )
    # chat-B took the slot
    await store.prepare_conversation(FLASH, "chat-B", "persona", TOOLS, None, slot=0)
    _turn(store, gw, "chat-A", 40_000, seq=mine)
    assert (FLASH, AT[SlotRole.INTERACTIVE]) not in store._conv_hold
    assert store._counters.get("conversation_claim_superseded") == 1


async def test_an_idle_conversation_is_saved_by_the_keeper_tick(root: Path) -> None:
    store, gw = _store(root)
    _turn(store, gw, "chat-A", 40_000)
    assert not await store.save_idle_conversation(FLASH), "not idle yet"
    assert await store.save_idle_conversation(FLASH, idle_s=0)
    assert not await store.save_idle_conversation(FLASH, idle_s=0), "saved once, not every tick"
    assert len(gw.saved) == 1


async def test_an_abandoned_stream_drops_the_claim(root: Path) -> None:
    store, gw = _store(root)
    _turn(store, gw, "chat-A", 40_000)
    store.note_conversation_abandoned(FLASH, slot=0)
    await _prepare(store, "chat-B")
    assert gw.saved == []


async def test_every_save_deletes_the_old_sidecar_first_so_its_presence_is_proof(
    root: Path,
) -> None:
    store, gw = _store(root)
    _turn(store, gw, "chat-A", 40_000)
    await _prepare(store, "chat-B")
    name = gw.saved[0][1]
    assert (_folder(root) / f"{name}.ckpt").exists()
    gw.patched = False  # the image was rebuilt stock
    _turn(store, gw, "chat-B", 31_000)
    gw.restore_n = 40_299
    await _prepare(store, "chat-A")
    _turn(store, gw, "chat-A", 41_000, cached=40_000)
    await _prepare(store, "chat-B")
    assert store._counters.get("patch_absent") == 1
    assert store.identity_of(FLASH, "persona", TOOLS, None) is None


async def test_a_role_prefix_is_resaved_once_per_process_to_reprove_the_patch(
    root: Path,
) -> None:
    store, gw = _store(root)
    await _prime_and_save(store, gw, SlotRole.INTERACTIVE)
    # A new process (an Update, possibly a stock rebuild) finds the file and its old sidecar.
    fresh, gw2 = _store(root, patched=False)
    gw2.slot_state = _slots(s0=PRIME)
    assert not await fresh.save_after_prime(
        FLASH, "persona", TOOLS, PRIME, role=SlotRole.INTERACTIVE, slot=AT[SlotRole.INTERACTIVE]
    )
    assert fresh._counters.get("patch_absent") == 1


async def test_a_save_that_would_crowd_the_volume_is_skipped(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(kv_prefix, "_free_bytes", lambda _folder: 10 * 1024**3)
    store, gw = _store(root)
    gw.slot_state = _slots(s0=PRIME)
    assert not await store.save_after_prime(
        FLASH, "persona", TOOLS, PRIME, role=SlotRole.INTERACTIVE, slot=AT[SlotRole.INTERACTIVE]
    )
    assert gw.saved == []
    assert store._counters.get("save_skipped_low_disk") == 1


async def test_the_state_read_shows_roles_conversations_and_hit_counts(root: Path) -> None:
    store, gw = _store(root)
    await _prime_and_save(store, gw, SlotRole.INTERACTIVE)
    gw.slot_state = _slots()
    await store.restore_if_lost(
        FLASH, "persona", TOOLS, role=SlotRole.SCHEDULED, slot=AT[SlotRole.SCHEDULED]
    )
    _turn(store, gw, "chat-A", 40_000)
    state: Any = await store.snapshot()
    roles = {(r["model"], r["role"]): r for r in state["roles"]}
    assert roles[(FLASH, "scheduled")]["warm_slot"] == 2
    by_slot = {(r["model"], r["slot"]): r for r in state["slots"]}
    assert by_slot[(FLASH, 2)]["state"] == "warm" and by_slot[(FLASH, 2)]["role"] == "scheduled"
    assert by_slot[(FLASH, 2)]["restored_unused"] is True
    assert by_slot[(FLASH, 0)]["conversation"] is None, "the turn named no chat"
    assert state["slot_idle_timeout_s"] == 12 * 3600 == store.idle_timeout_s
    store.configure(idle_timeout_s=6 * 3600.0)
    assert store.idle_timeout_s == 6 * 3600, "the Context sheet reads the live value"
    conv = state["conversations"]
    assert conv["enabled"] is True
    assert conv["held"][0]["unsaved"] is True
    assert state["summary"]["hits"] == 1


# ---- the restore gate (a passing slot probe for the running server) -------------------------


async def test_nothing_is_restored_until_a_probe_passes_but_saves_still_happen(root: Path) -> None:
    store, gw = _store(root, gate=None)
    fp = await _prime_and_save(store, gw, SlotRole.INTERACTIVE)
    assert (_folder(root) / f"{fp}.kvslot").exists(), "saves are not gated"
    gw.slot_state = _slots()
    assert not await store.restore_if_lost(
        FLASH, "persona", TOOLS, role=SlotRole.INTERACTIVE, slot=AT[SlotRole.INTERACTIVE]
    )
    assert gw.restored == []
    assert store._counters.get("restore_gated_awaiting_probe") == 1
    state: Any = await store.snapshot([(FLASH, "persona", TOOLS, None)])
    assert state["restore_gate"] == {FLASH: "awaiting_probe"}
    # The probe passes: the next read opens the gate.
    _record_gate(root, "passed")
    store.forget_gate(FLASH)
    assert await store.restore_if_lost(
        FLASH, "persona", TOOLS, role=SlotRole.INTERACTIVE, slot=AT[SlotRole.INTERACTIVE]
    )


async def test_a_failed_probe_keeps_restores_off_and_says_so(root: Path) -> None:
    store, gw = _store(root, gate="failed")
    await _prime_and_save(store, gw, SlotRole.INTERACTIVE)
    gw.slot_state = _slots()
    assert not await store.restore_if_lost(
        FLASH, "persona", TOOLS, role=SlotRole.SCHEDULED, slot=AT[SlotRole.SCHEDULED]
    )
    assert await store.restore_gate(FLASH) == "failed"
    assert store.gate_states() == {FLASH: "failed"}


async def test_a_new_build_needs_a_new_probe(root: Path) -> None:
    store, gw = _store(root, gate="passed")
    await _prime_and_save(store, gw, SlotRole.INTERACTIVE)
    gw.build = "b10000-newer"  # the image was rebuilt on another commit
    store.forget_gate()
    gw.slot_state = _slots()
    assert await store.restore_gate(FLASH) == "awaiting_probe"
    assert not await store.restore_if_lost(
        FLASH, "persona", TOOLS, role=SlotRole.INTERACTIVE, slot=AT[SlotRole.INTERACTIVE]
    )


async def test_a_reload_forgets_the_gate(root: Path) -> None:
    store, gw = _store(root, gate="passed")
    assert await store.restore_gate(FLASH) == "passed"
    gw.build = "b10000-newer"
    store.note_prefix_lost(FLASH)  # an unload / reload / pool resize
    assert await store.restore_gate(FLASH) == "awaiting_probe"


async def test_an_unreadable_build_reads_as_unproven(root: Path) -> None:
    store, gw = _store(root, gate="passed")

    async def _boom(served: str) -> dict[str, object]:
        raise LocalGatewayError("not resident")

    gw.props = _boom  # type: ignore[method-assign]
    assert await store.restore_gate(FLASH) == "awaiting_probe"


async def test_conversation_restores_wait_for_the_probe_too(root: Path) -> None:
    store, gw = _store(root, gate=None)
    _turn(store, gw, "chat-A", 40_000)
    await _prepare(store, "chat-B")
    assert len(gw.saved) == 1, "the leaving conversation is still saved"
    assert not await _prepare(store, "chat-A")
    assert gw.restored == []


def test_a_model_without_the_gate_has_none(root: Path) -> None:
    store, _gw = _store(root)
    assert asyncio.run(store.restore_gate("gpt-oss-120b")) is None


# ---- privacy scope ------------------------------------------------------------------------------


def test_only_chats_that_cannot_hold_firewalled_data_get_files() -> None:
    def allowed(**over: Any) -> bool:
        kw: dict[str, Any] = {
            "reads_knowledge_base": False,
            "persona_tools": frozenset({"web_search", "current_location"}),
            "domain_scopes": ("general",),
            "subject_ids": (),
            "tools_ran": ("web_search",),
        }
        kw.update(over)
        return kv_conversation.cache_allowed(**kw)

    assert allowed()
    assert allowed(domain_scopes=())
    # A Brain/curator chat reads the knowledge base: never on disk.
    assert not allowed(reads_knowledge_base=True)
    # A wildcard allowlist could reach anything; a mail-holding persona (the archivist) never.
    assert not allowed(persona_tools=None)
    assert not allowed(persona_tools=frozenset({"gmail_search"}))
    for domain in ("health", "finance", "location", "something-new"):
        assert not allowed(domain_scopes=("general", domain))
    assert not allowed(subject_ids=("s-1",))
    # Once a location, mail or records tool has run in it, never.
    for tool in ("current_location", "where_was_i", "weather", "gmail_read", "read_labs"):
        assert not allowed(tools_ran=("web_search", tool))


# ---- races against forget / clear (a claim must never outlive its conversation) ---------------


class _Parked:
    """Parks `prepare_conversation` at its engine refresh — the await between snapshotting the
    claim and saving it — so a forget or a clear can land inside that window."""

    def __init__(self, store: KvPrefixStore) -> None:
        self.entered = asyncio.Event()
        self.release = asyncio.Event()
        self._store = store
        self._calls = 0

    async def __call__(self) -> None:
        self._calls += 1
        if self._calls == 1:
            self.entered.set()
            await self.release.wait()


async def _race(store: KvPrefixStore, interfere: Any) -> None:
    parked = _Parked(store)
    store._refresh_engine = parked  # type: ignore[method-assign]
    task = asyncio.create_task(_prepare(store, "chat-B"))
    await parked.entered.wait()
    await interfere()
    parked.release.set()
    await task


async def test_a_forget_inside_the_prepare_window_is_not_undone_by_its_save(root: Path) -> None:
    store, gw = _store(root)
    _turn(store, gw, "chat-A", 40_000)
    await _race(store, lambda: store.forget_conversation("chat-A"))
    assert gw.saved == [], "a deleted chat's claim was saved after the delete"
    assert not list(_folder(root).glob("c-*.kvslot"))


async def test_a_clear_inside_the_prepare_window_is_not_undone_by_its_save(root: Path) -> None:
    store, gw = _store(root)
    _turn(store, gw, "chat-A", 40_000)

    async def turn_off() -> None:
        store.configure(conversations=False)
        await store.clear_conversations()
        store.configure(conversations=True)  # even switched straight back on

    await _race(store, turn_off)
    assert gw.saved == []


async def test_a_turn_still_streaming_at_the_delete_claims_nothing(root: Path) -> None:
    store, gw = _store(root)
    await store.forget_conversation("chat-A")  # deleted while its turn was in flight
    _turn(store, gw, "chat-A", 40_000)  # ... which then completes
    assert (FLASH, AT[SlotRole.INTERACTIVE]) not in store._conv_hold
    assert not await store.save_idle_conversation(FLASH, idle_s=0)
    await _prepare(store, "chat-B")
    assert gw.saved == []


# ---- restore cells reserved in the guard's own decision ----------------------------------------


async def test_a_restores_cells_are_held_by_the_guard_while_it_streams(root: Path) -> None:
    gw = FakeGateway(_folder(root))
    guard = KvPoolGuard(gw.slots, _no_erase)
    store = KvPrefixStore(
        gw,  # type: ignore[arg-type]
        str(root),
        engine=engines.FLASH_NEXT,
        conversations=True,
        pool_guard=guard,
    )
    _record_gate(root, "passed")
    await _prime_and_save(store, gw, SlotRole.INTERACTIVE)
    gw.slot_state = _slots()
    seen: list[int] = []
    restore = gw.restore_slot

    async def watching(served: str, slot_id: int, filename: str) -> dict[str, object]:
        seen.append(guard._pending_on(FLASH, slot_id))
        return await restore(served, slot_id, filename)

    gw.restore_slot = watching  # type: ignore[method-assign]
    assert await store.restore_if_lost(
        FLASH, "persona", TOOLS, role=SlotRole.SCHEDULED, slot=AT[SlotRole.SCHEDULED]
    )
    assert seen == [PRIME], "the cells were held while the file streamed"
    assert guard._pending_on(FLASH, 2) == 0, "released after: the restored charge took over"
    assert guard._restored[(FLASH, 2)] == PRIME
    # A failed restore releases its hold and charges nothing.
    gw.restore_error = LocalGatewayError("boom")
    store.note_slot_erased(FLASH, 2)
    guard.forget_restored(FLASH)
    assert not await store.restore_if_lost(
        FLASH, "persona", TOOLS, role=SlotRole.SCHEDULED, slot=AT[SlotRole.SCHEDULED]
    )
    assert guard._pending_on(FLASH, 2) == 0 and (FLASH, 2) not in guard._restored


async def _no_erase(model: str, slot: int) -> bool:
    raise AssertionError("nothing needs erasing")


# ---- the warm slot pool: placement, re-warm, idle release (WARM_SLOT_POOL_PLAN S1) ----------


def _chat_turn(store: KvPrefixStore, gw: FakeGateway, slot: int, key: str, n: int) -> None:
    """A jerv chat turn for `key` run in `slot`, leaving it holding `n` tokens."""
    fp = store.identity_of(FLASH, "persona", TOOLS, None)
    store.note_agent_turn(
        FLASH, n, fingerprint=fp, role=SlotRole.INTERACTIVE, chat_key=key, slot=slot
    )
    store.note_conversation_turn(
        FLASH,
        key,
        fingerprint=fp,
        input_tokens=n - 300,
        output_tokens=300,
        role=SlotRole.INTERACTIVE,
        slot=slot,
    )
    for s in gw.slot_state:
        if s["id"] == slot:
            s["n_prompt_tokens"] = n - 1


async def test_a_new_chat_takes_the_warm_slot_and_jerv_is_rewarmed_elsewhere(root: Path) -> None:
    store, gw = _store(root)
    woken: list[str] = []
    store.add_rewarm_listener(woken.append)
    await _prime_and_save(store, gw, SlotRole.INTERACTIVE)  # slot 0 is jerv's warm slot
    assert store.warm_slot(FLASH, SlotRole.INTERACTIVE) == 0
    slot = store.place_now(FLASH, SlotRole.INTERACTIVE, "chat-1")
    assert slot == 0 and woken == [FLASH]
    assert store.rewarm_due(FLASH, SlotRole.INTERACTIVE)
    _chat_turn(store, gw, 0, "chat-1", 47_000)
    await store.release(FLASH, 0)
    # The follow-up finds its own conversation, wherever it is.
    assert store.place_now(FLASH, SlotRole.INTERACTIVE, "chat-1") == 0
    await store.release(FLASH, 0)
    # The keeper's tick (after the chat's quiet window) restores jerv into a free slot.
    store._chat_at[FLASH] = time.monotonic() - 3600
    gw.restored.clear()
    assert not await store.rewarm(FLASH, SlotRole.INTERACTIVE, "persona", TOOLS)
    warm = store.warm_slot(FLASH, SlotRole.INTERACTIVE)
    assert warm is not None and warm != 0
    assert [s for s, _ in gw.restored] == [warm]
    assert gw.erased == [], "a known-empty slot needs no erase"
    assert not store.rewarm_due(FLASH, SlotRole.INTERACTIVE)
    # A second chat takes the new warm slot; the first keeps its own.
    assert store.place_now(FLASH, SlotRole.INTERACTIVE, "chat-2") == warm


async def test_a_rewarm_waits_for_the_chat_to_go_quiet(root: Path) -> None:
    store, gw = _store(root)
    await _prime_and_save(store, gw, SlotRole.INTERACTIVE)
    store.place_now(FLASH, SlotRole.INTERACTIVE, "chat-1")
    await store.release(FLASH, 0)
    assert not await store.rewarm(FLASH, SlotRole.INTERACTIVE, "persona", TOOLS)
    assert gw.restored == [] and store._counters.get("rewarm_waiting_quiet") == 1


async def test_a_rewarm_no_file_can_serve_is_handed_back_for_a_prime(root: Path) -> None:
    store, gw = _store(root)
    slots = store._map_of(FLASH)
    assert slots is not None and slots.warm_slot(SlotRole.INGEST) is None
    assert await store.rewarm(FLASH, SlotRole.INGEST, "ingest base", TOOLS, quiet=False)
    assert gw.restored == []
    # A role without a stable prefix is never due one.
    assert not await store.rewarm(FLASH, SlotRole.RESEARCH, "research", TOOLS, quiet=False)


async def test_a_rewarm_never_touches_a_slot_of_unknown_content(root: Path) -> None:
    """After an api restart the engine may still hold conversations the map knows nothing
    of: the re-warm only goes where a read shows nothing, never over unknown content."""
    store, gw = _store(root)
    fp = await _prime_and_save(store, gw, SlotRole.INTERACTIVE)
    restarted, gw2 = _store(root)
    gw2.slot_state = [
        {"id": i, "is_processing": False, "n_prompt_tokens": 20_000}
        for i in range(FLASH_NEXT_POOL.n_slots)
    ]
    assert restarted.identity_of(FLASH, "persona", TOOLS, None) == fp
    assert not await restarted.rewarm(FLASH, SlotRole.INTERACTIVE, "persona", TOOLS, quiet=False)
    assert gw2.restored == [] and gw2.erased == []
    assert restarted._counters.get("rewarm_no_idle_slot") == 1
    # Slot 5 reads empty: that one is used.
    gw2.slot_state[5]["n_prompt_tokens"] = 0
    assert not await restarted.rewarm(FLASH, SlotRole.INTERACTIVE, "persona", TOOLS, quiet=False)
    assert [s for s, _ in gw2.restored] == [5]


async def test_idle_conversations_are_saved_then_released_oldest_first(root: Path) -> None:
    store, gw = _store(root)
    gw.slot_state = _slots()
    first = store.place_now(FLASH, SlotRole.INTERACTIVE, "chat-1")
    second = store.place_now(FLASH, SlotRole.INTERACTIVE, "chat-2")
    assert first is not None and second is not None and first != second
    _chat_turn(store, gw, first, "chat-1", 40_000)
    _chat_turn(store, gw, second, "chat-2", 30_000)
    await store.release(FLASH, first)
    await store.release(FLASH, second)
    # Not idle long enough yet.
    assert await store.release_idle_conversations(FLASH) == 0
    store.configure(idle_timeout_s=0.0)
    assert await store.release_idle_conversations(FLASH) == 2
    assert [s for s, _ in gw.saved] == [first, second], "saved oldest first"
    assert gw.erased == [first, second]
    slots = store._map_of(FLASH)
    assert slots is not None
    assert all(slots.entries[s].state.value == "free" for s in (first, second))
    # The conversation comes back from its file on its next turn.
    gw.restore_n = 39_999
    again = store.place_now(FLASH, SlotRole.INTERACTIVE, "chat-1")
    assert again is not None
    restored, _ = await store.prepare_conversation(
        FLASH, "chat-1", "persona", TOOLS, None, slot=again
    )
    assert restored


async def test_a_conversation_still_running_is_never_released(root: Path) -> None:
    store, gw = _store(root)
    gw.slot_state = _slots()
    slot = store.place_now(FLASH, SlotRole.INTERACTIVE, "chat-1")
    assert slot is not None
    _chat_turn(store, gw, slot, "chat-1", 40_000)
    assert await store.release_idle_conversations(FLASH, timeout_s=0.0) == 0
    assert gw.erased == []
    await store.release(FLASH, slot)
    assert await store.release_idle_conversations(FLASH, timeout_s=0.0) == 1


async def test_a_full_pool_reclaims_the_oldest_idle_conversation(root: Path) -> None:
    store, gw = _store(root)
    gw.slot_state = _slots()
    placed = []
    for n in range(FLASH_NEXT_POOL.n_slots):
        slot = store.place_now(FLASH, SlotRole.INTERACTIVE, f"chat-{n}")
        assert slot is not None
        _chat_turn(store, gw, slot, f"chat-{n}", 20_000)
        placed.append(slot)
    assert store.place_now(FLASH, SlotRole.INTERACTIVE, "one-too-many") is None, "all busy"
    for slot in placed:
        await store.release(FLASH, slot)
    oldest = placed[0]
    assert store.place_now(FLASH, SlotRole.INTERACTIVE, "chat-new") == oldest
    await asyncio.gather(*store._tasks)
    assert [s for s, _ in gw.saved] == [oldest], "the reclaimed conversation was saved first"


async def test_place_waits_then_reports_a_busy_pool(root: Path) -> None:
    from jbrain.llm.kv_pool_guard import KvPoolBusyError

    store, _gw = _store(root)
    for n in range(FLASH_NEXT_POOL.n_slots):
        assert store.place_now(FLASH, SlotRole.RESEARCH, f"run-{n}") is not None
    with pytest.raises(KvPoolBusyError):
        await store.place(FLASH, SlotRole.RESEARCH, "late", wait_s=0.0, poll_s=0.0)
    assert await store.place("gpt-oss-120b", SlotRole.RESEARCH, None, wait_s=0.0) is None


async def test_a_new_chat_of_another_persona_restores_its_prefix_over_the_warm_slot(
    root: Path,
) -> None:
    """The archivist's prompt leaves jerv's warm prefix at its first token, so its request
    would overwrite the slot anyway: its own prefix is restored there first (~2 s) instead
    of the whole persona and tool set being re-read."""
    store, gw = _store(root)
    await _prime_and_save(store, gw, SlotRole.INTERACTIVE)
    gw.slot_state[1]["n_prompt_tokens"] = PRIME
    assert await store.save_after_prime(
        FLASH, "archivist", MAIL_TOOLS, PRIME, role=SlotRole.INTERACTIVE, slot=1, warm=False
    )
    archivist = store.identity_of(FLASH, "archivist", MAIL_TOOLS, None)
    gw.slot_state[1]["n_prompt_tokens"] = 0
    assert store.warm_slot(FLASH, SlotRole.INTERACTIVE) == 0, "a persona prime is not warm"
    slot = store.place_now(FLASH, SlotRole.INTERACTIVE, "mail-1")
    assert slot == 0
    gw.restored.clear()
    assert await store.restore_if_lost(
        FLASH, "archivist", MAIL_TOOLS, role=SlotRole.INTERACTIVE, slot=0, for_turn=True
    )
    assert gw.erased == [0] and gw.restored == [(0, f"{archivist}.kvslot")]
    assert store._counters.get("restored_on_switch") == 1


async def test_the_same_personas_warm_prefix_is_never_replaced(root: Path) -> None:
    store, gw = _store(root)
    await _prime_and_save(store, gw, SlotRole.INTERACTIVE)
    store.place_now(FLASH, SlotRole.INTERACTIVE, "chat-1")
    gw.restored.clear()
    assert not await store.restore_if_lost(
        FLASH, "persona", TOOLS, role=SlotRole.INTERACTIVE, slot=0, for_turn=True
    )
    assert gw.erased == [] and gw.restored == []


async def test_a_saved_prefix_is_found_whatever_the_restore_gate_says(root: Path) -> None:
    store, gw = _store(root, gate="failed")
    assert not await store.has_prefix_file(FLASH, "archivist", MAIL_TOOLS, None)
    gw.slot_state[1]["n_prompt_tokens"] = PRIME
    assert await store.save_after_prime(
        FLASH, "archivist", MAIL_TOOLS, PRIME, role=SlotRole.INTERACTIVE, slot=1, warm=False
    )
    assert await store.has_prefix_file(FLASH, "archivist", MAIL_TOOLS, None)
    assert not await store.has_prefix_file(FLASH, "persona", TOOLS, None)
    assert not await store.has_prefix_file("gpt-oss-120b", "archivist", MAIL_TOOLS, None)


async def test_the_slot_view_orders_free_then_conversations_then_warm(root: Path) -> None:
    store, gw = _store(root)
    await _prime_and_save(store, gw, SlotRole.INTERACTIVE)
    gw.slot_state = _slots(s0=PRIME)
    conv = store.place_now(FLASH, SlotRole.RESEARCH, "run-1")
    assert conv is not None
    view = store.slot_view(FLASH)
    assert view is not None
    assert conv not in view.order, "a claimed slot is never offered"
    await store.release(FLASH, conv)
    view = store.slot_view(FLASH)
    assert view is not None
    assert view.order[-1] == 0 and view.order[-2] == conv
    assert view.caps[0] == FLASH_NEXT_POOL.cap(SlotRole.INTERACTIVE)
    assert view.caps[conv] == FLASH_NEXT_POOL.cap(SlotRole.RESEARCH)
    assert view.roles[0] == "interactive"


MAIL_TOOLS = [LlmTool(name="gmail_search", description="search mail", input_schema={})]


# ---- the creature's one conversation (growbot/prefix.py) --------------------------------------


def _creature_turn(store: KvPrefixStore, gw: FakeGateway, n_in: int) -> None:
    """One creature turn, leaving slot 10 holding prompt + answer."""
    store.note_conversation_turn(
        FLASH,
        "growbot:x",
        fingerprint=store.identity_of(FLASH, "persona", [], None),
        input_tokens=n_in,
        output_tokens=40,
        role=SlotRole.GROWBOT,
        slot=AT[SlotRole.GROWBOT],
    )
    gw.slot_state = _slots(s10=n_in + 39)


async def _creature_prepare(store: KvPrefixStore) -> bool:
    restored, _seq = await store.prepare_conversation(
        FLASH,
        "growbot:x",
        "persona",
        [],
        None,
        role=SlotRole.GROWBOT,
        slot=AT[SlotRole.GROWBOT],
        only_into_empty=True,
    )
    return restored


async def test_the_creatures_quiet_conversation_is_saved_and_comes_back_after_a_restart(
    root: Path,
) -> None:
    """Owner, 2026-11-19: a creature slot left quiet goes to disk, and loads back next time."""
    store, gw = _store(root)
    _creature_turn(store, gw, 30_000)
    assert await store.save_idle_conversation(FLASH, idle_s=0)
    slot, name = gw.saved[-1]
    assert slot == AT[SlotRole.GROWBOT]
    assert _claim(root, name).n_tokens == 30_039
    # The engine restarted (empty slot) and the api with it: the next turn loads it back.
    store2, gw2 = _store(root)
    gw2.restore_n = 30_039
    assert await _creature_prepare(store2)
    assert gw2.restored == [(slot, name)]


@pytest.mark.parametrize("live", [34_000, 5_000])
async def test_a_creature_slot_holding_anything_is_left_alone(root: Path, live: int) -> None:
    """Only the api restarted: the engine's slot still holds his conversation, newer than the
    file, and a restore would throw the newer turns away. Shorter counts too: a dream starts
    a new history, so a live slot can hold fewer tokens than the save from before it."""
    store, gw = _store(root)
    _creature_turn(store, gw, 30_000)
    assert await store.save_idle_conversation(FLASH, idle_s=0)
    store2, gw2 = _store(root)
    gw2.slot_state = _slots(s10=live)
    assert not await _creature_prepare(store2)
    assert gw2.restored == []
    assert store2._counters.get("conversation_skipped_slot_occupied") == 1


async def test_a_creature_slot_the_store_knew_held_another_conversation_is_taken(
    root: Path,
) -> None:
    """Another persona talked since his save: the store claimed the slot for that one, saved
    it, and his own file goes in over it."""
    store, gw = _store(root)
    _creature_turn(store, gw, 30_000)
    assert await store.save_idle_conversation(FLASH, idle_s=0)
    store.note_conversation_turn(
        FLASH,
        "growbot:y",
        fingerprint=store.identity_of(FLASH, "persona", [], None),
        input_tokens=12_000,
        output_tokens=40,
        role=SlotRole.GROWBOT,
        slot=AT[SlotRole.GROWBOT],
    )
    gw.slot_state = _slots(s10=12_039)
    gw.restore_n = 30_039
    assert await _creature_prepare(store)


# ---- the scheduled slot: one slot, many identities ----------------------------------------


def _warm_at(store: KvPrefixStore, role: SlotRole) -> int:
    """Make `AT[role]` that role's warm slot in the store's map, as a placement of its first
    keyless call would, and return it."""
    slots = store._map_of(FLASH)
    assert slots is not None
    slots.note_prefix(AT[role], role, None, time.monotonic())
    return AT[role]


async def test_a_turn_restores_its_prefix_over_another_identitys_scheduled_leftovers(
    root: Path,
) -> None:
    store, gw = _store(root)
    fp = await _prime_and_save(store, gw, SlotRole.INTERACTIVE)
    # The daily briefing (another persona) ran last in the scheduled warm slot.
    slot = _warm_at(store, SlotRole.SCHEDULED)
    gw.slot_state = _slots(s0=PRIME, s2=12_000)
    store.note_agent_turn(FLASH, 12_000, fingerprint="briefing", role=SlotRole.SCHEDULED, slot=slot)
    # The keeper's tick never replaces it: a running task's cache sits there between rounds.
    assert not await store.restore_if_lost(
        FLASH, "persona", TOOLS, role=SlotRole.SCHEDULED, slot=slot, background=True
    )
    assert gw.erased == []
    # A plan step (jerv's identity) would overwrite it anyway: its prefix comes back from disk.
    assert await store.restore_if_lost(
        FLASH, "persona", TOOLS, role=SlotRole.SCHEDULED, slot=slot, for_turn=True
    )
    assert gw.erased == [2]
    assert [s for s, _ in gw.restored] == [2]
    assert store._role_holds[(FLASH, 2)] == fp


async def test_a_slot_of_unknown_content_is_replaced_only_for_the_turn_placed_there(
    root: Path,
) -> None:
    """After an api restart the map knows nothing of slot 2's 40k. The keeper never guesses
    what it holds; a turn placed there overwrites it anyway, so its prefix may go first."""
    store, gw = _store(root)
    await _prime_and_save(store, gw, SlotRole.INTERACTIVE)
    gw.slot_state = _slots(s2=40_000)
    for background in (True, False):
        assert not await store.restore_if_lost(
            FLASH, "persona", TOOLS, role=SlotRole.SCHEDULED, slot=2, background=background
        )
    assert gw.erased == [] and gw.restored == []
    assert await store.restore_if_lost(
        FLASH, "persona", TOOLS, role=SlotRole.SCHEDULED, slot=2, for_turn=True
    )
    assert gw.erased == [2]


async def test_a_warm_slot_holding_the_same_identity_or_unknown_content_is_kept(
    root: Path,
) -> None:
    store, gw = _store(root)
    fp = await _prime_and_save(store, gw, SlotRole.INTERACTIVE)
    slot = _warm_at(store, SlotRole.SCHEDULED)
    gw.slot_state = _slots(s2=40_000)
    # Warm with a prefix nobody named: never wiped, not even for a turn.
    assert not await store.restore_if_lost(
        FLASH, "persona", TOOLS, role=SlotRole.SCHEDULED, slot=slot, for_turn=True
    )
    # jerv's own earlier plan step: the engine's cache already serves it.
    store.note_agent_turn(FLASH, 40_000, fingerprint=fp, role=SlotRole.SCHEDULED, slot=slot)
    assert not await store.restore_if_lost(
        FLASH, "persona", TOOLS, role=SlotRole.SCHEDULED, slot=slot, for_turn=True
    )
    # Only the router's restore for its own request replaces; no other caller does.
    store.note_agent_turn(FLASH, 9_000, fingerprint="briefing", role=SlotRole.SCHEDULED, slot=slot)
    assert not await store.restore_if_lost(
        FLASH, "persona", TOOLS, role=SlotRole.SCHEDULED, slot=slot, background=True
    )
    assert not await store.restore_if_lost(
        FLASH, "persona", TOOLS, role=SlotRole.SCHEDULED, slot=slot
    )
    assert gw.erased == [] and gw.restored == []


async def test_another_identitys_scheduled_turn_retires_the_restore_memo(root: Path) -> None:
    store, gw = _store(root)
    await _prime_and_save(store, gw, SlotRole.INTERACTIVE)
    gw.slot_state = _slots()
    assert await store.restore_if_lost(
        FLASH, "persona", TOOLS, role=SlotRole.SCHEDULED, slot=AT[SlotRole.SCHEDULED]
    )
    # A briefing ran over the restore before any plan step used it.
    gw.slot_state = _slots(s2=9_000)
    store.note_agent_turn(
        FLASH, 9_000, fingerprint="briefing", role=SlotRole.SCHEDULED, slot=AT[SlotRole.SCHEDULED]
    )
    assert (FLASH, AT[SlotRole.SCHEDULED]) not in store._restored_unused
    # The next plan step gets the prefix back instead of re-reading it.
    assert await store.restore_if_lost(
        FLASH, "persona", TOOLS, role=SlotRole.SCHEDULED, slot=AT[SlotRole.SCHEDULED], for_turn=True
    )
    assert [s for s, _ in gw.restored] == [2, 2]


async def test_an_erase_or_reload_forgets_what_the_scheduled_slot_held(root: Path) -> None:
    store, gw = _store(root)
    await _prime_and_save(store, gw, SlotRole.INTERACTIVE)
    store.note_agent_turn(
        FLASH, 9_000, fingerprint="briefing", role=SlotRole.SCHEDULED, slot=AT[SlotRole.SCHEDULED]
    )
    store.note_slot_erased(FLASH, 2)
    assert (FLASH, AT[SlotRole.SCHEDULED]) not in store._role_holds
    store.note_agent_turn(
        FLASH, 9_000, fingerprint="briefing", role=SlotRole.SCHEDULED, slot=AT[SlotRole.SCHEDULED]
    )
    store.note_prefix_lost(FLASH)
    assert (FLASH, AT[SlotRole.SCHEDULED]) not in store._role_holds
    # A turn whose identity could not be read leaves the slot unknown.
    store.note_agent_turn(
        FLASH, 9_000, fingerprint="briefing", role=SlotRole.SCHEDULED, slot=AT[SlotRole.SCHEDULED]
    )
    store.note_prefix_used(FLASH, None, role=SlotRole.SCHEDULED, slot=AT[SlotRole.SCHEDULED])
    assert (FLASH, AT[SlotRole.SCHEDULED]) not in store._role_holds


async def test_the_gate_fingerprint_is_what_the_last_read_was_keyed_by(root: Path) -> None:
    store, gw = _store(root, gate=None)
    assert store.gate_fingerprint_of(FLASH) is None
    assert await store.restore_gate(FLASH) == "awaiting_probe"
    assert store.gate_fingerprint_of(FLASH) == kv_prefix.gate_fingerprint(LINE, BUILD)
    assert store.current_engine() == engines.FLASH_NEXT

    async def _boom(served: str) -> dict[str, object]:
        raise LocalGatewayError("not resident")

    gw.props = _boom  # type: ignore[method-assign]
    store.forget_gate()
    assert await store.restore_gate(FLASH) == "awaiting_probe"
    assert store.gate_fingerprint_of(FLASH) is None


# ---- a returning turn and the keeper's tenders (warm slot pool review) ----------------------


class _Gate:
    """Holds one awaited gateway call open until the test lets it go."""

    def __init__(self) -> None:
        self.entered = asyncio.Event()
        self.go = asyncio.Event()

    async def wait(self) -> None:
        self.entered.set()
        await self.go.wait()


def _full_of_conversations(store: KvPrefixStore, gw: FakeGateway) -> list[int]:
    """Every slot an idle jerv conversation, oldest first; each dirty (saved on leaving)."""
    placed = []
    for n in range(FLASH_NEXT_POOL.n_slots):
        slot = store.place_now(FLASH, SlotRole.INTERACTIVE, f"chat-{n}")
        assert slot is not None
        _chat_turn(store, gw, slot, f"chat-{n}", 20_000)
        placed.append(slot)
    for slot in placed:
        store.release_slot(FLASH, slot)
    return placed


async def test_a_rewarm_reclaiming_a_conversation_yields_when_its_key_returns(root: Path) -> None:
    """The re-warm took the oldest conversation and is saving it; the chat's next turn comes
    back (rule 1 hands it the slot). The re-warm must not then free the slot under it."""
    store, gw = _store(root)
    oldest = _full_of_conversations(store, gw)[0]
    gate = _Gate()
    save = gw.save_slot

    async def slow_save(served: str, slot_id: int, filename: str) -> dict[str, object]:
        await gate.wait()
        return await save(served, slot_id, filename)

    gw.save_slot = slow_save  # type: ignore[method-assign]
    task = asyncio.create_task(store.claim_for_prime(FLASH, SlotRole.INTERACTIVE))
    await gate.entered.wait()
    assert store.place_now(FLASH, SlotRole.INTERACTIVE, "chat-0") == oldest
    gate.go.set()
    assert await task is None, "the re-warm yields to the returning turn"
    slots = store._map_of(FLASH)
    assert slots is not None
    entry = slots.entries[oldest]
    assert entry.key == "chat-0" and entry.claimed(time.monotonic()) and not entry.tending
    assert (FLASH, oldest) in store._conv_hold, "the turn still finds its conversation held"


async def test_an_idle_release_never_erases_a_slot_whose_turn_came_back(root: Path) -> None:
    """The keeper's idle release is saving a conversation when its chat returns: the turn is
    in `prepare_conversation`, with nothing pending at the guard yet. No erase."""
    store, gw = _store(root)
    slot = store.place_now(FLASH, SlotRole.INTERACTIVE, "chat-1")
    assert slot is not None
    _chat_turn(store, gw, slot, "chat-1", 40_000)
    store.release_slot(FLASH, slot)
    gate = _Gate()
    save = gw.save_slot

    async def slow_save(served: str, slot_id: int, filename: str) -> dict[str, object]:
        await gate.wait()
        return await save(served, slot_id, filename)

    gw.save_slot = slow_save  # type: ignore[method-assign]
    task = asyncio.create_task(store.release_idle_conversations(FLASH, timeout_s=0.0))
    await gate.entered.wait()
    assert store.place_now(FLASH, SlotRole.INTERACTIVE, "chat-1") == slot
    gate.go.set()
    assert await task == 0
    assert gw.erased == []
    # The turn ran and ended meanwhile: the slot was used since, so still no erase.
    store.release_slot(FLASH, slot)
    assert store._map_of(FLASH).entries[slot].key == "chat-1"  # type: ignore[union-attr]


async def test_an_idle_release_checks_again_under_the_guards_read(root: Path) -> None:
    """No save to wait on: the only await before the erase is the guard's fresh `/slots`
    read. A turn placed inside it must still stop the erase."""
    gw = FakeGateway(_folder(root))
    guard = KvPoolGuard(lambda m: gw.slots(m), gw.erase_slot)
    store = KvPrefixStore(
        gw,  # type: ignore[arg-type]
        str(root),
        engine=engines.FLASH_NEXT,
        conversations=False,
        pool_guard=guard,
    )
    gw.slot_state = _slots()
    slot = store.place_now(FLASH, SlotRole.INTERACTIVE, "chat-1")
    assert slot is not None
    store.note_agent_turn(FLASH, 40_000, role=SlotRole.INTERACTIVE, chat_key="chat-1", slot=slot)
    store.release_slot(FLASH, slot)
    gate = _Gate()
    read = gw.slots

    async def slow_read(served: str) -> list[dict[str, object]]:
        await gate.wait()
        return await read(served)

    gw.slots = slow_read  # type: ignore[method-assign]
    task = asyncio.create_task(store.release_idle_conversations(FLASH, timeout_s=0.0))
    await gate.entered.wait()
    assert store.place_now(FLASH, SlotRole.INTERACTIVE, "chat-1") == slot
    gate.go.set()
    assert await task == 0 and gw.erased == []


async def test_a_persona_prime_claims_only_a_known_free_slot(root: Path) -> None:
    store, gw = _store(root)
    _full_of_conversations(store, gw)
    assert await store.claim_for_prime(FLASH, SlotRole.INTERACTIVE, free_only=True) is None
    assert gw.saved == [], "no conversation was saved to make room for it"
    slots = store._map_of(FLASH)
    assert slots is not None
    assert all(e.state.value == "conversation" and not e.tending for e in slots.entries)


async def test_placement_skips_a_slot_the_guards_fresh_read_shows_busy(root: Path) -> None:
    """A worker call whose claim lapsed (or an unpinned one) still runs in slot 0: a new call
    placed there would queue behind it in llama-server."""
    gw = FakeGateway(_folder(root))
    guard = KvPoolGuard(gw.slots, gw.erase_slot)
    store = KvPrefixStore(
        gw,  # type: ignore[arg-type]
        str(root),
        engine=engines.FLASH_NEXT,
        pool_guard=guard,
    )
    gw.slot_state = _slots()
    for s in gw.slot_state:
        s["is_processing"] = s["id"] in (0, 1)
    await guard.fits(FLASH, FLASH_NEXT_POOL, 5, 1_000)  # a read, as any pinned call makes
    assert store.place_now(FLASH, SlotRole.RESEARCH, "run-1") not in (0, 1, None)
