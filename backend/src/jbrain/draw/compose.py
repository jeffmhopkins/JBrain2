"""Turn a scene into an image: render each `html` block, then rasterize the whole.

The one place in `jbrain.draw` that touches the network, kept separate so `scene` stays
a pure fold and `render` stays a pure rasterizer (both trivially unit-testable with no
services). This module is the seam where the htmlrender sidecar plugs in.

**The background never leaves the firewall.** Each `html` block is rendered TRANSPARENT
and at its own size, then composited over the background here, so the sidecar never
receives the photo a canvas is drawn on. A block may still name a chat picture
(`jbrain-image:<id>`, inlined by the canvas handler), exactly as a page may: those are
the owner's own chat images and attached photos, read under the chat's scopes and sent
only to the box's network-less renderer.
"""

from __future__ import annotations

import asyncio

import structlog

from jbrain.draw.render import MAX_RENDER_SIDE, render_png
from jbrain.draw.scene import Scene
from jbrain.htmlrender import HtmlRenderClient, HtmlRenderError

log = structlog.get_logger()

# Bound the fan-out: a scene may legitimately hold several blocks, but each is a real
# browser page and the box is memory-constrained. No more than the sidecar's own render
# slots (deploy/htmlrender/server.py MAX_CONCURRENT_RENDERS): a block queued there spends
# the client's timeout waiting, and a slow figure's last block timed out unrendered.
MAX_CONCURRENT_BLOCKS = 2


async def compose_png(
    scene: Scene,
    background: bytes | None = None,
    client: HtmlRenderClient | None = None,
    background_key: str | None = None,
) -> tuple[bytes, list[str]]:
    """Render `scene` to PNG, returning the image and any per-block problems.

    A failed block is reported, not raised: the rest of the figure is still worth
    showing, and the note tells the model exactly which block to fix — the same
    partial-apply posture the op fold takes.

    `background_key` is the background's blob sha, so the rasterizer can reuse its
    prepared copy of the photo across this figure's renders."""
    html = [e for e in scene.elements if e.kind == "html" and e.html]
    # A block with no area (a scene saved before moves clamped their delta) is skipped
    # here and painted by nothing, rather than failing the whole figure.
    blocks = [e for e in html if e.at["x2"] > e.at["x"] and e.at["y2"] > e.at["y"]]
    overlays: dict[str, bytes] = {}
    notes = [
        f"{e.id} (html) did not render: it has no area — delete it and draw it again"
        for e in html
        if e not in blocks
    ]
    if blocks:
        if client is None or not client.configured:
            notes.append(
                f"{len(blocks)} html block(s) were skipped — the HTML renderer is not "
                f"configured on this box; the other marks still drew"
            )
        else:
            overlays, failed = await _render_blocks(scene, blocks, client)
            notes += failed
    # Compositing and encoding a full-size photo is CPU work: off the event loop.
    png = await asyncio.to_thread(render_png, scene, background, overlays, background_key)
    return png, notes


async def _render_blocks(
    scene: Scene, blocks: list, client: HtmlRenderClient
) -> tuple[dict[str, bytes], list[str]]:
    semaphore = asyncio.Semaphore(MAX_CONCURRENT_BLOCKS)
    # The figure ships at most MAX_RENDER_SIDE on its long edge, so a block on a 40 MP
    # photo is shot at that resolution: the CSS layout stays the photo's pixels (text
    # lays out against the width the model chose), the image stays under the sidecar's
    # caps, and no pixel is rendered only to be downsampled away.
    scale = min(1.0, MAX_RENDER_SIDE / max(scene.width, scene.height))

    async def one(element) -> tuple[str, bytes | None, str | None]:
        width = max(1, round((element.at["x2"] - element.at["x"]) * scene.width))
        height = max(1, round((element.at["y2"] - element.at["y"]) * scene.height))
        async with semaphore:
            try:
                # An explicit height, always: the block composites into a rect the fold
                # already sized, so the sidecar's measure-and-fit mode does not apply.
                rendered = await client.render(
                    element.html, width=width, height=height, transparent=True, scale=scale
                )
            except HtmlRenderError as exc:
                return element.id, None, f"{element.id} (html) did not render: {exc}"
        return element.id, rendered.png, None

    overlays: dict[str, bytes] = {}
    notes: list[str] = []
    for element_id, png, note in await asyncio.gather(*(one(b) for b in blocks)):
        if png is not None:
            overlays[element_id] = png
        if note:
            notes.append(note)
    if notes:
        log.info("canvas.html_blocks_failed", canvas=scene.canvas_id, failed=len(notes))
    return overlays, notes
