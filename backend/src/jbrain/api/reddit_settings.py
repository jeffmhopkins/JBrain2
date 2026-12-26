"""Reddit Data API settings: the owner's own app client ID and secret.

The Settings panel stores them in owner-only app.settings and `RedditReader` reads them live
per fetch, so a pasted key works on the next fetch with no restart and no terminal
(non-negotiable #10). The secret is never echoed back: the GET reports the client ID (not a
secret; Reddit shows it under the app's name) and whether a secret is set.
`POST /settings/reddit/test` gets a token and reads one post to prove the pair works.
Owner-gated by `OwnerDep` on every route, on top of the store's owner-only RLS.
"""

from typing import cast

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field

from jbrain.api.deps import OwnerDep, PrincipalInfo
from jbrain.api.notes import ctx_for
from jbrain.api.settings import SettingsStoreDep
from jbrain.settings_store import SqlSettingsStore
from jbrain.web.reddit import RedditReader

router = APIRouter()


class RedditStatusOut(BaseModel):
    client_id: str
    secret_present: bool
    configured: bool


class RedditPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Absent = unchanged; "" clears. Bounded so a field can't carry an unbounded body.
    client_id: str | None = Field(default=None, max_length=128)
    secret: str | None = Field(default=None, max_length=256)


class RedditTestOut(BaseModel):
    ok: bool
    detail: str


async def _status(principal: PrincipalInfo, store: SqlSettingsStore) -> RedditStatusOut:
    client_id, secret = await store.reddit_credentials(ctx_for(principal))
    return RedditStatusOut(
        client_id=client_id,
        secret_present=bool(secret),
        configured=bool(client_id and secret),
    )


@router.get("/settings/reddit")
async def read_reddit_settings(principal: OwnerDep, store: SettingsStoreDep) -> RedditStatusOut:
    return await _status(principal, store)


@router.put("/settings/reddit")
async def update_reddit_settings(
    body: RedditPatch, principal: OwnerDep, store: SettingsStoreDep
) -> RedditStatusOut:
    await store.set_reddit_credentials(
        ctx_for(principal),
        client_id=None if body.client_id is None else body.client_id.strip(),
        secret=None if body.secret is None else body.secret.strip(),
    )
    return await _status(principal, store)


@router.post("/settings/reddit/test")
async def test_reddit_settings(request: Request, principal: OwnerDep) -> RedditTestOut:
    ok, detail = await cast(RedditReader, request.app.state.reddit_reader).probe()
    return RedditTestOut(ok=ok, detail=detail)
