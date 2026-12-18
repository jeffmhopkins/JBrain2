"""The debug console's mirror of On-box models' Install and Uninstall (CLAUDE.md rule 10): the
same queue writes and refusals as the owner's routes, reached with the debug token."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from jbrain.auth import service as auth_service
from jbrain.config import Settings
from jbrain.llm import local_weights
from jbrain.main import create_app
from tests.unit.fakes import FakeAuthRepo, FakeLocalGateway, FakeSettingsStore

_DB = "postgresql+asyncpg://nobody@localhost:1/none"
_GUFO = "qwen4-35b-a3b-q8e-gufo"
_BASE = "qwen4-35b-a3b-q8e"


@pytest.fixture
def console(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[TestClient, str, Any]]:
    # The disk check reads the real volume; give it room so the queue logic is what is tested.
    monkeypatch.setattr(local_weights, "free_gb", lambda _root: 10_000.0)
    settings = Settings(
        secure_cookies=False,
        database_url=_DB,
        xai_api_key="test-xai",
        anthropic_api_key="test-anthropic",
        debug_access_enabled=True,
        local_models_dir=str(tmp_path),
        local_llm_enabled=True,
        local_models=["gpt-oss-120b", _BASE],
    )
    app = create_app(settings)
    repo = FakeAuthRepo()
    with TestClient(app) as client:
        app.state.auth_repo = repo
        app.state.settings_store = FakeSettingsStore()
        app.state.local_gateway = FakeLocalGateway(set())
        key, _ = asyncio.run(auth_service.mint_capability(repo, "claude", ttl_hours=24))
        yield client, key, app.state


def _auth(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


def test_install_and_uninstall_queue_through_the_console(
    console: tuple[TestClient, str, Any],
) -> None:
    client, key, state = console
    values = state.settings_store.values
    path = f"/api/debug/llm/local-models/{_GUFO}/install"

    assert client.post(path, headers=_auth(key)).status_code == 200
    assert values["llm_local_provision_requested"] == [_GUFO]
    # The base an install serves files from cannot be uninstalled under it.
    resp = client.post(f"/api/debug/llm/local-models/{_BASE}/uninstall", headers=_auth(key))
    assert resp.status_code == 409 and _GUFO in resp.json()["detail"]

    assert client.delete(path, headers=_auth(key)).status_code == 200
    assert values["llm_local_provision_requested"] == []

    up = f"/api/debug/llm/local-models/{_BASE}/uninstall"
    assert client.post(up, headers=_auth(key)).status_code == 200
    assert values["llm_local_remove_requested"] == [_BASE]
    assert client.delete(up, headers=_auth(key)).status_code == 200
    assert values["llm_local_remove_requested"] == []


def test_the_console_keeps_the_owner_routes_refusals(
    console: tuple[TestClient, str, Any],
) -> None:
    client, key, _ = console
    # Already installed: nothing to queue.
    resp = client.post(f"/api/debug/llm/local-models/{_BASE}/install", headers=_auth(key))
    assert resp.status_code == 409
    resp = client.post("/api/debug/llm/local-models/no-such-model/install", headers=_auth(key))
    assert resp.status_code == 404


@pytest.mark.parametrize("method", ["POST", "DELETE"])
@pytest.mark.parametrize("action", ["install", "uninstall"])
def test_the_queue_routes_need_the_debug_token(
    console: tuple[TestClient, str, Any], method: str, action: str
) -> None:
    client, _, state = console
    resp = client.request(method, f"/api/debug/llm/local-models/{_GUFO}/{action}")
    assert resp.status_code in (401, 403)
    assert "llm_local_provision_requested" not in state.settings_store.values
