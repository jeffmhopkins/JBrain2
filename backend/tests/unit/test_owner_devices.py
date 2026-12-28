"""The owner tunnel's phones (docs/plans/OWNER_TUNNEL_PLAN.md §3.4, waves A3 and A5): the
guard that refuses any owner-site request not from an enrolled, confirmed, unrevoked phone,
the session a phone mints, which then works only from that phone, the owner's confirm, list,
rename and revoke, and the refusal of every other sign-in over the owner site."""

import asyncio
import contextlib
import dataclasses
import hashlib
import json
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import HTTPException, Response
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from jbrain import box_updates, device_tuning
from jbrain.api import client_ip
from jbrain.api import owner_devices as owner_devices_api
from jbrain.auth import service as auth_service
from jbrain.config import Settings
from jbrain.db.session import SessionContext
from jbrain.main import create_app
from jbrain.owner_tunnel import app_release, enrollment, keys
from jbrain.owner_tunnel.devices import AlreadyEnrolled, OwnerDeviceInfo
from jbrain.owner_tunnel.guard import OwnerDeviceGuard, kick_device
from jbrain.storage import FsOwnerKeyFiles
from tests.unit.fakes import FakeAuthRepo, FakeSettingsStore

_DB = "postgresql+asyncpg://nobody@localhost:1/none"
_COOKIE = "jbrain_session"
PHONE = "a" * 64
OTHER = "b" * 64
PROXY = "172.18.0.3"
_OWNER_SITE = {"x-jbrain-ingress": "owner-tunnel"}


def _site(key: str | None) -> dict[str, str]:
    return {**_OWNER_SITE, "x-jbrain-device": key or ""}


@dataclasses.dataclass
class FakeOwnerDeviceRepo:
    devices: list[OwnerDeviceInfo] = dataclasses.field(default_factory=list)
    touched: list[tuple[str, str]] = dataclasses.field(default_factory=list)
    ctxs: list[SessionContext] = dataclasses.field(default_factory=list)
    # Mirrors the real revoke's cascade onto the bound sessions.
    auth: FakeAuthRepo | None = None

    def add(
        self, key_hash: str, label: str = "Pixel", *, revoked: bool = False, confirmed: bool = True
    ) -> str:
        device_id = f"dev-{len(self.devices)}"
        self.devices.append(
            OwnerDeviceInfo(
                id=device_id,
                label=label,
                key_hash=key_hash,
                enrolled_at=datetime.now(UTC),
                last_seen_at=None,
                last_ingress=None,
                revoked_at=datetime.now(UTC) if revoked else None,
                confirmed_at=datetime.now(UTC) if confirmed else None,
            )
        )
        # Mirrors the real lookup: a session binds to a phone only once it is confirmed.
        if self.auth is not None and not revoked and confirmed:
            self.auth.device_keys[device_id] = key_hash
        return device_id

    async def touch_active(self, key_hash: str, ingress: str) -> OwnerDeviceInfo | None:
        self.touched.append((key_hash, ingress))
        for d in self.devices:
            if d.key_hash == key_hash and d.revoked_at is None:
                return d
        return None

    async def create(self, label: str, key_hash: str, public_key: bytes) -> OwnerDeviceInfo:
        if any(d.key_hash == key_hash for d in self.devices):
            raise AlreadyEnrolled
        device_id = self.add(key_hash, label, confirmed=False)
        return next(d for d in self.devices if d.id == device_id)

    async def list_all(self, ctx: SessionContext) -> list[OwnerDeviceInfo]:
        self.ctxs.append(ctx)
        return list(self.devices)

    async def rename(self, ctx: SessionContext, device_id: str, label: str) -> bool:
        self.ctxs.append(ctx)
        for i, d in enumerate(self.devices):
            if d.id == device_id:
                self.devices[i] = dataclasses.replace(d, label=label)
                return True
        return False

    async def revoke(self, ctx: SessionContext, device_id: str) -> bool:
        self.ctxs.append(ctx)
        for i, d in enumerate(self.devices):
            if d.id == device_id and d.revoked_at is None:
                self.devices[i] = dataclasses.replace(d, revoked_at=datetime.now(UTC))
                if self.auth is not None:
                    self.auth.device_keys.pop(device_id, None)
                return True
        return False

    async def confirm(self, ctx: SessionContext, device_id: str) -> bool:
        self.ctxs.append(ctx)
        for i, d in enumerate(self.devices):
            if d.id == device_id and d.revoked_at is None and d.confirmed_at is None:
                self.devices[i] = dataclasses.replace(d, confirmed_at=datetime.now(UTC))
                if self.auth is not None:
                    self.auth.device_keys[device_id] = d.key_hash
                return True
        return False


@pytest.fixture
def repo() -> FakeAuthRepo:
    return FakeAuthRepo()


@pytest.fixture
def phones(repo: FakeAuthRepo) -> FakeOwnerDeviceRepo:
    return FakeOwnerDeviceRepo(auth=repo)


@pytest.fixture
def client(repo: FakeAuthRepo, phones: FakeOwnerDeviceRepo) -> Iterator[TestClient]:
    app = create_app(Settings(secure_cookies=False, database_url=_DB))
    # The test client connects from the pinned proxy address, so its headers are Caddy's.
    with client_ip.pinned(proxy=(PROXY,)), TestClient(app, client=(PROXY, 50000)) as c:
        app.state.auth_repo = repo
        app.state.owner_device_repo = phones
        app.state.settings_store = FakeSettingsStore()
        yield c


def _owner_login(repo: FakeAuthRepo) -> tuple[str, str]:
    async def go() -> tuple[str, str]:
        key = await auth_service.rotate_owner_key(repo)
        return key, await auth_service.login(repo, key, "t")

    return asyncio.run(go())


def _owner_token(repo: FakeAuthRepo) -> str:
    return _owner_login(repo)[1]


def _phone_session(client: TestClient, key: str) -> str:
    resp = client.post("/api/owner-devices/session", headers=_site(key))
    assert resp.status_code == 204, resp.text
    token = resp.cookies.get(_COOKIE)
    assert token
    client.cookies.clear()
    return token


def _me(client: TestClient, token: str, headers: dict[str, str] | None = None) -> int:
    resp = client.get("/api/auth/me", headers={"cookie": f"{_COOKIE}={token}", **(headers or {})})
    return resp.status_code


# --- the guard ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "key", [None, OTHER, "A" * 64, "a" * 63], ids=["none", "unknown", "upper", "short"]
)
def test_owner_site_refuses_a_request_without_an_enrolled_phone(
    client: TestClient, phones: FakeOwnerDeviceRepo, key: str | None
) -> None:
    phones.add(PHONE)
    resp = client.get("/api/healthz", headers=_site(key))
    assert resp.status_code == 403
    assert resp.json() == {"detail": "device not enrolled"}


def test_owner_site_refuses_a_revoked_phone(
    client: TestClient, phones: FakeOwnerDeviceRepo
) -> None:
    phones.add(PHONE, revoked=True)
    assert client.get("/api/healthz", headers=_site(PHONE)).status_code == 403


def test_owner_site_lets_an_enrolled_phone_through_and_stamps_it(
    client: TestClient, phones: FakeOwnerDeviceRepo
) -> None:
    phones.add(PHONE)
    assert client.get("/api/healthz", headers=_site(PHONE)).status_code == 200
    assert phones.touched == [(PHONE, "owner-tunnel")]


@pytest.mark.parametrize("ingress", ["public", "lan", "preview", None])
def test_other_ingresses_never_consult_the_phones(
    client: TestClient, phones: FakeOwnerDeviceRepo, ingress: str | None
) -> None:
    headers = {"x-jbrain-device": PHONE}
    if ingress is not None:
        headers["x-jbrain-ingress"] = ingress
    assert client.get("/api/healthz", headers=headers).status_code == 200
    assert phones.touched == []


def test_ingress_header_from_a_non_proxy_peer_is_ignored(
    repo: FakeAuthRepo, phones: FakeOwnerDeviceRepo
) -> None:
    # A peer that is not Caddy (a sidecar, cloudflared straight at the api) cannot claim the
    # owner site: the guard does not engage, and a device key it sends is not believed.
    app = create_app(Settings(secure_cookies=False, database_url=_DB))
    with client_ip.pinned(proxy=(PROXY,)), TestClient(app, client=("172.18.0.9", 50000)) as c:
        app.state.auth_repo = repo
        app.state.owner_device_repo = phones
        assert c.get("/api/healthz", headers=_site(None)).status_code == 200
    assert phones.touched == []


def test_owner_site_refuses_a_websocket_without_an_enrolled_phone(
    client: TestClient, phones: FakeOwnerDeviceRepo
) -> None:
    phones.add(PHONE)
    with (
        pytest.raises(WebSocketDisconnect) as closed,
        client.websocket_connect("/api/jlaunch/jobs/j1/terminal", headers=_site(OTHER)),
    ):
        pass
    assert closed.value.code == 4403


def test_guard_leaves_non_api_paths_alone(client: TestClient, phones: FakeOwnerDeviceRepo) -> None:
    client.get("/", headers=_site(None))
    assert phones.touched == []


# --- the phone's session -----------------------------------------------------------------


def test_a_phone_session_works_only_from_that_phone(
    client: TestClient, repo: FakeAuthRepo, phones: FakeOwnerDeviceRepo
) -> None:
    _owner_token(repo)
    phones.add(PHONE)
    phones.add(OTHER, "Tablet")
    token = _phone_session(client, PHONE)
    assert repo.sessions[-1].device_id == "dev-0"
    assert repo.sessions[-1].label == "phone: Pixel"
    assert _me(client, token, _site(PHONE)) == 200
    # The other enrolled phone passes the guard but cannot use this phone's session.
    assert _me(client, token, _site(OTHER)) == 401
    # Off the owner site there is no device key, so a bound session is not accepted at all.
    assert _me(client, token) == 401
    assert _me(client, token, {"x-jbrain-ingress": "public", "x-jbrain-device": PHONE}) == 401


def test_an_unbound_session_does_not_work_over_the_owner_site(
    client: TestClient, repo: FakeAuthRepo, phones: FakeOwnerDeviceRepo
) -> None:
    # A cookie phished from the public site must not ride an enrolled phone's tunnel.
    token = _owner_token(repo)
    phones.add(PHONE)
    assert _me(client, token) == 200
    assert _me(client, token, _site(PHONE)) == 401


def test_minting_needs_the_owner_site(client: TestClient, repo: FakeAuthRepo) -> None:
    _owner_token(repo)
    resp = client.post("/api/owner-devices/session", headers={"x-jbrain-device": PHONE})
    assert resp.status_code == 403
    assert len(repo.sessions) == 1


def test_minting_without_an_owner_is_a_conflict(
    client: TestClient, repo: FakeAuthRepo, phones: FakeOwnerDeviceRepo
) -> None:
    phones.add(PHONE)
    resp = client.post("/api/owner-devices/session", headers=_site(PHONE))
    assert resp.status_code == 409
    assert repo.sessions == []


def test_the_phone_cookie_lives_as_long_as_the_idle_window(
    client: TestClient, repo: FakeAuthRepo, phones: FakeOwnerDeviceRepo
) -> None:
    _owner_token(repo)
    phones.add(PHONE)
    resp = client.post("/api/owner-devices/session", headers=_site(PHONE))
    cookie = resp.headers["set-cookie"].lower()
    assert f"max-age={int(auth_service.BOUND_SESSION_IDLE.total_seconds())}" in cookie
    assert "samesite=lax" in cookie
    assert "httponly" in cookie


# --- the owner's list ------------------------------------------------------------------


def _as_owner(client: TestClient, repo: FakeAuthRepo) -> None:
    client.cookies.set(_COOKIE, _owner_token(repo))


def test_owner_lists_phones(
    client: TestClient, repo: FakeAuthRepo, phones: FakeOwnerDeviceRepo
) -> None:
    _as_owner(client, repo)
    phones.add(PHONE)
    phones.add(OTHER, "Old", revoked=True)
    body: list[dict[str, Any]] = client.get("/api/owner-devices").json()
    assert [(d["label"], d["revoked"]) for d in body] == [("Pixel", False), ("Old", True)]
    assert "key_hash" not in body[0]
    assert phones.ctxs[-1].principal_kind == "owner"


def test_owner_renames_a_phone(
    client: TestClient, repo: FakeAuthRepo, phones: FakeOwnerDeviceRepo
) -> None:
    _as_owner(client, repo)
    did = phones.add(PHONE)
    assert client.patch(f"/api/owner-devices/{did}", json={"label": "  Mine "}).status_code == 204
    assert phones.devices[0].label == "Mine"
    assert client.patch(f"/api/owner-devices/{did}", json={"label": "   "}).status_code == 422
    assert client.patch(f"/api/owner-devices/{did}", json={"label": "x" * 81}).status_code == 422
    assert client.patch("/api/owner-devices/nope", json={"label": "a"}).status_code == 404


def test_the_page_and_the_background_line_keep_a_session_each(
    client: TestClient, repo: FakeAuthRepo, phones: FakeOwnerDeviceRepo
) -> None:
    # The app's page (the WebView names itself) and its background line (no User-Agent) each
    # sign in. One session for both, and each sign-in ended the other's in a loop (2026-12-23).
    _owner_token(repo)
    phones.add(PHONE)
    page_ua = {"user-agent": "Mozilla/5.0 (Linux; Android 17; wv) JBrainOwner/89"}

    def mint(extra: dict[str, str]) -> str:
        resp = client.post("/api/owner-devices/session", headers={**_site(PHONE), **extra})
        assert resp.status_code == 204, resp.text
        token = resp.cookies.get(_COOKIE)
        assert token
        client.cookies.clear()
        return token

    page = mint(page_ua)
    line = mint({"user-agent": ""})
    assert [s.label for s in repo.sessions][1:] == ["phone: Pixel", "phone: Pixel · background"]
    assert _me(client, page, _site(PHONE)) == 200
    assert _me(client, line, _site(PHONE)) == 200
    # Each part's own re-mint still replaces its last, and only its own.
    page_again = mint(page_ua)
    line_again = mint({"user-agent": ""})
    assert _me(client, page, _site(PHONE)) == 401
    assert _me(client, line, _site(PHONE)) == 401
    assert _me(client, page_again, _site(PHONE)) == 200
    assert _me(client, line_again, _site(PHONE)) == 200


def test_revoking_a_phone_ends_its_session(
    client: TestClient, repo: FakeAuthRepo, phones: FakeOwnerDeviceRepo
) -> None:
    owner = _owner_token(repo)
    did = phones.add(PHONE)
    phone_token = _phone_session(client, PHONE)
    assert _me(client, phone_token, _site(PHONE)) == 200
    client.cookies.set(_COOKIE, owner)
    assert client.post(f"/api/owner-devices/{did}/revoke").status_code == 204
    assert client.post(f"/api/owner-devices/{did}/revoke").status_code == 404
    client.cookies.clear()
    # The guard now refuses the phone outright, before its session is even looked at.
    assert _me(client, phone_token, _site(PHONE)) == 403


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/api/owner-devices"),
        ("PATCH", "/api/owner-devices/dev-0"),
        ("POST", "/api/owner-devices/dev-0/revoke"),
    ],
)
def test_phone_management_is_owner_only(client: TestClient, method: str, path: str) -> None:
    resp = client.request(method, path, json={"label": "a"} if method == "PATCH" else None)
    assert resp.status_code == 401


# --- the check is held for the life of a request ------------------------------------------
# Driven as raw ASGI: the test client buffers a whole response, so it cannot hold one open.


class _Sent:
    def __init__(self) -> None:
        self.messages: list[dict[str, Any]] = []
        self.arrived = asyncio.Event()

    async def __call__(self, message: Any) -> None:
        self.messages.append(dict(message))
        self.arrived.set()

    def bodies(self) -> int:
        return sum(
            1 for m in self.messages if m["type"] in ("http.response.body", "websocket.send")
        )


async def _never_ending(scope: Any, receive: Any, send: Any) -> None:
    if scope["type"] == "websocket":
        await send({"type": "websocket.accept"})
        while True:
            await send({"type": "websocket.send", "text": "tick"})
            await asyncio.sleep(0.01)
    await send({"type": "http.response.start", "status": 200, "headers": []})
    while True:
        await send({"type": "http.response.body", "body": b"data: tick\n\n", "more_body": True})
        await asyncio.sleep(0.01)


def _held(
    phones: FakeOwnerDeviceRepo,
    interval: float,
    inner: Any = _never_ending,
    kind: str = "http",
) -> tuple[OwnerDeviceGuard, dict[str, Any], _Sent]:
    state = SimpleNamespace(owner_device_repo=phones, ws_reauth_interval_s=interval)
    scope = {
        "type": kind,
        "path": "/api/stream",
        "headers": [(k.encode(), v.encode()) for k, v in _site(PHONE).items()],
        "client": (PROXY, 1),
        "app": SimpleNamespace(state=state),
    }
    return OwnerDeviceGuard(inner), scope, _Sent()


async def _receive() -> dict[str, Any]:
    await asyncio.Event().wait()
    raise AssertionError


async def _until(sent: _Sent, bodies: int) -> None:
    while sent.bodies() < bodies:
        sent.arrived.clear()
        await sent.arrived.wait()


def _run(guard: OwnerDeviceGuard, scope: dict[str, Any], sent: _Sent) -> asyncio.Future[None]:
    return asyncio.ensure_future(guard(scope, _receive, sent))


def test_a_stream_ends_when_its_phone_is_revoked_on_the_next_tick() -> None:
    async def go() -> None:
        phones = FakeOwnerDeviceRepo()
        did = phones.add(PHONE)
        guard, scope, sent = _held(phones, interval=0.05)
        with client_ip.pinned(proxy=(PROXY,)):
            task = _run(guard, scope, sent)
            await _until(sent, 3)
            await phones.revoke(SessionContext(), did)
            await asyncio.wait_for(task, 2)
        assert sent.messages[0]["status"] == 200

    asyncio.run(go())


def test_revoke_ends_a_stream_at_once_through_kick() -> None:
    async def go() -> None:
        phones = FakeOwnerDeviceRepo()
        did = phones.add(PHONE)
        # A tick far longer than the test: only the kick can end the stream.
        guard, scope, sent = _held(phones, interval=3600)
        with client_ip.pinned(proxy=(PROXY,)):
            task = _run(guard, scope, sent)
            await _until(sent, 3)
            await phones.revoke(SessionContext(), did)
            kick_device(scope["app"], did)
            await asyncio.wait_for(task, 2)
        assert scope["app"].state.owner_device_watchers == {}

    asyncio.run(go())


def test_a_kick_for_an_enrolled_phone_changes_nothing() -> None:
    async def go() -> None:
        phones = FakeOwnerDeviceRepo()
        did = phones.add(PHONE)
        guard, scope, sent = _held(phones, interval=3600)
        with client_ip.pinned(proxy=(PROXY,)):
            task = _run(guard, scope, sent)
            await _until(sent, 3)
            kick_device(scope["app"], did)
            await _until(sent, sent.bodies() + 10)
            assert not task.done()
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        # A request canceled from outside takes its inner app with it and leaves no watcher.
        assert scope["app"].state.owner_device_watchers == {}

    asyncio.run(go())


def test_a_socket_closes_when_its_phone_is_revoked() -> None:
    async def go() -> None:
        phones = FakeOwnerDeviceRepo()
        did = phones.add(PHONE)
        guard, scope, sent = _held(phones, interval=0.05, kind="websocket")
        with client_ip.pinned(proxy=(PROXY,)):
            task = _run(guard, scope, sent)
            await _until(sent, 3)
            await phones.revoke(SessionContext(), did)
            await asyncio.wait_for(task, 2)
        assert sent.messages[-1] == {"type": "websocket.close", "code": 4403, "reason": ""}

    asyncio.run(go())


class _FlakyPhones(FakeOwnerDeviceRepo):
    failing: bool = False
    failures: int = 0
    failed = asyncio.Event()

    async def touch_active(self, key_hash: str, ingress: str) -> OwnerDeviceInfo | None:
        if self.failing:
            self.failures += 1
            self.failed.set()
            raise OSError("db blip")
        return await super().touch_active(key_hash, ingress)


def test_a_db_blip_does_not_end_a_stream_but_a_lasting_failure_does() -> None:
    async def go() -> None:
        phones = _FlakyPhones()
        phones.add(PHONE)
        guard, scope, sent = _held(phones, interval=0.02)
        with client_ip.pinned(proxy=(PROXY,)):
            task = _run(guard, scope, sent)
            await _until(sent, 2)
            phones.failing = True
            while phones.failures < 2:
                phones.failed.clear()
                await phones.failed.wait()
            phones.failing = False
            await asyncio.sleep(0.1)
            assert not task.done()
            phones.failing = True
            await asyncio.wait_for(task, 2)

    asyncio.run(go())


def test_revoke_before_the_response_starts_is_a_403() -> None:
    async def slow(scope: Any, receive: Any, send: Any) -> None:
        await asyncio.sleep(5)

    async def go() -> None:
        phones = FakeOwnerDeviceRepo()
        did = phones.add(PHONE)
        guard, scope, sent = _held(phones, interval=0.05, inner=slow)
        with client_ip.pinned(proxy=(PROXY,)):
            task = _run(guard, scope, sent)
            await asyncio.sleep(0.02)
            await phones.revoke(SessionContext(), did)
            await asyncio.wait_for(task, 2)
        assert sent.messages[0]["status"] == 403

    asyncio.run(go())


def test_an_inner_error_still_propagates() -> None:
    async def broken(scope: Any, receive: Any, send: Any) -> None:
        raise RuntimeError("boom")

    async def go() -> None:
        phones = FakeOwnerDeviceRepo()
        phones.add(PHONE)
        guard, scope, sent = _held(phones, interval=3600, inner=broken)
        with client_ip.pinned(proxy=(PROXY,)), pytest.raises(RuntimeError):
            await guard(scope, _receive, sent)

    asyncio.run(go())


# --- a new phone waits for the owner (§3.5, wave A5) -------------------------------------


def test_a_pending_phone_is_refused_and_told_why(
    client: TestClient, phones: FakeOwnerDeviceRepo
) -> None:
    phones.add(PHONE, confirmed=False)
    resp = client.get("/api/healthz", headers=_site(PHONE))
    assert resp.status_code == 403
    assert resp.json() == {"detail": "waiting for the owner to confirm this phone"}
    assert client.post("/api/owner-devices/session", headers=_site(PHONE)).status_code == 403
    with (
        pytest.raises(WebSocketDisconnect) as closed,
        client.websocket_connect("/api/jlaunch/jobs/j1/terminal", headers=_site(PHONE)),
    ):
        pass
    assert closed.value.code == 4403


def test_the_owner_confirms_a_phone_and_it_gets_in(
    client: TestClient, repo: FakeAuthRepo, phones: FakeOwnerDeviceRepo
) -> None:
    did = phones.add(PHONE, confirmed=False)
    _as_owner(client, repo)
    (listed,) = client.get("/api/owner-devices").json()
    assert listed["confirmed"] is False
    assert listed["confirmed_at"] is None
    assert listed["words"] == list(enrollment.fingerprint(PHONE, did))
    assert client.post(f"/api/owner-devices/{did}/confirm").status_code == 204
    assert client.get("/api/owner-devices").json()[0]["confirmed_at"] is not None
    assert phones.ctxs[-1].principal_kind == "owner"
    # Once only, and never a revoked or unknown phone.
    assert client.post(f"/api/owner-devices/{did}/confirm").status_code == 404
    assert client.post("/api/owner-devices/nope/confirm").status_code == 404
    client.cookies.clear()
    token = _phone_session(client, PHONE)
    assert _me(client, token, _site(PHONE)) == 200


def test_a_revoked_phone_cannot_be_confirmed(
    client: TestClient, repo: FakeAuthRepo, phones: FakeOwnerDeviceRepo
) -> None:
    did = phones.add(PHONE, revoked=True, confirmed=False)
    _as_owner(client, repo)
    assert client.post(f"/api/owner-devices/{did}/confirm").status_code == 404


def test_a_waiting_phone_cannot_let_itself_in(
    client: TestClient, repo: FakeAuthRepo, phones: FakeOwnerDeviceRepo
) -> None:
    _owner_token(repo)
    phones.add(PHONE)
    did = phones.add(OTHER, "Second", confirmed=False)
    client.cookies.set(_COOKIE, _phone_session(client, PHONE))
    url = f"/api/owner-devices/{did}/confirm"
    assert client.post(url, headers=_site(OTHER)).status_code == 403
    assert client.post(url, headers=_site(PHONE)).status_code == 204
    assert phones.devices[1].confirmed_at is not None


def test_confirming_is_owner_only(client: TestClient, phones: FakeOwnerDeviceRepo) -> None:
    did = phones.add(PHONE, confirmed=False)
    assert client.post(f"/api/owner-devices/{did}/confirm").status_code == 401
    assert phones.devices[0].confirmed_at is None


def test_the_mint_refuses_a_pending_phone_even_past_the_guard() -> None:
    pending = OwnerDeviceInfo(
        id="dev-0",
        label="Pixel",
        key_hash=PHONE,
        enrolled_at=datetime.now(UTC),
        last_seen_at=None,
        last_ingress=None,
        revoked_at=None,
    )
    request = SimpleNamespace(scope={"state": {"owner_device": pending}})
    with pytest.raises(HTTPException) as refused:
        asyncio.run(
            owner_devices_api.mint_session(
                request,  # type: ignore[arg-type]
                Response(),
                FakeAuthRepo(),
                Settings(secure_cookies=False, database_url=_DB),
            )
        )
    assert refused.value.status_code == 403


def test_the_owner_key_login_is_refused_over_the_owner_site(
    client: TestClient, repo: FakeAuthRepo, phones: FakeOwnerDeviceRepo
) -> None:
    phones.add(PHONE)
    key = asyncio.run(auth_service.rotate_owner_key(repo))
    resp = client.post("/api/auth/session", json={"owner_key": key}, headers=_site(PHONE))
    assert resp.status_code == 403
    assert "set-cookie" not in resp.headers
    # A phone at home passes the route's home check; the guard's own sink still keeps an
    # unbound cookie off the owner site.
    at_home = {**_site(PHONE), "x-real-ip": "192.168.1.20"}
    resp = client.post("/api/auth/session", json={"owner_key": key}, headers=at_home)
    assert resp.status_code == 403
    assert resp.json() == {"detail": "sign in with the phone, not here"}
    assert "set-cookie" not in resp.headers
    # The same login still works from a browser at home.
    home = {"x-jbrain-ingress": "lan", "x-real-ip": "192.168.1.20"}
    assert (
        client.post("/api/auth/session", json={"owner_key": key}, headers=home).status_code == 204
    )


def _cookie_app(value: bytes) -> Any:
    async def app(scope: Any, receive: Any, send: Any) -> None:
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"set-cookie", value), (b"content-length", b"2")],
            }
        )
        await send({"type": "http.response.body", "body": b"ok"})

    return app


@pytest.mark.parametrize(
    ("path", "value", "status"),
    [
        ("/api/intake/redeem", b"jbrain_session=tok; Path=/", 403),
        ("/api/intake/redeem", b"__Host-jbrain_session=tok; Secure", 403),
        ("/api/owner-devices/session", b"jbrain_session=tok; Path=/", 200),
        # Signing out clears the cookie, which is never a session.
        ("/api/auth/logout", b'jbrain_session=""; Max-Age=0', 200),
        ("/api/anything", b"other=tok", 200),
    ],
)
def test_only_the_phone_mint_sets_a_session_over_the_owner_site(
    path: str, value: bytes, status: int
) -> None:
    async def go() -> None:
        phones = FakeOwnerDeviceRepo()
        phones.add(PHONE)
        guard, scope, sent = _held(phones, interval=3600, inner=_cookie_app(value))
        scope["path"] = path
        scope["app"].state.settings = Settings(secure_cookies=False, database_url=_DB)
        with client_ip.pinned(proxy=(PROXY,)):
            await asyncio.wait_for(_run(guard, scope, sent), 2)
        assert sent.messages[0]["status"] == status
        # A refused response sends only the refusal: none of the route's own body.
        assert sum(m["type"] == "http.response.start" for m in sent.messages) == 1
        assert sent.bodies() == 1

    asyncio.run(go())


def test_a_socket_cannot_set_a_session_over_the_owner_site() -> None:
    async def inner(scope: Any, receive: Any, send: Any) -> None:
        await send({"type": "websocket.accept", "headers": [(b"set-cookie", b"jbrain_session=t")]})

    async def go() -> None:
        phones = FakeOwnerDeviceRepo()
        phones.add(PHONE)
        guard, scope, sent = _held(phones, interval=3600, inner=inner, kind="websocket")
        scope["app"].state.settings = Settings(secure_cookies=False, database_url=_DB)
        with client_ip.pinned(proxy=(PROXY,)):
            await asyncio.wait_for(_run(guard, scope, sent), 2)
        assert [m["type"] for m in sent.messages] == ["websocket.close"]

    asyncio.run(go())


def test_the_app_is_offered_to_the_owner_alone(
    client: TestClient, repo: FakeAuthRepo, tmp_path: Any
) -> None:
    settings = client.app.state.settings  # type: ignore[attr-defined]
    settings.owner_keys_dir, settings.owner_site_dir = str(tmp_path / "k"), str(tmp_path / "s")
    for path in ("app", "app/jbrain.apk"):
        assert client.get(f"/api/owner-devices/{path}").status_code == 401
    client.cookies.set(_COOKIE, _owner_login(repo)[1])
    assert client.get("/api/owner-devices/app").json() is None
    assert client.get("/api/owner-devices/app/jbrain.apk").status_code == 404

    files = FsOwnerKeyFiles(settings.owner_keys_dir, settings.owner_site_dir)
    keys.ensure(files)
    signer = keys.cert_sha256(keys.app_signer(files)[1])
    release = app_release.AppRelease(7, hashlib.sha256(b"apk").hexdigest(), 3, signer, "u")
    files.write("app.apk", b"apk")
    files.write("app.json", json.dumps(dataclasses.asdict(release)).encode())
    # Held until an Update now: nothing installs by itself.
    assert client.get("/api/owner-devices/app").json() == {"version": 7, "size": 3, "held": True}
    got = client.get("/api/owner-devices/app/jbrain.apk")
    assert got.content == b"apk"
    assert got.headers["content-type"] == "application/vnd.android.package-archive"
    assert 'filename="jbrain.apk"' in got.headers["content-disposition"]


def test_the_owner_holds_the_apps_own_updates(
    client: TestClient, repo: FakeAuthRepo, phones: FakeOwnerDeviceRepo, tmp_path: Any
) -> None:
    settings = client.app.state.settings  # type: ignore[attr-defined]
    settings.owner_keys_dir, settings.owner_site_dir = str(tmp_path / "k"), str(tmp_path / "s")
    phones.add(PHONE)
    files = FsOwnerKeyFiles(settings.owner_keys_dir, settings.owner_site_dir)
    keys.ensure(files)
    signer = keys.cert_sha256(keys.app_signer(files)[1])
    for kept, body in (("app", b"apk"), ("watch", b"wear")):
        release = app_release.AppRelease(7, hashlib.sha256(body).hexdigest(), 3, signer, "u")
        files.write(f"{kept}.apk", body)
        files.write(f"{kept}.json", json.dumps(dataclasses.asdict(release)).encode())

    client.cookies.set(_COOKIE, _owner_login(repo)[1])
    # Nothing updates by itself (owner 2026-12-24: "Only when I tap Update now").
    assert client.get("/api/owner-devices/app").json()["held"] is True
    client.app.state.supervisor_client = httpx.AsyncClient(  # type: ignore[attr-defined]
        transport=httpx.MockTransport(lambda r: httpx.Response(202, json={"updater": "u"})),
        base_url="http://supervisor",
    )
    assert client.post("/api/ops/updates/now").json() == {"server": "started"}
    assert client.get("/api/owner-devices/app").json()["held"] is False
    for target in ("server", "phone", "watch"):
        got = client.put("/api/ops/updates/auto", json={"target": target, "on": False})
        assert got.status_code == 200
    assert client.get("/api/owner-devices/app").json()["held"] is True
    client.cookies.clear()
    got = client.get("/api/owner-devices/app/watch", headers=_site(PHONE))
    assert got.json()["held"] is True
    # Held is not withheld: a tap still gets the build.
    got = client.get("/api/owner-devices/app/jbrain-watch.apk", headers=_site(PHONE))
    assert got.content == b"wear"

    # Off is off: Update now leaves them held, and the box, whose switch is off, alone.
    client.cookies.set(_COOKIE, _owner_login(repo)[1])
    got = client.post("/api/ops/updates/now")
    assert got.status_code == 202, got.text
    assert got.json() == {"server": "off"}
    assert client.get("/api/owner-devices/app").json()["held"] is True
    client.cookies.clear()
    assert client.get("/api/owner-devices/app/watch", headers=_site(PHONE)).json()["held"] is True
    # The watch's own check says what it runs; the box keeps it for Ops → Updates.
    client.get("/api/owner-devices/app/watch?have=159", headers=_site(PHONE))
    store = client.app.state.settings_store  # type: ignore[attr-defined]
    assert asyncio.run(box_updates.seen_version(store, "watch")) == 159


def test_the_watch_app_goes_to_enrolled_devices_alone(
    client: TestClient, repo: FakeAuthRepo, phones: FakeOwnerDeviceRepo, tmp_path: Any
) -> None:
    settings = client.app.state.settings  # type: ignore[attr-defined]
    settings.owner_keys_dir, settings.owner_site_dir = str(tmp_path / "k"), str(tmp_path / "s")
    paths = ("app/watch", "app/jbrain-watch.apk")
    phones.add(PHONE)
    phones.add(OTHER, confirmed=False)
    # Not to an owner's session, on the LAN or over the owner site: only the apps want it.
    client.cookies.set(_COOKIE, _owner_login(repo)[1])
    for path in paths:
        assert client.get(f"/api/owner-devices/{path}").status_code == 403
    client.cookies.clear()
    for path in paths:
        assert client.get(f"/api/owner-devices/{path}").status_code == 403
        assert client.get(f"/api/owner-devices/{path}", headers=_site(OTHER)).status_code == 403
        assert client.get(f"/api/owner-devices/{path}", headers=_site("c" * 64)).status_code == 403
    assert client.get("/api/owner-devices/app/watch", headers=_site(PHONE)).json() is None
    got = client.get("/api/owner-devices/app/jbrain-watch.apk", headers=_site(PHONE))
    assert got.status_code == 404

    files = FsOwnerKeyFiles(settings.owner_keys_dir, settings.owner_site_dir)
    keys.ensure(files)
    signer = keys.cert_sha256(keys.app_signer(files)[1])
    release = app_release.AppRelease(9, hashlib.sha256(b"wear").hexdigest(), 4, signer, "u")
    files.write("watch.apk", b"wear")
    files.write("watch.json", json.dumps(dataclasses.asdict(release)).encode())
    got = client.get("/api/owner-devices/app/watch", headers=_site(PHONE))
    assert got.json() == {"version": 9, "size": 4, "held": True}
    got = client.get("/api/owner-devices/app/jbrain-watch.apk", headers=_site(PHONE))
    assert got.content == b"wear"
    assert got.headers["content-type"] == "application/vnd.android.package-archive"
    assert 'filename="jbrain-watch.apk"' in got.headers["content-disposition"]
    assert got.headers["cache-control"] == "no-store"
    # The watch's build is not the phone app's.
    assert files.read("app.apk") is None


def test_the_keyboard_goes_to_enrolled_devices_alone(
    client: TestClient, repo: FakeAuthRepo, phones: FakeOwnerDeviceRepo, tmp_path: Any
) -> None:
    settings = client.app.state.settings  # type: ignore[attr-defined]
    settings.owner_keys_dir, settings.owner_site_dir = str(tmp_path / "k"), str(tmp_path / "s")
    paths = ("app/keyboard", "app/jbrain-keyboard.apk")
    phones.add(PHONE)
    phones.add(OTHER, confirmed=False)
    client.cookies.set(_COOKIE, _owner_login(repo)[1])
    for path in paths:
        assert client.get(f"/api/owner-devices/{path}").status_code == 403
    client.cookies.clear()
    for path in paths:
        assert client.get(f"/api/owner-devices/{path}", headers=_site(OTHER)).status_code == 403
    assert client.get("/api/owner-devices/app/keyboard", headers=_site(PHONE)).json() is None
    got = client.get("/api/owner-devices/app/jbrain-keyboard.apk", headers=_site(PHONE))
    assert got.status_code == 404

    files = FsOwnerKeyFiles(settings.owner_keys_dir, settings.owner_site_dir)
    keys.ensure(files)
    signer = keys.cert_sha256(keys.app_signer(files)[1])
    release = app_release.AppRelease(12, hashlib.sha256(b"keys").hexdigest(), 4, signer, "u")
    files.write("keyboard.apk", b"keys")
    files.write("keyboard.json", json.dumps(dataclasses.asdict(release)).encode())
    got = client.get("/api/owner-devices/app/keyboard", headers=_site(PHONE))
    store = client.app.state.settings_store  # type: ignore[attr-defined]
    phone_held = asyncio.run(box_updates.held(store, "phone"))
    assert got.json() == {"version": 12, "size": 4, "held": phone_held}
    got = client.get("/api/owner-devices/app/jbrain-keyboard.apk", headers=_site(PHONE))
    assert got.content == b"keys"
    assert 'filename="jbrain-keyboard.apk"' in got.headers["content-disposition"]
    assert files.read("app.apk") is None and files.read("watch.apk") is None
    # The phone app's check says which keyboard is installed; the box keeps it for Ops → Updates.
    client.get("/api/owner-devices/app/keyboard?have=11", headers=_site(PHONE))
    assert asyncio.run(box_updates.seen_version(store, "keyboard")) == 11
    # Uninstalled (or replaced by someone else's), the row must not say an update waits forever.
    client.get("/api/owner-devices/app/keyboard?have=0", headers=_site(PHONE))
    assert asyncio.run(box_updates.seen_version(store, "keyboard")) is None

    # The phone app's switch holds the keyboard too: it updates as part of the phone's app.
    client.cookies.set(_COOKIE, _owner_login(repo)[1])
    got = client.put("/api/ops/updates/auto", json={"target": "phone", "on": False})
    assert got.status_code == 200, got.text
    client.cookies.clear()
    assert (
        client.get("/api/owner-devices/app/keyboard", headers=_site(PHONE)).json()["held"] is True
    )


def test_the_app_learns_where_to_dial_the_box_at_home(
    client: TestClient, repo: FakeAuthRepo, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def host(*_: Any) -> str | None:
        return "192.168.4.2"

    monkeypatch.setattr(owner_devices_api.growbot_flash, "_adguard_host", host)
    path = "/api/owner-devices/home-address"
    assert client.get(path).status_code == 401
    client.cookies.set(_COOKIE, _owner_login(repo)[1])
    assert client.get(path).json() == {"address": "192.168.4.2", "public_url": None}
    # And where to find it from outside: the domain it was installed under, or the owner's own.
    settings = client.app.state.settings  # type: ignore[attr-defined]
    settings.public_domain = "brain.example"
    assert client.get(path).json()["public_url"] == "https://brain.example"
    settings.public_base_url = "https://other.example"
    assert client.get(path).json()["public_url"] == "https://other.example"

    async def stuck(*_: Any) -> str | None:
        await asyncio.sleep(30)
        return None

    monkeypatch.setattr(owner_devices_api.growbot_flash, "_adguard_host", stuck)
    assert client.get(path).json() == {"address": None, "public_url": "https://other.example"}


def test_the_apps_tuning_goes_to_each_app_alone(
    client: TestClient, repo: FakeAuthRepo, phones: FakeOwnerDeviceRepo
) -> None:
    phones.add(PHONE)
    phones.add(OTHER, confirmed=False)
    # The phone's comes on its owner session, as its update check does.
    assert client.get("/api/owner-devices/tuning/phone").status_code == 401
    client.cookies.set(_COOKIE, _owner_login(repo)[1])
    got = client.get("/api/owner-devices/tuning/phone").json()["values"]
    assert got["location.max_accuracy_m"] == 50
    # The watch's only to an enrolled, confirmed device over the owner site.
    assert client.get("/api/owner-devices/tuning/watch").status_code == 403
    client.cookies.clear()
    assert client.get("/api/owner-devices/tuning/watch", headers=_site(OTHER)).status_code == 403
    got = client.get("/api/owner-devices/tuning/watch", headers=_site(PHONE)).json()["values"]
    assert got["talk.quiet_ms"] == 20_000
    assert "thanks" in got["talk.thanks"]


def test_every_tuned_name_is_one_an_app_reads() -> None:
    # A name here no app reads tunes nothing, and one an app reads that is missing here leaves it as
    # built. Values are not compared: within an app's bounds the box's replaces the app's.
    root = Path(__file__).resolve().parents[3] / "android"
    for app, values in (("app", device_tuning.PHONE), ("watch", device_tuning.WATCH)):
        source = "\n".join(p.read_text() for p in (root / app / "src" / "main").rglob("*.kt"))
        read = set(re.findall(r'\.(?:long|int|double|words)\("([a-z]+\.[a-z_]+)"', source))
        if app == "watch":
            # Each Mic setting's bars are read by one loop over the settings (TalkTuning).
            bars = ("begin", "keep", "min_begin", "min_keep", "gain")
            read |= {f"mic.{m}.{b}" for m in ("low", "medium", "high") for b in bars}
        assert set(values) == read, app


def test_the_phones_speech_model_comes_from_the_box_checked(
    client: TestClient, phones: FakeOwnerDeviceRepo, tmp_path: Any
) -> None:
    from jbrain import phone_models
    from jbrain.storage import FsBlobStore

    good = {"a.onnx": b"weights", "tokens.txt": b"t"}
    bundle = phone_models.Bundle(
        "parakeet",
        "https://models.example/",
        tuple(
            phone_models.ModelFile(n, hashlib.sha256(b).hexdigest(), len(b))
            for n, b in good.items()
        ),
    )
    served = dict(good)
    asked: list[str] = []

    async def get(url: str) -> Any:
        asked.append(url)
        yield served[url.rsplit("/", 1)[1]]

    client.app.state.blob_store = FsBlobStore(tmp_path / "blobs")  # type: ignore[attr-defined]
    client.app.state.phone_model_fetches = phone_models.Fetches(get=get)  # type: ignore[attr-defined]
    phone_models.BUNDLES["parakeet"] = bundle
    try:
        phones.add(PHONE)
        # Only an enrolled phone may ask: above all the fetch, which reaches out and fills disk.
        assert client.get("/api/owner-devices/models/parakeet").status_code == 403
        assert client.post("/api/owner-devices/models/parakeet/fetch").status_code == 403
        assert client.get("/api/owner-devices/models/parakeet/a.onnx").status_code == 403
        assert asked == []
        assert client.get("/api/owner-devices/models/nope", headers=_site(PHONE)).status_code == 404
        got = client.get("/api/owner-devices/models/parakeet", headers=_site(PHONE)).json()
        assert got["ready"] is False and got["size"] == 8
        path = "/api/owner-devices/models/parakeet/a.onnx"
        assert client.get(path, headers=_site(PHONE)).status_code == 404

        # A file that isn't the pinned one is thrown away, never handed out.
        served["a.onnx"] = b"tampered"
        client.post("/api/owner-devices/models/parakeet/fetch", headers=_site(PHONE))
        for _ in range(50):
            got = client.get("/api/owner-devices/models/parakeet", headers=_site(PHONE)).json()
            if not got["fetching"]:
                break
        assert got["ready"] is False and got["failed"] == "Mismatch"
        assert client.get(path, headers=_site(PHONE)).status_code == 404

        served["a.onnx"] = good["a.onnx"]
        client.post("/api/owner-devices/models/parakeet/fetch", headers=_site(PHONE))
        for _ in range(50):
            got = client.get("/api/owner-devices/models/parakeet", headers=_site(PHONE)).json()
            if got["ready"]:
                break
        assert got["ready"] is True and got["failed"] is None
        assert client.get(path, headers=_site(PHONE)).content == b"weights"
        unpinned = "/api/owner-devices/models/parakeet/other.onnx"
        assert client.get(unpinned, headers=_site(PHONE)).status_code == 404
        # Held already: asking again fetches nothing.
        before = len(asked)
        client.post("/api/owner-devices/models/parakeet/fetch", headers=_site(PHONE))
        assert len(asked) == before
        assert all(u.startswith("https://models.example/") for u in asked)
    finally:
        phone_models.BUNDLES["parakeet"] = phone_models.PARAKEET
