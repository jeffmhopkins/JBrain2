"""FLASH_ENGINE_QWEN4_MTP_PLAN: the Pooled engine serves ONE selected model (Flash-Next or
Qwen4-35B-A3B) on the same eleven role-pinned slots. The selection is a settings key that
routes every local call, narrows the engine's rendered config to that model, and is changed
by the engine switch's model-change path (drain, unload, select, load, smoke, roll back).
The supervisor and the gateway are faked; nothing touches docker or a model."""

from __future__ import annotations

import dataclasses
import subprocess
from dataclasses import asdict
from pathlib import Path
from typing import Any

import pytest
import yaml

from jbrain.llm import engine as engines
from jbrain.llm import llama_swap_config, local_catalog, slot_roles
from jbrain.llm.engine_switch import EngineSwitcher, SwitchRefused
from jbrain.llm.slot_roles import SlotRole
from jbrain.llm.smoketest import run_smoketest
from tests.unit import test_engine_switch
from tests.unit.fakes import FakeLocalGateway, FakeSettingsStore
from tests.unit.test_engine_switch import _FAST, _deps, _run, _Sup

FN = "qwen3.8-flash-next"
Q4 = "qwen4-35b-a3b"
Q4E = "qwen4-35b-a3b-q8e"
_BOTH = ["gpt-oss-120b", FN, Q4]
_REPO = Path(__file__).resolve().parents[3]
# The engine-switch suite's owner app (stubbed supervisor + gateway), shared rather than copied.
owner_box = test_engine_switch.owner_box


# --- the catalog entry ----------------------------------------------------------------------


def test_qwen4_is_a_q4_vision_model_on_the_flash_engine_with_flash_nexts_slots() -> None:
    q4 = local_catalog.get(Q4)
    fn = local_catalog.get(FN)
    assert q4 is not None and fn is not None
    assert engines.parse(q4.engine) == engines.FLASH_NEXT
    assert q4.quant == "UD-Q4_K_XL" and q4.gguf_include == "*UD-Q4_K_XL*.gguf"
    assert q4.supports_vision and q4.mmproj_include == "mmproj-F16.gguf"
    assert len(q4.hf_revision) == 40  # pinned, so a re-quant upstream cannot change the weights
    # The owner's constraint: the same slots, only the model differs — except the agent turns:
    # jerv's chat, a chat's plan steps (scheduled) and code mode at the trained 1M, research at
    # 512k, over a 2M pool ("we have the RAM", 2026-12-05; 3M aborts on Vulkan).
    assert q4.kv_pool is not None and fn.kv_pool is not None
    caps = {
        SlotRole.INTERACTIVE: 1_048_576,
        SlotRole.SCHEDULED: 1_048_576,
        SlotRole.JCODE: 1_048_576,
        SlotRole.RESEARCH: 524_288,
    }
    for mine, theirs in zip(q4.kv_pool.reservations, fn.kv_pool.reservations, strict=True):
        want = caps.get(theirs.role, theirs.cap_tokens)
        assert dataclasses.replace(theirs, cap_tokens=want) == mine
    assert q4.kv_pool.n_ctx == slot_roles.QWEN4_POOL.n_ctx == 2_097_152
    # Every pool size holds a 1M chat; a smaller one would fail KvPool's own check at load.
    # 2.5M and 3M are trials set from the debug console (owner, 2026-12-07); an unknown saved
    # size still degrades to the 2M default.
    # The PWA's picker still offers only 2M.
    assert q4.kv_pool.cell_choices == (2_097_152,)
    assert q4.kv_pool.trial_cells == ()
    # Fourteen slots, measured to load at 2M on the box (2026-12-07); Flash-Next keeps eleven.
    assert q4.kv_pool.n_slots == 14 and fn.kv_pool.n_slots == 11
    assert q4.kv_pool.slot_choices == (16, 20, 25)
    assert local_catalog.effective_pool(q4, {Q4: 4_194_304}).n_ctx == 2_097_152  # type: ignore[union-attr]
    assert all(q4.kv_pool.resized(c).n_ctx == c for c in q4.kv_pool.sizes)
    assert q4.context_window == 1_048_576
    # Only Q4 is offered (owner, 2026-12-05), with its engram at either precision.
    assert [m.id for m in local_catalog.flash_models()] == [FN, Q4, Q4E]


def test_an_unsaved_qwen4_pool_is_priced_at_the_size_it_serves() -> None:
    # The footprint readers pass `windows.get(id, context_window)`; with nothing saved that is
    # the catalog's 1M, which must not read as a pool pick, or the load guard and residency
    # charge less than llama-swap's 2M default allocates.
    q4 = local_catalog.get(Q4)
    assert q4 is not None and q4.kv_pool is not None
    default = local_catalog.load_footprint_gb(q4, q4.context_window)
    assert default == local_catalog.load_footprint_gb(q4, 2_097_152)
    # Within a few GB of the 61.8 measured at 2M (the estimate adds headroom terms).
    assert 60 < default < 70


def test_the_manifest_carries_the_revision_and_the_download_pins_it() -> None:
    q4 = local_catalog.get(Q4)
    assert q4 is not None
    assert asdict(q4)["hf_revision"] == q4.hf_revision
    script = (_REPO / "deploy" / "download-local-weights.sh").read_text()
    assert 'args += ["--revision", revision]' in script
    calls = [ln for ln in script.splitlines() if ln.strip().startswith("_download(")]
    assert calls and all(ln.rstrip().endswith('m.get("hf_revision"))') for ln in calls)


def test_qwen4_grafts_the_mtp_update_onto_the_first_release() -> None:
    # The first pin is what boxes hold; the sync never re-hashes it, so only the graft
    # (deploy/mtpgraft) brings their MTP head to the pinned release.
    for mid in (Q4, Q4E):
        m = local_catalog.get(mid)
        assert m is not None
        assert len(m.mtp_graft_from) == 40 and m.mtp_graft_from != m.hf_revision
        assert asdict(m)["mtp_graft_from"] == m.mtp_graft_from
    fn = local_catalog.get(FN)
    assert fn is not None and fn.mtp_graft_from == ""
    sync = (_REPO / "deploy" / "local-models-sync.sh").read_text()
    assert '"mtp_graft_from": "' in sync  # the manifest key the sync looks for


# --- selection and routing ------------------------------------------------------------------


def test_the_selection_defaults_to_flash_next_and_ignores_unknown_ids() -> None:
    assert local_catalog.flash_model().id == FN  # type: ignore[union-attr]
    local_catalog.set_flash_selection("not-a-model")
    assert local_catalog.sole_model(engines.FLASH_NEXT).id == FN  # type: ignore[union-attr]
    local_catalog.set_flash_selection(Q4)
    assert local_catalog.sole_model(engines.FLASH_NEXT).id == Q4  # type: ignore[union-attr]
    assert local_catalog.sole_model(engines.STANDARD) is None


def test_every_local_name_including_the_other_flash_model_goes_to_the_selection() -> None:
    local_catalog.set_flash_selection(Q4)
    assert local_catalog.remap_for_engine("gpt-oss-120b", engines.FLASH_NEXT) == Q4
    assert local_catalog.remap_for_engine(FN, engines.FLASH_NEXT) == Q4
    assert local_catalog.remap_for_engine(Q4, engines.FLASH_NEXT) == Q4
    # Standard has no flash model to map onto, whichever is selected.
    assert local_catalog.remap_for_engine(Q4, engines.STANDARD) is None
    local_catalog.set_flash_selection(FN)
    assert local_catalog.remap_for_engine(Q4, engines.FLASH_NEXT) == FN


def test_growbot_and_jcode_list_only_the_served_flash_model() -> None:
    local_catalog.set_flash_selection(Q4)
    growbot = local_catalog.growbot_models(True, _BOTH, engines.FLASH_NEXT)
    assert [m.id for m in growbot] == [Q4]
    jcode = local_catalog.jcode_models(True, _BOTH, engines.FLASH_NEXT)
    assert [m.id for m in jcode] == [Q4]


@pytest.mark.asyncio
async def test_the_store_validates_and_stamps_the_selection() -> None:
    store = FakeSettingsStore()
    assert await store.llm_local_flash_model(None) == FN
    with pytest.raises(ValueError):
        await store.set_llm_local_flash_model(None, "gpt-oss-120b")
    assert await store.set_llm_local_flash_model(None, Q4) == Q4
    assert await store.llm_local_flash_model(None) == Q4
    assert local_catalog.flash_model().id == Q4  # type: ignore[union-attr]


# --- the rendered config ----------------------------------------------------------------------


def _on_disk(root: Path, model_id: str) -> dict[str, object]:
    m = local_catalog.get(model_id)
    assert m is not None
    shard = root / m.id / m.quant
    shard.mkdir(parents=True, exist_ok=True)
    for i in (1, 2):
        (shard / f"m-{m.quant}-0000{i}-of-00002.gguf").write_bytes(b"\0")
    (root / m.id / "mmproj-F16.gguf").write_bytes(b"\0")
    return asdict(m)


def _q8e_on_disk(root: Path, *, engram: bool = True) -> dict[str, object]:
    # Unsloth's layout: the quant's first shard only (shard 2, the IQ4_NL table, is never
    # pulled) plus the Q8_0 table from the `engram/` folder.
    m = local_catalog.get(Q4E)
    assert m is not None
    (root / m.id / m.quant).mkdir(parents=True, exist_ok=True)
    (root / m.id / m.quant / f"Qwen4-{m.quant}-00001-of-00002.gguf").write_bytes(b"\0")
    (root / m.id / "mmproj-F16.gguf").write_bytes(b"\0")
    if engram:
        (root / m.id / "engram").mkdir(exist_ok=True)
        (root / m.id / "engram" / "Qwen4-35B-A3B-engram-Q8_0.gguf_file").write_bytes(b"\0")
    return asdict(m)


def test_the_q8_engram_entry_serves_shard_one_with_the_swapped_table(tmp_path: Path) -> None:
    entry = _q8e_on_disk(tmp_path)
    text = llama_swap_config.render(
        [entry], str(tmp_path), engine=engines.FLASH_NEXT, flash_model=Q4E
    )
    tokens = str(yaml.safe_load(text)["models"][Q4E]["cmd"]).split()
    assert (
        tokens[tokens.index("-m") + 1]
        == f"/models/{Q4E}/UD-Q4_K_XL/Qwen4-UD-Q4_K_XL-00001-of-00002.gguf"
    )
    assert tokens[tokens.index("--ple") + 1] == (
        f"/models/{Q4E}/engram/Qwen4-35B-A3B-engram-Q8_0.gguf_file"
    )
    # Still CPU-pinned and served off the file, like the shipped table.
    assert "per_layer_token_embd=CPU" in tokens
    assert llama_swap_config.unresolved_ids(str(tmp_path), [entry]) == ()


def test_the_q8_engram_entry_is_incomplete_without_its_table(tmp_path: Path) -> None:
    entry = _q8e_on_disk(tmp_path, engram=False)
    assert llama_swap_config.unresolved_ids(str(tmp_path), [entry]) == (Q4E,)
    # Never downloads (or counts on) the quant's own engram shard.
    q8e, q4 = local_catalog.get(Q4E), local_catalog.get(Q4)
    assert q8e is not None and q4 is not None
    assert "-00002-of-" not in q8e.gguf_include
    # The same GPU weights as the shipped Q4, so the same resident cost.
    assert local_catalog.load_footprint_gb(q8e) == pytest.approx(
        local_catalog.load_footprint_gb(q4), abs=0.3
    )


def test_a_swapped_engram_is_sized_as_weights(tmp_path: Path) -> None:
    from jbrain.llm import local_weights

    _q8e_on_disk(tmp_path)
    with open(tmp_path / Q4E / "engram" / "Qwen4-35B-A3B-engram-Q8_0.gguf_file", "wb") as fh:
        fh.truncate(1 << 30)  # sparse: 1 GiB of size, no disk
    got = local_weights.weights_size_gb(str(tmp_path), Q4E)
    assert got is not None and got >= 1.0


@pytest.mark.parametrize("pick", [FN, Q4])
def test_the_flash_config_names_only_the_selected_model(tmp_path: Path, pick: str) -> None:
    entries = [_on_disk(tmp_path, FN), _on_disk(tmp_path, Q4)]
    text = llama_swap_config.render(
        entries, str(tmp_path), engine=engines.FLASH_NEXT, flash_model=pick
    )
    models = yaml.safe_load(text)["models"]
    assert list(models) == [pick]
    tokens = str(models[pick]["cmd"]).split()
    # Each model its own measured slot count; vision on either.
    assert tokens[tokens.index("-np") + 1] == ("14" if pick == Q4 else "11")
    assert tokens[tokens.index("--mmproj") + 1] == f"/models/{pick}/mmproj-F16.gguf"


def test_qwen4s_pool_defaults_to_2m_and_flash_nexts_stays_at_512k(tmp_path: Path) -> None:
    entries = [_on_disk(tmp_path, FN), _on_disk(tmp_path, Q4)]
    for pick, n_ctx in ((Q4, "2097152"), (FN, "524288")):
        text = llama_swap_config.render(
            entries, str(tmp_path), engine=engines.FLASH_NEXT, flash_model=pick
        )
        tokens = str(yaml.safe_load(text)["models"][pick]["cmd"]).split()
        assert tokens[tokens.index("-c") + 1] == n_ctx


def test_an_uninstalled_selection_serves_the_first_installed_flash_model(tmp_path: Path) -> None:
    text = llama_swap_config.render(
        [_on_disk(tmp_path, Q4)], str(tmp_path), engine=engines.FLASH_NEXT, flash_model=FN
    )
    assert list(yaml.safe_load(text)["models"]) == [Q4]


# --- the smoke test after an update -----------------------------------------------------------


class _SmokeGw:
    def __init__(self) -> None:
        self.loaded: list[str] = []

    async def running(self) -> set[str]:
        return set()

    async def load(self, served_model: str) -> None:
        self.loaded.append(served_model)

    async def tool_probe(self, served_model: str) -> None:
        return None


@pytest.mark.asyncio
async def test_the_update_smoke_loads_the_served_model_not_the_smallest(tmp_path: Path) -> None:
    gw = _SmokeGw()
    meminfo = tmp_path / "meminfo"
    meminfo.write_text("MemAvailable:   200000000 kB\n")
    await run_smoketest(_BOTH, gw, meminfo_path=meminfo, engine=engines.FLASH_NEXT, served_ids={FN})
    assert gw.loaded and set(gw.loaded) == {FN}


# --- the model change -------------------------------------------------------------------------


def _flash_up() -> _Sup:
    return _Sup({"local-llm": "exited", "flash-next": "running"})


@pytest.mark.asyncio
async def test_a_model_change_keeps_the_engine_up_and_swaps_the_model() -> None:
    sup = _flash_up()
    gw = FakeLocalGateway(running={FN})
    store = FakeSettingsStore()
    store.values["llm_local_engine_effective"] = "flash-next"
    deps = _deps(sup, gw, store, local_models=_BOTH)
    status = await _run(EngineSwitcher(_FAST), deps, engines.FLASH_NEXT, model=Q4)

    assert status["stage"] == "done", status["reason"]
    assert sup.events == []  # no container restart: only the model changes
    assert gw.unloaded == [FN] and gw.loaded == [Q4]
    assert gw.probed == [f"text {Q4}", f"tool {Q4}", f"image {Q4}"]  # type: ignore[attr-defined]
    assert store.values["llm_local_flash_model"] == Q4
    assert status["flash_model"] == Q4 and status["flash_model_previous"] == FN
    assert local_catalog.sole_model(engines.FLASH_NEXT).id == Q4  # type: ignore[union-attr]


@pytest.mark.asyncio
async def test_a_failed_image_probe_puts_the_previous_model_back() -> None:
    """Vision is a must for the owner: a model that fails the image probe is not kept."""
    sup = _flash_up()
    gw = FakeLocalGateway(running={FN})
    gw.fail_probes = {"image"}  # type: ignore[attr-defined]
    store = FakeSettingsStore()
    store.values["llm_local_engine_effective"] = "flash-next"
    deps = _deps(sup, gw, store, local_models=_BOTH)
    status = await _run(EngineSwitcher(_FAST), deps, engines.FLASH_NEXT, model=Q4)

    assert status["stage"] == "rolled_back"
    assert "image probe" in status["reason"] and "was put back" in status["reason"]
    assert gw.loaded == [Q4, FN] and Q4 in gw.unloaded
    assert store.values["llm_local_flash_model"] == FN
    assert local_catalog.sole_model(engines.FLASH_NEXT).id == FN  # type: ignore[union-attr]


@pytest.mark.asyncio
async def test_a_failed_load_keeps_the_previous_selection() -> None:
    sup = _flash_up()
    gw = FakeLocalGateway(running={FN}, fail_load=True)
    store = FakeSettingsStore()
    store.values["llm_local_engine_effective"] = "flash-next"
    deps = _deps(sup, gw, store, local_models=_BOTH)
    status = await _run(EngineSwitcher(_FAST), deps, engines.FLASH_NEXT, model=Q4)

    assert status["stage"] in {"rolled_back", "failed"}
    assert "did not load" in status["reason"]
    assert store.values["llm_local_flash_model"] == FN


@pytest.mark.asyncio
async def test_switching_from_standard_onto_qwen4_selects_it_before_the_start() -> None:
    sup = _Sup({"local-llm": "running", "flash-next": "exited"})
    gw = FakeLocalGateway(running={"gpt-oss-120b"})
    store = FakeSettingsStore()
    deps = _deps(sup, gw, store, local_models=_BOTH)
    status = await _run(EngineSwitcher(_FAST), deps, engines.FLASH_NEXT, model=Q4)

    assert status["stage"] == "done", status["reason"]
    assert sup.events == ["stop local-llm", "start flash-next"]
    assert gw.loaded == [Q4]
    assert store.values["llm_local_flash_model"] == Q4


@pytest.mark.asyncio
async def test_a_failed_engine_switch_onto_qwen4_restores_the_selection() -> None:
    sup = _Sup({"local-llm": "running", "flash-next": "exited"})
    gw = FakeLocalGateway(running={"gpt-oss-120b"})
    gw.fail_probes = {"tool"}  # type: ignore[attr-defined]
    store = FakeSettingsStore()
    deps = _deps(sup, gw, store, local_models=_BOTH)
    status = await _run(EngineSwitcher(_FAST), deps, engines.FLASH_NEXT, model=Q4)

    assert status["stage"] == "rolled_back"
    assert store.values["llm_local_flash_model"] == FN
    assert store.values["llm_local_engine_effective"] == "standard"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("target", "model", "installed", "match"),
    [
        (engines.FLASH_NEXT, "gpt-oss-120b", _BOTH, "not a"),
        (engines.STANDARD, Q4, _BOTH, "not a"),
        (engines.FLASH_NEXT, Q4, ["gpt-oss-120b", FN], "not installed"),
    ],
)
async def test_a_bad_model_change_is_refused_and_touches_nothing(
    target: engines.Engine, model: str, installed: list[str], match: str
) -> None:
    sup = _flash_up()
    gw = FakeLocalGateway(running={FN})
    store = FakeSettingsStore()
    deps = _deps(sup, gw, store, local_models=installed)
    with pytest.raises(SwitchRefused, match=match):
        await EngineSwitcher(_FAST).begin(deps, target, source="owner", model=model)
    assert sup.events == [] and gw.unloaded == [] and "llm_local_flash_model" not in store.values


@pytest.mark.asyncio
async def test_the_same_model_on_the_running_engine_is_a_no_op() -> None:
    sup = _flash_up()
    gw = FakeLocalGateway(running={FN})
    store = FakeSettingsStore()
    store.values["llm_local_engine_effective"] = "flash-next"
    deps = _deps(sup, gw, store, local_models=_BOTH)
    status = await _run(EngineSwitcher(_FAST), deps, engines.FLASH_NEXT, model=FN)
    assert status["stage"] == "done" and gw.unloaded == [] and gw.loaded == []


# --- the llama.cpp patches at the new pin -----------------------------------------------------

_PATCHES = _REPO / "deploy" / "apply-llama-patches.sh"
_NATIVE_SERVER = """#include <fstream>
static void save_slot_checkpoints(server_slot & slot, const std::string & filepath) {}
void handle_save() {
                    res->is_save  = true;
}
"""


def test_native_checkpoints_get_only_the_marker_once(tmp_path: Path) -> None:
    """At 4066b9d upstream persists checkpoints in the slot file (#26004); the patch then only
    writes the `.ckpt` marker the api's kv_prefix gate looks for, and a re-run is a no-op."""
    server = tmp_path / "tools" / "server" / "server-context.cpp"
    server.parent.mkdir(parents=True)
    server.write_text(_NATIVE_SERVER)
    subprocess.run(["bash", str(_PATCHES), str(tmp_path)], check=True, capture_output=True)
    once = server.read_text()
    assert once.count("JBrain patch: native checkpoint marker") == 1
    assert "JBrain patch: persist context checkpoints" not in once
    assert '".ckpt"' in once
    subprocess.run(["bash", str(_PATCHES), str(tmp_path)], check=True, capture_output=True)
    assert server.read_text() == once


def test_only_the_selected_flash_model_is_loadable() -> None:
    fn, q4 = local_catalog.get(FN), local_catalog.get(Q4)
    assert fn is not None and q4 is not None
    assert local_catalog.load_blocked_reason(fn, engines.FLASH_NEXT) is None
    assert "change its model" in str(local_catalog.load_blocked_reason(q4, engines.FLASH_NEXT))
    local_catalog.set_flash_selection(Q4)
    assert local_catalog.load_blocked_reason(q4, engines.FLASH_NEXT) is None
    assert "serving Qwen4" in str(local_catalog.load_blocked_reason(fn, engines.FLASH_NEXT))
    assert "switch engines" in str(local_catalog.load_blocked_reason(q4, engines.STANDARD))


def test_the_engine_read_lists_the_flash_models_and_refuses_an_uninstalled_one(
    owner_box: tuple[Any, Any],
) -> None:
    client, _app = owner_box
    body = client.get("/api/settings/llm/engine").json()
    assert body["flash_model"] == FN
    rows = {m["id"]: m for m in body["flash_models"]}
    assert list(rows) == [FN, Q4, Q4E]
    assert rows[FN]["installed"] is True and rows[Q4]["installed"] is False
    assert rows[Q4]["pool_choices"] == [2097152]
    assert rows[Q4]["n_slots"] == 14 and rows[FN]["n_slots"] == 11
    assert rows[Q4]["pool_cells"] == 2097152
    assert rows[Q4]["supports_vision"] is True
    # The display quant, so the page can tell the two Qwen4 builds apart.
    assert rows[Q4]["quant"] == "UD-Q4_K_XL" and rows[Q4E]["quant"] == "UD-Q4_K_XL + Q8 engram"
    resp = client.post("/api/settings/llm/engine", json={"engine": "flash-next", "model": Q4})
    assert resp.status_code == 409 and "not installed" in resp.json()["detail"]


def test_the_engine_read_prices_every_gufo_pool_and_kv_type(owner_box: tuple[Any, Any]) -> None:
    client, _app = owner_box
    body = client.get("/api/settings/llm/engine").json()
    rows = {m["id"]: m for m in body["gufo_models"]}
    assert list(rows) == [
        local_catalog.GUFO_QWEN4_ID,
        local_catalog.GUFO_QWEN4_Q8_ID,
        local_catalog.GUFO_FLASH_NEXT_ID,
        local_catalog.GUFO_FLASH_NEXT_Q8E_ID,
    ]
    assert body["gufo_model"] == local_catalog.GUFO_QWEN4_ID
    gufo = rows[local_catalog.GUFO_QWEN4_ID]
    assert gufo["installed"] is False
    assert gufo["pool_choices"] == [1048576, 1572864, 2097152, 2621440, 3145728]
    assert gufo["kv_type"] == gufo["default_kv_type"] == "q8_0"
    assert gufo["cache_ram_gb"] == 10
    assert [(c["gb"], c["tokens"]["q8_mix_fit"]) for c in gufo["cache_ram_choices"]] == [
        (0, 0),
        (5, 350_000),
        (10, 700_000),
        (16, 1_150_000),
    ]
    assert gufo["cache_ram_choices"][2]["tokens"]["f16"] == 400_000
    # Off still stages the disk tier's writes; the served size is the model's own figure.
    assert [c["host_gb"] for c in gufo["cache_ram_choices"]] == [0.5, 5, 10, 16]
    assert gufo["cache_host_gb"] == 10
    assert sorted(gufo["kv_types"]) == ["f16", "q8_0", "q8_fit", "q8_mix", "q8_mix_fit"]
    choices = {(c["pool_cells"], c["kv_type"]): c["load_gb"] for c in gufo["load_choices"]}
    assert len(choices) == 25  # five pools by five K/V types
    # The served shape's figure is the one load_gb reports, and f16 costs more at every size.
    assert choices[(gufo["pool_cells"], "q8_0")] == gufo["load_gb"]
    for cells in gufo["pool_choices"]:
        assert choices[(cells, "f16")] > choices[(cells, "q8_0")]
        for kv in local_catalog.GUFO_KV_Q8_VARIANTS:
            assert choices[(cells, kv)] == choices[(cells, "q8_0")]
    # Flash-Next's 0004 refuses q8_0 K/V: F16 only, over a much smaller pool (G7).
    for fid in (local_catalog.GUFO_FLASH_NEXT_ID, local_catalog.GUFO_FLASH_NEXT_Q8E_ID):
        row = rows[fid]
        assert row["kv_types"] == [] and row["kv_type"] is None
        assert row["cache_ram_choices"] == [] and row["cache_ram_gb"] is None
        assert row["cache_host_gb"] == 4  # fixed, and still memory the page must count
        assert row["pool_choices"] == [262144, 393216, 524288]
        assert [c["kv_type"] for c in row["load_choices"]] == [None] * 3
    assert rows[local_catalog.GUFO_FLASH_NEXT_Q8E_ID]["quant"].endswith("Q8 engram")
    # A fixed-type Pooled model prices each pool once, with no type.
    fn = next(m for m in body["flash_models"] if m["id"] == FN)
    assert fn["kv_types"] == [] and fn["kv_type"] is None
    assert [c["kv_type"] for c in fn["load_choices"]] == [None] * len(fn["pool_choices"])


def test_an_uninstalled_selection_routes_where_the_config_points(tmp_path: Path) -> None:
    """Qwen4 selected, then uninstalled: the config falls back to Flash-Next, so the remap, the
    Load gate and the roster must too — never route every call to a name nothing serves."""
    local_catalog.set_flash_installed(["gpt-oss-120b", FN])
    local_catalog.set_flash_selection(Q4)
    fn = local_catalog.get(FN)
    assert fn is not None
    assert local_catalog.remap_for_engine("gpt-oss-120b", engines.FLASH_NEXT) == FN
    assert local_catalog.load_blocked_reason(fn, engines.FLASH_NEXT) is None
    text = llama_swap_config.render(
        [_on_disk(tmp_path, FN)], str(tmp_path), engine=engines.FLASH_NEXT, flash_model=Q4
    )
    assert list(yaml.safe_load(text)["models"]) == [FN]
    # And the mirror: Flash-Next uninstalled with no selection ever made serves Qwen4.
    local_catalog.set_flash_installed(["gpt-oss-120b", Q4])
    local_catalog.set_flash_selection(None)
    assert local_catalog.remap_for_engine("gpt-oss-120b", engines.FLASH_NEXT) == Q4


@pytest.mark.asyncio
async def test_another_process_learns_the_selection_from_its_engine_read() -> None:
    """The worker never writes the key; its effective-engine read is what stamps it."""
    store = FakeSettingsStore()
    store.values["llm_local_flash_model"] = Q4
    store.values["llm_local_engine_effective"] = "flash-next"
    assert local_catalog.remap_for_engine("gpt-oss-120b", engines.FLASH_NEXT) == FN
    loader = engines.ActiveEngine(lambda: store.llm_local_engine_effective(None), ttl_s=0.0)
    assert await loader.get() == engines.FLASH_NEXT
    assert local_catalog.remap_for_engine("gpt-oss-120b", engines.FLASH_NEXT) == Q4


@pytest.mark.parametrize("pick", [FN, Q4])
def test_a_render_without_an_explicit_model_uses_the_stamped_selection(
    tmp_path: Path, pick: str
) -> None:
    """Every production render (the pre-load re-stamp, boot reconcile, the deploy CLI) passes
    no `flash_model` and relies on the process selection the settings read stamped."""
    entries = [_on_disk(tmp_path, FN), _on_disk(tmp_path, Q4)]
    local_catalog.set_flash_selection(pick)
    text = llama_swap_config.render(entries, str(tmp_path), engine=engines.FLASH_NEXT)
    assert list(yaml.safe_load(text)["models"]) == [pick]


@pytest.mark.asyncio
async def test_a_plain_switch_serves_the_fallback_when_the_selection_was_uninstalled() -> None:
    sup = _Sup({"local-llm": "running", "flash-next": "exited"})
    gw = FakeLocalGateway(running={"gpt-oss-120b"})
    store = FakeSettingsStore()
    store.values["llm_local_flash_model"] = Q4
    deps = _deps(sup, gw, store, local_models=["gpt-oss-120b", FN])
    local_catalog.set_flash_installed(["gpt-oss-120b", FN])
    status = await _run(EngineSwitcher(_FAST), deps, engines.FLASH_NEXT)
    assert status["stage"] == "done", status["reason"]
    assert gw.loaded == [FN]


@pytest.mark.asyncio
async def test_the_pre_load_restamp_renders_the_stored_selection_not_the_global(
    tmp_path: Path,
) -> None:
    """Another request's settings read can re-stamp the process-global with an old value
    mid-switch; the re-stamp before a load must render the model the store holds."""
    from jbrain.api import llm_settings
    from jbrain.config import Settings

    _on_disk(tmp_path, FN)
    _on_disk(tmp_path, Q4)
    store = FakeSettingsStore()
    store.values["llm_local_engine_effective"] = "flash-next"
    store.values["llm_local_flash_model"] = Q4
    settings = Settings(
        database_url="postgresql+asyncpg://nobody@localhost:1/none",
        local_llm_enabled=True,
        local_models=[FN, Q4],
        local_models_dir=str(tmp_path),
    )

    real_read = store.llm_local_flash_model

    async def _stale_global_after_read(ctx: object) -> str:
        value = await real_read(ctx)
        local_catalog.set_flash_selection(FN)  # a racing reader stamps the old pick
        return value

    store.llm_local_flash_model = _stale_global_after_read  # type: ignore[method-assign]
    await llm_settings._regen_gateway_config(settings, store)  # type: ignore[arg-type]
    rendered = yaml.safe_load((tmp_path / engines.CONFIG_FILE[engines.FLASH_NEXT]).read_text())
    assert list(rendered["models"]) == [Q4]


@pytest.mark.asyncio
async def test_asking_for_the_fallback_already_served_is_a_no_op() -> None:
    """Qwen4 picked, then uninstalled: Flash-Next serves, so picking it changes nothing and
    the owner's stored pick is left alone for a reinstall."""
    sup = _flash_up()
    gw = FakeLocalGateway(running={FN})
    store = FakeSettingsStore()
    store.values["llm_local_engine_effective"] = "flash-next"
    store.values["llm_local_flash_model"] = Q4
    local_catalog.set_flash_installed(["gpt-oss-120b", FN])
    deps = _deps(sup, gw, store, local_models=["gpt-oss-120b", FN])
    status = await _run(EngineSwitcher(_FAST), deps, engines.FLASH_NEXT, model=FN)
    assert status["stage"] == "done" and gw.unloaded == [] and gw.loaded == []
    assert store.values["llm_local_flash_model"] == Q4


def test_operator_mtp_flags_survive_on_the_flash_pool_and_catalog_ones_do_not(
    tmp_path: Path,
) -> None:
    # FLASH_ENGINE_QWEN4_MTP_PLAN §3.3's spike: on a pooled model the slot count is the pool's,
    # so an operator's `--spec-*` (the extra-args route, debug-operable) is kept, not traded
    # away for slots as on a standard multi-slot model.
    entry = _on_disk(tmp_path, Q4)
    spec = ["--spec-type", "draft-mtp", "--spec-draft-n-max", "2"]

    def cmd(extra: dict[str, list[str]], m: dict[str, object] = entry) -> list[str]:
        text = llama_swap_config.render(
            [m], str(tmp_path), engine=engines.FLASH_NEXT, flash_model=Q4, extra_args=extra
        )
        return str(yaml.safe_load(text)["models"][Q4]["cmd"]).split()

    on = cmd({Q4: spec})
    assert on[on.index("--spec-type") + 1] == "draft-mtp"
    assert on[on.index("--spec-draft-n-max") + 1] == "2"
    assert on[on.index("-np") + 1] == "14" and "--kv-unified" in on
    assert "--spec-type" not in cmd({})
    catalog_spec = dict(entry, extra_server_args=[*entry["extra_server_args"], *spec])  # type: ignore[misc]
    assert "--spec-type" not in cmd({}, catalog_spec)
    # Catalog mode dropped, operator tuning alone: no mode is left, so no tuning either.
    tuning = cmd({Q4: ["--spec-draft-n-max", "2"]}, catalog_spec)
    assert "--spec-type" not in tuning and "--spec-draft-n-max" not in tuning


def test_the_two_qwen4_builds_read_differently_on_the_engine_page() -> None:
    # The page shows the label's first part, which is the same for both builds, so the quant
    # line is all that says which one serves.
    q8e, q4 = local_catalog.get(Q4E), local_catalog.get(Q4)
    assert q8e is not None and q4 is not None
    assert q8e.label.split(" · ")[0] == q4.label.split(" · ")[0]
    assert q8e.quant_label == "UD-Q4_K_XL + Q8 engram" and q4.quant_label == "UD-Q4_K_XL"
