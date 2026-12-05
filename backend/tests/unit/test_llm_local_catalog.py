"""The local-model catalog and how it drives the opt-in settings choices."""

import dataclasses
import json
from typing import Any

import pytest

from jbrain.config import Settings
from jbrain.llm import gpu_guard, local_catalog
from jbrain.llm.providers import active_local_override, provider_choices
from jbrain.llm.router import PROVIDERS, _split_spec


def test_catalog_entries_are_well_formed() -> None:
    ids = [m.id for m in local_catalog.CATALOG]
    assert len(ids) == len(set(ids)), "catalog ids must be unique"
    for m in local_catalog.CATALOG:
        # Every spec parses and names the local provider the router knows.
        provider, model = _split_spec(m.id, m.spec)
        assert provider == "local" and provider in PROVIDERS
        assert model == m.served_model
        assert m.tiers, "a model must serve at least one tier"
        # A vision-tier model must actually be vision-capable (and ship a projector).
        if "vision" in m.tiers:
            assert m.supports_vision and m.mmproj_include is not None


def test_reasoning_served_models_are_exactly_the_reasoning_capable_ones() -> None:
    # The router's gating set is derived from the catalog flag; gpt-oss and GLM-Air
    # are the reasoning models, the Qwen Instruct/VL and Llama variants are not.
    expected = {m.served_model for m in local_catalog.CATALOG if m.supports_reasoning}
    assert expected == local_catalog.REASONING_SERVED_MODELS
    assert "gpt-oss-120b" in local_catalog.REASONING_SERVED_MODELS
    assert "glm-4.5-air" in local_catalog.REASONING_SERVED_MODELS
    assert "qwen3-30b-a3b" not in local_catalog.REASONING_SERVED_MODELS


def test_recommended_set_is_the_two_resident_models() -> None:
    assert local_catalog.recommended_ids() == ("qwen3-vl-30b", "gpt-oss-120b")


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
        # Installed off-catalog, so only a tombstone here lets an update prune them.
        "nemotron-3-super-120b",
        "qwen3.5-122b-a10b-mtp",
        "qwen3-next-80b-a3b",
    )
    catalog_ids = {m.id for m in local_catalog.CATALOG}
    for rid in local_catalog.retired_ids():
        assert rid not in catalog_ids  # dropped from the catalog…
        assert local_catalog.get(rid) is None  # …so nothing can route to it
    # A retired id is never also a live one (the tombstone can't shadow a served model).
    assert not (set(local_catalog.retired_ids()) & catalog_ids)


def test_context_window_reads_the_catalog_then_falls_back() -> None:
    # Every catalog model serves its own window (the same value the setup script
    # stamps into the llama-swap config and the meter divides by).
    for m in local_catalog.CATALOG:
        assert local_catalog.context_window(m.served_model) == m.context_window
    # gpt-oss-120b runs its full native window; the rest use the gateway default.
    gpt_oss = local_catalog.get("gpt-oss-120b")
    assert gpt_oss is not None and gpt_oss.context_window == 131072
    # An unknown served name (a model outside the catalog) gets the safe default.
    assert (
        local_catalog.context_window("mystery-model")
        == local_catalog.DEFAULT_LOCAL_CONTEXT_WINDOW
        == 32768
    )


def test_max_context_window_is_native_when_known_else_the_served_default() -> None:
    # The override ceiling is the model's native window; never below its served
    # default (the picker must always be able to keep the default selected).
    for m in local_catalog.CATALOG:
        assert m.max_context_window >= m.context_window
        if m.native_context_window:
            assert m.max_context_window == m.native_context_window
        else:
            assert m.max_context_window == m.context_window
    # The coder serves its FULL native 256k window — code mode wants the whole context,
    # so its served default and native ceiling coincide.
    coder = local_catalog.get("qwen3-coder-next")
    assert coder is not None
    assert coder.context_window == 262144 and coder.max_context_window == 262144
    # gpt-oss already serves its full native window, so default and ceiling coincide.
    gpt_oss = local_catalog.get("gpt-oss-120b")
    assert gpt_oss is not None and gpt_oss.max_context_window == 131072


def test_selected_keeps_catalog_order_and_drops_unknown() -> None:
    got = local_catalog.selected(["gpt-oss-120b", "nope", "qwen3-vl-30b"])
    assert [m.id for m in got] == ["qwen3-vl-30b", "gpt-oss-120b"]


def test_manifest_is_json_with_provisioning_fields() -> None:
    manifest = json.loads(local_catalog._manifest(["qwen3-vl-30b"]))
    (entry,) = manifest
    assert entry["hf_repo"] == "Qwen/Qwen3-VL-30B-A3B-Instruct-GGUF"
    assert entry["gguf_include"] and entry["mmproj_include"]
    assert entry["served_model"] == "qwen3-vl-30b-a3b"


def test_qwen3_vl_q4_is_a_memory_saver_vision_alt() -> None:
    # The Q4_K_M twin of the recommended Q8 Qwen3-VL: same model + repo, half the weights,
    # so it co-resides beside gpt-oss-120b instead of evicting it. Opt-in, lower OCR fidelity.
    m = local_catalog.get("qwen3-vl-30b-q4")
    assert m is not None
    assert m.tiers == ("vision", "low")
    # Vision-capable, and the projector stays F16 (fine text degrades first at low quant). The
    # include is a GLOB matching this repo's `mmproj-Qwen3VL-...-F16.gguf` (not the bare
    # `mmproj-F16.gguf` name) so the projector actually downloads — and it excludes the Q8_0 one.
    assert m.supports_vision and m.mmproj_include == "mmproj*F16.gguf"
    assert "Q8_0" not in m.mmproj_include  # the F16-only glob must not pull the Q8 projector
    assert m.supports_tools
    # Non-thinking, like the Q8 sibling — not in the reasoning gating set.
    assert not m.supports_reasoning
    assert not m.reasoning_format
    assert m.served_model not in local_catalog.REASONING_SERVED_MODELS
    # The Q4_K_M quant, pulled from the SAME official Qwen repo as the Q8 default.
    assert m.quant == "Q4_K_M"
    assert "Q4_K_M" in m.gguf_include
    assert m.hf_repo == "Qwen/Qwen3-VL-30B-A3B-Instruct-GGUF"
    # A distinct served name from the Q8 entry (both can be provisioned side by side).
    assert m.spec == "local:qwen3-vl-30b-a3b-q4"
    assert m.served_model != local_catalog.get("qwen3-vl-30b").served_model  # type: ignore[union-attr]
    # Materially lighter than the ~32 GiB Q8 entry — the whole point is co-residence headroom.
    assert m.size_gb < local_catalog.get("qwen3-vl-30b").size_gb  # type: ignore[union-attr]
    # Serves the conservative gateway default with the native 256k as the ceiling.
    assert m.context_window == local_catalog.DEFAULT_LOCAL_CONTEXT_WINDOW
    assert m.native_context_window == 262144
    # Opt-in: the Q8 entry stays the recommended default, this is never auto-provisioned.
    assert m.id not in local_catalog.recommended_ids()


def test_qwen3_vl_q4_includes_match_the_real_repo_filenames() -> None:
    # Regression: the bare string "mmproj-F16.gguf" matched NOTHING in the Qwen GGUF repo
    # (its projector is "mmproj-Qwen3VL-30B-A3B-Instruct-F16.gguf"), so `hf download --include`
    # and resolve_weight's glob pulled/resolved no projector — the install stuck at ~95% and the
    # gateway config would fail "download incomplete". The include feeds both, so it must fnmatch
    # the real F16 projector and the Q4_K_M weights, while excluding the Q8_0 projector/weights.
    from fnmatch import fnmatch

    m = local_catalog.get("qwen3-vl-30b-q4")
    assert m is not None and m.mmproj_include is not None
    f16 = "mmproj-Qwen3VL-30B-A3B-Instruct-F16.gguf"
    q8_proj = "mmproj-Qwen3VL-30B-A3B-Instruct-Q8_0.gguf"
    assert fnmatch(f16, m.mmproj_include), "F16 projector must match — else it never downloads"
    assert not fnmatch(q8_proj, m.mmproj_include), "must not pull the redundant Q8_0 projector"
    assert fnmatch("Qwen3VL-30B-A3B-Instruct-Q4_K_M.gguf", m.gguf_include)
    assert not fnmatch("Qwen3VL-30B-A3B-Instruct-Q8_0.gguf", m.gguf_include)


def test_llama_4_scout_is_a_vision_alt_at_int4() -> None:
    # Meta's Scout — a 109B/17B multimodal MoE at Unsloth's int4 dynamic quant, an
    # opt-in vision alternate to qwen3-vl-30b. Non-thinking (no reasoning channel).
    m = local_catalog.get("llama-4-scout-int4")
    assert m is not None
    assert m.tiers == ("vision", "low")
    # A vision-tier entry must be vision-capable and ship a projector (the well-formed
    # check enforces this too; assert the concrete facts here).
    assert m.supports_vision and m.mmproj_include == "mmproj-F16.gguf"
    assert m.supports_tools
    # Non-thinking — not in the reasoning gating set, no reasoning_format wired.
    assert not m.supports_reasoning
    assert not m.reasoning_format
    assert m.served_model not in local_catalog.REASONING_SERVED_MODELS
    # The int4 dynamic quant the manifest pulls, from Unsloth's Scout GGUF repo.
    assert m.quant == "UD-Q4_K_XL"
    assert "UD-Q4_K_XL" in m.gguf_include
    assert m.hf_repo == "unsloth/Llama-4-Scout-17B-16E-Instruct-GGUF"
    assert m.spec == "local:llama-4-scout-int4"
    # Serves the conservative gateway default; the native 10M window is capped to the
    # largest window an operator can realistically serve here (1M — ~105 GB with weights
    # + KV fits a 128 GB box), which the picker exposes as its ceiling.
    assert m.context_window == local_catalog.DEFAULT_LOCAL_CONTEXT_WINDOW
    assert m.native_context_window == 1_000_000 and m.max_context_window == 1_000_000
    # Opt-in, not part of the default resident set the install prompt offers.
    assert m.id not in local_catalog.recommended_ids()


def test_qwen38_27b_is_a_dense_vision_hybrid_reasoner_high_tier() -> None:
    # Qwen3.8-27B: a DENSE 27B multimodal (text + vision, image & video) hybrid reasoner at
    # 8-bit — the compact vision + high-tier entry. Thinking is the enable_thinking
    # chat-template toggle (hybrid), and it emits <think> so it pins --reasoning-format deepseek.
    from fnmatch import fnmatch

    m = local_catalog.get("qwen3.8-27b")
    assert m is not None
    assert m.tiers == ("vision", "high")
    assert m.supports_vision and m.supports_tools
    # The projector include is the EXACT F16 name, not a glob: this repo also has a
    # `mmproj-BF16.gguf` that a `mmproj*F16.gguf` glob would wrongly match.
    assert m.mmproj_include == "mmproj-F16.gguf"
    assert fnmatch("mmproj-F16.gguf", m.mmproj_include)
    assert not fnmatch("mmproj-BF16.gguf", m.mmproj_include)
    # Hybrid reasoner: in the gating set, <think> split via deepseek, on/off via enable_thinking.
    assert m.supports_reasoning and m.reasoning_format == "deepseek" and m.hybrid_thinking
    assert m.served_model in local_catalog.REASONING_SERVED_MODELS
    # 8-bit (near-lossless) from Unsloth's Qwen3.8 GGUF repo; the Q4 twin shares the repo.
    assert m.quant == "Q8_0" and "Q8_0" in m.gguf_include
    assert m.hf_repo == "unsloth/Qwen3.8-27B-GGUF"
    assert m.spec == "local:qwen3.8-27b"
    assert m.size_gb == 27.9
    # Its recommended sampling splits thinking vs non-thinking, like the other Qwen hybrids.
    assert m.sampling.presence_penalty == 1.5 and m.sampling.temperature == 0.7
    assert m.sampling_thinking is not None and m.sampling_thinking.temperature == 1.0
    # Serves the conservative gateway default with its native 262k window as the ceiling.
    assert m.context_window == local_catalog.DEFAULT_LOCAL_CONTEXT_WINDOW
    assert m.native_context_window == 262144 and m.max_context_window == 262144
    # Opt-in: the recommended default set stays the two resident models.
    assert m.id not in local_catalog.recommended_ids()


def test_qwen38_27b_q4_is_the_interactive_twin() -> None:
    # The Q4_K_M twin of the Q8 entry: same dense 27B + repo + projector, ~17 GiB — the
    # interactive daily driver while the Q8 twin is the quality-first option.
    m = local_catalog.get("qwen3.8-27b-q4")
    q8 = local_catalog.get("qwen3.8-27b")
    assert m is not None and q8 is not None
    assert m.tiers == ("vision", "high")
    assert m.supports_vision and m.supports_tools
    # The projector stays F16 even at Q4 weights (fine text degrades first under quantization).
    assert m.mmproj_include == "mmproj-F16.gguf"
    # Same hybrid-reasoner profile as the Q8 twin.
    assert m.supports_reasoning and m.reasoning_format == "deepseek" and m.hybrid_thinking
    assert m.served_model in local_catalog.REASONING_SERVED_MODELS
    # Q4_K_M from the SAME repo as the Q8 default, but a DISTINCT served name (both can be
    # provisioned side by side) and materially lighter weights.
    assert m.quant == "Q4_K_M" and "Q4_K_M" in m.gguf_include
    assert m.hf_repo == q8.hf_repo == "unsloth/Qwen3.8-27B-GGUF"
    assert m.spec == "local:qwen3.8-27b-q4"
    assert m.served_model != q8.served_model
    assert m.size_gb == 16.8 and m.size_gb < q8.size_gb
    assert m.context_window == local_catalog.DEFAULT_LOCAL_CONTEXT_WINDOW
    assert m.native_context_window == 262144
    assert m.id not in local_catalog.recommended_ids()


def test_qwen38_27b_q4_serves_mtp_as_a_mode_not_a_separate_entry() -> None:
    """MTP is a SERVING MODE of these weights, not a different model. It used to have its own
    catalog entry, which meant two identical 16.8 GB Q4_K_M entries differing only in flags —
    indistinguishable in the settings drawer.

    Measured at 128k before merging: 26.39 GiB resident against 26.02 for the same weights
    served without MTP, 2.40 tokens per forward pass, 22.41 t/s against ~11-12 unspeculated.
    Vision is unaffected — projector and MTP head coexist (19.07 GiB at 32k, +0.11 GiB for a
    full-resolution image encode, correct captions and OCR)."""
    m = local_catalog.get("qwen3.8-27b-q4")
    q8 = local_catalog.get("qwen3.8-27b")
    assert m is not None and q8 is not None
    assert local_catalog.get("qwen3.8-27b-mtp") is None  # the duplicate entry is gone

    # The speedup rides on flags, not a separate repo or draft file: the MTP head is already
    # in unsloth's GGUF (`blk.*.nextn.*`) and llama.cpp ignores it without --spec-type.
    assert m.is_speculative
    assert "--spec-type" in m.extra_server_args
    assert "draft-mtp" in m.extra_server_args
    assert m.hf_repo == q8.hf_repo == "unsloth/Qwen3.8-27B-GGUF"
    assert m.quant == "Q4_K_M" and "Q4_K_M" in m.gguf_include

    # Vision survives the merge, and the image floor is kept rather than dropped — now as a
    # first-class field (like context_window) rather than a raw flag, so an operator override
    # replaces it instead of being appended after it.
    assert m.supports_vision and m.mmproj_include
    # 2048, not llama.cpp's lower floor: measured three reads per floor on a label with fine
    # print, 1024 was usable one time in three (the rest invented company names) while 2048
    # read the core label every time. Pinned so a change to it is a deliberate one.
    assert m.image_min_tokens == 2048
    assert "--image-min-tokens" not in m.extra_server_args
    assert m.tiers == ("vision", "high")
    assert m.supports_tools

    # Both quants serve the same way, so the lineup differs by QUANT alone — which is the
    # whole point of collapsing the entries.
    assert q8.is_speculative and q8.quant == "Q8_0"


def test_qwen38_27b_abliterated_is_an_opt_in_red_team_probe() -> None:
    """The abliterated Qwen3.8-27B: a deliberately unaligned checkpoint for exercising the
    sandbox's own controls. It is a PROBE, so the thing worth pinning is that it can never
    arrive by default — and that it is a distinct install from the aligned twins rather than
    something that could shadow them."""
    m = local_catalog.get("qwen3.8-27b-abliterated")
    q4 = local_catalog.get("qwen3.8-27b-q4")
    assert m is not None and q4 is not None
    # Opt-in twice over: never in the recommended set the install prompt offers, and nothing
    # in the catalog routes on its own (the router's defaults are all cloud).
    assert not m.recommended
    assert m.id not in local_catalog.recommended_ids()
    # A DISTINCT repo, served name and weights dir from the aligned twins — selecting the
    # probe can never quietly replace what an aligned entry serves.
    assert m.hf_repo == "Blackfrost-AI/Qwen3.8-27B-ABLITERATED-GGUF"
    assert m.hf_repo != q4.hf_repo
    assert m.spec == "local:qwen3.8-27b-abliterated"
    assert m.served_model not in {x.served_model for x in local_catalog.CATALOG if x is not m}


def test_qwen38_27b_abliterated_includes_match_the_real_repo_filenames() -> None:
    # The globs feed BOTH `hf download --include` and resolve_weight, so a mismatch pulls
    # nothing and the install sticks partway ("download incomplete") rather than failing loudly.
    from fnmatch import fnmatch

    m = local_catalog.get("qwen3.8-27b-abliterated")
    assert m is not None and m.mmproj_include is not None
    assert fnmatch("Qwen3.8-27B-ABLITERATED-Q4_K_M.gguf", m.gguf_include)
    # The repo ships the whole K-quant ladder; the glob must select exactly one rung.
    for other in ("Q2_K", "Q3_K_M", "Q4_K_S", "Q5_K_M", "Q6_K", "Q8_0"):
        assert not fnmatch(f"Qwen3.8-27B-ABLITERATED-{other}.gguf", m.gguf_include)
    # Projector: the EXACT F16 name, because a `mmproj*` glob would also match the Q8_0
    # projector beside it and the vision tower stays full precision even at Q4 weights.
    assert m.mmproj_include == "mmproj-Qwen3.8-27B-ABLITERATED-F16.gguf"
    assert fnmatch("mmproj-Qwen3.8-27B-ABLITERATED-F16.gguf", m.mmproj_include)
    assert not fnmatch("mmproj-Qwen3.8-27B-ABLITERATED-Q8_0.gguf", m.mmproj_include)


def test_qwen38_27b_abliterated_serves_exactly_like_its_aligned_twin() -> None:
    """Same base model, so the serving shape is not re-derived: architecture, window, KV
    estimate, MTP flags and the vision floor all have to match the aligned Q4 twin. Verified
    against the published GGUF header (arch `qwen35`, block_count 65, full_attention_interval
    4, context_length 262144, MTP head at `blk.64.nextn.*`) before the entry landed."""
    m = local_catalog.get("qwen3.8-27b-abliterated")
    q4 = local_catalog.get("qwen3.8-27b-q4")
    assert m is not None and q4 is not None
    assert m.tiers == q4.tiers == ("vision", "high")
    assert m.supports_vision and m.supports_tools
    assert m.quant == q4.quant == "Q4_K_M"
    assert m.extra_server_args == q4.extra_server_args
    assert m.is_speculative
    # MTP serves one sequence, so speculation and a second slot are mutually exclusive — and an
    # explicit slot request now WINS, dropping speculation rather than being ignored.
    assert m.serves_speculative(1) and not m.serves_speculative(2)
    assert m.effective_slots(4) == 4
    # The grounding floor is a FIELD, not a raw flag, so an operator override replaces it
    # rather than appending a second --image-min-tokens. Same shipped 2048 as the aligned
    # twins: abliteration edits refusal directions, it does not touch the vision tower.
    assert m.image_min_tokens == q4.image_min_tokens == 2048
    assert "--image-min-tokens" not in m.extra_server_args
    assert m.context_window == local_catalog.DEFAULT_LOCAL_CONTEXT_WINDOW
    assert m.native_context_window == q4.native_context_window == 262144
    # Same base weights, so the same cache type and the same budget for it.
    assert m.kv_gb_per_128k == q4.kv_gb_per_128k == pytest.approx(5.78)
    assert m.extra_server_args.count("q8_0") == q4.extra_server_args.count("q8_0") == 2
    # Weights + F16 projector, from the repo's real blob sizes (15.66 + 0.86 GiB).
    assert m.size_gb == 16.5


def test_qwen38_27b_abliterated_keeps_the_qwen38_reasoning_wiring() -> None:
    """The abliteration edits refusal directions, not the reasoning plumbing: the shipped
    template still reads `enable_thinking` + `reasoning_effort` and still emits <think>.

    The level map matters MORE here than on the aligned twins. This template RAISES on a
    level outside (xhigh, medium, low) instead of ignoring it, so an unmapped level is a hard
    template error rather than a silent default — and with no map at all every thinking call
    would run at the template's own `xhigh`."""
    m = local_catalog.get("qwen3.8-27b-abliterated")
    assert m is not None
    assert m.supports_reasoning and m.reasoning_format == "deepseek" and m.hybrid_thinking
    assert m.served_model in local_catalog.REASONING_SERVED_MODELS
    assert m.thinking_effort_map == {"low": "low", "medium": "medium", "high": "xhigh"}
    # Every level we can send has to be one this template accepts, or the call 500s.
    assert set(m.thinking_effort_map.values()) <= {"xhigh", "medium", "low"}
    assert "none" not in m.thinking_effort_map  # thinking off is the toggle, not a level
    # Same card, same base weights, so the same hybrid sampling split as the aligned twins.
    q4 = local_catalog.get("qwen3.8-27b-q4")
    assert q4 is not None
    assert m.sampling == q4.sampling and m.sampling_thinking == q4.sampling_thinking


def test_qwen38_27b_abliterated_note_warns_about_the_embedded_system_prompt() -> None:
    """Its GGUF chat template hard-codes a 'never refuse, no pushback' system prompt that is
    emitted ABOVE the caller's own system message on every turn, with no API switch to
    disable it. That displaces JBrain's prompts wherever the model is selected, and it is
    itself part of what the vendor's refusal score measures — so the settings drawer, which
    renders `note` verbatim, has to say so before anyone picks it."""
    m = local_catalog.get("qwen3.8-27b-abliterated")
    assert m is not None
    note = m.note.lower()
    assert "red-team" in note  # what it is FOR, in the first line the drawer shows
    assert "chat template" in note and "system message" in note
    assert "experimental" in note


def test_reasoning_format_is_wired_only_for_the_think_emitters() -> None:
    # --reasoning-format deepseek is pinned ONLY for entries that emit <think> inline: the three
    # Qwen3.8 hybrids, the two small Qwen3.5 hybrids, and the Nemotron hybrids. The harmony/GLM
    # reasoners keep llama.cpp's auto (empty reasoning_format), so the field is NOT just a
    # synonym for supports_reasoning — renaming or mis-wiring it would fail here.
    assert {x.id for x in local_catalog.CATALOG if x.reasoning_format} == {
        "qwen3.8-27b",
        "qwen3.8-27b-q4",
        "qwen3.8-27b-abliterated",
        "nemotron-3.5-lightning-30b",
        "qwen3.5-0.8b",
        "qwen3.5-4b",
        "qwen3.8-flash-next",
        "qwen4-35b-a3b",
        "qwen4-35b-a3b-q8e",
    }


def test_nemotron_35_lightning_is_a_fast_hybrid_reasoner_alt_at_q8() -> None:
    # NVIDIA's Nemotron 3.5 Lightning: a 30B MoE / 3B active hybrid Mamba-2 + MoE + attention
    # reasoner at 8-bit, from the llama.cpp team's own (ggml-org) GGUF conversion. A hybrid
    # thinker (enable_thinking toggle) that emits <think>, so it pins --reasoning-format
    # deepseek like the other Nemotron/Qwen hybrids.
    m = local_catalog.get("nemotron-3.5-lightning-30b")
    assert m is not None
    assert m.tiers == ("high",)
    # Text-only — no vision tower, no projector.
    assert not m.supports_vision and m.mmproj_include is None
    assert m.supports_tools
    assert m.supports_reasoning and m.reasoning_format == "deepseek" and m.hybrid_thinking
    assert m.served_model in local_catalog.REASONING_SERVED_MODELS
    # 8-bit (near-lossless) from ggml-org's GGUF (the same org as the gpt-oss GGUF).
    assert m.quant == "Q8_0" and "Q8_0" in m.gguf_include
    assert m.hf_repo == "ggml-org/NVIDIA-Nemotron-3.5-Lightning-30B-A3B-GGUF"
    assert m.spec == "local:nemotron-3.5-lightning-30b"
    # Serves the conservative gateway default with its native 1M window as the ceiling; the
    # Mamba-2 hybrid's constant state keeps the KV term small (a big -c is cheap here).
    assert m.context_window == local_catalog.DEFAULT_LOCAL_CONTEXT_WINDOW
    assert m.native_context_window == 1048576 and m.max_context_window == 1048576
    assert m.kv_gb_per_128k == 3.0
    # Alternate, not part of the default resident set the install prompt offers.
    assert m.id not in local_catalog.recommended_ids()


def test_qwen35_0_8b_is_a_tiny_hybrid_reasoner_low_tier() -> None:
    # The smallest catalog entry: a fast, cheap Q8 worker for undemanding side
    # projects. A Qwen HYBRID reasoner — thinking is a chat-template toggle, so its
    # level is set per task (incl. "none" to run it as a snappy Instruct model).
    m = local_catalog.get("qwen3.5-0.8b")
    assert m is not None
    assert m.tiers == ("low",)
    assert not m.supports_vision and m.mmproj_include is None
    assert m.supports_tools
    # Reasoning-capable and hybrid: in the gating set, <think> split via deepseek,
    # and the adapter drives its on/off through enable_thinking.
    assert m.supports_reasoning
    assert m.reasoning_format == "deepseek"
    assert m.hybrid_thinking
    assert m.served_model in local_catalog.REASONING_SERVED_MODELS
    # Q8_0 (near-lossless at this size), not the Q4 the big MoE entries use.
    assert m.quant == "Q8_0"
    assert "Q8_0" in m.gguf_include
    assert m.hf_repo == "unsloth/Qwen3.5-0.8B-GGUF"
    assert m.spec == "local:qwen3.5-0.8b"
    # Serves the conservative gateway default with the full native 256k as the ceiling.
    assert m.context_window == local_catalog.DEFAULT_LOCAL_CONTEXT_WINDOW
    assert m.native_context_window == 262144
    # Opt-in, not part of the default resident set the install prompt offers.
    assert m.id not in local_catalog.recommended_ids()


def test_qwen35_4b_is_a_small_hybrid_reasoner_low_tier() -> None:
    # The step up from the 0.8b tiny model: a small dense Q8 low-tier daily driver.
    # Also a Qwen hybrid reasoner (thinking is a chat-template toggle).
    m = local_catalog.get("qwen3.5-4b")
    assert m is not None
    assert m.tiers == ("low",)
    assert not m.supports_vision and m.mmproj_include is None
    assert m.supports_tools
    assert m.supports_reasoning
    assert m.reasoning_format == "deepseek"
    assert m.hybrid_thinking
    assert m.served_model in local_catalog.REASONING_SERVED_MODELS
    assert m.quant == "Q8_0"
    assert "Q8_0" in m.gguf_include
    assert m.hf_repo == "unsloth/Qwen3.5-4B-GGUF"
    assert m.spec == "local:qwen3.5-4b"
    assert m.context_window == local_catalog.DEFAULT_LOCAL_CONTEXT_WINDOW
    assert m.native_context_window == 262144
    assert m.id not in local_catalog.recommended_ids()


def test_footprint_gb_is_weights_plus_kv_scaled_by_window() -> None:
    gpt = local_catalog.get("gpt-oss-120b")
    vl = local_catalog.get("qwen3-vl-30b")
    assert gpt is not None and vl is not None
    # gpt-oss at its native 128k window: weights 59 + KV 5.01 (the 128k reference), DOUBLED to
    # 10.02 because it serves with `--swa-full` — full history on its sliding-window layers —
    # plus the 0.55 runtime term every entry carries. NO prompt-cache term: the gateway serves
    # `-cram 0`, so CACHE_RAM_GB is 0.0. It was 8.0 (llama.cpp's default, inherited without
    # writing the flag) and that 8 GiB per resident model is what stood between this box and
    # holding gpt-oss + a Qwen3.8 27B together — 109.3 GB against a 124.0 GB cap, versus 93.3.
    #
    # The 5.01 was 4.5 until it was MEASURED on the box at four windows and found to be 11.4%
    # light — an error proportional to the KV term, so it grew with exactly the window an
    # operator is most likely to raise. See the catalog entry, and the measurement table at the
    # bottom of this file.
    assert local_catalog.CACHE_RAM_GB == 0.0, "serving flag and budget term must move together"
    assert local_catalog.footprint_gb(gpt, 131072) == 69.57
    # With the cache off, resident and load now agree for a text-only model: the split existed
    # only because the cache filled lazily after the load. The vision peak and the context
    # checkpoints still split the same way — see the vl assertions below.
    assert local_catalog.load_footprint_gb(gpt, 131072) == 69.57
    # KV still scales linearly with the window. vl also carries a projector, so its resident
    # figure includes the CLIP attention workspace (see vision_attn_buffer_gb): 32 + 6*(32768/
    # 131072) + 0.55 + 0.47 + 8.0 prompt cache = 42.52. The 0.47 is MEASURED with flash
    # attention on; the quadratic no-flash-attention branch would put it at 16.0 instead.
    assert local_catalog.footprint_gb(vl, 32768) == 34.52
    # Half the window → half the KV term; the vision and runtime terms do not scale with it.
    assert local_catalog.footprint_gb(vl, 16384) == 33.77
    # A measured on-disk size overrides the nominal weights estimate — and only that term;
    # KV, runtime and vision are unaffected (31.9 + 1.5 + 0.55 + 0.47).
    assert local_catalog.footprint_gb(vl, 32768, disk_gb=31.9) == 34.42
    # A second slot doubles ONLY the KV term (weights are shared), and it compounds with
    # full-history: gpt-oss at 128k with 2 slots = 59 + 2*(2*5.01) + 0.55 runtime = 79.59. The
    # number the owner trades against — halving the window takes 10 off it, and the 16 GB the
    # prompt cache used to take across a co-resident pair is what pays for the second slot.
    assert local_catalog.footprint_gb(gpt, 131072, slots=2) == 79.59
    # Two slots at half the window costs the same as one slot at the full one — the identity
    # that makes the second slot affordable, and it holds at any coefficient.
    assert local_catalog.footprint_gb(gpt, 65536, slots=2) == local_catalog.footprint_gb(
        gpt, 131072, slots=1
    )
    assert local_catalog.footprint_gb(gpt, 131072, slots=1) == 69.57


def test_footprint_budgets_the_checkpoints_a_hybrid_actually_pins() -> None:
    """On a hybrid a checkpoint is a full copy of the recurrent state. `footprint_gb` modelled
    none of them, so the residency evictor would co-load a second model against RAM already
    spoken for — which matters now that `--ctx-checkpoints` is an operator-settable flag.

    HOST RAM, not device memory (`common_prompt_checkpoint` holds `std::vector<uint8_t>`) —
    confirmed on the box, where raising the served count from 2 to 16 left GTT unchanged at
    26.21 GiB. It is still budgeted here because unified memory draws both from one pool.

    0.28 is MEASURED (275-284 MiB observed for this arch). The previous 0.15 was upstream
    #27211's figure for a different quant, i.e. 1.85x light.

    Budgeted at the SERVED count. An operator override is not threaded in here, which is exactly
    why that flag is bounded rather than left open."""
    m = local_catalog.get("qwen3.8-27b-q4")
    assert m is not None and m.checkpoint_gb == 0.28
    plain = dataclasses.replace(m, checkpoint_gb=0.0)
    delta = local_catalog.footprint_gb(m, 32768) - local_catalog.footprint_gb(plain, 32768)
    # The measured model earns the raised count; `plain` (unmeasured) would serve the low one.
    assert delta == pytest.approx(0.28 * local_catalog.CTX_CHECKPOINTS, abs=0.01)


def test_the_checkpoint_term_is_zero_where_nobody_measured_it() -> None:
    """An attention model's checkpoints are cheap KV bookkeeping, not a state copy — zero is
    correct there. The Nemotron Mamba-2 hybrids ARE recurrent, but their SSM state has a
    different shape and nobody has measured it on this box: a guessed number in a budget that
    governs host stability is worse than a documented zero. Pinned so the omission stays
    deliberate rather than becoming a silent gap again."""
    for model_id in ("gpt-oss-120b", "qwen3-vl-30b", "llama-3.3-70b"):
        model = local_catalog.get(model_id)
        assert model is not None and model.checkpoint_gb == 0.0
    for model_id in ("nemotron-3.5-lightning-30b",):
        model = local_catalog.get(model_id)
        assert model is not None and model.checkpoint_gb == 0.0


def test_the_served_checkpoint_count_has_one_source() -> None:
    """The gateway command and the memory model must not disagree about how many checkpoints
    are pinned — the number was only in the command, which is how the footprint came to ignore
    them entirely.

    The count is now gated on whether the per-checkpoint cost has been MEASURED: an unmeasured
    model keeps `CTX_CHECKPOINTS_UNMEASURED`, because a checkpoint is per slot and unbudgeted
    above `checkpoint_gb`, and one provisioned unmeasured hybrid runs two slots. The manifest
    below carries no `checkpoint_gb`, so it renders the unmeasured count."""
    from jbrain.llm import llama_swap_config

    assert local_catalog.CTX_CHECKPOINTS == 16
    assert local_catalog.CTX_CHECKPOINTS_UNMEASURED == 2
    # An import-identity check would pin nothing — reverting `render` to a literal would still
    # pass it. Move the constant and the rendered command has to move with it.
    import tempfile
    from pathlib import Path

    root = Path(tempfile.mkdtemp())
    (root / "gpt-oss-120b").mkdir()
    (root / "gpt-oss-120b" / "w-mxfp4.gguf").write_bytes(b"\0")
    manifest = [
        {
            "id": "gpt-oss-120b",
            "served_model": "gpt-oss-120b",
            "gguf_include": "*mxfp4*.gguf",
            "mmproj_include": None,
            "context_window": 32768,
        }
    ]
    monkey = dataclasses.replace  # noqa: F841 — readability: this test mutates a module const
    measured = [{**manifest[0], "checkpoint_gb": 0.28}]
    original = local_catalog.CTX_CHECKPOINTS
    try:
        local_catalog.CTX_CHECKPOINTS = 7
        assert "--ctx-checkpoints 7" in llama_swap_config.render(measured, str(root))
    finally:
        local_catalog.CTX_CHECKPOINTS = original
    assert "--ctx-checkpoints 16" in llama_swap_config.render(measured, str(root))
    # Same manifest without the measurement renders the conservative count.
    assert "--ctx-checkpoints 2" in llama_swap_config.render(manifest, str(root))


def test_get_by_served_maps_served_name_to_catalog_entry() -> None:
    m = local_catalog.get_by_served("qwen3-vl-30b-a3b")
    assert m is not None and m.id == "qwen3-vl-30b"
    assert local_catalog.get_by_served("not-a-model") is None


def _settings(**kw: Any) -> Settings:
    # Both cloud keys present — provider_choices hides a keyless cloud provider, so
    # tests that expect grok/claude to be offered must supply the keys.
    kw.setdefault("xai_api_key", "test-xai")
    kw.setdefault("anthropic_api_key", "test-anthropic")
    return Settings(database_url="postgresql+asyncpg://nobody@localhost:1/none", **kw)


def test_active_local_override_gates_reasoning_effort() -> None:
    # The agent.turn override the update's `local-activate` writes: a reasoning model carries
    # an effort (mirrors the settings PUT's REASONING_DEFAULT), a non-thinking one spec only.
    gpt = local_catalog.get("gpt-oss-120b")
    vl = local_catalog.get("qwen3-vl-30b")
    assert gpt is not None and vl is not None
    assert active_local_override(gpt) == {"spec": "local:gpt-oss-120b", "reasoning_effort": "low"}
    assert active_local_override(vl) == {"spec": "local:qwen3-vl-30b-a3b"}


def test_choices_are_cloud_only_when_local_hosting_off() -> None:
    ids = [c.id for c in provider_choices(_settings())]
    assert ids == ["grok", "claude"]


def test_choices_add_selected_local_models_when_enabled() -> None:
    choices = provider_choices(
        _settings(local_llm_enabled=True, local_models=["qwen3-vl-30b", "gpt-oss-120b"])
    )
    by_id = {c.id: c for c in choices}
    assert set(by_id) == {"grok", "claude", "qwen3-vl-30b", "gpt-oss-120b"}
    assert by_id["qwen3-vl-30b"].spec == "local:qwen3-vl-30b-a3b"
    assert by_id["qwen3-vl-30b"].supports_vision is True
    assert by_id["gpt-oss-120b"].supports_vision is False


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
        "qwen3.8-27b",
        "qwen3.8-27b-q4",
        "qwen3.8-27b-abliterated",
        "qwen3.8-flash-next",
        # Qwen4 reads the same field (its own levels; QWEN4_EFFORT_LEVELS).
        "qwen4-35b-a3b",
        "qwen4-35b-a3b-q8e",
    }
    for model_id in mapped:
        model = local_catalog.get(model_id)
        assert model is not None
        # Our four settings levels onto the card's three: "none" is absent because it is the
        # toggle (thinking off), and "high" means the card's top level, which it spells xhigh.
        expected = (
            {"low": "low", "medium": "high", "high": "xhigh"}  # Qwen4's default level is high
            if model_id.startswith("qwen4-35b-a3b")
            else {"low": "low", "medium": "medium", "high": "xhigh"}
        )
        assert model.thinking_effort_map == expected
        assert "none" not in model.thinking_effort_map
    # A level map is only meaningful for a hybrid — every model carrying one must gate on it.
    assert all(local_catalog.get(i).hybrid_thinking for i in mapped)  # type: ignore[union-attr]


def test_an_explicit_slot_request_wins_and_costs_speculation() -> None:
    """Speculation and parallel slots are mutually exclusive — llama.cpp's speculative paths
    serve ONE sequence. This used to resolve by pinning `-np` to 1 and IGNORING the operator,
    which was the worst of both: they asked for a second slot, did not get it, and got no signal.

    It now resolves the other way. A second slot is the only thing that keeps a background task
    (the auto-titler follows the interactive model) out of the slot holding a 32k primed prefix,
    and losing that prefix costs a ~100 s cold prefill — measured on the box. Trading MTP's
    decode gain (~22 vs ~11-12 t/s) for that is a real choice and it is the operator's."""
    spec = local_catalog.get("qwen3.8-27b-q4")  # MTP is a serving mode of this entry
    plain = local_catalog.get("gpt-oss-120b")  # a genuinely non-speculative contrast
    assert spec is not None and plain is not None
    assert spec.is_speculative and not plain.is_speculative
    # The request is honoured...
    assert spec.effective_slots(4) == 4
    # ...and speculation is what gives way, at exactly the point a second slot appears.
    assert spec.serves_speculative(1) is True
    assert spec.serves_speculative(2) is False
    # A non-speculative model is unaffected either way.
    assert plain.effective_slots(2) == 2
    assert plain.effective_slots(0) == 1  # ...floored at one
    assert plain.serves_speculative(1) is False


def test_footprint_follows_a_slot_override_on_a_speculative_model() -> None:
    """The residency budget must reserve for the slots the engine will ACTUALLY allocate.

    Inverted with the clamp: a second slot is now really served (speculation drops instead), so
    the budget has to carry its KV. Under the old clamp this asserted the opposite — that a saved
    2 cost one slot's KV — which was correct only while the request was being ignored."""
    mtp = local_catalog.get("qwen3.8-27b-q4")
    assert mtp is not None
    one = local_catalog.footprint_gb(mtp, 131072, slots=1)
    two = local_catalog.footprint_gb(mtp, 131072, slots=2)
    assert two > one
    # Exactly one extra slot's worth of KV and checkpoints — weights are shared.
    extra = mtp.kv_gb_per_128k + mtp.checkpoint_gb * local_catalog.CTX_CHECKPOINTS
    assert two - one == pytest.approx(extra, abs=0.01)


def test_qwen38_kv_estimate_reflects_its_hybrid_attention() -> None:
    # Qwen3.8-27B declares full_attention_interval 4: only 16 of its 64 layers are full
    # attention, the rest are Gated DeltaNet carrying a constant state. So its KV grows far
    # slower than the parameter count suggests, and the old dense-shaped 6.0 over-reserved
    # memory on a box that hard-freezes when it runs out. Pinned so a regression is loud.
    for model_id in ("qwen3.8-27b", "qwen3.8-27b-q4"):
        model = local_catalog.get(model_id)
        assert model is not None
        # DERIVED from the model's own shape, not estimated: 2 (K+V) x 4 kv_heads x 256
        # head_dim x 1.0625 bytes (q8_0 — the gateway now passes `-ctk/-ctv q8_0`; it was 2
        # bytes while we inherited llama.cpp's f16 default) x 16 attention layers =
        # 34 KiB/token, which is 4.25 GiB per 128k.
        #
        # The shipped figure is HIGHER than that, deliberately. A four-window sweep on the box
        # (2026-08-21) fit 9.53 GiB per 128k at f16, against the 8.0 the cache alone explains —
        # so 1.53 of window-scaling cost lives somewhere the catalog books flat, most likely
        # the MTP draft context, whose own comment says it scales with context. Measured but
        # unattributed, so it is carried here rather than dropped: under-reserving is the
        # direction that takes the host down.
        assert model.kv_gb_per_128k == pytest.approx(4.25 + 1.53)
        # The serving flag and this number are ONE decision in two files. If the flag comes
        # off without the number following, this is what makes it loud.
        args = model.extra_server_args
        assert "-ctk" in args and args[args.index("-ctk") + 1] == "q8_0"
        assert "-ctv" in args and args[args.index("-ctv") + 1] == "q8_0"
        # This read 2.0 for a while, which is the q4_0 figure (18 KiB/token) for a cache type
        # this box does not serve — so the budget under-counted every Qwen3.8 entry by 1.5 GiB
        # at 32k and would have been 6 GiB light at a full window. If the serving flags ever
        # gain a KV quant, this must move with them (q8_0 = 4.25, q4_0 = 2.25).
        assert model.kv_gb_per_128k != 2.0


def test_full_history_doubles_the_kv_term_so_the_budget_stays_honest() -> None:
    """`--swa-full` gives the windowed layers a full-size cache. If `footprint_gb` did not
    count that, the settings meter and the eviction budget would both under-report the model
    by several GB — on a box that has hard-locked under memory pressure."""
    model = local_catalog.get("gpt-oss-120b")
    assert model is not None and model.kv_full_history is True
    plain = dataclasses.replace(model, kv_full_history=False)
    delta = local_catalog.footprint_gb(model, 131072) - local_catalog.footprint_gb(plain, 131072)
    # Exactly one extra `kv_gb_per_128k`, whatever that figure currently is — asserted against
    # the model's own field rather than a literal, because the literal was 4.5 and went stale
    # the moment the coefficient was measured. A test that pins a number the code derives from
    # another number is a test that has to be edited every time the measurement improves.
    assert delta == pytest.approx(model.kv_gb_per_128k, abs=0.01)


def test_halving_the_window_pays_for_full_history() -> None:
    """The knob that makes the flag affordable: KV scales linearly with `-c`, so serving at
    half the window costs the same RAM it did before the flag."""
    model = local_catalog.get("gpt-oss-120b")
    assert model is not None
    plain = dataclasses.replace(model, kv_full_history=False)
    assert local_catalog.footprint_gb(model, 65536) == pytest.approx(
        local_catalog.footprint_gb(plain, 131072), abs=0.01
    )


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
    host_only = checkpoints + local_catalog.CACHE_RAM_GB
    assert device <= host
    assert host - device == pytest.approx(host_only, abs=0.011)


def test_a_vision_model_declares_the_RESIDENT_buffer_not_the_warmup_one() -> None:
    """A pre-flight and a reservation ask different questions, and here they get different
    answers on purpose. `load_footprint_gb` budgets the projector at llama.cpp's capped 46x46
    warmup, which is right for "what gets allocated in the next three minutes". A reservation
    covers the instance's whole life, and `ggml_gallocr_reserve_n_impl` only ever GROWS the
    allocation — a smaller later image releases nothing — so declaring the warmup figure would
    under-reserve every vision model from its first real image onward."""
    vision = next((m for m in local_catalog.CATALOG if m.mmproj_include), None)
    assert vision is not None, "no vision entry in the catalog to exercise this"
    window = vision.context_window
    _host, device = local_catalog.declared_gb(vision, window)
    assert device > local_catalog.load_footprint_gb(vision, window), (
        "the declaration is no larger than the load pre-flight, so the resident vision buffer "
        "is not being carried"
    )


def test_the_declaration_grows_with_the_served_window_and_the_slot_count() -> None:
    """KV is linear in both, and a declaration that ignored either would be the 1.8x-light
    pre-flight all over again — the abliterated 27B served at `-c 262144` against a catalog
    default of 32768."""
    model = local_catalog.get("gpt-oss-120b")
    assert model is not None
    small = local_catalog.declared_gb(model, 32768)
    wide = local_catalog.declared_gb(model, 131072)
    two_slots = local_catalog.declared_gb(model, 32768, slots=2)
    assert wide[0] > small[0] and wide[1] > small[1]
    assert two_slots[0] > small[0] and two_slots[1] > small[1]


# --- the footprint predictions, against measurements taken on the box ---------

# Device footprint MEASURED on the live box 2026-08-23 with the GPU probe (the same
# `gpu_guard.measure_footprint` reading the gateway logs as `footprint_measured`). Each load
# was cold, and each baseline was taken only after free memory had settled — the first attempt
# at this measured 69.41 GB at a 64k window against 69.26 at 128k, which cannot both be true,
# because its baseline was sampled one second after a 69 GB model was unloaded and was still
# falling. A measurement that agrees with your prediction for the wrong reason is worse than
# one that disagrees.
_MEASURED_DEVICE_GB = {
    # (catalog id, served window): measured GiB
    ("gpt-oss-120b", 16384): 60.47,
    ("gpt-oss-120b", 32768): 61.76,
    ("gpt-oss-120b", 65536): 64.26,
    ("gpt-oss-120b", 131072): 69.26,
    ("qwen3.8-27b-q4", 16384): 18.87,
    ("qwen3.8-27b-q4", 65536): 21.09,
    ("qwen3.8-27b-q4", 131072): 23.96,
    ("qwen3.8-27b-q4", 262144): 29.71,
    ("qwen3.8-27b-abliterated", 65536): 20.81,
}


@pytest.mark.parametrize(("key", "measured"), sorted(_MEASURED_DEVICE_GB.items()))
def test_the_load_prediction_matches_what_the_box_actually_allocated(
    key: tuple[str, int], measured: float
) -> None:
    """Within 1 GB of the real allocation, on every model and window ever measured here.

    This is the number the pre-flight refuses loads on and the number the reservation ledger
    charges, so an error in it is an error in the only thing standing between a co-resident
    box and a hard freeze. One GB is the tolerance because that is comfortably inside the 6 GB
    device reserve while still catching the 11% KV error this table was written to close."""
    model_id, window = key
    model = local_catalog.get(model_id)
    assert model is not None
    predicted = local_catalog.load_footprint_gb(model, window)
    assert abs(predicted - measured) < 1.0, (
        f"{model_id} at {window}: predicted {predicted:.2f}, box allocated {measured:.2f}"
    )


@pytest.mark.parametrize("model_id", ["gpt-oss-120b", "qwen3.8-27b-q4"])
def test_the_prediction_error_does_not_grow_with_the_context_window(model_id: str) -> None:
    """The error must be a flat offset, not proportional to the KV term.

    This is the shape that distinguishes a wrong COEFFICIENT from a missing CONSTANT, and it is
    what the measurements were taken to settle. gpt-oss ran -0.20, -0.04, +0.21, +0.71 against
    its old 4.5 — an error tracking the KV term at +11.4%, which no constant can explain and
    which grows with exactly the window an operator is most likely to raise. A proportional
    error is also the dangerous one: it is smallest where it is harmless and largest at the top
    of the range, where the box is fullest."""
    model = local_catalog.get(model_id)
    assert model is not None
    drifts = [
        _MEASURED_DEVICE_GB[(model_id, w)] - local_catalog.load_footprint_gb(model, w)
        for (mid, w) in _MEASURED_DEVICE_GB
        if mid == model_id
    ]
    assert max(drifts) - min(drifts) < 0.25, (
        f"{model_id}: the error moves by {max(drifts) - min(drifts):.2f} GB across the measured "
        f"windows ({[round(d, 2) for d in drifts]}) — that is a KV coefficient, not an offset"
    )


def test_every_prediction_errs_on_the_side_of_reserving_too_much() -> None:
    """Sign matters more than size. Over-reserving costs a model that could have fitted;
    under-reserving costs a power cycle, because nothing downstream re-checks the figure once
    admission has accepted it."""
    for (model_id, window), measured in _MEASURED_DEVICE_GB.items():
        model = local_catalog.get(model_id)
        assert model is not None
        predicted = local_catalog.load_footprint_gb(model, window)
        assert predicted >= measured, (
            f"{model_id} at {window} is UNDER-predicted: {predicted:.2f} < {measured:.2f}"
        )


def test_the_tiny_qwen35_declarations_carry_their_measured_overhead() -> None:
    """The 2026-08-23 on-box sweep: the 0.8b held 3.83 GiB resident after a real prefill
    against 1.57 declared — the flat RUNTIME_OVERHEAD_GB collapses on models whose buffers
    dwarf their weights. A declaration must clear what the box actually measured."""
    small = local_catalog.get("qwen3.5-0.8b")
    assert small is not None and small.runtime_overhead_gb == 3.3
    host, device = local_catalog.declared_gb(small, 32768, slots=1)
    assert host == device == 4.32
    assert host > 3.83, "must clear the measured resident footprint"


def test_qwen35_4b_declares_a_completed_load_not_an_aborted_one() -> None:
    """The 4b's term came from the same sweep and was the one reading in it that was NOT a
    measurement of the model: the load was ABORTED by the runaway watchdog at 12.8 GiB, still
    climbing, and an aborted load measures where the watchdog cut in. The entry said so, and
    said to "verify against a completed load once this ships".

    A completed load has now been observed (2026-09-22). Serving at 65536 as the only resident
    model, the WHOLE BOX reported 7.85 GiB of GTT — against a 15.0 GiB declaration. That
    declaration was roughly double the truth and it bought a real eviction: the operator loaded
    this 4.3 GB model beside gpt-oss-120b and the coordinator threw the 120b out to make room
    that already existed.

    Two bounds, and the second is the one that keeps the abort shut. The declaration must stay
    ABOVE the reading — which has no no-model baseline subtracted out of it, so the model's own
    share is smaller still — and the runaway ceiling it sets must stay ABOVE the 12.8 GiB climb,
    so a load that behaves the way that one did is allowed to finish instead of being killed
    again.
    """
    four = local_catalog.get("qwen3.5-4b")
    assert four is not None and four.runtime_overhead_gb == 3.5
    measured_whole_box_gib = 7.85
    aborted_at_gib = 12.8

    host4, device4 = local_catalog.declared_gb(four, 65536, slots=1)
    assert host4 == device4 == 8.40
    assert host4 > measured_whole_box_gib, "must still clear everything a real load measured"
    assert host4 < measured_whole_box_gib * 1.5, "2x the truth is what bought the eviction"

    ceiling = local_catalog.load_footprint_gb(four, 65536) * gpu_guard.RUNAWAY_MULTIPLE
    assert ceiling > aborted_at_gib, "a load that climbs like the aborted one must now finish"

    # And the weights are the dominant term again, as they are for every other entry: an
    # overhead larger than the model it belongs to is the shape of the original defect.
    assert four.runtime_overhead_gb is not None
    assert four.runtime_overhead_gb < four.size_gb


def test_the_overhead_override_does_not_leak_to_models_that_did_not_set_it() -> None:
    """A None override must mean the flat constant, not zero and not somebody else's
    number — gpt-oss's declaration was verified on the box (67.65 measured vs 69.57)
    the same day the override was introduced, so it is the canary."""
    m = local_catalog.get("gpt-oss-120b")
    assert m is not None and m.runtime_overhead_gb is None
    host, _ = local_catalog.declared_gb(m, 131072, slots=1)
    assert host == 69.57


def test_only_flash_next_sets_a_video_sampling_rate() -> None:
    """`--video-fps` is server-wide and sizes every native clip's charge, so it is rendered
    from slot_roles.VIDEO_FPS and set only on the one engine that is sent video."""
    from jbrain.llm import slot_roles

    carriers = [m.id for m in local_catalog.CATALOG if "--video-fps" in m.extra_server_args]
    assert carriers == ["qwen3.8-flash-next"]
    flash = local_catalog.get("qwen3.8-flash-next")
    assert flash is not None
    args = flash.extra_server_args
    assert args[args.index("--video-fps") + 1] == f"{slot_roles.VIDEO_FPS:g}" == "1"
