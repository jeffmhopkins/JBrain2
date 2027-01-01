"""Owner-only proxy to the supervisor container.

The supervisor is never exposed through Caddy; this proxy is the single
authenticated path from the outside world to host control, and it forwards
only the supervisor's fixed command set.
"""

import asyncio
import contextlib
import json
import uuid
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable, Mapping
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from jbrain.llm.prefill_meter import PrefillMeter

import httpx
import structlog
from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from jbrain import box_events, model_calls, ops_metrics, vitals_turns
from jbrain.agent.prompt_capture import prompt_for
from jbrain.agent.runlog import RunLogReader
from jbrain.agent.transcript_store import AgentTranscript
from jbrain.api import client_ip, home_only
from jbrain.api.deps import PrincipalDep, SettingsDep, owner_only
from jbrain.api.engine import refuse_while_switching
from jbrain.api.settings import get_settings_store
from jbrain.config import Settings
from jbrain.db.session import SessionContext
from jbrain.db.stats import database_stats
from jbrain.gpu_health import huge_free_gib, kfd_processes
from jbrain.host_settings import check_host_settings as host_settings_check
from jbrain.live_hub import LiveHub
from jbrain.llm.engine import SERVICE as _ENGINE_SERVICE
from jbrain.storage import BackupShelf, BlobStore
from jbrain.tasks.schedule import FREQS
from jbrain.usage import usage_summary
from jbrain.vitals_ring import RING_SAMPLES, VitalsRing, seconds_to_next_tick
from jbrain.workflow import scheduler
from jbrain.workflow.automations import AutomationsReader
from jbrain.workflow.registry import ActionRegistry

# The schedule kinds the owner can set on a sweep: the legacy fixed `interval` plus
# the task-style spec kinds (mirrors jbrain.tasks.schedule.KINDS + interval).
_SCHEDULE_KINDS = frozenset({"interval", "on_demand", "once", "repeat"})

log = structlog.get_logger()

router = APIRouter(prefix="/ops", dependencies=[Depends(owner_only)])


def _owner_ctx(principal: PrincipalDep) -> SessionContext:
    """The owner session every Automations read/mutation runs under. The RLS
    policies on triggers/schedules/pipelines/actions/runs are the real gate; this
    just carries the authenticated owner identity into the scoped session."""
    return SessionContext(principal_id=principal.id, principal_kind=principal.kind)


def _transcript(request: Request) -> AgentTranscript:
    """The stored-conversation reader. The vitals detail falls back to it for any turn
    with no in-process live handle — a sub-agent, or one that has already settled."""
    return cast(AgentTranscript, request.app.state.agent_transcript)


def _automations_reader(request: Request) -> AutomationsReader:
    return cast(AutomationsReader, request.app.state.automations_reader)


# ---- Automations operator surface (the "Workflow" screen) ------------------
# Read the live engine config + the run log as the "when -> do" cards and the
# action Catalog; mutate the enable flag on a trigger or a schedule. All owner-only
# (the router dep) and RLS-scoped (the reader's sessions). The run-now control is
# the shipped POST /ops/triggers/{id}/run above — reused, not re-implemented.


class StepOut(BaseModel):
    action: str
    cost_class: str
    description: str
    known: bool


class RecentRunOut(BaseModel):
    id: str
    status: str
    started_at: datetime
    duration_ms: int | None
    last_error: str | None


class AutomationOut(BaseModel):
    trigger_id: str
    kind: str  # on_event | schedule
    group: str  # event | reconcile | nightly
    pipeline: str
    enabled: bool
    manual: bool
    steps: list[StepOut]
    recent_runs: list[RecentRunOut]
    on_event: str | None
    schedule_id: str | None
    interval_seconds: int | None
    next_run_at: datetime | None
    last_run_at: datetime | None
    schedule_kind: str | None
    schedule_freq: str | None
    schedule_days: list[int]
    schedule_time: str | None
    run_at: datetime | None
    timezone: str | None


class ActionOut(BaseModel):
    name: str
    cost_class: str
    domain_optional: bool
    mutating: bool
    description: str
    seeded: bool


class AutomationsOut(BaseModel):
    automations: list[AutomationOut]
    actions: list[ActionOut]


class EnabledPatch(BaseModel):
    enabled: bool


class ScheduleBody(BaseModel):
    """Replace a schedule's timing spec — the owner setting a sweep's cadence the way
    a task is scheduled (day/time/repeat). Cross-validated by kind, mirroring
    api.tasks.TaskBody; the DB CHECKs are the backstop. `interval` keeps the legacy
    fixed cadence (the only kind that can express a sub-day reconciler)."""

    schedule_kind: str = "interval"
    interval_seconds: int | None = None
    schedule_freq: str | None = None
    schedule_days: list[int] = Field(default_factory=list)
    schedule_time: str | None = None
    run_at: datetime | None = None
    timezone: str = "UTC"

    @field_validator("schedule_kind")
    @classmethod
    def _kind(cls, v: str) -> str:
        if v not in _SCHEDULE_KINDS:
            raise ValueError("unknown schedule kind")
        return v

    @field_validator("schedule_days")
    @classmethod
    def _days(cls, v: list[int]) -> list[int]:
        if any(d < 0 or d > 6 for d in v):
            raise ValueError("schedule_days must be 0..6 (Sun..Sat)")
        return sorted(set(v))

    @model_validator(mode="after")
    def _coherent(self) -> "ScheduleBody":
        if self.schedule_kind == "interval":
            if self.interval_seconds is None or self.interval_seconds <= 0:
                raise ValueError("interval needs a positive interval_seconds")
            # An interval row carries no wall-clock spec — clear it so the stored row
            # is honest and the tick never reads a stale day/time.
            self.schedule_freq = None
            self.schedule_time = None
            self.run_at = None
            self.schedule_days = []
        elif self.schedule_kind == "repeat":
            self.interval_seconds = None
            if self.schedule_freq not in FREQS:
                raise ValueError("repeat needs a freq of daily|weekdays|weekly")
            if not self.schedule_time:
                raise ValueError("repeat needs a time (HH:MM)")
            if self.schedule_freq == "weekly" and not self.schedule_days:
                raise ValueError("weekly needs at least one day")
        elif self.schedule_kind == "once":
            self.interval_seconds = None
            if self.run_at is None:
                raise ValueError("once needs a run_at instant")
        else:  # on_demand
            self.interval_seconds = None
            self.schedule_freq = None
            self.schedule_time = None
            self.run_at = None
            self.schedule_days = []
        return self


@router.get("/automations")
async def list_automations(request: Request, principal: PrincipalDep) -> AutomationsOut:
    """Every trigger as a "when X -> run Y" card: its kind (on_event | schedule),
    what fires it, the pipeline's ordered steps (cost class + description), enabled
    + manual flags, a recent-run summary — plus the action Catalog. Owner-only,
    RLS-scoped; reflects live DB state (no hardcoded automation list)."""
    view = await _automations_reader(request).load(_owner_ctx(principal))
    return AutomationsOut(
        automations=[
            AutomationOut(
                trigger_id=a.trigger_id,
                kind=a.kind,
                group=a.group,
                pipeline=a.pipeline,
                enabled=a.enabled,
                manual=a.manual,
                steps=[StepOut(**vars(s)) for s in a.steps],
                recent_runs=[RecentRunOut(**vars(r)) for r in a.recent_runs],
                on_event=a.on_event,
                schedule_id=a.schedule_id,
                interval_seconds=a.interval_seconds,
                next_run_at=a.next_run_at,
                last_run_at=a.last_run_at,
                schedule_kind=a.schedule_kind,
                schedule_freq=a.schedule_freq,
                schedule_days=a.schedule_days,
                schedule_time=a.schedule_time,
                run_at=a.run_at,
                timezone=a.timezone,
            )
            for a in view.automations
        ],
        actions=[ActionOut(**vars(act)) for act in view.actions],
    )


@router.get("/actions")
async def list_actions(request: Request, principal: PrincipalDep) -> list[ActionOut]:
    """The action Catalog on its own: every registered action with cost class,
    blast-radius flags, description, and whether it is seeded in app.actions."""
    view = await _automations_reader(request).load(_owner_ctx(principal))
    return [ActionOut(**vars(act)) for act in view.actions]


@router.patch("/triggers/{trigger_id}")
async def patch_trigger(
    trigger_id: str, body: EnabledPatch, request: Request, principal: PrincipalDep
) -> dict[str, object]:
    """Enable/disable a trigger — a real mutation on engine config (e.g. disabling
    note.created->ingest is a deliberate emergency stop). Owner-only, RLS-scoped,
    audited via the existing structured logging. A 404 if no such trigger is in
    scope (the RLS UPDATE policy is the firewall, not this code)."""
    ok = await _automations_reader(request).set_trigger_enabled(
        _owner_ctx(principal), trigger_id, body.enabled
    )
    if not ok:
        raise HTTPException(status_code=404, detail="no such trigger")
    return {"trigger_id": trigger_id, "enabled": body.enabled}


@router.patch("/schedules/{schedule_id}")
async def patch_schedule(
    schedule_id: str, body: EnabledPatch, request: Request, principal: PrincipalDep
) -> dict[str, object]:
    """Enable/disable a schedule (a disabled schedule stops the scheduler tick from
    firing it). Same owner-only, RLS-scoped contract as patch_trigger; 404 on an
    unknown id."""
    ok = await _automations_reader(request).set_schedule_enabled(
        _owner_ctx(principal), schedule_id, body.enabled
    )
    if not ok:
        raise HTTPException(status_code=404, detail="no such schedule")
    return {"schedule_id": schedule_id, "enabled": body.enabled}


@router.put("/schedules/{schedule_id}")
async def update_schedule(
    schedule_id: str, body: ScheduleBody, request: Request, principal: PrincipalDep
) -> dict[str, object]:
    """Set a schedule's timing spec (kind/freq/days/time/run_at) — the owner editing
    a sweep's cadence like a task. The repo recomputes `next_run_at` from the spec so
    the editor and the scheduler agree on the next fire. Owner-only, RLS-scoped; 404
    on an unknown id. Enable/disable stays on the narrow PATCH; this owns the cadence
    while leaving the toggle untouched."""
    ok = await _automations_reader(request).update_schedule(
        _owner_ctx(principal),
        schedule_id,
        schedule_kind=body.schedule_kind,
        interval_seconds=body.interval_seconds,
        schedule_freq=body.schedule_freq,
        schedule_days=body.schedule_days,
        schedule_time=body.schedule_time,
        run_at=body.run_at,
        timezone=body.timezone,
    )
    if not ok:
        raise HTTPException(status_code=404, detail="no such schedule")
    return {"schedule_id": schedule_id, "schedule_kind": body.schedule_kind}


@router.post("/triggers/{trigger_id}/run", status_code=202)
async def run_trigger(trigger_id: str, request: Request) -> dict[str, object]:
    """Fire a manual trigger now: enqueue its pipeline's action(s) immediately so a
    sweep is runnable from Ops without a service restart (Phase-5 Track B, E4).

    Owner-only (the router dependency). Returns the enqueued job ids — the audit
    handle for the run-log surface. A re-fire is safe: the enqueued handlers keep
    their own dedup and write-once semantics, so a second click never double-writes.
    """
    maker = cast("async_sessionmaker[AsyncSession]", request.app.state.session_maker)
    registry = cast(ActionRegistry, request.app.state.action_registry)
    try:
        fired = await scheduler.fire_trigger(maker, registry, trigger_id, require_manual=True)
    except scheduler.ScheduleResolutionError as exc:
        # An unknown/disabled trigger or an unresolvable pipeline is a 404, not a
        # server error: the operator named a trigger that can't be fired.
        raise HTTPException(status_code=404, detail=str(exc)) from None
    return {
        "trigger_id": fired.trigger_id,
        "pipeline": fired.pipeline,
        "job_ids": fired.job_ids,
    }


def _client(request: Request) -> httpx.AsyncClient:
    return cast(httpx.AsyncClient, request.app.state.supervisor_client)


def _headers(settings: Settings) -> dict[str, str]:
    return {"Authorization": f"Bearer {settings.supervisor_token}"}


@router.get("/status")
async def status(request: Request, settings: SettingsDep) -> dict[str, object]:
    resp = await _client(request).get("/status", headers=_headers(settings))
    resp.raise_for_status()
    return cast(dict[str, object], resp.json())


@router.get("/host-settings")
async def host_settings(request: Request, settings: SettingsDep) -> dict[str, object]:
    """Host settings the app depends on and cannot always apply (jbrain.host_settings).

    Exists because the one that mattered was invisible: `ttm.pages_limit` had been set to
    124 GiB on a 121 GiB box by our own installer, which disables it, and nothing in the
    product said so until a freeze was investigated weeks later. A boot parameter cannot be
    changed from here — but it can be READ from here, and an owner who cannot open a shell
    can at least be told which of them is wrong."""
    checks = host_settings_check()
    return {
        "settings": [asdict(c) for c in checks],
        "ok": all(c.ok for c in checks),
        # The ones an Update cannot fix, so a screen can say "this needs the host" rather
        # than offering a button that will not help.
        "needs_host": [c.key for c in checks if not c.ok and c.needs_host],
        "gpu": gpu_sharing(),
        "health": await box_health(request, settings),
    }


async def box_health(request: Request, settings: Settings) -> dict[str, object] | None:
    """The supervisor's read-only health check: this boot's kernel log and the GPU's own
    sensors as findings (supervisor.box_health). None when the supervisor cannot answer,
    so the host settings above still render; a missing check is not a clean one."""
    try:
        resp = await _client(request).get("/box-health", headers=_headers(settings))
        resp.raise_for_status()
    except httpx.HTTPError:
        return None
    return cast(dict[str, object], resp.json())


def gpu_sharing() -> dict[str, object]:
    """KFD queue evictions per GPU process and free 2 MiB blocks (jbrain.gpu_health): what a
    supervised render beside Gufo is watched by. Shared with the debug API's `/debug/gpu`."""
    return {
        "processes": [asdict(p) for p in kfd_processes()],
        "huge_free_gib": huge_free_gib(),
    }


def _pass_refusal(resp: httpx.Response) -> None:
    """The supervisor's 409 (the one-engine guard, a switch hold, a one-shot) with its own
    sentence, rather than a bare 500 from raise_for_status."""
    if resp.status_code == 409:
        detail = "refused by the supervisor"
        with contextlib.suppress(ValueError):
            detail = str(resp.json().get("detail", detail))
        raise HTTPException(status_code=409, detail=detail)


# Engine containers: starting or restarting one is refused while an engine switch runs.
ENGINE_SERVICES = frozenset(_ENGINE_SERVICE.values())


class RestartRequest(BaseModel):
    service: str


@router.post("/restart", status_code=202)
async def restart(
    body: RestartRequest, request: Request, settings: SettingsDep
) -> dict[str, object]:
    # `api` too: the switch runs in this process, so restarting it mid-switch would end it
    # half-done (the boot reset then cleans up, but nothing finishes the switch).
    if body.service in ("all", "api") or body.service in ENGINE_SERVICES:
        refuse_while_switching(request, f"restart {body.service}")
    resp = await _client(request).post(
        "/restart", json={"service": body.service}, headers=_headers(settings)
    )
    if resp.status_code == 404:
        raise HTTPException(status_code=404, detail="unknown service")
    _pass_refusal(resp)
    resp.raise_for_status()
    return cast(dict[str, object], resp.json())


# Start/stop a single existing container — the per-container power controls next to
# restart. Both proxy the supervisor's fixed-command gateway (docker start/stop on the
# existing container); an unknown/never-created service 404s.
async def _lifecycle(
    action: str, service: str, request: Request, settings: Settings
) -> dict[str, object]:
    resp = await _client(request).post(
        f"/{action}", json={"service": service}, headers=_headers(settings)
    )
    if resp.status_code == 404:
        raise HTTPException(status_code=404, detail="unknown service")
    _pass_refusal(resp)
    resp.raise_for_status()
    return cast(dict[str, object], resp.json())


@router.post("/start", status_code=202)
async def start_service(
    body: RestartRequest, request: Request, settings: SettingsDep
) -> dict[str, object]:
    if body.service in ENGINE_SERVICES:
        refuse_while_switching(request, f"start {body.service}")
    return await _lifecycle("start", body.service, request, settings)


@router.post("/stop", status_code=202)
async def stop_service(
    body: RestartRequest, request: Request, settings: SettingsDep
) -> dict[str, object]:
    return await _lifecycle("stop", body.service, request, settings)


@router.get("/metrics")
async def metrics(
    request: Request, principal: PrincipalDep, settings: SettingsDep
) -> dict[str, object]:
    resp = await _client(request).get("/metrics", headers=_headers(settings))
    resp.raise_for_status()
    merged = cast(dict[str, object], resp.json())

    # DB/blob stats are best-effort: host metrics still render if the
    # database is mid-restart.
    try:
        maker = cast("async_sessionmaker[AsyncSession]", request.app.state.session_maker)
        ctx = SessionContext(principal_id=principal.id, principal_kind=principal.kind)
        db = await database_stats(maker, ctx)
        merged["db"] = {
            "db_size_bytes": db.db_size_bytes,
            "note_count": db.note_count,
            "attachment_count": db.attachment_count,
            "attachment_bytes": db.attachment_bytes,
        }
    except Exception:  # noqa: BLE001
        merged["db"] = None

    try:
        blobs = cast(BlobStore, request.app.state.blob_store)
        count, total = blobs.usage()
        merged["blobs"] = {"file_count": count, "total_bytes": total}
    except Exception:  # noqa: BLE001
        merged["blobs"] = None

    # Per-process RSS (via the supervisor's `docker top`) for the memory-breakdown
    # card — biggest first, argv clipped. Best-effort: an older supervisor without
    # /processes (or a hiccup) just leaves the list empty and the card falls back
    # to the per-container `containers` it already has.
    try:
        procs_resp = await _client(request).get("/processes", headers=_headers(settings))
        procs_resp.raise_for_status()
        procs = cast(list[dict[str, object]], procs_resp.json().get("processes", []))
        for p in procs:
            p["command"] = str(p.get("command", ""))[:_PROCESS_CMD_MAX]
        merged["processes"] = sorted(
            procs, key=lambda p: cast(int, p.get("rss_bytes", 0)), reverse=True
        )
    except Exception:  # noqa: BLE001
        merged["processes"] = []

    return merged


# A llama-server argv is long; the model path that distinguishes the co-resident
# models sits near the front, so a generous head is enough for the card's row.
_PROCESS_CMD_MAX = 200


# --- Top-bar vitals (the always-on GPU reading) -----------------------------
# The top bar shows GPU busy % continuously, so this is deliberately NOT the
# /metrics route above: that one runs `docker stats` + `docker top` across every
# container and queries the DB, which is fine once a screen but ruinous once a
# second. These two read one small /sys file and nothing else.

# The top bar's refresh cadence. One second is the point of the surface — the
# owner watches it to see the box respond as a turn runs.
_VITALS_PERIOD_S = 1.0

# While a prompt is being read, the `loading` half is re-sent this often between the whole
# seconds. At 1 Hz the omnibox's prefill bar trailed the read by up to two seconds and still
# read 80% while the answer was streaming (owner, 2026-12-23); a prefill is short enough
# that a second is a large share of it.
_PREFILL_TICK_S = 0.25


def _gpu_busy(request: Request) -> float | None:
    """The gauge — from the ONE sampler, never a fresh sysfs read.

    Every GPU figure the API serves comes through here: the top bar's stream, its probe,
    and the roster's reading. They used to take their own `read_gpu_busy_percent()` at
    their own instant, which is how two surfaces showing "the GPU" could disagree — and,
    because that read goes through the amdgpu driver and can stall under heavy allocation,
    it also put a blocking device read on the request path once per frame per client.

    Reading the ring makes both problems structural rather than managed: there is exactly
    one sysfs read per second in the process (vitals_ring.sample_loop, on a thread with a
    timeout), and every surface answers from the same sample, so they cannot disagree.

    Returns None when no sampler has run or its newest sample has gone stale — the
    surfaces already distinguish "no reading" from "no gauge"."""
    ring = cast(VitalsRing | None, getattr(request.app.state, "vitals_ring", None))
    return ring.latest() if ring is not None else None


# The owner identity the shared load probe reads under. `app.box_events` is owner-only RLS
# (migration 0167) and the probe is process-wide rather than per-request — it answers every
# connected stream from one read — so it carries the same synthetic owner the WRITER uses
# rather than whichever principal's frame happened to trigger the refresh.
_BOX_CTX = SessionContext(principal_id="box", principal_kind="owner")

# How long one reading of "what is loading" is reused. Under the prefill sub-tick
# (`_PREFILL_TICK_S`), so each quarter-second frame carries a fresh read; idle, the frames
# are 1 Hz and the box still pays one read a second however many clients are watching.
_LOAD_PROBE_TTL_S = 0.2

# How long that reading may take before it is abandoned for the tick.
#
# This probe sits on the SSE frame path, and that path has a property worth protecting: the
# frame is sent every second whether or not anything moved, BECAUSE the constant cadence is
# the liveness signal the meter's silence watchdog reads (six seconds of quiet and the
# client tears the stream down and reopens it). An unbounded read here — a connection pool
# under contention, a gateway not answering — would therefore not merely delay a percentage,
# it would make a healthy stream look dead. Both halves of the read are local and cost
# milliseconds when the box is well; two seconds is far past that and still leaves worst-case
# frame spacing comfortably inside the watchdog.
_LOAD_PROBE_BUDGET_S = 2.0

# How long the last good answer may stand in for a read that did not land. Bounded because a
# held answer is a claim about the present made from the past: a load that ended during the
# stall would keep the bar up for this long. Comfortably longer than a stall worth riding out
# and far shorter than any real load (the cold 120B measured at 198 s), so the worst case is
# a few seconds of a bar that has just finished — against the alternative, which is asserting
# that the load the box is visibly performing is not happening.
_LOAD_PROBE_HOLD_S = 6.0


class _LoadProbe:
    """One box-wide answer to "is a model loading, and how far in", shared by every surface
    that reports it.

    Shared because the cost is per-READ, not per-client. The three surfaces that want it
    (the chat status line, the vitals event list, the top bar's probe) are 1 Hz (4 Hz while a
    prompt is read, `_PREFILL_TICK_S`), on a
    screen that may have several open at once, and each read is a database round trip. Read
    per client per frame, a box with four open streams would make four of them a second
    during a load, which is the one minute the box has nothing to spare. Cached here it is
    one query per tick no matter how many are watching.

    Single-flight, not merely cached: without the lock, N frames landing together on an
    expired entry all miss and all go to the box — the stampede the cache exists to stop.

    Best-effort in the same sense as the narration it reads: it never raises, because this
    drives an instrument, and an instrument that takes the screen down with it when the box
    is busy is worse than one that goes quiet.

    A READ THAT DID NOT LAND IS NOT AN ANSWER, which is the distinction this class used to
    lose. A timeout was stamped exactly like a successful "nothing is loading", so a slow
    read did not report ignorance — it asserted a fact, and cached it. That is the wrong way
    round for this particular reading: what makes the read slow is contention, the only time
    there is anything to report is during a load, and a load IS the contention. The instrument
    was built to fall silent precisely when it has something to say. So a failed read now
    holds the last good answer for `_LOAD_PROBE_HOLD_S` and only then gives up — "we could not
    look just now" reads far closer to the truth than "nothing is happening"."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._read_at: float | None = None
        self._value: dict[str, object] | None = None
        # When the last SUCCESSFUL read landed, which is what the hold is measured against.
        # Separate from `_read_at` (which paces attempts) so a run of failures cannot keep
        # renewing the hold on an answer that is getting older every second.
        self._value_at: float | None = None

    def _fresh(self, now: float) -> bool:
        return self._read_at is not None and now - self._read_at < _LOAD_PROBE_TTL_S

    async def read(self, request: Request) -> dict[str, object] | None:
        now = asyncio.get_running_loop().time()
        if self._fresh(now):
            return self._value
        async with self._lock:
            # Re-check under the lock: the frame that queued behind the refresh wants its
            # result, not a second round trip for the same second.
            now = asyncio.get_running_loop().time()
            if self._fresh(now):
                return self._value
            landed, value = await self._bounded(request)
            after = asyncio.get_running_loop().time()
            if landed:
                self._value, self._value_at = value, after
            elif self._value_at is None or after - self._value_at >= _LOAD_PROBE_HOLD_S:
                # Held long enough. Past here the last answer is too old to keep repeating,
                # so we go quiet rather than keep asserting it.
                self._value, self._value_at = None, None
            # Stamped either way: the next frame must not be sent straight back into the
            # same stall. The whole tick is what has to stay cheap, not each attempt. A read
            # that landed is stamped from its start, so a 60 ms read does not make the next
            # quarter-second tick find it still fresh and resend it.
            self._read_at = now if landed else after
        return self._value

    async def _bounded(self, request: Request) -> tuple[bool, dict[str, object] | None]:
        """The read, inside its budget. Returns whether it LANDED alongside its result, so
        the caller can tell "nothing is loading" from "we could not find out"."""
        try:
            async with asyncio.timeout(_LOAD_PROBE_BUDGET_S):
                return True, await _read_load_in_flight(request)
        except TimeoutError:
            log.info("ops.load_in_flight_slow", budget_s=_LOAD_PROBE_BUDGET_S)
            return False, None


async def _load_in_flight(request: Request) -> dict[str, object] | None:
    """The load or prefill happening right now — `{model, at_ms, percent, kind, tps}` — or None.
    See `_LoadProbe`."""
    probe = cast("_LoadProbe | None", getattr(request.app.state, "load_probe", None))
    if probe is None:
        probe = _LoadProbe()
        request.app.state.load_probe = probe
    return await probe.read(request)


async def _read_load_in_flight(request: Request) -> dict[str, object] | None:
    """The uncached read: the open `model_load` row, plus the fraction of it that has
    actually been read in.

    Both halves come off ONE row, which is what stops the two from ever disagreeing — a
    percentage for a load that has already finished, or one carried over from the previous
    model. It is written cross-process, so a load the worker started for a deferred
    transcription counts, and it is stamped at the moment the load begins rather than when
    the first measurement lands.

    The percent covers the WHOLE wait, which is two phases with two different sources: the
    weights read, measured by the page-cache sweep's own accounting, and then the priming
    warm-up, measured by its prefill against llama-server's `/slots`
    (`llm.local_gateway._sweep_page_cache_during_load` and `._warm`). The second used to have
    no source at all, which is why the bar reached 99% and sat there — MEASURED at 118 s of a
    198 s load. It is null until the first sample, on a box with no page-cache reading, and
    for a model the catalog cannot size — every surface renders that as "loading, no figure"
    rather than as zero.

    `kind` distinguishes a load from a bare PREFILL row, which a slow turn opens without any
    load happening. The two answer the same question for a status line — what is the GPU
    doing this second — and want different words on screen; `reading` carries the rest of a
    prefill's words, because what the model is eating is known only where the prompt was
    assembled."""
    maker = cast(
        "async_sessionmaker[AsyncSession] | None", getattr(request.app.state, "session_maker", None)
    )
    if maker is None:
        return None
    try:
        row = await box_events.in_flight(maker, _BOX_CTX)
    except Exception as exc:  # noqa: BLE001 — an instrument must not fail the surface
        # The exception CLASS and a traceback, not just `str(exc)`: several asyncpg and
        # SQLAlchemy interface errors stringify to nothing at all, so this line — the one
        # thing that would name a status line gone quiet — could log `error=""` and settle
        # nothing. Warning rather than info for the same reason: a read that raises is not
        # routine, and a search for why the bar vanished should find it.
        log.warning(
            "ops.load_in_flight_unavailable",
            error=str(exc) or repr(exc),
            error_type=type(exc).__name__,
            exc_info=True,
        )
        return None
    if row is None:
        return None
    # A chat shows only its own prefill, and the newest row is often a helper's.
    others = cast("list[dict[str, object]]", row.get("others") or [])
    return {**_flying(row), "others": [_flying(r) for r in others]}


def _flying(row: Mapping[str, object]) -> dict[str, object]:
    """One open `box_events` row as the vitals frame carries it."""
    return {
        "model": row["subject"],
        "at_ms": row["at_ms"],
        "percent": row["progress"],
        "kind": row["kind"],
        # What a PREFILL is reading, in the router's words (`llm.router._reading`): "your
        # prompt" on the first round, "what web_fetch returned" once a tool loop is running.
        # Only for a prefill — a load's detail is its REASON ("making room for …"), which is
        # a different sentence and belongs to a different line.
        "reading": row["detail"] if row["kind"] == box_events.PREFILL else None,
        # The prefill's speed in tokens/sec, measured off llama-server's exact counter
        # (`llm.prefill.PrefillRate`) — the top bar's prefill trace. Null until it has moved
        # twice, and through a load's weights read, which is not a prefill.
        "tps": row.get("prefill_tps"),
        # Whose prefill it is ("chat:<uuid>", "task:<uuid>", or empty): the newest open row is
        # the box's, not the chat's, and a chat filters out another run's reading by this.
        "ref": row.get("ref") or None,
        # The prompt in the engine's own counts, which only Gufo reports: all of it, the part
        # the cache answered, and how far it has read (the cached part included).
        "prompt_tokens": row.get("prompt_tokens"),
        "cached_tokens": row.get("cached_tokens"),
        "read_tokens": row.get("read_tokens"),
    }


async def _prefill_tps(request: Request) -> float | None:
    """The box-wide prefill speed, or None — including on a box with no local gateway. Never
    waits on the engine: the meter samples in the background (`llm.prefill_meter`)."""
    meter = cast("PrefillMeter | None", getattr(request.app.state, "prefill_meter", None))
    if meter is None:
        return None
    reading = meter.reading()
    return None if reading is None else round(reading, 1)


@router.get("/vitals")
async def vitals(request: Request) -> dict[str, object]:
    """One host-vitals reading. Also the PWA's PROBE: the top-bar meter calls this
    once and only opens the stream below if it succeeds, so a family member (whom
    the router's owner_only rejects) never opens an EventSource that would retry
    against a 403 forever.

    Carries `loading` for the same reason it carries the gauge: the probe's answer is
    what the meter publishes until the first frame arrives a second later, and a chat
    status line that reads "Thinking it through" for that second — during a load, the
    one time it is wrong — would flicker into the truth rather than open on it."""
    return {"gpu_busy_percent": _gpu_busy(request), "loading": await _load_in_flight(request)}


def _vitals_frame(request: Request, after_ms: int | None) -> dict[str, object]:
    """One frame: the reading now, plus every sample the client has not been told about.

    `gpu_busy_percent` is the meter's contract — what the box is doing this second, or
    null when there is no fresh reading. `samples` is the history behind the detail
    graph's trace, each stamped with the second it is a reading OF.

    Those stamps are what stop the trace showing dropouts. The browser plots one slot per
    whole second, and it was bucketing by the instant a frame ARRIVED: a few tens of
    milliseconds of jitter put two readings in one second and none in the next, and the
    graph drew the empty one as a gap in a history nothing had failed to record. Sending
    the box's own timestamps takes the network out of the bucketing entirely."""
    ring = cast(VitalsRing | None, getattr(request.app.state, "vitals_ring", None))
    if ring is None:
        return {"gpu_busy_percent": None, "samples": []}
    return {"gpu_busy_percent": ring.latest(), "samples": ring.newer_than(after_ms)}


async def vitals_frames(
    disconnected: Callable[[], Awaitable[bool]],
    frame: Callable[[int | None], dict[str, object]],
    loading: Callable[[], Awaitable[dict[str, object] | None]] | None = None,
    prefill: Callable[[], Awaitable[float | None]] | None = None,
) -> AsyncIterator[bytes]:
    """SSE frames of host vitals, one per `_VITALS_PERIOD_S` (plus `loading` sub-ticks while
    a prompt is read), until the client goes.

    Every frame is sent whether or not the value moved: the constant tick doubles as
    the liveness signal that tells the meter its reading is still current, so a
    stalled stream can go stale rather than freeze on a stale number.

    The tick sleeps to the next whole second rather than FOR a whole second, because
    `sleep(1)` after the work makes the period a second plus the work — the stream slips
    against the sampler feeding it, and a slipped tick reads one ring sample twice and
    the one after it never. `frame` is asked for everything since the last frame sent, so
    a late tick costs latency rather than a sample.

    `loading` rides the SAME frame rather than getting a stream or a poll of its own.
    This socket is already open on every screen (the top bar renders everywhere), already
    foreground-gated, already access-probed, and already ticking at exactly the cadence a
    load indicator wants — so the chat status line costs no new connection, and cannot
    disagree with the trace beside it about what second it is.

    The disconnect check is a parameter rather than a captured `Request` so the loop
    can be driven directly in tests — `TestClient` never delivers an ASGI
    `http.disconnect`, so a route-local closure over `request.is_disconnected` would
    spin forever with no way to stop it. `loading` is a parameter for the same reason,
    and optional so a caller with nothing to report still sends the key: an ABSENT key
    would be indistinguishable, to the meter, from a frame that lost it."""
    sent_ms: int | None = None
    while not await disconnected():
        payload = frame(sent_ms)
        samples = cast(list[dict[str, Any]], payload.get("samples") or [])
        if samples:
            sent_ms = int(samples[-1]["at_ms"])
        load = await loading() if loading else None
        payload["loading"] = load
        # The box's prefill speed this second, from every route (`llm.prefill_meter`); null
        # when nothing is reading a prompt. Its own key rather than inside `loading`, which
        # only exists while a load or a narrated prefill row is open.
        payload["prefill_tps"] = await prefill() if prefill else None
        yield f"data: {json.dumps(payload)}\n\n".encode()
        # A named event, so the whole-second frame stays the only one that feeds the graph's
        # one-slot-per-second history; a client that knows no `loading` event ignores it.
        # Stops at the tick that finds the read over, which is what closes the bar.
        while (
            loading is not None
            and _is_prefill(load)
            and seconds_to_next_tick(_VITALS_PERIOD_S) > 1.5 * _PREFILL_TICK_S
        ):
            await asyncio.sleep(seconds_to_next_tick(_PREFILL_TICK_S))
            if await disconnected():
                return
            began = asyncio.get_running_loop().time()
            load = await loading()
            yield f"event: loading\ndata: {json.dumps({'loading': load})}\n\n".encode()
            if asyncio.get_running_loop().time() - began > _PREFILL_TICK_S:
                # A stalled read: the probe holds its last prefill, so staying here would
                # starve the whole-second frames that carry the gauge.
                break
        await asyncio.sleep(seconds_to_next_tick(_VITALS_PERIOD_S))


def _is_prefill(load: dict[str, object] | None) -> bool:
    """Whether any open row in the frame is a prompt read: the newest may be a load or another
    run's, with the chat's own read among `others`."""
    if load is None:
        return False
    rows = [load, *cast("list[dict[str, object]]", load.get("others") or [])]
    return any(row.get("kind") == "prefill" for row in rows)


class CallStampOut(BaseModel):
    """What a run was asked to do, resolved at turn start (migration 0166). Every field
    is optional: a run whose driver doesn't stamp, or one predating the column, renders
    whatever it has rather than being hidden. The VERBATIM PROMPT is absent by design —
    it is assembled per model call and stored nowhere."""

    provider: str | None = None
    model: str | None = None
    reasoning_effort: str | None = None
    context_window: int | None = None
    vision: bool | None = None
    persona: str | None = None
    # None is the registry wildcard ("every in-scope tool"), which is not the same
    # thing as the empty list ("no tools") — the surface words them differently.
    tools: list[str] | None = None
    user_message: str | None = None
    user_message_truncated: bool | None = None
    label: str | None = None


class LiveTurnOut(BaseModel):
    id: str
    kind: str
    status: str
    name: str
    started_at: datetime
    # Null while the turn is still running; set once it settles. The roster splits on it.
    ended_at: datetime | None
    elapsed_ms: int
    step_count: int
    cost_tokens: int
    progress_note: str | None
    parent_run_id: str | None
    session_id: str | None
    domain_code: str | None
    ran_as: str
    prompt_version: str | None
    trigger_pipeline: str | None
    call: CallStampOut | None


class LiveTurnsOut(BaseModel):
    turns: list[LiveTurnOut]
    # The gauge alongside the roster, so the surface can say "the GPU is busy but no
    # turn is running" in one breath — that happens legitimately, because GPU busy
    # covers the whole box, image generation included.
    gpu_busy_percent: float | None


@router.get("/turns")
async def live_turns(request: Request, principal: PrincipalDep, seconds: int = 0) -> LiveTurnsOut:
    """The turns on the box, oldest first, with the call each was set up with.

    `seconds` widens the roster from "running right now" (0, the default) to "ran inside
    this window", matching the graph's 1/5/15-minute ranges. Capped at the graph's own
    ceiling so a hand-written query cannot ask for the whole run log through a route
    that returns every field of every row.

    Read from the runs table rather than the in-process live-turn registry: that
    registry holds only parent /chat turns, so a deep-research fan would collapse to one
    row and a workflow run would not appear at all."""
    reader = cast(RunLogReader, request.app.state.run_reader)
    ctx = SessionContext(principal_id=principal.id, principal_kind=principal.kind)
    window = min(max(seconds, 0), _MAX_HISTORY_SECONDS)
    since = datetime.now(tz=UTC) - timedelta(seconds=window) if window > 0 else None
    rows = await reader.list_live(ctx, since=since)
    return LiveTurnsOut(
        turns=[
            LiveTurnOut(
                **{k: v for k, v in vars(row).items() if k != "call_stamp"},
                call=CallStampOut(**row.call_stamp) if row.call_stamp else None,
            )
            for row in rows
        ],
        gpu_busy_percent=_gpu_busy(request),
    )


class TurnStepOut(BaseModel):
    idx: int
    kind: str
    name: str
    # None while the step is still in flight — a live tool call, not a failed one.
    ok: bool | None
    cost_tokens: int
    error: str | None


class TurnOutputOut(BaseModel):
    """A turn's raw output, and where it was read from.

    Two sources by necessity. A live PARENT /chat turn has an in-process render
    accumulator, which is the only way to see a turn mid-answer. Everything else — a
    sub-agent (no live handle), or any settled turn — reads its stored transcript. The
    `live` flag says which, so the surface can label a streaming turn honestly instead
    of implying a finished answer is still arriving."""

    live: bool
    answer: str
    reasoning: str
    steps: list[TurnStepOut]


class PromptMessageOut(BaseModel):
    role: str
    content: str


class CapturedPromptOut(BaseModel):
    """The assembled prompt this run last sent to the model.

    Kept in memory for the life of the process (agent/prompt_capture.py), so it is
    absent for a run that predates a restart, was evicted by a newer one, or never
    reached a model call. `truncated` says the text was clipped, so a long prompt reads
    as clipped rather than as a short one."""

    system: str
    messages: list[PromptMessageOut]
    tools: list[str]
    round_index: int
    truncated: bool
    system_chars: int
    message_chars: int


class TurnDetailOut(BaseModel):
    steps: list[TurnStepOut]
    output: TurnOutputOut | None
    prompt: CapturedPromptOut | None


def _steps_from_snapshot(tools: list[dict[str, Any]]) -> list[TurnStepOut]:
    return [
        TurnStepOut(
            idx=i,
            kind=str(tool.get("name") or "step"),
            name=str(tool.get("summary") or tool.get("name") or ""),
            ok=cast(bool | None, tool.get("ok")),
            cost_tokens=0,
            error=None,
        )
        for i, tool in enumerate(tools)
    ]


@router.get("/turns/{run_id}")
async def turn_detail(run_id: str, request: Request, principal: PrincipalDep) -> TurnDetailOut:
    """One running turn's step trail and raw output, for the vitals detail's level 2.

    The step trail comes from run_steps, which every run kind writes. The output comes
    from the live accumulator when this run is a parent /chat turn still in flight, and
    from the stored transcript otherwise — a sub-agent never registers a live handle,
    so without the transcript fallback a fan's children would all read as silent."""
    ctx = SessionContext(principal_id=principal.id, principal_kind=principal.kind)
    reader = cast(RunLogReader, request.app.state.run_reader)
    detail = await reader.load(ctx, run_id)
    steps = [
        TurnStepOut(
            idx=s.idx, kind=s.kind, name=s.name, ok=s.ok, cost_tokens=s.cost_tokens, error=s.error
        )
        for s in (detail.steps if detail else [])
    ]

    captured = prompt_for(run_id)
    prompt = (
        CapturedPromptOut(
            system=captured.system,
            messages=[PromptMessageOut(**m) for m in captured.messages],
            tools=captured.tools,
            round_index=captured.round_index,
            truncated=captured.truncated,
            system_chars=captured.system_chars,
            message_chars=captured.message_chars,
        )
        if captured is not None
        else None
    )

    live = request.app.state.live_turns.get(run_id)
    acc = getattr(live, "acc", None) if live is not None else None
    if live is not None and acc is not None and not live.done:
        snapshot = cast(dict[str, Any], acc.render_snapshot())
        # run_steps rows are written on completion, so the trail would end at the last
        # finished step and never show the one actually running. The live accumulator
        # knows about that one, so its tail past the persisted count is appended —
        # keeping cost for the finished steps and truth for the in-flight one.
        snapshot_steps = _steps_from_snapshot(
            cast(list[dict[str, Any]], snapshot.get("tools") or [])
        )
        trail = steps + [
            TurnStepOut(**{**vars(s), "idx": len(steps) + i})
            for i, s in enumerate(snapshot_steps[len(steps) :])
        ]
        return TurnDetailOut(
            steps=trail,
            prompt=prompt,
            output=TurnOutputOut(
                live=True,
                answer=str(snapshot.get("content") or ""),
                reasoning=str(snapshot.get("reasoning") or ""),
                steps=_steps_from_snapshot(cast(list[dict[str, Any]], snapshot.get("tools") or [])),
            ),
        )

    # No live handle. The transcript's last assistant turn is only THIS run's output if
    # this run has finished — a /chat turn registers its live handle several awaits
    # after its row exists, so a roster row opened in that window would otherwise show
    # the PREVIOUS exchange's answer under this turn's header, badged as if it were its
    # own. A running turn we cannot see is reported as no output rather than as someone
    # else's; the screen words that by the run's status.
    settled = detail is not None and detail.status != "running"
    session_id = detail.session_id if detail is not None and settled else None
    if session_id:
        turns = await _transcript(request).load(ctx, session_id)
        answers = [t for t in turns if t.role == "assistant"]
        if answers:
            latest = answers[-1]
            return TurnDetailOut(
                steps=steps,
                prompt=prompt,
                output=TurnOutputOut(
                    live=False,
                    answer=latest.content,
                    reasoning=latest.reasoning or "",
                    steps=[],
                ),
            )
    return TurnDetailOut(steps=steps, output=None, prompt=prompt)


class VitalsSampleOut(BaseModel):
    at_ms: int
    gpu: float | None
    # A downsampled point's highest reading, so a short spike survives the average. Null on
    # one-second samples, where the reading is its own peak.
    gpu_max: float | None = None
    # The box-wide prefill speed that second, tokens/sec; null while nothing reads a prompt,
    # and on the host history's downsampled points, which do not keep it.
    prefill: float | None = None
    # Each writing model's decode speed that second, its streams summed; null while
    # nothing writes, and on the downsampled points.
    decode: dict[str, float] | None = None
    # The whole box's decode speed that second, every writing slot summed: the top bar's
    # tokens/sec. Null while nothing writes, and on the downsampled points.
    output: float | None = None


class VitalsHistoryOut(BaseModel):
    samples: list[VitalsSampleOut]
    # How far apart the samples are: 1 from the ring, 5 or more from the host history.
    step_seconds: int = 1


# Enough buckets for a phone-wide graph at any range, few enough that a 7-day read stays small.
_MAX_BUCKETS = 400

# The agent roster's and box events' widest window: they answer for the moment, not the week.
_MAX_HISTORY_SECONDS = 900
# The widest window the graph reads: its widest view (seven days) and the whole columns either
# end, rounded out to whole steps of the clock. A request past this is clamped, not rejected.
_MAX_GRAPH_SECONDS = 8 * 86400


# How far back the graph can be dragged: the host history's minute tier and the model-call
# record both keep thirty days.
_MAX_GRAPH_AGE_SECONDS = 30 * 86400


def _graph_until(until_ms: int | None) -> datetime | None:
    """The end of a window the graph was dragged back to, kept between thirty days ago and
    now; None (the default) is a window ending now."""
    if until_ms is None:
        return None
    now_ms = int(datetime.now(tz=UTC).timestamp() * 1000)
    # Clamped as a number first: a wild value would overflow the conversion, not clamp.
    held = max(now_ms - _MAX_GRAPH_AGE_SECONDS * 1000, min(until_ms, now_ms))
    return datetime.fromtimestamp(held / 1000, tz=UTC)


@router.get("/vitals/history")
async def vitals_history(
    request: Request,
    principal: PrincipalDep,
    seconds: int = _MAX_HISTORY_SECONDS,
    until_ms: int | None = None,
    points: int = ops_metrics.MAX_POINTS,
) -> VitalsHistoryOut:
    """The GPU load already recorded, so the graph opens with a past instead of filling from
    empty after a reload. Up to the ring's span (an hour) it is every one-second sample
    (vitals_ring); past it, the host history Ops already keeps (5-second samples, one-minute
    buckets past two days, hourly past thirty), downsampled to about `points` points with
    each point's peak kept. With `until_ms` the window ends there instead of now: the graph
    dragged into the past, always read from the host history."""
    ring = cast(VitalsRing, request.app.state.vitals_ring)
    window = max(1, min(seconds, _MAX_GRAPH_SECONDS))
    until = _graph_until(until_ms)
    if window <= RING_SAMPLES and until is None:
        return VitalsHistoryOut(
            samples=[VitalsSampleOut(**cast(dict[str, Any], s)) for s in ring.since(window)]
        )
    maker = cast("async_sessionmaker[AsyncSession]", request.app.state.session_maker)
    ctx = SessionContext(principal_id=principal.id, principal_kind=principal.kind)
    end = until or datetime.now(tz=UTC)
    found = await ops_metrics.history(
        maker,
        ctx,
        since=end - timedelta(seconds=window),
        until=until,
        max_points=max(1, min(points, _MAX_BUCKETS)),
    )
    return VitalsHistoryOut(
        samples=[
            VitalsSampleOut(
                at_ms=int(datetime.fromisoformat(p["t"]).timestamp() * 1000),
                gpu=p["gpu_busy_percent"],
                gpu_max=p["gpu_busy_max"],
            )
            for p in found["points"]
        ],
        step_seconds=int(found["step_seconds"]),
    )


class BoxEventOut(BaseModel):
    """One thing the box did that the GPU trace can be read against. `ended_ms` is null
    while it is still happening — which is the whole point of the surface saying
    "loading gpt-oss-120b…" during the spike rather than after it."""

    at_ms: int
    ended_ms: int | None
    kind: str
    subject: str
    detail: str
    # running | ok | failed | stale (a row whose process died under it — jbrain.box_events).
    status: str
    # Which process did it ("api" / "worker"), so a load nothing on screen asked for can
    # be traced to the background half of the box.
    source: str
    # How far a STILL-RUNNING load has got, 0..1 — null on every settled row, on one whose
    # first sample has not landed, and on a box with no device-memory probe to measure it
    # with. A finished load has no fraction to report, and rendering one as 100% would put a
    # progress figure on a row whose point is that it is over.
    percent: float | None = None


class BoxEventsOut(BaseModel):
    events: list[BoxEventOut]


@router.get("/vitals/events")
async def vitals_events(
    request: Request, principal: PrincipalDep, seconds: int = _MAX_HISTORY_SECONDS
) -> BoxEventsOut:
    """What the box was DOING across the window the graph is showing — model loads, the
    evictions that made room for them, image renders.

    The graph and the roster together could not explain a pinned GPU with no turn running,
    because the box's heaviest work is not a turn: this is that missing half. Read from
    `app.box_events` (not the in-process ring the samples use) so the api reports the
    worker's loads too — a deferred transcription pinning the box is precisely the reading
    that has no other explanation on screen."""
    maker = cast("async_sessionmaker[AsyncSession]", request.app.state.session_maker)
    ctx = SessionContext(principal_id=principal.id, principal_kind=principal.kind)
    window = max(1, min(seconds, _MAX_HISTORY_SECONDS))
    rows = await box_events.recent(maker, ctx, seconds=window)
    # The fraction rides the row, so this list and the chat status line cannot report
    # different percentages for one load: both read the number the load watchdog wrote.
    # It replaced a second read here that matched a separately-probed live load back onto
    # its row by subject — the kind of reconciliation that is only ever needed when one
    # fact is being kept in two places.
    events: list[BoxEventOut] = []
    for row in rows:
        fields = cast("dict[str, Any]", dict(row))
        # Defaulted, not required: the fraction is narration on a row that is itself
        # narration, and a reader missing the key must lose the percentage, never the line.
        events.append(BoxEventOut(percent=fields.pop("progress", None), **fields))
    return BoxEventsOut(events=events)


class ModelCallGroupOut(BaseModel):
    """Every call in the window for one thing (a chat, a campaign, a Coder session, a job
    kind), from one caller, on one model."""

    # chat | games | coder | jobs: the feature, which the page colors by (jbrain.model_calls).
    activity: str
    # What kind of work ("Campaign GM"), the thing it belongs to ("The Sunken Keep"), and a
    # link the page can open ("campaign:<id>"). Empty for a call made outside any scope.
    kind: str
    subject: str
    ref: str
    # assistant | creature | code | external | pet | background (jbrain.model_calls).
    caller: str
    # Whose call: a creature's persona name, else its robot, else empty.
    who: str
    label: str
    model: str
    # Who set the work going when it was not the owner's own app ("debug token"), else empty.
    via: str
    # The first lines of what the card's newest described call was asked, else empty.
    preview: str
    # What the card stands for: "turn:<run>" for a turn, "call:<id>" for an assistant call no
    # turn made, "" for calls grouped by what they are; `turn` is the run alone.
    card: str
    turn: str
    # On the GPU trace (a local model) or not (a fake, or an old cloud row in the ledger).
    local: bool
    calls: int
    running: int
    failed: int
    # How long these calls held a model INSIDE the window, summed. Calls overlap on a pooled
    # engine, so the groups can add up to more than the window.
    busy_ms: int
    input_tokens: int
    cached_tokens: int
    output_tokens: int
    # Tokens a second over the group's calls (total tokens over total seconds), null when
    # nothing in it could be timed.
    prefill_tps: float | None
    decode_tps: float | None
    last_ms: int | None


class ModelCallOut(BaseModel):
    id: str
    started_ms: int
    ended_ms: int | None
    caller: str
    who: str
    label: str
    task: str
    model: str
    local: bool
    # running | ok | failed | stopped (canceled, timed out, or cut off by a restart).
    status: str
    error: str
    source: str
    activity: str
    kind: str
    subject: str
    ref: str
    # Why it ran, in the owner's words ("Narrating turn 14 of The Sunken Keep").
    purpose: str
    # Who set it going when it was not the owner's own app ("debug token"), else empty.
    via: str
    preview: str
    # A render's whole prompt and its size and steps; empty for a model call.
    prompt: str = ""
    detail: str = ""
    card: str
    turn: str
    # What the server reported; null when it reported nothing (yet).
    input_tokens: int | None
    cached_tokens: int | None
    output_tokens: int | None
    # A running call's output so far, estimated from what has streamed; null once settled.
    live_tokens: int | None
    # The newest of what a running call is writing (its answer, its thinking, a tool call's
    # arguments), up to a line's worth; null once it settles.
    live_text: str | None = None
    # When the model started answering; everything before was reading the prompt.
    first_token_ms: int | None
    # Prompt tokens read (not served from cache) and answer tokens written, per second.
    prefill_tps: float | None
    decode_tps: float | None
    # True when the speeds are the engine's own timings; false when split at the first token,
    # which counts a cold model load as reading.
    timed_by_engine: bool


class ModelCallActivityOut(BaseModel):
    """One feature's share of the window."""

    activity: str
    calls: int
    # On-box model time only: a cloud call holds no GPU, and is counted in `cloud` instead.
    busy_ms: int
    output_tokens: int
    cloud: int


class ModelCallsOut(BaseModel):
    groups: list[ModelCallGroupOut]
    activities: list[ModelCallActivityOut]
    # Every call still open, however old: a long one must not be pushed out of view by a busy
    # creature's newer calls while it is still holding the GPU.
    running: list[ModelCallOut]
    # The newest calls one by one, newest first; the groups cover the rest of the window.
    calls: list[ModelCallOut]


# The widest window the call reads take: the page's longest range.
_MAX_CALLS_SECONDS = 7 * 86400


def _calls_window(seconds: int) -> int:
    return max(1, min(seconds, _MAX_CALLS_SECONDS))


@router.get("/vitals/calls")
async def vitals_calls(
    request: Request, principal: PrincipalDep, seconds: int = _MAX_HISTORY_SECONDS
) -> ModelCallsOut:
    """Every model call overlapping the window the graph is showing, from every caller,
    each saying what it is, what it was for, and how fast it read and wrote
    (jbrain.model_calls)."""
    maker = cast("async_sessionmaker[AsyncSession]", request.app.state.session_maker)
    ctx = SessionContext(principal_id=principal.id, principal_kind=principal.kind)
    found = await model_calls.window(maker, ctx, seconds=_calls_window(seconds))
    return ModelCallsOut(
        groups=[ModelCallGroupOut(**g) for g in found["groups"]],
        activities=[ModelCallActivityOut(**a) for a in found["activities"]],
        running=[ModelCallOut(**c) for c in found["running"]],
        calls=[ModelCallOut(**c) for c in found["calls"]],
    )


class ModelCallAttributionOut(BaseModel):
    start_ms: int
    step_ms: int
    # Per feature, the seconds its calls held an on-box model in each bucket, oldest first.
    busy_s: dict[str, list[float]]


@router.get("/vitals/attribution")
async def vitals_attribution(
    request: Request,
    principal: PrincipalDep,
    seconds: int = _MAX_HISTORY_SECONDS,
    buckets: int = 120,
    until_ms: int | None = None,
) -> ModelCallAttributionOut:
    """Which feature held the box's models when, so the GPU graph can be colored by who
    used it. Split by time held, never by GPU share: one reading cannot be divided between
    concurrent calls honestly (jbrain.model_calls.attribution)."""
    maker = cast("async_sessionmaker[AsyncSession]", request.app.state.session_maker)
    ctx = SessionContext(principal_id=principal.id, principal_kind=principal.kind)
    found = await model_calls.attribution(
        maker,
        ctx,
        seconds=max(1, min(seconds, _MAX_GRAPH_SECONDS)),
        buckets=max(1, min(buckets, _MAX_BUCKETS)),
        now=_graph_until(until_ms),
    )
    return ModelCallAttributionOut(**found)


class SpeedPointOut(BaseModel):
    # One timeable call: when it ran and its speeds (null where too small to time).
    at_ms: int
    # When it began writing: prefill ran before it, decode after (null if it never did).
    first_token_ms: int | None
    end_ms: int
    prefill_tps: float | None
    decode_tps: float | None


class ModelSpeedOut(BaseModel):
    model: str
    local: bool
    calls: int
    # Medians over the window's timeable calls, tokens a second.
    prefill_tps: float | None
    decode_tps: float | None
    ttft_ms: int | None
    # Of the prompt tokens read, the share served from the prompt cache.
    cache_reuse: float | None
    input_tokens: int
    output_tokens: int
    # The window's newest timeable calls, oldest first.
    points: list[SpeedPointOut]
    # Decode speed per column of the graph's grid from the calls' output over time; null
    # past eighteen hours, and a null column had no writing to time.
    decode_cols: list[float | None] | None = None


class SpeedOut(BaseModel):
    start_ms: int
    # The column grid `decode_cols` is cut on: whole steps of the box's clock.
    grid_start_ms: int
    step_ms: int
    models: list[ModelSpeedOut]
    # The window's slowest on-box calls by decode speed, slowest first.
    slowest: list[ModelCallOut]


@router.get("/vitals/speed")
async def vitals_speed(
    request: Request,
    principal: PrincipalDep,
    seconds: int = 86400,
    buckets: int = 48,
    until_ms: int | None = None,
) -> SpeedOut:
    """Prefill and decode speed per model over the window (the vitals graph's speed lines),
    ending at `until_ms` when the graph was dragged into the past, else now."""
    maker = cast("async_sessionmaker[AsyncSession]", request.app.state.session_maker)
    ctx = SessionContext(principal_id=principal.id, principal_kind=principal.kind)
    found = await model_calls.speed(
        maker,
        ctx,
        seconds=max(1, min(seconds, _MAX_GRAPH_SECONDS)),
        buckets=max(1, min(buckets, _MAX_BUCKETS)),
        now=_graph_until(until_ms),
    )
    return SpeedOut(
        start_ms=found["start_ms"],
        grid_start_ms=found["grid_start_ms"],
        step_ms=found["step_ms"],
        models=[ModelSpeedOut(**m) for m in found["models"]],
        slowest=[ModelCallOut(**c) for c in found["slowest"]],
    )


class CallTraceOut(BaseModel):
    started_ms: int
    first_token_ms: int | None
    ended_ms: int | None
    # The engine's own prefill time, when it sent one.
    prompt_ms: float | None
    input_tokens: int | None
    cached_tokens: int | None
    # [ms since the call started, output tokens so far], oldest first: every 2 s, coarser
    # on a long call (kept to a few hundred pairs, evenly spaced).
    points: list[tuple[int, int]]


@router.get("/vitals/calls/{call_id}/trace")
async def vitals_call_trace(
    request: Request, principal: PrincipalDep, call_id: uuid.UUID
) -> CallTraceOut:
    """One call's speed over its own duration (the call's page on the vitals screen)."""
    maker = cast("async_sessionmaker[AsyncSession]", request.app.state.session_maker)
    ctx = SessionContext(principal_id=principal.id, principal_kind=principal.kind)
    found = await model_calls.call_trace(maker, ctx, call_id)
    if found is None:
        raise HTTPException(status_code=404, detail="no such call")
    return CallTraceOut(**found)


class TurnToolOut(BaseModel):
    # The model's call id, so the live stream's result lands on this row.
    id: str = ""
    name: str
    # The argument that says what the call was about, and the start of what came back.
    arg: str
    result: str
    # Null while the tool runs.
    ok: bool | None
    ms: int | None


class TurnSaidOut(BaseModel):
    reasoning: str
    text: str


class TurnRoundOut(TurnSaidOut):
    tools: list[TurnToolOut]


class TurnPeekOut(BaseModel):
    """One turn read like its conversation (jbrain.vitals_turns)."""

    turn: str
    running: bool
    activity: str
    kind: str
    subject: str
    ref: str
    via: str
    label: str
    asked: str
    # Each round the model made a call in, in order; the answer after them, once written.
    rounds: list[TurnRoundOut]
    answer: TurnSaidOut | None
    # The newest words of the call writing now.
    writing: str | None
    # Where the rounds came from: "live" (the running turn), "saved" (its transcript) or
    # "calls" (no transcript: a sub-agent still running, or a turn whose chat is gone).
    source: str
    calls: list[ModelCallOut]
    # A live turn's stream frame count at the moment its rounds were read: the sheet resumes
    # the stream there. Null unless `source` is "live".
    frames: int | None = None


# How often the calls' live stream says something when no call writes, so a proxy keeps it.
CALLS_LIVE_KEEPALIVE_S = 15.0
# The most calls one stream remembers a verdict for: far more than run at once.
_VERDICTS_MAX = 512


async def _calls_live(
    hub: LiveHub,
    maker: "async_sessionmaker[AsyncSession]",
    ctx: SessionContext,
    prefix: str,
) -> AsyncGenerator[bytes, None]:
    queue = hub.subscribe(prefix)
    shown: dict[str, bool] = {}
    try:
        yield b": open\n\n"
        # What the hub kept of each running call's newest words, then what follows. A slice in
        # both is told by its offset on the screen.
        backlog = hub.recent_under(prefix)
        while True:
            if backlog:
                piece = backlog.pop(0)
            else:
                try:
                    piece = await asyncio.wait_for(queue.get(), CALLS_LIVE_KEEPALIVE_S)
                except TimeoutError:
                    yield b": keepalive\n\n"
                    continue
            named = model_calls.call_of(piece.key)
            if named is None:
                continue
            turn, call_id = named
            if call_id not in shown:
                if len(shown) >= _VERDICTS_MAX:
                    shown.pop(next(iter(shown)))
                shown[call_id] = await vitals_turns.call_shown(maker, ctx, call_id)
            if not shown[call_id]:
                continue
            frame = {
                "type": "end" if piece.end else "delta",
                "call": call_id,
                "turn": turn,
                "offset": piece.offset,
                "text": piece.text,
            }
            yield f"data: {json.dumps(frame, ensure_ascii=False)}\n\n".encode()
    finally:
        hub.unsubscribe(queue)


@router.get("/vitals/calls/live")
async def vitals_calls_live(
    request: Request, principal: PrincipalDep, turn: str = ""
) -> StreamingResponse:
    """What every running call is writing, as the model writes it (`model_calls.Call.wrote`,
    through the live hub): a `delta` per slice with its call, turn and offset into the call's
    words, and `end` once the call settles. `turn` keeps it to one turn's calls (the peek).
    A call is sent only once its row reads under the caller's scope and no chat it spoke for
    reads a firewalled domain (`vitals_turns.call_shown`)."""
    maker = cast("async_sessionmaker[AsyncSession]", request.app.state.session_maker)
    ctx = SessionContext(principal_id=principal.id, principal_kind=principal.kind)
    hub = cast(LiveHub, request.app.state.live_hub)
    prefix = model_calls.call_key(turn[:64], "") if turn else model_calls.CALL_PREFIX
    return StreamingResponse(
        _calls_live(hub, maker, ctx, prefix),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/vitals/turns/{turn}")
async def vitals_turn(request: Request, principal: PrincipalDep, turn: str) -> TurnPeekOut:
    """One turn's calls with what it was asked, thought, called and answered: the peek a card
    opens on the vitals screen."""
    maker = cast("async_sessionmaker[AsyncSession]", request.app.state.session_maker)
    ctx = SessionContext(principal_id=principal.id, principal_kind=principal.kind)
    live = getattr(request.app.state, "live_turns", {}).get(turn)
    if live is None and (remote := getattr(request.app.state, "remote_turns", None)) is not None:
        # A note's pass, a task or a helper, mirrored off the live hub (agent/turn_feed.py).
        # Its chat is checked like any other below: one the caller cannot read is walled.
        live = remote.get(turn)
    acc = getattr(live, "acc", None)
    # The render so far and the frame count are read with no await between, so the sheet's
    # stream resumes exactly where this snapshot ends.
    said = vitals_turns.from_live(acc) if acc is not None else None
    frames = getattr(live, "frame_index", None) if said is not None else None
    found = await vitals_turns.peek(
        maker,
        ctx,
        turn[:64],
        live_said=said,
        live_frames=frames,
        live_question=getattr(live, "question", "") or "",
        live_running=live is not None and not getattr(live, "done", False),
        live_session=getattr(live, "session_id", "") or "",
    )
    if found is None:
        raise HTTPException(status_code=404, detail="no such turn")
    return TurnPeekOut(**found)


class ClientVitalsReport(BaseModel):
    """What the BROWSER saw of the vitals stream.

    Reported by the client because the box cannot see any of it. A connection the browser
    declines to open — because it has hit its per-origin cap, say — leaves no trace here at
    all, which is exactly the state that had the top bar blank while the box was serving
    97% perfectly well. Free-form and bounded: this is a diagnostic, not an API, and it must
    never fail a request over an unexpected key."""

    model_config = ConfigDict(extra="allow")


@router.post("/client-vitals", status_code=204)
async def report_client_vitals(body: ClientVitalsReport, request: Request) -> None:
    """Record the browser's view of its own vitals stream. Owner-only (the router's dep),
    last-report-wins, in memory — it answers "what is the meter doing right now", and a
    restart losing it costs nothing."""
    request.app.state.client_vitals = {
        "at": datetime.now(tz=UTC).isoformat(),
        **body.model_dump(),
    }


@router.get("/vitals/stream")
async def vitals_stream(request: Request) -> StreamingResponse:
    """Host vitals as SSE at 1 Hz (prompt reads at 4 Hz), for the top bar's GPU reading.

    The headers are load-bearing, not decoration. An intermediary that BUFFERS a
    `text/event-stream` turns this into a socket that connects, reports itself healthy,
    and delivers nothing — a failure EventSource has no error event for, so the meter sat
    blank while the same data read fine over ordinary fetches. `no-cache` and
    `X-Accel-Buffering: no` are the two asks that make a proxy pass frames straight
    through; the client's own silence watchdog is the backstop for one that ignores
    them."""
    return StreamingResponse(
        vitals_frames(
            request.is_disconnected,
            lambda after: _vitals_frame(request, after),
            lambda: _load_in_flight(request),
            lambda: _prefill_tps(request),
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


# The history ranges the Ops graph offers. Spans up to RAW_QUERY_MAX read raw
# 30s samples (downsampled); wider spans read the hourly rollup (jbrain.ops_metrics).
_HISTORY_RANGES: dict[str, timedelta] = {
    "6h": timedelta(hours=6),
    "24h": timedelta(hours=24),
    "2d": timedelta(days=2),
    "7d": timedelta(days=7),
    "30d": timedelta(days=30),
    "90d": timedelta(days=90),
    "1y": timedelta(days=365),
}


@router.get("/metrics/history")
async def metrics_history(
    request: Request, principal: PrincipalDep, range: str = "24h"
) -> dict[str, object]:
    """Downsampled host-metrics time series for the Ops graph (owner-only,
    RLS-scoped). `range` selects the window; the resolution (raw, minute or hourly rollup)
    and bucket width are chosen server-side so the payload stays small."""
    window = _HISTORY_RANGES.get(range)
    if window is None:
        raise HTTPException(status_code=400, detail=f"unknown range: {range}")
    maker = cast("async_sessionmaker[AsyncSession]", request.app.state.session_maker)
    ctx = SessionContext(principal_id=principal.id, principal_kind=principal.kind)
    return await ops_metrics.history(maker, ctx, since=datetime.now(tz=UTC) - window)


@router.get("/llm-usage")
async def llm_usage(
    request: Request, principal: PrincipalDep, settings: SettingsDep
) -> dict[str, object]:
    """The AI usage card: today/month/all-time totals, per-task breakdown, last 30
    days — costs estimated at query time from the config price table
    (docs/reference/ANALYSIS.md "Token accounting" / "Cost estimates"). The
    today/month buckets roll over at the owner's local midnight, not UTC's."""
    maker = cast("async_sessionmaker[AsyncSession]", request.app.state.session_maker)
    ctx = SessionContext(principal_id=principal.id, principal_kind=principal.kind)
    tz_name = await get_settings_store(request).owner_timezone(ctx)
    return await usage_summary(maker, ctx, settings.llm_prices, tz_name=tz_name)


@router.post("/update", status_code=202)
async def start_update(request: Request, settings: SettingsDep) -> dict[str, object]:
    refuse_while_switching(request, "update")
    resp = await _client(request).post("/update", headers=_headers(settings))
    if resp.status_code == 409:
        raise HTTPException(status_code=409, detail="update already running")
    resp.raise_for_status()
    return cast(dict[str, object], resp.json())


@router.get("/update/status")
async def update_status(request: Request, settings: SettingsDep) -> dict[str, object]:
    resp = await _client(request).get(
        "/update/status", params={"tail": 200}, headers=_headers(settings)
    )
    resp.raise_for_status()
    return cast(dict[str, object], resp.json())


# --- Per-service rebuild (the PWA per-container "Rebuild" button) --------
# Rebuild ONE service (compose build + up -d) via a supervisor one-shot, to apply a
# code/Dockerfile change already on the box (e.g. a newly-baked tts-stt voice)
# without a full system update. Shares the one-shot mutual-exclusion guard.


class RebuildRequest(BaseModel):
    service: str


@router.post("/rebuild", status_code=202)
async def start_rebuild(
    body: RebuildRequest, request: Request, settings: SettingsDep
) -> dict[str, object]:
    refuse_while_switching(request, f"rebuild {body.service}")
    resp = await _client(request).post(
        "/rebuild", json={"service": body.service}, headers=_headers(settings)
    )
    if resp.status_code == 404:
        raise HTTPException(status_code=404, detail="unknown service")
    if resp.status_code == 409:
        raise HTTPException(status_code=409, detail="another operation is running")
    resp.raise_for_status()
    return cast(dict[str, object], resp.json())


@router.get("/rebuild/status")
async def rebuild_status(request: Request, settings: SettingsDep) -> dict[str, object]:
    resp = await _client(request).get(
        "/rebuild/status", params={"tail": 80}, headers=_headers(settings)
    )
    resp.raise_for_status()
    return cast(dict[str, object], resp.json())


# --- Local-model download (the PWA "Download" action) -------------------
# Installing an on-box model no longer rides a full system update. This triggers
# the supervisor's provision one-shot — deploy/local-models-sync.sh alone (download
# weights + re-stamp llama-swap + restart the gateway), with no git pull or rebuild.
# It shares the one-shot mutual-exclusion guard, so it 409s during an update/export.


@router.post("/local-provision", status_code=202)
async def start_local_provision(request: Request, settings: SettingsDep) -> dict[str, object]:
    refuse_while_switching(request, "download models")
    resp = await _client(request).post("/provision", headers=_headers(settings))
    if resp.status_code == 409:
        raise HTTPException(status_code=409, detail="another operation is running")
    resp.raise_for_status()
    return cast(dict[str, object], resp.json())


@router.get("/local-provision/status")
async def local_provision_status(request: Request, settings: SettingsDep) -> dict[str, object]:
    resp = await _client(request).get(
        "/provision/status", params={"tail": 80}, headers=_headers(settings)
    )
    resp.raise_for_status()
    return cast(dict[str, object], resp.json())


# --- Data export/import -------------------------------------------------
# Heavy lifting happens in supervisor-launched one-shots (they have docker;
# the api deliberately has neither superuser DB access nor pg_dump). The api
# proxies start/status and moves archive bytes via the shared backups mount.


def _shelf(request: Request) -> BackupShelf:
    return cast(BackupShelf, request.app.state.backup_shelf)


@router.post("/export", status_code=202)
async def start_export(request: Request, settings: SettingsDep) -> dict[str, object]:
    refuse_while_switching(request, "export")
    resp = await _client(request).post("/export", headers=_headers(settings))
    if resp.status_code == 409:
        raise HTTPException(status_code=409, detail="another operation is running")
    resp.raise_for_status()
    return cast(dict[str, object], resp.json())


@router.get("/export/status")
async def export_status(request: Request, settings: SettingsDep) -> dict[str, object]:
    resp = await _client(request).get(
        "/export/status", params={"tail": 80}, headers=_headers(settings)
    )
    resp.raise_for_status()
    status = cast(dict[str, object], resp.json())
    # A finished export's filename comes from the shelf, not the log text.
    status["filename"] = (
        _shelf(request).latest_export()
        if status.get("state") == "exited" and status.get("exit_code") == 0
        else None
    )
    return status


@router.get("/export/file/{name}")
async def download_export(name: str, request: Request) -> FileResponse:
    try:
        path = _shelf(request).export_path(name)
    except ValueError:
        raise HTTPException(status_code=404, detail="no such export") from None
    if not path.is_file():
        raise HTTPException(status_code=404, detail="no such export")
    return FileResponse(path, media_type="application/x-tar", filename=name)


async def _import_allowed(request: Request) -> bool:
    """An import replaces every credential and note, so the owner's session is not enough from
    the internet: it has to come over the home network."""
    return await home_only.from_home(request)


async def _require_home(request: Request) -> None:
    if not await _import_allowed(request):
        raise HTTPException(403, "a backup can only be restored from the home network")


@router.get("/import/allowed")
async def import_allowed(request: Request, settings: SettingsDep) -> dict[str, object]:
    """Asked before a file is picked, so a large upload isn't sent only to be refused."""
    return {
        "allowed": await _import_allowed(request),
        "home_url": settings.lan_addr.strip(),
        # Shown with a refusal, which is otherwise hard to explain to someone who is at home.
        "seen_as": client_ip.client_ip(request) or "",
    }


@router.post("/import/upload", status_code=201, dependencies=[Depends(_require_home)])
async def upload_import(request: Request, file: UploadFile) -> dict[str, str]:
    async def chunks() -> AsyncIterator[bytes]:
        while data := await file.read(1 << 20):
            yield data

    name = await _shelf(request).save_import(chunks())
    return {"archive": name}


class ImportStartRequest(BaseModel):
    archive: str


@router.post("/import/start", status_code=202, dependencies=[Depends(_require_home)])
async def start_import(
    body: ImportStartRequest, request: Request, settings: SettingsDep
) -> dict[str, object]:
    refuse_while_switching(request, "import")
    resp = await _client(request).post(
        "/import", json={"archive": body.archive}, headers=_headers(settings)
    )
    if resp.status_code == 409:
        raise HTTPException(status_code=409, detail="another operation is running")
    if resp.status_code == 400:
        raise HTTPException(status_code=400, detail="bad archive name")
    resp.raise_for_status()
    return cast(dict[str, object], resp.json())


@router.get("/import/status")
async def import_status(request: Request, settings: SettingsDep) -> dict[str, object]:
    resp = await _client(request).get(
        "/import/status", params={"tail": 80}, headers=_headers(settings)
    )
    resp.raise_for_status()
    return cast(dict[str, object], resp.json())


# Reset is a supervisor one-shot for the same reason export/import are: the
# api's RLS-scoped role deliberately cannot TRUNCATE (least privilege — RLS
# does not bind TRUNCATE), so erasing content data takes superuser psql that
# only a supervisor-launched container holds.


@router.post("/reset", status_code=202)
async def start_reset(request: Request, settings: SettingsDep) -> dict[str, object]:
    refuse_while_switching(request, "reset")
    resp = await _client(request).post("/reset", headers=_headers(settings))
    if resp.status_code == 409:
        raise HTTPException(status_code=409, detail="another operation is running")
    resp.raise_for_status()
    return cast(dict[str, object], resp.json())


@router.get("/reset/status")
async def reset_status(request: Request, settings: SettingsDep) -> dict[str, object]:
    resp = await _client(request).get(
        "/reset/status", params={"tail": 80}, headers=_headers(settings)
    )
    resp.raise_for_status()
    return cast(dict[str, object], resp.json())


@router.get("/logs/{service}")
async def logs(
    service: str,
    request: Request,
    settings: SettingsDep,
    tail: int = 200,
) -> PlainTextResponse:
    resp = await _client(request).get(
        f"/logs/{service}", params={"tail": tail}, headers=_headers(settings)
    )
    if resp.status_code == 404:
        raise HTTPException(status_code=404, detail="unknown service")
    resp.raise_for_status()
    return PlainTextResponse(resp.text)


@router.get("/logs/{service}/stream")
async def logs_stream(service: str, request: Request, settings: SettingsDep) -> StreamingResponse:
    client = _client(request)

    async def relay() -> AsyncIterator[bytes]:
        async with client.stream(
            "GET", f"/logs/{service}/stream", headers=_headers(settings), timeout=None
        ) as upstream:
            if upstream.status_code != 200:
                return
            async for chunk in upstream.aiter_bytes():
                yield chunk

    return StreamingResponse(relay(), media_type="text/event-stream")
