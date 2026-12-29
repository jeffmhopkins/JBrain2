"""jerv's `generate_image` and `edit_image` tools: FLUX.2 [klein] 4B on the box, from chat.

Both drive the ONE shared render core, `image_gen.render.ImageRenderService` — the same
co-load budget, floor watchdog, keep-warm timer and owner-only row the Images launcher uses
(owner, 2026-12-13: "these tools … used from inside of jerv … an API type thing"). Nothing
here talks to ComfyUI or decides memory; a render that will not fit beside the loaded
language model comes back as a refusal the model relays, never an eviction.

The result is a first-class chat image (the `generated_image` card, live preview while it
samples) that `analyze_image`, `edit_image` and `canvas` resolve by id later in the
chat — a canvas page inlines one when its markup names it `jbrain-image:<image_id>`, which
is how jerv puts a picture under precise HTML text (klein cannot draw exact text or charts).

Sources resolve through `chat_images.resolve_source` (RLS-scoped: a generated image under
the owner's session, an attachment under the chat's attachment context), so a foreign or
guessed id is a clean miss. Every failure is a sentence for the model, not a stack trace.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
from typing import TYPE_CHECKING

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.agent.chat_images import (
    PICTURE_LIFETIME,
    chat_image_view,
    crew_reach,
    look_hint,
    model_view,
    resolve_source,
    sniff_image_media_type,
)
from jbrain.agent.loop import ToolContext, ToolHandler, ToolOutput
from jbrain.agent.renderqueue import admit_render, render_turn
from jbrain.image_gen import stage
from jbrain.image_gen.comfyui import (
    MAX_EDIT_IMAGES,
    ImageGenError,
    ImageGenInterrupted,
    OnProgress,
)
from jbrain.image_gen.render import (
    EDIT_HD_MODEL,
    GEN_HD_MODEL,
    ImageRenderService,
    ModelNotInstalledError,
    NoRoomError,
    RenderValidationError,
)
from jbrain.llm import LlmImage
from jbrain.models.images import GeneratedImage, GeneratedImageRepo
from jbrain.storage import BlobStore

if TYPE_CHECKING:
    from jbrain.agent.attachments import TurnAttachmentRepo

log = structlog.get_logger()

RESOLUTIONS = ("tiny", "small", "medium", "large")
ASPECTS = ("square", "portrait", "landscape", "tall", "wide")
# The edit graph takes the source plus up to two references (MAX_EDIT_IMAGES in total).
MAX_REFERENCES = MAX_EDIT_IMAGES - 1
_PROMPT_MAX_CHARS = 2000
# The launcher's upload cap (api/images.MAX_IMAGE_BYTES): an edit source past it is a phone
# panorama or a non-image attachment, refused before a cold model load is spent on it.
MAX_SOURCE_BYTES = 10 * 1024 * 1024

# What the model is told after a render, so the next step is the right one: the id is the
# handle for every later use, and the HTML form is spelled out because a model will
# otherwise try a URL the egress-free renderer cannot fetch.
_USE_IT = (
    " Do not paste a link. To use it later:"
    " edit_image with source_image_id={id}, {look}, or in"
    ' a canvas page as src="jbrain-image:{id}" on an <img>, or url(jbrain-image:{id}) in CSS'
    " (for a background with exact text laid over it in HTML). As a source_image_id its first"
    " 8 characters, {short}, work too; jbrain-image: needs the full id."
)

# What the model may say about the picture, placed straight after the result's head so it
# survives any clipping of the long tail. The image model often misses part of a prompt (the
# change lands on the wrong shelf, or a face it was told to keep shifts), and the tool review
# of 2026-12-07 caught the agent describing a result it had never looked at as if it matched
# the prompt. A model that sees has the picture attached and is told to check it; a blind one
# is told it has not seen it, rather than "describe it", which invited a guess.
_SEEN = (
    " The owner can see it. It is attached: look at it before you say anything about it, then"
    " tell the owner in a sentence what it actually shows. A render does not always follow its"
    " prompt; if the asked-for change is missing, landed in the wrong place, or something that"
    " should have stayed the same changed, say so (and offer another try) instead of describing"
    " the prompt."
)
_UNSEEN = (
    " The owner can see it; you have NOT seen it. Do not describe what it shows from the"
    " prompt: say what you asked for, or first look with {look}."
)


def build_image_make_handlers(
    render: ImageRenderService,
    blob_store: BlobStore,
    repo: GeneratedImageRepo,
    attachments: TurnAttachmentRepo,
    maker: async_sessionmaker[AsyncSession],
) -> dict[str, ToolHandler]:
    """Wire the two handlers to the shared render core (main.py builds this only when the
    ComfyUI gate built `render`, so a box without image hosting drops both tools)."""

    async def _source(
        image_id: str, attachment_id: str, ctx: ToolContext
    ) -> tuple[bytes, str] | str:
        return await resolve_source(
            image_id,
            attachment_id,
            session_ctx=ctx.session,
            agent_session_id=ctx.agent_session_id,
            blobs=blob_store,
            repo=repo,
            attachments=attachments,
            maker=maker,
            # A builder edits only what its crew made or jerv handed it (§4.3).
            reach=crew_reach(ctx),
        )

    async def generate_image_tool(arguments: dict, ctx: ToolContext) -> str:
        try:
            prompt = _prompt(arguments)
            resolution = _choice(arguments, "resolution", RESOLUTIONS)
            aspect = _choice(arguments, "aspect", ASPECTS, default="square")
            seed = _seed(arguments)
            model = _model(arguments, GEN_HD_MODEL)
        except _Invalid as exc:
            return str(exc)
        if refused := admit_render(ctx, "generate_image"):
            return refused
        try:
            line = _LiveLine(ctx)
            async with render_turn(ctx, "generate_image"):
                with line.reporting():
                    row = await render.generate(
                        ctx.session,
                        prompt=prompt,
                        aspect=aspect,
                        resolution=resolution,
                        seed=seed,
                        model=model,
                        on_progress=line.on_progress,
                        agent_session_id=ctx.agent_session_id,
                    )
        except _RENDER_ERRORS as exc:
            return _failure(exc, "generate_image")
        return await _shown(row, "generated", ctx, blob_store)

    async def edit_image_tool(arguments: dict, ctx: ToolContext) -> str:
        try:
            prompt = _prompt(arguments)
            resolution = _choice(arguments, "resolution", RESOLUTIONS)
            refs = _reference_ids(arguments.get("reference_image_ids"))
            seed = _seed(arguments)
            model = _model(arguments, EDIT_HD_MODEL)
        except _Invalid as exc:
            return str(exc)
        image_id = str(arguments.get("source_image_id") or "").strip()
        attachment_id = str(arguments.get("source_attachment_id") or "").strip()
        if bool(image_id) == bool(attachment_id):
            return (
                "edit_image needs exactly one source: source_image_id (an image from this chat)"
                " or source_attachment_id (an image the owner attached), not both or neither."
            )
        source = await _source(image_id, attachment_id, ctx)
        if isinstance(source, str):
            return source
        if refused := _not_editable(source[0]):
            return refused
        extra: list[bytes] = []
        for ref in refs:
            # A reference may be either kind of chat image; try ours, then an attachment.
            got = await _source(ref, "", ctx)
            if isinstance(got, str):
                got = await _source("", ref, ctx)
            if isinstance(got, str):
                return f"Reference image {ref}: {got}"
            if refused := _not_editable(got[0]):
                return f"Reference image {ref}: {refused}"
            extra.append(got[0])
        if refused := admit_render(ctx, "edit_image"):
            return refused
        try:
            line = _LiveLine(ctx)
            async with render_turn(ctx, "edit_image"):
                with line.reporting():
                    row = await render.edit(
                        ctx.session,
                        prompt=prompt,
                        source_bytes=source[0],
                        source_sha=source[1],
                        resolution=resolution,
                        extra_sources=extra,
                        seed=seed,
                        model=model,
                        on_progress=line.on_progress,
                        agent_session_id=ctx.agent_session_id,
                    )
        except _RENDER_ERRORS as exc:
            return _failure(exc, "edit_image")
        return await _shown(row, "edited", ctx, blob_store)

    return {"generate_image": generate_image_tool, "edit_image": edit_image_tool}


class _Invalid(ValueError):
    """A bad argument; its message is the sentence the model gets back."""


def _model(arguments: dict, hd: str) -> str | None:
    """`model`: standard (blank, the 4B) or hd (the 9B for this graph, `hd`)."""
    value = str(arguments.get("model") or "").strip().lower()
    if value in ("", "standard"):
        return None
    if value != "hd":
        raise _Invalid("`model` must be standard or hd.")
    return hd


# Every failure the render core is documented to raise; anything else is a bug and
# propagates to the loop's own handler rather than being dressed up as a sentence.
_RENDER_ERRORS = (NoRoomError, ModelNotInstalledError, RenderValidationError, ImageGenError)


def _not_editable(data: bytes) -> str:
    """Why these bytes cannot be an edit source, or "" (an attachment may be a PDF or a
    video; ComfyUI would only fail on it after the model load)."""
    if sniff_image_media_type(data) is None:
        return "That is not an image (PNG, JPEG, GIF or WebP)."
    if len(data) > MAX_SOURCE_BYTES:
        return f"That image is too large to edit ({MAX_SOURCE_BYTES // (1024 * 1024)} MB limit)."
    return ""


def _seed(arguments: dict) -> int | None:
    """The seed, or None for a random one. Bounded to the signed 63-bit range the row's
    BIGINT column holds, so a wild value is refused here, not after the render."""
    raw = arguments.get("seed")
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool) or not isinstance(raw, int | str):
        raise _Invalid("`seed` must be a whole number.")
    try:
        seed = int(raw)
    except ValueError:
        raise _Invalid("`seed` must be a whole number.") from None
    if not 0 <= seed < 2**63:
        raise _Invalid("`seed` must be between 0 and 9223372036854775807.")
    return seed


def _prompt(arguments: dict) -> str:
    prompt = str(arguments.get("prompt") or "").strip()
    if not prompt:
        raise _Invalid("Give a `prompt`: what the image should show (or, for an edit, the change).")
    return prompt[:_PROMPT_MAX_CHARS]


def _choice(arguments: dict, name: str, allowed: tuple[str, ...], *, default: str = "") -> str:
    """The validated value; with no default the argument is required (every call names its
    resolution, owner 2026-12-13, so a render's cost is always a deliberate choice)."""
    raw = str(arguments.get(name) or "").strip().lower()
    if not raw and default:
        return default
    if not raw:
        raise _Invalid(f"`{name}` is required: one of {', '.join(allowed)}.")
    if raw not in allowed:
        raise _Invalid(f"`{name}` must be one of: {', '.join(allowed)}.")
    return raw


def _reference_ids(raw: object) -> list[str]:
    if raw in (None, "", []):
        return []
    items = raw if isinstance(raw, list) else [raw]
    ids = [str(i).strip() for i in items if str(i).strip()]
    if len(ids) > MAX_REFERENCES:
        raise _Invalid(
            f"At most {MAX_REFERENCES} reference images (with the source that makes"
            f" {MAX_EDIT_IMAGES})."
        )
    return ids


class _LiveLine:
    """The chat's live render card: the sampler's step and preview, and before the first step
    what the render core is doing (queued behind a song, freeing it, loading the weights),
    which had shown as a blank wait (owner, 2026-12-22)."""

    def __init__(self, ctx: ToolContext) -> None:
        self._emit = ctx.emit_progress
        self.started = False

    def reporting(self) -> contextlib.AbstractContextManager[None]:
        if self._emit is None:
            return contextlib.nullcontext()
        return stage.reporting(self)

    @property
    def on_progress(self) -> OnProgress | None:
        return self._progress if self._emit is not None else None

    def _progress(self, step: int, total: int, preview: bytes | None) -> None:
        self.started = True
        uri = None
        if preview:
            # ComfyUI's previews are JPEG unless its preview format is set to PNG.
            mime = "image/png" if preview[:4] == b"\x89PNG" else "image/jpeg"
            uri = f"data:{mime};base64,{base64.b64encode(preview).decode('ascii')}"
        if self._emit is not None:
            self._emit(step, total, uri, None)

    def stage(self, label: str, done: int, total: int, *, before_start: bool) -> None:
        # After the first step the card runs on the sampler's count into its finish; a later
        # stage (the decode) carries none and would knock it back to the start.
        if self._emit is not None and not self.started:
            self._emit(done, total, None, label)

    def load(self, loaded_gb: float, of_gb: float) -> None:
        if self._emit is not None and not self.started:
            self._emit(0, 0, None, f"Loading the model: {loaded_gb:.1f} of {of_gb:.0f} GB")


async def _shown(row: GeneratedImage, verb: str, ctx: ToolContext, blobs: BlobStore) -> ToolOutput:
    look = look_hint(row.id, can_see=ctx.can_see_images)
    picture: LlmImage | None = None
    if ctx.can_see_images:
        # A model that can see checks what it made (and plans the HTML over it) by eye.
        with contextlib.suppress(FileNotFoundError):
            picture = await asyncio.to_thread(model_view, await blobs.get(row.blob_sha256))
    head = f"Image {verb} and shown (image_id {row.id}, {row.width}x{row.height}, seed {row.seed})."
    summary = (
        head
        + (_SEEN if picture is not None else _UNSEEN.format(look=look))
        + _USE_IT.format(id=row.id, short=str(row.id)[:8], look=look)
        + (PICTURE_LIFETIME if picture is not None else "")
    )
    return ToolOutput(
        summary,
        view=chat_image_view(row),
        result_brief=f"{row.width}×{row.height}",
        images=(picture,) if picture is not None else (),
    )


def _failure(exc: Exception, tool: str) -> str:
    if isinstance(exc, NoRoomError):
        base = f"{exc} Tell the owner; nothing was unloaded."
        # Only an admission refusal for room names its model; a pause, an unreadable reading
        # or a floor stop mid-render has no size or model that would fix it.
        if exc.model_id is None:
            return base
        if exc.model_id in (GEN_HD_MODEL, EDIT_HD_MODEL):
            return f"{base} The standard model needs less: redo it with model standard, and say so."
        # The weights are nearly all of the need (the 512-to-1280 spread was 1.2 GB), so a
        # smaller size asks for the same room. Advising one sent jerv round six identical
        # refusals at "small" on 2026-12-29 before it gave up.
        return (
            f"{base} A smaller resolution needs no less memory (the model's weights are what "
            "take the room), so don't retry at another size; only freed memory helps."
        )
    if isinstance(exc, ModelNotInstalledError | RenderValidationError):
        return str(exc)
    if isinstance(exc, ImageGenInterrupted):
        return "The owner stopped the render. Nothing was saved."
    # The raw error can carry ComfyUI's workflow-rejection body: logged, not handed over.
    log.warning("agent.image_make_failed", tool=tool, error=str(exc))
    return "The image model failed on that render. Tell the owner; trying again may work."
