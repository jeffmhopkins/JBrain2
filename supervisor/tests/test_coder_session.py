"""The Coder session lifecycle (coder_session.py; CODER_SESSIONS_PLAN C2).

The orchestration against the smoke's fake docker boundary, extended with what a
session needs, then the HTTP routes through the real app. What is pinned: nothing but
the validated sid, secrets and model reaches docker; limits must be pushed first; the
live cap, the budget and the one-model rule hold; a failed create leaves nothing but
the disk; nothing that is not a session's is ever touched; and a sandbox is started
only after the disk step has proved its mount.
"""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING, Any

import pytest
from fastapi.testclient import TestClient

from supervisor.app import create_app
from supervisor.coder_docker import (
    CoderContainer,
    CoderNetwork,
    ExecResult,
    HelperUnavailableError,
)
from supervisor.coder_host import (
    CODER_BUILD_LABEL,
    CODER_DESKTOP_IMAGE,
    CODER_GW_IMAGE,
    EGRESS_WRITE_ARGV,
)
from supervisor.coder_netmode import EgressModes, parse_entry
from supervisor.coder_session import CoderSessions, SessionError
from supervisor.coder_smoke import CoderSmokes
from supervisor.config import Settings
from supervisor.gateway import CODER_IMAGE, HelperRun
from tests.conftest import AUTH, TOKEN, FakeGateway
from tests.test_coder_smoke import GOOD_INFO, PREFLIGHT, FakeOps

if TYPE_CHECKING:
    from supervisor.coder_host import SessionNet

SID = "abc123def45"
SID2 = "zyx987wvu65"
SID3 = "qqq111rrr22"
TOKEN_A = "A" * 42 + "_"
RELAY = "R" * 42 + "-"
MODEL = "qwen3.8-flash-next"
CORE_IP = "10.230.0.32"
GIB = 2**30


class SessionOps(FakeOps):
    def __init__(self) -> None:
        super().__init__()
        self.contexts: list[int] = []
        self.labels = {
            CODER_IMAGE: "h1",
            CODER_GW_IMAGE: "h1",
            CODER_DESKTOP_IMAGE: "d1",
        }
        self.images.add(CODER_DESKTOP_IMAGE)
        self.core_ips = ["10.230.0.2/24", "10.230.0.3/24"]
        self.helpers["disk_status"] = HelperRun(
            0, "size=21474836480\nblocks=100 free=40 bsize=4096\n", ""
        )
        self.helpers["disk_list"] = HelperRun(0, f"{SID} 21474836480\nbad 1\n", "")
        self.helpers["set_budget"] = HelperRun(0, "", "")
        self.helpers["disk_remove"] = HelperRun(0, "removed\n", "")

    def image_label(self, ref: str, key: str) -> str | None:
        assert key == CODER_BUILD_LABEL
        return self.labels.get(ref)

    def core_used_ips(self) -> list[str]:
        self._maybe_fail("core_used_ips")
        return list(self.core_ips)

    def create_network(self, sid: str, net: SessionNet, kind: str = "smoke") -> None:
        self.calls.append(("network", sid, str(net.subnet), kind))
        self._maybe_fail("create_network")
        self.networks.append(CoderNetwork(f"jbc{sid}", sid, kind, str(net.subnet)))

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
        self.calls.append(("gateway", sid, model_token, relay_secret, core_ip, build))
        self.gateway_desktop = desktop
        self._maybe_fail("run_gateway")
        self.session(sid, "gw", build=build or "")
        if core_ip:
            self.gw_ips[sid] = core_ip
        return core_ip or ""

    def run_session_sandbox(
        self,
        sid: str,
        model: str,
        net: SessionNet,
        build: str,
        desktop: bool = False,
        context: int = 65536,
    ) -> None:
        self.calls.append(("sandbox", sid, model, net.sandbox, build))
        self.contexts.append(context)
        if desktop:
            self.calls.append(("desktop", sid))
        self._maybe_fail("run_sandbox")
        self.session(sid, "sandbox", model=model, build=build, desktop=desktop)

    def session(
        self,
        sid: str,
        role: str,
        *,
        state: str = "running",
        model: str = "",
        build: str = "h1",
        kind: str = "session",
        exit_code: int | None = None,
        desktop: bool = False,
    ) -> None:
        name = f"jbc-{sid}" if role == "sandbox" else f"jbc-{sid}-gw"
        self.containers.append(
            CoderContainer(
                name, sid, kind, role, state, None, build, model, exit_code, desktop
            )
        )

    def live(self, sid: str, model: str = MODEL, *, desktop: bool = False) -> None:
        self.session(sid, "sandbox", model=model, desktop=desktop)
        self.session(sid, "gw")
        self.networks.append(CoderNetwork(f"jbc{sid}", sid, "session", None))


@pytest.fixture
def ops() -> SessionOps:
    return SessionOps()


@pytest.fixture
def sessions(ops: SessionOps) -> CoderSessions:
    made = CoderSessions(ops)
    made.set_limits(2, 20, 100)
    return made


def _code(info: pytest.ExceptionInfo[SessionError]) -> tuple[int, str]:
    return info.value.status, info.value.code


# --- create ----------------------------------------------------------------------


def test_create_builds_disk_network_gateway_sandbox_in_order(
    sessions: CoderSessions, ops: SessionOps
) -> None:
    assert sessions.create(SID, TOKEN_A, RELAY, MODEL) == {
        "sid": SID,
        "gateway_ip": CORE_IP,
        "sandbox_ip": "10.231.0.19",
        "created": True,
    }
    steps = [c for c in ops.calls if c[0] != "api_attach"]
    assert steps == [
        ("helper", "preflight", ()),
        ("helper", "disk_ensure", (SID, "20", "1000", "1000", "50", "100")),
        ("network", SID, "10.231.0.16/28", "session"),
        ("gateway", SID, TOKEN_A, RELAY, CORE_IP, "h1"),
        ("sandbox", SID, MODEL, "10.231.0.19", "h1"),
    ]
    # An api that sends no window gets the image config's own.
    assert ops.contexts == [65536]


def test_create_hands_the_sandbox_the_slot_s_window(
    sessions: CoderSessions, ops: SessionOps
) -> None:
    sessions.create(SID, TOKEN_A, RELAY, MODEL, context=1 << 20)
    assert ops.contexts == [1 << 20]


@pytest.mark.parametrize("context", [4095, (1 << 20) + 1, True])
def test_create_refuses_a_window_out_of_range(
    sessions: CoderSessions, ops: SessionOps, context: int
) -> None:
    with pytest.raises(ValueError, match="context"):
        sessions.create(SID, TOKEN_A, RELAY, MODEL, context=context)
    assert ops.calls == []


def test_create_lists_the_new_gateway_in_its_mode_before_it_starts(
    ops: SessionOps,
) -> None:
    modes = EgressModes(ops)
    sessions = CoderSessions(ops, modes=modes)
    sessions.set_limits(2, 20, 100)
    modes.set_table({SID: parse_entry("code", ["github.com"])})
    pushes_before = len(ops.exec_calls)
    sessions.create(SID, TOKEN_A, RELAY, MODEL)
    pushed = [
        stdin for argv, stdin in ops.exec_calls[pushes_before:] if argv[-1] == "modes"
    ]
    # The one push came before the gateway, with this session's own mode at its address.
    assert pushed == [f"{CORE_IP} code github.com\n".encode()]


def test_a_refused_mode_push_starts_no_gateway(
    sessions: CoderSessions, ops: SessionOps
) -> None:
    ops.execs[(*EGRESS_WRITE_ARGV, "modes")] = [ExecResult(1, b"", False)]
    with pytest.raises(SessionError) as info:
        sessions.create(SID, TOKEN_A, RELAY, MODEL)
    assert _code(info) == (500, "failed")
    assert not any(c[0] == "gateway" for c in ops.calls)


def test_create_refuses_until_limits_are_pushed(ops: SessionOps) -> None:
    sessions = CoderSessions(ops)
    assert sessions.limits is None
    with pytest.raises(SessionError) as info:
        sessions.create(SID, TOKEN_A, RELAY, MODEL)
    assert _code(info) == (503, "limits")
    assert ops.calls == []


@pytest.mark.parametrize(
    ("args", "match"),
    [
        (("bad", TOKEN_A, RELAY, MODEL), "sid"),
        ((SID, "short", RELAY, MODEL), "secret"),
        ((SID, TOKEN_A, RELAY + "=", MODEL), "secret"),
        ((SID, TOKEN_A, RELAY, "-model"), "model"),
    ],
)
def test_create_refuses_malformed_input_before_docker(
    sessions: CoderSessions,
    ops: SessionOps,
    args: tuple[str, str, str, str],
    match: str,
) -> None:
    with pytest.raises(ValueError, match=match):
        sessions.create(*args)
    assert ops.calls == []


@pytest.mark.parametrize(
    ("setup", "code"),
    [
        (lambda o: setattr(o, "info", {**GOOD_INFO, "Runtimes": {}}), "runtime"),
        (lambda o: o.images.discard(CODER_GW_IMAGE), "images"),
        (
            lambda o: o.helpers.update(
                preflight=HelperRun(0, PREFLIGHT.replace("ip6tables=1", "x"), "")
            ),
            "host",
        ),
        (
            lambda o: o.helpers.update(preflight=HelperUnavailableError("gone")),
            "host",
        ),
        (lambda o: setattr(o, "egress", False), "host"),
    ],
)
def test_an_unready_host_is_a_503_with_its_code(
    sessions: CoderSessions, ops: SessionOps, setup: Any, code: str
) -> None:
    setup(ops)
    with pytest.raises(SessionError) as info:
        sessions.create(SID, TOKEN_A, RELAY, MODEL)
    assert _code(info) == (503, code)
    assert not any(c[0] in ("network", "gateway", "sandbox") for c in ops.calls)


@pytest.mark.parametrize(
    ("result", "fragment"),
    [
        (HelperRun(4, "", ""), "free host disk"),
        (HelperRun(5, "", ""), "100 GB total"),
        (HelperRun(6, "", ""), "not the mountpoint"),
        (HelperRun(1, "", ""), "disk step failed"),
        (HelperRun(0, "nope", ""), "disk step failed"),
        (HelperRun(None, "", ""), "disk step failed"),
        (RuntimeError("boom"), "boom"),
    ],
)
def test_a_disk_refusal_is_a_503_and_nothing_is_started(
    sessions: CoderSessions, ops: SessionOps, result: Any, fragment: str
) -> None:
    ops.helpers["disk_ensure"] = result
    with pytest.raises(SessionError, match=fragment) as info:
        sessions.create(SID, TOKEN_A, RELAY, MODEL)
    assert _code(info) == (503, "disk")
    assert not any(c[0] in ("network", "gateway", "sandbox") for c in ops.calls)


def test_a_missing_helper_at_the_disk_step_is_a_host_503(
    sessions: CoderSessions, ops: SessionOps
) -> None:
    ops.helpers["disk_ensure"] = HelperUnavailableError("pull it")
    with pytest.raises(SessionError) as info:
        sessions.create(SID, TOKEN_A, RELAY, MODEL)
    assert _code(info) == (503, "host")


def test_live_cap(sessions: CoderSessions, ops: SessionOps) -> None:
    ops.live(SID2)
    ops.live(SID3)
    with pytest.raises(SessionError) as info:
        sessions.create(SID, TOKEN_A, RELAY, MODEL)
    assert _code(info) == (409, "live_cap")


def test_an_exited_session_is_not_live(
    sessions: CoderSessions, ops: SessionOps
) -> None:
    ops.live(SID2)
    ops.session(SID3, "sandbox", state="exited", model="other")
    out = sessions.create(SID, TOKEN_A, RELAY, MODEL)
    assert out["sid"] == SID
    assert out["created"] is True
    assert [c[:3] for c in ops.calls if c[0] == "sandbox"] == [("sandbox", SID, MODEL)]
    assert [c[:2] for c in ops.calls if c[0] == "gateway"] == [("gateway", SID)]


def test_the_slices_memory_budget_caps_live_sessions(
    sessions: CoderSessions, ops: SessionOps
) -> None:
    sessions.set_limits(8, 20, 100)
    ops.helpers["preflight"] = HelperRun(
        0, PREFLIGHT.replace("MemoryMax=16G", f"MemoryMax={12 * GIB}"), ""
    )
    ops.live(SID2)
    with pytest.raises(SessionError, match="memory budget") as info:
        sessions.create(SID, TOKEN_A, RELAY, MODEL)
    assert _code(info) == (409, "live_cap")


def test_one_model_at_a_time(sessions: CoderSessions, ops: SessionOps) -> None:
    ops.live(SID2, model="other-model")
    with pytest.raises(SessionError, match="other-model") as info:
        sessions.create(SID, TOKEN_A, RELAY, MODEL)
    assert _code(info) == (409, "model")


def test_a_sid_that_is_not_a_sessions_is_refused(
    sessions: CoderSessions, ops: SessionOps
) -> None:
    ops.session(SID, "gw", kind="smoke")
    with pytest.raises(SessionError) as info:
        sessions.create(SID, TOKEN_A, RELAY, MODEL)
    assert _code(info) == (409, "sid")
    assert ("rm", f"jbc-{SID}-gw") not in ops.calls


def test_a_running_session_is_not_created_twice(
    sessions: CoderSessions, ops: SessionOps
) -> None:
    ops.live(SID)
    with pytest.raises(SessionError) as info:
        sessions.create(SID, TOKEN_A, RELAY, MODEL)
    assert _code(info) == (409, "sid")


def test_leftovers_of_a_dead_session_are_cleared_but_not_its_disk(
    sessions: CoderSessions, ops: SessionOps
) -> None:
    ops.session(SID, "sandbox", state="exited", model=MODEL)
    ops.session(SID, "gw")
    ops.networks.append(CoderNetwork(f"jbc{SID}", SID, "session", None))
    sessions.create(SID, TOKEN_A, RELAY, MODEL)
    removals = [c for c in ops.calls if c[0] in ("rm", "rm_network")]
    assert removals == [
        ("rm", f"jbc-{SID}"),
        ("rm", f"jbc-{SID}-gw"),
        ("rm_network", SID),
    ]
    assert not any(c[:2] == ("helper", "disk_remove") for c in ops.calls)


def test_leftovers_that_will_not_go_fail_the_create(
    sessions: CoderSessions, ops: SessionOps
) -> None:
    ops.session(SID, "gw", state="exited")
    ops.fail[f"rm jbc-{SID}-gw"] = RuntimeError("stuck")
    with pytest.raises(SessionError, match="stuck") as info:
        sessions.create(SID, TOKEN_A, RELAY, MODEL)
    assert _code(info) == (500, "failed")


@pytest.mark.parametrize("step", ["create_network", "run_gateway", "run_sandbox"])
def test_a_failed_step_removes_what_was_built_but_never_the_disk(
    sessions: CoderSessions, ops: SessionOps, step: str
) -> None:
    ops.fail[step] = RuntimeError("daemon said no")
    with pytest.raises(SessionError, match="daemon said no") as info:
        sessions.create(SID, TOKEN_A, RELAY, MODEL)
    assert _code(info) == (500, "failed")
    assert [c for c in ops.containers if c.sid == SID] == []
    assert [n for n in ops.networks if n.sid == SID] == []
    assert not any(c[:2] == ("helper", "disk_remove") for c in ops.calls)


def test_a_cleanup_failure_is_reported_with_the_create_failure(
    sessions: CoderSessions, ops: SessionOps
) -> None:
    ops.fail["run_sandbox"] = RuntimeError("no runsc")
    ops.fail["remove_network"] = RuntimeError("busy")
    with pytest.raises(SessionError, match="cleanup: remove network"):
        sessions.create(SID, TOKEN_A, RELAY, MODEL)


def test_a_cleanup_that_cannot_list_is_reported(
    sessions: CoderSessions, ops: SessionOps
) -> None:
    ops.fail["run_gateway"] = RuntimeError("no")

    def fail_listing_after_the_gateway() -> None:
        ops.fail["list_networks"] = RuntimeError("daemon gone")

    original = ops.run_gateway

    def run_gateway(*args: Any, **kwargs: Any) -> str:
        fail_listing_after_the_gateway()
        return original(*args, **kwargs)

    ops.run_gateway = run_gateway  # type: ignore[method-assign]
    with pytest.raises(SessionError, match="cleanup: RuntimeError: daemon gone"):
        sessions.create(SID, TOKEN_A, RELAY, MODEL)


def test_no_free_subnet_or_core_address(
    sessions: CoderSessions, ops: SessionOps
) -> None:
    ops.subnets = ["10.231.0.0/16"]
    with pytest.raises(SessionError) as info:
        sessions.create(SID, TOKEN_A, RELAY, MODEL)
    assert _code(info) == (503, "host")
    ops.subnets = []
    ops.core_ips = [f"10.230.0.{n}/24" for n in range(32, 64)]
    with pytest.raises(SessionError, match="no free gateway address") as info:
        sessions.create(SID, TOKEN_A, RELAY, MODEL)
    assert _code(info) == (500, "failed")


def test_unlabelled_images_still_create(
    sessions: CoderSessions, ops: SessionOps
) -> None:
    ops.labels = {}
    sessions.create(SID, TOKEN_A, RELAY, MODEL)
    assert ("sandbox", SID, MODEL, "10.231.0.19", "unknown") in ops.calls


def test_a_busy_lock_is_a_503() -> None:
    lock = threading.Lock()
    lock.acquire()
    sessions = CoderSessions(SessionOps(), lock, lock_timeout_s=0.01)
    sessions.set_limits(2, 20, 100)
    for call in (
        lambda: sessions.create(SID, TOKEN_A, RELAY, MODEL),
        lambda: sessions.stop(SID),
        lambda: sessions.delete(SID),
        lambda: sessions.delete_disk(SID),
        lambda: sessions.set_budget(16),
    ):
        with pytest.raises(SessionError) as info:
            call()
        assert _code(info) == (503, "host")


def test_sessions_share_the_smokes_create_lock(ops: SessionOps) -> None:
    smokes = CoderSmokes(ops)
    sessions = CoderSessions(ops, smokes.create_lock, lock_timeout_s=0.01)
    sessions.set_limits(2, 20, 100)
    with smokes.create_lock, pytest.raises(SessionError):
        sessions.stop(SID)


# --- limits --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "limits",
    [(0, 20, 100), (9, 20, 100), (2, 4, 100), (2, 101, 500), (2, 20, 19), (2, 20, 501)],
)
def test_limits_have_hard_ceilings(
    sessions: CoderSessions, limits: tuple[int, int, int]
) -> None:
    with pytest.raises(ValueError, match="ceiling"):
        sessions.set_limits(*limits)


def test_disk_size_cannot_pass_the_total(sessions: CoderSessions) -> None:
    with pytest.raises(ValueError, match="exceeds"):
        sessions.set_limits(2, 50, 40)
    assert sessions.limits is not None and sessions.limits.disk_gb == 20


# --- stop, delete, orphan disks ------------------------------------------------------


def test_stop_removes_sandbox_gateway_network_and_keeps_the_disk(
    sessions: CoderSessions, ops: SessionOps
) -> None:
    ops.live(SID)
    ops.live(SID2)
    assert sessions.stop(SID) is True
    assert {c.sid for c in ops.containers} == {SID2}
    assert {n.sid for n in ops.networks} == {SID2}
    assert not any(c[0] == "helper" for c in ops.calls)
    assert sessions.stop(SID) is False


def test_stop_never_touches_another_kind(
    sessions: CoderSessions, ops: SessionOps
) -> None:
    ops.session(SID, "sandbox", kind="smoke")
    with pytest.raises(SessionError) as info:
        sessions.stop(SID)
    assert _code(info) == (409, "sid")
    assert not any(c[0] == "rm" for c in ops.calls)


def test_stop_only_removes_containers_the_listing_labels(
    sessions: CoderSessions, ops: SessionOps
) -> None:
    ops.containers.append(
        CoderContainer("not-ours", SID, "session", "sandbox", "running", None)
    )
    assert sessions.stop(SID) is False
    assert not any(c[0] == "rm" for c in ops.calls)


def test_a_stop_that_fails_is_a_500(sessions: CoderSessions, ops: SessionOps) -> None:
    ops.live(SID)
    ops.fail[f"rm jbc-{SID}"] = RuntimeError("stuck")
    with pytest.raises(SessionError, match="stuck") as info:
        sessions.stop(SID)
    assert _code(info) == (500, "failed")


def test_delete_stops_then_removes_the_disk(
    sessions: CoderSessions, ops: SessionOps
) -> None:
    ops.live(SID)
    assert sessions.delete(SID) is True
    assert ops.calls[-1] == ("helper", "disk_remove", (SID,))
    assert ops.containers == [] and ops.networks == []


def test_delete_reports_a_disk_only_session(
    sessions: CoderSessions, ops: SessionOps
) -> None:
    assert sessions.delete(SID) is True
    ops.helpers["disk_remove"] = HelperRun(0, "ok\n", "")
    assert sessions.delete(SID) is False


@pytest.mark.parametrize(
    "result", [HelperRun(1, "", ""), HelperRun(None, "", ""), RuntimeError("x")]
)
def test_a_disk_that_will_not_go_is_a_500(
    sessions: CoderSessions, ops: SessionOps, result: Any
) -> None:
    ops.helpers["disk_remove"] = result
    with pytest.raises(SessionError) as info:
        sessions.delete(SID)
    assert _code(info) == (500, "failed")


def test_delete_keeps_the_disk_when_the_stop_failed(
    sessions: CoderSessions, ops: SessionOps
) -> None:
    ops.live(SID)
    ops.fail["remove_network"] = RuntimeError("busy")
    with pytest.raises(SessionError):
        sessions.delete(SID)
    assert not any(c[:2] == ("helper", "disk_remove") for c in ops.calls)


def test_delete_never_touches_another_kinds_disk(
    sessions: CoderSessions, ops: SessionOps
) -> None:
    ops.networks.append(CoderNetwork(f"jbc{SID}", SID, "smoke", None))
    with pytest.raises(SessionError):
        sessions.delete(SID)
    assert not any(c[:2] == ("helper", "disk_remove") for c in ops.calls)


def test_an_orphan_disk_is_removed_only_without_containers(
    sessions: CoderSessions, ops: SessionOps
) -> None:
    assert sessions.delete_disk(SID) is True
    ops.live(SID)
    with pytest.raises(SessionError) as info:
        sessions.delete_disk(SID)
    assert _code(info) == (409, "sid")
    ops.containers = []
    with pytest.raises(SessionError):
        sessions.delete_disk(SID)


@pytest.mark.parametrize("call", ["stop", "delete", "delete_disk", "status"])
def test_a_bad_sid_never_reaches_docker(
    sessions: CoderSessions, ops: SessionOps, call: str
) -> None:
    with pytest.raises(ValueError):
        getattr(sessions, call)("../etc")
    assert ops.calls == []


# --- status, list --------------------------------------------------------------------


def test_status_of_a_running_session(sessions: CoderSessions, ops: SessionOps) -> None:
    ops.live(SID)
    assert sessions.status(SID) == {
        "sid": SID,
        "state": "running",
        "exit_code": None,
        "disk_used_bytes": 60 * 4096,
        "disk_size_bytes": 21474836480,
        "build_label_current": True,
    }


def test_status_caches_the_disk_numbers_for_a_minute(ops: SessionOps) -> None:
    """Polling a session's status must not start a privileged helper on every read."""
    now = [1000.0]
    sessions = CoderSessions(ops, clock=lambda: now[0])
    sessions.set_limits(2, 20, 100)
    ops.live(SID)

    def disk_runs() -> int:
        return sum(1 for c in ops.calls if c[:2] == ("helper", "disk_status"))

    first = sessions.status(SID)
    ops.helpers["disk_status"] = HelperRun(0, "size=7\n", "")
    assert sessions.status(SID) == first and disk_runs() == 1
    # The container state is never cached: only the disk numbers are.
    ops.containers.clear()
    assert sessions.status(SID)["state"] == "missing" and disk_runs() == 1
    now[0] += 61
    assert sessions.status(SID)["disk_size_bytes"] == 7 and disk_runs() == 2
    # A failed read is not cached, and stop, delete and create drop the entry.
    ops.helpers["disk_status"] = RuntimeError("no helper")
    now[0] += 61
    assert sessions.status(SID)["disk_size_bytes"] is None
    ops.helpers["disk_status"] = HelperRun(0, "size=9\n", "")
    assert sessions.status(SID)["disk_size_bytes"] == 9 and disk_runs() == 4
    sessions.stop(SID)
    ops.helpers["disk_status"] = HelperRun(0, "size=11\n", "")
    assert sessions.status(SID)["disk_size_bytes"] == 11
    sessions.delete(SID)
    ops.helpers["disk_status"] = HelperRun(0, "size=13\n", "")
    assert sessions.status(SID)["disk_size_bytes"] == 13
    sessions.create(SID, TOKEN_A, RELAY, MODEL)
    ops.helpers["disk_status"] = HelperRun(0, "size=15\n", "")
    assert sessions.status(SID)["disk_size_bytes"] == 15


def test_status_of_an_exited_outdated_session(
    sessions: CoderSessions, ops: SessionOps
) -> None:
    ops.session(SID, "sandbox", state="exited", exit_code=137)
    ops.session(SID, "gw", build="h0")
    ops.helpers["disk_status"] = HelperRun(0, "size=5\n", "")
    status = sessions.status(SID)
    assert (status["state"], status["exit_code"]) == ("exited", 137)
    assert status["build_label_current"] is False
    assert (status["disk_used_bytes"], status["disk_size_bytes"]) == (None, 5)


def test_status_when_nothing_is_there(sessions: CoderSessions, ops: SessionOps) -> None:
    ops.session(SID, "sandbox", kind="smoke", build="other")
    ops.helpers["disk_status"] = RuntimeError("no helper")
    assert sessions.status(SID) == {
        "sid": SID,
        "state": "missing",
        "exit_code": None,
        "disk_used_bytes": None,
        "disk_size_bytes": None,
        "build_label_current": True,
    }


def test_current_build_label_reads_both_images(
    sessions: CoderSessions, ops: SessionOps
) -> None:
    ops.labels = {CODER_IMAGE: "s1", CODER_DESKTOP_IMAGE: "d2"}
    assert sessions.current_build_label() == {
        "sandbox": "s1",
        "gw": "unknown",
        "desktop": "d2",
    }


def test_listing_has_kind_build_and_disks(
    sessions: CoderSessions, ops: SessionOps
) -> None:
    ops.live(SID)
    listing = sessions.listing()
    assert listing["disks"] == [{"sid": SID, "size_bytes": 21474836480}]
    assert {(c["kind"], c["build"]) for c in listing["containers"]} == {
        ("session", "h1")
    }
    assert listing["networks"] == [{"sid": SID, "name": f"jbc{SID}", "subnet": None}]


@pytest.mark.parametrize(
    "failure",
    [HelperRun(1, "", ""), RuntimeError("helper gone")],
    ids=["exit", "raise"],
)
def test_a_failed_disk_list_is_unknown_not_empty(
    sessions: CoderSessions, ops: SessionOps, failure: Any
) -> None:
    ops.live(SID)
    ops.helpers["disk_list"] = failure
    listing = sessions.listing()
    assert listing["disks"] is None
    assert {c["sid"] for c in listing["containers"]} == {SID}
    assert listing["networks"] == [{"sid": SID, "name": f"jbc{SID}", "subnet": None}]


def test_a_failed_container_list_fails_the_listing(
    sessions: CoderSessions, ops: SessionOps
) -> None:
    ops.fail["list_containers"] = RuntimeError("docker gone")
    with pytest.raises(RuntimeError):
        sessions.listing()


# --- budget --------------------------------------------------------------------------


def test_budget_is_applied_through_the_helper(
    sessions: CoderSessions, ops: SessionOps
) -> None:
    ops.live(SID)
    sessions.set_budget(7)
    assert ops.calls[-1] == ("helper", "set_budget", ("7",))


def test_budget_below_live_sessions_is_refused(
    sessions: CoderSessions, ops: SessionOps
) -> None:
    ops.live(SID)
    ops.live(SID2)
    with pytest.raises(SessionError) as info:
        sessions.set_budget(12)
    assert _code(info) == (409, "budget")
    assert not any(c[:2] == ("helper", "set_budget") for c in ops.calls)


@pytest.mark.parametrize("value", [0, 1025])
def test_budget_has_a_ceiling(sessions: CoderSessions, value: int) -> None:
    with pytest.raises(ValueError):
        sessions.set_budget(value)


@pytest.mark.parametrize("result", [HelperRun(1, "", ""), RuntimeError("x")])
def test_a_budget_the_host_refuses_is_a_503(
    sessions: CoderSessions, ops: SessionOps, result: Any
) -> None:
    ops.helpers["set_budget"] = result
    with pytest.raises(SessionError) as info:
        sessions.set_budget(16)
    assert _code(info) == (503, "host")


# --- HTTP ------------------------------------------------------------------------


@pytest.fixture
def client(sessions: CoderSessions, ops: SessionOps) -> TestClient:
    app = create_app(
        Settings(supervisor_token=TOKEN),
        FakeGateway([]),
        watch_api=False,
        smokes=CoderSmokes(ops),
        sessions=sessions,
    )
    return TestClient(app)


BODY = {
    "sid": SID,
    "model_token": TOKEN_A,
    "relay_secret": RELAY,
    "model": MODEL,
    "context": 262144,
}
LIMITS = {"max_live": 2, "disk_gb": 20, "disk_total_gb": 100}


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("POST", "/coder/session", BODY),
        ("POST", f"/coder/session/{SID}/stop", None),
        ("DELETE", f"/coder/session/{SID}", None),
        ("GET", f"/coder/session/{SID}", None),
        ("POST", "/coder/budget", {"memory_gb": 16}),
        ("POST", "/coder/limits", LIMITS),
        ("DELETE", f"/coder/disk/{SID}", None),
    ],
)
def test_every_session_route_needs_the_token(
    client: TestClient, ops: SessionOps, method: str, path: str, body: Any
) -> None:
    for headers in ({}, {"Authorization": "Bearer wrong"}):
        response = client.request(method, path, json=body, headers=headers)
        assert response.status_code == 401
    assert ops.calls == []


def test_session_routes_end_to_end(client: TestClient, ops: SessionOps) -> None:
    assert client.post("/coder/limits", json=LIMITS, headers=AUTH).json() == LIMITS
    response = client.post("/coder/session", json=BODY, headers=AUTH)
    assert (response.status_code, response.json()) == (
        201,
        {
            "sid": SID,
            "gateway_ip": CORE_IP,
            "sandbox_ip": "10.231.0.19",
            "created": True,
        },
    )
    response = client.post("/coder/session", json=BODY, headers=AUTH)
    assert (response.status_code, response.json()["code"]) == (409, "sid")
    assert ops.contexts == [BODY["context"]]
    status = client.get(f"/coder/session/{SID}", headers=AUTH).json()
    assert status["state"] == "running" and status["build_label_current"] is True
    listing = client.get("/coder/list", headers=AUTH).json()
    assert listing["disks"] == [{"sid": SID, "size_bytes": 21474836480}]
    assert {c["build"] for c in listing["containers"]} == {"h1"}
    assert client.post(
        "/coder/budget", json={"memory_gb": 16}, headers=AUTH
    ).json() == {"memory_gb": 16}
    response = client.post("/coder/budget", json={"memory_gb": 6}, headers=AUTH)
    assert (response.status_code, response.json()["code"]) == (409, "budget")
    response = client.delete(f"/coder/disk/{SID}", headers=AUTH)
    assert (response.status_code, response.json()["code"]) == (409, "sid")
    stop = client.post(f"/coder/session/{SID}/stop", headers=AUTH)
    assert stop.json() == {"stopped": True}
    assert client.get(f"/coder/session/{SID}", headers=AUTH).json()["state"] == (
        "missing"
    )
    assert client.delete(f"/coder/session/{SID}", headers=AUTH).json() == {
        "deleted": True
    }
    assert client.delete(f"/coder/disk/{SID}", headers=AUTH).json() == {"deleted": True}


def test_create_before_limits_is_a_coded_503(ops: SessionOps) -> None:
    app = create_app(
        Settings(supervisor_token=TOKEN),
        FakeGateway([]),
        watch_api=False,
        sessions=CoderSessions(ops),
    )
    response = TestClient(app).post("/coder/session", json=BODY, headers=AUTH)
    assert response.status_code == 503
    assert response.json() == {
        "detail": "the coder limits were never pushed",
        "code": "limits",
    }


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("POST", "/coder/session", {**BODY, "sid": "ABC"}),
        ("POST", "/coder/session", {**BODY, "model_token": "x" * 42 + "="}),
        ("POST", "/coder/session", {**BODY, "relay_secret": "short"}),
        ("POST", "/coder/session", {**BODY, "model": "../m"}),
        ("POST", "/coder/session", {**BODY, "image": "evil:latest"}),
        ("POST", "/coder/session", {**BODY, "context": 1024}),
        ("POST", "/coder/session", {**BODY, "context": (1 << 20) + 1}),
        ("POST", "/coder/session", {k: v for k, v in BODY.items() if k != "model"}),
        ("POST", "/coder/session/ABC/stop", None),
        ("DELETE", "/coder/session/abc", None),
        ("GET", "/coder/session/abc123def4%2F", None),
        ("DELETE", "/coder/disk/abc123def4_", None),
        ("POST", "/coder/budget", {"memory_gb": 0}),
        ("POST", "/coder/budget", {"memory_gb": 16, "extra": 1}),
        ("POST", "/coder/limits", {**LIMITS, "max_live": 9}),
        ("POST", "/coder/limits", {**LIMITS, "disk_gb": 101}),
        ("POST", "/coder/limits", {**LIMITS, "disk_total_gb": 19}),
        ("POST", "/coder/limits", {**LIMITS, "mem": 1}),
        ("POST", "/coder/limits", {**LIMITS, "disk_gb": 50, "disk_total_gb": 40}),
    ],
)
def test_malformed_requests_are_422_and_touch_nothing(
    client: TestClient, ops: SessionOps, method: str, path: str, body: Any
) -> None:
    response = client.request(method, path, json=body, headers=AUTH)
    assert response.status_code == 422
    assert ops.calls == []


def test_a_value_error_from_create_is_a_422() -> None:
    # The model checks first; the manager's own check answers the same way.
    app = create_app(
        Settings(supervisor_token=TOKEN),
        FakeGateway([]),
        watch_api=False,
        sessions=_Refusing(),  # type: ignore[arg-type]
    )
    response = TestClient(app).post("/coder/session", json=BODY, headers=AUTH)
    assert response.status_code == 422


class _Refusing:
    def create(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        raise ValueError("bad sid")


def test_session_routes_without_sessions_configured() -> None:
    app = create_app(Settings(supervisor_token=TOKEN), FakeGateway([]), watch_api=False)
    client = TestClient(app)
    assert client.get(f"/coder/session/{SID}", headers=AUTH).status_code == 503
    assert client.post("/coder/limits", json=LIMITS, headers=AUTH).status_code == 503


def test_a_failed_listing_is_a_503(client: TestClient, ops: SessionOps) -> None:
    ops.fail["list_networks"] = RuntimeError("docker gone")
    assert client.get("/coder/list", headers=AUTH).status_code == 503


def test_a_failed_disk_list_answers_disks_null(
    client: TestClient, ops: SessionOps
) -> None:
    ops.live(SID)
    ops.helpers["disk_list"] = RuntimeError("helper gone")
    resp = client.get("/coder/list", headers=AUTH)
    assert resp.status_code == 200
    assert resp.json()["disks"] is None
    assert {c["sid"] for c in resp.json()["containers"]} == {SID}


def test_a_running_desktop_probe_counts_against_the_budget(ops: SessionOps) -> None:
    held = {"gb": 0.0}
    sessions = CoderSessions(ops, reserved_gb=lambda: held["gb"])
    sessions.set_limits(8, 20, 100)
    ops.helpers["preflight"] = HelperRun(
        0, PREFLIGHT.replace("MemoryMax=16G", f"MemoryMax={12 * GIB}"), ""
    )
    held["gb"] = 12.0
    with pytest.raises(SessionError, match="memory budget") as info:
        sessions.create(SID, TOKEN_A, RELAY, MODEL)
    assert _code(info) == (409, "live_cap")
    held["gb"] = 0.0
    assert sessions.create(SID, TOKEN_A, RELAY, MODEL)["created"] is True


# --- the desktop (C6b) ---------------------------------------------------------------


def test_a_desktop_session_runs_the_desktop_build(
    sessions: CoderSessions, ops: SessionOps
) -> None:
    assert sessions.create(SID, TOKEN_A, RELAY, MODEL, desktop=True)["created"]
    sandbox = next(c for c in ops.calls if c[0] == "sandbox")
    assert sandbox[-1] == "d1"
    # Its gateway takes the desktop's larger completions (screenshots in the history).
    assert ops.gateway_desktop is True
    assert ("desktop", SID) in ops.calls
    assert sessions.status(SID)["build_label_current"] is True
    ops.labels[CODER_DESKTOP_IMAGE] = "d2"
    assert sessions.status(SID)["build_label_current"] is False


def test_a_plain_session_is_current_against_the_plain_build(
    sessions: CoderSessions, ops: SessionOps
) -> None:
    sessions.create(SID, TOKEN_A, RELAY, MODEL)
    assert ("desktop", SID) not in ops.calls
    ops.labels[CODER_DESKTOP_IMAGE] = "d2"
    assert sessions.status(SID)["build_label_current"] is True


def test_a_desktop_session_needs_the_desktop_image(
    sessions: CoderSessions, ops: SessionOps
) -> None:
    ops.images.discard(CODER_DESKTOP_IMAGE)
    with pytest.raises(SessionError, match="Ops → Update") as info:
        sessions.create(SID, TOKEN_A, RELAY, MODEL, desktop=True)
    assert _code(info) == (503, "image")
    assert not any(c[0] in ("network", "gateway", "sandbox") for c in ops.calls)
    assert sessions.create(SID, TOKEN_A, RELAY, MODEL)["created"] is True


def test_the_budget_charges_the_desktop(
    sessions: CoderSessions, ops: SessionOps
) -> None:
    sessions.set_limits(8, 20, 100)
    ops.helpers["preflight"] = HelperRun(
        0, PREFLIGHT.replace("MemoryMax=16G", f"MemoryMax={7 * GIB}"), ""
    )
    with pytest.raises(SessionError, match=r"another session \(7.25 GB\)") as info:
        sessions.create(SID, TOKEN_A, RELAY, MODEL, desktop=True)
    assert _code(info) == (409, "live_cap")
    assert sessions.create(SID, TOKEN_A, RELAY, MODEL)["created"] is True


def test_a_live_desktop_session_holds_its_larger_share(
    sessions: CoderSessions, ops: SessionOps
) -> None:
    sessions.set_limits(8, 20, 100)
    ops.helpers["preflight"] = HelperRun(
        0, PREFLIGHT.replace("MemoryMax=16G", f"MemoryMax={13 * GIB}"), ""
    )
    ops.live(SID2, desktop=True)
    with pytest.raises(SessionError, match="memory budget"):
        sessions.create(SID, TOKEN_A, RELAY, MODEL)
    with pytest.raises(SessionError, match=r"7\.25 GB") as info:
        sessions.set_budget(7)
    assert _code(info) == (409, "budget")
    sessions.set_budget(8)


def test_the_route_passes_the_desktop_switch(
    client: TestClient, ops: SessionOps
) -> None:
    client.post("/coder/limits", json=LIMITS, headers=AUTH)
    response = client.post(
        "/coder/session", json={**BODY, "desktop": True}, headers=AUTH
    )
    assert response.status_code == 201
    assert ("desktop", SID) in ops.calls
