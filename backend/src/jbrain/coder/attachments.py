"""The files the owner attaches in a Coder chat (CODER_SESSIONS_PLAN, "Attachments").

They are uploaded like any chat attachment (`POST /api/sessions/{id}/attachments`, which
for a Coder chat takes any type up to `UPLOAD_MAX_BYTES`), then, when the turn is sure
to start, each is written into the sandbox's `~/uploads` through the session's gateway
and relay. The agent is told where they are in a note after the owner's words; the
recorded message keeps only those words, with the files bound to it as its attachments,
so the chat shows them as chips the way a jerv chat does.

Every file is read under the session's narrowed firewall (`TurnAttachmentRepo.get`), and
must also have been uploaded into this chat and not yet be bound to a message: RLS scopes
by domain, not by chat, so a `general` file from another chat would otherwise reach this
sandbox and be moved off the message it belongs to.

An image is also shown to the model, when the session's model can see: the first few ride
the prompt as ACP image blocks, each redrawn here as a small RGB PNG (EXIF rotation
applied, transparency on white). PNG because that is all the route lets through, and
small because the prompt is one ACP line (8 MiB) and OpenCode resends every image with
each call; the route still re-encodes each in the supervisor's throwaway decoder, since
OpenCode hands it on through the sandbox.
"""

from __future__ import annotations

import asyncio
import base64
import io
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Final

from PIL import Image, ImageOps

from jbrain.agent.attachment_content import MAX_ATTACHMENTS_PER_TURN
from jbrain.agent.attachments import AttachmentInfo, TurnAttachmentRepo
from jbrain.agent.chat_images import image_dimensions, sniff_image_media_type
from jbrain.coder.sessions import CoderDeps, CoderRefused, SandboxRow, upload_file
from jbrain.db.session import SessionContext
from jbrain.llm import local_catalog
from jbrain.storage import BlobStore

NOTE_HEAD: Final = "The owner attached these files; they are in the sandbox at:"
# Images shown per message, and the size each is redrawn to: the decoder's 1920x1200 at
# most, shrunk until its PNG fits the budget, so the most a prompt carries (base64) stays
# well inside an 8 MiB ACP line.
MAX_PROMPT_IMAGES: Final = 3
IMAGE_MAX_SIDE: Final = 1280
IMAGE_MAX_HEIGHT: Final = 1200
IMAGE_MAX_PNG_BYTES: Final = 768 * 1024
IMAGE_MIN_SIDE: Final = 64
# Lower than chat_images' cap: this decode is for a preview, on the api, once per file.
IMAGE_MAX_PIXELS: Final = 25_000_000
_FORMATS: Final = ("PNG", "JPEG", "GIF", "WEBP")
SHOWN: Final = "shown to you below"
NOT_SHOWN_NO_VISION: Final = "this session's model cannot see images"
NOT_SHOWN_TOO_MANY: Final = f"not shown: at most {MAX_PROMPT_IMAGES} images are tried a message"
NOT_SHOWN_UNREADABLE: Final = "not shown: not an image that could be read"


def _size(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.0f} KB"
    return f"{n / (1024 * 1024):.1f} MB"


def note(placed: Sequence[tuple[str, AttachmentInfo]], shown: Sequence[str] = ()) -> str:
    """The lines the prompt gains: each path with its type and size, and for an image
    whether the model is shown it (`shown`, by position; empty for any other file)."""
    lines = []
    for i, (path, info) in enumerate(placed):
        extra = shown[i] if i < len(shown) and shown[i] else ""
        detail = f"{info.media_type}, {_size(info.size_bytes)}" + (f"; {extra}" if extra else "")
        lines.append(f"- {path} ({detail})")
    return "\n\n" + "\n".join([NOTE_HEAD, *lines])


def model_png(data: bytes) -> bytes | None:
    """The image as the model is shown it: an 8-bit RGB PNG inside IMAGE_MAX_SIDE x
    IMAGE_MAX_HEIGHT and IMAGE_MAX_PNG_BYTES, or None when it is not a web image Pillow
    reads (`image_dimensions` refuses a decompression bomb on its header first)."""
    if sniff_image_media_type(data) is None:
        return None
    try:
        width, height = image_dimensions(data)
        if width * height > IMAGE_MAX_PIXELS:
            return None
        with Image.open(io.BytesIO(data), formats=_FORMATS) as img:
            # A JPEG decodes straight at a fraction of its size; others full, once.
            img.draft("RGB", (IMAGE_MAX_SIDE, IMAGE_MAX_SIDE))
            upright = ImageOps.exif_transpose(img)
            upright.thumbnail((IMAGE_MAX_SIDE, IMAGE_MAX_SIDE), Image.Resampling.LANCZOS)
            rgba = upright.convert("RGBA")
    except Exception:  # noqa: BLE001 - any Pillow failure means "not shown", never a refused turn
        return None
    small = Image.new("RGB", rgba.size, "white")
    small.paste(rgba, mask=rgba.getchannel("A"))
    side = IMAGE_MAX_SIDE
    while side >= IMAGE_MIN_SIDE:
        # Each pass shrinks the last one, never the original again.
        small.thumbnail((side, min(side, IMAGE_MAX_HEIGHT)), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        small.save(buf, format="PNG")
        if buf.tell() <= IMAGE_MAX_PNG_BYTES:
            return buf.getvalue()
        side = side * 3 // 4
    return None


@dataclass
class CoderAttachments:
    """One turn's files: resolved before the turn is claimed, so an unknown id is refused
    before anything is sent, and uploaded by the runner once the turn will start."""

    deps: CoderDeps
    repo: TurnAttachmentRepo
    blobs: BlobStore
    ctx: SessionContext
    infos: list[AttachmentInfo]
    placed: list[tuple[str, AttachmentInfo]] = field(default_factory=list)
    images: list[str] = field(default_factory=list)
    tried: int = 0

    @classmethod
    async def resolve(
        cls,
        deps: CoderDeps,
        repo: TurnAttachmentRepo,
        blobs: BlobStore,
        ctx: SessionContext,
        session_id: str,
        ids: Sequence[str],
    ) -> CoderAttachments:
        if len(ids) > MAX_ATTACHMENTS_PER_TURN:
            raise CoderRefused(400, f"at most {MAX_ATTACHMENTS_PER_TURN} files per message")
        infos: list[AttachmentInfo] = []
        for attachment_id in dict.fromkeys(ids):
            try:
                uuid.UUID(attachment_id)
            except ValueError:
                raise CoderRefused(404, "an attached file is not in this chat") from None
            info = await repo.get(ctx, attachment_id)
            if info is None or info.session_id != session_id or info.turn_id is not None:
                raise CoderRefused(404, "an attached file is not in this chat")
            infos.append(info)
        return cls(deps, repo, blobs, ctx, infos)

    async def upload(self, row: SandboxRow) -> tuple[str, list[str]]:
        """Each file into the sandbox, in order; the prompt's note, and the images it
        shows (base64 PNGs). A file that does not arrive refuses the whole turn, so the
        agent never reads a list naming a file that is not there."""
        vision = local_catalog.supports_vision(row.model)
        shown: list[str] = []
        for info in self.infos:
            try:
                data = await self.blobs.get(info.sha256)
            except OSError:
                raise CoderRefused(410, f"{info.filename} is no longer stored") from None
            path = await upload_file(self.deps, row, info.filename, data)
            self.placed.append((path, info))
            shown.append(await self._show(data, vision))
        return (note(self.placed, shown) if self.placed else ""), self.images

    async def _show(self, data: bytes, vision: bool) -> str:
        """The note's word on one file, adding it to `images` when it is shown."""
        if sniff_image_media_type(data) is None:
            return ""
        if not vision:
            return NOT_SHOWN_NO_VISION
        # Every image tried counts, so a message of unreadable files decodes three at most.
        if self.tried >= MAX_PROMPT_IMAGES:
            return NOT_SHOWN_TOO_MANY
        self.tried += 1
        png = await asyncio.to_thread(model_png, data)
        if png is None:
            return NOT_SHOWN_UNREADABLE
        self.images.append(base64.b64encode(png).decode())
        return SHOWN

    async def bind(self, turn_id: str) -> None:
        await self.repo.bind_to_turn(self.ctx, [i.id for i in self.infos], turn_id)
