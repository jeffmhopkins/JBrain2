"""The `render_html` tool handler (jbrain.agent.htmltools) — AGENT_CANVAS_PLAN §3b.

Collaborators are faked (no DB, no LLM, no sidecar) so these test the handler's own
contract: what reaches the renderer, what the model is told, and the two properties the
tool exists to guarantee — that the image is legible to a vision model, and that it
carries no frame of its own for the app's card to double.
"""

from __future__ import annotations

import io
from dataclasses import dataclass, field
from typing import Any, cast

import pytest
from PIL import Image

from jbrain.agent.htmltools import (
    DEFAULT_PAD,
    DEFAULT_WIDTH,
    MAX_PAD,
    MAX_WIDTH,
    MIN_CONTENT_WIDTH,
    MIN_WIDTH,
    PROVENANCE_HTML,
    RENDER_SCALE,
    build_html_handlers,
)
from jbrain.agent.loop import HTML_RENDER_BUDGET, ToolCallBudget, ToolContext, ToolOutput
from jbrain.db.session import SessionContext
from jbrain.htmlrender import HtmlRenderError, Rendered

PNG = b"\x89PNG\r\n\x1a\nfake"


# --- fakes ------------------------------------------------------------------


@dataclass
class _Row:
    id: str = "img1"
    provenance: str = PROVENANCE_HTML
    width: int = 900
    height: int = 412


class _Html:
    """The sidecar client: records the call, replays a scripted outcome."""

    def __init__(self, *, configured: bool = True, error: str | None = None, **rendered: Any):
        self.configured = configured
        self.error = error
        self.calls: list[dict] = []
        self.rendered = Rendered(png=PNG, width=900, height=412, **rendered)

    async def render(self, html: str, **kw: Any) -> Rendered:
        self.calls.append({"html": html, **kw})
        if self.error:
            raise HtmlRenderError(self.error)
        return self.rendered


class _Router:
    def __init__(self, text: str = "It reads cleanly; nothing is cut off.") -> None:
        self.text = text
        self.calls: list[dict] = []

    async def supports_vision(self, task: str, spec_override: str | None = None) -> bool:
        return True

    async def complete(self, task: str, **kw: Any):
        self.calls.append({"task": task, **kw})
        return type("R", (), {"text": self.text})()


@dataclass
class _Ctx:
    session: SessionContext = field(
        default_factory=lambda: SessionContext(principal_id="owner", principal_kind="owner")
    )
    agent_session_id: str | None = "sess-1"
    model_override: str | None = None
    html_render_budget: ToolCallBudget | None = None
    can_see_images: bool = False


def _build(monkeypatch: pytest.MonkeyPatch, *, html: _Html | None = None, router=None):
    renderer = html or _Html()
    persisted: list[dict] = []

    async def _fake_persist(maker, ctx, blobs, repo, *, data, provenance, model, prompt):
        persisted.append({"data": data, "provenance": provenance, "model": model, "prompt": prompt})
        return _Row()

    monkeypatch.setattr("jbrain.agent.htmltools.persist_chat_image", _fake_persist)
    monkeypatch.setattr("jbrain.agent.htmltools.chat_image_view", lambda row: None)

    # `cast` at the seam keeps the fakes small (the house pattern, see test_drawtools).
    handlers = build_html_handlers(*cast(Any, (None, None, None, router or _Router(), renderer)))
    return handlers["render_html"], renderer, persisted


def _ctx(**kw) -> ToolContext:
    return _Ctx(**kw)  # type: ignore[return-value]


# --- the happy path ---------------------------------------------------------


@pytest.mark.asyncio
async def test_renders_and_shows_in_one_call(monkeypatch) -> None:
    render, renderer, persisted = _build(monkeypatch)
    out = await render({"html": "<h1>Hi</h1>", "caption": "A greeting"}, _ctx())
    assert renderer.calls[0]["html"] == "<h1>Hi</h1>"
    # A first-class chat image, so analyze_image can resolve it by id in a later turn.
    assert persisted[0]["provenance"] == PROVENANCE_HTML
    assert persisted[0]["prompt"] == "A greeting"
    assert "img1" in out and "analyze_image" in out


@pytest.mark.asyncio
async def test_renders_opaque_at_2x_for_a_vision_model(monkeypatch) -> None:
    # The two properties that decide whether a vision model can read this at all: a
    # transparent PNG gets flattened onto an unknown color downstream (light text then
    # vanishes), and every vision path downscales, so 1x type arrives soft.
    render, renderer, _p = _build(monkeypatch)
    await render({"html": "<p>x</p>"}, _ctx())
    assert renderer.calls[0]["transparent"] is False
    assert renderer.calls[0]["scale"] == RENDER_SCALE


@pytest.mark.asyncio
async def test_height_is_measured_and_the_page_owns_its_gutter(monkeypatch) -> None:
    # Both halves of "no second frame": no guessed height leaving a band of empty
    # ground, and a gutter the page supplies so the markup needs no padded outer div.
    render, renderer, _p = _build(monkeypatch)
    await render({"html": "<p>x</p>"}, _ctx())
    assert renderer.calls[0]["height"] is None
    assert renderer.calls[0]["pad"] == DEFAULT_PAD
    # The ground is the app's own surface token, so the image sits flush in the card.
    assert renderer.calls[0]["theme"] == "dark"


@pytest.mark.asyncio
@pytest.mark.parametrize(("given", "expected"), [(400, 400), ("400", 400), (99999, 2048)])
async def test_an_explicit_height_is_honoured_and_clamped(monkeypatch, given, expected) -> None:
    render, renderer, _p = _build(monkeypatch)
    await render({"html": "<p>x</p>", "height": given}, _ctx())
    assert renderer.calls[0]["height"] == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("given", [0, -5, "0"])
async def test_a_zero_or_negative_height_means_measure_not_a_hairline(monkeypatch, given) -> None:
    # The clamp would turn 0 into a 1px card that reports success with no `clipped`
    # warning. A model spelling "no opinion" as 0 must land on the good path instead.
    render, renderer, _p = _build(monkeypatch)
    await render({"html": "<p>x</p>", "height": given}, _ctx())
    assert renderer.calls[0]["height"] is None


@pytest.mark.asyncio
async def test_the_gutter_cannot_eat_the_whole_card(monkeypatch) -> None:
    # `border-box` means pad comes out of width: the documented extremes together would
    # leave a 0px content box, which wraps to one word per line and runs off the bottom.
    render, renderer, _p = _build(monkeypatch)
    await render({"html": "<p>x</p>", "width": MIN_WIDTH, "pad": MAX_PAD}, _ctx())
    call = renderer.calls[0]
    assert call["width"] - 2 * call["pad"] >= MIN_CONTENT_WIDTH


@pytest.mark.asyncio
async def test_a_junk_height_degrades_to_measured_not_to_a_number(monkeypatch) -> None:
    # Unlike width, height has a right answer when it is missing, so junk must land on
    # it rather than on some invented default that would band the card with empty ground.
    render, renderer, _p = _build(monkeypatch)
    await render({"html": "<p>x</p>", "height": "tall"}, _ctx())
    assert renderer.calls[0]["height"] is None


# --- argument handling ------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ({}, DEFAULT_WIDTH),
        ({"width": 9000}, MAX_WIDTH),
        ({"width": 4}, MIN_WIDTH),
        ({"width": "wide"}, DEFAULT_WIDTH),
    ],
)
async def test_width_is_clamped_not_refused(monkeypatch, given: dict, expected: int) -> None:
    # The markup is the point and the width is a detail: a junk value takes the default
    # instead of costing the model a call to find out.
    render, renderer, _p = _build(monkeypatch)
    await render({"html": "<p>x</p>", **given}, _ctx())
    assert renderer.calls[0]["width"] == expected


@pytest.mark.asyncio
async def test_missing_html_is_a_clean_error(monkeypatch) -> None:
    render, renderer, _p = _build(monkeypatch)
    assert "needs `html`" in await render({"caption": "nothing"}, _ctx())
    assert renderer.calls == []


@pytest.mark.asyncio
async def test_unknown_theme_names_the_valid_ones(monkeypatch) -> None:
    render, renderer, _p = _build(monkeypatch)
    out = await render({"html": "<p>x</p>", "theme": "neon"}, _ctx())
    assert "light" in out and "dark" in out
    assert renderer.calls == []


# --- degradation ------------------------------------------------------------


@pytest.mark.asyncio
async def test_unconfigured_sidecar_degrades_to_prose(monkeypatch) -> None:
    render, renderer, persisted = _build(monkeypatch, html=_Html(configured=False))
    out = await render({"html": "<p>x</p>"}, _ctx())
    assert "not configured" in out and "prose" in out
    assert renderer.calls == [] and persisted == []


@pytest.mark.asyncio
async def test_a_render_failure_is_recoverable(monkeypatch) -> None:
    render, _r, persisted = _build(monkeypatch, html=_Html(error="render failed: Timeout"))
    out = await render({"html": "<p>x</p>"}, _ctx())
    assert "Timeout" in out and persisted == []


@pytest.mark.asyncio
async def test_clipped_content_is_reported_not_swallowed(monkeypatch) -> None:
    # Half a table shown as if it were the whole one is the failure that gets found from
    # a wrong answer, so the model is told and given the fix.
    render, _r, _p = _build(monkeypatch, html=_Html(clipped=True))
    out = await render({"html": "<p>x</p>"}, _ctx())
    assert "cut off" in out and "split it" in out


# --- the budget -------------------------------------------------------------


@pytest.mark.asyncio
async def test_each_render_spends_one_unit(monkeypatch) -> None:
    render, _r, _p = _build(monkeypatch)
    budget = ToolCallBudget(limit=HTML_RENDER_BUDGET)
    await render({"html": "<p>x</p>"}, _ctx(html_render_budget=budget))
    assert budget.used == 1


@pytest.mark.asyncio
async def test_an_exhausted_budget_refuses_before_the_browser(monkeypatch) -> None:
    # An engine cap, not a prompt one: a supervised turn has 500 steps, and each unit
    # here is a Chromium page on a memory-bound box.
    render, renderer, _p = _build(monkeypatch)
    budget = ToolCallBudget(limit=2, used=2)
    out = await render({"html": "<p>x</p>"}, _ctx(html_render_budget=budget))
    assert "that is the cap" in out
    assert renderer.calls == []


# --- the look ---------------------------------------------------------------


@pytest.mark.asyncio
async def test_look_reads_the_pixels_it_just_made(monkeypatch) -> None:
    monkeypatch.setattr("jbrain.agent.htmltools.downscale_for_vision", lambda data, mt: (data, mt))
    router = _Router("The table is complete.")
    render, _r, _p = _build(monkeypatch, router=router)
    out = await render({"html": "<p>x</p>", "look": "is anything cut off?"}, _ctx())
    assert router.calls[0]["task"] == "agent.vision"
    assert router.calls[0]["images"][0].media_type == "image/png"
    assert "The table is complete." in out


@pytest.mark.asyncio
async def test_the_look_image_goes_through_the_vision_downscale(monkeypatch) -> None:
    # The render is 2x precisely so it survives this resize; skipping it would spend a
    # large chunk of context on an image the model cannot use any better.
    seen: list[tuple[bytes, str]] = []

    def _fake_downscale(data: bytes, media_type: str) -> tuple[bytes, str]:
        seen.append((data, media_type))
        return b"smaller", "image/jpeg"

    monkeypatch.setattr("jbrain.agent.htmltools.downscale_for_vision", _fake_downscale)
    router = _Router()
    render, _r, _p = _build(monkeypatch, router=router)
    await render({"html": "<p>x</p>", "look": "readable?"}, _ctx())
    assert seen == [(PNG, "image/png")]
    assert router.calls[0]["images"][0].media_type == "image/jpeg"


@pytest.mark.asyncio
async def test_no_look_means_no_vision_call(monkeypatch) -> None:
    router = _Router()
    render, _r, _p = _build(monkeypatch, router=router)
    await render({"html": "<p>x</p>"}, _ctx())
    assert router.calls == []


@pytest.mark.asyncio
async def test_a_failed_look_does_not_lose_the_render(monkeypatch) -> None:
    from jbrain.llm.errors import LlmError

    class _Broken(_Router):
        async def complete(self, task: str, **kw: Any):
            raise LlmError("vision model is cold")

    monkeypatch.setattr("jbrain.agent.htmltools.downscale_for_vision", lambda data, mt: (data, mt))
    render, _r, persisted = _build(monkeypatch, router=_Broken())
    out = await render({"html": "<p>x</p>", "look": "ok?"}, _ctx())
    # The image was already shown to the owner; a failed read must not retract it.
    assert persisted and "img1" in out and "Couldn't look at it" in out


# --- jbrain-image: inlining --------------------------------------------------

_IMG_A = "0a1b2c3d-0000-4000-8000-00000000000a"
_IMG_B = "0a1b2c3d-0000-4000-8000-00000000000b"


def _picture(size: tuple[int, int], mode: str = "RGB") -> bytes:
    import io

    from PIL import Image

    out = io.BytesIO()
    Image.new(mode, size, (200, 80, 40, 128) if mode == "RGBA" else (200, 80, 40)).save(
        out, format="PNG"
    )
    return out.getvalue()


@dataclass
class _ImgRow:
    blob_sha256: str


class _Images:
    def __init__(self, rows: dict[str, str]) -> None:
        self.rows = rows
        self.asked: list[str] = []

    async def get(self, session: Any, image_id: str) -> _ImgRow | None:
        self.asked.append(image_id)
        sha = self.rows.get(image_id)
        return _ImgRow(sha) if sha else None


class _Blobs:
    def __init__(self, data: dict[str, bytes]) -> None:
        self.data = data

    async def get(self, sha: str) -> bytes:
        if sha not in self.data:
            raise FileNotFoundError(sha)
        return self.data[sha]


def _build_with_images(monkeypatch, images: _Images, blobs: _Blobs, attachments: Any = None):
    from contextlib import asynccontextmanager

    scopes: list[SessionContext] = []

    @asynccontextmanager
    async def _scoped(maker, ctx):
        scopes.append(ctx)
        yield None

    render, renderer, persisted = _build(monkeypatch)
    monkeypatch.setattr("jbrain.agent.htmltools.scoped_session", _scoped)
    handlers = build_html_handlers(
        *cast(Any, (None, blobs, images, _Router(), renderer, attachments))
    )
    return handlers["render_html"], renderer, scopes


def _decoded(uri: str):
    import base64
    import io

    from PIL import Image

    head, b64 = uri.split(",", 1)
    return head, Image.open(io.BytesIO(base64.b64decode(b64)))


@pytest.mark.asyncio
async def test_inlines_a_generated_image_as_a_bounded_jpeg(monkeypatch) -> None:
    import re

    images = _Images({_IMG_A: "sha-a"})
    render, renderer, scopes = _build_with_images(
        monkeypatch, images, _Blobs({"sha-a": _picture((2048, 1024))})
    )
    ref = f"jbrain-image:{_IMG_A}"
    html = f'<div style="background:url({ref})"><img src="{ref}"></div>'
    out = await render({"html": html}, _ctx())
    assert "img1" in out
    sent = renderer.calls[0]["html"]
    assert "jbrain-image:" not in sent
    uris = re.findall(r"data:[^\")]+", sent)
    assert len(uris) == 2 and uris[0] == uris[1]
    head, img = _decoded(uris[0])
    assert head == "data:image/jpeg;base64"
    # The long side is capped, so a few pictures fit the sidecar's request cap.
    assert img.size == (1600, 800)
    # One lookup per distinct id, under the caller's own (RLS) session context.
    assert images.asked == [_IMG_A]
    assert scopes[0].principal_kind == "owner"


@pytest.mark.asyncio
async def test_a_cutout_keeps_its_transparency(monkeypatch) -> None:
    render, renderer, _ = _build_with_images(
        monkeypatch, _Images({_IMG_A: "a"}), _Blobs({"a": _picture((300, 200), "RGBA")})
    )
    await render({"html": f'<img src="jbrain-image:{_IMG_A}">'}, _ctx())
    head, img = _decoded(renderer.calls[0]["html"].split('"')[1])
    assert head == "data:image/webp;base64" and img.mode == "RGBA" and img.size == (300, 200)


def _opaque_rgba(size: tuple[int, int]) -> bytes:
    import io

    from PIL import Image

    out = io.BytesIO()
    Image.new("RGBA", size, (10, 20, 30, 255)).save(out, format="PNG")
    return out.getvalue()


@pytest.mark.asyncio
async def test_an_opaque_rgba_picture_is_sent_as_jpeg(monkeypatch) -> None:
    # A screenshot-style RGBA with nothing see-through would be megabytes as lossless.
    render, renderer, _ = _build_with_images(
        monkeypatch, _Images({_IMG_A: "a"}), _Blobs({"a": _opaque_rgba((300, 200))})
    )
    await render({"html": f'<img src="jbrain-image:{_IMG_A}">'}, _ctx())
    head, _img = _decoded(renderer.calls[0]["html"].split('"')[1])
    assert head == "data:image/jpeg;base64"


@pytest.mark.asyncio
async def test_repeated_pictures_count_against_the_request_cap(monkeypatch) -> None:
    import os

    from PIL import Image

    # Noise does not compress, so one inlined copy is large and many copies overflow.
    noise = Image.frombytes("RGB", (1600, 1600), os.urandom(1600 * 1600 * 3))
    import io

    buf = io.BytesIO()
    noise.save(buf, format="PNG")
    render, renderer, _ = _build_with_images(
        monkeypatch, _Images({_IMG_A: "a"}), _Blobs({"a": buf.getvalue()})
    )
    html = "".join(f'<img src="jbrain-image:{_IMG_A}">' for _ in range(40))
    out = await render({"html": html}, _ctx())
    assert "too large to inline" in out
    assert renderer.calls == []


@pytest.mark.asyncio
async def test_an_unknown_image_id_is_a_clean_miss_and_nothing_renders(monkeypatch) -> None:
    render, renderer, _ = _build_with_images(monkeypatch, _Images({}), _Blobs({}))
    out = await render({"html": f'<img src="jbrain-image:{_IMG_B}">'}, _ctx())
    assert f"No image {_IMG_B}" in out and "attached" in out
    assert renderer.calls == []


@pytest.mark.asyncio
async def test_an_owner_photo_goes_in_the_page_by_its_attachment_id(monkeypatch) -> None:
    """An id that is no chat image is read as this chat's attachment, through the same
    session-scoped resolution analyze_image uses, so a title can go over the owner's photo."""
    asked: list[dict] = []

    async def _resolve(image_id, attachment_id, **kw):
        asked.append({"image_id": image_id, "attachment_id": attachment_id, **kw})
        return (_picture((400, 300)), "sha") if attachment_id == _IMG_B else "No attached image"

    monkeypatch.setattr("jbrain.agent.htmltools.resolve_source", _resolve)
    attachments = object()
    render, renderer, _ = _build_with_images(
        monkeypatch, _Images({}), _Blobs({}), attachments=attachments
    )
    out = await render({"html": f'<img src="jbrain-image:{_IMG_B}">'}, _ctx())
    assert "img1" in out and "jbrain-image:" not in renderer.calls[0]["html"]
    assert asked[0]["image_id"] == "" and asked[0]["attachment_id"] == _IMG_B
    assert asked[0]["attachments"] is attachments

    miss = await render({"html": f'<img src="jbrain-image:{_IMG_A}">'}, _ctx())
    assert f"No image {_IMG_A}" in miss and len(renderer.calls) == 1


@pytest.mark.asyncio
async def test_a_missing_or_undecodable_blob_is_a_clean_miss(monkeypatch) -> None:
    render, renderer, _ = _build_with_images(
        monkeypatch, _Images({_IMG_A: "gone", _IMG_B: "junk"}), _Blobs({"junk": b"not an image"})
    )
    for image_id in (_IMG_A, _IMG_B):
        out = await render({"html": f'<img src="jbrain-image:{image_id}">'}, _ctx())
        assert "no longer readable" in out
    assert renderer.calls == []


@pytest.mark.asyncio
async def test_caps_the_pictures_in_one_page(monkeypatch) -> None:
    ids = [f"0a1b2c3d-0000-4000-8000-00000000000{n}" for n in range(5)]
    images = _Images({i: "a" for i in ids})
    render, renderer, _ = _build_with_images(monkeypatch, images, _Blobs({"a": _picture((8, 8))}))
    out = await render({"html": "".join(f'<img src="jbrain-image:{i}">' for i in ids)}, _ctx())
    assert "At most 4" in out
    assert renderer.calls == [] and images.asked == []


@pytest.mark.asyncio
async def test_a_non_uuid_reference_is_left_alone(monkeypatch) -> None:
    # A guess like `jbrain-image:latest` never reaches the database as a bad uuid.
    images = _Images({})
    render, renderer, _ = _build_with_images(monkeypatch, images, _Blobs({}))
    await render({"html": '<img src="jbrain-image:latest">'}, _ctx())
    assert images.asked == []
    assert renderer.calls[0]["html"] == '<img src="jbrain-image:latest">'


@pytest.mark.asyncio
async def test_markup_over_the_cap_is_refused_before_inlining(monkeypatch) -> None:
    from jbrain.htmlrender import MAX_MARKUP_BYTES

    render, renderer, _ = _build(monkeypatch)
    out = await render({"html": "x" * (MAX_MARKUP_BYTES + 1)}, _ctx())
    assert "too large" in out and renderer.calls == []


@pytest.mark.asyncio
async def test_a_rotated_photo_is_inlined_upright(monkeypatch) -> None:
    import io

    from PIL import Image

    # A phone photo stored 300x200 with EXIF orientation 6 (rotate 90) shows 200x300.
    exif = Image.Exif()
    exif[0x0112] = 6
    buf = io.BytesIO()
    Image.new("RGB", (300, 200), (1, 2, 3)).save(buf, format="JPEG", exif=exif)
    render, renderer, _ = _build_with_images(
        monkeypatch, _Images({_IMG_A: "a"}), _Blobs({"a": buf.getvalue()})
    )
    await render({"html": f'<img src="jbrain-image:{_IMG_A}">'}, _ctx())
    _head, img = _decoded(renderer.calls[0]["html"].split('"')[1])
    assert img.size == (200, 300)


def _real_png() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (900, 412), (240, 240, 240)).save(buf, format="PNG")
    return buf.getvalue()


@pytest.mark.asyncio
async def test_a_seeing_model_checks_its_own_render(monkeypatch) -> None:
    """On a vision route the render rides the result and a `look` asks no second model."""
    renderer = _Html()
    renderer.rendered = Rendered(png=_real_png(), width=900, height=412)
    router = _Router()
    render, _r, _p = _build(monkeypatch, html=renderer, router=router)
    out = await render({"html": "<p>x</p>", "look": "cut off?"}, _ctx(can_see_images=True))
    assert isinstance(out, ToolOutput) and len(out.images) == 1
    assert "attached" in out and router.calls == []


@pytest.mark.asyncio
async def test_the_result_names_the_css_page_behind_the_2x_pixels(monkeypatch) -> None:
    """A model checking its overlay reads positions in its own CSS frame, so the result
    names that frame beside the 2x image size instead of leaving it to rescale."""
    render, _r, _p = _build(monkeypatch)

    async def _persist_2x(*a, **kw):
        return _Row(width=2400, height=1800)

    monkeypatch.setattr("jbrain.agent.htmltools.persist_chat_image", _persist_2x)
    out = await render({"html": "<p>x</p>"}, _ctx())
    assert "2400x1800 px: your 1200x900 CSS page at 2x" in out


@pytest.mark.asyncio
async def test_a_blind_model_still_gets_the_look(monkeypatch) -> None:
    renderer = _Html()
    renderer.rendered = Rendered(png=_real_png(), width=900, height=412)
    router = _Router()
    render, _r, _p = _build(monkeypatch, html=renderer, router=router)
    out = await render({"html": "<p>x</p>", "look": "cut off?"}, _ctx())
    assert isinstance(out, ToolOutput) and out.images == ()
    assert len(router.calls) == 1
