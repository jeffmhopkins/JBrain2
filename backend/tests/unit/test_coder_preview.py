"""The Coder Preview tab's host, sign-in and proxy (CODER_SESSIONS_PLAN §5 C4). A security path:
the preview is sandbox-written JavaScript in the owner's browser, so it is served only on its
own `<slug>-coder` host, only framed (never a top-level page), only with the cookie a one-time
enter token bought, and only while the minting session still signs in and the sandbox runs.
Forwarding drops the owner's credentials and the sandbox's cookies, reports, caching and CSP.
Fakes for the gateway and auth."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from dataclasses import replace
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jbrain.api.deps import owner_only
from jbrain.auth.service import PrincipalInfo
from jbrain.coder import preview
from jbrain.coder.secrets import relay_secret
from tests.unit.test_coder_sessions import GW_IP, KEY, OWNER, FakeRepo, _row, make_deps

SID = "abcdefghijk"
BASE = "box.example"
PWA = "https://box.example"
IFRAME = {"sec-fetch-dest": "iframe", "sec-fetch-mode": "navigate", "sec-fetch-site": "same-site"}
SCRIPT = {"sec-fetch-dest": "script", "sec-fetch-mode": "cors", "sec-fetch-site": "same-origin"}


def _running(**kw: Any) -> Any:
    return replace(_row("running"), gateway_ip=GW_IP, relay_generation=3, **kw)


class Gateway:
    """The gateway's `/preview/<port>/...`: 5173 serves, every other port has nothing."""

    def __init__(self) -> None:
        self.seen: list[httpx.Request] = []
        self.reply: httpx.Response = httpx.Response(
            200, headers={"content-type": "text/html"}, content=b"<h1>dev</h1>"
        )

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        if not request.url.path.startswith("/preview/5173/"):
            return httpx.Response(502, text="nothing listens on that port")
        # A fresh, unread copy each time: the proxy streams the body raw.
        r = self.reply
        return httpx.Response(
            r.status_code, headers=r.headers.multi_items(), stream=httpx.ByteStream(r.content)
        )

    def factory(self, **kw: Any) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=_Streaming(self), **kw)


class _Streaming(httpx.AsyncBaseTransport):
    """MockTransport reads every body before returning it, which a raw stream cannot follow."""

    def __init__(self, gateway: Gateway) -> None:
        self.gateway = gateway

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        await request.aread()
        return self.gateway.handler(request)


class Rig:
    def __init__(self, monkeypatch: pytest.MonkeyPatch, *, base: str = BASE) -> None:
        self.app = FastAPI()
        self.app.include_router(preview.router, prefix="/api")
        self.app.include_router(preview.host_router)
        self.app.state.settings = SimpleNamespace(
            jcode_preview_base_host=base, site_addr=f"http://{BASE}"
        )
        self.app.state.auth_repo = object()
        self.repo = FakeRepo([_running()])
        self.gateway = Gateway()
        self.app.state.coder_deps = replace(
            make_deps(repo=self.repo), gateway_client=self.gateway.factory
        )
        self.app.dependency_overrides[owner_only] = lambda: PrincipalInfo(
            id=OWNER, kind="owner", label="x"
        )
        # Who the minting session signs in as on a re-check (None: signed out).
        self.signed_in: str | None = OWNER
        self.checks: list[tuple[Any, Any]] = []
        self.caddy = True

        async def authenticate(repo: Any, token: Any, **kw: Any) -> PrincipalInfo | None:
            self.checks.append((token, kw["device"]))
            if self.signed_in is None:
                return None
            return PrincipalInfo(id=self.signed_in, kind="owner", label="x")

        monkeypatch.setattr(preview.service, "authenticate", authenticate)
        monkeypatch.setattr(preview, "session_token", lambda conn, s: "owner-token")
        monkeypatch.setattr(preview, "device_key", lambda conn: "phone")
        monkeypatch.setattr(preview, "from_internet", lambda conn: True)
        monkeypatch.setattr(preview.client_ip, "through_caddy", lambda conn: self.caddy)
        self.client = TestClient(self.app, base_url="http://api")

    def turn_on(self, port: int = 5173) -> dict[str, Any]:
        resp = self.client.post(
            f"/api/coder/sessions/{SID}/preview", json={"port": port}, headers={"origin": PWA}
        )
        assert resp.status_code == 200, resp.text
        return resp.json()

    def host_get(
        self, host: str, path: str, headers: dict[str, str] | None = None, **kw: Any
    ) -> httpx.Response:
        slug = host.split("-coder.", 1)[0]
        return self.client.request(
            kw.pop("method", "GET"),
            f"/__coder_preview/{slug}{path}",
            headers={"host": host, "x-jbrain-ingress": "coder-preview", **(headers or {})},
            follow_redirects=False,
            **kw,
        )

    def signed(self) -> tuple[str, str]:
        """On, entered: (host, cookie)."""
        on = self.turn_on()
        url = urlsplit(on["enter_url"])
        resp = self.host_get(url.netloc, f"{url.path}?{url.query}", IFRAME)
        assert resp.status_code == 303, resp.text
        cookie = resp.headers["set-cookie"].split(";", 1)[0].split("=", 1)[1]
        return url.netloc, cookie

    def fetch(self, host: str, cookie: str, path: str = "/", **kw: Any) -> httpx.Response:
        headers = {**SCRIPT, "cookie": f"{preview.COOKIE}={cookie}", **kw.pop("headers", {})}
        return self.host_get(host, path, headers, **kw)


# --- turning it on ---------------------------------------------------------------------------


def test_turning_on_gives_a_fresh_host_under_the_base_and_a_one_time_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = Rig(monkeypatch)
    on = rig.turn_on()
    url = urlsplit(on["enter_url"])
    assert on["on"] is True and on["port"] == 5173
    assert url.scheme == "https" and url.netloc == on["host"]
    assert preview._SLUG_RE.fullmatch(on["host"].removesuffix(f"-coder.{BASE}"))
    assert url.path == f"/{preview.ENTER_PATH}" and parse_qs(url.query)["t"]
    again = rig.turn_on()
    assert again["host"] != on["host"]
    # Only digests of the enter token are kept.
    assert parse_qs(url.query)["t"][0] not in repr(preview.previews_of(rig.app).by_sid)


@pytest.mark.parametrize(
    ("body", "headers", "status"),
    [
        ({"port": 5172}, {"origin": PWA}, 422),
        ({"port": 5200}, {"origin": PWA}, 422),
        ({"port": 5173}, {}, 400),
        ({"port": 5173}, {"origin": "null"}, 400),
        ({"port": 5173}, {"origin": "http://box.example"}, 400),
    ],
)
def test_turning_on_refuses_a_bad_port_or_origin(
    monkeypatch: pytest.MonkeyPatch, body: dict[str, int], headers: dict[str, str], status: int
) -> None:
    rig = Rig(monkeypatch)
    resp = rig.client.post(f"/api/coder/sessions/{SID}/preview", json=body, headers=headers)
    assert resp.status_code == status
    assert preview.previews_of(rig.app).by_sid == {}


def test_turning_on_needs_the_base_host_and_a_running_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = Rig(monkeypatch, base="")
    resp = rig.client.post(
        f"/api/coder/sessions/{SID}/preview", json={"port": 5173}, headers={"origin": PWA}
    )
    assert resp.status_code == 409 and "JCODE_PREVIEW_BASE_HOST" in resp.json()["detail"]
    rig = Rig(monkeypatch)
    rig.app.state.settings.site_addr = BASE  # direct mode renders no wildcard site
    assert preview.base_host(rig.app.state.settings) == ""
    rig = Rig(monkeypatch)
    rig.repo.rows[SID] = replace(_running(), state="stopped")
    resp = rig.client.post(
        f"/api/coder/sessions/{SID}/preview", json={"port": 5173}, headers={"origin": PWA}
    )
    assert resp.status_code == 409
    assert rig.client.get("/api/coder/sessions/zz/preview").status_code == 404
    assert rig.client.get("/api/coder/sessions/zzzzzzzzzzz/preview").status_code == 404


def test_turning_on_needs_a_session_cookie_to_re_check(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = Rig(monkeypatch)
    monkeypatch.setattr(preview, "session_token", lambda conn, s: "")
    resp = rig.client.post(
        f"/api/coder/sessions/{SID}/preview", json={"port": 5173}, headers={"origin": PWA}
    )
    assert resp.status_code == 401


def test_the_state_lists_the_ports_something_serves_on(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = Rig(monkeypatch)
    serve = rig.gateway.handler

    def flaky(request: httpx.Request) -> httpx.Response:
        if request.url.path.startswith("/preview/5199/"):
            rig.gateway.seen.append(request)
            raise httpx.ReadTimeout("slow")
        return serve(request)

    rig.gateway.handler = flaky  # type: ignore[method-assign]
    state = rig.client.get(f"/api/coder/sessions/{SID}/preview").json()
    assert state == {"on": False, "port": None, "available": True, "listening": [5173]}
    probes = rig.gateway.seen
    assert len(probes) == len(preview.PORTS) and {r.method for r in probes} == {"HEAD"}
    assert probes[0].headers["x-coder-relay"] == relay_secret(KEY, SID, 3)
    rig.turn_on()
    assert rig.client.get(f"/api/coder/sessions/{SID}/preview").json()["on"] is True
    assert rig.client.delete(f"/api/coder/sessions/{SID}/preview").json()["on"] is False
    assert preview.previews_of(rig.app).by_sid == {}


# --- signing the frame in ------------------------------------------------------------------


def test_the_enter_token_buys_one_partitioned_host_cookie_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = Rig(monkeypatch)
    on = rig.turn_on()
    url = urlsplit(on["enter_url"])
    target = f"{url.path}?{url.query}"
    assert rig.host_get(url.netloc, f"{url.path}?t=wrong", IFRAME).status_code == 404
    resp = rig.host_get(url.netloc, target, IFRAME)
    assert resp.status_code == 303 and resp.headers["location"] == "/"
    cookie = resp.headers["set-cookie"]
    assert cookie.startswith(f"{preview.COOKIE}=")
    for attr in ("Path=/", "Secure", "HttpOnly", "SameSite=None", "Partitioned"):
        assert attr in cookie
    assert "Domain" not in cookie
    assert resp.headers["clear-site-data"] == '"storage"'
    assert f"frame-ancestors {PWA}" in resp.headers["content-security-policy"]
    assert resp.headers["cache-control"] == "private, no-store"
    # Spent.
    assert rig.host_get(url.netloc, target, IFRAME).status_code == 404


def test_the_enter_token_expires(monkeypatch: pytest.MonkeyPatch) -> None:
    now = [100.0]
    monkeypatch.setattr(preview.time, "monotonic", lambda: now[0])
    rig = Rig(monkeypatch)
    url = urlsplit(rig.turn_on()["enter_url"])
    now[0] += preview.ENTER_TTL_S
    assert rig.host_get(url.netloc, f"{url.path}?{url.query}", IFRAME).status_code == 404


# --- the preview host's gates --------------------------------------------------------------


def test_a_signed_in_frame_reaches_the_dev_server(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = Rig(monkeypatch)
    host, cookie = rig.signed()
    rig.gateway.seen.clear()
    resp = rig.fetch(
        host,
        cookie,
        "/src/main.tsx?v=1",
        headers={
            "origin": f"https://{host}",
            "referer": f"https://{host}/",
            "authorization": "Bearer owner",
            "accept": "*/*",
            "accept-encoding": "gzip, br",
            "cf-connecting-ip": "1.2.3.4",
        },
    )
    assert resp.status_code == 200 and resp.content == b"<h1>dev</h1>"
    (sent,) = rig.gateway.seen
    assert str(sent.url) == f"http://{GW_IP}:8090/preview/5173/src/main.tsx?v=1"
    assert sent.headers["x-coder-relay"] == relay_secret(KEY, SID, 3)
    assert sent.headers["accept-encoding"] == "identity"
    assert sent.headers["origin"] == "http://localhost:5173"
    assert sent.headers["accept"] == "*/*"
    for dropped in ("cookie", "authorization", "referer", "cf-connecting-ip"):
        assert dropped not in sent.headers


@pytest.mark.parametrize(
    "headers",
    [
        {"sec-fetch-dest": "document", "sec-fetch-mode": "navigate"},
        {"sec-fetch-mode": "navigate"},
        {**SCRIPT, "service-worker": "script"},
    ],
)
def test_a_top_level_page_or_a_service_worker_is_404(
    monkeypatch: pytest.MonkeyPatch, headers: dict[str, str]
) -> None:
    rig = Rig(monkeypatch)
    host, cookie = rig.signed()
    rig.gateway.seen.clear()
    resp = rig.host_get(host, "/", {**headers, "cookie": f"{preview.COOKIE}={cookie}"})
    assert resp.status_code == 404 and resp.headers["cache-control"] == "private, no-store"
    assert rig.gateway.seen == []


def test_the_host_the_ingress_and_the_cookie_must_all_match(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = Rig(monkeypatch)
    host, cookie = rig.signed()
    slug = host.split("-coder.")[0]
    rig.gateway.seen.clear()
    assert rig.fetch(host, "wrong").status_code == 404
    assert rig.host_get(host, "/", SCRIPT).status_code == 404
    # The slug's own host on another zone, or the owner's own host.
    for other in (f"{slug}-coder.evil.example", BASE):
        resp = rig.client.get(
            f"/__coder_preview/{slug}/",
            headers={
                **SCRIPT,
                "host": other,
                "x-jbrain-ingress": "coder-preview",
                "cookie": f"{preview.COOKIE}={cookie}",
            },
        )
        assert resp.status_code == 404
    resp = rig.client.get(
        f"/__coder_preview/{slug}/",
        headers={**SCRIPT, "host": host, "x-jbrain-ingress": "public", "cookie": f"x={cookie}"},
    )
    assert resp.status_code == 404
    rig.caddy = False
    assert rig.fetch(host, cookie).status_code == 404
    assert rig.gateway.seen == []
    rig.caddy = True
    assert rig.fetch(host, cookie).status_code == 200


def test_turning_it_on_again_or_off_ends_the_old_host(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = Rig(monkeypatch)
    host, cookie = rig.signed()
    rig.turn_on()
    assert rig.fetch(host, cookie).status_code == 404
    host, cookie = rig.signed()
    rig.client.delete(f"/api/coder/sessions/{SID}/preview")
    assert rig.fetch(host, cookie).status_code == 404


@pytest.mark.parametrize(
    "path",
    ["/..%2f..%2frelay", "/a/%2e%2e/b", "/a/..;/b", "/a%5cb", "/%252e%252e/x", "/a%20b"],
)
def test_a_path_that_could_leave_the_port_is_404(
    monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    rig = Rig(monkeypatch)
    host, cookie = rig.signed()
    rig.gateway.seen.clear()
    assert rig.fetch(host, cookie, path).status_code == 404
    assert rig.gateway.seen == []


def test_dotted_names_pass_the_path_check() -> None:
    assert preview.path_is_contained("node_modules/.vite/deps/react.js")
    assert preview.path_is_contained("@vite/client")
    assert not preview.path_is_contained("a/../b")
    # Still encoded past every round it is decoded: refused rather than trusted.
    assert not preview.path_is_contained("a%25252525252541")


def test_a_body_over_the_cap_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = Rig(monkeypatch)
    host, cookie = rig.signed()
    rig.gateway.seen.clear()
    big = b"x" * (preview.BODY_CAP + 1)
    assert rig.fetch(host, cookie, "/api", method="POST", content=big).status_code == 413
    ok = rig.fetch(host, cookie, "/api", method="POST", content=b"{}")
    assert ok.status_code == 200 and rig.gateway.seen[-1].content == b"{}"
    assert rig.fetch(host, cookie, "/api", method="PUT").status_code == 405


# --- what comes back -----------------------------------------------------------------------


def test_only_allowed_headers_come_back_under_the_apis_own_policy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = Rig(monkeypatch)
    host, cookie = rig.signed()
    rig.gateway.reply = httpx.Response(
        200,
        headers=[
            ("content-type", "text/javascript"),
            ("vary", "Accept"),
            ("set-cookie", "__Host-jbrain_session=x; Path=/"),
            ("clear-site-data", '"cookies"'),
            ("report-to", '{"group":"x"}'),
            ("nel", '{"report_to":"x"}'),
            ("alt-svc", 'h3=":443"'),
            ("content-security-policy", "default-src *"),
            ("cache-control", "public, max-age=31536000"),
            ("access-control-allow-origin", "*"),
        ],
        content=b"export {}",
    )
    resp = rig.fetch(host, cookie, "/main.js")
    assert resp.status_code == 200 and resp.content == b"export {}"
    h = resp.headers
    for dropped in (
        "set-cookie",
        "clear-site-data",
        "report-to",
        "nel",
        "alt-svc",
        "access-control-allow-origin",
    ):
        assert dropped not in h
    assert h["content-type"] == "text/javascript" and h["vary"] == "Accept"
    assert h["cache-control"] == "private, no-store" and h["cdn-cache-control"] == "no-store"
    assert h["referrer-policy"] == "no-referrer"
    policy = h["content-security-policy"]
    assert policy.startswith("sandbox allow-scripts allow-same-origin allow-forms;")
    assert f"connect-src 'self' wss://{host}" in policy
    assert f"frame-ancestors {PWA}" in policy and "default-src *" not in policy


@pytest.mark.parametrize(
    ("location", "kept"),
    [
        ("/login?next=%2F", "/login?next=%2F"),
        ("http://localhost:5173/app/", "/app/"),
        ("https://evil.example/x", None),
        ("//evil.example/x", None),
        ("javascript:alert(1)", None),
        ("/a\\b", None),
        ("ftp://localhost/x", None),
    ],
)
def test_a_redirect_stays_on_the_preview_host(
    monkeypatch: pytest.MonkeyPatch, location: str, kept: str | None
) -> None:
    rig = Rig(monkeypatch)
    host, cookie = rig.signed()
    rig.gateway.reply = httpx.Response(302, headers={"location": location})
    resp = rig.fetch(host, cookie)
    # One httpx cannot even parse is the dev server failing.
    assert resp.status_code == (502 if location.startswith("javascript:") else 302)
    assert resp.headers.get("location") == kept
    assert preview._location(f"https://{host}/a", host) == "/a"


def test_a_response_over_the_cap_is_cut_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(preview, "RESPONSE_CAP", 10)
    rig = Rig(monkeypatch)
    host, cookie = rig.signed()
    rig.gateway.reply = httpx.Response(200, content=b"x" * 50)
    assert len(rig.fetch(host, cookie).content) <= 10


def test_a_body_cut_off_midway_ends_the_response(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = Rig(monkeypatch)
    host, cookie = rig.signed()

    class Broken(httpx.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            yield b"part"
            raise httpx.ReadError("gone")

    rig.gateway.handler = lambda request: httpx.Response(200, stream=Broken())  # type: ignore[method-assign]
    assert rig.fetch(host, cookie).content == b"part"


def test_a_preview_without_coder_behind_it_is_404(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = Rig(monkeypatch)
    host, cookie = rig.signed()
    del rig.app.state.coder_deps
    assert rig.fetch(host, cookie).status_code == 404


def test_a_gateway_that_does_not_answer_is_502(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = Rig(monkeypatch)
    host, cookie = rig.signed()

    def fail(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    rig.gateway.handler = fail  # type: ignore[method-assign]
    resp = rig.fetch(host, cookie)
    assert resp.status_code == 502 and resp.headers["cache-control"] == "private, no-store"


# --- the owner, re-checked -----------------------------------------------------------------


def test_signing_out_or_the_session_stopping_ends_the_preview(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = [100.0]
    monkeypatch.setattr(preview.time, "monotonic", lambda: now[0])
    rig = Rig(monkeypatch)
    host, cookie = rig.signed()
    assert rig.fetch(host, cookie).status_code == 200
    assert rig.checks == []  # not due yet
    now[0] += preview.RECHECK_S
    assert rig.fetch(host, cookie).status_code == 200
    assert rig.checks == [("owner-token", "phone")]
    now[0] += preview.RECHECK_S
    rig.signed_in = None
    assert rig.fetch(host, cookie).status_code == 404
    assert preview.previews_of(rig.app).by_sid == {}

    rig.signed_in = OWNER
    host, cookie = rig.signed()
    rig.repo.rows[SID] = replace(_running(), state="stopped")
    # Between re-checks the row is still read before anything is forwarded.
    assert rig.fetch(host, cookie).status_code == 404
    now[0] += preview.RECHECK_S
    assert rig.fetch(host, cookie).status_code == 404
    assert preview.previews_of(rig.app).by_sid == {}


def test_another_principal_on_the_token_ends_the_preview(monkeypatch: pytest.MonkeyPatch) -> None:
    now = [100.0]
    monkeypatch.setattr(preview.time, "monotonic", lambda: now[0])
    rig = Rig(monkeypatch)
    host, cookie = rig.signed()
    rig.signed_in = "someone-else"
    now[0] += preview.RECHECK_S
    assert rig.fetch(host, cookie).status_code == 404


def test_a_recheck_that_cannot_be_made_refuses(monkeypatch: pytest.MonkeyPatch) -> None:
    now = [100.0]
    monkeypatch.setattr(preview.time, "monotonic", lambda: now[0])
    rig = Rig(monkeypatch)
    host, cookie = rig.signed()

    async def broken(*a: Any, **kw: Any) -> None:
        raise RuntimeError("db down")

    monkeypatch.setattr(preview.service, "authenticate", broken)
    now[0] += preview.RECHECK_S
    assert rig.fetch(host, cookie).status_code == 404


def test_without_coder_the_routes_say_so(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = Rig(monkeypatch)
    del rig.app.state.coder_deps
    assert rig.client.get(f"/api/coder/sessions/{SID}/preview").status_code == 503
    resp = rig.client.post(
        f"/api/coder/sessions/{SID}/preview", json={"port": 5173}, headers={"origin": PWA}
    )
    assert resp.status_code == 503


# --- after review --------------------------------------------------------------------------


def test_the_session_holds_at_most_its_share_of_gateway_connections(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The gateway closes a core connection past its cap with no answer, so the probe's 27
    # ports wait their turn, and every slot comes back.
    rig = Rig(monkeypatch)
    live = [0, 0]

    class Slow(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            live[0] += 1
            live[1] = max(live[1], live[0])
            await asyncio.sleep(0.01)
            live[0] -= 1
            return httpx.Response(502)

    rig.app.state.coder_deps = replace(
        rig.app.state.coder_deps,
        gateway_client=lambda **kw: httpx.AsyncClient(transport=Slow(), **kw),
    )
    assert rig.client.get(f"/api/coder/sessions/{SID}/preview").json()["listening"] == []
    assert live[1] == preview.CONNS_PER_SESSION
    gate = preview.previews_of(rig.app).gate(SID)
    assert gate._value == preview.CONNS_PER_SESSION


def test_page_loads_give_their_slot_back_however_they_end(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = Rig(monkeypatch)
    host, cookie = rig.signed()
    gate = preview.previews_of(rig.app).gate(SID)
    for _ in range(preview.CONNS_PER_SESSION + 2):
        assert rig.fetch(host, cookie).status_code == 200
    rig.gateway.handler = lambda request: (_ for _ in ()).throw(httpx.ConnectError("x"))  # type: ignore[method-assign]
    assert rig.fetch(host, cookie).status_code == 502
    assert gate._value == preview.CONNS_PER_SESSION


@pytest.mark.parametrize("status", [400, 401, 403, 429])
def test_the_gateways_own_refusals_are_not_serving(
    monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    rig = Rig(monkeypatch)
    rig.gateway.handler = lambda request: httpx.Response(status)  # type: ignore[method-assign]
    assert rig.client.get(f"/api/coder/sessions/{SID}/preview").json()["listening"] == []


def test_a_range_answer_keeps_its_range_headers(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = Rig(monkeypatch)
    host, cookie = rig.signed()
    rig.gateway.reply = httpx.Response(
        206,
        headers={"content-range": "bytes 0-1/100", "accept-ranges": "bytes"},
        content=b"ab",
    )
    resp = rig.fetch(host, cookie, "/clip.mp4", headers={"range": "bytes=0-1"})
    assert resp.status_code == 206 and resp.headers["content-range"] == "bytes 0-1/100"
    assert resp.headers["accept-ranges"] == "bytes"
    assert resp.headers["cross-origin-resource-policy"] == "same-origin"
    assert rig.gateway.seen[-1].headers["range"] == "bytes=0-1"


def test_a_head_does_not_spend_the_sign_in(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = Rig(monkeypatch)
    url = urlsplit(rig.turn_on()["enter_url"])
    target = f"{url.path}?{url.query}"
    assert rig.host_get(url.netloc, target, IFRAME, method="HEAD").status_code == 404
    assert rig.host_get(url.netloc, target, IFRAME).status_code == 303


def test_the_frame_is_told_when_the_preview_is_off_or_its_cookie_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = Rig(monkeypatch)
    host, _ = rig.signed()
    # Signed in, but the load after the redirect came without the cookie.
    resp = rig.host_get(host, "/", IFRAME)
    assert resp.status_code == 404 and "refused the preview's sign-in cookie" in resp.text
    assert resp.headers["content-security-policy"].startswith("default-src 'none'")
    assert resp.headers["cache-control"] == "private, no-store"
    # A script's load without it stays a bare 404.
    assert rig.host_get(host, "/", SCRIPT).text == "not found"
    rig.client.delete(f"/api/coder/sessions/{SID}/preview")
    resp = rig.host_get(host, "/", IFRAME)
    assert resp.status_code == 404 and "This preview is off" in resp.text
    assert rig.host_get(host, "/", SCRIPT).text == "not found"


def test_a_failed_re_check_tells_the_frame_it_is_off(monkeypatch: pytest.MonkeyPatch) -> None:
    now = [100.0]
    monkeypatch.setattr(preview.time, "monotonic", lambda: now[0])
    rig = Rig(monkeypatch)
    host, cookie = rig.signed()
    rig.signed_in = None
    now[0] += preview.RECHECK_S
    resp = rig.fetch(host, cookie, headers=IFRAME)
    assert resp.status_code == 404 and "This preview is off" in resp.text


def test_a_trickled_body_stops_once_the_preview_is_off_or_too_long(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = Rig(monkeypatch)
    host, cookie = rig.signed()
    previews = preview.previews_of(rig.app)

    class Trickle(httpx.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            yield b"one"
            previews.turn_off(SID)
            yield b"two"

    rig.gateway.handler = lambda request: httpx.Response(200, stream=Trickle())  # type: ignore[method-assign]
    assert rig.fetch(host, cookie).content == b"one"

    host, cookie = rig.signed()
    monkeypatch.setattr(preview, "STREAM_S", 0.0)
    rig.gateway.reply = httpx.Response(200, content=b"late")
    assert rig.fetch(host, cookie).content == b""


def test_a_location_urlsplit_refuses_is_dropped_and_costs_no_slot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = Rig(monkeypatch)
    host, cookie = rig.signed()
    rig.gateway.reply = httpx.Response(302, headers={"location": "http://[x/"})
    for _ in range(preview.CONNS_PER_SESSION + 1):
        resp = rig.fetch(host, cookie)
        assert resp.status_code == 302 and "location" not in resp.headers
    assert preview.previews_of(rig.app).gate(SID)._value == preview.CONNS_PER_SESSION


def test_an_unexpected_failure_still_gives_the_slot_back(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = Rig(monkeypatch)
    host, cookie = rig.signed()

    def boom(request: httpx.Request) -> httpx.Response:
        raise RuntimeError("bug")

    rig.gateway.handler = boom  # type: ignore[method-assign]
    with pytest.raises(RuntimeError):
        rig.fetch(host, cookie)
    assert preview.previews_of(rig.app).gate(SID)._value == preview.CONNS_PER_SESSION


def test_with_every_slot_held_a_request_waits_then_is_answered(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(preview, "SLOT_WAIT_S", 0.01)
    rig = Rig(monkeypatch)
    host, cookie = rig.signed()
    gate = preview.previews_of(rig.app).gate(SID)
    gate._value = 0
    assert rig.fetch(host, cookie).status_code == 503
    # Each TestClient call runs its own loop, and a semaphore that waited is bound to one.
    previews = preview.previews_of(rig.app)
    previews._gates.pop(SID)
    previews.gate(SID)._value = 0
    assert rig.client.get(f"/api/coder/sessions/{SID}/preview").json()["listening"] == []
    # Turning it on again starts a fresh origin with fresh slots.
    host, cookie = rig.signed()
    assert rig.fetch(host, cookie).status_code == 200
