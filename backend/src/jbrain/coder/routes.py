"""`/api/coder/sessions` and `/api/coder/settings`: the owner's Coder surface
(CODER_SESSIONS_PLAN §5 C2 and C2b's network modes; the PWA screens over it are C4).

Create answers once every fast refusal has passed and the rows exist (202, state
`creating`); the reservation, the sandbox and the clone run in a background task the owner
follows on `GET /{sid}`. Start does the same for a stopped session, on its disk and with no
clone. The settings route applies the memory budget and the limits to the
supervisor BEFORE it saves them (limits, then the budget), so a value the supervisor refuses
is never stored.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import replace
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator

from jbrain.api.deps import OwnerDep
from jbrain.api.settings import get_settings_store
from jbrain.coder import desktop as coder_desktop
from jbrain.coder import netmode
from jbrain.coder import preview as coder_preview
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


NetworkMode = Literal["off", "code", "web"]
# Each checked whole by jbrain.coder.netmode; these only bound the body.
HostList = list[Annotated[str, Field(max_length=netmode.MAX_HOST_CHARS)]]


class CreateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Empty: no repo, the session starts on an empty `git init`ed work dir.
    repo_url: str = Field(default="", max_length=2000)
    branch: str = Field(default="main", max_length=200)
    model: str | None = Field(default=None, max_length=200)
    network_mode: NetworkMode = netmode.DEFAULT_MODE
    extra_hosts: HostList = Field(default_factory=list, max_length=netmode.MAX_EXTRA_HOSTS)
    # The desktop (C6b): a virtual display with Chromium the agent drives. Off by default.
    desktop: bool = False


class StartBody(BaseModel):
    """Optional: switch the desktop on or off for this start (omitted keeps it)."""

    model_config = ConfigDict(extra="forbid")

    desktop: bool | None = None


class NetworkBody(BaseModel):
    """A session's network mode, and its own Code hosts when given (else they stay)."""

    model_config = ConfigDict(extra="forbid")

    network_mode: NetworkMode
    extra_hosts: HostList | None = Field(default=None, max_length=netmode.MAX_EXTRA_HOSTS)


def spawn_launch(
    request: Request, deps: CoderDeps, prepared: coder_sessions.Prepared, *, clone: bool = True
) -> None:
    tasks: set[asyncio.Task[Any]] = request.app.state.__dict__.setdefault("coder_launches", set())
    ctx = owner_ctx(prepared.row.owner_id)

    async def run() -> None:
        try:
            await coder_sessions.launch(deps, ctx, prepared, clone=clone)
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
            network_mode=body.network_mode,
            extra_hosts=body.extra_hosts,
            desktop=body.desktop,
        )
    except CoderRefused as exc:
        raise refused(exc) from None
    spawn_launch(request, deps, prepared)
    return prepared.row.public()


def _hold(request: Request, sid: str) -> dict[str, str] | None:
    """Why the session's live turn is held, from the runner's memory (no I/O)."""
    runner = getattr(request.app.state, "coder_runner", None)
    return runner.hold(sid) if runner is not None else None


class JervDesktopBody(BaseModel):
    # The session Jerv may use as its desktop browser, or null to take it back.
    sid: str | None = Field(default=None, max_length=64)


@router.get("/coder/jerv-desktop")
async def jerv_desktop(request: Request, owner: OwnerDep) -> dict[str, Any]:
    """Which desktop session the owner gave Jerv (docs/plans/JERV_DESKTOP_PLAN.md)."""
    ctx = owner_ctx(owner.id)
    return await coder_desktop.jerv_state(deps_of(request), get_settings_store(request), ctx)


@router.put("/coder/jerv-desktop")
async def give_jerv_desktop(
    request: Request, owner: OwnerDep, body: JervDesktopBody
) -> dict[str, Any]:
    """Give Jerv a desktop session, or take it back: the owner's one allowance, after which
    nothing Jerv does on it waits on a card."""
    ctx = owner_ctx(owner.id)
    store = get_settings_store(request)
    try:
        return await coder_desktop.give_jerv(deps_of(request), store, ctx, body.sid)
    except CoderRefused as exc:
        raise refused(exc) from None


@router.get("/coder/sessions")
async def list_sessions(request: Request, owner: OwnerDep) -> list[dict[str, Any]]:
    deps = deps_of(request)
    return [
        {**row.public(), "hold": _hold(request, row.sid)}
        for row in await deps.repo.list(owner_ctx(owner.id))
    ]


def _sid(sid: str) -> str:
    if not SID_RE.fullmatch(sid):
        raise HTTPException(status_code=404, detail="no such Coder session")
    return sid


@router.get("/coder/sessions/{sid}")
async def get_session(request: Request, owner: OwnerDep, sid: str) -> dict[str, Any]:
    """The row, the supervisor's live view (state, disk use, whether the build is current)
    when it answers (`live` is null when it does not), and `hold`: why the live turn's
    completions are held right now (`update`, `busy` or `reattach`) and since when, or
    null."""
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
    return {**row.public(), "live": live, "hold": _hold(request, row.sid)}


@router.patch("/coder/sessions/{sid}")
async def set_network(
    request: Request, owner: OwnerDep, sid: str, body: NetworkBody
) -> dict[str, Any]:
    """The session's network mode (C2b). A live session's coder-egress lists change at once
    and a narrowing ends its open tunnels (`tunnels_cut`); a stopped one keeps the mode for
    its next start."""
    deps = deps_of(request)
    try:
        row, cut = await coder_sessions.set_network(
            deps,
            owner_ctx(owner.id),
            _sid(sid),
            network_mode=body.network_mode,
            extra_hosts=body.extra_hosts,
        )
    except CoderRefused as exc:
        raise refused(exc) from None
    return {**row.public(), "tunnels_cut": cut}


@router.post("/coder/sessions/{sid}/start", status_code=202)
async def start_session(
    request: Request, owner: OwnerDep, sid: str, body: StartBody | None = None
) -> dict[str, Any]:
    """Start a stopped session again on its disk, with fresh secrets: 202 once the fast
    refusals pass (state `creating`), then the sandbox is built in the background, without
    a clone. 409 for a session in any other state, or whose model the pooled engine no
    longer serves. `desktop` switches the desktop for this start and after."""
    deps = deps_of(request)
    desktop = body.desktop if body is not None else None
    try:
        prepared = await coder_sessions.prepare_start(
            deps, owner_ctx(owner.id), _sid(sid), desktop=desktop
        )
    except CoderRefused as exc:
        raise refused(exc) from None
    spawn_launch(request, deps, prepared, clone=False)
    return prepared.row.public()


@router.post("/coder/sessions/{sid}/stop")
async def stop_session(request: Request, owner: OwnerDep, sid: str) -> dict[str, Any]:
    deps = deps_of(request)
    try:
        row = await coder_sessions.stop(deps, owner_ctx(owner.id), _sid(sid), reason="owner")
    except CoderRefused as exc:
        raise refused(exc) from None
    # Off at stop (CODER_SESSIONS_PLAN C4); a stop from anywhere else is caught by the
    # preview's own re-check of the session's state.
    coder_preview.previews_of(request.app).turn_off(sid)
    return row.public()


@router.delete("/coder/sessions/{sid}", status_code=202)
async def delete_session(request: Request, owner: OwnerDep, sid: str) -> dict[str, Any]:
    """Marks the session `deleting`; the bookkeeping sweep removes its disk."""
    deps = deps_of(request)
    try:
        row = await coder_sessions.delete(deps, owner_ctx(owner.id), _sid(sid))
    except CoderRefused as exc:
        raise refused(exc) from None
    coder_preview.previews_of(request.app).turn_off(sid)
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
    turn_max_completions: int | None = _bounded("coder_turn_max_completions")
    turn_max_minutes: int | None = _bounded("coder_turn_max_minutes")
    # The Code network mode's host list (C2b), whole.
    code_hosts: HostList | None = Field(default=None, max_length=netmode.MAX_CODE_HOSTS)

    @model_validator(mode="after")
    def _disk_fits_total(self) -> SettingsBody:
        if (
            self.disk_gb is not None
            and self.disk_total_gb is not None
            and self.disk_gb > self.disk_total_gb
        ):
            raise ValueError("disk_gb must not exceed disk_total_gb")
        return self


def _settings_out(values: CoderSettings, code_hosts: tuple[str, ...]) -> dict[str, Any]:
    bounds = {
        key.removeprefix("coder_"): {"default": d, "min": lo, "max": hi}
        for key, (d, lo, hi) in CODER_LIMITS.items()
    }
    return {
        **values.as_keys(),
        "coder_code_hosts": list(code_hosts),
        "code_hosts_default": list(netmode.DEFAULT_CODE_HOSTS),
        "bounds": bounds,
    }


@router.get("/coder/settings")
async def get_settings(request: Request, owner: OwnerDep) -> dict[str, Any]:
    deps = deps_of(request)
    return _settings_out(await deps.limits(), await deps.code_hosts())


@router.put("/coder/settings")
async def put_settings(request: Request, owner: OwnerDep, body: SettingsBody) -> dict[str, Any]:
    deps = deps_of(request)
    store = request.app.state.settings_store
    before = await deps.limits()
    old_hosts = await deps.code_hosts()
    new_hosts = old_hosts
    if body.code_hosts is not None:
        try:
            new_hosts = netmode.canonical_hosts(body.code_hosts, limit=netmode.MAX_CODE_HOSTS)
        except netmode.HostsError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
    after = replace(before, **body.model_dump(exclude_none=True, exclude={"code_hosts"}))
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
    ctx = owner_ctx(owner.id)
    await store.set_coder_settings(ctx, after)
    if new_hosts != old_hosts:
        # Saved first: the push reads the list from the store, as every later one does. A
        # push the supervisor refuses puts the old list back.
        await store.set_coder_code_hosts(ctx, new_hosts)
        try:
            await coder_sessions.apply_code_hosts(deps, ctx, old_hosts)
        except coder_sup.CoderSupervisorError as exc:
            await store.set_coder_code_hosts(ctx, old_hosts)
            # The refused push may have half-landed (coder-egress took it, the answer was
            # lost): bring the lists back in line with the restored list, best effort.
            try:
                await coder_sessions.push_modes(deps)
            except coder_sup.CoderSupervisorError:
                log.warning("coder: re-pushing modes after a refused host list failed")
            raise HTTPException(
                status_code=503, detail=f"the Code host list was not applied ({exc.detail})"
            ) from None
    return _settings_out(after, new_hosts)
