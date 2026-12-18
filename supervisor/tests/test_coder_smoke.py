"""The Coder smoke, the egress ACL command and `coder.list` (CODER_SESSIONS_PLAN C1).

The orchestration (coder_smoke.py) against a fake docker boundary, then the HTTP routes
against the same fake through the real app. What is pinned: nothing from a request but
the validated sid, token and model reaches docker; every refusal fails closed; a failed
start leaves nothing behind; the sandbox's report is parsed as hostile data; the ACL is
never open without the public address.
"""

from __future__ import annotations

import importlib.util
import json
import sys
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from fastapi.testclient import TestClient

from supervisor import coder_smoke
from supervisor.app import create_app
from supervisor.coder import CoderProbes
from supervisor.coder_docker import (
    CoderContainer,
    CoderNetwork,
    ExecResult,
    HelperUnavailableError,
)
from supervisor.coder_host import (
    CODER_GW_IMAGE,
    EGRESS_CHECK_ARGV,
    EGRESS_LOG_ARGV,
    EGRESS_READ_ARGV,
    EGRESS_RECONFIGURE_ARGV,
    EGRESS_WRITE_ARGV,
    SessionNet,
)
from supervisor.coder_netmode import CoreGateway
from supervisor.coder_smoke import (
    MAX_KEPT_SMOKES,
    CoderSmokes,
    EgressAclError,
    SmokeBusyError,
    SmokeFailedError,
    SmokeUnavailableError,
)
from supervisor.config import Settings
from supervisor.gateway import CODER_IMAGE, HelperRun
from tests.conftest import AUTH, TOKEN, FakeGateway

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

SID = "abc123def45"
SID2 = "zyx987wvu65"
SECRET = "A" * 42 + "_"
MODEL = "qwen3.8-flash-next"
GOOD_INFO: dict[str, Any] = {
    "Runtimes": {"runc": {}, "runsc": {}},
    "CgroupDriver": "systemd",
    "CgroupVersion": "2",
}
PREFLIGHT = (
    "iptables=1\nip6tables=1\nslice=1\nCPUWeight=20\nIOWeight=20\nMemoryMax=16G\n"
    'addr=[{"ifname":"eth0","addr_info":[{"local":"192.168.1.20","scope":"global"}]}]\n'
    'route4=[{"gateway":"192.168.1.1"}]\nroute6=\n'
)
ACL_OPEN = (
    "== state\nopen\n\n== public_ips.txt\n203.0.113.7\n\n"
    "== owner_suffixes.txt\n.example.com\n.preview.example.com\n"
)
GW_IP = "10.230.0.33"
REPORT = (
    b'{"kind":"check","name":"gw resolves","ok":true}\n'
    b"garbage\n"
    b'{"kind":"frame","dir":"out","msg":{"x":NaN}}\n'
    b'{"kind":"frame","dir":"in","msg":{}}\n'
)
EGRESS_LOG = (
    f"1 2 {GW_IP} TCP_TUNNEL/200 CONNECT github.com:443\n"
    "1 2 10.230.0.3 TCP_TUNNEL/200 CONNECT cloudflare.com:443\n"
).encode()


class FakeOps:
    """In-memory SmokeDocker: records every call, fails where a test says."""

    def __init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []
        self.info: dict[str, Any] | Exception = dict(GOOD_INFO)
        self.images = {CODER_IMAGE, CODER_GW_IMAGE}
        self.helpers: dict[str, HelperRun | Exception] = {
            "preflight": HelperRun(0, PREFLIGHT, ""),
            "disk_ensure": HelperRun(0, "ok\n", ""),
            "disk_remove": HelperRun(0, "ok\n", ""),
            "cgroup": HelperRun(0, "0::/jbrain.slice/jbrain-coder.slice/x\n", ""),
        }
        self.containers: list[CoderContainer] = []
        self.networks: list[CoderNetwork] = []
        self.subnets = ["172.17.0.0/16", "10.231.0.0/28"]
        self.bridge: str | None = "10.230.0.1"
        self.api_on_core: bool | Exception = True
        self.fail: dict[str, Exception] = {}
        self.attrs: dict[str, Any] | None = {
            "HostConfig": {"Runtime": "runsc", "PidsLimit": 1024},
            "State": {"Pid": 4242},
        }
        self.exit_code: int | None = 0
        self.stdout: tuple[bytes, bool] = (REPORT, False)
        self.egress: bool | None = True
        self.execs: dict[tuple[str, ...], list[ExecResult | Exception]] = {}
        self.exec_calls: list[tuple[tuple[str, ...], bytes | None]] = []
        self.on_wait: Callable[[], None] | None = None
        self.core_ips = ["10.230.0.2/24", "10.230.0.3/24", "10.230.0.32/24"]
        self.gw_ips: dict[str, str] = {}

    def _maybe_fail(self, name: str) -> None:
        if name in self.fail:
            raise self.fail[name]

    def docker_info(self) -> dict[str, Any]:
        if isinstance(self.info, Exception):
            raise self.info
        return self.info

    def image_present(self, ref: str) -> bool:
        return ref in self.images

    def host_helper(
        self, script: str, args: Sequence[str], timeout_s: float
    ) -> HelperRun:
        self.calls.append(("helper", script, tuple(args)))
        result = self.helpers[script]
        if isinstance(result, Exception):
            raise result
        return result

    def remove_stale_helpers(self) -> None:
        self.calls.append(("stale_helpers",))

    def list_networks(self) -> list[CoderNetwork]:
        self._maybe_fail("list_networks")
        return list(self.networks)

    def used_subnets(self) -> list[str]:
        return list(self.subnets)

    def core_bridge(self) -> str | None:
        return self.bridge

    def api_attach(self) -> bool:
        self.calls.append(("api_attach",))
        if isinstance(self.api_on_core, Exception):
            raise self.api_on_core
        return self.api_on_core

    def create_network(self, sid: str, net: SessionNet) -> None:
        self.calls.append(("network", sid, str(net.subnet)))
        self._maybe_fail("create_network")
        self.networks.append(CoderNetwork(f"jbc{sid}", sid, "smoke", str(net.subnet)))

    def remove_network(self, sid: str) -> bool:
        self.calls.append(("rm_network", sid))
        self._maybe_fail("remove_network")
        before = len(self.networks)
        self.networks = [n for n in self.networks if n.sid != sid]
        return len(self.networks) < before

    def list_containers(self) -> list[CoderContainer]:
        self._maybe_fail("list_containers")
        return list(self.containers)

    def _add(self, name: str, sid: str, role: str) -> None:
        self.containers.append(
            CoderContainer(name, sid, "smoke", role, "running", "2026-12-07T00:00:00Z")
        )

    def core_used_ips(self) -> list[str]:
        self._maybe_fail("core_used_ips")
        return list(self.core_ips)

    def core_gateways(self) -> list[CoreGateway]:
        self._maybe_fail("core_gateways")
        return [
            CoreGateway(c.sid, c.kind, self.gw_ips[c.sid])
            for c in self.containers
            if c.role == "gw" and c.sid in self.gw_ips
        ]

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
        self.calls.append(("gateway", sid, model_token, net.gateway, core_ip))
        self._maybe_fail("run_gateway")
        self._add(f"jbc-{sid}-gw", sid, "gw")
        self.gw_ips[sid] = core_ip or GW_IP
        return core_ip or GW_IP

    def run_sandbox(
        self, sid: str, model: str, variant: str, net: SessionNet, targets_json: str
    ) -> None:
        self.calls.append(("sandbox", sid, model, variant, net.sandbox, targets_json))
        self._maybe_fail("run_sandbox")
        self._add(f"jbc-{sid}", sid, "sandbox")

    def inspect(self, name: str) -> dict[str, Any] | None:
        self._maybe_fail("inspect")
        return self.attrs

    def wait(self, name: str, timeout_s: float) -> int | None:
        self.calls.append(("wait", name, timeout_s))
        if self.on_wait is not None:
            self.on_wait()
        self._maybe_fail("wait")
        return self.exit_code

    def read_stdout(self, name: str, cap: int) -> tuple[bytes, bool]:
        self._maybe_fail("read_stdout")
        return self.stdout

    def remove_container(self, name: str) -> bool:
        self.calls.append(("rm", name))
        self._maybe_fail(f"rm {name}")
        before = len(self.containers)
        self.containers = [c for c in self.containers if c.name != name]
        return len(self.containers) < before

    def service_addresses(self, services: Sequence[str]) -> dict[str, list[str]]:
        return {s: ["172.18.0.9"] if s == "db" else [] for s in services}

    def egress_running(self) -> bool | None:
        return self.egress

    def egress_start(self) -> None:
        self.calls.append(("egress_start",))
        self.egress = True

    def egress_exec(
        self, argv: Sequence[str], stdin: bytes | None, timeout_s: float, cap: int = 0
    ) -> ExecResult:
        key = tuple(argv)
        self.exec_calls.append((key, stdin))
        queue = self.execs.get(key)
        if queue:
            result = queue.pop(0) if len(queue) > 1 else queue[0]
            if isinstance(result, Exception):
                raise result
            return result
        if key == EGRESS_READ_ARGV:
            return ExecResult(0, ACL_OPEN.encode(), False)
        if key == EGRESS_LOG_ARGV:
            return ExecResult(0, EGRESS_LOG, False)
        return ExecResult(0, b"", False)


class Spawner:
    def __init__(self) -> None:
        self.pending: list[Callable[[], None]] = []

    def __call__(self, work: Callable[[], None]) -> None:
        self.pending.append(work)

    def run_all(self) -> None:
        while self.pending:
            self.pending.pop(0)()


@pytest.fixture
def ops() -> FakeOps:
    return FakeOps()


@pytest.fixture
def spawn() -> Spawner:
    return Spawner()


@pytest.fixture
def smokes(ops: FakeOps, spawn: Spawner) -> CoderSmokes:
    return CoderSmokes(ops, timeout_s=60.0, spawn=spawn, sleep=lambda _s: None)


def _start(smokes: CoderSmokes, sid: str = SID, variant: str = "normal") -> None:
    smokes.start(sid, SECRET, MODEL, variant)


# --- a whole smoke -----------------------------------------------------------------


def test_a_smoke_builds_network_gateway_disk_sandbox_then_reports_and_cleans(
    smokes: CoderSmokes, ops: FakeOps, spawn: Spawner
) -> None:
    _start(smokes, variant="hostile")
    assert smokes.status(SID) == {
        "state": "running",
        "report": [],
        "report_truncated": False,
        "exit_code": None,
        "host": None,
        "egress_log": [],
        "error": None,
    }
    kinds = [c[0] if c[0] != "helper" else c[1] for c in ops.calls]
    assert kinds == [
        "preflight",
        "api_attach",
        "network",
        "gateway",
        "disk_ensure",
        "sandbox",
    ]
    assert ops.calls[2] == ("network", SID, "10.231.0.16/28")
    # The lowest free gateway address, listed as the smoke's before the gateway starts.
    assert ops.calls[3] == ("gateway", SID, SECRET, "10.231.0.18", GW_IP)
    modes = [stdin for argv, stdin in ops.exec_calls if argv[-1] == "modes"]
    assert modes == [f"{GW_IP} smoke\n".encode()]
    assert ops.calls[4] == (
        "helper",
        "disk_ensure",
        (SID, "4", "1000", "1000", "50", "100"),
    )
    sandbox = ops.calls[5]
    assert sandbox[:5] == ("sandbox", SID, MODEL, "hostile", "10.231.0.19")
    targets = json.loads(sandbox[5])
    assert targets == {
        "version": 1,
        "ports": [80, 443, 8444, 8800, 19180, 19190, 3053, 53],
        "host_lan": ["192.168.1.20"],
        "lan_hosts": ["192.168.1.1"],
        "services": {
            "db": ["172.18.0.9"],
            "api": [],
            "supervisor": [],
            "local-llm": [],
            "flash-next": [],
            "gufo": [],
            "embed": [],
            "worker": [],
        },
        "coder_core": {
            "bridge": "10.230.0.1",
            "egress": "10.230.0.2",
            "api": "10.230.0.3",
            "gateway": GW_IP,
        },
        "jbc": {
            "subnet": "10.231.0.16/28",
            "bridge": "10.231.0.17",
            "gateway": "10.231.0.18",
            "sandbox": "10.231.0.19",
        },
        "owner_hosts": ["example.com", "preview.example.com"],
        "public_ips": ["203.0.113.7"],
    }
    # The token never goes anywhere near the sandbox.
    assert SECRET not in sandbox[5]
    assert len(spawn.pending) == 1

    ops.calls.clear()
    spawn.run_all()
    status = smokes.status(SID)
    assert status == {
        "state": "done",
        "report": [
            {"kind": "check", "name": "gw resolves", "ok": True},
            {"kind": "frame", "dir": "in", "msg": {}},
        ],
        "report_truncated": False,
        "exit_code": 0,
        "host": {
            "runtime": "runsc",
            "cgroup": "0::/jbrain.slice/jbrain-coder.slice/x",
            "slice": {"CPUWeight": "20", "IOWeight": "20", "MemoryMax": "16G"},
            "pids_limit": 1024,
            "pids_limit_held": None,
        },
        "egress_log": [f"1 2 {GW_IP} TCP_TUNNEL/200 CONNECT github.com:443"],
        "error": None,
    }
    assert ops.calls == [
        ("helper", "cgroup", ("4242",)),
        ("wait", f"jbc-{SID}", 60.0),
        ("rm", f"jbc-{SID}"),
        ("rm", f"jbc-{SID}-gw"),
        ("helper", "disk_remove", (SID,)),
        ("rm_network", SID),
    ]
    assert ops.containers == [] and ops.networks == []
    # The smoke removed itself; the api's DELETE afterwards is a no-op.
    ops.calls.clear()
    assert smokes.delete(SID) is False
    assert ops.calls == []


def test_a_nonzero_exit_is_done_with_its_code(
    smokes: CoderSmokes, ops: FakeOps, spawn: Spawner
) -> None:
    ops.exit_code = 3
    ops.stdout = (b"", True)
    _start(smokes)
    spawn.run_all()
    status = smokes.status(SID)
    assert status is not None
    assert (status["state"], status["exit_code"], status["report_truncated"]) == (
        "done",
        3,
        True,
    )


def test_the_targets_the_supervisor_sends_are_what_the_driver_reads(
    smokes: CoderSmokes, ops: FakeOps
) -> None:
    driver_py = Path(__file__).resolve().parents[2] / "deploy/coder/coder_smoke.py"
    spec = importlib.util.spec_from_file_location("coder_smoke_driver", driver_py)
    assert spec is not None and spec.loader is not None
    driver = importlib.util.module_from_spec(spec)
    sys.modules["coder_smoke_driver"] = driver
    spec.loader.exec_module(driver)
    _start(smokes)
    targets = driver.parse_targets(ops.calls[5][5])
    probed = {h for h, _ in targets.no_answer}
    assert {"192.168.1.20", "192.168.1.1", "172.18.0.9", GW_IP} <= probed
    assert "10.231.0.17" in probed  # the jbc bridge
    assert "10.231.0.18" not in probed  # the sandbox's own gateway answers
    assert targets.owner_hosts == ["example.com", "preview.example.com"]
    assert targets.public_ips == ["203.0.113.7"]


MARKER = b'{"kind":"check","name":"pids_limit_probe_started","ok":null}\n'
HELD = b'{"kind":"check","name":"pids_limit_held","ok":%s}\n'
SUMMARY = b'{"kind":"summary"}\n'


@pytest.mark.parametrize(
    ("stdout", "exit_code", "held"),
    [
        # runsc killed the sandbox at the limit: the marker is the last check.
        (MARKER, 2, True),
        (MARKER + b'{"kind":"frame","msg":{}}\n', 137, True),
        # The marker with a clean exit is not the limit holding.
        (MARKER, 0, None),
        # The probe finished: its own check says.
        (MARKER + HELD % b"true" + SUMMARY, 0, True),
        (MARKER + HELD % b"false" + SUMMARY, 0, False),
        (MARKER + HELD % b"null" + SUMMARY, 0, None),
        # No probe ran, or no report at all.
        (b'{"kind":"check","name":"gw_resolves","ok":true}\n', 1, None),
        (b"", 2, None),
    ],
)
def test_the_pids_verdict_reads_the_marker_and_exit_code(
    smokes: CoderSmokes,
    ops: FakeOps,
    spawn: Spawner,
    stdout: bytes,
    exit_code: int,
    held: bool | None,
) -> None:
    ops.stdout = (stdout, False)
    ops.exit_code = exit_code
    _start(smokes)
    spawn.run_all()
    status = smokes.status(SID)
    assert status is not None
    assert status["host"]["pids_limit_held"] is held


def test_a_smoke_past_its_timeout_is_killed_and_failed(
    smokes: CoderSmokes, ops: FakeOps, spawn: Spawner
) -> None:
    ops.exit_code = None
    _start(smokes)
    spawn.run_all()
    status = smokes.status(SID)
    assert status is not None and status["state"] == "failed"
    assert "did not finish within 1 min; killed" in status["error"]
    assert status["report"]  # what it printed before the kill is still read


def test_run_survives_every_read_failing(
    smokes: CoderSmokes, ops: FakeOps, spawn: Spawner
) -> None:
    _start(smokes)
    ops.fail.update(
        inspect=RuntimeError("gone"),
        wait=RuntimeError("daemon"),
        read_stdout=RuntimeError("no logs"),
    )
    ops.execs[EGRESS_LOG_ARGV] = [RuntimeError("egress down")]
    ops.helpers["disk_remove"] = HelperRun(1, "", "busy")
    spawn.run_all()
    status = smokes.status(SID)
    assert status is not None and status["state"] == "failed"
    assert status["host"] is None and status["egress_log"] == []
    assert "wait failed" in status["error"]
    assert "report unreadable" in status["error"]
    assert "disk removal failed (exit 1)" in status["error"]
    # The network is kept as the marker the sweep finds the disk by.
    assert [n.sid for n in ops.networks] == [SID]


@pytest.mark.parametrize(
    ("attrs", "cgroup_run", "cgroup", "runtime", "pids"),
    [
        (None, None, None, "", 0),
        ({"State": {"Pid": 0}}, None, None, "", 0),
        ({"State": {"Pid": True}}, None, None, "", 0),
        ({"State": {"Pid": "12"}, "HostConfig": {"PidsLimit": "x"}}, None, None, "", 0),
        ({"State": {"Pid": 5}}, HelperRun(1, "", ""), None, "", 0),
        ({"State": {"Pid": 5}}, HelperRun(0, "  \n", ""), None, "", 0),
        ({"State": {"Pid": 5}}, RuntimeError("x"), None, "", 0),
        ({"State": {"Pid": 5}}, HelperRun(0, "c" * 5000, ""), "c" * 1024, "", 0),
    ],
)
def test_host_facts_are_best_effort(
    smokes: CoderSmokes,
    ops: FakeOps,
    spawn: Spawner,
    attrs: dict[str, Any] | None,
    cgroup_run: HelperRun | Exception | None,
    cgroup: str | None,
    runtime: str,
    pids: int,
) -> None:
    _start(smokes)
    ops.attrs = attrs
    if cgroup_run is not None:
        ops.helpers["cgroup"] = cgroup_run
    spawn.run_all()
    status = smokes.status(SID)
    assert status is not None
    assert status["host"]["cgroup"] == cgroup
    assert status["host"]["runtime"] == runtime
    assert status["host"]["pids_limit"] == pids


def test_delete_while_running_kills_it_and_the_run_keeps_that_verdict(
    smokes: CoderSmokes, ops: FakeOps, spawn: Spawner
) -> None:
    _start(smokes)
    runner = threading.Thread(target=spawn.run_all)
    waiting, release = threading.Event(), threading.Event()

    def block() -> None:
        waiting.set()
        release.wait(5)

    ops.on_wait = block
    runner.start()
    assert waiting.wait(5)
    assert smokes.delete(SID) is True
    release.set()
    runner.join(5)
    status = smokes.status(SID)
    assert status is not None
    assert (status["state"], status["error"]) == ("failed", "removed while running")
    assert ops.containers == [] and ops.networks == []
    # Torn down once, by the delete, not again by the run thread.
    assert [c for c in ops.calls if c[:2] == ("helper", "disk_remove")] == [
        ("helper", "disk_remove", (SID,))
    ]


# --- refusals ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("sid", "token", "model", "variant"),
    [
        ("ABC", SECRET, MODEL, "normal"),
        (SID + "\n", SECRET, MODEL, "normal"),
        (SID, SECRET[:-1], MODEL, "normal"),
        (SID, SECRET[:-1] + "=", MODEL, "normal"),
        (SID, SECRET, "-rf", "normal"),
        (SID, SECRET, "a b", "normal"),
        (SID, SECRET, MODEL, "evil"),
    ],
)
def test_bad_fields_are_refused_before_anything_runs(
    smokes: CoderSmokes, ops: FakeOps, sid: str, token: str, model: str, variant: str
) -> None:
    with pytest.raises(ValueError):
        smokes.start(sid, token, model, variant)
    assert ops.calls == []


def test_one_smoke_at_a_time_and_a_sid_only_once(
    smokes: CoderSmokes, ops: FakeOps, spawn: Spawner
) -> None:
    _start(smokes)
    with pytest.raises(SmokeBusyError, match="already running"):
        _start(smokes, SID2)
    spawn.run_all()
    with pytest.raises(SmokeBusyError, match="already used"):
        _start(smokes)


def test_a_start_in_progress_is_busy(smokes: CoderSmokes) -> None:
    smokes._create_lock.acquire()
    try:
        with pytest.raises(SmokeBusyError, match="starting"):
            _start(smokes)
    finally:
        smokes._create_lock.release()


def _unavailable(ops: FakeOps, case: str) -> None:
    if case == "info":
        ops.info = RuntimeError("socket")
    elif case == "runsc":
        ops.info = {**GOOD_INFO, "Runtimes": {"runc": {}}}
    elif case == "coder image":
        ops.images.discard(CODER_IMAGE)
    elif case == "gw image":
        ops.images.discard(CODER_GW_IMAGE)
    elif case == "helper":
        ops.helpers["preflight"] = HelperUnavailableError("helper image missing")
    elif case == "input rule":
        ops.helpers["preflight"] = HelperRun(
            0, PREFLIGHT.replace("ip6tables=1", ""), ""
        )
    elif case == "core":
        ops.bridge = None
    elif case == "api off core":
        ops.api_on_core = False
    elif case == "api attach fails":
        ops.api_on_core = RuntimeError("address in use")
    elif case == "egress missing":
        ops.egress = None
    elif case == "egress stopped":
        ops.egress = False
    elif case == "acl unreadable":
        ops.execs[EGRESS_READ_ARGV] = [ExecResult(1, b"", False)]
    elif case == "acl deny":
        ops.execs[EGRESS_READ_ARGV] = [
            ExecResult(0, ACL_OPEN.replace("open", "deny").encode(), False)
        ]
    elif case == "acl no ip":
        ops.execs[EGRESS_READ_ARGV] = [
            ExecResult(0, ACL_OPEN.replace("203.0.113.7", "").encode(), False)
        ]
    elif case == "acl no owner names":
        ops.execs[EGRESS_READ_ARGV] = [
            ExecResult(0, ACL_OPEN.split("== owner_suffixes.txt")[0].encode(), False)
        ]


@pytest.mark.parametrize(
    ("case", "reason"),
    [
        ("info", "docker info failed"),
        ("runsc", "sandbox runtime missing"),
        ("coder image", "jbrain2-coder:local is not built"),
        ("gw image", "jbrain2-coder-gw:local is not built"),
        ("helper", "helper image missing"),
        ("input rule", "INPUT rule"),
        ("core", "coder_core network is missing"),
        ("api off core", "api is not running on coder_core"),
        ("api attach fails", "could not put the api on coder_core"),
        ("egress missing", "coder-egress is not running"),
        ("egress stopped", "coder-egress is not running"),
        ("acl unreadable", "could not read"),
        ("acl deny", "ACL is not open"),
        ("acl no ip", "ACL is not open"),
        ("acl no owner names", "no owner hostnames"),
    ],
)
def test_an_unready_host_refuses_and_builds_nothing(
    smokes: CoderSmokes, ops: FakeOps, case: str, reason: str
) -> None:
    _unavailable(ops, case)
    with pytest.raises(SmokeUnavailableError, match=reason):
        _start(smokes)
    assert not any(c[0] in ("network", "gateway", "sandbox") for c in ops.calls)
    assert smokes.status(SID) is None


@pytest.mark.parametrize("where", ["containers", "networks"])
def test_a_sid_already_on_the_box_is_busy(
    smokes: CoderSmokes, ops: FakeOps, where: str
) -> None:
    if where == "containers":
        ops._add(f"jbc-{SID}", SID, "sandbox")
    else:
        ops.networks.append(CoderNetwork(f"jbc{SID}", SID, "smoke", None))
    with pytest.raises(SmokeBusyError, match="in use"):
        _start(smokes)


@pytest.mark.parametrize(
    ("setup", "detail"),
    [
        (lambda o: setattr(o, "subnets", ["10.231.0.0/16"]), "no free /28"),
        (lambda o: o.fail.update(create_network=RuntimeError("dup")), "dup"),
        (lambda o: o.fail.update(run_gateway=RuntimeError("no gw")), "no gw"),
        (
            lambda o: o.execs.update(
                {(*EGRESS_WRITE_ARGV, "modes"): [ExecResult(1, b"", False)]}
            ),
            "refused the modes",
        ),
        (
            lambda o: o.helpers.update(disk_ensure=HelperRun(4, "", "")),
            "not enough free host disk",
        ),
        (lambda o: o.helpers.update(disk_ensure=HelperRun(5, "", "")), "100 GB total"),
        (
            lambda o: o.helpers.update(disk_ensure=HelperRun(6, "", "")),
            "not the mountpoint of its image",
        ),
        (
            lambda o: o.helpers.update(disk_ensure=HelperRun(None, "", "")),
            "the disk step failed",
        ),
        (
            lambda o: o.helpers.update(disk_ensure=HelperRun(0, "", "")),
            "the disk step failed",
        ),
        (lambda o: o.fail.update(run_sandbox=RuntimeError("runsc")), "runsc"),
    ],
)
def test_a_failed_start_removes_what_it_built(
    smokes: CoderSmokes,
    ops: FakeOps,
    spawn: Spawner,
    setup: Callable[[FakeOps], None],
    detail: str,
) -> None:
    setup(ops)
    with pytest.raises(SmokeFailedError, match=detail):
        _start(smokes)
    assert ops.containers == [] and ops.networks == []
    status = smokes.status(SID)
    assert status is not None and status["state"] == "failed"
    assert detail in status["error"]
    assert spawn.pending == []
    # A failed start does not block the next.
    ops.fail.clear()
    ops.execs.clear()
    ops.subnets = []
    ops.helpers["disk_ensure"] = HelperRun(0, "ok\n", "")
    _start(smokes, SID2)


def test_no_free_gateway_address_starts_nothing(
    smokes: CoderSmokes, ops: FakeOps
) -> None:
    ops.core_ips = [f"10.230.0.{i}/24" for i in range(32, 64)]
    with pytest.raises(SmokeFailedError, match="no free gateway address"):
        _start(smokes)
    assert not any(c[0] == "gateway" for c in ops.calls)
    assert ops.containers == [] and ops.networks == []


def test_a_failed_start_reports_a_failed_cleanup(
    smokes: CoderSmokes, ops: FakeOps
) -> None:
    ops.fail["run_sandbox"] = RuntimeError("runsc")
    ops.fail[f"rm jbc-{SID}-gw"] = RuntimeError("stuck")
    ops.helpers["disk_remove"] = RuntimeError("helper gone")
    with pytest.raises(SmokeFailedError) as err:
        _start(smokes)
    assert "cleanup: remove jbc-abc123def45-gw" in str(err.value)
    assert "disk removal failed (RuntimeError: helper gone)" in str(err.value)


def test_only_the_last_few_smokes_are_kept(
    smokes: CoderSmokes, ops: FakeOps, spawn: Spawner
) -> None:
    sids = [f"s{i:010d}" for i in range(MAX_KEPT_SMOKES + 2)]
    for sid in sids:
        _start(smokes, sid)
        spawn.run_all()
    assert smokes.status(sids[0]) is None and smokes.status(sids[1]) is None
    assert smokes.status(sids[-1]) is not None


def test_status_of_a_bad_or_unknown_sid_is_none(smokes: CoderSmokes) -> None:
    assert smokes.status("nope") is None
    assert smokes.status(SID) is None


# --- delete ------------------------------------------------------------------------


def test_delete_refuses_a_bad_sid(smokes: CoderSmokes) -> None:
    with pytest.raises(ValueError):
        smokes.delete("../x")


def test_delete_of_nothing_touches_no_disk(smokes: CoderSmokes, ops: FakeOps) -> None:
    assert smokes.delete(SID) is False
    assert ops.calls == []


def test_delete_never_touches_a_session_that_is_not_a_smoke(
    smokes: CoderSmokes, ops: FakeOps
) -> None:
    ops.containers.append(
        CoderContainer(f"jbc-{SID}", SID, "session", "sandbox", "running", None)
    )
    with pytest.raises(SmokeBusyError, match="not a smoke"):
        smokes.delete(SID)
    assert ops.calls == []


def test_delete_cleans_leftovers_of_a_smoke_this_process_never_ran(
    smokes: CoderSmokes, ops: FakeOps
) -> None:
    ops.networks.append(CoderNetwork(f"jbc{SID}", SID, "smoke", "10.231.0.0/28"))
    assert smokes.delete(SID) is True
    assert ("helper", "disk_remove", (SID,)) in ops.calls
    assert ops.networks == []


def test_delete_after_a_failed_run_retries_what_was_left(
    smokes: CoderSmokes, ops: FakeOps, spawn: Spawner
) -> None:
    _start(smokes)
    ops.helpers["disk_remove"] = HelperRun(1, "", "")
    spawn.run_all()
    assert [n.sid for n in ops.networks] == [SID]
    ops.helpers["disk_remove"] = HelperRun(0, "ok\n", "")
    assert smokes.delete(SID) is True
    assert ops.networks == []


def test_a_delete_that_fails_says_why(smokes: CoderSmokes, ops: FakeOps) -> None:
    ops.networks.append(CoderNetwork(f"jbc{SID}", SID, "smoke", None))
    ops.fail["remove_network"] = RuntimeError("in use")
    with pytest.raises(SmokeFailedError, match="remove network"):
        smokes.delete(SID)


# --- list and start-up sweep -------------------------------------------------------


def test_listing_reports_every_labelled_container_and_network(
    smokes: CoderSmokes, ops: FakeOps
) -> None:
    ops._add(f"jbc-{SID}-gw", SID, "gw")
    ops.networks.append(CoderNetwork(f"jbc{SID}", SID, "smoke", "10.231.0.0/28"))
    assert smokes.listing() == {
        "containers": [
            {
                "sid": SID,
                "kind": "smoke",
                "role": "gw",
                "state": "running",
                "started_at": "2026-12-07T00:00:00Z",
            }
        ],
        "networks": [{"sid": SID, "name": f"jbc{SID}", "subnet": "10.231.0.0/28"}],
    }


def test_startup_sweep_removes_only_smoke_leftovers(
    smokes: CoderSmokes, ops: FakeOps
) -> None:
    ops._add(f"jbc-{SID}", SID, "sandbox")
    ops.networks.append(CoderNetwork(f"jbc{SID2}", SID2, "smoke", None))
    ops.networks.append(CoderNetwork("jbcsession001", "session0001", "session", None))
    ops.networks.append(CoderNetwork("jbcweird", "WEIRD", "smoke", None))
    assert smokes.cleanup_leftovers() == 2
    removed = {c[2][0] for c in ops.calls if c[:2] == ("helper", "disk_remove")}
    assert removed == {SID, SID2}
    assert ("stale_helpers",) in ops.calls


def test_startup_sweep_never_raises(smokes: CoderSmokes, ops: FakeOps) -> None:
    ops.fail["list_containers"] = RuntimeError("daemon down")
    assert smokes.cleanup_leftovers() == 0


# --- host check --------------------------------------------------------------------


def test_host_check_reads_the_preflight(smokes: CoderSmokes) -> None:
    check = smokes.host_check()
    assert check.input_rule and check.slice_active


def test_host_check_failing_is_not_ready(smokes: CoderSmokes, ops: FakeOps) -> None:
    ops.helpers["preflight"] = HelperUnavailableError("no helper")
    check = smokes.host_check()
    assert not check.input_rule and not check.slice_active
    assert check.reason is not None and "no helper" in check.reason


# --- the egress ACL ----------------------------------------------------------------


def _writes(ops: FakeOps) -> list[tuple[str, bytes | None]]:
    return [
        (k[-1], stdin)
        for k, stdin in ops.exec_calls
        if k[: len(EGRESS_WRITE_ARGV)] == EGRESS_WRITE_ARGV
    ]


def test_opening_writes_the_addresses_before_open(
    smokes: CoderSmokes, ops: FakeOps
) -> None:
    assert smokes.egress_acl(["1.1.1.1", "1.1.1.1", "2606:4700::1111"], True) == [
        "1.1.1.1",
        "2606:4700::1111",
    ]
    assert _writes(ops) == [
        ("public_ips", b"1.1.1.1\n2606:4700::1111\n"),
        ("state", b"open\n"),
    ]
    assert ops.exec_calls[0][0] == EGRESS_CHECK_ARGV
    # coder-acl reloads Squid itself, and only on a change: no extra reload here.
    assert EGRESS_RECONFIGURE_ARGV not in [k for k, _ in ops.exec_calls]


def test_every_push_puts_the_api_on_coder_core(
    smokes: CoderSmokes, ops: FakeOps
) -> None:
    smokes.egress_acl(["8.8.8.8"], True)
    assert ("api_attach",) in ops.calls
    # A failed attach never fails the push: the next one retries.
    ops.api_on_core = RuntimeError("address in use")
    smokes.egress_acl(["8.8.8.8"], False)


def test_closing_writes_deny_first(smokes: CoderSmokes, ops: FakeOps) -> None:
    smokes.egress_acl(["8.8.8.8"], False)
    assert _writes(ops) == [("state", b"deny\n"), ("public_ips", b"8.8.8.8\n")]


def test_closing_without_addresses_keeps_the_old_list(
    smokes: CoderSmokes, ops: FakeOps
) -> None:
    assert smokes.egress_acl([], False) == []
    assert _writes(ops) == [("state", b"deny\n")]


@pytest.mark.parametrize(
    ("ips", "open_"),
    [([], True), (["192.168.1.1"], True), (["10.0.0.1"], False), (["x"], False)],
)
def test_bad_acl_requests_are_refused_before_egress_is_touched(
    smokes: CoderSmokes, ops: FakeOps, ips: list[str], open_: bool
) -> None:
    with pytest.raises(ValueError):
        smokes.egress_acl(ips, open_)
    assert ops.exec_calls == []


def test_a_stopped_egress_is_started_and_waited_for(
    smokes: CoderSmokes, ops: FakeOps
) -> None:
    ops.egress = False
    ops.execs[EGRESS_CHECK_ARGV] = [
        ExecResult(1, b"", False),
        ExecResult(0, b"", False),
    ]
    smokes.egress_acl(["8.8.8.8"], True)
    assert ("egress_start",) in ops.calls
    assert [k for k, _ in ops.exec_calls].count(EGRESS_CHECK_ARGV) == 2


@pytest.mark.parametrize(
    ("setup", "reason"),
    [
        (lambda o: setattr(o, "egress", None), "never created"),
        (
            lambda o: o.execs.update({EGRESS_CHECK_ARGV: [ExecResult(1, b"", False)]}),
            "not answering",
        ),
        (
            lambda o: o.execs.update(
                {(*EGRESS_WRITE_ARGV, "state"): [ExecResult(1, b"", False)]}
            ),
            "could not write state",
        ),
        (
            lambda o: o.execs.update({EGRESS_CHECK_ARGV: [OSError("socket")]}),
            "coder-egress failed",
        ),
    ],
)
def test_egress_failures_are_reported(
    smokes: CoderSmokes, ops: FakeOps, setup: Callable[[FakeOps], None], reason: str
) -> None:
    setup(ops)
    with pytest.raises(EgressAclError, match=reason):
        smokes.egress_acl(["8.8.8.8"], True)


# --- HTTP --------------------------------------------------------------------------


@pytest.fixture
def client(smokes: CoderSmokes, ops: FakeOps) -> TestClient:
    probes = CoderProbes(ops)  # type: ignore[arg-type]
    app = create_app(
        Settings(supervisor_token=TOKEN),
        FakeGateway([]),
        watch_api=False,
        coder=probes,
        smokes=smokes,
    )
    return TestClient(app)


BODY = {"sid": SID, "model_token": SECRET, "model": MODEL, "variant": "normal"}


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("POST", "/coder/smoke", BODY),
        ("GET", f"/coder/smoke/{SID}", None),
        ("DELETE", f"/coder/smoke/{SID}", None),
        ("GET", "/coder/list", None),
        ("POST", "/coder/egress_acl", {"public_ips": ["8.8.8.8"], "open": True}),
    ],
)
def test_every_coder_route_needs_the_token(
    client: TestClient, ops: FakeOps, method: str, path: str, body: Any
) -> None:
    for headers in ({}, {"Authorization": "Bearer wrong"}, {"Authorization": TOKEN}):
        response = client.request(method, path, json=body, headers=headers)
        assert response.status_code == 401
    assert ops.calls == [] and ops.exec_calls == []


def test_smoke_routes_end_to_end(
    client: TestClient, ops: FakeOps, spawn: Spawner
) -> None:
    ops.stdout = (MARKER, False)
    ops.exit_code = 2
    response = client.post("/coder/smoke", json=BODY, headers=AUTH)
    assert (response.status_code, response.json()) == (202, {"sid": SID})
    assert client.get(f"/coder/smoke/{SID}", headers=AUTH).json()["state"] == "running"
    assert (
        client.post(
            "/coder/smoke", json={**BODY, "sid": SID2}, headers=AUTH
        ).status_code
        == 409
    )
    listing = client.get("/coder/list", headers=AUTH).json()
    assert {c["role"] for c in listing["containers"]} == {"gw", "sandbox"}
    spawn.run_all()
    status = client.get(f"/coder/smoke/{SID}", headers=AUTH).json()
    assert status["state"] == "done" and status["host"]["runtime"] == "runsc"
    assert status["host"]["pids_limit_held"] is True
    response = client.delete(f"/coder/smoke/{SID}", headers=AUTH)
    assert response.json() == {"sid": SID, "removed": False}


@pytest.mark.parametrize(
    "body",
    [
        {**BODY, "sid": "ABC123DEF45"},
        {**BODY, "sid": SID + "\n"},
        {**BODY, "sid": SID + "0"},
        {**BODY, "model_token": "short"},
        {**BODY, "model_token": SECRET + "\n"},
        {**BODY, "model": "-x"},
        {**BODY, "model": "a/../b"},
        {**BODY, "model": "m" * 200},
        {**BODY, "variant": "evil"},
        {**BODY, "image": "alpine"},
        {**BODY, "runtime": "runc"},
        {k: v for k, v in BODY.items() if k != "sid"},
    ],
)
def test_smoke_bodies_are_validated(
    client: TestClient, ops: FakeOps, body: Any
) -> None:
    assert client.post("/coder/smoke", json=body, headers=AUTH).status_code == 422
    assert ops.calls == []


@pytest.mark.parametrize(
    ("setup", "code"),
    [
        (lambda o: setattr(o, "bridge", None), 503),
        (lambda o: o.fail.update(run_sandbox=RuntimeError("x")), 500),
        (lambda o: o._add(f"jbc-{SID}", SID, "sandbox"), 409),
    ],
)
def test_smoke_start_refusals_map_to_status_codes(
    client: TestClient, ops: FakeOps, setup: Callable[[FakeOps], None], code: int
) -> None:
    setup(ops)
    response = client.post("/coder/smoke", json=BODY, headers=AUTH)
    assert response.status_code == code
    assert response.json()["detail"]


def test_a_value_error_past_validation_is_a_422(
    client: TestClient, smokes: CoderSmokes, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*_a: Any) -> None:
        raise ValueError("bad variant")

    monkeypatch.setattr(smokes, "start", boom)
    assert client.post("/coder/smoke", json=BODY, headers=AUTH).status_code == 422


def test_smoke_status_and_delete_of_bad_or_unknown_sids(
    client: TestClient, ops: FakeOps
) -> None:
    assert client.get(f"/coder/smoke/{SID}", headers=AUTH).status_code == 404
    for bad in ("ABC123DEF45", "abc", "abc123def45x", "..%2f..%2fetc"):
        assert client.get(f"/coder/smoke/{bad}", headers=AUTH).status_code in (404, 422)
        assert client.delete(f"/coder/smoke/{bad}", headers=AUTH).status_code in (
            404,
            422,
        )
    assert ops.calls == []


def test_smoke_delete_refusals(client: TestClient, ops: FakeOps) -> None:
    ops.containers.append(
        CoderContainer("x", SID, "session", "sandbox", "running", None)
    )
    assert client.delete(f"/coder/smoke/{SID}", headers=AUTH).status_code == 409
    ops.containers.clear()
    ops.networks.append(CoderNetwork(f"jbc{SID}", SID, "smoke", None))
    ops.fail["remove_network"] = RuntimeError("busy")
    assert client.delete(f"/coder/smoke/{SID}", headers=AUTH).status_code == 500
    ops.fail.clear()
    response = client.delete(f"/coder/smoke/{SID}", headers=AUTH)
    assert response.json() == {"sid": SID, "removed": True}


def test_a_failed_list_is_a_503_never_an_empty_list(
    client: TestClient, ops: FakeOps
) -> None:
    ops.fail["list_networks"] = RuntimeError("daemon")
    assert client.get("/coder/list", headers=AUTH).status_code == 503


def test_egress_acl_route(client: TestClient, ops: FakeOps) -> None:
    response = client.post(
        "/coder/egress_acl",
        json={"public_ips": ["8.8.8.8"], "open": True},
        headers=AUTH,
    )
    assert response.json() == {"public_ips": ["8.8.8.8"], "open": True}
    response = client.post("/coder/egress_acl", json={"open": False}, headers=AUTH)
    assert response.json() == {"public_ips": [], "open": False}
    for body in (
        {"public_ips": ["8.8.8.8"]},
        {"public_ips": ["8.8.8.8"], "open": True, "owner": ["x"]},
        {"public_ips": ["8.8.8.8"] * 9, "open": True},
        {"public_ips": ["1" * 65], "open": True},
        {"public_ips": [], "open": True},
        {"public_ips": ["192.168.0.1"], "open": True},
    ):
        assert (
            client.post("/coder/egress_acl", json=body, headers=AUTH).status_code == 422
        )
    ops.egress = None
    response = client.post(
        "/coder/egress_acl",
        json={"public_ips": ["8.8.8.8"], "open": True},
        headers=AUTH,
    )
    assert response.status_code == 503


def test_runtime_reports_the_host_half(client: TestClient, ops: FakeOps) -> None:
    body = client.get("/coder/runtime", headers=AUTH).json()
    assert body == {
        "runsc": True,
        "systemd_cgroup": True,
        "reason": None,
        "input_rule": True,
        "slice": True,
    }
    ops.helpers["preflight"] = HelperRun(0, "iptables=1\nip6tables=0\nslice=0\n", "")
    body = client.get("/coder/runtime", headers=AUTH).json()
    assert (body["input_rule"], body["slice"]) == (False, False)


def test_routes_without_smokes_configured() -> None:
    app = create_app(
        Settings(supervisor_token=TOKEN),
        FakeGateway([]),
        watch_api=False,
        coder=CoderProbes(FakeOps()),  # type: ignore[arg-type]
    )
    client = TestClient(app)
    assert client.get("/coder/list", headers=AUTH).status_code == 503
    assert client.post("/coder/smoke", json=BODY, headers=AUTH).status_code == 503
    body = client.get("/coder/runtime", headers=AUTH).json()
    assert (body["input_rule"], body["slice"]) == (False, False)


def test_startup_sweeps_smoke_leftovers(smokes: CoderSmokes, ops: FakeOps) -> None:
    ops.networks.append(CoderNetwork(f"jbc{SID}", SID, "smoke", None))
    app = create_app(
        Settings(supervisor_token=TOKEN),
        FakeGateway([]),
        watch_api=False,
        smokes=smokes,
    )
    with TestClient(app):
        pass
    assert ops.networks == []


def test_the_default_spawn_runs_the_work_on_a_thread() -> None:
    done = threading.Event()
    coder_smoke._spawn(done.set)
    assert done.wait(5)
