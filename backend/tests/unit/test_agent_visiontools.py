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
from jbrain.agent.toolregistry import RegisteredTool, ToolRegistry, load_registry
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

    async def _persist(maker, ctx, blobs, repo, *, data, provenance, model, prompt):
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

    router = _Router()
    handlers = build_compare_handlers(*cast(Any, (router, None, None, None, None)))
    out = await handlers["compare_images"](
        {"image_ids": ["a", "b"], "prompt": "which is redder?"}, cast(ToolContext, _Ctx())
    )
    assert isinstance(out, ToolOutput) and len(out.images) == 2
    assert router.calls == [] and stored == ["which is redder?"]
