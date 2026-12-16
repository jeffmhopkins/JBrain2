"""jerv's `check_ai_image` tool: is this picture AI-generated? Two open detectors on the
on-box `aidetect` sidecar score it (deploy/aidetect/server.py), and the answer reports each
model's score beside the combined verdict.

The source resolves like analyze_image's (`chat_images.resolve_source`): an attachment the
owner put in this chat, or a chat image (generated, grabbed, or fetched off the web with
fetch_image) by id. It reads no knowledge-base data and shows no card.

The wording is deliberately hedged. Open detectors are far weaker than their model cards
on the newest generators, so a verdict is evidence, not proof, and the tool says so every
time rather than trusting the model to.
"""

from __future__ import annotations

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
_MODEL_LABEL = {"smaug": "Smaug", "gpttrace": "GPTTrace"}
_CAVEAT = (
    "Treat this as evidence, not proof: open detectors miss many images from the newest"
    " generators, can flag heavily edited real photos, and a screenshot or a re-saved copy"
    " weakens both. Say so when you report it."
)


def describe(result: AiDetectResult) -> str:
    """The verdict, every model's score, and the caveats, as the model and the owner read it."""
    lines = [_VERDICT_TEXT[result.verdict]]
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
    """The `check_ai_image` handler. Wired only when the sidecar is configured; the registry
    drops the tool otherwise, as it does the OCR one."""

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

    return {"check_ai_image": check_ai_image}
