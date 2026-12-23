"""The Gufo engine's identity, catalog entry, K/V type pricing and launch line
(docs/plans/GUFO_ENGINE_PLAN.md G2).

Gufo is built before its image exists, so everything here is checked against the catalog and a
laid-down weights folder: the render is pinned by a golden file, and each pricing function is
checked to follow the owner's K/V type.
"""

import os
import runpy
import sys
from collections.abc import Iterator
from dataclasses import asdict, replace
from pathlib import Path

import pytest
import yaml

from jbrain.llm import engine as engines
from jbrain.llm import launch_flags, llama_swap_config, local_catalog, local_weights, slot_roles

_GOLDEN = Path(__file__).parent / "fixtures" / "llama_swap_gufo.golden.yaml"
_SHARD = "Qwen4-35B-A3B-UD-Q4_K_XL-{n}-of-00002.gguf"
_ENGRAM = "Qwen4-35B-A3B-engram-Q8_0.gguf_file"


def _q8e() -> local_catalog.LocalModel:
    model = local_catalog.get("qwen4-35b-a3b-q8e")
    assert model is not None
    return model


def _gufo() -> local_catalog.LocalModel:
    model = local_catalog.get(local_catalog.GUFO_QWEN4_ID)
    assert model is not None
    return model


@pytest.fixture(autouse=True)
def _no_saved_kv_types() -> Iterator[None]:
    local_catalog.set_kv_type_selection({})
    local_catalog.set_cache_ram_selection({})
    yield
    local_catalog.set_kv_type_selection({})
    local_catalog.set_cache_ram_selection({})


def _lay_down(root: Path, *, link: bool = True, engram: bool = True, shard2: bool = True) -> None:
    """The box's layout: q8e's shard 1 and engram in its folder, and in Gufo's a relative link
    to that shard 1, its own shard 2, and the projector in `mmproj/`."""
    base = root / "qwen4-35b-a3b-q8e"
    (base / "UD-Q4_K_XL").mkdir(parents=True)
    (base / "UD-Q4_K_XL" / _SHARD.format(n="00001")).write_bytes(b"\0" * 3000)
    if engram:
        (base / "engram").mkdir()
        (base / "engram" / _ENGRAM).write_bytes(b"\0" * 5000)
    own = root / local_catalog.GUFO_QWEN4_ID
    (own / "UD-Q4_K_XL").mkdir(parents=True)
    if link:
        os.symlink(
            os.path.join("..", "..", "qwen4-35b-a3b-q8e", "UD-Q4_K_XL", _SHARD.format(n="00001")),
            own / "UD-Q4_K_XL" / _SHARD.format(n="00001"),
        )
    if shard2:
        (own / "UD-Q4_K_XL" / _SHARD.format(n="00002")).write_bytes(b"\0" * 2000)
    (own / "mmproj").mkdir()
    (own / "mmproj" / "mmproj-BF16.gguf").write_bytes(b"\0" * 1000)


def _manifest() -> list[dict[str, object]]:
    return [asdict(_gufo())]


# --- identity -------------------------------------------------------------------------------


def test_gufo_is_the_engine_with_its_own_service_and_config() -> None:
    assert engines.ENGINES == (engines.GUFO,)
    assert engines.SERVICE[engines.GUFO] == "gufo"
    assert engines.CONFIG_FILE[engines.GUFO] == "llama-swap.gufo.yaml"
    assert engines.LABEL[engines.GUFO] == "Gufo"
    assert engines.parse("gufo") == engines.GUFO
    assert engines.GUFO in engines.SELECTABLE


def test_the_gufo_engine_serves_its_selected_model_and_remaps_every_local_call_to_it() -> None:
    gufo = _gufo()
    # The first Gufo entry, served when no other is selected (G7 adds the rest).
    assert local_catalog.engine_models(engines.GUFO)[0] == gufo
    assert local_catalog.sole_model(engines.GUFO) == gufo
    assert local_catalog.remap_for_engine("qwen4-35b-a3b-q8e", engines.GUFO) == gufo.served_model
    assert local_catalog.remap_for_engine(gufo.served_model, engines.GUFO) == gufo.served_model
    assert local_catalog.load_blocked_reason(gufo, engines.GUFO) is None


# --- the catalog entry ----------------------------------------------------------------------


def test_the_entry_is_its_own_gufo_shape_not_a_copy_of_the_llama_cpp_one() -> None:
    gufo = _gufo()
    assert gufo.engine == engines.GUFO and gufo.serves
    assert local_catalog.self_caches(gufo.served_model)
    assert gufo.weights_from == "qwen4-35b-a3b-q8e"
    # Nothing llama-server: no reasoning-format flag, no image floor, no checkpoints, no graft.
    assert gufo.reasoning_format == ""
    assert gufo.image_min_tokens is None
    assert gufo.checkpoint_gb == 0.0 and gufo.served_ctx_checkpoints == 0
    assert gufo.mtp_graft_from == "" and gufo.ple_include is None
    assert gufo.supports_vision is True
    # A clip reaches Gufo as its frames (patch 0008); pictures are what an engine image
    # without that patch falls back to.
    assert gufo.supports_video and gufo.video_as_frames and gufo.watches_stills
    assert local_catalog.watches_video(gufo.served_model)
    assert gufo.mmproj_include == "mmproj-BF16.gguf"
    assert gufo.is_speculative and not gufo.is_mtp_speculative
    off = replace(gufo, extra_server_args=("--speculative", "off"))
    assert not off.is_speculative
    assert gufo.kv_types == (
        local_catalog.GUFO_KV_F16,
        local_catalog.GUFO_KV_Q8_0,
        *local_catalog.GUFO_KV_Q8_VARIANTS,
    )
    assert gufo.default_kv_type == local_catalog.GUFO_KV_Q8_0
    pool = gufo.kv_pool
    assert pool is not None and pool is slot_roles.GUFO_QWEN4_POOL
    assert pool.cell_choices == (1_048_576, 1_572_864, 2_097_152, 2_621_440, 3_145_728)
    assert pool.n_ctx == 2_097_152 and pool.n_slots == 14
    assert gufo.context_window == slot_roles.QWEN4_CTX_TRAIN


def test_its_download_glob_never_matches_shard_one() -> None:
    """`hf download` with a glob matching shard 1 would replace the link with a 24.7 GB copy."""
    import fnmatch

    gufo = _gufo()
    assert not fnmatch.fnmatch(_SHARD.format(n="00001"), gufo.gguf_include)
    assert fnmatch.fnmatch(_SHARD.format(n="00002"), gufo.gguf_include)


def test_resident_weights_leave_out_shard_two_and_the_engram() -> None:
    # Shard 1 with the MTP head (~23.0 GiB) and the projector (~0.84) stay; ~31 GiB is file read.
    assert local_catalog.resident_weights_gb(_gufo(), None) == pytest.approx(23.86, abs=0.05)


# --- pricing --------------------------------------------------------------------------------


def test_an_unsaved_pool_is_priced_at_its_default_size_not_the_context_window() -> None:
    gufo = _gufo()
    assert gufo.default_window == 2_097_152
    assert gufo.saved_window({}) == 2_097_152
    assert gufo.saved_window({gufo.id: 1_048_576}) == 1_048_576
    unsaved = local_catalog.footprint_gb(gufo, gufo.saved_window({}))
    assert unsaved == local_catalog.footprint_gb(gufo, 2_097_152)
    assert local_catalog.footprint_gb(gufo, 1_048_576) < unsaved


@pytest.mark.parametrize(
    ("kv_type", "pool_gb", "total_gb"),
    [
        # GUFO_ENGINE_PLAN §3: ~25 GiB of pool at q8_0, ~45 at F16; the totals are §3's ~69
        # and ~89 with a 10 GiB RAM cache in place of 16, and patch 0013's 1 GiB of pictures.
        (local_catalog.GUFO_KV_Q8_0, 24.8, 63.7),
        (local_catalog.GUFO_KV_F16, 45.4, 84.3),
    ],
)
def test_every_pricing_function_follows_the_kv_type(
    kv_type: str, pool_gb: float, total_gb: float
) -> None:
    gufo = _gufo()
    local_catalog.set_kv_type_selection({gufo.id: kv_type})
    assert local_catalog.kv_type(gufo) == kv_type
    window = gufo.default_window
    assert local_catalog._kv_gb(gufo, window, 14) == pytest.approx(pool_gb, abs=0.1)
    assert local_catalog.footprint_gb(gufo, window) == pytest.approx(total_gb, abs=0.2)
    host, device = local_catalog.declared_gb(gufo, window)
    # The RAM prefix cache and the prepared pictures are host-only; the rest reaches the GPU.
    assert host - device == pytest.approx(gufo.cache_ram_gb + gufo.picture_cache_gb, abs=0.01)
    assert host == pytest.approx(total_gb, abs=0.2)
    # A load books the device column: no llama.cpp vision warmup on Gufo.
    assert local_catalog.load_footprint_gb(gufo, window) == pytest.approx(device, abs=0.01)


def test_q8_0_is_the_default_and_an_unknown_saved_type_reads_as_it() -> None:
    gufo = _gufo()
    q8 = local_catalog.footprint_gb(gufo, gufo.default_window)
    local_catalog.set_kv_type_selection({gufo.id: "q4_0"})
    assert local_catalog.kv_type(gufo) == local_catalog.GUFO_KV_Q8_0
    assert local_catalog.footprint_gb(gufo, gufo.default_window) == q8
    # An explicit map wins over the process selection, for a caller pricing a choice.
    assert local_catalog.kv_type(gufo, {gufo.id: "f16"}) == "f16"


def test_a_load_prices_a_kv_type_that_is_not_saved() -> None:
    # The Engine page prices both types at each pool before either is saved.
    gufo = _gufo()
    window = gufo.default_window
    saved = local_catalog.load_footprint_gb(gufo, window)
    assert local_catalog.load_footprint_gb(gufo, window, kv_type="q8_0") == saved
    f16 = local_catalog.load_footprint_gb(gufo, window, kv_type="f16")
    local_catalog.set_kv_type_selection({gufo.id: "f16"})
    assert local_catalog.load_footprint_gb(gufo, window) == f16 > saved
    assert local_catalog.load_footprint_gb(gufo, window, kv_type="q8_0") == saved


def test_the_other_q8_types_price_as_q8_0_and_reach_the_launch_line(
    tmp_path: Path,
) -> None:
    # Patch 0005's types keep q8_0's 34 bytes per 32 values: only the rounding differs.
    _lay_down(tmp_path)
    gufo = _gufo()
    window = gufo.default_window
    q8 = local_catalog.load_footprint_gb(gufo, window, kv_type="q8_0")
    assert local_catalog.GUFO_KV_Q8_VARIANTS == ("q8_fit", "q8_mix", "q8_mix_fit")
    for kind in local_catalog.GUFO_KV_Q8_VARIANTS:
        assert local_catalog.load_footprint_gb(gufo, window, kv_type=kind) == q8
        assert local_catalog.kv_type(gufo, {gufo.id: kind}) == kind
        text = llama_swap_config.render(
            _manifest(), str(tmp_path), engine=engines.GUFO, kv_types={gufo.id: kind}
        )
        assert f"--kv-type {kind}" in text


def test_a_fixed_type_entry_keeps_its_one_rate() -> None:
    q8e = local_catalog.get("qwen4-35b-a3b-q8e")
    assert q8e is not None
    local_catalog.set_kv_type_selection({q8e.id: "f16"})
    assert local_catalog.kv_type(q8e) == ""
    assert local_catalog.kv_gb_per_128k(q8e) == q8e.kv_gb_per_128k


# --- weights --------------------------------------------------------------------------------


def test_the_link_and_shard_two_are_the_complete_split_set(tmp_path: Path) -> None:
    _lay_down(tmp_path)
    assert llama_swap_config.unresolved_ids(str(tmp_path), _manifest()) == ()


@pytest.mark.parametrize("missing", ["link", "engram", "shard2"])
def test_any_missing_file_leaves_the_entry_unresolved(tmp_path: Path, missing: str) -> None:
    _lay_down(tmp_path, **{missing: False})
    assert llama_swap_config.unresolved_ids(str(tmp_path), _manifest()) == (
        local_catalog.GUFO_QWEN4_ID,
    )


def test_the_measured_size_counts_the_linked_shard_and_the_base_engram(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _lay_down(tmp_path)
    monkeypatch.setattr(local_weights, "_BYTES_PER_GIB", 1)
    # shard 1 through the link (3000) + shard 2 (2000) + projector (1000) + base engram (5000)
    assert local_weights.weights_size_gb(str(tmp_path), local_catalog.GUFO_QWEN4_ID) == 11000


# --- the launch line ------------------------------------------------------------------------


def test_the_gufo_config_is_pinned_by_its_golden_file(tmp_path: Path) -> None:
    _lay_down(tmp_path)
    text = llama_swap_config.render(_manifest(), str(tmp_path), engine=engines.GUFO)
    assert text == _GOLDEN.read_text()


def test_nothing_refuses_a_request_gufos_scheduler_would_take(tmp_path: Path) -> None:
    """Unset, llama-swap stops at 10 requests and Gufo's HTTP server at 16 connections."""
    _lay_down(tmp_path)
    text = llama_swap_config.render(_manifest(), str(tmp_path), engine=engines.GUFO)
    (served,) = yaml.safe_load(text)["models"].values()
    most_sessions = max(slot_roles.QWEN4_POOL_SLOTS, *slot_roles.QWEN4_POOL_SLOT_CHOICES)
    gufo_queue = 16  # `gufo serve`'s --max-pending default
    server_args = served["cmd"].split(" llm ")[0].split()
    connections = int(server_args[server_args.index("--max-connections") + 1])
    assert min(served["concurrencyLimit"], connections) > most_sessions + gufo_queue


def test_the_render_carries_the_owner_kv_type_and_pool_size(tmp_path: Path) -> None:
    _lay_down(tmp_path)
    gufo = _gufo()
    text = llama_swap_config.render(
        _manifest(),
        str(tmp_path),
        engine=engines.GUFO,
        windows={gufo.id: 1_572_864},
        kv_types={gufo.id: "f16"},
    )
    assert "--kv-type f16" in text
    assert "--shared-state-tokens 1572864" in text
    # The per-request context stays the trained 1M whatever the pool.
    assert "--context 1048576" in text
    local_catalog.set_kv_type_selection({gufo.id: "f16"})
    assert "--kv-type f16" in llama_swap_config.render(
        _manifest(), str(tmp_path), engine=engines.GUFO
    )


def test_yarn_is_on_only_above_the_gguf_context(tmp_path: Path) -> None:
    _lay_down(tmp_path)
    entry = _manifest()[0]
    # The pinned GGUF is natively 1M (measured on the box): Gufo refuses --enable-yarn there.
    assert entry["gguf_context_length"] == slot_roles.QWEN4_CTX_TRAIN
    assert "--enable-yarn" not in llama_swap_config.render(
        [entry], str(tmp_path), engine=engines.GUFO
    )
    entry["gguf_context_length"] = 262_144
    assert "--enable-yarn" in llama_swap_config.render([entry], str(tmp_path), engine=engines.GUFO)


def test_operator_flags_are_gufo_flags_only(tmp_path: Path) -> None:
    _lay_down(tmp_path)
    gufo = _gufo()
    rejected: dict[str, str] = {}
    text = llama_swap_config.render(
        _manifest(),
        str(tmp_path),
        engine=engines.GUFO,
        extra_args={gufo.id: ["--speculative", "off", "--max-pending", "64"]},
        rejected=rejected,
    )
    assert rejected == {}
    assert text.count("--speculative") == 1 and "--speculative off" in text
    assert "--max-pending 64" in text
    text = llama_swap_config.render(
        _manifest(),
        str(tmp_path),
        engine=engines.GUFO,
        extra_args={gufo.id: ["-ub", "512"]},
        rejected=rejected,
    )
    assert "-ub" not in text and gufo.id in rejected


def test_the_gufo_allowlist_bounds_its_values() -> None:
    assert launch_flags.validate(["--speculative", "mtp"], gufo=True) == ["--speculative", "mtp"]
    assert launch_flags.validate(["--speculative", "off"], gufo=True) == ["--speculative", "off"]
    # Patch 0007's MTP knobs: the ceiling and the four gates, to sweep on the box.
    tuning = ["--mtp-draft-max", "3", "--mtp-gate", "0.7", "--mtp-alone-gate", "0.65"]
    tuning += ["--mtp-sampled-gate", "0.9", "--mtp-batch-drop", "1"]
    assert launch_flags.validate(tuning, gufo=True) == tuning
    # The cache trace's debug level (why each checkpoint was skipped), from the debug API.
    assert launch_flags.validate(["--log-level", "debug"], gufo=True) == ["--log-level", "debug"]
    for bad in (
        ["--log-level", "trace"],
        ["--speculative", "dflash2"],
        # Gufo's off word is `off`; `none` would make it refuse to start.
        ["--speculative", "none"],
        # Deprecated and ignored by Gufo: each model's gate sets the draft length.
        ["--draft-tokens", "3"],
        ["--mtp-draft-max", "0"],
        ["--mtp-draft-max", "8"],
        ["--mtp-gate", "1.5"],
        ["--mtp-sampled-gate", "-0.1"],
        ["--mtp-alone-gate", "0.12345"],
        ["--mtp-batch-drop", "nan"],
        ["--max-pending", "0"],
        ["--cache-ram-bytes", "1"],
        ["--kv-type", "f16"],
        ["-ctk", "q8_0"],
    ):
        with pytest.raises(launch_flags.LaunchFlagError):
            launch_flags.validate(bad, gufo=True)
    # And Gufo's flags mean nothing to llama-server.
    with pytest.raises(launch_flags.LaunchFlagError):
        launch_flags.validate(["--speculative", "mtp"])


def test_the_readers_parse_the_gufo_line(tmp_path: Path) -> None:
    _lay_down(tmp_path)
    gufo = _gufo()
    llama_swap_config.write(
        str(tmp_path), _manifest(), engine=engines.GUFO, windows={gufo.id: 1_048_576}
    )
    assert llama_swap_config.served_shape_from_config(str(tmp_path), engines.GUFO) == {
        gufo.served_model: (1_048_576, 14)
    }
    assert llama_swap_config.served_pool_cells_from_config(str(tmp_path), engines.GUFO) == {
        gufo.served_model: 1_048_576
    }
    text = (tmp_path / engines.CONFIG_FILE[engines.GUFO]).read_text()
    assert "gufo serve" in text
    # No slot-save directory: Gufo has no slot save/restore.
    assert not (tmp_path / ".kvslots").exists()


def test_a_dangling_link_is_a_missing_shard(tmp_path: Path) -> None:
    _lay_down(tmp_path)
    (tmp_path / "qwen4-35b-a3b-q8e" / "UD-Q4_K_XL" / _SHARD.format(n="00001")).unlink()
    assert llama_swap_config.unresolved_ids(str(tmp_path), _manifest()) == (
        local_catalog.GUFO_QWEN4_ID,
    )


def test_a_db_less_reader_prices_the_kv_type_the_config_serves(tmp_path: Path) -> None:
    """The update smoketest has no database: it reads the type back off the rendered line."""
    _lay_down(tmp_path)
    gufo = _gufo()
    llama_swap_config.write(
        str(tmp_path), _manifest(), engine=engines.GUFO, kv_types={gufo.id: "f16"}
    )
    assert llama_swap_config.served_kv_types_from_config(str(tmp_path), engines.GUFO) == {
        gufo.served_model: "f16"
    }


@pytest.mark.parametrize("gb", [None, 0, 5, 16])
def test_a_db_less_reader_books_the_ram_cache_the_config_serves(
    tmp_path: Path, gb: int | None
) -> None:
    _lay_down(tmp_path)
    gufo = _gufo()
    local_catalog.set_cache_ram_selection({} if gb is None else {gufo.id: gb})
    llama_swap_config.write(str(tmp_path), _manifest(), engine=engines.GUFO)
    assert llama_swap_config.served_cache_ram_from_config(str(tmp_path), engines.GUFO) == {
        gufo.served_model: 10 if gb is None else gb
    }


def test_the_ram_cache_is_sized_by_the_chat_it_holds() -> None:
    """The sizes the settings page offers, and the chat lengths it says they fit."""
    gufo = _gufo()
    assert gufo.cache_ram_choices == (0, 5, 10, 16)
    assert local_catalog.served_cache_ram_gb(gufo) == 10
    assert local_catalog.checkpoint_tokens(gufo, 0) == 0
    assert local_catalog.checkpoint_tokens(gufo, 5) >= 350_000
    assert local_catalog.checkpoint_tokens(gufo, 10) >= 700_000
    assert local_catalog.checkpoint_tokens(gufo, 16) >= 1_000_000
    # f16 rows are nearly twice q8_0's, so the same memory holds a chat about half as long.
    assert 400_000 <= local_catalog.checkpoint_tokens(gufo, 10, "f16") < 450_000
    local_catalog.set_kv_type_selection({gufo.id: "f16"})
    assert local_catalog.checkpoint_tokens(gufo, 10) < 450_000
    # A size the entry does not offer reads as the default; a fixed entry takes no selection.
    assert local_catalog.served_cache_ram_gb(gufo, {gufo.id: 7}) == 10
    flash = local_catalog.get(local_catalog.GUFO_FLASH_NEXT_ID)
    assert flash is not None and flash.cache_ram_choices == ()
    assert local_catalog.served_cache_ram_gb(flash, {flash.id: 0}) == flash.cache_ram_gb


def test_an_unsized_load_footprint_prices_the_pool_default() -> None:
    gufo = _gufo()
    assert local_catalog.load_footprint_gb(gufo) == local_catalog.load_footprint_gb(
        gufo, gufo.default_window
    )


@pytest.mark.parametrize("gufo", [True, False])
def test_a_flag_left_without_its_value_is_refused(gufo: bool) -> None:
    flag = "--max-pending" if gufo else "-ub"
    other = ["--speculative", "mtp"] if gufo else ["--swa-full"]
    for args in ([flag], [flag, *other]):
        with pytest.raises(launch_flags.LaunchFlagError):
            launch_flags.validate(args, gufo=gufo)


def test_the_launch_line_keeps_one_long_chats_checkpoint_in_ram_and_prefixes_on_disk(
    tmp_path: Path,
) -> None:
    """Owner, 2026-12-22: RAM for one long chat's checkpoint, so a Stop mid-answer has a point to
    go back to; the disk tier holds the keeper's primed prefixes only (every other request says
    `cache_persist: false`)."""
    _lay_down(tmp_path)
    text = llama_swap_config.render(_manifest(), str(tmp_path), engine=engines.GUFO)
    gufo = local_catalog.get(local_catalog.GUFO_QWEN4_ID)
    assert gufo is not None
    assert f"--cache-ram-bytes {10 * 1024**3}" in text
    # A chat of 700k tokens fits the ~89% of the budget Gufo gives checkpoints.
    assert 0.89 * gufo.cache_ram_gb * 1024**3 > 700_000 * 12_800 + 60_000_000
    disk = f"{llama_swap_config.GUFO_PROMPT_CACHE_DIR}/{gufo.id}"
    assert f"--cache-disk {disk} --cache-disk-bytes {32 * 1024**3}" in text
    assert local_catalog.engine_cache_host_gb(gufo) == gufo.cache_ram_gb + gufo.picture_cache_gb


def test_an_entry_with_its_ram_cache_off_says_so_and_books_the_disk_backing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Gufo reads a `0` RAM budget as automatic (up to 32 GiB, never booked), so none is `off`."""
    gufo = local_catalog.get(local_catalog.GUFO_QWEN4_ID)
    assert gufo is not None
    local_catalog.set_cache_ram_selection({gufo.id: 0})
    assert (
        local_catalog.engine_cache_host_gb(gufo)
        == local_catalog.GUFO_DISK_CAPTURE_BACKING_GB + gufo.picture_cache_gb
    )
    _lay_down(tmp_path)
    text = llama_swap_config.render(_manifest(), str(tmp_path), engine=engines.GUFO)
    assert "--cache-ram-bytes off" in text and "--cache-ram-bytes 0" not in text


def test_an_entry_with_a_ram_cache_books_it() -> None:
    flash = local_catalog.get(local_catalog.GUFO_FLASH_NEXT_ID)
    # Flash-Next on Gufo keeps its small RAM cache and has no disk tier.
    assert flash is not None and flash.cache_ram_gb > 0 and flash.cache_disk_gb == 0
    # Both entries run on the qwen4exp runner patch 0013 gives the larger picture cache.
    patches = Path(__file__).resolve().parents[3] / "deploy" / "patches" / "gufo"
    patch = patches / "0013-long-chat-pictures.patch"
    assert "kLongContextCapacityBytes = 1024 * 1024 * 1024;" in patch.read_text()
    assert flash.picture_cache_gb == 1.0
    assert local_catalog.engine_cache_host_gb(flash) == flash.cache_ram_gb + flash.picture_cache_gb


# --- the linked install (GUFO_ENGINE_PLAN G2 "Weights") -----------------------------------


def test_installing_the_entry_installs_its_base_first() -> None:
    gid = local_catalog.GUFO_QWEN4_ID
    assert local_catalog.with_bases([gid]) == ["qwen4-35b-a3b-q8e", gid]
    assert local_catalog.with_bases(["qwen4-35b-a3b-q8e", gid, "x"]) == [
        "qwen4-35b-a3b-q8e",
        gid,
        "x",
    ]
    assert local_catalog.with_bases(["gpt-oss-120b"]) == ["gpt-oss-120b"]


def test_the_catalog_cli_prints_the_roster_with_its_bases(
    capsys: pytest.CaptureFixture[str],
) -> None:
    argv = sys.argv
    sys.argv = ["local_catalog", "--with-bases", local_catalog.GUFO_QWEN4_ID]
    try:
        runpy.run_module("jbrain.llm.local_catalog", run_name="__main__")
    finally:
        sys.argv = argv
    assert capsys.readouterr().out.split() == ["qwen4-35b-a3b-q8e", local_catalog.GUFO_QWEN4_ID]


def test_the_entry_downloads_only_shard_two_and_the_projector() -> None:
    gufo = _gufo()
    assert local_catalog.own_size_gb(gufo) == pytest.approx(10.73 + 0.84, abs=0.01)
    assert local_catalog.own_size_gb(_q8e()) == _q8e().size_gb


def test_the_progress_bytes_skip_the_link_to_the_base(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _lay_down(tmp_path)
    monkeypatch.setattr(local_weights, "_BYTES_PER_GIB", 1000)
    # Shard 2 (2000 B) and the projector (1000 B), never the linked shard 1 (3000 B).
    assert local_weights.dir_size_gb(str(tmp_path), local_catalog.GUFO_QWEN4_ID) == 3.0
    # The base's own folder counts its real files as before.
    assert local_weights.dir_size_gb(str(tmp_path), "qwen4-35b-a3b-q8e") == 8.0
