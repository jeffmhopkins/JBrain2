"""The Cameras screen's live cast (api/camera_cast.py, LAN_CAMERAS_PLAN.md W3d) against a fake
Thingino and a fake cast service: owner-only, the camera's still as the record's picture (or a
plain card when the camera doesn't answer), the stream named from the camera's id alone, +5 min
in place of the live one, and Stop. The service's own record and the sidecar call are
test_cast_notice_pg's."""

import asyncio
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jbrain.auth import service as auth_service
from jbrain.cast.service import CastRefused, CastView, LiveUp, TvOutcome
from jbrain.config import Settings
from jbrain.main import create_app
from jbrain.settings_store import CAMERAS_KEY
from tests.unit.fake_thingino import FakeThingino
from tests.unit.fakes import FakeAuthRepo, FakeSettingsStore

PASSWORD = "hunter2"
BIG, PARENTS = "tv-big", "tv-parents"
NOTICE = "6f1c2e0a-1b2c-4d3e-8f90-0123456789ab"


@dataclass
class FakeCasts:
    calls: list[dict[str, Any]] = field(default_factory=list)
    stops: list[str] = field(default_factory=list)
    up: dict[str, LiveUp] = field(default_factory=dict)
    refuse: str | None = None

    async def live(self, **kw: Any) -> CastView:
        self.calls.append(kw)
        if self.refuse:
            raise CastRefused(self.refuse, status=404)
        nid = f"notice-{len(self.calls)}"
        now = datetime.now(UTC)
        tvs = [TvOutcome(tv, "Big TV", "shown", "", f"c{len(self.calls)}") for tv in kw["tv_ids"]]
        if kw.get("replace"):
            self.up.pop(kw["replace"], None)
        self.up[nid] = LiveUp(
            nid,
            kw["camera_id"],
            kw["camera_name"],
            kw["sender"],
            now + timedelta(seconds=kw["seconds"]),
            {t.tv_id: str(t.cast_id) for t in tvs},
            {t.tv_id: t.name for t in tvs},
        )
        return CastView(nid, kw["sender"], "Porch · live", "", kw["seconds"], now, None, tvs)

    def live_now(self) -> list[LiveUp]:
        return list(self.up.values())

    async def frame(self, notice_id: str) -> bytes | None:
        return b"the poster"

    async def stop(self, notice_id: str, tv_ids: list[str] | None = None) -> Any:
        self.stops.append(notice_id)
        if notice_id != NOTICE:
            return None
        return {BIG: True}


class Rig:
    def __init__(self, client: TestClient, app: FastAPI) -> None:
        self.client = client
        store = FakeSettingsStore()
        store.values[CAMERAS_KEY] = [
            {"id": "a1b2c3d4e5f6", "name": "Porch", "host": "192.168.1.40", "user": "root",
             "password": PASSWORD},
        ]  # fmt: skip
        self.fake = FakeThingino(password=PASSWORD)
        self.casts = FakeCasts()
        app.state.settings_store = store
        app.state.camera_transport = self.fake.transport()
        app.state.cast_notices = self.casts
        self.app = app


@pytest.fixture
def rig() -> Iterator[Rig]:
    app = create_app(
        Settings(secure_cookies=False, database_url="postgresql+asyncpg://nobody@localhost:1/n")
    )
    with TestClient(app) as client:
        app.state.auth_repo = FakeAuthRepo()
        key = asyncio.run(auth_service.rotate_owner_key(app.state.auth_repo))
        client.post("/api/auth/session", json={"owner_key": key, "device_label": "t"})
        yield Rig(client, app)


def test_every_route_needs_the_owner() -> None:
    app = create_app(
        Settings(secure_cookies=False, database_url="postgresql+asyncpg://nobody@localhost:1/n")
    )
    with TestClient(app) as anon:
        app.state.auth_repo = FakeAuthRepo()
        for method, path in [
            ("get", "/api/cameras/live-casts"),
            ("post", "/api/cameras/a1b2c3d4e5f6/cast-live"),
            ("post", f"/api/cameras/live-casts/{NOTICE}/extend"),
            ("post", f"/api/cameras/live-casts/{NOTICE}/stop"),
        ]:
            assert getattr(anon, method)(path).status_code == 401, path


def test_a_camera_goes_live_with_its_still_as_the_poster(rig: Rig) -> None:
    resp = rig.client.post(
        "/api/cameras/a1b2c3d4e5f6/cast-live", json={"tv_ids": [BIG], "seconds": 300}
    )
    assert resp.status_code == 200, resp.text
    (call,) = rig.casts.calls
    assert call["camera_id"] == "a1b2c3d4e5f6" and call["camera_name"] == "Porch"
    assert call["sender"] == "owner" and call["seconds"] == 300 and call["tv_ids"] == [BIG]
    assert call["poster"][:3] == b"\xff\xd8\xff"
    body = resp.json()
    assert body["tvs"] == [{"tv_id": BIG, "name": "Big TV", "outcome": "shown", "why": ""}]
    assert body["live"]["camera_id"] == "a1b2c3d4e5f6"
    live = rig.client.get("/api/cameras/live-casts").json()["live"]
    assert [v["notice_id"] for v in live] == [body["notice_id"]]


def test_a_camera_that_does_not_answer_still_goes_live_under_a_plain_card(rig: Rig) -> None:
    def down(_r: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route")

    rig.app.state.camera_transport = httpx.MockTransport(down)
    resp = rig.client.post("/api/cameras/a1b2c3d4e5f6/cast-live", json={"tv_ids": [BIG]})
    assert resp.status_code == 200, resp.text
    assert rig.casts.calls[0]["poster"] is None and rig.casts.calls[0]["seconds"] == 300


@pytest.mark.parametrize(
    "body",
    [{"tv_ids": []}, {"tv_ids": [BIG], "seconds": 1}, {"tv_ids": [BIG], "seconds": 99999}],
)
def test_a_bad_ask_is_refused_at_the_door(rig: Rig, body: dict[str, Any]) -> None:
    assert rig.client.post("/api/cameras/a1b2c3d4e5f6/cast-live", json=body).status_code == 422
    assert rig.casts.calls == []


def test_an_unknown_camera_is_not_found(rig: Rig) -> None:
    resp = rig.client.post("/api/cameras/nope/cast-live", json={"tv_ids": [BIG]})
    assert resp.status_code == 404 and rig.casts.calls == []


def test_more_time_adds_to_what_is_left_on_the_same_tvs(rig: Rig) -> None:
    first = rig.client.post(
        "/api/cameras/a1b2c3d4e5f6/cast-live", json={"tv_ids": [BIG], "seconds": 300}
    ).json()
    resp = rig.client.post(
        f"/api/cameras/live-casts/{first['notice_id']}/extend", json={"seconds": 300}
    )
    assert resp.status_code == 200, resp.text
    second = rig.casts.calls[1]
    assert second["replace"] == first["notice_id"] and second["tv_ids"] == [BIG]
    # About 5 min were left; 5 more makes about 10, not a fresh 5.
    assert 595 <= second["seconds"] <= 600 and second["poster"] == b"the poster"
    live = rig.client.get("/api/cameras/live-casts").json()["live"]
    assert [v["notice_id"] for v in live] == [resp.json()["notice_id"]]


def test_more_time_never_cuts_an_until_i_stop_cast_short(rig: Rig) -> None:
    first = rig.client.post(
        "/api/cameras/a1b2c3d4e5f6/cast-live", json={"tv_ids": [BIG], "seconds": 7200}
    ).json()
    rig.client.post(f"/api/cameras/live-casts/{first['notice_id']}/extend", json={})
    assert rig.casts.calls[1]["seconds"] == 7200


def test_more_time_on_nothing_live_is_not_found(rig: Rig) -> None:
    resp = rig.client.post(f"/api/cameras/live-casts/{NOTICE}/extend", json={})
    assert resp.status_code == 404 and rig.casts.calls == []


def test_a_refused_live_cast_says_why(rig: Rig) -> None:
    rig.casts.refuse = "no_tvs"
    resp = rig.client.post("/api/cameras/a1b2c3d4e5f6/cast-live", json={"tv_ids": [BIG]})
    assert resp.status_code == 404 and resp.json()["detail"]["reason"] == "no_tvs"


def test_stop_takes_it_down_and_a_junk_id_asks_nothing(rig: Rig) -> None:
    resp = rig.client.post(f"/api/cameras/live-casts/{NOTICE}/stop")
    assert resp.status_code == 200 and resp.json() == {"stopped": {BIG: True}}
    other = "00000000-0000-4000-8000-000000000000"
    assert rig.client.post(f"/api/cameras/live-casts/{other}/stop").status_code == 404
    assert rig.client.post("/api/cameras/live-casts/not-a-uuid/stop").status_code == 404
    assert rig.casts.stops == [NOTICE, other]
