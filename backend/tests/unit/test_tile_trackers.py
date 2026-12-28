"""The owner's Tiles: the key download (Tile's API faked), matching an advert to a key, and
the settings surface that stores the sign-in like other credentials and never echoes it."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import struct
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jbrain.api.debug import name_owner_tiles
from jbrain.auth import service as auth_service
from jbrain.config import Settings
from jbrain.main import create_app
from jbrain.settings_store import SECRET_SETTING_KEYS, TILE_TRACKERS_KEY
from jbrain.tile_trackers import ids
from jbrain.tile_trackers.cloud import TileAuthError, TileRequestError, fetch_tiles
from tests.unit.fakes import FakeAuthRepo, FakeSettingsStore

KEY = base64.b64encode(bytes(range(16))).decode()
UUID = "0123456789abcdef"
ROW = {"tile_uuid": UUID, "name": "Keys", "archetype": "KEYS", "auth_key": KEY}


def _advert(ctr: int, key: str = KEY, uuid: str = UUID) -> str:
    """0xFEED service data for counter `ctr`, built independently of the module under test."""

    def mac(k: bytes, m: bytes) -> bytes:
        return hmac.new(k, m.ljust(32, b"\0"), hashlib.sha256).digest()

    seed = mac(base64.b64decode(key), bytes.fromhex(uuid) + b"identity")[:16]
    return (b"\x02\x00" + mac(seed, struct.pack("<I", ctr))[:8]).hex()


def test_an_advert_from_any_point_in_the_cycle_matches_its_tile() -> None:
    assert ids.match(_advert(0), [ROW]) is ROW
    assert ids.match(_advert(8640), [ROW]) is ROW


def test_someone_elses_tile_and_junk_match_nothing() -> None:
    other = base64.b64encode(b"\xff" * 16).decode()
    assert ids.match(_advert(5, key=other), [ROW]) is None
    assert ids.match("zz", [ROW]) is None
    assert ids.match(_advert(5), [{"tile_uuid": UUID}]) is None
    assert ids.match(_advert(5), [{**ROW, "auth_key": "!!notbase64"}]) is None


def test_an_old_unhashed_tile_is_never_guessed_at() -> None:
    assert ids.match("00" + UUID + "00", [ROW]) is None


def test_the_keys_and_the_password_are_secrets() -> None:
    assert {TILE_TRACKERS_KEY, "tile_password", "tile_email"} <= SECRET_SETTING_KEYS


def _tile_api(password: str = "pw", *, details: dict[str, Any] | None = None):
    seen: list[httpx.Request] = []

    def handle(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        path = req.url.path
        if req.method == "PUT" and "/clients/" in path:
            return httpx.Response(200, json={"result": {}})
        if path.endswith("/sessions"):
            if f"password={password}" not in req.content.decode():
                return httpx.Response(401, json={})
            return httpx.Response(
                200,
                json={"result": {"user": {"user_uuid": "u"}}},
                headers={"set-cookie": "tile_session=abc; Path=/"},
            )
        if req.headers.get("cookie") != "tile_session=abc":
            return httpx.Response(401, json={})
        if path.endswith("/tiles/tile_states"):
            return httpx.Response(
                200, json={"result": [{"tile_id": UUID}, {"tile_id": "label"}, {"tile_id": "x"}]}
            )
        if path.endswith("/tiles/label"):
            return httpx.Response(412, json={})
        if path.endswith("/tiles/x"):
            return httpx.Response(200, json={"result": {"tile_uuid": "x", "name": "No key"}})
        body = details or {"tile_uuid": UUID, "name": "Keys", "archetype": "KEYS", "auth_key": KEY}
        return httpx.Response(200, json={"result": body})

    return httpx.MockTransport(handle), seen


async def test_sign_in_returns_only_tiles_with_a_key_and_sends_tiles_headers() -> None:
    transport, seen = _tile_api()
    tiles = await fetch_tiles("me@example.com", "pw", transport=transport)
    assert [t.as_row() for t in tiles] == [ROW]
    assert all(r.headers["tile_app_id"] == "ios-tile-production" for r in seen)
    assert len({r.headers["tile_client_uuid"] for r in seen}) == 1


async def test_a_wrong_password_is_an_auth_error() -> None:
    transport, _ = _tile_api(password="other")
    with pytest.raises(TileAuthError):
        await fetch_tiles("me@example.com", "pw", transport=transport)


async def test_a_refusal_before_the_sign_in_is_not_called_a_bad_password() -> None:
    transport = httpx.MockTransport(lambda _r: httpx.Response(403, text="blocked"))
    with pytest.raises(TileRequestError, match="refused the box"):
        await fetch_tiles("me@example.com", "pw", transport=transport)


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(500, json={}),
        httpx.Response(200, text="<html>"),
        httpx.Response(200, json=[1]),
        httpx.Response(200, json={"result": "nope"}),
    ],
)
async def test_tile_answering_oddly_is_a_request_error(response: httpx.Response) -> None:
    transport = httpx.MockTransport(lambda _r: response)
    with pytest.raises(TileRequestError):
        await fetch_tiles("me@example.com", "pw", transport=transport)


async def test_an_unreachable_tile_is_a_request_error() -> None:
    def down(_r: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route")

    with pytest.raises(TileRequestError, match="couldn't reach"):
        await fetch_tiles("me@example.com", "pw", transport=httpx.MockTransport(down))


class FakeSightings:
    def __init__(self) -> None:
        self.rows: dict[str, list[Any]] = {}
        self.forgotten = False

    async def recent(self, ctx: object, tile_uuids: list[str]) -> dict[str, list[Any]]:
        return {t: self.rows[t] for t in tile_uuids if t in self.rows}

    async def forget(self, ctx: object, keep: list[str] | None = None) -> None:
        self.forgotten = keep is None
        self.kept = keep
        self.rows = {t: r for t, r in self.rows.items() if t in (keep or [])}


def _settings(**kw: Any) -> Settings:
    kw.setdefault("secure_cookies", False)
    kw.setdefault("database_url", "postgresql+asyncpg://nobody@localhost:1/none")
    return Settings(**kw)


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
        app.state.tile_transport = _tile_api()[0]
        app.state.tile_sightings = FakeSightings()
        yield test_client, app, store


def test_requires_auth() -> None:
    app = create_app(_settings())
    with TestClient(app) as anon:
        app.state.auth_repo = FakeAuthRepo()
        assert anon.get("/api/settings/tiles").status_code == 401
        assert anon.post("/api/settings/tiles/link", json={}).status_code == 401
        assert anon.delete("/api/settings/tiles").status_code == 401
        assert anon.get("/api/tile-trackers").status_code == 401


def test_linking_keeps_keys_never_the_password_and_never_echoes_a_key(
    client: tuple[TestClient, FastAPI, FakeSettingsStore],
) -> None:
    test_client, app, store = client
    empty = {"email": "", "password_present": False, "linked": False, "tiles": []}
    assert test_client.get("/api/settings/tiles").json() == empty

    resp = test_client.post(
        "/api/settings/tiles/link", json={"email": " me@example.com ", "password": "pw"}
    )

    assert resp.status_code == 200
    assert resp.json() == {
        "email": "me@example.com",
        "password_present": True,
        "linked": True,
        "tiles": [{"id": UUID, "name": "Keys", "archetype": "KEYS"}],
    }
    assert KEY not in resp.text and '"pw"' not in resp.text
    assert store.values[TILE_TRACKERS_KEY] == [ROW]
    assert store.values["tile_password"] == "pw"
    assert app.state.tile_sightings.kept == [UUID]  # a relink drops the old Tiles' history
    # A refresh signs in again with the stored pair.
    store.values[TILE_TRACKERS_KEY] = []
    assert test_client.post("/api/settings/tiles/link", json={}).json()["linked"] is True
    assert test_client.delete("/api/settings/tiles").json() == empty
    assert app.state.tile_sightings.forgotten
    assert test_client.post("/api/settings/tiles/link", json={}).status_code == 400


def test_a_new_email_never_borrows_the_saved_password(
    client: tuple[TestClient, FastAPI, FakeSettingsStore],
) -> None:
    test_client, _, store = client
    store.values["tile_email"], store.values["tile_password"] = "me@example.com", "pw"
    resp = test_client.post("/api/settings/tiles/link", json={"email": "other@example.com"})
    assert resp.status_code == 400 and "Enter your Tile" in resp.json()["detail"]
    assert test_client.post("/api/settings/tiles/link", json={"email": "me@example.com"}).json()[
        "linked"
    ]


def test_a_wrong_password_says_so_and_keeps_what_was_linked(
    client: tuple[TestClient, FastAPI, FakeSettingsStore],
) -> None:
    test_client, app, store = client
    store.values[TILE_TRACKERS_KEY] = [ROW]
    store.values["tile_email"], store.values["tile_password"] = "a@b.c", "pw"
    resp = test_client.post("/api/settings/tiles/link", json={"password": "typo"})
    assert resp.status_code == 400 and "didn't accept" in resp.json()["detail"]
    # A rejected password never replaces the one that works.
    assert store.values[TILE_TRACKERS_KEY] == [ROW]
    assert store.values["tile_password"] == "pw"

    app.state.tile_transport = httpx.MockTransport(lambda _r: httpx.Response(503, json={}))
    resp = test_client.post("/api/settings/tiles/link", json={"email": "a@b.c", "password": "pw"})
    assert resp.status_code == 502


def test_an_account_with_no_usable_tiles_is_refused(
    client: tuple[TestClient, FastAPI, FakeSettingsStore],
) -> None:
    test_client, app, _ = client
    app.state.tile_transport = _tile_api(details={"tile_uuid": UUID, "name": "Keys"})[0]
    resp = test_client.post("/api/settings/tiles/link", json={"email": "a@b.c", "password": "pw"})
    assert resp.status_code == 400 and "no Tiles" in resp.json()["detail"]


def test_junk_rows_are_dropped_on_read(
    client: tuple[TestClient, FastAPI, FakeSettingsStore],
) -> None:
    test_client, _, store = client
    store.values[TILE_TRACKERS_KEY] = [ROW, {"name": 3}, "x"]
    assert len(test_client.get("/api/settings/tiles").json()["tiles"]) == 1
    store.values[TILE_TRACKERS_KEY] = "junk"
    assert test_client.get("/api/settings/tiles").json()["linked"] is False


def _scan(*feeds: str) -> dict[str, Any]:
    return {
        "ok": True,
        "tiles": [
            {
                "address": f"AA:{i}",
                "rssi_max": -60 - i,
                "rssi_median": -61,
                "heard": 3,
                "service_data": {"feed": f},
            }
            for i, f in enumerate(feeds)
        ],
    }


def test_an_unlinked_scan_names_nobody() -> None:
    out = name_owner_tiles(_scan(_advert(3)), [])
    assert out["linked"] is False and out["tiles"] == []
    assert out["other_tiles"] == [{"rssi_max": -60, "rssi_median": -61, "heard": 3}]
    assert "AA:0" not in repr(out)


def test_a_linked_scan_names_mine_and_strips_identity_from_the_rest() -> None:
    other = base64.b64encode(b"\xee" * 16).decode()
    out = name_owner_tiles(_scan(_advert(7), _advert(7, key=other)), [ROW])

    assert [t["name"] for t in out["tiles"]] == ["Keys"]
    assert out["other_tiles"] == [{"rssi_max": -61, "rssi_median": -61, "heard": 3}]
    assert "AA:1" not in repr(out)


def test_the_location_screen_list_has_names_and_ids_but_no_key(
    client: tuple[TestClient, FastAPI, FakeSettingsStore],
) -> None:
    test_client, _, store = client
    assert test_client.get("/api/tile-trackers").json() == {"tiles": []}
    store.values[TILE_TRACKERS_KEY] = [ROW]
    resp = test_client.get("/api/tile-trackers")
    assert resp.json() == {
        "tiles": [
            {
                "id": UUID,
                "name": "Keys",
                "archetype": "KEYS",
                "last_heard": None,
                "signal": None,
                "recent": [],
            }
        ]
    }
    assert KEY not in resp.text


def test_the_list_carries_last_heard_signal_and_recent_visits(
    client: tuple[TestClient, FastAPI, FakeSettingsStore],
) -> None:
    from datetime import UTC, datetime, timedelta
    from types import SimpleNamespace

    test_client, app, store = client
    store.values[TILE_TRACKERS_KEY] = [ROW]
    now = datetime.now(UTC)
    box = SimpleNamespace(
        source="box",
        first_at=now - timedelta(minutes=9),
        last_at=now - timedelta(minutes=1),
        lat=None,
        lon=None,
        accuracy_m=None,
        place_name="Near the box",
        last_rssi=-66,
    )
    phone = SimpleNamespace(
        source="phone",
        first_at=now - timedelta(hours=3),
        last_at=now - timedelta(hours=2),
        lat=40.0,
        lon=-75.0,
        accuracy_m=12.0,
        place_name=None,
        last_rssi=-80,
    )
    app.state.tile_sightings.rows = {UUID: [box, phone]}

    (tile,) = test_client.get("/api/tile-trackers").json()["tiles"]

    assert tile["last_heard"]["by"] == "box"
    assert tile["last_heard"]["place_name"] == "Near the box"
    assert tile["signal"]["rssi"] == -66 and tile["signal"]["by"] == "box"
    assert [r["by"] for r in tile["recent"]] == ["box", "phone"]
    assert tile["recent"][1]["lat"] == 40.0

    box.last_at = now - timedelta(minutes=30)
    (tile,) = test_client.get("/api/tile-trackers").json()["tiles"]
    assert tile["signal"] is None  # heard, but not near anything now
