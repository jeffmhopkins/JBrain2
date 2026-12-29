"""Migration 0409 against real Postgres: a Tile's arrive/leave at saved places, and a task
fired by one (docs/plans/TILE_TRACKERS_PLAN.md T6).

`app.tile_place_state` takes the location firewall (CLAUDE.md rule 3), so only a full owner
reads or writes it. A placed hearing inside a fence is an arrival, one past the buffer a
departure; the box puts a Tile at Home; the box's silence takes it away from Home only; and an
`on_place` task aimed at a Tile reads that Tile's crossings, never the phone's.
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker

from jbrain.db.session import SessionContext, device_context, scoped_session
from jbrain.tasks.allowances import TaskAllowances
from jbrain.tasks.repo import TaskRepo
from jbrain.tile_trackers.places import AWAY_AFTER, TILE_TRANSITION, TilePlaces
from jbrain.tile_trackers.sightings import Heard
from jbrain.workflow import events as wf_events
from tests.conftest import docker_available
from tests.integration.test_location_rls import _device, maker  # noqa: F401
from tests.integration.test_rls import OWNER, UNSCOPED, database_url, scoped_owner  # noqa: F401
from tests.integration.test_task_place_trigger_pg import _owner

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

NOW = datetime.now(UTC)
_MINUTE = timedelta(minutes=1)
# Somewhere no other test puts a fence: each test's places stand alone.
LAT, LON = 12.5, 101.25


async def _place(mk: async_sessionmaker, name: str, lat: float, lon: float) -> tuple[str, str]:
    async with scoped_session(mk, OWNER) as s:
        eid = (
            await s.execute(
                text(
                    "INSERT INTO app.entities (id, kind, canonical_name, domain_code)"
                    " VALUES (gen_random_uuid(), 'Place', :n, 'location') RETURNING id::text"
                ),
                {"n": name},
            )
        ).scalar_one()
        pgid = (
            await s.execute(
                text(
                    "INSERT INTO app.place_geofence (place_entity_id, domain_code, name, center,"
                    " radius_m) VALUES (cast(:e AS uuid), 'location', :n,"
                    " ST_SetSRID(ST_MakePoint(:lon, :lat), 4326)::geography, 100)"
                    " RETURNING id::text"
                ),
                {"e": eid, "n": name, "lat": lat, "lon": lon},
            )
        ).scalar_one()
    return eid, pgid


async def _drop(mk: async_sessionmaker, *pgids: str) -> None:
    async with scoped_session(mk, OWNER) as s:
        await s.execute(
            text("DELETE FROM app.place_geofence WHERE id::text = ANY(:p)"), {"p": list(pgids)}
        )


class _Emits:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    async def __call__(self, _mk: object, ctx: object, **kw: Any) -> str:
        self.events.append(kw)
        return "id"


async def _names(ctx: SessionContext) -> dict[str, str]:
    return {}


def _phone(tile: str, lat: float, lon: float, at: datetime) -> Heard:
    return Heard(tile_uuid=tile, source="phone", at=at, lat=lat, lon=lon, accuracy_m=10.0)


async def test_only_a_full_owner_sees_tile_place_state(
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    _, pgid = await _place(maker, "Park", LAT, LON)
    try:
        tile = uuid.uuid4().hex
        await TilePlaces(maker, _names, emit=_Emits()).heard(OWNER, _phone(tile, LAT, LON, NOW))
        sql = "SELECT count(*) FROM app.tile_place_state WHERE tile_uuid = :t"
        async with scoped_session(maker, OWNER) as s:
            assert (await s.execute(text(sql), {"t": tile})).scalar() == 1
        dev_pid, dev_sid = await _device(maker, "phone")
        for ctx in (
            scoped_owner("location"),
            scoped_owner("general"),
            UNSCOPED,
            device_context(dev_pid, dev_sid),
        ):
            async with scoped_session(maker, ctx) as s:
                assert (await s.execute(text(sql), {"t": tile})).scalar() == 0, ctx
            with pytest.raises(DBAPIError):
                async with scoped_session(maker, ctx) as s:
                    await s.execute(
                        text(
                            "INSERT INTO app.tile_place_state"
                            " (tile_uuid, place_geofence_id, state, since)"
                            " VALUES ('x', CAST(:pg AS uuid), 'inside', now())"
                        ),
                        {"pg": pgid},
                    )
    finally:
        await _drop(maker, pgid)


async def test_a_tile_arrives_and_leaves_by_the_phones_fixes(
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    eid, pgid = await _place(maker, "Gym", LAT + 1, LON)
    try:
        emits = _Emits()
        places = TilePlaces(maker, _names, emit=emits)
        tile = uuid.uuid4().hex
        await places.heard(OWNER, _phone(tile, LAT + 1, LON, NOW))
        await places.heard(OWNER, _phone(tile, LAT + 1, LON, NOW + timedelta(minutes=5)))
        # Just outside the fence but inside its buffer: no news.
        await places.heard(OWNER, _phone(tile, LAT + 1.0012, LON, NOW + timedelta(minutes=6)))
        await places.heard(OWNER, _phone(tile, LAT + 1.01, LON, NOW + timedelta(minutes=9)))
        moves = [
            (e["payload"]["transition"], e["payload"]["place_entity_id"]) for e in emits.events
        ]
        assert moves == [("enter", eid), ("exit", eid)]
        assert all(e["type"] == TILE_TRANSITION for e in emits.events)
        assert emits.events[0]["payload"]["tile_name"] == "a Tile"
        # A rough fix is not evidence either way.
        rough = Heard(tile_uuid=tile, source="phone", at=NOW, lat=LAT + 1, lon=LON, accuracy_m=500)
        assert await places.heard(OWNER, rough) == []
    finally:
        await _drop(maker, pgid)


async def test_the_box_puts_a_tile_at_home_and_its_silence_takes_it_away(
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    home_eid, home = await _place(maker, "Home", LAT + 2, LON)
    _, park = await _place(maker, "Far park", LAT + 3, LON)
    try:
        emits = _Emits()
        places = TilePlaces(maker, _names, emit=emits)
        tile, left_at_park = uuid.uuid4().hex, uuid.uuid4().hex
        box = Heard(tile_uuid=tile, source="box", at=NOW, place_name="Near the box")
        await places.heard(OWNER, box)
        await places.heard(OWNER, _phone(left_at_park, LAT + 3, LON, NOW))
        assert (
            await places.box_silence(OWNER, NOW + AWAY_AFTER - _MINUTE, listening_since=NOW) == []
        )
        later = NOW + AWAY_AFTER + timedelta(minutes=5)
        # Listening only resumed a little ago: the silence before it isn't evidence.
        resumed = later - AWAY_AFTER + _MINUTE
        assert await places.box_silence(OWNER, later, listening_since=resumed) == []
        # Heard by this very scan: never gone.
        assert (
            await places.box_silence(OWNER, later, listening_since=NOW, heard=frozenset({tile}))
            == []
        )
        gone = await places.box_silence(OWNER, later, listening_since=NOW)
        assert [(g["tile_uuid"], g["place_entity_id"], g["transition"]) for g in gone] == [
            (tile, home_eid, "exit")
        ]
        # Dated when judged, so a task reads it as fresh; and only once.
        assert gone[0]["captured_at"] == later.isoformat()
        assert (
            await places.box_silence(OWNER, later + timedelta(minutes=30), listening_since=NOW)
            == []
        )
        await places.forget(OWNER)
        async with scoped_session(maker, OWNER) as s:
            left = await s.execute(
                text("SELECT count(*) FROM app.tile_place_state WHERE tile_uuid = ANY(:t)"),
                {"t": [tile, left_at_park]},
            )
            assert left.scalar() == 0
    finally:
        await _drop(maker, home, park)


async def test_a_tile_task_reads_that_tiles_crossings_and_not_the_phones(
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    owner = await _owner(maker)
    repo = TaskRepo(maker)
    place, tile, phone = str(uuid.uuid4()), uuid.uuid4().hex, str(uuid.uuid4())
    t0 = datetime.now(UTC) - timedelta(minutes=30)
    task = await repo.create(
        owner,
        name="Keys are home",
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
        place_entity_id=place,
        place_transition="enter",
        place_tile_uuid=tile,
        now=t0,
    )
    assert task.place_tile_uuid == tile

    async def emit(type_: str, **payload: str) -> None:
        await wf_events.emit_event(
            maker,
            wf_events.SYSTEM_CTX,
            type=type_,
            domain_code="location",
            payload={
                "place_entity_id": place,
                "transition": "enter",
                "captured_at": datetime.now(UTC).isoformat(),
                **payload,
            },
        )

    await emit("location.geofence_transition", subject_id=phone)
    await emit(TILE_TRANSITION, tile_uuid=uuid.uuid4().hex, tile_name="Wallet")
    assert await repo.claim_crossings(owner, subjects=[phone]) == []
    await emit(TILE_TRANSITION, tile_uuid=tile, tile_name="Keys")
    (crossing,) = await repo.claim_crossings(owner, subjects=[])
    assert crossing.task.id == task.id and crossing.tile_name == "Keys"
    assert await repo.claim_crossings(owner, subjects=[]) == []  # spent


async def test_the_box_is_where_home_is(maker: async_sessionmaker) -> None:  # noqa: F811
    from jbrain.tile_trackers.places import home_spot

    _, home = await _place(maker, "Home", LAT + 4, LON + 1)
    try:
        spot = await home_spot(maker, OWNER)
        assert spot is not None
        assert abs(spot.lat - (LAT + 4)) < 1e-6 and abs(spot.lon - (LON + 1)) < 1e-6
        assert spot.accuracy_m == 100
        # Placed at Home's point and size, a box hearing still means Home, past the gate.
        emits = _Emits()
        tile = uuid.uuid4().hex
        heard = Heard(
            tile_uuid=tile,
            source="box",
            at=NOW,
            lat=spot.lat,
            lon=spot.lon,
            accuracy_m=500.0,
            place_name="Near the box",
        )
        (arrived,) = await TilePlaces(maker, _names, emit=emits).heard(OWNER, heard)
        assert arrived["transition"] == "enter"
    finally:
        await _drop(maker, home)


async def test_the_box_hearing_a_tile_at_home_takes_it_out_of_elsewhere(
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    _, home = await _place(maker, "Home", LAT + 5, LON)
    work_eid, work = await _place(maker, "Work", LAT + 6, LON)
    try:
        emits = _Emits()
        places = TilePlaces(maker, _names, emit=emits)
        tile = uuid.uuid4().hex
        await places.heard(OWNER, _phone(tile, LAT + 6, LON, NOW))
        box = Heard(
            tile_uuid=tile,
            source="box",
            at=NOW + timedelta(hours=1),
            lat=LAT + 5,
            lon=LON,
            accuracy_m=100.0,
        )
        moves = await places.heard(OWNER, box)
        assert ("exit", work_eid) in [(m["transition"], m["place_entity_id"]) for m in moves]
        # A late backlog hearing from before that changes nothing.
        assert (
            await places.heard(OWNER, _phone(tile, LAT + 6, LON, NOW + timedelta(minutes=5))) == []
        )
    finally:
        await _drop(maker, home, work)


async def test_tile_crossings_are_for_a_full_owner_alone(
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    tile = uuid.uuid4().hex
    await wf_events.emit_event(
        maker,
        wf_events.SYSTEM_CTX,
        type=TILE_TRANSITION,
        domain_code="location",
        payload={"tile_uuid": tile, "transition": "enter"},
    )
    sql = "SELECT count(*) FROM app.events WHERE type = :t AND payload->>'tile_uuid' = :u"
    params = {"t": TILE_TRANSITION, "u": tile}
    async with scoped_session(maker, OWNER) as s:
        assert (await s.execute(text(sql), params)).scalar() == 1
    dev_pid, dev_sid = await _device(maker, "phone")
    for ctx in (scoped_owner("location"), UNSCOPED, device_context(dev_pid, dev_sid)):
        async with scoped_session(maker, ctx) as s:
            assert (await s.execute(text(sql), params)).scalar() == 0, ctx
