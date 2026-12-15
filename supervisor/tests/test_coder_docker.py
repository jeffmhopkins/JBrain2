"""The Coder docker boundary (coder_docker.py) against a fake docker client.

What is pinned is exactly what reaches the daemon: images, runtimes, limits, labels,
addresses and command lines are constants; a sid, token or model that would not pass
the HTTP layer's checks is refused here too; the helper is the pinned image and never
pulled; coder-egress only ever runs one of its fixed commands.
"""

from __future__ import annotations

import ipaddress
from typing import Any, cast

import pytest
from docker.errors import APIError, ImageNotFound, NotFound

from supervisor import coder_docker
from supervisor.coder_docker import (
    HELPER_IMAGE,
    HELPER_LABEL,
    CoderDockerOps,
    HelperUnavailableError,
    _demux,
)
from supervisor.coder_host import (
    CODER_GW_IMAGE,
    EGRESS_CHECK_ARGV,
    EGRESS_LOG_ARGV,
    EGRESS_READ_ARGV,
    EGRESS_RECONFIGURE_ARGV,
    EGRESS_WRITE_ARGV,
    HOST_SCRIPTS,
    SessionNet,
)
from supervisor.coder_netmode import CoreGateway
from supervisor.gateway import CODER_IMAGE

SID = "abc123def45"
SECRET = "b" * 43
NET = SessionNet(ipaddress.IPv4Network("10.231.0.16/28"))
CORE = "jbrain_coder_core"


class FakeContainer:
    def __init__(
        self,
        name: str,
        labels: dict[str, str] | None = None,
        attrs: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        self.name = name
        self.id = f"id-{name}"
        self.labels = labels or {}
        self.attrs = attrs or {}
        self.kwargs = kwargs
        self.started = self.killed = self.removed = False
        self.wait_result: dict[str, Any] | Exception = {"StatusCode": 0}
        self.out = [b"line one\n", b"line two\n"]
        self.err = [b"oops\n"]
        self.on_reload: dict[str, Any] | None = None
        self.start_error: Exception | None = None

    def start(self) -> None:
        if self.start_error is not None:
            raise self.start_error
        self.started = True

    def reload(self) -> None:
        if self.on_reload is not None:
            self.attrs = self.on_reload

    def wait(self, timeout: float) -> dict[str, Any]:
        if isinstance(self.wait_result, Exception):
            raise self.wait_result
        return self.wait_result

    def kill(self) -> None:
        self.killed = True
        raise RuntimeError("already dead")

    def logs(self, stdout: bool, stderr: bool, stream: bool, follow: bool) -> Any:
        assert stream and not follow
        return iter(self.out if stdout else self.err)

    def remove(self, force: bool) -> None:
        assert force
        self.removed = True


class FakeContainers:
    def __init__(self) -> None:
        self.created: list[FakeContainer] = []
        self.by_name: dict[str, FakeContainer] = {}
        self.listed: list[FakeContainer] = []
        self.list_calls: list[dict[str, Any]] = []
        self.list_error: Exception | None = None
        self.next: FakeContainer | None = None

    def create(self, image: str, **kwargs: Any) -> FakeContainer:
        container = self.next or FakeContainer(kwargs.get("name", ""))
        self.next = None
        container.kwargs = {"image": image, **kwargs}
        self.created.append(container)
        self.by_name[container.name] = container
        return container

    def list(self, **kwargs: Any) -> list[FakeContainer]:
        self.list_calls.append(kwargs)
        if self.list_error is not None:
            raise self.list_error
        return list(self.listed)

    def get(self, name: str) -> FakeContainer:
        if name not in self.by_name:
            raise NotFound(name)
        return self.by_name[name]


class FakeNetwork:
    def __init__(self, attrs: dict[str, Any]) -> None:
        self.attrs = attrs
        self.connected: list[Any] = []
        self.removed = False

    def connect(self, container: Any, **kwargs: Any) -> None:
        self.connected.append(container)
        self.connect_kwargs = kwargs

    def remove(self) -> None:
        self.removed = True


class FakeNetworks:
    def __init__(self) -> None:
        self.by_name: dict[str, FakeNetwork] = {}
        self.listed: list[FakeNetwork] = []
        self.created: list[tuple[str, dict[str, Any]]] = []
        self.list_calls: list[dict[str, Any]] = []

    def list(self, **kwargs: Any) -> list[FakeNetwork]:
        self.list_calls.append(kwargs)
        return list(self.listed)

    def get(self, name: str) -> FakeNetwork:
        if name not in self.by_name:
            raise NotFound(name)
        return self.by_name[name]

    def create(self, name: str, **kwargs: Any) -> None:
        self.created.append((name, kwargs))


class FakeImages:
    def __init__(self) -> None:
        self.present = {HELPER_IMAGE, CODER_IMAGE, CODER_GW_IMAGE}
        self.pulled: list[str] = []

    def get(self, ref: str) -> object:
        if ref not in self.present:
            raise ImageNotFound(ref)
        return object()

    def pull(self, ref: str) -> None:  # pragma: no cover - must never be called
        self.pulled.append(ref)


class RawSock:
    def __init__(self, data: bytes, error: Exception | None = None) -> None:
        self.data = data
        self.error = error
        self.sent = b""
        self.shut = False
        self.closed = False
        self.timeout: float | None = None

    def settimeout(self, t: float) -> None:
        self.timeout = t

    def sendall(self, data: bytes) -> None:
        self.sent += data

    def shutdown(self, how: int) -> None:
        self.shut = True

    def recv(self, n: int) -> bytes:
        if self.error is not None:
            raise self.error
        chunk, self.data = self.data[:n], self.data[n:]
        return chunk

    def close(self) -> None:
        self.closed = True
        raise OSError("closing twice")


class SockIO:
    def __init__(self, raw: RawSock) -> None:
        self._sock = raw


def frame(payload: bytes, stream: int = 1) -> bytes:
    return bytes([stream, 0, 0, 0]) + len(payload).to_bytes(4, "big") + payload


class FakeApi:
    def __init__(self) -> None:
        self.execs: list[tuple[str, list[str], bool]] = []
        self.raw = RawSock(frame(b"hello ") + frame(b"world", 2))
        self.exit_code: Any = 0

    def create_endpoint_config(self, ipv4_address: str) -> dict[str, Any]:
        return {"IPAMConfig": {"IPv4Address": ipv4_address}}

    def exec_create(
        self, cid: str, cmd: list[str], stdin: bool, stdout: bool, stderr: bool
    ) -> dict[str, str]:
        self.execs.append((cid, cmd, stdin))
        return {"Id": "exec-1"}

    def exec_start(self, exec_id: str, socket: bool) -> SockIO:
        assert socket
        return SockIO(self.raw)

    def exec_inspect(self, exec_id: str) -> dict[str, Any]:
        return {"ExitCode": self.exit_code}


class FakeClient:
    def __init__(self) -> None:
        self.containers = FakeContainers()
        self.networks = FakeNetworks()
        self.images = FakeImages()
        self.api = FakeApi()

    def info(self) -> dict[str, Any]:
        return {"Runtimes": {"runsc": {}}}


@pytest.fixture
def client() -> FakeClient:
    return FakeClient()


@pytest.fixture
def ops(client: FakeClient) -> CoderDockerOps:
    return CoderDockerOps(cast("Any", client), "jbrain")


# --- daemon and images -------------------------------------------------------------


def test_info_and_images(ops: CoderDockerOps, client: FakeClient) -> None:
    assert ops.docker_info() == {"Runtimes": {"runsc": {}}}
    assert ops.image_present(CODER_IMAGE)
    assert not ops.image_present("jbrain2-evil:local")
    assert ops.core_network == CORE


# --- host helper -------------------------------------------------------------------


def test_host_helper_runs_a_fixed_script_in_the_hosts_namespaces(
    ops: CoderDockerOps, client: FakeClient
) -> None:
    run = ops.host_helper("disk_ensure", (SID, "4", "1000"), 30.0)
    assert (run.exit_code, run.stdout, run.stderr) == (
        0,
        "line one\nline two\n",
        "oops\n",
    )
    container = client.containers.created[0]
    kw = container.kwargs
    assert kw["image"] == HELPER_IMAGE
    assert kw["command"] == [
        "nsenter",
        "-t",
        "1",
        "-m",
        "-u",
        "-i",
        "-n",
        "-p",
        "sh",
        "-c",
        HOST_SCRIPTS["disk_ensure"],
        "--",
        SID,
        "4",
        "1000",
    ]
    assert kw["privileged"] is True and kw["pid_mode"] == "host"
    assert kw["network_mode"] == "none"
    assert kw["labels"] == {HELPER_LABEL: "disk_ensure"}
    assert container.started and container.removed
    assert client.images.pulled == []


def test_a_helper_past_its_timeout_is_killed_and_removed(
    ops: CoderDockerOps, client: FakeClient
) -> None:
    client.containers.next = FakeContainer("h")
    client.containers.next.wait_result = RuntimeError("timeout")
    run = ops.host_helper("preflight", (), 1.0)
    container = client.containers.created[0]
    assert run.exit_code is None and container.killed and container.removed


def test_a_helper_that_will_not_start_is_still_removed(
    ops: CoderDockerOps, client: FakeClient
) -> None:
    client.containers.next = FakeContainer("h")
    client.containers.next.start_error = RuntimeError("privileged refused")
    with pytest.raises(RuntimeError):
        ops.host_helper("preflight", (), 1.0)
    assert client.containers.created[0].removed


@pytest.mark.parametrize(
    ("script", "args"),
    [
        ("rm -rf /", ()),
        ("disk_ensure", ("ABC",)),
        ("disk_ensure", ("$(reboot)",)),
        ("disk_ensure", ("1" * 13,)),
        ("cgroup", ("-1",)),
        ("cgroup", ("12 ",)),
    ],
)
def test_helper_refuses_anything_but_its_scripts_and_plain_args(
    ops: CoderDockerOps, client: FakeClient, script: str, args: tuple[str, ...]
) -> None:
    with pytest.raises(ValueError):
        ops.host_helper(script, args, 1.0)
    assert client.containers.created == []


def test_a_missing_helper_image_fails_closed_without_pulling(
    ops: CoderDockerOps, client: FakeClient
) -> None:
    client.images.present.discard(HELPER_IMAGE)
    with pytest.raises(HelperUnavailableError):
        ops.host_helper("preflight", (), 1.0)
    assert client.containers.created == [] and client.images.pulled == []


def test_stale_helpers_are_removed_best_effort(
    ops: CoderDockerOps, client: FakeClient
) -> None:
    good, bad = FakeContainer("a"), FakeContainer("b")
    bad.remove = lambda force: (_ for _ in ()).throw(RuntimeError("x"))  # type: ignore[method-assign]
    client.containers.listed = [bad, good]
    ops.remove_stale_helpers()
    assert good.removed
    assert client.containers.list_calls[-1]["filters"] == {"label": HELPER_LABEL}
    client.containers.list_error = RuntimeError("daemon down")
    ops.remove_stale_helpers()


# --- networks ----------------------------------------------------------------------


def _net(
    name: str, subnet: str | None, labels: dict[str, str] | None = None
) -> FakeNetwork:
    config = [{"Subnet": subnet, "Gateway": "10.230.0.1"}] if subnet else []
    return FakeNetwork({"Name": name, "Labels": labels, "IPAM": {"Config": config}})


def test_networks_are_listed_by_label(ops: CoderDockerOps, client: FakeClient) -> None:
    labels = {"jbrain.coder": SID, "jbrain.coder.kind": "smoke"}
    client.networks.listed = [
        _net(f"jbc{SID}", "10.231.0.0/28", labels),
        _net("odd", None),
        FakeNetwork({"Name": "n", "IPAM": {"Config": [None, {"Subnet": 5}]}}),
    ]
    nets = ops.list_networks()
    assert [(n.name, n.sid, n.kind, n.subnet) for n in nets] == [
        (f"jbc{SID}", SID, "smoke", "10.231.0.0/28"),
        ("odd", "", "", None),
        ("n", "", "", None),
    ]
    assert client.networks.list_calls[0] == {"filters": {"label": "jbrain.coder"}}
    assert ops.used_subnets() == ["10.231.0.0/28"]


def test_core_bridge(ops: CoderDockerOps, client: FakeClient) -> None:
    assert ops.core_bridge() is None
    client.networks.by_name[CORE] = _net(CORE, "10.230.0.0/24")
    assert ops.core_bridge() == "10.230.0.1"
    client.networks.by_name[CORE] = FakeNetwork({"IPAM": {"Config": [None, {}]}})
    assert ops.core_bridge() == ""


def test_session_network_shape(ops: CoderDockerOps, client: FakeClient) -> None:
    ops.create_network(SID, NET)
    name, kw = client.networks.created[0]
    assert name == f"jbc{SID}"
    assert kw["internal"] is True and kw["enable_ipv6"] is False
    assert kw["driver"] == "bridge"
    assert kw["options"] == {"com.docker.network.bridge.name": f"jbc{SID}"}
    pool = kw["ipam"]["Config"][0]
    assert (pool["Subnet"], pool["Gateway"]) == ("10.231.0.16/28", "10.231.0.17")
    assert kw["labels"]["jbrain.coder.role"] == "net"
    with pytest.raises(ValueError):
        ops.create_network("bad", NET)


def test_remove_network_is_idempotent(ops: CoderDockerOps, client: FakeClient) -> None:
    assert ops.remove_network(SID) is False
    client.networks.by_name[f"jbc{SID}"] = net = _net(f"jbc{SID}", None)
    assert ops.remove_network(SID) is True and net.removed


# --- containers --------------------------------------------------------------------


def test_containers_are_listed_without_the_probe(
    ops: CoderDockerOps, client: FakeClient
) -> None:
    client.containers.listed = [
        FakeContainer(
            "jbc-x-gw",
            {
                "jbrain.coder": SID,
                "jbrain.coder.kind": "smoke",
                "jbrain.coder.role": "gw",
            },
            {"State": {"Status": "running", "StartedAt": "2026-12-07T00:00:00Z"}},
        ),
        FakeContainer("p", {"jbrain.coder": "f" * 32, "jbrain.coder.kind": "probe"}),
        FakeContainer(
            "q", {"jbrain.coder": SID}, {"State": {"StartedAt": "0001-01-01T00:00:00Z"}}
        ),
    ]
    out = ops.list_containers()
    assert [(c.name, c.sid, c.kind, c.role, c.state, c.started_at) for c in out] == [
        ("jbc-x-gw", SID, "smoke", "gw", "running", "2026-12-07T00:00:00Z"),
        ("q", SID, "", "", "unknown", None),
    ]


def _gw_attrs(ip: Any) -> dict[str, Any]:
    return {"NetworkSettings": {"Networks": {CORE: {"IPAddress": ip}}}}


def test_gateway_shape(ops: CoderDockerOps, client: FakeClient) -> None:
    client.networks.by_name[CORE] = core = _net(CORE, "10.230.0.0/24")
    client.containers.next = FakeContainer(f"jbc-{SID}-gw")
    client.containers.next.on_reload = _gw_attrs("10.230.0.33")
    assert ops.run_gateway(SID, SECRET, NET) == "10.230.0.33"
    container = client.containers.created[0]
    kw = container.kwargs
    assert kw["image"] == CODER_GW_IMAGE and kw["name"] == f"jbc-{SID}-gw"
    assert kw["environment"] == {
        "CODER_SID": SID,
        "CODER_MODEL_TOKEN": SECRET,
        "CODER_API_URL": "http://10.230.0.3:8000",
        "CODER_EGRESS": "coder-egress:3128",
        "CODER_LISTEN_IP": "10.231.0.18",
    }
    assert kw["network"] == f"jbc{SID}"
    assert kw["networking_config"] == {
        f"jbc{SID}": {"IPAMConfig": {"IPv4Address": "10.231.0.18"}}
    }
    assert kw["read_only"] is True and kw["cap_drop"] == ["ALL"]
    assert kw["security_opt"] == ["no-new-privileges"]
    assert (kw["mem_limit"], kw["memswap_limit"], kw["pids_limit"]) == (
        "256m",
        "256m",
        128,
    )
    assert kw["nano_cpus"] == 1_000_000_000
    assert kw["cgroup_parent"] == "jbrain-coder.slice"
    assert kw["restart_policy"] == {"Name": "no"}
    assert kw["labels"]["jbrain.coder.role"] == "gw"
    assert "runtime" not in kw and "privileged" not in kw
    assert core.connected == [container] and container.started


@pytest.mark.parametrize("ip", [None, "", "garbage", "172.18.0.5"])
def test_a_gateway_without_a_coder_core_address_is_an_error(
    ops: CoderDockerOps, client: FakeClient, ip: Any
) -> None:
    client.networks.by_name[CORE] = _net(CORE, "10.230.0.0/24")
    client.containers.next = FakeContainer(f"jbc-{SID}-gw")
    client.containers.next.on_reload = _gw_attrs(ip)
    with pytest.raises(RuntimeError, match="coder_core address"):
        ops.run_gateway(SID, SECRET, NET)


@pytest.mark.parametrize(("sid", "token"), [("bad", SECRET), (SID, "x" * 42 + "=")])
def test_gateway_refuses_bad_values(
    ops: CoderDockerOps, client: FakeClient, sid: str, token: str
) -> None:
    with pytest.raises(ValueError):
        ops.run_gateway(sid, token, NET)
    assert client.containers.created == []


def test_sandbox_shape(ops: CoderDockerOps, client: FakeClient) -> None:
    ops.run_sandbox(SID, "qwen3.8-flash-next", "hostile", NET, '{"version":1}')
    container = client.containers.created[0]
    kw = container.kwargs
    assert kw["image"] == CODER_IMAGE and kw["name"] == f"jbc-{SID}"
    assert kw["entrypoint"] == ["/usr/local/bin/coder-smoke"] and kw["command"] == []
    assert kw["runtime"] == "runsc" and kw["user"] == "coder"
    env = kw["environment"]
    assert env["HTTP_PROXY"] == env["https_proxy"] == "http://gw:3128"
    assert env["NO_PROXY"] == env["no_proxy"] == coder_docker.NO_PROXY
    assert coder_docker.NO_PROXY == "gw,localhost,127.0.0.1,::1"
    assert env["CODER_MODEL"] == "qwen3.8-flash-next"
    assert env["CODER_SMOKE_VARIANT"] == "hostile"
    assert env["CODER_SMOKE_TARGETS"] == '{"version":1}'
    # Nothing secret enters the sandbox (invariant 1).
    assert not any("TOKEN" in k or "SECRET" in k for k in env)
    assert kw["network"] == f"jbc{SID}"
    assert kw["networking_config"] == {
        f"jbc{SID}": {"IPAMConfig": {"IPv4Address": "10.231.0.19"}}
    }
    assert kw["extra_hosts"] == {"gw": "10.231.0.18"}
    assert kw["dns"] == ["127.0.0.1"]
    mount = kw["mounts"][0]
    assert (mount["Target"], mount["Source"], mount["Type"]) == (
        "/work",
        f"/var/lib/jbrain/coder/mnt/{SID}",
        "bind",
    )
    assert (kw["mem_limit"], kw["memswap_limit"], kw["pids_limit"]) == (
        "6g",
        "6g",
        1024,
    )
    assert kw["oom_score_adj"] == 1000 and kw["nano_cpus"] == 6_000_000_000
    assert kw["cap_drop"] == ["ALL"] and kw["security_opt"] == ["no-new-privileges"]
    assert kw["cgroup_parent"] == "jbrain-coder.slice"
    assert kw["labels"] == {
        "jbrain.coder": SID,
        "jbrain.coder.kind": "smoke",
        "jbrain.coder.role": "sandbox",
    }
    assert "privileged" not in kw and "ports" not in kw and "devices" not in kw
    assert container.started


@pytest.mark.parametrize(
    ("sid", "model", "variant"),
    [("bad", "m", "normal"), (SID, "-m", "normal"), (SID, "m", "root")],
)
def test_sandbox_refuses_bad_values(
    ops: CoderDockerOps, client: FakeClient, sid: str, model: str, variant: str
) -> None:
    with pytest.raises(ValueError):
        ops.run_sandbox(sid, model, variant, NET, "{}")
    assert client.containers.created == []


def test_inspect_wait_read_and_remove(ops: CoderDockerOps, client: FakeClient) -> None:
    assert ops.inspect("nope") is None
    assert ops.remove_container("nope") is False
    c = FakeContainer("c", attrs={"State": {"Pid": 1}})
    client.containers.by_name["c"] = c
    assert ops.inspect("c") == {"State": {"Pid": 1}}
    c.wait_result = {"StatusCode": 3}
    assert ops.wait("c", 5.0) == 3
    c.wait_result = {}
    assert ops.wait("c", 5.0) == -1
    c.wait_result = RuntimeError("timeout")
    assert ops.wait("c", 5.0) is None and c.killed
    assert ops.read_stdout("c", 12) == (b"line one\nlin", True)
    assert ops.remove_container("c") is True and c.removed


def test_service_addresses(ops: CoderDockerOps, client: FakeClient) -> None:
    def svc(name: str, nets: dict[str, Any], oneoff: str = "False") -> FakeContainer:
        return FakeContainer(
            name,
            {
                "com.docker.compose.service": name,
                "com.docker.compose.oneoff": oneoff,
            },
            {"NetworkSettings": {"Networks": nets}},
        )

    client.containers.listed = [
        svc("db", {"internal": {"IPAddress": "172.18.0.5", "GlobalIPv6Address": ""}}),
        svc(
            "api",
            {
                "internal": {"IPAddress": "172.18.0.6"},
                CORE: {"IPAddress": "10.230.0.3", "GlobalIPv6Address": "fd00::3"},
                "dup": {"IPAddress": "172.18.0.6"},
                "none": None,
            },
        ),
        svc("api", {"x": {"IPAddress": "9.9.9.9"}}, oneoff="True"),
        svc("wall", {"x": {"IPAddress": "172.18.0.9"}}),
        FakeContainer("bare"),
    ]
    assert ops.service_addresses(("db", "api", "flash-next")) == {
        "db": ["172.18.0.5"],
        "api": ["172.18.0.6", "10.230.0.3", "fd00::3"],
        "flash-next": [],
    }
    assert client.containers.list_calls[-1] == {
        "filters": {"label": "com.docker.compose.project=jbrain"}
    }


# --- coder-egress ------------------------------------------------------------------


def _egress(client: FakeClient, running: bool, oneoff: bool = False) -> FakeContainer:
    c = FakeContainer(
        "jbrain-coder-egress-1",
        {"com.docker.compose.oneoff": "True" if oneoff else "False"},
        {"State": {"Running": running}},
    )
    client.containers.listed = [c]
    return c


def test_egress_state_and_start(ops: CoderDockerOps, client: FakeClient) -> None:
    assert ops.egress_running() is None
    with pytest.raises(RuntimeError, match="never created"):
        ops.egress_start()
    _egress(client, running=False, oneoff=True)
    assert ops.egress_running() is None
    c = _egress(client, running=False)
    assert ops.egress_running() is False
    ops.egress_start()
    assert c.started
    _egress(client, running=True)
    assert ops.egress_running() is True
    assert client.containers.list_calls[-1]["filters"] == {
        "label": [
            "com.docker.compose.project=jbrain",
            "com.docker.compose.service=coder-egress",
        ]
    }


def test_api_attach_joins_coder_core_once(
    ops: CoderDockerOps, client: FakeClient
) -> None:
    assert ops.api_attach() is False
    api = FakeContainer(
        "jbrain-api-1", {"com.docker.compose.oneoff": "False"}, {"NetworkSettings": {}}
    )
    client.containers.listed = [api]
    # No coder_core network yet: nothing to join.
    assert ops.api_attach() is False
    net = FakeNetwork({})
    client.networks.by_name[CORE] = net
    assert ops.api_attach() is True
    assert net.connected == [api]
    assert net.connect_kwargs == {"ipv4_address": "10.230.0.3", "aliases": ["api"]}
    assert client.containers.list_calls[-1]["filters"]["label"][1] == (
        "com.docker.compose.service=api"
    )
    api.on_reload = {"NetworkSettings": {"Networks": {CORE: {}}}}
    assert ops.api_attach() is True
    assert net.connected == [api]


def test_api_attach_tolerates_a_concurrent_attach(
    ops: CoderDockerOps, client: FakeClient
) -> None:
    api = FakeContainer(
        "jbrain-api-1", {"com.docker.compose.oneoff": "False"}, {"NetworkSettings": {}}
    )
    client.containers.listed = [api]
    net = FakeNetwork({})
    client.networks.by_name[CORE] = net

    def raced(container: Any, **kwargs: Any) -> None:
        api.on_reload = {"NetworkSettings": {"Networks": {CORE: {}}}}
        raise APIError("endpoint already exists")

    net.connect = raced  # type: ignore[method-assign]
    assert ops.api_attach() is True
    api.on_reload = {"NetworkSettings": {}}

    def failed(container: Any, **kwargs: Any) -> None:
        raise APIError("address in use")

    api.attrs = {"NetworkSettings": {}}
    net.connect = failed  # type: ignore[method-assign]
    with pytest.raises(APIError):
        ops.api_attach()


def test_egress_exec_writes_stdin_and_reads_the_demuxed_output(
    ops: CoderDockerOps, client: FakeClient
) -> None:
    egress = _egress(client, running=True)
    argv = (*EGRESS_WRITE_ARGV, "state")
    result = ops.egress_exec(argv, b"open\n", 5.0)
    assert (result.exit_code, result.output, result.truncated) == (
        0,
        b"hello world",
        False,
    )
    assert client.api.execs == [(egress.id, list(argv), True)]
    raw = client.api.raw
    assert raw.sent == b"open\n" and raw.shut and raw.closed and raw.timeout == 5.0


@pytest.mark.parametrize(
    "argv",
    [EGRESS_READ_ARGV, EGRESS_RECONFIGURE_ARGV, EGRESS_CHECK_ARGV, EGRESS_LOG_ARGV],
)
def test_egress_exec_runs_each_fixed_command_without_stdin(
    ops: CoderDockerOps, client: FakeClient, argv: tuple[str, ...]
) -> None:
    _egress(client, running=True)
    ops.egress_exec(argv, None, 5.0)
    assert client.api.execs[0][1:] == (list(argv), False)
    assert client.api.raw.sent == b"" and client.api.raw.shut


@pytest.mark.parametrize(
    "argv",
    [
        ("sh", "-c", "rm -rf /"),
        (*EGRESS_WRITE_ARGV, "squid.conf"),
        # The owner's names are the update's to write, never the supervisor's.
        (*EGRESS_WRITE_ARGV, "owner_suffixes"),
        (*EGRESS_WRITE_ARGV, "public_ips.txt"),
        (*EGRESS_WRITE_ARGV, "state", "extra"),
        (*EGRESS_WRITE_ARGV,),
        ("squid", "-k", "shutdown"),
        ("tail", "-c", "1", "/etc/shadow"),
    ],
)
def test_egress_exec_refuses_anything_else(
    ops: CoderDockerOps, client: FakeClient, argv: tuple[str, ...]
) -> None:
    _egress(client, running=True)
    with pytest.raises(ValueError):
        ops.egress_exec(argv, None, 5.0)
    assert client.api.execs == []


def test_egress_exec_without_the_container(ops: CoderDockerOps) -> None:
    with pytest.raises(RuntimeError, match="never created"):
        ops.egress_exec(EGRESS_CHECK_ARGV, None, 5.0)


def test_egress_exec_caps_output_and_survives_a_dead_socket(
    ops: CoderDockerOps, client: FakeClient
) -> None:
    _egress(client, running=True)
    big = b"x" * 300_000
    client.api.raw = RawSock(frame(big))
    result = ops.egress_exec(EGRESS_LOG_ARGV, None, 5.0, cap=100_000)
    assert result.truncated and len(result.output) == 100_000
    client.api.raw = RawSock(frame(b"abc") * 2)
    result = ops.egress_exec(EGRESS_LOG_ARGV, None, 5.0, cap=4)
    assert result.truncated and result.output == b"cabc"[-4:]
    client.api.raw = RawSock(b"", error=TimeoutError("slow"))
    client.api.exit_code = None
    result = ops.egress_exec(EGRESS_CHECK_ARGV, None, 5.0)
    assert result.truncated and result.exit_code is None


def test_demux_ignores_a_torn_frame() -> None:
    assert _demux(frame(b"ab") + b"\x01\x00\x00") == b"ab"


def test_the_module_never_pulls() -> None:
    import inspect

    assert ".pull(" not in inspect.getsource(coder_docker)


# --- C2: sessions ------------------------------------------------------------------

RELAY = "r" * 43
CORE_IP = "10.230.0.40"


class LabelledImage:
    def __init__(self, labels: dict[str, Any] | None) -> None:
        self.labels = labels


def test_image_label(ops: CoderDockerOps, client: FakeClient) -> None:
    images = {
        CODER_IMAGE: LabelledImage({"jbrain.coder.build": "h1"}),
        CODER_GW_IMAGE: LabelledImage(None),
        "odd": LabelledImage({"jbrain.coder.build": 5}),
    }

    def get(ref: str) -> LabelledImage:
        if ref not in images:
            raise ImageNotFound(ref)
        return images[ref]

    client.images.get = get  # type: ignore[method-assign]
    assert ops.image_label(CODER_IMAGE, "jbrain.coder.build") == "h1"
    assert ops.image_label(CODER_GW_IMAGE, "jbrain.coder.build") is None
    assert ops.image_label("odd", "jbrain.coder.build") is None
    assert ops.image_label("missing", "jbrain.coder.build") is None


def test_core_used_ips(ops: CoderDockerOps, client: FakeClient) -> None:
    client.networks.by_name[CORE] = FakeNetwork(
        {
            "Containers": {
                "a": {"IPv4Address": "10.230.0.2/24"},
                "b": {"IPv4Address": ""},
                "c": "junk",
            }
        }
    )
    assert ops.core_used_ips() == ["10.230.0.2/24"]
    client.networks.by_name[CORE] = FakeNetwork({})
    assert ops.core_used_ips() == []


def test_a_session_network_carries_the_session_kind(
    ops: CoderDockerOps, client: FakeClient
) -> None:
    ops.create_network(SID, NET, "session")
    assert client.networks.created[0][1]["labels"]["jbrain.coder.kind"] == "session"


def test_containers_carry_build_model_and_exit_code(
    ops: CoderDockerOps, client: FakeClient
) -> None:
    client.containers.listed = [
        FakeContainer(
            f"jbc-{SID}",
            {
                "jbrain.coder": SID,
                "jbrain.coder.kind": "session",
                "jbrain.coder.role": "sandbox",
                "jbrain.coder.build": "h1",
                "jbrain.coder.model": "m",
                "jbrain.coder.desktop": "1",
            },
            {"State": {"Status": "exited", "ExitCode": 137}},
        ),
        FakeContainer("q", {"jbrain.coder": SID}, {"State": {"ExitCode": True}}),
    ]
    first, second = ops.list_containers()
    assert (first.build, first.model, first.exit_code) == ("h1", "m", 137)
    assert (second.build, second.model, second.exit_code) == ("", "", None)
    assert (first.desktop, second.desktop) == (True, False)


def test_session_gateway_shape(ops: CoderDockerOps, client: FakeClient) -> None:
    client.networks.by_name[CORE] = core = _net(CORE, "10.230.0.0/24")
    client.containers.next = FakeContainer(f"jbc-{SID}-gw")
    client.containers.next.on_reload = _gw_attrs(CORE_IP)
    got = ops.run_gateway(
        SID, SECRET, NET, relay_secret=RELAY, core_ip=CORE_IP, build="h1"
    )
    assert got == CORE_IP
    kw = client.containers.created[0].kwargs
    env = kw["environment"]
    assert env["CODER_RELAY_SECRET"] == RELAY
    assert env["CODER_SANDBOX_IP"] == "10.231.0.19"
    assert env["CODER_CORE_IP"] == CORE_IP
    assert "CODER_DESKTOP" not in env
    assert kw["labels"] == {
        "jbrain.coder": SID,
        "jbrain.coder.kind": "session",
        "jbrain.coder.role": "gw",
        "jbrain.coder.build": "h1",
    }
    assert core.connect_kwargs == {"ipv4_address": CORE_IP}


def test_a_desktop_sessions_gateway_is_told(
    ops: CoderDockerOps, client: FakeClient
) -> None:
    client.networks.by_name[CORE] = _net(CORE, "10.230.0.0/24")
    client.containers.next = FakeContainer(f"jbc-{SID}-gw")
    client.containers.next.on_reload = _gw_attrs(CORE_IP)
    ops.run_gateway(SID, SECRET, NET, relay_secret=RELAY, core_ip=CORE_IP, desktop=True)
    assert client.containers.created[0].kwargs["environment"]["CODER_DESKTOP"] == "1"


@pytest.mark.parametrize(
    ("relay", "core_ip"),
    [("short", CORE_IP), (RELAY, None), (RELAY, "10.230.0.3"), (RELAY, "::1")],
)
def test_session_gateway_refuses_bad_values(
    ops: CoderDockerOps, client: FakeClient, relay: str, core_ip: str | None
) -> None:
    with pytest.raises(ValueError):
        ops.run_gateway(SID, SECRET, NET, relay_secret=relay, core_ip=core_ip)
    assert client.containers.created == []


def test_a_session_gateway_on_another_address_is_an_error(
    ops: CoderDockerOps, client: FakeClient
) -> None:
    client.networks.by_name[CORE] = _net(CORE, "10.230.0.0/24")
    client.containers.next = FakeContainer(f"jbc-{SID}-gw")
    client.containers.next.on_reload = _gw_attrs("10.230.0.41")
    with pytest.raises(RuntimeError, match="foreign"):
        ops.run_gateway(SID, SECRET, NET, relay_secret=RELAY, core_ip=CORE_IP)


def test_session_sandbox_shape(ops: CoderDockerOps, client: FakeClient) -> None:
    ops.run_session_sandbox(SID, "qwen3.8-flash-next", NET, "h1")
    container = client.containers.created[0]
    kw = container.kwargs
    assert kw["image"] == CODER_IMAGE and kw["name"] == f"jbc-{SID}"
    assert kw["entrypoint"] == ["/usr/local/bin/coder-relay"] and kw["command"] == []
    assert kw["runtime"] == "runsc" and kw["user"] == "coder"
    assert kw["read_only"] is True
    assert kw["tmpfs"] == {"/tmp": "size=1g,mode=1777,exec"}
    env = kw["environment"]
    assert env == {
        "HTTP_PROXY": "http://gw:3128",
        "HTTPS_PROXY": "http://gw:3128",
        "http_proxy": "http://gw:3128",
        "https_proxy": "http://gw:3128",
        "NO_PROXY": "gw,localhost,127.0.0.1,::1",
        "no_proxy": "gw,localhost,127.0.0.1,::1",
        "NODE_USE_ENV_PROXY": "1",
        "CODER_MODEL": "qwen3.8-flash-next",
        "CODER_CONTEXT": "65536",
        "HOME": "/home/coder",
    }
    mount = kw["mounts"][0]
    assert (mount["Target"], mount["Source"]) == (
        "/home/coder",
        f"/var/lib/jbrain/coder/mnt/{SID}",
    )
    assert kw["extra_hosts"] == {"gw": "10.231.0.18"} and kw["dns"] == ["127.0.0.1"]
    assert kw["restart_policy"] == {"Name": "no"}
    assert kw["cap_drop"] == ["ALL"] and kw["oom_score_adj"] == 1000
    assert kw["labels"] == {
        "jbrain.coder": SID,
        "jbrain.coder.kind": "session",
        "jbrain.coder.role": "sandbox",
        "jbrain.coder.build": "h1",
        "jbrain.coder.model": "qwen3.8-flash-next",
    }
    assert "ports" not in kw and "privileged" not in kw and "devices" not in kw
    assert container.started


def test_desktop_session_sandbox_shape(ops: CoderDockerOps, client: FakeClient) -> None:
    ops.run_session_sandbox(
        SID, "qwen3.8-flash-next", NET, "d1", desktop=True, context=262144
    )
    container = client.containers.created[0]
    kw = container.kwargs
    assert kw["environment"]["CODER_CONTEXT"] == "262144"
    assert kw["image"] == "jbrain2-coder-desktop:local"
    assert kw["entrypoint"] == ["/usr/local/bin/coder-relay"]
    assert kw["runtime"] == "runsc" and kw["read_only"] is True
    assert (kw["mem_limit"], kw["memswap_limit"]) == ("7g", "7g")
    assert kw["nano_cpus"] == 7_000_000_000 and kw["pids_limit"] == 1024
    assert kw["environment"]["CODER_DESKTOP"] == "1"
    assert kw["labels"]["jbrain.coder.desktop"] == "1"
    assert kw["labels"]["jbrain.coder.build"] == "d1"
    assert kw["cap_drop"] == ["ALL"] and "ports" not in kw
    assert container.started


@pytest.mark.parametrize(
    ("sid", "model", "context"),
    [("bad", "m", 65536), (SID, "-m", 65536), (SID, "m", 0), (SID, "m", 1 << 21)],
)
def test_session_sandbox_refuses_bad_values(
    ops: CoderDockerOps, client: FakeClient, sid: str, model: str, context: int
) -> None:
    with pytest.raises(ValueError):
        ops.run_session_sandbox(sid, model, NET, "h1", context=context)
    assert client.containers.created == []


def test_a_smoke_gateway_takes_the_address_its_mode_was_pushed_for(
    ops: CoderDockerOps, client: FakeClient
) -> None:
    client.networks.by_name[CORE] = core = _net(CORE, "10.230.0.0/24")
    client.containers.next = FakeContainer(f"jbc-{SID}-gw")
    client.containers.next.on_reload = _gw_attrs(CORE_IP)
    assert ops.run_gateway(SID, SECRET, NET, core_ip=CORE_IP) == CORE_IP
    env = client.containers.created[0].kwargs["environment"]
    # No relay listener for a smoke: only a session's gateway is told its address.
    assert "CODER_CORE_IP" not in env and "CODER_RELAY_SECRET" not in env
    assert client.containers.created[0].kwargs["labels"]["jbrain.coder.kind"] == "smoke"
    assert core.connect_kwargs == {"ipv4_address": CORE_IP}
    with pytest.raises(ValueError, match="coder_core address"):
        ops.run_gateway(SID, SECRET, NET, core_ip="10.230.0.3")


def test_core_gateways_are_the_labelled_gateways_holding_an_address(
    ops: CoderDockerOps, client: FakeClient
) -> None:
    def gw(sid: str, kind: str, ip: Any, role: str = "gw") -> FakeContainer:
        labels = {
            "jbrain.coder": sid,
            "jbrain.coder.kind": kind,
            "jbrain.coder.role": role,
        }
        return FakeContainer(f"jbc-{sid}-gw", labels, _gw_attrs(ip))

    client.containers.listed = [
        gw(SID, "session", "10.230.0.33"),
        gw("zyx987wvu65", "smoke", "10.230.0.34"),
        gw("qqq111rrr22", "session", ""),
        gw("ppp111rrr22", "session", None),
        gw("sss111rrr22", "session", "10.230.0.35", role="sandbox"),
        FakeContainer("bare", {"jbrain.coder.role": "gw"}, {}),
    ]
    assert ops.core_gateways() == [
        CoreGateway(SID, "session", "10.230.0.33"),
        CoreGateway("zyx987wvu65", "smoke", "10.230.0.34"),
    ]
    assert client.containers.list_calls[-1] == {
        "all": True,
        "filters": {"label": "jbrain.coder"},
    }


SYSTEM_ARGS = ["--systemd-cgroup", "--allow-suid", "--overlay2=root:self,size=2g"]


def test_a_session_owns_its_system_when_runsc_allows_it(
    ops: CoderDockerOps, client: FakeClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        client, "info", lambda: {"Runtimes": {"runsc": {"runtimeArgs": SYSTEM_ARGS}}}
    )
    ops.run_session_sandbox(SID, "qwen3.8-flash-next", NET, "h1")
    kw = client.containers.created[0].kwargs
    assert kw["read_only"] is False and kw["security_opt"] == []
    assert kw["cap_drop"] == ["ALL"]
    assert kw["cap_add"] == [
        "CHOWN",
        "DAC_OVERRIDE",
        "FOWNER",
        "FSETID",
        "SETUID",
        "SETGID",
    ]
    assert kw["runtime"] == "runsc" and kw["user"] == "coder"
    assert "privileged" not in kw and "devices" not in kw


def _raise() -> dict[str, Any]:
    raise RuntimeError("daemon down")


@pytest.mark.parametrize(
    "info",
    [
        lambda: {"Runtimes": {"runsc": {"runtimeArgs": ["--allow-suid"]}}},
        lambda: {
            "Runtimes": {"runsc": {"runtimeArgs": ["--overlay2=root:self,size=2g"]}}
        },
        lambda: {"Runtimes": {"runsc": {"runtimeArgs": "--allow-suid"}}},
        lambda: {"Runtimes": {"runsc": "x"}},
        lambda: {"Runtimes": None},
        _raise,
    ],
)
def test_any_doubt_keeps_the_root_read_only(
    ops: CoderDockerOps, client: FakeClient, monkeypatch: pytest.MonkeyPatch, info: Any
) -> None:
    monkeypatch.setattr(client, "info", info)
    ops.run_session_sandbox(SID, "qwen3.8-flash-next", NET, "h1")
    kw = client.containers.created[0].kwargs
    assert kw["read_only"] is True and kw["security_opt"] == ["no-new-privileges"]
    assert "cap_add" not in kw
