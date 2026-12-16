"""Migration 0278 against real Postgres: a Coder sandbox's charge (`kind = 'coder'`) is
counted by admission like any row, but the model reconcile and the TTL expiry leave it alone —
a running sandbox is never in llama-swap's `/running`, and a create outlives a load's PLANNED
TTL — while a worker restart (a second ledger) keeps it too. The Coder sweep owns it. The
column is a CHECK-ed text, and the owner-only RLS is the table's, unchanged."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain.coder import bookkeeping
from jbrain.coder.registry import CoderRegistry
from jbrain.db.session import SessionContext, scoped_session
from jbrain.llm.admission import KIND_CODER, KIND_SIDECAR, Outcome, Phase
from jbrain.llm.ledger import ReservationLedger
from tests.conftest import docker_available
from tests.integration.test_rls import database_url  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

OWNER = SessionContext(principal_kind="owner")
NON_OWNER = SessionContext(principal_kind="capability_token", domain_scopes=("general",))


@pytest.fixture
async def maker(database_url: str) -> AsyncIterator[async_sessionmaker]:  # noqa: F811
    engine: AsyncEngine = create_async_engine(database_url, poolclass=NullPool)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


@pytest.fixture(autouse=True)
def _a_121gb_box(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "jbrain.llm.ledger.read_memory_gb", lambda path="/proc/meminfo": (121.0, 0.0)
    )


@pytest.fixture(autouse=True)
async def _empty_ledger(maker: async_sessionmaker) -> AsyncIterator[None]:
    async with scoped_session(maker, OWNER) as session:
        await session.execute(text("DELETE FROM app.model_reservations"))
    yield


async def _kinds(maker: async_sessionmaker) -> list[tuple[str, str]]:
    async with scoped_session(maker, OWNER) as session:
        rows = await session.execute(
            text("SELECT served_model, kind FROM app.model_reservations ORDER BY served_model")
        )
        return [(r[0], r[1]) for r in rows]


async def test_kind_defaults_to_model_and_a_coder_charge_counts_in_admission(
    maker: async_sessionmaker,
) -> None:
    ledger = ReservationLedger(maker, source="api", shadow=False)
    model = await ledger.charge("gpt-oss-120b", host_gb=68.0, device_gb=68.0)
    sandbox = await ledger.charge(
        "coder:abcdefghijk", host_gb=40.0, device_gb=40.0, kind=KIND_CODER
    )
    assert model.instance_id and sandbox.instance_id
    assert await _kinds(maker) == [("coder:abcdefghijk", "coder"), ("gpt-oss-120b", "model")]
    # 68 + 40 of 115 usable: a 10 GB load no longer fits — the sandbox is never invisible.
    refused = await ledger.charge("qwen3.5-4b", host_gb=10.0, device_gb=10.0)
    assert refused.decision.outcome is Outcome.DEFERRED


async def test_reconcile_expiry_and_a_restart_leave_a_live_sandbox_charged(
    maker: async_sessionmaker,
) -> None:
    api = ReservationLedger(maker, source="api", shadow=False)
    sandbox = await api.charge("coder:abcdefghijk", host_gb=6.25, device_gb=6.25, kind=KIND_CODER)
    planned = await api.charge("coder:bbbbbbbbbbb", host_gb=6.25, device_gb=6.25, kind=KIND_CODER)
    assert sandbox.instance_id and planned.instance_id
    await api.advance(sandbox.instance_id, Phase.RESIDENT)

    # A worker restart reconciles against a /running with no sandbox in it.
    phantoms, foreign = await ReservationLedger(maker, source="worker").reconcile(set())
    assert phantoms == [] and foreign == []
    # An hour later the model TTL sweep would have taken a PLANNED model row.
    assert await api.sweep(now=datetime.now(UTC) + timedelta(hours=1)) == []
    assert len(await api.live()) == 2
    # Drain and discharge by served name are model-only lookups.
    assert await api.draining("coder:abcdefghijk") == []
    assert await api.discharge_model("coder:abcdefghijk") == 0
    rows = {r.served_model: r for r in await api.coder_rows()}
    assert rows["coder:abcdefghijk"].phase is Phase.RESIDENT
    assert rows["coder:bbbbbbbbbbb"].phase_at.tzinfo is not None


async def test_the_sweep_frees_a_lost_sandbox_after_a_reboot(maker: async_sessionmaker) -> None:
    ledger = ReservationLedger(maker, source="api", shadow=False)
    lost = await ledger.charge("coder:abcdefghijk", host_gb=6.25, device_gb=6.25, kind=KIND_CODER)
    assert lost.instance_id
    await ledger.advance(lost.instance_id, Phase.RESIDENT)

    async def empty() -> dict[str, list[object]]:
        return {"containers": [], "networks": []}

    released = await bookkeeping.sweep_orphans(ledger, empty, CoderRegistry())
    assert released == [lost.instance_id] and await ledger.live() == []


async def test_a_lost_coder_row_is_re_charged_as_coder(maker: async_sessionmaker) -> None:
    ledger = ReservationLedger(maker, source="api", shadow=False)
    charge = await ledger.charge("coder:abcdefghijk", host_gb=6.25, device_gb=6.25, kind=KIND_CODER)
    assert charge.instance_id
    async with scoped_session(maker, OWNER) as session:
        await session.execute(text("DELETE FROM app.model_reservations"))
    await ledger.advance(charge.instance_id, Phase.RESIDENT)
    assert await _kinds(maker) == [("coder:abcdefghijk", "coder")]


async def test_kind_is_checked(maker: async_sessionmaker) -> None:
    with pytest.raises(IntegrityError):
        async with scoped_session(maker, OWNER) as session:
            await session.execute(
                text(
                    "INSERT INTO app.model_reservations "
                    "(instance_id, served_model, phase, host_gb, device_gb, kind) "
                    "VALUES (gen_random_uuid(), 'x', 'planned', 1, 1, 'other')"
                )
            )


async def test_a_non_owner_cannot_see_coder_rows(maker: async_sessionmaker) -> None:
    ledger = ReservationLedger(maker, source="api", shadow=False)
    await ledger.charge("coder:abcdefghijk", host_gb=6.25, device_gb=6.25, kind=KIND_CODER)
    async with scoped_session(maker, NON_OWNER) as session:
        count = (
            await session.execute(text("SELECT count(*) FROM app.model_reservations"))
        ).scalar()
    assert count == 0


async def test_a_sidecar_charge_counts_and_only_the_ttl_collects_it(
    maker: async_sessionmaker,
) -> None:
    """Migration 0315: an AI check's row blocks an LLM load that would need its room, the
    startup reconcile leaves it, and a check that died with its row held is swept by the
    PLANNED TTL rather than shrinking the budget forever."""
    ledger = ReservationLedger(maker, source="api", shadow=False)
    model = await ledger.charge("gpt-oss-120b", host_gb=110.0, device_gb=110.0)
    check = await ledger.charge("aidetect", host_gb=3.5, device_gb=3.5, kind=KIND_SIDECAR)
    assert model.instance_id and check.instance_id
    assert ("aidetect", "sidecar") in await _kinds(maker)
    # 110 + 3.5 of 115 usable: a 2 GB load no longer fits while the check holds its row.
    assert (await ledger.charge("tiny", host_gb=2.0, device_gb=2.0)).decision.outcome is (
        Outcome.DEFERRED
    )
    assert await ledger.reconcile(set()) == ([], [])
    assert check.instance_id in {r.instance_id for r in await ledger.live()}
    swept = await ledger.sweep(now=datetime.now(UTC) + timedelta(hours=1))
    assert check.instance_id in swept
