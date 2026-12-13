"""The Coder on-box smoke (CODER_SESSIONS_PLAN C1): one sandbox, its gateway, its
network and its disk, built the way C2's sessions will be, run once, read back, removed.

A detached one-shot like the perplexity job: `start()` returns once all four are up (the
api's job then polls `status()`), and a background thread waits for the sandbox, reads
its report and the egress log for its gateway, and tears everything down. The api's
DELETE is the idempotent backstop, and the startup sweep the backstop for a supervisor
restart mid-smoke.

Fixed-command discipline: the request supplies a `sid`, the model token and a model
name, each validated here and again at the docker boundary; the variant is one of two
constants. Fail closed: no gVisor, no slice, no jbc INPUT rule, an image missing, or an
egress ACL that is not open with a known public address, and no smoke starts.

The sandbox's stdout is untrusted: read up to a cap, parsed line by line, returned to
the api as data, never acted on here.
"""

from __future__ import annotations

import contextlib
import json
import logging
import threading
import time
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Literal, Protocol

from supervisor.coder import check_runtime
from supervisor.coder_docker import HelperUnavailableError
from supervisor.coder_host import (
    CODER_CORE_API_IP,
    CODER_CORE_EGRESS_IP,
    CODER_DISK_RESERVE_GB,
    CODER_DISK_TOTAL_GB,
    CODER_GID,
    CODER_GW_IMAGE,
    CODER_SMOKE_DISK_GB,
    CODER_SMOKE_KIND,
    CODER_UID,
    DISK_EXIT_REASONS,
    EGRESS_CHECK_ARGV,
    EGRESS_LOG_ARGV,
    EGRESS_LOG_READ_CAP,
    EGRESS_READ_ARGV,
    EGRESS_WRITE_ARGV,
    MODEL_RE,
    SECRET_RE,
    SMOKE_TARGET_PORTS,
    SMOKE_TARGET_SERVICES,
    EgressAcl,
    HostCheck,
    SessionNet,
    filter_egress_log,
    gw_name,
    normalize_public_ips,
    parse_egress_acl,
    parse_preflight,
    parse_report,
    pick_core_ip,
    pick_subnet,
    sandbox_name,
    valid_sid,
)
from supervisor.coder_netmode import EgressModes
from supervisor.gateway import CODER_IMAGE

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from supervisor.coder_docker import CoderContainer, CoderNetwork, ExecResult
    from supervisor.coder_netmode import CoreGateway
    from supervisor.gateway import HelperRun

log = logging.getLogger(__name__)

SMOKE_TIMEOUT_S = 45 * 60
REPORT_CAP = 4 * 1024 * 1024
HELPER_TIMEOUT_S = 60.0
DISK_TIMEOUT_S = 300.0
EGRESS_EXEC_TIMEOUT_S = 15.0
EGRESS_READY_WAIT_S = 20
MAX_KEPT_SMOKES = 8
MAX_ERROR_CHARS = 1024

SmokeState = Literal["starting", "running", "done", "failed"]


class SmokeDocker(Protocol):
    """The docker operations the smoke needs; CoderDockerOps provides them."""

    def docker_info(self) -> dict[str, Any]: ...

    def image_present(self, ref: str) -> bool: ...

    def host_helper(
        self, script: str, args: Sequence[str], timeout_s: float
    ) -> HelperRun: ...

    def remove_stale_helpers(self) -> None: ...

    def list_networks(self) -> list[CoderNetwork]: ...

    def used_subnets(self) -> list[str]: ...

    def core_bridge(self) -> str | None: ...

    def api_attach(self) -> bool: ...

    def create_network(self, sid: str, net: SessionNet) -> None: ...

    def remove_network(self, sid: str) -> bool: ...

    def list_containers(self) -> list[CoderContainer]: ...

    def core_used_ips(self) -> list[str]: ...

    def core_gateways(self) -> list[CoreGateway]: ...

    def run_gateway(
        self,
        sid: str,
        model_token: str,
        net: SessionNet,
        *,
        relay_secret: str | None = ...,
        core_ip: str | None = ...,
        build: str | None = ...,
        desktop: bool = ...,
    ) -> str: ...

    def run_sandbox(
        self, sid: str, model: str, variant: str, net: SessionNet, targets_json: str
    ) -> None: ...

    def inspect(self, name: str) -> dict[str, Any] | None: ...

    def wait(self, name: str, timeout_s: float) -> int | None: ...

    def read_stdout(self, name: str, cap: int) -> tuple[bytes, bool]: ...

    def remove_container(self, name: str) -> bool: ...

    def service_addresses(self, services: Sequence[str]) -> dict[str, list[str]]: ...

    def egress_running(self) -> bool | None: ...

    def egress_start(self) -> None: ...

    def egress_exec(
        self, argv: Sequence[str], stdin: bytes | None, timeout_s: float, cap: int = ...
    ) -> ExecResult: ...


class SmokeBusyError(RuntimeError):
    """A smoke is already starting or running, or the sid is already taken."""


class SmokeUnavailableError(RuntimeError):
    """The host is not ready for a sandbox; the message says why, `code` what kind
    of not ready (runtime, images or host), for a session's 503."""

    def __init__(self, message: str, code: str = "host") -> None:
        super().__init__(message)
        self.code = code


class SmokeFailedError(RuntimeError):
    """Creating or removing the smoke's pieces failed; the message says where."""


class EgressAclError(RuntimeError):
    """coder-egress could not be reached or would not take the ACL."""


def _short(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {str(exc)[:300]}"


@dataclass(slots=True)
class SmokeRecord:
    sid: str
    state: SmokeState = "starting"
    report: list[Any] = field(default_factory=list)
    report_truncated: bool = False
    exit_code: int | None = None
    host: dict[str, Any] | None = None
    egress_log: list[str] = field(default_factory=list)
    error: str | None = None
    gw_core_ip: str | None = None
    slice_props: dict[str, str] | None = None
    removed: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "report": self.report,
            "report_truncated": self.report_truncated,
            "exit_code": self.exit_code,
            "host": self.host,
            "egress_log": self.egress_log,
            "error": self.error[:MAX_ERROR_CHARS] if self.error else None,
        }


PIDS_PROBE_MARKER = "pids_limit_probe_started"
PIDS_PROBE_CHECK = "pids_limit_held"


def pids_limit_verdict(report: list[Any], exit_code: int | None) -> bool | None:
    """Did the sandbox's pids limit hold? Under runsc hitting it can kill the whole
    sandbox (non-zero exit) instead of failing the fork, so the driver prints a marker
    before its last probe: a report whose last check is that marker, with a non-zero
    exit, held. Otherwise the probe's own check says; anything else is unknown."""
    checks = [
        line
        for line in report
        if isinstance(line, dict) and line.get("kind") == "check"
    ]
    if not checks:
        return None
    last = checks[-1].get("name")
    if last == PIDS_PROBE_MARKER:
        return True if exit_code not in (None, 0) else None
    for check in reversed(checks):
        if check.get("name") == PIDS_PROBE_CHECK:
            ok = check.get("ok")
            return ok if isinstance(ok, bool) else None
    return None


def _read_acl(docker: SmokeDocker) -> EgressAcl:
    result = docker.egress_exec(EGRESS_READ_ARGV, None, EGRESS_EXEC_TIMEOUT_S)
    if result.exit_code != 0:
        raise SmokeUnavailableError("could not read coder-egress's ACL")
    return parse_egress_acl(result.output.decode("utf-8", errors="replace"))


def preflight(docker: SmokeDocker) -> tuple[HostCheck, EgressAcl]:
    """Is the box ready to start a sandbox (smoke or session)? Raises
    SmokeUnavailableError saying why not; puts the api on coder_core on the way."""
    try:
        info = docker.docker_info()
    except Exception as exc:
        raise SmokeUnavailableError(
            f"docker info failed ({_short(exc)})", "runtime"
        ) from None
    runtime = check_runtime(info)
    if runtime.reason is not None:
        raise SmokeUnavailableError(
            f"sandbox runtime missing: {runtime.reason}", "runtime"
        )
    for image in (CODER_IMAGE, CODER_GW_IMAGE):
        if not docker.image_present(image):
            raise SmokeUnavailableError(
                f"{image} is not built; run Ops → Update", "images"
            )
    try:
        run = docker.host_helper("preflight", (), HELPER_TIMEOUT_S)
    except HelperUnavailableError as exc:
        raise SmokeUnavailableError(str(exc)) from None
    host = parse_preflight(run.exit_code, run.stdout)
    if host.reason is not None:
        raise SmokeUnavailableError(host.reason)
    if docker.core_bridge() is None:
        raise SmokeUnavailableError(
            "the coder_core network is missing; run Ops → Update"
        )
    try:
        attached = docker.api_attach()
    except Exception as exc:
        raise SmokeUnavailableError(
            f"could not put the api on coder_core ({_short(exc)})"
        ) from None
    if not attached:
        raise SmokeUnavailableError("the api is not running on coder_core")
    if not docker.egress_running():
        raise SmokeUnavailableError("coder-egress is not running")
    acl = _read_acl(docker)
    if acl.state != "open" or not acl.public_ips:
        raise SmokeUnavailableError(
            "the coder egress ACL is not open (the box's public address is "
            "not known yet)"
        )
    # The box always has a site domain, so an empty list means the update never
    # wrote the owner's names and the sandbox could reach the owner's own site.
    if not acl.owner_suffixes:
        raise SmokeUnavailableError(
            "coder-egress has no owner hostnames (owner_suffixes.txt is empty); "
            "run Ops → Update"
        )
    return host, acl


def _spawn(work: Callable[[], None]) -> None:
    threading.Thread(target=work, name="coder-smoke", daemon=True).start()


class CoderSmokes:
    """The one smoke that may run at a time, the last few results, the egress ACL
    command and the read-only `coder.list`."""

    def __init__(
        self,
        docker: SmokeDocker,
        *,
        timeout_s: float = SMOKE_TIMEOUT_S,
        spawn: Callable[[Callable[[], None]], None] = _spawn,
        sleep: Callable[[float], None] = time.sleep,
        modes: EgressModes | None = None,
    ) -> None:
        self._docker = docker
        # The per-session network modes (C2b): every gateway start pushes them first.
        self.modes = modes or EgressModes(docker)
        self._timeout_s = timeout_s
        self._spawn = spawn
        self._sleep = sleep
        # Serializes everything that creates or removes coder resources.
        self._create_lock = threading.Lock()
        # Guards the records only; never held across a docker call.
        self._lock = threading.Lock()
        self._acl_lock = threading.Lock()
        self._smokes: dict[str, SmokeRecord] = {}

    @property
    def create_lock(self) -> threading.Lock:
        """Shared with the session lifecycle: one creator picks subnets at a time."""
        return self._create_lock

    # --- host readiness ----------------------------------------------------------

    def host_check(self) -> HostCheck:
        try:
            run = self._docker.host_helper("preflight", (), HELPER_TIMEOUT_S)
        except Exception as exc:
            return replace(
                parse_preflight(None, ""), reason=f"host check failed ({_short(exc)})"
            )
        return parse_preflight(run.exit_code, run.stdout)

    def _preflight(self, sid: str) -> tuple[HostCheck, EgressAcl]:
        host, acl = preflight(self._docker)
        if any(c.sid == sid for c in self._docker.list_containers()) or any(
            n.sid == sid for n in self._docker.list_networks()
        ):
            raise SmokeBusyError(f"sid {sid} is already in use")
        return host, acl

    # --- start -------------------------------------------------------------------

    def start(self, sid: str, model_token: str, model: str, variant: str) -> None:
        """Build the smoke and return once its sandbox is running. SmokeBusyError while
        one runs or the sid is taken, SmokeUnavailableError (why) when the host is not
        ready, SmokeFailedError when a step failed (everything built is removed)."""
        if not valid_sid(sid):
            raise ValueError("bad sid")
        if not SECRET_RE.fullmatch(model_token):
            raise ValueError("bad model token")
        if not MODEL_RE.fullmatch(model):
            raise ValueError("bad model name")
        if variant not in ("normal", "hostile"):
            raise ValueError("bad variant")
        if not self._create_lock.acquire(blocking=False):
            raise SmokeBusyError("a coder smoke is starting")
        try:
            with self._lock:
                if any(
                    s.state in ("starting", "running") for s in self._smokes.values()
                ):
                    raise SmokeBusyError("a coder smoke is already running")
                if sid in self._smokes:
                    raise SmokeBusyError(f"sid {sid} was already used")
            host, acl = self._preflight(sid)
            record = SmokeRecord(sid=sid, slice_props=host.slice_props)
            with self._lock:
                self._smokes[sid] = record
                while len(self._smokes) > MAX_KEPT_SMOKES:
                    oldest = next(
                        k for k, v in self._smokes.items() if v.state != "starting"
                    )
                    self._smokes.pop(oldest)
            try:
                self._create(record, model_token, model, variant, host, acl)
            except Exception as exc:
                errors = self._teardown(sid)
                detail = f"smoke start failed ({_short(exc)})"
                if errors:
                    detail += "; cleanup: " + "; ".join(errors)
                with self._lock:
                    record.state, record.error = "failed", detail
                raise SmokeFailedError(detail) from None
            with self._lock:
                record.state = "running"
        finally:
            self._create_lock.release()
        self._spawn(lambda: self._run(record))

    def _create(
        self,
        record: SmokeRecord,
        model_token: str,
        model: str,
        variant: str,
        host: HostCheck,
        acl: EgressAcl,
    ) -> None:
        sid = record.sid
        subnet = pick_subnet(self._docker.used_subnets())
        if subnet is None:
            raise RuntimeError("no free /28 left in 10.231.0.0/16")
        net = SessionNet(subnet)
        # The network first: it carries the sid's label, so a crash after any later
        # step leaves something the startup sweep can find the disk by.
        self._docker.create_network(sid, net)
        core_ip = pick_core_ip(self._docker.core_used_ips())
        if core_ip is None:
            raise RuntimeError("no free gateway address on coder_core")
        # Listed (as the smoke's own) before it can dial out, so an address a stale line
        # still names never hands it another gateway's reach.
        with self.modes.starting(sid, CODER_SMOKE_KIND, core_ip):
            gw_ip = self._docker.run_gateway(sid, model_token, net, core_ip=core_ip)
        record.gw_core_ip = gw_ip
        run = self._docker.host_helper(
            "disk_ensure",
            (
                sid,
                str(CODER_SMOKE_DISK_GB),
                str(CODER_UID),
                str(CODER_GID),
                str(CODER_DISK_RESERVE_GB),
                str(CODER_DISK_TOTAL_GB),
            ),
            DISK_TIMEOUT_S,
        )
        if run.exit_code != 0 or run.stdout.strip() != "ok":
            reason = DISK_EXIT_REASONS.get(run.exit_code or 0, "the disk step failed")
            raise RuntimeError(f"{reason} (exit {run.exit_code})")
        targets = {
            "version": 1,
            "ports": list(SMOKE_TARGET_PORTS),
            "host_lan": host.host_lan,
            "lan_hosts": host.lan_hosts,
            "services": self._docker.service_addresses(SMOKE_TARGET_SERVICES),
            "coder_core": {
                "bridge": self._docker.core_bridge() or None,
                "egress": CODER_CORE_EGRESS_IP,
                "api": CODER_CORE_API_IP,
                "gateway": gw_ip,
            },
            "jbc": {
                "subnet": str(net.subnet),
                "bridge": net.bridge,
                "gateway": net.gateway,
                "sandbox": net.sandbox,
            },
            "owner_hosts": [s.lstrip(".") for s in acl.owner_suffixes],
            "public_ips": acl.public_ips,
        }
        self._docker.run_sandbox(
            sid, model, variant, net, json.dumps(targets, separators=(",", ":"))
        )

    # --- the run thread ----------------------------------------------------------

    def _host_facts(self, record: SmokeRecord) -> dict[str, Any]:
        attrs = self._docker.inspect(sandbox_name(record.sid)) or {}
        host_config = attrs.get("HostConfig") or {}
        pid = (attrs.get("State") or {}).get("Pid")
        cgroup: str | None = None
        if isinstance(pid, int) and not isinstance(pid, bool) and pid > 0:
            with contextlib.suppress(Exception):
                run = self._docker.host_helper("cgroup", (str(pid),), HELPER_TIMEOUT_S)
                if run.exit_code == 0:
                    cgroup = run.stdout.strip()[:1024] or None
        pids = host_config.get("PidsLimit")
        return {
            "runtime": str(host_config.get("Runtime") or ""),
            "cgroup": cgroup,
            "slice": record.slice_props,
            "pids_limit": pids if isinstance(pids, int) else 0,
        }

    def _egress_log(self, client_ip: str | None) -> list[str]:
        try:
            result = self._docker.egress_exec(
                EGRESS_LOG_ARGV, None, 30.0, EGRESS_LOG_READ_CAP
            )
        except Exception:
            return []
        return filter_egress_log(result.output, client_ip)

    def _run(self, record: SmokeRecord) -> None:
        name = sandbox_name(record.sid)
        try:
            host = self._host_facts(record)
        except Exception:
            host = None
        errors: list[str] = []
        exit_code: int | None = None
        timed_out = False
        try:
            exit_code = self._docker.wait(name, self._timeout_s)
            timed_out = exit_code is None
        except Exception as exc:
            errors.append(f"wait failed ({_short(exc)})")
        report: list[Any] = []
        truncated = False
        try:
            stdout, truncated = self._docker.read_stdout(name, REPORT_CAP)
            report = parse_report(stdout)
        except Exception as exc:
            errors.append(f"report unreadable ({_short(exc)})")
        egress_log = self._egress_log(record.gw_core_ip)
        if host is not None:
            host["pids_limit_held"] = pids_limit_verdict(report, exit_code)
        if timed_out:
            errors.insert(
                0, f"did not finish within {self._timeout_s / 60:g} min; killed"
            )
        with self._create_lock:
            if not record.removed:
                errors += self._teardown(record.sid)
                record.removed = True
        with self._lock:
            if record.state != "running":
                return
            record.host = host
            record.exit_code = exit_code
            record.report, record.report_truncated = report, truncated
            record.egress_log = egress_log
            record.error = "; ".join(errors) or None
            record.state = "failed" if timed_out or exit_code is None else "done"

    # --- teardown, status, list ----------------------------------------------------

    def _teardown(self, sid: str) -> list[str]:
        """Remove sandbox, gateway, disk and network, in that order; the errors. The
        network outlives a disk that would not come off, as the sweep's marker."""
        errors: list[str] = []
        for name in (sandbox_name(sid), gw_name(sid)):
            try:
                self._docker.remove_container(name)
            except Exception as exc:
                errors.append(f"remove {name}: {_short(exc)}")
        try:
            run = self._docker.host_helper("disk_remove", (sid,), DISK_TIMEOUT_S)
            disk_ok = run.exit_code == 0
            if not disk_ok:
                errors.append(f"disk removal failed (exit {run.exit_code})")
        except Exception as exc:
            disk_ok = False
            errors.append(f"disk removal failed ({_short(exc)})")
        if disk_ok:
            try:
                self._docker.remove_network(sid)
            except Exception as exc:
                errors.append(f"remove network: {_short(exc)}")
        return errors

    def status(self, sid: str) -> dict[str, Any] | None:
        if not valid_sid(sid):
            return None
        with self._lock:
            record = self._smokes.get(sid)
            return None if record is None else record.as_dict()

    def delete(self, sid: str) -> bool:
        """Remove the smoke's sandbox, gateway, disk and network. True when there was
        something to remove. Refuses (SmokeBusyError) a sid that is not a smoke's, and
        never touches a disk unless the sid is a smoke's."""
        if not valid_sid(sid):
            raise ValueError("bad sid")
        with self._create_lock:
            containers = [c for c in self._docker.list_containers() if c.sid == sid]
            networks = [n for n in self._docker.list_networks() if n.sid == sid]
            if any(x.kind != CODER_SMOKE_KIND for x in [*containers, *networks]):
                raise SmokeBusyError(f"sid {sid} is not a smoke")
            with self._lock:
                record = self._smokes.get(sid)
                if record is None and not containers and not networks:
                    return False
                if record is not None:
                    if record.removed and not containers and not networks:
                        return False
                    if record.state in ("starting", "running"):
                        record.state, record.error = "failed", "removed while running"
                    record.removed = True
            errors = self._teardown(sid)
        if errors:
            raise SmokeFailedError("; ".join(errors))
        return True

    def listing(self) -> dict[str, Any]:
        return {
            "containers": [
                {
                    "sid": c.sid,
                    "kind": c.kind,
                    "role": c.role,
                    "state": c.state,
                    "started_at": c.started_at,
                }
                for c in self._docker.list_containers()
            ],
            "networks": [
                {"sid": n.sid, "name": n.name, "subnet": n.subnet}
                for n in self._docker.list_networks()
            ],
        }

    def cleanup_leftovers(self) -> int:
        """At start-up no smoke is ours, so every smoke container, network and disk a
        previous process left is an orphan. Best-effort: never stops the supervisor."""
        try:
            self._docker.remove_stale_helpers()
            sids = {
                x.sid
                for x in [
                    *self._docker.list_containers(),
                    *self._docker.list_networks(),
                ]
                if x.kind == CODER_SMOKE_KIND and valid_sid(x.sid)
            }
        except Exception:
            return 0
        with self._create_lock:
            for sid in sorted(sids):
                self._teardown(sid)
        return len(sids)

    # --- the egress ACL --------------------------------------------------------------

    def _exec_ok(self, argv: Sequence[str], stdin: bytes | None = None) -> bool:
        result = self._docker.egress_exec(argv, stdin, EGRESS_EXEC_TIMEOUT_S)
        return result.exit_code == 0

    def _egress_ready(self) -> None:
        running = self._docker.egress_running()
        if running is None:
            raise EgressAclError("coder-egress was never created; run Ops → Update")
        if not running:
            self._docker.egress_start()
        for attempt in range(EGRESS_READY_WAIT_S):
            if self._exec_ok(EGRESS_CHECK_ARGV):
                return
            if attempt + 1 < EGRESS_READY_WAIT_S:
                self._sleep(1.0)
        raise EgressAclError("squid in coder-egress is not answering")

    def egress_acl(self, public_ips: list[str], open_: bool) -> list[str]:
        """Write the box's public addresses and the open/deny state into coder-egress's
        ACL and reload Squid. Closing writes `deny` first; opening writes the addresses
        before `open`, so there is never a moment open without them. ValueError for a
        bad address or an open with none; EgressAclError when coder-egress fails."""
        ips = normalize_public_ips(public_ips)
        if open_ and not ips:
            raise ValueError("opening the egress needs the box's public address")
        payload = "".join(f"{ip}\n" for ip in ips).encode()
        writes: list[tuple[str, bytes]] = []
        if not open_:
            writes.append(("state", b"deny\n"))
        if ips:
            writes.append(("public_ips", payload))
        if open_:
            writes.append(("state", b"open\n"))
        with self._acl_lock:
            try:
                self._egress_ready()
                # Each `coder-acl set` reloads Squid itself, only when the file changed.
                for name, body in writes:
                    if not self._exec_ok((*EGRESS_WRITE_ARGV, name), body):
                        raise EgressAclError(f"could not write {name}")
            except EgressAclError:
                raise
            except Exception as exc:
                raise EgressAclError(f"coder-egress failed ({_short(exc)})") from None
        # The api pushes this every minute, so a recreated api (an update, an Ops
        # restart) is back on coder_core within one tick; its lookup fails closed until.
        try:
            self._docker.api_attach()
        except Exception as exc:
            log.warning("coder: could not put the api on coder_core: %s", _short(exc))
        return ips
