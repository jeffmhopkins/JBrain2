"""HTTP surface: a fixed command set over the Docker gateway.

Every route except /healthz requires the bearer token. The app is built by a
factory taking settings and a gateway so tests inject fakes — no docker
daemon, no real token in the environment.
"""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import re
import threading
import time
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Annotated, Any, Literal

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    FastAPI,
    Header,
    HTTPException,
    Path,
    Query,
    Request,
)
from fastapi.responses import (
    JSONResponse,
    PlainTextResponse,
    Response,
    StreamingResponse,
)
from pydantic import BaseModel, ConfigDict, Field

from supervisor import box_health, host_metrics, usb_devices, watchdog
from supervisor.ble_scan import BleScanBusyError, BleScans
from supervisor.block_devices import BlockDevicesReport, read_block_devices
from supervisor.coder import CoderProbes, ProbeBusyError, ProbeUnavailableError
from supervisor.coder_desktop import (
    DesktopProbeBusyError,
    DesktopProbes,
    DesktopProbeUnavailableError,
)
from supervisor.coder_host import (
    CODER_DEFAULT_CONTEXT,
    CODER_MAX_CONTEXT,
    CODER_MIN_CONTEXT,
    DISK_GB_RANGE,
    DISK_TOTAL_GB_RANGE,
    MAX_LIVE_RANGE,
    MEMORY_GB_RANGE,
)
from supervisor.coder_netmode import MAX_ENTRIES as MAX_MODE_ENTRIES
from supervisor.coder_netmode import MAX_HOST_CHARS, MAX_HOSTS, ModesError, parse_entry
from supervisor.coder_reencode import (
    MAX_PNG_BYTES,
    CoderReencoder,
    ReencodeBusyError,
    ReencodeRefusedError,
    ReencodeUnavailableError,
)
from supervisor.coder_session import CoderSessions, SessionError
from supervisor.coder_smoke import (
    CoderSmokes,
    EgressAclError,
    SmokeBusyError,
    SmokeFailedError,
    SmokeUnavailableError,
)
from supervisor.disk_cleanup import (
    CleanupAction,
    CleanupBusyError,
    CleanupResult,
    DiskCleanup,
)
from supervisor.disk_usage import DiskReport, DiskUsage
from supervisor.gateway import (
    ENGINE_SERVICES,
    RETIRED_ENGINE_SERVICES,
    ContainerInfo,
    DockerGateway,
    UnknownServiceError,
    UpdateInProgressError,
    UpdateRun,
    engine_up,
)
from supervisor.update_runs import duration_seconds, step_timings

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable, Iterator

    from supervisor.config import Settings

DEFAULT_LOG_TAIL = 200
MAX_LOG_TAIL = 2000


class RestartRequest(BaseModel):
    service: str
    # `docker restart` starts a stopped container. The api's ComfyUI restart (freeing
    # what ComfyUI's own free keeps) sets this so it never undoes the owner's Stop.
    only_if_running: bool = False


class DiskCleanupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actions: list[CleanupAction] = Field(min_length=1)
    # Safe by default: a body that forgets the flag only reports.
    dry_run: bool = True


class RestartResponse(BaseModel):
    restarting: list[str]


class ServiceRequest(BaseModel):
    service: str
    # The engine switch's hold id: the one start the hold lets through (see
    # `/engine-switch/hold`). Any other engine start is refused while a switch holds.
    switch_id: str | None = None


# The api's switch ids are uuid hex; a bounded shape keeps the field from carrying
# anything else into a log line.
SWITCH_ID_RE = r"^[0-9a-f]{8,64}$"
# A hold the api forgot to release (it crashed mid-switch) lapses on its own; the api
# renews it at every stage, so this only bounds the stall after a crash.
MAX_SWITCH_HOLD_S = 3600.0


class SwitchHoldRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=SWITCH_ID_RE)
    ttl_s: float = Field(gt=0, le=MAX_SWITCH_HOLD_S)


class SwitchReleaseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=SWITCH_ID_RE)


class SwitchHoldResponse(BaseModel):
    held: bool
    id: str | None = None
    remaining_s: float = 0.0


class ServiceActionResponse(BaseModel):
    service: str
    action: str  # "start" | "stop"


class ContainerStatus(BaseModel):
    service: str
    state: str
    health: str | None
    started_at: str | None
    image: str
    health_log: str | None = None


class StatusResponse(BaseModel):
    containers: list[ContainerStatus]
    # `docker compose run` containers (an update's `run api`, the Gufo probe's). They
    # carry their service's label, so they are listed apart rather than in
    # `containers`, where one would read as the service itself.
    oneoffs: list[ContainerStatus] = []


class OneshotRunningResponse(BaseModel):
    # The kind in flight ("update", "refresh", "gufo-probe", ...), or None.
    running: str | None


class ContainerMemoryOut(BaseModel):
    service: str
    mem_bytes: int


class GpuMemOut(BaseModel):
    # iGPU unified-memory usage/ceilings (bytes); gtt_used is the model device
    # footprint the per-process RSS table can't attribute — see host_metrics.GpuMem.
    gtt_used_bytes: int
    gtt_total_bytes: int
    vram_used_bytes: int
    vram_total_bytes: int


class NetCountersOut(BaseModel):
    # Monotonic since-boot byte counters over physical interfaces; the sampler
    # turns their delta into a throughput rate for the Ops history graph.
    rx_bytes: int
    tx_bytes: int


class DiskCountersOut(BaseModel):
    # Monotonic since-boot byte counters over whole block devices; the sampler
    # turns their delta into a read/write throughput rate for Ops history.
    read_bytes: int
    write_bytes: int


class HealthFindingOut(BaseModel):
    id: str
    severity: str
    title: str
    advice: str
    evidence: list[str]


class BoxHealthResponse(BaseModel):
    findings: list[HealthFindingOut]
    # False when the kernel log was unreadable, so its rules did not run.
    log_read: bool
    log_reaches_s: float | None


class MetricsResponse(BaseModel):
    mem_total_bytes: int
    mem_available_bytes: int
    swap_total_bytes: int
    swap_free_bytes: int
    disk_total_bytes: int
    disk_free_bytes: int
    load_1m: float
    load_5m: float
    load_15m: float
    uptime_seconds: int
    gpu_busy_percent: float | None
    fan_rpm: dict[str, int] | None
    apu_power_w: float | None
    # GPU and CPU temperature in °C; None when the host exposes neither sensor.
    temps_c: dict[str, float] | None = None
    # Whole-box CPU busy 0-100 and the hardware thread count; None if unreadable.
    cpu_busy_percent: float | None = None
    cpu_threads: int | None = None
    # iGPU RAM the meter's total includes but no process shows as RSS; None off AMD.
    gpu_mem: GpuMemOut | None = None
    # Curated /proc/meminfo lines (bytes) attributing "used" to a kind; None if
    # meminfo is unreadable.
    mem_breakdown: dict[str, int] | None = None
    # Cumulative rx/tx byte counters (physical interfaces); None if unreadable.
    net: NetCountersOut | None = None
    # Cumulative read/write byte counters (whole block devices); None if unreadable.
    disk_io: DiskCountersOut | None = None
    # None when the caller asked to skip them (`containers=false`).
    containers: list[ContainerMemoryOut] | None


class ProcessMemoryOut(BaseModel):
    service: str
    pid: int
    rss_bytes: int
    command: str


class ProcessesResponse(BaseModel):
    processes: list[ProcessMemoryOut]


class UsbDeviceOut(BaseModel):
    name: str
    usb_id: str
    manufacturer: str | None
    product: str | None
    serial: str | None
    device_node: str | None
    drivers: list[str]
    is_sdr: bool
    sdr_name: str | None


class BleScanRequest(BaseModel):
    # Bounded so one call fits inside the api's proxy timeout and the tunnel's ~100 s.
    seconds: int = Field(default=15, ge=3, le=60)


class BleRingRequest(BaseModel):
    # A Tile's address as the scan reported it, colon-separated hex.
    address: str = Field(pattern=r"^[0-9A-Fa-f]{2}(:[0-9A-Fa-f]{2}){5}$")
    address_type: Literal["public", "random"] = "random"
    # Its key from the owner's Tile account, base64; only ever passed to the helper.
    auth_key: str = Field(min_length=16, max_length=128, pattern=r"^[A-Za-z0-9+/=]+$")
    volume: Literal["low", "medium", "high"] = "high"
    seconds: int = Field(default=8, ge=2, le=30)


class UsbResponse(BaseModel):
    """Every USB device sysfs reports, plus the SDR-family subset called out.

    `sysfs_readable` distinguishes "the box has no USB devices" (impossible in
    practice) from "this container cannot see /sys" — without it an empty list
    reads as a missing dongle when the real fault is the mount."""

    sysfs_readable: bool
    devices: list[UsbDeviceOut]
    sdrs: list[UsbDeviceOut]


class UpdateStartResponse(BaseModel):
    updater: str


class UpdateStatusResponse(BaseModel):
    state: str
    exit_code: int | None
    log_tail: str


class UpdateTimedStatusResponse(UpdateStatusResponse):
    # So the PWA can tell an update that finished a minute ago (show its result on
    # reopen) from last week's.
    started_at: str | None = None
    finished_at: str | None = None


class UpdateRunResponse(BaseModel):
    name: str
    state: str
    exit_code: int | None
    started_at: str | None
    finished_at: str | None
    duration_s: float | None


class UpdateRunsResponse(BaseModel):
    runs: list[UpdateRunResponse]


class UpdateStepResponse(BaseModel):
    started_at: str
    offset_s: float
    duration_s: float
    line: str


class UpdateRunLogResponse(BaseModel):
    run: UpdateRunResponse
    log_tail: str
    # Read from the WHOLE log, whatever `tail` trimmed the text to: a build's output
    # can run past the tail cap and still belongs to its step.
    steps: list[UpdateStepResponse]


def _update_run_response(run: UpdateRun) -> UpdateRunResponse:
    return UpdateRunResponse(
        name=run.name,
        state=run.state,
        exit_code=run.exit_code,
        started_at=run.started_at,
        finished_at=run.finished_at,
        duration_s=duration_seconds(run.started_at, run.finished_at),
    )


class ImageProvisionStatusResponse(UpdateStatusResponse):
    # "" the whole set, "download <id>" / "remove <id>" one opt-in model.
    target: str | None = None


class OneshotStartResponse(BaseModel):
    oneshot: str


class CoderRuntimeResponse(BaseModel):
    runsc: bool
    systemd_cgroup: bool
    reason: str | None
    # The host half (C1): the jbc INPUT rule in both families, and the slice running.
    input_rule: bool = False
    slice: bool = False


class CoderSmokeRequest(BaseModel):
    """Everything a caller may say about a smoke. The sid, the token and the model are
    re-checked at the docker boundary too; nothing else in it reaches docker."""

    model_config = ConfigDict(extra="forbid")

    sid: str = Field(pattern=r"^[a-z0-9]{11}$")
    model_token: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$")
    model: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
    variant: Literal["normal", "hostile"] = "normal"


# A sandbox id in a path: the same shape the body's `sid` must have.
CoderSid = Annotated[str, Path(pattern=r"^[a-z0-9]{11}$")]


class CoderSmokeStartResponse(BaseModel):
    sid: str


class CoderSmokeHost(BaseModel):
    runtime: str
    cgroup: str | None
    slice: dict[str, str] | None
    pids_limit: int
    # From the sandbox's report and exit code (coder_smoke.pids_limit_verdict); null
    # when the report does not say.
    pids_limit_held: bool | None = None


class CoderSmokeStatusResponse(BaseModel):
    state: str  # "starting" | "running" | "done" | "failed"
    # The sandbox's own JSON lines: untrusted data, passed through, never acted on.
    report: list[dict[str, Any]]
    report_truncated: bool
    exit_code: int | None
    host: CoderSmokeHost | None
    egress_log: list[str]
    error: str | None


class CoderSmokeDeleteResponse(BaseModel):
    sid: str
    removed: bool


class CoderListContainer(BaseModel):
    sid: str
    kind: str
    role: str
    state: str
    started_at: str | None
    build: str = ""


class CoderListNetwork(BaseModel):
    sid: str
    name: str
    subnet: str | None


class CoderListDisk(BaseModel):
    sid: str
    size_bytes: int


class CoderListResponse(BaseModel):
    containers: list[CoderListContainer]
    networks: list[CoderListNetwork]
    # None when the disk helper failed: unknown, which a reader must not take as empty.
    disks: list[CoderListDisk] | None = Field(default_factory=list)


_SECRET_PATTERN = r"^[A-Za-z0-9_-]{43}$"


class CoderSessionRequest(BaseModel):
    """`coder.create`'s whole input; every other value is fixed in supervisor code."""

    model_config = ConfigDict(extra="forbid")

    sid: str = Field(pattern=r"^[a-z0-9]{11}$")
    model_token: str = Field(pattern=_SECRET_PATTERN)
    relay_secret: str = Field(pattern=_SECRET_PATTERN)
    model: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
    # The window OpenCode compacts against: the jcode slot's cap. Defaulted for an api
    # older than this supervisor, which sends none.
    context: int = Field(
        default=CODER_DEFAULT_CONTEXT, ge=CODER_MIN_CONTEXT, le=CODER_MAX_CONTEXT
    )
    # The desktop image and its raised limits (C6b); the rest stays fixed.
    desktop: bool = False


class CoderSessionCreateResponse(BaseModel):
    sid: str
    gateway_ip: str
    sandbox_ip: str
    created: bool


class CoderSessionStopResponse(BaseModel):
    stopped: bool


class CoderSessionDeleteResponse(BaseModel):
    deleted: bool


class CoderSessionStatusResponse(BaseModel):
    sid: str
    state: Literal["running", "exited", "missing"]
    exit_code: int | None
    disk_used_bytes: int | None
    disk_size_bytes: int | None
    build_label_current: bool


class CoderBudgetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    memory_gb: int = Field(ge=MEMORY_GB_RANGE[0], le=MEMORY_GB_RANGE[1])


class CoderBudgetResponse(BaseModel):
    memory_gb: int


class CoderLimitsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_live: int = Field(ge=MAX_LIVE_RANGE[0], le=MAX_LIVE_RANGE[1])
    disk_gb: int = Field(ge=DISK_GB_RANGE[0], le=DISK_GB_RANGE[1])
    disk_total_gb: int = Field(ge=DISK_TOTAL_GB_RANGE[0], le=DISK_TOTAL_GB_RANGE[1])


class CoderLimitsResponse(BaseModel):
    max_live: int
    disk_gb: int
    disk_total_gb: int


class CoderEgressAclRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    public_ips: list[Annotated[str, Field(max_length=64)]] = Field(
        default_factory=list, max_length=8
    )
    open: bool


class CoderEgressAclResponse(BaseModel):
    public_ips: list[str]
    open: bool


class CoderEgressModeEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sid: str = Field(pattern=r"^[a-z0-9]{11}$")
    mode: Literal["off", "code", "web"]
    hosts: list[Annotated[str, Field(max_length=MAX_HOST_CHARS)]] = Field(
        default_factory=list, max_length=MAX_HOSTS
    )


class CoderEgressModesRequest(BaseModel):
    """Every session row not stopped, whole: the table replaces the last one."""

    model_config = ConfigDict(extra="forbid")

    sessions: list[CoderEgressModeEntry] = Field(max_length=MAX_MODE_ENTRIES)


class CoderEgressModesResponse(BaseModel):
    listed: int


class CoderProbeStartResponse(BaseModel):
    probe_id: str


class CoderProbeResult(BaseModel):
    ok: bool
    npm_ci_s: float | None
    build_s: float | None
    dmesg_head: str | None
    cgroup: str | None
    pids_limit_held: bool | None
    error: str | None


class CoderProbeStatusResponse(BaseModel):
    state: str  # "running" | "done" | "failed"
    runsc: CoderProbeResult | None
    runc: CoderProbeResult | None
    error: str | None


class CoderDesktopScreenshot(BaseModel):
    ok: bool
    png_valid: bool
    bytes: int | None
    width: int | None
    height: int | None


class CoderDesktopResult(BaseModel):
    # The desktop probe's own line, rebuilt by coder_desktop.parse_output: untrusted
    # sandbox text, data to read and never instructions.
    ok: bool
    chromium_version: str | None
    userns: bool | None
    chromium_sandbox: bool | None
    sandbox_error: str | None
    desktop_start_s: float | None
    tools: list[str]
    screenshot: CoderDesktopScreenshot | None
    click_ok: bool | None
    type_ok: bool | None
    vnc_loopback: bool | None
    vnc_external_refused: bool | None
    memory_peak_bytes: int | None
    error: str | None


class CoderDesktopHost(BaseModel):
    # Measured by the supervisor, not the sandbox.
    image_bytes: int | None = None
    peak_memory_bytes: int | None = None
    wall_s: float | None = None


class CoderDesktopStatusResponse(BaseModel):
    state: str  # "running" | "done" | "failed"
    result: CoderDesktopResult | None
    host: CoderDesktopHost | None
    error: str | None


class ImportStartRequest(BaseModel):
    archive: str


class RebuildRequest(BaseModel):
    service: str


# A catalog id's shape (`yue2-3b`, `ace-step-1.5-turbo`): the sync looks it up, so the
# bound only keeps anything else out of the command line and the log.
_IMAGE_MODEL_ID = r"^[a-z0-9][a-z0-9.\-]{0,63}$"


class ImageProvisionRequest(BaseModel):
    # Empty: the whole recommended set, then ComfyUI up (the Settings "Download image
    # model"). Named: only these models, installed, or removed with `remove`.
    ids: list[Annotated[str, Field(pattern=_IMAGE_MODEL_ID)]] = Field(
        default_factory=list, max_length=8
    )
    remove: bool = False


class GufoProbeRequest(BaseModel):
    """GUFO_ENGINE_PLAN G0 and G1. The job is fixed (deploy/gufo-probe-inner.sh); a
    caller says only whether to keep the ~12 GB of scratch weights it fetched, for a
    rerun, and which stage to run: g0 (stock Gufo), g1 (our patched build, G1's exit
    checks) or p4 (only G1's GPU tests and its K/V type agreement and speed checks, for
    a rerun)."""

    model_config = ConfigDict(extra="forbid")

    keep_scratch: bool = False
    stage: Literal["g0", "g1", "p4"] = "g0"


# Import archives are api-named uploads; anything else is rejected before the
# name reaches a shell command line.
IMPORT_ARCHIVE_RE = re.compile(r"^import-\d{8}-\d{6}\.jbrain\.tar$")


def create_app(
    settings: Settings,
    gateway: DockerGateway,
    *,
    watch_api: bool = True,
    disk: DiskUsage | None = None,
    cleanup: DiskCleanup | None = None,
    coder: CoderProbes | None = None,
    smokes: CoderSmokes | None = None,
    sessions: CoderSessions | None = None,
    desktop: DesktopProbes | None = None,
    reencoder: CoderReencoder | None = None,
    ble: BleScans | None = None,
    block_devices: Callable[[], BlockDevicesReport] = read_block_devices,
) -> FastAPI:
    """Build the supervisor app around an injected gateway.

    `watch_api` off is for tests: the watchdog is a background task that probes over the
    network, which a route test has no business starting. `disk` is the cached disk
    breakdown; without one `/disk` answers 503, and without `cleanup` so does
    `/disk/cleanup`, and without `coder` the `/coder/*` routes (without `smokes`,
    the C1 smoke, list and egress ACL routes; without `sessions`, the C2 session
    lifecycle routes; without `desktop`, the C6a desktop probe; without `reencoder`,
    the C6b screenshot re-encode; without `ble`, the Bluetooth scan)."""

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        # The API's recovery path cannot live in the API (see watchdog.py). The
        # supervisor
        # already holds the docker socket and is already always-up, so watching from
        # here
        # adds no externally reachable surface and no new credential.
        task = watchdog.start(gateway) if watch_api else None
        # The fragmentation check needs a day of readings to tell a scattered but
        # harmless memory from one that is pausing the GPU; one reading cannot.
        sampler = (
            asyncio.create_task(box_health.sample_forever()) if watch_api else None
        )
        if coder is not None:
            # A probe's thread dies with this process; its container would run on
            # with nobody to read or remove it.
            await asyncio.to_thread(coder.cleanup_leftovers)
        if smokes is not None:
            # Same for a smoke: its thread is gone, so its pieces are orphans.
            await asyncio.to_thread(smokes.cleanup_leftovers)
        if desktop is not None:
            # And a desktop probe: its container and its network.
            await asyncio.to_thread(desktop.cleanup_leftovers)
        if reencoder is not None:
            # A decoder whose run this process lost is only waste: removed.
            await asyncio.to_thread(reencoder.cleanup_leftovers)
        try:
            yield
        finally:
            if task is not None:
                await watchdog.stop(task)
            if sampler is not None:
                sampler.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await sampler

    app = FastAPI(title="jbrain-supervisor", lifespan=lifespan)

    expected = f"Bearer {settings.supervisor_token}".encode()

    def require_token(
        authorization: Annotated[str | None, Header()] = None,
    ) -> None:
        # compare_digest keeps the check constant-time; comparing the whole
        # header value means a wrong scheme fails the same way as a wrong token.
        provided = (authorization or "").encode()
        if not hmac.compare_digest(provided, expected):
            raise HTTPException(status_code=401, detail="Unauthorized")

    @app.exception_handler(UnknownServiceError)
    async def _unknown_service(
        request: Request, exc: UnknownServiceError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=404, content={"detail": f"Unknown service: {exc.service}"}
        )

    @app.exception_handler(SessionError)
    async def _session_error(request: Request, exc: SessionError) -> JSONResponse:
        # `code` is what the api branches on; `detail` is for the owner.
        return JSONResponse(
            status_code=exc.status, content={"detail": exc.detail, "code": exc.code}
        )

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        # Unauthenticated by design: the compose healthcheck carries no token.
        return {"status": "ok"}

    authed = APIRouter(dependencies=[Depends(require_token)])

    @authed.get("/status")
    def status() -> StatusResponse:
        def out(c: ContainerInfo) -> ContainerStatus:
            return ContainerStatus(
                service=c.service,
                state=c.state,
                health=c.health,
                started_at=c.started_at,
                image=c.image,
                health_log=c.health_log,
            )

        return StatusResponse(
            containers=[out(c) for c in gateway.list_containers()],
            oneoffs=[out(c) for c in gateway.list_oneoffs()],
        )

    @authed.get("/oneshot")
    def oneshot_running() -> OneshotRunningResponse:
        # One read for "is anything in flight", so a caller deciding whether it may
        # touch the engines does not have to know every one-shot kind there is.
        return OneshotRunningResponse(running=gateway.running_oneshot())

    # Guard + start is check-then-act: two concurrent engine starts (or a start beside
    # a one-shot's) could each see the box free and both go (a freeze). FastAPI runs
    # these sync routes on a threadpool, so a plain lock serializes every start/restart.
    engine_lock = threading.Lock()

    # The api's engine switch (FLASH_NEXT_ENGINE_PLAN F3a) holds this for its whole
    # run, so nothing else starts an engine or a one-shot under it — the Ops toggle and
    # Restart, jcode's power-on, an update, a refresh — even a caller that never asked
    # the api. In memory: a supervisor restart drops it, which ends the guard early
    # rather than wedging the box; the api's own in-process lock still refuses its own
    # routes.
    switch_hold: dict[str, float | str | None] = {"id": None, "until": 0.0}

    def _held_by() -> str | None:
        """The live hold's id, or None (none, or past its deadline). Under the lock."""
        until = switch_hold["until"]
        if switch_hold["id"] is None or not isinstance(until, float):
            return None
        if time.monotonic() >= until:
            switch_hold.update(id=None, until=0.0)
            return None
        return str(switch_hold["id"])

    def _switch_refusal(switch_id: str | None = None) -> str | None:
        held = _held_by()
        if held is not None and held != switch_id:
            return "an engine switch is in progress; try again once it has finished"
        return None

    def _refuse_while_switching() -> None:
        reason = _switch_refusal()
        if reason is not None:
            raise HTTPException(status_code=409, detail=reason)
        # Every one-shot start runs this under engine_lock, which is also where an
        # applied cleanup claims its slot: neither can begin under the other.
        if cleanup is not None and cleanup.applying:
            raise HTTPException(
                status_code=409, detail="a disk cleanup is running; try again shortly"
            )

    @authed.post("/engine-switch/hold")
    def hold_switch(body: SwitchHoldRequest) -> SwitchHoldResponse:
        """Take (or renew, with the same id) the switch hold. 409 while another switch
        holds it or any one-shot runs — the switch must not start under an update."""
        with engine_lock:
            held = _held_by()
            if held is not None and held != body.id:
                raise HTTPException(
                    status_code=409, detail="another engine switch holds it"
                )
            busy = gateway.running_oneshot()
            if held is None and busy is not None:
                raise HTTPException(
                    status_code=409, detail=f"a {busy} one-shot is running"
                )
            switch_hold.update(id=body.id, until=time.monotonic() + body.ttl_s)
            return SwitchHoldResponse(held=True, id=body.id, remaining_s=body.ttl_s)

    @authed.post("/engine-switch/release")
    def release_switch(body: SwitchReleaseRequest) -> SwitchHoldResponse:
        # Idempotent, and only the holder releases: a late release from a switch whose
        # hold lapsed must not end the next one's.
        with engine_lock:
            if _held_by() == body.id:
                switch_hold.update(id=None, until=0.0)
            return SwitchHoldResponse(held=_held_by() is not None)

    @authed.get("/engine-switch")
    def switch_state() -> SwitchHoldResponse:
        with engine_lock:
            held = _held_by()
            until = switch_hold["until"]
            remaining = until - time.monotonic() if isinstance(until, float) else 0.0
            return SwitchHoldResponse(
                held=held is not None,
                id=held,
                remaining_s=max(0.0, remaining) if held else 0.0,
            )

    def _refuse_retired(service: str) -> None:
        # The standard and Pooled engines are retired: Gufo is the only on-box engine. A
        # box can still carry one's container until its next update removes it, and no
        # route starts, restarts or rebuilds it - that would put it back beside Gufo.
        if service in RETIRED_ENGINE_SERVICES:
            raise HTTPException(
                status_code=404,
                detail=f"{service} is a retired engine; Gufo is the only on-box "
                "engine, and Ops -> Update removes what is left of this one",
            )

    def _engine_refusal(service: str, switch_id: str | None = None) -> str | None:
        """Why `service` (an engine) must not be started now, or None. Enforced HERE
        because every caller that starts an engine - the debug switch, the Ops toggle
        and Restart, jcode's power on - comes through this app. A retired engine a box
        still runs refuses it: the two together freeze the box.

        ANY one-shot refuses: an update/refresh/rebuild/provision
        is itself starting and stopping engines (or compiling one) with docker
        directly, and a start from here would race it. A held engine switch refuses
        every start but its own."""
        switching = _switch_refusal(switch_id)
        if switching is not None:
            return switching
        busy = gateway.running_oneshot()
        if busy is not None:
            return f"a {busy} one-shot is running; start {service} once it has finished"
        for c in gateway.list_containers():
            engine = c.service in (*ENGINE_SERVICES, *RETIRED_ENGINE_SERVICES)
            if engine and c.service != service and engine_up(c.state):
                return f"{c.service} is {c.state}; stop it before {service}"
        return None

    def _guard_engine_start(service: str, switch_id: str | None = None) -> None:
        reason = _engine_refusal(service, switch_id)
        if reason is not None:
            raise HTTPException(status_code=409, detail=reason)

    @authed.post("/restart", status_code=202)
    def restart(body: RestartRequest, background: BackgroundTasks) -> RestartResponse:
        # `docker restart` of a STOPPED container starts it, and a stopped engine was
        # stopped for a reason (a model switch, an owner's Stop, a held-box job), so a
        # plain restart of it - Ops "Restart all" included - is never one: 409 alone,
        # skipped in `all`. A running one passes the same guard /start does. A retired
        # engine is never restarted at all.
        known = {c.service for c in gateway.list_containers()}

        if body.service == "all":
            peers = sorted(known - {settings.self_service})
            order: list[str] = []
            with engine_lock:
                states = {c.service: c.state for c in gateway.list_containers()}
                for service in peers:
                    if service in RETIRED_ENGINE_SERVICES:
                        continue
                    if service in ENGINE_SERVICES and (
                        not engine_up(states.get(service, ""))
                        or _engine_refusal(service) is not None
                    ):
                        continue
                    gateway.restart(service)
                    order.append(service)
            if settings.self_service in known:
                # Self-restart kills this process, so it must run after the
                # response is sent — and after every peer is already bounced.
                background.add_task(gateway.restart, settings.self_service)
                order.append(settings.self_service)
            return RestartResponse(restarting=order)

        _refuse_retired(body.service)
        if body.service not in known:
            raise UnknownServiceError(body.service)
        if body.service == settings.self_service:
            background.add_task(gateway.restart, body.service)
        elif body.service in ENGINE_SERVICES:
            with engine_lock:
                state = next(
                    (
                        c.state
                        for c in gateway.list_containers()
                        if c.service == body.service
                    ),
                    "missing",
                )
                if not engine_up(state):
                    raise HTTPException(
                        status_code=409,
                        detail=f"{body.service} is {state}, not running; a restart "
                        "would start it - switch engines instead",
                    )
                _guard_engine_start(body.service)
                gateway.restart(body.service)
        else:
            if body.only_if_running:
                state = next(
                    (
                        c.state
                        for c in gateway.list_containers()
                        if c.service == body.service
                    ),
                    "missing",
                )
                if state != "running":
                    raise HTTPException(
                        status_code=409,
                        detail=f"{body.service} is {state}, not running; not restarted",
                    )
            gateway.restart(body.service)
        return RestartResponse(restarting=[body.service])

    @authed.post("/start", status_code=202)
    def start_service(body: ServiceRequest) -> ServiceActionResponse:
        # Toggle an existing-but-stopped service on (the comfyui profile service).
        # An unknown/never-created service raises UnknownServiceError -> 404.
        _refuse_retired(body.service)
        if body.service in ENGINE_SERVICES:
            with engine_lock:
                _guard_engine_start(body.service, body.switch_id)
                gateway.start(body.service)
        else:
            gateway.start(body.service)
        return ServiceActionResponse(service=body.service, action="start")

    @authed.post("/stop", status_code=202)
    def stop_service(body: ServiceRequest) -> ServiceActionResponse:
        gateway.stop(body.service)
        return ServiceActionResponse(service=body.service, action="stop")

    @authed.get("/sensors")
    def sensors() -> dict[str, list[dict[str, object]]]:
        """Every hwmon temperature and ACPI thermal zone, raw, so which sensor to trust
        can be judged from the debug API."""
        return host_metrics.read_sensor_dump()

    @authed.get("/box-health")
    def box_health_check() -> BoxHealthResponse:
        """The read-only health check (supervisor.box_health): this boot's kernel log
        and the GPU's own sensors turned into findings, for Ops and the debug API."""
        health = box_health.check()
        return BoxHealthResponse(
            findings=[
                HealthFindingOut(
                    id=f.id,
                    severity=f.severity,
                    title=f.title,
                    advice=f.advice,
                    evidence=f.evidence,
                )
                for f in health.findings
            ],
            log_read=health.log_read,
            log_reaches_s=health.log_reaches_s,
        )

    @authed.get("/metrics")
    def metrics(containers: bool = True) -> MetricsResponse:
        """`containers=false` skips the per-container memory: it asks Docker for each
        container's stats, the one slow part, and the 5 s history sampler needs it only
        every sixth reading."""
        host = host_metrics.read_host_metrics()
        return MetricsResponse(
            mem_total_bytes=host.mem_total_bytes,
            mem_available_bytes=host.mem_available_bytes,
            swap_total_bytes=host.swap_total_bytes,
            swap_free_bytes=host.swap_free_bytes,
            disk_total_bytes=host.disk_total_bytes,
            disk_free_bytes=host.disk_free_bytes,
            load_1m=host.load_1m,
            load_5m=host.load_5m,
            load_15m=host.load_15m,
            uptime_seconds=host.uptime_seconds,
            gpu_busy_percent=host.gpu_busy_percent,
            cpu_busy_percent=host.cpu_busy_percent,
            cpu_threads=host.cpu_threads,
            fan_rpm=host.fan_rpm,
            apu_power_w=host.apu_power_w,
            temps_c=host.temps_c,
            gpu_mem=(
                GpuMemOut(
                    gtt_used_bytes=host.gpu_mem.gtt_used_bytes,
                    gtt_total_bytes=host.gpu_mem.gtt_total_bytes,
                    vram_used_bytes=host.gpu_mem.vram_used_bytes,
                    vram_total_bytes=host.gpu_mem.vram_total_bytes,
                )
                if host.gpu_mem is not None
                else None
            ),
            mem_breakdown=host.mem_breakdown,
            net=(
                NetCountersOut(rx_bytes=host.net.rx_bytes, tx_bytes=host.net.tx_bytes)
                if host.net is not None
                else None
            ),
            disk_io=(
                DiskCountersOut(
                    read_bytes=host.disk_io.read_bytes,
                    write_bytes=host.disk_io.write_bytes,
                )
                if host.disk_io is not None
                else None
            ),
            containers=(
                [
                    ContainerMemoryOut(service=c.service, mem_bytes=c.mem_bytes)
                    for c in gateway.container_memory()
                ]
                if containers
                else None
            ),
        )

    @authed.post("/ble/scan")
    def ble_scan(body: BleScanRequest) -> dict[str, Any]:
        # The helper's JSON passes through as-is: it already dropped every device
        # that is not a Tile down to a count, so there is nothing left to filter here.
        if ble is None:
            raise HTTPException(status_code=503, detail="Bluetooth scan not configured")
        try:
            return ble.run(body.seconds)
        except BleScanBusyError as busy:
            raise HTTPException(status_code=409, detail=str(busy)) from busy

    @authed.post("/ble/ring")
    def ble_ring(body: BleRingRequest) -> dict[str, Any]:
        if ble is None:
            raise HTTPException(status_code=503, detail="Bluetooth not configured")
        try:
            return ble.ring(
                body.address,
                body.address_type,
                body.auth_key,
                volume=body.volume,
                seconds=body.seconds,
            )
        except BleScanBusyError as busy:
            raise HTTPException(status_code=409, detail=str(busy)) from busy

    @authed.get("/usb")
    def usb() -> UsbResponse:
        # Enumeration only — this reads sysfs, so it needs no /dev/bus/usb
        # passthrough and no privileges. Naming a device is a read; opening
        # one is not.
        found = usb_devices.scan()
        out = [
            UsbDeviceOut(
                name=d.name,
                usb_id=d.usb_id,
                manufacturer=d.manufacturer,
                product=d.product,
                serial=d.serial,
                device_node=d.device_node,
                drivers=list(d.drivers),
                is_sdr=d.is_sdr,
                sdr_name=d.sdr_name,
            )
            for d in found.devices
        ]
        return UsbResponse(
            sysfs_readable=found.sysfs_readable,
            devices=out,
            sdrs=[d for d in out if d.is_sdr],
        )

    @authed.get("/processes")
    def processes() -> ProcessesResponse:
        # Per-process RSS via `docker top` — the breakdown /metrics' per-container
        # total can't show (one container can run several heavy processes).
        return ProcessesResponse(
            processes=[
                ProcessMemoryOut(
                    service=p.service,
                    pid=p.pid,
                    rss_bytes=p.rss_bytes,
                    command=p.command,
                )
                for p in gateway.container_processes()
            ]
        )

    @authed.get("/disk")
    def disk_usage(refresh: bool = False) -> DiskReport:
        # Where the disk went: statvfs, `docker system df`, and a `du` of the project
        # tree from a read-only helper. Cached ~60 s; `?refresh=1` rebuilds it.
        if disk is None:
            raise HTTPException(status_code=503, detail="disk probe not configured")
        return disk.report(refresh=refresh)

    @authed.get("/disk/devices")
    def disk_devices() -> BlockDevicesReport:
        # Every drive the host sees, mounted or not: `/disk` only knows filesystems
        # something mounted, so an added drive never showed there. Reads sysfs, the
        # host mount table and udev's probe results; opens no device.
        return block_devices()

    @authed.post("/disk/cleanup")
    def disk_cleanup(body: DiskCleanupRequest) -> CleanupResult:
        # Frees what `/disk` reports as reclaimable, from a fixed action set; see
        # disk_cleanup.py for what each action may and may never remove.
        if cleanup is None:
            raise HTTPException(status_code=503, detail="disk cleanup not configured")
        busy_detail = "a cleanup is already running"
        if body.dry_run:
            try:
                return cleanup.run(body.actions, dry_run=True)
            except CleanupBusyError:
                raise HTTPException(status_code=409, detail=busy_detail) from None
        # Under the lock every one-shot start takes, so the check and the claim are one
        # step: an update builds and pulls images that have no container until its
        # `up`, and pruning under it is a race refused both ways (see
        # _refuse_while_switching).
        with engine_lock:
            _refuse_while_switching()
            busy = gateway.running_oneshot()
            if busy is not None:
                raise HTTPException(
                    status_code=409, detail=f"a {busy} one-shot is running"
                )
            if not cleanup.reserve_apply():
                raise HTTPException(status_code=409, detail=busy_detail)
        return cleanup.run_reserved(body.actions)

    @authed.post("/update", status_code=202)
    def start_update() -> UpdateStartResponse:
        with engine_lock:
            _refuse_while_switching()
            try:
                return UpdateStartResponse(updater=gateway.start_update())
            except UpdateInProgressError:
                raise HTTPException(
                    status_code=409, detail="update already running"
                ) from None

    @authed.get("/update/status")
    def update_status(
        tail: Annotated[int, Query(ge=1)] = 80,
    ) -> UpdateTimedStatusResponse:
        status = gateway.update_status(min(tail, MAX_LOG_TAIL))
        return UpdateTimedStatusResponse(
            state=status.state,
            exit_code=status.exit_code,
            log_tail=status.log_tail,
            started_at=status.started_at,
            finished_at=status.finished_at,
        )

    @authed.get("/update/runs")
    def update_runs(
        limit: Annotated[int, Query(ge=1, le=200)] = 20,
    ) -> UpdateRunsResponse:
        return UpdateRunsResponse(
            runs=[_update_run_response(r) for r in gateway.update_runs(limit)]
        )

    @authed.get("/update/runs/{name}/log")
    def update_run_log(
        name: Annotated[str, Path(pattern=r"^jbrain-updater-\d+$")],
        tail: Annotated[int, Query(ge=1)] = 200,
    ) -> UpdateRunLogResponse:
        found = gateway.update_run_log(name, None, timestamps=True)
        if found is None:
            raise HTTPException(status_code=404, detail="no such update run")
        run, log = found
        lines = log.splitlines()[-min(tail, MAX_LOG_TAIL) :]
        return UpdateRunLogResponse(
            run=_update_run_response(run),
            log_tail="\n".join(lines),
            steps=[
                UpdateStepResponse(
                    started_at=s.started_at,
                    offset_s=s.offset_s,
                    duration_s=s.duration_s,
                    line=s.line,
                )
                for s in step_timings(log, run.finished_at)
            ],
        )

    @authed.post("/export", status_code=202)
    def start_export() -> OneshotStartResponse:
        with engine_lock:
            _refuse_while_switching()
            try:
                return OneshotStartResponse(oneshot=gateway.start_export())
            except UpdateInProgressError:
                raise HTTPException(
                    status_code=409, detail="another one-shot is running"
                ) from None

    @authed.get("/export/status")
    def export_status(
        tail: Annotated[int, Query(ge=1)] = 80,
    ) -> UpdateStatusResponse:
        status = gateway.oneshot_status("export", min(tail, MAX_LOG_TAIL))
        return UpdateStatusResponse(
            state=status.state, exit_code=status.exit_code, log_tail=status.log_tail
        )

    @authed.post("/import", status_code=202)
    def start_import(body: ImportStartRequest) -> OneshotStartResponse:
        if not IMPORT_ARCHIVE_RE.fullmatch(body.archive):
            raise HTTPException(status_code=400, detail="bad archive name")
        with engine_lock:
            _refuse_while_switching()
            try:
                return OneshotStartResponse(oneshot=gateway.start_import(body.archive))
            except UpdateInProgressError:
                raise HTTPException(
                    status_code=409, detail="another one-shot is running"
                ) from None

    @authed.get("/import/status")
    def import_status(
        tail: Annotated[int, Query(ge=1)] = 80,
    ) -> UpdateStatusResponse:
        status = gateway.oneshot_status("import", min(tail, MAX_LOG_TAIL))
        return UpdateStatusResponse(
            state=status.state, exit_code=status.exit_code, log_tail=status.log_tail
        )

    @authed.post("/reset", status_code=202)
    def start_reset() -> OneshotStartResponse:
        with engine_lock:
            _refuse_while_switching()
            try:
                return OneshotStartResponse(oneshot=gateway.start_reset())
            except UpdateInProgressError:
                raise HTTPException(
                    status_code=409, detail="another one-shot is running"
                ) from None

    @authed.get("/reset/status")
    def reset_status(
        tail: Annotated[int, Query(ge=1)] = 80,
    ) -> UpdateStatusResponse:
        status = gateway.oneshot_status("reset", min(tail, MAX_LOG_TAIL))
        return UpdateStatusResponse(
            state=status.state, exit_code=status.exit_code, log_tail=status.log_tail
        )

    @authed.post("/provision", status_code=202)
    def start_provision() -> OneshotStartResponse:
        # The PWA "Download" action: sync local-model weights on demand (no git pull,
        # no rebuild). Shares the one-shot mutual-exclusion guard, so it 409s during
        # an update/export/import/reset rather than racing over .env and the weights.
        with engine_lock:
            _refuse_while_switching()
            try:
                return OneshotStartResponse(oneshot=gateway.start_provision())
            except UpdateInProgressError:
                raise HTTPException(
                    status_code=409, detail="another one-shot is running"
                ) from None

    @authed.get("/provision/status")
    def provision_status(
        tail: Annotated[int, Query(ge=1)] = 80,
    ) -> UpdateStatusResponse:
        status = gateway.oneshot_status("provision", min(tail, MAX_LOG_TAIL))
        return UpdateStatusResponse(
            state=status.state, exit_code=status.exit_code, log_tail=status.log_tail
        )

    @authed.post("/image-provision", status_code=202)
    def start_image_provision(
        body: ImageProvisionRequest | None = None,
    ) -> OneshotStartResponse:
        # The PWA "Download image model": the image-weight sync on demand, then
        # ComfyUI up; or one opt-in model's Download or Remove. The same one-shot guard
        # as /provision, so it 409s during an update or a download.
        req = body or ImageProvisionRequest()
        if req.remove and not req.ids:
            raise HTTPException(status_code=422, detail="remove needs the models' ids")
        with engine_lock:
            _refuse_while_switching()
            try:
                return OneshotStartResponse(
                    oneshot=gateway.start_image_provision(
                        req.ids or None, remove=req.remove
                    )
                )
            except UpdateInProgressError:
                raise HTTPException(
                    status_code=409, detail="another one-shot is running"
                ) from None

    @authed.get("/image-provision/status")
    def image_provision_status(
        tail: Annotated[int, Query(ge=1)] = 80,
    ) -> ImageProvisionStatusResponse:
        status = gateway.oneshot_status("image-provision", min(tail, MAX_LOG_TAIL))
        return ImageProvisionStatusResponse(
            state=status.state,
            exit_code=status.exit_code,
            log_tail=status.log_tail,
            target=status.target,
        )

    @authed.post("/rebuild", status_code=202)
    def start_rebuild(body: RebuildRequest) -> OneshotStartResponse:
        # Rebuild ONE service (compose build + up -d) — the PWA's per-service Rebuild
        # button, applying a code/Dockerfile change already on the box without a full
        # update. Validate against the live service set so only a real compose service
        # reaches the shell-quoted command; shares the one-shot mutual-exclusion guard.
        _refuse_retired(body.service)
        if body.service not in {c.service for c in gateway.list_containers()}:
            raise UnknownServiceError(body.service)
        with engine_lock:
            _refuse_while_switching()
            try:
                return OneshotStartResponse(oneshot=gateway.start_rebuild(body.service))
            except UpdateInProgressError:
                raise HTTPException(
                    status_code=409, detail="another one-shot is running"
                ) from None

    @authed.get("/rebuild/status")
    def rebuild_status(
        tail: Annotated[int, Query(ge=1)] = 80,
    ) -> UpdateStatusResponse:
        status = gateway.oneshot_status("rebuild", min(tail, MAX_LOG_TAIL))
        return UpdateStatusResponse(
            state=status.state, exit_code=status.exit_code, log_tail=status.log_tail
        )

    @authed.post("/refresh", status_code=202)
    def start_refresh(body: RebuildRequest) -> OneshotStartResponse:
        # Pull main and rebuild ONE service — `rebuild` never pulls and `update`
        # rebuilds the world, so iterating on one sidecar had no route between a stale
        # box and ten minutes. Takes NO ref (it resets to the tracked upstream), so a
        # token cannot choose the code it deploys, only ask for merged `main`. Same
        # live-service validation and one-shot mutual exclusion as rebuild.
        _refuse_retired(body.service)
        if body.service not in {c.service for c in gateway.list_containers()}:
            raise UnknownServiceError(body.service)
        with engine_lock:
            _refuse_while_switching()
            try:
                return OneshotStartResponse(oneshot=gateway.start_refresh(body.service))
            except UpdateInProgressError:
                raise HTTPException(
                    status_code=409, detail="another one-shot is running"
                ) from None

    @authed.get("/refresh/status")
    def refresh_status(
        tail: Annotated[int, Query(ge=1)] = 80,
    ) -> UpdateStatusResponse:
        status = gateway.oneshot_status("refresh", min(tail, MAX_LOG_TAIL))
        return UpdateStatusResponse(
            state=status.state, exit_code=status.exit_code, log_tail=status.log_tail
        )

    @authed.post("/gufo-probe", status_code=202)
    def start_gufo_probe(body: GufoProbeRequest) -> OneshotStartResponse:
        # Stock Gufo measured on the box (GUFO_ENGINE_PLAN G0): it stops the engine,
        # pulls the digest-pinned `gufo-probe` image, and puts the
        # engine back on exit. Nothing in the request reaches the script but one bit.
        with engine_lock:
            _refuse_while_switching()
            try:
                return OneshotStartResponse(
                    oneshot=gateway.start_gufo_probe(body.keep_scratch, body.stage)
                )
            except UpdateInProgressError:
                raise HTTPException(
                    status_code=409, detail="another one-shot is running"
                ) from None

    @authed.get("/gufo-probe/status")
    def gufo_probe_status(
        tail: Annotated[int, Query(ge=1)] = 400,
    ) -> UpdateStatusResponse:
        status = gateway.oneshot_status("gufo-probe", min(tail, MAX_LOG_TAIL))
        return UpdateStatusResponse(
            state=status.state, exit_code=status.exit_code, log_tail=status.log_tail
        )

    def _coder() -> CoderProbes:
        if coder is None:
            raise HTTPException(status_code=503, detail="coder probe not configured")
        return coder

    @authed.get("/coder/runtime")
    def coder_runtime() -> CoderRuntimeResponse:
        # Asked live of the daemon every time: the update installs runsc, and the
        # answer must follow it without a supervisor restart.
        check = _coder().runtime()
        host = smokes.host_check() if smokes is not None else None
        return CoderRuntimeResponse(
            runsc=check.runsc,
            systemd_cgroup=check.systemd_cgroup,
            reason=check.reason,
            input_rule=host.input_rule if host else False,
            slice=host.slice_active if host else False,
        )

    @authed.post("/coder/probe", status_code=202)
    def start_coder_probe() -> CoderProbeStartResponse:
        # No body: the probe's image, command, runtimes and limits are constants.
        probes = _coder()
        try:
            return CoderProbeStartResponse(probe_id=probes.start())
        except ProbeBusyError:
            raise HTTPException(
                status_code=409, detail="a coder probe is already running"
            ) from None
        except ProbeUnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from None

    @authed.get("/coder/probe/{probe_id}")
    def coder_probe_status(
        probe_id: Annotated[str, Path(max_length=64)],
    ) -> CoderProbeStatusResponse:
        status = _coder().status(probe_id)
        if status is None:
            raise HTTPException(status_code=404, detail="unknown probe")
        return CoderProbeStatusResponse.model_validate(status)

    def _desktop() -> DesktopProbes:
        if desktop is None:
            raise HTTPException(status_code=503, detail="desktop probe not configured")
        return desktop

    @authed.post("/coder/desktop-probe", status_code=202)
    def start_coder_desktop_probe() -> CoderProbeStartResponse:
        # No body: the image, network, runtime and limits are constants.
        probes = _desktop()
        try:
            return CoderProbeStartResponse(probe_id=probes.start())
        except DesktopProbeBusyError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        except DesktopProbeUnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from None

    @authed.get("/coder/desktop-probe/{probe_id}")
    def coder_desktop_probe_status(
        probe_id: Annotated[str, Path(max_length=64)],
    ) -> CoderDesktopStatusResponse:
        status = _desktop().status(probe_id)
        if status is None:
            raise HTTPException(status_code=404, detail="unknown probe")
        return CoderDesktopStatusResponse.model_validate(status)

    @authed.post("/coder/reencode")
    async def coder_reencode(request: Request) -> Response:
        # The body is the PNG itself, read only once a decoder slot is held and capped
        # before it is held whole; the answer is the PNG this supervisor wrote from the
        # decoder's pixels (coder_reencode.py). Busy is 503 (the api holds the call);
        # a docker failure is 502, which the api answers with text, never a hold.
        if reencoder is None:
            raise HTTPException(status_code=503, detail="re-encode not configured")
        try:
            async with reencoder.slot():
                body = bytearray()
                async for chunk in request.stream():
                    body += chunk
                    if len(body) > MAX_PNG_BYTES:
                        raise HTTPException(
                            status_code=413,
                            detail=f"screenshot over {MAX_PNG_BYTES} bytes",
                        )
                png = await reencoder.reencode(bytes(body))
        except ReencodeRefusedError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        except ReencodeBusyError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from None
        except ReencodeUnavailableError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from None
        return Response(content=png, media_type="image/png")

    def _smokes() -> CoderSmokes:
        if smokes is None:
            raise HTTPException(status_code=503, detail="coder smoke not configured")
        return smokes

    @authed.post("/coder/smoke", status_code=202)
    def start_coder_smoke(body: CoderSmokeRequest) -> CoderSmokeStartResponse:
        try:
            _smokes().start(body.sid, body.model_token, body.model, body.variant)
        except SmokeBusyError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        except SmokeUnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from None
        except SmokeFailedError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from None
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        return CoderSmokeStartResponse(sid=body.sid)

    @authed.get("/coder/smoke/{sid}")
    def coder_smoke_status(
        sid: CoderSid,
    ) -> CoderSmokeStatusResponse:
        status = _smokes().status(sid)
        if status is None:
            raise HTTPException(status_code=404, detail="unknown smoke")
        return CoderSmokeStatusResponse.model_validate(status)

    @authed.delete("/coder/smoke/{sid}")
    def delete_coder_smoke(
        sid: CoderSid,
    ) -> CoderSmokeDeleteResponse:
        try:
            removed = _smokes().delete(sid)
        except SmokeBusyError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        except SmokeFailedError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from None
        return CoderSmokeDeleteResponse(sid=sid, removed=removed)

    @authed.get("/coder/list")
    def coder_list() -> CoderListResponse:
        # A failed list must read as a failure, never as "nothing running": the api's
        # sweep deletes ledger rows on a successful empty list.
        try:
            listing = (
                sessions.listing() if sessions is not None else _smokes().listing()
            )
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(
                status_code=503, detail=f"coder list failed ({type(exc).__name__})"
            ) from None
        return CoderListResponse.model_validate(listing)

    def _sessions() -> CoderSessions:
        if sessions is None:
            raise HTTPException(status_code=503, detail="coder sessions not configured")
        return sessions

    @authed.post("/coder/session", status_code=201)
    def create_coder_session(body: CoderSessionRequest) -> CoderSessionCreateResponse:
        try:
            made = _sessions().create(
                body.sid,
                body.model_token,
                body.relay_secret,
                body.model,
                context=body.context,
                desktop=body.desktop,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        return CoderSessionCreateResponse.model_validate(made)

    @authed.post("/coder/session/{sid}/stop")
    def stop_coder_session(sid: CoderSid) -> CoderSessionStopResponse:
        return CoderSessionStopResponse(stopped=_sessions().stop(sid))

    @authed.delete("/coder/session/{sid}")
    def delete_coder_session(sid: CoderSid) -> CoderSessionDeleteResponse:
        return CoderSessionDeleteResponse(deleted=_sessions().delete(sid))

    @authed.get("/coder/session/{sid}")
    def coder_session_status(sid: CoderSid) -> CoderSessionStatusResponse:
        return CoderSessionStatusResponse.model_validate(_sessions().status(sid))

    @authed.post("/coder/budget")
    def coder_budget(body: CoderBudgetRequest) -> CoderBudgetResponse:
        _sessions().set_budget(body.memory_gb)
        return CoderBudgetResponse(memory_gb=body.memory_gb)

    @authed.post("/coder/limits")
    def coder_limits(body: CoderLimitsRequest) -> CoderLimitsResponse:
        try:
            _sessions().set_limits(body.max_live, body.disk_gb, body.disk_total_gb)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        return CoderLimitsResponse(
            max_live=body.max_live,
            disk_gb=body.disk_gb,
            disk_total_gb=body.disk_total_gb,
        )

    @authed.delete("/coder/disk/{sid}")
    def delete_coder_disk(sid: CoderSid) -> CoderSessionDeleteResponse:
        return CoderSessionDeleteResponse(deleted=_sessions().delete_disk(sid))

    @authed.post("/coder/egress_acl")
    def coder_egress_acl(body: CoderEgressAclRequest) -> CoderEgressAclResponse:
        try:
            ips = _smokes().egress_acl(body.public_ips, body.open)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        except EgressAclError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from None
        return CoderEgressAclResponse(public_ips=ips, open=body.open)

    @authed.post("/coder/egress_modes")
    def coder_egress_modes(body: CoderEgressModesRequest) -> CoderEgressModesResponse:
        """`coder.egress_modes` (C2b): each session's network mode and Code hosts,
        rendered into coder-egress's per-mode lists by gateway address."""
        try:
            sids = [entry.sid for entry in body.sessions]
            if len(set(sids)) != len(sids):
                raise ValueError("a sid is listed twice")
            table = {e.sid: parse_entry(e.mode, e.hosts) for e in body.sessions}
            listed = _smokes().modes.set_table(table)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        except ModesError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from None
        return CoderEgressModesResponse(listed=listed)

    @authed.get("/logs/{service}", response_class=PlainTextResponse)
    def logs(
        service: str,
        tail: Annotated[int, Query(ge=1)] = DEFAULT_LOG_TAIL,
    ) -> str:
        return gateway.logs(service, min(tail, MAX_LOG_TAIL))

    @authed.get("/logs/{service}/stream")
    def stream_logs(service: str) -> StreamingResponse:
        # Resolve the service before streaming so unknown names still 404.
        lines = gateway.stream_logs(service)

        def sse() -> Iterator[str]:
            for line in lines:
                yield f"data: {line}\n\n"

        # Sync iterator: starlette drives it in a threadpool, so the blocking
        # docker log follow never stalls the event loop.
        return StreamingResponse(
            sse(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    app.include_router(authed)
    return app
