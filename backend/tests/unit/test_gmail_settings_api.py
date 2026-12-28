"""The /api/settings/gmail surface — owner-only credential entry + a connection test,
with Gmail's HTTP faked (no network). Secrets are stored but never echoed back."""

import asyncio
from collections.abc import Iterator
from typing import Any, cast

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jbrain.api import gmail_settings
from jbrain.auth import service as auth_service
from jbrain.config import Settings
from jbrain.gmail import GmailClientProvider, GmailError
from jbrain.main import create_app
from tests.unit.fakes import FakeAuthRepo, FakeSettingsStore


def _settings(**kw: Any) -> Settings:
    kw.setdefault("secure_cookies", False)
    kw.setdefault("database_url", "postgresql+asyncpg://nobody@localhost:1/none")
    return Settings(**kw)


def _gmail_transport() -> httpx.MockTransport:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.host == "oauth2.googleapis.com":
            # Covers both grants: access_token for the refresh flow (test endpoint),
            # refresh_token for the authorization-code exchange (Connect callback).
            return httpx.Response(
                200,
                json={"access_token": "tok", "expires_in": 3600, "refresh_token": "rt-from-google"},
            )
        return httpx.Response(
            200,
            json={"labels": [{"id": "INBOX", "name": "INBOX"}, {"id": "L1", "name": "Finance"}]},
        )

    return httpx.MockTransport(handle)


@pytest.fixture
def client() -> Iterator[tuple[TestClient, FastAPI, FakeSettingsStore]]:
    app = create_app(_settings(public_base_url="https://box.example"))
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
        app.state.gmail_provider = GmailClientProvider(
            store,
            _settings(),
            base_url="https://gmail.googleapis.com/gmail/v1",
            token_url="https://oauth2.googleapis.com/token",
            transport=_gmail_transport(),
        )
        yield test_client, app, store


def test_requires_auth() -> None:
    app = create_app(_settings())
    with TestClient(app) as anon:
        app.state.auth_repo = FakeAuthRepo()
        assert anon.get("/api/settings/gmail").status_code == 401


def test_starts_disconnected(client: tuple[TestClient, FastAPI, FakeSettingsStore]) -> None:
    test_client, _, _ = client
    assert test_client.get("/api/settings/gmail").json() == {
        "client_id_set": False,
        "client_secret_set": False,
        "refresh_token_set": False,
        "connected": False,
        "client_id": "",
        "redirect_uri": "https://box.example/api/settings/gmail/callback",
    }


def test_put_sets_the_client_and_never_echoes_the_secret(
    client: tuple[TestClient, FastAPI, FakeSettingsStore],
) -> None:
    test_client, _, store = client
    body = test_client.put(
        "/api/settings/gmail", json={"client_id": "cid", "client_secret": "zzsecretval"}
    ).json()
    assert body == {
        "client_id_set": True,
        "client_secret_set": True,
        "refresh_token_set": False,
        "connected": False,  # only Connect mints the token
        "client_id": "cid",  # client_id is public, echoed back for verification
        "redirect_uri": "https://box.example/api/settings/gmail/callback",
    }
    # Stored, so the provider picks it up live...
    assert store.values["gmail_client_secret"] == "zzsecretval"
    # ...but the secret is never echoed back (a distinctive value that can't collide with
    # field names like client_secret_set).
    assert "zzsecretval" not in test_client.get("/api/settings/gmail").text


def test_a_pasted_refresh_token_is_refused(
    client: tuple[TestClient, FastAPI, FakeSettingsStore],
) -> None:
    """The paste field went in settings sweep W3: Connect is the only way in."""
    test_client, _, store = client
    resp = test_client.put("/api/settings/gmail", json={"refresh_token": "rt"})
    assert resp.status_code == 422
    assert "gmail_refresh_token" not in store.values


def test_put_is_partial_and_does_not_wipe(
    client: tuple[TestClient, FastAPI, FakeSettingsStore],
) -> None:
    test_client, _, store = client
    test_client.put("/api/settings/gmail", json={"client_id": "cid", "client_secret": "sec"})
    test_client.put("/api/settings/gmail", json={"client_secret": "sec2"})  # only the secret
    assert store.values["gmail_client_id"] == "cid"  # untouched
    assert store.values["gmail_client_secret"] == "sec2"


def test_test_endpoint_reports_connection(
    client: tuple[TestClient, FastAPI, FakeSettingsStore],
) -> None:
    test_client, _, store = client
    assert test_client.post("/api/settings/gmail/test").json()["ok"] is False  # not connected yet
    store.values["gmail_refresh_token"] = "rt"  # as Connect's callback stores it
    out = test_client.post("/api/settings/gmail/test").json()
    assert out["ok"] is True
    assert "labels" in out["detail"]


def _save_creds(test_client: TestClient) -> None:
    test_client.put(
        "/api/settings/gmail",
        json={"client_id": "cid.apps.googleusercontent.com", "client_secret": "sec"},
    )


def test_connect_redirects_to_google_consent(
    client: tuple[TestClient, FastAPI, FakeSettingsStore],
) -> None:
    test_client, _, store = client
    _save_creds(test_client)
    resp = test_client.get("/api/settings/gmail/connect", follow_redirects=False)
    assert resp.status_code in (302, 307)
    loc = resp.headers["location"]
    assert loc.startswith("https://accounts.google.com/o/oauth2/v2/auth?")
    assert "client_id=cid.apps.googleusercontent.com" in loc
    assert "redirect_uri=https%3A%2F%2Fbox.example%2Fapi%2Fsettings%2Fgmail%2Fcallback" in loc
    assert "access_type=offline" in loc and "prompt=consent" in loc
    # A single-use state, stamped with when it was made, was stashed for the callback.
    stashed = _stashed(store)
    assert stashed["state"] and isinstance(stashed["at"], float)
    assert f"state={stashed['state']}" in loc


def test_connect_requires_saved_credentials(
    client: tuple[TestClient, FastAPI, FakeSettingsStore],
) -> None:
    test_client, _, _ = client
    assert test_client.get("/api/settings/gmail/connect", follow_redirects=False).status_code == 400


def _stashed(store: FakeSettingsStore) -> dict[str, Any]:
    return cast(dict[str, Any], store.values["gmail_oauth_state"])


def _start_connect(test_client: TestClient, store: FakeSettingsStore) -> str:
    _save_creds(test_client)
    test_client.get("/api/settings/gmail/connect", follow_redirects=False)
    return str(_stashed(store)["state"])


def test_callback_exchanges_code_and_stores_token(
    client: tuple[TestClient, FastAPI, FakeSettingsStore],
) -> None:
    test_client, _, store = client
    state = _start_connect(test_client, store)
    resp = test_client.get(f"/api/settings/gmail/callback?code=auth-code&state={state}")
    assert resp.status_code == 200
    assert "Gmail is connected." in resp.text
    assert resp.headers["cache-control"] == "no-store"
    assert store.values["gmail_refresh_token"] == "rt-from-google"  # minted via the code exchange
    assert store.values["gmail_oauth_state"] == ""  # single-use state cleared


def test_callback_needs_no_session(
    client: tuple[TestClient, FastAPI, FakeSettingsStore],
) -> None:
    """Google lands it on the public host, where the owner has no browser session any more,
    and from the app in the phone's own browser, which never had one: the state alone is it."""
    test_client, _, store = client
    state = _start_connect(test_client, store)
    test_client.cookies.clear()
    resp = test_client.get(f"/api/settings/gmail/callback?code=auth-code&state={state}")
    assert resp.status_code == 200
    assert store.values["gmail_refresh_token"] == "rt-from-google"


def test_a_spent_state_opens_nothing(
    client: tuple[TestClient, FastAPI, FakeSettingsStore],
) -> None:
    test_client, _, store = client
    state = _start_connect(test_client, store)
    test_client.get(f"/api/settings/gmail/callback?code=auth-code&state={state}")
    store.values.pop("gmail_refresh_token")
    again = test_client.get(f"/api/settings/gmail/callback?code=auth-code&state={state}")
    assert again.status_code == 400
    assert "gmail_refresh_token" not in store.values


def test_a_stale_state_opens_nothing(
    client: tuple[TestClient, FastAPI, FakeSettingsStore],
) -> None:
    test_client, _, store = client
    state = _start_connect(test_client, store)
    _stashed(store)["at"] -= gmail_settings.STATE_TTL_S + 1
    resp = test_client.get(f"/api/settings/gmail/callback?code=auth-code&state={state}")
    assert resp.status_code == 400
    assert "gmail_refresh_token" not in store.values


def test_the_flow_is_pkce_bound(
    client: tuple[TestClient, FastAPI, FakeSettingsStore],
) -> None:
    """The edge carries the callback and sees its state; the verifier never leaves the box, so
    a code the edge got from its own consent can't be swapped in."""
    test_client, app, store = client
    _save_creds(test_client)
    loc = test_client.get("/api/settings/gmail/connect", follow_redirects=False).headers["location"]
    stashed = _stashed(store)
    query = dict(httpx.QueryParams(httpx.URL(loc).query))
    assert query["code_challenge_method"] == "S256"
    assert query["code_challenge"] == gmail_settings._challenge(stashed["verifier"])
    assert stashed["verifier"] not in loc
    sent: list[tuple[str, str, str]] = []

    async def exchange(code: str, uri: str, verifier: str) -> str:
        sent.append((code, uri, verifier))
        return "rt"

    app.state.gmail_provider.exchange_code = exchange
    test_client.get(f"/api/settings/gmail/callback?code=c&state={stashed['state']}")
    assert sent == [("c", "https://box.example/api/settings/gmail/callback", stashed["verifier"])]


def test_a_state_with_no_verifier_opens_nothing(
    client: tuple[TestClient, FastAPI, FakeSettingsStore],
) -> None:
    test_client, _, store = client
    state = _start_connect(test_client, store)
    del _stashed(store)["verifier"]
    resp = test_client.get(f"/api/settings/gmail/callback?code=auth-code&state={state}")
    assert resp.status_code == 400
    assert "gmail_refresh_token" not in store.values


def test_a_bare_string_state_from_an_older_box_opens_nothing(
    client: tuple[TestClient, FastAPI, FakeSettingsStore],
) -> None:
    test_client, _, store = client
    _save_creds(test_client)
    store.values["gmail_oauth_state"] = "legacy"
    resp = test_client.get("/api/settings/gmail/callback?code=auth-code&state=legacy")
    assert resp.status_code == 400
    assert "gmail_refresh_token" not in store.values


@pytest.mark.parametrize("bad", ["forged", "f%C3%B6rged", ""])
def test_a_wrong_state_stores_nothing_and_spends_nothing(
    client: tuple[TestClient, FastAPI, FakeSettingsStore], bad: str
) -> None:
    """Anyone can reach the route, so a wrong state must not end the owner's connect."""
    test_client, _, store = client
    state = _start_connect(test_client, store)
    resp = test_client.get(f"/api/settings/gmail/callback?code=auth-code&state={bad}")
    assert resp.status_code == 400
    assert "Couldn't connect to Gmail." in resp.text
    assert "gmail_refresh_token" not in store.values
    assert _stashed(store)["state"] == state


def test_googles_error_spends_the_state_and_stores_nothing(
    client: tuple[TestClient, FastAPI, FakeSettingsStore],
) -> None:
    test_client, _, store = client
    state = _start_connect(test_client, store)
    resp = test_client.get(f"/api/settings/gmail/callback?error=access_denied&state={state}")
    assert resp.status_code == 400
    assert store.values["gmail_oauth_state"] == ""
    assert "gmail_refresh_token" not in store.values


def test_a_failed_exchange_says_so(
    client: tuple[TestClient, FastAPI, FakeSettingsStore], monkeypatch: pytest.MonkeyPatch
) -> None:
    test_client, app, store = client
    state = _start_connect(test_client, store)

    async def refuse(_code: str, _uri: str, _verifier: str) -> str:
        raise GmailError("invalid_grant")

    monkeypatch.setattr(app.state.gmail_provider, "exchange_code", refuse)
    resp = test_client.get(f"/api/settings/gmail/callback?code=auth-code&state={state}")
    assert resp.status_code == 400
    assert "gmail_refresh_token" not in store.values


def test_the_outcome_links_back_to_the_home_address_only() -> None:
    home = gmail_settings._outcome_page(True, _settings(lan_addr="https://jbrain.local"))
    assert 'href="https://jbrain.local/settings?gmail=connected"' in bytes(home.body).decode()
    plain = gmail_settings._outcome_page(False, _settings(lan_addr="http://evil"))
    assert "href" not in bytes(plain.body).decode()


def test_connect_derives_redirect_uri_from_request_without_public_base() -> None:
    """No public_base_url set: the redirect_uri is derived from the host the browser
    hit, so a tunneled box works after a plain redeploy (no env editing)."""
    app = create_app(_settings())  # public_base_url left empty
    with TestClient(app) as test_client:
        app.state.auth_repo = FakeAuthRepo()
        key = asyncio.run(auth_service.rotate_owner_key(app.state.auth_repo))
        test_client.post("/api/auth/session", json={"owner_key": key, "device_label": "t"})
        store = FakeSettingsStore()
        app.state.settings_store = store
        app.state.gmail_provider = GmailClientProvider(
            store,
            _settings(),
            base_url="https://gmail.googleapis.com/gmail/v1",
            token_url="https://oauth2.googleapis.com/token",
            transport=_gmail_transport(),
        )
        test_client.put("/api/settings/gmail", json={"client_id": "cid", "client_secret": "sec"})
        resp = test_client.get("/api/settings/gmail/connect", follow_redirects=False)
        assert resp.status_code in (302, 307)
        # Derived from the request host (TestClient → testserver) since no public base.
        assert (
            "redirect_uri=http%3A%2F%2Ftestserver%2Fapi%2Fsettings%2Fgmail%2Fcallback"
            in resp.headers["location"]
        )


def test_redirect_uri_defaults_to_https_for_a_public_host() -> None:
    """No public_base_url: a request from a public hostname derives an https redirect_uri
    even when the tunnel drops x-forwarded-proto OR forwards it as plain http (the origin
    hop is http) — Google rejects non-https, so a tunneled box connects after a plain
    update, no env edit. Loopback/test hosts still honor the raw scheme (covered above)."""
    app = create_app(_settings())  # public_base_url left empty
    with TestClient(app) as test_client:
        app.state.auth_repo = FakeAuthRepo()
        key = asyncio.run(auth_service.rotate_owner_key(app.state.auth_repo))
        test_client.post("/api/auth/session", json={"owner_key": key, "device_label": "t"})
        store = FakeSettingsStore()
        app.state.settings_store = store
        app.state.gmail_provider = GmailClientProvider(
            store,
            _settings(),
            base_url="https://gmail.googleapis.com/gmail/v1",
            token_url="https://oauth2.googleapis.com/token",
            transport=_gmail_transport(),
        )
        want = "https://hopkinsbrain.com/api/settings/gmail/callback"
        # No proto header at all (the tunnel dropped it)...
        no_proto = test_client.get("/api/settings/gmail", headers={"host": "hopkinsbrain.com"})
        assert no_proto.json()["redirect_uri"] == want
        # ...and a literal x-forwarded-proto: http (the origin hop) is overridden too.
        http_proto = test_client.get(
            "/api/settings/gmail",
            headers={"host": "hopkinsbrain.com", "x-forwarded-proto": "http"},
        )
        assert http_proto.json()["redirect_uri"] == want


def test_put_normalizes_a_url_ified_client_id(
    client: tuple[TestClient, FastAPI, FakeSettingsStore],
) -> None:
    """Mobile keyboards sometimes paste a client_id as http://…/. Store the bare id so
    Google doesn't reject it as invalid_client."""
    test_client, _, store = client
    test_client.put(
        "/api/settings/gmail",
        json={"client_id": "http://460754514015-abc.apps.googleusercontent.com/"},
    )
    assert store.values["gmail_client_id"] == "460754514015-abc.apps.googleusercontent.com"


def test_the_owners_public_url_wins_over_the_env(
    client: tuple[TestClient, FastAPI, FakeSettingsStore],
) -> None:
    # Set in Server settings → Network (OWNER_TUNNEL_PLAN wave A5c), it replaces the host step.
    test_client, _, store = client
    store.values["public_base_url"] = "https://brain.example.net"
    redirect = test_client.get("/api/settings/gmail").json()["redirect_uri"]
    assert redirect == "https://brain.example.net/api/settings/gmail/callback"
    _save_creds(test_client)
    loc = test_client.get("/api/settings/gmail/connect", follow_redirects=False).headers["location"]
    assert "redirect_uri=https%3A%2F%2Fbrain.example.net%2Fapi%2Fsettings%2Fgmail%2Fcallback" in loc


@pytest.mark.parametrize("host", ["jbrain.local", "owner.jbrain.home.arpa", "192.168.1.5"])
def test_connect_from_a_home_host_with_no_public_address_says_to_set_one(host: str) -> None:
    app = create_app(_settings())
    with TestClient(app, base_url=f"https://{host}") as test_client:
        app.state.auth_repo = FakeAuthRepo()
        key = asyncio.run(auth_service.rotate_owner_key(app.state.auth_repo))
        test_client.post("/api/auth/session", json={"owner_key": key, "device_label": "t"})
        store = FakeSettingsStore()
        app.state.settings_store = store
        app.state.gmail_provider = GmailClientProvider(
            store,
            _settings(),
            base_url="https://gmail.googleapis.com/gmail/v1",
            token_url="https://oauth2.googleapis.com/token",
            transport=_gmail_transport(),
        )
        test_client.put("/api/settings/gmail", json={"client_id": "cid", "client_secret": "sec"})
        resp = test_client.get("/api/settings/gmail/connect", follow_redirects=False)
        assert resp.status_code == 400
        assert "public address" in resp.json()["detail"]
        assert "gmail_oauth_state" not in store.values


def test_the_installers_domain_is_the_redirect_when_no_public_address_is_set() -> None:
    """Connect runs from home now, so the domain the box was installed under, which is where a
    connect from the public site used to come back to, is the redirect, not the request's host."""
    app = create_app(_settings(public_domain="brain.example.org"))
    with TestClient(app, base_url="https://jbrain.local") as test_client:
        app.state.auth_repo = FakeAuthRepo()
        key = asyncio.run(auth_service.rotate_owner_key(app.state.auth_repo))
        test_client.post("/api/auth/session", json={"owner_key": key, "device_label": "t"})
        store = FakeSettingsStore()
        app.state.settings_store = store
        app.state.gmail_provider = GmailClientProvider(
            store,
            _settings(),
            base_url="https://gmail.googleapis.com/gmail/v1",
            token_url="https://oauth2.googleapis.com/token",
            transport=_gmail_transport(),
        )
        redirect = test_client.get("/api/settings/gmail").json()["redirect_uri"]
        assert redirect == "https://brain.example.org/api/settings/gmail/callback"
