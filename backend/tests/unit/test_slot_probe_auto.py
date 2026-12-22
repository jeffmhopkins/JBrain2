"""The keeper's automatic restore-gate probe (llm/slot_probe.AutoGateProbe): an image update
resets the gate to `awaiting_probe`, and without this the disk prefix layer stayed off until
someone ran `POST /api/debug/llm/slot-probe` by hand. The gateway is faked; files are real."""

from __future__ import annotations

import asyncio
import math
from pathlib import Path
from typing import Any

import pytest

from jbrain import box_events
from jbrain.llm import engine as engines
from jbrain.llm import kv_prefix, llama_swap_config, slot_probe
from jbrain.llm.kv_pool_guard import KvPoolGuard
from jbrain.llm.kv_prefix import KvPrefixStore
from jbrain.llm.local_gateway import LocalGatewayError
from jbrain.llm.slot_roles import FLASH_NEXT_POOL, SlotRole

pytestmark = pytest.mark.usefixtures("legacy_models", "legacy_engines")

FLASH = "qwen3.8-flash-next"
BUILD = "b9999-869034b"
LINE = (
    "llama-server -m /models/qwen3.8-flash-next/x.gguf -c 524288 -np 20 --kv-unified "
    f"--slot-save-path /models/{llama_swap_config.KVSLOT_DIR}/{FLASH} --port 9001"
)


class FakeServer:
    """llama-server's slot actions and one-token reads: a save writes the file and (patched) its
    checkpoint sidecar; a restored slot re-evaluates `restored_prompt_n` tokens and its top
    candidate's probability is moved by `drift`."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.patched = True
        self.drift = 0.0
        self.restored_prompt_n = 1
        self.processing: set[int] = set()
        self.calls: list[tuple[str, int]] = []
        self.restored_slots: set[int] = set()
        self.erase_error = False
        self.n_slots = FLASH_NEXT_POOL.n_slots
        self.held = 0

    async def props(self, served: str) -> dict[str, object]:
        return {"build_info": BUILD}

    async def slots(self, served: str) -> list[dict[str, object]]:
        return [
            {"id": i, "is_processing": i in self.processing, "n_prompt_tokens": self.held}
            for i in range(self.n_slots)
        ]

    async def erase_slot(self, served: str, slot: int) -> bool:
        if self.erase_error:
            raise LocalGatewayError("upstream gone")
        self.calls.append(("erase", slot))
        self.restored_slots.discard(slot)
        return True

    async def save_slot(self, served: str, slot: int, filename: str) -> dict[str, object]:
        self.calls.append(("save", slot))
        (self.folder / filename).write_bytes(b"\0" * 64)
        if self.patched:
            (self.folder / f"{filename}.ckpt").write_bytes(b"JBCK")
        return {"n_saved": 29_000, "n_written": 64}

    async def restore_slot(self, served: str, slot: int, filename: str) -> dict[str, object]:
        self.calls.append(("restore", slot))
        self.restored_slots.add(slot)
        return {"n_restored": 29_000}

    async def probe_completion(
        self, served: str, body: dict[str, Any], read_timeout_s: float
    ) -> dict[str, Any]:
        slot = int(body["id_slot"])
        self.calls.append(("read", slot))
        restored = slot in self.restored_slots
        top = 0.5 + (self.drift if restored else 0.0)
        rest = [{"id": i, "token": f"t{i}", "logprob": math.log(0.05)} for i in range(2, 2 + 9)]
        return {
            "completion_probabilities": [
                {"top_logprobs": [{"id": 1, "token": "A", "logprob": math.log(top)}, *rest]}
            ],
            "timings": {"prompt_n": self.restored_prompt_n if restored else 29_000},
        }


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


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


async def _never_erase(_served: str, _slot: int) -> bool:
    return False


def _probe(
    root: Path, *, guard: bool = False
) -> tuple[slot_probe.AutoGateProbe, KvPrefixStore, FakeServer, Clock]:
    server = FakeServer(root / llama_swap_config.KVSLOT_DIR / FLASH)
    pool_guard = KvPoolGuard(server.slots, _never_erase) if guard else None
    store = KvPrefixStore(
        server,  # type: ignore[arg-type]
        str(root),
        engine=engines.FLASH_NEXT,
        pool_guard=pool_guard,
    )
    clock = Clock()
    auto = slot_probe.AutoGateProbe(
        gateway=server,  # type: ignore[arg-type]
        store=store,
        models_dir=str(root),
        clock=clock,
    )
    return auto, store, server, clock


def _gate_file(root: Path) -> dict[str, object] | None:
    return kv_prefix.read_gate_verdict(str(root / llama_swap_config.KVSLOT_DIR / FLASH))


async def test_an_awaiting_gate_is_probed_and_a_pass_opens_it(root: Path) -> None:
    auto, store, server, _ = _probe(root)
    assert await store.restore_gate(FLASH) == "awaiting_probe"
    assert await auto.maybe_run(FLASH) == "passed"
    # Two slots the map can spare: free ones, never a warm prefix.
    assert {slot for _, slot in server.calls} == {0, 1}
    assert await store.restore_gate(FLASH) == "passed"
    recorded = _gate_file(root)
    assert recorded is not None and recorded["auto"] is True
    assert recorded["fingerprint"] == kv_prefix.gate_fingerprint(LINE, BUILD)
    assert store._counters.get("gate_auto_probe_passed") == 1
    # Passed: nothing more to do.
    server.calls.clear()
    assert await auto.maybe_run(FLASH) is None
    assert server.calls == []


async def test_a_failed_auto_probe_is_never_recorded_and_retries_later(root: Path) -> None:
    auto, store, server, clock = _probe(root)
    server.drift = 0.3  # the restored slot computes something else
    assert await auto.maybe_run(FLASH) == "failed"
    assert _gate_file(root) is None, "a hand-run probe still decides"
    assert await store.restore_gate(FLASH) == "awaiting_probe"
    assert store._counters.get("gate_auto_probe_failed") == 1
    # Not again at once...
    assert await auto.maybe_run(FLASH) is None
    # ...but after the retry wait, a bounded number of times.
    server.drift = 0.0
    clock.now += slot_probe.AUTO_RETRY_S
    assert await auto.maybe_run(FLASH) == "passed"


async def test_attempts_are_bounded_per_build(root: Path) -> None:
    auto, _store, server, clock = _probe(root)
    server.restored_prompt_n = 29_000  # the restore was thrown away every time
    results = []
    for _ in range(slot_probe.AUTO_MAX_TRIES + 2):
        results.append(await auto.maybe_run(FLASH))
        clock.now += slot_probe.AUTO_RETRY_S
    assert results.count("failed") == slot_probe.AUTO_MAX_TRIES
    assert results[-1] is None


async def test_an_unpatched_build_never_passes(root: Path) -> None:
    auto, store, server, _ = _probe(root)
    server.patched = False
    assert await auto.maybe_run(FLASH) == "failed"
    assert await store.restore_gate(FLASH) == "awaiting_probe"


async def test_a_busy_box_or_a_recent_chat_waits(root: Path) -> None:
    auto, store, server, _ = _probe(root)
    server.processing = {3}
    assert await auto.maybe_run(FLASH) is None
    server.processing = set()
    store._chat_at[FLASH] = __import__("time").monotonic()  # a chat just ran
    assert await auto.maybe_run(FLASH) is None
    assert server.calls == []


async def test_a_passed_or_failed_or_ungated_model_is_left_alone(root: Path) -> None:
    auto, store, server, _ = _probe(root)
    assert await auto.maybe_run("gpt-oss-120b") is None
    assert kv_prefix.write_gate_verdict(
        str(root / llama_swap_config.KVSLOT_DIR / FLASH),
        {"fingerprint": kv_prefix.gate_fingerprint(LINE, BUILD), "verdict": "failed"},
    )
    store.forget_gate()
    assert await auto.maybe_run(FLASH) is None
    assert server.calls == []


async def test_an_upstream_error_is_counted_and_retried_later(root: Path) -> None:
    auto, store, server, clock = _probe(root)
    server.erase_error = True
    assert await auto.maybe_run(FLASH) is None
    assert store._counters.get("gate_auto_probe_error") == 1
    server.erase_error = False
    clock.now += slot_probe.AUTO_RETRY_S
    assert await auto.maybe_run(FLASH) == "passed"


async def test_the_probe_forgets_what_its_slots_held(root: Path) -> None:
    auto, store, _server, _ = _probe(root)
    store._restored_unused[(FLASH, 0)] = ("fp", 0.0)
    assert await auto.maybe_run(FLASH) == "passed"
    assert (FLASH, 0) not in store._restored_unused


async def test_the_probe_never_takes_a_warm_slot(root: Path) -> None:
    auto, store, server, _ = _probe(root)
    slot_map = store._map_of(FLASH)
    assert slot_map is not None
    slot_map.note_prefix(0, SlotRole.INTERACTIVE, "jerv", 0.0)
    slot_map.note_prefix(1, SlotRole.GROWBOT, "creature", 0.0)
    assert await auto.maybe_run(FLASH) == "passed"
    assert {slot for _, slot in server.calls} == {2, 3}
    assert slot_map.warm_slot(SlotRole.INTERACTIVE) == 0
    assert slot_map.warm_slot(SlotRole.GROWBOT) == 1


def _probe_files(root: Path) -> list[str]:
    folder = root / llama_swap_config.KVSLOT_DIR / FLASH
    return sorted(p.name for p in folder.iterdir() if p.name.startswith(slot_probe.PROBE_FILE))


async def test_the_probe_file_is_deleted_whatever_the_verdict(root: Path) -> None:
    # A request landing in a probe slot mid-run would be saved in it, on disk outside Postgres.
    auto, _store, server, clock = _probe(root)
    assert await auto.maybe_run(FLASH) == "passed"
    assert _probe_files(root) == []
    _store.forget_gate()
    kv_prefix.write_gate_verdict(
        str(root / llama_swap_config.KVSLOT_DIR / FLASH), {"fingerprint": "old"}
    )
    server.drift = 0.3
    clock.now += slot_probe.AUTO_RETRY_S
    assert await auto.maybe_run(FLASH) == "failed"
    assert _probe_files(root) == []


async def test_a_server_on_another_layout_is_never_probed(root: Path) -> None:
    # A wrapped `id_slot` on another layout could land in any slot, a warm one included.
    auto, _store, server, _ = _probe(root)
    server.n_slots = 10
    assert await auto.maybe_run(FLASH) is None
    assert server.calls == []


async def test_a_pool_too_full_for_the_probe_waits(root: Path) -> None:
    auto, store, server, _ = _probe(root)
    server.held = 50_000  # twenty slots of 50k: no room for 58k more in a 524k pool
    assert await auto.maybe_run(FLASH) is None
    assert server.calls == []
    assert store._counters.get("gate_auto_probe_no_room") == 1
    assert not any(e["outcome"] == "gate_auto_probe_no_room" for e in store._events)


async def test_a_hand_run_probe_in_flight_is_never_interleaved(root: Path) -> None:
    auto, _store, server, _ = _probe(root)
    async with slot_probe.PROBE_LOCK:
        assert await auto.maybe_run(FLASH) is None
    assert server.calls == []


async def test_a_run_that_outlives_its_budget_gives_up(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    auto, store, server, _ = _probe(root)
    monkeypatch.setattr(slot_probe, "AUTO_TOTAL_TIMEOUT_S", 0.01)

    async def _slow(*_a: object, **_kw: object) -> dict[str, Any]:
        await asyncio.sleep(1)
        return {}

    server.probe_completion = _slow  # type: ignore[method-assign]
    assert await auto.maybe_run(FLASH) is None
    assert store._counters.get("gate_auto_probe_error") == 1
    assert not slot_probe.PROBE_LOCK.locked()


async def test_a_server_that_changed_mid_run_gets_no_pass(root: Path) -> None:
    auto, store, server, _ = _probe(root)
    real_props = server.props

    async def _newer(served: str) -> dict[str, object]:
        got = await real_props(served)
        return {**got, "build_info": "b10000-newer"} if server.calls else got

    server.props = _newer  # type: ignore[method-assign]
    assert await auto.maybe_run(FLASH) is None
    assert _gate_file(root) is None
    assert store._counters.get("gate_auto_probe_error") == 1


async def test_both_probe_slots_are_held_by_the_guard_and_released_however_it_ends(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    auto, store, server, clock = _probe(root, guard=True)
    guard = store._pool_guard
    assert guard is not None
    seen: list[tuple[int, int]] = []
    real_read = server.probe_completion

    async def watching(served: str, body: dict[str, Any], t: float) -> dict[str, Any]:
        seen.append((guard._pending_on(FLASH, 0), guard._pending_on(FLASH, 1)))
        return await real_read(served, body, t)

    server.probe_completion = watching  # type: ignore[method-assign]
    server.drift = 0.3
    assert await auto.maybe_run(FLASH) == "failed"
    assert seen and all(held == (29_000, 29_000) for held in seen)
    assert (guard._pending_on(FLASH, 0), guard._pending_on(FLASH, 1)) == (0, 0)
    # A run cut off by its budget releases them too.
    monkeypatch.setattr(slot_probe, "AUTO_TOTAL_TIMEOUT_S", 0.01)

    async def _slow(*_a: object, **_kw: object) -> dict[str, Any]:
        await asyncio.sleep(1)
        return {}

    server.probe_completion = _slow  # type: ignore[method-assign]
    clock.now += slot_probe.AUTO_RETRY_S
    assert await auto.maybe_run(FLASH) is None
    assert (guard._pending_on(FLASH, 0), guard._pending_on(FLASH, 1)) == (0, 0)


async def test_a_hand_run_that_starts_while_the_auto_probe_prepares_wins(root: Path) -> None:
    auto, store, server, _ = _probe(root)
    real_reserve = store.reserve_cells
    held: list[object] = []

    async def reserve_then_hand_run(served: str, slot: int, need: int) -> Any:
        got = await real_reserve(served, slot, need)
        if not held:
            await slot_probe.PROBE_LOCK.acquire()  # the operator's probe starts here
            held.append(True)
        return got

    store.reserve_cells = reserve_then_hand_run  # type: ignore[method-assign]
    try:
        assert await auto.maybe_run(FLASH) is None
    finally:
        slot_probe.PROBE_LOCK.release()
    assert server.calls == []
    assert store._counters.get("gate_auto_probe_no_room") is None


async def test_a_verdict_written_during_the_run_is_never_overwritten(root: Path) -> None:
    auto, _store, server, _ = _probe(root)
    real_restore = server.restore_slot

    async def hand_verdict(served: str, slot: int, filename: str) -> dict[str, object]:
        kv_prefix.write_gate_verdict(
            str(root / llama_swap_config.KVSLOT_DIR / FLASH),
            {"fingerprint": kv_prefix.gate_fingerprint(LINE, BUILD), "verdict": "failed"},
        )
        return await real_restore(served, slot, filename)

    server.restore_slot = hand_verdict  # type: ignore[method-assign]
    assert await auto.maybe_run(FLASH) is None
    recorded = _gate_file(root)
    assert recorded is not None and recorded["verdict"] == "failed"
