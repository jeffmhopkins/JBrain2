"""The /api/settings/reddit surface: owner-only client ID + secret entry and a live "Test"
probe, with Reddit's HTTP faked. The secret is stored but never echoed back."""

import asyncio
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jbrain.auth import service as auth_service
from jbrain.config import Settings
from jbrain.main import create_app
from jbrain.web.reddit import RedditReader
from tests.unit.fakes import FakeAuthRepo, FakeSettingsStore


def _settings(**kw: Any) -> Settings:
    kw.setdefault("secure_cookies", False)
    kw.setdefault("database_url", "postgresql+asyncpg://nobody@localhost:1/none")
    return Settings(**kw)


def _reddit(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/api/v1/access_token":
        if request.headers.get("authorization") != "Basic " + "aWQ6c2VjcmV0":  # id:secret
            return httpx.Response(401, json={"error": "invalid_grant"})
        return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
    return httpx.Response(200, json={"data": {"children": []}})


@pytest.fixture
def client() -> Iterator[tuple[TestClient, FastAPI, FakeSettingsStore]]:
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
        store = FakeSettingsStore()
        app.state.settings_store = store
        app.state.reddit_reader = RedditReader(
            lambda: store.reddit_credentials(None), transport=httpx.MockTransport(_reddit)
        )
        yield test_client, app, store


def test_requires_auth() -> None:
    app = create_app(_settings())
    with TestClient(app) as anon:
        app.state.auth_repo = FakeAuthRepo()
        assert anon.get("/api/settings/reddit").status_code == 401
        assert anon.post("/api/settings/reddit/test").status_code == 401


def test_starts_unconfigured(client: tuple[TestClient, FastAPI, FakeSettingsStore]) -> None:
    test_client, _, _ = client
    body = test_client.get("/api/settings/reddit").json()
    assert body == {"client_id": "", "secret_present": False, "configured": False}
    test = test_client.post("/api/settings/reddit/test").json()
    assert test["ok"] is False and "No Reddit client ID" in test["detail"]


def test_saving_the_pair_never_echoes_the_secret(
    client: tuple[TestClient, FastAPI, FakeSettingsStore],
) -> None:
    test_client, _, store = client
    resp = test_client.put("/api/settings/reddit", json={"client_id": " id ", "secret": "secret"})
    assert resp.json() == {"client_id": "id", "secret_present": True, "configured": True}
    assert "secret" not in resp.json().values()
    assert store.values["reddit_client_secret"] == "secret"
    assert test_client.post("/api/settings/reddit/test").json()["ok"] is True
    # Changing only the ID leaves the secret; clearing the secret turns the reader off.
    test_client.put("/api/settings/reddit", json={"client_id": "other"})
    assert store.values["reddit_client_secret"] == "secret"
    body = test_client.put("/api/settings/reddit", json={"secret": ""}).json()
    assert body["configured"] is False


def test_a_rejected_pair_says_so(client: tuple[TestClient, FastAPI, FakeSettingsStore]) -> None:
    test_client, _, _ = client
    test_client.put("/api/settings/reddit", json={"client_id": "id", "secret": "wrong"})
    test = test_client.post("/api/settings/reddit/test").json()
    assert test["ok"] is False and "rejected" in test["detail"]


def test_an_unknown_field_is_refused(
    client: tuple[TestClient, FastAPI, FakeSettingsStore],
) -> None:
    test_client, _, _ = client
    assert test_client.put("/api/settings/reddit", json={"password": "x"}).status_code == 422
