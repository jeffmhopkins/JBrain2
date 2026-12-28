"""Open map places kept on the box, a US state at a time (migration 0385).

Asked where they stopped, Brain could name only a saved place or the nearest town
(2026-12-25). This keeps one state's shops, restaurants and street addresses from Overture
Maps on the box, so a stay is named from a local lookup and its point never leaves the box.
`overture.py` reads a state's slice, `loader.py` runs a download, and this is the store.

Every read and write runs on the caller's RLS-scoped session; both tables are owner-only.
"""

import json
from collections.abc import AsyncGenerator, Sequence
from contextlib import aclosing
from dataclasses import dataclass
from datetime import datetime
from importlib import resources

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.db.session import SessionContext, scoped_session

# Kinds that are usually somebody's home office or a listing, not a door the owner walks
# through: naming a stay at a friend's house "Bob's Plumbing" would be worse than no name.
SKIPPED_KINDS = frozenset(
    {
        "",
        "home_service",
        "real_estate_service",
        "real_estate_agent",
        "professional_service",
        "attorney_or_law_firm",
        "legal_service",
        "contractor",
        "event_or_party_service",
        "b2b_service",
        "business_to_business",
    }
)


@dataclass(frozen=True)
class State:
    code: str  # ISO 3166-2, e.g. "US-FL"
    name: str
    bbox: tuple[float, float, float, float]  # west, south, east, north


def states() -> list[State]:
    """The 50 states and DC, with their bounding boxes (from Overture's divisions)."""
    raw = json.loads(resources.files(__package__).joinpath("states.json").read_text())
    return [State(code=s["code"], name=s["name"], bbox=tuple(s["bbox"])) for s in raw]


def state(code: str) -> State | None:
    return next((s for s in states() if s.code == code), None)


@dataclass(frozen=True)
class Region:
    code: str
    name: str
    status: str
    release: str
    place_count: int
    error: str
    started_at: datetime
    finished_at: datetime | None


@dataclass(frozen=True)
class MapPlace:
    name: str
    kind: str
    street: str
    city: str
    distance_m: float

    @property
    def address(self) -> str:
        return ", ".join(p for p in (self.street, self.city) if p)


# One row of a download, in the column order `replace` inserts.
PlaceRow = tuple[str, str, str, str, str, str, float, float, float]  # id..confidence, lon, lat

_INSERT = text(
    "INSERT INTO app.map_places"
    " (region, id, name, kind, street, city, postcode, confidence, geog)"
    " SELECT :region, r.id, r.name, r.kind, r.street, r.city, r.postcode, r.confidence,"
    "   ST_SetSRID(ST_MakePoint(r.lon, r.lat), 4326)::geography"
    " FROM unnest(CAST(:ids AS text[]), CAST(:names AS text[]), CAST(:kinds AS text[]),"
    "   CAST(:streets AS text[]), CAST(:cities AS text[]), CAST(:postcodes AS text[]),"
    "   CAST(:confidences AS real[]), CAST(:lons AS float8[]), CAST(:lats AS float8[]))"
    "   AS r(id, name, kind, street, city, postcode, confidence, lon, lat)"
    " ON CONFLICT DO NOTHING"
)


class SqlMapPlaces:
    def __init__(self, maker: async_sessionmaker[AsyncSession]) -> None:
        self._maker = maker

    async def regions(self, ctx: SessionContext) -> list[Region]:
        async with scoped_session(self._maker, ctx) as session:
            rows = (
                await session.execute(
                    text(
                        "SELECT code, name, status, release, place_count, error, started_at,"
                        " finished_at FROM app.map_regions ORDER BY name"
                    )
                )
            ).all()
        return [Region(*r) for r in rows]

    async def begin(self, ctx: SessionContext, code: str, name: str) -> None:
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                text(
                    "INSERT INTO app.map_regions (code, name, status) VALUES (:c, :n, 'loading')"
                    " ON CONFLICT (code) DO UPDATE SET status = 'loading', error = '',"
                    " started_at = now(), finished_at = NULL"
                ),
                {"c": code, "n": name},
            )

    async def finish(self, ctx: SessionContext, code: str, release: str, count: int) -> None:
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                text(
                    "UPDATE app.map_regions SET status = 'ready', release = :r,"
                    " place_count = :n, error = '', finished_at = now() WHERE code = :c"
                ),
                {"c": code, "r": release, "n": count},
            )

    async def fail(self, ctx: SessionContext, code: str, error: str) -> None:
        # A failed refresh keeps the places it already had, so the state still answers.
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                text(
                    "UPDATE app.map_regions SET status = 'failed', error = :e,"
                    " finished_at = now() WHERE code = :c"
                ),
                {"c": code, "e": error[:300]},
            )

    async def interrupted(self, ctx: SessionContext) -> int:
        """Mark downloads a restart cut off as failed; a fresh process runs none of them."""
        async with scoped_session(self._maker, ctx) as session:
            result = await session.execute(
                text(
                    "UPDATE app.map_regions SET status = 'failed', finished_at = now(),"
                    " error = 'The box restarted during the download. Try again.'"
                    " WHERE status = 'loading'"
                )
            )
        return int(getattr(result, "rowcount", 0) or 0)

    async def replace(
        self, ctx: SessionContext, code: str, batches: AsyncGenerator[list[PlaceRow]]
    ) -> int:
        """Swap a state's places for a new download in one transaction, so the old ones keep
        answering until the new ones are all in."""
        count = 0
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(text("DELETE FROM app.map_places WHERE region = :c"), {"c": code})
            async with aclosing(batches):
                async for batch in batches:
                    if not batch:
                        continue
                    cols = list(zip(*batch, strict=True))
                    await session.execute(
                        _INSERT,
                        {
                            "region": code,
                            "ids": list(cols[0]),
                            "names": list(cols[1]),
                            "kinds": list(cols[2]),
                            "streets": list(cols[3]),
                            "cities": list(cols[4]),
                            "postcodes": list(cols[5]),
                            "confidences": list(cols[6]),
                            "lons": list(cols[7]),
                            "lats": list(cols[8]),
                        },
                    )
                    count += len(batch)
        return count

    async def remove(self, ctx: SessionContext, code: str) -> bool:
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(text("DELETE FROM app.map_places WHERE region = :c"), {"c": code})
            result = await session.execute(
                text("DELETE FROM app.map_regions WHERE code = :c"), {"c": code}
            )
        return bool(getattr(result, "rowcount", 0))

    async def nearest(
        self,
        ctx: SessionContext,
        lat: float,
        lon: float,
        *,
        radius_m: float,
        limit: int = 3,
        skipped: Sequence[str] = tuple(SKIPPED_KINDS),
    ) -> list[MapPlace]:
        """The places within `radius_m` of a point, nearest first, leaving out the kinds that
        are rarely somewhere a person goes."""
        async with scoped_session(self._maker, ctx) as session:
            rows = (
                await session.execute(
                    text(
                        "WITH o AS (SELECT ST_SetSRID(ST_MakePoint(:lon, :lat), 4326)::geography"
                        " AS g)"
                        # A place with no region on its address lands in each neighboring
                        # state downloaded: one answer per place.
                        " SELECT name, kind, street, city, d FROM ("
                        "  SELECT DISTINCT ON (p.id) p.name, p.kind, p.street, p.city,"
                        "   ST_Distance(p.geog, o.g) AS d"
                        "  FROM app.map_places p CROSS JOIN o"
                        "  WHERE ST_DWithin(p.geog, o.g, :r) AND p.kind <> ALL(:skip)"
                        "  ORDER BY p.id) near"
                        " ORDER BY d LIMIT :lim"
                    ),
                    {
                        "lat": lat,
                        "lon": lon,
                        "r": radius_m,
                        "lim": limit,
                        "skip": list(skipped),
                    },
                )
            ).all()
        return [MapPlace(r.name, r.kind, r.street, r.city, float(r.d)) for r in rows]

    async def nearest_address(
        self, ctx: SessionContext, lat: float, lon: float, *, radius_m: float
    ) -> MapPlace | None:
        """The nearest place within `radius_m` whose street starts with a house number: the
        closest street address the box knows. Every kind counts, since only its address is
        wanted; a bare street name ("McNair Way") is too vague to call an address."""
        async with scoped_session(self._maker, ctx) as session:
            row = (
                await session.execute(
                    text(
                        "WITH o AS (SELECT ST_SetSRID(ST_MakePoint(:lon, :lat), 4326)::geography"
                        " AS g)"
                        " SELECT p.name, p.kind, p.street, p.city, ST_Distance(p.geog, o.g) AS d"
                        " FROM app.map_places p CROSS JOIN o"
                        " WHERE ST_DWithin(p.geog, o.g, :r) AND p.street ~ '^[0-9]'"
                        " ORDER BY d LIMIT 1"
                    ),
                    {"lat": lat, "lon": lon, "r": radius_m},
                )
            ).first()
        return MapPlace(row.name, row.kind, row.street, row.city, float(row.d)) if row else None
