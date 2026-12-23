"""Migration 0368 against real Postgres: the sharing switch's firewall, the phone's link to a
location history, and fixes from the app landing in it (docs/plans/ANDROID_APP_PLAN.md L)."""

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain.agent.session import read_context
from jbrain.db.session import SessionContext, device_context, scoped_session
from jbrain.locations import SqlLocationRepo
from jbrain.locations.appsource import SqlAppSource
from jbrain.locations.ingest import ingest_location
from jbrain.owner_tunnel.devices import SqlOwnerDeviceRepo
from tests.conftest import docker_available
from tests.integration.test_rls import OWNER, database_url  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)


@pytest.fixture
async def maker(database_url: str) -> AsyncIterator[async_sessionmaker]:  # noqa: F811
    engine: AsyncEngine = create_async_engine(database_url, poolclass=NullPool)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


async def _owner(maker: async_sessionmaker) -> SessionContext:
    pid = str(uuid.uuid4())
    async with scoped_session(maker, OWNER) as s:
        await s.execute(
            text("INSERT INTO app.principals (id, kind, key_hash) VALUES (:p, 'owner', :kh)"),
            {"p": pid, "kh": uuid.uuid4().hex},
        )
    return SessionContext(principal_id=pid, principal_kind="owner")


async def _phone(maker: async_sessionmaker, label: str = "Pixel") -> str:
    device = await SqlOwnerDeviceRepo(maker).create(label, uuid.uuid4().hex * 2, b"k")
    return device.id


async def _old_tracker(maker: async_sessionmaker, *, revoked: bool) -> str:
    sid = str(uuid.uuid4())
    async with scoped_session(maker, OWNER) as s:
        await s.execute(
            text("INSERT INTO app.subjects (id, display_name, kind) VALUES (:s, 'old', 'device')"),
            {"s": sid},
        )
        await s.execute(
            text(
                "INSERT INTO app.principals (id, kind, subject_id, key_hash, revoked_at)"
                " VALUES (gen_random_uuid(), 'device_key', :s, :kh, :r)"
            ),
            {"s": sid, "kh": uuid.uuid4().hex, "r": NOW if revoked else None},
        )
    return sid


async def _count(maker: async_sessionmaker, ctx: SessionContext, sql: str, args: dict) -> int:
    async with scoped_session(maker, ctx) as s:
        return (await s.execute(text(sql), args)).scalar_one()


async def test_the_switch_is_the_full_owners_alone(maker: async_sessionmaker) -> None:
    owner = await _owner(maker)
    source = SqlAppSource(maker)
    await source.set_sharing(owner, "off", None, NOW)
    one = "SELECT count(*) FROM app.location_sharing WHERE principal_id = cast(:p AS uuid)"
    args = {"p": owner.principal_id}
    assert await _count(maker, owner, one, args) == 1
    narrowed = read_context(owner.principal_id, ("location",))
    assert await _count(maker, narrowed, one, args) == 0
    phone_sid = await _old_tracker(maker, revoked=False)
    assert await _count(maker, device_context(owner.principal_id, phone_sid), one, args) == 0
    token = SessionContext(principal_kind="capability_token", domain_scopes=("location",))
    assert await _count(maker, token, one, args) == 0
    with pytest.raises(ProgrammingError):
        async with scoped_session(maker, narrowed) as s:
            await s.execute(
                text(
                    "UPDATE app.location_sharing SET state = 'on'"
                    " WHERE principal_id = cast(:p AS uuid)"
                ),
                args,
            )
            # An UPDATE RLS hides is a no-op, so prove the write path with an INSERT too.
            await s.execute(
                text(
                    "INSERT INTO app.location_sharing (principal_id, state)"
                    " VALUES (cast(:p AS uuid), 'on')"
                ),
                {"p": str(uuid.uuid4())},
            )


async def test_the_switch_remembers_the_pause(maker: async_sessionmaker) -> None:
    owner = await _owner(maker)
    source = SqlAppSource(maker)
    assert (await source.sharing(owner, NOW)).state == "on"
    paused = await source.set_sharing(owner, "paused", NOW + timedelta(hours=1), NOW)
    assert paused.last_pause_from == NOW
    # Extending a pause keeps when it began.
    longer = await source.set_sharing(
        owner, "paused", NOW + timedelta(hours=3), NOW + timedelta(minutes=5)
    )
    assert longer.last_pause_from == NOW
    back = await source.set_sharing(owner, "on", None, NOW + timedelta(hours=2))
    assert (back.last_pause_from, back.last_pause_to) == (NOW, NOW + timedelta(hours=2))
    assert not back.allows(NOW + timedelta(minutes=30))
    assert back.allows(NOW + timedelta(hours=2, minutes=1))
    # A pause that ran out reads as on, with its end as the pause's end.
    await source.set_sharing(owner, "paused", NOW + timedelta(hours=4), NOW + timedelta(hours=3))
    later = await source.sharing(owner, NOW + timedelta(hours=5))
    assert later.state == "on" and later.last_pause_to == NOW + timedelta(hours=4)


async def test_a_phone_continues_the_one_live_old_tracker(maker: async_sessionmaker) -> None:
    owner = await _owner(maker)
    source = SqlAppSource(maker)
    # The test database is shared by the module; clear the link candidates other tests left.
    async with scoped_session(maker, OWNER) as s:
        await s.execute(
            text(
                "UPDATE app.principals SET revoked_at = now()"
                " WHERE kind = 'device_key' AND revoked_at IS NULL"
            )
        )
    await _old_tracker(maker, revoked=True)
    live = await _old_tracker(maker, revoked=False)
    phone = await _phone(maker)
    assert await source.subject_for(owner, phone, "Pixel") == live
    # Linked once; asked again it keeps the link.
    assert await source.subject_for(owner, phone, "Pixel") == live
    # A second phone can't take the same history, so it starts its own.
    other = await _phone(maker, "Tablet")
    fresh = await source.subject_for(owner, other, "Tablet")
    assert fresh != live
    links = await source.links(owner)
    assert links[live].owner_device_id == phone and links[fresh].label == "Tablet"
    # The owner can move a phone off a history, and not onto one another phone holds.
    assert not await source.relink(owner, other, live)
    assert await source.relink(owner, other, None)
    assert fresh not in await source.links(owner)
    # No other context links anything.
    narrowed = read_context(owner.principal_id, ("location",))
    assert await source.links(narrowed) == {}


async def test_fixes_from_the_app_land_in_the_linked_history(maker: async_sessionmaker) -> None:
    owner = await _owner(maker)
    source = SqlAppSource(maker)
    phone = await _phone(maker)
    sid = await source.subject_for(owner, phone, "Pixel")
    repo = SqlLocationRepo(maker)
    body = {"_type": "location", "lat": 35.2, "lon": -80.8, "tst": int(NOW.timestamp()), "acc": 5}
    assert owner.principal_id is not None
    assert await ingest_location(
        repo, maker, principal_id=owner.principal_id, subject_id=sid, body=body
    )
    assert not await ingest_location(
        repo, maker, principal_id=owner.principal_id, subject_id=sid, body=body
    )
    fixes = await repo.fixes(
        owner,
        subject_id=sid,
        since=NOW - timedelta(minutes=1),
        until=NOW + timedelta(minutes=1),
        limit=10,
    )
    assert len(fixes) == 1
    await source.save_report(owner, phone, {"background_ok": False, "queued": 3}, NOW)
    link = (await source.links(owner))[sid]
    assert link.report == {"background_ok": False, "queued": 3} and link.report_at == NOW


async def test_a_phone_never_continues_someone_elses_tracker(maker: async_sessionmaker) -> None:
    owner = await _owner(maker)
    async with scoped_session(maker, OWNER) as s:
        await s.execute(
            text(
                "UPDATE app.principals SET revoked_at = now()"
                " WHERE kind = 'device_key' AND revoked_at IS NULL"
            )
        )
    theirs = await _old_tracker(maker, revoked=False)
    device, person, note = (str(uuid.uuid4()) for _ in range(3))
    async with scoped_session(maker, OWNER) as s:
        await s.execute(
            text(
                "INSERT INTO app.entities (id, kind, canonical_name, status, subject_id,"
                " domain_code) VALUES (:d, 'Device', 'Tablet', 'confirmed', :s, 'general'),"
                " (:p, 'Person', 'Quorra', 'confirmed', NULL, 'general')"
            ),
            {"d": device, "s": theirs, "p": person},
        )
        await s.execute(
            text(
                "INSERT INTO app.notes (id, client_id, domain_code, body)"
                " VALUES (:n, :c, 'general', 'Quorra has the tablet')"
            ),
            {"n": note, "c": f"loc-{note}"},
        )
        await s.execute(
            text(
                "INSERT INTO app.facts"
                " (id, entity_id, predicate, kind, statement, assertion, object_entity_id,"
                "  reported_at, note_id, extractor, prompt_version, domain_code, status)"
                " VALUES (gen_random_uuid(), :d, 'operatedBy', 'relationship', 'Quorra uses it',"
                "  'asserted', :p, now(), :n, 'test', 'v1', 'general', 'active')"
            ),
            {"d": device, "p": person, "n": note},
        )
    phone = await _phone(maker)
    # The one live key is Quorra's tablet: the owner's phone starts a history of its own.
    sid = await SqlAppSource(maker).subject_for(owner, phone, "Pixel")
    assert sid != theirs


async def test_the_app_phone_is_one_of_the_owners_devices(maker: async_sessionmaker) -> None:
    from jbrain.devices.repo import SqlDeviceRepo

    owner = await _owner(maker)
    phone = await _phone(maker)
    sid = await SqlAppSource(maker).subject_for(owner, phone, "Pixel")
    # Operated by nothing in the graph, it is still the owner's, for jerv's self tools.
    assert sid in await SqlDeviceRepo(maker).owner_device_subjects(owner)
    # A narrowed session isn't handed the phone's history.
    narrowed = read_context(owner.principal_id, ("health",))
    assert sid not in await SqlDeviceRepo(maker).owner_device_subjects(narrowed)


async def test_an_old_tracker_follows_the_owners_switch(maker: async_sessionmaker) -> None:
    from jbrain.locations.appsource import owner_allows

    owner = await _owner(maker)

    class Auth:
        async def find_active_owner(self) -> object:
            return type("P", (), {"id": owner.principal_id})()

    source = SqlAppSource(maker)
    await source.set_sharing(owner, "paused", NOW + timedelta(hours=1), NOW)
    assert not await owner_allows(maker, Auth(), NOW + timedelta(minutes=5), NOW)
    await source.set_sharing(owner, "on", None, NOW + timedelta(minutes=10))
    # Captured during the pause and sent after it: still dropped.
    later = NOW + timedelta(minutes=20)
    assert not await owner_allows(maker, Auth(), NOW + timedelta(minutes=5), later)
    assert await owner_allows(maker, Auth(), NOW + timedelta(minutes=15), later)

    class Nobody:
        async def find_active_owner(self) -> None:
            return None

    assert await owner_allows(maker, Nobody(), NOW, NOW)
