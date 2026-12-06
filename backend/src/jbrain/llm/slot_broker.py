"""The worker's slot placement, delegated to the api's slot map over the internal network.

Slots float on the pooled engine (docs/plans/WARM_SLOT_POOL_PLAN.md §3), and two placers would
each hand out the same "free" slot, so the api's disk store is the only one. The worker has a
router and a pool guard of its own but no store: its router asks the api here for every pooled
call's slot and releases it when the call ends, and its guard frees cells in the order (and
charges the caps) the api sent with the last placement. When the api cannot be reached the call
goes unpinned — llama-server picks a slot by prefix — the same fallback a layout mismatch uses.
A slot the worker's guard erases is reported back, so the api's map does not believe it still
holds what it held.

The bearer is DERIVED from the supervisor token both processes already hold, as the re-stamp
route's is (`gateway_regen`), under its own context: knowing it lets a caller claim and release
slots, nothing else.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import time
from collections.abc import Awaitable, Callable
from typing import Final

import httpx
import structlog

from jbrain.llm.kv_pool_guard import DEFAULT_POLL_S, KvPoolBusyError
from jbrain.llm.slot_map import SlotView
from jbrain.llm.slot_roles import SlotRole

log = structlog.get_logger()

# The api routes this calls (`jbrain.api.llm_internal`), under the `/internal` prefix Caddy
# never routes off-box.
PLACE_PATH: Final = "/internal/llm/slots/place"
RELEASE_PATH: Final = "/internal/llm/slots/release"
ERASED_PATH: Final = "/internal/llm/slots/erased"

# One placement is an in-memory decision in the api; anything slower is an api in trouble, and
# the call is better sent unpinned than held.
BROKER_TIMEOUT_S: Final = 5.0
# How long the view a placement brought back is trusted for the worker guard's decisions. The
# guard asks right after its own placement, so this only bounds a stale order after a gap.
VIEW_TTL_S: Final = 30.0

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
    ) -> None:
        self._base = api_url.rstrip("/")
        self._token = broker_token(supervisor_token)
        self._transport = transport
        self._client: httpx.AsyncClient | None = None
        self._poll_s = poll_s
        self._sleep = sleep
        self._clock = clock
        # Per served model: (received at, the view the api sent with its last placement).
        self._views: dict[str, tuple[float, SlotView]] = {}
        # Erase reports in flight, held so they are not collected mid-send.
        self._tasks: set[asyncio.Task[None]] = set()

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=BROKER_TIMEOUT_S, transport=self._transport)
        return self._client

    async def _post(self, path: str, body: dict[str, object]) -> dict[str, object]:
        if not self._token:
            raise RuntimeError("no supervisor token to authenticate the slot broker with")
        resp = await self._http().post(
            f"{self._base}{path}", json=body, headers={"Authorization": f"Bearer {self._token}"}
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
                self._views[served_model] = (self._clock(), view)
            slot = data.get("slot")
            if isinstance(slot, int) and not isinstance(slot, bool):
                return slot
            if not data.get("pooled"):
                return None
            if self._clock() >= deadline:
                raise KvPoolBusyError(
                    f"every slot of {served_model} is busy; the {role} call waited {wait_s:.0f} s"
                )
            await self._sleep(self._poll_s)

    async def release(self, served_model: str, slot: int) -> None:
        try:
            await self._post(RELEASE_PATH, {"model": served_model, "slot": slot})
        except Exception as exc:  # noqa: BLE001 — the claim lapses on the api's TTL instead
            log.warning("llm.slot_broker_release_failed", model=served_model, error=str(exc))

    def view(self, served_model: str) -> SlotView | None:
        """The pool guard's order and caps (`KvPoolGuard.set_slot_view`), while fresh."""
        held = self._views.get(served_model)
        if held is None or self._clock() - held[0] > VIEW_TTL_S:
            return None
        return held[1]

    def note_erased(self, served_model: str, slot: int) -> None:
        """The worker's guard erased `slot` (an erase listener): tell the api's map, off the
        guard's lock. Best-effort; a lost report costs the next call there one restore."""
        self._views.pop(served_model, None)

        async def report() -> None:
            try:
                await self._post(ERASED_PATH, {"model": served_model, "slot": slot})
            except Exception as exc:  # noqa: BLE001
                log.warning("llm.slot_broker_erase_unreported", model=served_model, error=str(exc))

        try:
            task = asyncio.get_running_loop().create_task(report())
        except RuntimeError:
            return
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
