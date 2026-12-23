"""jerv's `generation_models` tool: which models `generate_image` and `generate_music` really
run on this box, so research into how to prompt them targets those models.

Asked to research cinematic prompting, jerv searched generic "AI image prompt" advice
(owner, 2026-12-14): Stable Diffusion and Midjourney habits such as negative prompts and
quality-tag lists do nothing on a distilled FLUX.2 model. The answer is a tool, not more prose
in the generate tools' descriptions, because a tool's result sits at the end of the
conversation where it costs the prompt cache nothing, and installed state is live.

Names, steps and files come from the catalog, and the sampler settings from the workflow
templates the driver fills, so the report cannot drift from what actually renders. Only the
prompting notes are hand-kept here; a test pins one per catalog model.
"""

from __future__ import annotations

import json
from functools import cache
from importlib import resources
from typing import Any

from jbrain.agent.loop import ToolContext, ToolHandler, ToolOutput
from jbrain.image_gen import catalog
from jbrain.image_gen.catalog import ImageModel
from jbrain.image_gen.render import (
    EDIT_HD_MODEL,
    EDIT_MODEL,
    GEN_HD_MODEL,
    GEN_MODEL,
    MUSIC_MAX_S,
    MUSIC_MIN_S,
    MUSIC_MODEL,
    ImageRenderService,
)

# What each model is, in the words a search engine knows it by, and what that means for a
# prompt. Keyed by catalog id; the test fails when a catalog model has no entry.
NOTES: dict[str, str] = {
    GEN_MODEL: (
        "Black Forest Labs' FLUX.2 [klein] 4B, a step-distilled rectified-flow transformer. Its "
        "text encoder is Qwen3-4B, a language model, so it reads natural prose: describe the "
        "subject, setting, lighting, lens and framing, and style in full sentences or a dense "
        "comma-separated description. Native size is about 1 megapixel (the medium "
        "resolution). It draws text badly. Apache-2.0."
    ),
    EDIT_MODEL: (
        "The same FLUX.2 [klein] 4B weights through the reference-latent edit graph: the "
        'prompt names the change ("make it night, wet street reflections"), and up to two '
        "reference images can steer it."
    ),
    GEN_HD_MODEL: (
        "FLUX.2 [klein] 9B, the larger klein: a 9B transformer with a Qwen3-8B text encoder, "
        "the same prose prompting and 4 steps, finer detail, faces and prompt following than "
        "the 4B, run quantized (GGUF Q6_K). Slower and heavier: use it for a scene with four or "
        "more characters, a single close-up where a face must read well, a second try at a "
        "picture the 4B got wrong (and the rest of that set), or when the owner asks for "
        "high-def; not for avatars in batches. Non-commercial license."
    ),
    EDIT_HD_MODEL: "The FLUX.2 [klein] 9B weights through the same reference-latent edit graph.",
    MUSIC_MODEL: (
        "ACE-Step 1.5 turbo (ACE Studio and StepFun). A Qwen3-0.6B encoder reads the style "
        "caption, a Qwen3-1.7B planner writes the audio codes from caption, lyrics and the "
        "musical frame, and a distilled diffusion transformer renders them. The caption is "
        "comma-separated tags (genre, mood, instruments, timbre, production, voice); lyrics "
        "take section tags like [Verse] and [Chorus]. MIT."
    ),
    "ace-step-1.5-xl-turbo": (
        "ACE-Step 1.5 XL turbo: a 4B diffusion transformer and a Qwen3-4B planner, same caption "
        "encoder and inputs as the standard model, richer arrangements and vocals, about twice "
        "the memory."
    ),
    "yue2-3b": (
        "YuE2 3B (HKUST and M-A-P) on Gufo: a language model that plans the song as an ABC "
        "score, then writes its audio tokens and decodes them. Strong sung vocals in English "
        "and Chinese; it chooses its own length (up to 6 min), and tempo and key are hints in "
        "the prompt. Runs at about real time. Weights CC BY-NC 4.0."
    ),
}

# Which tool argument picks each model: imagemaketools._model and musicmaketools._MODELS
# inverted; a test pins them.
_IMAGE_ARG = {
    GEN_MODEL: "standard (the default)",
    EDIT_MODEL: "standard (the default)",
    GEN_HD_MODEL: "hd",
    EDIT_HD_MODEL: "hd",
}
_MUSIC_ARG = {
    MUSIC_MODEL: "standard (the default for instrumentals)",
    "ace-step-1.5-xl-turbo": "xl",
    "yue2-3b": "yue2 (the default for songs with lyrics)",
}


def _music_arg(model_id: str, off: frozenset[str]) -> str:
    """The argument, with which model a blank picks for an instrumental as the switches stand:
    XL takes over when standard is off."""
    xl = "ace-step-1.5-xl-turbo"
    if MUSIC_MODEL in off and xl not in off:
        if model_id == MUSIC_MODEL:
            return "standard"
        if model_id == xl:
            return "xl (the default for instrumentals while standard is off)"
    return _MUSIC_ARG.get(model_id, model_id)


_RESEARCH = (
    "When you research prompting, search for the model by its exact name (for example"
    ' "FLUX.2 klein prompt guide" or "ACE-Step 1.5 caption tags"), not generic "AI image'
    ' prompt" advice. Guides for Stable Diffusion or Midjourney do not transfer: there is no'
    " negative prompt at CFG 1, and weight syntax and quality-tag lists (masterpiece, 8k) only"
    " add noise."
)


@cache
def _sampler(workflow: str) -> dict[str, Any]:
    """The settings the driver renders with, read from its own template: CFG, sampler and
    scheduler from whichever nodes carry them, and the music planner's sampling. A model with no
    ComfyUI template (YuE2 on Gufo) has none to report beyond its steps."""
    if not workflow:
        return {}
    raw = (resources.files("jbrain.image_gen") / "workflows" / workflow).read_text("utf-8")
    found: dict[str, Any] = {}
    for node in json.loads(raw).values():
        inputs = node.get("inputs", {}) if isinstance(node, dict) else {}
        for key in ("cfg", "sampler_name", "scheduler", "cfg_scale", "temperature"):
            value = inputs.get(key)
            if key not in found and isinstance(value, str | int | float):
                found[key] = value
    return found


def _line(model: ImageModel, installed: bool, off: bool = False) -> str:
    s = _sampler(model.workflow)
    knobs = [f"{model.steps} steps"]
    if "cfg" in s:
        knobs.append(f"CFG {s['cfg']:g}")
    if "sampler_name" in s:
        knobs.append(f"{s['sampler_name']} sampler")
    if "scheduler" in s:
        knobs.append(f"{s['scheduler']} scheduler")
    if "cfg_scale" in s:
        knobs.append(f"planner CFG {s['cfg_scale']:g}, temperature {s.get('temperature', '?')}")
    state = "installed" if installed else "NOT installed on this box"
    if off:
        # The owner's switch wins over the weights: an off model is never rendered on, whatever
        # is on disk. A picture asked of an off klein runs on the other one of its kind.
        state += (
            "; SWITCHED OFF by the owner in Settings, so it is refused"
            if model.kind == "music"
            else "; SWITCHED OFF by the owner in Settings, so a render naming it runs on the"
            " other model of its kind"
        )
    return (
        f"- {model.label} (id {model.id}; {state}). {NOTES.get(model.id, '')} "
        f"Rendered at {', '.join(knobs)}."
    )


def report(render: ImageRenderService, off: frozenset[str] = frozenset()) -> str:
    """The model-facing report. Ordered by the catalog, which is stable, so two calls on the
    same box read the same. `off` is the owner's switched-off set, read per call so a switch
    in Settings shows on the very next call."""
    images = [m for m in catalog.CATALOG if m.kind in ("generate", "edit")]
    # A probe-only model is not offered to anyone until the box has measured it.
    music = [m for m in catalog.CATALOG if m.kind == "music" and not m.probe_only]
    parts = ["Image models (generate_image, edit_image; pick with the `model` argument):"]
    for m in images:
        parts.append(
            f"{_line(m, render.installed(m.id), m.id in off)} model={_IMAGE_ARG.get(m.id, m.id)}."
        )
    parts.append(
        "generate_image sizes: tiny 512, small 768, medium 1024, large 1280 px on the long "
        "edge; aspects square, portrait 3:4, landscape 4:3, tall 9:16, wide 16:9. edit_image "
        "keeps the source's aspect at the same pixel counts (0.26 to 1.6 megapixels)."
    )
    parts.append("")
    parts.append("Music models (generate_music, make_loop; pick with the `model` argument):")
    for m in music:
        parts.append(
            f"{_line(m, render.installed(m.id), m.id in off)} model={_music_arg(m.id, off)}."
        )
    parts.append(
        f"Length {MUSIC_MIN_S:g} to {MUSIC_MAX_S:g} s; BPM, key and metre are arguments. YuE2 is"
        " the exception: it chooses its own length up to 360 s, its score sets the metre, and"
        " make_loop doesn't take it. With no `model`, a song with lyrics goes to YuE2 and"
        " anything else to ACE-Step; an ACE-Step take the owner isn't happy with is worth"
        " trying again on YuE2."
    )
    parts.append("")
    parts.append(_RESEARCH)
    return "\n".join(parts)


def build_generation_model_handlers(render: ImageRenderService) -> dict[str, ToolHandler]:
    """Wired with generate_image on the ComfyUI gate (main.py), so a box without on-box
    generation has neither the tools nor a report about them."""

    async def generation_models_tool(arguments: dict, ctx: ToolContext) -> str:
        return ToolOutput(
            report(render, await render.models_off()),
            result_brief="FLUX.2 klein, ACE-Step 1.5, YuE2",
        )

    return {"generation_models": generation_models_tool}
