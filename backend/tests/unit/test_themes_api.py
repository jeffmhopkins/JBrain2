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


def _put(test_client: TestClient, theme: dict[str, Any]) -> Any:
    body = {k: v for k, v in theme.items() if k != "id"}
    return test_client.put(f"/api/themes/{theme['id']}", json=body)


def test_put_adds_replaces_and_lowercases(client: Box) -> None:
    test_client, store = client
    resp = _put(
        test_client, _theme(colors={**COLORS, "bg": "#ABCDEF"}, name="  Kitchen   at night ")
    )
    assert resp.status_code == 200
    saved = resp.json()["themes"][0]
    assert saved["colors"]["bg"] == "#abcdef"
    assert saved["name"] == "Kitchen at night"
    _put(test_client, _theme("b"))
    _put(test_client, _theme("a", name="Renamed"))
    themes = test_client.get("/api/themes").json()["themes"]
    assert [(t["id"], t["name"]) for t in themes] == [("mine-a", "Renamed"), ("mine-b", "Theme b")]
    assert len(store.values[THEMES_KEY]) == 2  # type: ignore[arg-type]


def test_writes_touch_one_theme_so_two_phones_never_undo_each_other(client: Box) -> None:
    test_client, _ = client
    _put(test_client, _theme("a"))
    # Phone B adds one while phone A (which never saw it) deletes another: both survive.
    _put(test_client, _theme("b"))
    assert test_client.delete("/api/themes/mine-a").json()["themes"][0]["id"] == "mine-b"
    # Deleting what is already gone is fine: another phone got there first.
    assert test_client.delete("/api/themes/mine-a").status_code == 200


@pytest.mark.parametrize(
    "bad",
    [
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
    assert _put(test_client, bad).status_code == 422
    assert THEMES_KEY not in store.values


@pytest.mark.parametrize("bad_id", ["dark", "mine-", "mine-UPPER", "mine-" + "a" * 25])
def test_an_id_must_be_an_own_theme_id(client: Box, bad_id: str) -> None:
    test_client, _ = client
    assert _put(test_client, _theme(id=bad_id)).status_code == 422
    assert test_client.delete(f"/api/themes/{bad_id}").status_code == 422


def test_put_refuses_one_past_the_cap(client: Box) -> None:
    test_client, store = client
    store.values[THEMES_KEY] = [_theme(str(i)) for i in range(MAX_THEMES)]
    assert _put(test_client, _theme("new")).status_code == 409
    assert _put(test_client, _theme("0", name="Still editable")).status_code == 200


def test_a_bad_stored_entry_drops_alone(client: Box) -> None:
    test_client, store = client
    store.values[THEMES_KEY] = [_theme("a"), {"id": "mine-x"}, "junk", _theme("a"), _theme("b")]
    assert [t["id"] for t in test_client.get("/api/themes").json()["themes"]] == [
        "mine-a",
        "mine-b",
    ]
    store.values[THEMES_KEY] = {"not": "a list"}
    assert test_client.get("/api/themes").json() == {"themes": []}
