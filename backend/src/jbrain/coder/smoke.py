"""The C1 on-box smoke, as a debug job (CODER_SESSIONS_PLAN C1).

Order, each step undone on the way out whatever happens: reserve the sandbox's memory in
the ledger (PLANNED, through residency so idle models are evicted for it), mint the sid and
model token, ask the supervisor to start the smoke, mark the row RESIDENT once it runs, poll
until it ends (60 min), then delete the sandbox, release the row and revoke the token.

The sandbox's report is untrusted text (Invariant 11): returned as data, never acted on.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Final

import httpx

from jbrain.coder import supervisor as coder_sup
from jbrain.coder.public_address import PublicAddress
from jbrain.coder.registry import CoderRegistry, CoderSession, SmokeHooks, new_token
from jbrain.llm import engine as engines
from jbrain.llm import local_catalog
from jbrain.llm.admission import Phase
from jbrain.llm.ledger import ReservationLedger
from jbrain.llm.residency import ResidencyCoordinator, ResidencyError

log = logging.getLogger(__name__)

# The sandbox's and its gateway's mem_limit (6g + 256m), in both of the ledger's pools:
# memory is unified on this box.
RESERVE_GB: Final = 6.25
VARIANTS: Final = ("normal", "hostile")


class SmokeRefused(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


@dataclass
class SmokeDeps:
    registry: CoderRegistry
    residency: ResidencyCoordinator | None
    ledger: ReservationLedger | None
    supervisor: httpx.AsyncClient
    token: str
    public_address: PublicAddress | None
    engine: Callable[[], Awaitable[engines.Engine]]


async def resolve_model(deps: SmokeDeps, requested: str | None) -> str:
    """The active pooled engine's model; a named one must be that model (one at a time)."""
    active = await deps.engine()
    sole = local_catalog.sole_model(active)
    if active not in engines.SELECTABLE or sole is None:
        raise SmokeRefused(409, "Coder needs the Gufo engine and its model; neither is serving")
    if requested is not None and requested != sole.served_model:
        raise SmokeRefused(409, f"the pooled engine serves {sole.served_model}, not {requested!r}")
    return sole.served_model


def precheck(deps: SmokeDeps) -> None:
    if deps.public_address is None or not deps.public_address.known:
        raise SmokeRefused(503, "the box's public address is not known yet; egress stays shut")
    if deps.registry.live_smokes:
        raise SmokeRefused(409, "a smoke is already running")
    if deps.residency is None or deps.ledger is None:
        raise SmokeRefused(503, "Coder needs the on-box model ledger")


async def run_smoke(
    deps: SmokeDeps,
    *,
    sid: str,
    model: str,
    variant: str,
    hooks: SmokeHooks,
    poll_s: float | None = None,
) -> dict[str, Any]:
    assert deps.residency is not None and deps.ledger is not None
    token = new_token()
    # The smoke checks the sandbox's public reach, so its tools are Web's, as its
    # gateway's coder-egress list is the smoke's own (C2b).
    session = CoderSession(sid=sid, model=model, hooks=hooks, network_mode="web")
    deps.registry.live_smokes.add(sid)
    instance: str | None = None
    started = False
    try:
        async with deps.registry.holding(sid):
            try:
                instance = await deps.residency.admit_reservation(
                    f"coder:{sid}", host_gb=RESERVE_GB, device_gb=RESERVE_GB
                )
            except ResidencyError as exc:
                raise SmokeRefused(409, str(exc)) from None
            deps.registry.register(token, session)
            # DELETE is idempotent, and a start that failed half-way may have left pieces.
            started = True
            try:
                await coder_sup.start_smoke(
                    deps.supervisor,
                    deps.token,
                    sid=sid,
                    model_token=token,
                    model=model,
                    variant=variant,
                )
            except coder_sup.CoderSupervisorError as exc:
                raise SmokeRefused(exc.status, exc.detail) from None
            await deps.ledger.advance(instance, Phase.RESIDENT)
        status = await coder_sup.wait_for_smoke(deps.supervisor, deps.token, sid, poll_s=poll_s)
        return {"sid": sid, "model": model, "supervisor": status, "api": session.stats.as_dict()}
    finally:
        try:
            deps.registry.revoke(token)
            deleted = not started
            if started:
                try:
                    await coder_sup.delete_smoke(deps.supervisor, deps.token, sid)
                    deleted = True
                except Exception:  # noqa: BLE001 — the sweep owns a sandbox we could not delete
                    log.warning("coder smoke delete failed sid=%s", sid, exc_info=True)
            # A sandbox that may still run keeps its charge; the bookkeeping sweep frees it
            # once the supervisor no longer lists it.
            if instance is not None and deleted:
                await deps.ledger.discharge(instance)
        finally:
            deps.registry.live_smokes.discard(sid)
            deps.registry.drop_sid_lock(sid)
