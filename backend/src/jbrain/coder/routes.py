"""`/api/coder/sessions` and `/api/coder/settings`: the owner's Coder surface
(CODER_SESSIONS_PLAN §5 C2; the PWA screens over it are C4).

Create answers once every fast refusal has passed and the rows exist (202, state
`creating`); the reservation, the sandbox and the clone run in a background task the owner
follows on `GET /{sid}`. The settings route applies the memory budget and the limits to the
supervisor BEFORE it saves them (limits, then the budget), so a value the supervisor refuses
is never stored.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import replace
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator

from jbrain.api.deps import OwnerDep
from jbrain.coder import sessions as coder_sessions
from jbrain.coder import supervisor as coder_sup
from jbrain.coder.registry import SID_RE
from jbrain.coder.sessions import CoderDeps, CoderRefused, owner_ctx
from jbrain.settings_store import CODER_LIMITS, CoderSettings

log = logging.getLogger(__name__)

router = APIRouter()


def deps_of(request: Request) -> CoderDeps:
    deps = getattr(request.app.state, "coder_deps", None)
    if not isinstance(deps, CoderDeps):
        raise HTTPException(status_code=503, detail="Coder is not available on this box")
    return deps


def refused(exc: CoderRefused | coder_sup.CoderSupervisorError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=exc.detail)


class CreateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repo_url: str = Field(max_length=2000)
    branch: str = Field(default="main", max_length=200)
    model: str | None = Field(default=None, max_length=200)


def spawn_launch(request: Request, deps: CoderDeps, prepared: coder_sessions.Prepared) -> None:
    tasks: set[asyncio.Task[Any]] = request.app.state.__dict__.setdefault("coder_launches", set())
    ctx = owner_ctx(prepared.row.owner_id)

    async def run() -> None:
        try:
            await coder_sessions.launch(deps, ctx, prepared)
        except Exception:  # noqa: BLE001 — the row records why; the owner reads it there
            log.warning("coder launch failed sid=%s", prepared.row.sid, exc_info=True)

    task = asyncio.create_task(run())
    tasks.add(task)
    task.add_done_callback(tasks.discard)


@router.post("/coder/sessions", status_code=202)
async def create_session(request: Request, owner: OwnerDep, body: CreateBody) -> dict[str, Any]:
    deps = deps_of(request)
    try:
        prepared = await coder_sessions.prepare(
            deps,
            owner_ctx(owner.id),
            owner.id,
            repo_url=body.repo_url,
            branch=body.branch,
            model=body.model,
        )
    except CoderRefused as exc:
        raise refused(exc) from None
    spawn_launch(request, deps, prepared)
    return prepared.row.public()


@router.get("/coder/sessions")
async def list_sessions(request: Request, owner: OwnerDep) -> list[dict[str, Any]]:
    deps = deps_of(request)
    return [row.public() for row in await deps.repo.list(owner_ctx(owner.id))]


def _sid(sid: str) -> str:
    if not SID_RE.fullmatch(sid):
        raise HTTPException(status_code=404, detail="no such Coder session")
    return sid


@router.get("/coder/sessions/{sid}")
async def get_session(request: Request, owner: OwnerDep, sid: str) -> dict[str, Any]:
    """The row, and the supervisor's live view (state, disk use, whether the build is
    current) when it answers; `live` is null when it does not."""
    deps = deps_of(request)
    row = await deps.repo.get(owner_ctx(owner.id), _sid(sid))
    if row is None:
        raise HTTPException(status_code=404, detail="no such Coder session")
    live: dict[str, Any] | None = None
    if row.state not in ("deleted",):
        try:
            live = await coder_sup.session_status(deps.supervisor, deps.token, sid)
        except coder_sup.CoderSupervisorError:
            live = None
    return {**row.public(), "live": live}


@router.post("/coder/sessions/{sid}/stop")
async def stop_session(request: Request, owner: OwnerDep, sid: str) -> dict[str, Any]:
    deps = deps_of(request)
    try:
        row = await coder_sessions.stop(deps, owner_ctx(owner.id), _sid(sid), reason="owner")
    except CoderRefused as exc:
        raise refused(exc) from None
    return row.public()


@router.delete("/coder/sessions/{sid}", status_code=202)
async def delete_session(request: Request, owner: OwnerDep, sid: str) -> dict[str, Any]:
    """Marks the session `deleting`; the bookkeeping sweep removes its disk."""
    deps = deps_of(request)
    try:
        row = await coder_sessions.delete(deps, owner_ctx(owner.id), _sid(sid))
    except CoderRefused as exc:
        raise refused(exc) from None
    return row.public()


# --- settings -------------------------------------------------------------------------------


def _bounded(key: str) -> Any:
    _, low, high = CODER_LIMITS[key]
    return Field(default=None, ge=low, le=high)


class SettingsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_live: int | None = _bounded("coder_max_live")
    memory_gb: int | None = _bounded("coder_memory_gb")
    disk_gb: int | None = _bounded("coder_disk_gb")
    disk_total_gb: int | None = _bounded("coder_disk_total_gb")
    idle_stop_h: int | None = _bounded("coder_idle_stop_h")
    max_lifetime_h: int | None = _bounded("coder_max_lifetime_h")

    @model_validator(mode="after")
    def _disk_fits_total(self) -> SettingsBody:
        if (
            self.disk_gb is not None
            and self.disk_total_gb is not None
            and self.disk_gb > self.disk_total_gb
        ):
            raise ValueError("disk_gb must not exceed disk_total_gb")
        return self


def _settings_out(values: CoderSettings) -> dict[str, Any]:
    bounds = {
        key.removeprefix("coder_"): {"default": d, "min": lo, "max": hi}
        for key, (d, lo, hi) in CODER_LIMITS.items()
    }
    return {**values.as_keys(), "bounds": bounds}


@router.get("/coder/settings")
async def get_settings(request: Request, owner: OwnerDep) -> dict[str, Any]:
    return _settings_out(await deps_of(request).limits())


@router.put("/coder/settings")
async def put_settings(request: Request, owner: OwnerDep, body: SettingsBody) -> dict[str, Any]:
    deps = deps_of(request)
    store = request.app.state.settings_store
    before = await deps.limits()
    after = replace(before, **body.model_dump(exclude_none=True))
    if after.disk_gb > after.disk_total_gb:
        # One side sent alone, against the stored other side.
        raise HTTPException(status_code=422, detail="disk_gb must not exceed disk_total_gb")
    try:
        # Limits first: they are re-pushed from the saved values before every create and
        # sweep, so a refused budget after them heals; a budget applied to the slice and
        # then a refused limit would stay applied but unsaved.
        await coder_sup.set_limits(
            deps.supervisor,
            deps.token,
            max_live=after.max_live,
            disk_gb=after.disk_gb,
            disk_total_gb=after.disk_total_gb,
        )
        if after.memory_gb != before.memory_gb:
            await coder_sup.set_budget(deps.supervisor, deps.token, after.memory_gb)
    except coder_sup.CoderSupervisorError as exc:
        raise refused(exc) from None
    await store.set_coder_settings(owner_ctx(owner.id), after)
    return _settings_out(after)
