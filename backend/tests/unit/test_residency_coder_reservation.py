"""Residency's admission entry for a declared NON-MODEL reservation — a Coder sandbox's
6.25 GB (CODER_SESSIONS_PLAN §3 Memory budget).

Pinned: an idle model is evicted by the normal ranking to admit a sandbox; the active pooled
engine's model (jerv's and Coder's both) is never the victim — with Gufo's model the only
resident model the sandbox is refused "beside" it; code mode's hold refuses outright; a box
with no ledger refuses; and a charge the ledger refuses never leaves a row behind.
"""

from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator

import pytest

from jbrain.llm import engine as engines
from jbrain.llm import local_catalog
from jbrain.llm.admission import (
    KIND_CODER,
    Decision,
    Layer,
    Outcome,
    Phase,
    Pool,
    Reservation,
)
from jbrain.llm.ledger import Charge
from jbrain.llm.residency import ResidencyCoordinator, ResidencyError, ResidencyWiring
from tests.alt_gufo import ALT_GUFO_ID
from tests.unit.fakes import FakeLocalGateway

FLASH = local_catalog.GUFO_FLASH_NEXT_ID
SMALL = local_catalog.GUFO_QWEN4_ID
NAME = "coder:abcdefghijk"


@pytest.fixture(autouse=True)
def _serve_flash() -> None:
    # Gufo serves the selected model; these tests have Flash-Next be it.
    local_catalog.set_gufo_selection(FLASH)


class Ledger:
    def __init__(self, rows: list[Reservation], free_gb: float, *, admit: bool = True) -> None:
        self.rows = rows
        self.pool = Pool(total_gb=121.0, reserve_gb=6.0, measured_free_gb=free_gb)
        self.admit = admit
        self.charged: list[tuple[str, float, str]] = []
        self.discharged: list[str | None] = []

    async def pools(self) -> tuple[Pool, Pool]:
        return self.pool, self.pool

    async def live(self) -> list[Reservation]:
        return list(self.rows)

    async def charge(self, name: str, *, host_gb: float, device_gb: float, kind: str) -> Charge:
        self.charged.append((name, host_gb, kind))
        if self.admit:
            return Charge(Decision(Outcome.ADMIT, "fits", None), "inst-1")
        # Shadow mode: refused, and the row written anyway.
        return Charge(Decision(Outcome.DEFERRED, "no room", Layer.HOST), "inst-shadow")

    async def discharge(self, instance_id: str | None) -> None:
        self.discharged.append(instance_id)


def _row(served: str, gb: float) -> Reservation:
    return Reservation(f"{served}-row", served, Phase.RESIDENT, gb, gb)


def _coord(
    gw: FakeLocalGateway,
    ledger: Ledger | None,
    *,
    engine: engines.Engine | None = None,
    held: frozenset[str] = frozenset(),
    box_lock: bool = False,
) -> tuple[ResidencyCoordinator, list[str]]:
    locked: list[str] = []

    async def engine_loader() -> engines.Engine:
        assert engine is not None
        return engine

    async def hold_loader() -> frozenset[str]:
        return held

    @contextlib.asynccontextmanager
    async def lock() -> AsyncIterator[None]:
        locked.append("in")
        yield
        locked.append("out")

    return (
        ResidencyCoordinator(
            gw,
            ResidencyWiring.inert(
                enabled=True,
                free_ram_fraction=0.05,
                ledger=ledger,  # type: ignore[arg-type]
                engine_loader=engine_loader if engine is not None else None,
                hold_loader=hold_loader,
                box_lock=lock if box_lock else None,
            ),
        ),
        locked,
    )


async def test_it_fits_beside_what_is_resident_with_no_eviction() -> None:
    gw = FakeLocalGateway(running={FLASH})
    ledger = Ledger([_row(FLASH, 80.0)], free_gb=30.0)
    coord, _ = _coord(gw, ledger, engine=engines.GUFO)
    assert await coord.admit_reservation(NAME, host_gb=6.25, device_gb=6.25) == "inst-1"
    assert ledger.charged == [(NAME, 6.25, KIND_CODER)] and gw.unloaded == []


async def test_an_idle_model_is_evicted_to_admit_a_sandbox() -> None:
    gw = FakeLocalGateway(running={SMALL})
    ledger = Ledger([_row(SMALL, 110.0)], free_gb=4.0)
    coord, locked = _coord(gw, ledger, box_lock=True)
    assert await coord.admit_reservation(NAME, host_gb=6.25, device_gb=6.25) == "inst-1"
    assert gw.unloaded == [SMALL]
    assert locked == ["in", "out"]


async def test_the_active_engine_model_is_never_the_victim() -> None:
    gw = FakeLocalGateway(running={FLASH})
    ledger = Ledger([_row(FLASH, 110.0)], free_gb=4.0)
    coord, _ = _coord(gw, ledger, engine=engines.GUFO)
    with pytest.raises(ResidencyError, match=f"not enough memory beside {FLASH}"):
        await coord.admit_reservation(NAME, host_gb=6.25, device_gb=6.25)
    assert gw.unloaded == [] and ledger.charged == []


async def test_a_model_a_live_session_holds_is_protected() -> None:
    gw = FakeLocalGateway(running={SMALL})
    ledger = Ledger([_row(SMALL, 110.0)], free_gb=4.0)
    coord, _ = _coord(gw, ledger)
    with pytest.raises(ResidencyError, match="beside"):
        await coord.admit_reservation(NAME, host_gb=6.25, device_gb=6.25, protect={SMALL})
    assert gw.unloaded == []


async def test_a_foreign_resident_model_is_sized_by_the_catalog() -> None:
    gw = FakeLocalGateway(running={"some-unlisted-model"})
    ledger = Ledger([], free_gb=2.0)
    coord, _ = _coord(gw, ledger)
    # Unlisted: sized 0, so evicting it frees nothing on paper and the plan still refuses.
    with pytest.raises(ResidencyError, match="not enough memory for"):
        await coord.admit_reservation(NAME, host_gb=6.25, device_gb=6.25)


async def test_a_box_hold_refuses_outright() -> None:
    gw = FakeLocalGateway(running=set())
    coord, _ = _coord(gw, Ledger([], free_gb=100.0), held=frozenset({FLASH}))
    with pytest.raises(ResidencyError, match="The box is held for"):
        await coord.admit_reservation(NAME, host_gb=6.25, device_gb=6.25)


async def test_no_ledger_or_a_disabled_box_refuses() -> None:
    coord, _ = _coord(FakeLocalGateway(), None)
    with pytest.raises(ResidencyError, match="ledger"):
        await coord.admit_reservation(NAME, host_gb=6.25, device_gb=6.25)
    off = ResidencyCoordinator(FakeLocalGateway(), ResidencyWiring.inert(enabled=False))
    with pytest.raises(ResidencyError):
        await off.admit_reservation(NAME, host_gb=6.25, device_gb=6.25)


async def test_a_refused_charge_releases_the_shadow_row() -> None:
    ledger = Ledger([], free_gb=100.0, admit=False)
    coord, _ = _coord(FakeLocalGateway(running=set()), ledger)
    with pytest.raises(ResidencyError, match="no room"):
        await coord.admit_reservation(NAME, host_gb=6.25, device_gb=6.25)
    assert ledger.discharged == ["inst-shadow"]


async def test_an_unreadable_capacity_still_plans() -> None:
    ledger = Ledger([], free_gb=100.0)
    ledger.pool = Pool(total_gb=None, reserve_gb=6.0, measured_free_gb=100.0)
    coord, _ = _coord(FakeLocalGateway(running=set()), ledger)
    assert await coord.admit_reservation(NAME, host_gb=6.25, device_gb=6.25) == "inst-1"


def test_flash_is_the_pooled_sole_model() -> None:
    sole = local_catalog.sole_model(engines.GUFO)
    assert sole is not None and sole.served_model == FLASH


@pytest.mark.usefixtures("alt_gufo_model")
async def test_only_as_many_models_as_needed_are_evicted_biggest_first() -> None:
    tiny = ALT_GUFO_ID
    gw = FakeLocalGateway(running={SMALL, tiny})
    ledger = Ledger([_row(SMALL, 100.0), _row(tiny, 2.0)], free_gb=12.0)
    coord, _ = _coord(gw, ledger)
    await coord.admit_reservation(NAME, host_gb=6.25, device_gb=6.25)
    assert gw.unloaded == [SMALL]
