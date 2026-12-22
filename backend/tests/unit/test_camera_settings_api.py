"""The /api/settings/cameras surface: add, edit and remove cameras, the private-LAN guard on
every address, a password that is never echoed and kept when a save leaves it out, and the
Test button against a fake Thingino camera (no network)."""

import asyncio
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jbrain.auth import service as auth_service
from jbrain.cameras.config import (
    MAX_CAMERAS,
    CameraConfig,
    find_camera,
    parse_cameras,
)
from jbrain.config import Settings
from jbrain.main import create_app
from jbrain.settings_store import CAMERAS_KEY, SECRET_SETTING_KEYS
from tests.unit.fake_thingino import FakeThingino
from tests.unit.fakes import FakeAuthRepo, FakeSettingsStore

PASSWORD = "hunter2-very-secret"


def _settings(**kw: Any) -> Settings:
    kw.setdefault("secure_cookies", False)
    kw.setdefault("database_url", "postgresql+asyncpg://nobody@localhost:1/none")
    return Settings(**kw)


Rig = tuple[TestClient, FastAPI, FakeSettingsStore, FakeThingino]


@pytest.fixture
def client() -> Iterator[Rig]:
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
        fake = FakeThingino(password=PASSWORD)
        app.state.camera_transport = fake.transport()
        yield test_client, app, store, fake


def _porch(**over: Any) -> dict[str, Any]:
    return {"name": "Porch", "host": "192.168.1.40", "user": "root", "password": PASSWORD, **over}


def test_requires_auth() -> None:
    app = create_app(_settings())
    with TestClient(app) as anon:
        app.state.auth_repo = FakeAuthRepo()
        assert anon.get("/api/settings/cameras").status_code == 401
        assert anon.put("/api/settings/cameras", json={"cameras": []}).status_code == 401
        assert anon.post("/api/settings/cameras/test", json=_porch()).status_code == 401


def test_the_cameras_row_is_a_secret() -> None:
    assert CAMERAS_KEY in SECRET_SETTING_KEYS


def test_starts_empty(client: Rig) -> None:
    assert client[0].get("/api/settings/cameras").json() == {"cameras": []}


def test_a_saved_password_is_stored_but_never_echoed(client: Rig) -> None:
    test_client, _, store, _ = client
    put = test_client.put("/api/settings/cameras", json={"cameras": [_porch()]})
    assert put.status_code == 200
    got = test_client.get("/api/settings/cameras")
    for response in (put, got):
        assert PASSWORD not in response.text
        (camera,) = response.json()["cameras"]
        assert "password" not in camera
        assert camera["has_password"] is True
        assert camera["name"] == "Porch" and camera["host"] == "192.168.1.40"
    stored = store.values[CAMERAS_KEY]
    assert isinstance(stored, list) and stored[0]["password"] == PASSWORD


def test_an_edit_without_a_password_keeps_the_saved_one(client: Rig) -> None:
    test_client, _, store, _ = client
    saved = test_client.put("/api/settings/cameras", json={"cameras": [_porch()]}).json()
    cam_id = saved["cameras"][0]["id"]
    edited = test_client.put(
        "/api/settings/cameras",
        json={
            "cameras": [
                {"id": cam_id, "name": "Front porch", "host": "192.168.1.41", "user": "root"},
                {"name": "Garage", "host": "10.0.0.9", "user": "root", "password": ""},
            ]
        },
    ).json()["cameras"]
    assert [c["id"] for c in edited][0] == cam_id
    assert [c["has_password"] for c in edited] == [True, False]
    stored = {c["name"]: c for c in store.values[CAMERAS_KEY]}  # type: ignore[union-attr]
    assert stored["Front porch"]["password"] == PASSWORD
    assert stored["Front porch"]["host"] == "192.168.1.41"
    assert stored["Garage"]["password"] == ""
    # A new password replaces the saved one.
    test_client.put(
        "/api/settings/cameras",
        json={"cameras": [{"id": cam_id, **_porch(password="new-one")}]},
    )
    assert store.values[CAMERAS_KEY][0]["password"] == "new-one"  # type: ignore[index]


def test_an_unknown_id_is_a_new_camera_with_no_borrowed_password(client: Rig) -> None:
    test_client, _, store, _ = client
    test_client.put("/api/settings/cameras", json={"cameras": [_porch()]})
    out = test_client.put(
        "/api/settings/cameras",
        json={"cameras": [{"id": "forged", "name": "X", "host": "192.168.1.2", "user": "u"}]},
    ).json()["cameras"]
    assert out[0]["id"] != "forged" and out[0]["has_password"] is False


def test_removing_a_camera_drops_it(client: Rig) -> None:
    test_client, _, store, _ = client
    test_client.put("/api/settings/cameras", json={"cameras": [_porch()]})
    assert test_client.put("/api/settings/cameras", json={"cameras": []}).json() == {"cameras": []}
    assert store.values[CAMERAS_KEY] == []


@pytest.mark.parametrize(
    "host",
    [
        "8.8.8.8",
        "127.0.0.1",
        "0.0.0.0",
        "172.18.0.2",
        "::ffff:127.0.0.1",
        "cam.example.com",
        "camera.local",
        "192.168.1.40:8080",
        "http://192.168.1.40",
        "224.0.0.1",
        "169.254.169.254",
    ],
)
def test_an_address_off_the_home_network_is_refused(client: Rig, host: str) -> None:
    test_client, _, store, _ = client
    put = test_client.put("/api/settings/cameras", json={"cameras": [_porch(host=host)]})
    assert put.status_code == 422 and "home network" in put.json()["detail"]
    assert CAMERAS_KEY not in store.values
    probe = test_client.post("/api/settings/cameras/test", json=_porch(host=host))
    assert probe.status_code == 422


@pytest.mark.parametrize("host", ["192.168.1.40", "10.1.2.3", "172.16.5.5", "fe80::1"])
def test_house_addresses_are_accepted(client: Rig, host: str) -> None:
    put = client[0].put("/api/settings/cameras", json={"cameras": [_porch(host=f" {host} ")]})
    assert put.status_code == 200 and put.json()["cameras"][0]["host"] == host


def test_names_must_be_present_and_distinct(client: Rig) -> None:
    test_client = client[0]
    blank = test_client.put("/api/settings/cameras", json={"cameras": [_porch(name="  \t ")]})
    assert blank.status_code == 422 and "needs a name" in blank.json()["detail"]
    twice = test_client.put(
        "/api/settings/cameras", json={"cameras": [_porch(), _porch(name="porch")]}
    )
    assert twice.status_code == 422 and "two cameras" in twice.json()["detail"]
    too_many = test_client.put(
        "/api/settings/cameras",
        json={"cameras": [_porch(name=f"c{i}") for i in range(MAX_CAMERAS + 1)]},
    )
    assert too_many.status_code == 422


def test_test_grabs_a_frame_and_reads_the_position(client: Rig) -> None:
    out = client[0].post("/api/settings/cameras/test", json=_porch()).json()
    assert out["ok"] is True
    assert out["image"].startswith("data:image/jpeg;base64,")
    assert (out["pan_pct"], out["tilt_pct"]) == (50, 50)
    assert "pan 50%, tilt 50%" in out["detail"]
    assert PASSWORD not in str(out)


def test_test_borrows_a_saved_password_by_id(client: Rig) -> None:
    test_client = client[0]
    cam_id = test_client.put("/api/settings/cameras", json={"cameras": [_porch()]}).json()[
        "cameras"
    ][0]["id"]
    body = {"id": cam_id, "host": "192.168.1.40", "user": "root"}
    assert test_client.post("/api/settings/cameras/test", json=body).json()["ok"] is True
    unknown = {"id": "nope", "host": "192.168.1.40", "user": "root"}
    out = test_client.post("/api/settings/cameras/test", json=unknown).json()
    assert out["ok"] is False and "password" in out["detail"]


def test_test_reports_a_wrong_password(client: Rig) -> None:
    out = client[0].post("/api/settings/cameras/test", json=_porch(password="wrong")).json()
    assert out == {
        "ok": False,
        "detail": "No still: the camera refused the user name or password.",
        "image": None,
        "pan_pct": None,
        "tilt_pct": None,
    }


def test_test_keeps_the_still_when_the_motors_fail(client: Rig) -> None:
    test_client, _, _, fake = client
    fake.motor_error = "no motors"
    out = test_client.post("/api/settings/cameras/test", json=_porch()).json()
    assert out["ok"] is False and out["image"].startswith("data:image/jpeg")
    assert out["detail"] == "Got a still, but not the motors: the camera said: no motors."


def test_test_without_a_decodable_thumbnail_still_passes(client: Rig) -> None:
    test_client, _, _, fake = client
    fake.snapshot_body = b"\xff\xd8 not really a jpeg"
    out = test_client.post("/api/settings/cameras/test", json=_porch()).json()
    assert out["ok"] is True and out["image"] is None


def test_parse_drops_junk_rows_and_re_checks_the_host() -> None:
    good = {"id": "a", "name": "Porch", "host": "192.168.1.40", "user": "root", "password": ""}
    rows = [
        good,
        {**good, "id": "b", "name": "PORCH"},  # a duplicate name
        {**good, "id": "c", "name": "Out", "host": "8.8.8.8"},
        {**good, "id": "d", "name": "Num", "user": 7},
        {**good, "id": "", "name": "No id"},
        "junk",
    ]
    assert [c.id for c in parse_cameras(rows)] == ["a"]
    assert parse_cameras({"not": "a list"}) == []


def test_find_camera_by_name_without_case() -> None:
    cams = [
        CameraConfig("a", "Porch", "192.168.1.40", "u", ""),
        CameraConfig("b", "Garage", "10.0.0.2", "u", ""),
    ]
    assert find_camera(cams, " garage ") == cams[1]
    assert find_camera(cams, "") is None
    assert find_camera(cams[:1], "") == cams[0]
    assert find_camera(cams, "attic") is None
