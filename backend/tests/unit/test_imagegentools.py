"""analyze_image tool wiring (no DB): the sidecar is dropped when ComfyUI is unconfigured
(graceful degrade), and when present it is a jerv-only `web`-class READ — the curator
(the default knowledge agent) is never offered it. Image GENERATION/editing is a separate
agent pair on the shared render core (handlers in tests/unit/test_imagemaketools.py; the
core in tests/unit/test_image_render.py; the render helpers are pinned below against
`jbrain.image_gen.render`).

The handler behavior (vision read, source resolution, error paths) is covered against real
Postgres in tests/integration/test_imagegentools_pg.py."""

from pathlib import Path
from typing import Any, cast

from jbrain.agent.agents import JERV_TOOLS
from jbrain.agent.readtools import OPTIONAL_IMAGE_TOOLS, TOOLS_DIR
from jbrain.agent.toolfile import load_tool
from jbrain.agent.toolregistry import RegisteredTool, ToolRegistry, load_registry
from jbrain.llm import LlmRouter


async def _noop(_arguments: dict, _ctx: Any) -> str:
    return ""


class _VisionRouter:
    """A stand-in router that only answers supports_vision — records what it was asked."""

    def __init__(self, vision: bool) -> None:
        self._vision = vision
        self.checked: list[tuple[str, str | None]] = []

    async def supports_vision(self, task: str, spec_override: str | None = None) -> bool:
        self.checked.append((task, spec_override))
        return self._vision


async def test_vision_read_reuses_a_vision_capable_pick_else_the_default_route() -> None:
    """analyze_image's vision read reuses the conversation's own model ONLY when that pick can
    see (no residency swap); a text-only pick or no pick falls back to the agent.vision route."""
    from jbrain.agent.chat_images import vision_read_spec

    # A vision-capable omnibox pick → reuse it (the read runs on the resident turn model).
    seeing = cast(LlmRouter, _VisionRouter(vision=True))
    assert await vision_read_spec(seeing, "local:qwen3.8-27b") == "local:qwen3.8-27b"
    assert cast(_VisionRouter, seeing).checked == [("agent.vision", "local:qwen3.8-27b")]

    # A text-only pick can't see → None, so the separate vision route (its point) applies.
    blind = cast(LlmRouter, _VisionRouter(vision=False))
    assert await vision_read_spec(blind, "local:gpt-oss-120b") is None

    # No pick at all → None without even probing (the default route already fits).
    unasked = _VisionRouter(vision=True)
    assert await vision_read_spec(cast(LlmRouter, unasked), None) is None
    assert unasked.checked == []


def test_analyze_image_sidecar_is_a_web_read_not_side_effecting() -> None:
    """analyze_image is jerv-only (`web`) but a READ: it produces no stored image, so it is
    not side-effecting."""
    tf = load_tool(TOOLS_DIR / "analyze_image.tool")
    assert tf.spec.permission == "web"
    assert tf.spec.side_effecting is False
    assert tf.spec.params["required"] == ["prompt"]


def test_the_klein_pair_are_side_effecting_web_tools_that_name_their_resolution() -> None:
    """generate_image/edit_image are back as jerv tools on the shared render core (owner,
    2026-12-13). Each stores an image (side-effecting), costs a render (expensive), and must
    name its resolution on every call. All three image tools drop together when ComfyUI is
    unconfigured."""
    for name in ("generate_image", "edit_image"):
        tf = load_tool(TOOLS_DIR / f"{name}.tool")
        assert tf.spec.permission == "web"
        assert tf.spec.side_effecting is True
        assert tf.spec.cost_class == "expensive"
        assert set(tf.spec.params["required"]) == {"prompt", "resolution"}
        assert name in JERV_TOOLS
    assert frozenset({"analyze_image", "generate_image", "edit_image"}) == OPTIONAL_IMAGE_TOOLS


def test_optional_sidecars_dropped_when_unconfigured(tmp_path: Path) -> None:
    """`load_registry(optional=...)` drops an optional sidecar that has no handler (ComfyUI
    unset) rather than failing — so the registry never advertises an unbacked tool."""
    (tmp_path / "analyze_image.tool").write_text(
        (TOOLS_DIR / "analyze_image.tool").read_text(encoding="utf-8"), encoding="utf-8"
    )
    (tmp_path / "search.tool").write_text(
        (TOOLS_DIR / "search.tool").read_text(encoding="utf-8"), encoding="utf-8"
    )
    registry = load_registry(tmp_path, {"search": _noop}, optional=OPTIONAL_IMAGE_TOOLS)
    assert "search" in registry
    assert "analyze_image" not in registry  # optional + no handler → dropped


def test_optional_sidecar_with_handler_is_kept(tmp_path: Path) -> None:
    """An optional sidecar WITH a handler (ComfyUI configured) still binds normally."""
    (tmp_path / "analyze_image.tool").write_text(
        (TOOLS_DIR / "analyze_image.tool").read_text(encoding="utf-8"), encoding="utf-8"
    )
    registry = load_registry(tmp_path, {"analyze_image": _noop}, optional=OPTIONAL_IMAGE_TOOLS)
    assert "analyze_image" in registry


def test_analyze_image_is_jerv_only_not_curator() -> None:
    """The `web` class is opt-in: the curator (allow=None) is never offered the sidecar,
    while jerv (allowlisting it via JERV_TOOLS) is."""
    registry = ToolRegistry(
        [RegisteredTool(toolfile=load_tool(TOOLS_DIR / "analyze_image.tool"), handler=_noop)]
    )

    curator_offered = registry.allowed_names(scopes=("general", "health", "finance", "location"))
    assert "analyze_image" not in curator_offered

    jerv_offered = registry.allowed_names(scopes=(), allow=JERV_TOOLS)
    assert "analyze_image" in jerv_offered


# --- the launcher's render helpers (jbrain.image_gen.render) ----------------
# These used to be pinned through the agent gen tools; the agent path is gone but the
# Images launcher still drives the same core, so the helper contracts stay pinned here.


def test_dims_scale_with_resolution_and_stay_multiples_of_64() -> None:
    """aspect sets the ratio, resolution the size; medium is the 1024 default and the
    three presets all land on multiples of 64 (FLUX.2's 16-px latent patch, with margin)."""
    from jbrain.image_gen.render import _dims

    assert _dims("square", "medium") == (1024, 1024)  # the default size
    assert _dims(None, None) == (1024, 1024)  # square + medium are the fallbacks
    assert _dims("portrait", "small") == (576, 768)
    assert _dims("landscape", "large") == (1280, 960)
    assert _dims("square", "tiny") == (512, 512)  # the portrait/scene-thumbnail size
    assert _dims("portrait", "tiny") == (384, 512)
    # 16:9 presets: the long edge is the resolution edge, the short snapped to a /64.
    assert _dims("wide", "medium") == (1024, 576)
    assert _dims("tall", "medium") == (576, 1024)
    for aspect in ("square", "portrait", "landscape", "tall", "wide"):
        for resolution in ("tiny", "small", "medium", "large"):
            w, h = _dims(aspect, resolution)  # type: ignore[misc]
            assert w % 64 == 0 and h % 64 == 0


def test_dims_reject_unknown_aspect_or_resolution() -> None:
    # A bad value in either axis is a clean None the caller turns into a validation error.
    from jbrain.image_gen.render import _dims

    assert _dims("hexagon", "medium") is None
    assert _dims("square", "gigantic") is None


def test_megapixels_match_the_generate_pixel_counts() -> None:
    """One resolution is one activation/decode cost whichever way the image is made, so the
    edit budget tracks the generate edge squared."""
    from jbrain.image_gen.render import _RESOLUTIONS, _megapixels

    assert _megapixels(None) == _megapixels("medium") == 1.0
    for edge, megapixels in _RESOLUTIONS.values():
        assert abs(edge * edge / 1e6 - megapixels) < 0.1


def test_is_uuid_accepts_real_ids_and_rejects_a_guessed_one() -> None:
    """Source ids are uuid PKs; a non-uuid (a model guessing "latest") is rejected so the
    lookup never hands the DB a bad argument and leaks a raw error to the model."""
    from jbrain.agent.chat_images import _is_uuid

    assert _is_uuid("852c8203-6742-481a-b284-2771037d8916") is True
    assert _is_uuid("latest") is False
    assert _is_uuid("") is False
    assert _is_uuid("x") is False


def test_png_dims_reads_the_ihdr_and_rejects_non_png() -> None:
    """The recorded output size comes from the PNG's IHDR (an edit's source-scaled
    output differs from the requested preset); a non-PNG falls through to None."""
    from jbrain.image_gen.fake import _png_with_dims
    from jbrain.image_gen.render import _png_dims

    assert _png_dims(_png_with_dims(1264, 948)) == (1264, 948)
    assert _png_dims(b"not a png at all, just bytes") is None
    assert _png_dims(b"\x89PNG\r\n\x1a\n") is None  # signature only, no IHDR dims


async def test_a_seeing_model_reads_the_image_itself(monkeypatch) -> None:
    """On a vision route analyze_image hands the picture to the turn model and asks no
    second model to describe it (the owner, 2026-12-13: a vision-native model handles it)."""
    import base64
    import io
    from dataclasses import dataclass, field

    from PIL import Image

    from jbrain.agent.imagegentools import build_image_handlers
    from jbrain.agent.loop import ToolContext, ToolOutput
    from jbrain.db.session import SessionContext

    buf = io.BytesIO()
    Image.new("RGB", (3000, 2000), (10, 120, 60)).save(buf, format="JPEG")
    photo = buf.getvalue()

    async def _resolve(image_id, attachment_id, **kw):
        return photo, "sha"

    monkeypatch.setattr("jbrain.agent.imagegentools.resolve_source", _resolve)

    class _Router:
        calls: list[str] = []

        async def supports_vision(self, task: str, spec_override: str | None = None) -> bool:
            return True

        async def complete(self, task: str, **kw: Any):
            self.calls.append(task)
            return type("R", (), {"text": "a green field"})()

    @dataclass
    class _Ctx:
        session: SessionContext = field(
            default_factory=lambda: SessionContext(principal_id="owner", principal_kind="owner")
        )
        agent_session_id: str | None = "sess-1"
        model_override: str | None = None
        on_box: bool = False
        can_see_images: bool = True
        depth: int = 0

    router = _Router()
    handlers = build_image_handlers(*cast(Any, (None, None, None, None, router)), rapidocr=None)
    out = await handlers["analyze_image"](
        {"source_attachment_id": "att-1", "prompt": "what is it?"},
        cast(ToolContext, _Ctx()),
    )
    assert isinstance(out, ToolOutput) and len(out.images) == 1
    assert router.calls == []
    # The file's real size, not the 2048 view: positions are read off the picture.
    assert "attached (3000x2000 px)" in out
    with Image.open(io.BytesIO(base64.b64decode(out.images[0].data))) as seen:
        assert max(seen.size) == 2000
    blind = await handlers["analyze_image"](
        {"source_attachment_id": "att-1", "prompt": "what is it?"},
        cast(ToolContext, _Ctx(can_see_images=False)),
    )
    assert "a green field" in blind and router.calls == ["agent.vision"]
