"""The image-model catalog and the provisioning manifest it feeds the sync script."""

import json
from importlib import resources
from pathlib import Path

import pytest

from jbrain.image_gen import catalog, weights

# The box's free memory above its floor with Qwen4 35B-A3B (Q8 engram) resident, measured
# 2026-12-13 (121.2 GB total, 87.0 used counting page cache, 6 GB floor). A catalog model must
# fit inside it, or it could only render by evicting the LLM — the thing the owner ruled out.
_ROOM_BESIDE_QWEN4_GB = 28.2


def test_catalog_entries_are_well_formed() -> None:
    ids = [m.id for m in catalog.CATALOG]
    assert len(ids) == len(set(ids)), "catalog ids must be unique"
    for m in catalog.CATALOG:
        assert m.kind in {"generate", "edit", "music", "speech"}
        assert m.files, "a model must download at least one file"
        # A speech engine is served outside the render core and has no schedule.
        assert m.steps > 0 or m.kind == "speech"
        assert m.backend in {"comfyui", "gufo", "gufo-tts"}
        assert (m.kind == "speech") == (m.backend == "gufo-tts")
        # Every file lands in a managed subdir: one ComfyUI reads, or a model folder inside the
        # nested one (Gufo's), which the sync walks recursively.
        for f in m.files:
            top = f.dest_subdir.split("/", 1)[0]
            assert top in catalog.MODEL_SUBDIRS
            assert f.dest_subdir == top or top == catalog.NESTED_SUBDIR
            assert f.repo_path and f.hf_repo


def test_every_model_fits_beside_the_resident_llm() -> None:
    """The co-load budget covers more than the weights (a page-cache copy mid-load, the
    activations, the decode), and still fits the room the box has with the LLM loaded."""
    for m in catalog.CATALOG:
        assert m.coload_gb > m.vram_gb, f"{m.id}: the budget must exceed the weights alone"
        assert m.coload_gb <= _ROOM_BESIDE_QWEN4_GB, f"{m.id} would not fit beside the LLM"


def test_every_model_references_a_real_workflow_template() -> None:
    # The driver loads workflow templates by name; a catalog typo would 404 at run.
    workflows = resources.files("jbrain.image_gen") / "workflows"
    for m in catalog.CATALOG:
        if m.backend != "comfyui":
            assert not m.workflow, f"{m.id}: only a ComfyUI model has a workflow template"
            continue
        assert (workflows / m.workflow).is_file(), f"{m.id} -> missing {m.workflow}"


def test_recommended_set_is_klein_and_the_music_model() -> None:
    # Recommended is what Ops → Update syncs, so music and HD install with no terminal step.
    assert catalog.recommended_ids() == (
        "flux2-klein-4b",
        "flux2-klein-4b-edit",
        "flux2-klein-9b",
        "flux2-klein-9b-edit",
        "ace-step-1.5-turbo",
        "ace-step-1.5-xl-turbo",
    )


@pytest.mark.parametrize("model_id", ["ace-step-1.5-turbo", "ace-step-1.5-xl-turbo"])
def test_each_music_model_is_ace_step_turbo_and_its_template_names_its_files(
    model_id: str,
) -> None:
    """The graph loads weights by file name, so the template and the catalog must agree."""
    model = catalog.get(model_id)
    assert model is not None and model.kind == "music" and model.steps == 8
    names = {Path(f.repo_path).name for f in model.files}
    raw = (resources.files("jbrain.image_gen") / "workflows" / model.workflow).read_text()
    graph = json.loads(raw)
    loaded = {
        v
        for node in graph.values()
        for k, v in node["inputs"].items()
        if k in {"unet_name", "clip_name1", "clip_name2", "vae_name"}
    }
    assert loaded == names


@pytest.mark.parametrize("size", ["4b", "9b"])
def test_generate_and_edit_are_the_same_weights(size: str) -> None:
    """Edit is a second graph over the same files, so it adds no download."""
    gen, edit = catalog.get(f"flux2-klein-{size}"), catalog.get(f"flux2-klein-{size}-edit")
    assert gen is not None and edit is not None
    assert gen.files == edit.files
    assert gen.kind == "generate" and edit.kind == "edit"


@pytest.mark.parametrize(
    "model_id",
    [
        "flux2-klein-4b",
        "flux2-klein-4b-edit",
        "flux2-klein-9b",
        "flux2-klein-9b-edit",
    ],
)
def test_each_klein_template_loads_exactly_its_catalog_files(model_id: str) -> None:
    """The graph loads weights by file name: a template naming a file the catalog doesn't
    download fails only on the box, after the owner pressed Generate."""
    model = catalog.get(model_id)
    assert model is not None
    raw = (resources.files("jbrain.image_gen") / "workflows" / model.workflow).read_text()
    loaded = {
        v
        for node in json.loads(raw).values()
        for k, v in node["inputs"].items()
        if k in {"unet_name", "clip_name", "vae_name", "lora_name"}
    }
    assert loaded == {Path(f.repo_path).name for f in model.files}


def test_the_hd_klein_is_gguf_through_the_gguf_loaders() -> None:
    """The 9B fits only quantized; ComfyUI's stock loaders can't read a .gguf, so the template
    must use ComfyUI-GGUF's (bundled in the box's ComfyUI image)."""
    model = catalog.get("flux2-klein-9b")
    assert model is not None
    raw = (resources.files("jbrain.image_gen") / "workflows" / model.workflow).read_text()
    types = {node["class_type"] for node in json.loads(raw).values()}
    assert {"UnetLoaderGGUF", "CLIPLoaderGGUF"} <= types
    assert not {"UNETLoader", "CLIPLoader"} & types
    assert model.size_gb < catalog.get("flux2-klein-4b").size_gb  # type: ignore[union-attr]


def test_the_retired_models_are_gone() -> None:
    for retired in ("qwen-image", "qwen-image-lightning", "qwen-image-edit", "dreamshaper"):
        assert catalog.get(retired) is None


def test_selected_keeps_catalog_order_and_drops_unknown() -> None:
    got = catalog.selected(["flux2-klein-4b-edit", "qwen-image", "flux2-klein-4b"])
    assert [m.id for m in got] == ["flux2-klein-4b", "flux2-klein-4b-edit"]


def test_get_returns_none_for_unknown() -> None:
    assert catalog.get("does-not-exist") is None


def test_manifest_is_json_with_files_and_subdirs() -> None:
    manifest = json.loads(catalog._manifest(["flux2-klein-4b"]))
    (entry,) = manifest
    assert entry["kind"] == "generate" and entry["workflow"] == "flux2_klein_4b.json"
    by_subdir = {f["dest_subdir"]: f["repo_path"] for f in entry["files"]}
    assert set(by_subdir) == {"diffusion_models", "text_encoders", "vae"}
    assert by_subdir["diffusion_models"].endswith("flux-2-klein-4b.safetensors")


def test_empty_ids_manifest_dumps_the_whole_catalog() -> None:
    manifest = json.loads(catalog._manifest([]))
    assert {e["id"] for e in manifest} == {m.id for m in catalog.CATALOG}


def test_a_model_is_provisioned_only_when_every_file_is_on_disk(tmp_path: Path) -> None:
    model = catalog.get("flux2-klein-4b")
    assert model is not None
    assert not weights.is_provisioned(str(tmp_path), model)
    assert not weights.is_provisioned("", model)
    *rest, last = model.files
    for f in rest:
        (tmp_path / f.dest_subdir).mkdir(exist_ok=True)
        (tmp_path / f.dest_subdir / Path(f.repo_path).name).write_bytes(b"w")
    assert not weights.is_provisioned(str(tmp_path), model), "a missing file is not installed"
    (tmp_path / last.dest_subdir).mkdir(exist_ok=True)
    (tmp_path / last.dest_subdir / Path(last.repo_path).name).write_bytes(b"w")
    assert weights.is_provisioned(str(tmp_path), model)


def test_the_retired_nsfw_lora_is_pruned_by_the_next_sync() -> None:
    """No model ships a LoRA now, but `loras` stays a walked subdir so the sync deletes the
    retired NSFW LoRA from every box that has it, while the 9B weights it rode stay for HD."""
    assert not any(f.dest_subdir == "loras" for m in catalog.CATALOG for f in m.files)
    assert "loras" in catalog.MODEL_SUBDIRS
    assert catalog.get("flux2-klein-9b") is not None


def test_yue2_is_an_opt_in_gufo_model_in_gufos_layout() -> None:
    """Opt-in (Update never fetches it unasked), offered since Y1 measured it on the box, and
    laid out as Gufo reads it: the model folder, its decoder in `vae/` inside it, every file
    pinned to the revision Gufo v0.43.0 locks."""
    model = catalog.get("yue2-3b")
    assert model is not None and model.kind == "music" and model.backend == "gufo"
    assert not model.recommended and not model.probe_only and not model.workflow
    assert catalog.probe_only_ids() == frozenset()
    folders = {f.dest_subdir for f in model.files}
    assert folders == {catalog.YUE2_DIR, f"{catalog.YUE2_DIR}/vae"}
    assert all(f.revision for f in model.files)
    names = {f.dest_subdir: set() for f in model.files}
    for f in model.files:
        names[f.dest_subdir].add(Path(f.repo_path).name)
    # Gufo takes a folder as a YuE2 model only with these (gufo:src/models/yue2/config.cpp).
    assert {"model.safetensors", "config.json", "yue2_generation_config.json"} <= names[
        catalog.YUE2_DIR
    ]
    assert names[f"{catalog.YUE2_DIR}/vae"] == {
        "model.safetensors",
        "config.json",
        "weights_manifest.json",
    }


@pytest.mark.parametrize(
    ("model_id", "folder", "revision"),
    [
        ("qwen3-tts-1.7b", catalog.QWEN3_TTS_DIR, "0c0e3051f131929182e2c023b9537f8b1c68adfe"),
        (
            "qwen3-tts-1.7b-base",
            catalog.QWEN3_TTS_BASE_DIR,
            "fd4b254389122332181a7c3db7f27e918eec64e3",
        ),
    ],
)
def test_qwen3_tts_is_an_opt_in_speech_model_in_gufos_layout(
    model_id: str, folder: str, revision: str
) -> None:
    """Opt-in, never offered to the render core, and laid out as `gufo serve tts` reads it: the
    model folder with its speech tokenizer in a folder of its own, pinned to one revision."""
    model = catalog.get(model_id)
    assert model is not None and model.kind == "speech" and model.backend == "gufo-tts"
    assert not model.recommended and not model.workflow
    folders = {f.dest_subdir for f in model.files}
    assert folders == {folder, f"{folder}/speech_tokenizer"}
    assert {f.revision for f in model.files} == {revision}
    names: dict[str, set[str]] = {f.dest_subdir: set() for f in model.files}
    for f in model.files:
        names[f.dest_subdir].add(Path(f.repo_path).name)
    assert names[f"{folder}/speech_tokenizer"] == {"config.json", "model.safetensors"}
    assert {"model.safetensors", "vocab.json", "tokenizer_config.json"} <= names[folder]
    # No decoder folder: the music service's `vae/.revision` check never mistakes it for YuE2.
    assert not any(d.endswith("/vae") for d in folders)


def test_manifest_carries_the_fields_the_sync_reads() -> None:
    entry = next(m for m in json.loads(catalog._manifest(["yue2-3b"])))
    assert entry["recommended"] is False
    assert {"hf_repo", "repo_path", "dest_subdir", "revision"} <= set(entry["files"][0])


def _place(root: Path, model: catalog.ImageModel) -> None:
    for f in model.files:
        folder = root / f.dest_subdir
        folder.mkdir(parents=True, exist_ok=True)
        (folder / Path(f.repo_path).name).write_bytes(b"w")


def test_a_pinned_model_counts_installed_only_under_its_current_revision(
    tmp_path: Path,
) -> None:
    """Every file present is not enough for a pinned model: each folder's marker must name the
    catalog's revision, so a folder mid-way through a revision change is not rendered from."""
    model = catalog.get("yue2-3b")
    assert model is not None
    _place(tmp_path, model)
    assert not weights.is_provisioned(str(tmp_path), model)

    pins = {f.dest_subdir: f"{f.hf_repo}@{f.revision}" for f in model.files}
    for folder, pin in pins.items():
        (tmp_path / folder / weights.REVISION_MARKER).write_text(pin + "\n")
    assert weights.is_provisioned(str(tmp_path), model)

    (tmp_path / catalog.YUE2_DIR / weights.REVISION_MARKER).write_text("m-a-p/YuE2-3B@old\n")
    assert not weights.is_provisioned(str(tmp_path), model)


def test_an_unpinned_model_needs_only_its_files(tmp_path: Path) -> None:
    model = catalog.get("ace-step-1.5-turbo")
    assert model is not None
    _place(tmp_path, model)
    assert weights.is_provisioned(str(tmp_path), model)


def test_file_siblings_pair_each_kleins_generate_and_edit() -> None:
    """One download used two ways: removing either alone would free nothing."""

    def ids(model_id: str) -> list[str]:
        model = catalog.get(model_id)
        assert model is not None
        return [m.id for m in catalog.file_siblings(model)]

    assert ids("flux2-klein-4b-edit") == ["flux2-klein-4b", "flux2-klein-4b-edit"]
    assert ids("flux2-klein-9b") == ["flux2-klein-9b", "flux2-klein-9b-edit"]
    assert ids("ace-step-1.5-turbo") == ["ace-step-1.5-turbo"]
    assert ids("yue2-3b") == ["yue2-3b"]
