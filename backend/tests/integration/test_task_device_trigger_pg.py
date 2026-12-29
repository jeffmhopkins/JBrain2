"""Migration 0423 against real Postgres: an `on_device` task reads its watched device's
history (`app.lan_device_spans`) once per change, through its cursor.

A change before the task existed is not its to read; another device's or the other
direction's never matches; a read change is spent; re-aiming or re-enabling the task starts it
over from now; a device no longer watched leaves the task in place but never firing; a device
task without a direction, or naming a device that isn't watched, is refused by the database; a
run can record the `device` trigger; and the history stays behind the location firewall, so
only a full owner's session claims anything.
"""

import secrets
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
from jbrain.lanwatch.devices import Device, SqlLanDevices
from jbrain.tasks.allowances import TaskAllowances
from jbrain.tasks.repo import DeviceChange, TaskInfo, TaskRepo, TaskRunRepo
from tests.conftest import docker_available
from tests.integration.test_rls import OWNER, database_url  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]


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


def _mac() -> str:
    # The module's tests share one database and the MAC is unique, so each makes its own.
    return "02:" + ":".join(f"{b:02x}" for b in secrets.token_bytes(5))


async def _watched(store: SqlLanDevices, owner: SessionContext, name: str) -> Device:
    return await store.add(owner, name=name, mac=_mac())


async def _fresh(store: SqlLanDevices, owner: SessionContext, d: Device) -> Device:
    got = await store.get(owner, d.id)
    assert got is not None
    return got


async def _online(store: SqlLanDevices, owner: SessionContext, d: Device, at: datetime) -> Device:
    await store.seen(owner, await _fresh(store, owner, d), ip="192.168.1.54", at=at)
    return await _fresh(store, owner, d)


async def _offline(store: SqlLanDevices, owner: SessionContext, d: Device, at: datetime) -> None:
    await store.gone(owner, await _fresh(store, owner, d), at=at)


async def _device_task(  # type: ignore[no-untyped-def]
    repo: TaskRepo, owner: SessionContext, *, now: datetime, **over: object
):
    fields: dict[str, object] = dict(
        name="Phone left",
        prompt="say so",
        agent="jerv",
        domain_scopes=[],
        schedule_kind="on_device",
        schedule_freq=None,
        schedule_days=[],
        schedule_time=None,
        run_at=None,
        timezone="UTC",
        allowances=TaskAllowances(tools_on=("location",)),
        device_transition="offline",
        now=now,
    )
    fields.update(over)
    return await repo.create(owner, **fields)  # type: ignore[arg-type]


async def _claimed(repo: TaskRepo, ctx: SessionContext, task: TaskInfo) -> list[DeviceChange]:
    # Earlier tests' tasks are still armed in the shared database; each test reads its own.
    return [c for c in await repo.claim_device_changes(ctx) if c.task.id == task.id]


async def test_a_device_task_reads_each_change_of_its_device_once(
    maker: async_sessionmaker,
) -> None:
    owner = await _owner(maker)
    repo, store = TaskRepo(maker), SqlLanDevices(maker)
    t0 = datetime.now(UTC) - timedelta(hours=1)
    phone = await _watched(store, owner, "Jeff's Pixel")
    other = await _watched(store, owner, "The TV")
    # A stretch before either task: not theirs to read.
    await _online(store, owner, phone, t0 - timedelta(minutes=20))
    await _offline(store, owner, phone, t0 - timedelta(minutes=10))
    left = await _device_task(repo, owner, now=t0, device_id=phone.id)
    back = await _device_task(repo, owner, now=t0, device_id=phone.id, device_transition="online")
    assert left.next_run_at is None and left.device_id == phone.id
    assert await _claimed(repo, owner, left) == [] and await _claimed(repo, owner, back) == []

    # Another device's comings and goings never match.
    await _online(store, owner, other, t0 + timedelta(minutes=1))
    await _offline(store, owner, other, t0 + timedelta(minutes=8))
    assert await _claimed(repo, owner, left) == [] and await _claimed(repo, owner, back) == []

    # The phone comes back: the online task reads it, the offline one doesn't.
    on_at = t0 + timedelta(minutes=10)
    await _online(store, owner, phone, on_at)
    seen = await _online(store, owner, phone, on_at + timedelta(seconds=30))
    (came,) = await _claimed(repo, owner, back)
    assert came.device_name == "Jeff's Pixel" and came.noticed_at == on_at
    assert came.last_seen_at == seen.last_seen_at
    assert await _claimed(repo, owner, back) == []  # spent
    assert await _claimed(repo, owner, left) == []

    # It leaves: closed at when the box decided, last seen when it really went.
    off_at = t0 + timedelta(minutes=16)
    await _offline(store, owner, phone, off_at)
    (went,) = await _claimed(repo, owner, left)
    assert went.noticed_at == off_at and went.last_seen_at == on_at + timedelta(seconds=30)
    assert went.offline_after_s == phone.offline_after_s
    assert await _claimed(repo, owner, left) == []

    # Off and on twice before a tick reads it: the newest one.
    await _online(store, owner, phone, t0 + timedelta(minutes=20))
    await _offline(store, owner, phone, t0 + timedelta(minutes=22))
    await _online(store, owner, phone, t0 + timedelta(minutes=24))
    await _offline(store, owner, phone, t0 + timedelta(minutes=26))
    (latest,) = await _claimed(repo, owner, left)
    assert latest.noticed_at == t0 + timedelta(minutes=26)

    # A change made while the task is paused isn't read after it is switched back on, but the
    # next one is.
    await repo.update(owner, back.id, enabled=False)
    await _online(store, owner, phone, t0 + timedelta(minutes=30))
    assert await _claimed(repo, owner, back) == []
    await repo.update(owner, back.id, enabled=True)
    assert await _claimed(repo, owner, back) == []
    await _offline(store, owner, phone, datetime.now(UTC) + timedelta(seconds=5))
    again = datetime.now(UTC) + timedelta(seconds=10)
    await _online(store, owner, phone, again)
    (resumed,) = await _claimed(repo, owner, back)
    assert resumed.noticed_at == again and resumed.offline_after_s == phone.offline_after_s


async def test_re_aiming_a_device_task_starts_it_over(maker: async_sessionmaker) -> None:
    owner = await _owner(maker)
    repo, store = TaskRepo(maker), SqlLanDevices(maker)
    t0 = datetime.now(UTC) - timedelta(hours=2)
    phone = await _watched(store, owner, "Phone")
    tv = await _watched(store, owner, "TV")
    task = await _device_task(repo, owner, now=t0, device_id=phone.id)
    await _online(store, owner, tv, t0 + timedelta(minutes=1))
    await _offline(store, owner, tv, t0 + timedelta(minutes=5))
    await repo.update(owner, task.id, device_id=tv.id)
    # The change came before it was aimed at the TV.
    assert await _claimed(repo, owner, task) == []
    info = await repo.get(owner, task.id)
    assert info is not None and info.device_id == tv.id and info.device_transition == "offline"
    # A plain edit of its prompt keeps its place in the history.
    later = datetime.now(UTC) + timedelta(seconds=5)
    await _online(store, owner, tv, later)
    await _offline(store, owner, tv, later + timedelta(seconds=90))
    await repo.update(owner, task.id, prompt="say it louder")
    (change,) = await _claimed(repo, owner, task)
    assert change.task.prompt == "say it louder"


async def test_a_device_no_longer_watched_leaves_the_task_but_never_fires_it(
    maker: async_sessionmaker,
) -> None:
    owner = await _owner(maker)
    repo, store = TaskRepo(maker), SqlLanDevices(maker)
    t0 = datetime.now(UTC) - timedelta(minutes=30)
    phone = await _watched(store, owner, "Old phone")
    task = await _device_task(repo, owner, now=t0, device_id=phone.id)
    await _online(store, owner, phone, t0 + timedelta(minutes=1))
    await _offline(store, owner, phone, t0 + timedelta(minutes=5))
    assert await store.remove(owner, phone.id)
    info = await repo.get(owner, task.id)
    assert info is not None and info.device_id is None and info.prompt == "say so"
    assert await _claimed(repo, owner, task) == []


async def test_the_database_refuses_an_incomplete_device_task_and_a_run_can_say_device(
    maker: async_sessionmaker,
) -> None:
    owner = await _owner(maker)
    repo, store = TaskRepo(maker), SqlLanDevices(maker)
    phone = await _watched(store, owner, "Phone")
    now = datetime.now(UTC)
    with pytest.raises(IntegrityError):
        await _device_task(repo, owner, now=now, device_id=phone.id, device_transition=None)
    with pytest.raises(IntegrityError):  # not a watched device
        await _device_task(repo, owner, now=now, device_id="33333333-3333-4333-8333-333333333333")
    task = await _device_task(repo, owner, now=now, device_id=phone.id)
    run = await TaskRunRepo(maker).start(
        owner,
        task_id=task.id,
        principal_id=owner.principal_id,
        session_id=None,
        run_id=None,
        trigger="device",
    )
    assert run


async def test_only_a_full_owner_reads_a_devices_history(maker: async_sessionmaker) -> None:
    owner = await _owner(maker)
    repo, store = TaskRepo(maker), SqlLanDevices(maker)
    t0 = datetime.now(UTC) - timedelta(minutes=10)
    phone = await _watched(store, owner, "Phone")
    task = await _device_task(repo, owner, now=t0, device_id=phone.id)
    await _online(store, owner, phone, t0 + timedelta(minutes=1))
    await _offline(store, owner, phone, t0 + timedelta(minutes=6))
    # A narrowed owner reads the task row but not the history, so its cursor stays put.
    for scope in ("general", "location"):
        narrowed = SessionContext(
            principal_id=owner.principal_id,
            principal_kind="owner",
            domain_scopes=(scope,),
            owner_scoped=True,
        )
        assert await _claimed(repo, narrowed, task) == []
    token = SessionContext(principal_kind="capability_token", domain_scopes=("location",))
    assert await _claimed(repo, token, task) == []
    (change,) = await _claimed(repo, owner, task)
    assert change.noticed_at == t0 + timedelta(minutes=6)
