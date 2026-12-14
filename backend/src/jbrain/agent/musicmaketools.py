"""jerv's `generate_music` tool: ACE-Step 1.5 on the box, from chat (MUSIC_GEN_PLAN.md, M5).

It drives the ONE shared render core, `image_gen.render.ImageRenderService.music` — the same
co-load budget, floor watchdog, keep-warm timer and owner-only `generated_music` row the Music
launcher uses — so a track that will not fit beside the loaded language model comes back as a
refusal the model relays, never an eviction. Nothing here talks to ComfyUI or decides memory.

The result is the `generated_music` chat card. Its data slots are the row's musical frame, and
the card fetches the bytes from the owner-only audio route by `music_id` (never a URL from the
model). Every failure is a sentence for the model, not a stack trace.
"""

from __future__ import annotations

import re

import structlog

from jbrain.agent.contracts import ViewPayload
from jbrain.agent.loop import ToolContext, ToolHandler, ToolOutput
from jbrain.image_gen.comfyui import ImageGenError, ImageGenInterrupted, OnProgress
from jbrain.image_gen.render import (
    MUSIC_BPM_RANGE,
    MUSIC_MAX_S,
    MUSIC_MIN_S,
    ImageRenderService,
    ModelNotInstalledError,
    NoRoomError,
    RenderValidationError,
)
from jbrain.models.music import GeneratedMusic

log = structlog.get_logger()

# The launcher's own cap (api/music_render.PROMPT_MAX): tags and a sentence or two is what
# ACE-Step reads.
_PROMPT_MAX_CHARS = 2000
_DEFAULT_SECONDS = 60.0

# Every failure the render core is documented to raise; anything else is a bug and
# propagates to the loop's own handler rather than being dressed up as a sentence.
_RENDER_ERRORS = (NoRoomError, ModelNotInstalledError, RenderValidationError, ImageGenError)


def build_music_make_handlers(render: ImageRenderService) -> dict[str, ToolHandler]:
    """Wire the handler to the shared render core (main.py builds this only when the ComfyUI
    gate built `render`, so a box without on-box generation drops the tool)."""

    async def generate_music_tool(arguments: dict, ctx: ToolContext) -> str:
        try:
            prompt = _prompt(arguments)
            seconds = _seconds(arguments)
            bpm = _bpm(arguments)
            seed = _seed(arguments)
        except _Invalid as exc:
            return str(exc)
        keyscale = _key(arguments)
        metre = _metre(arguments)
        try:
            row = await render.music(
                ctx.session,
                prompt=prompt,
                duration_s=seconds,
                bpm=bpm,
                keyscale=keyscale,
                timesignature=metre,
                seed=seed,
                on_progress=_progress(ctx, seconds),
            )
        except _RENDER_ERRORS as exc:
            return _failure(exc)
        return _shown(row)

    return {"generate_music": generate_music_tool}


class _Invalid(ValueError):
    """A bad argument; its message is the sentence the model gets back."""


def _prompt(arguments: dict) -> str:
    prompt = str(arguments.get("prompt") or "").strip()
    if not prompt:
        raise _Invalid(
            "Give a `prompt`: comma-separated style tags (genre, mood, instruments, timbre,"
            ' production), like "ambient, sci-fi, warm analog pads, slow, spacious reverb".'
        )
    return prompt[:_PROMPT_MAX_CHARS]


def _number(arguments: dict, name: str) -> float | None:
    raw = arguments.get(name)
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool):
        raise _Invalid(f"`{name}` must be a number.")
    try:
        return float(raw)
    except (TypeError, ValueError):
        raise _Invalid(f"`{name}` must be a number.") from None


def _seconds(arguments: dict) -> float:
    seconds = _number(arguments, "seconds")
    if seconds is None:
        return _DEFAULT_SECONDS
    if not MUSIC_MIN_S <= seconds <= MUSIC_MAX_S:
        raise _Invalid(f"`seconds` must be between {MUSIC_MIN_S:g} and {MUSIC_MAX_S:g}.")
    return seconds


def _bpm(arguments: dict) -> int | None:
    bpm = _number(arguments, "bpm")
    if bpm is None:
        return None
    low, high = MUSIC_BPM_RANGE
    if not low <= bpm <= high:
        raise _Invalid(f"`bpm` must be between {low} and {high}.")
    return round(bpm)


def _seed(arguments: dict) -> int | None:
    """The seed, or None for a random one. The render core bounds it to its own range and
    refuses anything outside it with a sentence."""
    raw = arguments.get("seed")
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool) or not isinstance(raw, int | str):
        raise _Invalid("`seed` must be a whole number.")
    try:
        return int(raw)
    except ValueError:
        raise _Invalid("`seed` must be a whole number.") from None


def _text(arguments: dict, name: str) -> str | None:
    value = str(arguments.get(name) or "").strip()
    return value or None


# "D minor", "d min", "Dm", "F#", "Bb major": the shapes a model writes for a key.
_KEY_RE = re.compile(r"^([A-Ga-g])\s*([#b]?)\s*(major|minor|maj|min|m)?$", re.IGNORECASE)


def _key(arguments: dict) -> str | None:
    """The key in the render core's spelling ("D minor"). A shape this cannot read passes
    through unchanged, so the core's own refusal names the accepted form."""
    value = _text(arguments, "key")
    if value is None:
        return None
    match = _KEY_RE.match(value)
    if match is None:
        return value
    root, accidental, quality = match.groups()
    minor = quality is not None and quality.lower() in ("minor", "min", "m")
    return f"{root.upper()}{accidental} {'minor' if minor else 'major'}"


def _metre(arguments: dict) -> str | None:
    """The beats per bar the render core wants ("4"), from "4" or "4/4" (models write both)."""
    value = _text(arguments, "time_signature")
    return value.split("/", 1)[0].strip() if value else None


def _progress(ctx: ToolContext, seconds: float) -> OnProgress | None:
    """The sampler's step onto the chat's live status line, when streaming. A track has no
    preview frame, so the label carries the step instead."""
    emit = ctx.emit_progress
    if emit is None:
        return None

    def on_progress(step: int, total: int, _preview: bytes | None) -> None:
        emit(step, total, None, f"Composing {seconds:g} s of music, step {step} of {total}")

    return on_progress


def music_view(row: GeneratedMusic) -> ViewPayload:
    """The `generated_music` card: the row's musical frame only. No URL (invariant #9): the
    card builds the audio fetch from `music_id`."""
    return ViewPayload(
        view="generated_music",
        surface="inline",
        data={
            "music_id": str(row.id),
            "prompt": row.prompt,
            "duration_s": row.duration_s,
            "bpm": row.bpm,
            "keyscale": row.keyscale,
            "timesignature": row.timesignature,
            "seed": row.seed,
            "model": row.model,
            "render_seconds": row.render_seconds,
        },
    )


def _shown(row: GeneratedMusic) -> ToolOutput:
    summary = (
        f"Track made and shown (music_id {row.id}, {row.duration_s:g} s at {row.bpm} BPM,"
        f" {row.keyscale}, {row.timesignature}/4 time, seed {row.seed})."
        " The owner can play, loop and download it from the card, and it is in the Music"
        " screen's library. Describe it in a sentence from the prompt you gave; you cannot"
        " hear it. Do not paste a link. To vary it, call generate_music again with the same"
        " seed and a changed prompt, or a new seed for a different take."
    )
    return ToolOutput(
        summary,
        view=music_view(row),
        result_brief=f"{row.duration_s:g} s · {row.bpm} BPM",
    )


def _failure(exc: Exception) -> str:
    if isinstance(exc, NoRoomError):
        return (
            f"{exc} Tell the owner; nothing was unloaded. They can free memory, or ask again"
            " for a shorter track."
        )
    if isinstance(exc, ModelNotInstalledError | RenderValidationError):
        return str(exc)
    if isinstance(exc, ImageGenInterrupted):
        return "The owner stopped the render. Nothing was saved."
    # The raw error can carry ComfyUI's workflow-rejection body: logged, not handed over.
    log.warning("agent.music_make_failed", error=str(exc))
    return "The music model failed on that render. Tell the owner; trying again may work."
