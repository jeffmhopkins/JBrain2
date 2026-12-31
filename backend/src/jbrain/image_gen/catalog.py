"""Curated catalog of self-hostable image-generation models.

Single source of truth for the OPT-IN ComfyUI image feature
(docs/archive/IMAGE_GEN_SERVICE_PLAN.md): it names the diffusion models JBrain can run
on-box through the `comfyui` compose profile (ROCm ComfyUI), records the weight
files scripts/comfyui-setup.sh must download and where ComfyUI expects each, and
maps each model to the workflow template the driver (jbrain.image_gen.comfyui)
fills.

One model family, chosen to fit BESIDE the resident LLM rather than evict it: FLUX.2
[klein] 4B (Black Forest Labs, Apache-2.0), step-distilled to 4 steps. The owner's rule
(2026-12-13) is that a render that has to unload the main model is useless to them, so the
whole catalog is sized to co-load: ~16 GB of bf16 weights (diffusion 7.75 + Qwen3-4B text
encoder 8.05 + VAE 0.34) against the ~28 GB the box has free above its floor with Qwen4
35B-A3B resident. The earlier Qwen-Image (~58 GB) and DreamShaper XL entries are gone; the
setup script's prune reclaims their weights on the next sync.

FLUX.2 [klein] 9B is the owner's switchable high-def step up (2026-12-15), the way ACE-Step XL
is for music. Its bf16 set is ~35 GB (an 18 GB diffusion model and a 16 GB Qwen3-8B encoder), which
cannot co-load, so it ships as GGUF Q6_K: ComfyUI-GGUF (bundled in the box's ComfyUI image)
keeps the quantized weights resident and dequantizes each layer as it runs, so the whole set is
~15 GB, smaller than the 4B's bf16 set. A render that still won't fit is offered the same
owner-approved language-model unload as a long track (`llm_lend`).

bf16, not fp8: gfx1151 has no fp8 compute and ComfyUI upcast the old fp8 Qwen build to bf16 at
load (same resident size as bf16, measured on-box), so an fp8 file only adds quantization loss.

Two consumers read this:
  - the app surfaces enabled models in settings;
  - scripts/comfyui-setup.sh reads `python -m jbrain.image_gen.catalog <ids>`
    for the JSON download manifest.
"""

import json
import sys
from collections.abc import Sequence
from dataclasses import asdict, dataclass

# ComfyUI models subdirs each weight file must land in (relative to the models
# mount). The setup script places files by these names; the catalog is validated
# against this set so a typo can't write to a directory ComfyUI never reads. The prune
# walks every subdir listed here, so a retired layout (e.g. the old SDXL `checkpoints`)
# stays listed until its files are gone from every box.
MODEL_SUBDIRS: frozenset[str] = frozenset(
    {"diffusion_models", "text_encoders", "vae", "loras", "checkpoints", "gufo"}
)
# The one managed subdir whose entries nest a folder per model (Gufo reads a model directory
# with its decoder in a `vae/` folder inside it), so the prune walks it recursively.
NESTED_SUBDIR = "gufo"


@dataclass(frozen=True)
class ImageFile:
    """One weight file and the ComfyUI models subdir it belongs in.

    `repo_path` is the file's path inside the HF repo; the setup script downloads
    it and places its basename under `dest_subdir`, which is one of `MODEL_SUBDIRS` or a folder
    inside `NESTED_SUBDIR`. `revision` pins the repo commit (none means its main branch, as every
    ComfyUI file has always been fetched); a pinned folder carries a marker so a new revision
    downloads again."""

    hf_repo: str
    repo_path: str
    dest_subdir: str
    revision: str | None = None


@dataclass(frozen=True)
class ImageModel:
    """One self-hostable image model and how to provision + drive it."""

    id: str  # stable settings-choice id
    label: str  # human label for the settings screen
    # "generate" (text->image), "edit" (image->image), "music" (text->audio) or "speech" (a
    # read-aloud voice engine, served outside the render core)
    kind: str
    workflow: str  # the workflows/ template filename the driver fills for it
    files: tuple[ImageFile, ...]  # everything ComfyUI needs to run it
    size_gb: float  # total on-disk download
    # Resident footprint ESTIMATE of the loaded weights, shown on the settings screen.
    vram_gb: float
    # What a render must find FREE above the host floor before it may start beside a resident
    # LLM: the weights, plus the transient page-cache copy ComfyUI's load leaves (counted as
    # used on this box, `host_metrics.read_memory_gb`), plus activations and the tiled VAE
    # decode. Deliberately larger than `vram_gb`; refine it from on-box measurement.
    coload_gb: float
    steps: int  # the distilled schedule's fixed step count
    # In the recommended set the setup script provisions by default.
    recommended: bool
    note: str = ""
    # A track's cost grows with its length (the latent, the planner's codes, the decode's
    # tiles), so a music render needs `coload_gb` plus this much per minute of audio. Zero
    # for images, whose size is capped by resolution instead.
    coload_gb_per_min: float = 0.0
    # What runs it: "comfyui" (a workflow template through the ComfyUI driver), "gufo" (Gufo's
    # audio-generation server behind its own llama-swap, docs/plans/YUE2_MUSIC_PLAN.md), which
    # has no workflow template, or "gufo-tts" (the read-aloud speech service, which tts-stt
    # calls and the render core never does).
    backend: str = "comfyui"
    # Rendered only through the debug probe until its on-box measurement (YUE2_MUSIC_PLAN Y1):
    # never offered on a screen, to jerv's tools or in `generation_models`.
    probe_only: bool = False

    def base_files(self) -> tuple[ImageFile, ...]:
        """The weights without any LoRA: two entries over the same base are the same warm model
        to ComfyUI, which patches a LoRA on at sampling and keeps the base loaded."""
        return tuple(f for f in self.files if f.dest_subdir != "loras")


# FLUX.2 [klein] 4B's ComfyUI split (Comfy-Org's repackaging of the BFL release): the
# distilled diffusion model, the Qwen3-4B text encoder and the FLUX.2 VAE. Generate and edit
# are the SAME weights driven through different graphs, so a box downloads them once.
_KLEIN_REPO = "Comfy-Org/Flux-2-Klein-4B"
_KLEIN_FILES = (
    ImageFile(
        hf_repo=_KLEIN_REPO,
        repo_path="split_files/diffusion_models/flux-2-klein-4b.safetensors",
        dest_subdir="diffusion_models",
    ),
    ImageFile(
        hf_repo=_KLEIN_REPO,
        repo_path="split_files/text_encoders/qwen_3_4b.safetensors",
        dest_subdir="text_encoders",
    ),
    ImageFile(
        hf_repo=_KLEIN_REPO,
        repo_path="split_files/vae/flux2-vae.safetensors",
        dest_subdir="vae",
    ),
)
_KLEIN_SIZE_GB = 16.2
_KLEIN_RESIDENT_GB = 16.5
# Measured on the box 2026-12-23 beside Gufo (debug image-probe, cold ComfyUI): one 1024 picture
# peaked at 15.1 GB, where loading through the mmap had cost 21.5-23 GB. Edits share the figure
# and none was measured cold, so it keeps about 7 GB for them, for reference pictures and for
# the larger sizes.
_KLEIN_COLOAD_GB = 22.0
# A new picture alone, from that same measurement (15.1 GB at 1024) with 2.4 GB over it: the 512
# to 1280 spread was 1.2 GB when it was measured beside Flash-Next. Edits keep the figure above.
# At 22 a picture never fit beside Gufo once the box had 18.3 GB above the floor, so every dream
# picture was refused (owner, 2026-12-24: "I didn't see anywhere where the visual dreams were
# actually shown"). The watchdog still stops a render at the floor.
_KLEIN_GEN_COLOAD_GB = 17.5
_KLEIN_STEPS = 4

# FLUX.2 [klein] 9B (Black Forest Labs, FLUX Non-Commercial License: fine for the owner's own
# box, never for a paid service). BFL's own repo is gated behind a click-through and Comfy-Org's
# carries no diffusion file, so the weights come from unsloth's ungated GGUF conversions, made
# with ComfyUI-GGUF's own tooling. Q6_K on both: near-lossless for a diffusion model, and the
# encoder runs once per render, so its quantization costs no speed. The VAE is the 4B's file.
_KLEIN_9B_FILES = (
    ImageFile(
        hf_repo="unsloth/FLUX.2-klein-9B-GGUF",
        repo_path="flux-2-klein-9b-Q6_K.gguf",
        dest_subdir="diffusion_models",
    ),
    ImageFile(
        hf_repo="unsloth/Qwen3-8B-GGUF",
        repo_path="Qwen3-8B-Q6_K.gguf",
        dest_subdir="text_encoders",
    ),
    _KLEIN_FILES[2],
)
_KLEIN_9B_SIZE_GB = 14.9
_KLEIN_9B_RESIDENT_GB = 15.5
# Cold 1024 pictures beside Gufo on 2026-12-23 peaked at 20.1-21.3 GB (debug image-probe), then at
# 17.2 and 13.5 GB once its weights loaded straight to the GPU. Edits and 1280 are not measured
# cold, so the first estimate stays.
_KLEIN_9B_COLOAD_GB = 26.0


# ACE-Step 1.5 turbo (ACE Studio + StepFun, MIT), Comfy-Org's split: the 8-step distilled DiT,
# the two Qwen3 text encoders (0.6B for the caption, 1.7B as the planner that writes the audio
# codes) and the music VAE. The standard model is ~9 GB of bf16 weights; XL below is the
# owner's switchable step up (docs/plans/MUSIC_GEN_PLAN.md).
# The graph saves through SaveAudioMP3, which ComfyUI now marks deprecated in favor of
# SaveAudioAdvanced; it still runs and reports under "audio". Moving needs the newer node's
# dynamic-combo inputs checked on the box's ComfyUI first.
_ACE_REPO = "Comfy-Org/ACE-Step-1.5"
_ACE_FILES = (
    ImageFile(
        hf_repo=_ACE_REPO,
        repo_path="split_files/diffusion_models/acestep_v1.5_turbo.safetensors",
        dest_subdir="diffusion_models",
    ),
    ImageFile(
        hf_repo=_ACE_REPO,
        repo_path="split_files/text_encoders/qwen_0.6b_ace15.safetensors",
        dest_subdir="text_encoders",
    ),
    ImageFile(
        hf_repo=_ACE_REPO,
        repo_path="split_files/text_encoders/qwen_1.7b_ace15.safetensors",
        dest_subdir="text_encoders",
    ),
    ImageFile(
        hf_repo=_ACE_REPO,
        repo_path="split_files/vae/ace_1.5_vae.safetensors",
        dest_subdir="vae",
    ),
)
_ACE_SIZE_GB = 9.3
_ACE_RESIDENT_GB = 9.5
# Measured on the box 2026-12-23 (debug music-probe beside Gufo, `--gpu-only`): one cold 30 s
# track peaked at 17.2 GB, about 5 GB of it ComfyUI's own RAM. Before `--gpu-only` the peak was
# 12.5 GB (2026-12-14). Cold peak plus ~1.5 GB headroom.
_ACE_COLOAD_GB = 18.5
# Length costs almost nothing, because the VAE decode runs in tiles: a cold 8 min track peaked
# at 17.7 GB beside Gufo (2026-12-28), half a GB over the cold 30 s one. The 1 GB a minute this
# replaced was never measured and refused an 8 min XL track with 29.9 GB above the floor. A
# 3 min track with lyrics took the box down (2026-12-14) only while admission ignored length;
# the render's floor watch backs what this leaves out.
_ACE_COLOAD_GB_PER_MIN = 0.1
_ACE_STEPS = 8

# ACE-Step 1.5 XL turbo: the 4B-parameter DiT and the 4B planner (Comfy-Org's own XL turbo
# template pairs them), the same caption encoder and VAE. ~18.5 GB, so it fits beside Qwen4 on
# its own but not beside a warm klein: the render core frees the other warm model first.
_ACE_XL_FILES = (
    ImageFile(
        hf_repo=_ACE_REPO,
        repo_path="split_files/diffusion_models/acestep_v1.5_xl_turbo_bf16.safetensors",
        dest_subdir="diffusion_models",
    ),
    _ACE_FILES[1],
    ImageFile(
        hf_repo=_ACE_REPO,
        repo_path="split_files/text_encoders/qwen_4b_ace15.safetensors",
        dest_subdir="text_encoders",
    ),
    _ACE_FILES[3],
)
_ACE_XL_SIZE_GB = 18.5
_ACE_XL_RESIDENT_GB = 19.0
# Measured on the box 2026-12-23: one cold 30 s track peaked at 26.9 GB, 18.5 GB of it weights.
# `--gpu-only` keeps the planner in memory while the track is made; before it, ComfyUI could shed
# it and the peak was 15.8 GB (2026-12-14). The box had about 43 GB above the floor beside Gufo
# that day (about 50 GB with nothing warm).
_ACE_XL_COLOAD_GB = 28.0
# As flat as the standard model's: a cold 90 s track peaked at 23.5 GB and an 8 min one at
# 21.2 GB (2026-12-28 probes beside Gufo), both under the 30 s peak above, so the 30 s headroom
# already covers length and 8 min asks 28.8 GB.
_ACE_XL_COLOAD_GB_PER_MIN = 0.1


# YuE2 3B (M-A-P with HKUST, CC BY-NC 4.0 weights, Apache-2.0 code), served by Gufo's
# experimental audio-generation server: it plans an ABC score, then renders 48 kHz stereo from
# it. The model folder and its `vae/` decoder folder are Gufo's own layout
# (gufo:src/models/yue2/config.cpp), pinned to the revisions Gufo v0.43.0 locks
# (gufo:src/models/yue2/models.lock.json); the repos' README, licenses, examples and Python
# modules are left out, since Gufo reads only these.
_YUE2_REPO = "m-a-p/YuE2-3B"
_YUE2_REVISION = "8f24312f187763b9854adeec87e437e2b03bbff1"
_YUE2_VAE_REPO = "m-a-p/YuE2-Vae"
_YUE2_VAE_REVISION = "152733a19ad43aa67e367f9b5503ef8075bb5126"
YUE2_DIR = "gufo/YuE2-3B"
_YUE2_FILES = (
    *(
        ImageFile(
            hf_repo=_YUE2_REPO,
            repo_path=name,
            dest_subdir=YUE2_DIR,
            revision=_YUE2_REVISION,
        )
        for name in (
            "model.safetensors",
            "config.json",
            "generation_config.json",
            "yue2_generation_config.json",
            "weights_manifest.json",
            "qwen.tiktoken",
        )
    ),
    *(
        ImageFile(
            hf_repo=_YUE2_VAE_REPO,
            repo_path=name,
            dest_subdir=f"{YUE2_DIR}/vae",
            revision=_YUE2_VAE_REVISION,
        )
        for name in ("model.safetensors", "config.json", "weights_manifest.json")
    ),
)
_YUE2_SIZE_GB = 7.3
# Measured on the box (YUE2_MUSIC_PLAN Y1, 2026-12-19): about 9.1 GB stays resident once
# loaded, but a cold load beside a resident klein peaked at 22.4 GB of free memory, so admission
# asks for that; the length adds little (a 2 min render peaked 0.7 GB above a 30 s one warm).
_YUE2_RESIDENT_GB = 10.0
_YUE2_COLOAD_GB = 23.0
_YUE2_COLOAD_GB_PER_MIN = 0.5
# The acoustic solver's steps, Gufo's default.
_YUE2_STEPS = 32


# Qwen3-TTS 12Hz 1.7B CustomVoice (Apache-2.0), read-aloud's opt-in voice engine beside Kokoro,
# served by Gufo's `serve tts` in the `gufo-tts` service (deploy/gufo-tts-service.sh). Only the
# files Gufo reads (its models.lock.json include list for the Base variant, which CustomVoice
# shares); the speech tokenizer is its own folder, as Gufo looks for it. CustomVoice, not Base:
# its nine fixed speakers need no reference recording, so there is something to try on day one.
QWEN3_TTS_DIR = "gufo/Qwen3-TTS-12Hz-1.7B-CustomVoice"
# The Base variant: the same files and size, but it speaks in a voice cloned from a recording
# (app.voice_clones) instead of one of the nine named speakers.
QWEN3_TTS_BASE_DIR = "gufo/Qwen3-TTS-12Hz-1.7B-Base"
# The VoiceDesign variant: the same files and size, and a voice made from a description. Each
# render invents the voice afresh, so it only makes the sample a cloned voice is saved from.
QWEN3_TTS_DESIGN_DIR = "gufo/Qwen3-TTS-12Hz-1.7B-VoiceDesign"


def _qwen3_tts_files(repo: str, revision: str, folder: str) -> tuple[ImageFile, ...]:
    return (
        *(
            ImageFile(hf_repo=repo, repo_path=name, dest_subdir=folder, revision=revision)
            for name in (
                "config.json",
                "model.safetensors",
                "vocab.json",
                "merges.txt",
                "tokenizer_config.json",
            )
        ),
        *(
            ImageFile(
                hf_repo=repo,
                repo_path=f"speech_tokenizer/{name}",
                dest_subdir=f"{folder}/speech_tokenizer",
                revision=revision,
            )
            for name in ("config.json", "model.safetensors")
        ),
    )


_QWEN3_TTS_FILES = _qwen3_tts_files(
    "Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice",
    "0c0e3051f131929182e2c023b9537f8b1c68adfe",
    QWEN3_TTS_DIR,
)
_QWEN3_TTS_BASE_FILES = _qwen3_tts_files(
    "Qwen/Qwen3-TTS-12Hz-1.7B-Base",
    "fd4b254389122332181a7c3db7f27e918eec64e3",
    QWEN3_TTS_BASE_DIR,
)
_QWEN3_TTS_DESIGN_FILES = _qwen3_tts_files(
    "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign",
    "5ecdb67327fd37bb2e042aab12ff7391903235d3",
    QWEN3_TTS_DESIGN_DIR,
)
_QWEN3_TTS_SIZE_GB = 4.5
# Gufo's published peak (7.9 GiB with a cloned voice, 7.1-7.7 with CustomVoice, gfx1151 on
# Windows); unmeasured on the box.
_QWEN3_TTS_RESIDENT_GB = 8.0
# Nothing admits it (tts-stt calls it directly), so this is only the Settings figure's margin.
_QWEN3_TTS_COLOAD_GB = 9.0


# Order is the order the settings screen and setup prompt present them.
CATALOG: tuple[ImageModel, ...] = (
    ImageModel(
        id="flux2-klein-4b",
        label="FLUX.2 klein 4B · generate",
        kind="generate",
        workflow="flux2_klein_4b.json",
        files=_KLEIN_FILES,
        size_gb=_KLEIN_SIZE_GB,
        vram_gb=_KLEIN_RESIDENT_GB,
        coload_gb=_KLEIN_GEN_COLOAD_GB,
        steps=_KLEIN_STEPS,
        recommended=True,
        note="Small and fast: ~16 GB of bf16 weights, 4 distilled steps, renders beside the "
        "loaded LLM instead of unloading it. Apache-2.0.",
    ),
    ImageModel(
        id="flux2-klein-4b-edit",
        label="FLUX.2 klein 4B · edit",
        kind="edit",
        workflow="flux2_klein_4b_edit.json",
        files=_KLEIN_FILES,
        size_gb=_KLEIN_SIZE_GB,
        vram_gb=_KLEIN_RESIDENT_GB,
        coload_gb=_KLEIN_COLOAD_GB,
        steps=_KLEIN_STEPS,
        recommended=True,
        note="The same klein weights driven through the reference-latent edit graph (up to two "
        "extra reference images), so edit adds no download.",
    ),
    # Recommended, like ACE-Step XL, so Ops → Update fetches it and the Image screen's HD
    # switch works with no terminal step (owner, 2026-12-15).
    ImageModel(
        id="flux2-klein-9b",
        label="FLUX.2 klein 9B · generate",
        kind="generate",
        workflow="flux2_klein_9b.json",
        files=_KLEIN_9B_FILES,
        size_gb=_KLEIN_9B_SIZE_GB,
        vram_gb=_KLEIN_9B_RESIDENT_GB,
        coload_gb=_KLEIN_9B_COLOAD_GB,
        steps=_KLEIN_STEPS,
        recommended=True,
        note="The high-def klein: a 9B transformer and a Qwen3-8B encoder for finer detail, "
        "faces and prompt following, the same 4 steps, ~15 GB as GGUF Q6_K. Non-commercial "
        "license.",
    ),
    ImageModel(
        id="flux2-klein-9b-edit",
        label="FLUX.2 klein 9B · edit",
        kind="edit",
        workflow="flux2_klein_9b_edit.json",
        files=_KLEIN_9B_FILES,
        size_gb=_KLEIN_9B_SIZE_GB,
        vram_gb=_KLEIN_9B_RESIDENT_GB,
        coload_gb=_KLEIN_9B_COLOAD_GB,
        steps=_KLEIN_STEPS,
        recommended=True,
        note="The 9B weights through the same reference-latent edit graph, so HD edit adds no "
        "download.",
    ),
    ImageModel(
        id="ace-step-1.5-turbo",
        label="ACE-Step 1.5 · music",
        kind="music",
        workflow="ace_step_1_5_turbo.json",
        files=_ACE_FILES,
        size_gb=_ACE_SIZE_GB,
        vram_gb=_ACE_RESIDENT_GB,
        coload_gb=_ACE_COLOAD_GB,
        coload_gb_per_min=_ACE_COLOAD_GB_PER_MIN,
        steps=_ACE_STEPS,
        recommended=True,
        note="Music from a style prompt, BPM, key and length (10 s to 8 min), instrumental or "
        "sung from lyrics, 8 distilled steps, beside the loaded LLM. MIT.",
    ),
    # Recommended too, so Ops → Update fetches it and the Music screen can switch to it with no
    # terminal step (owner, 2026-12-13: keep both, switch between them).
    ImageModel(
        id="ace-step-1.5-xl-turbo",
        label="ACE-Step 1.5 XL · music",
        kind="music",
        workflow="ace_step_1_5_xl_turbo.json",
        files=_ACE_XL_FILES,
        size_gb=_ACE_XL_SIZE_GB,
        vram_gb=_ACE_XL_RESIDENT_GB,
        coload_gb=_ACE_XL_COLOAD_GB,
        coload_gb_per_min=_ACE_XL_COLOAD_GB_PER_MIN,
        steps=_ACE_STEPS,
        recommended=True,
        note="The larger ACE-Step: a 4B DiT and 4B planner for richer arrangements and vocals, "
        "the same 8 steps, about twice the memory of the standard model. MIT.",
    ),
    # Opt-in: 7.3 GB of non-commercial weights, installed from Settings rather than by Ops →
    # Update's recommended set, and kept by Update once installed.
    ImageModel(
        id="yue2-3b",
        label="YuE2 3B · music",
        kind="music",
        workflow="",
        files=_YUE2_FILES,
        size_gb=_YUE2_SIZE_GB,
        vram_gb=_YUE2_RESIDENT_GB,
        coload_gb=_YUE2_COLOAD_GB,
        coload_gb_per_min=_YUE2_COLOAD_GB_PER_MIN,
        steps=_YUE2_STEPS,
        recommended=False,
        note="Songs from a style prompt and tagged lyrics in English or Chinese, with an "
        "editable ABC score; it chooses its own length, up to 6 min, at about real time. "
        "Weights CC BY-NC 4.0 (personal use).",
        backend="gufo",
    ),
    # Opt-in like YuE2: Settings' Download installs it and starts the speech service.
    ImageModel(
        id="qwen3-tts-1.7b",
        label="Qwen3-TTS 1.7B · voices",
        kind="speech",
        workflow="",
        files=_QWEN3_TTS_FILES,
        size_gb=_QWEN3_TTS_SIZE_GB,
        vram_gb=_QWEN3_TTS_RESIDENT_GB,
        coload_gb=_QWEN3_TTS_COLOAD_GB,
        steps=0,
        recommended=False,
        note="A read-aloud voice engine to try beside Kokoro: nine Qwen3 voices, on the GPU or "
        "the NPU, picked in Settings → Voice. A GPU voice holds about 8 GB beside the chat "
        "model until 10 idle minutes pass; an NPU voice leaves the GPU alone. Apache-2.0.",
        backend="gufo-tts",
    ),
    ImageModel(
        id="qwen3-tts-1.7b-base",
        label="Qwen3-TTS 1.7B · your voices",
        kind="speech",
        workflow="",
        files=_QWEN3_TTS_BASE_FILES,
        size_gb=_QWEN3_TTS_SIZE_GB,
        vram_gb=_QWEN3_TTS_RESIDENT_GB,
        coload_gb=_QWEN3_TTS_COLOAD_GB,
        steps=0,
        recommended=False,
        note="Read-aloud in a voice you clone from a 10 to 30 second recording, added in "
        "Settings → Voice. On the GPU or the NPU, holding memory like the nine-voice model. "
        "Apache-2.0.",
        backend="gufo-tts",
    ),
    ImageModel(
        id="qwen3-tts-1.7b-design",
        label="Qwen3-TTS 1.7B · voice designer",
        kind="speech",
        workflow="",
        files=_QWEN3_TTS_DESIGN_FILES,
        size_gb=_QWEN3_TTS_SIZE_GB,
        vram_gb=_QWEN3_TTS_RESIDENT_GB,
        coload_gb=_QWEN3_TTS_COLOAD_GB,
        steps=0,
        recommended=False,
        note='Make a voice from a description ("an old man with a deep, slow voice") in '
        "Settings → Voice → Add a voice → Describe, kept as one of your voices. Needs the "
        "your-voices model too, which speaks it. Apache-2.0.",
        backend="gufo-tts",
    ),
)

_BY_ID = {m.id: m for m in CATALOG}

# Retired models whose renders stay owner-only: the 9B's NSFW LoRA pair (retired by the owner,
# 2026-12-21). Their rows outlive the weights, so the agents' reader still hides them and no
# edit may take one as its source, which would carry the content to a row jerv can see. The
# next update's sync prunes the LoRA; the 9B weights it rode stay for HD.
RETIRED_HIDDEN_IDS: frozenset[str] = frozenset({"flux2-klein-9b-nsfw", "flux2-klein-9b-nsfw-edit"})


def get(model_id: str) -> ImageModel | None:
    return _BY_ID.get(model_id)


def file_siblings(model: ImageModel) -> tuple[ImageModel, ...]:
    """Every entry on exactly `model`'s files, itself included, in catalog order: klein's generate
    and edit are one download used two ways, so they are downloaded and removed together."""
    files = {(f.dest_subdir, f.repo_path) for f in model.files}
    return tuple(m for m in CATALOG if {(f.dest_subdir, f.repo_path) for f in m.files} == files)


def probe_only_ids() -> frozenset[str]:
    """The models only the debug probe may render until they are measured (`probe_only`)."""
    return frozenset(m.id for m in CATALOG if m.probe_only)


def recommended_ids() -> tuple[str, ...]:
    """The default-provisioned set the setup script offers when none are named."""
    return tuple(m.id for m in CATALOG if m.recommended)


def selected(ids: Sequence[str]) -> tuple[ImageModel, ...]:
    """Catalog entries for the given ids, in catalog order; unknown ids dropped."""
    wanted = set(ids)
    return tuple(m for m in CATALOG if m.id in wanted)


def _manifest(ids: Sequence[str]) -> str:
    """JSON download manifest for the setup script (one object per model)."""
    models = selected(ids) if ids else CATALOG
    return json.dumps([asdict(m) for m in models], indent=2)


if __name__ == "__main__":  # scripts/comfyui-setup.sh reads this
    print(_manifest(sys.argv[1:]))
