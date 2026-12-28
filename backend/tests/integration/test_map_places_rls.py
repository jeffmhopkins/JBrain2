"""Migration 0385 against real Postgres: both map-place tables are owner-only (CLAUDE.md rule
3), a download swaps a state's places in one go, a failed refresh keeps the old ones, and the
nearest read skips home-office kinds and anything past the radius."""

from collections.abc import AsyncGenerator, AsyncIterator

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain.db.session import SessionContext, scoped_session
from jbrain.mapplaces import PlaceRow, SqlMapPlaces, State
from jbrain.mapplaces.loader import PlaceLoader, _Source
from jbrain.mapplaces.overture import Progress
from tests.conftest import docker_available
from tests.integration.test_rls import database_url  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

OWNER = SessionContext(principal_kind="owner")
NON_OWNER = SessionContext(principal_kind="capability_token", domain_scopes=("general",))
# A made-up point and places, nowhere the owner has been.
LAT, LON = 10.0, 20.0
_M = 1 / 111_320  # about one meter of latitude, in degrees


def _row(id_: str, name: str, kind: str, north_m: float, street: str = "1 Test Way") -> PlaceRow:
    return (id_, name, kind, street, "Testville", "00000", 0.9, LON, LAT + north_m * _M)


@pytest.fixture
async def maker(database_url: str) -> AsyncIterator[async_sessionmaker]:  # noqa: F811
    engine: AsyncEngine = create_async_engine(database_url, poolclass=NullPool)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with scoped_session(maker, OWNER) as session:
        await session.execute(text("DELETE FROM app.map_places"))
        await session.execute(text("DELETE FROM app.map_regions"))
    yield maker
    await engine.dispose()


async def _batches(*batches: list[PlaceRow]) -> AsyncGenerator[list[PlaceRow]]:
    for batch in batches:
        yield batch


def _source(*rows: PlaceRow, fail: bool = False) -> _Source:
    async def release(_: httpx.AsyncClient) -> str:
        return "2099-01-01.0"

    async def files(_: httpx.AsyncClient, __: str) -> list[str]:
        return ["https://example.test/a.parquet"]

    async def read(_: list[str], __: State, ___: Progress) -> AsyncGenerator[list[PlaceRow]]:
        yield list(rows)
        if fail:
            raise RuntimeError("cut off")

    return _Source(release, files, read)


async def test_both_tables_are_owner_only(maker: async_sessionmaker) -> None:
    repo = SqlMapPlaces(maker)
    await repo.begin(OWNER, "US-DC", "District of Columbia")
    await repo.replace(OWNER, "US-DC", _batches([_row("a", "Shop", "grocery_store", 0)]))
    for table in ("map_regions", "map_places"):
        async with scoped_session(maker, NON_OWNER) as session:
            seen = (await session.execute(text(f"SELECT count(*) FROM app.{table}"))).scalar()
        assert seen == 0
    with pytest.raises(ProgrammingError):
        async with scoped_session(maker, NON_OWNER) as session:
            await session.execute(
                text("INSERT INTO app.map_regions (code, name, status) VALUES ('X', 'X', 'ready')")
            )
    with pytest.raises(ProgrammingError):
        async with scoped_session(maker, NON_OWNER) as session:
            await session.execute(
                text(
                    "INSERT INTO app.map_places (region, id, name, geog)"
                    " VALUES ('US-DC', 'z', 'Z', ST_GeogFromText('POINT(20 10)'))"
                )
            )
    async with scoped_session(maker, NON_OWNER) as session:
        for sql in ("UPDATE app.{} SET name = 'x'", "DELETE FROM app.{}"):
            for table in ("map_regions", "map_places"):
                result = await session.execute(text(sql.format(table)))
                assert getattr(result, "rowcount", None) == 0
    assert await SqlMapPlaces(maker).regions(NON_OWNER) == []
    assert await SqlMapPlaces(maker).nearest(NON_OWNER, LAT, LON, radius_m=100) == []
    assert await SqlMapPlaces(maker).nearest_address(NON_OWNER, LAT, LON, radius_m=100) is None


async def test_nearest_skips_home_offices_and_far_places(maker: async_sessionmaker) -> None:
    repo = SqlMapPlaces(maker)
    await repo.begin(OWNER, "US-DC", "District of Columbia")
    count = await repo.replace(
        OWNER,
        "US-DC",
        _batches(
            [_row("near", "Corner Grocer", "grocery_store", 20)],
            [_row("plumber", "Home Plumbing", "home_service", 5)],
            [_row("far", "Far Cafe", "cafe", 400), _row("next", "Next Door", "pharmacy", 60)],
        ),
    )
    assert count == 4
    hits = await repo.nearest(OWNER, LAT, LON, radius_m=100)
    assert [h.name for h in hits] == ["Corner Grocer", "Next Door"]
    assert hits[0].address == "1 Test Way, Testville"
    assert 15 < hits[0].distance_m < 25


async def test_nearest_address_wants_a_house_number_and_takes_any_kind(
    maker: async_sessionmaker,
) -> None:
    repo = SqlMapPlaces(maker)
    await repo.begin(OWNER, "US-DC", "District of Columbia")
    await repo.replace(
        OWNER,
        "US-DC",
        _batches(
            [
                _row("bare", "Tree Lot", "flowers_and_gifts_store", 5, street="Test Way"),
                _row("plumber", "Home Plumbing", "home_service", 30, street="7 Elm St"),
                _row("cafe", "Corner Cafe", "cafe", 60, street="9 Elm St"),
                _row("far", "Far Cafe", "cafe", 400),
            ]
        ),
    )
    hit = await repo.nearest_address(OWNER, LAT, LON, radius_m=100)
    assert hit is not None and hit.name == "Home Plumbing"
    assert hit.address == "7 Elm St, Testville" and 25 < hit.distance_m < 35
    assert await repo.nearest_address(OWNER, LAT + 1, LON, radius_m=100) is None


async def test_a_place_in_two_downloaded_states_is_told_once(
    maker: async_sessionmaker,
) -> None:
    # An address with no region lands in each neighboring state's box.
    repo = SqlMapPlaces(maker)
    for code in ("US-DC", "US-VA"):
        await repo.begin(OWNER, code, code)
        await repo.replace(OWNER, code, _batches([_row("same", "Border Cafe", "cafe", 10)]))
    assert [h.name for h in await repo.nearest(OWNER, LAT, LON, radius_m=100)] == ["Border Cafe"]


async def test_a_download_swaps_and_a_failed_refresh_keeps(maker: async_sessionmaker) -> None:
    repo = SqlMapPlaces(maker)
    loader = PlaceLoader(repo, source=_source(_row("a", "Old Shop", "cafe", 0)))
    await loader.start(OWNER, "US-DC")
    await loader.wait()
    [region] = await repo.regions(OWNER)
    assert (region.status, region.place_count, region.release) == ("ready", 1, "2099-01-01.0")

    loader = PlaceLoader(repo, source=_source(_row("b", "New Shop", "cafe", 0), fail=True))
    await loader.start(OWNER, "US-DC")
    await loader.wait()
    [region] = await repo.regions(OWNER)
    assert region.status == "failed"
    assert "RuntimeError" in region.error
    assert [h.name for h in await repo.nearest(OWNER, LAT, LON, radius_m=50)] == ["Old Shop"]

    await repo.begin(OWNER, "US-DC", "District of Columbia")
    assert await repo.interrupted(OWNER) == 1
    assert await repo.remove(OWNER, "US-DC")
    assert await repo.regions(OWNER) == []
    assert await repo.nearest(OWNER, LAT, LON, radius_m=50) == []
    assert not await repo.remove(OWNER, "US-DC")
