"""Qwen4's pool shape, tried from the debug console without a release (owner, 2026-12-07:
"try multiple kvs and slots ... ideally 3 million and 20 or 25").

The size rides in the context-window override map and the slot count in the parallel-slots
map, so render, the footprint and the settings snapshot follow both, and null on either
reverts it. A trial count only ever ADDS slots past the eleven the router places in.
"""

import dataclasses
from pathlib import Path
from typing import Any

import pytest
import yaml

from jbrain.llm import engine as engines
from jbrain.llm import kv_pool_guard, llama_swap_config, local_catalog, slot_roles
from jbrain.llm.kv_pool_guard import KvPoolGuard
from jbrain.llm.slot_roles import QWEN4_POOL, SlotRole
from tests.unit.fakes import FakeLocalGateway
from tests.unit.test_flash_model_select import _on_disk
from tests.unit.test_llm_settings_api import _authed_client, _cloud_settings

Q4 = "qwen4-35b-a3b"
THREE_M = 3_145_728
TWO_M = 2_097_152


def _q4() -> local_catalog.LocalModel:
    m = local_catalog.get(Q4)
    assert m is not None
    return m


def test_a_slot_choice_must_add_slots() -> None:
    """Fewer live slots than the router places in would wrap a pinned id onto another slot."""
    with pytest.raises(ValueError, match="above the pool's slot count"):
        dataclasses.replace(QWEN4_POOL, slot_choices=(12, 20))
    with pytest.raises(ValueError, match="above the pool's slot count"):
        dataclasses.replace(QWEN4_POOL, slot_choices=(QWEN4_POOL.n_slots,))


def test_served_slots_honours_only_a_listed_count() -> None:
    assert QWEN4_POOL.served_slots(20) == 20
    for other in (None, 11, 14, 13, 8, 64):
        assert QWEN4_POOL.served_slots(other) == QWEN4_POOL.n_slots


def test_a_trial_layout_matches_but_a_smaller_or_unlisted_one_does_not() -> None:
    assert slot_roles.layout_matches(QWEN4_POOL, [{}] * 25)
    assert slot_roles.layout_matches(QWEN4_POOL, [{}] * 14)
    assert not slot_roles.layout_matches(QWEN4_POOL, [{}] * 11)
    assert not slot_roles.layout_matches(QWEN4_POOL, [{}] * 13)
    # A pool with no trials keeps the exact rule.
    assert not slot_roles.layout_matches(slot_roles.FLASH_NEXT_POOL, [{}] * 20)


def test_pool_shape_reads_both_saved_values() -> None:
    manifest = dataclasses.asdict(_q4())
    assert slot_roles.pool_shape(manifest) == (TWO_M, 14)
    assert slot_roles.pool_shape(manifest, THREE_M, 20) == (THREE_M, 20)
    assert slot_roles.pool_shape(manifest, 4 * 1_048_576, 13) == (TWO_M, 14)


def test_the_footprint_books_a_trials_checkpoints() -> None:
    """Checkpoints are host memory per slot: the residency budget must see the extra slots."""
    m = _q4()
    eleven = local_catalog.footprint_gb(m, TWO_M, slots=11)
    twenty = local_catalog.footprint_gb(m, TWO_M, slots=20)
    assert twenty > eleven
    assert m.served_slots({Q4: 20}) == 20 and m.served_slots({Q4: 13}) == 14


def test_render_stamps_the_trial_shape(tmp_path: Path) -> None:
    entries = [_on_disk(tmp_path, Q4)]

    def tokens(windows: dict[str, int], slots: dict[str, int]) -> list[str]:
        text = llama_swap_config.render(
            entries, str(tmp_path), windows=windows, slots=slots, engine=engines.FLASH_NEXT
        )
        return str(yaml.safe_load(text)["models"][Q4]["cmd"]).split()

    t = tokens({Q4: THREE_M}, {Q4: 25})
    assert t[t.index("-c") + 1] == str(THREE_M) and t[t.index("-np") + 1] == "25"
    t = tokens({}, {Q4: 13})
    assert t[t.index("-c") + 1] == str(TWO_M) and t[t.index("-np") + 1] == "14"


# --- the routes -----------------------------------------------------------------------------


def _api(gateway: FakeLocalGateway | None = None) -> Any:
    settings = _cloud_settings(local_llm_enabled=True, local_models=[Q4])
    c, store = _authed_client(settings, gateway)
    store.values["llm_local_engine"] = "flash-next"
    store.values["llm_local_engine_effective"] = "flash-next"
    return c, store


def _row(body: dict[str, Any]) -> dict[str, Any]:
    return {m["id"]: m for m in body["local_models"]}[Q4]


def test_a_trial_count_is_saved_unloads_and_reverts_with_null() -> None:
    gw = FakeLocalGateway(running={Q4})
    c, store = _api(gw)
    url = f"/api/settings/llm/local-models/{Q4}/parallel-slots"
    resp = c.put(url, json={"slots": 20})
    assert resp.status_code == 200, resp.text
    assert store.values["llm_local_parallel_slots"] == {Q4: 20}
    assert _row(resp.json())["parallel_slots"] == 20
    assert gw.unloaded == [Q4]
    # The same count again serves nothing new.
    assert c.put(url, json={"slots": 20}).status_code == 200
    assert gw.unloaded == [Q4]
    gw._running.add(Q4)  # reloaded at the trial count
    resp = c.put(url, json={"slots": None})
    assert resp.status_code == 200
    assert store.values["llm_local_parallel_slots"] == {}
    assert _row(resp.json())["parallel_slots"] == 14
    assert gw.unloaded == [Q4, Q4]


@pytest.mark.parametrize("slots", [1, 8, 13, 64])
def test_any_other_count_is_a_409_naming_the_trials(slots: int) -> None:
    c, store = _api()
    resp = c.put(f"/api/settings/llm/local-models/{Q4}/parallel-slots", json={"slots": slots})
    assert resp.status_code == 409
    assert "Trial slot counts are set from the debug console" in resp.json()["detail"]
    assert Q4 not in store.values.get("llm_local_parallel_slots", {})


def test_a_failed_unload_puts_the_old_count_back() -> None:
    gw = FakeLocalGateway(running={Q4})
    gw.fail_unload = True
    c, store = _api(gw)
    store.values["llm_local_parallel_slots"] = {Q4: 16}
    resp = c.put(f"/api/settings/llm/local-models/{Q4}/parallel-slots", json={"slots": 25})
    assert resp.status_code == 502
    assert "stays at 16 slots" in resp.json()["detail"]
    assert store.values["llm_local_parallel_slots"] == {Q4: 16}


def test_3m_is_a_pool_size_the_window_route_takes() -> None:
    gw = FakeLocalGateway(running={Q4})
    c, store = _api(gw)
    url = f"/api/settings/llm/local-models/{Q4}/context-window"
    resp = c.put(url, json={"context_window": THREE_M})
    assert resp.status_code == 200, resp.text
    assert store.values["llm_local_context_windows"] == {Q4: THREE_M}
    assert _row(resp.json())["kv_pool"]["n_ctx"] == THREE_M
    assert gw.unloaded == [Q4]
    assert c.put(url, json={"context_window": None}).status_code == 200
    assert store.values["llm_local_context_windows"] == {}


def test_a_trial_size_is_priced_everywhere_a_saved_size_is_read() -> None:
    """The trial sizes sit outside `cell_choices`, so resizing to one must not trip the pool's
    own default check (which would fail every reader of the saved size)."""
    m = _q4()
    pool = local_catalog.effective_pool(m, {Q4: THREE_M})
    assert pool is not None and pool.n_ctx == THREE_M
    assert local_catalog.footprint_gb(m, THREE_M) > local_catalog.footprint_gb(m, TWO_M)
    with pytest.raises(ValueError, match="not also an offered choice"):
        dataclasses.replace(QWEN4_POOL, trial_cells=(TWO_M,))


async def test_the_guard_counts_and_frees_a_trial_slot_past_the_map() -> None:
    """An unpinned call can land in slot 15 of a 20-slot trial: its cells count against the
    pool, and it is freed before any slot the map holds."""
    erased: list[int] = []

    def live() -> list[dict[str, object]]:
        return [
            {
                "id": i,
                "n_ctx": 1_048_576,
                "is_processing": False,
                "n_prompt_tokens": (1_500_000 if i == 15 else 0) if i not in erased else 0,
                "next_token": [{"n_remain": 0, "n_decoded": 0}],
            }
            for i in range(20)
        ]

    async def read(_model: str) -> list[dict[str, object]]:
        return live()

    async def erase(_model: str, slot: int) -> bool:
        erased.append(slot)
        return True

    assert kv_pool_guard.projected_cells(QWEN4_POOL, live()) >= 1_500_000
    guard = KvPoolGuard(read, erase, wait_s=0.01, poll_s=0.001)
    async with guard.placed(
        "qwen4-35b-a3b",
        QWEN4_POOL,
        SlotRole.INTERACTIVE,
        slot=0,
        prompt_tokens=800_000,
        max_tokens=10_000,
    ):
        pass
    assert erased == [15]


def test_a_failed_unload_puts_the_old_size_back() -> None:
    gw = FakeLocalGateway(running={Q4})
    gw.fail_unload = True
    c, store = _api(gw)
    resp = c.put(
        f"/api/settings/llm/local-models/{Q4}/context-window", json={"context_window": THREE_M}
    )
    assert resp.status_code == 502
    assert "2,097,152 tokens" in resp.json()["detail"]
    assert Q4 not in store.values.get("llm_local_context_windows", {})
