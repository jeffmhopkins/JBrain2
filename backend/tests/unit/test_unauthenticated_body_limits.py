"""The credential-exchange POSTs answer anyone, so their bodies are bounded twice: Caddy caps
the request body on exactly those paths (never all of /api, which would break uploads and
imports), and each token field has a max length. A real-format credential still fits both.
A seat link's guest routes (`/api/rpg-seat/*`) are header-credentialed but read the body
before the token is checked, so their POSTs are capped too.
"""

from __future__ import annotations

import re
from fnmatch import fnmatch
from pathlib import Path

import pytest
from fastapi.routing import APIRoute
from pydantic import ValidationError

from jbrain.api import rpg_seat_links
from jbrain.api.auth import LoginRequest
from jbrain.api.intake import RedeemRequest as IntakeRedeem
from jbrain.api.pairing import RedeemRequest as PairingRedeem
from jbrain.auth import keys
from tests.unit.test_route_auth_matrix import COOKIE_EXEMPT

_SEAT_GLOB = "/api/rpg-seat/*"
_CADDYFILE = Path(__file__).resolve().parents[3] / "deploy" / "Caddyfile"


def _snippet() -> str:
    caddyfile = _CADDYFILE.read_text()
    return caddyfile[caddyfile.index("(app) {") : caddyfile.index("{$JBRAIN_SITE_ADDR} {")]


def _capped_paths(snippet: str) -> set[str]:
    block = re.search(r"@unauthed_post \{(.*?)\}", snippet, re.S)
    assert block is not None
    lines = [ln.split() for ln in block.group(1).strip().splitlines()]
    assert ["method", "POST"] in lines
    [paths] = [ln[1:] for ln in lines if ln[0] == "path"]
    return set(paths)


# Session-less but not anonymous: the owner-site guard refuses a request without an enrolled,
# confirmed phone key before any route reads the body, and the route caps its own body.
_GUARDED = {
    "/api/locations/app/fixes",
    "/api/locations/app/tiles",
    "/api/locations/app/tiles/find",
    "/api/locations/app/tiles/channel-key",
    "/api/app/logs",
}


def test_caddy_caps_every_unauthenticated_post_and_nothing_else() -> None:
    # The Coder preview's POSTs arrive only through the tunnel wildcard site, which caps its
    # own bodies (deploy/proxy-preview-conf.sh), never through this snippet.
    snippet = _snippet()
    # Bearer-credentialed routes refuse an anonymous request before reading the body.
    # A path parameter is a Caddy glob segment.
    unauthenticated = {
        re.sub(r"\{[^}]+\}", "*", path)
        for (method, path) in COOKIE_EXEMPT
        if method == "POST"
        and not path.startswith(("/api/ext/", "/__coder_preview/"))
        and path not in _GUARDED
    }
    assert _capped_paths(snippet) == unauthenticated | {_SEAT_GLOB}
    # Every POST a seat-link guest can make falls under that one glob.
    seat_posts = {
        f"/api{r.path}"
        for r in rpg_seat_links.public_router.routes
        if isinstance(r, APIRoute) and "POST" in r.methods
    }
    assert seat_posts == {f"/api/rpg-seat/{x}" for x in ("move", "choose", "pick", "help")}
    assert all(fnmatch(p, _SEAT_GLOB) for p in seat_posts)
    # The cap rides that matcher only: one request_body in the snippet, and it is matched,
    # so a large upload or import to any other /api path is untouched.
    assert snippet.count("request_body") == 1
    assert re.search(r"request_body @unauthed_post \{\s*max_size 64KB\s*\}", snippet)
    # Inside the /api handle, ahead of the proxy it guards; every app site imports it.
    api = snippet[snippet.index("handle /api/* {") :]
    assert api.index("request_body") < api.index("reverse_proxy api:8000")


def test_real_credentials_fit_the_bounds() -> None:
    LoginRequest(owner_key=keys.generate_owner_key(), device_label="Jeff's phone")
    LoginRequest(owner_key=keys.generate_owner_key(), device_label="d" * 200)
    IntakeRedeem(secret=keys.generate_capability_key())
    PairingRedeem(code="a" * 256)


@pytest.mark.parametrize(
    ("model", "field"),
    [
        (LoginRequest, "owner_key"),
        (IntakeRedeem, "secret"),
        (PairingRedeem, "code"),
        (LoginRequest, "device_label"),
    ],
)
def test_an_oversized_credential_is_refused(model: type, field: str) -> None:
    with pytest.raises(ValidationError):
        fields = {"owner_key": keys.generate_owner_key()} if model is LoginRequest else {}
        model(**{**fields, field: "a" * 100_000})
