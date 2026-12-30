"""The /api/settings/image surface — owner-only status + free for the ComfyUI
image service — with the gateway faked (no network, no GPU)."""

import asyncio
import json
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
    # An opt-in model is listed too, flagged so the screen offers its own Download.
    assert {m["id"]: m["recommended"] for m in body["models"]}["yue2-3b"] is False


def test_free_409_when_disabled(client: tuple[TestClient, FastAPI]) -> None:
    test_client, _ = client
    assert test_client.post("/api/settings/image/free").status_code == 409


def test_enabled_lists_models_and_real_vram(
    client: tuple[TestClient, FastAPI], tmp_path: Path
) -> None:
    test_client, app = client
    _enable(
        app,
        _FakeGateway(
            GatewayStatus(reachable=True, vram_total_gb=128.0, vram_free_gb=96.0, process_gb=12.0)
        ),
        _provision(tmp_path, "flux2-klein-4b"),
    )
    body = test_client.get("/api/settings/image").json()
    assert body["enabled"] is True and body["reachable"] is True
    # ComfyUI's own pool travels apart from the device-wide total/free.
    assert body["memory"] == {"total_gb": 128.0, "free_gb": 96.0, "process_gb": 12.0}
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
        self.gufo_cold = 0
        self.frees_in_time = True

    def mark_cold(self, backend: str = "comfyui") -> None:
        if backend == "comfyui":
            self.cold += 1
        else:
            self.gufo_cold += 1

    async def free_now(self) -> None:
        self.freed = getattr(self, "freed", 0) + 1

    async def free_for_settings(self) -> bool:
        self.settings_freed = getattr(self, "settings_freed", 0) + 1
        return self.frees_in_time

    async def interrupt(self) -> None:
        self.interrupted = getattr(self, "interrupted", 0) + 1

    def restart_held_in_background(self) -> None:
        self.restart_checks = getattr(self, "restart_checks", 0) + 1

    def busy(self) -> bool:
        return getattr(self, "restarting", False)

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


def _install_json_provisioner(
    app: FastAPI,
    seen: list[tuple[str, object]],
    *,
    knows_targets: bool = True,
    state: str = "none",
) -> None:
    def handle(req: httpx.Request) -> httpx.Response:
        if req.method == "GET":
            status: dict[str, object] = {"state": state, "exit_code": None, "log_tail": ""}
            if knows_targets:
                status["target"] = None
            return httpx.Response(200, json=status)
        seen.append((req.url.path, json.loads(req.content) if req.content else None))
        return httpx.Response(202, json={"oneshot": "jbrain-image-provision-1"})

    app.state.supervisor_client = httpx.AsyncClient(
        base_url="http://supervisor:9000", transport=httpx.MockTransport(handle)
    )


def test_an_opt_in_model_downloads_and_removes_by_itself(
    client: tuple[TestClient, FastAPI],
) -> None:
    """YuE2's own Download and Remove: the one-shot with its id. A remove first stops a render in
    flight and unloads every backend through the render core, so its files never go out from
    under it."""
    test_client, app = client
    _enable(app, _FakeGateway(GatewayStatus(reachable=False)))
    seen: list[tuple[str, object]] = []
    _install_json_provisioner(app, seen)
    render = _FakeRender()
    app.state.image_render = render

    assert test_client.post("/api/settings/image/models/yue2-3b/download").status_code == 202
    assert seen[-1] == ("/image-provision", {"ids": ["yue2-3b"], "remove": False})
    assert getattr(render, "settings_freed", 0) == 0

    assert test_client.post("/api/settings/image/models/yue2-3b/remove").status_code == 202
    assert seen[-1] == ("/image-provision", {"ids": ["yue2-3b"], "remove": True})
    assert render.settings_freed == 1


def test_a_remove_while_a_run_is_going_stops_nothing(
    client: tuple[TestClient, FastAPI],
) -> None:
    """The supervisor would refuse the run: asked first, so no song dies for a removal that
    never starts."""
    test_client, app = client
    _enable(app, _FakeGateway(GatewayStatus(reachable=False)))
    seen: list[tuple[str, object]] = []
    _install_json_provisioner(app, seen, state="running")
    render = _FakeRender()
    app.state.image_render = render
    resp = test_client.post("/api/settings/image/models/yue2-3b/remove")
    assert resp.status_code == 409 and "running" in resp.json()["detail"]
    assert getattr(render, "settings_freed", 0) == 0 and seen == []


def test_an_old_supervisor_never_runs_the_whole_set_for_one_model(
    client: tuple[TestClient, FastAPI],
) -> None:
    """A supervisor from before per-model runs would drop the ids and sync everything."""
    test_client, app = client
    _enable(app, _FakeGateway(GatewayStatus(reachable=False)))
    seen: list[tuple[str, object]] = []
    _install_json_provisioner(app, seen, knows_targets=False)
    resp = test_client.post("/api/settings/image/models/yue2-3b/download")
    assert resp.status_code == 409 and "Ops → Update" in resp.json()["detail"]
    assert seen == []


def test_a_capability_token_cannot_change_an_opt_in_model(
    client: tuple[TestClient, FastAPI],
) -> None:
    """The owner's routes stay the owner's: a debug token goes through its own twin."""
    test_client, app = client
    _enable(app, _FakeGateway(GatewayStatus(reachable=False)))
    seen: list[tuple[str, object]] = []
    _install_json_provisioner(app, seen)
    key, _ = asyncio.run(auth_service.mint_capability(app.state.auth_repo, "c", ttl_hours=1))
    test_client.cookies.clear()
    for action in ("download", "remove"):
        resp = test_client.post(
            f"/api/settings/image/models/yue2-3b/{action}",
            headers={"Authorization": f"Bearer {key}"},
        )
        assert resp.status_code in (401, 403)
    assert seen == []


def test_the_whole_set_download_sends_no_ids(client: tuple[TestClient, FastAPI]) -> None:
    test_client, app = client
    _enable(app, _FakeGateway(GatewayStatus(reachable=False)))
    seen: list[tuple[str, object]] = []
    _install_json_provisioner(app, seen)
    app.state.image_render = _FakeRender()
    assert test_client.post("/api/settings/image/provision").status_code == 202
    assert seen == [("/image-provision", None)]


@pytest.mark.parametrize(
    ("model_id", "ids"),
    [
        ("flux2-klein-4b", ["flux2-klein-4b", "flux2-klein-4b-edit"]),
        ("flux2-klein-9b-edit", ["flux2-klein-9b", "flux2-klein-9b-edit"]),
        ("ace-step-1.5-turbo", ["ace-step-1.5-turbo"]),
    ],
)
def test_a_recommended_model_downloads_and_removes_by_itself(
    client: tuple[TestClient, FastAPI], model_id: str, ids: list[str]
) -> None:
    """Every model has its own Download and Remove (owner, 2026-12-22): the sync keeps a file
    another installed model reads, and writes a removed one down so Update leaves it out. A
    ComfyUI render lets go of its files first, as a song does."""
    test_client, app = client
    _enable(app, _FakeGateway(GatewayStatus(reachable=False)))
    seen: list[tuple[str, object]] = []
    _install_json_provisioner(app, seen)
    render = _FakeRender()
    app.state.image_render = render
    for action in ("download", "remove"):
        resp = test_client.post(f"/api/settings/image/models/{model_id}/{action}")
        assert resp.status_code == 202
        # klein's generate and edit are one set of files: removing one alone would free nothing.
        assert seen[-1] == ("/image-provision", {"ids": ids, "remove": action == "remove"})
    assert render.settings_freed == 1


def test_an_unknown_model_has_no_download(client: tuple[TestClient, FastAPI]) -> None:
    test_client, app = client
    _enable(app, _FakeGateway(GatewayStatus(reachable=False)))
    seen: list[tuple[str, object]] = []
    _install_json_provisioner(app, seen)
    for action in ("download", "remove"):
        assert test_client.post(f"/api/settings/image/models/nope/{action}").status_code == 404
    assert seen == []


def test_a_removed_recommended_model_reads_as_removed(
    client: tuple[TestClient, FastAPI], tmp_path: Path
) -> None:
    """The sync's list, read by the drawer, so Settings stops offering the whole-set Download
    for a model the owner took off on purpose."""
    test_client, app = client
    (tmp_path / ".owner-removed").write_text('["flux2-klein-9b", "yue2-3b"]')
    _enable(app, _FakeGateway(GatewayStatus(reachable=False)), str(tmp_path))
    models = {m["id"]: m for m in test_client.get("/api/settings/image").json()["models"]}
    assert models["flux2-klein-9b"]["removed"] is True
    assert models["flux2-klein-4b"]["removed"] is False
    assert models["yue2-3b"]["removed"] is False, "only a recommended model is ever left out"


def test_opt_in_model_routes_are_the_owners() -> None:
    app = create_app(_settings())
    with TestClient(app) as anon:
        app.state.auth_repo = FakeAuthRepo()
        for action in ("download", "remove"):
            assert anon.post(f"/api/settings/image/models/yue2-3b/{action}").status_code == 401


def test_the_debug_twin_downloads_removes_and_keeps_the_refusals() -> None:
    """The console's `POST /api/debug/image/models/{id}/{action}`, over HTTP with a token."""
    app = create_app(
        _settings(
            debug_access_enabled=True,
            comfyui_url="http://comfyui:8188",
            comfyui_models_dir="/nonexistent",
        )
    )
    with TestClient(app) as test_client:
        repo = FakeAuthRepo()
        app.state.auth_repo = repo
        key, _ = asyncio.run(auth_service.mint_capability(repo, "claude", ttl_hours=24))
        seen: list[tuple[str, object]] = []
        _install_json_provisioner(app, seen)
        auth = {"Authorization": f"Bearer {key}"}
        base = "/api/debug/image/models"

        assert test_client.post(f"{base}/yue2-3b/remove", headers=auth).status_code == 202
        assert seen[-1] == ("/image-provision", {"ids": ["yue2-3b"], "remove": True})
        assert test_client.post(f"{base}/yue2-3b/download", headers=auth).status_code == 202
        assert seen[-1] == ("/image-provision", {"ids": ["yue2-3b"], "remove": False})

        assert test_client.post(f"{base}/yue2-3b/wipe", headers=auth).status_code == 422
        assert test_client.post(f"{base}/nope/remove", headers=auth).status_code == 404
        recommended = catalog.recommended_ids()[0]
        assert test_client.post(f"{base}/{recommended}/remove", headers=auth).status_code == 202
        assert test_client.post(f"{base}/yue2-3b/remove").status_code == 401
        assert len(seen) == 3


def test_stop_and_free_go_through_the_render_core(client: tuple[TestClient, FastAPI]) -> None:
    """The core knows which backend a render runs on, so a YuE2 song stops (and unloads) the
    way it must; ComfyUI's own free still follows for the Settings free."""
    test_client, app = client
    gw = _FakeGateway(GatewayStatus(reachable=True))
    _enable(app, gw)
    render = _FakeRender()
    app.state.image_render = render

    assert test_client.post("/api/settings/image/interrupt").status_code == 202
    assert render.interrupted == 1 and not getattr(gw, "interrupted", False)

    assert test_client.post("/api/settings/image/free").status_code == 200
    assert render.settings_freed == 1 and gw.freed is True and render.cold == 1
    assert render.restart_checks == 1, "what ComfyUI kept is given back too"


def test_a_stop_that_hangs_answers_within_its_wait(
    client: tuple[TestClient, FastAPI], monkeypatch: pytest.MonkeyPatch
) -> None:
    from jbrain.api import image_settings

    test_client, app = client
    _enable(app, _FakeGateway(GatewayStatus(reachable=True)))

    class _Hung(_FakeRender):
        async def interrupt(self) -> None:
            await asyncio.sleep(30)

    app.state.image_render = _Hung()
    monkeypatch.setattr(image_settings, "_INTERRUPT_WAIT_S", 0.05)
    resp = test_client.post("/api/settings/image/interrupt")
    assert resp.status_code == 502 and "didn't answer" in resp.json()["detail"]


def test_a_remove_waits_for_a_song_that_hasnt_let_go(
    client: tuple[TestClient, FastAPI],
) -> None:
    """Its files must not go while YuE2 may still read them: no run, and the owner retries."""
    test_client, app = client
    _enable(app, _FakeGateway(GatewayStatus(reachable=False)))
    seen: list[tuple[str, object]] = []
    _install_json_provisioner(app, seen)
    render = _FakeRender()
    render.frees_in_time = False
    app.state.image_render = render
    resp = test_client.post("/api/settings/image/models/yue2-3b/remove")
    assert resp.status_code == 409 and "still stopping" in resp.json()["detail"]
    assert seen == []


def test_a_provision_run_forgets_a_warm_yue2_too(client: tuple[TestClient, FastAPI]) -> None:
    test_client, app = client
    _enable(app, _FakeGateway(GatewayStatus(reachable=False)))
    seen: list[tuple[str, object]] = []
    _install_json_provisioner(app, seen)
    render = _FakeRender()
    app.state.image_render = render
    assert test_client.post("/api/settings/image/models/yue2-3b/download").status_code == 202
    assert render.gufo_cold == 1


def test_a_music_model_can_be_switched_off_and_on(client: tuple[TestClient, FastAPI]) -> None:
    """The owner's per-model switch (2026-12-20): stored, and shown on the drawer's rows."""
    test_client, app = client
    app.state.settings_store = FakeSettingsStore()

    def row(model_id: str) -> dict[str, Any]:
        models = test_client.get("/api/settings/image").json()["models"]
        return next(m for m in models if m["id"] == model_id)

    assert row("yue2-3b")["off"] is False and row("yue2-3b")["switchable"] is True
    resp = test_client.put("/api/settings/image/models/yue2-3b/switch", json={"on": False})
    assert resp.status_code == 200 and resp.json() == {"id": "yue2-3b", "off": True}
    assert row("yue2-3b")["off"] is True
    assert row("ace-step-1.5-turbo")["off"] is False
    resp = test_client.put("/api/settings/image/models/yue2-3b/switch", json={"on": True})
    assert resp.json() == {"id": "yue2-3b", "off": False}
    assert row("yue2-3b")["off"] is False


def test_every_model_can_be_switched(client: tuple[TestClient, FastAPI]) -> None:
    """Image models got the music models' switch (owner, 2026-12-22); an unknown id is still a
    404 and stores nothing."""
    test_client, app = client
    app.state.settings_store = FakeSettingsStore()
    unknown = test_client.put("/api/settings/image/models/nope/switch", json={"on": False})
    assert unknown.status_code == 404
    assert app.state.settings_store.values == {}
    image = test_client.put("/api/settings/image/models/flux2-klein-4b/switch", json={"on": False})
    assert image.status_code == 200 and image.json() == {"id": "flux2-klein-4b", "off": True}
    models = test_client.get("/api/settings/image").json()["models"]
    # A speech engine has no render switch: its voices are picked in Settings → Voice.
    assert all(m["switchable"] == (m["kind"] != "speech") for m in models)
    assert next(m for m in models if m["id"] == "flux2-klein-4b")["off"] is True


def test_a_switch_tells_the_render_core_at_once(client: tuple[TestClient, FastAPI]) -> None:
    """The painters gate on the set the core last read, so a switch rereads it then."""
    test_client, app = client
    app.state.settings_store = FakeSettingsStore()
    reads: list[str] = []

    class Core:
        async def models_off(self) -> frozenset[str]:
            reads.append("read")
            return frozenset()

    app.state.image_render = Core()
    resp = test_client.put("/api/settings/image/models/flux2-klein-4b/switch", json={"on": True})
    assert resp.status_code == 200 and reads == ["read"]


def test_a_junk_stored_switch_set_reads_as_every_model_on(
    client: tuple[TestClient, FastAPI],
) -> None:
    test_client, app = client
    for junk in ("yue2-3b", {"yue2-3b": True}, 7):
        app.state.settings_store = FakeSettingsStore(values={"gen_models_off": junk})
        models = test_client.get("/api/settings/image").json()["models"]
        assert not any(m["off"] for m in models)


def test_switching_needs_the_owner() -> None:
    app = create_app(_settings())
    with TestClient(app) as anon:
        app.state.auth_repo = FakeAuthRepo()
        resp = anon.put("/api/settings/image/models/yue2-3b/switch", json={"on": False})
        assert resp.status_code == 401


def test_a_free_that_meets_comfyui_mid_restart_is_not_a_failure(
    client: tuple[TestClient, FastAPI],
) -> None:
    """The render core restarting ComfyUI to free what it kept is the free the owner asked for:
    ComfyUI unreachable meanwhile must not read as a 502."""
    test_client, app = client
    render = _FakeRender()
    render.restarting = True  # type: ignore[attr-defined]
    _enable(app, _FakeGateway(GatewayStatus(reachable=True), fail_free=True))
    app.state.image_render = render
    assert test_client.post("/api/settings/image/free").status_code == 200
    render.restarting = False  # type: ignore[attr-defined]
    assert test_client.post("/api/settings/image/free").status_code == 502
