"""ComfyUI HTTP client for local image generation (docs/archive/IMAGE_GEN_PLAN.md).

The graph SHAPE lives in the JSON workflow templates, not here: this client is a
generic ComfyUI driver that loads a template, fills a fixed set of well-known
node slots, submits, polls for completion, and fetches the result PNG. The
workflow JSON + the node-id/key constants below are the host-validated
integration seam — they cannot be checked against a live ComfyUI from CI, so they
are deliberately small and owner-tuned on the Strix Halo box. Keeping the driver
graph-agnostic means a model/graph swap is a JSON edit, not a code change.

All HTTP rides an injected `httpx.AsyncClient` (the app's shared client) so tests
drive it through a MockTransport with no network (DEVELOPMENT.md "no network in
tests").
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import AsyncIterable, Awaitable, Callable, Sequence
from dataclasses import dataclass
from importlib import resources
from typing import Any, Protocol
from uuid import uuid4

import httpx
import structlog
import websockets
from websockets.exceptions import InvalidURI, WebSocketException

from jbrain.image_gen import stage

log = structlog.get_logger()

# A live-progress callback the WebSocket path calls as sampling advances:
# (step, total_steps, preview_jpeg_or_None). Sync + best-effort — the tool
# turns it into an ephemeral ToolProgressEvent; it must never raise into the driver.
OnProgress = Callable[[int, int, bytes | None], None]

# ComfyUI's binary preview frame: [uint32 event][uint32 image-type][image bytes];
# event type 1 is PREVIEW_IMAGE.
_WS_PREVIEW_EVENT = 1

# The node classes whose progress IS the sampler's step count. Other nodes report progress
# on the same socket message (the tiled VAE decode counts its tiles, 1..40 on a 1 MP edit),
# and relaying those made the live card restart its bar from "step 1 / 40" right after the
# sampler finished — so only these nodes' ticks reach `on_progress`.
_SAMPLER_CLASSES = frozenset(
    {"SamplerCustomAdvanced", "SamplerCustom", "KSampler", "KSamplerAdvanced"}
)

# A FLUX.2 klein render is seconds of sampling, but a cold one first reads ~16 GB of weights
# and the old Qwen-Image graphs took minutes; budget generously so a slow load never times
# out mid-render. The poll loop returns as soon as the image lands, so a large ceiling costs
# nothing on fast runs.
DEFAULT_TIMEOUT = 600.0
# A long track can outlast the configured wait: an 8 min XL render runs for minutes past a
# cold load. The bound grows with the audio asked for, never below the configured one, so a
# stuck run is still caught.
_MUSIC_S_PER_AUDIO_S = 3.0


def music_timeout(duration_s: float, floor: float = DEFAULT_TIMEOUT) -> float:
    return max(floor, duration_s * _MUSIC_S_PER_AUDIO_S + 240.0)


DEFAULT_POLL_INTERVAL = 1.5

# The workflow templates and, per template, the node ids the driver fills. The gen and edit
# graphs are different ComfyUI graphs, so the bindings are per-template, not global. These
# mirror the JSON in workflows/ and are the seam CI cannot check against a live ComfyUI.
_GEN_TEMPLATE = "flux2_klein_4b.json"
_EDIT_TEMPLATE = "flux2_klein_4b_edit.json"


@dataclass(frozen=True)
class _Binding:
    """Which node ids in a template hold the slots the driver overwrites.

    FLUX.2's sampler is split across nodes (SamplerCustomAdvanced takes its noise, sigmas and
    latent from separate nodes), so the seed, the step count and the dims each live on their
    own node rather than on one KSampler."""

    prompt: str  # CLIPTextEncode — the prompt text
    seed: str  # RandomNoise — noise_seed
    scheduler: str  # Flux2Scheduler — steps (and width/height for generate)
    guider: str  # CFGGuider — its positive/negative are where references are chained in
    latent: str | None = None  # EmptyFlux2LatentImage — width/height (generate only)
    input_image: str | None = None  # LoadImage — server-side name (edit only)
    total_pixels: str | None = None  # ImageScaleToTotalPixels — megapixels (edit only)
    vae: str | None = None  # VAELoader — encodes each reference image (edit only)


_GEN_BINDING = _Binding(prompt="4", seed="10", scheduler="8", guider="6", latent="9")
# The edit graph derives its latent and scheduler dims from the scaled source (GetImageSize),
# so only the megapixel budget is filled; the source is VAE-encoded and chained into BOTH the
# positive and the zeroed negative through ReferenceLatent, which is how klein is told what to
# edit (it has no separate image-conditioned encoder).
_EDIT_BINDING = _Binding(
    prompt="8",
    seed="16",
    scheduler="14",
    guider="12",
    input_image="4",
    total_pixels="5",
    vae="3",
)

# A model id -> its (template, binding). The render service passes the recorded model id;
# an unknown id raises (below) rather than running the wrong graph.
# The 9B templates are the 4B graphs with GGUF loaders in nodes 1 and 2, so the bindings are
# shared.
_GEN_GRAPHS: dict[str, tuple[str, _Binding]] = {
    "flux2-klein-4b": (_GEN_TEMPLATE, _GEN_BINDING),
    "flux2-klein-9b": ("flux2_klein_9b.json", _GEN_BINDING),
}
_EDIT_GRAPHS: dict[str, tuple[str, _Binding]] = {
    "flux2-klein-4b-edit": (_EDIT_TEMPLATE, _EDIT_BINDING),
    "flux2-klein-9b-edit": ("flux2_klein_9b_edit.json", _EDIT_BINDING),
}

# ACE-Step's graph is one KSampler, with the music's own knobs on its text encoder: the tags,
# BPM, key, meter, length and the planner's seed all ride node 5, the latent's length node 7.
_MUSIC_ENCODE = "5"
_MUSIC_LATENT = "7"
_MUSIC_SAMPLER = "8"
_MUSIC_DECODE = "9"
# The templates decode in one pass, which holds the whole track's waveform activations at
# once: a burst between the watchdog's samples that ComfyUI's interrupt (checked between
# nodes) cannot stop. The tiled node decodes a bounded window at a time instead. Its tile is
# in latent frames (25 a second), so 512 is about 20 s; the overlap hides the joins.
_TILED_AUDIO_DECODE = "VAEDecodeAudioTiled"
_AUDIO_TILE = 512
_AUDIO_OVERLAP = 64
# Without the tiled node (an older ComfyUI) a single-pass decode is only allowed this long.
UNTILED_MUSIC_MAX_S = 60.0
# Both sizes share the graph; only the files their loaders name differ.
_MUSIC_GRAPHS: dict[str, str] = {
    "ace-step-1.5-turbo": "ace_step_1_5_turbo.json",
    "ace-step-1.5-xl-turbo": "ace_step_1_5_xl_turbo.json",
}
# ACE-Step reads lyrics; this tag is its convention for "no vocals", so blank lyrics send it.
INSTRUMENTAL_LYRICS = "[Instrumental]"

# ACE-Step sings what its caption and its lyrics both ask for. Plain lines under a caption with
# no voice in it ("Children's") came back an instrumental (2026-12-14): its guide wants the
# voice named in the caption and the lyrics tagged by section. What the owner typed is stored
# as typed; only what the encoder reads gains the missing half.
_VOICE_WORDS = re.compile(
    r"\b(vocal\w*|voices?|sung|sing(?:s|er|ers|ing)?|choir|choral|rap(?:s|per|pers|ping)?"
    r"|a ?cappella|acapella|duet|tenor|soprano|humming)\b",
    re.I,
)
_SECTION_TAG = re.compile(r"^\s*\[[^\]]+\]", re.M)
_ONLY_TAG = re.compile(r"^\s*\[[^\]]*\]\s*$")


def sung_caption(caption: str, lyrics: str | None) -> str:
    """The caption the encoder reads: a sung track's gains "vocals" unless it names a voice.
    Lyrics that are only section tags (`[Instrumental]`, `[Intro - ambient]`) sing nothing, so
    they leave the caption alone."""
    if not lyrics or _VOICE_WORDS.search(caption) or not _has_words(lyrics):
        return caption
    return f"{caption.rstrip().rstrip(',')}, vocals" if caption.strip() else "vocals"


def _has_words(lyrics: str) -> bool:
    return any(line.strip() and not _ONLY_TAG.match(line) for line in lyrics.splitlines())


def sung_lyrics(lyrics: str) -> str:
    """Lyrics with no section tag at all are sung as one verse."""
    return lyrics if _SECTION_TAG.search(lyrics) else f"[Verse]\n{lyrics}"


_INPUT_IMAGE_KEY = "image"

# Up to 3 images total: the primary (the one being edited) plus up to 2 extra references.
MAX_EDIT_IMAGES = 3


class ImageGenError(Exception):
    """A generation failed — ComfyUI unreachable, a non-2xx response, an error
    payload, or no output node. Handlers turn this into a clean tool-error string,
    never a stack trace to the model."""


class ImageGenTimeout(ImageGenError):
    """Generation did not complete within the overall wait budget."""


def _was_interrupted(status: dict[str, Any]) -> bool:
    """Whether a history entry's error status is ComfyUI's `execution_interrupted`."""
    messages = status.get("messages")
    if not isinstance(messages, list):
        return False
    return any(
        isinstance(m, list | tuple) and m and m[0] == "execution_interrupted" for m in messages
    )


class ImageGenUnsupported(ImageGenError):
    """This ComfyUI can't run what was asked safely (a node it lacks). Raised before anything
    is queued, and its message is meant for the owner as it stands."""


class ImageGenInterrupted(ImageGenError):
    """The render was stopped (ComfyUI /interrupt) — the owner hit Stop. The tool
    turns this into a clean 'stopped, nothing saved' result, not a failure."""


@dataclass(frozen=True)
class GenSpec:
    """A text→image request. `seed` is the resolved seed (random seeds are chosen
    upstream and recorded, so a result is repeatable)."""

    prompt: str
    width: int
    height: int
    steps: int
    seed: int
    model: str


@dataclass(frozen=True)
class EditSpec:
    """An image→image request; the source bytes ride alongside, not in the spec. No dims: the
    graph scales the source to `megapixels` keeping its aspect, and sizes the latent from that."""

    prompt: str
    steps: int
    seed: int
    model: str
    megapixels: float  # the output's total-pixel budget (the source is scaled to it)


@dataclass(frozen=True)
class MusicSpec:
    """A text→music request: the style tags plus the musical frame ACE-Step conditions on.
    `keyscale` and `timesignature` are already in the node's own vocabulary ("D minor", "4")."""

    prompt: str
    duration_s: float
    bpm: int
    keyscale: str
    timesignature: str
    steps: int
    seed: int
    model: str
    # Blank is instrumental. `language` is the node's code for the language the lyrics are in.
    lyrics: str = ""
    language: str = "en"


class ImageGen(Protocol):
    async def generate(
        self, spec: GenSpec, on_progress: OnProgress | None = None
    ) -> bytes: ...  # PNG bytes

    async def edit(
        self,
        spec: EditSpec,
        source: bytes,
        on_progress: OnProgress | None = None,
        *,
        extra_sources: Sequence[bytes] = (),
    ) -> bytes: ...  # PNG bytes — `source` is primary; `extra_sources` are references

    async def generate_music(
        self, spec: MusicSpec, on_progress: OnProgress | None = None
    ) -> bytes: ...  # MP3 bytes


def _load_template(name: str) -> dict[str, Any]:
    """Load a workflow template fresh per call so a filled copy is never shared."""
    raw = (resources.files("jbrain.image_gen") / "workflows" / name).read_text(encoding="utf-8")
    return json.loads(raw)


class ComfyUiImageGen:
    """Drive a localhost ComfyUI over its HTTP API.

    `client` is the app's shared `httpx.AsyncClient` (a single on-box host, no
    auth — ComfyUI is host-managed, not containerized by JBrain2). `monotonic`
    and `sleep` are injected so the timeout path is testable without real waits.
    """

    def __init__(
        self,
        base_url: str,
        client: httpx.AsyncClient,
        *,
        timeout: float = DEFAULT_TIMEOUT,
        poll_interval: float = DEFAULT_POLL_INTERVAL,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ):
        self._base = base_url.rstrip("/")
        self._client = client
        self._timeout = timeout
        self._poll_interval = poll_interval
        self._nodes: dict[str, bool] = {}
        self._monotonic = monotonic
        self._sleep = sleep

    async def generate(self, spec: GenSpec, on_progress: OnProgress | None = None) -> bytes:
        template, binding = self._gen_graph(spec.model)
        workflow = _load_template(template)
        self._fill_common(workflow, spec, binding)
        latent_node = binding.latent
        assert latent_node is not None  # every gen graph carries an Empty*LatentImage node
        # The scheduler shifts its sigmas by resolution, so it needs the same dims as the latent.
        for node in (latent_node, binding.scheduler):
            workflow[node]["inputs"]["width"] = spec.width
            workflow[node]["inputs"]["height"] = spec.height
        return await self._run(workflow, on_progress)

    async def generate_music(self, spec: MusicSpec, on_progress: OnProgress | None = None) -> bytes:
        template = _MUSIC_GRAPHS.get(spec.model)
        if template is None:
            raise ImageGenError(f"no music graph for model {spec.model!r}")
        workflow = _load_template(template)
        encode = workflow[_MUSIC_ENCODE]["inputs"]
        encode["tags"] = sung_caption(spec.prompt, spec.lyrics)
        encode["lyrics"] = sung_lyrics(spec.lyrics) if spec.lyrics else INSTRUMENTAL_LYRICS
        encode["language"] = spec.language
        encode["bpm"] = spec.bpm
        encode["duration"] = spec.duration_s
        encode["keyscale"] = spec.keyscale
        encode["timesignature"] = spec.timesignature
        # The planner samples its audio codes from this seed, the sampler its noise: one seed
        # for both, so a recorded seed repeats the whole track.
        encode["seed"] = spec.seed
        workflow[_MUSIC_LATENT]["inputs"]["seconds"] = spec.duration_s
        workflow[_MUSIC_SAMPLER]["inputs"]["seed"] = spec.seed
        workflow[_MUSIC_SAMPLER]["inputs"]["steps"] = spec.steps
        if await self._has_node(_TILED_AUDIO_DECODE):
            decode = workflow[_MUSIC_DECODE]
            decode["class_type"] = _TILED_AUDIO_DECODE
            decode["inputs"]["tile_size"] = _AUDIO_TILE
            decode["inputs"]["overlap"] = _AUDIO_OVERLAP
        elif spec.duration_s > UNTILED_MUSIC_MAX_S:
            raise ImageGenUnsupported(
                f"This box's ComfyUI can't decode a track in pieces, so tracks longer than "
                f"{UNTILED_MUSIC_MAX_S:g} s are refused. Ops → Update brings a newer one."
            )
        return await self._run(
            workflow,
            on_progress,
            output="audio",
            limit=music_timeout(spec.duration_s, self._timeout),
        )

    async def _has_node(self, class_type: str) -> bool:
        """Whether ComfyUI has a node class, from `/object_info/<class>` (an empty object when
        it doesn't). A definite answer is remembered for this process. An unreachable ComfyUI
        is an `ImageGenError`, not "absent": telling the owner to update a ComfyUI that was only
        briefly down would be the wrong advice. An odd answer reads as absent, asked again."""
        known = self._nodes.get(class_type)
        if known is not None:
            return known
        try:
            resp = await self._client.get(f"{self._base}/object_info/{class_type}")
        except httpx.TransportError as exc:
            raise ImageGenError("could not reach ComfyUI") from exc
        try:
            resp.raise_for_status()
            body = resp.json()
        except (httpx.HTTPError, ValueError):
            log.info("image_gen.object_info_unreadable", node=class_type, exc_info=True)
            return False
        present = isinstance(body, dict) and class_type in body
        self._nodes[class_type] = present
        return present

    @staticmethod
    def _gen_graph(model: str) -> tuple[str, _Binding]:
        """The (template, binding) for a generate model. Unknown id -> ImageGenError, so a
        misrouted model fails as a clean tool error rather than silently rendering the wrong
        graph against whatever weights ComfyUI has loaded."""
        graph = _GEN_GRAPHS.get(model)
        if graph is None:
            raise ImageGenError(f"no generate graph for model {model!r}")
        return graph

    @staticmethod
    def _edit_graph(model: str) -> tuple[str, _Binding]:
        """The (template, binding) for an edit model. Unknown id -> ImageGenError, the same
        guard as _gen_graph: a misrouted edit model fails cleanly rather than running the
        wrong graph against whatever weights ComfyUI has loaded."""
        graph = _EDIT_GRAPHS.get(model)
        if graph is None:
            raise ImageGenError(f"no edit graph for model {model!r}")
        return graph

    async def edit(
        self,
        spec: EditSpec,
        source: bytes,
        on_progress: OnProgress | None = None,
        *,
        extra_sources: Sequence[bytes] = (),
    ) -> bytes:
        template, binding = self._edit_graph(spec.model)
        server_name = await self._upload_input(source)
        workflow = _load_template(template)
        self._fill_common(workflow, spec, binding)
        image_node = binding.input_image
        assert image_node is not None  # the edit graph always carries a LoadImage node
        workflow[image_node]["inputs"][_INPUT_IMAGE_KEY] = server_name
        scale_node = binding.total_pixels
        assert scale_node is not None  # the edit graph always carries the scale node
        workflow[scale_node]["inputs"]["megapixels"] = spec.megapixels
        # Each extra reference gets its own LoadImage→scale→VAEEncode chain, folded into the
        # guider's conditioning as one more ReferenceLatent; the primary above stays the image
        # being edited, so references steer it rather than replace it.
        for index, extra in enumerate(extra_sources, start=2):
            name = await self._upload_input(extra)
            self._add_reference_image(workflow, name, index, binding)
        return await self._run(workflow, on_progress)

    @staticmethod
    def _add_reference_image(
        workflow: dict[str, Any], server_name: str, index: int, binding: _Binding
    ) -> None:
        """Add one reference image: a LoadImage→ImageScaleToTotalPixels→VAEEncode chain whose
        latent wraps BOTH guider inputs in a new ReferenceLatent. Positive and negative get the
        same reference so the zeroed negative stays the unconditioned twin of the positive;
        the scale settings are cloned from the primary's so every image is sized alike."""
        assert binding.total_pixels is not None and binding.vae is not None
        load_id = f"jbrain_ref_load_{index}"
        scale_id = f"jbrain_ref_scale_{index}"
        encode_id = f"jbrain_ref_encode_{index}"
        workflow[load_id] = {"class_type": "LoadImage", "inputs": {_INPUT_IMAGE_KEY: server_name}}
        scale_inputs = dict(workflow[binding.total_pixels]["inputs"])
        scale_inputs["image"] = [load_id, 0]
        workflow[scale_id] = {"class_type": "ImageScaleToTotalPixels", "inputs": scale_inputs}
        workflow[encode_id] = {
            "class_type": "VAEEncode",
            "inputs": {"pixels": [scale_id, 0], "vae": [binding.vae, 0]},
        }
        guider = workflow[binding.guider]["inputs"]
        for side in ("positive", "negative"):
            ref_id = f"jbrain_ref_{side}_{index}"
            workflow[ref_id] = {
                "class_type": "ReferenceLatent",
                "inputs": {"conditioning": guider[side], "latent": [encode_id, 0]},
            }
            guider[side] = [ref_id, 0]

    async def _run(
        self,
        workflow: dict[str, Any],
        on_progress: OnProgress | None,
        *,
        output: str = "images",
        limit: float | None = None,
    ) -> bytes:
        """Submit + await the final file. `output` is the history key the save node reports
        under ("images" or "audio"). With `on_progress` we drive ComfyUI's WebSocket for live
        step/preview ticks; without one we use the plain submit→poll path."""
        limit = limit or self._timeout
        if on_progress is None:
            prompt_id = await self._submit(workflow)
            return await self._await(prompt_id, output, limit)
        return await self._run_ws(workflow, on_progress, output, limit)

    async def _run_ws(
        self,
        workflow: dict[str, Any],
        on_progress: OnProgress,
        output: str = "images",
        limit: float | None = None,
    ) -> bytes:
        """Connect ComfyUI's /ws FIRST (so no early frames are missed), submit under
        the same client_id, drive `on_progress` from the progress + preview frames
        until the run ends, then fetch the final image over HTTP (already complete)."""
        limit = limit or self._timeout
        client_id = uuid4().hex
        prompt_id: str | None = None
        try:
            async with websockets.connect(
                self._ws_url(client_id), open_timeout=self._timeout
            ) as ws:
                prompt_id = await self._submit(workflow, client_id=client_id)
                classes = {
                    str(node_id): str(node.get("class_type") or "")
                    for node_id, node in workflow.items()
                }
                samplers = frozenset(n for n, c in classes.items() if c in _SAMPLER_CLASSES)
                await asyncio.wait_for(
                    self._drive_ws(ws, prompt_id, on_progress, samplers=samplers, classes=classes),
                    limit,
                )
        except ImageGenError:
            raise  # interrupt / execution error already shaped
        except TimeoutError as exc:
            raise ImageGenTimeout(f"ComfyUI did not finish within {limit:g}s") from exc
        except (OSError, InvalidURI, WebSocketException) as exc:
            raise ImageGenError(f"ComfyUI websocket failed: {exc}") from exc
        assert prompt_id is not None  # set before any normal exit from the `with`
        return await self._await(prompt_id, output, limit)

    async def _drive_ws(
        self,
        ws: AsyncIterable[str | bytes],
        prompt_id: str,
        on_progress: OnProgress,
        *,
        samplers: frozenset[str] = frozenset(),
        classes: dict[str, str] | None = None,
    ) -> None:
        """Relay sampling progress: emit `on_progress` once per sampler step, and again with
        that step's preview when it lands; return when our prompt finishes (executing → node
        null). Raises ImageGenInterrupted on a stop, ImageGenError on a run error.

        ComfyUI sends a step's progress message FIRST and its preview frame right after it,
        so pairing a tick with the preview already in hand showed every step the one before
        it, and the last step's picture never at all. The step's tick carries no picture (the
        card holds its last frame) and the preview is relayed under the step it belongs to.
        Per-step is cheap: the preview is ComfyUI's own fast latent2rgb approximation, so
        relaying it is a base64 + SSE. A repeat at the same step isn't a redundant tick.
        With `samplers`, a tick from any other node (the decode) is dropped; a tick naming
        no node is kept, as older ComfyUI builds omit it.

        Everything else the run does goes to the render's stage (`stage.report`): which node is
        running, and the count of one that reports its own (ACE-Step's planner writes its
        2,400 tokens under the text encode, minutes before the sampler's first step)."""
        classes = classes or {}
        last_value = -1
        last_total = 0
        doing = ""
        async for raw in ws:
            if isinstance(raw, bytes | bytearray):
                pv = _parse_preview(bytes(raw))
                if pv is not None and last_value >= 0:
                    on_progress(last_value, last_total, pv)
                continue
            try:
                msg = json.loads(raw)
            except ValueError:
                continue
            data = msg.get("data") or {}
            # ComfyUI tags most messages with the prompt_id; skip another run's.
            if data.get("prompt_id") not in (None, prompt_id):
                continue
            mtype = msg.get("type")
            if mtype == "progress":
                node = data.get("node")
                total = int(data.get("max") or 0)
                value = int(data.get("value") or 0)
                foreign = samplers and node is not None and str(node) not in samplers
                # An older build names no node: while a pre-step stage runs (the planner), its
                # ticks are that stage's, or they would read as sampler steps.
                if foreign or (node is None and doing in (_PLANNING, _READING)):
                    if doing:
                        stage.report(doing, done=value, total=total, before_start=_before(doing))
                    continue
                if total > 0 and value != last_value:
                    last_value, last_total = value, total
                    on_progress(value, total, None)
            elif mtype == "execution_interrupted":
                raise ImageGenInterrupted("the render was stopped")
            elif mtype == "execution_error":
                raise ImageGenError(f"ComfyUI run failed: {data!r}")
            elif mtype == "executing" and data.get("node") is None:
                return  # our prompt finished executing
            elif mtype == "executing":
                node_id = str(data.get("node"))
                # The sampler moves its model onto the GPU before its first step, which can
                # take a while cold: say so, or the planner's full bar sits there looking stuck.
                doing = _LOADING if node_id in samplers else _node_stage(classes.get(node_id, ""))
                if doing:
                    stage.report(doing, before_start=_before(doing))

    def _ws_url(self, client_id: str) -> str:
        """The /ws URL for the base http(s) URL, carrying the client_id ComfyUI keys
        this connection's messages to."""
        base = self._base
        if base.startswith("https"):
            base = "wss" + base[len("https") :]
        elif base.startswith("http"):
            base = "ws" + base[len("http") :]
        return f"{base}/ws?clientId={client_id}"

    def _fill_common(
        self, workflow: dict[str, Any], spec: GenSpec | EditSpec, binding: _Binding
    ) -> None:
        # No negative prompt slot: the distilled model runs at CFG 1, where a negative has no
        # effect, so the graph feeds the guider a zeroed copy of the positive instead.
        workflow[binding.prompt]["inputs"]["text"] = spec.prompt
        workflow[binding.seed]["inputs"]["noise_seed"] = spec.seed
        workflow[binding.scheduler]["inputs"]["steps"] = spec.steps

    async def _upload_input(self, data: bytes) -> str:
        """POST the source PNG; ComfyUI returns the server-side name to reference
        from the LoadImage node in the edit graph."""
        files = {"image": ("input.png", data, "image/png")}
        try:
            resp = await self._client.post(f"{self._base}/upload/image", files=files)
            resp.raise_for_status()
            body = resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise ImageGenError("could not upload the source image to ComfyUI") from exc
        name = body.get("name") if isinstance(body, dict) else None
        if not name:
            raise ImageGenError("ComfyUI upload returned no image name")
        return str(name)

    async def _submit(self, workflow: dict[str, Any], client_id: str | None = None) -> str:
        """POST the filled graph; ComfyUI queues it and returns a prompt_id to poll.
        `client_id` ties the run's WebSocket messages to an open /ws (the live path)."""
        payload = {"prompt": workflow, "client_id": client_id or uuid4().hex}
        try:
            resp = await self._client.post(f"{self._base}/prompt", json=payload)
            resp.raise_for_status()
            body = resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise ImageGenError("could not submit the workflow to ComfyUI") from exc
        prompt_id = body.get("prompt_id") if isinstance(body, dict) else None
        if not prompt_id:
            # ComfyUI rejects an invalid graph with a `node_errors`/`error` body.
            raise ImageGenError(f"ComfyUI rejected the workflow: {body!r}")
        return str(prompt_id)

    async def _await(
        self, prompt_id: str, output: str = "images", limit: float | None = None
    ) -> bytes:
        """Poll /history until the run's outputs carry a file under `output`, then fetch it.

        Bounded by the overall timeout; each empty poll sleeps `poll_interval`."""
        limit = limit or self._timeout
        deadline = self._monotonic() + limit
        while True:
            image_ref = await self._poll_once(prompt_id, output)
            if image_ref is not None:
                return await self._fetch_view(image_ref)
            if self._monotonic() >= deadline:
                raise ImageGenTimeout(f"ComfyUI did not finish within {limit:g}s")
            await self._sleep(self._poll_interval)

    async def _poll_once(self, prompt_id: str, output: str = "images") -> dict[str, Any] | None:
        """Return the first output file ref under `output` once present, else None."""
        try:
            resp = await self._client.get(f"{self._base}/history/{prompt_id}")
            resp.raise_for_status()
            body = resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise ImageGenError("could not read the ComfyUI run history") from exc
        entry = body.get(prompt_id) if isinstance(body, dict) else None
        if not isinstance(entry, dict):
            return None  # not in history yet — still queued/running
        # A node that errors mid-run leaves an error status and empty outputs;
        # surface it now rather than polling out the whole timeout budget.
        status = entry.get("status")
        if isinstance(status, dict) and status.get("status_str") == "error":
            # An interrupt (the owner's Stop, or the render service's floor watchdog) ends the
            # run as an error too; it must surface as an interrupt on the polled path just as
            # the WebSocket path reports it, or a floor stop reads as a model failure.
            if _was_interrupted(status):
                raise ImageGenInterrupted("the render was stopped")
            raise ImageGenError(f"ComfyUI run failed: {status!r}")
        outputs = entry.get("outputs")
        if not isinstance(outputs, dict):
            return None
        for node_output in outputs.values():
            images = node_output.get(output) if isinstance(node_output, dict) else None
            if isinstance(images, list) and images:
                first = images[0]
                if isinstance(first, dict) and first.get("filename"):
                    return first
        return None

    async def _fetch_view(self, image_ref: dict[str, Any]) -> bytes:
        """GET the rendered PNG bytes for an output image ref."""
        params = {
            "filename": image_ref.get("filename", ""),
            "subfolder": image_ref.get("subfolder", ""),
            "type": image_ref.get("type", "output"),
        }
        try:
            resp = await self._client.get(f"{self._base}/view", params=params)
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise ImageGenError("could not fetch the generated image from ComfyUI") from exc
        if not resp.content:
            raise ImageGenError("ComfyUI returned an empty image body")
        return resp.content


_LOADING = "Loading the model"
_PLANNING = "Planning the track"
_READING = "Reading the prompt"
_DECODING = "Decoding"
_SAVING = "Saving"


def _node_stage(class_type: str) -> str:
    """The card's words for a node ComfyUI says it is running, "" for one with none of its
    own (a sampler's steps already speak for it; small glue nodes pass in a blink)."""
    if "Loader" in class_type:
        return _LOADING
    if class_type.startswith("TextEncodeAceStep"):
        return _PLANNING
    if "TextEncode" in class_type:
        return _READING
    if class_type.startswith("VAEDecode"):
        return _DECODING
    if class_type.startswith("Save"):
        return _SAVING
    return ""


def _before(label: str) -> bool:
    # Decoding and saving follow the steps; the rest only ever come before the first one.
    return label not in (_DECODING, _SAVING)


def _parse_preview(frame: bytes) -> bytes | None:
    """The JPEG/PNG bytes of a ComfyUI binary preview frame, or None for a frame
    that isn't a preview (or is too short to carry the 8-byte header)."""
    if len(frame) < 8:
        return None
    if int.from_bytes(frame[0:4], "big") != _WS_PREVIEW_EVENT:
        return None
    return frame[8:]
