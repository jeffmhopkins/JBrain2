"""Graded card price settings: the owner's PokemonPriceTracker key (docs/plans/CARD_VALUES_PLAN.md
W3d).

The Settings panel stores the key in owner-only app.settings and `GradedPrices` reads it live
per lookup, so a pasted key works on the next scan with no restart and no terminal
(non-negotiable #10). The key is never echoed back: the GET reports only whether one is set.
`POST /settings/card-prices/test` asks for one known card's graded prices (two of the day's
credits) to prove the key works. Owner-gated by `OwnerDep` on every route, on top of the
store's owner-only RLS.
"""

from typing import cast

import httpx
from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field

from jbrain.api.deps import OwnerDep, PrincipalInfo
from jbrain.api.notes import ctx_for
from jbrain.api.settings import SettingsStoreDep
from jbrain.cards.graded import GradedPrices, OutOfCredits
from jbrain.settings_store import SqlSettingsStore

router = APIRouter()

# Prismatic Evolutions' Umbreon ex: a card with graded sales every day, so a working key
# always comes back with prices.
_TEST_PRODUCT = "610516"


class CardPricesStatusOut(BaseModel):
    key_present: bool


class CardPricesPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # A non-empty string sets the key; "" removes it (graded prices off). Bounded so the field
    # can't carry an unbounded body.
    api_key: str | None = Field(default=None, max_length=512)


class CardPricesTestOut(BaseModel):
    ok: bool
    detail: str


async def _status(principal: PrincipalInfo, store: SqlSettingsStore) -> CardPricesStatusOut:
    return CardPricesStatusOut(
        key_present=bool(await store.card_prices_api_key(ctx_for(principal)))
    )


@router.get("/settings/card-prices")
async def read_card_prices_settings(
    principal: OwnerDep, store: SettingsStoreDep
) -> CardPricesStatusOut:
    return await _status(principal, store)


@router.put("/settings/card-prices")
async def update_card_prices_settings(
    body: CardPricesPatch, principal: OwnerDep, store: SettingsStoreDep
) -> CardPricesStatusOut:
    if body.api_key is not None:
        await store.set_card_prices_api_key(ctx_for(principal), body.api_key.strip())
    return await _status(principal, store)


@router.post("/settings/card-prices/test")
async def test_card_prices_settings(request: Request, principal: OwnerDep) -> CardPricesTestOut:
    graded = cast(GradedPrices, request.app.state.graded_prices)
    if not await graded.wired():
        return CardPricesTestOut(ok=False, detail="No key is set.")
    try:
        found = await graded.fetch(_TEST_PRODUCT)
    except OutOfCredits as exc:
        return CardPricesTestOut(ok=False, detail=f"It didn't work: {exc}.")
    except (httpx.HTTPError, ValueError):
        return CardPricesTestOut(ok=False, detail="PokemonPriceTracker did not answer.")
    if found is None or not found.prices:
        return CardPricesTestOut(
            ok=False, detail="The key worked, but no graded prices came back for the test card."
        )
    return CardPricesTestOut(
        ok=True, detail=f"The key works: graded prices for {len(found.prices)} grades came back."
    )
