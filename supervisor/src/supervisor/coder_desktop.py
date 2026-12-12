"""The Coder desktop probe (CODER_SESSIONS_PLAN C6a).

One fixed command, `coder.desktop_probe`: run the desktop image's own probe once in a
throwaway gVisor container on a network of its own with no route out, sample the
container's memory from the host while it runs, then remove the container and the
network. Like the C0 probe it runs on a background thread and is polled; nothing from a
request reaches docker (the probe id is minted here, every other value is a constant).

It is a sandbox like a smoke's or a session's, so it starts only where they may: the
same host check (gVisor, the `-i jbc+` INPUT drop in both families, the slice active),
under the smoke's create lock, and only when the coder memory budget has room for it
beside the live sessions. Its removal takes that lock too, as a smoke's teardown does.

The probe's report is untrusted sandbox output (it ran Chromium): only its last stdout
line is parsed, against a fixed schema, its strings capped; nothing here acts on it.
"""

from __future__ import annotations

import contextlib
import json
import math
import threading
import time
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal, Protocol, cast

from docker.errors import ImageNotFound
from docker.types import LogConfig

from supervisor.coder import RuntimeCheck, check_runtime
from supervisor.coder_host import (
    CODER_SESSION_KIND,
    SESSION_MEM_GB,
    parse_memory_max,
    parse_preflight,
)
from supervisor.coder_smoke import HELPER_TIMEOUT_S
from supervisor.gateway import (
    CODER_KIND_LABEL,
    CODER_LABEL,
    CODER_PROBE_ID_RE,
    CODER_PROBE_KIND,
    CODER_SLICE,
    _read_capped,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    import docker

    from supervisor.coder_docker import CoderContainer
    from supervisor.coder_host import HostCheck
    from supervisor.gateway import HelperRun

# Built by deploy/coder-runtime.sh FROM the session image
# (deploy/Dockerfile.coder-desktop).
CODER_DESKTOP_IMAGE = "jbrain2-coder-desktop:local"
DESKTOP_PROBE_ENTRYPOINT = "/usr/local/bin/coder-desktop-probe"
# The container carries the C0 probe's kind, so the C0 startup sweep and the session
# listing (which skips that kind) already treat it as a probe; this label says which.
DESKTOP_PROBE_LABEL = "jbrain.coder.probe"
DESKTOP_PROBE_VALUE = "desktop"
# `jbcdp<8 hex>`: a `jbc` bridge name, so the host's `-i jbc+` INPUT drop (checked in
# force before every start) covers it, and never the `jbc<11 chars>` shape the reset and
# the session sweep read as a session's.
NET_PREFIX = "jbcdp"
# A session's ceiling is 6g; the desktop alone is measured well under this, and a probe
# that needs more is itself the answer.
DESKTOP_PROBE_MEM_GB = 3
DESKTOP_PROBE_MEM = f"{DESKTOP_PROBE_MEM_GB}g"
DESKTOP_PROBE_PIDS = 512
DESKTOP_PROBE_NANO_CPUS = 2_000_000_000
# Read-only root like a session; /tmp and the home directory are tmpfs (a session's
# home is its disk, which a throwaway probe does not need).
DESKTOP_PROBE_TMPFS = {
    "/tmp": "size=512m,mode=1777",
    "/home/coder": "size=256m,uid=1000,gid=1000,mode=0700",
}
PROBE_TIMEOUT_S = 6 * 60
SAMPLE_S = 1.0
MAX_KEPT = 16
LOG_CAP = 64 * 1024
STDERR_TAIL = 1024
MAX_SHORT = 200
MAX_ERROR = 1024
TOOLS = frozenset({"screenshot", "click", "drag", "scroll", "type", "key"})
MAX_SCREENSHOT_BYTES = 64 * 1024 * 1024
MAX_DIMENSION = 100_000

State = Literal["running", "done", "failed"]


@dataclass(frozen=True, slots=True)
class DesktopRun:
    """What one probe container left. `exit_code` is None when it was killed at the
    timeout; `peak_memory_bytes` is the host's highest sample (usage less inactive file
    pages, as `docker stats` shows), None when no sample was read."""

    exit_code: int | None
    stdout: bytes
    stdout_truncated: bool
    stderr_tail: str
    peak_memory_bytes: int | None
    wall_s: float


@dataclass(frozen=True, slots=True)
class DesktopHandle:
    """A started probe: its container and the network it is alone on."""

    container: Any
    network: Any


class DesktopDocker(Protocol):
    def docker_info(self) -> dict[str, Any]: ...

    def image_size(self, ref: str) -> int | None: ...

    def start_probe(self, probe_id: str) -> DesktopHandle: ...

    def watch_probe(self, handle: DesktopHandle, timeout_s: float) -> DesktopRun: ...

    def remove_probe(self, handle: DesktopHandle) -> None: ...

    def remove_leftovers(self) -> int: ...


class DesktopHost(Protocol):
    """What the smoke's and the sessions' boundary (CoderDockerOps) answers: the host
    check and the live coder containers."""

    def host_helper(
        self, script: str, args: Sequence[str], timeout_s: float
    ) -> HelperRun: ...

    def list_containers(self) -> list[CoderContainer]: ...


def net_name(probe_id: str) -> str:
    if not CODER_PROBE_ID_RE.fullmatch(probe_id):
        raise ValueError("bad probe id")
    return f"{NET_PREFIX}{probe_id[:8]}"


def _memory(stats: dict[str, Any]) -> int | None:
    mem = stats.get("memory_stats") or {}
    usage = mem.get("usage")
    if type(usage) is not int:
        return None
    inactive = (mem.get("stats") or {}).get("inactive_file")
    return usage - inactive if type(inactive) is int and inactive <= usage else usage


class DesktopProbeDocker:
    """The docker boundary for the desktop probe; every value is a constant here but
    the probe id, re-checked on use."""

    def __init__(
        self,
        client: docker.DockerClient,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._client = client
        self._clock = clock
        self._sleep = sleep

    def docker_info(self) -> dict[str, Any]:
        return cast("dict[str, Any]", self._client.info())

    def image_size(self, ref: str) -> int | None:
        try:
            size = (self._client.images.get(ref).attrs or {}).get("Size")
        except ImageNotFound:
            return None
        return size if type(size) is int else None

    def start_probe(self, probe_id: str) -> DesktopHandle:
        """The network and the container, created and started; whatever was made is
        removed again when a step fails."""
        name = net_name(probe_id)
        labels = {
            CODER_KIND_LABEL: CODER_PROBE_KIND,
            DESKTOP_PROBE_LABEL: DESKTOP_PROBE_VALUE,
        }
        # Internal: no route off the box. The probe's own address on it is what the
        # VNC check tries, and must be refused.
        network = self._client.networks.create(
            name,
            driver="bridge",
            internal=True,
            enable_ipv6=False,
            options={"com.docker.network.bridge.name": name},
            labels=labels,
        )
        container = None
        try:
            container = self._client.containers.create(
                CODER_DESKTOP_IMAGE,
                entrypoint=[DESKTOP_PROBE_ENTRYPOINT],
                command=[],
                name=f"jbrain-coder-desktop-probe-{probe_id}",
                labels={CODER_LABEL: probe_id, **labels},
                runtime="runsc",
                network=name,
                user="coder",
                read_only=True,
                tmpfs=DESKTOP_PROBE_TMPFS,
                cgroup_parent=CODER_SLICE,
                mem_limit=DESKTOP_PROBE_MEM,
                memswap_limit=DESKTOP_PROBE_MEM,
                pids_limit=DESKTOP_PROBE_PIDS,
                nano_cpus=DESKTOP_PROBE_NANO_CPUS,
                cap_drop=["ALL"],
                security_opt=["no-new-privileges"],
                log_config=LogConfig(
                    type=LogConfig.types.JSON, config={"max-size": "10m"}
                ),
            )
            container.start()
        except BaseException:
            self.remove_probe(DesktopHandle(container, network))
            raise
        return DesktopHandle(container, network)

    def remove_probe(self, handle: DesktopHandle) -> None:
        if handle.container is not None:
            with contextlib.suppress(Exception):
                handle.container.remove(force=True)
        with contextlib.suppress(Exception):
            handle.network.remove()

    def watch_probe(self, handle: DesktopHandle, timeout_s: float) -> DesktopRun:
        container = handle.container
        start = self._clock()
        peak: int | None = None
        exit_code: int | None = None
        while True:
            with contextlib.suppress(Exception):
                sample = _memory(container.stats(stream=False, one_shot=True))
                if sample is not None:
                    peak = sample if peak is None else max(peak, sample)
            container.reload()
            state = (container.attrs or {}).get("State") or {}
            if state.get("Status") in ("exited", "dead"):
                code = state.get("ExitCode")
                exit_code = code if type(code) is int else -1
                break
            if self._clock() - start >= timeout_s:
                with contextlib.suppress(Exception):
                    container.kill()
                break
            self._sleep(SAMPLE_S)
        wall = round(self._clock() - start, 2)
        stdout, truncated = _read_capped(
            container.logs(
                stdout=True, stderr=False, stream=True, follow=False, tail=4
            ),
            LOG_CAP,
        )
        stderr, _ = _read_capped(
            container.logs(
                stdout=False, stderr=True, stream=True, follow=False, tail=40
            ),
            LOG_CAP,
        )
        return DesktopRun(
            exit_code=exit_code,
            stdout=stdout,
            stdout_truncated=truncated,
            stderr_tail=stderr[-STDERR_TAIL:].decode("utf-8", errors="replace"),
            peak_memory_bytes=peak,
            wall_s=wall,
        )

    def remove_leftovers(self) -> int:
        """Every desktop probe container and network, however it was left (a
        supervisor restart mid-probe). Only this probe's label is touched."""
        selector: dict[str, str | list[str] | bool] = {
            "label": f"{DESKTOP_PROBE_LABEL}={DESKTOP_PROBE_VALUE}"
        }
        removed = 0
        for stale in self._client.containers.list(all=True, filters=selector):
            with contextlib.suppress(Exception):
                stale.remove(force=True)
                removed += 1
        for net in self._client.networks.list(filters=selector):
            with contextlib.suppress(Exception):
                net.remove()
                removed += 1
        return removed


# --- the report -----------------------------------------------------------------------


def _opt(value: Any, kind: type, cap: int | None = None) -> Any:
    if value is None:
        return None
    if not isinstance(value, kind):
        raise ValueError
    return value[:cap] if cap is not None else value


def _count(value: Any, upper: int) -> int | None:
    if value is None:
        return None
    # bool is an int subclass; a `true` where a count belongs is a malformed line.
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= upper:
        raise ValueError
    return value


def _seconds(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise ValueError
    return number


def _screenshot(raw: Any) -> dict[str, Any] | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError
    ok, valid = raw.get("ok"), raw.get("png_valid")
    if not isinstance(ok, bool) or not isinstance(valid, bool):
        raise ValueError
    return {
        "ok": ok,
        "png_valid": valid,
        "bytes": _count(raw.get("bytes"), MAX_SCREENSHOT_BYTES),
        "width": _count(raw.get("width"), MAX_DIMENSION),
        "height": _count(raw.get("height"), MAX_DIMENSION),
    }


def _tools(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        raise ValueError
    # Only names this module knows, so the answer is capped at TOOLS by construction; a
    # server that grows a tool is not a malformed line, its new name is just dropped.
    return sorted({t for t in raw if isinstance(t, str) and t in TOOLS})


def parse_output(
    stdout: bytes, truncated: bool
) -> tuple[dict[str, Any] | None, str | None]:
    """The probe's result line, rebuilt field by field, or None and why not. Never
    raises: anything malformed is a reason, not a crash."""
    if truncated:
        return None, f"probe output was over the {LOG_CAP // 1024} KiB cap"
    lines = [
        ln for ln in stdout.decode("utf-8", errors="replace").splitlines() if ln.strip()
    ]
    if not lines:
        return None, "probe printed no result line"
    try:
        raw = json.loads(lines[-1])
    except (ValueError, RecursionError):
        return None, "the probe's last line is not JSON"
    if not isinstance(raw, dict) or not isinstance(raw.get("ok"), bool):
        return None, "the probe's result line does not match its schema"
    try:
        return {
            "ok": raw["ok"],
            "chromium_version": _opt(raw.get("chromium_version"), str, MAX_SHORT),
            "userns": _opt(raw.get("userns"), bool),
            "chromium_sandbox": _opt(raw.get("chromium_sandbox"), bool),
            "sandbox_error": _opt(raw.get("sandbox_error"), str, MAX_ERROR),
            "desktop_start_s": _seconds(raw.get("desktop_start_s")),
            "tools": _tools(raw.get("tools", [])),
            "screenshot": _screenshot(raw.get("screenshot")),
            "click_ok": _opt(raw.get("click_ok"), bool),
            "type_ok": _opt(raw.get("type_ok"), bool),
            "vnc_loopback": _opt(raw.get("vnc_loopback"), bool),
            "vnc_external_refused": _opt(raw.get("vnc_external_refused"), bool),
            "memory_peak_bytes": _count(raw.get("memory_peak_bytes"), 2**48),
            "error": _opt(raw.get("error"), str, MAX_ERROR),
        }, None
    except ValueError:
        return None, "the probe's result line does not match its schema"


# --- the job --------------------------------------------------------------------------


class DesktopProbeBusyError(RuntimeError):
    """A desktop probe is already running, another coder create or removal holds the
    create lock, or the memory budget has no room for it now; the message says which."""


class DesktopProbeUnavailableError(RuntimeError):
    """gVisor, the host's jbc rule or slice, or the desktop image is missing, so the
    probe cannot run."""


@dataclass(slots=True)
class DesktopStatus:
    state: State = "running"
    result: dict[str, Any] | None = None
    host: dict[str, Any] | None = None
    error: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "result": self.result,
            "host": self.host,
            "error": self.error,
        }


def _spawn(work: Callable[[], None]) -> None:
    threading.Thread(target=work, name="coder-desktop-probe", daemon=True).start()


def _short(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {str(exc)[:200]}"


class DesktopProbes:
    """The one desktop probe that may run at a time, and the last few results."""

    def __init__(
        self,
        docker: DesktopDocker,
        *,
        host: DesktopHost,
        create_lock: threading.Lock | None = None,
        timeout_s: float = PROBE_TIMEOUT_S,
        spawn: Callable[[Callable[[], None]], None] = _spawn,
    ) -> None:
        self._docker = docker
        self._host = host
        # The smoke's: one creator of coder resources at a time, so the budget is
        # checked against what docker holds when the container starts.
        self._create_lock = create_lock or threading.Lock()
        self._timeout_s = timeout_s
        self._spawn = spawn
        # Guards the records only; never held across a docker call.
        self._lock = threading.Lock()
        self._probes: dict[str, DesktopStatus] = {}

    def reserved_gb(self) -> float:
        """What a running probe holds in the coder slice, for a session create's budget
        (the create lock covers only the probe's start, not its whole run)."""
        with self._lock:
            running = any(p.state == "running" for p in self._probes.values())
        return float(DESKTOP_PROBE_MEM_GB) if running else 0.0

    def cleanup_leftovers(self) -> int:
        """Best-effort: a failed sweep must never stop the supervisor starting."""
        try:
            return self._docker.remove_leftovers()
        except Exception:
            return 0

    def _runtime(self) -> RuntimeCheck:
        try:
            return check_runtime(self._docker.docker_info())
        except Exception as exc:
            return RuntimeCheck(
                False, False, f"docker info failed ({type(exc).__name__})"
            )

    def _host_check(self) -> HostCheck:
        """The smoke's host preflight, without the egress parts a probe with no route
        out never uses. Raises DesktopProbeUnavailableError saying why not."""
        try:
            run = self._host.host_helper("preflight", (), HELPER_TIMEOUT_S)
        except Exception as exc:
            raise DesktopProbeUnavailableError(
                f"host check failed ({_short(exc)})"
            ) from None
        host = parse_preflight(run.exit_code, run.stdout)
        if host.reason is not None:
            raise DesktopProbeUnavailableError(host.reason)
        return host

    def _admit(self, host: HostCheck) -> None:
        """Room in the coder memory budget beside the live sessions, counted the way a
        session create counts them (a session with any container running holds its
        reservation). An unset budget admits, as it does for a session."""
        budget = parse_memory_max(host.slice_props)
        if budget is None:
            return
        live = {
            c.sid
            for c in self._host.list_containers()
            if c.kind == CODER_SESSION_KIND and c.state == "running"
        }
        if len(live) * SESSION_MEM_GB + DESKTOP_PROBE_MEM_GB > budget:
            raise DesktopProbeBusyError(
                f"the coder memory budget ({budget:g} GB) has no room for the "
                f"desktop probe ({DESKTOP_PROBE_MEM_GB:g} GB) beside {len(live)} live "
                f"session(s)"
            )

    def _check(self) -> int:
        """Every precondition, in the smoke's order; the image's size."""
        check = self._runtime()
        if check.reason is not None:
            raise DesktopProbeUnavailableError(
                f"sandbox runtime missing: {check.reason}"
            )
        try:
            size = self._docker.image_size(CODER_DESKTOP_IMAGE)
        except Exception as exc:
            raise DesktopProbeUnavailableError(
                f"could not look up {CODER_DESKTOP_IMAGE} ({type(exc).__name__})"
            ) from None
        if size is None:
            raise DesktopProbeUnavailableError(
                f"{CODER_DESKTOP_IMAGE} is not built; run Ops → Update"
            )
        self._admit(self._host_check())
        return size

    def start(self) -> str:
        if not self._create_lock.acquire(blocking=False):
            raise DesktopProbeBusyError("another coder create or removal is running")
        try:
            with self._lock:
                if any(p.state == "running" for p in self._probes.values()):
                    raise DesktopProbeBusyError("a desktop probe is already running")
            size = self._check()
            probe_id = uuid.uuid4().hex
            status = DesktopStatus(host={"image_bytes": size})
            with self._lock:
                self._probes[probe_id] = status
                while len(self._probes) > MAX_KEPT:
                    self._probes.pop(next(iter(self._probes)))
            try:
                handle = self._docker.start_probe(probe_id)
            except Exception as exc:
                with self._lock:
                    status.state = "failed"
                    status.error = f"could not run ({_short(exc)})"
                return probe_id
        finally:
            self._create_lock.release()
        self._spawn(lambda: self._run(probe_id, handle))
        return probe_id

    def status(self, probe_id: str) -> dict[str, Any] | None:
        if not CODER_PROBE_ID_RE.fullmatch(probe_id):
            return None
        with self._lock:
            probe = self._probes.get(probe_id)
            return None if probe is None else probe.as_dict()

    def _run(self, probe_id: str, handle: DesktopHandle) -> None:
        result: dict[str, Any] | None = None
        host: dict[str, Any] = {}
        error: str | None = "the probe stopped unexpectedly"
        try:
            result, host, error = self._one(handle)
        finally:
            # Whatever happened above, the container goes and the record leaves
            # `running`, so a later probe is never refused as busy.
            with self._create_lock, contextlib.suppress(Exception):
                self._docker.remove_probe(handle)
            with self._lock:
                probe = self._probes.get(probe_id)
                if probe is not None:
                    probe.result = result
                    probe.host = {**(probe.host or {}), **host}
                    probe.error = error
                    probe.state = (
                        "done" if result is not None and error is None else "failed"
                    )

    def _one(
        self, handle: DesktopHandle
    ) -> tuple[dict[str, Any] | None, dict[str, Any], str | None]:
        try:
            run = self._docker.watch_probe(handle, self._timeout_s)
        except Exception as exc:
            return None, {}, f"could not run ({_short(exc)})"
        host = {"peak_memory_bytes": run.peak_memory_bytes, "wall_s": run.wall_s}
        if run.exit_code is None:
            result = None
            detail = f"did not finish within {self._timeout_s / 60:g} min; killed"
        else:
            result, why = parse_output(run.stdout, run.stdout_truncated)
            if why is None:
                return result, host, None
            detail = why if run.exit_code == 0 else f"{why} (exit {run.exit_code})"
        tail = run.stderr_tail.strip()
        if tail:
            detail += f"; stderr tail: {tail[-400:]}"
        return result, host, detail
