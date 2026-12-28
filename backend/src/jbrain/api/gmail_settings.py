"""Gmail credentials settings (docs/archive/EMAIL_ARCHIVIST_PLAN.md "OAuth setup").

The settings panel writes the archivist's OAuth client (id and secret) into owner-only
app.settings, and the provider picks them up
live — no restart. Secrets are NEVER echoed back: the GET reports only which fields
are set and whether Gmail is connected; the POST /test verifies the saved credentials
by listing labels. Owner-only by the router's `owner_only` gate. RLS alone is not
enough: `/test` drives the provider, which reads the credentials under its own context,
not the caller's.

The refresh token is minted only by the in-app **Connect** flow (its paste field went
in settings sweep W3) — `/connect` redirects the owner to Google's consent, and
`/callback` exchanges the returned code for the refresh token and stores it. The
callback is credentialed by the single-use, short-lived `state` alone, not the session
cookie: Google sends it to the public host, where no owner browser session exists any more
(OWNER_TUNNEL_PLAN.md wave F), and from the app it lands in the phone's own browser, which
holds none. The state went only to Google and back, so only whoever started the connect
can complete it, and PKCE keeps the edge from finishing it with a code of its own: Cloudflare
carries the callback and so sees the state, but the verifier stays on the box, and the
challenge went out from `/connect`, which the owner reaches only from home or the app.
The redirect_uri is `public_base_url` when set,
else derived from the request the browser hit — so a tunneled box needs no env edit,
just a redeploy. Connect itself runs from home or the app, whose hosts Google can't redirect
to, so on a box with no public address set it says to set one rather than derive one.
"""

import base64
import hashlib
import html
import ipaddress
import secrets
import time
from typing import cast
from urllib.parse import urlencode, urlsplit

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict

from jbrain import public_base
from jbrain.api.deps import OwnerDep, PrincipalDep, SettingsDep, owner_only
from jbrain.api.notes import ctx_for
from jbrain.api.settings import SettingsStoreDep
from jbrain.auth.keys import secrets_equal
from jbrain.config import Settings
from jbrain.db.session import SessionContext
from jbrain.gmail import GmailClientProvider, GmailError
from jbrain.settings_store import GMAIL_OAUTH_STATE_KEY

log = structlog.get_logger()

# Owner-only at the router, so a route added here cannot admit a member, share or intake
# cookie by being written against bare PrincipalDep (tests/unit/test_route_auth_matrix.py).
router = APIRouter(dependencies=[Depends(owner_only)])
# Google's redirect target alone: its single-use state is the credential (module doc).
callback_router = APIRouter()

# The owner-consent endpoints. `gmail.modify` only (read/label/archive, never delete);
# offline + consent so Google returns a refresh token. `_STATE_KEY` holds the
# single-use CSRF state across the round-trip.
_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
_SCOPE = "https://www.googleapis.com/auth/gmail.modify"
_STATE_KEY = GMAIL_OAUTH_STATE_KEY
# Long enough to pick an account and read Google's consent screen; a state left lying in
# the settings past it opens nothing.
STATE_TTL_S = 15 * 60
# The callback runs with no principal; it reads and writes only the Gmail settings.
_SYSTEM_OWNER = SessionContext(principal_kind="owner")


def get_gmail_provider(request: Request) -> GmailClientProvider:
    return cast(GmailClientProvider, request.app.state.gmail_provider)


_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "testserver"})


def _request_scheme(request: Request) -> str:
    """The public scheme to build the redirect_uri with. Any non-loopback host is https,
    unconditionally: a tunneled box is only reachable from the internet over https (the
    Cloudflare tunnel terminates TLS at the edge and forwards the origin hop as plain
    http — sending `x-forwarded-proto: http` or no proto header at all), and Google
    rejects a non-https redirect_uri regardless. Trusting the request's apparent scheme
    here is what produced the `http://` redirect that Google rejected as a mismatch.
    Loopback/test hosts honor `x-forwarded-proto` then the raw scheme, for local dev."""
    host = request.headers.get("host", request.url.netloc).split(":")[0]
    if host not in _LOCAL_HOSTS:
        return "https"
    return request.headers.get("x-forwarded-proto", request.url.scheme).split(",")[0].strip()


async def _public_base(request: Request, settings: Settings) -> str:
    """The box's public origin: the explicit `public_base_url` when set (preferred, so
    the redirect_uri is guaranteed to match the Google client), else the installer's public
    domain, else derived from the request the browser hit. The domain comes before the
    request now that Connect runs from home or the app, whose hosts Google can't redirect to;
    it is also the host a box connected from its public site before registered with Google.
    Mirrors api/debug_tokens._public_base and pairing."""
    configured = await public_base.for_request(request, settings)
    if configured:
        return configured
    domain = settings.public_domain.strip().rstrip("/")
    if domain:
        return f"https://{domain}"
    host = request.headers.get("host", request.url.netloc)
    return f"{_request_scheme(request)}://{host}".rstrip("/")


async def _redirect_uri(request: Request, settings: Settings) -> str:
    """The callback URL Google redirects to — must match the Web client's registered
    Authorized redirect URI exactly (so connect from the public hostname)."""
    return f"{await _public_base(request, settings)}/api/settings/gmail/callback"


class GmailStatusOut(BaseModel):
    # Secrets are never returned — only whether each field is populated, plus the
    # derived "connected" (a refresh token is present, so the tools can run).
    client_id_set: bool
    client_secret_set: bool
    refresh_token_set: bool
    connected: bool
    # The client_id is NOT a secret (Google puts it in every auth URL), so we echo it
    # back, plus the exact redirect_uri the box will send — the two values that cause
    # `invalid_client` / `redirect_uri_mismatch` when they don't match the Google client.
    client_id: str
    redirect_uri: str


class GmailCredsPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Each field is optional: a blank/absent field is left unchanged, so re-saving one
    # value never wipes the others. Send a non-empty string to set a field. No refresh
    # token: Connect is the only way one is stored.
    client_id: str | None = None
    client_secret: str | None = None


class GmailTestOut(BaseModel):
    ok: bool
    detail: str


async def _status(request: Request, settings: Settings) -> GmailStatusOut:
    cid, secret, rt = await get_gmail_provider(request).credentials()
    return GmailStatusOut(
        client_id_set=bool(cid),
        client_secret_set=bool(secret),
        refresh_token_set=bool(rt),
        connected=bool(rt),
        client_id=cid,
        redirect_uri=await _redirect_uri(request, settings),
    )


@router.get("/settings/gmail")
async def read_gmail_settings(
    request: Request, principal: PrincipalDep, settings: SettingsDep
) -> GmailStatusOut:
    return await _status(request, settings)


@router.put("/settings/gmail")
async def update_gmail_settings(
    body: GmailCredsPatch,
    request: Request,
    principal: PrincipalDep,
    store: SettingsStoreDep,
    settings: SettingsDep,
) -> GmailStatusOut:
    # Only set fields the caller actually provided (non-empty after strip).
    def clean(v: str | None) -> str | None:
        return v.strip() if isinstance(v, str) and v.strip() else None

    def clean_client_id(v: str | None) -> str | None:
        # A Google client_id is never a URL, but mobile keyboards/paste sometimes
        # URL-ify it (http://…apps.googleusercontent.com/). Strip any scheme + trailing
        # slash so a fumbled paste doesn't store an unusable client_id. (The secret is
        # left verbatim.)
        cleaned = clean(v)
        if cleaned is None:
            return None
        cleaned = cleaned.removeprefix("https://").removeprefix("http://").rstrip("/")
        return cleaned or None

    await store.set_gmail_credentials(
        ctx_for(principal),
        client_id=clean_client_id(body.client_id),
        client_secret=clean(body.client_secret),
    )
    return await _status(request, settings)


@router.post("/settings/gmail/test")
async def test_gmail_settings(request: Request, principal: PrincipalDep) -> GmailTestOut:
    """Verify the saved credentials by minting a token and listing labels — the
    feedback the panel shows after a save."""
    provider = get_gmail_provider(request)
    try:
        client = await provider.client()
        labels = await client.list_labels()
    except GmailError as exc:
        return GmailTestOut(ok=False, detail=str(exc))
    return GmailTestOut(ok=True, detail=f"Connected — {len(labels)} labels visible.")


@router.get("/settings/gmail/connect")
async def gmail_connect(
    request: Request, principal: OwnerDep, store: SettingsStoreDep, settings: SettingsDep
) -> RedirectResponse:
    """Start the in-app Connect flow: stash a CSRF state, then redirect the owner to
    Google's consent screen. The owner must have saved a client id + secret first."""
    client_id, client_secret, _ = await get_gmail_provider(request).credentials()
    if not client_id or not client_secret:
        raise HTTPException(status_code=400, detail="Save your Client ID and secret first.")
    if _home_only_host(await _redirect_uri(request, settings)):
        # The owner reaches Connect only from home or the app now, so a redirect derived from
        # the request names a host Google can't send anyone back to.
        raise HTTPException(
            status_code=400,
            detail="Set the box's public address in Server settings → Network first: Google"
            " sends you back there.",
        )
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    stash = {"state": state, "verifier": verifier, "at": time.time()}
    await store.upsert(ctx_for(principal), _STATE_KEY, stash)
    params = urlencode(
        {
            "client_id": client_id,
            "redirect_uri": await _redirect_uri(request, settings),
            "response_type": "code",
            "scope": _SCOPE,
            "access_type": "offline",  # ask for a refresh token
            "prompt": "consent",  # force it so a refresh token is always returned
            "state": state,
            "code_challenge": _challenge(verifier),
            "code_challenge_method": "S256",
        }
    )
    return RedirectResponse(f"{_AUTH_URL}?{params}")


def _home_only_host(url: str) -> bool:
    host = (urlsplit(url).hostname or "").lower()
    if host.endswith((".local", ".home.arpa")):
        return True
    try:
        return ipaddress.ip_address(host).is_private
    except ValueError:
        return False


def _challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")


def _expected_state(stored: object) -> tuple[str, str]:
    """The state a callback must match and its PKCE verifier, or ("", "") for none: an older
    box stored a bare string, which carries no age or verifier and so opens nothing."""
    if not isinstance(stored, dict):
        return "", ""
    state, verifier, at = stored.get("state"), stored.get("verifier"), stored.get("at")
    if not isinstance(state, str) or not isinstance(verifier, str) or not verifier:
        return "", ""
    if not isinstance(at, int | float) or not 0 <= time.time() - at <= STATE_TTL_S:
        return "", ""
    return state, verifier


def _outcome_page(connected: bool, settings: Settings) -> HTMLResponse:
    """Where the browser lands. Not the PWA's settings on this host, which signs in only at
    home now; a link back to the home address where one is set."""
    message = "Gmail is connected." if connected else "Couldn't connect to Gmail. Try again."
    lan = settings.lan_addr.strip().rstrip("/")
    back = (
        f'<p><a href="{html.escape(lan)}/settings?gmail={"connected" if connected else "error"}">'
        "Back to JBrain at home</a></p>"
        if lan.startswith("https://")
        else ""
    )
    page = (
        '<!doctype html><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>JBrain</title><p>{message} You can close this and go back to JBrain.</p>{back}"
    )
    return HTMLResponse(
        page,
        status_code=200 if connected else 400,
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )


@callback_router.get("/settings/gmail/callback")
async def gmail_callback(
    request: Request,
    store: SettingsStoreDep,
    settings: SettingsDep,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
) -> HTMLResponse:
    """Google's redirect target: match the single-use state, exchange the code for a refresh
    token, and store it. A matching state is spent at once, whatever follows; one that does
    not match spends nothing, so anyone can hit this route without ending the owner's connect
    (a guess at 256 bits never lands)."""
    expected, verifier = _expected_state(await store.get(_SYSTEM_OWNER, _STATE_KEY, ""))
    if not state or not expected or not secrets_equal(state, expected):
        return _outcome_page(False, settings)
    await store.upsert(_SYSTEM_OWNER, _STATE_KEY, "")
    if error or not code:
        return _outcome_page(False, settings)
    try:
        refresh_token = await get_gmail_provider(request).exchange_code(
            code, await _redirect_uri(request, settings), verifier
        )
    except GmailError:
        return _outcome_page(False, settings)
    await store.set_gmail_credentials(_SYSTEM_OWNER, refresh_token=refresh_token)
    return _outcome_page(True, settings)
