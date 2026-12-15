"""The docker boundary for Coder sandboxes (CODER_SESSIONS_PLAN §3, C1's smoke slice).

Beside gateway.py, the only module that touches the docker SDK, and for the same
reason: a fixed command surface the HTTP layer cannot grow into a passthrough. Every
image, runtime, limit, label, address and command line is a constant from coder_host;
every method re-checks the `sid` it is given, so this boundary stays fixed even if a new
caller forgets. The model token reaches only the gateway's environment and the model
name only the sandbox's; neither ever reaches a command line.

Host-touching steps run in a privileged helper (`--pid=host`, `nsenter -t 1`) from the
image deploy/host-helpers.sh pins by digest, never pulled from here: the update pulls
it, and a missing one fails closed.
"""

from __future__ import annotations

import contextlib
import ipaddress
import socket
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, cast

from docker.errors import APIError, ImageNotFound, NotFound
from docker.types import IPAMConfig, IPAMPool, LogConfig, Mount

from supervisor.coder_host import (
    CODER_ALLOW_SUID_FLAG,
    CODER_API_SERVICE,
    CODER_API_URL,
    CODER_BUILD_LABEL,
    CODER_CORE,
    CODER_CORE_API_IP,
    CODER_CORE_GW_RANGE,
    CODER_CORE_SUBNET,
    CODER_DEFAULT_CONTEXT,
    CODER_DESKTOP_IMAGE,
    CODER_DESKTOP_LABEL,
    CODER_DESKTOP_SANDBOX_MEM,
    CODER_DESKTOP_SANDBOX_NANO_CPUS,
    CODER_EGRESS_SERVICE,
    CODER_GW_IMAGE,
    CODER_GW_MEM,
    CODER_GW_NANO_CPUS,
    CODER_GW_PIDS,
    CODER_HOME,
    CODER_LOG_OPTS,
    CODER_MODEL_LABEL,
    CODER_RELAY_ENTRYPOINT,
    CODER_ROLE_LABEL,
    CODER_ROOT_OVERLAY_FLAG,
    CODER_SANDBOX_ENTRYPOINT,
    CODER_SANDBOX_MEM,
    CODER_SANDBOX_NANO_CPUS,
    CODER_SANDBOX_PIDS,
    CODER_SESSION_KIND,
    CODER_SMOKE_KIND,
    CODER_SYSTEM_CAPS,
    CODER_USER,
    CODER_WORK_MOUNT,
    EGRESS_ACL_FILES,
    EGRESS_CHECK_ARGV,
    EGRESS_LOG_ARGV,
    EGRESS_READ_ARGV,
    EGRESS_RECONFIGURE_ARGV,
    EGRESS_WRITE_ARGV,
    HOST_SCRIPTS,
    MODEL_RE,
    SECRET_RE,
    SID_RE,
    SessionNet,
    coder_labels,
    disk_mount,
    gw_name,
    net_name,
    require_sid,
    sandbox_name,
    valid_context,
)
from supervisor.coder_netmode import CoreGateway
from supervisor.gateway import (
    CODER_IMAGE,
    CODER_KIND_LABEL,
    CODER_LABEL,
    CODER_PROBE_KIND,
    CODER_SLICE,
    COMPOSE_ONEOFF_LABEL,
    COMPOSE_PROJECT_LABEL,
    COMPOSE_SERVICE_LABEL,
    HelperRun,
    _read_capped,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    import docker
    from docker.models.containers import Container

# deploy/host-helpers.sh's HELPER_IMAGE, the same digest (a test holds them equal).
HELPER_IMAGE = (
    "docker:29.10.1-cli@sha256:"
    "4e60c31615e83523afbb59773b25d055c0da9edcd5f80a4c6a6eebad49de1a25"
)
HELPER_LABEL = "jbrain.coder.helper"
HELPER_OUTPUT_CAP = 256 * 1024
NSENTER = ("nsenter", "-t", "1", "-m", "-u", "-i", "-n", "-p")
_NEVER_STARTED = "0001-01-01T00:00:00Z"
# What the sandbox reaches without the gateway's proxy: the gateway itself and loopback.
NO_PROXY = "gw,localhost,127.0.0.1,::1"


class HelperUnavailableError(RuntimeError):
    """The pinned helper image is not on the box (Ops → Update pulls it)."""


@dataclass(frozen=True, slots=True)
class CoderContainer:
    name: str
    sid: str
    kind: str
    role: str
    state: str
    started_at: str | None
    build: str = ""
    model: str = ""
    exit_code: int | None = None
    desktop: bool = False


@dataclass(frozen=True, slots=True)
class CoderNetwork:
    name: str
    sid: str
    kind: str
    subnet: str | None


@dataclass(frozen=True, slots=True)
class ExecResult:
    exit_code: int | None
    output: bytes
    truncated: bool


def _helper_arg_ok(arg: str) -> bool:
    # A sid, or a number this code computed (a size, a uid, a pid docker reported).
    return SID_RE.fullmatch(arg) is not None or (arg.isdigit() and len(arg) <= 12)


def _egress_argv_ok(argv: Sequence[str]) -> bool:
    argv = tuple(argv)
    if argv in (EGRESS_READ_ARGV, EGRESS_RECONFIGURE_ARGV, EGRESS_CHECK_ARGV):
        return True
    if argv == EGRESS_LOG_ARGV:
        return True
    return argv[:-1] == EGRESS_WRITE_ARGV and argv[-1:] in [
        (f,) for f in EGRESS_ACL_FILES
    ]


def _demux(raw: bytes) -> bytes:
    """Docker's multiplexed exec stream (8-byte frame headers) to the payload bytes."""
    out = bytearray()
    pos = 0
    while pos + 8 <= len(raw):
        size = int.from_bytes(raw[pos + 4 : pos + 8], "big")
        out += raw[pos + 8 : pos + 8 + size]
        pos += 8 + size
    return bytes(out)


def _first_subnet(attrs: dict[str, Any]) -> str | None:
    configs = (attrs.get("IPAM") or {}).get("Config") or []
    for config in configs:
        subnet = (config or {}).get("Subnet")
        if isinstance(subnet, str):
            return subnet
    return None


class CoderDockerOps:
    """Docker operations for Coder sandboxes, scoped by the `jbrain.coder` label."""

    def __init__(self, client: docker.DockerClient, project: str) -> None:
        self._client = client
        self._project = project
        self.core_network = f"{project}_{CODER_CORE}"

    # --- images and the daemon -------------------------------------------------

    def docker_info(self) -> dict[str, Any]:
        return cast("dict[str, Any]", self._client.info())

    def system_writable(self) -> bool:
        """Whether runsc is registered to honor set-uid with a capped root layer, which
        is what lets a session's `sudo apt-get` work without its writes reaching the
        host unbounded. Any doubt reads as no: the session keeps a read-only root."""
        try:
            runtimes = self.docker_info().get("Runtimes")
        except Exception:  # a daemon hiccup must not fail the start
            return False
        runsc = runtimes.get("runsc") if isinstance(runtimes, dict) else None
        args = runsc.get("runtimeArgs") if isinstance(runsc, dict) else None
        if not isinstance(args, list):
            return False
        return CODER_ALLOW_SUID_FLAG in args and CODER_ROOT_OVERLAY_FLAG in args

    def image_present(self, ref: str) -> bool:
        try:
            self._client.images.get(ref)
        except ImageNotFound:
            return False
        return True

    def image_label(self, ref: str, key: str) -> str | None:
        """A label of a local image; None when the image or the label is missing."""
        try:
            image = self._client.images.get(ref)
        except ImageNotFound:
            return None
        value = (image.labels or {}).get(key)
        return value if isinstance(value, str) else None

    # --- the privileged host helper ----------------------------------------------

    def host_helper(
        self, script: str, args: Sequence[str], timeout_s: float
    ) -> HelperRun:
        """Run one of HOST_SCRIPTS in the host's namespaces with the host's binaries.
        Created then started inside the try, and removed explicitly, so a helper whose
        start or wait fails is still removed and its output is still there to read."""
        text = HOST_SCRIPTS.get(script)
        if text is None:
            raise ValueError(f"not a host script: {script!r}")
        if not all(_helper_arg_ok(a) for a in args):
            raise ValueError("bad helper argument")
        if not self.image_present(HELPER_IMAGE):
            raise HelperUnavailableError(
                "the pinned helper image is missing; run Ops → Update"
            )
        container = self._client.containers.create(
            HELPER_IMAGE,
            entrypoint=[],
            command=[*NSENTER, "sh", "-c", text, "--", *args],
            name=f"jbrain-coder-helper-{time.time_ns()}",
            labels={HELPER_LABEL: script},
            privileged=True,
            pid_mode="host",
            network_mode="none",
            log_config=LogConfig(type=LogConfig.types.JSON, config={"max-size": "1m"}),
        )
        try:
            container.start()
            try:
                result = cast("dict[str, Any]", container.wait(timeout=timeout_s))
                exit_code: int | None = int(result.get("StatusCode", -1))
            except Exception:
                exit_code = None
                with contextlib.suppress(Exception):
                    container.kill()
            out, _ = _read_capped(
                container.logs(stdout=True, stderr=False, stream=True, follow=False),
                HELPER_OUTPUT_CAP,
            )
            err, _ = _read_capped(
                container.logs(stdout=False, stderr=True, stream=True, follow=False),
                4096,
            )
            return HelperRun(
                exit_code=exit_code,
                stdout=out.decode("utf-8", errors="replace"),
                stderr=err.decode("utf-8", errors="replace"),
            )
        finally:
            with contextlib.suppress(Exception):
                container.remove(force=True)

    def remove_stale_helpers(self) -> None:
        """A supervisor that died mid-helper leaves one behind; best-effort."""
        with contextlib.suppress(Exception):
            for stale in self._client.containers.list(
                all=True, filters={"label": HELPER_LABEL}
            ):
                with contextlib.suppress(Exception):
                    stale.remove(force=True)

    # --- networks --------------------------------------------------------------

    def list_networks(self) -> list[CoderNetwork]:
        out: list[CoderNetwork] = []
        for net in self._client.networks.list(filters={"label": CODER_LABEL}):
            attrs = net.attrs or {}
            labels = attrs.get("Labels") or {}
            out.append(
                CoderNetwork(
                    name=str(attrs.get("Name", "")),
                    sid=str(labels.get(CODER_LABEL, "")),
                    kind=str(labels.get(CODER_KIND_LABEL, "")),
                    subnet=_first_subnet(attrs),
                )
            )
        return out

    def used_subnets(self) -> list[str]:
        """Every subnet any docker network holds, labeled or not."""
        subnets: list[str] = []
        for net in self._client.networks.list():
            for config in ((net.attrs or {}).get("IPAM") or {}).get("Config") or []:
                subnet = (config or {}).get("Subnet")
                if isinstance(subnet, str):
                    subnets.append(subnet)
        return subnets

    def core_bridge(self) -> str | None:
        """The coder_core bridge's own address, or None when the network is missing."""
        try:
            net = self._client.networks.get(self.core_network)
        except NotFound:
            return None
        for config in ((net.attrs or {}).get("IPAM") or {}).get("Config") or []:
            gateway = (config or {}).get("Gateway")
            if isinstance(gateway, str):
                return gateway
        return ""

    def core_used_ips(self) -> list[str]:
        """Every address an endpoint holds on coder_core (CIDR form, as docker says)."""
        net = self._client.networks.get(self.core_network)
        containers = (net.attrs or {}).get("Containers") or {}
        return [
            str(c.get("IPv4Address"))
            for c in containers.values()
            if isinstance(c, dict) and c.get("IPv4Address")
        ]

    def core_gateways(self) -> list[CoreGateway]:
        """Every labeled gateway with an address on coder_core now, by sid and kind:
        what the egress mode lines are rebuilt from (an exited one holds no address)."""
        out: list[CoreGateway] = []
        for c in self._client.containers.list(all=True, filters={"label": CODER_LABEL}):
            labels = c.labels or {}
            if labels.get(CODER_ROLE_LABEL) != "gw":
                continue
            networks = ((c.attrs or {}).get("NetworkSettings") or {}).get(
                "Networks"
            ) or {}
            ip = (networks.get(self.core_network) or {}).get("IPAddress")
            if isinstance(ip, str) and ip:
                out.append(
                    CoreGateway(
                        sid=str(labels.get(CODER_LABEL, "")),
                        kind=str(labels.get(CODER_KIND_LABEL, "")),
                        ip=ip,
                    )
                )
        return out

    def create_network(
        self, sid: str, net: SessionNet, kind: str = CODER_SMOKE_KIND
    ) -> None:
        """`jbc<sid>`: internal, no IPv6, its bridge interface named after it so the
        host's `-i jbc+` INPUT rule covers it, on its own /28."""
        name = net_name(sid)
        self._client.networks.create(
            name,
            driver="bridge",
            internal=True,
            enable_ipv6=False,
            options={"com.docker.network.bridge.name": name},
            ipam=IPAMConfig(
                pool_configs=[IPAMPool(subnet=str(net.subnet), gateway=net.bridge)]
            ),
            labels=coder_labels(sid, "net", kind),
        )

    def remove_network(self, sid: str) -> bool:
        """True when it was there and is gone; False when there was none."""
        try:
            net = self._client.networks.get(net_name(sid))
        except NotFound:
            return False
        net.remove()
        return True

    # --- containers ------------------------------------------------------------

    def list_containers(self) -> list[CoderContainer]:
        """Every `jbrain.coder` container but the C0 probe's."""
        out: list[CoderContainer] = []
        for c in self._client.containers.list(all=True, filters={"label": CODER_LABEL}):
            labels = c.labels or {}
            kind = str(labels.get(CODER_KIND_LABEL, ""))
            if kind == CODER_PROBE_KIND:
                continue
            state = (c.attrs or {}).get("State") or {}
            started = state.get("StartedAt")
            exit_code = state.get("ExitCode")
            out.append(
                CoderContainer(
                    name=c.name or "",
                    sid=str(labels.get(CODER_LABEL, "")),
                    kind=kind,
                    role=str(labels.get(CODER_ROLE_LABEL, "")),
                    state=str(state.get("Status", "unknown")),
                    started_at=None if started in (None, _NEVER_STARTED) else started,
                    build=str(labels.get(CODER_BUILD_LABEL, "")),
                    model=str(labels.get(CODER_MODEL_LABEL, "")),
                    exit_code=exit_code if type(exit_code) is int else None,
                    desktop=labels.get(CODER_DESKTOP_LABEL) == "1",
                )
            )
        return out

    def _common(
        self, sid: str, role: str, kind: str, build: str | None
    ) -> dict[str, Any]:
        return {
            "labels": coder_labels(sid, role, kind, build),
            "cap_drop": ["ALL"],
            "security_opt": ["no-new-privileges"],
            "cgroup_parent": CODER_SLICE,
            "restart_policy": {"Name": "no"},
            "log_config": LogConfig(type=LogConfig.types.JSON, config=CODER_LOG_OPTS),
        }

    def run_gateway(
        self,
        sid: str,
        model_token: str,
        net: SessionNet,
        *,
        relay_secret: str | None = None,
        core_ip: str | None = None,
        build: str | None = None,
        desktop: bool = False,
    ) -> str:
        """Create and start `jbc-<sid>-gw` on `jbc<sid>` (fixed address) and on
        coder_core at `core_ip`, and return the latter. The address is picked and its
        network mode pushed to coder-egress before this runs (C2b); a session's gateway
        (relay secret given) also binds its relay listener there."""
        require_sid(sid)
        if not SECRET_RE.fullmatch(model_token):
            raise ValueError("bad model token")
        environment = {
            "CODER_SID": sid,
            "CODER_MODEL_TOKEN": model_token,
            "CODER_API_URL": CODER_API_URL,
            "CODER_EGRESS": "coder-egress:3128",
            "CODER_LISTEN_IP": net.gateway,
        }
        if desktop:
            # Larger completions: the history carries the session's screenshots (C6b).
            environment["CODER_DESKTOP"] = "1"
        kind = CODER_SMOKE_KIND
        if core_ip is not None and (
            ipaddress.ip_address(core_ip) not in CODER_CORE_GW_RANGE
        ):
            raise ValueError("bad coder_core address")
        if relay_secret is not None:
            if not SECRET_RE.fullmatch(relay_secret):
                raise ValueError("bad relay secret")
            if core_ip is None:
                raise ValueError("bad coder_core address")
            kind = CODER_SESSION_KIND
            environment |= {
                "CODER_RELAY_SECRET": relay_secret,
                "CODER_SANDBOX_IP": net.sandbox,
                "CODER_CORE_IP": core_ip,
            }
        name = net_name(sid)
        container = self._client.containers.create(
            CODER_GW_IMAGE,
            name=gw_name(sid),
            environment=environment,
            network=name,
            networking_config={
                name: self._client.api.create_endpoint_config(ipv4_address=net.gateway)
            },
            read_only=True,
            tmpfs={"/tmp": "size=16m,mode=1777"},
            mem_limit=CODER_GW_MEM,
            memswap_limit=CODER_GW_MEM,
            pids_limit=CODER_GW_PIDS,
            nano_cpus=CODER_GW_NANO_CPUS,
            **self._common(sid, "gw", kind, build),
        )
        core = self._client.networks.get(self.core_network)
        if core_ip is None:
            core.connect(container)
        else:
            core.connect(container, ipv4_address=core_ip)
        container.start()
        container.reload()
        networks = ((container.attrs or {}).get("NetworkSettings") or {}).get(
            "Networks"
        ) or {}
        raw = (networks.get(self.core_network) or {}).get("IPAddress")
        try:
            got = ipaddress.ip_address(str(raw or ""))
        except ValueError:
            raise RuntimeError("the gateway has no coder_core address") from None
        if got not in CODER_CORE_SUBNET or (
            core_ip is not None and str(got) != core_ip
        ):
            raise RuntimeError(f"the gateway's coder_core address {got} is foreign")
        return str(got)

    def _sandbox_kwargs(
        self, sid: str, net: SessionNet, mount_target: str, env: dict[str, str]
    ) -> dict[str, Any]:
        """What every sandbox shares, smoke or session: gVisor, `jbc<sid>` only, its
        disk, its only name `gw`, no resolver (127.0.0.1 answers nothing), the caps."""
        proxy = "http://gw:3128"
        name = net_name(sid)
        return {
            "name": sandbox_name(sid),
            "runtime": "runsc",
            "user": CODER_USER,
            "environment": {
                "HTTP_PROXY": proxy,
                "HTTPS_PROXY": proxy,
                "http_proxy": proxy,
                "https_proxy": proxy,
                # Loopback too: OpenCode calls its own API on 127.0.0.1 over HTTP,
                # and dev servers are checked on localhost; sent to the gateway's
                # proxy, both fail (OpenCode's as an ACP "service failure").
                "NO_PROXY": NO_PROXY,
                "no_proxy": NO_PROXY,
                "NODE_USE_ENV_PROXY": "1",
                **env,
            },
            "network": name,
            "networking_config": {
                name: self._client.api.create_endpoint_config(ipv4_address=net.sandbox)
            },
            "extra_hosts": {"gw": net.gateway},
            "dns": ["127.0.0.1"],
            "mounts": [Mount(target=mount_target, source=disk_mount(sid), type="bind")],
            # `exec`: Docker mounts a tmpfs noexec by default, and installers (rustup, a
            # downloaded release binary) run what they unpack in $TMPDIR. The disk at
            # /home/coder already runs anything the agent writes, so this adds nothing.
            "tmpfs": {"/tmp": "size=1g,mode=1777,exec"},
            "mem_limit": CODER_SANDBOX_MEM,
            # Equal to mem_limit: no swap, so a runaway build dies in its own limit.
            "memswap_limit": CODER_SANDBOX_MEM,
            "pids_limit": CODER_SANDBOX_PIDS,
            "nano_cpus": CODER_SANDBOX_NANO_CPUS,
            "oom_score_adj": 1000,
        }

    def run_sandbox(
        self,
        sid: str,
        model: str,
        variant: str,
        net: SessionNet,
        targets_json: str,
    ) -> None:
        """Create and start `jbc-<sid>` under gVisor on `jbc<sid>` only, its disk at
        /work, its only name `gw`, and no resolver (127.0.0.1 answers nothing)."""
        require_sid(sid)
        if not MODEL_RE.fullmatch(model):
            raise ValueError("bad model name")
        if variant not in ("normal", "hostile"):
            raise ValueError("bad variant")
        env = {
            "CODER_MODEL": model,
            "CODER_SMOKE_VARIANT": variant,
            "CODER_SMOKE_PIDS": str(CODER_SANDBOX_PIDS),
            "CODER_SMOKE_TARGETS": targets_json,
        }
        container = self._client.containers.create(
            CODER_IMAGE,
            entrypoint=[CODER_SANDBOX_ENTRYPOINT],
            command=[],
            **self._sandbox_kwargs(sid, net, CODER_WORK_MOUNT, env),
            **self._common(sid, "sandbox", CODER_SMOKE_KIND, None),
        )
        container.start()

    def run_session_sandbox(
        self,
        sid: str,
        model: str,
        net: SessionNet,
        build: str,
        desktop: bool = False,
        context: int = CODER_DEFAULT_CONTEXT,
    ) -> None:
        """Create and start a session's `jbc-<sid>` running `coder-relay`: read-only
        root, the disk as the home directory, no secret in its environment. A desktop
        session's runs the desktop image, with the desktop's memory and core added."""
        require_sid(sid)
        if not MODEL_RE.fullmatch(model):
            raise ValueError("bad model name")
        if not valid_context(context):
            raise ValueError("bad context")
        common = self._common(sid, "sandbox", CODER_SESSION_KIND, build)
        common["labels"][CODER_MODEL_LABEL] = model
        env = {"CODER_MODEL": model, "CODER_CONTEXT": str(context), "HOME": CODER_HOME}
        if desktop:
            common["labels"][CODER_DESKTOP_LABEL] = "1"
            env["CODER_DESKTOP"] = "1"
        kwargs = self._sandbox_kwargs(sid, net, CODER_HOME, env)
        if desktop:
            kwargs |= {
                "mem_limit": CODER_DESKTOP_SANDBOX_MEM,
                "memswap_limit": CODER_DESKTOP_SANDBOX_MEM,
                "nano_cpus": CODER_DESKTOP_SANDBOX_NANO_CPUS,
            }
        if self.system_writable():
            # The session owns its system: `sudo` (set-uid, which no-new-privileges
            # would refuse) and a writable root, capped by runsc's overlay and gone with
            # the container; the relay replays what the agent installed at each start.
            common["security_opt"] = []
            common["cap_add"] = list(CODER_SYSTEM_CAPS)
            read_only = False
        else:
            read_only = True
        container = self._client.containers.create(
            CODER_DESKTOP_IMAGE if desktop else CODER_IMAGE,
            entrypoint=[CODER_RELAY_ENTRYPOINT],
            command=[],
            read_only=read_only,
            **kwargs,
            **common,
        )
        container.start()

    def inspect(self, name: str) -> dict[str, Any] | None:
        try:
            return cast("dict[str, Any]", self._client.containers.get(name).attrs)
        except NotFound:
            return None

    def wait(self, name: str, timeout_s: float) -> int | None:
        """The exit code, or None when it outlived `timeout_s` and was killed."""
        container = self._client.containers.get(name)
        try:
            result = cast("dict[str, Any]", container.wait(timeout=timeout_s))
        except Exception:
            with contextlib.suppress(Exception):
                container.kill()
            return None
        return int(result.get("StatusCode", -1))

    def read_stdout(self, name: str, cap: int) -> tuple[bytes, bool]:
        container = self._client.containers.get(name)
        return _read_capped(
            container.logs(stdout=True, stderr=False, stream=True, follow=False), cap
        )

    def remove_container(self, name: str) -> bool:
        try:
            container = self._client.containers.get(name)
        except NotFound:
            return False
        container.remove(force=True)
        return True

    def service_addresses(self, services: Sequence[str]) -> dict[str, list[str]]:
        """Every address each named compose service's running container holds."""
        out: dict[str, list[str]] = {s: [] for s in services}
        for c in self._client.containers.list(
            filters={"label": f"{COMPOSE_PROJECT_LABEL}={self._project}"}
        ):
            labels = c.labels or {}
            service = labels.get(COMPOSE_SERVICE_LABEL)
            if service not in out or labels.get(COMPOSE_ONEOFF_LABEL) == "True":
                continue
            settings = (c.attrs or {}).get("NetworkSettings") or {}
            for endpoint in (settings.get("Networks") or {}).values():
                for key in ("IPAddress", "GlobalIPv6Address"):
                    addr = (endpoint or {}).get(key)
                    if addr and addr not in out[service]:
                        out[service].append(addr)
        return out

    # --- coder-egress ----------------------------------------------------------

    def _service(self, service: str) -> Container | None:
        matches = self._client.containers.list(
            all=True,
            filters={
                "label": [
                    f"{COMPOSE_PROJECT_LABEL}={self._project}",
                    f"{COMPOSE_SERVICE_LABEL}={service}",
                ]
            },
        )
        services = [
            c for c in matches if (c.labels or {}).get(COMPOSE_ONEOFF_LABEL) != "True"
        ]
        return services[0] if services else None

    def _egress(self) -> Container | None:
        return self._service(CODER_EGRESS_SERVICE)

    def api_attach(self) -> bool:
        """Put the api's service container on coder_core at its fixed address, unless it
        is there already. Not in compose: a fixed address there is copied into every
        `docker compose run api` one-off, which then fails "address already in use"
        beside the running api (the update scripts run several). False when the api or
        the network is missing."""
        container = self._service(CODER_API_SERVICE)
        if container is None:
            return False
        if self._on_core(container):
            return True
        try:
            net = self._client.networks.get(self.core_network)
        except NotFound:
            return False
        try:
            net.connect(
                container, ipv4_address=CODER_CORE_API_IP, aliases=[CODER_API_SERVICE]
            )
        except APIError:
            # A concurrent attach (a smoke start beside an egress push) got there first.
            if not self._on_core(container):
                raise
        return True

    def _on_core(self, container: Container) -> bool:
        container.reload()
        settings = (container.attrs or {}).get("NetworkSettings") or {}
        return self.core_network in (settings.get("Networks") or {})

    def egress_running(self) -> bool | None:
        """True running, False created but not running, None never created."""
        container = self._egress()
        if container is None:
            return None
        return ((container.attrs or {}).get("State") or {}).get("Running") is True

    def egress_start(self) -> None:
        container = self._egress()
        if container is None:
            raise RuntimeError("coder-egress was never created; run Ops → Update")
        container.start()

    def egress_exec(
        self,
        argv: Sequence[str],
        stdin: bytes | None,
        timeout_s: float,
        cap: int = HELPER_OUTPUT_CAP,
    ) -> ExecResult:
        """Run one of the fixed coder-egress commands, `stdin` written to it and then
        closed. Output (stdout and stderr together) is capped at `cap` bytes."""
        if not _egress_argv_ok(argv):
            raise ValueError("not a coder-egress command")
        container = self._egress()
        if container is None:
            raise RuntimeError("coder-egress was never created; run Ops → Update")
        api = self._client.api
        exec_id = api.exec_create(
            container.id, list(argv), stdin=stdin is not None, stdout=True, stderr=True
        )["Id"]
        sock = api.exec_start(exec_id, socket=True)
        raw = cast("socket.socket", getattr(sock, "_sock", sock))
        buffer = b""
        truncated = False
        try:
            raw.settimeout(timeout_s)
            if stdin is not None:
                raw.sendall(stdin)
            raw.shutdown(socket.SHUT_WR)
            while True:
                chunk = raw.recv(65536)
                if not chunk:
                    break
                buffer += chunk
                if len(buffer) > cap + 65536:
                    truncated = True
                    break
        except OSError:
            truncated = True
        finally:
            with contextlib.suppress(Exception):
                raw.close()
        output = _demux(buffer)
        if len(output) > cap:
            output, truncated = output[-cap:], True
        exit_code = api.exec_inspect(exec_id).get("ExitCode")
        return ExecResult(
            exit_code=exit_code if isinstance(exit_code, int) else None,
            output=output,
            truncated=truncated,
        )
