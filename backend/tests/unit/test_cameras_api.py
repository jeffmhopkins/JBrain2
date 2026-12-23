"""The PWA's /api/cameras surface against a fake Thingino camera: owner-only, status with a
short-lived cache, a still served as a JPEG, moves on the same percent mapping as jerv's
tool and logged with the owner as actor, saved views (one watch view per camera), and the
activity list. The views and the log are in-memory fakes here; their SQL is covered
against Postgres."""

import asyncio
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jbrain.api import cameras as cameras_api
from jbrain.auth import service as auth_service
from jbrain.cameras.activity import ActivityEntry
from jbrain.config import Settings
from jbrain.db.session import SessionContext
from jbrain.main import create_app
from jbrain.settings_store import CAMERAS_KEY
from tests.unit.fake_cameras import FakeActivity, FakeViews
from tests.unit.fake_thingino import HOME, STEPS_PAN, STEPS_TILT, FakeThingino
from tests.unit.fakes import FakeAuthRepo, FakeSettingsStore

CTX = SessionContext(principal_id="owner", principal_kind="owner")
PASSWORD = "hunter2"


def _settings(**kw: Any) -> Settings:
    kw.setdefault("secure_cookies", False)
    kw.setdefault("database_url", "postgresql+asyncpg://nobody@localhost:1/none")
    return Settings(**kw)


async def _no_sleep(_s: float) -> None:
    return None


class Rig:
    def __init__(self, client: TestClient, app: FastAPI) -> None:
        self.client = client
        self.app = app
        self.store = FakeSettingsStore()
        self.store.values[CAMERAS_KEY] = [
            {"id": "porch", "name": "Porch", "host": "192.168.1.40", "user": "root",
             "password": PASSWORD},
            {"id": "garage", "name": "Garage", "host": "192.168.1.41", "user": "root",
             "password": PASSWORD},
        ]  # fmt: skip
        self.fake = FakeThingino(password=PASSWORD)
        self.views = FakeViews()
        self.activity = FakeActivity()
        app.state.settings_store = self.store
        app.state.camera_transport = self.fake.transport()
        app.state.camera_sleep = _no_sleep
        app.state.camera_views = self.views
        app.state.camera_activity = self.activity
        app.state.camera_status_cache = {}


@pytest.fixture
def rig() -> Iterator[Rig]:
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
        yield Rig(test_client, app)


def test_every_route_needs_the_owner() -> None:
    app = create_app(_settings())
    with TestClient(app) as anon:
        app.state.auth_repo = FakeAuthRepo()
        for method, path in [
            ("get", "/api/cameras"),
            ("get", "/api/cameras/activity"),
            ("get", "/api/cameras/porch/still"),
            ("post", "/api/cameras/porch/move"),
            ("get", "/api/cameras/porch/views"),
            ("post", "/api/cameras/porch/views"),
            ("patch", "/api/cameras/porch/views/v"),
            ("delete", "/api/cameras/porch/views/v"),
        ]:
            assert getattr(anon, method)(path).status_code == 401, path


def test_status_says_online_and_where_each_camera_points(rig: Rig) -> None:
    rig.views.rows.clear()
    asyncio.run(rig.views.create(CTX, "porch", "Yard", 50, 50, watch=True))
    body = rig.client.get("/api/cameras").json()
    porch, garage = body["cameras"]
    assert porch == {
        "id": "porch",
        "name": "Porch",
        "online": True,
        "detail": "",
        "pan_pct": 50,
        "tilt_pct": 50,
        "view": "Yard",
        "watch_view": "Yard",
    }
    assert garage["online"] and garage["view"] is None and garage["watch_view"] is None
    # The password never rides a status answer.
    assert PASSWORD not in rig.client.get("/api/cameras").text


def test_status_is_cached_briefly_and_fresh_reprobes(rig: Rig) -> None:
    rig.client.get("/api/cameras")
    logins = rig.fake.logins
    rig.client.get("/api/cameras")
    assert rig.fake.logins == logins
    rig.client.get("/api/cameras", params={"fresh": True})
    assert rig.fake.logins == logins + 2


def test_an_unreachable_camera_reads_offline_with_why(rig: Rig) -> None:
    rig.fake.password = "changed"
    porch = rig.client.get("/api/cameras").json()["cameras"][0]
    assert porch["online"] is False and "password" in porch["detail"]
    assert porch["pan_pct"] is None


def test_the_still_is_a_jpeg_and_is_not_logged(rig: Rig) -> None:
    got = rig.client.get("/api/cameras/porch/still")
    assert got.status_code == 200
    assert got.headers["content-type"] == "image/jpeg"
    assert got.headers["cache-control"] == "no-store"
    assert got.content.startswith(b"\xff\xd8")
    assert rig.activity.entries == []


def test_a_still_from_a_failing_camera_is_a_502(rig: Rig) -> None:
    rig.fake.snapshot_body = b"not a jpeg"
    got = rig.client.get("/api/cameras/porch/still")
    assert got.status_code == 502 and "Porch" in got.json()["detail"]


def test_an_unknown_camera_is_a_404(rig: Rig) -> None:
    assert rig.client.get("/api/cameras/attic/still").status_code == 404
    assert rig.client.post("/api/cameras/attic/move", json={"action": "where"}).status_code == 404
    assert rig.client.get("/api/cameras/attic/views").status_code == 404


def test_a_nudge_uses_the_tools_mapping_and_is_logged_as_the_owner(rig: Rig) -> None:
    got = rig.client.post("/api/cameras/porch/move", json={"action": "nudge", "direction": "right"})
    assert got.status_code == 200
    assert got.json() == {
        "ok": True,
        "detail": "Porch is at pan 60%, tilt 50%.",
        "pan_pct": 60,
        "tilt_pct": 50,
        "view": None,
    }
    assert rig.fake.motor_calls() == [{"d": "g", "x": str(STEPS_PAN // 10), "y": "0"}]
    (entry,) = rig.activity.entries
    assert entry == ActivityEntry(
        camera_id="porch",
        camera_name="Porch",
        kind="move",
        actor="owner",
        action="nudge",
        from_pan=50,
        from_tilt=50,
        to_pan=60,
        to_tilt=50,
    )


def test_goto_home_and_where(rig: Rig) -> None:
    got = rig.client.post("/api/cameras/porch/move", json={"action": "goto", "pan_pct": 0})
    assert got.json()["pan_pct"] == 0 and got.json()["tilt_pct"] == 50
    home = rig.client.post("/api/cameras/porch/move", json={"action": "home"})
    assert (home.json()["pan_pct"], home.json()["tilt_pct"]) == (
        round(100 * HOME[0] / STEPS_PAN),
        round(100 * HOME[1] / STEPS_TILT),
    )
    where = rig.client.post("/api/cameras/porch/move", json={"action": "where"})
    assert where.json()["ok"] is True
    # A read is not a move.
    assert [e.action for e in rig.activity.entries] == ["goto", "home"]


def test_a_nudge_past_the_end_is_refused_with_where_it_is(rig: Rig) -> None:
    rig.fake.x = STEPS_PAN
    got = rig.client.post(
        "/api/cameras/porch/move", json={"action": "nudge", "direction": "right"}
    ).json()
    assert got["ok"] is False and got["detail"].startswith("Already as far right")
    assert got["pan_pct"] == 100
    refused = rig.client.post("/api/cameras/porch/move", json={"action": "goto"}).json()
    assert refused == {
        "ok": False,
        "detail": "goto needs pan_pct, tilt_pct or both (0-100).",
        "pan_pct": None,
        "tilt_pct": None,
        "view": None,
    }
    assert rig.activity.entries == []


def test_a_move_body_is_validated(rig: Rig) -> None:
    for body in (
        {"action": "spin"},
        {"action": "nudge", "direction": "sideways"},
        {"action": "goto", "pan_pct": 101},
        {"action": "where", "extra": 1},
    ):
        assert rig.client.post("/api/cameras/porch/move", json=body).status_code == 422, body


def test_a_failed_move_is_a_502_and_logged(rig: Rig) -> None:
    rig.fake.motor_error = "motor busy"
    got = rig.client.post("/api/cameras/porch/move", json={"action": "home"})
    assert got.status_code == 502
    (entry,) = rig.activity.entries
    assert not entry.ok and "motor busy" in entry.detail


def test_views_save_list_rename_watch_and_delete(rig: Rig) -> None:
    made = rig.client.post(
        "/api/cameras/porch/views", json={"name": "Gate", "pan_pct": 25, "tilt_pct": 80}
    )
    assert made.status_code == 201
    gate = made.json()
    assert (gate["name"], gate["pan_pct"], gate["tilt_pct"], gate["is_watch"]) == (
        "Gate",
        25,
        80,
        False,
    )
    # Neither pan nor tilt: saved where the camera points now.
    rig.fake.x, rig.fake.y = STEPS_PAN // 2, STEPS_TILT // 5
    here = rig.client.post("/api/cameras/porch/views", json={"name": "Drive", "watch": True}).json()
    assert (here["pan_pct"], here["tilt_pct"], here["is_watch"]) == (50, 20, True)
    # A second watch view takes the mark from the first.
    patched = rig.client.patch(
        f"/api/cameras/porch/views/{gate['id']}", json={"name": "Front gate", "watch": True}
    ).json()
    assert patched["name"] == "Front gate" and patched["is_watch"]
    listed = rig.client.get("/api/cameras/porch/views").json()["views"]
    assert [(v["name"], v["is_watch"]) for v in listed] == [("Front gate", True), ("Drive", False)]
    # A view is reached through its own camera only.
    assert rig.client.delete(f"/api/cameras/garage/views/{gate['id']}").status_code == 404
    assert rig.client.delete(f"/api/cameras/porch/views/{gate['id']}").status_code == 204
    assert [v["name"] for v in rig.client.get("/api/cameras/porch/views").json()["views"]] == [
        "Drive"
    ]


def test_a_duplicate_or_blank_view_name_is_refused(rig: Rig) -> None:
    body = {"name": "Gate", "pan_pct": 1, "tilt_pct": 1}
    assert rig.client.post("/api/cameras/porch/views", json=body).status_code == 201
    again = rig.client.post("/api/cameras/porch/views", json={**body, "name": "gate"})
    assert again.status_code == 422 and "already" in again.json()["detail"]
    blank = rig.client.post("/api/cameras/porch/views", json={**body, "name": "\x00"})
    assert blank.status_code == 422
    assert rig.client.patch("/api/cameras/porch/views/nope", json={"name": "x"}).status_code == 404


def test_a_view_saved_where_it_points_needs_the_camera(rig: Rig) -> None:
    rig.fake.password = "changed"
    got = rig.client.post("/api/cameras/porch/views", json={"name": "Gate"})
    assert got.status_code == 502


def test_going_to_a_view_from_the_pwa(rig: Rig) -> None:
    rig.client.post("/api/cameras/porch/views", json={"name": "Gate", "pan_pct": 0, "tilt_pct": 0})
    got = rig.client.post("/api/cameras/porch/move", json={"action": "view", "view": "gate"}).json()
    assert got["ok"] and got["view"] == "Gate" and (got["pan_pct"], got["tilt_pct"]) == (0, 0)
    assert rig.activity.entries[-1].view_name == "Gate"


def test_the_activity_list_pages_and_filters(rig: Rig) -> None:
    for _ in range(3):
        rig.client.post("/api/cameras/porch/move", json={"action": "nudge", "direction": "left"})
    rig.client.post("/api/cameras/garage/move", json={"action": "nudge", "direction": "up"})
    items = rig.client.get("/api/cameras/activity").json()["items"]
    assert [i["camera_id"] for i in items] == ["garage", "porch", "porch", "porch"]
    assert items[0]["actor"] == "owner" and items[0]["kind"] == "move"
    porch = rig.client.get("/api/cameras/activity", params={"camera_id": "porch", "limit": 2})
    page = porch.json()["items"]
    assert len(page) == 2
    older = rig.client.get(
        "/api/cameras/activity", params={"camera_id": "porch", "before": page[-1]["created_at"]}
    ).json()["items"]
    assert len(older) == 1
    assert rig.client.get("/api/cameras/activity", params={"limit": 0}).status_code == 422


def test_removing_a_camera_in_settings_forgets_its_views(rig: Rig) -> None:
    asyncio.run(rig.views.create(CTX, "porch", "Gate", 1, 1))
    asyncio.run(rig.views.create(CTX, "garage", "Bench", 1, 1))
    garage = {"id": "garage", "name": "Garage", "host": "192.168.1.41", "user": "root"}
    assert rig.client.put("/api/settings/cameras", json={"cameras": [garage]}).status_code == 200
    assert [v.name for v in rig.views.rows] == ["Bench"]


def test_a_view_store_that_fails_does_not_fail_the_settings_save(rig: Rig) -> None:
    class Broken(FakeViews):
        async def forget_cameras(self, ctx: SessionContext, keep: Any) -> int:
            raise RuntimeError("database down")

    rig.app.state.camera_views = Broken()
    garage = {"id": "garage", "name": "Garage", "host": "192.168.1.41", "user": "root"}
    assert rig.client.put("/api/settings/cameras", json={"cameras": [garage]}).status_code == 200


def test_the_status_cache_lives_on_the_app() -> None:
    class State:
        pass

    class App:
        state = State()

    class Req:
        app = App()

    cache = cameras_api._status_cache(Req())  # type: ignore[arg-type]  # noqa: SLF001
    assert cache == {} and cameras_api._status_cache(Req()) is cache  # type: ignore[arg-type]  # noqa: SLF001


def test_a_move_from_the_pwa_stops_a_follow_before_it_goes(rig: Rig) -> None:
    yielded: list[str] = []

    class Follow:
        def yield_now(self, camera_id: str) -> None:
            yielded.append(camera_id)

    class Pipeline:
        follow = Follow()

    rig.app.state.motion_pipeline = Pipeline()
    rig.client.post("/api/cameras/porch/move", json={"action": "where"})
    assert yielded == []
    # Refused by `aim`: nothing goes out, so nothing gives way.
    rig.client.post("/api/cameras/porch/move", json={"action": "goto"})
    assert yielded == []
    rig.client.post("/api/cameras/porch/move", json={"action": "home"})
    assert yielded == ["porch"]
