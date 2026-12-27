"""/api/themes: the owner's own themes, stored whole in one app.settings key."""

import asyncio
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jbrain.api.themes import COLOR_KEYS, MAX_THEMES
from jbrain.auth import service as auth_service
from jbrain.config import Settings
from jbrain.main import create_app
from jbrain.settings_store import THEMES_KEY
from tests.unit.fakes import FakeAuthRepo, FakeSettingsStore

COLORS = {k: "#123456" for k in COLOR_KEYS}


def _theme(i: str = "a", **kw: Any) -> dict[str, Any]:
    return {"id": f"mine-{i}", "name": f"Theme {i}", "colors": dict(COLORS), **kw}


Box = tuple[TestClient, FakeSettingsStore]


@pytest.fixture
def client() -> Iterator[Box]:
    app: FastAPI = create_app(
        Settings(secure_cookies=False, database_url="postgresql+asyncpg://nobody@localhost:1/none")
    )
    with TestClient(app) as test_client:
        app.state.auth_repo = FakeAuthRepo()
        key = asyncio.run(auth_service.rotate_owner_key(app.state.auth_repo))
        resp = test_client.post("/api/auth/session", json={"owner_key": key, "device_label": "t"})
        assert resp.status_code == 204
        store = FakeSettingsStore()
        app.state.settings_store = store
        yield test_client, store


def test_no_themes_until_one_is_saved(client: Box) -> None:
    test_client, _ = client
    assert test_client.get("/api/themes").json() == {"themes": []}


def test_put_round_trips_and_lowercases(client: Box) -> None:
    test_client, store = client
    theme = _theme(colors={**COLORS, "bg": "#ABCDEF"}, name="  Kitchen   at night ")
    resp = test_client.put("/api/themes", json={"themes": [theme, _theme("b")]})
    assert resp.status_code == 200
    saved = resp.json()["themes"]
    assert saved[0]["colors"]["bg"] == "#abcdef"
    assert saved[0]["name"] == "Kitchen at night"
    assert [t["id"] for t in store.values[THEMES_KEY]] == ["mine-a", "mine-b"]  # type: ignore[union-attr]
    assert test_client.get("/api/themes").json()["themes"] == saved


@pytest.mark.parametrize(
    "bad",
    [
        _theme(id="dark"),  # would shadow a built-in
        _theme(name="   "),
        _theme(name="x" * 41),
        _theme(colors={k: v for k, v in COLORS.items() if k != "violet"}),
        _theme(colors={**COLORS, "lanes": "#000000"}),
        _theme(colors={**COLORS, "bg": "red"}),
        _theme(colors={**COLORS, "bg": "#12345"}),
        {**_theme(), "extra": 1},
    ],
)
def test_put_refuses_a_bad_theme(client: Box, bad: dict[str, Any]) -> None:
    test_client, store = client
    assert test_client.put("/api/themes", json={"themes": [bad]}).status_code == 422
    assert THEMES_KEY not in store.values


def test_put_refuses_duplicates_and_too_many(client: Box) -> None:
    test_client, _ = client
    assert test_client.put("/api/themes", json={"themes": [_theme(), _theme()]}).status_code == 422
    many = [_theme(str(i)) for i in range(MAX_THEMES + 1)]
    assert test_client.put("/api/themes", json={"themes": many}).status_code == 422


def test_a_bad_stored_entry_drops_alone(client: Box) -> None:
    test_client, store = client
    store.values[THEMES_KEY] = [_theme("a"), {"id": "mine-x"}, "junk", _theme("a"), _theme("b")]
    assert [t["id"] for t in test_client.get("/api/themes").json()["themes"]] == [
        "mine-a",
        "mine-b",
    ]
    store.values[THEMES_KEY] = {"not": "a list"}
    assert test_client.get("/api/themes").json() == {"themes": []}
