"""Shared persistence + view for chat images that aren't generations — a still
grabbed from a video (`grab_frame`) or an image fetched from a URL (`fetch_image`),
per docs/plans/VIDEO_IMAGE_TOOLS_PLAN.md.

Both land in `app.generated_images` (owner-only, migration 0077) with a `provenance`
stamp (migration 0139) so `analyze_image`/`compare_images` resolve them by id, while
the gallery hides them (a fetched product photo is not a render the owner made). The
blob goes through `BlobStore` (rule 2); the row is written on the caller's RLS-scoped
session (rule 3). The view mirrors the `generated_image` component's data slots so a
grabbed/fetched still renders through the existing card (with its provenance so the
card labels the origin, not "seed 0 · web_fetch").
"""

from __future__ import annotations

import base64
import io
import re
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING

from PIL import Image, ImageOps
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.agent.chat_relays import lent_by
from jbrain.agent.contracts import ViewPayload
from jbrain.db.session import SessionContext, scoped_session
from jbrain.llm import LlmImage
from jbrain.models.images import GeneratedImage, GeneratedImageRepo
from jbrain.storage import BlobStore

if TYPE_CHECKING:
    from jbrain.agent.attachments import TurnAttachmentRepo
    from jbrain.agent.loop import ToolContext
    from jbrain.llm import LlmRouter


@dataclass(frozen=True)
class CrewReach:
    """What a child's by-id reads may resolve to (BUILDER_AGENTS_PLAN.md §4.3): pictures and
    tracks a child session of `chat` stored, and what jerv handed over. `chat` None reaches
    nothing."""

    chat: uuid.UUID | None
    images: frozenset[uuid.UUID] = frozenset()
    attachments: frozenset[uuid.UUID] = frozenset()
    music: frozenset[uuid.UUID] = frozenset()
    # Made videos and narration recordings jerv handed over (a builder's only).
    videos: frozenset[uuid.UUID] = frozenset()
    narration: frozenset[uuid.UUID] = frozenset()


# How jerv names what it hands a child (`handover` on a `spawn_subagent` task): the artifact
# keys the shelf and `find_artifacts` already show, with the full id.
_HANDOVER = re.compile(
    r"(img|att|music|genvideo|narr)"
    r":([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})"
)


def handover_key(value: object) -> str | None:
    """`value` as a grant key (`img:`, `att:`, `music:`, `genvideo:` or `narr:` and a full id),
    or None if it isn't one."""
    if not isinstance(value, str):
        return None
    cleaned = value.strip().lower()
    return cleaned if _HANDOVER.fullmatch(cleaned) else None


def crew_reach(ctx: ToolContext) -> CrewReach | None:
    """None for jerv's own turn (the owner's whole library, as ever); for a child, its crew's
    reach. A child with no crew link (a blocking fan's) reaches nothing by id."""
    if ctx.depth == 0:
        return None
    link = ctx.helper
    chat = _uuid(link.chat) if link is not None and link.chat else None
    if chat is None:
        return CrewReach(chat=None)
    granted = ctx.tree.handover if ctx.tree is not None else set()
    kinds = ("img", "att", "music", "genvideo", "narr")
    sets: dict[str, set[uuid.UUID]] = {k: set() for k in kinds}
    for key in granted:
        kind, _, raw = key.partition(":")
        sets[kind].add(uuid.UUID(raw))
    return CrewReach(
        chat=chat,
        images=frozenset(sets["img"]),
        attachments=frozenset(sets["att"]),
        music=frozenset(sets["music"]),
        videos=frozenset(sets["genvideo"]),
        narration=frozenset(sets["narr"]),
    )


def _uuid(value: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(value)
    except ValueError:
        return None


# The provenance stamps (migration 0139): a frame grabbed from a video, an image
# fetched from a URL, a side-by-side built for a compare. NULL provenance stays a real
# generation/edit.
PROVENANCE_FRAME = "ffmpeg"
PROVENANCE_FETCHED = "web_fetch"
PROVENANCE_COMPARE = "compare"
# A picture the owner's JStream studio returned (a program snapshot, a frame sheet).
PROVENANCE_JSTREAM = "jstream"
# A screenshot of one of the owner's PCs, taken through JControl (docs/runbooks/JCONTROL.md).
PROVENANCE_JCONTROL = "jcontrol"
# A screenshot of Jerv's own desktop browser (agent/desktoptools.py).
PROVENANCE_DESKTOP = "desktop"
# A still from one of the owner's LAN cameras (agent/cameratools.py).
PROVENANCE_CAMERA = "camera"

# Room for a thinking vision model's locate pass. At the adapter default (4096) Qwen4 asked
# for boxes around ~20 ornaments on a tree spent the whole budget thinking (11k chars of
# reasoning, 4096 tokens out) and answered nothing, so the canvas look came back empty.
# Tripled, not more: the caller waits for the whole answer, and no watch reads it for a
# runaway on the way.
VISION_READ_MAX_TOKENS = 12_288

# Bound the DECODED image so a decompression bomb can't OOM the worker — the encoded
# byte cap (e.g. fetch_image's 2 MB) does not bound this: a flat ~2 MB PNG decodes to
# gigapixels. Checked from the header dimensions, before any full pixel decode.
MAX_IMAGE_PIXELS = 40_000_000  # ~40 MP — far above any real frame/photo, well under OOM


class UndecodableImage(ValueError):
    """The bytes are not a decodable image (a fetched HTML error page, a truncated
    grab). Surfaced to the model as a clean tool error, never a stored non-image."""


class ImageTooLarge(ValueError):
    """The image's pixel count exceeds MAX_IMAGE_PIXELS — refused before decode so a
    decompression bomb can't exhaust memory."""


async def vision_read_spec(router: LlmRouter, model_override: str | None) -> str | None:
    """The model a vision read (`analyze_image`/`compare_images`, the `agent.vision` task) should
    run on. When the owner steered this turn onto a vision-capable model (the omnibox pick,
    `model_override`), reuse THAT model: routing `agent.vision` to a different served model would
    force a residency swap on the memory-bound box (the cold-load the owner saw as a slow
    analyze_image), and the picked model can already see. Returns None — so the `agent.vision`
    route's own default applies (its configured local VL model, else the model agent.turn runs on) —
    when no model was pinned, or the pinned one is text-only (it genuinely can't see, so the
    separate vision route is the point)."""
    if model_override is None:
        return None
    if await router.supports_vision("agent.vision", spec_override=model_override):
        return model_override
    return None


def sniff_image_media_type(data: bytes) -> str | None:
    """The image media type implied by the leading magic bytes, or None when the bytes
    are not one of the web image formats. A STRICT allowlist (reject-on-None) — unlike a
    lenient sniff that defaults to png, this refuses an HTML error page or a hostile
    payload before it is stored or handed to the vision model as "an image"."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


# EXIF orientation values that transpose the axes (a 90°/270° rotation, with or
# without a mirror). 1-4 are identity/flips, which leave width and height alone.
_EXIF_ORIENTATION = 0x0112
_TRANSPOSING_ORIENTATIONS = frozenset({5, 6, 7, 8})


def image_dimensions(data: bytes) -> tuple[int, int]:
    """(width, height) AS DISPLAYED, read from the image HEADER — no full decode, so a
    decompression bomb is rejected on its declared size, not by allocating it. Raises
    UndecodableImage for non-image bytes and ImageTooLarge past the pixel cap.

    EXIF orientation is honored, which matters beyond tidiness: `downscale_for_vision`
    calls `exif_transpose` before handing an image to a vision model, so a portrait
    phone photo reaches the model rotated. Reporting the raw header dimensions here
    would mean grounding coordinates get mapped against axes the model never saw, and
    every box lands transposed 90° (AGENT_CANVAS_PLAN §5.2). Browsers honor EXIF too,
    so the swapped dimensions are also what the chat card actually renders.

    The tag is read from the header rather than by calling `exif_transpose`, which
    would full-decode and defeat the bomb guard above. Swapping axes cannot change the
    pixel area, so the cap check is unaffected by the order."""
    try:
        with Image.open(io.BytesIO(data)) as img:
            width, height = int(img.width), int(img.height)
            try:
                orientation = img.getexif().get(_EXIF_ORIENTATION)
            except Exception:  # noqa: BLE001 - malformed EXIF is not a broken image
                orientation = None
        if orientation in _TRANSPOSING_ORIENTATIONS:
            width, height = height, width
    except UndecodableImage:
        raise
    except Exception as exc:  # noqa: BLE001 - any PIL failure means "not a usable image"
        raise UndecodableImage("that wasn't a readable image") from exc
    if width <= 0 or height <= 0:
        raise UndecodableImage("that image had no dimensions")
    if width * height > MAX_IMAGE_PIXELS:
        raise ImageTooLarge("that image is too large to handle")
    return width, height


async def persist_chat_image(
    maker: async_sessionmaker[AsyncSession],
    session_ctx: SessionContext,
    blobs: BlobStore,
    repo: GeneratedImageRepo,
    *,
    data: bytes,
    provenance: str,
    model: str,
    prompt: str,
    agent_session_id: str | None = None,
    camera_id: str | None = None,
) -> GeneratedImage:
    """Store `data` as a first-class chat image: validate + size it (raising on a
    non-image / oversized input), put the blob (rule 2), and insert one owner-only
    `generated_images` row stamped with `provenance` on the caller's RLS-scoped
    session (rule 3). `steps`/`seed` are 0 (not meaningful for a non-generation);
    `kind` stays 'generate' (the behavior column) — `provenance` carries the origin."""
    width, height = image_dimensions(data)  # raises UndecodableImage / ImageTooLarge
    sha = await blobs.put(data)
    async with scoped_session(maker, session_ctx) as session:
        return await repo.insert(
            session,
            blob_sha256=sha,
            kind="generate",
            model=model,
            prompt=prompt,
            source_sha256=None,
            width=width,
            height=height,
            steps=0,
            seed=0,
            provenance=provenance,
            agent_session_id=agent_session_id,
            camera_id=camera_id,
        )


def chat_image_view(row: GeneratedImage) -> ViewPayload:
    """The `generated_image` card for a grabbed/fetched still — the same data slots the
    launcher's generated-image rows carry, so the still renders through the existing
    component. Carries `provenance` so the card labels the origin ("grabbed from
    video"/"fetched from web") and drops the seed/model line. No URL (invariant #9): the
    component builds the `<img>` src from `image_id`."""
    return ViewPayload(
        view="generated_image",
        surface="inline",
        data={
            "image_id": str(row.id),
            "kind": row.kind,
            "prompt": row.prompt,
            "width": row.width,
            "height": row.height,
            "model": row.model,
            "seed": row.seed,
            "provenance": row.provenance,
            # A camera still names its camera by id, so a card can open that camera.
            **({"camera_id": row.camera_id} if getattr(row, "camera_id", None) else {}),
        },
    )


# An id or its leading part: at least the first group (8 hex digits), as a model writes it
# when it can't copy all 36 characters, sometimes trailed by an ellipsis.
_ID_PREFIX = re.compile(r"[0-9a-f]{8}[0-9a-f-]{0,28}")


# The kind tags the chat writes before an id (`find_artifacts`, the attachment shelf, a crew
# handover): `att:<id>`. A tool that takes the bare id must take it as written there too.
_KIND_TAG = re.compile(r"^\s*(?:att|img|music|upload|attachment):\s*", re.IGNORECASE)


def bare_id(value: str) -> str:
    """`value` without the kind tag the chat names it with, and trimmed."""
    return _KIND_TAG.sub("", value).strip()


def id_prefix(value: str) -> str | None:
    """`value` as a lowercase id prefix the image tools can look up, or None if it isn't one."""
    cleaned = value.strip().lower().rstrip(".…")
    return cleaned if _ID_PREFIX.fullmatch(cleaned) else None


def _is_uuid(value: str) -> bool:
    try:
        uuid.UUID(value)
    except ValueError:
        return False
    return True


CREW_MISS = (
    "No picture with that id is yours to use: a crew member reads only what the crew made or"
    " jerv handed over (`img:<id>` or `att:<id>` in your task's handover; an upload by its"
    " full id)."
)
CREW_TRACK_MISS = (
    "No track with that id is yours to use: a crew member remixes or loops only a track the"
    " crew made or jerv handed over (`music:<id>` in your task's handover), named by its"
    " music_id, never by its name."
)


async def resolve_source(
    image_id: str,
    attachment_id: str,
    *,
    session_ctx: SessionContext,
    agent_session_id: str | None,
    blobs: BlobStore,
    repo: GeneratedImageRepo,
    attachments: TurnAttachmentRepo,
    maker: async_sessionmaker[AsyncSession],
    reach: CrewReach | None = None,
) -> tuple[bytes, str] | str:
    """Resolve a single chat-image source — exactly one of the two ids non-empty — to
    (bytes, sha) or a clean error string. A generated/grabbed/fetched image id is read
    from the owner-only `generated_images` under an owner-scoped session; a chat
    attachment id is read under the session's attachment context (RLS hides a foreign id
    as a clean miss). An id may be shortened to its first 8+ characters (a model copies
    a full uuid unreliably); a prefix that is not unique, or anything that is not an id (a
    model guessing "latest"), is a clean miss, never a raw DB error.
    Hoisted here so analyze_image and the vision-compare tool share one resolution path
    (invariant #3)."""
    if image_id:
        prefix = id_prefix(image_id)
        if prefix is None:
            return "No generated image with that id is in this chat."
        async with scoped_session(maker, session_ctx) as session:
            if reach is not None:
                row = (
                    await repo.get_in_crew(
                        session,
                        image_id if _is_uuid(image_id) else prefix,
                        chat=reach.chat,
                        granted=reach.images,
                    )
                    if reach.chat is not None
                    else None
                )
            elif _is_uuid(image_id):
                row = await repo.get(session, image_id)
            else:
                row = await repo.get_by_prefix(session, prefix)
        if row is None:
            if reach is not None:
                return CREW_MISS
            return "No generated image with that id is in this chat."
        try:
            return await blobs.get(row.blob_sha256), row.blob_sha256
        except FileNotFoundError:
            return "That source image is no longer available."
    prefix = id_prefix(attachment_id)
    if reach is not None:
        # A child sees an owner's upload only once jerv hands it over, read in jerv's chat
        # where it was attached; the child's own session holds none.
        if reach.chat is None or not _is_uuid(attachment_id):
            return CREW_MISS
        if uuid.UUID(attachment_id) not in reach.attachments:
            return CREW_MISS
        agent_session_id = str(reach.chat)
    if agent_session_id is None or prefix is None:
        return "No attached image with that id is in this chat."
    att_ctx = await attachments.session_read_context(session_ctx, agent_session_id)
    if att_ctx is None:
        return "No attached image with that id is in this chat."
    if _is_uuid(attachment_id):
        info = await attachments.get(att_ctx, attachment_id)
    else:
        info = await attachments.get_by_prefix(att_ctx, agent_session_id, prefix)
    # A full id is looked up owner-wide, so the chat is checked here: another chat's
    # photo is not "in this chat" even where the domain firewall would let it through,
    # unless that chat lent it to this one with a message (a live link, checked now).
    if info is not None and info.session_id is not None and info.session_id != agent_session_id:
        lent = (
            await lent_by(maker, session_ctx, agent_session_id, f"att:{info.id}", info.session_id)
            if reach is None
            else None
        )
        if lent != info.session_id:
            info = None
    if info is None:
        return "No attached image with that id is in this chat."
    try:
        return await blobs.get(info.sha256), info.sha256
    except FileNotFoundError:
        return "That source image is no longer available."


def stitch_side_by_side(images: list[bytes], *, gap: int = 8) -> bytes:
    """Compose images left-to-right into one PNG (normalized to the shortest height, a
    thin gap between), so a compare renders a SINGLE artifact the owner can see and
    verify — the transparency guarantee behind an owner-facing compare. Best-effort:
    undecodable entries are skipped; raises UndecodableImage only if none decode."""
    frames: list[Image.Image] = []
    for data in images:
        try:
            frames.append(Image.open(io.BytesIO(data)).convert("RGB"))
        except Exception:  # noqa: BLE001 - skip an undecodable input, don't sink the stitch
            continue
    if not frames:
        raise UndecodableImage("none of the images could be read for a side-by-side")
    height = min(f.height for f in frames)
    scaled = [f.resize((max(1, round(f.width * height / f.height)), height)) for f in frames]
    total = sum(f.width for f in scaled) + gap * (len(scaled) - 1)
    canvas = Image.new("RGB", (total, height), (20, 20, 20))
    x = 0
    for f in scaled:
        canvas.paste(f, (x, 0))
        x += f.width + gap
    buf = io.BytesIO()
    canvas.save(buf, format="PNG")
    return buf.getvalue()


# Said with every picture a tool hands the turn model. A later turn on the same local model
# sees it again (`history_replay`, so the follow-up extends the cached prompt), but a cloud
# route, another model or a compacted chat replays only the result's words.
PICTURE_LIFETIME = (
    " The picture rides this result while this chat stays on this model, until it is compacted:"
    " put what matters about it in your reply, because then only these words remain (re-read"
    " it with view_images)."
)


def look_hint(image_id: object, *, can_see: bool) -> str:
    """How a result tells the model to look at a kept image later, worded for the pair of
    tools its turn actually holds (`toolregistry.vision_hidden`): a seeing model that is
    pointed at analyze_image calls a tool it was never offered."""
    if can_see:
        return f'view_images with image_ids ["{image_id}"]'
    return f"analyze_image with source_image_id {image_id}"


# The long side a tool's picture is shown to a vision-capable turn model at: the encoder's
# own ceiling. The Qwen-VL projector spends one token per 32x32 patch between a floor of 2048
# tokens and a ceiling of 4096 (`local_catalog`), so ~2000 px on the long side lands under the
# ceiling for every aspect. At the old 1280 a 4:3 picture was 1200 tokens of
# detail stretched to the 2048 floor: the model paid for 2048 and saw 1280. Each picture
# costs the slot-fit estimate a flat image charge (4096 tokens) whatever its size, and rides
# only the turn that made it, so tools still attach sparingly.
MODEL_VIEW_SIDE = 2000


def model_view(data: bytes, *, side: int = MODEL_VIEW_SIDE) -> LlmImage | None:
    """The picture as the turn model itself sees it beside a tool result (`ToolOutput.
    images`): EXIF-upright, long side at most `side`, JPEG. None for bytes that won't decode:
    the tool's text still stands."""
    try:
        with Image.open(io.BytesIO(data)) as opened:
            opened.load()
            img = ImageOps.exif_transpose(opened)
            if max(img.size) > side:
                img.thumbnail((side, side))
            out = io.BytesIO()
            # JPEG always: a PNG of a photo at 2048 px can pass a provider's per-image cap.
            img.convert("RGB").save(out, format="JPEG", quality=88)
    # Pillow reports a corrupt body as OSError, SyntaxError or ValueError by codec.
    except Exception:  # noqa: BLE001
        return None
    return LlmImage(media_type="image/jpeg", data=base64.b64encode(out.getvalue()).decode())
