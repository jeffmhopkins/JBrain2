"""Owner-only runtime control for the on-box image service (Wave G5).

The image sibling of api/llm_settings: report the ComfyUI service's state (its
catalog models, what's provisioned on disk, and the real VRAM headroom it
reports) and free its memory on demand. Owner-gated at the router — host memory
control is never a capability-token action.

Provisioning: `POST /provision` runs the supervisor's image-provision one-shot (the
catalog's weights synced, the ComfyUI image refreshed, the service brought up), the
PWA's "Download image model", so a box never waits on an update for its image model
(CLAUDE.md #10). `free` unloads, because ComfyUI loads a model on the generation that
needs it, not on command.
"""

import asyncio
from typing import Annotated, cast

import httpx
import structlog
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from jbrain import queue
from jbrain.api.deps import OwnerDep, SettingsDep, owner_only
from jbrain.api.notes import ctx_for
from jbrain.config import Settings
from jbrain.image_gen import catalog, weights
from jbrain.image_gen.comfyui_restart import COMFYUI_SERVICE
from jbrain.image_gen.gateway import ComfyUiGatewayClient, ComfyUiGatewayError
from jbrain.image_gen.gufo_music import YUE2_BEAT_CHECKED, YUE2_MODEL
from jbrain.image_gen.render import GUFO_BACKEND
from jbrain.settings_store import (
    IMAGE_KEEP_WARM_FOREVER,
    IMAGE_KEEP_WARM_MAX,
    SqlSettingsStore,
)

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/settings/image", dependencies=[Depends(owner_only)])

# The chat's Stop answers within this, whatever ComfyUI does: a hung interrupt is a 502.
_INTERRUPT_WAIT_S = 15.0


def get_comfyui_gateway(request: Request) -> ComfyUiGatewayClient | None:
    """The management client, or None when image hosting isn't configured (main.py
    wires it only when comfyui_url is set, mirroring the image_gen client)."""
    return cast("ComfyUiGatewayClient | None", request.app.state.comfyui_gateway)


GatewayDep = Annotated["ComfyUiGatewayClient | None", Depends(get_comfyui_gateway)]


class ImageModelInfo(BaseModel):
    """A catalog image model for the settings drawer: what it is, whether it's
    offered for routing, its nominal vs. real on-disk size, and its RAM estimate."""

    id: str
    label: str
    kind: str
    enabled: bool
    recommended: bool
    size_gb: float
    # Measured on-disk size of the provisioned files, or null when not on this box.
    disk_gb: float | None
    # Resident unified-memory footprint estimate (the RAM-budget reservation).
    vram_gb: float
    note: str
    # Rendered only by the debug probe until it is measured (YuE2 before Y1): the Music
    # screen doesn't offer it.
    probe_only: bool = False
    # YuE2 only: a stretch of a song can be re-rendered and spliced in, once Y1 has checked
    # that its beat holds; the song page hides *Redo this part* until then.
    redo_part: bool = False
    # Switched off by the owner in Settings: installed or not, no render uses it, and the Music
    # screen and jerv pass it over. An image model off gives way to the other of its kind.
    off: bool = False
    # Whether the owner may switch it off here (`SWITCHABLE_KINDS`).
    switchable: bool = False
    # A recommended model the owner removed, which Update then leaves out until it is
    # downloaded again by name.
    removed: bool = False


class ImageMemory(BaseModel):
    """Real VRAM/unified-memory gauge straight from ComfyUI's /system_stats. None when the
    service is unreachable or didn't report it. `total_gb - free_gb` is DEVICE-WIDE (it
    includes the LLM engine's models), so only `process_gb` may be drawn as the image
    service's own share."""

    total_gb: float
    free_gb: float
    process_gb: float | None = None


class ImageSettingsOut(BaseModel):
    # Off by default; the drawer still lists the catalog so the operator sees what
    # they could provision via scripts/comfyui-setup.sh.
    enabled: bool
    # Best-effort live reachability of the ComfyUI service.
    reachable: bool
    models: list[ImageModelInfo]
    memory: ImageMemory | None = None


def _enabled(settings: Settings) -> bool:
    # The URL is the functional gate (main.py wires the clients on it).
    return bool(settings.comfyui_url)


# The kinds the owner can switch off: every one (owner, 2026-12-20 for music, 2026-12-22 for the
# rest). A picture caller (covers, the RPG, avatars) names no model or the 4B, so an image model
# off gives way to the other of its kind in the render (`ImageRenderService.image_model`).
SWITCHABLE_KINDS = frozenset({"generate", "edit", "music"})


def _model_info(
    settings: Settings,
    m: catalog.ImageModel,
    off: frozenset[str] = frozenset(),
    removed: frozenset[str] = frozenset(),
) -> ImageModelInfo:
    enabled = _enabled(settings) and weights.is_provisioned(settings.comfyui_models_dir, m)
    disk = weights.weights_size_gb(settings.comfyui_models_dir, m) if _enabled(settings) else None
    return ImageModelInfo(
        id=m.id,
        label=m.label,
        kind=m.kind,
        enabled=enabled,
        recommended=m.recommended,
        size_gb=m.size_gb,
        disk_gb=disk,
        vram_gb=m.vram_gb,
        note=m.note,
        probe_only=m.probe_only,
        redo_part=m.id == YUE2_MODEL and YUE2_BEAT_CHECKED,
        off=m.id in off,
        switchable=m.kind in SWITCHABLE_KINDS,
        removed=m.recommended and m.id in removed,
    )


async def _snapshot(
    settings: Settings, gateway: ComfyUiGatewayClient | None, request: Request
) -> ImageSettingsOut:
    status = await gateway.status() if (gateway and _enabled(settings)) else None
    off = await _models_off(request)
    removed = weights.owner_removed(settings.comfyui_models_dir)
    memory = (
        ImageMemory(
            total_gb=status.vram_total_gb,
            free_gb=status.vram_free_gb,
            process_gb=status.process_gb,
        )
        if status and status.vram_total_gb is not None and status.vram_free_gb is not None
        else None
    )
    return ImageSettingsOut(
        enabled=_enabled(settings),
        reachable=bool(status and status.reachable),
        models=[_model_info(settings, m, off, removed) for m in catalog.CATALOG],
        memory=memory,
    )


async def _models_off(request: Request) -> frozenset[str]:
    """The switched-off set; unreadable, every model reads as on, so the drawer still loads and
    shows its service and downloads (the render core fails open the same way)."""
    try:
        return await _settings_store(request).gen_models_off(queue.SYSTEM_CTX)
    except Exception:
        log.warning("image_settings.models_off_unreadable", exc_info=True)
        return frozenset()


@router.get("")
async def read_image_settings(
    request: Request, settings: SettingsDep, gateway: GatewayDep
) -> ImageSettingsOut:
    return await _snapshot(settings, gateway, request)


@router.post("/free")
async def free_image_memory(
    request: Request, settings: SettingsDep, gateway: GatewayDep
) -> ImageSettingsOut:
    """Unload cached models and free the service's memory. 409 when image hosting
    is off; 502 if ComfyUI rejects or can't be reached."""
    if not (gateway and _enabled(settings)):
        raise HTTPException(status_code=409, detail="image hosting is not enabled")
    render = getattr(request.app.state, "image_render", None)
    if render is not None:
        # A render in flight is stopped and a warm YuE2 unloaded too, which ComfyUI's own free
        # below cannot reach.
        await render.free_for_settings()
    try:
        await gateway.free()
    except ComfyUiGatewayError as exc:
        # Unreachable because the render core is restarting it to free what it kept: that
        # restart is the free the owner asked for, not a failure.
        if render is None or not render.busy():
            raise HTTPException(status_code=502, detail=f"comfyui free failed: {exc}") from exc
    # The render service may be holding the model warm on its idle timer; it is gone now, so
    # the next render must budget for a full load again.
    if render is not None:
        render.mark_cold()
        # ComfyUI's free keeps the weights in its RAM on this box: a restart, under the render
        # lock, gives them back once this answer is on its way.
        render.restart_held_in_background()
    return await _snapshot(settings, gateway, request)


@router.post("/interrupt", status_code=202)
async def interrupt_image_render(
    request: Request, settings: SettingsDep, gateway: GatewayDep
) -> dict[str, str]:
    """Stop the in-flight generation (the chat 'Stop render' control). 409 when
    image hosting is off; 502 if ComfyUI rejects or can't be reached. The blocked
    generate/edit tool then returns and the turn continues. Through the render core, which
    stops a YuE2 song by its own backend."""
    if not (gateway and _enabled(settings)):
        raise HTTPException(status_code=409, detail="image hosting is not enabled")
    render = getattr(request.app.state, "image_render", None)
    try:
        await asyncio.wait_for(
            render.interrupt() if render is not None else gateway.interrupt(), _INTERRUPT_WAIT_S
        )
    except ComfyUiGatewayError as exc:
        raise HTTPException(status_code=502, detail=f"comfyui interrupt failed: {exc}") from exc
    except TimeoutError as exc:
        raise HTTPException(status_code=502, detail="comfyui didn't answer the interrupt") from exc
    return {"status": "interrupted"}


class ServiceActionOut(BaseModel):
    service: str
    action: str  # "start" | "stop"


def _supervisor(request: Request) -> httpx.AsyncClient:
    return cast(httpx.AsyncClient, request.app.state.supervisor_client)


def _sup_headers(settings: Settings) -> dict[str, str]:
    return {"Authorization": f"Bearer {settings.supervisor_token}"}


async def toggle_service(request: Request, settings: Settings, action: str) -> ServiceActionOut:
    """Proxy a start/stop of the comfyui compose service to the supervisor (the
    only holder of the Docker socket). 409 when image hosting is off; 404 when the
    service was never provisioned (no container to toggle)."""
    if not _enabled(settings):
        raise HTTPException(status_code=409, detail="image hosting is not enabled")
    resp = await _supervisor(request).post(
        f"/{action}", json={"service": COMFYUI_SERVICE}, headers=_sup_headers(settings)
    )
    if resp.status_code == 404:
        raise HTTPException(status_code=404, detail="comfyui service is not provisioned")
    if action == "start" and resp.status_code >= 500:
        # A plain container start fails when an update recreated the compose network under
        # a stopped container ("network … not found"), and no button could recover it. The
        # image-provision one-shot ends in a forced `compose up`, which recreates it; the
        # Settings poll shows it reachable once it is up.
        log.warning("comfyui.start_failed", status=resp.status_code, body=resp.text[:500])
        await start_provision(request, settings)
        return ServiceActionOut(service=COMFYUI_SERVICE, action=action)
    resp.raise_for_status()
    # Stopped or restarted, ComfyUI holds nothing: the next render must budget a cold load,
    # not the warm remainder.
    render = getattr(request.app.state, "image_render", None)
    if render is not None:
        render.mark_cold()
    return ServiceActionOut(service=COMFYUI_SERVICE, action=action)


class KeepWarmIn(BaseModel):
    # Seconds the model stays loaded after a render: 0 frees it at once, -1 keeps it until
    # freed (an RPG session), anything else up to a day is a timer.
    seconds: int


class KeepWarmOut(BaseModel):
    seconds: int


def _settings_store(request: Request) -> SqlSettingsStore:
    return cast(SqlSettingsStore, request.app.state.settings_store)


@router.get("/keep-warm")
async def read_keep_warm(request: Request, principal: OwnerDep) -> KeepWarmOut:
    return KeepWarmOut(seconds=await _settings_store(request).image_keep_warm_s(ctx_for(principal)))


@router.put("/keep-warm")
async def set_keep_warm(request: Request, principal: OwnerDep, body: KeepWarmIn) -> KeepWarmOut:
    """Store the keep-warm time and re-time a model that is warm right now, so "never" holds
    the one already loaded and a shorter time frees it on the new schedule."""
    if body.seconds != IMAGE_KEEP_WARM_FOREVER and not 0 <= body.seconds <= IMAGE_KEEP_WARM_MAX:
        raise HTTPException(
            status_code=422,
            detail=f"keep-warm must be 0..{IMAGE_KEEP_WARM_MAX} seconds, or -1 for never",
        )
    await _settings_store(request).set_image_keep_warm_s(ctx_for(principal), body.seconds)
    render = getattr(request.app.state, "image_render", None)
    if render is not None:
        await render.apply_keep_warm()
    return KeepWarmOut(seconds=body.seconds)


async def start_provision(
    request: Request,
    settings: Settings,
    ids: list[str] | None = None,
    *,
    remove: bool = False,
) -> dict[str, object]:
    """Start the image-provision one-shot: the recommended set and ComfyUI up, or, with `ids`,
    just those opt-in models installed (or removed). 409 when image hosting is off (there is
    no service to provision) or another one-shot (an update, an LLM download) is running."""
    if not _enabled(settings):
        raise HTTPException(status_code=409, detail="image hosting is not enabled")
    body = {"ids": ids, "remove": remove} if ids else None
    resp = await _supervisor(request).post(
        "/image-provision", json=body, headers=_sup_headers(settings)
    )
    if resp.status_code == 409:
        # The supervisor says which: an update or download, an engine switch, a cleanup.
        try:
            detail = str(resp.json().get("detail") or "")
        except ValueError:
            detail = ""
        raise HTTPException(status_code=409, detail=detail or "another operation is running")
    resp.raise_for_status()
    # The weights and the container are about to change under it: the next render loads cold.
    render = getattr(request.app.state, "image_render", None)
    if render is not None:
        render.mark_cold()
        # The same run rebuilds or removes the gufo-music service, and YuE2 with it.
        render.mark_cold(GUFO_BACKEND)
    return cast(dict[str, object], resp.json())


async def provision_status(request: Request, settings: Settings) -> dict[str, object]:
    """The image-provision one-shot's {state, exit_code, log_tail, target}: `target` is ""
    for the whole set and "download <id>" or "remove <id>" for one opt-in model."""
    resp = await _supervisor(request).get(
        "/image-provision/status", params={"tail": 80}, headers=_sup_headers(settings)
    )
    resp.raise_for_status()
    return cast(dict[str, object], resp.json())


@router.post("/provision", status_code=202)
async def provision_image_model(request: Request, settings: SettingsDep) -> dict[str, object]:
    """Download the catalog's image model onto the box and start ComfyUI."""
    return await start_provision(request, settings)


@router.get("/provision/status")
async def image_provision_status(request: Request, settings: SettingsDep) -> dict[str, object]:
    """The download's state (none / running / exited) and its log tail."""
    return await provision_status(request, settings)


def catalog_model(model_id: str) -> catalog.ImageModel:
    """The catalog's model by id, or a 404. Any model may be downloaded or removed by itself
    (owner, 2026-12-22): the sync keeps a file another installed model still reads, and writes a
    removed recommended model down so Update leaves it out."""
    model = catalog.get(model_id)
    if model is None:
        raise HTTPException(status_code=404, detail=f"no image model {model_id!r}")
    return model


async def change_model(
    request: Request, settings: Settings, model_id: str, *, remove: bool
) -> dict[str, object]:
    """Download or remove one model through the image-provision one-shot. Its status names the
    run (`target`), so the model's row follows only its own."""
    model = catalog_model(model_id)
    if not _enabled(settings):
        raise HTTPException(status_code=409, detail="image hosting is not enabled")
    # A supervisor from before per-model runs ignores the ids and would run the whole-set
    # sync instead (and recreate ComfyUI); its status has no `target`, which tells it apart.
    status = await provision_status(request, settings)
    if "target" not in status:
        raise HTTPException(
            status_code=409,
            detail="the box's supervisor predates per-model downloads: run Ops → Update first",
        )
    # Asked before anything is stopped: the supervisor would refuse the run anyway, and the
    # owner's song must not die for a removal that never starts.
    if status.get("state") == "running":
        raise HTTPException(
            status_code=409, detail="another image-model download or removal is running"
        )
    render = getattr(request.app.state, "image_render", None)
    # A render in flight or a warm model lets go of its files before they are deleted.
    if remove and render is not None and not await render.free_for_settings():
        raise HTTPException(
            status_code=409,
            detail="a render is still stopping: try the removal again in a moment",
        )
    # A model's file siblings go with it: removing klein's generate alone would free nothing
    # (its edit reads every file), and fetching one brings the other back with it anyway.
    ids = [m.id for m in catalog.file_siblings(model)]
    return await start_provision(request, settings, ids, remove=remove)


@router.post("/models/{model_id}/download", status_code=202)
async def download_image_model(
    model_id: str, request: Request, settings: SettingsDep
) -> dict[str, object]:
    """Download one model: an opt-in one (YuE2), which Update never fetches unasked, or a
    recommended one the owner removed, which comes off the removed list. Poll
    `GET /provision/status`."""
    return await change_model(request, settings, model_id, remove=False)


@router.post("/models/{model_id}/remove", status_code=202)
async def remove_image_model(
    model_id: str, request: Request, settings: SettingsDep
) -> dict[str, object]:
    """Delete one model's files, keeping any another installed model reads. Poll
    `GET /provision/status`."""
    return await change_model(request, settings, model_id, remove=True)


class ModelSwitchIn(BaseModel):
    on: bool


class ModelSwitchOut(BaseModel):
    id: str
    off: bool


@router.put("/models/{model_id}/switch")
async def switch_image_model(
    model_id: str, request: Request, principal: OwnerDep, body: ModelSwitchIn
) -> ModelSwitchOut:
    """Switch one music model on or off. Off keeps its weights and stops every render with it
    from the next request (the render core reads the set per request); a song already
    rendering finishes. 404 unknown, 409 a kind that can't be switched off."""
    model = catalog.get(model_id)
    if model is None:
        raise HTTPException(status_code=404, detail=f"no image model {model_id!r}")
    if model.kind not in SWITCHABLE_KINDS:
        raise HTTPException(status_code=409, detail=f"{model.label} can't be switched off")
    off = await _settings_store(request).set_gen_model_off(
        ctx_for(principal), model_id, not body.on
    )
    # The painters' sync gates read the set the core last saw: a klein switched back on must
    # not stay off for them until some unrelated render happens to reread it.
    render = getattr(request.app.state, "image_render", None)
    if render is not None:
        await render.models_off()
    return ModelSwitchOut(id=model_id, off=model_id in off)


@router.post("/service/start", status_code=202)
async def start_image_service(request: Request, settings: SettingsDep) -> ServiceActionOut:
    """Start the (provisioned, stopped) ComfyUI service via the supervisor."""
    return await toggle_service(request, settings, "start")


@router.post("/service/stop", status_code=202)
async def stop_image_service(request: Request, settings: SettingsDep) -> ServiceActionOut:
    """Stop the ComfyUI service via the supervisor (frees its memory by halting it)."""
    return await toggle_service(request, settings, "stop")
