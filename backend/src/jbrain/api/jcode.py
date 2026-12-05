"""Owner-gated proxy to the jcode control server (code mode, Wave J2).

The api owns no coding agent — it proxies an owner's sandboxed session to the
internal control server and keeps a durable owner-only index (`jcode_sessions`)
for the launcher. The session is driven through its interactive terminal (a
WebSocket PTY, see `api.jcode_terminal`); there is no turn/SSE surface. Every
route is `owner_only` — non-owner principals never reach code mode.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import replace
from typing import TYPE_CHECKING, cast

import httpx
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from jbrain import box_events, queue
from jbrain.api.deps import JcodeAccessDep, OwnerDep
from jbrain.api.engine import refuse_while_switching
from jbrain.config import Settings
from jbrain.db import SessionContext, scoped_session
from jbrain.jcode import JcodeApi, JcodeError
from jbrain.llm import engine as llm_engine
from jbrain.llm import gpu_guard, local_catalog
from jbrain.llm.local_gateway import LocalGatewayError
from jbrain.llm.residency import ResidencyError
from jbrain.models.jcode import JcodeSessionRepo, JcodeSessionRow
from jbrain.settings_store import JCODE_PLANNER_SAME, SqlSettingsStore

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from jbrain.llm.local_gateway import LocalGateway

log = logging.getLogger(__name__)

# Every route declares `owner: OwnerDep`, which runs `owner_only` and 403s a
# non-owner — so code mode is owner-only without a router-level dependency.
router = APIRouter()


# The control server mints opaque ids (hex / uuid). Validate the shape at the api
# boundary so a caller-supplied sid can never carry a `/` or `..` into the control
# server's URL path (review S2) — even though the base host is pinned.
_SID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

# The shipped default, for when both the owner's pick and the box's env name a retired model.
_DEFAULT_JCODE_MODEL: str = Settings.model_fields["jcode_model"].default


def _valid_sid(sid: str) -> None:
    if not _SID_RE.match(sid):
        raise HTTPException(status_code=404, detail="unknown session")


def _client(request: Request) -> JcodeApi:
    client = getattr(request.app.state, "jcode_client", None)
    if client is None:
        raise HTTPException(status_code=404, detail="code mode is not enabled")
    return cast(JcodeApi, client)


def _owner_ctx(principal_id: str) -> SessionContext:
    return SessionContext(principal_id=principal_id, principal_kind="owner")


def _maker(request: Request) -> async_sessionmaker[AsyncSession]:
    return cast("async_sessionmaker[AsyncSession]", request.app.state.session_maker)


def _store(request: Request) -> SqlSettingsStore:
    return cast(SqlSettingsStore, request.app.state.settings_store)


async def _resolve_model(request: Request, owner_id: str) -> str:
    """The model a new session runs: the owner's stored selection (Settings → LLM),
    else the JBRAIN_JCODE_MODEL config default. Read here rather than via a Depends
    so the unconfigured/owner gating runs before any settings access.

    The stored id is taken as-is — not re-validated against the currently-installed
    set. If the owner picked a model and later uninstalled it, the turn fails at the
    gateway (same as the default before its weights are provisioned); the settings
    screen surfaces that via the dropdown's "(not installed)" option. A RETIRED id is the
    exception: no install path can ever bring it back, so a pick or a box `.env` value that
    predates the catalog cut falls through to the next choice instead of failing forever."""
    settings = cast("Settings", request.app.state.settings)
    stored = await _store(request).jcode_model(_owner_ctx(owner_id))
    for pick in (stored, settings.jcode_model):
        if pick and pick not in local_catalog.RETIRED_IDS:
            return pick
    return _DEFAULT_JCODE_MODEL


def _served_model(model_id: str) -> str:
    """The gateway's served-model name for a catalog id (they match for the coder, but
    resolve via the catalog to be correct)."""
    m = local_catalog.get(model_id)
    return m.served_model if m else model_id


def _turn_disrupted_by_coder(
    running_kinds: Sequence[str], resident: Sequence[str], coder_served: str
) -> bool:
    """Whether an in-flight on-box turn would be ENDED by activating code mode: a worker job
    is running AND a non-coder model is resident in the gateway — the model that handler is
    mid-call on, which warming the coder unloads. A job on the separate embed/TEI service
    leaves nothing reasoning-resident, so it isn't flagged: activating code mode wouldn't
    disrupt it (and it must not be cancelled). The launcher gates its power-on toggle on this,
    and `set_power` cancels exactly this turn once the owner confirms."""
    return bool(running_kinds) and any(r != coder_served for r in resident)


async def _resolve_planner_model(request: Request, owner_id: str) -> str:
    """The SERVED name of the planner for grok's `plan` subagent, or "" for single-model
    (the executor plans too — no separate pin). Resolves the owner's stored selection: the
    "same" sentinel → "" (single model); else the stored id, falling back to the
    JBRAIN_JCODE_PLANNER_MODEL config default (the split planner). Passed per session as
    JCODE_GROK_PLAN_MODEL; grok-config.sh omits the pin when it's empty or not installed."""
    settings = cast("Settings", request.app.state.settings)
    stored = await _store(request).jcode_planner_model(_owner_ctx(owner_id))
    if stored == JCODE_PLANNER_SAME:
        return ""
    if stored in local_catalog.RETIRED_IDS:
        stored = ""
    picked = stored or settings.jcode_planner_model
    # A retired planner can never load; the executor planning too beats a dead `plan` pin.
    return "" if picked in local_catalog.RETIRED_IDS else _served_model(picked)


def _warm_errors(request: Request) -> dict[str, str]:
    """Why the last warm of each served name failed, or absent if it did not.

    The companion to `_warming_models`: that Counter says a warm is IN FLIGHT, and the screen
    keys its bar off it. Nothing said a warm had FINISHED BADLY, so a refused load left the
    bar up forever (`loading = warming || (warmRequested && !loaded)` never settles). Cleared
    when a fresh warm starts, so a retry is not shown the previous failure."""
    state = request.app.state
    errors = getattr(state, "jcode_warm_errors", None)
    if errors is None:
        errors = {}
        state.jcode_warm_errors = errors
    return cast("dict[str, str]", errors)


def _warming_models(request: Request) -> Counter[str]:
    """In-flight warm tasks per served-model name — the readiness signal the loading bar
    polls. Tied to the warm task's lifecycle (not gateway `running()`, which lists a model
    as soon as a load is *requested*, before its weights finish reading in). A Counter, not
    a set: concurrent creates warm the SAME coder, so the flag must stay up until the LAST
    of them finishes (a set would let the first done-callback clear it early)."""
    state = request.app.state
    warming = getattr(state, "jcode_warming", None)
    if warming is None:
        warming = Counter()
        state.jcode_warming = warming
    return cast("Counter[str]", warming)


def _warm_tasks(request: Request) -> set[asyncio.Task[None]]:
    state = request.app.state
    tasks = getattr(state, "jcode_warm_tasks", None)
    if tasks is None:
        tasks = set()
        state.jcode_warm_tasks = tasks
    return cast("set[asyncio.Task[None]]", tasks)


async def _warm_model(
    gateway: LocalGateway,
    served: str,
    residency: object | None = None,
    errors: dict[str, str] | None = None,
) -> None:
    # Give the coder the whole box: if it's NOT already resident, evict every OTHER model
    # then load it; if it IS already resident, do nothing (no evict, no reload). A cold
    # 80B load reads tens of GB (blocks up to ~2 min), so this runs in the background —
    # never blocking session creation. NOT unloaded later: the coder stays resident until
    # another JBrain task loads a different model (the gateway swaps it then). The evicted
    # models are recorded so code power-off's restore returns the box to its prior set.
    #
    # This used to wrap the whole body in `contextlib.suppress(Exception)`, justified as "a
    # gateway hiccup must never break a session". It could not: this runs in a detached
    # `create_task` and the route returned before it started, so nothing raised here was ever
    # able to reach a session. What the suppress actually did was eat a DELIBERATE refusal —
    # `GpuBudgetError` from the device pre-flight — AFTER the eviction loop had already
    # emptied the box. The owner was left with nothing resident, no coder, no log line, no
    # vitals row, and a progress bar that never ends (the screen's `loading` stays true while
    # `warmRequested && !loaded`). Every failure below is now named and surfaced.
    resident = await gateway.running()
    # Already loaded → no-op: don't evict anything and don't re-probe a load (which
    # could force the gateway to re-read the weights). Switching to the coder when
    # it's already on the box must be instant.
    if served in resident:
        return
    evicted: list[str] = []
    with box_events.because("code mode is taking the box"):
        for other in resident:
            with contextlib.suppress(LocalGatewayError):
                await gateway.unload(other)
                evicted.append(other)
    if evicted and residency is not None:
        residency.note_evicted(evicted)  # type: ignore[attr-defined]
    try:
        await gateway.load(served)
    except (ResidencyError, gpu_guard.GpuBudgetError) as exc:
        # A refusal, not a fault: the box said no and nothing is wrong with it. The eviction
        # above has already happened, so this is the state the owner most needs told about —
        # they asked for the coder and now have an empty box.
        log.warning("jcode.warm_refused model=%s evicted=%s error=%s", served, evicted, exc)
        if errors is not None:
            errors[served] = str(exc)
        await box_events.record(box_events.MODEL_LOAD, served, detail=str(exc), status="failed")
        raise
    except Exception as exc:
        log.warning("jcode.warm_failed model=%s evicted=%s error=%r", served, evicted, exc)
        if errors is not None:
            errors[served] = f"the gateway could not load {served}: {exc}"
        raise


def _warm_coder(request: Request, model_id: str) -> None:
    """Fire-and-forget warm of the coder: if it isn't already resident, evict the other
    models and load it (a no-op when it's already on the box — no eviction, no reload).
    Triggered ONLY by the explicit warm route, after the session screen has confirmed the
    swap with the owner — never automatically on session create, so we never evict a model
    the owner is using (and didn't ask to replace) just by opening code mode."""
    settings = cast("Settings", request.app.state.settings)
    if not settings.local_llm_enabled:
        return
    gateway = getattr(request.app.state, "local_gateway", None)
    if gateway is None:
        return
    served = _served_model(model_id)
    # Mark warming BEFORE the task starts so the very first status poll (which can race
    # the task) already sees it — and keep it up until the task finishes (the blocking
    # health-gated load is the true readiness window the bar should span). Refcounted so
    # overlapping creates of the same coder don't clear each other early.
    warming = _warming_models(request)
    warming[served] += 1
    residency = getattr(request.app.state, "residency", None)
    errors = _warm_errors(request)
    errors.pop(served, None)  # a retry must not be shown the previous failure
    task = asyncio.create_task(_warm_model(gateway, served, residency, errors))
    tasks = _warm_tasks(request)
    tasks.add(task)

    def _done(t: asyncio.Task[None]) -> None:
        tasks.discard(t)
        warming[served] -= 1
        if warming[served] <= 0:
            del warming[served]
        # Retrieve the exception even though `_warm_model` has already recorded it: an
        # un-retrieved task exception surfaces only as "Task exception was never retrieved"
        # at GC, which is silence wearing a different hat. The error store is the channel;
        # this just stops the interpreter warning about the one we deliberately raised.
        if not t.cancelled():
            t.exception()

    task.add_done_callback(_done)


_REPO = JcodeSessionRepo()


class CreateSessionBody(BaseModel):
    repo: str = ""
    branch: str = "main"
    work_branch: str = ""
    # Per-session internet capability (docs/plans/JCODE_GROK_INTERNET_PLAN.md). Fixed at
    # create. `internet_search` exposes the SearXNG-backed web-search/web-fetch helpers to
    # the sandbox CLIs; `internet_egress` is the separate raw-outbound opt-in.
    internet_search: bool = False
    internet_egress: bool = False


class RenameBody(BaseModel):
    title: str = ""


class PreviewBody(BaseModel):
    port: int | None = Field(default=None, ge=1, le=65535)


@router.post("/jcode/sessions", status_code=201)
async def create_session(
    body: CreateSessionBody, owner: OwnerDep, request: Request
) -> dict[str, object]:
    # 404 first when code mode is unconfigured, before any settings read. The model
    # is fixed at create (the owner's selection, else the default) so a mid-session
    # settings change never re-points a live session.
    client = _client(request)
    model = await _resolve_model(request, owner.id)
    planner = await _resolve_planner_model(request, owner.id)
    try:
        session = await client.create_session(
            body.repo,
            body.branch,
            body.work_branch,
            model,
            planner,
            internet_search=body.internet_search,
            internet_egress=body.internet_egress,
        )
    except JcodeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    async with scoped_session(_maker(request), _owner_ctx(owner.id)) as db:
        await _REPO.upsert(
            db,
            id=session["id"],
            repo=session.get("repo", ""),
            branch=session.get("branch", "main"),
            work_branch=session.get("work_branch", ""),
            status=session.get("status", "ready"),
        )
    # The coder is NOT warmed here: a session opening must not silently evict whatever
    # model is resident. The session screen polls /jcode/model, and — when the coder isn't
    # already loaded — asks the owner before POSTing /jcode/model/warm to do the swap.
    return session


async def _model_payload(request: Request, owner_id: str) -> dict[str, object]:
    """The code-mode model status: the configured coder, whether it's resident, whether a
    warm is in flight (plus a real load fraction while it is), and what else is currently on
    the box (so the screen can tell the owner which model a swap would evict)."""
    settings = cast("Settings", request.app.state.settings)
    model_id = await _resolve_model(request, owner_id)
    served = _served_model(model_id)
    cat = local_catalog.get(model_id)
    running: set[str] = set()
    gateway = getattr(request.app.state, "local_gateway", None)
    if settings.local_llm_enabled and gateway is not None:
        running = await cast("LocalGateway", gateway).running()
    # `warming` is the bar's primary signal: true while the warm task runs (eviction +
    # the up-to-2-min health-gated load). `loaded` alone races true early, so the bar
    # keys off `warming` to stay up for the whole real load.
    warming = _warming_models(request)[served] > 0
    # The real load fraction (device memory actually committed), off the open box_events
    # row the load watchdog publishes to — the same number the chat status line and the
    # vitals list show. Only worth reading during the load window. None means "no
    # measurement"; the bar falls back to a time estimate. Best-effort: a database hiccup
    # must not break status.
    #
    # This used to parse a percentage out of llama-swap's log buffer, which on this box's
    # build has no source at all: the loader prints nothing at the default verbosity, so
    # the parse returned None every time and the bar has only ever shown its time estimate.
    progress: float | None = None
    if warming:
        try:
            row = await box_events.in_flight(_maker(request), _owner_ctx(owner_id))
        except Exception:  # noqa: BLE001 — an instrument must not fail the status read
            row = None
        # Matched on the served model: the row is box-wide, and a load of something else
        # entirely must not drive this model's bar.
        if row is not None and row["subject"] == served:
            progress = cast("float | None", row["progress"])
    return {
        "model": model_id,
        "served": served,
        "loaded": served in running,
        "warming": warming,
        # Why the last warm failed, or None. Without it the screen has no terminal state for a
        # failed warm: `loading` is `warming || (warmRequested && !loaded)`, so a refused load
        # left the bar up at its 96% cap forever.
        "warm_error": _warm_errors(request).get(served),
        "progress": progress,
        "hosting": settings.local_llm_enabled,
        "size_gb": cat.size_gb if cat else 0.0,
        # The served context window the coder runs with — full native (262144) for the
        # coder, so the terminal's `claude` gets the whole window. Surfaced so the screen
        # can show it ("256k") next to the model.
        "context_window": cat.context_window if cat else 0,
        "resident": sorted(running),
    }


@router.get("/jcode/model")
async def model_status(owner: OwnerDep, request: Request) -> dict[str, object]:
    """Whether the code-mode coder is resident in the gateway — the session screen's
    load prompt + loading-bar poll. Owner-gated; `hosting` is false when local hosting is
    off. Unlike the session routes it does NOT 404 when code mode is disabled — it reports
    residency of the configured model regardless, and the poll only runs from the session
    screen."""
    return await _model_payload(request, owner.id)


@router.post("/jcode/model/warm")
async def warm_model(owner: OwnerDep, request: Request) -> dict[str, object]:
    """Explicitly warm the coder onto the box (evict the other resident models, then load
    it), and report the fresh status. The session screen calls this only after the owner
    confirms the swap — so the eviction is never a surprise."""
    refuse_while_switching(request, "warm the coder")
    model_id = await _resolve_model(request, owner.id)
    _warm_coder(request, model_id)
    return await _model_payload(request, owner.id)


# --- Master power switch (the launcher's on/off) -----------------------------------
# Toggles the jcode-ONLY services and the coder's residency. `local-llm` — the shared
# llama-swap gateway that serves ALL on-box inference (chat, vision, extraction), not just
# the coder — is deliberately NOT in this set: turning code mode off must free the coder
# WITHOUT taking the whole LLM stack down with it (an earlier version bundled local-llm
# here, so an owner who switched code mode off lost chat/vision too). OFF now stops only the
# jcode-only services and frees the coder's memory by UNLOADING it from the still-running
# gateway, then re-warms the box's general hot set (gpt-oss-120b + vision). ON starts them
# back; the screen then warms the coder via the existing /jcode/model/warm path and watches
# the load bar. A LIVE control — it reflects the actual container + model state and stores no
# flag, mirroring the ComfyUI image-service toggle. Service control is the supervisor's
# (the only holder of the Docker socket); we proxy start/stop exactly as api/image_settings
# does for comfyui.

# The jcode-only service the switch's on/off STATUS and its OFF action are scoped to: the
# control server that drives sandboxes. OFF stops it (the shared gateway stays up — that's
# what unloading the coder is for).
_JCODE_SERVICES: tuple[str, ...] = ("jcode",)


async def _power_on_services(request: Request, owner_id: str) -> tuple[str, ...]:
    """Powering ON also ensures the shared gateway is up first (idempotent when it already
    is) so the coder has somewhere to load — but OFF never stops it (that's what unloading
    the coder is for). Gateway, then the control server.

    The gateway is never a fixed `local-llm`: both engines up at once is a freeze on this
    box (FLASH_NEXT_ENGINE_PLAN §4d). So an engine that is ALREADY running is the one powered
    on — even when it is not the selected one, as after the deploy fell back to standard
    because Flash-Next could not start — and only when neither runs is the selected engine
    started, the other being down by definition. An unreadable setting falls back to the
    default engine, the one every box has."""
    states = await _service_states(request)
    running = [
        llm_engine.SERVICE[e]
        for e in llm_engine.ENGINES
        if llm_engine.holds_memory(states.get(llm_engine.SERVICE[e], ""))
    ]
    if running:
        return (running[0], *_JCODE_SERVICES)
    active = llm_engine.DEFAULT_ENGINE
    with contextlib.suppress(Exception):
        active = llm_engine.parse(
            await _store(request).llm_local_engine_effective(_owner_ctx(owner_id))
        )
    return (llm_engine.SERVICE[active], *_JCODE_SERVICES)


def _supervisor(request: Request) -> httpx.AsyncClient:
    return cast("httpx.AsyncClient", request.app.state.supervisor_client)


def _sup_headers(settings: Settings) -> dict[str, str]:
    return {"Authorization": f"Bearer {settings.supervisor_token}"}


async def _service_states(request: Request) -> dict[str, str]:
    """Service name → container state (``running`` / ``exited`` / …), from the supervisor's
    /status. Empty on ANY failure — the supervisor being unreachable is itself a "can't run
    jcode" state, so the toggle then reads as off/unprovisioned rather than erroring."""
    settings = cast("Settings", request.app.state.settings)
    try:
        resp = await _supervisor(request).get("/status", headers=_sup_headers(settings))
        resp.raise_for_status()
        payload = resp.json()
    except (httpx.HTTPError, ValueError):
        return {}
    containers = payload.get("containers", []) if isinstance(payload, dict) else []
    return {
        c["service"]: str(c.get("state", ""))
        for c in containers
        if isinstance(c, dict) and isinstance(c.get("service"), str)
    }


async def _power_payload(request: Request, owner_id: str) -> dict[str, object]:
    """The master on/off state: whether every jcode-only service is up, the coder's
    residency, and how many sessions are live (so a power-off can warn before it halts
    running shells)."""
    states = await _service_states(request)
    services = [{"name": s, "running": states.get(s) == "running"} for s in _JCODE_SERVICES]
    model = await _model_payload(request, owner_id)
    live = await _live_statuses(request)
    # An on-box worker turn (e.g. a running report) using the reasoning model right now: the
    # launcher warns before powering on, because warming the coder unloads that model and ends
    # the turn. Reuses the already-fetched `resident` list — no extra gateway round-trip.
    # Best-effort: this hint must never fail the status the launcher polls, so a queue read
    # error just reports "no active turn" (default to not warning, not to a spurious warning).
    active = False
    active_kind = ""
    with contextlib.suppress(Exception):
        running = await queue.running_kinds(_maker(request), _owner_ctx(owner_id))
        resident = cast("Sequence[str]", model["resident"])
        if _turn_disrupted_by_coder(running, resident, cast(str, model["served"])):
            active, active_kind = True, running[0]
    return {
        # `on` only when EVERY jcode-only service is running; `provisioned` when they all
        # exist as containers at all (else there's nothing to toggle on this box). Scoped to
        # the jcode-only set — code mode's power must not read as off just because the shared
        # gateway is down (that's a separate concern the Ops screen owns).
        "on": all(sv["running"] for sv in services),
        "provisioned": all(s in states for s in _JCODE_SERVICES),
        "services": services,
        "coder_loaded": model["loaded"],
        "warming": model["warming"],
        "model": model["model"],
        "size_gb": model["size_gb"],
        "hosting": model["hosting"],
        "live_sessions": sum(1 for status in live.values() if status != "stopped"),
        # A running box turn the coder swap would end (and its kind, for the confirm copy) —
        # so the launcher can prompt before activating code mode instead of silently killing it.
        "active_turn": active,
        "active_kind": active_kind,
    }


class PowerBody(BaseModel):
    on: bool


@router.get("/jcode/power")
async def power_status(owner: OwnerDep, request: Request) -> dict[str, object]:
    """Whether code mode is powered on (services up + coder), for the launcher's switch and
    its bring-up/shut-down modal. Owner-gated; never 404s — it reports state even when code
    mode is down (that's exactly when the owner needs to switch it back on)."""
    return await _power_payload(request, owner.id)


async def _toggle_services(request: Request, action: str, services: Sequence[str]) -> None:
    """Start/stop each service via the supervisor, in order. A service that was never
    provisioned (404) is skipped, not fatal — a box can run the coder gateway without the
    jcode profile, or vice versa. Any other error is surfaced so the owner learns the
    toggle didn't take."""
    settings = cast("Settings", request.app.state.settings)
    for service in services:
        resp = await _supervisor(request).post(
            f"/{action}", json={"service": service}, headers=_sup_headers(settings)
        )
        if resp.status_code == 404:
            continue
        resp.raise_for_status()


async def _free_coder_and_restore(request: Request, owner_id: str) -> None:
    """Power-OFF's model housekeeping — the reason OFF no longer stops `local-llm`. Free the
    coder's memory by UNLOADING it from the still-running shared gateway (not by stopping the
    gateway, which would take chat/vision down with it), then re-warm the box's general hot
    set (gpt-oss-120b + vision) via the residency coordinator so the next chat/agent turn is
    ready instead of cold-loading. Best-effort throughout: local hosting off, no gateway, or a
    gateway hiccup just leaves the coder resident (no worse than before) and never fails the
    toggle. The re-warm follows the box's configured steady state (co-residency + staged set),
    the same set end-of-turn residency restores — so a box that keeps nothing resident stays
    that way rather than being forced to load a model it wouldn't keep."""
    settings = cast("Settings", request.app.state.settings)
    if not settings.local_llm_enabled:
        return
    gateway = getattr(request.app.state, "local_gateway", None)
    if gateway is not None:
        served = _served_model(await _resolve_model(request, owner_id))
        with (
            contextlib.suppress(LocalGatewayError),
            box_events.because("code mode is giving the box back"),
        ):
            await gateway.unload(served)
    residency = getattr(request.app.state, "residency", None)
    if residency is not None:
        residency.schedule_restore()


@router.post("/jcode/power")
async def set_power(body: PowerBody, owner: OwnerDep, request: Request) -> dict[str, object]:
    """Bring code mode up (on) or down (off), and report the fresh state.

    ON starts the shared gateway (idempotent) then the jcode-only services — the caller then
    warms the coder via /jcode/model/warm and watches the load bar (so this returns promptly,
    before the ~1-minute weight read). OFF stops ONLY the jcode-only services (reverse order),
    then unloads the coder and re-warms the general hot set — the shared gateway stays up so
    chat and vision keep working. Best-effort per service; an unprovisioned service is
    skipped."""
    if body.on:
        refuse_while_switching(request, "power code mode on")
        await _toggle_services(request, "start", await _power_on_services(request, owner.id))
        # Reserve the unified-memory box for CODE MODE'S OWN models while it is ON: residency
        # then refuses to load any OTHER model and the worker pauses its background jobs, so
        # nothing contends with the coder for RAM (the fix for the OOM when a background
        # deep-research load collided with an open jcode session). The reserved set is the
        # executor PLUS the planner (grok's `plan` subagent), so jcode's own plan↔execute swap
        # isn't refused — only chat, vision, and background work are. Best-effort: a settings
        # hiccup shouldn't fail the toggle; the box just isn't reserved (no worse than before).
        with contextlib.suppress(Exception):
            executor = _served_model(await _resolve_model(request, owner.id))
            planner = await _resolve_planner_model(request, owner.id)  # "" for single-model
            await _store(request).set_code_mode_hold_names(
                _owner_ctx(owner.id), [executor, planner]
            )
        # End any in-flight on-box turn the coder warm would break (the launcher has already
        # confirmed the interruption behind its active-turn prompt). Cancel only a turn that
        # WOULD be disrupted — a job on the separate embed/TEI service isn't touched by the
        # swap, so it's left to finish. The cancel forces the job terminal before its model is
        # unloaded, so the worker's own failure handling can't requeue it. Best-effort: a queue
        # hiccup must not block bringing code mode up (the reservation already guards the RAM).
        with contextlib.suppress(Exception):
            running = await queue.running_kinds(_maker(request), _owner_ctx(owner.id))
            model = await _model_payload(request, owner.id)
            resident = cast("Sequence[str]", model["resident"])
            if _turn_disrupted_by_coder(running, resident, cast(str, model["served"])):
                await queue.cancel_running(
                    _maker(request), _owner_ctx(owner.id), reason="cancelled: code mode activated"
                )
    else:
        # Release the box FIRST, so `_free_coder_and_restore` can reload the general hot set
        # (gpt-oss + vision) — a restore load would be refused while the hold is still set.
        with contextlib.suppress(Exception):
            await _store(request).set_code_mode_hold_names(_owner_ctx(owner.id), [])
        await _toggle_services(request, "stop", tuple(reversed(_JCODE_SERVICES)))
        await _free_coder_and_restore(request, owner.id)
    return await _power_payload(request, owner.id)


async def _live_statuses(request: Request) -> dict[str, str]:
    """Session id → the control server's current status (the source of truth). Empty
    when code mode is off or the control server is unreachable, so the caller falls
    back to the durable mirror."""
    client = getattr(request.app.state, "jcode_client", None)
    if client is None:
        return {}
    try:
        sessions = await cast(JcodeApi, client).list_sessions()
    except JcodeError:
        return {}
    return {
        str(s["id"]): str(s.get("status", "ready"))
        for s in sessions
        if isinstance(s, dict) and "id" in s
    }


@router.get("/jcode/sessions")
async def list_sessions(owner: OwnerDep, request: Request) -> list[dict[str, object]]:
    # Reconcile the durable mirror against the control server's live status: a shell
    # exit (Ctrl-D / `exit`) pauses a session there without going through the /stop
    # route, so the mirror's status would otherwise stay `ready` and the launcher dot
    # show a paused session as live. Persist any drift (status only — never bump
    # last_active_at) so subsequent get reads stay consistent. Best-effort: if the
    # control server is down the durable mirror still answers.
    live = await _live_statuses(request)
    async with scoped_session(_maker(request), _owner_ctx(owner.id)) as db:
        rows = await _REPO.list(db)
        out: list[JcodeSessionRow] = []
        for row in rows:
            fresh = live.get(row.id)
            if fresh is not None and fresh != row.status:
                await _REPO.set_status(db, row.id, status=fresh)
                row = replace(row, status=fresh)
            out.append(row)
    return [row.__dict__ for row in out]


@router.get("/jcode/sessions/{sid}")
async def get_session(sid: str, principal: JcodeAccessDep, request: Request) -> dict[str, object]:
    _valid_sid(sid)
    # The owner reads its launcher mirror; a share principal (no owner-RLS access to that
    # table) gets the same session straight from the control server, the source of truth.
    if principal.kind == "owner":
        async with scoped_session(_maker(request), _owner_ctx(principal.id)) as db:
            row = await _REPO.get(db, sid)
        if row is None:
            raise HTTPException(status_code=404, detail="unknown session")
        return row.__dict__
    try:
        return await _client(request).get_session(sid)
    except JcodeError as exc:
        raise HTTPException(status_code=404, detail="unknown session") from exc


@router.delete("/jcode/sessions/{sid}", status_code=204)
async def delete_session(sid: str, owner: OwnerDep, request: Request) -> None:
    _valid_sid(sid)
    # The control server's delete kills open shells (and anything running in the
    # checkout) before removing it, so nothing is stranded on a vanished cwd.
    try:
        await _client(request).delete(sid)
    except JcodeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    async with scoped_session(_maker(request), _owner_ctx(owner.id)) as db:
        await _REPO.delete(db, sid)


@router.patch("/jcode/sessions/{sid}", status_code=204)
async def rename_session(sid: str, body: RenameBody, owner: OwnerDep, request: Request) -> None:
    # Launcher-only metadata: rename/archive touch the owner's index, never the control
    # server (the sandbox doesn't care about the label). 204 even for an unknown sid —
    # the UPDATE is a no-op, mirroring the agent-sessions manager.
    _valid_sid(sid)
    async with scoped_session(_maker(request), _owner_ctx(owner.id)) as db:
        await _REPO.rename(db, sid, body.title)


@router.post("/jcode/sessions/{sid}/archive", status_code=204)
async def archive_session(sid: str, owner: OwnerDep, request: Request) -> None:
    """Tidy a session out of the live list without deleting it (archived → true)."""
    _valid_sid(sid)
    async with scoped_session(_maker(request), _owner_ctx(owner.id)) as db:
        await _REPO.set_archived(db, sid, True)


@router.post("/jcode/sessions/{sid}/unarchive", status_code=204)
async def unarchive_session(sid: str, owner: OwnerDep, request: Request) -> None:
    """Restore an archived session to the live list (archived → false)."""
    _valid_sid(sid)
    async with scoped_session(_maker(request), _owner_ctx(owner.id)) as db:
        await _REPO.set_archived(db, sid, False)


@router.post("/jcode/sessions/{sid}/reset")
async def reset_session(sid: str, owner: OwnerDep, request: Request) -> dict[str, object]:
    _valid_sid(sid)
    try:
        session = await _client(request).reset(sid)
    except JcodeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    async with scoped_session(_maker(request), _owner_ctx(owner.id)) as db:
        await _REPO.touch(db, sid, status="ready")
    return session


@router.post("/jcode/sessions/{sid}/stop")
async def stop_session(sid: str, owner: OwnerDep, request: Request) -> dict[str, object]:
    """Pause a session: the control server kills its processes but keeps the checkout, so
    it can be restarted. Mirrors the shell-exit pause for the launcher."""
    _valid_sid(sid)
    try:
        session = await _client(request).stop(sid)
    except JcodeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    async with scoped_session(_maker(request), _owner_ctx(owner.id)) as db:
        await _REPO.touch(db, sid, status=str(session.get("status", "stopped")))
    return session


@router.post("/jcode/sessions/{sid}/restart")
async def restart_session(sid: str, owner: OwnerDep, request: Request) -> dict[str, object]:
    """Resume a paused session (its checkout is still on disk)."""
    _valid_sid(sid)
    try:
        session = await _client(request).restart(sid)
    except JcodeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    async with scoped_session(_maker(request), _owner_ctx(owner.id)) as db:
        await _REPO.touch(db, sid, status=str(session.get("status", "ready")))
    return session


# --- Web preview (Wave J4): proxy the control server's ephemeral-tunnel surface ---


def _preview_unavailable(op: str, sid: str, exc: JcodeError) -> HTTPException:
    """These routes are open to share recipients (JcodeAccessDep), and a control-server
    error's text carries its internal URL, so they get a fixed detail; the log keeps the
    real cause for the owner."""
    log.warning("jcode preview %s failed for %s: %s", op, sid, exc)
    return HTTPException(status_code=502, detail="web preview is unavailable")


@router.get("/jcode/sessions/{sid}/preview")
async def preview_status(sid: str, _access: JcodeAccessDep, request: Request) -> dict[str, object]:
    _valid_sid(sid)
    try:
        return await _client(request).preview_status(sid)
    except JcodeError as exc:
        raise _preview_unavailable("status", sid, exc) from exc


@router.post("/jcode/sessions/{sid}/preview")
async def preview_open(
    sid: str, body: PreviewBody, _access: JcodeAccessDep, request: Request
) -> dict[str, object]:
    _valid_sid(sid)
    try:
        return await _client(request).preview_open(sid, body.port)
    except JcodeError as exc:
        raise _preview_unavailable("open", sid, exc) from exc


@router.delete("/jcode/sessions/{sid}/preview", status_code=204)
async def preview_close(sid: str, _access: JcodeAccessDep, request: Request) -> None:
    _valid_sid(sid)
    with contextlib.suppress(JcodeError):
        await _client(request).preview_close(sid)
