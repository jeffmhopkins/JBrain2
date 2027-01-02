"""Owner sign-in from the internet is retired (OWNER_TUNNEL_PLAN.md wave F): the owner key is
taken only from home, a browser's owner session is refused through Cloudflare, and the phone's
bound session and every no-sign-in share link still work from anywhere."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute, APIWebSocketRoute
from fastapi.testclient import TestClient
from starlette.requests import Request

from jbrain.api import client_ip, deps
from jbrain.auth import keys
from jbrain.auth import service as auth_service
from jbrain.config import Settings
from jbrain.main import create_app
from jbrain.settings_store import OWNER_ENROLL_SUBNET_KEY
from tests.unit.fakes import FakeAuthRepo, FakeSettingsStore

_DB = "postgresql+asyncpg://nobody@localhost:1/none"
PROXY = "172.18.0.3"
TUNNEL = "172.18.0.9"
HOME = "192.168.1.20"

PUBLIC = {"X-JBrain-Ingress": "public", "X-Real-IP": TUNNEL, "Cf-Connecting-IP": "198.51.100.4"}
LAN = {"X-JBrain-Ingress": "lan", "X-Real-IP": HOME}


def _conn(peer: str | None, **headers: str) -> Request:
    scope: dict[str, Any] = {
        "type": "http",
        "method": "GET",
        "path": "/",
        "headers": [(k.replace("_", "-").lower().encode(), v.encode()) for k, v in headers.items()],
        "client": (peer, 40000) if peer else None,
    }
    return Request(scope)


class TestFromInternet:
    @pytest.fixture(autouse=True)
    def _pin(self) -> Iterator[None]:
        with client_ip.pinned(proxy=(PROXY,), tunnel=(TUNNEL,)):
            yield

    def test_the_public_site_is_the_internet(self) -> None:
        assert client_ip.from_internet(_conn(PROXY, x_jbrain_ingress="public", x_real_ip=HOME))

    def test_the_tunnel_aimed_at_the_lan_site_is_the_internet(self) -> None:
        """A stolen tunnel token can point the connector at any site: the hop before Caddy
        gives it away, whatever site it names."""
        assert client_ip.from_internet(_conn(PROXY, x_jbrain_ingress="lan", x_real_ip=TUNNEL))

    def test_the_connector_aimed_straight_at_the_api_is_the_internet(self) -> None:
        assert client_ip.from_internet(_conn(TUNNEL))

    def test_cloudflares_header_is_the_internet_on_any_site(self) -> None:
        conn = _conn(PROXY, x_jbrain_ingress="lan", x_real_ip=HOME, cf_connecting_ip="1.2.3.4")
        assert client_ip.from_internet(conn)

    def test_the_lan_site_from_home_is_not(self) -> None:
        assert not client_ip.from_internet(_conn(PROXY, x_jbrain_ingress="lan", x_real_ip=HOME))

    def test_the_owner_site_is_not(self) -> None:
        conn = _conn(PROXY, x_jbrain_ingress="owner-tunnel", x_real_ip="172.18.0.4")
        assert not client_ip.from_internet(conn)

    def test_any_other_container_is_the_internet(self) -> None:
        """Only Caddy fronts the api, so another peer is a container: the connector aimed
        straight at the api, whatever its address, or a sandbox."""
        assert client_ip.from_internet(_conn("172.30.0.5"))
        assert not client_ip.through_caddy(_conn("172.30.0.5"))
        assert not client_ip.through_caddy(_conn(None))
        assert client_ip.from_internet(_conn(None))

    def test_with_the_boxs_networks_unreadable_the_lan_site_is_the_internet(self) -> None:
        with client_ip.pinned(proxy=(PROXY,), tunnel=(TUNNEL,), networks=()):
            assert client_ip.from_internet(_conn(PROXY, x_jbrain_ingress="lan", x_real_ip=HOME))

    def test_an_ipv6_address_on_the_lan_site_is_the_internet(self) -> None:
        """The LAN ports are IPv4 only and the box reads only its IPv4 container networks, so
        an IPv6 address there can't be told from a container's."""
        assert client_ip.from_internet(_conn(PROXY, x_jbrain_ingress="lan", x_real_ip="fd00::5"))

    def test_ipv4_mapped_addresses_read_as_ipv4(self) -> None:
        assert client_ip.through_caddy(_conn(f"::ffff:{PROXY}"))
        assert not client_ip.from_internet(
            _conn(PROXY, x_jbrain_ingress="lan", x_real_ip=f"::ffff:{HOME}")
        )
        assert client_ip.in_process(_conn("::ffff:127.0.0.1"))

    def test_an_address_both_lookups_name_is_not_caddy(self) -> None:
        """A recreated proxy's old address handed to the connector before the next refresh."""
        with client_ip.pinned(proxy=(PROXY,), tunnel=(PROXY,)):
            assert not client_ip.through_caddy(_conn(PROXY))
            assert client_ip.from_internet(_conn(PROXY, x_jbrain_ingress="lan", x_real_ip=HOME))

    def test_a_caller_inside_the_api_is_not(self) -> None:
        assert not client_ip.from_internet(_conn("127.0.0.1"))
        assert not client_ip.from_internet(_conn("testclient"))

    def test_caddy_naming_no_site_is_not(self) -> None:
        """Every Caddy site that reaches the api stamps its name, and anything the tunnel
        delivered is caught by the hop before Caddy, so this is Caddy's own request."""
        assert not client_ip.from_internet(_conn(PROXY, x_real_ip="172.18.0.20"))
        assert client_ip.from_internet(_conn(PROXY, x_real_ip=TUNNEL))

    def test_the_lan_site_relayed_from_a_container_address_is_the_internet(self) -> None:
        """The connector aimed at the LAN site before its address is learned, or docker's
        gateway relaying a connection: either way, not certainly home."""
        for relayed in ("172.18.0.1", "172.18.0.77", "not-an-ip"):
            assert client_ip.from_internet(
                _conn(PROXY, x_jbrain_ingress="lan", x_real_ip=relayed)
            ), relayed


class TestTheConnectorsAddressNotYetLearned:
    """Right after cloudflared is recreated, or when a lookup fails, the box does not know its
    address. Nothing that depends on recognizing it may then let a request in."""

    @pytest.fixture(autouse=True)
    def _pin(self) -> Iterator[None]:
        with client_ip.pinned(proxy=(PROXY,), tunnel=()):
            yield

    def test_aimed_straight_at_the_api(self) -> None:
        assert client_ip.from_internet(_conn("172.18.0.42"))

    def test_aimed_at_the_lan_site(self) -> None:
        assert client_ip.from_internet(
            _conn(PROXY, x_jbrain_ingress="lan", x_real_ip="172.18.0.42")
        )

    def test_a_home_browser_still_counts_as_home(self) -> None:
        assert not client_ip.from_internet(_conn(PROXY, x_jbrain_ingress="lan", x_real_ip=HOME))


def test_the_proxys_address_not_yet_learned_refuses_the_key() -> None:
    """Every request then looks like some other container's, and is refused, even from home."""
    app = create_app(Settings(secure_cookies=False, database_url=_DB))
    with client_ip.pinned(proxy=(), tunnel=()), TestClient(app, client=(PROXY, 1)) as c:
        app.state.auth_repo = FakeAuthRepo()
        app.state.settings_store = FakeSettingsStore()
        key = asyncio.run(auth_service.rotate_owner_key(app.state.auth_repo))
        resp = c.post("/api/auth/session", json={"owner_key": key}, headers=LAN)
        assert resp.status_code == 403
        assert c.get("/api/auth/sign-in-here", headers=LAN).json()["allowed"] is False


@pytest.mark.parametrize("peer", ["127.0.0.1", "testclient"])
def test_the_key_works_from_inside_the_api(peer: str) -> None:
    """In process, as the tests and the box's own tools sign in; no network reaches it."""
    app = create_app(Settings(secure_cookies=False, database_url=_DB))
    with client_ip.pinned(proxy=(PROXY,)), TestClient(app, client=(peer, 1)) as c:
        app.state.auth_repo = FakeAuthRepo()
        app.state.settings_store = FakeSettingsStore()
        key = asyncio.run(auth_service.rotate_owner_key(app.state.auth_repo))
        assert c.post("/api/auth/session", json={"owner_key": key}).status_code == 204


def test_another_container_cannot_use_the_key() -> None:
    app = create_app(Settings(secure_cookies=False, database_url=_DB))
    with client_ip.pinned(proxy=(PROXY,)), TestClient(app, client=("172.18.0.42", 1)) as c:
        app.state.auth_repo = FakeAuthRepo()
        app.state.settings_store = FakeSettingsStore()
        key = asyncio.run(auth_service.rotate_owner_key(app.state.auth_repo))
        assert c.post("/api/auth/session", json={"owner_key": key}).status_code == 403


def test_a_wrong_key_at_home_is_still_wrong(box: _Box) -> None:
    assert _login(box, LAN, key="jb1-AAAA").status_code == 401


# --- the session lookup ---------------------------------------------------------------------


def _owner_session(repo: FakeAuthRepo) -> str:
    key = asyncio.run(auth_service.rotate_owner_key(repo))
    return asyncio.run(auth_service.login(repo, key, "browser"))


def test_a_browser_owner_session_is_refused_from_the_internet() -> None:
    repo = FakeAuthRepo()
    token = _owner_session(repo)
    assert asyncio.run(auth_service.authenticate(repo, token, device=None, internet=True)) is None
    home = asyncio.run(auth_service.authenticate(repo, token, device=None, internet=False))
    assert home is not None and home.kind == "owner"


def test_the_phones_bound_session_works_from_anywhere() -> None:
    repo = FakeAuthRepo()
    asyncio.run(auth_service.rotate_owner_key(repo))
    repo.device_keys["phone-1"] = "a" * 64
    token = asyncio.run(auth_service.mint_device_owner_session(repo, "phone-1", "phone: Pixel"))
    assert token is not None
    found = asyncio.run(auth_service.authenticate(repo, token, device="a" * 64, internet=True))
    assert found is not None and found.kind == "owner"


def test_an_intake_link_session_still_works_from_the_internet() -> None:
    """A guided-intake link is handed to someone outside the house; its cookie is not the
    owner's and Cloudflare seeing it gives away nothing of the owner's."""
    repo = FakeAuthRepo()
    asyncio.run(repo.create_principal("intake_link", keys.hash_key("link"), "a link"))
    principal_id = repo.principals[-1].id
    token = keys.generate_session_token()
    asyncio.run(repo.create_session(principal_id, keys.hash_token(token), "intake"))
    found = asyncio.run(auth_service.authenticate(repo, token, device=None, internet=True))
    assert found is not None and found.kind == "intake_link"


# --- the routes, as Caddy hands them over ---------------------------------------------------


@dataclass
class _Box:
    client: TestClient
    repo: FakeAuthRepo
    store: FakeSettingsStore
    key: str


@pytest.fixture
def box() -> Iterator[_Box]:
    app = create_app(Settings(secure_cookies=False, database_url=_DB))
    with (
        client_ip.pinned(proxy=(PROXY,), tunnel=(TUNNEL,)),
        TestClient(app, client=(PROXY, 1)) as c,
    ):
        app.state.auth_repo = FakeAuthRepo()
        app.state.settings_store = FakeSettingsStore()
        key = asyncio.run(auth_service.rotate_owner_key(app.state.auth_repo))
        yield _Box(c, app.state.auth_repo, app.state.settings_store, key)


def _login(box: _Box, headers: dict[str, str], key: str | None = None) -> Any:
    body = {"owner_key": key or box.key, "device_label": "laptop"}
    return box.client.post("/api/auth/session", json=body, headers=headers)


def test_the_owner_key_is_taken_at_home(box: _Box) -> None:
    assert _login(box, LAN).status_code == 204
    assert box.client.get("/api/auth/me", headers=LAN).json()["kind"] == "owner"


def test_the_owner_key_is_refused_on_the_public_site(box: _Box) -> None:
    resp = _login(box, PUBLIC)
    assert resp.status_code == 403
    assert "only on the home network" in resp.json()["detail"]
    assert "198.51.100.4" in resp.json()["detail"]
    assert not box.repo.sessions


def test_a_wrong_key_from_the_internet_learns_nothing(box: _Box) -> None:
    """Refused before the key is read: the internet cannot tell a right guess from a wrong."""
    assert _login(box, PUBLIC, key="jb1-AAAA").status_code == 403


@pytest.mark.parametrize(
    "headers",
    [
        # The LAN site reached by a router forwarding 443 from the internet: a public address
        # (not a documentation range, which Python counts as private).
        {"X-JBrain-Ingress": "lan", "X-Real-IP": "8.8.8.8"},
        # The tunnel aimed at the LAN site.
        {"X-JBrain-Ingress": "lan", "X-Real-IP": TUNNEL},
        # docker's gateway, which hides where a relayed connection began.
        {"X-JBrain-Ingress": "lan", "X-Real-IP": "172.18.0.1"},
        # A site that names no ingress.
        {"X-Real-IP": HOME},
    ],
)
def test_the_owner_key_is_refused_from_anything_not_certainly_home(
    box: _Box, headers: dict[str, str]
) -> None:
    assert _login(box, headers).status_code == 403


def test_the_home_subnet_narrows_it(box: _Box) -> None:
    box.store.values[OWNER_ENROLL_SUBNET_KEY] = "10.0.0.0/24"
    assert _login(box, LAN).status_code == 403
    box.store.values[OWNER_ENROLL_SUBNET_KEY] = "192.168.1.0/24"
    assert _login(box, LAN).status_code == 204


def test_a_session_made_at_home_is_refused_on_the_public_site(box: _Box) -> None:
    """A laptop signed in at home that then reaches the public host (or a cookie lifted from
    one) is signed out there, on every owner route."""
    assert _login(box, LAN).status_code == 204
    assert box.client.get("/api/auth/me", headers=LAN).status_code == 200
    assert box.client.get("/api/auth/me", headers=PUBLIC).status_code == 401


def test_the_sign_in_page_asks_where_it_is(box: _Box) -> None:
    home = box.client.get("/api/auth/sign-in-here", headers=LAN).json()
    assert home == {"allowed": True, "seen": HOME}
    away = box.client.get("/api/auth/sign-in-here", headers=PUBLIC).json()
    assert away == {"allowed": False, "seen": "198.51.100.4"}


def test_signing_out_still_works_from_the_public_site(box: _Box) -> None:
    assert _login(box, LAN).status_code == 204
    assert box.client.delete("/api/auth/session", headers=PUBLIC).status_code == 204
    assert all(s.revoked for s in box.repo.sessions)


# --- share links open for anyone on the internet --------------------------------------------

#: Every kind of no-sign-in link the box hands out (owner, 2026-12-28: "share links and all that
#: need to be able to egress through people on the internet"). The card stacks' showcase page
#: is a JShare site (`cards/page.py`), so `/s/{slug}` carries it.
SHARE_ROUTES = {
    ("GET", "/api/research-share/{token}"),
    ("GET", "/api/research-share/{token}/reports/{report_id}"),
    ("GET", "/api/jlaunch-share/{token}"),
    ("GET", "/api/jlaunch-share/{token}/artifact"),
    ("GET", "/api/mc-share/{token}"),
    ("GET", "/api/mc-share/{token}/map/info"),
    ("GET", "/api/mc-share/{token}/map/tile/{dim}/{zoom}/{tx}/{tz}.png"),
    ("GET", "/api/mc-share/{token}/map/point"),
    ("GET", "/api/mc-share/{token}/map/players"),
    ("GET", "/api/mc-share/{token}/map/structures"),
    ("GET", "/api/mc-share/{token}/timeline"),
    ("GET", "/api/chat-share/{token}"),
    ("GET", "/api/chat-share/{token}/favicon"),
    ("GET", "/api/widget-share/{token}"),
    ("GET", "/api/widget-share/{token}/picture"),
    ("POST", "/api/widget-share/{token}/redraw"),
    ("GET", "/s/{slug}"),
    ("GET", "/s/{slug}/{path:path}"),
    ("POST", "/api/intake/redeem"),
    ("GET", "/api/feed/appointments.ics"),
}

_SESSION_DEPS = {deps.current_principal, deps.owner_only, deps.current_panel_principal}


def _calls(dependant: Dependant) -> Iterator[Any]:
    for sub in dependant.dependencies:
        yield sub.call
        yield from _calls(sub)


def _routes(app: FastAPI) -> dict[tuple[str, str], APIRoute | APIWebSocketRoute]:
    found: dict[tuple[str, str], APIRoute | APIWebSocketRoute] = {}
    for route in app.routes:
        if isinstance(route, APIRoute):
            for method in route.methods:
                found[(method, route.path)] = route
    return found


def test_no_share_link_reads_the_owner_session() -> None:
    """So the owner's browser session going away from the internet cannot touch them: none of
    them is behind the session lookup at all, only its own token."""
    routes = _routes(create_app(Settings(secure_cookies=False, database_url=_DB)))
    missing = SHARE_ROUTES - routes.keys()
    assert not missing, f"share routes gone or renamed: {missing}"
    for key in SHARE_ROUTES:
        reads = _SESSION_DEPS & set(_calls(routes[key].dependant))
        assert not reads, f"{key} reads the session: {reads}"


def test_seat_links_read_no_owner_session() -> None:
    """A game seat's guest (`/api/rpg-seat/*`) is a stranger with a link too."""
    routes = _routes(create_app(Settings(secure_cookies=False, database_url=_DB)))
    seats = [k for k in routes if k[1].startswith("/api/rpg-seat/")]
    assert seats
    for key in seats:
        assert not _SESSION_DEPS & set(_calls(routes[key].dependant)), key


def test_a_share_page_answers_the_internet_without_a_sign_in(box: _Box) -> None:
    """Through the public site, an unknown JShare slug answers as unknown, never "sign in".
    The token routes read the database, so the dependency check above is their proof here."""
    resp = box.client.get("/s/nope", headers=PUBLIC)
    assert resp.status_code not in (401, 403), resp.text[:200]


def test_every_session_lookup_passes_where_the_request_came_from() -> None:
    """A required keyword proves an argument is passed, not that it is the request's own: no
    call site in the api may hard-code it."""
    import re
    from pathlib import Path

    src = Path(__file__).resolve().parents[2] / "src" / "jbrain"
    calls = 0
    for path in src.rglob("*.py"):
        for found in re.finditer(r"\binternet=([^,)\s]+)", path.read_text()):
            calls += 1
            assert found.group(1) in (
                "from_internet(request",
                "from_internet(websocket",
                "self._internet",
                # The minting request's own, kept for the preview's re-check (coder/preview.py).
                "preview.via_internet",
            ), (path, found.group(0))
    assert calls >= 7
