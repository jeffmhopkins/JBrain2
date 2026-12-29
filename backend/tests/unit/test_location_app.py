"""The Android app's location routes and the sharing switch (api/location_app.py).

The phone's routes take no session: the owner site's guard is the credential, so they must
refuse anything it didn't vouch for, drop fixes captured while sharing was off, and store the
rest under the phone's linked subject as the owner."""

import asyncio
import dataclasses
import json
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient

from jbrain.api import client_ip
from jbrain.auth import service as auth_service
from jbrain.config import Settings
from jbrain.locations import FixPoint, LocationFix, NearestFix
from jbrain.locations.appsource import DEFAULT_SHARING, Sharing
from jbrain.locations.ratelimit import TokenBucket
from jbrain.main import create_app
from tests.unit.fakes import FakeAppSource, FakeAuthRepo
from tests.unit.test_owner_devices import PHONE, PROXY, FakeOwnerDeviceRepo, _site

_DB = "postgresql+asyncpg://nobody@localhost:1/none"
_COOKIE = "jbrain_session"
NOW = datetime.now(UTC)


@dataclasses.dataclass
class FakeFixSink:
    stored: list[tuple[str, str, LocationFix]] = dataclasses.field(default_factory=list)

    async def ingest_fix(self, *, principal_id: str, subject_id: str, fix: LocationFix) -> bool:
        key = (subject_id, fix.captured_at)
        if any((s, f.captured_at) == key for _, s, f in self.stored):
            return False
        self.stored.append((principal_id, subject_id, fix))
        return True

    async def nearest_fix(
        self, ctx: Any, *, subject_id: str, at: datetime, max_gap_seconds: float
    ) -> NearestFix | None:
        near = [
            (abs((f.captured_at - at).total_seconds()), f)
            for _, s, f in self.stored
            if s == subject_id and abs((f.captured_at - at).total_seconds()) <= max_gap_seconds
        ]
        if not near:
            return None
        gap, f = min(near, key=lambda x: x[0])
        point = FixPoint(f.captured_at, f.latitude, f.longitude, f.accuracy_m, f.battery_pct)
        return NearestFix(fix=point, gap_seconds=gap)


@pytest.fixture
def auth() -> FakeAuthRepo:
    return FakeAuthRepo()


@pytest.fixture
def owner_key(auth: FakeAuthRepo) -> str:
    async def go() -> str:
        key = await auth_service.rotate_owner_key(auth)
        return await auth_service.login(auth, key, "t")

    return asyncio.run(go())


@pytest.fixture
def phones(auth: FakeAuthRepo) -> FakeOwnerDeviceRepo:
    repo = FakeOwnerDeviceRepo(auth=auth)
    repo.add(PHONE)
    return repo


@pytest.fixture
def source() -> FakeAppSource:
    return FakeAppSource()


@pytest.fixture
def sink() -> FakeFixSink:
    return FakeFixSink()


@pytest.fixture
def client(
    auth: FakeAuthRepo, phones: FakeOwnerDeviceRepo, source: FakeAppSource, sink: FakeFixSink
) -> Iterator[TestClient]:
    app = create_app(Settings(secure_cookies=False, database_url=_DB))
    with client_ip.pinned(proxy=(PROXY,)), TestClient(app, client=(PROXY, 50000)) as c:
        app.state.auth_repo = auth
        app.state.owner_device_repo = phones
        app.state.location_app_source = source
        app.state.location_repo = sink
        yield c


def _fix(at: datetime, **extra: Any) -> dict[str, Any]:
    return {"lat": 35.2, "lon": -80.8, "tst": int(at.timestamp()), "acc": 8, **extra}


def test_the_phone_routes_answer_only_to_an_enrolled_phone(
    client: TestClient, owner_key: str
) -> None:
    body = {"fixes": [_fix(NOW)]}
    # No owner site: no phone in the scope, whatever a session says.
    assert client.post("/api/locations/app/fixes", json=body).status_code == 403
    with_cookie = {"cookie": f"{_COOKIE}={owner_key}"}
    assert (
        client.post("/api/locations/app/fixes", json=body, headers=with_cookie).status_code == 403
    )
    assert client.get("/api/locations/app/sharing", headers=with_cookie).status_code == 403
    # On the owner site, an unknown key never reaches the route.
    assert (
        client.post("/api/locations/app/fixes", json=body, headers=_site("c" * 64)).status_code
        == 403
    )


def test_a_pending_phone_is_refused(
    client: TestClient, phones: FakeOwnerDeviceRepo, owner_key: str
) -> None:
    phones.add("d" * 64, confirmed=False)
    resp = client.post("/api/locations/app/fixes", json={"fixes": []}, headers=_site("d" * 64))
    assert resp.status_code == 403


def test_fixes_store_as_the_owner_under_the_phones_subject(
    client: TestClient, owner_key: str, source: FakeAppSource, sink: FakeFixSink, auth: FakeAuthRepo
) -> None:
    body = {
        "fixes": [_fix(NOW - timedelta(minutes=2)), _fix(NOW - timedelta(minutes=1), batt=55)],
        "report": {"background_ok": True, "queued": 0, "tracking": "on", "junk": "x"},
    }
    resp = client.post("/api/locations/app/fixes", json=body, headers=_site(PHONE))
    assert resp.status_code == 200, resp.text
    assert resp.json() == {
        "sharing": {"state": "on", "until": None, "changed_at": None},
        "stored": 2,
        "dropped": 0,
    }
    owner = asyncio.run(auth.find_active_owner())
    assert owner is not None
    assert {(p, s) for p, s, _ in sink.stored} == {(owner.id, "subj-dev-0")}
    assert sink.stored[1][2].battery_pct == 55
    assert source.reports == [{"background_ok": True, "queued": 0, "tracking": "on"}]
    assert all(c.principal_id == owner.id and c.principal_kind == "owner" for c in source.ctxs)
    # A retry of the same batch stores nothing new.
    again = client.post("/api/locations/app/fixes", json=body, headers=_site(PHONE))
    assert again.json()["stored"] == 0


def test_fixes_captured_while_paused_are_dropped(
    client: TestClient, owner_key: str, source: FakeAppSource, sink: FakeFixSink
) -> None:
    source.state = Sharing(
        state="paused",
        until=NOW + timedelta(hours=1),
        changed_at=NOW - timedelta(minutes=10),
        last_pause_from=NOW - timedelta(minutes=10),
    )
    body = {"fixes": [_fix(NOW - timedelta(minutes=20)), _fix(NOW - timedelta(minutes=5))]}
    resp = client.post("/api/locations/app/fixes", json=body, headers=_site(PHONE))
    out = resp.json()
    assert out["sharing"]["state"] == "paused" and out["sharing"]["until"]
    assert (out["stored"], out["dropped"]) == (1, 1)
    assert sink.stored[0][2].captured_at == datetime.fromtimestamp(
        int((NOW - timedelta(minutes=20)).timestamp()), UTC
    )


def test_a_bad_batch_writes_nothing(client: TestClient, owner_key: str, sink: FakeFixSink) -> None:
    bad = {"fixes": [_fix(NOW), {"lat": 99, "lon": 0, "tst": 1}]}
    assert (
        client.post("/api/locations/app/fixes", json=bad, headers=_site(PHONE)).status_code == 422
    )
    big = {"fixes": [_fix(NOW - timedelta(seconds=i)) for i in range(101)]}
    assert (
        client.post("/api/locations/app/fixes", json=big, headers=_site(PHONE)).status_code == 422
    )
    junk = client.post(
        "/api/locations/app/fixes",
        content=b"not json",
        headers={**_site(PHONE), "content-type": "application/json"},
    )
    assert junk.status_code == 422
    assert sink.stored == []


def test_an_oversized_batch_is_refused_with_or_without_a_length(
    client: TestClient, owner_key: str, sink: FakeFixSink
) -> None:
    big = json.dumps({"fixes": [_fix(NOW, tid="x" * 4000)] * 80}).encode()
    site = {**_site(PHONE), "content-type": "application/json"}
    assert client.post("/api/locations/app/fixes", content=big, headers=site).status_code == 413

    def chunks() -> Iterator[bytes]:
        for i in range(0, len(big), 4096):
            yield big[i : i + 4096]

    # A chunked upload has no length to check first; it is counted as it arrives.
    chunked = client.post("/api/locations/app/fixes", content=chunks(), headers=site)
    assert chunked.status_code == 413
    assert sink.stored == []


@pytest.mark.parametrize("tst", [-1, 10**15, "soon"])
def test_a_fix_with_an_impossible_time_is_refused(
    client: TestClient, owner_key: str, sink: FakeFixSink, tst: object
) -> None:
    body = {"fixes": [{"lat": 35.2, "lon": -80.8, "tst": tst}]}
    resp = client.post("/api/locations/app/fixes", json=body, headers=_site(PHONE))
    assert resp.status_code == 422
    assert sink.stored == []


def test_a_flooding_phone_is_rate_limited(client: TestClient, owner_key: str) -> None:
    client.app.state.location_rate_limiter = TokenBucket(capacity=3, refill_per_sec=0.0)  # type: ignore[attr-defined]
    body = {"fixes": [_fix(NOW - timedelta(seconds=i)) for i in range(5)]}
    assert (
        client.post("/api/locations/app/fixes", json=body, headers=_site(PHONE)).status_code == 429
    )


def test_a_page_riding_the_phones_key_cannot_post_fixes(
    client: TestClient, owner_key: str, sink: FakeFixSink
) -> None:
    body = json.dumps({"fixes": [_fix(NOW)]})
    url = "/api/locations/app/fixes"
    # A no-preflight cross-site write is text/plain; a page also says where it came from.
    plain = {**_site(PHONE), "content-type": "text/plain"}
    assert client.post(url, content=body, headers=plain).status_code == 415
    for page in ({"origin": "https://growbot.example"}, {"sec-fetch-site": "cross-site"}):
        headers = {**_site(PHONE), "content-type": "application/json", **page}
        assert client.post(url, content=body, headers=headers).status_code == 403
    assert sink.stored == []


def test_the_phone_reads_the_switch(client: TestClient, owner_key: str) -> None:
    resp = client.get("/api/locations/app/sharing", headers=_site(PHONE))
    assert resp.status_code == 200 and resp.json()["state"] == "on"


def test_the_phone_pauses_and_resumes_from_its_notification(
    client: TestClient, owner_key: str
) -> None:
    # The phone writes the time as Java's Instant does, in UTC with a Z.
    until = (NOW + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    site = _site(PHONE)
    paused = client.put(
        "/api/locations/app/sharing", json={"state": "paused", "until": until}, headers=site
    )
    assert paused.status_code == 200, paused.text
    assert paused.json()["state"] == "paused"
    assert client.get("/api/locations/app/sharing", headers=site).json()["state"] == "paused"
    # A pause held while away and sent after it ran out is refused; the box's word stands.
    late = (NOW - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
    stale = {"state": "paused", "until": late}
    assert client.put("/api/locations/app/sharing", json=stale, headers=site).status_code == 422
    resumed = client.put("/api/locations/app/sharing", json={"state": "on"}, headers=site)
    assert resumed.json()["state"] == "on"
    # Neither a session nor another key may flip it here.
    cookie = {"cookie": f"{_COOKIE}={owner_key}"}
    off = {"state": "off"}
    assert client.put("/api/locations/app/sharing", json=off, headers=cookie).status_code == 403
    other = _site("c" * 64)
    assert client.put("/api/locations/app/sharing", json=off, headers=other).status_code == 403


def test_the_owner_sets_the_switch(
    client: TestClient, owner_key: str, source: FakeAppSource
) -> None:
    cookie = {"cookie": f"{_COOKIE}={owner_key}"}
    until = (NOW + timedelta(hours=2)).isoformat()
    resp = client.put(
        "/api/locations/sharing", json={"state": "paused", "until": until}, headers=cookie
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["state"] == "paused"
    assert client.get("/api/locations/sharing", headers=cookie).json()["state"] == "paused"
    off = client.put("/api/locations/sharing", json={"state": "off"}, headers=cookie)
    assert off.json() == {"state": "off", "until": None, "changed_at": off.json()["changed_at"]}


@pytest.mark.parametrize(
    "body",
    [
        {"state": "paused"},
        {"state": "on", "until": (NOW + timedelta(hours=1)).isoformat()},
        {"state": "paused", "until": (NOW - timedelta(hours=1)).isoformat()},
        {"state": "paused", "until": (NOW + timedelta(days=8)).isoformat()},
        {"state": "paused", "until": "2030-01-01T00:00:00"},
        {"state": "maybe"},
    ],
)
def test_the_switch_refuses_a_bad_setting(client: TestClient, owner_key: str, body: dict) -> None:
    cookie = {"cookie": f"{_COOKIE}={owner_key}"}
    assert client.put("/api/locations/sharing", json=body, headers=cookie).status_code == 422


def test_the_switch_needs_the_owner(client: TestClient) -> None:
    assert client.get("/api/locations/sharing").status_code == 401
    assert client.put("/api/locations/sharing", json={"state": "off"}).status_code == 401


def test_relinking_a_phone(client: TestClient, owner_key: str, source: FakeAppSource) -> None:
    cookie = {"cookie": f"{_COOKIE}={owner_key}"}
    phone = f"/api/locations/app/phones/{source.relinkable}/history"
    assert client.put(phone, json={"subject_id": None}, headers=cookie).status_code == 204
    other = "/api/locations/app/phones/00000000-0000-4000-8000-00000000000f/history"
    miss = client.put(other, json={"subject_id": str(uuid.uuid4())}, headers=cookie)
    assert miss.status_code == 404
    # Not ids at all: refused before the database sees them.
    bad = client.put(
        "/api/locations/app/phones/nope/history", json={"subject_id": None}, headers=cookie
    )
    assert bad.status_code == 422
    assert client.put(phone, json={"subject_id": "x"}, headers=cookie).status_code == 422


def test_sharing_rules() -> None:
    t = NOW
    paused = Sharing("paused", t + timedelta(hours=1), t, last_pause_from=t)
    assert not paused.allows(t + timedelta(minutes=1)) and paused.allows(t - timedelta(minutes=1))
    over = paused.effective(t + timedelta(hours=2))
    assert over.state == "on" and over.last_pause_to == t + timedelta(hours=1)
    assert not over.allows(t + timedelta(minutes=30)) and over.allows(
        t + timedelta(hours=1, minutes=1)
    )
    assert DEFAULT_SHARING.allows(t)
    off = Sharing("off", None, t, last_pause_from=None)
    assert not off.allows(t - timedelta(days=1))


# ---- Tiles the phone heard --------------------------------------------------------------


class FakeSightings:
    def __init__(self) -> None:
        self.heard: list[Any] = []

    async def record(self, ctx: Any, heard: Any) -> None:
        self.heard.append(heard)


@pytest.fixture
def tile_client(client: TestClient, owner_key: str) -> Iterator[tuple[TestClient, FakeSightings]]:
    from tests.unit.fakes import FakeSettingsStore
    from tests.unit.test_tile_trackers import ROW

    store = FakeSettingsStore()
    store.values["tile_trackers"] = [ROW]
    sightings = FakeSightings()
    app: Any = client.app
    app.state.settings_store = store
    app.state.tile_sightings = sightings
    yield client, sightings


def _heard(feed: str, at: datetime, **extra: Any) -> dict[str, Any]:
    return {"service_data": feed, "rssi": -70, "tst": int(at.timestamp()), **extra}


def test_the_phone_posts_tiles_and_only_the_owners_are_kept(
    tile_client: tuple[TestClient, FakeSightings],
) -> None:
    from tests.unit.test_tile_trackers import UUID, _advert

    client, sightings = tile_client
    fix_at = int((NOW - timedelta(minutes=1)).timestamp())
    place = {"lat": 35.2, "lon": -80.8, "accuracy_m": 9.0, "fix_tst": fix_at}
    stale = {"lat": 1.0, "lon": 1.0, "fix_tst": fix_at - 7200}
    body = {
        "heard": [
            _heard(_advert(4), NOW, **place),
            _heard("02" + "00" * 9, NOW),  # someone else's Tile
            _heard(_advert(4), NOW - timedelta(minutes=50), **stale),
        ]
    }
    resp = client.post("/api/locations/app/tiles", json=body, headers=_site(PHONE))
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"stored": 2, "dropped": 1}
    old, new = sightings.heard
    assert new.tile_uuid == UUID and new.source == "phone" and new.lat == 35.2
    assert new.place_name is None and new.rssi == -70
    # A fix far from the hearing says nothing about where it was: kept, without a place.
    assert old.lat is None and old.place_name == "Near your phone"


def test_tiles_heard_while_sharing_was_off_are_dropped(
    tile_client: tuple[TestClient, FakeSightings], source: FakeAppSource
) -> None:
    from tests.unit.test_tile_trackers import _advert

    client, sightings = tile_client
    source.state = Sharing(state="off", until=None, changed_at=NOW, last_pause_from=None)
    body = {"heard": [_heard(_advert(4), NOW)]}
    resp = client.post("/api/locations/app/tiles", json=body, headers=_site(PHONE))
    assert resp.json() == {"stored": 0, "dropped": 1}
    assert sightings.heard == []


def test_the_tiles_route_is_the_trackers_alone(
    tile_client: tuple[TestClient, FakeSightings], owner_key: str
) -> None:
    client, _ = tile_client
    body = {"heard": []}
    assert client.post("/api/locations/app/tiles", json=body).status_code == 403
    page = {**_site(PHONE), "origin": "https://example.com"}
    assert client.post("/api/locations/app/tiles", json=body, headers=page).status_code == 403
    assert (
        client.post("/api/locations/app/tiles", json=[1], headers=_site(PHONE)).status_code == 422
    )


def test_an_odd_hearing_is_dropped_alone_not_with_its_batch(
    tile_client: tuple[TestClient, FakeSightings],
) -> None:
    from tests.unit.test_tile_trackers import _advert

    client, sightings = tile_client
    body = {
        "heard": [
            {"service_data": "zz", "tst": 1},
            {"service_data": _advert(4), "tst": 10**15},
            {"service_data": "ab" * 40, "tst": 1},
            _heard(_advert(4), NOW, rssi=127),
        ]
    }
    resp = client.post("/api/locations/app/tiles", json=body, headers=_site(PHONE))
    assert resp.json() == {"stored": 1, "dropped": 3}
    assert sightings.heard[0].rssi is None  # Android's "unknown"


def test_a_fix_from_while_sharing_was_off_does_not_place_a_hearing(
    tile_client: tuple[TestClient, FakeSightings], source: FakeAppSource
) -> None:
    from tests.unit.test_tile_trackers import _advert

    client, sightings = tile_client
    paused_until = NOW - timedelta(minutes=2)
    source.state = Sharing(
        state="on",
        until=None,
        changed_at=paused_until,
        last_pause_from=NOW - timedelta(hours=1),
        last_pause_to=paused_until,
    )
    fix_at = int((NOW - timedelta(minutes=5)).timestamp())
    body = {"heard": [_heard(_advert(4), NOW, lat=1.0, lon=1.0, fix_tst=fix_at)]}
    resp = client.post("/api/locations/app/tiles", json=body, headers=_site(PHONE))
    assert resp.json() == {"stored": 1, "dropped": 0}
    assert sightings.heard[0].lat is None and sightings.heard[0].place_name == "Near your phone"


def test_a_carried_tile_takes_the_phones_trail_when_its_own_fix_is_missing_or_stale(
    tile_client: tuple[TestClient, FakeSightings], sink: FakeFixSink, source: FakeAppSource
) -> None:
    from tests.unit.test_tile_trackers import _advert

    client, sightings = tile_client
    sid = "subj-dev-0"
    near = LocationFix(captured_at=NOW - timedelta(seconds=30), latitude=40.0, longitude=-74.0)
    near = dataclasses.replace(near, accuracy_m=12.0)
    sink.stored.append(("owner", sid, near))
    stale_at = int((NOW - timedelta(minutes=10)).timestamp())
    close_at = int((NOW - timedelta(seconds=20)).timestamp())
    body = {
        "heard": [
            _heard(_advert(4), NOW),  # no fix at all
            _heard(_advert(4), NOW, lat=1.0, lon=1.0, fix_tst=stale_at),  # minutes stale
            _heard(_advert(4), NOW, lat=2.0, lon=2.0, fix_tst=close_at),  # its own is fine
        ]
    }
    resp = client.post("/api/locations/app/tiles", json=body, headers=_site(PHONE))
    assert resp.json() == {"stored": 3, "dropped": 0}
    none, stale, close = sightings.heard
    assert (none.lat, none.lon, none.accuracy_m, none.place_name) == (40.0, -74.0, 12.0, None)
    assert (stale.lat, stale.lon) == (40.0, -74.0)
    assert (close.lat, close.lon) == (2.0, 2.0)


def test_a_trail_too_far_from_the_hearing_leaves_it_near_the_phone(
    tile_client: tuple[TestClient, FakeSightings], sink: FakeFixSink, source: FakeAppSource
) -> None:
    from tests.unit.test_tile_trackers import _advert

    client, sightings = tile_client
    sid = "subj-dev-0"
    far = LocationFix(captured_at=NOW - timedelta(hours=1), latitude=40.0, longitude=-74.0)
    sink.stored.append(("owner", sid, far))
    resp = client.post(
        "/api/locations/app/tiles", json={"heard": [_heard(_advert(4), NOW)]}, headers=_site(PHONE)
    )
    assert resp.json() == {"stored": 1, "dropped": 0}
    assert sightings.heard[0].lat is None and sightings.heard[0].place_name == "Near your phone"


def test_a_trail_fix_never_displaces_a_better_one(
    tile_client: tuple[TestClient, FakeSightings], sink: FakeFixSink
) -> None:
    from tests.unit.test_tile_trackers import _advert

    client, sightings = tile_client
    rough = LocationFix(
        captured_at=NOW - timedelta(seconds=30), latitude=40.0, longitude=-74.0, accuracy_m=2000
    )
    sink.stored.append(("owner", "subj-dev-0", rough))
    old = LocationFix(captured_at=NOW - timedelta(minutes=14), latitude=41.0, longitude=-75.0)
    sink.stored.append(("owner", "subj-dev-0", old))
    sharp_at = int((NOW - timedelta(minutes=3)).timestamp())
    body = {"heard": [_heard(_advert(4), NOW, lat=2.0, lon=2.0, accuracy_m=10, fix_tst=sharp_at)]}
    resp = client.post("/api/locations/app/tiles", json=body, headers=_site(PHONE))
    assert resp.json() == {"stored": 1, "dropped": 0}
    # The rough trail fix is nearer in time, but the hearing keeps its own sharp one.
    assert (sightings.heard[0].lat, sightings.heard[0].lon) == (2.0, 2.0)


def test_a_trail_fix_from_a_pause_does_not_place_a_hearing(
    tile_client: tuple[TestClient, FakeSightings], sink: FakeFixSink, source: FakeAppSource
) -> None:
    from tests.unit.test_tile_trackers import _advert

    client, sightings = tile_client
    source.state = Sharing(
        state="on",
        until=None,
        changed_at=NOW - timedelta(minutes=2),
        last_pause_from=NOW - timedelta(minutes=10),
        last_pause_to=NOW - timedelta(minutes=2),
    )
    paused = LocationFix(captured_at=NOW - timedelta(minutes=5), latitude=40.0, longitude=-74.0)
    sink.stored.append(("owner", "subj-dev-0", paused))
    resp = client.post(
        "/api/locations/app/tiles", json={"heard": [_heard(_advert(4), NOW)]}, headers=_site(PHONE)
    )
    assert resp.json() == {"stored": 1, "dropped": 0}
    assert sightings.heard[0].lat is None and sightings.heard[0].place_name == "Near your phone"


# ---- Ringing a Tile from the phone ------------------------------------------------------

FIND = "/api/locations/app/tiles/find"
CHANNEL_KEY = "/api/locations/app/tiles/channel-key"


def _find(client: TestClient) -> dict[str, str]:
    from tests.unit.test_tile_trackers import UUID, _advert

    heard = [{"address": "c6:19:3a:00:00:02", "service_data": _advert(7), "rssi": -70}]
    resp = client.post(FIND, json={"tile_id": UUID, "heard": heard}, headers=_site(PHONE))
    assert resp.status_code == 200, resp.text
    return cast(dict[str, str], resp.json())


def test_the_box_names_which_heard_device_is_the_tile_to_ring(
    tile_client: tuple[TestClient, FakeSightings],
) -> None:
    from tests.unit.test_tile_trackers import UUID, _advert

    client, _ = tile_client
    body = {
        "tile_id": UUID,
        "heard": [
            {"address": "aa:00:00:00:00:01", "service_data": "02" + "00" * 9, "rssi": -40},
            {"address": "c6:19:3a:00:00:02", "service_data": _advert(7), "rssi": -70},
        ],
    }
    resp = client.post(FIND, json=body, headers=_site(PHONE))
    assert resp.status_code == 200, resp.text
    out = resp.json()
    assert (out["address"], out["name"]) == ("C6:19:3A:00:00:02", "Keys")
    # The box's own randA and token for this ring.
    assert len(bytes.fromhex(out["rand_a"])) == 14 and len(bytes.fromhex(out["local_token"])) == 4
    unheard = {"tile_id": UUID, "heard": body["heard"][:1]}
    assert client.post(FIND, json=unheard, headers=_site(PHONE)).status_code == 404


def test_the_box_keys_one_channel_once_and_never_sends_the_tiles_own_key(
    tile_client: tuple[TestClient, FakeSightings],
) -> None:
    import base64
    import hashlib
    import hmac as hmac_mod

    from tests.unit.test_tile_trackers import KEY, UUID

    client, _ = tile_client
    found = _find(client)
    rand_a, token = bytes.fromhex(found["rand_a"]), bytes.fromhex(found["local_token"])
    data = bytes([9, 8, 7])
    body = {"tile_id": UUID, "channel_prefix": 33, "channel_data": data.hex()}
    resp = client.post(CHANNEL_KEY, json=body, headers=_site(PHONE))
    assert resp.status_code == 200, resp.text
    # The same derivation as the box's own ringer (supervisor/ble_ring.py), built here apart.
    msg = (rand_a + data + bytes([33]) + token).ljust(32, b"\0")
    want = hmac_mod.new(base64.b64decode(KEY), msg, hashlib.sha256).digest()[:16]
    assert resp.json() == {"session_key": want.hex()}
    assert KEY not in resp.text and base64.b64decode(KEY).hex() not in resp.text
    # Once: a second key needs a second find.
    assert client.post(CHANNEL_KEY, json=body, headers=_site(PHONE)).status_code == 409


def test_the_phone_cannot_steer_the_key_to_the_tiles_tracking_seed(
    tile_client: tuple[TestClient, FakeSightings],
) -> None:
    """The seed is HMAC(auth_key, uuid ‖ "identity"): were randA and the token the phone's,
    one request spelling that would return it. They are the box's, and the phone's own are
    ignored."""
    import base64

    from jbrain.tile_trackers import ids
    from tests.unit.test_tile_trackers import ROW, UUID

    client, _ = tile_client
    seed_shaped = {
        "tile_id": UUID,
        "rand_a": (bytes.fromhex(UUID) + b"identi").hex(),
        "channel_prefix": 0,
        "channel_data": b"ty".hex(),
        "local_token": "00000000",
    }
    assert client.post(CHANNEL_KEY, json=seed_shaped, headers=_site(PHONE)).status_code == 409
    _find(client)
    resp = client.post(CHANNEL_KEY, json=seed_shaped, headers=_site(PHONE))
    assert resp.status_code == 200
    seed = ids._hmac(base64.b64decode(ROW["auth_key"]), bytes.fromhex(UUID) + b"identity")[:16]
    assert resp.json()["session_key"] != seed.hex()


def test_ringing_from_the_phone_is_refused_for_an_unknown_tile_or_odd_values(
    tile_client: tuple[TestClient, FakeSightings],
) -> None:
    from tests.unit.test_tile_trackers import UUID

    client, _ = tile_client
    _find(client)
    good = {"tile_id": UUID, "channel_prefix": 1, "channel_data": ""}
    path = CHANNEL_KEY
    assert (
        client.post(path, json={**good, "tile_id": "ffff"}, headers=_site(PHONE)).status_code == 404
    )
    too_long = {**good, "channel_data": "00" * 14}
    assert client.post(path, json=too_long, headers=_site(PHONE)).status_code == 422
    # Only the tracker itself: no page, no session.
    assert client.post(path, json=good).status_code == 403
    page = {**_site(PHONE), "origin": "https://example.com"}
    assert client.post(path, json=good, headers=page).status_code == 403


def test_a_find_lapses(tile_client: tuple[TestClient, FakeSightings]) -> None:
    from jbrain.tile_trackers.phone_ring import CHALLENGE_TTL_S, RingChallenges

    now = [0.0]
    c = RingChallenges(clock=lambda: now[0])
    c.issue("d", "t")
    now[0] = CHALLENGE_TTL_S + 1
    assert c.take("d", "t") is None
    c.issue("d", "t")
    assert c.take("d", "other") is None and c.take("d", "t") is not None


def test_ringing_from_the_phone_has_a_ceiling(
    tile_client: tuple[TestClient, FakeSightings],
) -> None:
    client, _ = tile_client
    codes = []
    for _ in range(23):
        from tests.unit.test_tile_trackers import UUID, _advert

        heard = [{"address": "c6:19:3a:00:00:02", "service_data": _advert(7), "rssi": -70}]
        resp = client.post(FIND, json={"tile_id": UUID, "heard": heard}, headers=_site(PHONE))
        codes.append(resp.status_code)
    assert codes[:20] == [200] * 20 and 429 in codes[20:]


def test_a_phone_that_piles_up_finds_loses_the_oldest() -> None:
    from jbrain.tile_trackers.phone_ring import MAX_OPEN, RingChallenges

    now = [0.0]
    c = RingChallenges(clock=lambda: now[0])
    for i in range(MAX_OPEN + 1):
        now[0] = float(i)
        c.issue("d", f"t{i}")
    assert c.take("d", "t0") is None
    assert c.take("d", f"t{MAX_OPEN}") is not None
