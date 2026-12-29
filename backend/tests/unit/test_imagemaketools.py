"""jerv's `generate_image` / `edit_image` handlers (jbrain.agent.imagemaketools).

The render core and source resolution are faked (they have their own suites:
test_image_render.py, and resolve_source against real Postgres in
tests/integration/test_imagegentools_pg.py), so these pin the handler's own contract: what
reaches the core, how sources and references resolve, and the sentence the model gets back
for every documented failure.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, cast

import pytest

from jbrain.agent.imagemaketools import MAX_REFERENCES, build_image_make_handlers
from jbrain.agent.loop import ToolContext, ToolOutput
from jbrain.db.session import SessionContext
from jbrain.image_gen import stage
from jbrain.image_gen.comfyui import ImageGenError, ImageGenInterrupted
from jbrain.image_gen.render import (
    EDIT_HD_MODEL,
    GEN_HD_MODEL,
    ModelNotInstalledError,
    NoRoomError,
    RenderValidationError,
)

SRC = "0a1b2c3d-0000-4000-8000-0000000000aa"
REF = "0a1b2c3d-0000-4000-8000-0000000000bb"
ATT = "0a1b2c3d-0000-4000-8000-0000000000cc"
# Real image headers: an edit source is sniffed before the render.
PNG = b"\x89PNG\r\n\x1a\nsrc"
PHOTO = b"\xff\xd8\xffphoto"
REFPNG = b"\x89PNG\r\n\x1a\nref"
ATTPNG = b"\x89PNG\r\n\x1a\natt"


@dataclass
class _Row:
    id: str = "img-new"
    width: int = 512
    height: int = 512
    seed: int = 42
    blob_sha256: str = "sha-new"


class _Render:
    """The shared render core: records each call, replays a scripted outcome."""

    def __init__(self, error: Exception | None = None, preview: bytes | None = None) -> None:
        self.error = error
        self.preview = preview
        self.calls: list[tuple[str, dict]] = []

    async def _run(self, kind: str, kw: dict) -> _Row:
        self.calls.append((kind, kw))
        if kw["on_progress"] is not None:
            kw["on_progress"](2, 4, self.preview)
        if self.error:
            raise self.error
        return _Row()

    async def generate(self, ctx: SessionContext, **kw: Any) -> _Row:
        return await self._run("generate", kw)

    async def edit(self, ctx: SessionContext, **kw: Any) -> _Row:
        return await self._run("edit", kw)


@dataclass
class _Ctx:
    session: SessionContext = field(
        default_factory=lambda: SessionContext(principal_id="owner", principal_kind="owner")
    )
    agent_session_id: str | None = "sess-1"
    emit_progress: Any = None
    can_see_images: bool = False
    depth: int = 0
    tree: Any = None
    helper: Any = None


def _ctx(**kw: Any) -> ToolContext:
    return cast(ToolContext, _Ctx(**kw))


def _build(monkeypatch, render: _Render, *, images=None, attached=None):
    """Handlers over a fake render and a fake resolver: `images` are generated-image ids,
    `attached` are attachment ids, each mapped to its bytes."""
    images = images or {}
    attached = attached or {}
    asked: list[tuple[str, str]] = []

    async def _resolve(image_id, attachment_id, **_kw):
        asked.append((image_id, attachment_id))
        if image_id:
            got = images.get(image_id)
            return (got, f"sha-{image_id}") if got else "No generated image with that id."
        got = attached.get(attachment_id)
        return (got, f"sha-{attachment_id}") if got else "No attached image with that id."

    monkeypatch.setattr("jbrain.agent.imagemaketools.resolve_source", _resolve)
    monkeypatch.setattr("jbrain.agent.imagemaketools.chat_image_view", lambda row: "VIEW")
    handlers = build_image_make_handlers(*cast(Any, (render, None, None, None, None)))
    return handlers["generate_image"], handlers["edit_image"], asked


# --- generate ---------------------------------------------------------------


@pytest.mark.asyncio
async def test_generate_shows_the_image_and_says_how_to_reuse_it(monkeypatch) -> None:
    render = _Render()
    generate, _, _ = _build(monkeypatch, render)
    out = await generate(
        {"prompt": "a flower", "resolution": "Tiny", "aspect": "portrait", "seed": 7}, _ctx()
    )
    kind, kw = render.calls[0]
    assert kind == "generate"
    assert (kw["prompt"], kw["resolution"], kw["aspect"], kw["seed"]) == (
        "a flower",
        "tiny",
        "portrait",
        7,
    )
    assert isinstance(out, ToolOutput) and out.view == "VIEW"
    # The id, and the exact HTML spelling, so the next step can use it without a URL.
    assert "img-new" in out and "seed 42" in out
    assert 'src="jbrain-image:img-new"' in out
    assert "edit_image with source_image_id=img-new" in out


@pytest.mark.asyncio
async def test_generate_defaults_to_square(monkeypatch) -> None:
    render = _Render()
    generate, _, _ = _build(monkeypatch, render)
    await generate({"prompt": "a flower", "resolution": "small"}, _ctx())
    assert render.calls[0][1]["aspect"] == "square"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("args", "said"),
    [
        ({"resolution": "small"}, "Give a `prompt`"),
        ({"prompt": "x"}, "`resolution` is required"),
        ({"prompt": "x", "resolution": "huge"}, "`resolution` must be one of"),
        # No 256 preset: 512 (tiny) is the floor (owner, 2026-12-13).
        ({"prompt": "x", "resolution": "256"}, "`resolution` must be one of"),
        ({"prompt": "x", "resolution": "tiny", "aspect": "round"}, "`aspect` must be one of"),
        ({"prompt": "x", "resolution": "tiny", "seed": -1}, "`seed` must be between"),
        ({"prompt": "x", "resolution": "tiny", "seed": 2**63}, "`seed` must be between"),
        ({"prompt": "x", "resolution": "tiny", "seed": "lucky"}, "`seed` must be a whole"),
        ({"prompt": "x", "resolution": "tiny", "seed": True}, "`seed` must be a whole"),
        ({"prompt": "x", "resolution": "tiny", "model": "xl"}, "`model` must be standard or hd"),
        # The retired NSFW klein is no tool argument at all.
        (
            {"prompt": "x", "resolution": "tiny", "model": "flux2-klein-9b-nsfw"},
            "`model` must be standard or hd",
        ),
        ({"prompt": "x", "resolution": "tiny", "model": "nsfw"}, "`model` must be standard or hd"),
    ],
)
async def test_generate_refuses_bad_arguments_without_rendering(monkeypatch, args, said) -> None:
    render = _Render()
    generate, _, _ = _build(monkeypatch, render)
    out = await generate(args, _ctx())
    assert said in out
    assert render.calls == []


@pytest.mark.asyncio
async def test_a_numeric_string_seed_is_accepted(monkeypatch) -> None:
    render = _Render()
    generate, _, _ = _build(monkeypatch, render)
    await generate({"prompt": "x", "resolution": "tiny", "seed": "123"}, _ctx())
    assert render.calls[0][1]["seed"] == 123


@pytest.mark.asyncio
async def test_a_long_prompt_is_trimmed_not_refused(monkeypatch) -> None:
    render = _Render()
    generate, _, _ = _build(monkeypatch, render)
    await generate({"prompt": "a" * 5000, "resolution": "tiny"}, _ctx())
    assert len(render.calls[0][1]["prompt"]) == 2000


# --- failures ---------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "said"),
    [
        (NoRoomError("Not enough memory beside the language model."), "nothing was unloaded"),
        (ModelNotInstalledError("FLUX.2 [klein] is not installed."), "not installed"),
        (RenderValidationError("resolution must be one of"), "resolution must be one of"),
        (ImageGenInterrupted("interrupted"), "The owner stopped the render"),
        # The raw error (it can carry ComfyUI's rejection body) is logged, not handed over.
        (ImageGenError("ComfyUI returned 500"), "The image model failed on that render."),
    ],
)
async def test_every_documented_failure_is_a_sentence(monkeypatch, error, said) -> None:
    generate, edit, _ = _build(monkeypatch, _Render(error=error), images={SRC: PNG})
    assert said in await generate({"prompt": "x", "resolution": "tiny"}, _ctx())
    assert said in await edit({"prompt": "x", "resolution": "tiny", "source_image_id": SRC}, _ctx())


@pytest.mark.asyncio
async def test_a_refusal_for_room_never_suggests_a_smaller_size(monkeypatch) -> None:
    # The weights are the need, so a smaller size is refused the same: six identical
    # refusals at "small" on 2026-12-29 came from advice that said otherwise.
    render = _Render(error=NoRoomError("Not enough free memory.", model_id="flux2-klein-4b"))
    generate, edit, _ = _build(monkeypatch, render, images={SRC: PNG})
    for said in (
        await generate({"prompt": "x", "resolution": "small"}, _ctx()),
        await edit({"prompt": "x", "resolution": "small", "source_image_id": SRC}, _ctx()),
    ):
        assert "A smaller resolution needs no less memory" in said
        assert "don't retry at another size" in said
        assert "model standard" not in said


@pytest.mark.asyncio
@pytest.mark.parametrize("model_id", [GEN_HD_MODEL, EDIT_HD_MODEL])
async def test_an_hd_refusal_for_room_points_at_the_standard_model(monkeypatch, model_id) -> None:
    render = _Render(error=NoRoomError("Not enough free memory.", model_id=model_id))
    generate, _, _ = _build(monkeypatch, render)
    said = await generate({"prompt": "x", "resolution": "small", "model": "hd"}, _ctx())
    assert "redo it with model standard" in said
    assert "smaller resolution" not in said


@pytest.mark.asyncio
async def test_an_hd_ask_that_fell_back_to_standard_is_not_told_to_use_standard(
    monkeypatch,
) -> None:
    # The 9B switched off renders the 4B: the refusal names the model that ran, not the ask.
    render = _Render(error=NoRoomError("Not enough free memory.", model_id="flux2-klein-4b"))
    generate, _, _ = _build(monkeypatch, render)
    said = await generate({"prompt": "x", "resolution": "small", "model": "hd"}, _ctx())
    assert "model standard" not in said
    assert "A smaller resolution needs no less memory" in said


@pytest.mark.asyncio
async def test_a_refusal_no_size_or_model_fixes_gets_no_advice(monkeypatch) -> None:
    # A pause, an unreadable reading or a floor stop mid-render carries no model.
    render = _Render(error=NoRoomError("Can't read the box's free memory."))
    generate, _, _ = _build(monkeypatch, render)
    said = await generate({"prompt": "x", "resolution": "small", "model": "hd"}, _ctx())
    assert said.endswith("nothing was unloaded.")


@pytest.mark.asyncio
async def test_an_unexpected_error_propagates(monkeypatch) -> None:
    # A bug is the loop's to report, not dressed up as an image-model failure.
    generate, _, _ = _build(monkeypatch, _Render(error=KeyError("bug")))
    with pytest.raises(KeyError):
        await generate({"prompt": "x", "resolution": "tiny"}, _ctx())


# --- progress ---------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("preview", "uri_head"),
    [
        (b"\x89PNGrest", "data:image/png;base64,"),
        (b"\xff\xd8\xffrest", "data:image/jpeg;base64,"),
        (None, None),
    ],
)
async def test_sampler_progress_reaches_the_live_card(monkeypatch, preview, uri_head) -> None:
    seen: list[tuple] = []
    generate, _, _ = _build(monkeypatch, _Render(preview=preview))
    await generate(
        {"prompt": "x", "resolution": "tiny"},
        _ctx(emit_progress=lambda *a: seen.append(a)),
    )
    step, total, uri, label = seen[0]
    assert (step, total, label) == (2, 4, None)
    assert uri is None if uri_head is None else uri.startswith(uri_head)


@pytest.mark.asyncio
async def test_no_progress_hook_without_a_stream(monkeypatch) -> None:
    render = _Render()
    generate, _, _ = _build(monkeypatch, render)
    await generate({"prompt": "x", "resolution": "tiny"}, _ctx())
    assert render.calls[0][1]["on_progress"] is None


# --- edit -------------------------------------------------------------------


@pytest.mark.asyncio
async def test_edit_an_attached_photo(monkeypatch) -> None:
    render = _Render()
    _, edit, asked = _build(monkeypatch, render, attached={ATT: PHOTO})
    out = await edit(
        {"prompt": "add sunglasses", "resolution": "medium", "source_attachment_id": ATT},
        _ctx(),
    )
    kind, kw = render.calls[0]
    assert kind == "edit"
    assert (kw["source_bytes"], kw["source_sha"], kw["resolution"]) == (
        PHOTO,
        f"sha-{ATT}",
        "medium",
    )
    assert kw["extra_sources"] == []
    assert asked == [("", ATT)]
    assert isinstance(out, ToolOutput) and "edited" in out


@pytest.mark.asyncio
async def test_edit_references_resolve_as_either_kind_of_chat_image(monkeypatch) -> None:
    render = _Render()
    _, edit, asked = _build(
        monkeypatch, render, images={SRC: PNG, REF: REFPNG}, attached={ATT: ATTPNG}
    )
    await edit(
        {
            "prompt": "put the hat from these on her",
            "resolution": "small",
            "source_image_id": SRC,
            "reference_image_ids": [REF, ATT],
        },
        _ctx(),
    )
    assert render.calls[0][1]["extra_sources"] == [REFPNG, ATTPNG]
    # A reference is tried as a generated image first, then as an attachment.
    assert asked == [(SRC, ""), (REF, ""), (ATT, ""), ("", ATT)]


@pytest.mark.asyncio
async def test_a_single_reference_string_is_accepted(monkeypatch) -> None:
    render = _Render()
    _, edit, _ = _build(monkeypatch, render, images={SRC: PNG, REF: REFPNG})
    await edit(
        {"prompt": "x", "resolution": "tiny", "source_image_id": SRC, "reference_image_ids": REF},
        _ctx(),
    )
    assert render.calls[0][1]["extra_sources"] == [REFPNG]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("args", "said"),
    [
        ({}, "exactly one source"),
        ({"source_image_id": SRC, "source_attachment_id": ATT}, "exactly one source"),
        ({"source_image_id": REF}, "No generated image"),
        ({"source_attachment_id": REF}, "No attached image"),
        (
            {"source_image_id": SRC, "reference_image_ids": ["zzz"]},
            "Reference image zzz: No attached image",
        ),
        (
            {"source_image_id": SRC, "reference_image_ids": [SRC] * (MAX_REFERENCES + 1)},
            f"At most {MAX_REFERENCES} reference images",
        ),
        ({"source_image_id": SRC, "resolution": ""}, "`resolution` is required"),
    ],
)
async def test_edit_refuses_bad_sources_without_rendering(monkeypatch, args, said) -> None:
    render = _Render()
    _, edit, _ = _build(monkeypatch, render, images={SRC: PNG})
    out = await edit({"prompt": "x", "resolution": "tiny", **args}, _ctx())
    assert said in out
    assert render.calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("data", "said"),
    [
        (b"%PDF-1.7 not a picture", "not an image"),
        (b"\x89PNG\r\n\x1a\n" + b"x" * (10 * 1024 * 1024), "too large to edit"),
    ],
)
async def test_a_non_image_or_huge_source_is_refused_before_the_render(
    monkeypatch, data, said
) -> None:
    render = _Render()
    _, edit, _ = _build(monkeypatch, render, attached={ATT: data}, images={SRC: PNG})
    out = await edit({"prompt": "x", "resolution": "tiny", "source_attachment_id": ATT}, _ctx())
    assert said in out
    out = await edit(
        {
            "prompt": "x",
            "resolution": "tiny",
            "source_image_id": SRC,
            "reference_image_ids": [ATT],
        },
        _ctx(),
    )
    assert out.startswith(f"Reference image {ATT}: ") and said in out
    assert render.calls == []


@pytest.mark.asyncio
async def test_a_seeing_model_sees_what_it_made(monkeypatch) -> None:
    """It plans the HTML over a background, and describes it, from the picture itself."""
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (512, 512), (20, 20, 90)).save(buf, format="PNG")

    class _Blobs:
        async def get(self, sha: str) -> bytes:
            return buf.getvalue()

    monkeypatch.setattr("jbrain.agent.imagemaketools.chat_image_view", lambda row: "VIEW")
    handlers = build_image_make_handlers(*cast(Any, (_Render(), _Blobs(), None, None, None)))
    out = await handlers["generate_image"](
        {"prompt": "night sky", "resolution": "tiny"}, _ctx(can_see_images=True)
    )
    assert isinstance(out, ToolOutput) and len(out.images) == 1 and "attached" in out
    blind = await handlers["generate_image"]({"prompt": "night sky", "resolution": "tiny"}, _ctx())
    assert isinstance(blind, ToolOutput) and blind.images == ()


@pytest.mark.asyncio
async def test_a_result_says_whether_the_model_has_seen_it(monkeypatch) -> None:
    """The 2026-12-07 review caught edits described from their prompt, never looked at: a
    seeing model is told to check the picture (and to say when the edit missed), a blind one
    that it has not seen it, rather than both being told to "describe it"."""
    import io

    from PIL import Image

    from jbrain.toolreview.render import RESULT_CHARS, clip

    buf = io.BytesIO()
    Image.new("RGB", (64, 64), (200, 10, 10)).save(buf, format="PNG")

    class _Blobs:
        def __init__(self, data: bytes | None) -> None:
            self.data = data

        async def get(self, sha: str) -> bytes:
            if self.data is None:
                raise FileNotFoundError(sha)
            return self.data

    async def _resolve(image_id, attachment_id, **_kw):
        return (buf.getvalue(), "sha-src")

    monkeypatch.setattr("jbrain.agent.imagemaketools.resolve_source", _resolve)
    monkeypatch.setattr("jbrain.agent.imagemaketools.chat_image_view", lambda row: "VIEW")
    args = {"prompt": "add a hat", "resolution": "tiny", "source_image_id": SRC}

    def _edit(data: bytes | None):
        handlers = build_image_make_handlers(
            *cast(Any, (_Render(), _Blobs(data), None, None, None))
        )
        return handlers["edit_image"]

    seen = await _edit(buf.getvalue())(args, _ctx(can_see_images=True))
    assert isinstance(seen, ToolOutput) and len(seen.images) == 1
    assert "look at it before you say anything about it" in seen
    assert "say so" in seen and "Describe it in a sentence" not in seen
    # The tool review reads a clipped result; the vision line sits in the head it keeps.
    assert "It is attached" in clip(str(seen), RESULT_CHARS)

    blind = await _edit(buf.getvalue())(args, _ctx())
    assert isinstance(blind, ToolOutput) and blind.images == ()
    assert "you have NOT seen it" in blind and "analyze_image with source_image_id img-new" in blind
    assert "It is attached" not in blind and "rides this result" not in blind
    assert "NOT seen" in clip(str(blind), RESULT_CHARS)

    # A seeing model whose picture is gone is not told it is attached.
    lost = await _edit(None)(args, _ctx(can_see_images=True))
    assert isinstance(lost, ToolOutput) and lost.images == ()
    assert "you have NOT seen it" in lost and "view_images" in lost


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("arg", "gen", "edit"),
    [
        (None, None, None),
        ("standard", None, None),
        ("HD", "flux2-klein-9b", "flux2-klein-9b-edit"),
    ],
)
async def test_the_model_argument_picks_the_klein_for_each_graph(
    monkeypatch, arg, gen, edit
) -> None:
    render = _Render()
    generate, edit_tool, _ = _build(monkeypatch, render, attached={ATT: PHOTO})
    extra = {} if arg is None else {"model": arg}
    await generate({"prompt": "a fox", "resolution": "tiny", **extra}, _ctx())
    await edit_tool(
        {"prompt": "add a hat", "resolution": "tiny", "source_attachment_id": ATT, **extra},
        _ctx(),
    )
    assert [kw["model"] for _, kw in render.calls] == [gen, edit]


# --- a builder's renders (BUILDER_AGENTS_PLAN B4a) ----------------------------


@pytest.mark.asyncio
async def test_a_render_is_stamped_with_the_asking_session(monkeypatch) -> None:
    render = _Render()
    generate, edit, _ = _build(monkeypatch, render, images={SRC: PNG})
    await generate({"prompt": "a flower", "resolution": "small"}, _ctx(agent_session_id="child-1"))
    await edit(
        {"prompt": "a hat", "resolution": "small", "source_image_id": SRC},
        _ctx(agent_session_id="child-1"),
    )
    assert [kw["agent_session_id"] for _, kw in render.calls] == ["child-1", "child-1"]


@pytest.mark.asyncio
async def test_a_builder_at_its_cap_is_refused_before_any_render(monkeypatch) -> None:
    from jbrain.agent.renderqueue import BUILDER_RENDERS
    from jbrain.agent.tree import TreeState

    render = _Render()
    generate, edit, _ = _build(monkeypatch, render, images={SRC: PNG})
    tree = TreeState()
    ctx = _ctx(depth=1, tree=tree, agent_session_id="child-1")
    for _ in range(BUILDER_RENDERS):
        await generate({"prompt": "a flower", "resolution": "small"}, ctx)
    out = await edit({"prompt": "a hat", "resolution": "small", "source_image_id": SRC}, ctx)
    assert isinstance(out, str) and out.startswith("Nothing was rendered")
    assert len(render.calls) == BUILDER_RENDERS
    assert not tree.render_lock.locked()


@pytest.mark.asyncio
async def test_a_builders_edit_source_resolves_within_its_crew(monkeypatch) -> None:
    """The reach rides into resolve_source, which refuses anything outside it (its own
    suite pins that against Postgres)."""
    seen: list[Any] = []

    async def _resolve(image_id, attachment_id, **kw):
        seen.append(kw["reach"])
        return (PNG, "sha")

    render = _Render()
    _, edit, _ = _build(monkeypatch, render)
    monkeypatch.setattr("jbrain.agent.imagemaketools.resolve_source", _resolve)
    await edit({"prompt": "a hat", "resolution": "small", "source_image_id": SRC}, _ctx())
    await edit({"prompt": "a hat", "resolution": "small", "source_image_id": SRC}, _ctx(depth=1))
    assert seen[0] is None
    assert seen[1] is not None and seen[1].chat is None  # no crew link: reaches nothing


class _StagedRender(_Render):
    """A render core that says what it does before the first step, and once after it."""

    async def _run(self, kind: str, kw: dict) -> _Row:
        stage.report("Queued behind ACE-Step 1.5, 1 ahead", before_start=True)
        stage.report_load(6.2, 16.0)
        row = await super()._run(kind, kw)
        stage.report("Loading late", before_start=True)
        stage.report("Decoding")
        stage.report_load(9.0, 16.0)
        return row


@pytest.mark.asyncio
async def test_what_the_render_core_does_before_the_first_step_reaches_the_live_card(
    monkeypatch,
) -> None:
    seen: list[tuple] = []
    generate, edit, _ = _build(monkeypatch, _StagedRender(), images={"img-1": b"png"})
    await generate(
        {"prompt": "x", "resolution": "tiny"}, _ctx(emit_progress=lambda *a: seen.append(a))
    )
    assert [s[3] for s in seen] == [
        "Queued behind ACE-Step 1.5, 1 ahead",
        "Loading the model: 6.2 of 16 GB",
        None,
    ]
    seen.clear()
    monkeypatch.setattr("jbrain.agent.imagemaketools._not_editable", lambda _b: None)
    await edit(
        {"prompt": "x", "resolution": "tiny", "source_image_id": "img-1"},
        _ctx(emit_progress=lambda *a: seen.append(a)),
    )
    assert [s[3] for s in seen][:2] == [
        "Queued behind ACE-Step 1.5, 1 ahead",
        "Loading the model: 6.2 of 16 GB",
    ]


@pytest.mark.asyncio
async def test_a_render_without_a_stream_reports_to_no_card(monkeypatch) -> None:
    generate, _, _ = _build(monkeypatch, _StagedRender())
    await generate({"prompt": "x", "resolution": "tiny"}, _ctx())
