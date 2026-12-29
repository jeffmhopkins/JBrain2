"""`compare_images` tool wiring + source collection (no DB): a jerv-only `web`-class
tool the curator is never offered, dropped without a handler; the source list is
collected from `image_ids` + `attachment_ids` (a list contract, not paired a/b fields).

The handler behavior (resolve N sources, vision compare, stitch + persist, error paths)
is covered against real Postgres in tests/integration/test_compare_images_pg.py."""

from pathlib import Path
from typing import Any

from jbrain.agent.agents import JERV_TOOLS
from jbrain.agent.readtools import OPTIONAL_COMPARE_TOOL, TOOLS_DIR
from jbrain.agent.toolfile import load_tool
from jbrain.agent.toolregistry import RegisteredTool, ToolRegistry, load_registry, vision_hidden
from jbrain.agent.visiontools import _collect_source_ids


async def _noop(_arguments: dict, _ctx: Any) -> str:
    return ""


def test_compare_images_sidecar_is_a_web_read_requiring_a_prompt() -> None:
    tf = load_tool(TOOLS_DIR / "compare_images.tool")
    assert tf.spec.permission == "web"
    assert tf.spec.side_effecting is False
    assert tf.spec.params["required"] == ["prompt"]
    props = tf.spec.params["properties"]
    # A LIST contract (arrays), never an a/b-sides object — the grammar-safe shape.
    assert props["image_ids"]["type"] == "array"
    assert props["attachment_ids"]["type"] == "array"
    assert "compare_images" in OPTIONAL_COMPARE_TOOL


def test_collect_source_ids_orders_images_then_attachments_and_drops_junk() -> None:
    ids = _collect_source_ids(
        {
            "image_ids": ["a", " b ", "", 5, None],
            "attachment_ids": ["c", "  ", "d"],
        }
    )
    # image_ids first (trimmed, junk dropped), then attachment_ids.
    assert ids == [("a", ""), ("b", ""), ("", "c"), ("", "d")]


def test_compare_images_dropped_without_handler_kept_with_one(tmp_path: Path) -> None:
    (tmp_path / "compare_images.tool").write_text(
        (TOOLS_DIR / "compare_images.tool").read_text(encoding="utf-8"), encoding="utf-8"
    )
    (tmp_path / "search.tool").write_text(
        (TOOLS_DIR / "search.tool").read_text(encoding="utf-8"), encoding="utf-8"
    )
    dropped = load_registry(tmp_path, {"search": _noop}, optional=OPTIONAL_COMPARE_TOOL)
    assert "compare_images" not in dropped
    kept = load_registry(
        tmp_path, {"search": _noop, "compare_images": _noop}, optional=OPTIONAL_COMPARE_TOOL
    )
    assert "compare_images" in kept


def test_compare_images_is_jerv_only_not_curator() -> None:
    registry = ToolRegistry(
        [RegisteredTool(toolfile=load_tool(TOOLS_DIR / "compare_images.tool"), handler=_noop)]
    )
    curator = registry.allowed_names(scopes=("general", "health", "finance", "location"))
    assert "compare_images" not in curator
    assert "compare_images" in registry.allowed_names(scopes=(), allow=JERV_TOOLS)


async def test_a_seeing_model_compares_with_its_own_eyes(monkeypatch) -> None:
    """On a vision route the pictures ride the result in order and no second model is
    asked; the owner still gets the side-by-side card."""
    import io
    from dataclasses import dataclass, field
    from typing import cast

    from PIL import Image

    from jbrain.agent.loop import ToolContext, ToolOutput
    from jbrain.agent.visiontools import build_compare_handlers
    from jbrain.db.session import SessionContext

    def _jpeg(color: tuple[int, int, int]) -> bytes:
        buf = io.BytesIO()
        Image.new("RGB", (64, 48), color).save(buf, format="JPEG")
        return buf.getvalue()

    pictures = {"a": _jpeg((200, 0, 0)), "b": _jpeg((0, 0, 200))}

    async def _resolve(image_id, attachment_id, **kw):
        return pictures[image_id], "sha"

    stored: list[str] = []

    async def _persist(maker, ctx, blobs, repo, *, data, provenance, model, prompt, **_kw):
        stored.append(prompt)
        return type("Row", (), {"id": "img9"})()

    monkeypatch.setattr("jbrain.agent.visiontools.resolve_source", _resolve)
    monkeypatch.setattr("jbrain.agent.visiontools.persist_chat_image", _persist)
    monkeypatch.setattr("jbrain.agent.visiontools.chat_image_view", lambda row: None)

    class _Router:
        calls: list[str] = []

        async def complete(self, task: str, **kw: Any):
            self.calls.append(task)
            return type("R", (), {"text": "they differ"})()

    @dataclass
    class _Ctx:
        session: SessionContext = field(
            default_factory=lambda: SessionContext(principal_id="owner", principal_kind="owner")
        )
        agent_session_id: str | None = "sess-1"
        model_override: str | None = None
        can_see_images: bool = True
        depth: int = 0

    router = _Router()
    handlers = build_compare_handlers(*cast(Any, (router, None, None, None, None)))
    out = await handlers["compare_images"](
        {"image_ids": ["a", "b"], "prompt": "which is redder?"}, cast(ToolContext, _Ctx())
    )
    assert isinstance(out, ToolOutput) and len(out.images) == 2
    assert router.calls == [] and stored == ["which is redder?"]


async def test_a_turn_held_to_the_box_holds_its_vision_read_there(monkeypatch) -> None:
    """A Brain turn reading health runs on the box (owner, 2026-12-28), and a picture it
    compares goes no further: the second model is asked local-only too."""
    from dataclasses import dataclass, field
    from typing import cast

    from jbrain.agent.loop import ToolContext
    from jbrain.agent.visiontools import build_compare_handlers
    from jbrain.db.session import SessionContext

    pictures = {"a": _jpeg((200, 0, 0)), "b": _jpeg((0, 0, 200))}

    async def _resolve(image_id, attachment_id, **kw):
        return pictures[image_id], "sha"

    async def _persist(maker, ctx, blobs, repo, **_kw):
        return type("Row", (), {"id": "img9"})()

    monkeypatch.setattr("jbrain.agent.visiontools.resolve_source", _resolve)
    monkeypatch.setattr("jbrain.agent.visiontools.persist_chat_image", _persist)
    monkeypatch.setattr("jbrain.agent.visiontools.chat_image_view", lambda row: None)

    class _Router:
        def __init__(self) -> None:
            self.calls: list[dict[str, Any]] = []

        async def complete(self, task: str, **kw: Any):
            self.calls.append(kw)
            return type("R", (), {"text": "they differ"})()

    @dataclass
    class _Ctx:
        on_box: bool
        session: SessionContext = field(
            default_factory=lambda: SessionContext(principal_id="owner", principal_kind="owner")
        )
        agent_session_id: str | None = "sess-1"
        model_override: str | None = None
        can_see_images: bool = False
        depth: int = 0

    for held in (True, False):
        router = _Router()
        handlers = build_compare_handlers(*cast(Any, (router, None, None, None, None)))
        await handlers["compare_images"](
            {"image_ids": ["a", "b"], "prompt": "which is redder?", "show": False},
            cast(ToolContext, _Ctx(on_box=held)),
        )
        assert router.calls[0]["local_only"] is held


def test_view_images_sidecar_is_a_web_read_with_a_list_contract() -> None:
    tf = load_tool(TOOLS_DIR / "view_images.tool")
    assert tf.spec.permission == "web"
    assert tf.spec.side_effecting is False
    props = tf.spec.params["properties"]
    assert props["image_ids"]["type"] == "array"
    assert props["attachment_ids"]["type"] == "array"
    assert "view_images" in OPTIONAL_COMPARE_TOOL and "view_images" in JERV_TOOLS


def test_a_seeing_model_gets_view_images_and_a_blind_one_the_reads() -> None:
    # 2026-12-16: Qwen4 saw its own renders yet reached for compare_images, whose wording says
    # it cannot see. The two pairs never share a turn.
    assert vision_hidden(True) == {"analyze_image", "compare_images"}
    # The Minecraft bot's picture of its view too: a model that can't see it gets nothing.
    assert vision_hidden(False) == {"view_images", "bot_look"}


def _view_harness(monkeypatch, can_see: bool, pictures: dict[str, bytes]):
    from dataclasses import dataclass, field
    from typing import cast

    from jbrain.agent.loop import ToolContext
    from jbrain.agent.visiontools import build_compare_handlers
    from jbrain.db.session import SessionContext

    async def _resolve(image_id, attachment_id, **kw):
        key = image_id or attachment_id
        if key not in pictures:
            return f"No image {key} in this chat."
        return pictures[key], "sha"

    monkeypatch.setattr("jbrain.agent.visiontools.resolve_source", _resolve)

    class _Router:
        calls: list[str] = []

        async def complete(self, task: str, **kw: Any):
            self.calls.append(task)
            raise AssertionError("view_images never asks a second model")

    @dataclass
    class _Ctx:
        session: SessionContext = field(
            default_factory=lambda: SessionContext(principal_id="owner", principal_kind="owner")
        )
        agent_session_id: str | None = "sess-1"
        model_override: str | None = None
        can_see_images: bool = can_see
        depth: int = 0

    handlers = build_compare_handlers(*cast(Any, (_Router(), None, None, None, None)))
    return handlers["view_images"], cast(ToolContext, _Ctx())


def _jpeg(color: tuple[int, int, int], size: tuple[int, int] = (64, 48)) -> bytes:
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="JPEG")
    return buf.getvalue()


async def test_view_images_puts_the_pictures_in_view_in_order(monkeypatch) -> None:
    from jbrain.agent.loop import ToolOutput

    tool, ctx = _view_harness(
        monkeypatch, True, {"a": _jpeg((200, 0, 0)), "c": _jpeg((0, 0, 200)), "x": b"junk"}
    )
    out = await tool({"image_ids": ["a", "x"], "attachment_ids": ["c"]}, ctx)
    assert isinstance(out, ToolOutput)
    assert len(out.images) == 2 and out.view is None
    assert "Left out because they would not decode: 1" in str(out)


async def test_view_images_gives_one_picture_the_full_view(monkeypatch) -> None:
    from jbrain.agent.chat_images import MODEL_VIEW_SIDE
    from jbrain.agent.loop import ToolOutput

    big = _jpeg((0, 200, 0), (MODEL_VIEW_SIDE * 2, MODEL_VIEW_SIDE))
    tool, ctx = _view_harness(monkeypatch, True, {"a": big, "b": big})
    one = await tool({"image_ids": ["a"]}, ctx)
    two = await tool({"image_ids": ["a", "b"]}, ctx)
    assert isinstance(one, ToolOutput) and isinstance(two, ToolOutput)
    assert one.images[0].data != two.images[0].data  # several share a smaller view


async def test_view_images_refusals_spend_nothing(monkeypatch) -> None:
    tool, ctx = _view_harness(monkeypatch, True, {"a": _jpeg((1, 2, 3))})
    assert "at least one id" in await tool({}, ctx)
    assert "at most" in await tool({"image_ids": ["a"] * 7}, ctx)
    assert str(await tool({"image_ids": ["zz"]}, ctx)) == "No image zz in this chat."
    blind_tool, blind_ctx = _view_harness(monkeypatch, False, {"a": _jpeg((1, 2, 3))})
    assert "analyze_image" in await blind_tool({"image_ids": ["a"]}, blind_ctx)


async def test_view_images_says_so_when_nothing_decodes(monkeypatch) -> None:
    tool, ctx = _view_harness(monkeypatch, True, {"a": b"junk"})
    assert await tool({"image_ids": ["a"]}, ctx) == "None of those images could be decoded."


async def test_view_images_zooms_into_one_region_at_full_resolution(monkeypatch) -> None:
    import base64
    import io

    from PIL import Image

    from jbrain.agent.loop import ToolOutput

    # A 4000x2000 original: the whole view shrinks it to 2000 wide, the top-right quarter
    # comes back as its own 2000x1000 pixels, all of them red.
    img = Image.new("RGB", (4000, 2000), (0, 0, 200))
    img.paste((200, 0, 0), (2000, 0, 4000, 1000))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    tool, ctx = _view_harness(monkeypatch, True, {"a": buf.getvalue()})
    out = await tool({"image_ids": ["a"], "region": [500, 0, 1000, 500]}, ctx)
    assert isinstance(out, ToolOutput) and len(out.images) == 1
    assert "4000x2000" in str(out) and "2000x1000" in str(out)
    assert "about 2.0x the detail" in str(out)
    with Image.open(io.BytesIO(base64.b64decode(out.images[0].data))) as seen:
        assert seen.size == (2000, 1000)
        pixel = seen.convert("RGB").getpixel((1000, 500))
        assert isinstance(pixel, tuple) and pixel[0] > 150 and pixel[2] < 50


async def test_a_small_zoom_is_never_enlarged(monkeypatch) -> None:
    import base64
    import io

    from PIL import Image

    tool, ctx = _view_harness(monkeypatch, True, {"a": _jpeg((9, 9, 9), (800, 600))})
    out = await tool({"image_ids": ["a"], "region": [0, 0, 250, 250]}, ctx)
    assert "same detail" in str(out)
    with Image.open(io.BytesIO(base64.b64decode(out.images[0].data))) as seen:  # type: ignore[attr-defined]
        assert seen.size == (200, 150)


async def test_view_images_refuses_a_bad_region(monkeypatch) -> None:
    tool, ctx = _view_harness(
        monkeypatch, True, {"a": _jpeg((1, 2, 3), (800, 600)), "b": _jpeg((1, 2, 3))}
    )
    assert "four numbers" in await tool({"image_ids": ["a"], "region": [1, 2, 3]}, ctx)
    assert "four numbers" in await tool({"image_ids": ["a"], "region": [1, 2, 3, True]}, ctx)
    assert "x2 > x1" in await tool({"image_ids": ["a"], "region": [500, 0, 400, 10]}, ctx)
    assert "exactly one id" in await tool({"image_ids": ["a", "b"], "region": [0, 0, 9, 9]}, ctx)
    assert "widen it" in await tool({"image_ids": ["a"], "region": [0, 0, 10, 10]}, ctx)
    assert "could not be decoded" in await tool(
        {"image_ids": ["x"], "region": [0, 0, 500, 500]},
        _view_harness(monkeypatch, True, {"x": b"junk"})[1],
    )


def test_a_look_hint_names_only_a_tool_the_turn_holds() -> None:
    from jbrain.agent.chat_images import look_hint

    seeing = look_hint("abc", can_see=True)
    blind = look_hint("abc", can_see=False)
    assert "view_images" in seeing and not any(t in seeing for t in vision_hidden(True))
    assert "analyze_image" in blind and "view_images" not in blind


async def test_a_region_outside_the_image_is_refused_as_such(monkeypatch) -> None:
    tool, ctx = _view_harness(monkeypatch, True, {"a": _jpeg((1, 2, 3), (800, 600))})
    out = await tool({"image_ids": ["a"], "region": [-100, 0, -50, 10]}, ctx)
    assert "outside" in out


async def test_an_id_under_the_wrong_list_still_finds_its_image(monkeypatch) -> None:
    # 2026-12-16: Qwen4 put the owner's attached photo in image_ids, and six zooms missed.
    from jbrain.agent.loop import ToolOutput
    from jbrain.agent.visiontools import build_compare_handlers

    photo = _jpeg((0, 200, 0), (800, 600))
    asked: list[tuple[str, str]] = []

    async def _resolve(image_id, attachment_id, **kw):
        asked.append((image_id, attachment_id))
        if attachment_id == "att1":
            return photo, "sha"
        if attachment_id:
            return f"No attachment {attachment_id} in this chat."
        return f"No image {image_id} in this chat."

    _, ctx = _view_harness(monkeypatch, True, {})
    monkeypatch.setattr("jbrain.agent.visiontools.resolve_source", _resolve)
    handlers = build_compare_handlers(*[None] * 5)  # type: ignore[arg-type]
    out = await handlers["view_images"]({"image_ids": ["att1"], "region": [0, 0, 500, 500]}, ctx)
    assert isinstance(out, ToolOutput) and len(out.images) == 1
    assert asked == [("att1", ""), ("", "att1")]
    # A miss under both kinds reports the kind the model asked for.
    missed = await handlers["view_images"]({"image_ids": ["gone"]}, ctx)
    assert str(missed) == "No image gone in this chat."
    # compare_images resolves through the same path.
    asked.clear()
    await handlers["compare_images"]({"image_ids": ["att1", "gone"], "prompt": "same?"}, ctx)
    assert asked[:2] == [("att1", ""), ("", "att1")]


async def test_a_miss_is_labelled_on_its_row(monkeypatch) -> None:
    from jbrain.agent.loop import ToolOutput

    tool, ctx = _view_harness(monkeypatch, True, {})
    out = await tool({"image_ids": ["zz"]}, ctx)
    assert isinstance(out, ToolOutput) and out.result_brief == "not found"
    assert str(out) == "No image zz in this chat."
