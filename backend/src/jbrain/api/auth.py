from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from jbrain.api import client_ip, home_only
from jbrain.api.deps import AuthRepoDep, PrincipalDep, SettingsDep
from jbrain.api.session_cookie import delete_session_cookies, session_token, set_session_cookie
from jbrain.auth import service
from jbrain.auth.service import InvalidCredentials

router = APIRouter(prefix="/auth")

# What the public site's sign-in page says instead of asking for the key.
AWAY_DETAIL = (
    "Owner sign-in works only on the home network. Use the JBrain app, or open the box's home"
    " address (such as https://jbrain.local) from a browser at home."
)


class LoginRequest(BaseModel):
    # Unauthenticated: bounded so a caller can't make the api normalize and hash megabytes.
    owner_key: str = Field(max_length=1024)
    # The PWA's login input carries the same bound (LoginScreen maxLength).
    device_label: str = Field(default="", max_length=200)


@router.post("/session", status_code=204)
async def create_session(
    body: LoginRequest,
    response: Response,
    repo: AuthRepoDep,
    settings: SettingsDep,
    request: Request,
) -> None:
    """The owner key for a browser session, from the home network only (OWNER_TUNNEL_PLAN.md
    wave F): through Cloudflare the edge would see the key, and every page after it. Away from
    home the owner uses the app, whose phone key Cloudflare never sees. Refused before the key
    is checked, so the internet cannot even learn whether a guess is right."""
    if not await home_only.owner_key_allowed(request):
        raise HTTPException(status_code=403, detail=f"{AWAY_DETAIL}{_seen(request)}")
    try:
        token = await service.login(repo, body.owner_key, body.device_label)
    except InvalidCredentials:
        raise HTTPException(status_code=401, detail="invalid key") from None
    set_session_cookie(response, settings, token, samesite="lax", max_age=60 * 60 * 24 * 365)


def _seen(request: Request) -> str:
    # Only what Caddy reported, which is the asker's own address: a peer that is not Caddy
    # would be shown a container's.
    seen = client_ip.client_ip(request) if client_ip.through_caddy(request) else None
    return f" The box saw {seen}." if seen else ""


class SignInHereOut(BaseModel):
    allowed: bool
    # The address the box saw, for the owner to tell why home did not count as home (docker
    # relaying the connection shows its gateway). Only ever the asker's own.
    seen: str


@router.get("/sign-in-here")
async def sign_in_here(request: Request) -> SignInHereOut:
    """Whether this connection may use the owner key, so the sign-in page offers the field only
    where it works. Unauthenticated: it says only whether the asker is on the home network."""
    return SignInHereOut(
        allowed=await home_only.owner_key_allowed(request),
        seen=(client_ip.client_ip(request) or "") if client_ip.through_caddy(request) else "",
    )


@router.get("/me")
async def me(principal: PrincipalDep) -> dict[str, str]:
    return {"principal_id": principal.id, "kind": principal.kind, "label": principal.label}


@router.delete("/session", status_code=204)
async def delete_session(
    request: Request,
    response: Response,
    repo: AuthRepoDep,
    settings: SettingsDep,
) -> None:
    await service.logout(repo, session_token(request, settings))
    # Both names: a browser mid-migration may hold either, and a stale one left behind
    # would quietly sign it back in.
    delete_session_cookies(response, settings)
    # The year-long copies of photos and files the box marked immutable (api/blob_cache.py)
    # leave with the session; the PWA clears its own media cache itself (mediaCacheClient.ts).
    response.headers["Clear-Site-Data"] = '"cache"'
