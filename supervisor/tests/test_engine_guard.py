"""The engine guard on every route that can START an engine container.

Gufo is the only on-box engine. A stopped Gufo was stopped for a reason (a held-box job,
the owner's Stop), so any route that starts a container — /start, and /restart, since
`docker restart` of a stopped container starts it — goes through one guard: never under
a one-shot or a held switch, never beside a retired engine (the standard `local-llm`
gateway, the Pooled `flash-next`) a box still runs until its next update removes it.
And no route starts, restarts or rebuilds a retired engine at all.
"""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from supervisor.app import create_app
from supervisor.config import Settings
from supervisor.gateway import ENGINE_UP_STATES, ContainerInfo, engine_up
from tests.conftest import AUTH, TOKEN, FakeGateway

RETIRED = ("local-llm", "flash-next")


def _add(gateway: FakeGateway, service: str, state: str) -> None:
    gateway.containers.append(
        ContainerInfo(
            service=service, state=state, health=None, started_at=None, image="i"
        )
    )


def test_the_up_predicate_counts_every_state_that_holds_memory() -> None:
    for state in ("running", "paused", "restarting"):
        assert engine_up(state)
    for state in ("exited", "created", "dead", "missing", ""):
        assert not engine_up(state)
    assert "restarting" in ENGINE_UP_STATES


# --- /restart -------------------------------------------------------------------


@pytest.mark.parametrize("state", ["exited", "created"])
def test_restart_refuses_a_stopped_engine(
    client: TestClient, gateway: FakeGateway, state: str
) -> None:
    _add(gateway, "gufo", state)

    resp = client.post("/restart", json={"service": "gufo"}, headers=AUTH)

    assert resp.status_code == 409
    assert "not running" in resp.json()["detail"]
    assert gateway.restarted == []


def test_restart_of_the_running_engine_passes(
    client: TestClient, gateway: FakeGateway
) -> None:
    _add(gateway, "gufo", "running")

    resp = client.post("/restart", json={"service": "gufo"}, headers=AUTH)

    assert resp.status_code == 202
    assert gateway.restarted == ["gufo"]


def test_restart_of_gufo_is_refused_beside_a_retired_engine(
    client: TestClient, gateway: FakeGateway
) -> None:
    _add(gateway, "gufo", "running")
    _add(gateway, "flash-next", "restarting")

    resp = client.post("/restart", json={"service": "gufo"}, headers=AUTH)

    assert resp.status_code == 409
    assert "flash-next is restarting" in resp.json()["detail"]
    assert gateway.restarted == []


def test_restart_of_an_engine_is_refused_during_a_oneshot(
    client: TestClient, gateway: FakeGateway
) -> None:
    _add(gateway, "gufo", "running")
    gateway.oneshot_running = "refresh"

    resp = client.post("/restart", json={"service": "gufo"}, headers=AUTH)

    assert resp.status_code == 409
    assert gateway.restarted == []


def test_restart_all_restarts_a_running_gufo_and_skips_the_retired(
    client: TestClient, gateway: FakeGateway
) -> None:
    _add(gateway, "gufo", "running")
    _add(gateway, "local-llm", "exited")

    resp = client.post("/restart", json={"service": "all"}, headers=AUTH)

    assert resp.status_code == 202
    assert "gufo" in gateway.restarted and "local-llm" not in gateway.restarted
    assert resp.json()["restarting"] == ["api", "gufo", "postgres", "supervisor"]


def test_restart_all_skips_a_stopped_gufo(
    client: TestClient, gateway: FakeGateway
) -> None:
    _add(gateway, "gufo", "exited")

    resp = client.post("/restart", json={"service": "all"}, headers=AUTH)

    assert resp.status_code == 202
    assert "gufo" not in gateway.restarted


def test_restart_all_skips_engines_the_guard_refuses(
    client: TestClient, gateway: FakeGateway
) -> None:
    _add(gateway, "gufo", "running")
    gateway.oneshot_running = "update"

    resp = client.post("/restart", json={"service": "all"}, headers=AUTH)

    assert resp.status_code == 202
    assert "gufo" not in gateway.restarted
    assert "api" in gateway.restarted


# --- /start ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "kind",
    [
        "update",
        "refresh",
        "rebuild",
        "provision",
        "image-provision",
        "gufo-probe",
        "export",
    ],
)
def test_start_refuses_an_engine_while_any_oneshot_runs(
    client: TestClient, gateway: FakeGateway, kind: str
) -> None:
    """An update/refresh/rebuild/provision drives the engine with docker directly; a
    start from here would race it."""
    _add(gateway, "gufo", "exited")
    if kind == "update":
        gateway.updater_running = True
    else:
        gateway.oneshot_running = kind

    resp = client.post("/start", json={"service": "gufo"}, headers=AUTH)

    assert resp.status_code == 409
    assert kind in resp.json()["detail"]
    assert gateway.started == []


@pytest.mark.parametrize("service", RETIRED)
@pytest.mark.parametrize("state", ["running", "paused", "restarting"])
def test_gufo_never_starts_beside_a_retired_engine_that_holds_memory(
    client: TestClient, gateway: FakeGateway, service: str, state: str
) -> None:
    """A crash-looping (restarting) engine re-allocates on every loop: it is up."""
    _add(gateway, service, state)
    _add(gateway, "gufo", "exited")

    resp = client.post("/start", json={"service": "gufo"}, headers=AUTH)

    assert resp.status_code == 409
    assert f"{service} is {state}" in resp.json()["detail"]
    assert gateway.started == []


def test_gufo_starts_beside_a_stopped_retired_engine(
    client: TestClient, gateway: FakeGateway
) -> None:
    _add(gateway, "local-llm", "exited")
    _add(gateway, "gufo", "exited")

    resp = client.post("/start", json={"service": "gufo"}, headers=AUTH)

    assert resp.status_code == 202
    assert gateway.started == ["gufo"]


@pytest.mark.parametrize("service", RETIRED)
@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/start", {}),
        ("/restart", {}),
        ("/rebuild", {}),
        ("/refresh", {}),
    ],
)
def test_a_retired_engine_is_refused_before_any_docker_call(
    client: TestClient,
    gateway: FakeGateway,
    service: str,
    path: str,
    body: dict[str, str],
) -> None:
    """Even with its container still on the box, nothing may start or rebuild one: it
    would run beside Gufo."""
    _add(gateway, service, "exited")

    resp = client.post(path, json={"service": service, **body}, headers=AUTH)

    assert resp.status_code == 404
    assert "retired engine" in resp.json()["detail"]
    assert gateway.started == [] and gateway.restarted == []
    assert gateway.oneshots_started == []


def test_a_retired_engine_can_still_be_stopped(
    client: TestClient, gateway: FakeGateway
) -> None:
    """Stopping a leftover only frees memory: Ops may, before the update does."""
    _add(gateway, "local-llm", "running")

    resp = client.post("/stop", json={"service": "local-llm"}, headers=AUTH)

    assert resp.status_code == 202


class _SlowStartGateway(FakeGateway):
    """A start that takes a moment to show as running — the window in which an
    unlocked guard lets a second start through."""

    def start(self, service: str) -> None:
        super().start(service)
        time.sleep(0.2)
        self.containers = [
            replace(c, state="running") if c.service == service else c
            for c in self.containers
        ]


def test_concurrent_engine_starts_are_serialised() -> None:
    """Two starts at once: the lock makes them one after the other, and the second
    sees the first's engine already up — a start of a running container is a no-op."""
    gateway = _SlowStartGateway(containers=[])
    _add(gateway, "gufo", "exited")
    app = create_app(Settings(supervisor_token=TOKEN), gateway, watch_api=False)
    barrier = threading.Barrier(2)
    order: list[float] = []

    def call() -> int:
        with TestClient(app) as c:
            barrier.wait()
            code = c.post("/start", json={"service": "gufo"}, headers=AUTH).status_code
            order.append(time.monotonic())
            return code

    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = sorted(f.result() for f in [pool.submit(call), pool.submit(call)])

    assert codes == [202, 202], codes
    assert gateway.started == ["gufo", "gufo"]
    assert abs(order[1] - order[0]) >= 0.15, "the second start waited for the first"


def _comfyui(gateway: FakeGateway, state: str) -> None:
    _add(gateway, "comfyui", state)


@pytest.mark.parametrize("state", ["exited", "created"])
def test_a_restart_only_if_running_never_starts_a_stopped_service(
    client: TestClient, gateway: FakeGateway, state: str
) -> None:
    """The api frees what ComfyUI's own free keeps; the owner's Stop still wins."""
    _comfyui(gateway, state)

    resp = client.post(
        "/restart", json={"service": "comfyui", "only_if_running": True}, headers=AUTH
    )

    assert resp.status_code == 409
    assert "not running" in resp.json()["detail"]
    assert gateway.restarted == []


def test_a_restart_only_if_running_restarts_a_running_service(
    client: TestClient, gateway: FakeGateway
) -> None:
    _comfyui(gateway, "running")

    resp = client.post(
        "/restart", json={"service": "comfyui", "only_if_running": True}, headers=AUTH
    )

    assert resp.status_code == 202
    assert gateway.restarted == ["comfyui"]


def test_a_plain_restart_still_starts_a_stopped_service(
    client: TestClient, gateway: FakeGateway
) -> None:
    _comfyui(gateway, "exited")

    resp = client.post("/restart", json={"service": "comfyui"}, headers=AUTH)

    assert resp.status_code == 202
    assert gateway.restarted == ["comfyui"]
