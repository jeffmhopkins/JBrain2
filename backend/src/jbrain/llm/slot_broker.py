"""The worker's slot placement, delegated to the api's slot map over the internal network.

Slots float on the pooled engine (docs/plans/WARM_SLOT_POOL_PLAN.md §3), and two placers would
each hand out the same "free" slot, so the api's disk store is the only one. The worker has a
router and a pool guard of its own but no store: its router asks the api here for every pooled
call's slot and releases it when the call ends, and its guard frees cells in the order (and
charges the caps) the api sent with the last placement. When the api cannot be reached the call
goes unpinned — llama-server picks a slot by prefix — the same fallback a layout mismatch uses.
A slot the worker's guard erases is reported back, so the api's map does not believe it still
holds what it held.

Each placement is a claim with an id the api chose; the release names it, and so does an erase
report (a live claim of this worker's is what entitles it to have the map forget a slot), so a
late release after an api restart or a repeated one can never end another call's claim. A
worker claim lapses on the api `slot_map.BROKERED_CLAIM_TTL_S` after it was last renewed, and
while the worker holds any it renews them all every `RENEW_EVERY_S`: a generation however long
keeps its slot, and a worker that died mid-call frees it within that TTL. (A fixed, long TTL
would have to outlast the longest generation and would hold a dead worker's slot for as long.)

The bearer is DERIVED from the supervisor token both processes already hold, as the re-stamp
route's is (`gateway_regen`), under its own context: knowing it lets a caller claim and release
slots, nothing else.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import hashlib
import hmac
import time
from collections.abc import Awaitable, Callable
from typing import Final

import httpx
import structlog

from jbrain.llm import local_catalog
from jbrain.llm.kv_pool_guard import DEFAULT_POLL_S, KvPoolBusyError
from jbrain.llm.slot_map import BROKERED_CLAIM_TTL_S, SlotView
from jbrain.llm.slot_roles import SlotRole

log = structlog.get_logger()

# The api routes this calls (`jbrain.api.llm_internal`), under the `/internal` prefix Caddy
# never routes off-box.
PLACE_PATH: Final = "/internal/llm/slots/place"
RELEASE_PATH: Final = "/internal/llm/slots/release"
ERASED_PATH: Final = "/internal/llm/slots/erased"
RENEW_PATH: Final = "/internal/llm/slots/renew"
VIEW_PATH: Final = "/internal/llm/slots/view"

# One placement is an in-memory decision in the api; anything slower is an api in trouble, and
# the call is better sent unpinned than held.
BROKER_TIMEOUT_S: Final = 5.0
# How often the worker's live claims are renewed: four chances inside one TTL, so a blip in
# the api does not cost a running call its slot.
RENEW_EVERY_S: Final = BROKERED_CLAIM_TTL_S / 4
# The view is fetched under the worker guard's lock, right before an erase, so an api that is
# hung (not refusing) must not hold every pooled worker call for the full broker timeout.
VIEW_TIMEOUT_S: Final = 1.0
# After a failed view fetch the guard erases nothing for this long, instead of asking again for
# every candidate in the pass.
VIEW_BACKOFF_S: Final = 5.0

_CONTEXT = b"jbrain:internal:llm-slot-broker"


def broker_token(supervisor_token: str) -> str:
    """The bearer for the slot routes, or "" when there is no secret to derive it from — in
    which case the routes refuse every caller (fail closed)."""
    if not supervisor_token:
        return ""
    return hmac.new(supervisor_token.encode(), _CONTEXT, hashlib.sha256).hexdigest()


class SlotBroker:
    """A `SlotPlacer` for the worker's router, backed by the api's slot map."""

    def __init__(
        self,
        api_url: str,
        supervisor_token: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        poll_s: float = DEFAULT_POLL_S,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
        renew_s: float = RENEW_EVERY_S,
    ) -> None:
        self._base = api_url.rstrip("/")
        self._token = broker_token(supervisor_token)
        self._transport = transport
        self._client: httpx.AsyncClient | None = None
        self._poll_s = poll_s
        self._sleep = sleep
        self._clock = clock
        self._renew_s = renew_s
        # Per served model: the last view the api sent, with a placement or on a refresh. Kept
        # when a refresh fails: an older order still beats the smallest-first fallback.
        self._views: dict[str, SlotView] = {}
        # (served model, slot) -> the ids of this worker's live claims there, one per call.
        self._held: dict[tuple[str, int], list[str]] = {}
        self._renewer: asyncio.Task[None] | None = None
        # Erase reports in flight, held so they are not collected mid-send.
        self._tasks: set[asyncio.Task[None]] = set()
        self._view_failed_at: float | None = None

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=BROKER_TIMEOUT_S, transport=self._transport)
        return self._client

    async def aclose(self) -> None:
        """Stop renewing and close the client (the worker's shutdown)."""
        if self._renewer is not None:
            self._renewer.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._renewer
            self._renewer = None
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def _post(
        self, path: str, body: dict[str, object], *, http_timeout_s: float | None = None
    ) -> dict[str, object]:
        if not self._token:
            raise RuntimeError("no supervisor token to authenticate the slot broker with")
        resp = await self._http().post(
            f"{self._base}{path}",
            json=body,
            headers={"Authorization": f"Bearer {self._token}"},
            timeout=http_timeout_s if http_timeout_s is not None else BROKER_TIMEOUT_S,
        )
        resp.raise_for_status()
        data = resp.json()
        if not isinstance(data, dict):
            raise RuntimeError("the api answered the slot broker with an unexpected body")
        return data

    async def place(
        self, served_model: str, role: SlotRole, key: str | None, *, wait_s: float
    ) -> int | None:
        """The api's placement for this call, claimed until `release`; None to send it
        unpinned (no pool, or the api unreachable). Every slot busy: asks again every poll
        until `wait_s`, then raises `KvPoolBusyError`, as the api's own callers wait."""
        deadline = self._clock() + wait_s
        while True:
            try:
                data = await self._post(
                    PLACE_PATH, {"model": served_model, "role": role.value, "key": key}
                )
            except Exception as exc:  # noqa: BLE001 — unplaced is unpinned, never a failed call
                log.warning("llm.slot_broker_unreachable", model=served_model, error=str(exc))
                return None
            view = SlotView.from_json(data.get("view"))
            if view is not None:
                self._views[served_model] = view
            slot, claim = data.get("slot"), data.get("claim")
            if isinstance(slot, int) and not isinstance(slot, bool):
                return self._take(served_model, slot, claim)
            if not data.get("pooled"):
                return None
            if self._clock() >= deadline:
                raise KvPoolBusyError(
                    f"every slot of {served_model} is busy; the {role} call waited {wait_s:.0f} s"
                )
            await self._sleep(self._poll_s)

    def _take(self, served_model: str, slot: int, claim: object) -> int | None:
        """Hold the api's claim on `slot` — or, for a slot outside this model's layout or an
        answer without a claim, send the call unpinned: the slot becomes `id_slot`, and
        llama-server wraps an out-of-range one onto another slot without an error."""
        pool = local_catalog.slot_pool_of(served_model)
        if pool is None or not 0 <= slot < pool.n_slots or not isinstance(claim, str):
            log.warning("llm.slot_broker_bad_placement", model=served_model, slot=slot)
            return None
        self._held.setdefault((served_model, slot), []).append(claim)
        if self._renewer is None or self._renewer.done():
            with contextlib.suppress(RuntimeError):
                self._renewer = asyncio.get_running_loop().create_task(self._renew_loop())
        return slot

    async def release(self, served_model: str, slot: int) -> None:
        held = self._held.get((served_model, slot))
        if not held:
            return
        claim = held.pop()
        if not held:
            del self._held[(served_model, slot)]
        try:
            await self._post(RELEASE_PATH, {"model": served_model, "slot": slot, "claim": claim})
        except Exception as exc:  # noqa: BLE001 — the claim lapses on the api's TTL instead
            log.warning("llm.slot_broker_release_failed", model=served_model, error=str(exc))

    async def _renew_loop(self) -> None:
        """Renew every claim this worker holds until it holds none."""
        while True:
            await self._sleep(self._renew_s)
            by_model: dict[str, list[str]] = {}
            for (model, _slot), claims in self._held.items():
                by_model.setdefault(model, []).extend(claims)
            if not by_model:
                return
            for model, claims in by_model.items():
                try:
                    data = await self._post(RENEW_PATH, {"model": model, "claims": claims})
                except Exception as exc:  # noqa: BLE001 — the next round tries again
                    log.warning("llm.slot_broker_renew_failed", model=model, error=str(exc))
                    continue
                renewed = data.get("renewed")
                if isinstance(renewed, int) and renewed < len(claims):
                    # The api forgot them (a restart, or an outage past the TTL): the calls
                    # run on, but the api may place another call behind them. Said, so a
                    # stalled turn after an api restart has a cause on record.
                    log.warning(
                        "llm.slot_broker_claims_lost",
                        model=model,
                        sent=len(claims),
                        renewed=renewed,
                    )

    def view(self, served_model: str) -> SlotView | None:
        """The pool guard's order and caps (`KvPoolGuard.set_slot_view`): the last the api
        sent, however old — the guard refreshes it (`refresh_view`) before every erase."""
        return self._views.get(served_model)

    async def refresh_view(self, served_model: str) -> bool:
        """Ask the api for its current view (the guard's `refresh`, right before an erase), so
        a slot it placed a call in since is spared. False when no fresh view came back: the
        guard then erases nothing this pass, since the last view may predate a placement."""
        now = self._clock()
        if self._view_failed_at is not None and now - self._view_failed_at < VIEW_BACKOFF_S:
            return False
        try:
            data = await self._post(
                VIEW_PATH, {"model": served_model}, http_timeout_s=VIEW_TIMEOUT_S
            )
        except Exception as exc:  # noqa: BLE001 — no erase this pass, never a failed call
            self._view_failed_at = self._clock()
            log.warning("llm.slot_broker_view_failed", model=served_model, error=str(exc))
            return False
        view = SlotView.from_json(data.get("view"))
        if view is None:
            self._view_failed_at = self._clock()
            return False
        self._view_failed_at = None
        self._views[served_model] = view
        return True

    def note_erased(self, served_model: str, slot: int) -> None:
        """The worker's guard erased `slot` (an erase listener): take it out of the cached
        order — it holds nothing now — and tell the api's map, off the guard's lock. The rest
        of the view stands, so the pass's next victim still follows the map's order. The report
        carries one of this worker's live claims on the model, which the api checks.
        Best-effort; a lost report costs the next call there one restore."""
        view = self._views.get(served_model)
        if view is not None:
            self._views[served_model] = dataclasses.replace(
                view, order=tuple(s for s in view.order if s != slot)
            )
        claim = next(
            (c[-1] for (model, _s), c in self._held.items() if model == served_model and c),
            None,
        )
        if claim is None:
            return

        async def report() -> None:
            try:
                await self._post(ERASED_PATH, {"model": served_model, "slot": slot, "claim": claim})
            except Exception as exc:  # noqa: BLE001
                log.warning("llm.slot_broker_erase_unreported", model=served_model, error=str(exc))

        try:
            task = asyncio.get_running_loop().create_task(report())
        except RuntimeError:
            return
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
