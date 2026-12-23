"""The motion API: owner-only settings, zones on the watch view, events, daily counts and
the webhook token; and the camera's own webhook, refused without its token (in a header,
never the URL), from any other address (before any read), through the tunnel, or past its
refusal limit, and with a still sent along checked for its size first. Stores are
in-memory fakes; their SQL is covered against Postgres."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jbrain.agent import chat_images
from jbrain.api import camera_motion
from jbrain.auth import service as auth_service
from jbrain.cameras.motion import MotionPipeline
from jbrain.cameras.motion_rules import DetectionSettings, WatchRule
from jbrain.cameras.motion_store import NewEvent, hash_token
from jbrain.cameras.thingino import ThinginoCamera
from jbrain.config import Settings
from jbrain.db.session import SessionContext
from jbrain.settings_store import CAMERAS_KEY
from tests.unit.fake_cameras import FakeActivity, FakeViews
from tests.unit.fake_motion import FakeEvents, FakeMotionSettings, FakePackages, FakeZones
from tests.unit.fake_thingino import FakeThingino, jpeg
from tests.unit.fakes import FakeAuthRepo, FakeSettingsStore

CTX = SessionContext(principal_id="owner", principal_kind="owner")
GROUND = [[0, 50], [100, 50], [100, 100], [0, 100]]
CAMERA_IP = "192.168.1.40"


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
            {"id": "porch", "name": "Porch", "host": CAMERA_IP, "user": "root",
             "password": "hunter2"},
        ]  # fmt: skip
        self.store.values["owner_timezone"] = "America/New_York"
        self.fake = FakeThingino()
        self.views = FakeViews()
        self.activity = FakeActivity()
        self.motion = FakeMotionSettings()
        self.zones = FakeZones(
            lambda vid: next((v.camera_id for v in self.views.rows if v.id == vid), None)
        )
        self.events = FakeEvents()
        self.kept: list[bytes] = []
        app.state.settings_store = self.store
        app.state.camera_views = self.views
        app.state.camera_activity = self.activity
        app.state.camera_motion_settings = self.motion
        app.state.camera_zones = self.zones
        app.state.camera_motion_events = self.events
        self.packages = FakePackages()
        app.state.camera_packages = self.packages

        async def keep(_ctx: SessionContext, _cam: Any, frame: bytes) -> str:
            self.kept.append(frame)
            return "img-1"

        async def cameras(ctx: SessionContext) -> list:
            from jbrain.cameras.config import load_cameras

            return await load_cameras(self.store, ctx)

        app.state.motion_pipeline = MotionPipeline(
            settings=self.motion,
            zones=self.zones,
            events=self.events,
            views=self.views,
            activity=self.activity,
            cameras=cameras,
            camera_factory=lambda c: ThinginoCamera(
                c.host, c.user, c.password, transport=self.fake.transport(), sleep=_no_sleep
            ),
            keep_still=keep,
        )

    def camera(self, ip: str = CAMERA_IP) -> TestClient:
        return TestClient(self.app, client=(ip, 5000))


@pytest.fixture
def rig() -> Iterator[Rig]:
    app = create_app_for_tests()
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


def create_app_for_tests() -> FastAPI:
    from jbrain.main import create_app

    return create_app(_settings())


def test_every_owner_route_needs_the_owner() -> None:
    app = create_app_for_tests()
    with TestClient(app) as anon:
        app.state.auth_repo = FakeAuthRepo()
        for method, path in [
            ("get", "/api/cameras/porch/motion/settings"),
            ("put", "/api/cameras/porch/motion/settings"),
            ("post", "/api/cameras/porch/motion/webhook"),
            ("delete", "/api/cameras/porch/motion/webhook"),
            ("post", "/api/cameras/porch/motion/clear-today"),
            ("get", "/api/cameras/porch/zones"),
            ("post", "/api/cameras/porch/zones"),
            ("patch", "/api/cameras/porch/zones/z"),
            ("delete", "/api/cameras/porch/zones/z"),
            ("get", "/api/cameras/motion/events"),
            ("get", "/api/cameras/motion/events/e"),
            ("get", "/api/cameras/motion/counts"),
            ("get", "/api/cameras/motion/packages"),
            ("get", "/api/cameras/motion/packages/p"),
        ]:
            assert getattr(anon, method)(path).status_code == 401, path


def test_settings_round_trip_and_are_validated(rig: Rig) -> None:
    got = rig.client.get("/api/cameras/porch/motion/settings").json()
    assert got["settings"] == DetectionSettings().model_dump() and got["has_webhook"] is False
    quiet = {"start": "23:00", "end": "06:30"}
    body = {**DetectionSettings().model_dump(), "enabled": True, "sensitivity": 70}
    body |= {"quiet_hours": quiet, "quiet_mode": "log_only"}
    put = rig.client.put("/api/cameras/porch/motion/settings", json=body)
    assert put.status_code == 200 and put.json()["settings"]["sensitivity"] == 70
    assert rig.motion.rows["porch"].quiet_hours is not None
    for bad in [{"sensitivity": 101}, {"quiet_hours": {"start": "25:00", "end": "01:00"}},
                {"surprise": 1}, {"return_after_s": 5}]:  # fmt: skip
        r = rig.client.put("/api/cameras/porch/motion/settings", json={**body, **bad})
        assert r.status_code == 422, bad
    assert rig.client.get("/api/cameras/nope/motion/settings").status_code == 404


def test_settings_say_whether_the_detector_answers(rig: Rig) -> None:
    from jbrain.cameras.objects import ObjectDetectClient

    path = "/api/cameras/porch/motion/settings"
    assert rig.client.get(path).json()["detector_ready"] is False  # this rig has none
    detector = ObjectDetectClient("http://rapidocr:8000")
    rig.app.state.motion_pipeline._detector = detector
    got = rig.client.get(path).json()
    assert got["detector_ready"] is None and got["settings"]["detector"] is True
    detector.available = True
    body = {**DetectionSettings().model_dump(), "detector": False}
    put = rig.client.put(path, json=body).json()
    assert put["detector_ready"] is True and put["settings"]["detector"] is False


def test_settings_say_how_the_camera_follows(rig: Rig) -> None:
    from jbrain.cameras.follow import CameraFollow

    path = "/api/cameras/porch/motion/settings"
    assert rig.client.get(path).json()["follow"] is None  # this rig's pipeline has none
    follow = CameraFollow(
        settings=rig.motion,
        views=rig.views,
        activity=rig.activity,
        camera_factory=lambda c: None,  # type: ignore[arg-type, return-value]
        detector=None,
    )
    rig.app.state.motion_pipeline._follow = follow
    got = rig.client.get(path).json()["follow"]
    assert got == {"following": False, "mode": "smooth", "note": ""}
    follow._slow["porch"] = 6.0
    follow._slow_notes["porch"] = "Too slow"
    body = {**DetectionSettings().model_dump(), "follow": {"enabled": True, "mode": "smooth"}}
    put = rig.client.put(path, json=body).json()
    assert put["follow"] == {"following": False, "mode": "views", "note": "Too slow"}
    assert put["settings"]["follow"]["enabled"] is True
    bad = {**body, "follow": {"enabled": True, "classes": ["knock"]}}
    assert rig.client.put(path, json=bad).status_code == 422
    # The Detection page offers at most 180 s, and the API takes no more.
    long = {**body, "follow": {"enabled": True, "max_follow_s": 181}}
    assert rig.client.put(path, json=long).status_code == 422


def test_the_webhook_token_is_shown_once_and_kept_hashed(rig: Rig) -> None:
    made = rig.client.post("/api/cameras/porch/motion/webhook").json()
    assert made["path"] == "/api/cameras/porch/motion-hook" and len(made["token"]) > 30
    assert rig.motion.hashes["porch"] == hash_token(made["token"])
    assert made["token"] not in str(rig.client.get("/api/cameras/porch/motion/settings").json())
    assert rig.client.get("/api/cameras/porch/motion/settings").json()["has_webhook"] is True
    assert rig.client.delete("/api/cameras/porch/motion/webhook").status_code == 204
    assert rig.motion.hashes["porch"] is None


def _watch_view(rig: Rig) -> str:
    return asyncio.run(rig.views.create(CTX, "porch", "Gate", 50, 50, watch=True)).id


def test_zones_live_on_the_watch_view(rig: Rig) -> None:
    empty = rig.client.get("/api/cameras/porch/zones").json()
    assert empty == {"view_id": None, "zones": []}
    zone = {"name": "Path", "kind": "watch", "points": GROUND}
    no_view = rig.client.post("/api/cameras/porch/zones", json=zone)
    assert no_view.status_code == 422 and "watch view" in no_view.json()["detail"]
    vid = _watch_view(rig)
    made = rig.client.post(
        "/api/cameras/porch/zones",
        json={**zone, "rule": {"classes": ["person"], "min_dwell_s": 2, "action": "notify"}},
    )
    assert made.status_code == 201
    out = made.json()
    assert out["view_id"] == vid and out["rule"]["action"] == "notify"
    ignore = rig.client.post(
        "/api/cameras/porch/zones",
        json={"name": "Street", "kind": "ignore", "points": [[0, 0], [50, 0], [50, 20]]},
    )
    assert ignore.status_code == 201 and ignore.json()["rule"] == {"classes": None}
    listed = rig.client.get("/api/cameras/porch/zones").json()
    assert listed["view_id"] == vid and len(listed["zones"]) == 2
    # Another view of the camera, named.
    other = asyncio.run(rig.views.create(CTX, "porch", "Drive", 90, 50)).id
    assert rig.client.get(f"/api/cameras/porch/zones?view_id={other}").json()["zones"] == []
    assert rig.client.get("/api/cameras/porch/zones?view_id=nope").status_code == 404

    zid = out["id"]
    patched = rig.client.patch(
        f"/api/cameras/porch/zones/{zid}", json={"name": "Path & gate", "rule": {"action": "log"}}
    )
    assert patched.status_code == 200 and patched.json()["name"] == "Path & gate"
    assert patched.json()["rule"]["action"] == "log"
    for bad in [{"rule": {"classes": ["dragon"]}}, {"points": [[0, 0], [1, 1], [2, 2]]}]:
        assert rig.client.patch(f"/api/cameras/porch/zones/{zid}", json=bad).status_code == 422
    assert rig.client.patch("/api/cameras/porch/zones/nope", json={}).status_code == 404
    assert rig.client.delete(f"/api/cameras/porch/zones/{zid}").status_code == 204
    assert rig.client.delete(f"/api/cameras/porch/zones/{zid}").status_code == 404


def test_zone_shapes_and_names_are_checked(rig: Rig) -> None:
    _watch_view(rig)
    for bad in [
        {"name": "A", "kind": "watch", "points": [[0, 0], [1, 1]]},
        {"name": "A", "kind": "watch", "points": [[0, 0], [200, 0], [5, 5]]},
        {"name": "A", "kind": "aura", "points": GROUND},
        {"name": "A", "kind": "watch", "points": GROUND, "rule": {"classes": None}},
    ]:
        assert rig.client.post("/api/cameras/porch/zones", json=bad).status_code == 422, bad
    ok = {"name": "Path", "kind": "watch", "points": GROUND}
    assert rig.client.post("/api/cameras/porch/zones", json=ok).status_code == 201
    dup = rig.client.post("/api/cameras/porch/zones", json={**ok, "name": "path"})
    assert dup.status_code == 422 and "already" in dup.json()["detail"]
    flat = rig.client.post(
        "/api/cameras/porch/zones", json={**ok, "name": "Flat", "points": [[0, 0], [5, 5], [9, 9]]}
    )
    assert flat.status_code == 422


def _event(rig: Rig, outcome: str, reason: str = "", **kw: Any) -> str:
    row = asyncio.run(
        rig.events.record(
            CTX,
            NewEvent(
                camera_id=kw.pop("camera_id", "porch"),
                camera_name="Porch",
                source="webhook",
                outcome=outcome,
                reason=reason,
                **kw,
            ),
        )
    )
    return row.id


def test_events_list_and_open(rig: Rig) -> None:
    first = _event(rig, "dropped", "ignore_zone")
    second = _event(rig, "wake", zone_name="Path", classes=("person",), alert_state="pending")
    _event(rig, "logged", camera_id="garage")
    items = rig.client.get("/api/cameras/motion/events?camera_id=porch").json()["items"]
    assert [i["id"] for i in items] == [second, first]
    assert items[0]["classes"] == ["person"] and items[0]["alert_state"] == "pending"
    woke = rig.client.get("/api/cameras/motion/events?outcome=wake").json()["items"]
    assert [i["id"] for i in woke] == [second]
    assert rig.client.get("/api/cameras/motion/events?outcome=bogus").status_code == 422
    one = rig.client.get(f"/api/cameras/motion/events/{first}").json()
    assert one["reason"] == "ignore_zone"
    assert rig.client.get("/api/cameras/motion/events/nope").status_code == 404


def test_daily_counts_fold_outcomes_and_reasons(rig: Rig) -> None:
    for _ in range(3):
        _event(rig, "dropped", "ignore_zone")
    _event(rig, "dropped", "nothing_found")
    _event(rig, "logged", "repeat")
    _event(rig, "wake")
    body = rig.client.get("/api/cameras/motion/counts?camera_id=porch&days=2").json()
    assert body["timezone"] == "America/New_York"
    (today,) = body["days"]
    assert (today["motion"], today["dropped"], today["logged"], today["wake"]) == (6, 4, 1, 1)
    assert today["reasons"] == {"ignore_zone": 3, "nothing_found": 1, "repeat": 1}
    assert rig.client.get("/api/cameras/motion/counts?days=40").status_code == 422


def test_clear_today(rig: Rig) -> None:
    _event(rig, "wake")
    _event(rig, "dropped", camera_id="garage")
    assert rig.client.post("/api/cameras/porch/motion/clear-today").json() == {"cleared": 1}
    assert len(rig.events.rows) == 1


def _arm(rig: Rig) -> str:
    vid = _watch_view(rig)
    rig.motion.rows["porch"] = DetectionSettings(enabled=True)
    asyncio.run(
        rig.zones.create(
            CTX, "porch", vid, "Path", "watch", GROUND,
            camera_motion.WatchRule(classes=["motion"], action="log"),
        )
    )  # fmt: skip
    return rig.client.post("/api/cameras/porch/motion/webhook").json()["token"]


def test_the_camera_webhook_runs_the_pipeline(rig: Rig) -> None:
    token = _arm(rig)
    cam = rig.camera()
    r = cam.post("/api/cameras/porch/motion-hook", headers={"Authorization": f"Bearer {token}"},
                 json={"event": "motion"})  # fmt: skip
    assert r.status_code == 202 and r.json() == {"outcome": "logged", "reason": ""}
    (event,) = rig.events.rows
    assert event.source == "webhook" and rig.kept == [jpeg()]
    # A JPEG body is the still.
    sent = jpeg(32, 18)
    r = cam.post("/api/cameras/porch/motion-hook", content=sent,
                 headers={"Content-Type": "image/jpeg", "X-Camera-Token": token})  # fmt: skip
    assert r.status_code == 202 and rig.kept[-1] == sent
    # A token in the URL is not one: logs and proxies keep URLs.
    r = cam.post(f"/api/cameras/porch/motion-hook?token={token}")
    assert r.status_code == 401


def test_a_still_sent_along_is_checked_before_detection(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    token = _arm(rig)
    cam = rig.camera()
    headers = {"Content-Type": "image/jpeg", "Authorization": f"Bearer {token}"}
    # Not a picture at all: the box takes its own.
    r = cam.post("/api/cameras/porch/motion-hook", content=b"\xff\xd8\xffjunk", headers=headers)
    assert r.status_code == 202 and rig.kept[-1] == jpeg()
    # A picture declaring more pixels than the box decodes: never handed on.
    monkeypatch.setattr(chat_images, "MAX_IMAGE_PIXELS", 100)
    r = cam.post("/api/cameras/porch/motion-hook", content=jpeg(32, 18), headers=headers)
    assert r.status_code == 202 and rig.kept[-1] == jpeg() and len(rig.kept) == 2


def test_a_stranger_on_the_lan_costs_no_database_read(rig: Rig) -> None:
    token = _arm(rig)
    reads = {"cameras": 0, "hash": 0}
    pipeline: MotionPipeline = rig.app.state.motion_pipeline
    real_cameras, real_hash = pipeline.cameras, rig.motion.webhook_hash

    async def cameras(ctx: SessionContext) -> list:
        reads["cameras"] += 1
        return await real_cameras(ctx)

    async def webhook_hash(ctx: SessionContext, camera_id: str) -> str | None:
        reads["hash"] += 1
        return await real_hash(ctx, camera_id)

    pipeline.cameras = cameras  # type: ignore[method-assign]
    rig.motion.webhook_hash = webhook_hash  # type: ignore[method-assign]
    auth = {"Authorization": f"Bearer {token}"}
    for _ in range(3):
        r = rig.camera("192.168.1.99").post("/api/cameras/porch/motion-hook", headers=auth)
        assert r.status_code == 401
    # The hosts were read once and kept; the token's hash never was.
    assert reads == {"cameras": 1, "hash": 0}
    assert rig.camera().post("/api/cameras/porch/motion-hook", headers=auth).status_code == 202
    assert reads == {"cameras": 1, "hash": 1}


def test_an_address_refused_too_often_is_told_to_slow_down(rig: Rig) -> None:
    token = _arm(rig)
    stranger = rig.camera("192.168.1.99")
    path = "/api/cameras/porch/motion-hook"
    for _ in range(camera_motion.REFUSALS_PER_WINDOW):
        assert stranger.post(path, headers={"X-Camera-Token": "guess"}).status_code == 401
    assert stranger.post(path, headers={"X-Camera-Token": "guess"}).status_code == 429
    # Only that address: the camera itself is still heard.
    r = rig.camera().post(path, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 202
    guard: camera_motion.HookGuard = rig.app.state.camera_hook_guard
    # Its refusals age out of the window.
    guard.refusals["192.168.1.99"] = type(guard.refusals["192.168.1.99"])(
        t - camera_motion.REFUSAL_WINDOW_S for t in guard.refusals["192.168.1.99"]
    )
    assert stranger.post(path, headers={"X-Camera-Token": "guess"}).status_code == 401


def test_the_refusal_count_remembers_a_bounded_number_of_addresses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(camera_motion, "MAX_TRACKED_ADDRESSES", 3)
    guard = camera_motion.HookGuard()
    for ip in ("a", "b", "c", "d"):
        guard.refused(ip)
    assert list(guard.refusals) == ["b", "c", "d"]


def test_the_webhook_refuses_alike_whatever_is_wrong(rig: Rig) -> None:
    token = _arm(rig)
    auth = {"Authorization": f"Bearer {token}"}
    cases = [
        (rig.camera(), "/api/cameras/porch/motion-hook", {}),
        (rig.camera(), "/api/cameras/porch/motion-hook", {"Authorization": "Bearer wrong"}),
        (rig.camera("192.168.1.99"), "/api/cameras/porch/motion-hook", auth),
        (rig.camera(), "/api/cameras/garage/motion-hook", auth),
        (rig.camera(), "/api/cameras/" + "x" * 80 + "/motion-hook", auth),
    ]
    for client, path, headers in cases:
        r = client.post(path, headers=headers)
        assert (r.status_code, r.json()) == (401, {"detail": "not accepted"}), (path, headers)
    assert rig.events.rows == []


def test_the_webhook_never_answers_through_the_tunnel(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    token = _arm(rig)
    monkeypatch.setattr(camera_motion, "via_tunnel", lambda _r: True)
    r = rig.camera().post(
        "/api/cameras/porch/motion-hook", headers={"Authorization": f"Bearer {token}"}
    )
    assert r.status_code == 401


def test_a_token_cleared_or_rotated_stops_working(rig: Rig) -> None:
    old = _arm(rig)
    new = rig.client.post("/api/cameras/porch/motion/webhook").json()["token"]
    cam = rig.camera()
    path = "/api/cameras/porch/motion-hook"
    assert cam.post(path, headers={"Authorization": f"Bearer {old}"}).status_code == 401
    assert cam.post(path, headers={"Authorization": f"Bearer {new}"}).status_code == 202
    rig.client.delete("/api/cameras/porch/motion/webhook")
    assert cam.post(path, headers={"Authorization": f"Bearer {new}"}).status_code == 401


def test_a_large_body_is_refused(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    token = _arm(rig)
    monkeypatch.setattr(camera_motion, "MAX_HOOK_BODY", 10)
    r = rig.camera().post(
        "/api/cameras/porch/motion-hook",
        headers={"Authorization": f"Bearer {token}"},
        content=b"x" * 100,
    )
    assert r.status_code == 413


def test_a_busy_camera_coalesces(rig: Rig) -> None:
    token = _arm(rig)
    pipeline: MotionPipeline = rig.app.state.motion_pipeline
    pipeline._busy.add("porch")
    r = rig.camera().post(
        "/api/cameras/porch/motion-hook", headers={"Authorization": f"Bearer {token}"}
    )
    assert r.json() == {"outcome": "busy"}


def test_without_the_pipeline_routes_say_so(rig: Rig) -> None:
    rig.app.state.camera_motion_settings = None
    assert rig.client.get("/api/cameras/porch/motion/settings").status_code == 503
    rig.app.state.motion_pipeline = None
    assert rig.camera().post("/api/cameras/porch/motion-hook").status_code == 401


def test_removing_a_camera_forgets_its_motion_settings(rig: Rig) -> None:
    rig.motion.rows["porch"] = DetectionSettings(enabled=True)
    rig.motion.hashes["porch"] = hash_token("t")
    assert rig.client.put("/api/settings/cameras", json={"cameras": []}).status_code == 200
    assert rig.motion.rows == {} and rig.motion.hashes == {}


def test_event_times_are_aware(rig: Rig) -> None:
    _event(rig, "wake")
    (item,) = rig.client.get("/api/cameras/motion/events").json()["items"]
    assert datetime.fromisoformat(item["created_at"]).tzinfo is not None
    assert datetime.now(UTC) >= datetime.fromisoformat(item["created_at"])


def test_package_visits_list_and_open(rig: Rig) -> None:
    now = datetime(2026, 12, 23, 14, 0, tzinfo=UTC)
    made = asyncio.run(
        rig.packages.open_visit(
            CTX,
            camera_id="porch",
            camera_name="Porch",
            view_id=None,
            before_image_id="img-1",
            now=now,
        )
    )
    assert made is not None
    items = rig.client.get("/api/cameras/motion/packages?camera_id=porch").json()["items"]
    assert [(i["id"], i["state"], i["before_image_id"]) for i in items] == [
        (made.id, "visit", "img-1")
    ]
    one = rig.client.get(f"/api/cameras/motion/packages/{made.id}").json()
    assert one["camera_name"] == "Porch" and "looked_at" not in one
    assert rig.client.get("/api/cameras/motion/packages/nope").status_code == 404
    assert rig.client.get("/api/cameras/motion/packages?camera_id=garage").json()["items"] == []


def test_the_package_rule_must_name_this_cameras_view_and_zone(rig: Rig) -> None:
    path = "/api/cameras/porch/motion/settings"
    view = asyncio.run(rig.views.create(CTX, "porch", "Door", 50, 50, watch=True))
    zone = asyncio.run(
        rig.zones.create(CTX, "porch", view.id, "Step", "watch", GROUND, WatchRule())
    )
    base = DetectionSettings().model_dump()
    rule = {"enabled": True, "view_id": view.id, "zone_id": zone.id, "still_out_after_h": 3}
    put = rig.client.put(path, json={**base, "packages": rule})
    assert put.status_code == 200 and put.json()["settings"]["packages"]["zone_id"] == zone.id
    assert rig.motion.rows["porch"].packages.still_out_after_h == 3
    for bad in [{"view_id": "other"}, {"zone_id": "other"}, {"gone_after_s": 1}]:
        r = rig.client.put(path, json={**base, "packages": {**rule, **bad}})
        assert r.status_code == 422, bad
    # A zone of this camera's drawn on another view is no door area for the door view.
    gate = asyncio.run(rig.views.create(CTX, "porch", "Gate", 10, 50))
    elsewhere = asyncio.run(
        rig.zones.create(CTX, "porch", gate.id, "Lawn", "watch", GROUND, WatchRule())
    )
    r = rig.client.put(path, json={**base, "packages": {**rule, "zone_id": elsewhere.id}})
    assert r.status_code == 422 and "door view" in r.json()["detail"]
    named = {**rule, "view_id": gate.id, "zone_id": elsewhere.id}
    assert rig.client.put(path, json={**base, "packages": named}).status_code == 200
    # No camaudio relay in this app: the settings say package checks have no stream.
    assert put.json()["stream_ready"] is False
    rig.client.app.state.camera_audio = object()  # type: ignore[attr-defined]
    assert rig.client.get(path).json()["stream_ready"] is True
    # Settings saved before W3g read as the rule's defaults.
    rig.motion.rows.clear()
    assert rig.client.get(path).json()["settings"]["packages"]["enabled"] is False
