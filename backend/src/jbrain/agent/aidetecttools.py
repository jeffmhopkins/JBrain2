"""jerv's `check_ai_image` and `check_ai_text` tools: was this picture, or this writing,
made by AI? Open detectors on the on-box `aidetect` sidecar score it
(deploy/aidetect/server.py), and the answer reports each model's score beside the verdict.

An image source resolves like analyze_image's (`chat_images.resolve_source`): an attachment the
owner put in this chat, or a chat image (generated, grabbed, or fetched off the web with
fetch_image) by id. It reads no knowledge-base data and shows no card.

The wording is deliberately hedged. Open detectors are far weaker than their model cards
on the newest generators, so a verdict is evidence, not proof, and the tool says so every
time rather than trusting the model to.
"""

from __future__ import annotations

import asyncio
import uuid

import pymupdf
import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.agent.attachments import TurnAttachmentRepo
from jbrain.agent.chat_images import resolve_source
from jbrain.agent.loop import ToolContext, ToolHandler, ToolOutput
from jbrain.models.images import GeneratedImageRepo
from jbrain.storage import BlobStore
from jbrain.vision import AiDetectClient, AiDetectError, AiDetectResult

log = structlog.get_logger()

_VERDICT_TEXT = {
    "likely_ai": "Likely AI-generated: both detectors flagged it.",
    "likely_not_ai": "Likely not AI-generated: neither detector flagged it.",
    "uncertain": "Uncertain: the two detectors disagree.",
}
_BRIEF = {"likely_ai": "likely AI", "likely_not_ai": "likely not AI", "uncertain": "uncertain"}
_MODEL_LABEL = {"smaug": "Smaug", "gpttrace": "GPTTrace", "desklib": "Desklib"}
_CAVEAT = (
    "Treat this as evidence, not proof: open detectors miss many images from the newest"
    " generators, can flag heavily edited real photos, and a screenshot or a re-saved copy"
    " weakens both. Say so when you report it."
)


_TEXT_VERDICT = {
    "likely_ai": "Likely AI-written: the detector scored it above its 1%-false-alarm line.",
    "likely_not_ai": "Likely human-written: the detector scored it low.",
    "uncertain": "Uncertain: the score alone can't call it (see below).",
}
_TEXT_CAVEAT = (
    "Treat this as evidence, not proof: the detector misses a third to a half of text from"
    " the newest models, is easily fooled by paraphrasing, and flags more non-native and"
    " formal human writing than other writing. Never present it as proof that someone used"
    " AI, and say so when you report it."
)
# The sidecar scores only the first ~4,500 words; sending more is wasted transfer.
_MAX_TEXT_CHARS = 60_000
_TEXT_MEDIA_TYPES = frozenset({"text/plain", "text/markdown", "text/csv", "application/json"})
_PDF_MEDIA_TYPE = "application/pdf"
# A PDF of thousands of empty pages would otherwise be walked to its end in a thread a
# stopped turn can't interrupt.
_MAX_PDF_PAGES = 200
_NO_FILE = "No attached text file or PDF with that id is in this chat."


def describe(result: AiDetectResult, verdicts: dict[str, str] = _VERDICT_TEXT) -> str:
    """The verdict, every model's score, and the caveats, as the model and the owner read it."""
    lines = [verdicts[result.verdict]]
    for m in result.models:
        label = _MODEL_LABEL.get(m.name, m.name)
        call = "flagged" if m.flagged else "not flagged"
        lines.append(f"- {label}: {round(m.probability * 100)}% likely AI ({call})")
    lines.extend(result.caveats)
    return "\n".join(lines)


def build_aidetect_handlers(
    client: AiDetectClient,
    maker: async_sessionmaker[AsyncSession],
    blobs: BlobStore,
    images: GeneratedImageRepo,
    attachments: TurnAttachmentRepo,
) -> dict[str, ToolHandler]:
    """The `check_ai_image` and `check_ai_text` handlers. Wired only when the sidecar is
    configured; the registry drops both tools otherwise, as it does the OCR one."""

    async def check_ai_image(arguments: dict, ctx: ToolContext) -> str:
        attachment_id = str(arguments.get("source_attachment_id") or "").strip()
        image_id = str(arguments.get("source_image_id") or "").strip()
        if bool(attachment_id) == bool(image_id):
            return "Give exactly one of source_attachment_id or source_image_id."
        resolved = await resolve_source(
            image_id,
            attachment_id,
            session_ctx=ctx.session,
            agent_session_id=ctx.agent_session_id,
            blobs=blobs,
            repo=images,
            attachments=attachments,
            maker=maker,
        )
        if isinstance(resolved, str):
            return resolved
        data, _sha = resolved
        try:
            result = await client.detect_image(data)
        except AiDetectError as exc:
            log.warning("check_ai_image_failed", error=str(exc))
            return exc.user_message
        return ToolOutput(f"{describe(result)}\n\n{_CAVEAT}", result_brief=_BRIEF[result.verdict])

    async def check_ai_text(arguments: dict, ctx: ToolContext) -> str:
        text = str(arguments.get("text") or "")
        attachment_id = str(arguments.get("source_attachment_id") or "").strip()
        if bool(text.strip()) == bool(attachment_id):
            return "Give exactly one of text or source_attachment_id."
        if attachment_id:
            read = await _attachment_text(attachment_id, ctx, blobs, attachments)
            if read is None:
                return _NO_FILE
            text = read
            if not text.strip():
                return "That file has no text to check (a scanned PDF needs ocr first)."
        try:
            result = await client.detect_text(text[:_MAX_TEXT_CHARS])
        except AiDetectError as exc:
            log.warning("check_ai_text_failed", error=str(exc))
            return exc.user_message
        return ToolOutput(
            f"{describe(result, _TEXT_VERDICT)}\n\n{_TEXT_CAVEAT}",
            result_brief=_BRIEF[result.verdict],
        )

    return {"check_ai_image": check_ai_image, "check_ai_text": check_ai_text}


async def _attachment_text(
    attachment_id: str, ctx: ToolContext, blobs: BlobStore, attachments: TurnAttachmentRepo
) -> str | None:
    """The text of a chat attachment (a text file, or a PDF's text layer), or None when no
    such text attachment is in scope. Read under the session's attachment context, so a
    foreign id is a clean miss, as in the ocr tool."""
    try:
        uuid.UUID(attachment_id)
    except ValueError:
        return None
    if ctx.agent_session_id is None:
        return None
    att_ctx = await attachments.session_read_context(ctx.session, ctx.agent_session_id)
    if att_ctx is None:
        return None
    info = await attachments.get(att_ctx, attachment_id)
    # A full id is looked up owner-wide (RLS scopes by domain, not chat), so the chat is
    # checked here: another chat's file is not "in this chat", as in chat_images.
    if info is None or (info.session_id is not None and info.session_id != ctx.agent_session_id):
        return None
    if not (info.media_type in _TEXT_MEDIA_TYPES or info.media_type == _PDF_MEDIA_TYPE):
        return None
    try:
        data = await blobs.get(info.sha256)
    except FileNotFoundError:
        return None
    if info.media_type == _PDF_MEDIA_TYPE:
        return await asyncio.to_thread(_pdf_text, data)
    # Only what is sent is decoded (a UTF-8 character is at most 4 bytes), so a 100 MB file
    # never becomes a 100 MB str here.
    return data[: _MAX_TEXT_CHARS * 4].decode("utf-8", errors="replace")


def _pdf_text(data: bytes) -> str:
    """A PDF's text layer, page after page, stopping once there is more than is scored."""
    parts: list[str] = []
    size = 0
    try:
        with pymupdf.open(stream=data, filetype="pdf") as doc:
            for page in doc.pages(0, min(doc.page_count, _MAX_PDF_PAGES)):
                page_text = str(page.get_text("text"))  # type: ignore[no-untyped-call]
                parts.append(page_text)
                size += len(page_text)
                if size >= _MAX_TEXT_CHARS:
                    break
    except (RuntimeError, ValueError):
        # pymupdf raises these for a corrupt or encrypted file: nothing readable to check.
        return ""
    return "\n".join(parts)
