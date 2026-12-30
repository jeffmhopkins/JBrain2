"""The local-model catalog and how it drives the opt-in settings choices."""

import dataclasses
import json
from typing import Any

import pytest

from jbrain.config import Settings
from jbrain.llm import engine as engines
from jbrain.llm import local_catalog
from jbrain.llm.providers import active_local_override, provider_choices
from jbrain.llm.router import PROVIDERS, _split_spec
from tests.conftest import FAKE_SERVED_MODELS


def test_catalog_entries_are_well_formed() -> None:
    ids = [m.id for m in local_catalog.CATALOG]
    assert len(ids) == len(set(ids)), "catalog ids must be unique"
    for m in local_catalog.CATALOG:
        # Every spec parses and names the local provider the router knows.
        provider, model = _split_spec(m.id, m.spec)
        assert provider == "local" and provider in PROVIDERS
        assert model == m.served_model
        # The q8e base only holds the files its Gufo twin reads; it serves no tier.
        assert m.tiers or not m.serves, "a served model must serve at least one tier"
        # A vision-tier model must actually be vision-capable (and ship a projector).
        if "vision" in m.tiers:
            assert m.supports_vision and m.mmproj_include is not None


def test_reasoning_served_models_are_exactly_the_reasoning_capable_ones() -> None:
    # The router's gating set is derived from the catalog flag. Every model the box keeps
    # reasons; a non-reasoning one would be absent.
    expected = {m.served_model for m in local_catalog.CATALOG if m.supports_reasoning}
    # The suite's fake served models (`tests/conftest.py`) join the set; they are not catalog.
    assert expected == local_catalog.REASONING_SERVED_MODELS - FAKE_SERVED_MODELS
    assert local_catalog.GUFO_QWEN4_ID in local_catalog.REASONING_SERVED_MODELS
    plain = dataclasses.replace(local_catalog.CATALOG[0], supports_reasoning=False)
    assert plain.served_model not in {m.served_model for m in (plain,) if m.supports_reasoning}


def test_nothing_is_recommended_since_the_standard_models_were_retired() -> None:
    # The two the install prompt offered first (Qwen3-VL and gpt-oss-120b) went in the
    # 2026-12-05 cut; an empty set adds nothing to a sync's roster.
    assert local_catalog.recommended_ids() == ()


def test_retired_ids_are_gone_from_the_catalog_but_flagged_for_uninstall() -> None:
    # The decommissioned Qwen3.6 pair: removed from CATALOG (unselectable, unresolvable) but
    # kept in RETIRED_IDS so the sync force-uninstalls + prunes them from any box still holding
    # them (deploy/local-models-sync.sh reads retired_ids()). Superseded by the qwen3.8 twins.
    assert local_catalog.retired_ids() == (
        "qwen3.6-27b",
        "qwen3.6-27b-q4",
        # Dropped from CATALOG when MTP became a serving mode rather than a model, but never
        # listed here — so a box that installed it kept ~16.8 GB of weights nothing serves and
        # the owner cannot delete without a shell. Removing an id from the catalog hides it;
        # only this list reclaims the disk.
        "qwen3.8-27b-mtp",
        # The 2026-12-05 cut: every standard-engine model but the two small Qwen3.5s.
        "qwen3-vl-30b",
        "qwen3-vl-30b-q4",
        "llama-4-scout-int4",
        "gpt-oss-120b",
        "nemotron-3.5-lightning-30b",
        "qwen3.8-27b",
        "qwen3.8-27b-q4",
        "qwen3.8-27b-abliterated",
        "qwen3-coder-next",
        "qwen3-coder-next-q8",
        "glm-4.5-air",
        "qwen3-30b-a3b",
        "llama-3.3-70b",
        # Installed off-catalog, so only a tombstone here lets an update prune them.
        "nemotron-3-super-120b",
        "qwen3.5-122b-a10b-mtp",
        "qwen3-next-80b-a3b",
        "qwen3.5-0.8b",
        "qwen3.5-4b",
        "qwen3.8-flash-next",
        "qwen4-35b-a3b",
        # The 2026-12-30 cut: Qwen4 is the v3.5 build alone.
        "qwen4-35b-a3b-q8e-gufo",
        "qwen4-35b-a3b-q8-gufo",
    )
    catalog_ids = {m.id for m in local_catalog.CATALOG}
    for rid in local_catalog.retired_ids():
        assert rid not in catalog_ids  # dropped from the catalog…
        assert local_catalog.get(rid) is None  # …so nothing can route to it
    # A retired id is never also a live one (the tombstone can't shadow a served model).
    assert not (set(local_catalog.retired_ids()) & catalog_ids)


def test_reasoning_format_is_wired_only_for_the_think_emitters() -> None:
    # --reasoning-format is a llama-server flag, and Gufo is the only engine: no entry carries
    # one, the q8e base included, since it holds files and serves nothing.
    assert not {x.id for x in local_catalog.CATALOG if x.reasoning_format}


def _settings(**kw: Any) -> Settings:
    return Settings(database_url="postgresql+asyncpg://nobody@localhost:1/none", **kw)


def test_context_window_reads_the_catalog_then_falls_back() -> None:
    # Every catalog model serves its own window (the value the meter divides by).
    for m in local_catalog.CATALOG:
        assert local_catalog.context_window(m.served_model) == m.context_window
    # An unknown served name (a model outside the catalog) gets the safe default.
    assert (
        local_catalog.context_window("mystery-model")
        == local_catalog.DEFAULT_LOCAL_CONTEXT_WINDOW
        == 32768
    )


def test_max_context_window_is_native_when_known_else_the_served_default() -> None:
    # The override ceiling is the model's native window; never below its served default.
    for m in local_catalog.CATALOG:
        assert m.max_context_window >= m.context_window
        if m.native_context_window:
            assert m.max_context_window == m.native_context_window
        else:
            assert m.max_context_window == m.context_window
    qwen4 = local_catalog.get(local_catalog.GUFO_QWEN4_ID)
    flash = local_catalog.get(local_catalog.GUFO_FLASH_NEXT_ID)
    assert qwen4 is not None and qwen4.max_context_window == 1048576
    assert flash is not None and flash.max_context_window == 262144


def test_selected_keeps_catalog_order_and_drops_unknown() -> None:
    got = local_catalog.selected(
        [local_catalog.GUFO_FLASH_NEXT_ID, "nope", local_catalog.GUFO_QWEN4_ID]
    )
    assert [m.id for m in got] == [local_catalog.GUFO_QWEN4_ID, local_catalog.GUFO_FLASH_NEXT_ID]


def test_manifest_is_json_with_provisioning_fields() -> None:
    manifest = json.loads(local_catalog._manifest([local_catalog.GUFO_QWEN4_ID]))
    (entry,) = manifest
    assert entry["hf_repo"] == "unsloth/Qwen4-35B-A3B-GGUF"
    assert entry["gguf_include"] and entry["mmproj_include"]
    assert entry["served_model"] == local_catalog.GUFO_QWEN4_ID
    assert entry["engine"] == engines.GUFO and entry["serves"] is True


def test_a_pooled_footprint_is_the_pool_not_the_window() -> None:
    # Gufo serves every session from one K/V pool sized at load, so the window a caller asks
    # for moves nothing; a measured on-disk size replaces only the weights term.
    qwen4 = local_catalog.get(local_catalog.GUFO_QWEN4_ID)
    assert qwen4 is not None and qwen4.kv_pool is not None
    assert local_catalog.footprint_gb(qwen4, 65536) == local_catalog.footprint_gb(qwen4, 131072)
    measured = local_catalog.footprint_gb(qwen4, 65536, disk_gb=qwen4.size_gb - 10)
    assert measured == pytest.approx(local_catalog.footprint_gb(qwen4, 65536) - 10, abs=0.01)


def test_get_by_served_maps_served_name_to_catalog_entry() -> None:
    m = local_catalog.get_by_served(local_catalog.GUFO_FLASH_NEXT_ID)
    assert m is not None and m.id == local_catalog.GUFO_FLASH_NEXT_ID
    assert local_catalog.get_by_served("not-a-model") is None


def test_active_local_override_gates_reasoning_effort() -> None:
    # The agent.turn override the update's `local-activate` writes: a reasoning model carries
    # an effort (mirrors the settings PUT's REASONING_DEFAULT), a non-thinking one spec only.
    qwen4 = local_catalog.get(local_catalog.GUFO_QWEN4_ID)
    assert qwen4 is not None
    assert active_local_override(qwen4) == {
        "spec": f"local:{local_catalog.GUFO_QWEN4_ID}",
        "reasoning_effort": "low",
    }
    plain = dataclasses.replace(qwen4, supports_reasoning=False)
    assert active_local_override(plain) == {"spec": f"local:{local_catalog.GUFO_QWEN4_ID}"}


def test_choices_add_selected_local_models_when_enabled() -> None:
    q4, flash = local_catalog.GUFO_QWEN4_ID, local_catalog.GUFO_FLASH_NEXT_ID
    choices = provider_choices(_settings(local_llm_enabled=True, local_models=[q4, flash]))
    by_id = {c.id: c for c in choices}
    assert {q4, flash} <= set(by_id)
    assert by_id[q4].spec == f"local:{q4}"
    assert by_id[q4].supports_vision is True


def test_there_are_no_choices_when_local_hosting_off() -> None:
    assert provider_choices(_settings()) == ()


def test_enabled_but_empty_selection_falls_back_to_generic_local() -> None:
    choices = provider_choices(_settings(local_llm_enabled=True, local_llm_model="my-model"))
    by_id = {c.id: c for c in choices}
    assert by_id["local"].spec == "local:my-model"


def test_qwen38_hybrids_publish_an_effort_level_map_and_older_hybrids_do_not() -> None:
    # Qwen3.8's chat template reads a `reasoning_effort` level ON TOP OF the enable_thinking
    # toggle its predecessors had, and applies the card's own default (`xhigh`) when given
    # none — which spends thousands of reasoning tokens on a trivial prompt. So the Qwen3.8
    # entries carry a level map; the 3.5/3.6-era hybrids, whose templates genuinely ignore the
    # field, must NOT (sending one there would be noise on the wire).
    mapped = {m.id for m in local_catalog.CATALOG if m.thinking_effort_map}
    assert mapped == {
        # Qwen4 reads the same field (its own levels; QWEN4_EFFORT_LEVELS).
        "qwen4-35b-a3b-v35-gufo",
        # Flash-Next on Gufo keeps Flash-Next's own levels: the template is the same.
        "qwen3.8-flash-next-gufo",
        "qwen3.8-flash-next-q8e-gufo",
    }
    for model_id in mapped:
        model = local_catalog.get(model_id)
        assert model is not None
        # Our settings levels onto the card's: "none" is absent because it is the toggle
        # (thinking off), and Flash-Next's "high" is its top level, which it spells xhigh.
        # Qwen4 offers two thinking levels only, its low and its default high.
        expected = (
            {"low": "low", "medium": "high"}
            if model_id.startswith("qwen4-35b-a3b")
            else {"low": "low", "medium": "medium", "high": "xhigh"}
        )
        assert model.thinking_effort_map == expected
        assert "none" not in model.thinking_effort_map
    # A level map is only meaningful for a hybrid — every model carrying one must gate on it.
    assert all(local_catalog.get(i).hybrid_thinking for i in mapped)  # type: ignore[union-attr]


def test_the_residency_default_matches_the_settings_default() -> None:
    """Two defaults for one number is how a planner and a guard end up disagreeing.

    `ResidencyCoordinator` defaulted to 0.25 against `Settings.local_llm_free_ram_fraction`
    = 0.15, so any construction path that did not pass the fraction explicitly reserved
    30 GiB instead of 18.2 on this box — planning against a ceiling 12 GiB tighter than the
    one the guard and the settings meter use, and refusing loads the meter said would fit.
    """
    from jbrain.config import Settings
    from jbrain.llm.residency import DEFAULT_FREE_RAM_FRACTION

    settings_default = Settings.model_fields["local_llm_free_ram_fraction"].default
    assert settings_default == DEFAULT_FREE_RAM_FRACTION


def test_every_saved_override_names_a_model_the_cost_model_knows() -> None:
    """An override for an id outside the catalog is invisible, not inert.

    `residency._footprint` returns 0.0 for a served name it cannot resolve, so a model
    running under an unknown id costs the eviction budget NOTHING and can never be chosen
    as a victim. This asserts the catalog can still resolve everything it ships; the live
    box additionally carried saved overrides for `qwen3-235b-a22b` and
    `qwen3.5-122b-a10b-mtp`, which are in neither CATALOG nor RETIRED_IDS — those are
    settings rows to clean up, and this test is what stops the catalog side regressing.
    """
    catalog = local_catalog.CATALOG
    ids = {m.id for m in catalog}
    served = {m.served_model for m in catalog}
    assert len(ids) == len(catalog), "duplicate catalog ids"
    for model in catalog:
        assert local_catalog.get_by_served(model.served_model) is not None, model.id
    assert served, "catalog is empty"


# --- declared_gb: the reservation ledger's two columns -----------------------


@pytest.mark.parametrize("model", local_catalog.CATALOG, ids=lambda m: m.id)
def test_the_declared_host_column_IS_the_resident_footprint(
    model: local_catalog.LocalModel,
) -> None:
    """`declared_gb`'s host figure must equal `footprint_gb` to the centibyte, for every entry.

    This is the invariant that keeps the ledger from becoming a ninth memory budget. The
    eviction budget already sizes a resident model with `footprint_gb`; if the ledger charged a
    different number for the same model, the two would disagree about a box they both act on —
    which is precisely the shape of every failure this work exists to end. Asserted rather than
    commented, and asserted over the WHOLE catalog rather than a sample, because a new entry
    with an unusual shape (speculative, vision, hybrid) is exactly where a derivation drifts.

    The one stated exception is a pooled model, whose context checkpoints are allocated lazily
    and left out of the load charge (`local_catalog._lazy_checkpoints`): its host column is the
    footprint less exactly those, and nothing else."""
    window = model.context_window
    host, _device = local_catalog.declared_gb(model, window)
    lazy = (
        local_catalog._checkpoints_gb(model, model.default_slots)
        if model.kv_pool is not None
        else 0.0
    )
    assert host == pytest.approx(local_catalog.footprint_gb(model, window) - lazy, abs=0.011)
    if model.kv_pool is None:
        assert host == local_catalog.footprint_gb(model, window)


@pytest.mark.parametrize("model", local_catalog.CATALOG, ids=lambda m: m.id)
def test_the_device_column_is_the_host_column_minus_what_never_reaches_the_gpu(
    model: local_catalog.LocalModel,
) -> None:
    """Device is a SUBSET of host on this hardware, never a second pool to add on: the iGPU
    draws GTT from system RAM. The gap is exactly the host-only buffers — the context
    checkpoints (CONFIRMED on the box: raising the count from 2 to 16 left GTT unchanged) and
    llama.cpp's `--cache-ram`. Charging those to the device column would refuse loads that are
    safe; charging them to neither is how the host runs out while GTT looks comfortable."""
    window = model.context_window
    host, device = local_catalog.declared_gb(model, window)
    # `CACHE_RAM_GB` is 0.0 today, so that term proves nothing on its own — it is here so this
    # assertion follows the serving flag if that changes, not as evidence that two buffers are
    # being carried. The checkpoints are the term actually doing the work.
    # A pooled model's checkpoints are lazy and not charged at load (see the test above).
    checkpoints = (
        0.0
        if model.kv_pool is not None
        else model.checkpoint_gb
        * local_catalog.ctx_checkpoints(model.checkpoint_gb, model.served_ctx_checkpoints)
        * model.effective_slots(model.default_slots)
    )
    # Gufo's RAM prefix cache is per entry (`cache_ram_gb`), host memory like `-cram`; with it
    # off, a disk tier still stages its writes in host memory (`engine_cache_host_gb`).
    host_only = checkpoints + local_catalog.CACHE_RAM_GB + local_catalog.engine_cache_host_gb(model)
    assert device <= host
    assert host - device == pytest.approx(host_only, abs=0.011)


def test_only_the_engines_sent_video_set_a_video_sampling_rate() -> None:
    """`--video-fps` is server-wide and sizes every native clip's charge, so it is rendered
    from slot_roles.VIDEO_FPS and set exactly on the models that are sent video."""
    from jbrain.llm import slot_roles

    carriers = [m.id for m in local_catalog.CATALOG if "--video-fps" in m.extra_server_args]
    # Gufo takes a clip as frames JBrain cuts at that rate, and has no such flag.
    assert carriers == [
        m.id for m in local_catalog.CATALOG if m.supports_video and not m.video_as_frames
    ]
    for model_id in carriers:
        model = local_catalog.get(model_id)
        assert model is not None
        args = model.extra_server_args
        assert args[args.index("--video-fps") + 1] == f"{slot_roles.VIDEO_FPS:g}" == "1"
