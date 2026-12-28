"""The Android app's trail (api/phone_logs.py, jbrain/phone_trail.py).

The route takes no session, so it must refuse anything the owner site's guard didn't vouch for,
take only short facts, and keep links and tokens out of what the debug token reads back."""

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient

from jbrain import phone_trail
from jbrain.api import client_ip
from jbrain.auth import service as auth_service
from jbrain.config import Settings
from jbrain.locations.ratelimit import TokenBucket
from jbrain.main import create_app
from jbrain.phone_trail import PhoneTrail, scrub
from tests.unit.fakes import FakeAuthRepo
from tests.unit.test_owner_devices import PHONE, PROXY, FakeOwnerDeviceRepo, _site

_DB = "postgresql+asyncpg://nobody@localhost:1/none"
NOW_MS = int(datetime.now(UTC).timestamp() * 1000)


@pytest.fixture
def auth() -> FakeAuthRepo:
    return FakeAuthRepo()


@pytest.fixture
def owner_session(auth: FakeAuthRepo) -> str:
    async def go() -> str:
        return await auth_service.login(auth, await auth_service.rotate_owner_key(auth), "t")

    return asyncio.run(go())


@pytest.fixture
def client(auth: FakeAuthRepo, owner_session: str) -> Iterator[TestClient]:
    app = create_app(Settings(secure_cookies=False, database_url=_DB, debug_access_enabled=True))
    phones = FakeOwnerDeviceRepo(auth=auth)
    phones.add(PHONE)
    with client_ip.pinned(proxy=(PROXY,)), TestClient(app, client=(PROXY, 50000)) as c:
        app.state.auth_repo = auth
        app.state.owner_device_repo = phones
        yield c


def _trail(c: TestClient) -> PhoneTrail:
    return cast(PhoneTrail, cast(Any, c.app).state.phone_trail)


def _line(event: str = "notify.start", at: int = NOW_MS, **fields: Any) -> dict[str, Any]:
    return {"at": at, "event": event, "seq": 1, "fields": fields}


def test_only_an_enrolled_phone_may_send(client: TestClient, owner_session: str) -> None:
    body = {"lines": [_line()]}
    # Off the owner site there is no phone in the scope, whatever a session says.
    assert client.post("/api/app/logs", json=body).status_code == 403
    cookie = {"cookie": f"jbrain_session={owner_session}"}
    assert client.post("/api/app/logs", json=body, headers=cookie).status_code == 403
    assert client.post("/api/app/logs", json=body, headers=_site("c" * 64)).status_code == 403
    assert _trail(client).read() == []


def test_a_page_in_the_webview_cannot_write_the_trail(client: TestClient) -> None:
    """The phone's key rides the WebView's requests too, so a page must not pass for the app."""
    body = {"lines": [_line()]}
    page = {**_site(PHONE), "origin": "https://owner.jbrain.home.arpa"}
    assert client.post("/api/app/logs", json=body, headers=page).status_code == 403
    form = {**_site(PHONE), "content-type": "text/plain"}
    assert client.post("/api/app/logs", content=b"{}", headers=form).status_code == 415


def test_lines_are_kept_for_the_debug_read(client: TestClient) -> None:
    body = {
        "app_version": 42,
        "lost": 3,
        "lines": [
            _line("notify.start", NOW_MS - 2000, why="opened"),
            _line("stream.answer", NOW_MS - 1000, status=502, after=17),
            {**_line("ring.start", NOW_MS, posted=True, late_ms=1.5), "junk": "ignored"},
        ],
    }
    resp = client.post("/api/app/logs", json=body, headers=_site(PHONE))
    assert resp.status_code == 204, resp.text
    lines = _trail(client).read()
    assert [ln.event for ln in lines] == ["notify.start", "stream.answer", "ring.start"]
    assert lines[1].fields == {"status": 502, "after": 17}
    assert lines[2].fields == {"posted": True, "late_ms": 1.5}
    assert {ln.app_version for ln in lines} == {42}
    [phone] = _trail(client).phones()
    assert phone["lines"] == 3
    assert phone["lost"] == 3


def test_links_and_tokens_never_reach_a_reader(client: TestClient) -> None:
    secret = "AbCdEfGhIjKlMnOpQrStUvWxYz0123456789"
    body = {
        "lines": [
            _line(
                "notify.cut",
                message=f"failed to connect to https://x.example/t/{secret}?k=v",
                cookie=f"jbrain_session={secret}",
                long="x" * 1000,
            )
        ]
    }
    assert client.post("/api/app/logs", json=body, headers=_site(PHONE)).status_code == 204
    [line] = _trail(client).read()
    flat = repr(line.out())
    assert secret not in flat
    assert "x.example" not in flat
    assert line.fields["message"] == "failed to connect to <link>"
    assert line.fields["cookie"] == "<token>"
    assert line.fields["long"] == "<token>"


def test_a_package_named_with_colons_survives_the_scrub(client: TestClient) -> None:
    # The app's health.burned line names each Health Connect origin as "o:" + the package with
    # its dots as colons; dotted, it would read as a host name and become <host>.
    fields = {"o:com:google:android:apps:fitness": 1905.2, "aggregate_to_now": 1931.0}
    body = {"lines": [{"at": NOW_MS, "event": "health.burned", "seq": 1, "fields": fields}]}
    assert client.post("/api/app/logs", json=body, headers=_site(PHONE)).status_code == 204
    [line] = _trail(client).read(event="health.burned")
    assert line.fields == fields
    assert scrub("o:com.google.android.apps.fitness") == "o:<host>"


@pytest.mark.parametrize(
    "line",
    [
        _line("Not An Event"),
        {"at": -1, "event": "a"},
        {"event": "a"},
        {"at": NOW_MS, "event": "e", "fields": {f"k{i}": i for i in range(17)}},
        {"at": NOW_MS, "event": "e", "fields": {"k" * 41: 1}},
        _line(nested={"a": 1}),
    ],
)
def test_a_line_out_of_shape_refuses_the_batch(client: TestClient, line: dict[str, Any]) -> None:
    resp = client.post("/api/app/logs", json={"lines": [line]}, headers=_site(PHONE))
    assert resp.status_code == 422
    assert _trail(client).read() == []


@pytest.mark.parametrize("number", [b"NaN", b"1e999"])
def test_a_number_json_cannot_carry_is_refused(client: TestClient, number: bytes) -> None:
    raw = b'{"lines": [{"at": 1, "event": "e", "fields": {"x": ' + number + b"}}]}"
    headers = {**_site(PHONE), "content-type": "application/json"}
    assert client.post("/api/app/logs", content=raw, headers=headers).status_code == 422


def test_a_batch_is_bounded(client: TestClient) -> None:
    many = {"lines": [_line() for _ in range(201)]}
    assert client.post("/api/app/logs", json=many, headers=_site(PHONE)).status_code == 422
    huge = b'{"lines": [], "pad": "' + b"x" * (256 * 1024) + b'"}'
    headers = {**_site(PHONE), "content-type": "application/json"}
    assert client.post("/api/app/logs", content=huge, headers=headers).status_code == 413


def test_a_phone_that_floods_is_slowed(client: TestClient) -> None:
    cast(Any, client.app).state.phone_trail_limiter = TokenBucket(capacity=1, refill_per_sec=0)
    body = {"lines": [_line()]}
    assert client.post("/api/app/logs", json=body, headers=_site(PHONE)).status_code == 204
    assert client.post("/api/app/logs", json=body, headers=_site(PHONE)).status_code == 429


def test_the_debug_read_filters_and_needs_a_token(client: TestClient, auth: FakeAuthRepo) -> None:
    # The phone's clock, now: `since` below is against the real clock, so not a time from import.
    now = datetime.now(UTC)
    now_ms = int(now.timestamp() * 1000)
    body = {
        "lines": [
            _line("notify.start", now_ms - 60_000),
            _line("notify.cut", now_ms - 1000),
            _line("alarms.sync", now_ms),
        ]
    }
    assert client.post("/api/app/logs", json=body, headers=_site(PHONE)).status_code == 204
    assert client.get("/api/debug/phone-logs").status_code == 401
    key, _ = asyncio.run(auth_service.mint_capability(auth, "claude", ttl_hours=1))
    bearer = {"Authorization": f"Bearer {key}"}
    got = client.get("/api/debug/phone-logs", params={"event": "notify."}, headers=bearer).json()
    assert [ln["event"] for ln in got["lines"]] == ["notify.start", "notify.cut"]
    assert got["phones"][0]["lines"] == 3
    since = (now - timedelta(seconds=30)).isoformat()
    got = client.get("/api/debug/phone-logs", params={"since": since}, headers=bearer).json()
    assert [ln["event"] for ln in got["lines"]] == ["notify.cut", "alarms.sync"]
    naive = (now - timedelta(seconds=30)).replace(tzinfo=None).isoformat()
    got = client.get("/api/debug/phone-logs", params={"since": naive}, headers=bearer).json()
    assert [ln["event"] for ln in got["lines"]] == ["notify.cut", "alarms.sync"]
    got = client.get("/api/debug/phone-logs", params={"limit": 1}, headers=bearer).json()
    assert [ln["event"] for ln in got["lines"]] == ["alarms.sync"]


def test_the_trail_keeps_the_newest_lines_of_each_phone() -> None:
    trail = PhoneTrail(per_phone=2)
    at = datetime.now(UTC)
    for i in range(3):
        line = {"at": at + timedelta(seconds=i), "event": f"e{i}", "seq": i, "fields": {}}
        trail.add("a", "Pixel", [line], app_version=None, lost=0)
    trail.add("b", "Other", [{"at": at, "event": "b0", "fields": {}}], app_version=1, lost=0)
    assert [ln.event for ln in trail.read(device="a")] == ["e1", "e2"]
    assert [ln.event for ln in trail.read()] == ["b0", "e1", "e2"]
    assert trail.read(limit=0) == []


def test_scrub_leaves_plain_words_alone() -> None:
    assert scrub("stream answered 502") == "stream answered 502"
    assert scrub("192.168.1.20:8443 timed out") == "192.168.1.20:8443 timed out"
    assert scrub('Unable to resolve host "box.example.org"') == 'Unable to resolve host "<host>"'
    assert scrub("java.net.SocketTimeoutException: timeout") == (
        "java.net.SocketTimeoutException: timeout"
    )
    assert len(scrub("a b " * 200)) == 200


def test_the_box_notes_its_own_timings_beside_the_phones() -> None:
    trail = PhoneTrail()
    phone_trail.configure(trail)
    try:
        phone_trail.box_note("dictate.live_phrase", took_s=1.2, slowest_call_s=0.6)
    finally:
        phone_trail.configure(None)
    (line,) = trail.read(device=phone_trail.BOX)
    assert (line.event, line.fields) == (
        "dictate.live_phrase",
        {"took_s": 1.2, "slowest_call_s": 0.6},
    )
    assert [p["label"] for p in trail.phones()] == ["Box"]
    # With no trail wired, a note is nothing at all.
    phone_trail.box_note("dictate.dropped", bytes=1)


def test_a_dictation_line_keeps_no_sentence() -> None:
    trail = PhoneTrail()
    said = "pick up the kids from school at three and bring snacks"
    at = datetime.now(UTC)
    trail.add(
        "a",
        "Pixel",
        [
            {"at": at, "event": "keyboard.phrase", "fields": {"why": "lost", "text": said}},
            {"at": at, "event": "notify.failed", "fields": {"error": said}},
        ],
        app_version=None,
        lost=0,
    )
    spoken, other = trail.read()
    assert spoken.fields == {"why": "lost"}
    assert other.fields == {"error": said}


async def test_a_failed_write_never_reaches_the_caller() -> None:
    class Broken:
        def __call__(self) -> Any:
            raise OSError("database down")

    trail = PhoneTrail(maker=cast(Any, Broken()), ctx=cast(Any, object()))
    trail.note("dictate.batch", took_s=0.4)
    await trail.settled()
    assert [ln.event for ln in trail.read()] == ["dictate.batch"]


def test_a_note_with_no_loop_running_is_kept_in_memory() -> None:
    trail = PhoneTrail(maker=cast(Any, object()), ctx=cast(Any, object()))
    trail.note("dictate.dropped", bytes=3)
    assert [ln.event for ln in trail.read()] == ["dictate.dropped"]
