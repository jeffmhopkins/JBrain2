"""`/api/debug/image/*` — on-box image generation, measured from a debug token.

The owner has no terminal (CLAUDE.md #10), and the co-load budget in `image_gen.render` is only
as good as the `coload_gb` it is checked against — an estimate until it is measured on the box.
This surface is how that measurement happens without them: read the service and the budget,
start or stop ComfyUI, and run one render through the SAME budgeted path the owner's renders
take (`ImageRenderService.render_generate`) and get back what it cost.

A probe render is not stored: no blob, no `generated_images` row, so a measurement session
leaves nothing in the owner's gallery. It is still refused when the box has no room, exactly
like a real render — the probe can measure the budget, never bypass it.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import time
import uuid
from typing import Annotated, Literal, cast

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from jbrain.api.deps import DebugDep, SettingsDep
from jbrain.api.image_settings import (
    COMFYUI_SERVICE,
    change_opt_in_model,
    opt_in_model,
    provision_status,
    start_provision,
    toggle_service,
)
from jbrain.api.images import MAX_IMAGE_BYTES, sniff_image_type
from jbrain.image_gen import catalog
from jbrain.image_gen.comfyui import MAX_EDIT_IMAGES, ImageGenError, ImageGenInterrupted
from jbrain.image_gen.gateway import ComfyUiGatewayClient
from jbrain.image_gen.gufo_music import YUE2_MAX_S, audio_bpm, score_header
from jbrain.image_gen.render import (
    GUFO_BACKEND,
    MUSIC_BPM_RANGE,
    ImageRenderService,
    ModelNotInstalledError,
    NoRoomError,
    RenderValidationError,
    music_need_gb,
)
from jbrain.llm import gpu_guard

router = APIRouter(prefix="/debug/image")


class ImageModelState(BaseModel):
    id: str
    installed: bool
    coload_gb: float


class ImageStatusOut(BaseModel):
    enabled: bool
    reachable: bool
    models: list[ImageModelState]
    # Page cache counted as used, as the budget counts it (`host_metrics.read_memory_gb`).
    free_gb: float | None
    floor_gb: float
    # What a render could use right now: free memory above the floor.
    room_gb: float | None


class ProbeRequest(BaseModel):
    prompt: str = "a portrait of a weathered starship engineer, painted, dramatic light"
    aspect: str = "square"
    resolution: str = "medium"
    seed: int | None = None
    # A generate catalog id: `flux2-klein-9b` measures the HD klein. Blank is the 4B.
    model: str | None = Field(default=None, max_length=64)
    # The PNG is ~1-2 MB as base64; leave it out when only the numbers matter.
    include_png: bool = False


class ProbeOut(BaseModel):
    model: str
    width: int
    height: int
    seed: int
    seconds: float
    free_before_gb: float
    min_free_gb: float
    peak_gb: float
    coload_gb: float
    page_cache_dropped_gb: float
    # Free memory sampled about once a second through the render, oldest first.
    samples: list[float]
    png_base64: str | None = None


def _render(request: Request) -> ImageRenderService | None:
    return cast("ImageRenderService | None", getattr(request.app.state, "image_render", None))


def _gateway(request: Request) -> ComfyUiGatewayClient | None:
    return cast("ComfyUiGatewayClient | None", getattr(request.app.state, "comfyui_gateway", None))


@router.get("")
async def image_status(request: Request, settings: SettingsDep, _p: DebugDep) -> ImageStatusOut:
    """The service, the installed models and the memory budget in one read."""
    request.state.debug_detail = "image status"
    render, gateway = _render(request), _gateway(request)
    status = await gateway.status() if gateway is not None else None
    # The service's own reading, not a second reader: a status that disagreed with the
    # admission it describes would be worse than none. No service, no reading.
    free, floor = render.headroom() if render is not None else (None, gpu_guard.MIN_FREE_GTT_GB)
    return ImageStatusOut(
        enabled=render is not None,
        reachable=bool(status and status.reachable),
        models=[
            ImageModelState(
                id=m.id,
                installed=render is not None and render.installed(m.id),
                coload_gb=m.coload_gb,
            )
            for m in catalog.CATALOG
        ],
        free_gb=free,
        floor_gb=floor,
        room_gb=None if free is None else round(free - floor, 1),
    )


@router.post("/service/{action}", status_code=202)
async def image_service(
    action: Literal["start", "stop"], request: Request, settings: SettingsDep, _p: DebugDep
) -> dict[str, str]:
    """Start or stop the ComfyUI container — the Settings toggle, from a token. Stopping it is
    also the hard way to hand every byte it holds back to the box."""
    request.state.debug_detail = f"image service {action}"
    await toggle_service(request, settings, action)
    return {"service": COMFYUI_SERVICE, "action": action}


@router.post("/provision", status_code=202)
async def image_provision(
    request: Request, settings: SettingsDep, _p: DebugDep
) -> dict[str, object]:
    """Download the image model and start ComfyUI: the Settings "Download image model", from a
    token. Poll `GET /provision/status`; the first download is ~16 GB."""
    request.state.debug_detail = "image provision"
    return await start_provision(request, settings)


@router.post("/models/{model_id}/{action}", status_code=202)
async def image_model_change(
    model_id: str,
    action: Literal["download", "remove"],
    request: Request,
    settings: SettingsDep,
    _p: DebugDep,
) -> dict[str, object]:
    """Download or remove one opt-in model (YuE2) from a token, as Settings does. Poll
    `GET /provision/status`."""
    # Logged only once the catalog knows the id, so the activity feed never carries a
    # caller's free text.
    model = opt_in_model(model_id)
    request.state.debug_detail = f"image model {action} {model.id}"
    return await change_opt_in_model(request, settings, model.id, remove=action == "remove")


@router.get("/provision/status")
async def image_provision_state(
    request: Request, settings: SettingsDep, _p: DebugDep
) -> dict[str, object]:
    request.state.debug_detail = "image provision status"
    return await provision_status(request, settings)


@router.post("/probe")
async def image_probe(body: ProbeRequest, request: Request, _p: DebugDep) -> ProbeOut:
    """One budgeted generate, not stored, and what it cost. 409 when image hosting is off;
    400 for a bad preset or missing weights; 503 when the budget refuses it (the message has
    the numbers); 502 when ComfyUI fails. A cold render reads ~16 GB first, so allow for it
    against the tunnel's ~100 s edge limit."""
    request.state.debug_detail = (
        f"image probe {body.model or 'standard'} {body.resolution} {body.aspect}"
    )
    render = _render(request)
    if render is None:
        raise HTTPException(status_code=409, detail="image hosting is not enabled")
    _refuse_launcher_only(body.model)
    try:
        png, spec, stats = await render.render_generate(
            prompt=body.prompt,
            aspect=body.aspect,
            resolution=body.resolution,
            seed=body.seed,
            model=body.model,
        )
    except (RenderValidationError, ModelNotInstalledError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except NoRoomError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ImageGenInterrupted as exc:
        raise HTTPException(status_code=409, detail="the render was stopped") from exc
    except ImageGenError as exc:
        raise HTTPException(status_code=502, detail=f"the image model failed: {exc}") from exc
    model = catalog.get(spec.model)
    return ProbeOut(
        model=spec.model,
        width=spec.width,
        height=spec.height,
        seed=spec.seed,
        seconds=stats.seconds,
        free_before_gb=stats.free_before_gb,
        min_free_gb=stats.min_free_gb,
        peak_gb=stats.peak_gb,
        coload_gb=model.coload_gb if model else 0.0,
        page_cache_dropped_gb=round(stats.page_cache_dropped_gb, 1),
        samples=stats.samples,
        png_base64=base64.b64encode(png).decode() if body.include_png else None,
    )


# An image's base64 at the upload cap, refused before it is decoded.
_IMAGE_B64 = -(-MAX_IMAGE_BYTES // 3) * 4


class EditProbeRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=4000)
    # The picture to edit first, then up to two references, each a base64 image the upload
    # routes take. The output keeps the first one's aspect.
    images_base64: list[Annotated[str, Field(max_length=_IMAGE_B64)]] = Field(
        min_length=1, max_length=MAX_EDIT_IMAGES
    )
    resolution: str = "small"
    seed: int | None = None
    # An edit model's id (`flux2-klein-9b-edit` for the HD klein); none is the standard one.
    model: str | None = Field(default=None, max_length=64)
    include_png: bool = True


class EditProbeOut(BaseModel):
    model: str
    seed: int
    # From the request to the picture, a wait behind another render included.
    total_seconds: float
    png_base64: str | None = None


def _image(encoded: str) -> bytes:
    try:
        data = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(status_code=400, detail="an image is not valid base64") from None
    if len(data) > MAX_IMAGE_BYTES:
        raise HTTPException(status_code=400, detail="an image is too large")
    if sniff_image_type(data[:16]) is None:
        raise HTTPException(status_code=400, detail="an image is not a PNG, JPEG, WebP or GIF")
    return data


def _refuse_launcher_only(model: str | None) -> None:
    """A token's PNG goes to whoever holds the token; the NSFW klein is the owner's screen
    alone, and its edit there takes only the box's own renders, never uploaded bytes."""
    entry = catalog.get(model or "")
    if entry is not None and entry.launcher_only:
        raise HTTPException(status_code=400, detail="that model renders on the Image screen only")


@router.post("/edit-probe")
async def image_edit_probe(body: EditProbeRequest, request: Request, _p: DebugDep) -> EditProbeOut:
    """One budgeted edit (a picture plus up to two references), not stored: how a scene
    painted against a character's portrait or an earlier picture of the place is tried before
    the RPG paints that way (`../plans/SCIFI_RPG_PLAN.md`). The image probe's errors, and like
    it a cold load can outlast the tunnel's ~100 s edge limit."""
    request.state.debug_detail = f"image edit probe {len(body.images_base64)} images"
    render = _render(request)
    if render is None:
        raise HTTPException(status_code=409, detail="image hosting is not enabled")
    _refuse_launcher_only(body.model)
    first, *extra = [_image(i) for i in body.images_base64]
    started = time.monotonic()
    try:
        png, spec = await render.render_edit(
            prompt=body.prompt,
            source_bytes=first,
            extra_sources=extra,
            resolution=body.resolution,
            seed=body.seed,
            model=body.model,
        )
    except (RenderValidationError, ModelNotInstalledError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except NoRoomError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ImageGenInterrupted as exc:
        raise HTTPException(status_code=409, detail="the render was stopped") from exc
    except ImageGenError as exc:
        raise HTTPException(status_code=502, detail=f"the image model failed: {exc}") from exc
    return EditProbeOut(
        model=spec.model,
        seed=spec.seed,
        total_seconds=round(time.monotonic() - started, 1),
        png_base64=base64.b64encode(png).decode() if body.include_png else None,
    )


class MusicProbeRequest(BaseModel):
    prompt: str = Field(
        default="ambient, sci-fi, slow synth pads, distant drones, instrumental", max_length=2000
    )
    # ACE-Step's length (30 s when left out); YuE2's maximum, which it may end before, and
    # with none it chooses (`model=yue2-3b`, YUE2_MUSIC_PLAN Y0).
    duration_s: float | None = None
    bpm: int | None = None
    keyscale: str | None = None
    timesignature: str | None = None
    seed: int | None = None
    lyrics: str = Field(default="", max_length=4000)
    language: str | None = Field(default=None, max_length=16)
    model: str | None = Field(default=None, max_length=64)
    # YuE2 only: an ABC score for it to follow (Gufo's score input).
    score: str = Field(default="", max_length=20000)
    # A 30 s MP3 is ~1 MB as base64; leave it out when only the numbers matter.
    include_audio: bool = False


class MusicProbeOut(BaseModel):
    model: str
    duration_s: float
    bpm: int
    keyscale: str
    seed: int
    seconds: float
    # Seconds of music per second of render: above 1 is faster than real time.
    realtime_factor: float
    free_before_gb: float
    min_free_gb: float
    peak_gb: float
    coload_gb: float
    # What admission asked free for this length: `coload_gb` plus the per-minute cost. The
    # number `peak_gb` should stay under, and the one to tune from it.
    need_gb: float
    page_cache_dropped_gb: float
    samples: list[float]
    audio_base64: str | None = None
    # YuE2 only, each None for ACE-Step. `duration_s` is the song's real length and `bpm` and
    # `keyscale` what its score's header says (the request's when it has none).
    finish: str | None = None
    score: str | None = None
    score_metre: str | None = None
    # The beat the audio keeps, beside `bpm`: the check that the stored tempo is the one that
    # plays (a half or double reading is the same beat).
    audio_bpm: float | None = None
    phase_seconds: dict[str, float] | None = None
    telemetry: dict[str, object] | None = None


@router.post("/music-probe")
async def music_probe(body: MusicProbeRequest, request: Request, _p: DebugDep) -> MusicProbeOut:
    """One budgeted track, not stored, and what it cost: how ACE-Step's `coload_gb` and its
    speed on this box get measured without a terminal. The same errors as the image probe. A
    long track can outlast the tunnel's ~100 s edge limit: use `/music-probe/start` for it."""
    request.state.debug_detail = f"music probe {_length(body)}"
    return await _probe(body, _render(request))


class MusicProbeJobOut(BaseModel):
    id: str
    # running | done | failed
    state: str
    result: MusicProbeOut | None = None
    # The refusal or failure, as the synchronous probe's status and detail.
    status: int | None = None
    detail: str | None = None


# Background probes, so a 5 or 8 min track is measured without a request held past the
# tunnel's edge (owner, 2026-12-14: tracks to 8 min, measured before the cost is tuned). Few and
# short-lived: the newest handful only, never persisted.
_PROBES: dict[str, MusicProbeJobOut] = {}
_PROBE_TASKS: set[asyncio.Task[None]] = set()
_PROBES_KEPT = 8


@router.post("/music-probe/start", status_code=202)
async def start_music_probe(
    body: MusicProbeRequest, request: Request, _p: DebugDep
) -> MusicProbeJobOut:
    """The music probe run in the background; poll `GET /music-probe/{id}` for its numbers."""
    request.state.debug_detail = f"music probe {_length(body)} (background)"
    render = _render(request)
    if render is None:
        raise HTTPException(status_code=409, detail="image hosting is not enabled")
    # One at a time: probes queue on the render lock, and eviction must never drop a live one.
    if any(j.state == "running" for j in _PROBES.values()):
        raise HTTPException(status_code=409, detail="a music probe is already running")
    job = MusicProbeJobOut(id=uuid.uuid4().hex, state="running")
    _PROBES[job.id] = job
    while len(_PROBES) > _PROBES_KEPT:
        del _PROBES[next(iter(_PROBES))]

    async def run() -> None:
        try:
            job.result = await _probe(body, render)
            job.state = "done"
        except HTTPException as exc:
            job.state, job.status, job.detail = "failed", exc.status_code, str(exc.detail)
        except Exception as exc:  # noqa: BLE001 - a probe that dies must not read as running
            job.state, job.status, job.detail = "failed", 500, f"{type(exc).__name__}: {exc}"

    task = asyncio.create_task(run())
    _PROBE_TASKS.add(task)
    task.add_done_callback(_PROBE_TASKS.discard)
    return job


@router.get("/music-probe/{probe_id}")
async def music_probe_status(probe_id: str, _p: DebugDep) -> MusicProbeJobOut:
    job = _PROBES.get(probe_id)
    if job is None:
        raise HTTPException(status_code=404, detail="no such probe (it may have aged out)")
    return job


def _length(body: MusicProbeRequest) -> str:
    if body.duration_s is not None:
        return f"{body.duration_s:g}s"
    return "model's length" if _is_gufo(body.model) else "30s"


def _is_gufo(model: str | None) -> bool:
    entry = catalog.get(model or "")
    return entry is not None and entry.backend == GUFO_BACKEND


async def _probe(body: MusicProbeRequest, render: ImageRenderService | None) -> MusicProbeOut:
    if render is None:
        raise HTTPException(status_code=409, detail="image hosting is not enabled")
    if _is_gufo(body.model):
        return await _probe_gufo(body, render)
    try:
        audio, spec, stats = await render.render_music(
            prompt=body.prompt,
            duration_s=30.0 if body.duration_s is None else body.duration_s,
            bpm=body.bpm,
            keyscale=body.keyscale,
            timesignature=body.timesignature,
            seed=body.seed,
            lyrics=body.lyrics,
            language=body.language,
            model=body.model,
        )
    except (RenderValidationError, ModelNotInstalledError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except NoRoomError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ImageGenInterrupted as exc:
        raise HTTPException(status_code=409, detail="the render was stopped") from exc
    except ImageGenError as exc:
        raise HTTPException(status_code=502, detail=f"the music model failed: {exc}") from exc
    model = catalog.get(spec.model)
    return MusicProbeOut(
        model=spec.model,
        duration_s=spec.duration_s,
        bpm=spec.bpm,
        keyscale=spec.keyscale,
        seed=spec.seed,
        seconds=stats.seconds,
        realtime_factor=round(spec.duration_s / stats.seconds, 2) if stats.seconds else 0.0,
        free_before_gb=stats.free_before_gb,
        min_free_gb=stats.min_free_gb,
        peak_gb=stats.peak_gb,
        coload_gb=model.coload_gb if model else 0.0,
        need_gb=round(music_need_gb(model, spec.duration_s), 1) if model else 0.0,
        page_cache_dropped_gb=round(stats.page_cache_dropped_gb, 1),
        samples=stats.samples,
        audio_base64=base64.b64encode(audio).decode() if body.include_audio else None,
    )


async def _probe_gufo(body: MusicProbeRequest, render: ImageRenderService) -> MusicProbeOut:
    """YuE2's measurement (YUE2_MUSIC_PLAN Y1): the probe is the one caller that may render a
    `probe_only` model. Its numbers are what the catalog's guessed `coload_gb` and per-minute
    cost are replaced by, and its tempo check is what Y4's beat-synced player needs."""
    try:
        result, spec, stats = await render.render_gufo_music(
            prompt=body.prompt,
            lyrics=body.lyrics,
            duration_s=body.duration_s,
            bpm=body.bpm,
            keyscale=body.keyscale,
            language=body.language,
            seed=body.seed,
            score=body.score,
            model=body.model or "",
            allow_probe_only=True,
        )
    except (RenderValidationError, ModelNotInstalledError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except NoRoomError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ImageGenInterrupted as exc:
        raise HTTPException(status_code=409, detail="the render was stopped") from exc
    except ImageGenError as exc:
        raise HTTPException(status_code=502, detail=f"the music model failed: {exc}") from exc
    header = score_header(result.score, MUSIC_BPM_RANGE)
    played = await asyncio.to_thread(audio_bpm, result.audio, MUSIC_BPM_RANGE)
    model = catalog.get(spec.model)
    # Sized as admission sized it: the request's maximum, or the longest song with none.
    asked = body.duration_s if body.duration_s is not None else YUE2_MAX_S
    return MusicProbeOut(
        model=spec.model,
        duration_s=result.duration_s,
        bpm=header.bpm or body.bpm or 0,
        keyscale=header.keyscale or body.keyscale or "",
        seed=result.seed,
        seconds=stats.seconds,
        realtime_factor=round(result.duration_s / stats.seconds, 2) if stats.seconds else 0.0,
        free_before_gb=stats.free_before_gb,
        min_free_gb=stats.min_free_gb,
        peak_gb=stats.peak_gb,
        coload_gb=model.coload_gb if model else 0.0,
        need_gb=round(music_need_gb(model, asked), 1) if model else 0.0,
        page_cache_dropped_gb=round(stats.page_cache_dropped_gb, 1),
        samples=stats.samples,
        audio_base64=base64.b64encode(result.audio).decode() if body.include_audio else None,
        finish=result.finish,
        score=result.score,
        score_metre=header.timesignature,
        audio_bpm=played,
        phase_seconds=result.phase_seconds,
        telemetry=result.telemetry,
    )
