"""GUFO_ENGINE_PLAN G7: the Gufo engine picks among five models — Qwen4 at Q4 with the Q8
engram, Qwen4 at UD-Q8_K_XL, Unsloth's v3.5 re-upload of that Q4 for comparison, Flash-Next at
UD-Q4_K_XL, and Flash-Next with the Q8 engram as an overlay over the Q4 folder. Each keeps its
own pool size, priced before the switch."""

from __future__ import annotations

import fnmatch
import os
from collections.abc import Iterator
from dataclasses import asdict
from pathlib import Path

import pytest

from jbrain.llm import engine as engines
from jbrain.llm import llama_swap_config, local_catalog, local_weights, slot_roles
from tests.unit.fakes import FakeSettingsStore

Q4E = local_catalog.GUFO_QWEN4_ID
Q8 = local_catalog.GUFO_QWEN4_Q8_ID
FN = local_catalog.GUFO_FLASH_NEXT_ID
FNE = local_catalog.GUFO_FLASH_NEXT_Q8E_ID
V35 = local_catalog.GUFO_QWEN4_V35_ID
Q8E_BASE = "qwen4-35b-a3b-q8e"
_FN_SHARD = "Qwen3.8-Flash-Next-UD-Q4_K_XL-{n}-of-00004.gguf"
_FN_ENGRAM = "Qwen3.8-Flash-Next-engram-Q8_0.gguf_file"
_MTP = "mtp-Qwen3.8-Flash-Next-shared-Q8_0.gguf"
_Q8_SHARD = "Qwen4-35B-A3B-UD-Q8_K_XL-{n}-of-00002.gguf"
_Q4_SHARD = "Qwen4-35B-A3B-UD-Q4_K_XL-{n}-of-00002.gguf"
_Q4_ENGRAM = "Qwen4-35B-A3B-engram-Q8_0.gguf_file"


def _get(model_id: str) -> local_catalog.LocalModel:
    model = local_catalog.get(model_id)
    assert model is not None
    return model


@pytest.fixture(autouse=True)
def _reset() -> Iterator[None]:
    local_catalog.set_gufo_selection(None)
    local_catalog.set_installed(None)
    local_catalog.set_kv_type_selection({})
    yield
    local_catalog.set_gufo_selection(None)
    local_catalog.set_installed(None)
    local_catalog.set_kv_type_selection({})


def _lay_down_flash_next(root: Path, *, engram: bool = True) -> None:
    """Flash-Next's Q4 folder (four shards, the MTP head, the projector) and the overlay's
    folder holding only the Q8 engram file."""
    own = root / FN
    (own / "UD-Q4_K_XL").mkdir(parents=True)
    for n in range(1, 5):
        (own / "UD-Q4_K_XL" / _FN_SHARD.format(n=f"{n:05d}")).write_bytes(b"\0" * 1000)
    (own / "MTP").mkdir()
    (own / "MTP" / _MTP).write_bytes(b"\0" * 300)
    (own / "mmproj").mkdir()
    (own / "mmproj" / "mmproj-BF16.gguf").write_bytes(b"\0" * 100)
    if engram:
        (root / FNE / "engram").mkdir(parents=True)
        (root / FNE / "engram" / _FN_ENGRAM).write_bytes(b"\0" * 2000)


def _lay_down_q8(root: Path) -> None:
    own = root / Q8 / "UD-Q8_K_XL"
    own.mkdir(parents=True)
    for n in (1, 2):
        (own / _Q8_SHARD.format(n=f"{n:05d}")).write_bytes(b"\0" * 1000)
    (root / Q8 / "mmproj").mkdir()
    (root / Q8 / "mmproj" / "mmproj-BF16.gguf").write_bytes(b"\0" * 100)


def _lay_down_v35(root: Path, *, shard2: bool = True) -> None:
    """q8e's folder (its old shard 1 and the Q8 engram) and the v3.5 entry's own shards and
    projector."""
    base = root / Q8E_BASE
    (base / "UD-Q4_K_XL").mkdir(parents=True)
    (base / "UD-Q4_K_XL" / _Q4_SHARD.format(n="00001")).write_bytes(b"\0" * 3000)
    (base / "engram").mkdir()
    (base / "engram" / _Q4_ENGRAM).write_bytes(b"\0" * 5000)
    own = root / V35 / "UD-Q4_K_XL"
    own.mkdir(parents=True)
    for n in (1, 2) if shard2 else (1,):
        (own / _Q4_SHARD.format(n=f"{n:05d}")).write_bytes(b"\0" * 1000)
    (root / V35 / "mmproj").mkdir()
    (root / V35 / "mmproj" / "mmproj-BF16.gguf").write_bytes(b"\0" * 100)


def _manifest(*ids: str) -> list[dict[str, object]]:
    return [asdict(_get(i)) for i in ids]


# --- the catalog ----------------------------------------------------------------------------


def test_gufo_offers_five_models_with_qwen4_q8e_first() -> None:
    assert [m.id for m in local_catalog.engine_models(engines.GUFO)] == [Q4E, Q8, V35, FN, FNE]
    # No selection (every box before G7) serves what it always did.
    assert local_catalog.gufo_model("") == _get(Q4E)
    assert local_catalog.gufo_model("not-a-gufo-entry") == _get(Q4E)
    assert local_catalog.gufo_model(FN) == _get(FN)


def test_flash_next_is_f16_only_over_a_much_smaller_pool() -> None:
    for model_id in (FN, FNE):
        m = _get(model_id)
        assert m.kv_types == () and m.default_kv_type == ""
        pool = m.kv_pool
        assert pool is slot_roles.GUFO_FLASH_NEXT_POOL and pool is not None
        assert pool.cell_choices == (262_144, 393_216, 524_288)
        assert pool.n_ctx == 262_144 and m.context_window == 262_144
    assert _get(Q8).kv_pool is slot_roles.GUFO_QWEN4_POOL


def test_the_globs_pick_each_entrys_own_files() -> None:
    fn, fne, q8 = _get(FN), _get(FNE), _get(Q8)
    for n in range(1, 5):
        assert fnmatch.fnmatch(_FN_SHARD.format(n=f"{n:05d}"), fn.gguf_include)
    assert fnmatch.fnmatch(_FN_SHARD.format(n="00004"), fn.engram_include)
    assert not fnmatch.fnmatch(_FN_SHARD.format(n="00003"), fn.engram_include)
    assert fnmatch.fnmatch(_FN_ENGRAM, fne.ngram_table_include)
    assert fnmatch.fnmatch(_Q8_SHARD.format(n="00002"), q8.engram_include)
    assert fne.is_overlay and not fn.is_overlay and not q8.is_overlay
    # The Qwen4 build that links its base is not an overlay: it holds its own shard 2.
    assert not _get(Q4E).is_overlay


def test_the_v35_build_is_the_q4_at_its_new_revision_with_everything_else_kept() -> None:
    q4, v35 = _get(Q4E), _get(V35)
    assert v35.hf_revision != q4.hf_revision and v35.hf_repo == q4.hf_repo
    assert v35.quant == q4.quant and v35.kv_pool is q4.kv_pool
    assert v35.extra_server_args == ("--speculative", "mtp")
    assert v35.weights_from == Q8E_BASE and not v35.is_overlay
    # Both shards are its own: q8e's shard 1 is the old revision's.
    for n in ("00001", "00002"):
        assert fnmatch.fnmatch(_Q4_SHARD.format(n=n), v35.gguf_include)
    assert local_catalog.with_bases([V35]) == [Q8E_BASE, V35]
    assert local_catalog.own_size_gb(v35) == pytest.approx(34.94)
    # Shard 1 (23.37 GiB, the Q8 head and embedding included) and the projector stay resident.
    assert local_catalog.resident_weights_gb(v35, None) == pytest.approx(24.21, abs=0.01)


def test_installing_the_overlay_installs_flash_next_first() -> None:
    assert local_catalog.with_bases([FNE]) == [FN, FNE]
    assert local_catalog.own_size_gb(_get(FNE)) == pytest.approx(50.67)
    assert local_catalog.own_size_gb(_get(FN)) == _get(FN).size_gb


def test_resident_weights_leave_out_each_engram() -> None:
    # Flash-Next Q4: 107.13 GiB less the IQ4_NL table it reads from the file.
    assert local_catalog.resident_weights_gb(_get(FN), None) == pytest.approx(80.31, abs=0.01)
    # The overlay holds the same resident weights: it swaps one file-read table for another.
    assert local_catalog.resident_weights_gb(_get(FNE), None) == pytest.approx(80.31, abs=0.01)
    assert local_catalog.resident_weights_gb(_get(Q8), None) == pytest.approx(38.58, abs=0.01)


# --- the selection --------------------------------------------------------------------------


def test_the_selection_routes_the_remap_and_falls_back_when_uninstalled() -> None:
    local_catalog.set_installed([Q4E, "qwen4-35b-a3b-q8e", FN])
    local_catalog.set_gufo_selection(FN)
    assert local_catalog.sole_model(engines.GUFO) == _get(FN)
    assert local_catalog.remap_for_engine("gpt-oss-120b", engines.GUFO) == _get(FN).served_model
    # Selected but not installed: the first installed Gufo entry, never a name nothing serves.
    local_catalog.set_gufo_selection(FNE)
    assert local_catalog.sole_model(engines.GUFO) == _get(Q4E)
    assert local_catalog.served_gufo_model(FNE, [FN, FNE]) == _get(FNE)
    assert local_catalog.served_gufo_model(Q8, [Q8]) == _get(Q8)


@pytest.mark.asyncio
async def test_the_store_keeps_the_gufo_selection() -> None:
    store = FakeSettingsStore()
    await store.set_llm_local_engine_model(None, engines.GUFO, FN)  # type: ignore[arg-type]
    assert await store.llm_local_engine_model(None, engines.GUFO) == FN  # type: ignore[arg-type]
    assert store.values["llm_local_gufo_model"] == FN
    assert "llm_local_flash_model" not in store.values


def test_the_render_serves_only_the_selected_entry(tmp_path: Path) -> None:
    _lay_down_flash_next(tmp_path)
    local_catalog.set_gufo_selection(FN)
    text = llama_swap_config.render(_manifest(Q4E, FN, FNE), str(tmp_path), engine=engines.GUFO)
    assert f"  {FN}:" in text and f"  {FNE}:" not in text and f"  {Q4E}:" not in text


# --- the launch line ------------------------------------------------------------------------


def test_flash_next_renders_f16_its_mtp_head_and_its_pool(tmp_path: Path) -> None:
    _lay_down_flash_next(tmp_path)
    local_catalog.set_gufo_selection(FN)
    text = llama_swap_config.render(
        _manifest(FN), str(tmp_path), engine=engines.GUFO, windows={FN: 393_216}
    )
    own = f"/models/{FN}" if "/models/" in text else str(tmp_path / FN)
    assert f"--model {own}/UD-Q4_K_XL/{_FN_SHARD.format(n='00001')}" in text
    assert f"--mtp-model {own}/MTP/{_MTP}" in text
    assert f"--mmproj {own}/mmproj/mmproj-BF16.gguf" in text
    assert "--shared-state-tokens 393216" in text and "--context 262144" in text
    # 0004 refuses q8_0 K/V for Flash-Next: no flag at all, so Gufo's F16 default holds.
    assert "--kv-type" not in text and "--ngram-table" not in text
    assert "--enable-yarn" not in text


def test_the_overlay_serves_the_base_folder_with_its_own_table(tmp_path: Path) -> None:
    _lay_down_flash_next(tmp_path)
    local_catalog.set_gufo_selection(FNE)
    text = llama_swap_config.render(_manifest(FNE), str(tmp_path), engine=engines.GUFO)
    base = f"/models/{FN}" if "/models/" in text else str(tmp_path / FN)
    own = f"/models/{FNE}" if "/models/" in text else str(tmp_path / FNE)
    assert f"--model {base}/UD-Q4_K_XL/{_FN_SHARD.format(n='00001')}" in text
    assert f"--ngram-table {own}/engram/{_FN_ENGRAM}" in text
    assert f"--mtp-model {base}/MTP/{_MTP}" in text
    assert f"--mmproj {base}/mmproj/mmproj-BF16.gguf" in text
    assert "--kv-type" not in text


def test_v35_serves_its_own_shards_with_q8es_engram(tmp_path: Path) -> None:
    _lay_down_v35(tmp_path)
    local_catalog.set_gufo_selection(V35)
    text = llama_swap_config.render(_manifest(V35), str(tmp_path), engine=engines.GUFO)
    own = f"/models/{V35}" if "/models/" in text else str(tmp_path / V35)
    base = f"/models/{Q8E_BASE}" if "/models/" in text else str(tmp_path / Q8E_BASE)
    assert f"--model {own}/UD-Q4_K_XL/{_Q4_SHARD.format(n='00001')}" in text
    assert f"--ngram-table {base}/engram/{_Q4_ENGRAM}" in text
    assert f"--mmproj {own}/mmproj/mmproj-BF16.gguf" in text
    assert "--speculative mtp" in text and "--kv-type q8_0" in text


def test_v35_resolves_only_with_both_of_its_shards(tmp_path: Path) -> None:
    _lay_down_v35(tmp_path / "full")
    assert llama_swap_config.unresolved_ids(str(tmp_path / "full"), _manifest(V35)) == ()
    _lay_down_v35(tmp_path / "half", shard2=False)
    assert llama_swap_config.unresolved_ids(str(tmp_path / "half"), _manifest(V35)) == (V35,)


def test_qwen4_q8_keeps_its_kv_type_choice(tmp_path: Path) -> None:
    _lay_down_q8(tmp_path)
    local_catalog.set_gufo_selection(Q8)
    text = llama_swap_config.render(
        _manifest(Q8), str(tmp_path), engine=engines.GUFO, kv_types={Q8: "f16"}
    )
    assert "--kv-type f16" in text and "--ngram-table" not in text
    assert "--shared-state-tokens 2097152" in text


# --- weights --------------------------------------------------------------------------------


def test_the_overlay_resolves_only_with_the_base_and_its_table(tmp_path: Path) -> None:
    _lay_down_flash_next(tmp_path, engram=False)
    assert llama_swap_config.unresolved_ids(str(tmp_path), _manifest(FN, FNE)) == (FNE,)
    _lay_down_flash_next(tmp_path / "full")
    assert llama_swap_config.unresolved_ids(str(tmp_path / "full"), _manifest(FN, FNE)) == ()


def test_a_missing_mtp_head_leaves_flash_next_unresolved(tmp_path: Path) -> None:
    _lay_down_flash_next(tmp_path)
    os.remove(tmp_path / FN / "MTP" / _MTP)
    assert llama_swap_config.unresolved_ids(str(tmp_path), _manifest(FN)) == (FN,)


def test_the_overlay_size_counts_the_whole_base(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _lay_down_flash_next(tmp_path)
    monkeypatch.setattr(local_weights, "_BYTES_PER_GIB", 1)
    # Its own table (2000) + the base's four shards, MTP head and projector (4400).
    assert local_weights.weights_size_gb(str(tmp_path), FNE) == 6400


def test_the_page_cache_drop_keeps_the_table_each_entry_reads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _lay_down_flash_next(tmp_path)
    opened: list[str] = []
    real_open = os.open
    monkeypatch.setattr(
        local_weights.os, "open", lambda p, *a, **k: opened.append(str(p)) or real_open(p, *a, **k)
    )
    local_weights.drop_weights_page_cache_except_mapped(str(tmp_path), FN)
    names = {os.path.basename(p) for p in opened}
    assert _FN_SHARD.format(n="00004") not in names
    assert _FN_SHARD.format(n="00001") in names and _MTP in names
    opened.clear()
    local_weights.drop_weights_page_cache_except_mapped(str(tmp_path), FNE)
    assert opened == []  # its folder holds only the table it serves


# --- the switch -----------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_model_change_on_running_gufo_swaps_the_model_and_rolls_back_on_failure() -> None:
    from jbrain.llm.engine_switch import EngineSwitcher
    from tests.unit.fakes import FakeLocalGateway
    from tests.unit.test_engine_switch import _FAST, _deps, _run, _Sup

    installed = ["qwen4-35b-a3b-q8e", Q4E, FN, FNE]
    q4e, fn, fne = (_get(i).served_model for i in (Q4E, FN, FNE))
    store = FakeSettingsStore()
    store.values["llm_local_engine_effective"] = "gufo"
    store.values["llm_local_gufo_model"] = Q4E
    sup = _Sup({"gufo": "running"})
    gw = FakeLocalGateway(running={q4e})
    status = await _run(
        EngineSwitcher(_FAST), _deps(sup, gw, store, local_models=installed), engines.GUFO, model=FN
    )
    assert status["stage"] == "done", status["reason"]
    assert sup.events == []  # the container stays up: only the model changes
    assert gw.unloaded == [q4e] and gw.loaded == [fn]
    assert store.values["llm_local_gufo_model"] == FN
    assert status["flash_model"] == FN and status["flash_model_previous"] == Q4E

    # A load that fails keeps Flash-Next selected (the fake fails its reload too).
    gw = FakeLocalGateway(running={fn}, fail_load=True)
    status = await _run(
        EngineSwitcher(_FAST),
        _deps(sup, gw, store, local_models=installed),
        engines.GUFO,
        model=FNE,
    )
    assert status["stage"] == "failed" and "selected again" in status["reason"]
    assert store.values["llm_local_gufo_model"] == FN


def test_the_render_takes_the_selection_it_is_given_over_the_process_one(tmp_path: Path) -> None:
    """The re-stamp passes the stored selection: another request's settings read can stamp the
    process-wide one with an older value while the re-stamp awaits."""
    _lay_down_flash_next(tmp_path)
    local_catalog.set_gufo_selection(FN)
    text = llama_swap_config.render(
        _manifest(FN, FNE), str(tmp_path), engine=engines.GUFO, gufo_model=FNE
    )
    assert f"  {FNE}:" in text and f"  {FN}:" not in text
