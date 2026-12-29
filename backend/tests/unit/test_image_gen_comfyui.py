"""ComfyUiImageGen against a mocked httpx transport — no live ComfyUI, no network
(rule #5 / DEVELOPMENT.md "no network in tests"). The route a real ComfyUI takes
is scripted by a handler: submit -> poll(history) -> view, plus the edit upload."""

import json
from collections.abc import AsyncIterator

import httpx
import pytest
from websockets.asyncio.server import serve

from jbrain.image_gen import stage
from jbrain.image_gen.comfyui import (
    ComfyUiImageGen,
    EditSpec,
    GenSpec,
    ImageGenError,
    ImageGenInterrupted,
    ImageGenTimeout,
    _parse_preview,
)
from jbrain.image_gen.fake import FakeImageGen

BASE = "http://comfyui:8188"
PNG = b"\x89PNG\r\n\x1a\n" + b"the-rendered-bytes"

GEN = GenSpec(prompt="a cat", width=768, height=512, steps=4, seed=42, model="flux2-klein-4b")
EDIT = EditSpec(prompt="add a hat", steps=4, seed=7, model="flux2-klein-4b-edit", megapixels=1.6)

_OUT_IMAGE = {"filename": "out.png", "subfolder": "", "type": "output"}
_HISTORY_DONE = {"abc123": {"outputs": {"7": {"images": [_OUT_IMAGE]}}}}


def _client(handler, **kwargs) -> ComfyUiImageGen:  # type: ignore[no-untyped-def]
    """A driver whose HTTP is the handler and whose poll sleep is a no-op, so the
    timeout path runs without real waits. A fake monotonic clock can be injected."""

    async def _no_sleep(_: float) -> None:
        return None

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return ComfyUiImageGen(BASE, http, sleep=_no_sleep, **kwargs)


async def test_generate_submit_poll_view_happy_path() -> None:
    calls: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(f"{request.method} {request.url.path}")
        if request.url.path == "/prompt":
            return httpx.Response(200, json={"prompt_id": "abc123"})
        if request.url.path == "/history/abc123":
            return httpx.Response(200, json=_HISTORY_DONE)
        if request.url.path == "/view":
            assert request.url.params["filename"] == "out.png"
            return httpx.Response(200, content=PNG)
        return httpx.Response(404)

    out = await _client(handle).generate(GEN)
    assert out == PNG
    # No source upload on a text->image generation; the three stages ran in order.
    assert calls == ["POST /prompt", "GET /history/abc123", "GET /view"]


def _recording(seen: dict, uploads: list[bytes] | None = None):  # type: ignore[no-untyped-def]
    """A ComfyUI that records the submitted graph (and any uploads, named in1.png, in2.png…)."""

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/upload/image":
            if uploads is not None:
                uploads.append(request.content)
            n = len(uploads) if uploads is not None else 1
            return httpx.Response(200, json={"name": f"in{n}.png"})
        if request.url.path == "/prompt":
            seen["wf"] = json.loads(request.content)["prompt"]
            return httpx.Response(200, json={"prompt_id": "abc123"})
        if request.url.path == "/history/abc123":
            return httpx.Response(200, json=_HISTORY_DONE)
        return httpx.Response(200, content=PNG)

    return handle


async def test_generate_fills_prompt_seed_steps_and_dims() -> None:
    """The klein graph splits the sampler: the seed is RandomNoise's, the steps the
    Flux2Scheduler's, and the dims go to BOTH the latent and the scheduler (whose sigma shift
    depends on resolution)."""
    seen: dict = {}
    await _client(_recording(seen)).generate(GEN)
    wf = seen["wf"]
    assert wf["4"]["inputs"]["text"] == "a cat"
    assert wf["10"]["inputs"]["noise_seed"] == 42
    assert wf["8"]["inputs"]["steps"] == 4
    for node in ("9", "8"):
        assert wf[node]["inputs"]["width"] == 768 and wf[node]["inputs"]["height"] == 512


async def test_generate_graph_is_the_distilled_klein_graph() -> None:
    """The weights the catalog downloads, CFG 1 with a zeroed negative (the distilled model's
    setting), and a tiled decode to keep the decode peak inside the co-load budget."""
    seen: dict = {}
    await _client(_recording(seen)).generate(GEN)
    wf = seen["wf"]
    assert wf["1"]["inputs"]["unet_name"] == "flux-2-klein-4b.safetensors"
    assert wf["2"]["inputs"]["clip_name"] == "qwen_3_4b.safetensors"
    assert wf["2"]["inputs"]["type"] == "flux2"
    assert wf["3"]["inputs"]["vae_name"] == "flux2-vae.safetensors"
    assert wf["6"]["inputs"]["cfg"] == 1
    assert wf["5"]["class_type"] == "ConditioningZeroOut"
    assert wf["6"]["inputs"]["negative"] == ["5", 0]
    assert wf["12"]["class_type"] == "VAEDecodeTiled"


async def test_the_hd_graphs_are_the_4b_graphs_on_gguf_loaders() -> None:
    """The 9B reuses every slot binding of the 4B's graphs: only nodes 1 and 2 change, to the
    ComfyUI-GGUF loaders naming the quantized files."""
    import dataclasses

    seen: dict = {}
    await _client(_recording(seen)).generate(dataclasses.replace(GEN, model="flux2-klein-9b"))
    wf = seen["wf"]
    assert wf["1"] == {
        "inputs": {"unet_name": "flux-2-klein-9b-Q6_K.gguf"},
        "class_type": "UnetLoaderGGUF",
        "_meta": {"title": "Load Diffusion Model (GGUF)"},
    }
    assert wf["2"]["class_type"] == "CLIPLoaderGGUF"
    assert wf["2"]["inputs"] == {"clip_name": "Qwen3-8B-Q6_K.gguf", "type": "flux2"}
    assert wf["4"]["inputs"]["text"] == "a cat" and wf["10"]["inputs"]["noise_seed"] == 42
    assert wf["9"]["inputs"]["width"] == 768

    edit_seen: dict = {}
    hd_edit = dataclasses.replace(EDIT, model="flux2-klein-9b-edit")
    await _client(_recording(edit_seen, [])).edit(hd_edit, b"src")
    ewf = edit_seen["wf"]
    assert ewf["1"]["class_type"] == "UnetLoaderGGUF" and ewf["2"]["class_type"] == "CLIPLoaderGGUF"
    assert ewf["8"]["inputs"]["text"] == "add a hat" and ewf["5"]["inputs"]["megapixels"] == 1.6


async def test_generate_unknown_model_raises_rather_than_running_the_wrong_graph() -> None:
    import dataclasses

    gen = _client(lambda r: httpx.Response(404))
    with pytest.raises(ImageGenError):
        await gen.generate(dataclasses.replace(GEN, model="qwen-image-2512"))


async def test_edit_uploads_source_then_renders() -> None:
    uploaded: list[bytes] = []
    seen: dict = {}
    source = b"\x89PNG\r\n\x1a\nsource"
    out = await _client(_recording(seen, uploaded)).edit(EDIT, source)
    assert out == PNG
    wf = seen["wf"]
    # The source bytes were uploaded and the returned server name fed the graph.
    assert uploaded and source in uploaded[0]
    assert wf["4"]["inputs"]["image"] == "in1.png"
    # The resolution's total-pixel budget reached the scale node; the prompt, seed and steps
    # their own nodes.
    assert wf["5"]["inputs"]["megapixels"] == 1.6
    assert wf["8"]["inputs"]["text"] == "add a hat"
    assert wf["16"]["inputs"]["noise_seed"] == 7
    assert wf["14"]["inputs"]["steps"] == 4


async def test_edit_graph_references_the_source_on_both_guider_sides() -> None:
    """Klein is told what to edit by a ReferenceLatent of the encoded source on the positive
    AND the zeroed negative, and the latent/scheduler size follows the scaled source."""
    seen: dict = {}
    await _client(_recording(seen, [])).edit(EDIT, b"src")
    wf = seen["wf"]
    guider = wf["12"]["inputs"]
    for side, conditioning in (("positive", ["8", 0]), ("negative", ["9", 0])):
        ref = wf[guider[side][0]]
        assert ref["class_type"] == "ReferenceLatent"
        assert ref["inputs"] == {"conditioning": conditioning, "latent": ["7", 0]}
    assert wf["15"]["inputs"]["width"] == ["6", 0] and wf["14"]["inputs"]["height"] == ["6", 1]


async def test_edit_unknown_model_raises_rather_than_running_the_wrong_graph() -> None:
    import dataclasses

    gen = _client(lambda r: httpx.Response(404))
    with pytest.raises(ImageGenError):
        await gen.edit(dataclasses.replace(EDIT, model="qwen-image-edit"), b"src")


async def test_edit_with_reference_images_chains_a_reference_latent_per_image() -> None:
    """Multi-image edit: every image is uploaded, and each reference gets its own
    LoadImage→scale→VAEEncode chain folded into BOTH guider inputs as one more
    ReferenceLatent — the primary's references stay innermost, so it is still what is edited."""
    uploaded: list[bytes] = []
    seen: dict = {}
    out = await _client(_recording(seen, uploaded)).edit(
        EDIT, b"primary", extra_sources=[b"ref-a", b"ref-b"]
    )
    assert out == PNG
    assert len(uploaded) == 3  # primary + 2 references each uploaded
    wf = seen["wf"]
    for side, primary_ref in (("positive", "10"), ("negative", "11")):
        outer = wf[wf["12"]["inputs"][side][0]]  # the last reference added (ref 3)
        inner = wf[outer["inputs"]["conditioning"][0]]  # ref 2
        assert outer["class_type"] == inner["class_type"] == "ReferenceLatent"
        assert inner["inputs"]["conditioning"] == [primary_ref, 0]
        for ref, name in ((inner, "in2.png"), (outer, "in3.png")):
            encode = wf[ref["inputs"]["latent"][0]]
            assert encode["class_type"] == "VAEEncode"
            assert encode["inputs"]["vae"] == ["3", 0]
            scale = wf[encode["inputs"]["pixels"][0]]
            assert scale["class_type"] == "ImageScaleToTotalPixels"
            assert scale["inputs"]["megapixels"] == 1.6
            assert wf[scale["inputs"]["image"][0]]["inputs"]["image"] == name


async def test_await_polls_until_outputs_appear() -> None:
    polls = {"n": 0}

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/prompt":
            return httpx.Response(200, json={"prompt_id": "abc123"})
        if request.url.path == "/history/abc123":
            polls["n"] += 1
            # Queued (empty), then running (no outputs), then done.
            if polls["n"] == 1:
                return httpx.Response(200, json={})
            if polls["n"] == 2:
                return httpx.Response(200, json={"abc123": {"outputs": {}}})
            return httpx.Response(200, json=_HISTORY_DONE)
        return httpx.Response(200, content=PNG)

    out = await _client(handle).generate(GEN)
    assert out == PNG and polls["n"] == 3


async def test_timeout_when_history_never_completes() -> None:
    clock = {"t": 0.0}

    def tick() -> float:
        clock["t"] += 1.0  # each monotonic read advances a second; budget=2.5s
        return clock["t"]

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/prompt":
            return httpx.Response(200, json={"prompt_id": "abc123"})
        # Always still queued — outputs never arrive.
        return httpx.Response(200, json={"abc123": {"outputs": {}}})

    gen = _client(handle, timeout=2.5, monotonic=tick)
    with pytest.raises(ImageGenTimeout):
        await gen.generate(GEN)


async def test_submit_error_payload_raises_image_gen_error() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        # ComfyUI rejects an invalid graph with node_errors and no prompt_id.
        return httpx.Response(200, json={"error": "bad node", "node_errors": {}})

    with pytest.raises(ImageGenError):
        await _client(handle).generate(GEN)


async def test_runtime_error_status_fails_fast_not_timeout() -> None:
    # A node that errors mid-run leaves status_str="error" + empty outputs; this
    # must raise ImageGenError immediately, not poll out the whole timeout budget.
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/prompt":
            return httpx.Response(200, json={"prompt_id": "abc123"})
        return httpx.Response(
            200,
            json={"abc123": {"status": {"status_str": "error"}, "outputs": {}}},
        )

    with pytest.raises(ImageGenError):
        await _client(handle).generate(GEN)


async def test_an_interrupted_run_on_the_polled_path_is_an_interrupt() -> None:
    """The render service's floor watchdog interrupts ComfyUI; the plain (no progress) path
    polls history, where an interrupt is an error status. It must read as an interrupt."""

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/prompt":
            return httpx.Response(200, json={"prompt_id": "abc123"})
        status = {
            "status_str": "error",
            "messages": [["execution_start", {}], ["execution_interrupted", {"node_id": "11"}]],
        }
        return httpx.Response(200, json={"abc123": {"status": status, "outputs": {}}})

    with pytest.raises(ImageGenInterrupted):
        await _client(handle).generate(GEN)


async def test_empty_view_body_raises_image_gen_error() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/prompt":
            return httpx.Response(200, json={"prompt_id": "abc123"})
        if request.url.path == "/history/abc123":
            return httpx.Response(200, json=_HISTORY_DONE)
        return httpx.Response(200, content=b"")

    with pytest.raises(ImageGenError):
        await _client(handle).generate(GEN)


async def test_http_error_raises_image_gen_error() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500)

    with pytest.raises(ImageGenError):
        await _client(handle).generate(GEN)


# --- the live (WebSocket) path --------------------------------------------------

PID = "abc123"


def _prog(value: int, total: int, prompt_id: str = PID, node: str | None = None) -> str:
    data: dict[str, object] = {"value": value, "max": total, "prompt_id": prompt_id}
    if node is not None:
        data["node"] = node
    return json.dumps({"type": "progress", "data": data})


def _executing_null(prompt_id: str = PID) -> str:
    return json.dumps({"type": "executing", "data": {"node": None, "prompt_id": prompt_id}})


def _preview_frame(image: bytes) -> bytes:
    # ComfyUI binary preview: [uint32 event=1][uint32 image-type=1(JPEG)][bytes].
    return (1).to_bytes(4, "big") + (1).to_bytes(4, "big") + image


class _FakeWs:
    """An async-iterable of scripted ws frames (str text / bytes binary)."""

    def __init__(self, frames: list[str | bytes]) -> None:
        self._frames = frames

    def __aiter__(self) -> AsyncIterator[str | bytes]:
        async def gen() -> AsyncIterator[str | bytes]:
            for f in self._frames:
                yield f

        return gen()


def _bare() -> ComfyUiImageGen:
    http = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(404)))
    return ComfyUiImageGen(BASE, http)


async def test_drive_ws_relays_each_preview_under_its_own_step() -> None:
    # ComfyUI sends a step's progress message, then that step's preview. Pairing a tick with
    # the preview already in hand showed every step the one before it and never the last.
    ticks: list[tuple[int, int, bytes | None]] = []
    frames: list[str | bytes] = [
        _preview_frame(b"stray"),  # before any step: nothing to file it under
        _prog(1, 4),
        _preview_frame(b"jpeg-1"),
        _prog(2, 4),
        _prog(2, 4),  # a duplicate of the same step — suppressed, not a redundant tick
        _preview_frame(b"jpeg-2"),
        _prog(3, 4),
        _preview_frame(b"jpeg-3"),
        _prog(4, 4),
        _preview_frame(b"jpeg-4"),
        _executing_null(),
    ]
    await _bare()._drive_ws(_FakeWs(frames), PID, lambda s, t, p: ticks.append((s, t, p)))
    assert ticks == [
        (1, 4, None),
        (1, 4, b"jpeg-1"),
        (2, 4, None),
        (2, 4, b"jpeg-2"),
        (3, 4, None),
        (3, 4, b"jpeg-3"),
        (4, 4, None),
        (4, 4, b"jpeg-4"),
    ]


async def test_drive_ws_ignores_another_runs_messages() -> None:
    ticks: list[int] = []
    frames: list[str | bytes] = [_prog(10, 20, "other-run"), _prog(5, 20), _executing_null()]
    await _bare()._drive_ws(_FakeWs(frames), PID, lambda s, t, p: ticks.append(s))
    assert ticks == [5]  # the foreign prompt_id's progress was skipped


async def test_drive_ws_drops_the_decoders_tile_ticks() -> None:
    # The tiled VAE decode reports its own 1..N progress after the sampler ends; relayed, it
    # restarted the live card at "step 1 / 40". Only the sampler node's ticks pass.
    ticks: list[tuple[int, int]] = []
    frames: list[str | bytes] = [
        _prog(2, 4, node="17"),
        _prog(4, 4, node="17"),
        _prog(1, 40, node="18"),
        _prog(40, 40, node="18"),
        _executing_null(),
    ]
    await _bare()._drive_ws(
        _FakeWs(frames), PID, lambda s, t, p: ticks.append((s, t)), samplers=frozenset({"17"})
    )
    assert ticks == [(2, 4), (4, 4)]


async def test_drive_ws_tells_the_stage_what_runs_before_and_after_the_steps() -> None:
    # ACE-Step's planner writes 2,400 tokens under the text encode before the sampler's first
    # step: that count reaches the render's stage, never the steps' bar.
    class Sink:
        started = False

        def __init__(self) -> None:
            self.seen: list[tuple[str, int, int, bool]] = []

        def stage(self, label: str, done: int, total: int, *, before_start: bool) -> None:
            self.seen.append((label, done, total, before_start))

        def load(self, loaded_gb: float, of_gb: float) -> None:
            raise AssertionError("ComfyUI reports no load size")

    def executing(node: str) -> str:
        return json.dumps({"type": "executing", "data": {"node": node, "prompt_id": PID}})

    classes = {
        "1": "UNETLoader",
        "5": "TextEncodeAceStepAudio1.5",
        "8": "KSampler",
        "9": "VAEDecodeAudio",
        "10": "SaveAudioMP3",
        "4": "ModelSamplingAuraFlow",
    }
    ticks: list[tuple[int, int]] = []
    frames: list[str | bytes] = [
        executing("1"),
        executing("5"),
        _prog(824, 2400, node="5"),
        executing("4"),
        executing("8"),
        _prog(1, 8, node="8"),
        executing("9"),
        _prog(10, 40, node="9"),
        executing("10"),
        _executing_null(),
    ]
    sink = Sink()
    with stage.reporting(sink):
        await _bare()._drive_ws(
            _FakeWs(frames),
            PID,
            lambda s, t, p: ticks.append((s, t)),
            samplers=frozenset({"8"}),
            classes=classes,
        )
    assert ticks == [(1, 8)]
    assert sink.seen == [
        ("Loading the model", 0, 0, True),
        ("Planning the track", 0, 0, True),
        ("Planning the track", 824, 2400, True),
        ("Loading the model", 0, 0, True),
        ("Decoding", 0, 0, False),
        ("Decoding", 10, 40, False),
        ("Saving", 0, 0, False),
    ]


async def test_drive_ws_keeps_an_unnamed_planner_tick_off_the_steps() -> None:
    # An older build sends progress with no node: during the planner it is the planner's.
    class Sink:
        started = False

        def __init__(self) -> None:
            self.seen: list[tuple[str, int, int]] = []

        def stage(self, label: str, done: int, total: int, *, before_start: bool) -> None:
            self.seen.append((label, done, total))

        def load(self, loaded_gb: float, of_gb: float) -> None:
            pass

    frames: list[str | bytes] = [
        json.dumps({"type": "executing", "data": {"node": "5", "prompt_id": PID}}),
        json.dumps({"type": "progress", "data": {"value": 824, "max": 2400, "prompt_id": PID}}),
        json.dumps({"type": "executing", "data": {"node": "8", "prompt_id": PID}}),
        json.dumps({"type": "progress", "data": {"value": 1, "max": 8, "prompt_id": PID}}),
        _executing_null(),
    ]
    ticks: list[tuple[int, int]] = []
    sink = Sink()
    with stage.reporting(sink):
        await _bare()._drive_ws(
            _FakeWs(frames),
            PID,
            lambda s, t, p: ticks.append((s, t)),
            samplers=frozenset({"8"}),
            classes={"5": "TextEncodeAceStepAudio1.5", "8": "KSampler"},
        )
    assert ticks == [(1, 8)]
    assert ("Planning the track", 824, 2400) in sink.seen


async def test_drive_ws_raises_interrupted_on_stop() -> None:
    frames: list[str | bytes] = [
        _prog(5, 20),
        json.dumps({"type": "execution_interrupted", "data": {"prompt_id": PID}}),
    ]
    with pytest.raises(ImageGenInterrupted):
        await _bare()._drive_ws(_FakeWs(frames), PID, lambda s, t, p: None)


async def test_drive_ws_raises_on_execution_error() -> None:
    err = json.dumps({"type": "execution_error", "data": {"prompt_id": PID, "msg": "boom"}})
    with pytest.raises(ImageGenError):
        await _bare()._drive_ws(_FakeWs([err]), PID, lambda s, t, p: None)


def test_parse_preview_reads_jpeg_after_the_header() -> None:
    assert _parse_preview(_preview_frame(b"the-jpeg")) == b"the-jpeg"
    # event type 2 (not PREVIEW_IMAGE), and a too-short frame, both yield None.
    assert _parse_preview((2).to_bytes(4, "big") + (1).to_bytes(4, "big") + b"x") is None
    assert _parse_preview(b"short") is None


def test_ws_url_swaps_scheme_and_carries_client_id() -> None:
    assert _bare()._ws_url("cid") == "ws://comfyui:8188/ws?clientId=cid"
    https = ComfyUiImageGen("https://comfyui:8188", httpx.AsyncClient())
    assert https._ws_url("cid") == "wss://comfyui:8188/ws?clientId=cid"


async def test_generate_over_websocket_drives_progress_and_returns_final() -> None:
    # End-to-end live path against a real loopback ws server (scripted frames) + a
    # mocked HTTP transport for /prompt + /history + /view.
    # The template's sampler is node 11 and its tiled decode node 12: the decode's tile
    # count must not reach the callback.
    frames: list[str | bytes] = [
        _prog(5, 20, node="11"),
        _preview_frame(b"jpg"),
        _prog(20, 20, node="11"),
        _prog(3, 40, node="12"),
        _executing_null(),
    ]

    async def handler(ws: object) -> None:
        for f in frames:
            await ws.send(f)  # type: ignore[attr-defined]
        # Buffered frames (incl. executing-null) are read before the close lands, so
        # the driver breaks on completion; closing here avoids a lingering handler.

    async with serve(handler, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]

        def handle(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/prompt":
                return httpx.Response(200, json={"prompt_id": PID})
            if request.url.path == f"/history/{PID}":
                return httpx.Response(200, json=_HISTORY_DONE)
            return httpx.Response(200, content=PNG)

        http = httpx.AsyncClient(transport=httpx.MockTransport(handle))
        gen = ComfyUiImageGen(f"http://127.0.0.1:{port}", http, sleep=_no_sleep_module)
        ticks: list[tuple[int, int, bytes | None]] = []
        out = await gen.generate(GEN, on_progress=lambda s, t, p: ticks.append((s, t, p)))
        assert out == PNG
        assert ticks == [(5, 20, None), (5, 20, b"jpg"), (20, 20, None)]


async def _no_sleep_module(_: float) -> None:
    return None


async def test_fake_image_gen_returns_valid_png_and_records_specs() -> None:
    fake = FakeImageGen()
    gen_bytes = await fake.generate(GEN)
    assert gen_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    assert fake.last_gen == GEN

    source = b"\x89PNG\r\n\x1a\nsource"
    edit_bytes = await fake.edit(EDIT, source)
    assert edit_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    assert fake.last_edit == EDIT and fake.last_source == source
