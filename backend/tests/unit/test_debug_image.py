"""The debug console's handle on image generation: the status read, the ComfyUI toggle, and the
probe render. What is pinned is what a session measuring the co-load budget relies on with no
terminal behind it: the probe runs the owner's budgeted path (refused the same way), stores
nothing, and reports what the render cost."""

from __future__ import annotations

import base64
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import HTTPException

from jbrain.api import debug_image
from jbrain.api.images import MAX_IMAGE_BYTES
from jbrain.image_gen import catalog
from jbrain.image_gen.comfyui import ImageGenError
from jbrain.image_gen.fake import FakeImageGen
from jbrain.image_gen.gateway import GatewayStatus
from jbrain.image_gen.render import ImageRenderService
from tests.unit.fakes import FakeComfyUiGateway

PRINCIPAL: Any = SimpleNamespace(id="x", label="l", kind="capability_token")
SETTINGS: Any = SimpleNamespace(comfyui_url="http://comfyui:8188", supervisor_token="t")


class _Repo:
    def __init__(self) -> None:
        self.inserted = 0

    async def insert(self, *_a: object, **_kw: object) -> None:
        self.inserted += 1


class _Blobs:
    def __init__(self) -> None:
        self.puts = 0

    async def put(self, _data: bytes) -> str:
        self.puts += 1
        return "sha"


class _StatusGateway(FakeComfyUiGateway):
    async def status(self) -> GatewayStatus:
        return GatewayStatus(reachable=True, vram_total_gb=124.0, vram_free_gb=40.0)


@pytest.fixture(autouse=True)
def _no_cache_drop(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("jbrain.llm.local_weights.drop_image_model_page_cache", lambda _d: 0.0)


def _provision(root: Path) -> str:
    for model in ("flux2-klein-4b", "flux2-klein-4b-edit"):
        for f in catalog.get(model).files:  # type: ignore[union-attr]
            (root / f.dest_subdir).mkdir(parents=True, exist_ok=True)
            (root / f.dest_subdir / Path(f.repo_path).name).write_bytes(b"w")
    return str(root)


def _request(
    tmp_path: Path, *, free_gb: float = 60.0, imagegen: object | None = None
) -> tuple[Any, _Repo, _Blobs]:
    repo, blobs = _Repo(), _Blobs()
    gateway = _StatusGateway()
    render = ImageRenderService(
        imagegen or FakeImageGen(),  # type: ignore[arg-type]
        blobs,  # type: ignore[arg-type]
        repo,  # type: ignore[arg-type]
        object(),  # type: ignore[arg-type]
        gateway,
        _provision(tmp_path),
        read_memory=lambda: (121.0, 121.0 - free_gb),
        floor_gb=6.0,
    )
    state = SimpleNamespace(image_render=render, comfyui_gateway=gateway)
    return SimpleNamespace(app=SimpleNamespace(state=state), state=SimpleNamespace()), repo, blobs


async def test_probe_renders_without_storing_and_reports_the_cost(tmp_path: Path) -> None:
    request, repo, blobs = _request(tmp_path)
    body = debug_image.ProbeRequest(resolution="small", seed=7, include_png=True)
    out = await debug_image.image_probe(body, request, PRINCIPAL)
    assert (out.model, out.width, out.height, out.seed) == ("flux2-klein-4b", 768, 768, 7)
    assert out.free_before_gb == 60.0 and out.coload_gb == 25.0
    assert out.png_base64  # asked for, so returned
    assert repo.inserted == 0 and blobs.puts == 0, "a probe leaves nothing in the gallery"


async def test_probe_leaves_the_png_out_unless_asked(tmp_path: Path) -> None:
    request, _, _ = _request(tmp_path)
    out = await debug_image.image_probe(debug_image.ProbeRequest(), request, PRINCIPAL)
    assert out.png_base64 is None


async def test_probe_is_refused_by_the_budget_like_any_render(tmp_path: Path) -> None:
    request, _, _ = _request(tmp_path, free_gb=12.0)
    with pytest.raises(HTTPException) as exc:
        await debug_image.image_probe(debug_image.ProbeRequest(), request, PRINCIPAL)
    assert exc.value.status_code == 503 and "6.0 GB free above" in str(exc.value.detail)


async def test_probe_refuses_a_launcher_only_model(tmp_path: Path) -> None:
    """The probe hands its PNG to a token holder; the NSFW model is the owner's screen alone."""
    request, _, _ = _request(tmp_path)
    body = debug_image.ProbeRequest(model="flux2-klein-9b-nsfw", include_png=True)
    with pytest.raises(HTTPException) as exc:
        await debug_image.image_probe(body, request, PRINCIPAL)
    assert exc.value.status_code == 400 and "Image screen only" in str(exc.value.detail)


async def test_the_edit_probe_refuses_the_nsfw_edit(tmp_path: Path) -> None:
    """The edit probe takes uploaded bytes, which the NSFW edit never may."""
    request, _, _ = _request(tmp_path)
    body = debug_image.EditProbeRequest(
        prompt="x", images_base64=["aGk="], model="flux2-klein-9b-nsfw-edit"
    )
    with pytest.raises(HTTPException) as exc:
        await debug_image.image_edit_probe(body, request, PRINCIPAL)
    assert exc.value.status_code == 400 and "Image screen only" in str(exc.value.detail)


async def test_probe_maps_the_other_failures(tmp_path: Path) -> None:
    request, _, _ = _request(tmp_path)
    with pytest.raises(HTTPException) as exc:
        await debug_image.image_probe(
            debug_image.ProbeRequest(resolution="huge"), request, PRINCIPAL
        )
    assert exc.value.status_code == 400

    class _Broken(FakeImageGen):
        async def generate(self, *_a: object, **_kw: object) -> bytes:
            raise ImageGenError("boom")

    broken, _, _ = _request(tmp_path, imagegen=_Broken())
    with pytest.raises(HTTPException) as exc:
        await debug_image.image_probe(debug_image.ProbeRequest(), broken, PRINCIPAL)
    assert exc.value.status_code == 502


async def test_probe_409_when_image_hosting_is_off() -> None:
    request: Any = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace()), state=SimpleNamespace()
    )
    with pytest.raises(HTTPException) as exc:
        await debug_image.image_probe(debug_image.ProbeRequest(), request, PRINCIPAL)
    assert exc.value.status_code == 409


async def test_status_reports_models_and_the_room_above_the_floor(tmp_path: Path) -> None:
    # The render service's own reader: the status shows what admission would decide on.
    request, _, _ = _request(tmp_path, free_gb=34.0)
    out = await debug_image.image_status(request, SETTINGS, PRINCIPAL)
    assert out.enabled and out.reachable
    assert {m.id: m.installed for m in out.models} == {
        "flux2-klein-4b": True,
        "flux2-klein-4b-edit": True,
        # The helper provisions the 4B's files only.
        "flux2-klein-9b": False,
        "flux2-klein-9b-nsfw": False,
        "flux2-klein-9b-nsfw-edit": False,
        "flux2-klein-9b-edit": False,
        "ace-step-1.5-turbo": False,
        "ace-step-1.5-xl-turbo": False,
        "yue2-3b": False,
    }
    assert out.free_gb == 34.0 and out.room_gb == 28.0


async def test_status_when_hosting_is_off() -> None:
    request: Any = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace()), state=SimpleNamespace()
    )
    out = await debug_image.image_status(request, SETTINGS, PRINCIPAL)
    assert not out.enabled and not out.reachable
    assert all(not m.installed for m in out.models)
    assert out.free_gb is None and out.room_gb is None


@pytest.mark.parametrize("action", ["start", "stop"])
async def test_service_toggle_proxies_to_the_supervisor(action: str) -> None:
    seen: list[tuple[str, Any]] = []

    def handle(req: httpx.Request) -> httpx.Response:
        seen.append((req.url.path, req.content))
        return httpx.Response(202, json={})

    supervisor = httpx.AsyncClient(
        base_url="http://supervisor:9000", transport=httpx.MockTransport(handle)
    )
    request: Any = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(supervisor_client=supervisor)),
        state=SimpleNamespace(),
    )
    out = await debug_image.image_service(action, request, SETTINGS, PRINCIPAL)  # type: ignore[arg-type]
    assert out == {"service": "comfyui", "action": action}
    assert [path for path, _ in seen] == [f"/{action}"]


async def test_provision_from_a_token_proxies_the_oneshot() -> None:
    seen: list[str] = []

    def handle(req: httpx.Request) -> httpx.Response:
        seen.append(req.url.path)
        return httpx.Response(202, json={"oneshot": "jbrain-image-provision-1"})

    supervisor = httpx.AsyncClient(
        base_url="http://supervisor:9000", transport=httpx.MockTransport(handle)
    )
    request: Any = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(supervisor_client=supervisor)),
        state=SimpleNamespace(),
    )
    out = await debug_image.image_provision(request, SETTINGS, PRINCIPAL)  # type: ignore[arg-type]
    assert out == {"oneshot": "jbrain-image-provision-1"}
    await debug_image.image_provision_state(request, SETTINGS, PRINCIPAL)  # type: ignore[arg-type]
    assert seen == ["/image-provision", "/image-provision/status"]


async def test_an_opt_in_model_downloads_from_a_token() -> None:
    """Y1 runs on the box through the debug API, so YuE2 installs from a token too."""
    seen: list[tuple[str, object]] = []

    def handle(req: httpx.Request) -> httpx.Response:
        if req.method == "GET":
            return httpx.Response(200, json={"state": "none", "target": None})
        seen.append((req.url.path, json.loads(req.content)))
        return httpx.Response(202, json={"oneshot": "jbrain-image-provision-1"})

    supervisor = httpx.AsyncClient(
        base_url="http://supervisor:9000", transport=httpx.MockTransport(handle)
    )
    request: Any = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(supervisor_client=supervisor, image_render=None)),
        state=SimpleNamespace(),
    )
    out = await debug_image.image_model_change(
        "yue2-3b",
        "download",
        request,
        SETTINGS,  # type: ignore[arg-type]
        PRINCIPAL,
    )
    assert out == {"oneshot": "jbrain-image-provision-1"}
    assert seen == [("/image-provision", {"ids": ["yue2-3b"], "remove": False})]


PNG = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\0" * 32).decode()


async def test_edit_probe_paints_against_references_without_storing(tmp_path: Path) -> None:
    gen = FakeImageGen()
    request, repo, blobs = _request(tmp_path, imagegen=gen)
    body = debug_image.EditProbeRequest(prompt="her, on the bridge", images_base64=[PNG] * 3)
    out = await debug_image.image_edit_probe(body, request, PRINCIPAL)
    assert out.model == "flux2-klein-4b-edit" and out.png_base64
    # The first is the picture edited, the rest ride as references.
    assert len(gen.last_sources) == 3
    assert repo.inserted == 0 and blobs.puts == 0, "a probe leaves nothing in the gallery"
    # A model that is not an edit model is the caller's mistake.
    wrong = debug_image.EditProbeRequest(prompt="x", images_base64=[PNG], model="flux2-klein-4b")
    with pytest.raises(HTTPException) as exc:
        await debug_image.image_edit_probe(wrong, request, PRINCIPAL)
    assert exc.value.status_code == 400


@pytest.mark.parametrize(
    ("image", "why"),
    [
        ("not base64!", "not valid base64"),
        (base64.b64encode(b"hello").decode(), "not a PNG"),
        (
            base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\0" * (MAX_IMAGE_BYTES - 7)).decode(),
            "too large",
        ),
    ],
)
async def test_edit_probe_refuses_what_is_not_an_image(
    tmp_path: Path, image: str, why: str
) -> None:
    request, _, _ = _request(tmp_path)
    body = debug_image.EditProbeRequest(prompt="x", images_base64=[image])
    with pytest.raises(HTTPException) as exc:
        await debug_image.image_edit_probe(body, request, PRINCIPAL)
    assert exc.value.status_code == 400 and why in str(exc.value.detail)


def test_edit_probe_takes_at_most_the_edit_graphs_images() -> None:
    with pytest.raises(ValueError, match="at most 3"):
        debug_image.EditProbeRequest(prompt="x", images_base64=[PNG] * 4)
    # A string far past the upload cap is refused before it is decoded.
    with pytest.raises(ValueError, match="at most"):
        debug_image.EditProbeRequest(prompt="x", images_base64=["A" * (MAX_IMAGE_BYTES * 2)])


async def test_edit_probe_maps_failures(tmp_path: Path) -> None:
    class _Broken(FakeImageGen):
        async def edit(self, *_a: object, **_kw: object) -> bytes:
            raise ImageGenError("boom")

    broken, _, _ = _request(tmp_path, imagegen=_Broken())
    body = debug_image.EditProbeRequest(prompt="x", images_base64=[PNG])
    with pytest.raises(HTTPException) as exc:
        await debug_image.image_edit_probe(body, broken, PRINCIPAL)
    assert exc.value.status_code == 502
    request, _, _ = _request(tmp_path, free_gb=12.0)
    with pytest.raises(HTTPException) as exc:
        await debug_image.image_edit_probe(body, request, PRINCIPAL)
    assert exc.value.status_code == 503
    off: Any = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace()), state=SimpleNamespace()
    )
    with pytest.raises(HTTPException) as exc:
        await debug_image.image_edit_probe(body, off, PRINCIPAL)
    assert exc.value.status_code == 409
