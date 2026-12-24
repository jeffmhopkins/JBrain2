"""Tavily Extract tier settings (docs/plans/TAVILY_FETCH_TIER_PLAN.md).

The Settings panel writes the hosted Tavily tier's on/off toggle + API key into owner-only
app.settings, and the WebFetcher picks them up live per fetch — no restart (the stored key takes
precedence over the JBRAIN_TAVILY_API_KEY env fallback). Mirrors the Gmail-credentials panel: the
KEY is a secret NEVER echoed back — the GET reports only whether one is set (stored or via the env
fallback). `POST /settings/tavily/test` runs the live Tavily tier against a URL (the "Test key"
button), so the owner verifies a freshly-pasted key from the PWA with no terminal (non-negotiable
#10). Owner-only by the router's `owner_only` gate. RLS alone is not enough: `/test`
spends the key through the WebFetcher, which never reads it under the caller's context.
"""

from typing import cast

import structlog
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict

from jbrain.api.deps import PrincipalDep, PrincipalInfo, SettingsDep, owner_only
from jbrain.api.notes import ctx_for
from jbrain.api.settings import SettingsStoreDep
from jbrain.config import Settings
from jbrain.settings_store import SqlSettingsStore
from jbrain.web.fetch import WebFetcher
from jbrain.web.tavily_health import HealthState
from jbrain.web.tavily_usage import TavilyUsage, TavilyUsageReading

log = structlog.get_logger()

# Owner-only at the router, so a route added here cannot admit a member, share or intake
# cookie by being written against bare PrincipalDep (tests/unit/test_route_auth_matrix.py).
router = APIRouter(dependencies=[Depends(owner_only)])

# The URL the "Test key" probe extracts when the owner gives none — a stable, boring public page,
# so a green test proves the key + connectivity without depending on any particular walled site.
_DEFAULT_TEST_URL = "https://example.com"


def _fetcher(request: Request) -> WebFetcher:
    return cast(WebFetcher, request.app.state.web_fetcher)


class TavilyUsageOut(BaseModel):
    # Credits, as Tavily counts them for the current billing cycle (`GET /usage`): the plan's
    # used and allowed (`limit` None = unlimited), its name, and pay-as-you-go beside it.
    used: int
    limit: int | None
    plan: str
    paygo_used: int
    paygo_limit: int | None
    read_at: str


class TavilyStatusOut(BaseModel):
    # The KEY is never returned — only whether one is effectively present (stored OR via the env
    # fallback), plus the toggle. `wired` is whether the tier exists at all (a base URL is set);
    # `effective` is whether it would actually run a fetch (wired AND enabled AND a key present).
    enabled: bool
    key_set: bool
    wired: bool
    effective: bool
    # The key's last observed health (jbrain.web.tavily_health): `ok`, `quota` (the plan's
    # credits are spent), `rate_limited` or `key_rejected`; `since` is when that began (ISO),
    # `detail` why, `leg` which of search/fetch saw it. Empty `since` = never failed.
    health: str = "ok"
    health_since: str = ""
    health_detail: str = ""
    # This cycle's credits from Tavily itself; None when there is no key or it could not be
    # read, with `usage_error` saying why ("" when there is simply no key to ask with).
    usage: TavilyUsageOut | None = None
    usage_error: str = ""


class TavilyPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # The toggle. Absent = unchanged.
    enabled: bool | None = None
    # A non-empty string SETS the key; absent/blank leaves it unchanged (so toggling doesn't wipe
    # the key). To remove the stored key (revert to the env fallback) send clear_key=true.
    api_key: str | None = None
    clear_key: bool = False


class TavilyTestOut(BaseModel):
    ok: bool
    detail: str


class TavilyTestIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # An optional URL to probe; defaults to a stable public page. Bounded so the field can't carry
    # an unbounded body — the fetcher's SSRF guard still refuses a private/non-http target.
    url: str = _DEFAULT_TEST_URL


async def _status(
    request: Request, principal: PrincipalInfo, store: SqlSettingsStore, settings: Settings
) -> TavilyStatusOut:
    ctx = ctx_for(principal)
    enabled = await store.tavily_enabled(ctx)
    # Effective key = the stored key OR the env fallback (the same precedence the WebFetcher uses).
    stored = await store.tavily_api_key(ctx)
    key_present = bool(stored or settings.tavily_api_key)
    fetcher = _fetcher(request)
    health = HealthState.parse(await store.tavily_health(ctx))
    usage: TavilyUsageOut | None = None
    usage_error = ""
    reader = cast(TavilyUsage | None, getattr(request.app.state, "tavily_usage", None))
    key = stored or settings.tavily_api_key
    if reader is not None and fetcher.tavily_wired and key:
        try:
            reading: TavilyUsageReading | str = await reader.read(key)
        except Exception:  # noqa: BLE001 - a usage read must never take the settings down
            log.warning("tavily_settings.usage_failed", exc_info=True)
            reading = "Tavily's usage could not be read"
        if isinstance(reading, TavilyUsageReading):
            usage = TavilyUsageOut(**vars(reading))
        else:
            usage_error = reading
    return TavilyStatusOut(
        enabled=enabled,
        key_set=key_present,
        wired=fetcher.tavily_wired,
        effective=fetcher.tavily_wired and enabled and key_present,
        health=health.state,
        health_since=health.since,
        health_detail=health.detail,
        usage=usage,
        usage_error=usage_error,
    )


@router.get("/settings/tavily")
async def read_tavily_settings(
    request: Request, principal: PrincipalDep, store: SettingsStoreDep, settings: SettingsDep
) -> TavilyStatusOut:
    return await _status(request, principal, store, settings)


@router.put("/settings/tavily")
async def update_tavily_settings(
    body: TavilyPatch,
    request: Request,
    principal: PrincipalDep,
    store: SettingsStoreDep,
    settings: SettingsDep,
) -> TavilyStatusOut:
    ctx = ctx_for(principal)
    if body.enabled is not None:
        await store.set_tavily_enabled(ctx, body.enabled)
    if body.clear_key:
        await store.set_tavily_api_key(ctx, "")  # revert to the env fallback
    elif body.api_key is not None and body.api_key.strip():
        await store.set_tavily_api_key(ctx, body.api_key.strip())
    return await _status(request, principal, store, settings)


@router.post("/settings/tavily/test")
async def test_tavily_settings(
    body: TavilyTestIn, request: Request, principal: PrincipalDep
) -> TavilyTestOut:
    """Run the LIVE Tavily tier against `url` (the "Test key" button) so the owner verifies a
    freshly-saved key with no terminal. Delegates to `tavily_probe`, which reports EACH failure
    mode distinctly (tier unwired / off / keyless, a refused target, a 401/403 key rejection, a
    429 rate-limit, another Tavily error, an empty result, a still-walled page, or success) — so a
    rejected key reads as exactly that, not a vague "no page came back"."""
    ok, detail = await _fetcher(request).tavily_probe(body.url.strip() or _DEFAULT_TEST_URL)
    return TavilyTestOut(ok=ok, detail=detail)
