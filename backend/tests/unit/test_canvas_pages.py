"""Canvas PAGES (FIGURE_TOOL_PLAN F2): the figure kind that absorbed `render_html`.

The handler's collaborators are faked (no DB, no LLM, no sidecar): what is under test is
what reaches the renderer for a page, what the model is told back, and the free refusals.
The second half drives `inline_image_refs`, which pages and photo html blocks share, with
fake repos, so a chat picture or an owner photo lands in the markup as bounded bytes.
"""

from __future__ import annotations

import base64
import io
import json
import os
import re
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

import pytest
from PIL import Image

from jbrain.agent.agents import AGENTS
from jbrain.agent.drawtools import (
    MAX_CAPTION_CHARS,
    NO_RENDERER,
    UNQUALIFIED,
    build_canvas_handlers,
)
from jbrain.agent.htmltools import (
    DEFAULT_PAD,
    DEFAULT_WIDTH,
    MAX_PAD,
    MAX_WIDTH,
    MIN_CONTENT_WIDTH,
    MIN_WIDTH,
    PROVENANCE_HTML,
    RENDER_SCALE,
    inline_image_refs,
)
from jbrain.agent.loop import AgentLoop, FigureGate, ToolCallBudget, ToolContext, ToolOutput
from jbrain.agent.toolfile import load_tool
from jbrain.agent.toolregistry import RegisteredTool
from jbrain.db.session import SessionContext
from jbrain.draw.scene import MAX_PAGE_MARKUP_BYTES
from jbrain.htmlrender import HtmlRenderError, Rendered, max_css_height
from jbrain.llm.types import LlmTurn, LlmUsage, ToolCall
from tests.unit.test_agent_loop import make_tool, registry_with, router_with, run
from tests.unit.test_drawtools import _Artifacts, _Blobs, _Row

OWNER = SessionContext(principal_id="owner", principal_kind="owner")


def _png(size: tuple[int, int] = (900, 412)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, (240, 240, 240)).save(buf, format="PNG")
    return buf.getvalue()


class _Html:
    """The sidecar client: records each render, replays a scripted outcome."""

    def __init__(self, *, configured: bool = True, error: str = "", clipped: bool = False):
        self.configured = configured
        self.error = error
        self.calls: list[dict] = []
        self.rendered = Rendered(png=_png(), width=900, height=412, clipped=clipped)

    async def render(self, html: str, **kw: Any) -> Rendered:
        self.calls.append({"html": html, **kw})
        if self.error:
            raise HtmlRenderError(self.error)
        return self.rendered


class _Router:
    def __init__(self, model: str = "qwen4-35b-a3b-v35-gufo", fails: bool = False) -> None:
        self.model = model
        self.fails = fails
        self.calls: list[dict] = []

    async def effective_spec(self, task: str, strength: str | None = None, spec_override=None):
        if self.fails:
            raise RuntimeError("router down")
        return "local", self.model

    async def supports_vision(self, task: str, spec_override: str | None = None) -> bool:
        return True

    async def complete(self, task: str, **kw: Any):
        self.calls.append({"task": task, **kw})
        return type("R", (), {"text": "It reads cleanly; nothing is cut off."})()


@dataclass
class _Ctx:
    session: SessionContext = OWNER
    agent_session_id: str | None = "sess-1"
    model_override: str | None = None
    on_box: bool = False
    canvas_call_budget: ToolCallBudget | None = None
    canvas_look_budget: ToolCallBudget | None = None
    canvas_show_budget: ToolCallBudget | None = None
    figure_gate: FigureGate = field(default_factory=FigureGate)
    can_see_images: bool = False
    depth: int = 0
    helper: Any = None
    tree: Any = None


def _ctx(**kw: Any) -> ToolContext:
    return _Ctx(**kw)  # type: ignore[return-value]


def _build(monkeypatch: pytest.MonkeyPatch, *, html: _Html | None = None, router=None):
    renderer = html or _Html()
    persisted: list[dict] = []

    async def _persist(maker, ctx, blobs, repo, *, data, provenance, model, prompt, **_kw):
        persisted.append({"data": data, "provenance": provenance, "model": model})
        return _Row(id="img1", provenance=provenance, width=1800, height=824)

    async def _resolve(*a: Any, **kw: Any):
        return (_png((640, 480)), "sha")

    monkeypatch.setattr("jbrain.agent.drawtools.persist_chat_image", _persist)
    monkeypatch.setattr("jbrain.agent.drawtools.chat_image_view", lambda row: None)
    monkeypatch.setattr("jbrain.agent.drawtools.resolve_source", _resolve)
    handlers = build_canvas_handlers(
        *cast(Any, (None, _Blobs(), _Artifacts(), None, None, router or _Router(), renderer))
    )
    return handlers["canvas"], renderer, persisted


def _card(markup: str = "<p>hello</p>") -> dict:
    return {"op": "html", "html": markup}


@pytest.mark.asyncio
async def test_a_child_with_no_crew_places_no_picture_by_id_but_renders_plain_markup(
    monkeypatch,
) -> None:
    """A picture id reaches the owner's whole library, so a child outside a crew reaches none
    (BUILDER_AGENTS_PLAN.md §4.3), and markup without one renders as ever."""
    canvas, renderer, _p = _build(monkeypatch)
    out = await canvas(
        {
            "ops": [_card('<img src="jbrain-image:0f0e0d0c-0b0a-4909-8807-060504030201">')],
            "show": True,
        },
        _ctx(depth=1),
    )
    assert "yours to use" in out and not renderer.calls
    out = await canvas({"ops": [_card()], "show": True}, _ctx(depth=1))
    assert "image_id img1" in out and len(renderer.calls) == 1


# --- a page renders as the old render_html page did ---------------------------


@pytest.mark.asyncio
async def test_a_flowing_page_renders_opaque_at_2x_and_measured(monkeypatch) -> None:
    canvas, renderer, persisted = _build(monkeypatch)
    out = await canvas({"ops": [_card()], "show": True, "caption": "stats"}, _ctx())
    call = renderer.calls[0]
    assert call["width"] == DEFAULT_WIDTH and call["height"] is None
    assert call["scale"] == RENDER_SCALE and call["transparent"] is False
    assert call["pad"] == DEFAULT_PAD and call["theme"] == "dark"
    # Each component is its own shadow root, so one block's CSS never leaks into another.
    assert 'shadowrootmode="open"' in call["html"] and "<p>hello</p>" in call["html"]
    assert persisted[0]["provenance"] == PROVENANCE_HTML
    assert isinstance(out, ToolOutput) and "image_id img1" in out


@pytest.mark.asyncio
async def test_the_result_names_the_css_page_behind_the_2x_pixels(monkeypatch) -> None:
    canvas, _r, _p = _build(monkeypatch)
    out = await canvas({"ops": [_card()], "show": True}, _ctx())
    assert "1800x824 px: your 900x412 CSS page at 2x" in out


@pytest.mark.asyncio
async def test_a_fixed_page_places_components_edge_to_edge(monkeypatch) -> None:
    canvas, renderer, _p = _build(monkeypatch)
    out = await canvas(
        {
            "width": 1200,
            "height": 900,
            "ops": [{"op": "html", "x": 0, "y": 0, "w": 600, "h": 300, "html": "<b>a</b>"}],
            "show": True,
        },
        _ctx(),
    )
    call = renderer.calls[0]
    assert (call["width"], call["height"], call["pad"]) == (1200, 900, 0)
    assert "1200x900 page" in out and "content box" in out


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("given", "expected"),
    [({}, DEFAULT_WIDTH), ({"width": 10}, MIN_WIDTH), ({"width": 99999}, MAX_WIDTH)],
)
async def test_width_is_clamped_not_refused(monkeypatch, given: dict, expected: int) -> None:
    canvas, renderer, _p = _build(monkeypatch)
    await canvas({**given, "ops": [_card()], "show": True}, _ctx())
    assert renderer.calls[0]["width"] == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("given", [0, -5, "tall", None])
async def test_a_zero_or_junk_height_means_a_flowing_page(monkeypatch, given) -> None:
    canvas, renderer, _p = _build(monkeypatch)
    await canvas({"height": given, "ops": [_card()], "show": True}, _ctx())
    assert renderer.calls[0]["height"] is None


@pytest.mark.asyncio
async def test_a_page_too_tall_for_the_caps_is_refused_free(monkeypatch) -> None:
    canvas, renderer, _p = _build(monkeypatch)
    limit = max_css_height(DEFAULT_WIDTH, RENDER_SCALE)
    budget = ToolCallBudget(limit=12)
    out = await canvas({"height": limit + 1, "ops": [_card()]}, _ctx(canvas_call_budget=budget))
    assert f"at most {limit}px tall" in out
    assert renderer.calls == [] and budget.used == 0


@pytest.mark.asyncio
async def test_the_gutter_cannot_eat_the_whole_card(monkeypatch) -> None:
    canvas, renderer, _p = _build(monkeypatch)
    await canvas({"width": MIN_WIDTH, "pad": MAX_PAD, "ops": [_card()], "show": True}, _ctx())
    assert renderer.calls[0]["pad"] == (MIN_WIDTH - MIN_CONTENT_WIDTH) // 2


@pytest.mark.asyncio
async def test_an_unknown_theme_names_the_valid_ones(monkeypatch) -> None:
    canvas, renderer, _p = _build(monkeypatch)
    out = await canvas({"theme": "neon", "ops": [_card()]}, _ctx())
    assert "dark" in out and "light" in out and renderer.calls == []


@pytest.mark.asyncio
async def test_a_light_page_renders_light(monkeypatch) -> None:
    canvas, renderer, _p = _build(monkeypatch)
    await canvas({"theme": "light", "ops": [_card()], "show": True}, _ctx())
    assert renderer.calls[0]["theme"] == "light"


# --- refusals and failures ----------------------------------------------------


@pytest.mark.asyncio
async def test_no_renderer_is_a_free_refusal(monkeypatch) -> None:
    canvas, _r, _p = _build(monkeypatch, html=_Html(configured=False))
    budget = ToolCallBudget(limit=12)
    out = await canvas({"ops": [_card()]}, _ctx(canvas_call_budget=budget))
    assert out == NO_RENDERER and budget.used == 0


@pytest.mark.asyncio
async def test_an_unqualified_model_gets_pages_but_not_photos(monkeypatch) -> None:
    canvas, renderer, persisted = _build(monkeypatch, router=_Router(model="gemma-x"))
    assert await canvas({"on_attachment_id": "att-1"}, _ctx()) == UNQUALIFIED
    out = await canvas({"ops": [_card()], "show": True}, _ctx())
    assert persisted and "image_id img1" in out


@pytest.mark.asyncio
async def test_a_router_failure_closes_the_gate(monkeypatch) -> None:
    canvas, _r, _p = _build(monkeypatch, router=_Router(fails=True))
    ctx = _ctx()
    assert await canvas({"on_attachment_id": "att-1"}, ctx) == UNQUALIFIED
    assert ctx.figure_gate.qualified is False


@pytest.mark.asyncio
async def test_an_unqualified_model_draws_no_shape_marks_on_a_page(monkeypatch) -> None:
    canvas, _r, _p = _build(monkeypatch, router=_Router(model="gemma-x"))
    out = await canvas(
        {"height": 600, "ops": [{"op": "rect", "x": 1, "y": 1, "w": 9, "h": 9}]}, _ctx()
    )
    assert "skipped" in out


@pytest.mark.asyncio
async def test_a_render_failure_keeps_the_page_and_says_so(monkeypatch) -> None:
    canvas, _r, persisted = _build(monkeypatch, html=_Html(error="chromium crashed"))
    out = await canvas({"ops": [_card()], "show": True}, _ctx())
    assert "didn't render: chromium crashed" in out and persisted == []
    assert "Nothing has been shown" in out


@pytest.mark.asyncio
async def test_clipped_content_is_reported_not_swallowed(monkeypatch) -> None:
    canvas, _r, _p = _build(monkeypatch, html=_Html(clipped=True))
    out = await canvas({"ops": [_card()], "show": True}, _ctx())
    assert "bottom was cut off" in out


@pytest.mark.asyncio
async def test_markup_over_the_page_cap_is_skipped_before_rendering(monkeypatch) -> None:
    canvas, renderer, _p = _build(monkeypatch)
    out = await canvas({"ops": [_card("x" * (MAX_PAGE_MARKUP_BYTES + 1))], "show": True}, _ctx())
    assert "keep it under" in out and renderer.calls == []


@pytest.mark.asyncio
async def test_a_flowing_page_refuses_norm1000(monkeypatch) -> None:
    canvas, _r, _p = _build(monkeypatch)
    out = await canvas({"units": "norm1000", "ops": [_card()]}, _ctx())
    assert "give the page a height" in out


@pytest.mark.asyncio
async def test_an_empty_page_is_not_rendered(monkeypatch) -> None:
    canvas, renderer, _p = _build(monkeypatch)
    await canvas({"ops": []}, _ctx(can_see_images=True))
    assert renderer.calls == []


# --- seeing the page ----------------------------------------------------------


@pytest.mark.asyncio
async def test_a_seeing_model_gets_the_page_itself(monkeypatch) -> None:
    router = _Router()
    canvas, _r, _p = _build(monkeypatch, router=router)
    out = await canvas({"ops": [_card()], "look": "cut off?"}, _ctx(can_see_images=True))
    assert isinstance(out, ToolOutput) and len(out.images) == 1
    assert router.calls == []


@pytest.mark.asyncio
async def test_a_blind_model_still_gets_a_look(monkeypatch) -> None:
    router = _Router()
    canvas, _r, _p = _build(monkeypatch, router=router)
    budget = ToolCallBudget(limit=6)
    out = await canvas({"ops": [_card()], "look": "cut off?"}, _ctx(canvas_look_budget=budget))
    assert "It reads cleanly" in out and len(router.calls) == 1 and budget.used == 1


@pytest.mark.asyncio
async def test_edits_re_render_the_same_page(monkeypatch) -> None:
    canvas, renderer, _p = _build(monkeypatch)
    first = await canvas({"ops": [{"op": "html", "html": "<h1>Q3</h1>"}]}, _ctx())
    canvas_id = first.split()[1]
    await canvas(
        {
            "canvas_id": canvas_id,
            "ops": [{"op": "edit", "id": "e1", "find": "Q3", "replace": "Q4"}],
            "show": True,
        },
        _ctx(),
    )
    assert "<h1>Q4</h1>" in renderer.calls[-1]["html"]


# --- jbrain-image: inlining (shared by pages and photo blocks) ------------------

_IMG_A = "0a1b2c3d-0000-4000-8000-00000000000a"
_IMG_B = "0a1b2c3d-0000-4000-8000-00000000000b"


def _picture(size: tuple[int, int], mode: str = "RGB", alpha: int = 128) -> bytes:
    out = io.BytesIO()
    color = (200, 80, 40, alpha) if mode == "RGBA" else (200, 80, 40)
    Image.new(mode, size, color).save(out, format="PNG")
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


class _ImgBlobs:
    def __init__(self, data: dict[str, bytes]) -> None:
        self.data = data

    async def get(self, sha: str) -> bytes:
        if sha not in self.data:
            raise FileNotFoundError(sha)
        return self.data[sha]


@pytest.fixture
def scopes(monkeypatch: pytest.MonkeyPatch) -> list[SessionContext]:
    seen: list[SessionContext] = []

    @asynccontextmanager
    async def _scoped(maker, ctx):
        seen.append(ctx)
        yield None

    monkeypatch.setattr("jbrain.agent.htmltools.scoped_session", _scoped)
    return seen


async def _inline(html: str, images: _Images, blobs: _ImgBlobs, attachments: Any = None):
    return await inline_image_refs(
        html,
        OWNER,
        maker=cast(Any, None),
        images=cast(Any, images),
        blobs=cast(Any, blobs),
        attachments=attachments,
        agent_session_id="sess-1",
    )


def _decoded(uri: str):
    head, b64 = uri.split(",", 1)
    return head, Image.open(io.BytesIO(base64.b64decode(b64)))


@pytest.mark.asyncio
async def test_inlines_a_generated_image_as_a_bounded_jpeg(scopes) -> None:
    images = _Images({_IMG_A: "sha-a"})
    ref = f"jbrain-image:{_IMG_A}"
    out = await _inline(
        f'<div style="background:url({ref})"><img src="{ref}"></div>',
        images,
        _ImgBlobs({"sha-a": _picture((2048, 1024))}),
    )
    assert not out.error and "jbrain-image:" not in out.html
    uris = re.findall(r"data:[^\")]+", out.html)
    assert len(uris) == 2 and uris[0] == uris[1]
    head, img = _decoded(uris[0])
    # The long side is capped, so a few pictures fit the sidecar's request cap.
    assert head == "data:image/jpeg;base64" and img.size == (1600, 800)
    # One lookup per distinct id, under the caller's own (RLS) session context.
    assert images.asked == [_IMG_A] and scopes[0].principal_kind == "owner"


@pytest.mark.asyncio
async def test_a_cutout_keeps_its_transparency(scopes) -> None:
    out = await _inline(
        f'<img src="jbrain-image:{_IMG_A}">',
        _Images({_IMG_A: "a"}),
        _ImgBlobs({"a": _picture((300, 200), "RGBA")}),
    )
    head, img = _decoded(out.html.split('"')[1])
    assert head == "data:image/webp;base64" and img.mode == "RGBA" and img.size == (300, 200)


@pytest.mark.asyncio
async def test_an_opaque_rgba_picture_is_sent_as_jpeg(scopes) -> None:
    # A screenshot-style RGBA with nothing see-through would be megabytes as lossless.
    out = await _inline(
        f'<img src="jbrain-image:{_IMG_A}">',
        _Images({_IMG_A: "a"}),
        _ImgBlobs({"a": _picture((300, 200), "RGBA", alpha=255)}),
    )
    assert _decoded(out.html.split('"')[1])[0] == "data:image/jpeg;base64"


@pytest.mark.asyncio
async def test_repeated_pictures_count_against_the_request_cap(scopes) -> None:
    # Noise does not compress, so one inlined copy is large and many copies overflow.
    buf = io.BytesIO()
    Image.frombytes("RGB", (1600, 1600), os.urandom(1600 * 1600 * 3)).save(buf, format="PNG")
    html = "".join(f'<img src="jbrain-image:{_IMG_A}">' for _ in range(40))
    out = await _inline(html, _Images({_IMG_A: "a"}), _ImgBlobs({"a": buf.getvalue()}))
    assert "too large to inline" in out.error


@pytest.mark.asyncio
async def test_an_unknown_image_id_is_a_clean_miss(scopes) -> None:
    out = await _inline(f'<img src="jbrain-image:{_IMG_B}">', _Images({}), _ImgBlobs({}))
    assert f"No image {_IMG_B}" in out.error and "attached" in out.error


@pytest.mark.asyncio
async def test_an_owner_photo_goes_in_by_its_attachment_id(scopes, monkeypatch) -> None:
    asked: list[dict] = []

    async def _resolve(image_id, attachment_id, **kw):
        asked.append({"image_id": image_id, "attachment_id": attachment_id, **kw})
        return (_picture((400, 300)), "sha") if attachment_id == _IMG_B else "No attached image"

    monkeypatch.setattr("jbrain.agent.htmltools.resolve_source", _resolve)
    attachments = object()
    out = await _inline(
        f'<img src="jbrain-image:{_IMG_B}">', _Images({}), _ImgBlobs({}), attachments
    )
    assert not out.error and "jbrain-image:" not in out.html
    assert asked[0]["image_id"] == "" and asked[0]["attachment_id"] == _IMG_B
    assert asked[0]["attachments"] is attachments
    miss = await _inline(
        f'<img src="jbrain-image:{_IMG_A}">', _Images({}), _ImgBlobs({}), attachments
    )
    assert f"No image {_IMG_A}" in miss.error


@pytest.mark.asyncio
async def test_a_missing_or_undecodable_blob_is_a_clean_miss(scopes) -> None:
    images = _Images({_IMG_A: "gone", _IMG_B: "junk"})
    for image_id in (_IMG_A, _IMG_B):
        out = await _inline(
            f'<img src="jbrain-image:{image_id}">', images, _ImgBlobs({"junk": b"not an image"})
        )
        assert "no longer readable" in out.error


@pytest.mark.asyncio
async def test_caps_the_pictures_in_one_page(scopes) -> None:
    ids = [f"0a1b2c3d-0000-4000-8000-00000000000{n}" for n in range(5)]
    images = _Images(dict.fromkeys(ids, "a"))
    html = "".join(f'<img src="jbrain-image:{i}">' for i in ids)
    out = await _inline(html, images, _ImgBlobs({"a": _picture((8, 8))}))
    assert "At most 4" in out.error and images.asked == []


@pytest.mark.asyncio
async def test_a_non_uuid_reference_is_left_alone(scopes) -> None:
    # A guess like `jbrain-image:latest` never reaches the database as a bad uuid.
    images = _Images({})
    out = await _inline('<img src="jbrain-image:latest">', images, _ImgBlobs({}))
    assert images.asked == [] and out.html == '<img src="jbrain-image:latest">'


@pytest.mark.asyncio
async def test_a_rotated_photo_is_inlined_upright(scopes) -> None:
    # A phone photo stored 300x200 with EXIF orientation 6 (rotate 90) shows 200x300.
    exif = Image.Exif()
    exif[0x0112] = 6
    buf = io.BytesIO()
    Image.new("RGB", (300, 200), (1, 2, 3)).save(buf, format="JPEG", exif=exif)
    out = await _inline(
        f'<img src="jbrain-image:{_IMG_A}">',
        _Images({_IMG_A: "a"}),
        _ImgBlobs({"a": buf.getvalue()}),
    )
    assert _decoded(out.html.split('"')[1])[1].size == (200, 300)


@pytest.mark.asyncio
async def test_a_page_with_an_unresolvable_picture_does_not_render(monkeypatch) -> None:
    canvas, renderer, persisted = _build(monkeypatch)

    async def _miss(html, ctx, **kw):
        from jbrain.agent.htmltools import InlinedHtml

        return InlinedHtml(html, f"No image {_IMG_A}.")

    monkeypatch.setattr("jbrain.agent.drawtools.inline_image_refs", _miss)
    out = await canvas({"ops": [_card(f'<img src="jbrain-image:{_IMG_A}">')], "show": True}, _ctx())
    assert f"No image {_IMG_A}" in out and renderer.calls == [] and persisted == []


# --- retirement ---------------------------------------------------------------


def test_the_merged_tool_is_smaller_than_the_three_it_replaced() -> None:
    """FIGURE_TOOL_PLAN §6: canvas + render_html + show_canvas were about 17 KB on the
    wire for a qualified model; the one tool must come in under that (11,361 at F2)."""
    tools = Path(__file__).parents[2] / "src" / "jbrain" / "agent" / "tools"
    wire = RegisteredTool(load_tool(tools / "canvas.tool"), cast(Any, None)).as_llm_tool()
    size = len(json.dumps([wire.name, wire.description, wire.input_schema]))
    assert size < 17_000


def test_jerv_no_longer_offers_the_old_figure_tools() -> None:
    tools = set(AGENTS["jerv"].tools or ()) | set(AGENTS["jerv"].extra_tools)
    assert "canvas" in tools and not tools & {"render_html", "show_canvas"}


@pytest.mark.asyncio
async def test_a_replayed_render_html_call_costs_one_refused_round() -> None:
    """A local model replaying an old chat may try `render_html` again: the loop's own
    allowlist refuses it like any unoffered name, and the turn goes on to `canvas`."""

    async def canvas(arguments: dict, ctx: ToolContext) -> str:
        return "canvas cv1 · page"

    turns = [
        LlmTurn(
            "", (ToolCall("c1", "render_html", {"html": "<p>x</p>"}),), "tool_use", LlmUsage(1, 1)
        ),
        LlmTurn("", (ToolCall("c2", "canvas", {"ops": []}),), "tool_use", LlmUsage(1, 1)),
        LlmTurn("done", (), "end_turn", LlmUsage(1, 1)),
    ]
    router, fake = router_with(turns)
    result = await run(AgentLoop(router, registry_with(make_tool("canvas", canvas))))
    assert result.text == "done"
    refused = fake.converse_calls[1]["messages"][-1].results[0]
    assert refused.is_error and "tool not available: render_html" in refused.content
    ran = fake.converse_calls[2]["messages"][-1].results[0]
    assert not ran.is_error and "canvas cv1" in ran.content


# --- review fixes ---------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_show_past_the_call_cap_still_reaches_the_owner(monkeypatch) -> None:
    canvas, _r, persisted = _build(monkeypatch)
    ctx = _ctx(canvas_call_budget=ToolCallBudget(limit=1))
    first = await canvas({"ops": [_card()]}, ctx)
    canvas_id = first.split()[1]
    capped = await canvas({"canvas_id": canvas_id, "ops": [_card()]}, ctx)
    assert "that is the cap" in capped and canvas_id in capped
    shown = await canvas({"canvas_id": canvas_id, "show": True}, ctx)
    assert isinstance(shown, ToolOutput) and persisted


@pytest.mark.asyncio
async def test_a_padded_fixed_page_tells_a_seeing_model_about_its_gutter(monkeypatch) -> None:
    canvas, _r, _p = _build(monkeypatch)
    placed = {**_card(), "x": 0, "y": 0, "w": 200, "h": 100}
    out = await canvas({"height": 600, "pad": 20, "ops": [placed]}, _ctx(can_see_images=True))
    assert "20px gutter" in out and "860x560 box" in out


@pytest.mark.asyncio
async def test_continuing_a_photo_after_a_switch_says_why_it_is_refused(monkeypatch) -> None:
    router = _Router()
    canvas, _r, _p = _build(monkeypatch, router=router)
    first = await canvas({"on_attachment_id": "att-1"}, _ctx())
    canvas_id = first.split()[1]
    router.model = "gemma-x"  # the next turn is served by a model with no measured base
    out = await canvas(
        {"canvas_id": canvas_id, "ops": [{"op": "rect", "x": 1, "y": 1, "w": 9, "h": 9}]},
        _ctx(),
    )
    assert "drawn on a photo" in out and "Start a page" in out


@pytest.mark.asyncio
async def test_a_failed_show_reports_the_render_error_once(monkeypatch) -> None:
    canvas, _r, _p = _build(monkeypatch, html=_Html(error="chromium crashed"))
    out = await canvas({"ops": [_card()], "show": True}, _ctx())
    assert out.count("chromium crashed") == 1


@pytest.mark.asyncio
async def test_a_clipped_page_is_reported_without_a_show(monkeypatch) -> None:
    canvas, _r, _p = _build(monkeypatch, html=_Html(clipped=True))
    out = await canvas({"ops": [_card()]}, _ctx(can_see_images=True))
    assert "bottom was cut off" in out


@pytest.mark.asyncio
async def test_a_caption_is_capped(monkeypatch) -> None:
    canvas, _r, _p = _build(monkeypatch)
    seen: list[str] = []

    async def _persist(maker, ctx, blobs, repo, *, data, provenance, model, prompt, **_kw):
        seen.append(prompt)
        return _Row(id="img1", width=1800, height=824)

    monkeypatch.setattr("jbrain.agent.drawtools.persist_chat_image", _persist)
    await canvas({"ops": [_card()], "show": True, "caption": "x" * 5000}, _ctx())
    assert len(seen[0]) == MAX_CAPTION_CHARS


@pytest.mark.asyncio
async def test_a_full_attachment_id_from_another_chat_is_not_in_this_chat() -> None:
    """A full id is looked up owner-wide (the prefix lookup is chat-bound already), so a
    figure could inline another chat's photo by its UUID; the chat is checked too."""
    from jbrain.agent.chat_images import resolve_source

    @dataclass
    class _Info:
        session_id: str | None
        id: str = "a1"
        sha256: str = "sha"

    class _Attachments:
        async def session_read_context(self, ctx, session_id):
            return ctx

        async def get(self, ctx, attachment_id):
            return _Info(session_id="other-chat")

    async def resolve(session_id: str):
        return await resolve_source(
            "",
            _IMG_A,
            session_ctx=OWNER,
            agent_session_id=session_id,
            blobs=cast(Any, _ImgBlobs({"sha": b"x"})),
            repo=cast(Any, None),
            attachments=cast(Any, _Attachments()),
            maker=cast(Any, None),
        )

    assert await resolve("sess-1") == "No attached image with that id is in this chat."
    assert await resolve("other-chat") == (b"x", "sha")


# --- show once, when it is right (live: six cards of one figure, 2026-12-14) ------

_PLACED = {"op": "html", "x": 0, "y": 0, "w": 400, "h": 200, "html": "<p>stats</p>"}


@pytest.mark.asyncio
async def test_a_seeing_model_s_show_with_unchecked_changes_is_held(monkeypatch) -> None:
    canvas, _r, persisted = _build(monkeypatch)
    ctx = _ctx(can_see_images=True)
    out = await canvas({"height": 600, "ops": [_PLACED], "show": True}, ctx)
    assert persisted == [] and "Not shown yet" in out and "no ops" in out
    assert "Nothing has been shown" not in out  # one instruction, not two
    canvas_id = out.split()[1]
    shown = await canvas({"canvas_id": canvas_id, "show": True}, ctx)
    assert isinstance(shown, ToolOutput) and len(persisted) == 1


@pytest.mark.asyncio
async def test_a_flowing_card_and_a_blind_model_still_show_in_one_call(monkeypatch) -> None:
    canvas, _r, persisted = _build(monkeypatch)
    await canvas({"ops": [_card()], "show": True}, _ctx(can_see_images=True))
    await canvas({"height": 600, "ops": [_PLACED], "show": True}, _ctx())
    assert len(persisted) == 2


@pytest.mark.asyncio
async def test_one_figure_posts_at_most_two_cards_a_turn(monkeypatch) -> None:
    canvas, _r, persisted = _build(monkeypatch)
    ctx = _ctx(can_see_images=True)
    first = await canvas({"height": 600, "ops": [_PLACED]}, ctx)
    canvas_id = first.split()[1]
    outs = [await canvas({"canvas_id": canvas_id, "show": True}, ctx) for _ in range(3)]
    assert len(persisted) == 2 and "shown 2 times this turn" in outs[-1]
    # A new turn starts a new count.
    again = await canvas({"canvas_id": canvas_id, "show": True}, _ctx(can_see_images=True))
    assert isinstance(again, ToolOutput) and len(persisted) == 3


@pytest.mark.asyncio
async def test_a_shown_figure_is_never_nudged_to_show_again(monkeypatch) -> None:
    canvas, _r, _p = _build(monkeypatch)
    ctx = _ctx(can_see_images=True)
    first = await canvas({"height": 600, "ops": [_PLACED]}, ctx)
    canvas_id = first.split()[1]
    await canvas({"canvas_id": canvas_id, "show": True}, ctx)
    edited = await canvas(
        {"canvas_id": canvas_id, "ops": [{"op": "move", "id": "e1", "dx": 5}]}, ctx
    )
    assert "Nothing has been shown" not in edited and "already has" in edited
    await canvas({"canvas_id": canvas_id, "show": True}, ctx)
    capped = await canvas({"canvas_id": canvas_id, "show": True}, ctx)
    assert "shown 2 times" in capped and "Nothing has been shown" not in capped


@pytest.mark.asyncio
async def test_a_photo_figure_s_show_with_changes_is_held_too(monkeypatch) -> None:
    canvas, _r, persisted = _build(monkeypatch)
    out = await canvas(
        {
            "on_attachment_id": "att-1",
            "ops": [{"op": "rect", "x": 1, "y": 1, "w": 9, "h": 9}],
            "show": True,
        },
        _ctx(can_see_images=True),
    )
    assert persisted == [] and "Not shown yet" in out


@pytest.mark.asyncio
async def test_a_show_whose_ops_all_failed_is_not_held(monkeypatch) -> None:
    canvas, _r, persisted = _build(monkeypatch)
    ctx = _ctx(can_see_images=True)
    first = await canvas({"height": 600, "ops": [_PLACED]}, ctx)
    canvas_id = first.split()[1]
    out = await canvas(
        {"canvas_id": canvas_id, "ops": [{"op": "resize", "w": 10}], "show": True}, ctx
    )
    assert "Not shown yet" not in out and len(persisted) == 1


@pytest.mark.asyncio
async def test_a_look_box_in_the_gutter_reads_as_the_content_box_corner(monkeypatch) -> None:
    # The read covers the whole page, gutter included; a box there restated as a negative
    # position only bought a clamp note on the next op.
    class _Boxing:
        async def effective_spec(self, task: str, strength=None, spec_override=None):
            return "local", "qwen4-35b-a3b-v35-gufo"

        async def complete(self, task: str, **kw: Any) -> Any:
            return type("R", (), {"text": '[{"bbox_2d": [0, 0, 500, 500], "label": "title"}]'})()

    canvas, _r, _p = _build(monkeypatch, router=_Boxing())
    placed = {**_card(), "x": 0, "y": 0, "w": 200, "h": 100}
    out = await canvas(
        {"height": 900, "width": 1200, "pad": 20, "ops": [placed], "look": "where is it?"},
        _ctx(canvas_look_budget=ToolCallBudget(limit=6)),
    )
    assert "title x=0 y=0 w=600 h=450" in out


class _Widgets:
    """The widget repo's two calls the big view makes: the chat's narrowed context, then the
    write, which finds the widget or doesn't."""

    def __init__(self, names: set[str]) -> None:
        self.names = names
        self.set: list[tuple[str, str, str]] = []

    async def chat(self, ctx: Any, session_id: str) -> tuple[Any, str]:
        return ctx, "general"

    async def set_big_view(self, ctx: Any, session_id: str, name: str, image_id: str) -> bool:
        if name not in self.names:
            return False
        self.set.append((session_id, name, image_id))
        return True


def _build_with(monkeypatch: pytest.MonkeyPatch, widgets: _Widgets):
    canvas, _r, _p = _build(monkeypatch)
    handlers = build_canvas_handlers(
        *cast(Any, (None, _Blobs(), _Artifacts(), None, None, _Router(), _Html(), widgets))
    )
    return handlers["canvas"]


@pytest.mark.asyncio
async def test_a_shown_figure_naming_its_widget_becomes_the_cards_big_view(monkeypatch) -> None:
    widgets = _Widgets({"stock-prices"})
    canvas = _build_with(monkeypatch, widgets)
    out = await canvas({"ops": [_card()], "show": True, "widget": "stock-prices"}, _ctx())
    assert widgets.set == [("sess-1", "stock-prices", "img1")]
    assert "opens this figure as its big view" in out


@pytest.mark.asyncio
async def test_a_figure_is_no_big_view_unless_shown_and_its_widget_is_here(monkeypatch) -> None:
    widgets = _Widgets({"stock-prices"})
    canvas = _build_with(monkeypatch, widgets)
    out = await canvas({"ops": [_card()], "widget": "stock-prices"}, _ctx())
    assert widgets.set == [] and "only once it is shown" in out
    out = await canvas({"ops": [_card()], "show": True, "widget": "weather"}, _ctx())
    assert widgets.set == [] and "No widget 'weather'" in out
