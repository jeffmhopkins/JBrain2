"""Internal LLM routes the worker calls on the docker `internal` network.

Mounted under `/internal`, which Caddy never routes off-box, and additionally gated on bearers
derived from the supervisor token (`jbrain.llm.gateway_regen.regen_token`,
`jbrain.llm.slot_broker.broker_token`) — so a container on the internal network that does not
hold that secret cannot trigger a re-stamp (each one can cost the resident set a llama-swap
reload) or claim the pooled engine's slots."""

import hmac
from typing import TYPE_CHECKING, Annotated, cast

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from jbrain.api import llm_settings
from jbrain.api.deps import SettingsDep
from jbrain.llm import local_catalog
from jbrain.llm.gateway_regen import regen_token
from jbrain.llm.slot_broker import broker_token
from jbrain.llm.slot_roles import SlotRole
from jbrain.settings_store import SqlSettingsStore

if TYPE_CHECKING:
    from jbrain.llm.kv_prefix import KvPrefixStore

router = APIRouter(prefix="/llm")


class RegenOut(BaseModel):
    # Why the gateway is serving stale flags after this re-stamp, or None when it is current —
    # the same value the settings screen shows.
    error: str | None


def _authorize(request: Request, supervisor_token: str) -> None:
    expected = regen_token(supervisor_token)
    scheme, _, presented = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer":
        presented = ""
    # Fail closed with no secret configured: an empty expected token must not match an empty
    # presented one.
    if not expected or not hmac.compare_digest(presented.encode(), expected.encode()):
        raise HTTPException(status_code=403, detail="forbidden")


@router.post("/regen-gateway-config")
async def regen_gateway_config(request: Request, settings: SettingsDep) -> RegenOut:
    """Re-stamp the active engine's llama-swap config from the saved overrides, for a load the
    WORKER is about to run (it cannot write the config itself — jbrain.llm.gateway_regen).
    Returns only after llama-swap's reload has settled, so the caller's load cannot start
    inside it. Serialized with the api's own re-stamps by `llm_settings._REGEN_LOCK`.

    Takes no body: there is nothing a caller may choose — the re-stamp renders the saved
    settings, nothing else."""
    _authorize(request, settings.supervisor_token)
    if await request.body():
        raise HTTPException(status_code=422, detail="this route takes no body")
    store = cast(SqlSettingsStore, request.app.state.settings_store)
    await llm_settings.regen_gateway_config(settings, store)
    return RegenOut(error=llm_settings.gateway_config_error())


# ---- the worker's slot broker (jbrain.llm.slot_broker) ------------------------------------
#
# Slots float on the pooled engine and the api's slot map is the only placer, so the worker
# asks here for each pooled call's slot (docs/plans/WARM_SLOT_POOL_PLAN.md §3). Gated on their
# own derived bearer: a caller that holds it can claim and release slots, nothing else. Beyond
# the bearer, a release, renewal or erase report counts only for a claim id the api handed out
# and that is still live, so even a holder of the bearer cannot end or wipe another call's slot
# without its claim.

# A claim id is `secrets.token_hex(16)`; anything longer is not one of ours.
ClaimId = Annotated[str, Field(min_length=1, max_length=64)]


class SlotPlaceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: Annotated[str, Field(max_length=200)]
    role: SlotRole
    key: Annotated[str, Field(max_length=200)] | None = None


class SlotPlaceOut(BaseModel):
    # The claimed slot, or null: not pooled (send it unpinned) or every slot busy (ask again).
    slot: int | None
    pooled: bool
    # The placement's claim: the release, renewals and erase reports name it.
    claim: str | None = None
    # The pool guard's order and caps (`slot_map.SlotView.to_json`), or null off a pool.
    view: dict[str, object] | None = None


class SlotIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: Annotated[str, Field(max_length=200)]
    slot: Annotated[int, Field(ge=0, lt=1024)]
    claim: ClaimId


class SlotRenewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: Annotated[str, Field(max_length=200)]
    claims: Annotated[list[ClaimId], Field(max_length=256)]


class SlotViewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: Annotated[str, Field(max_length=200)]


async def _require_broker(request: Request, settings: SettingsDep) -> None:
    """A dependency, so a caller without the bearer is refused before its body is read."""
    expected = broker_token(settings.supervisor_token)
    scheme, _, presented = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer":
        presented = ""
    if not expected or not hmac.compare_digest(presented.encode(), expected.encode()):
        raise HTTPException(status_code=403, detail="forbidden")


def _slot_store(request: Request) -> "KvPrefixStore | None":
    return cast("KvPrefixStore | None", getattr(request.app.state, "kv_prefix", None))


BrokerDep = Annotated[None, Depends(_require_broker)]


@router.post("/slots/place")
async def place_slot(body: SlotPlaceIn, request: Request, _auth: BrokerDep) -> SlotPlaceOut:
    """Place one worker call (`KvPrefixStore.place_now`): one attempt, no wait — the worker
    polls, so a busy pool never holds a request open here."""
    store = _slot_store(request)
    if store is None or local_catalog.slot_pool_of(body.model) is None:
        return SlotPlaceOut(slot=None, pooled=False)
    placed = store.place_brokered(body.model, body.role, body.key)
    view = store.slot_view(body.model)
    return SlotPlaceOut(
        slot=None if placed is None else placed[0],
        pooled=True,
        claim=None if placed is None else placed[1],
        view=None if view is None else view.to_json(),
    )


@router.post("/slots/release")
async def release_slot(body: SlotIn, request: Request, _auth: BrokerDep) -> dict[str, bool]:
    """End one worker claim. An unknown or lapsed claim (a repeat, one from before an api
    restart) is ignored: `ok` says whether it counted."""
    store = _slot_store(request)
    ok = store is not None and store.release_slot(body.model, body.slot, body.claim)
    return {"ok": ok}


@router.post("/slots/renew")
async def renew_slots(body: SlotRenewIn, request: Request, _auth: BrokerDep) -> dict[str, int]:
    """The worker's calls holding these claims still run: push their lapse back."""
    store = _slot_store(request)
    return {"renewed": 0 if store is None else store.renew_claims(body.model, body.claims)}


@router.post("/slots/view")
async def slot_view(body: SlotViewIn, request: Request, _auth: BrokerDep) -> dict[str, object]:
    """The map's current order and caps, which the worker's guard asks for right before an
    erase."""
    store = _slot_store(request)
    view = None if store is None else store.slot_view(body.model)
    return {"view": None if view is None else view.to_json()}


@router.post("/slots/erased")
async def slot_erased(body: SlotIn, request: Request, _auth: BrokerDep) -> dict[str, bool]:
    """The worker's pool guard erased a slot: the map forgets what it held. Only a worker
    holding a live claim on the model is heard (`ok`)."""
    store = _slot_store(request)
    if store is None or not store.holds_claim(body.model, body.claim):
        return {"ok": False}
    store.note_slot_erased(body.model, body.slot)
    return {"ok": True}
