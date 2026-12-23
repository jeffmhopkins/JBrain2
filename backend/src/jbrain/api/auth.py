from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from jbrain.api.deps import AuthRepoDep, PrincipalDep, SettingsDep
from jbrain.api.session_cookie import delete_session_cookies, session_token, set_session_cookie
from jbrain.auth import service
from jbrain.auth.service import InvalidCredentials

router = APIRouter(prefix="/auth")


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
) -> None:
    try:
        token = await service.login(repo, body.owner_key, body.device_label)
    except InvalidCredentials:
        raise HTTPException(status_code=401, detail="invalid key") from None
    set_session_cookie(response, settings, token, samesite="lax", max_age=60 * 60 * 24 * 365)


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
