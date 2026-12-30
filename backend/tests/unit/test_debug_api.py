"""The /api/debug/* surface: capability-token gating plus the prompt-completion,
read-only-SQL guard, logs proxy, and live-routing routes (with the LLM router,
gateway, settings store, and supervisor all faked). The read-only SQL round-trip
against real Postgres lives in test_capability_pg."""

import asyncio
import datetime as dt
import io
import uuid
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from fastapi import HTTPException
from fastapi.testclient import TestClient

from jbrain import model_calls
from jbrain.api import endpoint as endpoint_api
from jbrain.api.debug import VisionRequest, _jsonable, _run_vision
from jbrain.auth import service as auth_service
from jbrain.config import Settings
from jbrain.llm import local_catalog
from jbrain.llm.errors import LlmError
from jbrain.llm.types import LlmResult, LlmTurn, LlmUsage, ToolCall, ToolResultMessage
from jbrain.main import create_app
from jbrain.owner_tunnel import keys as owner_keys
from jbrain.storage import FsOwnerKeyFiles
from jbrain.web.fetch import WebFetcher
from tests.alt_gufo import FLASH_ID
from tests.unit.fakes import FakeAuthRepo, FakeLocalGateway, FakeSettingsStore

_DB = "postgresql+asyncpg://nobody@localhost:1/none"


class _StubRouter:
    """The three LlmRouter methods the debug complete route touches. Raises for the
    sentinel task 'bad' so the 400 mapping is exercised."""

    async def effective_spec(
        self, task: str, strength: str | None = None, spec_override: str | None = None
    ) -> tuple[str, str]:
        if task == "bad":
            raise LlmError("unknown LLM task: 'bad'")
        return ("local", "gpt-oss-120b")

    async def effective_reasoning_effort(
        self, task: str, strength: str | None = None
    ) -> str | None:
        return "high"

    async def complete(self, task: str, **kw: Any) -> LlmResult:
        return LlmResult(
            text=f"echo:{kw['user_text']}",
            parsed=None,
            usage=LlmUsage(input_tokens=3, output_tokens=5),
        )

    async def converse(self, task: str, *, messages: Any, tools: Any = (), **kw: Any) -> LlmTurn:
        # 'boom' stands in for a gateway crash on the tool payload (the case tool-probe exists
        # to catch) so the error-surfacing path is exercised.
        if messages and getattr(messages[0], "text", "") == "boom":
            raise LlmError("local: HTTP 500")
        calls = (ToolCall(id="c1", name=tools[0].name, arguments={"q": "x"}),) if tools else ()
        return LlmTurn(
            text="ok",
            tool_calls=calls,
            stop_reason="tool_use" if tools else "end_turn",
            usage=LlmUsage(input_tokens=7, output_tokens=9),
        )


class _FakeResp:
    def __init__(self, status_code: int, text: str, json_body: Any = None) -> None:
        self.status_code = status_code
        self.text = text
        self._json = json_body

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise AssertionError("unexpected error status")

    def json(self) -> Any:
        return self._json


class _FakeSupervisor:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []
        # The last GET's headers and timeout, so a route's auth and patience are asserted.
        self.headers: dict = {}
        self.timeout: Any = None
        # Service names (e.g. "gufo") whose /logs return 404 — a not-running peer.
        self.down: set[str] = set()
        # POSTs, kept apart from `calls` so a test can assert a route CAUSED something
        # rather than merely read it — the distinction the update trigger turns on.
        self.posts: list[tuple[str, dict]] = []
        # True once an update one-shot is "running", so a second trigger 409s the way
        # the supervisor's own mutual exclusion over one-shots does.
        self.update_running = False
        # Services the supervisor would accept for a targeted refresh; anything else is
        # the 404 its live-service validation returns.
        self.services = {"sdr", "api", "supervisor"}
        self.oneshot_running = False
        # The supervisor's 409 detail for /disk/cleanup (a one-shot or cleanup running).
        self.cleanup_refusal: str | None = None

    async def post(
        self,
        url: str,
        json: dict | None = None,
        headers: dict | None = None,
        timeout: Any = None,  # noqa: ASYNC109 - mirrors httpx.AsyncClient.post
    ) -> _FakeResp:
        self.posts.append((url, json or {}))
        if url == "/disk/cleanup":
            self.headers = headers or {}
            self.timeout = timeout
            if self.cleanup_refusal is not None:
                return _FakeResp(409, "", json_body={"detail": self.cleanup_refusal})
            dry = (json or {}).get("dry_run", True)
            return _FakeResp(
                200,
                "",
                json_body={
                    "dry_run": dry,
                    "total_bytes": 26,
                    "actions": [
                        {
                            "action": "orphan_volumes",
                            "dry_run": dry,
                            "bytes": 26,
                            "items": [{"name": "jbrain_llm_kv", "bytes": 26}],
                            "kept": [],
                            "errors": [],
                        }
                    ],
                },
            )
        if url == "/update":
            if self.update_running:
                return _FakeResp(409, "")
            self.update_running = True
            return _FakeResp(202, "", json_body={"state": "running"})
        if url == "/export":
            if self.oneshot_running:
                return _FakeResp(409, "")
            self.oneshot_running = True
            return _FakeResp(202, "", json_body={"oneshot": "jbrain-export-1"})
        if url == "/refresh":
            service = (json or {}).get("service")
            if service not in self.services:
                return _FakeResp(404, "")
            if self.oneshot_running:
                return _FakeResp(409, "")
            self.oneshot_running = True
            return _FakeResp(202, "", json_body={"oneshot": "jbrain-refresh-1"})
        return _FakeResp(404, "")

    async def get(
        self,
        url: str,
        params: dict | None = None,
        headers: dict | None = None,
        timeout: Any = None,  # noqa: ASYNC109 - mirrors httpx.AsyncClient.get
    ) -> _FakeResp:
        self.calls.append((url, params or {}))
        self.headers = headers or {}
        self.timeout = timeout
        if url == "/disk":
            return _FakeResp(
                200,
                "",
                json_body={
                    "generated_at": "2026-10-04T00:00:00+00:00",
                    "cached": False,
                    "age_s": 0.0,
                    "filesystem": [{"paths": ["/ (supervisor)"], "fsid": None}],
                    "docker": {"volumes": {"items": [{"name": "jbrain_db_data"}]}},
                    "project_dirs": {
                        "root": "/opt/jbrain2",
                        "entries": [{"path": "/opt/jbrain2/local-models", "bytes": 9}],
                    },
                    "errors": ["du helper: exit 1 (partial): denied"],
                },
            )
        if url == "/disk/devices":
            return _FakeResp(
                200,
                "",
                json_body={
                    "drives": [{"name": "nvme1n1", "in_use": False, "partitions": []}],
                    "mapped": [],
                    "udev_read": True,
                    "errors": [],
                },
            )
        if url == "/sensors":
            return _FakeResp(200, "", json_body={"chips": [], "thermal_zones": []})
        if url == "/box-health":
            return _FakeResp(
                200,
                "",
                json_body={"findings": [], "log_read": False, "log_reaches_s": None},
            )
        if url.endswith("/nope") or any(url == f"/logs/{s}" for s in self.down):
            return _FakeResp(404, "")
        if url == "/update/status":
            return _FakeResp(
                200,
                "",
                json_body={
                    "state": "running",
                    "exit_code": None,
                    "log_tail": "[update] syncing local models",
                },
            )
        if url == "/update/runs":
            return _FakeResp(
                200,
                "",
                json_body={"runs": [{"name": "jbrain-updater-2", "duration_s": 552.0}]},
            )
        if url == "/update/runs/jbrain-updater-9/log":
            return _FakeResp(404, '{"detail":"no such update run"}')
        if url == "/update/runs/jbrain-updater-8/log":
            return _FakeResp(404, '{"detail":"Not Found"}')
        if url == "/update/runs/jbrain-updater-2/log":
            return _FakeResp(
                200,
                "",
                json_body={
                    "run": {"name": "jbrain-updater-2"},
                    "log_tail": "",
                    "steps": [{"line": "building images", "duration_s": 484.5}],
                },
            )
        if url == "/export/status":
            return _FakeResp(
                200,
                "",
                json_body={
                    "state": "done",
                    "exit_code": 0,
                    "log_tail": "[export] wrote jbrain-backup.tar.zst",
                },
            )
        if url == "/refresh/status":
            return _FakeResp(
                200,
                "",
                json_body={
                    "state": "running",
                    "exit_code": None,
                    "log_tail": "[refresh] sdr: pulling latest main",
                },
            )
        if url == "/provision/status":
            return _FakeResp(
                200,
                "",
                json_body={
                    "state": "exited",
                    "exit_code": 1,
                    "log_tail": "[local-llm] DOWNLOAD FAILED for qwen3.5-0.8b",
                },
            )
        if url == "/metrics":
            return _FakeResp(
                200,
                "",
                json_body={
                    "mem_total_bytes": 130_000_000_000,
                    "mem_available_bytes": 8_000_000_000,
                    "swap_total_bytes": 2_000_000_000,
                    "swap_free_bytes": 1_500_000_000,
                    "disk_total_bytes": 2_000_000_000_000,
                    "disk_free_bytes": 1_200_000_000_000,
                    # gpu/power/load carry the values main's /host/metrics test asserts.
                    "load_1m": 4.2,
                    "load_5m": 0.7,
                    "load_15m": 0.8,
                    "uptime_seconds": 86400,
                    "gpu_busy_percent": 97.0,
                    "fan_rpm": None,
                    "apu_power_w": 88.5,
                    # Deliberately NOT sorted, so the route's sort is what's asserted.
                    "containers": [
                        {"service": "comfyui", "mem_bytes": 2_000_000_000},
                        {"service": "local-llm", "mem_bytes": 100_000_000_000},
                        {"service": "db", "mem_bytes": 300_000_000},
                    ],
                },
            )
        if url == "/processes":
            return _FakeResp(
                200,
                "",
                json_body={
                    # Out of order on purpose; the route sorts by rss_bytes desc.
                    "processes": [
                        {
                            "service": "comfyui",
                            "pid": 201,
                            "rss_bytes": 2_000_000_000,
                            "command": "python /opt/ComfyUI/main.py",
                        },
                        {
                            "service": "local-llm",
                            "pid": 102,
                            "rss_bytes": 38_000_000_000,
                            "command": "llama-server --model /models/qwen3-vl-30b/x.gguf",
                        },
                        {
                            "service": "local-llm",
                            "pid": 101,
                            "rss_bytes": 64_000_000_000,
                            "command": "llama-server --model /models/gpt-oss-120b/x.gguf",
                        },
                    ]
                },
            )
        return _FakeResp(200, "log line one\nlog line two")

    async def aclose(self) -> None:
        pass


def _settings(**kw: Any) -> Settings:
    kw.setdefault("secure_cookies", False)
    kw.setdefault("database_url", _DB)
    kw.setdefault("debug_access_enabled", True)
    kw.setdefault("supervisor_token", "sek")
    return Settings(**kw)


@pytest.fixture
def debug_client() -> Iterator[tuple[TestClient, str]]:
    app = create_app(_settings())
    repo = FakeAuthRepo()
    with TestClient(app) as client:
        app.state.auth_repo = repo
        app.state.llm_router = _StubRouter()
        app.state.settings_store = FakeSettingsStore()
        app.state.local_gateway = FakeLocalGateway()
        app.state.supervisor_client = _FakeSupervisor()
        key, _ = asyncio.run(auth_service.mint_capability(repo, "claude", ttl_hours=24))
        yield client, key


def _auth(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


def _state(client: TestClient) -> Any:
    # The TestClient's `.app` is loosely typed (ASGI callable), so reach app.state
    # — where the fixture wired the fakes — through a cast.
    return cast(Any, client.app).state


# --- gating -----------------------------------------------------------------


class _StopRunner:
    def __init__(self, running: set[str]) -> None:
        self.running = running
        self.stopped: list[str] = []

    def stop(self, task_id: str) -> bool:
        if task_id not in self.running:
            return False
        self.stopped.append(task_id)
        return True


def test_task_stop_needs_a_token_and_stops_a_running_task(
    debug_client: tuple[TestClient, str],
) -> None:
    client, key = debug_client
    runner = _StopRunner({"task-1"})
    _state(client).task_runner = runner
    assert client.post("/api/debug/tasks/task-1/stop").status_code == 401
    assert client.post("/api/debug/tasks/task-1/stop", headers=_auth(key)).status_code == 204
    assert runner.stopped == ["task-1"]
    runner.running.clear()
    # Nothing of that task running → 409, not a silent 204 the session would read as done.
    assert client.post("/api/debug/tasks/task-1/stop", headers=_auth(key)).status_code == 409
    assert "tasks.stop" in client.get("/api/debug/whoami", headers=_auth(key)).json()["scopes"]


def test_surface_absent_when_flag_disabled() -> None:
    app = create_app(_settings(debug_access_enabled=False))
    with TestClient(app) as client:
        app.state.auth_repo = FakeAuthRepo()
        # Router not mounted at all → 404, no oracle that the surface exists.
        assert client.get("/api/debug/whoami").status_code == 404


def test_requires_a_valid_bearer(debug_client: tuple[TestClient, str]) -> None:
    client, _ = debug_client
    assert client.get("/api/debug/whoami").status_code == 401
    assert client.get("/api/debug/whoami", headers=_auth("garbage")).status_code == 401


def test_revoked_token_is_rejected(debug_client: tuple[TestClient, str]) -> None:
    client, key = debug_client
    repo = _state(client).auth_repo
    principal = asyncio.run(auth_service.authenticate_capability(repo, key))
    assert principal is not None
    asyncio.run(repo.revoke_capability(principal.id))
    assert client.get("/api/debug/whoami", headers=_auth(key)).status_code == 401


def test_whoami_reports_scopes(debug_client: tuple[TestClient, str]) -> None:
    client, key = debug_client
    body = client.get("/api/debug/whoami", headers=_auth(key)).json()
    assert body["kind"] == "capability_token" and body["label"] == "claude"
    assert "sql.read" in body["scopes"] and "host.metrics" in body["scopes"]
    assert "web.fetch" in body["scopes"]


def test_the_page_cache_drop_polls_first_so_a_departed_flash_next_loses_its_engram_cache(
    debug_client: tuple[TestClient, str], tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """2026-10-12: this route answered every model `null` and `Cached` stayed ~20.6 GiB. The
    drop reads "resident" from the gateway's last `/running` poll, and a poll from before
    Flash-Next went away sends it down the range-aware path, which KEEPS the engram pages —
    the cache the owner was trying to free. The route polls before it drops."""
    from jbrain.llm import local_gateway, local_weights

    flash = "qwen3.8-flash-next"
    dropped: list[str] = []
    monkeypatch.setattr(
        local_weights, "drop_weights_page_cache", lambda _d, m: dropped.append(m) or 1.0
    )
    monkeypatch.setattr(
        local_weights,
        "drop_weights_page_cache_except_mapped",
        lambda _d, m: dropped.append(f"{m}:keep-mapped") or 0.5,
    )
    gateway = local_gateway.LocalGatewayClient(
        "http://gw/v1",
        transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"running": []})),
        models_dir=str(tmp_path),
    )
    gateway._seen_resident = {flash}  # the stale poll: it was serving, then went away
    client, key = debug_client
    _state(client).local_gateway = gateway
    resp = client.post(f"/api/debug/llm/drop-page-cache?models={flash}", headers=_auth(key))
    assert resp.status_code == 200, resp.text
    assert dropped == [flash], "a departed Flash-Next kept its engram cache"


def test_version_reports_the_baked_build_provenance() -> None:
    # The build args stamped into the image surface verbatim, and started_at is set at
    # lifespan start — so an external assistant reads the deployed revision, not a guess.
    app = create_app(
        _settings(
            git_sha="abc123def456",
            git_describe="v1.2.3-4-gabc123d",
            build_time="2026-08-09T00:00:00Z",
        )
    )
    repo = FakeAuthRepo()
    with TestClient(app) as client:
        app.state.auth_repo = repo
        key, _ = asyncio.run(auth_service.mint_capability(repo, "claude", ttl_hours=24))
        body = client.get("/api/debug/version", headers=_auth(key)).json()
    assert body["git_sha"] == "abc123def456"
    assert body["git_describe"] == "v1.2.3-4-gabc123d"
    assert body["build_time"] == "2026-08-09T00:00:00Z"
    assert body["started_at"] is not None  # stamped when the process came up


def test_version_defaults_to_unknown_on_an_unstamped_build(
    debug_client: tuple[TestClient, str],
) -> None:
    client, key = debug_client
    body = client.get("/api/debug/version", headers=_auth(key)).json()
    assert body["git_sha"] == "unknown"  # a plain local build carries no stamp


def test_version_requires_a_valid_bearer(debug_client: tuple[TestClient, str]) -> None:
    client, _ = debug_client
    assert client.get("/api/debug/version").status_code == 401


def test_owner_ca_is_the_public_certificate_and_its_pin(tmp_path: Path) -> None:
    files = FsOwnerKeyFiles(tmp_path / "keys", tmp_path / "site")
    dirs = {"owner_keys_dir": str(tmp_path / "keys"), "owner_site_dir": str(tmp_path / "site")}
    app, repo = create_app(_settings(**dirs)), FakeAuthRepo()
    with TestClient(app) as client:
        app.state.auth_repo = repo
        key, _ = asyncio.run(auth_service.mint_capability(repo, "claude", ttl_hours=24))
        assert client.get("/api/debug/owner-ca").status_code == 401
        assert client.get("/api/debug/owner-ca", headers=_auth(key)).status_code == 503
        owner_keys.ensure(files)
        body = client.get("/api/debug/owner-ca", headers=_auth(key)).json()
    cert = owner_keys.owner_ca_cert(files)
    assert x509.load_pem_x509_certificate(body["pem"].encode()) == cert
    assert body["pin"] == owner_keys.spki_pin(cert)
    assert set(body) == {"pem", "pin"} and "PRIVATE" not in body["pem"]


def test_version_history_requires_a_valid_bearer(debug_client: tuple[TestClient, str]) -> None:
    # The bearer check runs before the route body, so this exercises gating without a DB
    # (the owner round-trip + dedupe against real Postgres lives in the RLS isolation test).
    client, _ = debug_client
    assert client.get("/api/debug/version/history").status_code == 401


# --- self-service token lifecycle (console kill switch) ---------------------


def test_suspend_self_then_token_is_rejected(debug_client: tuple[TestClient, str]) -> None:
    client, key = debug_client
    # Suspending its own token succeeds, then the SAME key no longer authenticates.
    assert client.post("/api/debug/suspend-self", headers=_auth(key)).status_code == 204
    assert client.get("/api/debug/whoami", headers=_auth(key)).status_code == 401
    repo = _state(client).auth_repo
    assert asyncio.run(repo.list_capabilities())[0].suspended_at is not None


def test_revoke_self_kills_the_token(debug_client: tuple[TestClient, str]) -> None:
    client, key = debug_client
    assert client.post("/api/debug/revoke-self", headers=_auth(key)).status_code == 204
    assert client.get("/api/debug/whoami", headers=_auth(key)).status_code == 401
    repo = _state(client).auth_repo
    assert asyncio.run(repo.list_capabilities())[0].revoked_at is not None


def test_self_lifecycle_requires_a_valid_bearer(debug_client: tuple[TestClient, str]) -> None:
    client, _ = debug_client
    assert client.post("/api/debug/suspend-self").status_code == 401
    assert client.post("/api/debug/revoke-self", headers=_auth("garbage")).status_code == 401


# --- live activity feed -----------------------------------------------------


def test_activity_feed_records_commands(debug_client: tuple[TestClient, str]) -> None:
    client, key = debug_client
    client.get("/api/debug/whoami", headers=_auth(key))
    client.post("/api/debug/complete", headers=_auth(key), json={"user_text": "hi"})
    body = client.get("/api/debug/activity", headers=_auth(key)).json()
    by_kind = {e["kind"]: e for e in body["events"]}
    assert "whoami" in by_kind and "complete" in by_kind
    # The command detail (the prompt) is captured so the console shows what ran.
    assert by_kind["complete"]["detail"] == "hi"
    assert by_kind["whoami"]["detail"] == ""
    # The poll endpoint never records itself, so the feed doesn't grow on every read.
    assert all(not e["path"].startswith("/api/debug/activity") for e in body["events"])
    assert body["last"] >= 2


def test_activity_feed_requires_a_valid_bearer(debug_client: tuple[TestClient, str]) -> None:
    client, _ = debug_client
    assert client.get("/api/debug/activity").status_code == 401


# --- prompt completion ------------------------------------------------------


def test_complete_returns_output_and_resolved_model(debug_client: tuple[TestClient, str]) -> None:
    client, key = debug_client
    resp = client.post(
        "/api/debug/complete",
        headers=_auth(key),
        json={"system": "sys", "user_text": "hello", "strength": "high"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["text"] == "echo:hello"
    assert body["provider"] == "local" and body["model"] == "gpt-oss-120b"
    assert body["output_tokens"] == 5


def test_a_call_through_the_token_is_listed_as_the_token_holders(
    debug_client: tuple[TestClient, str],
) -> None:
    """Box vitals names a debug-console call as such, never as the owner's own turn (owner,
    2026-12-17)."""
    client, key = debug_client
    seen: list[str] = []
    router = _StubRouter()
    original = router.complete

    async def complete(task: str, **kw: Any) -> LlmResult:
        seen.append(model_calls.current().via)
        return await original(task, **kw)

    router.complete = complete  # type: ignore[method-assign]
    _state(client).llm_router = router
    resp = client.post(
        "/api/debug/complete", headers=_auth(key), json={"system": "s", "user_text": "hi"}
    )
    assert resp.status_code == 200
    assert seen == [model_calls.DEBUG_TOKEN]


def test_complete_accepts_a_sampling_override(debug_client: tuple[TestClient, str]) -> None:
    """The only way to vary sampling from this box at all.

    Sampling is catalog-static per model with no settings key and no endpoint, so the whole
    class of failure that is NOT a launch flag — degenerate repetition, a model that will not
    stop, malformed tool-call blocks, the `min_p` trap the catalog warns about — could not be
    A/B'd against a live model. Per-request and unpersisted: no reload, nothing outlives the
    call."""
    client, key = debug_client
    resp = client.post(
        "/api/debug/complete",
        headers=_auth(key),
        json={
            "user_text": "hi",
            "sampling": {"temperature": 0.1, "min_p": 0.0, "presence_penalty": 1.5},
        },
    )
    assert resp.status_code == 200 and resp.json()["text"] == "echo:hi"


def test_complete_rejects_a_mistyped_sampling_key(debug_client: tuple[TestClient, str]) -> None:
    """422, never a silent drop — a caller who believes they set a knob and did not would
    misread the very comparison they ran the call to make."""
    client, key = debug_client
    resp = client.post(
        "/api/debug/complete",
        headers=_auth(key),
        json={"user_text": "hi", "sampling": {"temp": 0.1}},
    )
    assert resp.status_code == 422
    assert "sampling" in resp.json()["detail"]


def test_complete_maps_router_error_to_400(debug_client: tuple[TestClient, str]) -> None:
    client, key = debug_client
    resp = client.post(
        "/api/debug/complete", headers=_auth(key), json={"user_text": "x", "task": "bad"}
    )
    assert resp.status_code == 400


def test_complete_defaults_to_high_tier_when_unspecified(
    debug_client: tuple[TestClient, str],
) -> None:
    client, key = debug_client
    resp = client.post("/api/debug/complete", headers=_auth(key), json={"user_text": "hi"})
    assert resp.status_code == 200 and resp.json()["text"] == "echo:hi"


# --- vision iteration -------------------------------------------------------


class _FakeBlobs:
    """A BlobStore that hands back one canned image regardless of digest."""

    def __init__(self, data: bytes) -> None:
        self._data = data

    async def get(self, sha256: str) -> bytes:
        return self._data


class _RecordingVisionRouter:
    """Records the kwargs each complete() saw so the test can assert the prompt
    override and image actually reached the adapter."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def effective_spec(
        self, task: str, strength: str | None = None, spec_override: str | None = None
    ) -> tuple[str, str]:
        if spec_override:
            provider, _, model = spec_override.partition(":")
            return (provider, model)
        return ("local", "qwen3-vl-30b" if task != "video.summarize" else "gpt-oss-120b")

    async def complete(self, task: str, **kw: Any) -> LlmResult:
        self.calls.append({"task": task, **kw})
        return LlmResult(
            text=f"caption:{kw['user_text']}",
            parsed=None,
            usage=LlmUsage(input_tokens=7, output_tokens=11),
        )


def _png_bytes() -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (4, 4), (120, 30, 30)).save(buf, format="PNG")
    return buf.getvalue()


def _attachment() -> Any:
    return cast(
        Any,
        SimpleNamespace(
            id=uuid.uuid4(), sha256="deadbeef", media_type="image/png", filename="me.png"
        ),
    )


def test_run_vision_uses_the_shipped_prompt_by_default() -> None:
    from jbrain.ingest.ocr import DESCRIPTION_SYSTEM

    router = _RecordingVisionRouter()
    body = VisionRequest(attachment_id=uuid.uuid4(), task="vision.caption")
    out = asyncio.run(
        _run_vision(cast(Any, router), cast(Any, _FakeBlobs(_png_bytes())), _attachment(), body)
    )
    assert out.provider == "local" and out.model == "qwen3-vl-30b" and out.task == "vision.caption"
    assert out.text.startswith("caption:") and out.filename == "me.png"
    call = router.calls[0]
    # Routed as the vision task, with the shipped caption prompt and one image.
    assert call["task"] == "vision.caption" and call["strength"] == "vision"
    assert call["system"] == DESCRIPTION_SYSTEM and call["images"] and "me.png" in call["user_text"]


def test_run_vision_applies_a_system_override() -> None:
    router = _RecordingVisionRouter()
    body = VisionRequest(
        attachment_id=uuid.uuid4(), task="vision.ocr", system="ONLY transcribe legible text."
    )
    asyncio.run(
        _run_vision(cast(Any, router), cast(Any, _FakeBlobs(_png_bytes())), _attachment(), body)
    )
    assert router.calls[0]["task"] == "vision.ocr"
    assert router.calls[0]["system"] == "ONLY transcribe legible text."


def test_run_vision_rejects_an_unknown_task() -> None:
    body = VisionRequest(attachment_id=uuid.uuid4(), task="vision.bogus")
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(
            _run_vision(
                cast(Any, _RecordingVisionRouter()),
                cast(Any, _FakeBlobs(_png_bytes())),
                _attachment(),
                body,
            )
        )
    assert excinfo.value.status_code == 400


def test_vision_route_requires_a_valid_bearer(debug_client: tuple[TestClient, str]) -> None:
    client, _ = debug_client
    resp = client.post("/api/debug/vision", json={"attachment_id": str(uuid.uuid4())})
    assert resp.status_code == 401


# --- native video probe -----------------------------------------------------


def _video_attachment(media_type: str = "video/mp4") -> Any:
    return cast(
        Any,
        SimpleNamespace(id=uuid.uuid4(), sha256="cafe", media_type=media_type, filename="clip.mp4"),
    )


@pytest.fixture
def fake_media(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """ffmpeg faked: a 75 s clip that transcodes to a fixed body, recording each transcode."""
    from jbrain import media

    seen: list[dict[str, Any]] = []

    async def probe(path: Any) -> float:
        return 75.0

    async def transcode(src: Any, **kw: Any) -> bytes:
        seen.append({"src_bytes": src.read_bytes(), **kw})
        return b"MJPEG-MKV"

    monkeypatch.setattr(media, "ffmpeg_available", lambda: True)
    monkeypatch.setattr(media, "probe_duration_s", probe)
    monkeypatch.setattr(media, "transcode_for_native_video", transcode)
    return seen


def test_run_video_native_sends_one_capped_clip(fake_media: list[dict[str, Any]]) -> None:
    import base64

    from jbrain.api.debug import VideoProbeRequest, _run_video
    from jbrain.llm.slot_roles import VIDEO_FPS
    from jbrain.llm.types import LlmVideo

    router = _RecordingVisionRouter()
    body = VideoProbeRequest(attachment_id=uuid.uuid4())
    out = asyncio.run(
        _run_video(cast(Any, router), cast(Any, _FakeBlobs(b"RAW")), _video_attachment(), body)
    )
    # The attachment's bytes were transcoded at the engine's own rate, first minute only.
    assert fake_media == [{"src_bytes": b"RAW", "max_seconds": 60.0, "fps": VIDEO_FPS}]
    call = router.calls[0]
    assert call["task"] == "video.summarize" and "strength" not in call
    assert call["user_text"].startswith("Describe what happens in this video")
    assert call["videos"] == [
        LlmVideo(
            media_type="video/x-matroska",
            data=base64.b64encode(b"MJPEG-MKV").decode("ascii"),
            seconds=60.0,
        )
    ]
    assert out.mode == "native" and out.duration_s == 75.0 and out.sent_seconds == 60.0
    assert out.payload_bytes == len(b"MJPEG-MKV")
    assert (out.prompt_tokens, out.output_tokens) == (7, 11)
    assert out.text.startswith("caption:")


def test_run_video_rejects_a_non_video_attachment(fake_media: list[dict[str, Any]]) -> None:
    from jbrain.api.debug import VideoProbeRequest, _run_video

    body = VideoProbeRequest(attachment_id=uuid.uuid4())
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(
            _run_video(
                cast(Any, _RecordingVisionRouter()),
                cast(Any, _FakeBlobs(_png_bytes())),
                _video_attachment("image/png"),
                body,
            )
        )
    assert excinfo.value.status_code == 400 and "not a video" in str(excinfo.value.detail)
    assert fake_media == []


def test_run_video_frames_runs_the_frame_pipeline(
    fake_media: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    from jbrain.api import debug as debug_mod
    from jbrain.api.debug import VideoProbeRequest, _run_video
    from jbrain.ingest.video import VideoAnalysis

    seen: list[dict[str, Any]] = []

    async def analysis(data: bytes, **kw: Any) -> VideoAnalysis:
        seen.append({"data": data, **kw})
        return VideoAnalysis(summary="a dog runs", analysis={"duration_ms": 9000}, tool="x")

    monkeypatch.setattr(debug_mod, "run_video_analysis", analysis)
    body = VideoProbeRequest(attachment_id=uuid.uuid4(), mode="frames")
    out = asyncio.run(
        _run_video(
            cast(Any, _RecordingVisionRouter()),
            cast(Any, _FakeBlobs(b"RAW")),
            _video_attachment(),
            body,
        )
    )
    assert out.mode == "frames" and out.text == "a dog runs" and out.duration_s == 9.0
    # `model` is the summary step's; the captions ran on the vision route.
    assert out.model == "gpt-oss-120b" and out.caption_model == "qwen3-vl-30b"
    assert seen[0]["data"] == b"RAW" and fake_media == []


def test_run_video_native_honours_a_spec_override(fake_media: list[dict[str, Any]]) -> None:
    from jbrain.api.debug import VideoProbeRequest, _run_video

    router = _RecordingVisionRouter()
    body = VideoProbeRequest(attachment_id=uuid.uuid4(), spec="local:qwen3.8-flash-next")
    out = asyncio.run(
        _run_video(cast(Any, router), cast(Any, _FakeBlobs(b"RAW")), _video_attachment(), body)
    )
    assert router.calls[0]["spec_override"] == "local:qwen3.8-flash-next"
    assert (out.provider, out.model) == ("local", "qwen3.8-flash-next")
    assert out.caption_model is None


def test_run_video_frames_refuses_a_spec(fake_media: list[dict[str, Any]]) -> None:
    from jbrain.api.debug import VideoProbeRequest, _run_video

    body = VideoProbeRequest(attachment_id=uuid.uuid4(), mode="frames", spec="local:x")
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(
            _run_video(
                cast(Any, _RecordingVisionRouter()),
                cast(Any, _FakeBlobs(b"RAW")),
                _video_attachment(),
                body,
            )
        )
    assert excinfo.value.status_code == 400 and "native mode only" in str(excinfo.value.detail)


class _LookupSession:
    """Answers the lookup's two SELECTs from canned rows, by the table each one reads."""

    def __init__(self, rows: dict[str, Any]) -> None:
        self._rows = rows
        self.tables: list[str] = []

    async def __aenter__(self) -> "_LookupSession":
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    def begin(self) -> "_LookupSession":
        return self

    async def execute(self, stmt: Any, params: Any = None) -> Any:
        from sqlalchemy import Select

        if not isinstance(stmt, Select):
            return None  # the GUC set_config calls and SET TRANSACTION READ ONLY
        table = stmt.column_descriptions[0]["entity"].__tablename__
        self.tables.append(table)
        row = self._rows.get(table)
        return SimpleNamespace(scalar_one_or_none=lambda: row)


def _lookup(rows: dict[str, Any]) -> tuple[Any, _LookupSession]:
    from jbrain.api.debug import _video_attachment

    session = _LookupSession(rows)
    state = SimpleNamespace(session_maker=lambda: session)
    request = SimpleNamespace(app=SimpleNamespace(state=state))
    try:
        return asyncio.run(_video_attachment(cast(Any, request), uuid.uuid4())), session
    except HTTPException as exc:
        return exc, session


def test_video_attachment_lookup_reads_note_attachments_first() -> None:
    note, chat = object(), object()
    found, session = _lookup({"attachments": note, "turn_attachments": chat})
    assert found is note and session.tables == ["attachments"]


def test_video_attachment_lookup_falls_back_to_chat_uploads() -> None:
    chat = object()
    found, session = _lookup({"turn_attachments": chat})
    assert found is chat and session.tables == ["attachments", "turn_attachments"]


def test_video_attachment_lookup_404s_when_neither_table_has_it() -> None:
    found, _ = _lookup({})
    assert isinstance(found, HTTPException) and found.status_code == 404


def test_video_route_runs_with_the_owner_token(
    debug_client: tuple[TestClient, str],
    fake_media: list[dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from jbrain.api import debug as debug_mod

    client, key = debug_client
    att = _video_attachment()

    async def lookup(request: Any, attachment_id: uuid.UUID) -> Any:
        return att

    monkeypatch.setattr(debug_mod, "_video_attachment", lookup)
    cast(Any, client.app).state.blob_store = _FakeBlobs(b"RAW")
    body = {"attachment_id": str(att.id), "question": "who is there?"}
    resp = client.post("/api/debug/video", headers=_auth(key), json=body)
    assert resp.status_code == 200
    out = resp.json()
    assert out["mode"] == "native" and out["text"] == "echo:who is there?"
    assert out["prompt_tokens"] == 3 and out["sent_seconds"] == 60.0

    sub = client.post("/api/debug/video-async", headers=_auth(key), json=body)
    assert sub.status_code == 202
    job_id = sub.json()["job_id"]
    status: dict[str, Any] = {"status": "pending"}
    for _ in range(60):
        status = client.get(f"/api/debug/jobs/{job_id}", headers=_auth(key)).json()
        if status["status"] != "pending":
            break
    assert status["status"] == "done" and status["result"]["payload_bytes"] == 9


def test_video_routes_require_a_valid_bearer(debug_client: tuple[TestClient, str]) -> None:
    client, _ = debug_client
    body = {"attachment_id": str(uuid.uuid4())}
    assert client.post("/api/debug/video", json=body).status_code == 401
    assert client.post("/api/debug/video-async", json=body).status_code == 401


# --- async completion jobs --------------------------------------------------


def test_complete_async_runs_as_a_job(debug_client: tuple[TestClient, str]) -> None:
    import time

    client, key = debug_client
    sub = client.post("/api/debug/complete-async", headers=_auth(key), json={"user_text": "hi"})
    assert sub.status_code == 202
    job_id = sub.json()["job_id"]

    status: dict[str, Any] = {"status": "pending"}
    for _ in range(60):  # the background task resolves on the app's loop between polls
        status = client.get(f"/api/debug/jobs/{job_id}", headers=_auth(key)).json()
        if status["status"] != "pending":
            break
        time.sleep(0.05)
    assert status["status"] == "done"
    assert status["result"]["text"] == "echo:hi"
    assert status["error"] is None


def test_async_job_error_is_surfaced(debug_client: tuple[TestClient, str]) -> None:
    import time

    client, key = debug_client
    # The stub router raises for task 'bad' -> the job records an error, not a crash.
    job_id = client.post(
        "/api/debug/complete-async", headers=_auth(key), json={"user_text": "x", "task": "bad"}
    ).json()["job_id"]
    status: dict[str, Any] = {"status": "pending"}
    for _ in range(60):
        status = client.get(f"/api/debug/jobs/{job_id}", headers=_auth(key)).json()
        if status["status"] != "pending":
            break
        time.sleep(0.05)
    assert status["status"] == "error" and status["result"] is None and status["error"]


def test_async_routes_require_a_valid_bearer(debug_client: tuple[TestClient, str]) -> None:
    client, key = debug_client
    assert client.post("/api/debug/complete-async", json={"user_text": "x"}).status_code == 401
    assert client.get("/api/debug/jobs/whatever").status_code == 401
    # A bearer is valid but the job id is unknown.
    assert client.get("/api/debug/jobs/nope", headers=_auth(key)).status_code == 404


# --- local-model load / unload ----------------------------------------------


def test_load_unload_409_when_hosting_off(debug_client: tuple[TestClient, str]) -> None:
    # Local hosting is off in the fixture settings, so the gateway actions 409 —
    # exercising the debug load/unload routes and their shared guard.
    client, key = debug_client
    assert (
        client.post("/api/debug/llm/local-models/foo/load", headers=_auth(key)).status_code == 409
    )
    assert (
        client.post("/api/debug/llm/local-models/foo/unload", headers=_auth(key)).status_code == 409
    )


def test_slots_route_goes_through_the_owner_settings_path(
    debug_client: tuple[TestClient, str],
) -> None:
    # The same shared edit as the PWA's: hosting off is the settings path's own 409, and the
    # route sits behind the debug bearer like every other.
    client, key = debug_client
    url = "/api/debug/llm/local-models/foo/parallel-slots"
    assert client.put(url, json={"slots": 1}).status_code == 401
    assert client.put(url, headers=_auth(key), json={"slots": 1}).status_code == 409
    assert client.put(url, headers=_auth(key), json={"nope": 1}).status_code == 422


def test_cache_ram_route_goes_through_the_owner_settings_path(
    debug_client: tuple[TestClient, str],
) -> None:
    client, key = debug_client
    url = "/api/debug/llm/local-models/foo/cache-ram"
    assert client.put(url, json={"gb": 5}).status_code == 401
    assert client.put(url, headers=_auth(key), json={"gb": 5}).status_code == 409
    assert client.put(url, headers=_auth(key), json={"nope": 1}).status_code == 422


def test_a_pooled_models_slots_and_window_are_fixed_on_the_debug_twin() -> None:
    """The debug twin shares the owner route's rules: a Gufo model's session count and
    window are fixed, so a change is refused with the same 409 reason and its own count
    is a no-op."""
    flash = FLASH_ID
    app = create_app(_settings(local_llm_enabled=True, local_models=[flash]))
    local_catalog.set_installed([flash])
    repo = FakeAuthRepo()
    store = FakeSettingsStore()
    with TestClient(app) as client:
        app.state.auth_repo = repo
        app.state.settings_store = store
        app.state.local_gateway = FakeLocalGateway()
        key, _ = asyncio.run(auth_service.mint_capability(repo, "claude", ttl_hours=24))
        url = f"/api/debug/llm/local-models/{flash}/parallel-slots"
        for change in (1, 4, 8):
            resp = client.put(url, headers=_auth(key), json={"slots": change})
            assert resp.status_code == 409 and "slot count is fixed" in resp.json()["detail"]
        assert "llm_local_parallel_slots" not in store.values
        resp = client.put(url, headers=_auth(key), json={"slots": 12})
        assert {m["id"]: m for m in resp.json()["local_models"]}[flash]["parallel_slots"] == 12
        window = f"/api/debug/llm/local-models/{flash}/context-window"
        resp = client.put(window, headers=_auth(key), json={"context_window": 65536})
        assert resp.status_code == 409 and "context window is fixed" in resp.json()["detail"]


# --- read-only SQL guard ----------------------------------------------------


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE app.notes SET body = 'x'",
        "DELETE FROM app.notes",
        "SELECT 1; DROP TABLE app.notes",
        "INSERT INTO app.notes VALUES (1)",
    ],
)
def test_sql_rejects_non_read_statements(debug_client: tuple[TestClient, str], sql: str) -> None:
    client, key = debug_client
    resp = client.post("/api/debug/sql", headers=_auth(key), json={"sql": sql})
    assert resp.status_code == 400


def test_sql_refuses_a_function_that_reads_around_the_redaction(
    debug_client: tuple[TestClient, str],
) -> None:
    # Refused before any DB session opens: the fixture has no Postgres at all.
    client, key = debug_client
    sql = "SELECT query_to_xml('SELECT value FROM app.settings', true, false, '')"
    resp = client.post("/api/debug/sql", headers=_auth(key), json={"sql": sql})
    assert resp.status_code == 400
    assert "query_to_xml" in resp.json()["detail"]


def test_jsonable_coerces_db_types() -> None:
    import datetime as dt
    import uuid

    uid = uuid.uuid4()
    assert _jsonable("s") == "s" and _jsonable(3) == 3 and _jsonable(None) is None
    assert _jsonable(uid) == str(uid)
    assert _jsonable(dt.date(2026, 6, 22)) == "2026-06-22"
    assert _jsonable(b"abc") == "<3 bytes>"
    assert _jsonable([1, uid]) == [1, str(uid)]
    assert _jsonable({"k": uid}) == {"k": str(uid)}

    class _Weird:
        def __str__(self) -> str:
            return "weird"

    assert _jsonable(_Weird()) == "weird"


# --- logs -------------------------------------------------------------------


def test_logs_proxies_to_supervisor(debug_client: tuple[TestClient, str]) -> None:
    client, key = debug_client
    resp = client.get("/api/debug/logs/api", headers=_auth(key), params={"tail": 50})
    assert resp.status_code == 200 and "log line one" in resp.text
    assert _state(client).supervisor_client.calls == [("/logs/api", {"tail": 50})]


def test_logs_unknown_service_404s(debug_client: tuple[TestClient, str]) -> None:
    client, key = debug_client
    assert client.get("/api/debug/logs/nope", headers=_auth(key)).status_code == 404


# --- web fetch (drives the live WebFetcher end to end) ----------------------

_PAGE = b"<html><head><title>Live Page</title></head><body><h1>Heading</h1></body></html>"


def test_fetch_route_runs_the_web_fetcher(debug_client: tuple[TestClient, str]) -> None:
    # Swap the startup WebFetcher for one on a MockTransport (no real network), then confirm
    # the route returns the extracted page — the path used to verify the solver live.
    client, key = debug_client

    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=_PAGE, headers={"content-type": "text/html"})

    _state(client).web_fetcher = WebFetcher(transport=httpx.MockTransport(handle))
    resp = client.post("/api/debug/fetch", headers=_auth(key), json={"url": "https://x.example/p"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["title"] == "Live Page" and "Heading" in body["text"]
    assert body["tier"] == "direct" and body["js_shell"] is False


def test_fetch_route_names_the_tier_that_recovered_the_page(
    debug_client: tuple[TestClient, str],
) -> None:
    # The reason this route exists is to watch the escalation work, and a recovered page looks
    # exactly like a directly-served one. Naming the tier is what makes a live check a single
    # call instead of a call plus a hunt through `logs api` — the read the owner does on a phone.
    client, key = debug_client

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.host == "reader":
            return httpx.Response(
                200,
                content=b"The article body the renderer recovered. " * 8,
                headers={"content-type": "text/markdown"},
            )
        return httpx.Response(403, headers={"content-type": "text/html"})

    _state(client).web_fetcher = WebFetcher(
        transport=httpx.MockTransport(handle), reader_url="http://reader:3000"
    )
    resp = client.post("/api/debug/fetch", headers=_auth(key), json={"url": "https://x.example/w"})
    assert resp.status_code == 200
    assert resp.json()["tier"] == "reader"


def test_fetch_route_reports_an_unrendered_js_app(debug_client: tuple[TestClient, str]) -> None:
    # An empty `text` is ambiguous on its own — a dead page and an un-rendered SPA read the
    # same. `js_shell` is what tells the owner which one they are looking at.
    client, key = debug_client
    shell = b'<html><head><title>App</title></head><body><div id="root"></div></body></html>'

    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=shell, headers={"content-type": "text/html"})

    _state(client).web_fetcher = WebFetcher(transport=httpx.MockTransport(handle))
    resp = client.post("/api/debug/fetch", headers=_auth(key), json={"url": "https://spa.example"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["js_shell"] is True and body["total_chars"] == 0


def test_fetch_route_maps_a_block_to_400(debug_client: tuple[TestClient, str]) -> None:
    # A blocked page (403, no reader/solver) surfaces as WebFetchError → a clean 400, not a 500.
    client, key = debug_client

    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, headers={"content-type": "text/html"})

    _state(client).web_fetcher = WebFetcher(transport=httpx.MockTransport(handle))
    resp = client.post("/api/debug/fetch", headers=_auth(key), json={"url": "https://x.example/w"})
    assert resp.status_code == 400


def test_fetch_route_requires_a_valid_bearer(debug_client: tuple[TestClient, str]) -> None:
    client, _ = debug_client
    resp = client.post("/api/debug/fetch", json={"url": "https://x.example/p"})
    assert resp.status_code == 401


_SOLVED = (
    "<html><head><title>Solved</title></head>"
    "<body><p>Content the stealth browser got.</p></body></html>"
)


def test_solve_route_forces_the_byparr_tier(debug_client: tuple[TestClient, str]) -> None:
    # The /solve route drives ONLY the solver: byparr answers the FlareSolverr-shape /v1, and the
    # origin would 401 — but the solve route never touches it, proving the direct leg is skipped.
    client, key = debug_client

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.host == "byparr":
            return httpx.Response(
                200, json={"solution": {"url": "https://x.example/w", "response": _SOLVED}}
            )
        return httpx.Response(401, headers={"content-type": "text/html"})

    _state(client).web_fetcher = WebFetcher(
        transport=httpx.MockTransport(handle), solver_url="http://byparr:8191"
    )
    resp = client.post("/api/debug/solve", headers=_auth(key), json={"url": "https://x.example/w"})
    assert resp.status_code == 200
    assert "stealth browser" in resp.json()["text"]


def test_solve_route_400s_when_the_solver_is_unconfigured(
    debug_client: tuple[TestClient, str],
) -> None:
    client, key = debug_client
    _state(client).web_fetcher = WebFetcher(
        transport=httpx.MockTransport(lambda r: httpx.Response(200))
    )
    resp = client.post("/api/debug/solve", headers=_auth(key), json={"url": "https://x.example/w"})
    assert resp.status_code == 400
    assert "not configured" in resp.json()["detail"]


def test_solve_route_400s_on_a_solver_miss(debug_client: tuple[TestClient, str]) -> None:
    # byparr is reachable but 500s: a solve miss → 400 pointing at the byparr logs, not a 500.
    client, key = debug_client

    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500) if request.url.host == "byparr" else httpx.Response(200)

    _state(client).web_fetcher = WebFetcher(
        transport=httpx.MockTransport(handle), solver_url="http://byparr:8191"
    )
    resp = client.post("/api/debug/solve", headers=_auth(key), json={"url": "https://x.example/w"})
    assert resp.status_code == 400
    assert "no usable page" in resp.json()["detail"]


def _tv_provider(enabled: bool = True, key: str = "tvly-key"):  # type: ignore[no-untyped-def]
    async def provider() -> tuple[bool, str]:
        return enabled, key

    return provider


def test_fetch_route_tier_tavily_forces_the_tavily_tier(
    debug_client: tuple[TestClient, str],
) -> None:
    # tier="tavily" drives ONLY Tavily: it answers /extract, and the origin would 401 — but the
    # selector never touches it, proving direct/reader/solver are skipped (the Settings Test key).
    client, key = debug_client

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.tavily.com":
            return httpx.Response(
                200,
                json={"results": [{"url": "https://x.example/w", "raw_content": "Tavily got it."}]},
            )
        return httpx.Response(401, headers={"content-type": "text/html"})

    _state(client).web_fetcher = WebFetcher(
        transport=httpx.MockTransport(handle),
        tavily_url="https://api.tavily.com",
        tavily_settings=_tv_provider(),
    )
    resp = client.post(
        "/api/debug/fetch",
        headers=_auth(key),
        json={"url": "https://x.example/w", "tier": "tavily"},
    )
    assert resp.status_code == 200
    assert "Tavily got it." in resp.json()["text"]


def test_fetch_route_tier_tavily_400s_when_unwired(debug_client: tuple[TestClient, str]) -> None:
    client, key = debug_client
    _state(client).web_fetcher = WebFetcher(
        transport=httpx.MockTransport(lambda r: httpx.Response(200))
    )  # no tavily_url / provider
    resp = client.post(
        "/api/debug/fetch",
        headers=_auth(key),
        json={"url": "https://x.example/w", "tier": "tavily"},
    )
    assert resp.status_code == 400
    assert "not configured" in resp.json()["detail"]


def test_fetch_route_tier_tavily_400s_on_a_miss(debug_client: tuple[TestClient, str]) -> None:
    # Wired + enabled + keyed, but Tavily 500s: a miss → 400 pointing at the Settings/logs, not 500.
    client, key = debug_client

    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500) if request.url.host == "api.tavily.com" else httpx.Response(200)

    _state(client).web_fetcher = WebFetcher(
        transport=httpx.MockTransport(handle),
        tavily_url="https://api.tavily.com",
        tavily_settings=_tv_provider(),
    )
    resp = client.post(
        "/api/debug/fetch",
        headers=_auth(key),
        json={"url": "https://x.example/w", "tier": "tavily"},
    )
    assert resp.status_code == 400
    assert "no usable page" in resp.json()["detail"]


def test_fetch_route_rejects_an_unknown_tier(debug_client: tuple[TestClient, str]) -> None:
    client, key = debug_client
    _state(client).web_fetcher = WebFetcher(
        transport=httpx.MockTransport(lambda r: httpx.Response(200))
    )
    resp = client.post(
        "/api/debug/fetch", headers=_auth(key), json={"url": "https://x.example/w", "tier": "bogus"}
    )
    assert resp.status_code == 400
    assert "unknown tier" in resp.json()["detail"]


def test_update_status_proxies_to_supervisor(debug_client: tuple[TestClient, str]) -> None:
    # The updater one-shot runs outside the compose project, so /debug/logs can't see
    # it — /debug/update/status proxies the supervisor for the read-only console.
    client, key = debug_client
    resp = client.get("/api/debug/update/status", headers=_auth(key), params={"tail": 120})
    assert resp.status_code == 200
    body = resp.json()
    assert body["state"] == "running"
    assert body["log_tail"] == "[update] syncing local models"
    assert ("/update/status", {"tail": 120}) in _state(client).supervisor_client.calls


def test_update_status_requires_the_debug_token(debug_client: tuple[TestClient, str]) -> None:
    client, _ = debug_client
    assert client.get("/api/debug/update/status").status_code == 401


def test_update_runs_and_a_runs_steps_proxy_to_supervisor(
    debug_client: tuple[TestClient, str],
) -> None:
    client, key = debug_client
    runs = client.get("/api/debug/update/runs", headers=_auth(key), params={"limit": 5})
    assert runs.status_code == 200
    assert runs.json()["runs"][0]["duration_s"] == 552.0
    assert ("/update/runs", {"limit": 5}) in _state(client).supervisor_client.calls
    log = client.get("/api/debug/update/runs/jbrain-updater-2/log", headers=_auth(key))
    assert log.status_code == 200
    assert log.json()["steps"][0]["duration_s"] == 484.5
    calls = _state(client).supervisor_client.calls
    assert ("/update/runs/jbrain-updater-2/log", {"tail": 200}) in calls


def test_update_run_log_refuses_other_names_unknown_runs_and_no_token(
    debug_client: tuple[TestClient, str],
) -> None:
    client, key = debug_client
    assert client.get("/api/debug/update/runs/db/log", headers=_auth(key)).status_code == 422
    missing = client.get("/api/debug/update/runs/jbrain-updater-9/log", headers=_auth(key))
    assert missing.status_code == 404
    old = client.get("/api/debug/update/runs/jbrain-updater-8/log", headers=_auth(key))
    assert old.status_code == 409
    assert client.get("/api/debug/update/runs").status_code == 401
    assert client.get("/api/debug/update/runs/jbrain-updater-2/log").status_code == 401


def test_provision_status_proxies_the_download_log(debug_client: tuple[TestClient, str]) -> None:
    # The local-model download one-shot also runs outside the compose project, so its
    # verbose per-model failure reason is only reachable via this proxy — the console's
    # window into why a "Download" failed.
    client, key = debug_client
    resp = client.get("/api/debug/provision/status", headers=_auth(key), params={"tail": 300})
    assert resp.status_code == 200
    body = resp.json()
    assert body["state"] == "exited" and body["exit_code"] == 1
    assert "DOWNLOAD FAILED" in body["log_tail"]
    assert ("/provision/status", {"tail": 300}) in _state(client).supervisor_client.calls


def test_provision_status_requires_the_debug_token(debug_client: tuple[TestClient, str]) -> None:
    client, _ = debug_client
    assert client.get("/api/debug/provision/status").status_code == 401


# --- host breakdown (/host) + gateway logs + host telemetry (/host/metrics) --


def test_host_proxies_and_sorts_processes(debug_client: tuple[TestClient, str]) -> None:
    # /debug/host merges /metrics + /processes and returns per-container AND raw
    # per-process RSS biggest-first, so the console can attribute the total.
    client, key = debug_client
    resp = client.get("/api/debug/host", headers=_auth(key))
    assert resp.status_code == 200
    body = resp.json()
    assert body["mem_total_bytes"] == 130_000_000_000
    assert body["apu_power_w"] == 88.5
    # Sorted descending by mem_bytes, regardless of the supervisor's order.
    services = [c["service"] for c in body["containers"]]
    assert services == ["local-llm", "comfyui", "db"]
    # Raw per-process RSS, biggest first — the two llama-server PIDs are told apart
    # by their --model path, so the 120B (101) outranks the vision model (102).
    pids = [p["pid"] for p in body["processes"]]
    assert pids == [101, 102, 201]
    assert "gpt-oss-120b" in body["processes"][0]["command"]
    calls = [u for u, _ in _state(client).supervisor_client.calls]
    assert "/metrics" in calls and "/processes" in calls


def test_box_health_is_proxied_with_the_supervisor_token(
    debug_client: tuple[TestClient, str],
) -> None:
    client, key = debug_client
    assert client.get("/api/debug/box-health").status_code == 401
    resp = client.get("/api/debug/box-health", headers=_auth(key))
    assert resp.status_code == 200
    assert resp.json() == {"findings": [], "log_read": False, "log_reaches_s": None}
    sup = _state(client).supervisor_client
    assert sup.calls[-1][0] == "/box-health"
    assert sup.headers["Authorization"].startswith("Bearer ")


def test_host_sensors_are_proxied_with_the_supervisor_token(
    debug_client: tuple[TestClient, str],
) -> None:
    client, key = debug_client
    assert client.get("/api/debug/host/sensors").status_code == 401
    resp = client.get("/api/debug/host/sensors", headers=_auth(key))
    assert resp.status_code == 200
    assert resp.json() == {"chips": [], "thermal_zones": []}
    sup = _state(client).supervisor_client
    assert sup.calls[-1][0] == "/sensors"
    assert sup.headers["Authorization"].startswith("Bearer ")


def test_host_requires_the_debug_token(debug_client: tuple[TestClient, str]) -> None:
    client, _ = debug_client
    assert client.get("/api/debug/host").status_code == 401


def test_gpu_reads_the_sharing_health_without_a_shell(
    debug_client: tuple[TestClient, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # The watch for a render beside Gufo: the GPU host checks, KFD evictions per process and
    # free 2 MiB blocks, read in the api from the host's /proc and /sys.
    from jbrain.api import debug as debug_api
    from jbrain.api import ops as ops_api
    from jbrain.gpu_health import KfdProcess
    from jbrain.host_settings import HostSetting

    rows = [
        HostSetting(key=k, current="x", expected="y", ok=False, impact="", remedy="")
        for k in ("kernel", "gpu.mes_firmware", "vm.swappiness")
    ]
    monkeypatch.setattr(debug_api, "check_host_settings", lambda: rows)
    monkeypatch.setattr(
        ops_api, "kfd_processes", lambda: [KfdProcess(pid=7, evicted_ms=4500, queues=3)]
    )
    monkeypatch.setattr(ops_api, "huge_free_gib", lambda: 12.5)
    client, key = debug_client
    resp = client.get("/api/debug/gpu", headers=_auth(key))
    assert resp.status_code == 200
    body = resp.json()
    assert [r["key"] for r in body["settings"]] == ["kernel", "gpu.mes_firmware"]
    assert body["processes"] == [{"pid": 7, "evicted_ms": 4500, "queues": 3}]
    assert body["huge_free_gib"] == 12.5
    assert client.get("/api/debug/gpu").status_code == 401


def test_beside_gufo_window_opens_and_closes_without_a_shell(
    debug_client: tuple[TestClient, str],
) -> None:
    from jbrain.image_gen.render import BesideGufoWindow

    client, key = debug_client
    app = cast(Any, client.app)
    app.state.beside_gufo = None
    resp = client.post("/api/debug/image/beside-gufo", json={"minutes": 5}, headers=_auth(key))
    assert resp.status_code == 409  # ComfyUI off: nothing to open
    app.state.beside_gufo = BesideGufoWindow()
    assert client.post("/api/debug/image/beside-gufo", json={"minutes": 5}).status_code == 401
    for bad in ({"minutes": 0}, {"minutes": 61}, {"minutes": 5, "x": 1}):
        r = client.post("/api/debug/image/beside-gufo", json=bad, headers=_auth(key))
        assert r.status_code == 422
    resp = client.post("/api/debug/image/beside-gufo", json={"minutes": 5}, headers=_auth(key))
    assert resp.status_code == 200
    assert 290 < resp.json()["remaining_s"] <= 300
    state = client.get("/api/debug/image/beside-gufo", headers=_auth(key)).json()
    assert state["remaining_s"] > 0
    assert client.delete("/api/debug/image/beside-gufo", headers=_auth(key)).status_code == 200
    state = client.get("/api/debug/image/beside-gufo", headers=_auth(key)).json()
    assert state == {"remaining_s": 0}


def test_disk_passes_the_supervisor_breakdown_through(
    debug_client: tuple[TestClient, str],
) -> None:
    # The disk breakdown is the supervisor's shape, errors list included: a partial
    # build (du helper failed) must still reach the console rather than 5xx.
    client, key = debug_client
    resp = client.get("/api/debug/disk", headers=_auth(key))
    assert resp.status_code == 200
    body = resp.json()
    assert body["project_dirs"]["entries"][0]["path"] == "/opt/jbrain2/local-models"
    assert body["errors"] == ["du helper: exit 1 (partial): denied"]
    sup = _state(client).supervisor_client
    assert ("/disk", {}) in sup.calls
    assert sup.headers == {"Authorization": "Bearer sek"}
    # A cold build walks hundreds of GB; the default 30 s client timeout would cut it off.
    assert sup.timeout.read >= 120


def test_disk_refresh_bypasses_the_cache(debug_client: tuple[TestClient, str]) -> None:
    client, key = debug_client
    resp = client.get("/api/debug/disk", headers=_auth(key), params={"refresh": "1"})
    assert resp.status_code == 200
    assert ("/disk", {"refresh": "1"}) in _state(client).supervisor_client.calls


def test_disk_requires_the_debug_token(debug_client: tuple[TestClient, str]) -> None:
    client, _ = debug_client
    assert client.get("/api/debug/disk").status_code == 401
    assert ("/disk", {}) not in _state(client).supervisor_client.calls


def test_disk_devices_passes_the_supervisor_drive_list(
    debug_client: tuple[TestClient, str],
) -> None:
    client, key = debug_client
    assert client.get("/api/debug/disk/devices").status_code == 401
    resp = client.get("/api/debug/disk/devices", headers=_auth(key))
    assert resp.status_code == 200
    assert resp.json()["drives"][0] == {"name": "nvme1n1", "in_use": False, "partitions": []}
    sup = _state(client).supervisor_client
    assert sup.calls.count(("/disk/devices", {})) == 1
    assert sup.headers == {"Authorization": "Bearer sek"}


def test_disk_cleanup_dry_run_is_the_default(debug_client: tuple[TestClient, str]) -> None:
    client, key = debug_client
    resp = client.post(
        "/api/debug/disk/cleanup", headers=_auth(key), json={"actions": ["orphan_volumes"]}
    )
    assert resp.status_code == 200
    assert resp.json()["actions"][0]["items"][0]["name"] == "jbrain_llm_kv"
    sup = _state(client).supervisor_client
    assert sup.posts == [("/disk/cleanup", {"actions": ["orphan_volumes"], "dry_run": True})]
    assert sup.headers == {"Authorization": "Bearer sek"}
    # A cold df walks every volume; the default client timeout would cut it off.
    assert sup.timeout.read >= 120


def test_disk_cleanup_applies_only_when_asked(debug_client: tuple[TestClient, str]) -> None:
    client, key = debug_client
    resp = client.post(
        "/api/debug/disk/cleanup",
        headers=_auth(key),
        json={"actions": ["build_cache", "unused_images"], "dry_run": False},
    )
    assert resp.status_code == 200 and resp.json()["dry_run"] is False
    assert _state(client).supervisor_client.posts == [
        ("/disk/cleanup", {"actions": ["build_cache", "unused_images"], "dry_run": False})
    ]


@pytest.mark.parametrize(
    "body",
    [
        {"actions": []},
        {"actions": ["everything"]},
        {"actions": ["orphan_volumes"], "volumes": ["jbrain_db_data"]},
    ],
)
def test_disk_cleanup_takes_only_the_fixed_actions(
    debug_client: tuple[TestClient, str], body: dict[str, Any]
) -> None:
    client, key = debug_client
    resp = client.post("/api/debug/disk/cleanup", headers=_auth(key), json=body)
    assert resp.status_code == 422
    assert _state(client).supervisor_client.posts == []


def test_disk_cleanup_passes_the_supervisors_refusal_through(
    debug_client: tuple[TestClient, str],
) -> None:
    client, key = debug_client
    _state(client).supervisor_client.cleanup_refusal = "a update one-shot is running"
    resp = client.post(
        "/api/debug/disk/cleanup",
        headers=_auth(key),
        json={"actions": ["unused_images"], "dry_run": False},
    )
    assert resp.status_code == 409
    assert resp.json()["detail"] == "a update one-shot is running"


def test_disk_cleanup_requires_the_debug_token(debug_client: tuple[TestClient, str]) -> None:
    client, _ = debug_client
    resp = client.post(
        "/api/debug/disk/cleanup", json={"actions": ["build_cache"], "dry_run": False}
    )
    assert resp.status_code == 401
    assert _state(client).supervisor_client.posts == []


def test_whoami_lists_the_disk_cleanup_scope(debug_client: tuple[TestClient, str]) -> None:
    client, key = debug_client
    assert (
        "ops.disk_cleanup" in client.get("/api/debug/whoami", headers=_auth(key)).json()["scopes"]
    )


def test_whoami_reports_host_scope(debug_client: tuple[TestClient, str]) -> None:
    client, key = debug_client
    body = client.get("/api/debug/whoami", headers=_auth(key)).json()
    assert "host.read" in body["scopes"]
    assert "host.metrics" in body["scopes"]


def test_gateway_logs_tails_the_engine_stdout(debug_client: tuple[TestClient, str]) -> None:
    # The gateway's OWN /logs (llama-server slot lifecycle), tailed to the last N lines —
    # the read that shows whether a Stop releases a slot or the engine keeps generating.
    client, key = debug_client
    _state(client).local_gateway.logs_text = "slot launch\nrelease 1\nrelease 2\nrelease 3"
    resp = client.get("/api/debug/llm/gateway-logs", headers=_auth(key), params={"tail": 2})
    assert resp.status_code == 200
    assert resp.text == "release 2\nrelease 3"  # only the last 2 lines


def test_gateway_logs_502_when_gateway_unreachable(debug_client: tuple[TestClient, str]) -> None:
    client, key = debug_client
    _state(client).local_gateway.fail_logs = True
    assert client.get("/api/debug/llm/gateway-logs", headers=_auth(key)).status_code == 502


def test_gateway_logs_requires_a_valid_bearer(debug_client: tuple[TestClient, str]) -> None:
    client, _ = debug_client
    assert client.get("/api/debug/llm/gateway-logs").status_code == 401


def test_host_metrics_proxies_supervisor(debug_client: tuple[TestClient, str]) -> None:
    # The one physical read: GPU busy %, APU power, load — proxied from the supervisor so a
    # debug session can watch the device across a Stop.
    client, key = debug_client
    resp = client.get("/api/debug/host/metrics", headers=_auth(key))
    assert resp.status_code == 200
    body = resp.json()
    assert body["gpu_busy_percent"] == 97.0 and body["apu_power_w"] == 88.5
    assert ("/metrics", {}) in _state(client).supervisor_client.calls


def test_host_metrics_requires_a_valid_bearer(debug_client: tuple[TestClient, str]) -> None:
    client, _ = debug_client
    assert client.get("/api/debug/host/metrics").status_code == 401


# --- live routing -----------------------------------------------------------


def test_read_and_switch_routing() -> None:
    app = create_app(_settings(local_llm_enabled=True, local_models=[FLASH_ID]))
    local_catalog.set_installed([FLASH_ID])
    repo = FakeAuthRepo()
    with TestClient(app) as client:
        app.state.auth_repo = repo
        app.state.settings_store = FakeSettingsStore()
        app.state.local_gateway = FakeLocalGateway()
        key, _ = asyncio.run(auth_service.mint_capability(repo, "claude", ttl_hours=24))
        assert client.get("/api/debug/llm", headers=_auth(key)).status_code == 200
        resp = client.put(
            "/api/debug/llm",
            headers=_auth(key),
            json={"tasks": {"agent.turn": {"provider": FLASH_ID}}},
        )
        assert resp.status_code == 200, resp.text
        task = next(t for t in resp.json()["tasks"] if t["id"] == "agent.turn")
        assert task["provider"] == FLASH_ID


# --- tool-calling probe -----------------------------------------------------


def test_tool_probe_returns_proposed_calls(debug_client: tuple[TestClient, str]) -> None:
    client, key = debug_client
    resp = client.post(
        "/api/debug/tool-probe",
        headers=_auth(key),
        json={"user_text": "find it", "tools": ["search"]},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["provider"] == "local" and body["model"] == "gpt-oss-120b"
    assert body["tool_count"] == 1
    assert body["tool_calls"][0]["name"] == "search"
    assert body["error"] is None


def test_tool_probe_rejects_unknown_tool(debug_client: tuple[TestClient, str]) -> None:
    client, key = debug_client
    resp = client.post(
        "/api/debug/tool-probe",
        headers=_auth(key),
        json={"user_text": "hi", "tools": ["not_a_real_tool"]},
    )
    assert resp.status_code == 400
    assert "not_a_real_tool" in resp.json()["detail"]


def test_tool_probe_surfaces_gateway_crash(debug_client: tuple[TestClient, str]) -> None:
    # A gateway crash on the tool payload comes back as a 200 with `error` set (not a 500),
    # so bisecting probes across tool counts is easy to read.
    client, key = debug_client
    resp = client.post(
        "/api/debug/tool-probe",
        headers=_auth(key),
        json={"user_text": "boom", "tools": ["search"]},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["error"] and "500" in body["error"]
    assert body["tool_calls"] == []


def test_tool_probe_accepts_inline_raw_schema(debug_client: tuple[TestClient, str]) -> None:
    # Inline raw_tools let a probe send a MUTATED copy of a real schema (no registry name) to
    # bisect which construct crashes the gateway grammar builder. They append to any named tools.
    client, key = debug_client
    resp = client.post(
        "/api/debug/tool-probe",
        headers=_auth(key),
        json={
            "user_text": "use it",
            "raw_tools": [
                {
                    "name": "mutant",
                    "description": "a hand-built schema",
                    "input_schema": {"type": "object", "properties": {"x": {"type": "string"}}},
                }
            ],
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["tool_count"] == 1
    assert body["tool_calls"][0]["name"] == "mutant"


def test_tool_probe_rejects_raw_schema_without_name(debug_client: tuple[TestClient, str]) -> None:
    client, key = debug_client
    resp = client.post(
        "/api/debug/tool-probe",
        headers=_auth(key),
        json={"user_text": "x", "raw_tools": [{"description": "no name"}]},
    )
    assert resp.status_code == 400
    assert "name" in resp.json()["detail"]


def test_tool_probe_requires_a_valid_bearer(debug_client: tuple[TestClient, str]) -> None:
    client, _ = debug_client
    assert client.post("/api/debug/tool-probe", json={"user_text": "x"}).status_code == 401


def test_client_vitals_reads_back_what_the_browser_reported(
    debug_client: tuple[TestClient, str],
) -> None:
    """The one read that separates "the box never sent a frame" from "the browser never
    received one" — states that need different fixes and look identical from here."""
    client, key = debug_client
    client.app.state.client_vitals = {  # type: ignore[attr-defined]
        "at": "2026-08-16T17:41:00Z",
        "frames": 0,
        "sinceLastFrameMs": -1,
        "readyState": 1,
    }

    body = client.get("/api/debug/client-vitals", headers=_auth(key)).json()

    assert body["reported"] is True
    assert body["frames"] == 0
    assert body["readyState"] == 1  # socket claims OPEN while no frame ever arrived


def test_client_vitals_says_nothing_reported_rather_than_implying_a_fault(
    debug_client: tuple[TestClient, str],
) -> None:
    """No report means nobody has opened the vitals detail since this process started — not
    that the meter is broken."""
    client, key = debug_client

    body = client.get("/api/debug/client-vitals", headers=_auth(key)).json()

    assert body == {"reported": False}


def test_client_vitals_requires_a_token(debug_client: tuple[TestClient, str]) -> None:
    client, _key = debug_client
    assert client.get("/api/debug/client-vitals").status_code == 401


def test_gateway_logs_reads_the_buffered_endpoint(
    debug_client: tuple[TestClient, str],
) -> None:
    """`/logs` is llama-swap's only BUFFERED route.

    A `source` parameter was briefly added here offering `upstream`, on the belief that
    llama-server's output lived at `/logs/upstream`. It does not — that path 404s on the
    pinned build, and the real upstream routes (`/logs/stream/*`) stream with no history,
    so they cannot back a tail. llama.cpp's per-load memory breakdown is captured during
    the load instead, and surfaces as `local_gateway.footprint_measured`."""
    client, key = debug_client
    _state(client).local_gateway.logs_text = "slot launch\nrelease 1"
    resp = client.get("/api/debug/llm/gateway-logs", headers=_auth(key))
    assert resp.status_code == 200
    assert "release 1" in resp.text


# --- multi-turn sitting replay ----------------------------------------------


class _ScriptedRouter:
    """A router that proposes a FIXED sequence of calls, then stops.

    The shared `_StubRouter` always asks for a tool while tools are attached, which is
    right for a one-shot probe and useless for a replay: it can only ever run to the step
    cap. Replay's whole purpose is the turns AFTER the first, so the fake has to be able
    to end a sitting."""

    def __init__(self, names: list[str]) -> None:
        self.names = names
        self.seen_messages: list[Any] = []
        self.seen_tools: list[Any] = []

    async def effective_spec(self, task: str, strength: str | None = None) -> tuple[str, str]:
        return ("local", "gpt-oss-120b")

    async def converse(self, task: str, *, messages: Any, tools: Any = (), **kw: Any) -> LlmTurn:
        self.seen_messages.append(list(messages))
        self.seen_tools.append(list(tools))
        step = sum(1 for m in messages if isinstance(m, ToolResultMessage))
        if step >= len(self.names):
            return LlmTurn(
                text="done",
                tool_calls=(),
                stop_reason="end_turn",
                usage=LlmUsage(input_tokens=1, output_tokens=1),
            )
        return LlmTurn(
            text="",
            tool_calls=(ToolCall(id=f"c{step}", name=self.names[step], arguments={"i": step}),),
            stop_reason="tool_use",
            usage=LlmUsage(input_tokens=1, output_tokens=1),
        )


def test_replay_runs_past_the_first_move_and_feeds_recorded_results(
    debug_client: tuple[TestClient, str],
) -> None:
    """The reason this endpoint exists.

    `tool-probe` returns ONE call, and jmolt's opening move is pinned by the prologue —
    measured at 100% scratchpad across 160 probes whatever else changed. Every behavior
    worth studying happens on later turns, so two pre-registered studies (460 probes) could
    not reach any of it. A replay has to get to step 2 and beyond."""
    client, key = debug_client
    router = _ScriptedRouter(["scratch_list", "scratch_read", "moltbook_post"])
    _state(client).llm_router = router

    resp = client.post(
        "/api/debug/replay",
        headers=_auth(key),
        json={
            "user_text": "sitting 7",
            "tools": ["search"],
            "stubs": [
                {"name": "scratch_list", "result": "- thoughts.md (275 bytes)"},
                {"name": "scratch_read", "result": "My view: prompts set a frame."},
            ],
        },
    )

    assert resp.status_code == 200
    body = resp.json()
    assert body["call_sequence"] == ["scratch_list", "scratch_read", "moltbook_post"]
    assert body["steps_taken"] == 3
    assert body["stop_reason"] == "end_turn"
    # The recorded result reached the model, which is what makes this a replay rather than
    # three independent first moves.
    assert body["steps"][0]["result_used"] == "- thoughts.md (275 bytes)"
    assert body["steps"][1]["result_used"] == "My view: prompts set a frame."


def test_replay_marks_where_it_leaves_the_recorded_path(
    debug_client: tuple[TestClient, str],
) -> None:
    """`matched_recorded` is the measurement. A counterfactual differs from a reproduced
    real sitting by one edit, and the step where the model stops doing what the night did
    is the effect of that edit — so a call in the recorded POSITION must score differently
    from one merely of a recorded name."""
    client, key = debug_client
    _state(client).llm_router = _ScriptedRouter(["scratch_list", "moltbook_post"])

    resp = client.post(
        "/api/debug/replay",
        headers=_auth(key),
        json={
            "user_text": "sitting 7",
            "tools": ["search"],
            "stubs": [
                {"name": "scratch_list", "result": "files"},
                {"name": "scratch_read", "result": "notes"},
            ],
        },
    )

    body = resp.json()
    assert body["steps"][0]["matched_recorded"] is True  # night also read files first
    assert body["steps"][1]["matched_recorded"] is False  # night read; this posted
    # A call with no recorded result still continues, because where it goes after leaving
    # the path is the interesting part.
    assert "no recorded result" in body["steps"][1]["result_used"]


def test_replay_never_runs_a_handler(debug_client: tuple[TestClient, str]) -> None:
    """The safety property. Only caller-supplied strings reach the model as tool output —
    a replay of a night that posted must never post. Asserted by construction: the only
    results the model sees are the stubs, and an unstubbed call gets the fallback."""
    client, key = debug_client
    _state(client).llm_router = _ScriptedRouter(["moltbook_post"])

    resp = client.post(
        "/api/debug/replay",
        headers=_auth(key),
        json={
            "user_text": "post it",
            "tools": ["search"],
            "stubs": [],
            "fallback_result": "SENTINEL",
        },
    )

    body = resp.json()
    assert body["call_sequence"] == ["moltbook_post"]
    assert body["steps"][0]["result_used"] == "SENTINEL"


def test_replay_honours_the_step_cap(debug_client: tuple[TestClient, str]) -> None:
    """A sitting that never stops must not run forever against a live box."""
    client, key = debug_client
    _state(client).llm_router = _ScriptedRouter(["scratch_write"] * 50)

    resp = client.post(
        "/api/debug/replay",
        headers=_auth(key),
        json={"user_text": "loop", "tools": ["search"], "stubs": [], "max_steps": 3},
    )

    assert resp.json()["steps_taken"] == 3


def test_replay_can_attach_a_tool_the_registry_does_not_have_yet(
    debug_client: tuple[TestClient, str],
) -> None:
    """A tool surface being DESIGNED cannot be measured past its first move otherwise.

    `tool-probe` takes inline schemas but returns one call, and a model that resolves
    before it writes never reaches the write tool in a single turn — so the shape of the
    call that matters is unobservable until the tool ships, which is the wrong order.
    Registry names stay supported; raw schemas are appended after them."""
    client, key = debug_client
    router = _ScriptedRouter(["resolve_entity", "assert_fact"])
    _state(client).llm_router = router

    resp = client.post(
        "/api/debug/replay",
        headers=_auth(key),
        json={
            "user_text": "Dana moved to the Mission and started at Everlane in March.",
            "raw_tools": [
                {"name": "resolve_entity", "description": "Resolve named things."},
                {
                    "name": "assert_fact",
                    "description": "Record facts.",
                    "input_schema": {
                        "type": "object",
                        "properties": {"facts": {"type": "array", "items": {"type": "object"}}},
                    },
                },
            ],
            "stubs": [{"name": "resolve_entity", "result": "Dana Whitfield -> ent_1"}],
        },
    )

    assert resp.status_code == 200
    body = resp.json()
    assert body["call_sequence"] == ["resolve_entity", "assert_fact"]
    assert body["tool_count"] == 2
    # The write tool reached the model on the second turn, carrying its own schema — the
    # whole point, since that is the call a single-turn probe can never see.
    assert [t.name for t in router.seen_tools[1]] == ["resolve_entity", "assert_fact"]
    assert router.seen_tools[1][1].input_schema["properties"]["facts"]["type"] == "array"
    assert body["steps"][0]["result_used"] == "Dana Whitfield -> ent_1"


def test_replay_rejects_a_malformed_raw_tool(debug_client: tuple[TestClient, str]) -> None:
    client, key = debug_client
    resp = client.post(
        "/api/debug/replay",
        headers=_auth(key),
        json={"user_text": "hi", "raw_tools": [{"description": "no name"}]},
    )
    assert resp.status_code == 400
    assert "raw_tools" in resp.json()["detail"]


def test_replay_rejects_an_unknown_tool(debug_client: tuple[TestClient, str]) -> None:
    client, key = debug_client
    resp = client.post(
        "/api/debug/replay",
        headers=_auth(key),
        json={"user_text": "hi", "tools": ["not_a_real_tool"]},
    )
    assert resp.status_code == 400
    assert "not_a_real_tool" in resp.json()["detail"]


def test_the_console_can_cause_an_update_not_only_watch_one(
    debug_client: tuple[TestClient, str],
) -> None:
    """`/update/status` could always READ an update; nothing could start one.

    So every deploy needed the owner at the PWA, which is a real cost when the thing
    being deployed is the only way to answer a question about the hardware."""
    client, key = debug_client

    resp = client.post("/api/debug/update", headers=_auth(key))

    assert resp.status_code == 202
    assert ("/update", {}) in _state(client).supervisor_client.posts


def test_the_update_trigger_takes_no_ref_at_all(debug_client: tuple[TestClient, str]) -> None:
    """The security property, asserted rather than trusted to the docstring.

    The supervisor builds whatever `main` is, so a token can only ask for what a merged
    PR already put there. If a branch, tag or sha could be passed through, a capability
    token would be remote code execution on the box — so the body must stay empty even
    when a caller tries to supply one."""
    client, key = debug_client

    resp = client.post(
        "/api/debug/update",
        headers=_auth(key),
        json={"ref": "attacker/branch", "sha": "deadbeef"},
    )

    assert resp.status_code == 202
    url, body = _state(client).supervisor_client.posts[-1]
    assert url == "/update"
    assert body == {}, f"a ref reached the supervisor: {body}"


def test_a_second_update_while_one_runs_is_refused(
    debug_client: tuple[TestClient, str],
) -> None:
    """The supervisor's own mutual exclusion over its one-shots, surfaced as a sentence
    rather than a 500 — two updates racing the same working tree is how a box ends up
    serving a half-built image."""
    client, key = debug_client
    assert client.post("/api/debug/update", headers=_auth(key)).status_code == 202

    resp = client.post("/api/debug/update", headers=_auth(key))

    assert resp.status_code == 409
    assert "already running" in resp.json()["detail"]


def test_the_update_trigger_requires_the_debug_token(
    debug_client: tuple[TestClient, str],
) -> None:
    """It restarts services and rolls the box to current main, so it is exactly as
    guarded as the rest of this surface and no less."""
    client, _ = debug_client
    assert client.post("/api/debug/update").status_code == 401
    assert _state(client).supervisor_client.posts == []


def test_a_refresh_rebuilds_one_service_after_pulling_main(
    debug_client: tuple[TestClient, str],
) -> None:
    """The fast path. `/update` pulls and then rebuilds the world — backup, quiesce,
    every image, every model unloaded, about ten minutes — which is the right price for
    shipping and the wrong one for asking the radio a question. The sdr sidecar is pure
    Python behind an apt-only image, so a one-line change to a measurement cost a full
    system update to try, on a box whose owner has no terminal (CLAUDE.md #10)."""
    client, key = debug_client

    resp = client.post("/api/debug/refresh", headers=_auth(key), params={"service": "sdr"})

    assert resp.status_code == 202
    assert ("/refresh", {"service": "sdr"}) in _state(client).supervisor_client.posts


def test_the_refresh_trigger_takes_no_ref_either(debug_client: tuple[TestClient, str]) -> None:
    """The same security property `/update` has, and the one a fast path is most tempted
    to trade away: the inner script resets to the tracked upstream, so a token can ask
    for merged `main` and nothing else. A ref here would be remote code execution."""
    client, key = debug_client

    resp = client.post(
        "/api/debug/refresh",
        headers=_auth(key),
        params={"service": "sdr"},
        json={"ref": "attacker/branch", "sha": "deadbeef"},
    )

    assert resp.status_code == 202
    url, body = _state(client).supervisor_client.posts[-1]
    assert url == "/refresh"
    assert body == {"service": "sdr"}, f"a ref reached the supervisor: {body}"


def test_a_refresh_of_an_unknown_service_is_a_sentence_not_a_500(
    debug_client: tuple[TestClient, str],
) -> None:
    client, key = debug_client

    resp = client.post("/api/debug/refresh", headers=_auth(key), params={"service": "nope"})

    assert resp.status_code == 404
    assert "nope" in resp.json()["detail"]


def test_a_refresh_while_another_oneshot_runs_is_refused(
    debug_client: tuple[TestClient, str],
) -> None:
    """It pulls the shared source mirror, so racing an update over it is how a box ends
    up building from a tree that moved underneath it."""
    client, key = debug_client
    assert (
        client.post("/api/debug/refresh", headers=_auth(key), params={"service": "sdr"}).status_code
        == 202
    )

    resp = client.post("/api/debug/refresh", headers=_auth(key), params={"service": "api"})

    assert resp.status_code == 409
    assert "one-shot is running" in resp.json()["detail"]


def test_refresh_status_proxies_to_the_supervisor(debug_client: tuple[TestClient, str]) -> None:
    """The one-shot runs OUTSIDE the compose project, so /debug/logs cannot reach it."""
    client, key = debug_client

    resp = client.get("/api/debug/refresh/status", headers=_auth(key), params={"tail": 120})

    assert resp.status_code == 200
    assert resp.json()["log_tail"] == "[refresh] sdr: pulling latest main"
    assert ("/refresh/status", {"tail": 120}) in _state(client).supervisor_client.calls


def test_the_refresh_routes_require_the_debug_token(
    debug_client: tuple[TestClient, str],
) -> None:
    client, _ = debug_client

    assert client.post("/api/debug/refresh", params={"service": "sdr"}).status_code == 401
    assert client.get("/api/debug/refresh/status").status_code == 401


def test_the_console_can_take_a_backup_not_only_cause_an_update(
    debug_client: tuple[TestClient, str],
) -> None:
    """The asymmetry this closes: `/update` could already cause the IRREVERSIBLE thing —
    a deploy, which can carry a destructive migration — while the snapshot that makes
    such a deploy survivable was the one step only the owner could perform, from a screen
    whose name had drifted out of the docs. The safe half depended on finding a button
    and the unsafe half did not."""
    client, key = debug_client

    resp = client.post("/api/debug/backup", headers=_auth(key))

    assert resp.status_code == 202
    assert ("/export", {}) in _state(client).supervisor_client.posts


def test_the_backup_route_starts_one_and_cannot_read_one(
    debug_client: tuple[TestClient, str],
) -> None:
    """The security property, asserted rather than left to the docstring. The archive is
    every note, fact and attachment on the box in one file. Starting a backup is a safe
    grant; DOWNLOADING one would be single-request exfiltration of the whole corpus, so
    no route beside this may serve its bytes."""
    client, key = debug_client
    client.post("/api/debug/backup", headers=_auth(key))

    # Scan the WHOLE debug surface, not just paths under /backup. A prefix guard would
    # miss the regression it exists to prevent — a later `/api/debug/archive` or
    # `/api/debug/export/file/…` is a different prefix and would sail past it.
    from fastapi.responses import FileResponse, StreamingResponse

    servers = [
        r
        for r in cast(Any, client.app).routes
        if str(getattr(r, "path", "")).startswith("/api/debug/")
        and isinstance(getattr(r, "response_class", None), type)
        and issubclass(r.response_class, FileResponse | StreamingResponse)
    ]
    assert not servers, f"a debug route serves a file body: {[r.path for r in servers]}"
    readers = {
        p
        for p in {str(getattr(r, "path", "")) for r in cast(Any, client.app).routes}
        if p.startswith("/api/debug/backup") and p != "/api/debug/backup"
    }
    assert readers == {"/api/debug/backup/status"}, f"a backup reader appeared: {readers}"

    status = client.get("/api/debug/backup/status", headers=_auth(key), params={"tail": 120})
    assert status.status_code == 200
    body = status.json()
    assert body["state"] == "done" and body["exit_code"] == 0
    assert "archive" not in body and "bytes" not in body
    assert ("/export/status", {"tail": 120}) in _state(client).supervisor_client.calls


def test_a_backup_while_another_oneshot_runs_is_refused(
    debug_client: tuple[TestClient, str],
) -> None:
    """The supervisor's own mutual exclusion, surfaced as a sentence. A backup racing an
    update would snapshot a half-migrated database — the one artifact that must be
    trustworthy is the one taken before a destructive deploy."""
    client, key = debug_client
    assert client.post("/api/debug/backup", headers=_auth(key)).status_code == 202

    again = client.post("/api/debug/backup", headers=_auth(key))

    assert again.status_code == 409
    assert "already running" in again.json()["detail"]


def test_the_backup_routes_need_a_token(debug_client: tuple[TestClient, str]) -> None:
    client, _ = debug_client
    assert client.post("/api/debug/backup").status_code == 401
    assert client.get("/api/debug/backup/status").status_code == 401


def test_auto_restore_is_settable_from_the_debug_surface(
    debug_client: tuple[TestClient, str],
) -> None:
    """The flag decides whether the WarmKeeper keeps anything warm at all. It had an owner
    route only, so an assistant holding a debug token could READ it on `GET /api/debug/llm`,
    measure exactly what it costs, and then not be able to act on the measurement."""
    client, key = debug_client

    off = client.put("/api/debug/llm/auto-restore", params={"enabled": False}, headers=_auth(key))
    assert off.status_code == 200
    assert off.json()["auto_restore"] is False
    assert _state(client).settings_store.values["llm_local_auto_restore"] is False

    on = client.put("/api/debug/llm/auto-restore", params={"enabled": True}, headers=_auth(key))
    assert on.json()["auto_restore"] is True
    assert "next turn" in on.json()["applies"]
    assert _state(client).settings_store.values["llm_local_auto_restore"] is True


def test_the_auto_restore_route_needs_the_token(debug_client: tuple[TestClient, str]) -> None:
    client, _ = debug_client
    assert client.put("/api/debug/llm/auto-restore", params={"enabled": True}).status_code == 401


class TestPanelConsole:
    """A panel's own boot log, over a debug token.

    The PWA's live console is owner-only, so before this route existed the owner was the
    only one who could read what a panel said — and diagnosing a failed OTA meant asking
    them to open a screen, press a button and paste lines back. That is the shape of
    errand CLAUDE.md #10 exists to stop, and it cost a real debugging session.
    """

    def test_it_returns_the_lines_a_panel_printed(
        self, debug_client: tuple[TestClient, str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        client, key = debug_client
        asked: dict[str, Any] = {}

        class Streamed:
            async def __aenter__(self) -> "Streamed":
                return self

            async def __aexit__(self, *_: Any) -> None:
                return None

            async def aiter_bytes(self) -> Any:
                yield b"-- restarting the panel --\n"
                yield b"I (612) jbrain: update offered: 0.2.0 -> 0.2.1\n"
                yield b"E (900) jbrain: install failed: ESP_ERR_NO_MEM\n"

        def fake_stream(_self: Any, _m: str, _u: str, params: dict[str, str]) -> Streamed:
            asked.update(params)
            return Streamed()

        monkeypatch.setattr(httpx.AsyncClient, "stream", fake_stream)
        resp = client.get(
            "/api/debug/endpoint/console",
            params={"port": "/dev/ttyACM0", "seconds": "5"},
            headers=_auth(key),
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["ok"] is True
        assert any("install failed" in line for line in body["lines"])
        # Reset defaults ON here and off on the PWA route: a console opened over a debug
        # token is being read by something debugging, and a panel only polls every 15
        # minutes.
        assert asked["reset"] == "1"

    def test_a_flasher_that_cannot_be_reached_is_an_answer_not_a_500(
        self, debug_client: tuple[TestClient, str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The owner is holding a board. "I could not look" is information; a traceback
        with a 500 is not."""
        client, key = debug_client

        def boom(_self: Any, _m: str, _u: str, params: dict[str, str]) -> Any:
            raise httpx.ConnectError("no route")

        monkeypatch.setattr(httpx.AsyncClient, "stream", boom)
        resp = client.get(
            "/api/debug/endpoint/console", params={"port": "/dev/ttyACM0"}, headers=_auth(key)
        )
        assert resp.status_code == 200
        assert resp.json()["ok"] is False
        assert "flasher" in resp.json()["detail"]

    def test_it_refuses_to_guess_between_two_panels(
        self, debug_client: tuple[TestClient, str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Both twins' panels on one tray is the expected steady state. Picking one is how
        a console attaches to the wrong child's unit and resets it."""
        client, key = debug_client

        async def fake_get(_self: Any, url: str, **_: Any) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "ports": [
                        {"device": "/dev/ttyACM0", "label": "a", "is_espressif": True},
                        {"device": "/dev/ttyACM1", "label": "b", "is_espressif": True},
                    ]
                },
                request=httpx.Request("GET", url),
            )

        monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)
        resp = client.get("/api/debug/endpoint/console", headers=_auth(key))
        assert resp.json()["ok"] is False
        assert "?port=" in resp.json()["detail"]

    def test_the_scope_is_advertised(self, debug_client: tuple[TestClient, str]) -> None:
        """`whoami` is what an assistant reads to decide what it may attempt; a capability
        missing from it reads as one it may not use."""
        client, key = debug_client
        scopes = client.get("/api/debug/whoami", headers=_auth(key)).json()["scopes"]
        assert "endpoint.console" in scopes


class TestPanelAddressDecision:
    """Why a panel is, or is not, on the LAN — and which half is missing.

    A panel three meters from the box routing through Cloudflare is latency bought for
    nothing, and it makes a local device depend on the internet. `_panel_base` takes the
    LAN branch only when BOTH an address is configured AND Caddy's internal root is
    readable; when it falls back, the manifest log records the address given but not which
    half was absent — and those have completely different fixes.
    """

    def test_a_missing_root_is_named_as_the_reason(
        self, debug_client: tuple[TestClient, str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        client, key = debug_client
        _state(client).settings.lan_addr = "https://jbrain.local"
        monkeypatch.setattr(endpoint_api, "_lan_ca", lambda: "")

        body = client.get("/api/debug/endpoint/address", headers=_auth(key)).json()
        assert body["on_the_lan"] is False
        assert body["ca_readable"] is False
        assert "JBRAIN_LAN_ADDR is 'https://jbrain.local'" in body["why"]
        assert endpoint_api.CADDY_ROOT_PATH in body["why"]
        # The distinction the whole route exists for: a file that is not there yet is a
        # different fault from one that is there and denied, and `_lan_ca` collapses both.
        assert body["ca_error"], "an unreadable root must say WHY it was unreadable"

    def test_a_missing_address_is_named_as_the_reason(
        self, debug_client: tuple[TestClient, str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The other half, which needs a host `.env` edit rather than a certificate."""
        client, key = debug_client
        _state(client).settings.lan_addr = ""
        monkeypatch.setattr(endpoint_api, "_lan_ca", lambda: "-----BEGIN CERTIFICATE-----\nx\n")

        body = client.get("/api/debug/endpoint/address", headers=_auth(key)).json()
        assert body["on_the_lan"] is False
        assert "JBRAIN_LAN_ADDR is empty" in body["why"]

    def test_both_halves_present_keeps_the_panel_on_the_lan(
        self, debug_client: tuple[TestClient, str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        client, key = debug_client
        _state(client).settings.lan_addr = "https://jbrain.local"
        monkeypatch.setattr(endpoint_api, "_lan_ca", lambda: "-----BEGIN CERTIFICATE-----\nx\n")

        body = client.get("/api/debug/endpoint/address", headers=_auth(key)).json()
        assert body["on_the_lan"] is True
        assert body["panel_base"] == "https://jbrain.local/api"
        assert body["pins_ca"] is True
        # A placeholder that is not a certificate reports no key rather than failing the route.
        assert body["ca_key"] == ""

    @pytest.mark.parametrize(
        ("curve", "expected"),
        [(ec.SECP256R1, "ecdsa-secp256r1"), (ec.SECP384R1, "ecdsa-secp384r1")],
    )
    def test_it_names_the_roots_key_type_and_pin(
        self,
        debug_client: tuple[TestClient, str],
        monkeypatch: pytest.MonkeyPatch,
        curve: type[ec.EllipticCurve],
        expected: str,
    ) -> None:
        """LAN_P384_PLAN.md K0: the box itself says whether its LAN root is still P-256."""
        client, key = debug_client
        _state(client).settings.lan_addr = "https://jbrain.local"
        root_key = ec.generate_private_key(curve())
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Caddy Local Authority")])
        when = dt.datetime(2026, 1, 1, tzinfo=dt.UTC)
        cert = (
            x509.CertificateBuilder()
            .subject_name(name)
            .issuer_name(name)
            .public_key(root_key.public_key())
            .serial_number(1)
            .not_valid_before(when)
            .not_valid_after(when + dt.timedelta(days=3650))
            .sign(root_key, hashes.SHA256())
        )
        pem = cert.public_bytes(serialization.Encoding.PEM).decode()
        monkeypatch.setattr(endpoint_api, "_lan_ca", lambda: pem)

        body = client.get("/api/debug/endpoint/address", headers=_auth(key)).json()
        assert body["ca_key"] == expected
        assert body["ca_pin"] == owner_keys.spki_pin(cert)
        assert body["ca_not_after"].startswith("2035-12-30")

    def test_a_root_with_an_unknown_key_reports_blanks(self) -> None:
        """A key algorithm cryptography cannot load (a post-quantum root, one day) raises
        UnsupportedAlgorithm from public_key(); the route must still answer."""
        from jbrain.api.debug import _root_facts

        key = ec.generate_private_key(ec.SECP384R1())
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "odd root")])
        when = dt.datetime(2026, 1, 1, tzinfo=dt.UTC)
        cert = (
            x509.CertificateBuilder()
            .subject_name(name)
            .issuer_name(name)
            .public_key(key.public_key())
            .serial_number(1)
            .not_valid_before(when)
            .not_valid_after(when + dt.timedelta(days=1))
            .sign(key, hashes.SHA384())
        )
        der = cert.public_bytes(serialization.Encoding.DER)
        # id-ecPublicKey (1.2.840.10045.2.1) -> an arc no library implements, same length.
        ec_oid = bytes.fromhex("06072a8648ce3d0201")
        assert ec_oid in der
        der = der.replace(ec_oid, bytes.fromhex("06072a8648ce3d0209"), 1)
        pem = x509.load_der_x509_certificate(der).public_bytes(serialization.Encoding.PEM)
        assert _root_facts(pem.decode()) == ("", "", "")


class TestPanelFlashOverDebug:
    """Flashing a panel with no phone involved, which is the point of the whole surface.

    A panel ends up on a bedroom wall and the owner has no terminal. When one stops
    working the fix is a re-flash, and needing them at the PWA with the Wi-Fi password
    retyped is the errand CLAUDE.md #10 exists to remove.
    """

    def test_it_refuses_when_no_network_was_remembered(
        self, debug_client: tuple[TestClient, str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """And names the one action that fixes it, rather than reporting a bare failure."""
        client, key = debug_client

        async def none_stored(_r: Any, _c: Any) -> tuple[str, str]:
            return "", ""

        monkeypatch.setattr(endpoint_api, "remembered_wifi", none_stored)
        body = client.post(
            "/api/debug/endpoint/flash", json={"port": "/dev/ttyACM0"}, headers=_auth(key)
        ).json()
        assert body["ok"] is False
        assert "Remember this network" in body["detail"]

    def test_it_never_accepts_a_password_from_the_request(
        self, debug_client: tuple[TestClient, str]
    ) -> None:
        """A Wi-Fi password passed in here would live in a debug transcript forever. The
        schema simply has nowhere to put one, and this pins that."""
        from jbrain.api.debug import PanelFlashIn

        assert "password" not in PanelFlashIn.model_fields
        assert "ssid" not in PanelFlashIn.model_fields

    def test_it_refuses_to_guess_between_two_panels(
        self, debug_client: tuple[TestClient, str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A flash ROTATES the unit's identity. Doing that to the wrong twin's panel by
        inference is worse than doing nothing."""
        client, key = debug_client

        async def stored(_r: Any, _c: Any) -> tuple[str, str]:
            return "net", "pw"

        monkeypatch.setattr(endpoint_api, "remembered_wifi", stored)

        async def fake_get(_self: Any, url: str, **_: Any) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "ports": [
                        {"device": "/dev/ttyACM0", "label": "a", "is_espressif": True},
                        {"device": "/dev/ttyACM1", "label": "b", "is_espressif": True},
                    ]
                },
                request=httpx.Request("GET", url),
            )

        monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)
        body = client.post("/api/debug/endpoint/flash", json={}, headers=_auth(key)).json()
        assert body["ok"] is False
        assert "2 panels visible" in body["detail"]

    def test_a_failed_flash_is_reported_as_failed(
        self, debug_client: tuple[TestClient, str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The sidecar reports failure as a final FAILED: LINE, not a status code — the
        response has already begun by the time esptool can fail. Reading the status alone
        would call a half-written board a success."""
        client, key = debug_client

        async def stored(_r: Any, _c: Any) -> tuple[str, str]:
            return "net", "pw"

        async def fake_build(*_a: Any, **_k: Any) -> dict[str, Any]:
            return {"port": "/dev/ttyACM0", "images": [], "nvs": {}}

        monkeypatch.setattr(endpoint_api, "remembered_wifi", stored)
        monkeypatch.setattr(endpoint_api, "build_flash", fake_build)

        class Streamed:
            async def __aenter__(self) -> "Streamed":
                return self

            async def __aexit__(self, *_: Any) -> None:
                return None

            async def aiter_bytes(self) -> Any:
                yield b"Writing at 0x0...\n"
                yield b"FAILED: could not open /dev/ttyACM0\n"

        monkeypatch.setattr(httpx.AsyncClient, "stream", lambda *_a, **_k: Streamed())
        body = client.post(
            "/api/debug/endpoint/flash", json={"port": "/dev/ttyACM0"}, headers=_auth(key)
        ).json()
        assert body["ok"] is False
        assert any("FAILED" in line for line in body["lines"])

    def test_the_scope_is_advertised(self, debug_client: tuple[TestClient, str]) -> None:
        client, key = debug_client
        scopes = client.get("/api/debug/whoami", headers=_auth(key)).json()["scopes"]
        assert "endpoint.flash" in scopes

    def test_the_board_reaches_the_shared_flash_builder(
        self, debug_client: tuple[TestClient, str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The debug console is the fallback when the PWA is broken, so it must be able to
        re-flash the C6 too — and say nothing about a board to mean the S3, like the PWA."""
        client, key = debug_client
        boards: list[str] = []

        async def stored(_r: Any, _c: Any) -> tuple[str, str]:
            return "net", "pw"

        async def fake_build(*_a: Any, **k: Any) -> dict[str, Any]:
            boards.append(k["board"])
            return {"port": "/dev/ttyACM0", "images": [], "nvs": {}}

        class Streamed:
            async def __aenter__(self) -> "Streamed":
                return self

            async def __aexit__(self, *_: Any) -> None:
                return None

            async def aiter_bytes(self) -> Any:
                yield b"OK\n"

        monkeypatch.setattr(endpoint_api, "remembered_wifi", stored)
        monkeypatch.setattr(endpoint_api, "build_flash", fake_build)
        monkeypatch.setattr(httpx.AsyncClient, "stream", lambda *_a, **_k: Streamed())
        for extra in ({}, {"board": "c6-amoled-216"}):
            client.post(
                "/api/debug/endpoint/flash",
                json={"port": "/dev/ttyACM0", **extra},
                headers=_auth(key),
            )
        assert boards == ["s3-amoled-18", "c6-amoled-216"]


def test_the_panel_ring_routes_require_the_debug_token(
    debug_client: tuple[TestClient, str],
) -> None:
    """`report-now` WRITES to `endpoint_settings` and `heard` returns every panel's telemetry,
    so both are gated before they reach the database. A capability token is on a physically
    distinct path from the owner cookie, which makes this gate the only one either has."""
    client, _ = debug_client

    assert client.get("/api/debug/endpoint/heard").status_code == 401
    assert client.post("/api/debug/endpoint/report-now").status_code == 401
    bad = {"Authorization": "Bearer nonsense"}
    assert client.get("/api/debug/endpoint/heard", headers=bad).status_code == 401
    assert client.post("/api/debug/endpoint/report-now", headers=bad).status_code == 401


# --- The browse sub-agent instrument (BROWSER_AGENT_PLAN.md B0) ------------------------


def _browse_job(client: TestClient, key: str, body: dict[str, Any]) -> dict[str, Any]:
    import time

    sub = client.post("/api/debug/browse", headers=_auth(key), json=body)
    assert sub.status_code == 202, sub.text
    job_id = sub.json()["job_id"]
    status: dict[str, Any] = {"status": "pending"}
    for _ in range(100):
        status = client.get(f"/api/debug/jobs/{job_id}", headers=_auth(key)).json()
        if status["status"] != "pending":
            break
        time.sleep(0.05)
    return status


def test_browse_route_runs_a_goal_and_returns_the_trace(
    debug_client: tuple[TestClient, str],
) -> None:
    """One `act` per step and a `done` that carries the answer the host verifies. A `loop`
    from an older client is ignored: the B1 loop it picked is gone (settings sweep W3)."""
    from jbrain.agent.browse import BrowseAgent
    from jbrain.llm import FakeLlmClient, LlmRouter
    from jbrain.web.mcp_client import McpHttpClient
    from tests.unit.browse_fakes import HOME, TITUSVILLE, FakeBrowser

    client, key = debug_client

    def act(n: int, *commands: dict[str, Any], usage: LlmUsage | None = None) -> LlmTurn:
        call = ToolCall(f"c{n}", "act", {"commands": list(commands)})
        return LlmTurn("", [call], "tool_use", usage or LlmUsage(1, 1))

    turns = [
        act(1, {"do": "click", "index": 1}),
        act(2, {"do": "click", "index": 9}, usage=LlmUsage(900, 20, 850)),
        act(3, {"do": "done", "value": "Dune: Part Three: 7:15 PM, 9:40 PM"}),
    ]
    router = LlmRouter(
        {"local": FakeLlmClient(turns=turns)}, {"browse.step": ("local", "test-model")}
    )
    browser = FakeBrowser()
    _state(client).browse_agent = BrowseAgent(
        router,
        McpHttpClient("http://browser:8931/mcp", transport=browser.transport()),
        settle_seconds=0,
    )
    status = _browse_job(
        client, key, {"goal": "Titusville showtimes", "start_url": HOME, "loop": "b1"}
    )

    assert status["status"] == "done", status
    result = status["result"]
    assert result["outcome"] == "answered" and result["verified"] is True
    assert result["final_url"] == TITUSVILLE
    assert [s["action"] for s in result["steps"]] == ["navigate", "click", "click", "done"]
    assert result["steps"][1]["args"] == {"do": "click", "index": 1, "ref": "e1"}
    assert all(s["snapshot_tokens"] > 0 for s in result["steps"])
    assert result["steps"][-1]["note"].startswith("verified:")
    # Each model call's step carries the server's prompt/cache counts; the host's own start
    # navigation, which no model call chose, carries none.
    counts = [(s["prompt_tokens"], s["cached_tokens"], s["output_tokens"]) for s in result["steps"]]
    assert counts == [(0, 0, 0), (1, 0, 1), (900, 850, 20), (1, 0, 1)]
    assert result["tool_result"].startswith("[BROWSE RESULT")


def test_browse_route_400s_when_no_browser_is_configured(
    debug_client: tuple[TestClient, str],
) -> None:
    from jbrain.agent.browse import BrowseAgent
    from jbrain.llm import FakeLlmClient, LlmRouter
    from jbrain.web.mcp_client import McpHttpClient

    client, key = debug_client
    router = LlmRouter({"local": FakeLlmClient()}, {"browse.step": ("local", "test-model")})
    _state(client).browse_agent = BrowseAgent(router, McpHttpClient(""))
    resp = client.post("/api/debug/browse", headers=_auth(key), json={"goal": "x"})
    assert resp.status_code == 400 and "not configured" in resp.json()["detail"]


def test_browse_route_validates_and_requires_a_bearer(
    debug_client: tuple[TestClient, str],
) -> None:
    client, key = debug_client
    assert client.post("/api/debug/browse", json={"goal": "x"}).status_code == 401
    too_many = {"goal": "x", "max_steps": 99}
    assert client.post("/api/debug/browse", headers=_auth(key), json=too_many).status_code == 422
    empty = {"goal": ""}
    assert client.post("/api/debug/browse", headers=_auth(key), json=empty).status_code == 422


def test_whoami_lists_the_browse_scope(debug_client: tuple[TestClient, str]) -> None:
    client, key = debug_client
    assert "web.browse" in client.get("/api/debug/whoami", headers=_auth(key)).json()["scopes"]


def test_fetch_route_flags_a_location_gate(debug_client: tuple[TestClient, str]) -> None:
    client, key = debug_client
    gate = (
        b"<html><head><title>Home - Cinema</title></head><body><p>Your theater:</p>"
        b"<p>Please select a location</p></body></html>"
    )

    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=gate, headers={"content-type": "text/html"})

    _state(client).web_fetcher = WebFetcher(transport=httpx.MockTransport(handle))
    resp = client.post("/api/debug/fetch", headers=_auth(key), json={"url": "https://c.example/"})
    assert resp.status_code == 200 and resp.json()["gated"] is True


def test_notify_test_sends_one_and_says_whether_a_phone_listens(
    debug_client: tuple[TestClient, str],
) -> None:
    client, key = debug_client
    assert client.post("/api/debug/notify-test").status_code == 401
    bus = _state(client).notify_bus
    q = bus.subscribe()
    try:
        r = client.post("/api/debug/notify-test?channel=reminders", headers=_auth(key))
        assert r.status_code == 200
        assert r.json() == {"channel": "reminders", "listening": 1}
    finally:
        bus.unsubscribe(q)


def test_cards_route_scans_the_attachments_bytes_as_a_job(
    debug_client: tuple[TestClient, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from jbrain.api import debug as debug_mod
    from jbrain.api.debug_cards import CardsProbeOut

    client, key = debug_client
    atts = [_video_attachment("image/jpeg"), _video_attachment("image/png")]
    by_id = {a.id: a for a in atts}

    async def lookup(request: Any, attachment_id: uuid.UUID) -> Any:
        return by_id[attachment_id]

    seen: dict[str, Any] = {}

    async def scan(scanner: Any, files: Any, *, with_crops: bool, started: float) -> Any:
        seen.update(files=files, with_crops=with_crops)
        return CardsProbeOut(
            kind="photos",
            frames=2,
            stills=2,
            reads=0,
            failed_reads=0,
            total_value=0.0,
            stage_ms={},
            elapsed_ms=1,
            cards=[],
        )

    monkeypatch.setattr(debug_mod, "_video_attachment", lookup)
    monkeypatch.setattr(debug_mod, "run_scan", scan)
    cast(Any, client.app).state.blob_store = _FakeBlobs(b"IMG")
    body = {"attachment_ids": [str(a.id) for a in atts], "with_crops": True}
    sub = client.post("/api/debug/cards-async", headers=_auth(key), json=body)
    assert sub.status_code == 202
    status: dict[str, Any] = {"status": "pending"}
    for _ in range(60):
        status = client.get(f"/api/debug/jobs/{sub.json()['job_id']}", headers=_auth(key)).json()
        if status["status"] != "pending":
            break
    assert status["status"] == "done" and status["result"]["kind"] == "photos"
    assert seen == {"files": [("image/jpeg", b"IMG"), ("image/png", b"IMG")], "with_crops": True}


def test_cards_route_needs_a_bearer_and_at_least_one_attachment(
    debug_client: tuple[TestClient, str],
) -> None:
    client, key = debug_client
    body = {"attachment_ids": [str(uuid.uuid4())]}
    assert client.post("/api/debug/cards-async", json=body).status_code == 401
    empty = client.post("/api/debug/cards-async", headers=_auth(key), json={"attachment_ids": []})
    assert empty.status_code == 422


def test_a_second_card_scan_waits_for_the_first(
    debug_client: tuple[TestClient, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from jbrain.api import debug as debug_mod

    client, key = debug_client
    monkeypatch.setattr(debug_mod, "_CARDS_RUNNING", asyncio.Event())
    debug_mod._CARDS_RUNNING.set()
    body = {"attachment_ids": [str(uuid.uuid4())]}
    assert client.post("/api/debug/cards-async", headers=_auth(key), json=body).status_code == 409


def test_a_card_scan_whose_attachment_is_missing_frees_the_slot(
    debug_client: tuple[TestClient, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from jbrain.api import debug as debug_mod

    client, key = debug_client
    monkeypatch.setattr(debug_mod, "_CARDS_RUNNING", asyncio.Event())
    seen: list[bool] = []

    async def lookup(request: Any, attachment_id: uuid.UUID) -> Any:
        # The slot is held while the lookups run, so a racing request is refused.
        seen.append(debug_mod._CARDS_RUNNING.is_set())
        raise HTTPException(status_code=404, detail="no attachment")

    monkeypatch.setattr(debug_mod, "_video_attachment", lookup)
    body = {"attachment_ids": [str(uuid.uuid4())]}
    assert client.post("/api/debug/cards-async", headers=_auth(key), json=body).status_code == 404
    assert seen == [True] and not debug_mod._CARDS_RUNNING.is_set()
