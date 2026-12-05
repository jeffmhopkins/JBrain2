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

FLASH = "qwen3.8-flash-next"
BUILD = "b9999-869034b"
PRIME = 29_000
TOOLS = [LlmTool(name="notes", description="read notes", input_schema={"type": "object"})]
LINE = (
    "llama-server -m /models/qwen3.8-flash-next/x.gguf -c 524288 -np 8 --kv-unified "
    f"--slot-save-path /models/{llama_swap_config.KVSLOT_DIR}/{FLASH} --port 9001"
)


def _slots(**held: int) -> list[dict[str, object]]:
    """Eight idle slots; `held` maps 's<id>' to that slot's cached token count."""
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
    gw.slot_state = _slots(**{f"s{FLASH_NEXT_POOL.slot(role)}": PRIME})
    assert await store.save_after_prime(FLASH, "persona", TOOLS, PRIME, role=role)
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
        FLASH, "persona", TOOLS, PRIME, role=SlotRole.INTERACTIVE
    )
    gw.slot_state = _slots(s0=PRIME, s3=PRIME)
    assert await store.save_after_prime(FLASH, "persona", TOOLS, PRIME, role=SlotRole.INTERACTIVE)
    assert [s for s, _ in gw.saved] == [0]


async def test_restore_targets_the_roles_slot(root: Path) -> None:
    store, gw = _store(root)
    await _prime_and_save(store, gw, SlotRole.INTERACTIVE)
    gw.slot_state = _slots(s0=PRIME + 900)  # jerv's slot holds a live conversation
    assert await store.restore_if_lost(FLASH, "persona", TOOLS, role=SlotRole.SCHEDULED)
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
    assert not await store.restore_if_lost(FLASH, "persona", TOOLS, role=SlotRole.SCHEDULED)
    gw.slot_state = _slots()
    gw.slot_state[2]["is_processing"] = True
    gw.slot_state[2]["n_prompt_tokens"] = 0
    store_busy = await store.restore_if_lost(FLASH, "persona", TOOLS, role=SlotRole.SCHEDULED)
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
    assert not await store.restore_if_lost(FLASH, "persona", TOOLS, role=SlotRole.INTERACTIVE)
    assert store._counters.get("restore_skipped_pool_full") == 1
    assert gw.restored == []


async def test_a_restored_but_unused_slot_is_not_restored_again_until_it_is_erased(
    root: Path,
) -> None:
    store, gw = _store(root)
    await _prime_and_save(store, gw, SlotRole.INTERACTIVE)
    gw.slot_state = _slots()
    assert await store.restore_if_lost(FLASH, "persona", TOOLS, role=SlotRole.SCHEDULED)
    # Restored-but-unused reads empty, for as long as it stays unused: no re-restore.
    assert not await store.restore_if_lost(FLASH, "persona", TOOLS, role=SlotRole.SCHEDULED)
    assert not await store.restore_if_lost(FLASH, "persona", TOOLS, role=SlotRole.SCHEDULED)
    # The pool guard erased it: now it is refilled.
    store.note_slot_erased(FLASH, 2)
    assert await store.restore_if_lost(FLASH, "persona", TOOLS, role=SlotRole.SCHEDULED)
    assert [s for s, _ in gw.restored] == [2, 2]


async def test_a_role_switch_does_not_read_as_identity_drift(root: Path) -> None:
    store, gw = _store(root)
    await _prime_and_save(store, gw, SlotRole.INTERACTIVE)
    gw.slot_state = _slots(s0=PRIME)
    # A research turn's own prompt has no file; that is not jerv's identity drifting.
    assert not await store.restore_if_lost(FLASH, "research base", TOOLS, role=SlotRole.RESEARCH)
    assert "identity_drift" not in store._counters
    # jerv's own identity moving still says so.
    assert not await store.restore_if_lost(FLASH, "persona v2", TOOLS, role=SlotRole.INTERACTIVE)
    assert store._counters.get("identity_drift") == 1


async def test_each_roles_memo_is_retired_by_its_own_turn(root: Path) -> None:
    store, gw = _store(root)
    fp = await _prime_and_save(store, gw, SlotRole.INTERACTIVE)
    gw.slot_state = _slots()
    assert await store.restore_if_lost(FLASH, "persona", TOOLS, role=SlotRole.INTERACTIVE)
    assert await store.restore_if_lost(FLASH, "persona", TOOLS, role=SlotRole.SCHEDULED)
    store.note_agent_turn(FLASH, PRIME + 10, fingerprint=fp, role=SlotRole.SCHEDULED)
    assert (FLASH, SlotRole.SCHEDULED) not in store._restored_unused
    assert (FLASH, SlotRole.INTERACTIVE) in store._restored_unused


# ---- the patch gate --------------------------------------------------------------------------


async def test_a_save_without_its_sidecar_proves_the_build_unpatched(root: Path) -> None:
    store, gw = _store(root, patched=False)
    gw.slot_state = _slots(s0=PRIME)
    assert not await store.save_after_prime(
        FLASH, "persona", TOOLS, PRIME, role=SlotRole.INTERACTIVE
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
    assert not await store.restore_if_lost(FLASH, "persona", TOOLS, role=SlotRole.INTERACTIVE)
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
    )
    gw.slot_state = _slots(s0=n_in + 299)


async def _prepare(store: KvPrefixStore, key: str | None) -> bool:
    restored, _seq = await store.prepare_conversation(FLASH, key, "persona", TOOLS, None)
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
    assert not await store.restore_if_lost(FLASH, "persona", TOOLS, role=SlotRole.INTERACTIVE)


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
    _restored, mine = await store.prepare_conversation(FLASH, "chat-A", "persona", TOOLS, None)
    await store.prepare_conversation(FLASH, "chat-B", "persona", TOOLS, None)  # took the slot
    _turn(store, gw, "chat-A", 40_000, seq=mine)
    assert (FLASH, SlotRole.INTERACTIVE) not in store._conv_hold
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
    store.note_conversation_abandoned(FLASH)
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
        FLASH, "persona", TOOLS, PRIME, role=SlotRole.INTERACTIVE
    )
    assert fresh._counters.get("patch_absent") == 1


async def test_a_save_that_would_crowd_the_volume_is_skipped(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(kv_prefix, "_free_bytes", lambda _folder: 10 * 1024**3)
    store, gw = _store(root)
    gw.slot_state = _slots(s0=PRIME)
    assert not await store.save_after_prime(
        FLASH, "persona", TOOLS, PRIME, role=SlotRole.INTERACTIVE
    )
    assert gw.saved == []
    assert store._counters.get("save_skipped_low_disk") == 1


async def test_the_state_read_shows_roles_conversations_and_hit_counts(root: Path) -> None:
    store, gw = _store(root)
    await _prime_and_save(store, gw, SlotRole.INTERACTIVE)
    gw.slot_state = _slots()
    await store.restore_if_lost(FLASH, "persona", TOOLS, role=SlotRole.SCHEDULED)
    _turn(store, gw, "chat-A", 40_000)
    state: Any = await store.snapshot()
    roles = {(r["model"], r["role"]): r for r in state["roles"]}
    assert roles[(FLASH, "scheduled")]["slot"] == 2
    assert roles[(FLASH, "scheduled")]["restored_unused"] is True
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
    assert not await store.restore_if_lost(FLASH, "persona", TOOLS, role=SlotRole.INTERACTIVE)
    assert gw.restored == []
    assert store._counters.get("restore_gated_awaiting_probe") == 1
    state: Any = await store.snapshot([(FLASH, "persona", TOOLS, None)])
    assert state["restore_gate"] == {FLASH: "awaiting_probe"}
    # The probe passes: the next read opens the gate.
    _record_gate(root, "passed")
    store.forget_gate(FLASH)
    assert await store.restore_if_lost(FLASH, "persona", TOOLS, role=SlotRole.INTERACTIVE)


async def test_a_failed_probe_keeps_restores_off_and_says_so(root: Path) -> None:
    store, gw = _store(root, gate="failed")
    await _prime_and_save(store, gw, SlotRole.INTERACTIVE)
    gw.slot_state = _slots()
    assert not await store.restore_if_lost(FLASH, "persona", TOOLS, role=SlotRole.SCHEDULED)
    assert await store.restore_gate(FLASH) == "failed"
    assert store.gate_states() == {FLASH: "failed"}


async def test_a_new_build_needs_a_new_probe(root: Path) -> None:
    store, gw = _store(root, gate="passed")
    await _prime_and_save(store, gw, SlotRole.INTERACTIVE)
    gw.build = "b10000-newer"  # the image was rebuilt on another commit
    store.forget_gate()
    gw.slot_state = _slots()
    assert await store.restore_gate(FLASH) == "awaiting_probe"
    assert not await store.restore_if_lost(FLASH, "persona", TOOLS, role=SlotRole.INTERACTIVE)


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
    assert (FLASH, SlotRole.INTERACTIVE) not in store._conv_hold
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
    assert await store.restore_if_lost(FLASH, "persona", TOOLS, role=SlotRole.SCHEDULED)
    assert seen == [PRIME], "the cells were held while the file streamed"
    assert guard._pending_on(FLASH, 2) == 0, "released after: the restored charge took over"
    assert guard._restored[(FLASH, 2)] == PRIME
    # A failed restore releases its hold and charges nothing.
    gw.restore_error = LocalGatewayError("boom")
    store.note_slot_erased(FLASH, 2)
    guard.forget_restored(FLASH)
    assert not await store.restore_if_lost(FLASH, "persona", TOOLS, role=SlotRole.SCHEDULED)
    assert guard._pending_on(FLASH, 2) == 0 and (FLASH, 2) not in guard._restored


async def _no_erase(model: str, slot: int) -> bool:
    raise AssertionError("nothing needs erasing")


# ---- the chat pair: two chat slots, the latest chat and the warm prefix ----------------------

A, B = SlotRole.INTERACTIVE, SlotRole.INTERACTIVE_ALT


def _chat(store: KvPrefixStore, gw: FakeGateway, role: SlotRole, key: str | None, n: int) -> None:
    """A chat turn noted in `role`'s slot, leaving it holding `n` tokens."""
    fp = store.identity_of(FLASH, "persona", TOOLS, None)
    store.note_agent_turn(FLASH, n, fingerprint=fp, role=role, chat_key=key)
    for s in gw.slot_state:
        if s["id"] == FLASH_NEXT_POOL.slot(role):
            s["n_prompt_tokens"] = n


async def _paired(root: Path, **kw: Any) -> tuple[KvPrefixStore, FakeGateway]:
    """A store whose jerv prefix is primed into chat slot A and saved (A is warm)."""
    store, gw = _store(root, **kw)
    await _prime_and_save(store, gw, A)
    return store, gw


async def _rewarm(store: KvPrefixStore, *, quiet_for: float = 3600.0) -> list[SlotRole]:
    """The keeper's re-warm, as if the chat had been quiet `quiet_for` seconds."""
    if FLASH in store._chat_at:
        store._chat_at[FLASH] = time.monotonic() - quiet_for
    return await store.rewarm_pair(FLASH, "persona", TOOLS)


async def test_a_new_chat_goes_to_the_warm_slot_and_a_follow_up_stays_with_its_chat(
    root: Path,
) -> None:
    store, gw = await _paired(root)
    assert store.pick_chat_role(FLASH, "chat-1") is A, "the warm slot"
    _chat(store, gw, A, "chat-1", 47_000)
    assert store.pick_chat_role(FLASH, "chat-1") is A, "its own live cache"
    assert store.pick_chat_role(FLASH, "chat-2") is B, "never the latest chat's slot"
    _chat(store, gw, B, "chat-2", 47_500)
    assert store.pick_chat_role(FLASH, "chat-2") is B
    assert store.pick_chat_role(FLASH, "chat-1") is A, "still live until re-warmed"
    # A request naming no chat (the omnibox, a plan continuation) also avoids the latest chat.
    assert store.pick_chat_role(FLASH, None) is A


async def test_a_model_without_a_pair_is_not_routed(root: Path) -> None:
    store, _gw = _store(root)
    assert store.pick_chat_role("gpt-oss-120b", "chat-1") is None
    assert store.warm_target("gpt-oss-120b") is None
    assert await store.rewarm_pair("gpt-oss-120b", "persona", TOOLS) == []
    assert kv_prefix.chat_role("gpt-oss-120b", A) is None
    assert kv_prefix.chat_role(FLASH, SlotRole.SCHEDULED) is None
    assert kv_prefix.chat_role(FLASH, B) is B
    assert kv_prefix.chat_role(FLASH, None) is A


async def test_the_slot_a_chat_left_is_rewarmed_erase_then_restore(root: Path) -> None:
    store, gw = await _paired(root)
    woken: list[str] = []
    store.add_pair_listener(woken.append)
    _chat(store, gw, A, "chat-1", 47_000)
    assert woken == [FLASH], "the first chat moved onto A"
    assert await _rewarm(store) == []
    assert gw.erased == [], "B was empty: a plain restore, nothing erased"
    assert gw.restored[-1][0] == 9
    assert store.pair_holdings(FLASH) == {A: "recent_conversation", B: "warm_prefix"}
    # The next new chat goes to the warm B; the slot it leaves (A) is then due a re-warm.
    assert store.pick_chat_role(FLASH, "chat-2") is B
    _chat(store, gw, B, "chat-2", 48_000)
    store.release_chat_role(FLASH, B)  # the router, as the call ends
    assert woken == [FLASH, FLASH]
    gw.restored.clear()
    assert await _rewarm(store) == []
    assert gw.erased == [0] and [s for s, _ in gw.restored] == [0]
    assert store._counters.get("rewarmed") == 1
    assert store.pair_holdings(FLASH) == {A: "warm_prefix", B: "recent_conversation"}
    snap: Any = await store.snapshot()
    assert snap["summary"]["pair_rewarms"] == 1
    rows = {r["role"]: r for r in snap["chat_pair"]}
    assert rows["interactive"]["holds"] == "warm_prefix"
    assert rows["interactive_alt"]["holds"] == "recent_conversation"
    assert rows["interactive_alt"]["conversation"] == kv_conversation.short_key("chat-2")


async def test_a_follow_up_in_the_same_chat_triggers_no_rewarm(root: Path) -> None:
    store, gw = await _paired(root)
    woken: list[str] = []
    store.add_pair_listener(woken.append)
    _chat(store, gw, A, "chat-1", 47_000)
    _chat(store, gw, A, "chat-1", 49_000)
    assert woken == [FLASH], "only the move onto A"


async def test_the_latest_chat_and_the_warm_slot_are_never_rewarmed(root: Path) -> None:
    store, gw = await _paired(root)
    _chat(store, gw, A, "chat-1", 47_000)
    await _rewarm(store)  # B warm
    gw.restored.clear()
    assert store._rewarm_due(FLASH) == []
    assert await _rewarm(store) == []
    assert gw.erased == [] and gw.restored == []


async def test_a_processing_slot_is_never_rewarmed(root: Path) -> None:
    store, gw = await _paired(root)
    _chat(store, gw, A, "chat-1", 47_000)
    await _rewarm(store)
    _chat(store, gw, B, "chat-2", 48_000)
    gw.slot_state[0]["is_processing"] = True
    gw.restored.clear()
    assert await _rewarm(store) == []
    assert gw.erased == [] and gw.restored == []
    assert store._counters.get("rewarm_skipped_busy") == 1
    assert "restore_skipped_busy" not in store._counters, "a background miss is not narrated"


async def test_a_slot_a_request_was_just_routed_to_is_not_rewarmed(root: Path) -> None:
    store, gw = await _paired(root)
    _chat(store, gw, A, "chat-1", 47_000)
    await _rewarm(store)
    _chat(store, gw, B, "chat-2", 48_000)
    # chat-1 speaks again: routed back to A, its live cache, before the keeper gets there.
    assert store.pick_chat_role(FLASH, "chat-1") is A
    assert await _rewarm(store) == []
    assert gw.erased == []
    # Its turn is noted: A holds the latest chat again, and B is the one due.
    _chat(store, gw, A, "chat-1", 50_000)
    assert store._rewarm_due(FLASH) == [B]
    store.release_chat_role(FLASH, A)  # a stray release is harmless


async def test_a_claim_is_rechecked_under_the_lock_before_the_erase(root: Path) -> None:
    store, gw = await _paired(root)
    _chat(store, gw, A, "chat-1", 47_000)
    await _rewarm(store)
    _chat(store, gw, B, "chat-2", 48_000)
    # The re-warm found A due, then a request was routed there before its erase.
    store.pick_chat_role(FLASH, "chat-1")
    assert not await store.restore_if_lost(FLASH, "persona", TOOLS, role=A, background=True)
    assert gw.erased == []
    assert store._counters.get("rewarm_skipped_claimed") == 1


async def test_a_claim_that_never_reports_back_expires(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, gw = await _paired(root)
    _chat(store, gw, A, "chat-1", 47_000)
    await _rewarm(store)
    _chat(store, gw, B, "chat-2", 48_000)
    store.pick_chat_role(FLASH, "chat-1")
    store.pick_chat_role(FLASH, "chat-1")
    store.release_chat_role(FLASH, A)
    assert store._rewarm_due(FLASH) == [], "one of two claims still stands"
    monkeypatch.setattr(kv_prefix, "CLAIM_TTL_S", 0.0)
    assert store._rewarm_due(FLASH) == [A]


async def test_after_a_restart_an_unaccounted_slot_is_never_erased(root: Path) -> None:
    store, gw = _store(root)
    await _prime_and_save(store, gw, A)
    # A fresh process beside a long-running server: both chat slots hold something unknown.
    fresh = KvPrefixStore(
        gw,  # type: ignore[arg-type]
        str(root),
        engine=engines.FLASH_NEXT,
    )
    gw.slot_state = _slots(s0=60_000, s9=55_000)
    gw.restored.clear()
    assert await fresh.rewarm_pair(FLASH, "persona", TOOLS) == []
    assert gw.erased == [] and gw.restored == []
    assert fresh.pair_holdings(FLASH) == {A: "unknown", B: "unknown"}


async def test_what_no_restore_can_serve_is_handed_back_for_a_prime(root: Path) -> None:
    store, gw = await _paired(root, gate="awaiting_probe")
    _chat(store, gw, A, "chat-1", 47_000)
    assert await _rewarm(store) == [B], "the gate holds every restore back"
    assert gw.restored == []
    # No file for this identity at all.
    store2, gw2 = _store(root)
    _chat(store2, gw2, A, "chat-1", 47_000)
    assert await store2.rewarm_pair(FLASH, "persona v2", TOOLS) == [B]


async def test_no_sidecar_hands_the_slot_back_for_a_prime(root: Path) -> None:
    store, gw = await _paired(root)
    fp = store.identity_of(FLASH, "persona", TOOLS, None)
    (_folder(root) / f"{fp}.kvslot.ckpt").unlink()
    _chat(store, gw, A, "chat-1", 47_000)
    assert await _rewarm(store) == [B]


async def test_a_prime_marks_its_slot_warm_even_out_of_the_disk_layer(root: Path) -> None:
    store, gw = _store(root, patched=False)
    gw.slot_state = _slots(s9=PRIME)
    assert not await store.save_after_prime(FLASH, "persona", TOOLS, PRIME, role=B)
    assert store.pair_holdings(FLASH)[B] == "warm_prefix", "or the keeper primes it forever"
    assert store.warm_target(FLASH) is A
    # With both warm the prime lands on the slot that is not the latest chat.
    store._mark_warm(FLASH, A)
    _chat(store, gw, B, "chat-1", 47_000)
    assert store.warm_target(FLASH) is A


async def test_a_full_pool_stops_a_rewarm_before_anything_is_erased(root: Path) -> None:
    store, gw = await _paired(root)
    _chat(store, gw, A, "chat-1", 47_000)
    await _rewarm(store)
    _chat(store, gw, B, "chat-2", 48_000)
    for busy in (3, 4):
        gw.slot_state[busy]["is_processing"] = True
        gw.slot_state[busy]["n_prompt_tokens"] = 1000
        gw.slot_state[busy]["next_token"] = [{"n_decoded": 0, "n_remain": 4096}]
    gw.restored.clear()
    assert await _rewarm(store) == []
    assert gw.erased == [] and gw.restored == []
    assert store._counters.get("restore_skipped_pool_full") == 1


async def test_a_failed_erase_restores_nothing(root: Path) -> None:
    store, gw = await _paired(root)
    _chat(store, gw, A, "chat-1", 47_000)
    await _rewarm(store)
    _chat(store, gw, B, "chat-2", 48_000)
    gw.restored.clear()
    gw.erase_result = LocalGatewayError("boom")
    assert await _rewarm(store) == []
    assert gw.restored == []
    assert store._counters.get("rewarm_erase_failed") == 1
    gw.erase_result = False  # a server that cannot erase at all
    assert await _rewarm(store) == []
    assert gw.restored == []


async def test_a_chat_reaching_an_older_chats_slot_first_replaces_it_inline(root: Path) -> None:
    """The re-warm had not run yet: chat-3 is routed to B, which still holds chat-2. Before
    dispatch its restore erases B and restores the prefix — `restored_on_switch`."""
    store, gw = await _paired(root)
    _chat(store, gw, A, "chat-1", 47_000)
    await _rewarm(store)
    _chat(store, gw, B, "chat-2", 48_000)
    _chat(store, gw, A, "chat-1", 49_000)  # chat-1 back on A: B holds chat-2, older
    assert store.pick_chat_role(FLASH, "chat-3") is B
    gw.restored.clear()
    assert await store.restore_if_lost(FLASH, "persona", TOOLS, role=B, chat_key="chat-3")
    assert gw.erased == [9] and [s for s, _ in gw.restored] == [9]
    assert store._counters.get("restored_on_switch") == 1


async def test_a_chat_returning_to_its_own_older_slot_keeps_its_cache(root: Path) -> None:
    store, gw = await _paired(root)
    _chat(store, gw, A, "chat-1", 47_000)
    await _rewarm(store)
    _chat(store, gw, B, "chat-2", 48_000)
    _chat(store, gw, A, "chat-1", 49_000)
    assert store.pick_chat_role(FLASH, "chat-2") is B, "its own live cache, though older"
    assert not await store.restore_if_lost(FLASH, "persona", TOOLS, role=B, chat_key="chat-2")
    assert gw.erased == []


async def test_the_latest_chat_is_never_replaced_inline(root: Path) -> None:
    store, gw = await _paired(root)
    _chat(store, gw, A, "chat-1", 47_000)
    assert not await store.restore_if_lost(FLASH, "persona", TOOLS, role=A, chat_key="chat-9")
    assert gw.erased == []


async def test_scheduled_and_browse_slots_are_never_replaced(root: Path) -> None:
    store, gw = await _paired(root)
    _chat(store, gw, A, "chat-1", 47_000)
    gw.slot_state[2]["n_prompt_tokens"] = 30_000
    gw.slot_state[8]["n_prompt_tokens"] = 20_000
    for role in (SlotRole.SCHEDULED, SlotRole.BROWSE):
        assert not await store.restore_if_lost(
            FLASH, "persona", TOOLS, role=role, chat_key="chat-2"
        )
    assert gw.erased == []


async def test_an_erase_or_a_reload_forgets_what_the_pair_held(root: Path) -> None:
    store, gw = await _paired(root)
    _chat(store, gw, A, "chat-1", 47_000)
    await _rewarm(store)
    store.note_slot_erased(FLASH, 0)
    assert store.pair_holdings(FLASH) == {A: "unknown", B: "warm_prefix"}
    assert store.recent_slot(FLASH) is None
    _chat(store, gw, A, "chat-1", 47_000)
    assert store.recent_slot(FLASH) == 0
    store.note_prefix_lost(FLASH)
    assert store.pair_holdings(FLASH) == {A: "unknown", B: "unknown"}


async def test_a_turn_naming_no_chat_leaves_its_slot_unknown_and_due(root: Path) -> None:
    store, gw = await _paired(root)
    _chat(store, gw, A, "chat-1", 47_000)
    await _rewarm(store)
    _chat(store, gw, B, None, 30_000)  # an omnibox turn in the warm slot
    assert store.pair_holdings(FLASH) == {A: "recent_conversation", B: "unknown"}
    assert store._rewarm_due(FLASH) == [B]
    await _rewarm(store)
    assert gw.erased == [9], "re-warmed: the latest chat is known to be on A"
    # A turn naming no chat in the latest chat's slot leaves no latest chat at all.
    _chat(store, gw, A, None, 30_000)
    assert store.recent_slot(FLASH) is None


async def test_any_chat_turn_retires_a_restore_memo_on_its_slot(root: Path) -> None:
    store, gw = await _paired(root)
    _chat(store, gw, A, "chat-1", 47_000)
    await _rewarm(store)  # B restored, unused: memo set
    assert (FLASH, B) in store._restored_unused
    # A turn of ANOTHER identity uses it — the memo would otherwise refuse B's next re-warm.
    store.note_agent_turn(FLASH, 900, fingerprint="other", role=B, chat_key="chat-2")
    assert (FLASH, B) not in store._restored_unused


async def test_a_dirty_conversation_is_saved_before_its_slot_is_rewarmed(root: Path) -> None:
    store, gw = await _paired(root, conversations=True)
    _chat(store, gw, A, "chat-1", 47_000)
    fp = store.identity_of(FLASH, "persona", TOOLS, None)
    store.note_conversation_turn(
        FLASH, "chat-1", fingerprint=fp, input_tokens=40_000, output_tokens=300, role=A
    )
    gw.slot_state[0]["n_prompt_tokens"] = 40_299
    await _rewarm(store)  # B
    _chat(store, gw, B, "chat-2", 48_000)
    gw.saved.clear()
    await _rewarm(store)
    assert [s for s, _ in gw.saved] == [0], "chat-1 reached disk first"
    assert kv_conversation.is_conversation_file(gw.saved[0][1])
    assert gw.erased == [0]


async def test_conversation_files_follow_their_pair_slot(root: Path) -> None:
    store, gw = await _paired(root, conversations=True)
    fp = store.identity_of(FLASH, "persona", TOOLS, None)
    store.note_conversation_turn(
        FLASH, "chat-2", fingerprint=fp, input_tokens=40_000, output_tokens=300, role=B
    )
    gw.slot_state = _slots(s9=40_299)
    assert (FLASH, B) in store._conv_hold
    assert await store.save_idle_conversation(FLASH, idle_s=0)
    assert [s for s, _ in gw.saved][-1] == 9
    store.note_conversation_turn(
        FLASH, "chat-2", fingerprint=fp, input_tokens=40_000, output_tokens=300, role=B
    )
    gw.saved.clear()
    # Another conversation prepared for B repurposes it: B's own chat is saved off slot 9.
    restored, _seq = await store.prepare_conversation(
        FLASH, "chat-3", "persona", TOOLS, None, role=B
    )
    assert not restored
    assert [s for s, _ in gw.saved] == [9]
    store.note_conversation_abandoned(FLASH, "chat-3", role=B)
    assert store.pair_holdings(FLASH)[B] == "recent_conversation"


async def test_through_the_pool_guard_the_erase_is_its_own_and_the_latest_chat_goes_last(
    root: Path,
) -> None:
    erased: list[int] = []

    async def erase(_model: str, slot: int) -> bool:
        erased.append(slot)
        return True

    gw = FakeGateway(_folder(root))
    guard = KvPoolGuard(gw.slots, erase)
    store = KvPrefixStore(
        gw,  # type: ignore[arg-type]
        str(root),
        engine=engines.FLASH_NEXT,
        pool_guard=guard,
    )
    _record_gate(root, "passed")
    await _prime_and_save(store, gw, A)
    _chat(store, gw, A, "chat-1", 47_000)
    await _rewarm(store)
    _chat(store, gw, B, "chat-2", 48_000)
    assert guard._eviction_order(FLASH, FLASH_NEXT_POOL)[-1] == 9, "the latest chat goes last"
    # A call of this process already placed on A: the guard refuses the erase.
    guard._hold(FLASH, 0, 999, 1000)
    assert await _rewarm(store) == []
    assert erased == []
    guard._pending.clear()
    assert await _rewarm(store) == []
    assert erased == [0]
    assert store.pair_holdings(FLASH)[A] == "warm_prefix"


async def test_the_settings_read_shows_what_each_pair_slot_holds(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from jbrain.api import llm_settings

    store, gw = await _paired(root)
    _chat(store, gw, A, "chat-1", 47_000)
    monkeypatch.setattr(kv_prefix, "_process_store", None)
    assert kv_prefix.chat_pair_holdings(FLASH) == {}
    kv_prefix.set_process_store(store)
    out = llm_settings._kv_pool_out(FLASH_NEXT_POOL, FLASH)
    assert out is not None
    by_role = {s.role: s for s in out.slots}
    assert by_role["interactive"].holds == "recent_conversation"
    assert by_role["interactive"].chat_pair is True
    assert by_role["interactive_alt"].holds == "unknown"
    assert by_role["scheduled"].holds is None and by_role["scheduled"].chat_pair is False


async def test_nothing_is_rewarmed_until_the_chat_has_been_quiet(root: Path) -> None:
    """The listener fires right after a new chat's FIRST model call; between its tool rounds
    both chat slots read idle on /slots. Only the quiet clock tells the gap from the end."""
    store, gw = await _paired(root)
    _chat(store, gw, A, "chat-1", 47_000)
    await _rewarm(store)
    assert store.pick_chat_role(FLASH, "chat-2") is B
    _chat(store, gw, B, "chat-2", 48_000)
    # Mid-call: the routed request still holds its claim.
    assert store.chat_quiet_s(FLASH) == 0.0
    store.release_chat_role(FLASH, B)
    # Between two tool rounds: the call ended a moment ago.
    assert await store.rewarm_pair(FLASH, "persona", TOOLS) == []
    assert gw.erased == []
    assert store._counters.get("rewarm_waiting_quiet") == 1
    assert await _rewarm(store, quiet_for=kv_prefix.REWARM_QUIET_S - 1) == []
    assert gw.erased == []
    # The chat has stopped.
    assert await _rewarm(store, quiet_for=kv_prefix.REWARM_QUIET_S + 1) == []
    assert gw.erased == [0]


async def test_an_unservable_slot_still_waits_for_the_quiet_window(root: Path) -> None:
    store, gw = await _paired(root, gate="awaiting_probe")
    _chat(store, gw, A, "chat-1", 47_000)
    store.pick_chat_role(FLASH, "chat-1")
    store.release_chat_role(FLASH, A)
    assert await store.rewarm_pair(FLASH, "persona", TOOLS) == [], "not quiet: no prime asked"
    assert await _rewarm(store) == [B]


async def test_a_prime_claims_its_slot_and_never_one_a_chat_holds(root: Path) -> None:
    store, gw = await _paired(root)
    _chat(store, gw, A, "chat-1", 47_000)
    assert not store.claim_for_prime(FLASH, A), "the latest chat"
    assert store.claim_for_prime(FLASH, B)
    assert not store.claim_for_prime(FLASH, B), "one prime at a time"
    assert store._rewarm_due(FLASH) == [], "a re-warm leaves a slot being primed alone"
    assert store.pair_holdings(FLASH)[B] == "unknown"
    rows = {r["role"]: r for r in (await store.snapshot())["chat_pair"]}  # type: ignore[index]
    assert rows["interactive_alt"]["priming"] is True
    store.release_prime(FLASH, B)
    assert store._rewarm_due(FLASH) == [B]
    # A chat routed there first (claimed): the prime is refused.
    store.pick_chat_role(FLASH, "chat-2")
    assert not store.claim_for_prime(FLASH, B)
    assert store.claim_for_prime("gpt-oss-120b", A), "nothing to claim off a pair"


async def test_the_last_check_before_a_prime_sees_a_chat_that_arrived_meanwhile(
    root: Path,
) -> None:
    store, gw = await _paired(root)
    _chat(store, gw, A, "chat-1", 47_000)
    store._chat_at[FLASH] = time.monotonic() - 3600
    assert store.prime_target_free(FLASH, B)
    assert not store.prime_target_free(FLASH, A), "the latest chat"
    # During the prepare's save window a chat is routed to B …
    assert store.pick_chat_role(FLASH, "chat-2") is B
    assert not store.prime_target_free(FLASH, B)
    store.release_chat_role(FLASH, B)
    assert not store.prime_target_free(FLASH, B), "… and the chat is not quiet yet"
    store._chat_at[FLASH] = time.monotonic() - 3600
    assert store.prime_target_free(FLASH, B)
    assert store.prime_target_free(FLASH, SlotRole.SCHEDULED), "not a pair slot"
    assert store.prime_target_free("gpt-oss-120b", A)


async def test_a_prime_overtaken_by_a_chat_does_not_mark_the_chat_warm(root: Path) -> None:
    """A chat queued behind a prime on the same slot, and noted before the prime's save: the
    slot is that chat's, the latest conversation — never warm."""
    store, gw = await _paired(root)
    _chat(store, gw, A, "chat-1", 47_000)
    _chat(store, gw, B, "chat-2", 48_000)
    gw.slot_state = _slots(s0=47_000, s9=PRIME)
    await store.save_after_prime(FLASH, "persona", TOOLS, PRIME, role=B)
    assert store.pair_holdings(FLASH)[B] == "recent_conversation"
    store.pick_chat_role(FLASH, "chat-1")  # A claimed by a chat
    await store.save_after_prime(FLASH, "persona", TOOLS, PRIME, role=A)
    assert store.pair_holdings(FLASH)[A] == "older_conversation"


async def test_every_agent_turn_reports_how_much_of_its_prompt_was_reused(root: Path) -> None:
    """The no-terminal check that a follow-up extends the last prompt: the debug read lists
    each agent-turn call with what the engine reused and what it re-read."""
    store, _gw = _store(root)
    fp = store.identity_of(FLASH, "persona", TOOLS, None)
    store.note_agent_turn(FLASH, 113_500, fingerprint=fp, role=B, chat_key="chat-1")
    store.note_agent_turn(
        FLASH, 117_512, fingerprint=fp, role=B, chat_key="chat-1", cached_tokens=117_000
    )
    snap: Any = await store.snapshot()
    first, follow_up = snap["turn_reuse"]
    assert first["reprocessed"] == 113_500
    assert (follow_up["input_tokens"], follow_up["cached_tokens"]) == (117_512, 117_000)
    assert follow_up["reprocessed"] == 512 and follow_up["role"] == str(B)
    # The chat is named by a hash, as the conversation files are — never the session id.
    assert follow_up["chat"] and follow_up["chat"] != "chat-1"


# ---- another persona's prefix over the warm slot (the archivist) -----------------------------

MAIL_TOOLS = [LlmTool(name="gmail_search", description="search mail", input_schema={})]


async def _with_archivist_file(store: KvPrefixStore, gw: FakeGateway) -> str:
    """The keeper's persona prime: the archivist's prefix primed into B, saved, and B handed
    back (`release_warm`), so A alone holds jerv's warm prefix."""
    gw.slot_state[9]["n_prompt_tokens"] = PRIME
    assert await store.save_after_prime(FLASH, "archivist", MAIL_TOOLS, PRIME, role=B)
    fp = store.identity_of(FLASH, "archivist", MAIL_TOOLS, None)
    assert fp is not None
    store.release_warm(FLASH, B, fp)
    gw.slot_state[9]["n_prompt_tokens"] = 0
    return fp


async def test_a_new_chat_of_another_persona_restores_its_prefix_over_the_warm_slot(
    root: Path,
) -> None:
    """The archivist's prompt leaves jerv's warm prefix at its first token, so its request
    would overwrite the slot anyway: its own prefix is restored there first (~2 s) instead
    of the whole persona and tool set being re-read."""
    store, gw = await _paired(root)
    archivist = await _with_archivist_file(store, gw)
    assert store.pair_holdings(FLASH)[A] == "warm_prefix"
    assert store.pick_chat_role(FLASH, "mail-1") is A
    gw.restored.clear()
    assert await store.restore_if_lost(FLASH, "archivist", MAIL_TOOLS, role=A, chat_key="mail-1")
    assert gw.erased == [0] and gw.restored == [(0, f"{archivist}.kvslot")]
    assert store._counters.get("restored_on_switch") == 1
    assert store._warm[(FLASH, A)] == archivist


async def test_jervs_next_chat_takes_the_warm_slot_back_over_an_unused_foreign_restore(
    root: Path,
) -> None:
    """The archivist's restore was never used (its request failed): the next jerv chat finds
    the slot warm with the wrong prefix and an unused-restore memo naming it, and restores
    jerv's own prefix rather than trusting either."""
    store, gw = await _paired(root)
    await _with_archivist_file(store, gw)
    assert await store.restore_if_lost(FLASH, "archivist", MAIL_TOOLS, role=A, chat_key="mail-1")
    store.release_chat_role(FLASH, A)
    jerv = store.identity_of(FLASH, "persona", TOOLS, None)
    gw.restored.clear()
    assert await store.restore_if_lost(FLASH, "persona", TOOLS, role=A, chat_key="chat-1")
    assert gw.restored == [(0, f"{jerv}.kvslot")]
    assert store._warm[(FLASH, A)] == jerv
    assert store._counters.get("restored_on_switch") == 2


async def test_releasing_a_persona_prime_spares_a_slot_a_chat_took_meanwhile(root: Path) -> None:
    """The keeper's save streams for seconds; a chat routed to the slot in that window owns
    it, and the keeper's hand-back must not forget it (or where the latest chat is)."""
    store, gw = await _paired(root)
    gw.slot_state[9]["n_prompt_tokens"] = PRIME
    assert await store.save_after_prime(FLASH, "archivist", MAIL_TOOLS, PRIME, role=B)
    archivist = store.identity_of(FLASH, "archivist", MAIL_TOOLS, None)
    _chat(store, gw, B, "chat-1", 47_000)
    store.release_warm(FLASH, B, archivist)
    assert store.pair_holdings(FLASH)[B] == "recent_conversation"
    assert store.recent_slot(FLASH) == 9


async def test_the_same_personas_warm_prefix_is_never_replaced(root: Path) -> None:
    store, gw = await _paired(root)
    gw.restored.clear()
    assert not await store.restore_if_lost(FLASH, "persona", TOOLS, role=A, chat_key="chat-1")
    assert gw.erased == [] and gw.restored == []


async def test_a_background_rewarm_never_replaces_another_personas_warm_prefix(
    root: Path,
) -> None:
    store, gw = await _paired(root)
    await _with_archivist_file(store, gw)
    gw.restored.clear()
    assert not await store.restore_if_lost(
        FLASH, "archivist", MAIL_TOOLS, role=A, chat_key="mail-1", background=True
    )
    assert gw.erased == [] and gw.restored == []


async def test_a_warm_slot_of_unknown_content_is_never_replaced(root: Path) -> None:
    store, gw = await _paired(root)
    await _with_archivist_file(store, gw)
    store._warm[(FLASH, A)] = None
    assert not await store.restore_if_lost(
        FLASH, "archivist", MAIL_TOOLS, role=A, chat_key="mail-1"
    )
    assert gw.erased == []


async def test_a_saved_prefix_is_found_whatever_the_restore_gate_says(root: Path) -> None:
    store, gw = _store(root, gate="failed")
    assert not await store.has_prefix_file(FLASH, "archivist", MAIL_TOOLS, None)
    gw.slot_state[9]["n_prompt_tokens"] = PRIME
    assert await store.save_after_prime(FLASH, "archivist", MAIL_TOOLS, PRIME, role=B)
    assert await store.has_prefix_file(FLASH, "archivist", MAIL_TOOLS, None)
    assert not await store.has_prefix_file(FLASH, "persona", TOOLS, None)
    assert not await store.has_prefix_file("gpt-oss-120b", "archivist", MAIL_TOOLS, None)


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
    )
    gw.slot_state = _slots(s10=n_in + 39)


async def _creature_prepare(store: KvPrefixStore) -> bool:
    restored, _seq = await store.prepare_conversation(
        FLASH, "growbot:x", "persona", [], None, role=SlotRole.GROWBOT, only_into_empty=True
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
    assert slot == FLASH_NEXT_POOL.slot(SlotRole.GROWBOT)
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
    )
    gw.slot_state = _slots(s10=12_039)
    gw.restore_n = 30_039
    assert await _creature_prepare(store)


# ---- the scheduled slot: one slot, many identities ----------------------------------------


async def test_a_turn_restores_its_prefix_over_another_identitys_scheduled_leftovers(
    root: Path,
) -> None:
    store, gw = _store(root)
    fp = await _prime_and_save(store, gw, SlotRole.INTERACTIVE)
    # The daily briefing (another persona) ran last in the scheduled slot.
    gw.slot_state = _slots(s0=PRIME, s2=12_000)
    store.note_agent_turn(FLASH, 12_000, fingerprint="briefing", role=SlotRole.SCHEDULED)
    # The keeper's tick never replaces it: a running task's cache sits there between rounds.
    assert not await store.restore_if_lost(FLASH, "persona", TOOLS, role=SlotRole.SCHEDULED)
    assert gw.erased == []
    # A plan step (jerv's identity) would overwrite it anyway: its prefix comes back from disk.
    assert await store.restore_if_lost(
        FLASH, "persona", TOOLS, role=SlotRole.SCHEDULED, for_turn=True
    )
    assert gw.erased == [2]
    assert [s for s, _ in gw.restored] == [2]
    assert store._counters.get("restored_over_other") == 1
    assert store._role_holds[(FLASH, SlotRole.SCHEDULED)] == fp


async def test_a_scheduled_slot_holding_the_same_identity_or_unknown_content_is_kept(
    root: Path,
) -> None:
    store, gw = _store(root)
    fp = await _prime_and_save(store, gw, SlotRole.INTERACTIVE)
    gw.slot_state = _slots(s2=40_000)
    # Unknown (an api restart): never wiped.
    assert not await store.restore_if_lost(
        FLASH, "persona", TOOLS, role=SlotRole.SCHEDULED, for_turn=True
    )
    # jerv's own earlier plan step: the engine's cache already serves it.
    store.note_agent_turn(FLASH, 40_000, fingerprint=fp, role=SlotRole.SCHEDULED)
    assert not await store.restore_if_lost(
        FLASH, "persona", TOOLS, role=SlotRole.SCHEDULED, for_turn=True
    )
    # Only the router's restore for its own request replaces; no other caller does.
    store.note_agent_turn(FLASH, 9_000, fingerprint="briefing", role=SlotRole.SCHEDULED)
    assert not await store.restore_if_lost(
        FLASH, "persona", TOOLS, role=SlotRole.SCHEDULED, background=True
    )
    assert not await store.restore_if_lost(FLASH, "persona", TOOLS, role=SlotRole.SCHEDULED)
    assert gw.erased == [] and gw.restored == []


async def test_another_identitys_scheduled_turn_retires_the_restore_memo(root: Path) -> None:
    store, gw = _store(root)
    await _prime_and_save(store, gw, SlotRole.INTERACTIVE)
    gw.slot_state = _slots()
    assert await store.restore_if_lost(FLASH, "persona", TOOLS, role=SlotRole.SCHEDULED)
    # A briefing ran over the restore before any plan step used it.
    gw.slot_state = _slots(s2=9_000)
    store.note_agent_turn(FLASH, 9_000, fingerprint="briefing", role=SlotRole.SCHEDULED)
    assert (FLASH, SlotRole.SCHEDULED) not in store._restored_unused
    # The next plan step gets the prefix back instead of re-reading it.
    assert await store.restore_if_lost(
        FLASH, "persona", TOOLS, role=SlotRole.SCHEDULED, for_turn=True
    )
    assert [s for s, _ in gw.restored] == [2, 2]


async def test_an_erase_or_reload_forgets_what_the_scheduled_slot_held(root: Path) -> None:
    store, gw = _store(root)
    await _prime_and_save(store, gw, SlotRole.INTERACTIVE)
    store.note_agent_turn(FLASH, 9_000, fingerprint="briefing", role=SlotRole.SCHEDULED)
    store.note_slot_erased(FLASH, 2)
    assert (FLASH, SlotRole.SCHEDULED) not in store._role_holds
    store.note_agent_turn(FLASH, 9_000, fingerprint="briefing", role=SlotRole.SCHEDULED)
    store.note_prefix_lost(FLASH)
    assert (FLASH, SlotRole.SCHEDULED) not in store._role_holds
    # A turn whose identity could not be read leaves the slot unknown.
    store.note_agent_turn(FLASH, 9_000, fingerprint="briefing", role=SlotRole.SCHEDULED)
    store.note_prefix_used(FLASH, None, role=SlotRole.SCHEDULED)
    assert (FLASH, SlotRole.SCHEDULED) not in store._role_holds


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
