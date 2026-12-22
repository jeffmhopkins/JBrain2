"""The `fetch_image` agent tool: jerv fetches an image from a URL and persists it as a
first-class chat image (docs/plans/VIDEO_IMAGE_TOOLS_PLAN.md, Wave V3).

`web_fetch` returns a page's readable TEXT — it strips images — so jerv is otherwise
blind to any picture on the web (the gap that made it fabricate an "online photo"
comparison it never saw). `fetch_image` closes that: it fetches the bytes through the
SAME per-hop SSRF guard the text fetcher uses (`WebFetcher.fetch_bytes`), validates they
are really an image (a strict magic-byte allowlist — a redirect stub or HTML error page
is refused, never handed to the vision model as "an image"), bounds the decoded pixels
against a decompression bomb (the shared `persist_chat_image`), and stores it as a
`provenance='web_fetch'` row `analyze_image`/`compare_images` can read by id.

Like `web_search`/`web_fetch` this runs DIRECTLY (the bounded jerv-sandbox exception to
invariant #9): only jerv allowlists it, and jerv holds no owner data to leak into the
request. The fetched URL rides back as a `WebSource` so it is a real citation, not
model-authored prose.

Seen live 2026-12-22: three of four sources in one picture hunt "refused" — Instagram and
Facebook crawler links answered with a web page, and a news site's PNG with a 403 — and jerv
could only report the list. So the tool now gets the picture where a browser would: an
Instagram post or crawler link goes to the post's public picture (`web.imagesource`), and a
web page in place of a picture is read for the preview picture it offers for link previews
(`og:image`), fetched once with that page as the referer. It signs in nowhere and fakes no
crawler; when a site still says no, the answer names the site and sends jerv to another
result rather than another try at the same host.
"""

from __future__ import annotations

import asyncio

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.agent import host_throttle, url_provenance
from jbrain.agent.brainevents import BrainEmit
from jbrain.agent.chat_images import (
    PICTURE_LIFETIME,
    PROVENANCE_FETCHED,
    ImageTooLarge,
    UndecodableImage,
    chat_image_view,
    look_hint,
    model_view,
    persist_chat_image,
    sniff_image_media_type,
)
from jbrain.agent.contracts import WebSource
from jbrain.agent.loop import ToolContext, ToolHandler, ToolOutput
from jbrain.htmltext import preview_picture
from jbrain.models.images import GeneratedImageRepo
from jbrain.storage import BlobStore
from jbrain.web.fetch import WebFetcher, WebFetchError
from jbrain.web.imagesource import picture_address

log = structlog.get_logger()

_REFUSED_BRIEF = "no picture · try another site"


def _is_page(data: bytes, content_type: str) -> bool:
    head = data[:512].lstrip().lower()
    return "html" in content_type.lower() or head.startswith((b"<!doctype", b"<html", b"<head"))


def _refused(url: str, why: str) -> ToolOutput:
    """A source that gave no picture: name it, and send jerv to another site, not back."""
    site = host_throttle.site_label(url)
    return ToolOutput(
        f"{site} gave no picture ({why}). Do not retry it: take the next image_search result"
        f' from another site, or image_search again with exclude_sites ["{site}"]. If you'
        " end up without the picture you were asked for, tell the owner which site refused.",
        failed=True,
        result_brief=_REFUSED_BRIEF,
    )


def build_fetch_image_handlers(
    fetcher: WebFetcher,
    blobs: BlobStore,
    repo: GeneratedImageRepo,
    maker: async_sessionmaker[AsyncSession],
    emit: BrainEmit | None = None,
) -> dict[str, ToolHandler]:
    """`fetch_image`, bound to the shared fetcher + image storage. `emit`, if given, fires
    the wall-display tendril event (like web_fetch) when jerv reaches out."""

    async def fetch_image_tool(arguments: dict, ctx: ToolContext) -> str:
        url = str(arguments.get("url", "")).strip()
        if not url:
            return "fetch_image needs a url."
        # Same provenance gate as web_fetch: no bytes from an address the model made up.
        refused = url_provenance.refusal(url, ctx.seen_sites)
        if refused is not None:
            return ToolOutput(refused, result_brief=url_provenance.REFUSAL_BRIEF)
        if (throttled := host_throttle.refusal(url, ctx)) is not None:
            return ToolOutput(throttled, result_brief=host_throttle.REFUSAL_BRIEF)
        show = arguments.get("show", True) is not False
        if emit:
            emit("web_fetch", url)
        target = picture_address(url)
        try:
            content_type, data = await fetcher.fetch_bytes(target, as_image=True)
        except WebFetchError as exc:
            return _fetch_failed(url, exc, ctx)
        via = ""
        if sniff_image_media_type(data) is None and _is_page(data, content_type):
            preview = preview_picture(data.decode("utf-8", errors="replace"), base=target)
            if preview is None:
                return _refused(url, "it sent a web page with no preview picture, not an image")
            try:
                content_type, data = await fetcher.fetch_bytes(
                    preview, as_image=True, referer=target
                )
            except WebFetchError as exc:
                return _fetch_failed(preview, exc, ctx)
            via = f" That address was a web page, so this is its preview picture ({preview})."
        # Strict allowlist: refuse anything that isn't one of the web image formats BEFORE
        # storing it or handing it to the vision model (an HTML error page / redirect stub
        # would otherwise masquerade as an image). persist_chat_image then bounds the
        # decoded pixels (decompression-bomb guard).
        if sniff_image_media_type(data) is None:
            got = content_type or "unknown content"
            if _is_page(data, content_type):
                return _refused(url, "it sent a web page, not an image")
            return f"That URL didn't return an image (got {got}). Give a direct image URL."
        try:
            row = await persist_chat_image(
                maker,
                ctx.session,
                blobs,
                repo,
                data=data,
                provenance=PROVENANCE_FETCHED,
                model="web_fetch",
                prompt=url,
                agent_session_id=ctx.agent_session_id,
            )
        except (UndecodableImage, ImageTooLarge) as exc:
            return str(exc)

        image_id = str(row.id)
        picture = await asyncio.to_thread(model_view, data) if ctx.can_see_images else None
        if picture is not None:
            summary = (
                f"Fetched that image (image_id {image_id}). It is attached: look at it yourself."
                + via
                + PICTURE_LIFETIME
            )
        else:
            summary = (
                f"Fetched that image (image_id {image_id}). Use"
                f" {look_hint(image_id, can_see=ctx.can_see_images)} to look at it"
                + ("." if ctx.can_see_images else ", or compare_images to compare it with another.")
                + via
            )
        # The fetched URL is a real citation (favicon chip), not model-authored prose.
        return ToolOutput(
            summary,
            view=chat_image_view(row) if show else None,
            web_sources=(WebSource(url=url, title=url, read=True),),
            # The id is what the next call needs; "1 result" (the web-source fallback) is not.
            result_brief=f"image_id {image_id}",
            images=(picture,) if picture is not None else (),
        )

    return {"fetch_image": fetch_image_tool}


def _fetch_failed(url: str, exc: WebFetchError, ctx: ToolContext) -> str:
    """A rate limit, a gone page or a server fault keeps its own answer; any other 4xx (a
    403, a block) is a site that won't hand this box the picture, so jerv moves on."""
    if exc.status is None or exc.status >= 500 or exc.status in (404, 410) or exc.transient:
        return host_throttle.failure(url, exc, ctx)
    if exc.status == host_throttle.THROTTLED_STATUS:
        return host_throttle.failure(url, exc, ctx)
    return _refused(url, f"HTTP {exc.status}")
