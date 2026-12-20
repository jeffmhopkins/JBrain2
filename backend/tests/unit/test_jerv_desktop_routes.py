"""Giving Jerv a desktop session (docs/plans/JERV_DESKTOP_PLAN.md D1): the owner's
`/api/coder/jerv-desktop` and the debug console's twin."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from jbrain.api import debug
from tests.unit.test_coder_routes import Store, _app
from tests.unit.test_coder_sessions import FakeRepo, Sup, _row, make_deps
from tests.unit.test_debug_api import _auth, _state, debug_client  # noqa: F401 - fixture

SID = "abcdefghijk"
PLAIN = "plainplainx"


class JervStore(Store):
    def __init__(self) -> None:
        super().__init__()
        self.values: dict[str, Any] = {}

    async def jerv_desktop_sid(self, ctx: Any) -> str | None:
        sid = self.values.get("jerv_desktop_sid")
        return sid if isinstance(sid, str) and sid else None

    async def upsert(self, ctx: Any, key: str, value: Any) -> None:
        self.values[key] = value


def _rows() -> FakeRepo:
    return FakeRepo(
        [
            replace(_row("running", sid=SID), desktop=True),
            _row("running", sid=PLAIN),
        ]
    )


def test_the_owner_gives_and_takes_back_the_desktop() -> None:
    client, _, _ = _app(repo=_rows())
    store = JervStore()
    client.app.state.settings_store = store  # type: ignore[attr-defined]
    with client:
        assert client.get("/api/coder/jerv-desktop").json() == {"sid": None, "session": None}
        r = client.put("/api/coder/jerv-desktop", json={"sid": SID})
        assert r.status_code == 200
        assert r.json()["sid"] == SID and r.json()["session"]["desktop"] is True
        assert "gateway_ip" not in r.json()["session"]
        assert client.get("/api/coder/jerv-desktop").json()["sid"] == SID
        assert client.put("/api/coder/jerv-desktop", json={"sid": PLAIN}).status_code == 409
        assert client.put("/api/coder/jerv-desktop", json={"sid": "nosuchsessn"}).status_code == 404
        assert store.values["jerv_desktop_sid"] == SID
        r = client.put("/api/coder/jerv-desktop", json={"sid": None})
        assert r.json() == {"sid": None, "session": None}


def test_only_the_owner_may() -> None:
    client, _, _ = _app(repo=_rows(), owner=False)
    with client:
        assert client.get("/api/coder/jerv-desktop").status_code == 403
        assert client.put("/api/coder/jerv-desktop", json={"sid": SID}).status_code == 403


@pytest.fixture
def wired(
    debug_client: tuple[TestClient, str],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[tuple[TestClient, str, JervStore]]:
    client, key = debug_client
    store = JervStore()

    async def owner(maker: Any) -> str:
        return "00000000-0000-0000-0000-000000000001"

    monkeypatch.setattr(debug, "owner_principal_id", owner)
    monkeypatch.setattr(debug, "_store", lambda request: store)
    _state(client).coder_deps = make_deps(Sup(), repo=_rows())
    yield client, key, store


def test_the_debug_console_reads_and_sets_it(wired: tuple[TestClient, str, JervStore]) -> None:
    client, key, store = wired
    assert client.get("/api/debug/coder/jerv-desktop").status_code == 401
    got = client.get("/api/debug/coder/jerv-desktop", headers=_auth(key))
    assert got.json() == {"sid": None, "session": None}
    r = client.put("/api/debug/coder/jerv-desktop", json={"sid": SID}, headers=_auth(key))
    assert r.status_code == 200 and r.json()["sid"] == SID
    r = client.put("/api/debug/coder/jerv-desktop", json={"sid": PLAIN}, headers=_auth(key))
    assert r.status_code == 409
    r = client.put("/api/debug/coder/jerv-desktop", json={"sid": None}, headers=_auth(key))
    assert r.json()["sid"] is None and store.values["jerv_desktop_sid"] is None
