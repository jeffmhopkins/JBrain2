"""Migration 0407 against real Postgres: an `on_place` task reads the owner's own fence
crossings (`location.geofence_transition` events) once each, through its cursor.

A crossing before the task existed is not its to read; another device's, another place's or
the other direction's never matches; a read crossing is spent; re-aiming the task starts it
over from now; a place task without a place is refused by the CHECK; a run can record the
`place` trigger.
"""

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain.auth import service
from jbrain.auth.repo import SqlAuthRepo
from jbrain.db.session import SessionContext, scoped_session
from jbrain.tasks.allowances import TaskAllowances
from jbrain.tasks.repo import Crossing, TaskRepo, TaskRunRepo
from jbrain.workflow import events as wf_events
from tests.conftest import docker_available
from tests.integration.test_rls import OWNER, database_url  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

HOME = str(uuid.uuid4())
WORK = str(uuid.uuid4())
PHONE = str(uuid.uuid4())
OTHER = str(uuid.uuid4())


@pytest.fixture
async def maker(database_url: str) -> AsyncIterator[async_sessionmaker]:  # noqa: F811
    engine: AsyncEngine = create_async_engine(database_url, poolclass=NullPool)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


async def _owner(maker: async_sessionmaker) -> SessionContext:
    await service.rotate_owner_key(SqlAuthRepo(maker))
    async with scoped_session(maker, OWNER) as s:
        pid = (
            await s.execute(
                text(
                    "SELECT id FROM app.principals WHERE kind = 'owner'"
                    " ORDER BY created_at DESC LIMIT 1"
                )
            )
        ).scalar_one()
    return SessionContext(principal_id=str(pid), principal_kind="owner")


async def _cross(
    maker: async_sessionmaker,
    *,
    place: str,
    transition: str,
    subject: str,
    at: datetime,
    captured: datetime | None = None,
) -> None:
    eid = await wf_events.emit_event(
        maker,
        wf_events.SYSTEM_CTX,
        type="location.geofence_transition",
        domain_code="location",
        payload={
            "subject_id": subject,
            "place_geofence_id": str(uuid.uuid4()),
            "place_entity_id": place,
            "transition": transition,
            "captured_at": (captured or at).isoformat(),
        },
    )
    assert eid is not None
    async with scoped_session(maker, wf_events.SYSTEM_CTX) as s:
        await s.execute(
            text("UPDATE app.events SET occurred_at = :at WHERE id = CAST(:id AS uuid)"),
            {"at": at, "id": eid},
        )


async def _place_task(repo: TaskRepo, owner: SessionContext, *, now: datetime, **over: object):  # type: ignore[no-untyped-def]
    fields: dict[str, object] = dict(
        name="Dad's home",
        prompt="say so",
        agent="jerv",
        domain_scopes=[],
        schedule_kind="on_place",
        schedule_freq=None,
        schedule_days=[],
        schedule_time=None,
        run_at=None,
        timezone="UTC",
        allowances=TaskAllowances(tools_on=("location",)),
        place_entity_id=HOME,
        place_transition="enter",
        now=now,
    )
    fields.update(over)
    return await repo.create(owner, **fields)  # type: ignore[arg-type]


async def test_a_place_task_reads_each_of_the_owners_crossings_once(
    maker: async_sessionmaker,
) -> None:
    owner = await _owner(maker)
    repo = TaskRepo(maker)
    t0 = datetime.now(UTC) - timedelta(hours=1)
    await _cross(maker, place=HOME, transition="enter", subject=PHONE, at=t0 - timedelta(minutes=5))
    task = await _place_task(repo, owner, now=t0)
    assert task.next_run_at is None and task.place_entity_id == HOME

    # Before the task: not its to read. And nothing that doesn't match.
    await _cross(maker, place=WORK, transition="enter", subject=PHONE, at=t0 + timedelta(minutes=1))
    await _cross(maker, place=HOME, transition="exit", subject=PHONE, at=t0 + timedelta(minutes=2))
    await _cross(maker, place=HOME, transition="enter", subject=OTHER, at=t0 + timedelta(minutes=3))
    assert await repo.claim_crossings(owner, subjects=[PHONE]) == []

    arrived = t0 + timedelta(minutes=10)
    await _cross(maker, place=HOME, transition="enter", subject=PHONE, at=arrived)
    (crossing,) = await repo.claim_crossings(owner, subjects=[PHONE])
    assert crossing.task.id == task.id and crossing.at == arrived
    assert await repo.claim_crossings(owner, subjects=[PHONE]) == []  # spent

    # Two quick crossings read as one: the newest.
    await _cross(
        maker, place=HOME, transition="enter", subject=PHONE, at=t0 + timedelta(minutes=20)
    )
    await _cross(
        maker, place=HOME, transition="enter", subject=PHONE, at=t0 + timedelta(minutes=21)
    )
    (latest,) = await repo.claim_crossings(owner, subjects=[PHONE])
    assert latest.at == t0 + timedelta(minutes=21)

    # A device list that's empty reads nothing; a disabled task reads nothing.
    await _cross(
        maker, place=HOME, transition="enter", subject=PHONE, at=t0 + timedelta(minutes=30)
    )
    assert await repo.claim_crossings(owner, subjects=[]) == []
    await repo.update(owner, task.id, enabled=False)
    assert await repo.claim_crossings(owner, subjects=[PHONE]) == []
    # Switched back on, it reads from then, so the one made while off is not fired late.
    await repo.update(owner, task.id, enabled=True)
    assert await repo.claim_crossings(owner, subjects=[PHONE]) == []


async def test_re_aiming_a_place_task_starts_it_over(maker: async_sessionmaker) -> None:
    owner = await _owner(maker)
    repo = TaskRepo(maker)
    t0 = datetime.now(UTC) - timedelta(hours=2)
    task = await _place_task(repo, owner, now=t0)
    await _cross(maker, place=WORK, transition="exit", subject=PHONE, at=t0 + timedelta(minutes=5))
    await repo.update(owner, task.id, place_entity_id=WORK, place_transition="exit")
    # The crossing came before it was aimed at Work.
    assert await repo.claim_crossings(owner, subjects=[PHONE]) == []
    info = await repo.get(owner, task.id)
    assert info is not None and info.place_entity_id == WORK and info.place_transition == "exit"


async def test_a_place_task_needs_a_place_and_a_run_can_say_place(
    maker: async_sessionmaker,
) -> None:
    owner = await _owner(maker)
    repo = TaskRepo(maker)
    with pytest.raises(IntegrityError):
        await _place_task(repo, owner, now=datetime.now(UTC), place_entity_id=None)
    task = await _place_task(repo, owner, now=datetime.now(UTC))
    run = await TaskRunRepo(maker).start(
        owner,
        task_id=task.id,
        principal_id=owner.principal_id,
        session_id=None,
        run_id=None,
        trigger="place",
    )
    assert run
    # Owner-only, like every task row.
    token = SessionContext(principal_kind="capability_token", domain_scopes=("location",))
    assert await repo.claim_crossings(token, subjects=[PHONE]) == []


async def test_a_fix_dated_ahead_by_the_phone_is_timed_by_when_the_box_heard_it(
    maker: async_sessionmaker,
) -> None:
    owner = await _owner(maker)
    repo = TaskRepo(maker)
    t0 = datetime.now(UTC) - timedelta(hours=2)
    shop = str(uuid.uuid4())  # its own place, so the other tests' armed tasks stay out
    await _place_task(repo, owner, now=t0, place_entity_id=shop)
    heard = t0 + timedelta(minutes=1)
    await _cross(
        maker,
        place=shop,
        transition="enter",
        subject=PHONE,
        at=heard,
        captured=heard + timedelta(days=1),
    )
    (crossing,) = await repo.claim_crossings(owner, subjects=[PHONE])
    assert crossing.at == heard


async def test_a_rule_is_stored_and_a_crossing_can_wait_on_it(
    maker: async_sessionmaker,
) -> None:
    owner = await _owner(maker)
    repo = TaskRepo(maker)
    t0 = datetime.now(UTC) - timedelta(minutes=5)
    rule = {"all": [{"kind": "tile", "tile": "keys-tile", "is": "behind"}]}
    task = await _place_task(
        repo, owner, now=t0, place_entity_id=str(uuid.uuid4()), conditions=rule
    )
    assert task.conditions == rule

    left = Crossing(task=task, place_name="Home", at=t0, tile_name=None, event_at=t0)
    await repo.hold(owner, task.id, left)
    # Only times are kept on the task row; the names stay behind the location firewall.
    async with scoped_session(maker, owner) as s:
        kept = (
            await s.execute(
                text("SELECT place_pending FROM app.tasks WHERE id = CAST(:id AS uuid)"),
                {"id": task.id},
            )
        ).scalar_one()
    assert set(kept) == {"at", "event_at"}
    (held,) = [c for c in await repo.held(owner) if c.task.id == task.id]
    assert held.at == t0 and held.event_at == t0
    # An edit to the rule drops the waiting crossing: it was judged by the old one.
    await repo.update(owner, task.id, conditions=None)
    assert [c for c in await repo.held(owner) if c.task.id == task.id] == []


async def test_only_the_phone_hearing_a_tile_after_the_crossing_counts(
    maker: async_sessionmaker,
) -> None:
    owner = await _owner(maker)
    repo = TaskRepo(maker)
    left = datetime.now(UTC) - timedelta(minutes=2)
    async with scoped_session(maker, owner) as s:
        for tile, source, at in (
            ("keys-a", "phone", left + timedelta(seconds=40)),  # came along
            ("keys-b", "box", left + timedelta(seconds=40)),  # the box hears what stays
            ("keys-c", "phone", left - timedelta(minutes=5)),  # heard before leaving
        ):
            await s.execute(
                text(
                    "INSERT INTO app.tile_sightings (tile_uuid, source, first_at, last_at)"
                    " VALUES (:t, :s, :at, :at)"
                ),
                {"t": tile, "s": source, "at": at},
            )
    heard = await repo.phone_heard(owner, ["keys-a", "keys-b", "keys-c"], since=left)
    assert heard == {"keys-a"}
    # A narrowed session, even one holding the location scope, reads no Tile.
    token = SessionContext(principal_kind="capability_token", domain_scopes=("location",))
    assert await repo.phone_heard(token, ["keys-a"], since=left) == set()


async def test_how_far_the_phones_uploads_have_caught_up(maker: async_sessionmaker) -> None:
    owner = await _owner(maker)
    repo = TaskRepo(maker)
    left = datetime.now(UTC) - timedelta(minutes=10)
    assert await repo.phone_reported_until(owner, [], since=left) is None
    assert await repo.phone_reported_until(owner, ["not-a-uuid"], since=left) is None
    assert await repo.phone_reported_until(owner, [str(uuid.uuid4())], since=left) is None
