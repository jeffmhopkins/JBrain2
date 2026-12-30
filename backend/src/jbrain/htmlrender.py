"""Client for the on-box `htmlrender` sidecar — HTML + CSS in, PNG out.

Mirrors `jbrain.vision.rapidocr.RapidOcrClient`: a pinned base URL from config (never
model-supplied) and an injectable httpx transport so tests run with no network
(DEVELOPMENT.md "no network in tests").

**This is a general service, not a canvas detail.** The canvas's pages (one whole
document each) and its photo html blocks are its callers; a later flowchart tool
should render through here too rather than inventing its own rasterizer or — the thing
`docs/reference/DESIGN.md` forbids — shipping model-authored markup to the PWA, whose
view registry is closed and whose invariants bar model-authored markup, URLs and
color. Rendering to pixels is what makes rich model-authored HTML *safe*: the owner's
browser receives an image, and an image cannot execute.

**Two properties callers must not undo.** The sidecar is egress-free by compose
topology (its network is declared `internal: true`) and aborts every non-`data:`
request itself, because the markup it renders is untrusted. And the photograph a canvas
is DRAWN ON is never sent: render a TRANSPARENT overlay and composite it over the photo
on this side. A picture the model PLACES in a page (`jbrain-image:<id>`, a chat image or
a photo attached to the chat) is sent, inlined as a data: URI after an RLS-scoped read
under the chat's own scopes, to this network-less renderer only.

**Sizing has two modes.** Pass `height` when you are compositing into a rect you
already sized (the canvas). Omit it for a standalone card and the page is measured and
shot at its own content height — which is what keeps a short card from being padded out
to a guessed height, the thing that reads as an empty second frame inside the app's own
image card.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass
from typing import Any

import httpx
import structlog

log = structlog.get_logger()

# A cold sidecar launches Chromium on the first call (~1-3s) after an idle unload, so
# the read must not time out under that warmup.
_TIMEOUT = httpx.Timeout(45.0)

# Mirrors the sidecar's own caps so an oversized request fails here, cheaply, with a
# message a tool can hand back to the model rather than as a 413 from a container.
# Both size caps are on the OUTPUT image (after `scale`), which is what actually has to
# be encoded and shipped — not on the CSS viewport.
MAX_SIDE = 4096
MAX_PIXELS = 8_000_000
# The CSS viewport may be larger than the output when `scale` < 1: a block on a big photo
# lays out at the photo's own pixels and is shot at the resolution the figure ships at.
MAX_CSS_SIDE = 16_384
# The model-written markup is capped at MAX_MARKUP_BYTES; the request may be larger by the
# chat images a page inlines as data: URIs (`jbrain-image:<id>`, a few bounded JPEGs).
MAX_MARKUP_BYTES = 512_000
MAX_HTML_BYTES = 6_000_000

# The page grounds the sidecar knows, by name. A name rather than a color for three
# reasons: nothing a caller sends is interpolated into the sidecar's stylesheet; each
# ground carries a default ink with real contrast against it (these renders are read by a
# vision model as well as by the owner); and both are the PWA's own `--surface` tokens, so
# the image sits flush in the card that frames it instead of showing a second edge.
THEMES = frozenset({"light", "dark"})

# The sheets a print is laid out on (the sidecar's PAPERS), by name.
PAPERS = frozenset({"letter", "a4", "legal"})
# A print waits on a long document's layout and every page of it: longer than a render.
_PRINT_TIMEOUT = httpx.Timeout(90.0)


class HtmlRenderError(RuntimeError):
    """The page could not be rendered — the sidecar is unconfigured, unreachable, or the
    markup failed. Recoverable: surfaced to the model as a tool error, never a crash."""


@dataclass(frozen=True)
class Rendered:
    """A rendered page: the PNG plus what the sidecar actually produced.

    `width`/`height` are the image's own dimensions (read from its header on the far
    side), not the request's — a caller that sizes a frame from them would crop the
    picture if they disagreed. `clipped` is true when the content ran past the size cap
    and was cut off, so a caller can say so instead of showing half a table as if it
    were the whole one."""

    png: bytes
    width: int
    height: int
    clipped: bool = False


def max_css_height(width: int, scale: float = 1.0) -> int:
    """The tallest CSS height whose output still fits both caps at this width/scale."""
    out_width = max(1, round(width * scale))
    return max(1, min(MAX_CSS_SIDE, int(min(MAX_SIDE, MAX_PIXELS // out_width) / scale)))


class HtmlRenderClient:
    """POST a fragment of HTML to the pinned renderer and get PNG bytes back."""

    def __init__(self, base_url: str, transport: httpx.AsyncBaseTransport | None = None):
        self._base_url = base_url.rstrip("/")
        self._transport = transport

    @property
    def configured(self) -> bool:
        return bool(self._base_url)

    async def render(
        self,
        html: str,
        *,
        width: int,
        height: int | None = None,
        transparent: bool = True,
        theme: str = "dark",
        pad: int = 0,
        wait_ms: int = 0,
        scale: float = 1.0,
        bleed: bool = False,
    ) -> Rendered:
        """Render `html` at `width` and return the PNG with its real dimensions.

        `height` pins the page to exactly that many CSS pixels; omitting it measures the
        content and shoots that. Transparent by default because the canvas caller
        composites the result over a photograph it must not send to a browser. `bleed`
        drops `pad` when the markup is one card painting its own ground, so it runs to the
        image's edges (a widget's card)."""
        if not self._base_url:
            raise HtmlRenderError("the HTML renderer is not configured on this instance")
        if not html.strip():
            raise HtmlRenderError("nothing to render — the html was empty")
        if len(html.encode("utf-8")) > MAX_HTML_BYTES:
            raise HtmlRenderError(
                f"that html is too large to render ({MAX_HTML_BYTES // 1000}KB limit)"
            )
        if not 0 < width <= MAX_CSS_SIDE or round(width * scale) > MAX_SIDE:
            raise HtmlRenderError(f"render width must be within 1..{MAX_SIDE} after scaling")
        if height is not None and not 0 < height <= max_css_height(width, scale):
            raise HtmlRenderError("that render is too many pixels")
        if theme not in THEMES:
            raise HtmlRenderError(f"theme must be one of: {', '.join(sorted(THEMES))}")
        payload = {
            "html": html,
            "width": width,
            "height": height,
            "transparent": transparent,
            "theme": theme,
            "pad": pad,
            "wait_ms": wait_ms,
            "scale": scale,
        }
        if bleed:
            # Sent only when asked, so a sidecar from before it is never handed a new field.
            payload["bleed"] = True
        body = await self._post("/render", payload, "render")
        encoded = body.get("png_base64")
        if not isinstance(encoded, str) or not encoded:
            raise HtmlRenderError("the renderer returned no image")
        try:
            png = base64.b64decode(encoded, validate=True)
        except (ValueError, TypeError) as exc:
            raise HtmlRenderError("the renderer returned a corrupt image") from exc
        out_height = _dim(body.get("height"), height or 0)
        if out_height <= 0:
            # Only reachable in measure mode against a sidecar that did not report the
            # height it produced — and there is nothing on this side that knows it. A
            # zero would collapse the aspect ratio of any frame sized from it, so this
            # is a malformed response, not a default to paper over.
            raise HtmlRenderError("the renderer returned an image with no dimensions")
        return Rendered(
            png=png,
            width=_dim(body.get("width"), width),
            height=out_height,
            clipped=bool(body.get("clipped")),
        )

    async def pdf(
        self, html: str, *, paper: str = "letter", landscape: bool = False, margin_in: float = 0.6
    ) -> bytes:
        """Print `html` to PDF on white paper and return the file's bytes. The same
        network-less browser a render uses, so a page's pictures must already be inlined."""
        if not self._base_url:
            raise HtmlRenderError("the HTML renderer is not configured on this instance")
        if not html.strip():
            raise HtmlRenderError("nothing to print — the html was empty")
        if len(html.encode("utf-8")) > MAX_HTML_BYTES:
            raise HtmlRenderError(
                f"that html is too large to print ({MAX_HTML_BYTES // 1000}KB limit)"
            )
        if paper not in PAPERS:
            raise HtmlRenderError(f"paper must be one of: {', '.join(sorted(PAPERS))}")
        payload = {"html": html, "paper": paper, "landscape": landscape, "margin_in": margin_in}
        body = await self._post("/pdf", payload, "print", wait=_PRINT_TIMEOUT)
        encoded = body.get("pdf_base64")
        if not isinstance(encoded, str) or not encoded:
            raise HtmlRenderError("the renderer returned no PDF")
        try:
            data = base64.b64decode(encoded, validate=True)
        except (ValueError, TypeError) as exc:
            raise HtmlRenderError("the renderer returned a corrupt PDF") from exc
        if not data.startswith(b"%PDF-"):
            raise HtmlRenderError("the renderer returned something that is not a PDF")
        return data

    async def _post(
        self, path: str, payload: dict, what: str, wait: httpx.Timeout = _TIMEOUT
    ) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(timeout=wait, transport=self._transport) as client:
                resp = await client.post(f"{self._base_url}{path}", json=payload)
                resp.raise_for_status()
                body = resp.json()
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            detail = _detail(exc.response)
            log.warning("htmlrender.rejected", status=status, detail=detail, path=path)
            if status >= 500:
                # The renderer itself broke (a crashed browser, say), not the page: a model
                # told its page was rejected rewrites markup that was fine. Its detail stays
                # in the log above: a renderer's own text is no help to a model.
                raise HtmlRenderError(
                    f"the HTML renderer failed — this is not a fault in the page; try the"
                    f" {what} again once"
                ) from exc
            raise HtmlRenderError(f"the renderer rejected that page: {detail}") from exc
        except (httpx.HTTPError, ValueError) as exc:
            log.warning("htmlrender.unreachable", error=str(exc), path=path)
            raise HtmlRenderError(f"the HTML renderer could not be reached: {exc}") from exc
        return body if isinstance(body, dict) else {}


def _dim(value: object, fallback: int) -> int:
    """A dimension the sidecar reported, or the request's own as a floor — so a sidecar
    predating the honest-dimensions response still yields the size that was asked for."""
    return value if isinstance(value, int) and value > 0 else fallback


def _detail(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return response.text[:200] or f"HTTP {response.status_code}"
    if isinstance(body, dict) and isinstance(body.get("detail"), str):
        return body["detail"][:200]
    return f"HTTP {response.status_code}"
