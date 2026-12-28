"""The canvas tool handlers (jbrain.agent.drawtools) — AGENT_CANVAS_PLAN W2/W3.

Collaborators are faked (no DB, no LLM, no sidecar) so these test the handler's own
contract: what the model is told, what is persisted, and that the engine ceilings hold
regardless of what the model does.
"""

from __future__ import annotations

import io
import json
import uuid
from dataclasses import dataclass, field
from typing import Any, cast

import pytest
from PIL import Image

from jbrain.agent.chat_images import VISION_READ_MAX_TOKENS, CrewReach
from jbrain.agent.crew import HelperCrew, HelperLink
from jbrain.agent.drawtools import (
    ARTIFACT_KIND,
    CALL_BUDGET,
    LOOK_BUDGET,
    PROVENANCE_CANVAS,
    build_canvas_handlers,
)
from jbrain.agent.htmltools import InlinedHtml
from jbrain.agent.loop import (
    CANVAS_SHOW_BUDGET,
    FigureGate,
    ToolCallBudget,
    ToolContext,
    ToolOutput,
)
from jbrain.agent.tree import TreeState
from jbrain.db.session import SessionContext

# --- fakes ------------------------------------------------------------------


class _Blobs:
    def __init__(self) -> None:
        self.data: dict[str, bytes] = {}

    async def put(self, data: bytes) -> str:
        sha = f"sha{len(self.data)}_{len(data)}"
        self.data[sha] = data
        return sha

    async def get(self, sha: str) -> bytes:
        return self.data[sha]


@dataclass
class _Artifact:
    id: str
    kind: str
    source_url: str
    title: str
    sha256: str


class _Artifacts:
    def __init__(self) -> None:
        self.rows: list[_Artifact] = []
        self.writes = 0

    async def session_context(self, ctx, session_id):
        return SessionContext(principal_id="owner", principal_kind="owner"), "general"

    async def list_for_session(self, ctx, session_id, *, limit, kinds=None, exclude_kinds=None):
        rows = [r for r in reversed(self.rows) if kinds is None or r.kind in kinds]
        return [r for r in rows if not exclude_kinds or r.kind not in exclude_kinds]

    async def find_by_source(self, ctx, session_id, source_url):
        return next((r for r in self.rows if r.source_url == source_url), None)

    async def remember(self, ctx, session_id, **kw):
        self.writes += 1
        # Upsert on source_url, the real repo's semantics — a canvas has ONE row.
        for row in self.rows:
            if row.source_url == kw["source_url"]:
                row.sha256 = kw["sha256"]
                row.title = kw["title"]
                return row
        row = _Artifact(
            id=f"a{len(self.rows)}",
            kind=kw["kind"],
            source_url=kw["source_url"],
            title=kw["title"],
            sha256=kw["sha256"],
        )
        self.rows.append(row)
        return row


@dataclass
class _Row:
    id: str = "img1"
    provenance: str = ""
    width: int = 0
    height: int = 0
    kind: str = "generate"
    prompt: str = ""
    model: str = ""
    seed: int = 0
    blob_sha256: str = ""
    source_sha256: str | None = None


class _Images:
    def __init__(self) -> None:
        self.inserted: list[dict] = []


class _Router:
    def __init__(
        self, text: str = "the box is around the heater", model: str = "qwen3.8-flash-next-gufo"
    ) -> None:
        self.text = text
        self.model = model
        self.calls: list[dict] = []

    async def supports_vision(self, task: str, spec_override: str | None = None) -> bool:
        return True

    async def effective_spec(
        self, task: str, strength: str | None = None, spec_override: str | None = None
    ):
        # Mirrors the real router: an override is a "provider:model" selector and the
        # BARE model comes back. A fake that ignored spec_override would have hidden the
        # bug where the selector was used as a table key.
        if spec_override:
            return tuple(spec_override.split(":", 1))  # type: ignore[return-value]
        return "local", self.model

    async def complete(self, task: str, **kw: Any):
        self.calls.append({"task": task, **kw})
        return type("R", (), {"text": self.text})()


class _Html:
    configured = False

    async def render(self, *a: Any, **kw: Any) -> bytes:  # pragma: no cover - not reached
        raise AssertionError("no html blocks in these scenes")


@dataclass
class _Ctx:
    session: SessionContext = field(
        default_factory=lambda: SessionContext(principal_id="owner", principal_kind="owner")
    )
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


def _photo(width: int = 400, height: int = 300) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), (30, 90, 160)).save(buf, format="JPEG", quality=90)
    return buf.getvalue()


def _build(
    monkeypatch: pytest.MonkeyPatch,
    *,
    source: bytes | str | None = None,
    model: str = "qwen3.8-flash-next-gufo",
    router=None,
    html=None,
):
    source = _photo(1024, 768) if source is None else source
    blobs, artifacts, images = _Blobs(), _Artifacts(), _Images()
    persisted: list[dict] = []

    async def _fake_resolve(image_id, attachment_id, **kw):
        if isinstance(source, str):
            return source
        return (source, "sha-src")

    async def _fake_persist(maker, ctx, blobs_, repo, *, data, provenance, model, prompt, **_kw):
        persisted.append({"data": data, "provenance": provenance, "prompt": prompt})
        return _Row(id="img1", provenance=provenance)

    monkeypatch.setattr("jbrain.agent.drawtools.resolve_source", _fake_resolve)
    monkeypatch.setattr("jbrain.agent.drawtools.persist_chat_image", _fake_persist)
    monkeypatch.setattr("jbrain.agent.drawtools.chat_image_view", lambda row: None)

    # The collaborators are fakes on purpose: this suite tests the handler's own
    # contract, not theirs. `cast` at the seam keeps the fakes small (the house pattern
    # — see test_priming.py) rather than forcing each to implement a whole protocol.
    handlers = build_canvas_handlers(
        *cast(
            Any,
            (None, blobs, artifacts, images, None, router or _Router(model=model), html or _Html()),
        )
    )
    return handlers, blobs, artifacts, persisted


def _ctx(**kw) -> ToolContext:
    return _Ctx(**kw)  # type: ignore[return-value]


def _scene_of(blobs: _Blobs, artifacts: _Artifacts) -> dict:
    return json.loads(blobs.data[artifacts.rows[0].sha256])


# --- opening ----------------------------------------------------------------


@pytest.mark.asyncio
async def test_blank_canvas_states_the_coordinate_system(monkeypatch) -> None:
    # The first result IS the usage guide — delivered on a call the model was making
    # anyway, rather than costing a tool slot.
    handlers, _b, _a, _p = _build(monkeypatch)
    out = await handlers["canvas"](
        {"on_attachment_id": "att-1", "ops": [{"op": "text", "x": 5, "y": 20, "text": "hi"}]},
        _ctx(),
    )
    assert "TOP-LEFT" in out and "1024x768" in out


@pytest.mark.asyncio
async def test_canvas_on_a_photo_adopts_its_pixel_frame(monkeypatch) -> None:
    handlers, blobs, artifacts, _p = _build(monkeypatch, source=_photo(640, 480))
    out = await handlers["canvas"]({"on_attachment_id": "att-1"}, _ctx())
    assert "640x480" in out
    scene = _scene_of(blobs, artifacts)
    assert scene["background"] == {
        "kind": "attachment",
        "width": 640,
        "height": 480,
        "ref": "att-1",
    }


@pytest.mark.asyncio
async def test_two_sources_is_refused(monkeypatch) -> None:
    handlers, _b, _a, _p = _build(monkeypatch, source=_photo())
    out = await handlers["canvas"]({"on_attachment_id": "a", "on_image_id": "b"}, _ctx())
    assert "not both" in out


@pytest.mark.asyncio
async def test_an_unresolvable_source_is_a_clean_error(monkeypatch) -> None:
    handlers, _b, artifacts, _p = _build(monkeypatch, source="that attachment isn't an image")
    out = await handlers["canvas"]({"on_attachment_id": "att-1"}, _ctx())
    assert out == "that attachment isn't an image"
    assert artifacts.rows == []  # nothing persisted for a failed open


# --- persistence ------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_scene_upserts_one_row_per_canvas(monkeypatch) -> None:
    handlers, blobs, artifacts, _p = _build(monkeypatch)
    first = await handlers["canvas"](
        {"on_attachment_id": "att-1", "ops": [{"op": "text", "x": 1, "y": 9, "text": "a"}]}, _ctx()
    )
    canvas_id = first.split()[1]
    await handlers["canvas"](
        {"canvas_id": canvas_id, "ops": [{"op": "text", "x": 2, "y": 9, "text": "b"}]}, _ctx()
    )
    assert len(artifacts.rows) == 1  # upsert, not append
    assert artifacts.rows[0].kind == ARTIFACT_KIND
    assert len(_scene_of(blobs, artifacts)["elements"]) == 2


@pytest.mark.asyncio
async def test_an_unknown_canvas_id_lists_what_exists(monkeypatch) -> None:
    handlers, _b, _a, _p = _build(monkeypatch)
    first = await handlers["canvas"](
        {"on_attachment_id": "att-1", "ops": [{"op": "text", "x": 1, "y": 9, "text": "a"}]}, _ctx()
    )
    canvas_id = first.split()[1]
    out = await handlers["canvas"]({"canvas_id": "cvnope"}, _ctx())
    assert "No canvas 'cvnope'" in out and canvas_id in out


@pytest.mark.asyncio
async def test_no_chat_session_is_a_clean_refusal(monkeypatch) -> None:
    handlers, _b, _a, _p = _build(monkeypatch)
    out = await handlers["canvas"](
        {"on_attachment_id": "att-1", "ops": []}, _ctx(agent_session_id=None)
    )
    assert "only exists inside a chat" in out


@pytest.mark.asyncio
async def test_a_childs_canvas_resolves_its_picture_within_its_crews_reach(monkeypatch) -> None:
    """A picture id reaches the owner's whole library, so a crew child's canvas resolves one
    only within its crew's reach (BUILDER_AGENTS_PLAN.md §4.3), and jerv's turn as ever."""
    reaches: list[object] = []

    async def _resolve(image_id, attachment_id, **kw):
        reaches.append(kw["reach"])
        return (_photo(1024, 768), "sha")

    handlers, _b, _a, _p = _build(monkeypatch)
    monkeypatch.setattr("jbrain.agent.drawtools.resolve_source", _resolve)
    tree = TreeState()
    tree.handover.add(f"img:{_PIC}")
    link = HelperLink(HelperCrew(), "c0", None, chat=_CHAT, role="builder")
    await handlers["canvas"](
        {"on_image_id": _PIC, "ops": []}, _ctx(depth=1, helper=link, tree=tree)
    )
    await handlers["canvas"]({"on_image_id": _PIC, "ops": []}, _ctx())
    assert reaches == [CrewReach(chat=uuid.UUID(_CHAT), images=frozenset({uuid.UUID(_PIC)})), None]


# --- the result the model reads --------------------------------------------


@pytest.mark.asyncio
async def test_partial_apply_is_reported_with_the_marks(monkeypatch) -> None:
    handlers, _b, _a, _p = _build(monkeypatch)
    out = await handlers["canvas"](
        {
            "on_attachment_id": "att-1",
            "ops": [
                {"op": "rect", "x": 10, "y": 10, "w": 50, "h": 50},
                {"op": "arrow", "x": 1, "y": 1},  # no endpoint
            ],
        },
        _ctx(),
    )
    assert "applied 1 of 2" in out
    assert "op 2 (arrow) skipped" in out
    assert "e1 rect(10,10 50x50)" in out


@pytest.mark.asyncio
async def test_every_unshown_result_nudges_toward_show(monkeypatch) -> None:
    # Without this the model draws a perfect figure and never shows the owner.
    handlers, _b, _a, _p = _build(monkeypatch)
    out = await handlers["canvas"]({"on_attachment_id": "att-1", "ops": []}, _ctx())
    assert "Nothing has been shown to the owner yet" in out
    assert "show: true" in out


@pytest.mark.asyncio
async def test_ops_must_be_a_list(monkeypatch) -> None:
    handlers, _b, _a, _p = _build(monkeypatch)
    assert "must be a list" in await handlers["canvas"](
        {"on_attachment_id": "att-1", "ops": {"op": "text"}}, _ctx()
    )


# --- look -------------------------------------------------------------------


@pytest.mark.asyncio
async def test_look_runs_a_separate_vision_call_and_returns_prose(monkeypatch) -> None:
    router = _Router("the red box is around the heater")
    handlers, _b, _a, _p = _build(monkeypatch, router=router)
    out = await handlers["canvas"](
        {
            "on_attachment_id": "att-1",
            "ops": [{"op": "rect", "x": 5, "y": 5, "w": 40, "h": 40}],
            "look": "is the box on it?",
        },
        _ctx(canvas_look_budget=ToolCallBudget(limit=LOOK_BUDGET)),
    )
    assert "the red box is around the heater" in out
    assert router.calls[0]["task"] == "agent.vision"
    # The image goes to the VISION model, never back into the agent's own context.
    assert len(router.calls[0]["images"]) == 1


@pytest.mark.asyncio
async def test_look_is_capped_and_says_how_many_are_left(monkeypatch) -> None:
    router = _Router()
    handlers, _b, _a, _p = _build(monkeypatch, router=router)
    budget = ToolCallBudget(limit=2)
    ctx = _ctx(canvas_look_budget=budget)
    first = await handlers["canvas"]({"on_attachment_id": "att-1", "ops": [], "look": "q"}, ctx)
    assert "(1 look(s) left)" in first
    canvas_id = first.split()[1]
    await handlers["canvas"]({"canvas_id": canvas_id, "look": "q"}, ctx)
    third = await handlers["canvas"]({"canvas_id": canvas_id, "look": "q"}, ctx)
    assert "used all your looks" in third
    assert len(router.calls) == 2  # the third never reached the vision model


@pytest.mark.asyncio
async def test_a_vision_failure_does_not_lose_the_drawing(monkeypatch) -> None:
    class _Boom(_Router):
        async def complete(self, task: str, **kw: Any):
            from jbrain.llm.errors import LlmError

            raise LlmError("vision model unreachable")

    handlers, blobs, artifacts, _p = _build(monkeypatch, router=_Boom())
    out = await handlers["canvas"](
        {
            "on_attachment_id": "att-1",
            "ops": [{"op": "rect", "x": 5, "y": 5, "w": 40, "h": 40}],
            "look": "q",
        },
        _ctx(canvas_look_budget=ToolCallBudget(limit=LOOK_BUDGET)),
    )
    assert "Couldn't look at the canvas" in out
    assert len(_scene_of(blobs, artifacts)["elements"]) == 1  # the mark still landed


# --- the call ceiling -------------------------------------------------------


@pytest.mark.asyncio
async def test_the_call_budget_is_enforced_by_the_engine(monkeypatch) -> None:
    # A /chat turn allows 500 steps, so nothing else stops a fiddle loop.
    handlers, _b, _a, _p = _build(monkeypatch)
    budget = ToolCallBudget(limit=2)
    ctx = _ctx(canvas_call_budget=budget)
    await handlers["canvas"]({"on_attachment_id": "att-1", "ops": []}, ctx)
    await handlers["canvas"]({"on_attachment_id": "att-1", "ops": []}, ctx)
    out = await handlers["canvas"]({"on_attachment_id": "att-1", "ops": []}, ctx)
    assert "that is the cap" in out and "show: true" in out and "free" in out


def test_the_shipped_ceilings_match_the_plan() -> None:
    # FIGURE_TOOL_PLAN: one tool now carries what render_html and show_canvas did.
    assert (CALL_BUDGET, LOOK_BUDGET, CANVAS_SHOW_BUDGET) == (12, 6, 6)


# --- show -------------------------------------------------------------------

_RECT = {"op": "rect", "x": 5, "y": 5, "w": 40, "h": 40}


@pytest.mark.asyncio
async def test_show_persists_with_the_canvas_provenance(monkeypatch) -> None:
    handlers, _b, _a, persisted = _build(monkeypatch)
    out = await handlers["canvas"](
        {"on_attachment_id": "att-1", "ops": [_RECT], "show": True, "caption": "the thing"},
        _ctx(),
    )
    assert isinstance(out, ToolOutput)
    assert persisted[0]["provenance"] == PROVENANCE_CANVAS
    assert persisted[0]["data"][:8] == b"\x89PNG\r\n\x1a\n"
    # Stamped provenance keeps canvases out of the owner's image gallery, which filters
    # on provenance IS NULL.
    assert "image_id img1" in out and "do not paste a link" in out
    assert "Nothing has been shown" not in out


@pytest.mark.asyncio
async def test_show_refuses_an_empty_figure_but_keeps_the_call(monkeypatch) -> None:
    handlers, _b, artifacts, persisted = _build(monkeypatch)
    out = await handlers["canvas"]({"on_attachment_id": "att-1", "show": True}, _ctx())
    assert "Not shown: the figure is empty" in out
    assert persisted == [] and len(artifacts.rows) == 1


@pytest.mark.asyncio
async def test_a_show_says_another_show_is_another_card(monkeypatch) -> None:
    # Live, "show it again" read as an invitation: six cards of one figure in one turn.
    handlers, _b, _a, _p = _build(monkeypatch)
    out = await handlers["canvas"]({"on_attachment_id": "att-1", "ops": [_RECT]}, _ctx())
    canvas_id = out.split()[1]
    shown = await handlers["canvas"]({"canvas_id": canvas_id, "show": True}, _ctx())
    assert "Each show posts a new card" in shown and "do not show it again" in shown


@pytest.mark.asyncio
async def test_shows_are_capped_per_turn(monkeypatch) -> None:
    handlers, _b, _a, persisted = _build(monkeypatch)
    ctx = _ctx(canvas_show_budget=ToolCallBudget(limit=1))
    await handlers["canvas"]({"on_attachment_id": "att-1", "ops": [_RECT], "show": True}, ctx)
    out = await handlers["canvas"]({"on_attachment_id": "att-1", "ops": [_RECT], "show": True}, ctx)
    assert "Not shown: you have shown 1 figures" in out and len(persisted) == 1


@pytest.mark.asyncio
async def test_a_string_false_show_does_not_show(monkeypatch) -> None:
    handlers, _b, _a, persisted = _build(monkeypatch)
    await handlers["canvas"]({"on_attachment_id": "att-1", "ops": [_RECT], "show": "false"}, _ctx())
    assert persisted == []


# --- look must answer in THIS canvas's pixels -------------------------------


@pytest.mark.asyncio
async def test_look_restates_boxes_in_canvas_pixels(monkeypatch) -> None:
    # Regression for a bug seen on the live box: the vision model answers in its own
    # normalized 0-1000 base, the agent asked for pixels, and nothing said which it got.
    # The agent read [508, 222, 119, 454] against a 4080x3072 photo, correctly judged it
    # "suspicious", threw it away and eyeballed the photo instead — losing the whole
    # point of aiming. The look now converts before handing the numbers over.
    router = _Router(
        'The bottle is center-left. [{"bbox_2d": [508, 222, 619, 454], "label": "bottle"}]'
    )
    handlers, _b, _a, _p = _build(monkeypatch, source=_photo(4080, 3072), router=router)
    out = await handlers["canvas"](
        {"on_attachment_id": "att-1", "look": "where is the water bottle?"},
        _ctx(canvas_look_budget=ToolCallBudget(limit=LOOK_BUDGET)),
    )
    assert "In THIS figure's PIXELS (4080x3072, the default units)" in out
    # 508/1000*4080 = 2072.6 -> 2073 ; 222/1000*3072 = 682 ; the box is 453x713 px.
    assert "bottle x=2073 y=682 w=453 h=713" in out
    # The same box on the 0-1000 scale, named as such, so neither number is a guess.
    assert 'On the 0-1000 scale (units="norm1000") the same are: bottle x=508 y=222' in out


@pytest.mark.asyncio
async def test_a_long_look_comes_back_whole(monkeypatch) -> None:
    """A proofread of a two-page spread came back cut mid-sentence at 600 characters on every
    look, with nothing saying so (2026-12-23)."""
    answer = "The left column ends mid-sentence. " * 40 + "The footer is fine."
    router = _Router(answer)
    handlers, _b, _a, _p = _build(monkeypatch, source=_photo(), router=router)
    out = await handlers["canvas"](
        {"on_attachment_id": "att-1", "look": "proofread it"},
        _ctx(canvas_look_budget=ToolCallBudget(limit=LOOK_BUDGET)),
    )
    assert "The footer is fine." in out and "was cut" not in out


@pytest.mark.asyncio
async def test_a_look_past_the_cap_says_it_was_cut(monkeypatch) -> None:
    router = _Router("A line about the page. " * 400)
    handlers, _b, _a, _p = _build(monkeypatch, source=_photo(), router=router)
    out = await handlers["canvas"](
        {"on_attachment_id": "att-1", "look": "proofread it"},
        _ctx(canvas_look_budget=ToolCallBudget(limit=LOOK_BUDGET)),
    )
    assert "the rest was cut: ask about one region" in out
    assert "page. [The answer ran past" in out


@pytest.mark.asyncio
async def test_a_look_with_no_boxes_just_answers(monkeypatch) -> None:
    # A yes/no check ("does the box contain it?") has no coordinates to restate, and
    # must not grow a confusing empty conversion line.
    router = _Router("Yes, the red box contains the water heater.")
    handlers, _b, _a, _p = _build(monkeypatch, source=_photo(), router=router)
    out = await handlers["canvas"](
        {"on_attachment_id": "att-1", "look": "does the box contain it?"},
        _ctx(canvas_look_budget=ToolCallBudget(limit=LOOK_BUDGET)),
    )
    assert "Yes, the red box contains" in out
    assert "In THIS figure's PIXELS" not in out


@pytest.mark.asyncio
async def test_an_unqualified_vision_model_says_so_instead_of_passing_raw_numbers(
    monkeypatch,
) -> None:
    # Passing unconverted numbers off as pixels is exactly the failure being fixed.
    class _Unmeasured(_Router):
        async def effective_spec(self, task, strength=None, spec_override=None):
            served = "unmeasured-vl" if task == "agent.vision" else self.model
            return "local", served

    router = _Unmeasured('[{"bbox_2d": [100, 100, 300, 300], "label": "x"}]')
    handlers, _b, _a, _p = _build(monkeypatch, source=_photo(), router=router)
    out = await handlers["canvas"](
        {"on_attachment_id": "att-1", "look": "where is it?"},
        _ctx(canvas_look_budget=ToolCallBudget(limit=LOOK_BUDGET)),
    )
    assert "could not convert those coordinates to pixels" in out
    assert "In THIS figure's PIXELS" not in out


# --- chat pictures inside html blocks -----------------------------------------

_PIC = "0f0e0d0c-0b0a-4909-8807-060504030201"
_CHAT = "11111111-2222-4333-8444-555555555555"


class _RecordingHtml:
    configured = True

    def __init__(self) -> None:
        self.markup: list[str] = []

    async def render(self, html: str, **kw: Any):
        self.markup.append(html)
        buf = io.BytesIO()
        Image.new("RGBA", (kw["width"], kw["height"]), (0, 0, 0, 0)).save(buf, format="PNG")
        return type("R", (), {"png": buf.getvalue()})()


def _fake_inliner(
    monkeypatch: pytest.MonkeyPatch, *, error: str = "", kwargs: list[dict] | None = None
) -> list[str]:
    seen: list[str] = []

    async def inline(html, session_ctx, **kw):
        seen.append(html)
        if kwargs is not None:
            kwargs.append(kw)
        if error:
            return InlinedHtml(html, error)
        return InlinedHtml(html.replace(f"jbrain-image:{_PIC}", "data:image/jpeg;base64,AA=="))

    monkeypatch.setattr("jbrain.agent.drawtools.inline_image_refs", inline)
    return seen


@pytest.mark.asyncio
async def test_an_html_block_places_a_chat_picture(monkeypatch) -> None:
    """A generated picture sits inside a block on a blank sheet: the renderer gets its
    bytes, while the saved scene keeps the short ref (a re-render re-resolves it)."""
    renderer = _RecordingHtml()
    handlers, blobs, artifacts, persisted = _build(monkeypatch, html=renderer)
    calls: list[dict] = []
    _fake_inliner(monkeypatch, kwargs=calls)
    block = f'<img src="jbrain-image:{_PIC}" style="width:100%">'
    first = await handlers["canvas"](
        {
            "on_attachment_id": "att-1",
            "ops": [{"op": "html", "x": 10, "y": 10, "w": 200, "h": 150, "html": block}],
        },
        _ctx(),
    )
    canvas_id = first.split()[1]
    out = await handlers["canvas"]({"canvas_id": canvas_id, "show": True}, _ctx())
    assert "image_id img1" in out and persisted
    assert renderer.markup == ['<img src="data:image/jpeg;base64,AA==" style="width:100%">']
    # The chat's attachments ride along, so an owner's photo resolves in a block too.
    assert {"attachments", "agent_session_id"} <= calls[0].keys()
    assert f"jbrain-image:{_PIC}" in json.dumps(_scene_of(blobs, artifacts))


@pytest.mark.asyncio
async def test_an_unresolvable_picture_drops_only_its_block(monkeypatch) -> None:
    renderer = _RecordingHtml()
    handlers, _b, _a, persisted = _build(monkeypatch, html=renderer)
    _fake_inliner(monkeypatch, error=f"No image {_PIC}.")
    block = f'<img src="jbrain-image:{_PIC}">'
    first = await handlers["canvas"](
        {
            "on_attachment_id": "att-1",
            "ops": [
                {"op": "rect", "x": 5, "y": 5, "w": 40, "h": 40},
                {"op": "html", "x": 60, "y": 10, "w": 200, "h": 150, "html": block},
            ],
        },
        _ctx(),
    )
    canvas_id = first.split()[1]
    out = await handlers["canvas"]({"canvas_id": canvas_id, "show": True}, _ctx())
    # The rest of the figure still draws; the note names the block and the reason.
    assert persisted and renderer.markup == []
    assert "(html) did not render: No image" in out


@pytest.mark.asyncio
async def test_a_look_has_room_for_a_thinking_model(monkeypatch) -> None:
    """Live: Qwen4 asked to box ~20 ornaments thought through the adapter's 4096-token
    default and answered nothing. The look asks for the vision-read budget instead."""
    router = _Router("they are at the top")
    handlers, _b, _a, _p = _build(monkeypatch, router=router)
    await handlers["canvas"](
        {
            "on_attachment_id": "att-1",
            "ops": [{"op": "rect", "x": 5, "y": 5, "w": 40, "h": 40}],
            "look": "where?",
        },
        _ctx(canvas_look_budget=ToolCallBudget(limit=LOOK_BUDGET)),
    )
    assert router.calls[0]["max_tokens"] == VISION_READ_MAX_TOKENS


@pytest.mark.asyncio
async def test_an_empty_look_says_so_instead_of_reading_as_nothing_there(monkeypatch) -> None:
    handlers, _b, _a, _p = _build(monkeypatch, router=_Router(""))
    out = await handlers["canvas"](
        {
            "on_attachment_id": "att-1",
            "ops": [{"op": "rect", "x": 5, "y": 5, "w": 40, "h": 40}],
            "look": "where?",
        },
        _ctx(canvas_look_budget=ToolCallBudget(limit=LOOK_BUDGET)),
    )
    assert "came back empty" in out and "fewer things at once" in out
    assert "Looking at it:" not in out


# --- native vision ------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_seeing_model_gets_the_canvas_itself_and_no_second_model(monkeypatch) -> None:
    router = _Router("should not be asked")
    handlers, _b, _a, _p = _build(monkeypatch, router=router)
    out = await handlers["canvas"](
        {
            "on_attachment_id": "att-1",
            "ops": [{"op": "rect", "x": 5, "y": 5, "w": 40, "h": 40}],
            "look": "is it there?",
        },
        _ctx(can_see_images=True, canvas_look_budget=ToolCallBudget(limit=LOOK_BUDGET)),
    )
    assert isinstance(out, ToolOutput) and len(out.images) == 1
    assert out.images[0].media_type in ("image/jpeg", "image/png")
    assert "norm1000" in out and router.calls == []


@pytest.mark.asyncio
async def test_norm1000_ops_land_in_canvas_pixels(monkeypatch) -> None:
    """A model that sees points on 0-1000; the tool does the scaling, never the model."""
    handlers, blobs, artifacts, _p = _build(monkeypatch, source=_photo(3000, 4000))
    await handlers["canvas"](
        {
            "on_attachment_id": "att-1",
            "units": "norm1000",
            "ops": [{"op": "rect", "x": 100, "y": 250, "w": 200, "h": 100}],
        },
        _ctx(),
    )
    rect = _scene_of(blobs, artifacts)["elements"][0]["at"]
    assert rect == pytest.approx({"x": 0.1, "y": 0.25, "x2": 0.3, "y2": 0.35})


@pytest.mark.asyncio
async def test_an_unknown_unit_is_refused(monkeypatch) -> None:
    handlers, _b, _a, _p = _build(monkeypatch)
    out = await handlers["canvas"](
        {"on_attachment_id": "att-1", "units": "inches", "ops": []}, _ctx()
    )
    assert "norm1000" in out


@pytest.mark.asyncio
async def test_norm1000_scales_string_numbers_and_moves(monkeypatch) -> None:
    handlers, blobs, artifacts, _p = _build(monkeypatch, source=_photo(2000, 1000))
    first = await handlers["canvas"](
        {
            "on_attachment_id": "att-1",
            "units": "norm1000",
            "ops": [{"op": "rect", "x": "100", "y": "100", "w": "100", "h": "100"}],
        },
        _ctx(),
    )
    canvas_id = first.split()[1]
    await handlers["canvas"](
        {
            "canvas_id": canvas_id,
            "units": "norm1000",
            "ops": [{"op": "move", "id": "e1", "dx": 50}],
        },
        _ctx(),
    )
    rect = _scene_of(blobs, artifacts)["elements"][0]["at"]
    assert rect == pytest.approx({"x": 0.15, "y": 0.1, "x2": 0.25, "y2": 0.2})


@pytest.mark.asyncio
async def test_a_photo_render_names_its_blob_so_the_ground_is_reused(monkeypatch) -> None:
    seen: list[str | None] = []

    async def _compose(scene, background, client, background_key=None):
        seen.append(background_key)
        return _photo(), []

    handlers, _b, _a, _p = _build(monkeypatch)
    monkeypatch.setattr("jbrain.agent.drawtools.compose_png", _compose)
    out = await handlers["canvas"](
        {"on_attachment_id": "att-1", "ops": [{"op": "rect", "x": 1, "y": 1, "w": 9, "h": 9}]},
        _ctx(can_see_images=True),
    )
    assert "applied 1 of 1" in out
    assert seen == ["sha-src"]
