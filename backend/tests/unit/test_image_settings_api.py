"""The /api/settings/image surface — owner-only status + free for the ComfyUI
image service — with the gateway faked (no network, no GPU)."""

import asyncio
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jbrain.auth import service as auth_service
from jbrain.config import Settings
from jbrain.image_gen import catalog
from jbrain.image_gen.gateway import ComfyUiGatewayError, GatewayStatus
from jbrain.main import create_app
from tests.unit.fakes import FakeAuthRepo, FakeSettingsStore


def _settings(**kw: Any) -> Settings:
    kw.setdefault("secure_cookies", False)
    kw.setdefault("database_url", "postgresql+asyncpg://nobody@localhost:1/none")
    return Settings(**kw)


class _FakeGateway:
    """In-memory stand-in for ComfyUiGatewayClient."""

    def __init__(
        self, status: GatewayStatus, *, fail_free: bool = False, fail_interrupt: bool = False
    ) -> None:
        self._status = status
        self.fail_free = fail_free
        self.fail_interrupt = fail_interrupt
        self.freed = False
        self.interrupted = False

    async def status(self) -> GatewayStatus:
        return self._status

    async def free(self, *, unload_models: bool = True, free_memory: bool = True) -> None:
        if self.fail_free:
            raise ComfyUiGatewayError("boom")
        self.freed = True

    async def interrupt(self) -> None:
        if self.fail_interrupt:
            raise ComfyUiGatewayError("boom")
        self.interrupted = True


@pytest.fixture
def client() -> Iterator[tuple[TestClient, FastAPI]]:
    app = create_app(_settings())
    with TestClient(app) as test_client:
        app.state.auth_repo = FakeAuthRepo()
        key = asyncio.run(auth_service.rotate_owner_key(app.state.auth_repo))
        assert (
            test_client.post(
                "/api/auth/session", json={"owner_key": key, "device_label": "t"}
            ).status_code
            == 204
        )
        yield test_client, app


def _enable(app: FastAPI, gateway: _FakeGateway, models_dir: str = "") -> None:
    """Flip image hosting on for one test (SettingsDep reads app.state.settings)."""
    app.state.settings = _settings(
        comfyui_url="http://comfyui:8188", comfyui_models_dir=models_dir or "/nonexistent"
    )
    app.state.comfyui_gateway = gateway


def _provision(root: Path, model_id: str) -> str:
    """Put a model's weight files on disk — what makes it installed."""
    model = catalog.get(model_id)
    assert model is not None
    for f in model.files:
        (root / f.dest_subdir).mkdir(parents=True, exist_ok=True)
        (root / f.dest_subdir / Path(f.repo_path).name).write_bytes(b"w")
    return str(root)


def test_requires_auth() -> None:
    app = create_app(_settings())
    with TestClient(app) as anon:
        app.state.auth_repo = FakeAuthRepo()
        assert anon.get("/api/settings/image").status_code == 401


def test_disabled_lists_catalog_but_reports_off(client: tuple[TestClient, FastAPI]) -> None:
    test_client, _ = client
    body = test_client.get("/api/settings/image").json()
    assert body["enabled"] is False and body["reachable"] is False
    assert body["memory"] is None
    # The catalog is still shown (so the operator sees what they could provision),
    # but nothing is enabled and disk sizes are absent off-box.
    ids = {m["id"] for m in body["models"]}
    assert {"flux2-klein-4b", "flux2-klein-4b-edit"} <= ids
    assert all(m["enabled"] is False and m["disk_gb"] is None for m in body["models"])
    # A probe-only model is not listed: it would read as missing on every box and keep the
    # Download row up, which the recommended-set download could never clear.
    assert ids.isdisjoint(catalog.probe_only_ids())


def test_free_409_when_disabled(client: tuple[TestClient, FastAPI]) -> None:
    test_client, _ = client
    assert test_client.post("/api/settings/image/free").status_code == 409


def test_enabled_lists_models_and_real_vram(
    client: tuple[TestClient, FastAPI], tmp_path: Path
) -> None:
    test_client, app = client
    _enable(
        app,
        _FakeGateway(GatewayStatus(reachable=True, vram_total_gb=128.0, vram_free_gb=96.0)),
        _provision(tmp_path, "flux2-klein-4b"),
    )
    body = test_client.get("/api/settings/image").json()
    assert body["enabled"] is True and body["reachable"] is True
    assert body["memory"] == {"total_gb": 128.0, "free_gb": 96.0}
    by_id = {m["id"]: m for m in body["models"]}
    # Generate and edit share the files, so both read as installed once they're on disk.
    assert by_id["flux2-klein-4b"]["enabled"] is True
    assert by_id["flux2-klein-4b-edit"]["enabled"] is True


def test_a_model_whose_files_are_missing_is_not_enabled(
    client: tuple[TestClient, FastAPI], tmp_path: Path
) -> None:
    test_client, app = client
    _enable(app, _FakeGateway(GatewayStatus(reachable=True)), str(tmp_path))
    body = test_client.get("/api/settings/image").json()
    assert all(m["enabled"] is False for m in body["models"])


def test_enabled_but_unreachable_has_no_memory(client: tuple[TestClient, FastAPI]) -> None:
    test_client, app = client
    _enable(app, _FakeGateway(GatewayStatus(reachable=False)))
    body = test_client.get("/api/settings/image").json()
    assert body["enabled"] is True and body["reachable"] is False and body["memory"] is None


def test_free_calls_gateway(client: tuple[TestClient, FastAPI]) -> None:
    test_client, app = client
    gw = _FakeGateway(GatewayStatus(reachable=True, vram_total_gb=128.0, vram_free_gb=128.0))
    _enable(app, gw)
    assert test_client.post("/api/settings/image/free").status_code == 200
    assert gw.freed is True


def test_free_502_on_gateway_error(client: tuple[TestClient, FastAPI]) -> None:
    test_client, app = client
    _enable(app, _FakeGateway(GatewayStatus(reachable=True), fail_free=True))
    assert test_client.post("/api/settings/image/free").status_code == 502


def _install_supervisor(app: FastAPI, status_code: int, seen: list[tuple[str, Any]]) -> None:
    """Replace the supervisor proxy client with one that records the call and
    returns `status_code` (so start/stop can be driven without a real supervisor)."""

    def handle(req: httpx.Request) -> httpx.Response:
        import json

        seen.append((req.url.path, json.loads(req.content)))
        return httpx.Response(status_code, json={})

    app.state.supervisor_client = httpx.AsyncClient(
        base_url="http://supervisor:9000", transport=httpx.MockTransport(handle)
    )


@pytest.mark.parametrize("action", ["start", "stop"])
def test_service_toggle_proxies_to_supervisor(
    client: tuple[TestClient, FastAPI], action: str
) -> None:
    test_client, app = client
    _enable(app, _FakeGateway(GatewayStatus(reachable=True)))
    seen: list[tuple[str, Any]] = []
    _install_supervisor(app, 202, seen)
    render = _FakeRender()
    app.state.image_render = render
    resp = test_client.post(f"/api/settings/image/service/{action}")
    assert resp.status_code == 202
    assert resp.json() == {"service": "comfyui", "action": action}
    # Proxied to the matching supervisor command for the comfyui service.
    assert seen == [(f"/{action}", {"service": "comfyui"})]
    # A stopped or restarted ComfyUI holds nothing: the next render budgets a cold load.
    assert render.cold == 1


def test_service_start_404_when_not_provisioned(client: tuple[TestClient, FastAPI]) -> None:
    test_client, app = client
    _enable(app, _FakeGateway(GatewayStatus(reachable=False)))
    _install_supervisor(app, 404, [])
    assert test_client.post("/api/settings/image/service/start").status_code == 404


def test_service_start_409_when_disabled(client: tuple[TestClient, FastAPI]) -> None:
    test_client, _ = client
    assert test_client.post("/api/settings/image/service/start").status_code == 409


def test_interrupt_calls_gateway(client: tuple[TestClient, FastAPI]) -> None:
    test_client, app = client
    gw = _FakeGateway(GatewayStatus(reachable=True))
    _enable(app, gw)
    resp = test_client.post("/api/settings/image/interrupt")
    assert resp.status_code == 202 and resp.json() == {"status": "interrupted"}
    assert gw.interrupted is True


def test_interrupt_409_when_disabled(client: tuple[TestClient, FastAPI]) -> None:
    test_client, _ = client
    assert test_client.post("/api/settings/image/interrupt").status_code == 409


def test_interrupt_502_on_gateway_error(client: tuple[TestClient, FastAPI]) -> None:
    test_client, app = client
    _enable(app, _FakeGateway(GatewayStatus(reachable=True), fail_interrupt=True))
    assert test_client.post("/api/settings/image/interrupt").status_code == 502


class _FakeRender:
    def __init__(self) -> None:
        self.applied = 0
        self.cold = 0

    def mark_cold(self) -> None:
        self.cold += 1

    async def apply_keep_warm(self) -> None:
        self.applied += 1


def test_keep_warm_defaults_to_two_minutes_and_is_settable(
    client: tuple[TestClient, FastAPI],
) -> None:
    test_client, app = client
    app.state.settings_store = FakeSettingsStore()
    render = _FakeRender()
    app.state.image_render = render

    assert test_client.get("/api/settings/image/keep-warm").json() == {"seconds": 300}
    # "Never" for an RPG session, then back to a timer; each change re-times a warm model.
    for seconds in (-1, 0, 3600):
        resp = test_client.put("/api/settings/image/keep-warm", json={"seconds": seconds})
        assert resp.status_code == 200 and resp.json() == {"seconds": seconds}
        assert test_client.get("/api/settings/image/keep-warm").json() == {"seconds": seconds}
    assert render.applied == 3


def test_keep_warm_refuses_out_of_range(client: tuple[TestClient, FastAPI]) -> None:
    test_client, app = client
    app.state.settings_store = FakeSettingsStore()
    app.state.image_render = None
    for seconds in (-2, 24 * 3600 + 1):
        resp = test_client.put("/api/settings/image/keep-warm", json={"seconds": seconds})
        assert resp.status_code == 422
    # Nothing was stored, so the default still reads back.
    assert test_client.get("/api/settings/image/keep-warm").json() == {"seconds": 300}


def test_a_junk_stored_keep_warm_reads_as_the_default(
    client: tuple[TestClient, FastAPI],
) -> None:
    """A bad stored value must never pin ~16 GB forever."""
    test_client, app = client
    for junk in (-5, True, "never", 10**9):
        app.state.settings_store = FakeSettingsStore(values={"image_keep_warm_s": junk})
        assert test_client.get("/api/settings/image/keep-warm").json() == {"seconds": 300}


def _install_provisioner(
    app: FastAPI, status_code: int, seen: list[tuple[str, str]], body: dict[str, Any]
) -> None:
    def handle(req: httpx.Request) -> httpx.Response:
        seen.append((req.method, req.url.path))
        return httpx.Response(status_code, json=body)

    app.state.supervisor_client = httpx.AsyncClient(
        base_url="http://supervisor:9000", transport=httpx.MockTransport(handle)
    )


def test_download_image_model_runs_the_supervisor_oneshot(
    client: tuple[TestClient, FastAPI],
) -> None:
    """The Settings "Download image model": the image-provision one-shot, and its status."""
    test_client, app = client
    _enable(app, _FakeGateway(GatewayStatus(reachable=False)))
    seen: list[tuple[str, str]] = []
    _install_provisioner(app, 202, seen, {"oneshot": "jbrain-image-provision-1"})
    render = _FakeRender()
    app.state.image_render = render
    resp = test_client.post("/api/settings/image/provision")
    assert resp.status_code == 202 and resp.json()["oneshot"] == "jbrain-image-provision-1"
    assert seen == [("POST", "/image-provision")]
    # The weights and container change under the render core: the next render loads cold.
    assert render.cold == 1
    _install_provisioner(app, 200, seen, {"state": "running", "exit_code": None, "log_tail": "x"})
    status = test_client.get("/api/settings/image/provision/status")
    assert status.status_code == 200 and status.json()["state"] == "running"
    assert seen[-1] == ("GET", "/image-provision/status")


def test_download_image_model_409s(client: tuple[TestClient, FastAPI]) -> None:
    test_client, app = client
    # Hosting off: nothing to provision, and the supervisor is never asked.
    seen: list[tuple[str, str]] = []
    _install_provisioner(app, 202, seen, {})
    assert test_client.post("/api/settings/image/provision").status_code == 409
    assert seen == []
    # Another one-shot (an update, an LLM download) holds the guard.
    _enable(app, _FakeGateway(GatewayStatus(reachable=False)))
    _install_provisioner(app, 409, seen, {"detail": "another one-shot is running"})
    resp = test_client.post("/api/settings/image/provision")
    # The supervisor's own reason is passed through, so the owner sees which job holds it.
    assert resp.status_code == 409 and resp.json()["detail"] == "another one-shot is running"


def test_download_image_model_is_the_owners() -> None:
    app = create_app(_settings())
    with TestClient(app) as anon:
        app.state.auth_repo = FakeAuthRepo()
        assert anon.post("/api/settings/image/provision").status_code == 401
        assert anon.get("/api/settings/image/provision/status").status_code == 401


def test_a_start_that_fails_recreates_through_the_provision_oneshot(
    client: tuple[TestClient, FastAPI],
) -> None:
    """An update can recreate the compose network under a stopped comfyui container, and a
    plain start then fails for good. Start falls back to the one-shot that ends in
    `compose up`, which recreates it."""
    test_client, app = client
    _enable(app, _FakeGateway(GatewayStatus(reachable=False)))
    seen: list[tuple[str, str]] = []

    def handle(req: httpx.Request) -> httpx.Response:
        seen.append((req.method, req.url.path))
        if req.url.path == "/start":
            return httpx.Response(500, text="network not found")
        return httpx.Response(202, json={"oneshot": "jbrain-image-provision-1"})

    app.state.supervisor_client = httpx.AsyncClient(
        base_url="http://supervisor:9000", transport=httpx.MockTransport(handle)
    )
    resp = test_client.post("/api/settings/image/service/start")
    assert resp.status_code == 202 and resp.json() == {"service": "comfyui", "action": "start"}
    assert seen == [("POST", "/start"), ("POST", "/image-provision")]


def _install_failing_start(
    app: FastAPI, seen: list[tuple[str, str]], provision: httpx.Response
) -> None:
    def handle(req: httpx.Request) -> httpx.Response:
        seen.append((req.method, req.url.path))
        if req.url.path in ("/start", "/stop"):
            return httpx.Response(500, text="network not found")
        return provision

    app.state.supervisor_client = httpx.AsyncClient(
        base_url="http://supervisor:9000", transport=httpx.MockTransport(handle)
    )


def test_the_start_fallback_passes_a_busy_supervisor_through(
    client: tuple[TestClient, FastAPI],
) -> None:
    test_client, app = client
    _enable(app, _FakeGateway(GatewayStatus(reachable=False)))
    seen: list[tuple[str, str]] = []
    busy = httpx.Response(409, json={"detail": "an update is running"})
    _install_failing_start(app, seen, busy)
    resp = test_client.post("/api/settings/image/service/start")
    assert resp.status_code == 409 and resp.json()["detail"] == "an update is running"


def test_a_stop_that_fails_does_not_fall_back(client: tuple[TestClient, FastAPI]) -> None:
    """Only Start recovers through the one-shot: a forced recreate would START the service
    the owner asked to stop."""
    test_client, app = client
    _enable(app, _FakeGateway(GatewayStatus(reachable=True)))
    seen: list[tuple[str, str]] = []
    _install_failing_start(app, seen, httpx.Response(202, json={}))
    with pytest.raises(httpx.HTTPStatusError):
        test_client.post("/api/settings/image/service/stop")
    assert seen == [("POST", "/stop")]
