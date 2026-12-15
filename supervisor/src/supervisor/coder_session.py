"""Coder session lifecycle (CODER_SESSIONS_PLAN §3 steps 2-3 and 10, C2).

The fixed commands `coder.create`, `coder.stop`, `coder.delete`, `coder.status`,
`coder.list`, `coder.set_budget`, `coder.set_limits` and `coder.delete_disk`. A
request supplies a `sid`, two secrets and a model name, each validated here and again
at the docker boundary; every image, limit, address and mount is a constant or a value
this module computed. Limits arrive only through `set_limits`, bounded by ceilings in
coder_host, and `create` refuses until they have.

Creates, removals and the budget share the smoke's create lock, so subnet and address
picks never race and the live cap and the budget are checked against what docker holds
at that moment. Nothing without the `jbrain.coder` label is ever touched: removals go
by the labeled listing, and a sid whose resources carry another kind is refused.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

from supervisor.coder_docker import HelperUnavailableError
from supervisor.coder_host import (
    CODER_BUILD_LABEL,
    CODER_DEFAULT_CONTEXT,
    CODER_DESKTOP_IMAGE,
    CODER_DISK_RESERVE_GB,
    CODER_GID,
    CODER_GW_IMAGE,
    CODER_SESSION_KIND,
    CODER_UID,
    DISK_GB_RANGE,
    DISK_TOTAL_GB_RANGE,
    MAX_LIVE_RANGE,
    MEMORY_GB_RANGE,
    MODEL_RE,
    SECRET_RE,
    LiveSession,
    SessionNet,
    gw_name,
    held_gb,
    live_sessions,
    parse_disk_list,
    parse_disk_status,
    parse_memory_max,
    pick_core_ip,
    pick_subnet,
    sandbox_name,
    session_mem_gb,
    valid_context,
    valid_sid,
)
from supervisor.coder_netmode import EgressModes
from supervisor.coder_smoke import (
    DISK_TIMEOUT_S,
    HELPER_TIMEOUT_S,
    SmokeDocker,
    SmokeUnavailableError,
    preflight,
)
from supervisor.gateway import CODER_IMAGE

if TYPE_CHECKING:
    from supervisor.coder_docker import CoderContainer, CoderNetwork
    from supervisor.coder_host import DiskStatus

log = logging.getLogger(__name__)

LOCK_TIMEOUT_S = 600.0
# A session's status is polled (the PWA, the api's sweep); its disk numbers come from a
# privileged helper container, so they are read at most this often per sid.
DISK_STATUS_TTL_S = 60.0
# An image built before the label existed; equal on both sides, so never "outdated".
UNLABELLED_BUILD = "unknown"


class SessionDocker(SmokeDocker, Protocol):
    """What the session lifecycle needs beyond the smoke's; CoderDockerOps has it."""

    def image_label(self, ref: str, key: str) -> str | None: ...

    def create_network(self, sid: str, net: SessionNet, kind: str = ...) -> None: ...

    def run_session_sandbox(
        self,
        sid: str,
        model: str,
        net: SessionNet,
        build: str,
        desktop: bool = ...,
        context: int = ...,
    ) -> None: ...


class SessionError(RuntimeError):
    """A refusal with the HTTP status and the machine-readable code the api reads."""

    def __init__(self, status: int, code: str, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.code = code
        self.detail = detail


@dataclass(frozen=True, slots=True)
class SessionLimits:
    max_live: int
    disk_gb: int
    disk_total_gb: int


def _in(value: int, bounds: tuple[int, int]) -> bool:
    return bounds[0] <= value <= bounds[1]


def _short(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {str(exc)[:300]}"


class CoderSessions:
    def __init__(
        self,
        docker: SessionDocker,
        lock: threading.Lock | None = None,
        *,
        lock_timeout_s: float = LOCK_TIMEOUT_S,
        clock: Callable[[], float] = time.monotonic,
        modes: EgressModes | None = None,
        reserved_gb: Callable[[], float] = lambda: 0.0,
    ) -> None:
        self._docker = docker
        # Memory held in the slice by something that is not a session (a desktop probe).
        self._reserved_gb = reserved_gb
        self._modes = modes or EgressModes(docker)
        self._lock = lock or threading.Lock()
        self._lock_timeout_s = lock_timeout_s
        self._limits: SessionLimits | None = None
        self._clock = clock
        self._disk_cache: dict[str, tuple[float, DiskStatus]] = {}

    # --- limits --------------------------------------------------------------------

    @property
    def limits(self) -> SessionLimits | None:
        return self._limits

    def set_limits(self, max_live: int, disk_gb: int, disk_total_gb: int) -> None:
        """Held in memory: a restarted supervisor refuses creates until the api's
        next push, rather than guess at the owner's limits."""
        if not (
            _in(max_live, MAX_LIVE_RANGE)
            and _in(disk_gb, DISK_GB_RANGE)
            and _in(disk_total_gb, DISK_TOTAL_GB_RANGE)
        ):
            raise ValueError("a limit is outside its ceiling")
        if disk_gb > disk_total_gb:
            raise ValueError("disk_gb exceeds disk_total_gb")
        self._limits = SessionLimits(max_live, disk_gb, disk_total_gb)

    # --- shared pieces ---------------------------------------------------------------

    def _locked(self) -> None:
        if not self._lock.acquire(timeout=self._lock_timeout_s):
            raise SessionError(
                503, "host", "another coder create or removal is running"
            )

    def current_build_label(self) -> dict[str, str]:
        """The build label of each local image, by the role of its container."""
        return {
            role: self._docker.image_label(ref, CODER_BUILD_LABEL) or UNLABELLED_BUILD
            for role, ref in (
                ("sandbox", CODER_IMAGE),
                ("gw", CODER_GW_IMAGE),
                ("desktop", CODER_DESKTOP_IMAGE),
            )
        }

    def _owned(self, sid: str) -> tuple[list[CoderContainer], list[CoderNetwork]]:
        """The sid's labeled containers and networks; SessionError when any of them
        is not a session's (a smoke's, or a future kind's)."""
        containers = [c for c in self._docker.list_containers() if c.sid == sid]
        networks = [n for n in self._docker.list_networks() if n.sid == sid]
        if any(x.kind != CODER_SESSION_KIND for x in [*containers, *networks]):
            raise SessionError(409, "sid", f"sid {sid} is not a coder session")
        return containers, networks

    def _remove(
        self, sid: str, containers: list[CoderContainer], networks: list[CoderNetwork]
    ) -> tuple[bool, list[str]]:
        """Sandbox, then gateway, then network, by the labeled listing only."""
        removed = False
        errors: list[str] = []
        names = {c.name for c in containers}
        for name in (sandbox_name(sid), gw_name(sid)):
            if name not in names:
                continue
            try:
                removed = self._docker.remove_container(name) or removed
            except Exception as exc:
                errors.append(f"remove {name}: {_short(exc)}")
        if networks:
            try:
                removed = self._docker.remove_network(sid) or removed
            except Exception as exc:
                errors.append(f"remove network: {_short(exc)}")
        return removed, errors

    @staticmethod
    def _live(containers: list[CoderContainer]) -> dict[str, LiveSession]:
        return live_sessions(containers)

    # --- create --------------------------------------------------------------------

    def create(
        self,
        sid: str,
        model_token: str,
        relay_secret: str,
        model: str,
        context: int = CODER_DEFAULT_CONTEXT,
        desktop: bool = False,
    ) -> dict[str, Any]:
        if not valid_sid(sid):
            raise ValueError("bad sid")
        if not SECRET_RE.fullmatch(model_token) or not SECRET_RE.fullmatch(
            relay_secret
        ):
            raise ValueError("bad secret")
        if not MODEL_RE.fullmatch(model):
            raise ValueError("bad model name")
        if not valid_context(context):
            raise ValueError("bad context")
        self._locked()
        try:
            return self._create(sid, model_token, relay_secret, model, context, desktop)
        finally:
            self._lock.release()

    def _admit(
        self,
        sid: str,
        model: str,
        limits: SessionLimits,
        mem: float | None,
        desktop: bool,
    ) -> None:
        containers, networks = self._owned(sid)
        if any(c.role == "sandbox" and c.state == "running" for c in containers):
            raise SessionError(409, "sid", f"session {sid} is already running")
        live = self._live(self._docker.list_containers())
        live.pop(sid, None)
        if len(live) >= limits.max_live:
            raise SessionError(
                409, "live_cap", f"{len(live)} coder sessions are live already"
            )
        need = session_mem_gb(desktop)
        if mem is not None and held_gb(live) + need + self._reserved_gb() > mem:
            raise SessionError(
                409,
                "live_cap",
                f"the coder memory budget ({mem:g} GB) has no room for another "
                f"session ({need:g} GB)",
            )
        others = {s.model for s in live.values() if s.model and s.model != model}
        if others:
            raise SessionError(
                409, "model", f"another live session uses {sorted(others)[0]}"
            )
        # What a crashed create or a lost session left: removed, its disk kept.
        _, errors = self._remove(sid, containers, networks)
        if errors:
            raise SessionError(500, "failed", "; ".join(errors))

    def _create(
        self,
        sid: str,
        model_token: str,
        relay_secret: str,
        model: str,
        context: int,
        desktop: bool,
    ) -> dict[str, Any]:
        limits = self._limits
        if limits is None:
            raise SessionError(503, "limits", "the coder limits were never pushed")
        try:
            host, _ = preflight(self._docker)
        except SmokeUnavailableError as exc:
            raise SessionError(503, exc.code, str(exc)) from None
        if desktop and not self._docker.image_present(CODER_DESKTOP_IMAGE):
            raise SessionError(
                503, "image", f"{CODER_DESKTOP_IMAGE} is not built; run Ops → Update"
            )
        self._admit(sid, model, limits, parse_memory_max(host.slice_props), desktop)
        self._ensure_disk(sid, limits)
        build = self.current_build_label()
        subnet = pick_subnet(self._docker.used_subnets())
        if subnet is None:
            raise SessionError(503, "host", "no free /28 left in 10.231.0.0/16")
        net = SessionNet(subnet)
        try:
            self._docker.create_network(sid, net, CODER_SESSION_KIND)
            core_ip = pick_core_ip(self._docker.core_used_ips())
            if core_ip is None:
                raise RuntimeError("no free gateway address on coder_core")
            # Its mode is listed for this address before the gateway can dial out: the
            # address may be one a stopped session's stale line still names.
            with self._modes.starting(sid, CODER_SESSION_KIND, core_ip):
                gw_ip = self._docker.run_gateway(
                    sid,
                    model_token,
                    net,
                    relay_secret=relay_secret,
                    core_ip=core_ip,
                    build=build["gw"],
                    desktop=desktop,
                )
            self._docker.run_session_sandbox(
                sid,
                model,
                net,
                build["desktop" if desktop else "sandbox"],
                desktop=desktop,
                context=context,
            )
        except Exception as exc:
            detail = f"create failed ({_short(exc)})"
            try:
                _, errors = self._remove(sid, *self._owned(sid))
            except Exception as cleanup:
                errors = [_short(cleanup)]
            if errors:
                detail += "; cleanup: " + "; ".join(errors)
            raise SessionError(500, "failed", detail) from None
        return {
            "sid": sid,
            "gateway_ip": gw_ip,
            "sandbox_ip": net.sandbox,
            "created": True,
        }

    def _ensure_disk(self, sid: str, limits: SessionLimits) -> None:
        """Make or re-mount the disk and prove its mount point is that image's: the
        sandbox is never started on anything else."""
        self._disk_cache.pop(sid, None)
        try:
            run = self._docker.host_helper(
                "disk_ensure",
                (
                    sid,
                    str(limits.disk_gb),
                    str(CODER_UID),
                    str(CODER_GID),
                    str(CODER_DISK_RESERVE_GB),
                    str(limits.disk_total_gb),
                ),
                DISK_TIMEOUT_S,
            )
        except HelperUnavailableError as exc:
            raise SessionError(503, "host", str(exc)) from None
        except Exception as exc:
            raise SessionError(
                503, "disk", f"disk step failed ({_short(exc)})"
            ) from None
        if run.exit_code == 0 and run.stdout.strip() == "ok":
            return
        reasons = {
            4: "not enough free host disk (needs the image plus a "
            f"{CODER_DISK_RESERVE_GB} GB reserve)",
            5: f"coder disks would pass their {limits.disk_total_gb} GB total",
            6: "the disk's mount point is not the mountpoint of its image",
        }
        reason = reasons.get(run.exit_code or 0, "the disk step failed")
        raise SessionError(503, "disk", f"{reason} (exit {run.exit_code})")

    # --- stop, delete ----------------------------------------------------------------

    def stop(self, sid: str) -> bool:
        """Remove sandbox, gateway and network; the disk stays. True when anything
        was there."""
        if not valid_sid(sid):
            raise ValueError("bad sid")
        self._locked()
        self._disk_cache.pop(sid, None)
        try:
            removed, errors = self._remove(sid, *self._owned(sid))
        finally:
            self._lock.release()
        if errors:
            raise SessionError(500, "failed", "; ".join(errors))
        return removed

    def delete(self, sid: str) -> bool:
        """Stop, then unmount and remove the disk image."""
        if not valid_sid(sid):
            raise ValueError("bad sid")
        self._locked()
        try:
            removed, errors = self._remove(sid, *self._owned(sid))
            if errors:
                raise SessionError(500, "failed", "; ".join(errors))
            return self._remove_disk(sid) or removed
        finally:
            self._lock.release()

    def delete_disk(self, sid: str) -> bool:
        """Remove an orphan disk: refused while any labeled container or network
        still carries the sid."""
        if not valid_sid(sid):
            raise ValueError("bad sid")
        self._locked()
        try:
            if any(c.sid == sid for c in self._docker.list_containers()) or any(
                n.sid == sid for n in self._docker.list_networks()
            ):
                raise SessionError(409, "sid", f"sid {sid} still has containers")
            return self._remove_disk(sid)
        finally:
            self._lock.release()

    def _remove_disk(self, sid: str) -> bool:
        self._disk_cache.pop(sid, None)
        try:
            run = self._docker.host_helper("disk_remove", (sid,), DISK_TIMEOUT_S)
        except Exception as exc:
            raise SessionError(
                500, "failed", f"disk removal failed ({_short(exc)})"
            ) from None
        if run.exit_code != 0:
            raise SessionError(
                500, "failed", f"disk removal failed (exit {run.exit_code})"
            )
        return run.stdout.strip() == "removed"

    # --- status, list ----------------------------------------------------------------

    def status(self, sid: str) -> dict[str, Any]:
        if not valid_sid(sid):
            raise ValueError("bad sid")
        mine = [
            c
            for c in self._docker.list_containers()
            if c.sid == sid and c.kind == CODER_SESSION_KIND
        ]
        sandbox = next((c for c in mine if c.role == "sandbox"), None)
        if sandbox is None:
            state, exit_code = "missing", None
        elif sandbox.state == "running":
            state, exit_code = "running", None
        else:
            state, exit_code = "exited", sandbox.exit_code
        build = self.current_build_label()
        # A desktop sandbox is current against the desktop image's label.
        current = all(
            build.get("desktop" if c.role == "sandbox" and c.desktop else c.role)
            == c.build
            for c in mine
        )
        disk = self._disk_status(sid)
        return {
            "sid": sid,
            "state": state,
            "exit_code": exit_code,
            "disk_used_bytes": disk.used_bytes,
            "disk_size_bytes": disk.size_bytes,
            "build_label_current": current,
        }

    def _disk_status(self, sid: str) -> DiskStatus:
        now = self._clock()
        cached = self._disk_cache.get(sid)
        if cached is not None and now - cached[0] < DISK_STATUS_TTL_S:
            return cached[1]
        try:
            run = self._docker.host_helper("disk_status", (sid,), HELPER_TIMEOUT_S)
        except Exception:
            return parse_disk_status(None, "")
        disk = parse_disk_status(run.exit_code, run.stdout)
        if run.exit_code == 0:
            self._disk_cache[sid] = (now, disk)
        return disk

    def listing(self) -> dict[str, Any]:
        """Every labeled container, network and disk image. A failed container or
        network list fails the whole: the api's sweep must never read a failure as
        "nothing there". A failed disk list is `disks: None` (unknown, never empty),
        so a broken helper cannot stall the sweep's container work."""
        containers = self._docker.list_containers()
        networks = self._docker.list_networks()
        return {
            "containers": [
                {
                    "sid": c.sid,
                    "kind": c.kind,
                    "role": c.role,
                    "state": c.state,
                    "started_at": c.started_at,
                    "build": c.build,
                }
                for c in containers
            ],
            "networks": [
                {"sid": n.sid, "name": n.name, "subnet": n.subnet} for n in networks
            ],
            "disks": self._disks(),
        }

    def _disks(self) -> list[dict[str, Any]] | None:
        try:
            run = self._docker.host_helper("disk_list", (), HELPER_TIMEOUT_S)
        except Exception:
            log.warning("coder disk list failed", exc_info=True)
            return None
        if run.exit_code != 0:
            log.warning("coder disk list failed (exit %s)", run.exit_code)
            return None
        return [
            {"sid": sid, "size_bytes": size}
            for sid, size in parse_disk_list(run.stdout)
        ]

    # --- budget --------------------------------------------------------------------

    def set_budget(self, memory_gb: int) -> None:
        """Set jbrain-coder.slice's MemoryMax; refused below what live sessions hold."""
        if not _in(memory_gb, MEMORY_GB_RANGE):
            raise ValueError("memory_gb is outside its ceiling")
        self._locked()
        try:
            live = self._live(self._docker.list_containers())
            held = held_gb(live)
            if held > memory_gb:
                raise SessionError(
                    409, "budget", f"{len(live)} live sessions hold {held:g} GB"
                )
            try:
                run = self._docker.host_helper(
                    "set_budget", (str(memory_gb),), HELPER_TIMEOUT_S
                )
            except Exception as exc:
                raise SessionError(
                    503, "host", f"budget not applied ({_short(exc)})"
                ) from None
            if run.exit_code != 0:
                raise SessionError(
                    503, "host", f"budget not applied (exit {run.exit_code})"
                )
        finally:
            self._lock.release()
