"""Where and when each of the owner's Tiles was heard (`app.tile_sightings`, migration 0406).

A row is a visit: one source hearing one Tile at one place. A new advert extends the open
row when it comes from the same source within `VISIT_GAP` and, for a source that moves (the
phone), within `SAME_PLACE_M` of where the row started; otherwise it opens a new row. That
is what lets a widget read "last seen at the gym, 2:10 PM" from one row, and a watch alert
on arrive or leave as a row opening or going stale.

Every read and write runs under the caller's context, and the table's RLS admits only a
full owner holding the location scope.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal, Protocol

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.db.session import SessionContext, scoped_session

log = structlog.get_logger()

Source = Literal["box", "phone", "network"]

VISIT_GAP = timedelta(minutes=15)
SAME_PLACE_M = 150.0
# "Near the box or the phone right now": the box hears a Tile at home every scan or so, the
# phone sends what it heard about once a minute.
LIVE_FOR = timedelta(minutes=5)
RECENT = 5


@dataclass(frozen=True, slots=True)
class Heard:
    tile_uuid: str
    source: Source
    at: datetime
    rssi: int | None = None
    lat: float | None = None
    lon: float | None = None
    accuracy_m: float | None = None
    place_name: str | None = None


def metres(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6_371_000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def same_visit(row: Any, heard: Heard) -> bool:
    if heard.at - row.last_at > VISIT_GAP or heard.at < row.first_at:
        return False
    if row.lat is None or heard.lat is None or heard.lon is None:
        return row.lat is None and heard.lat is None
    return metres(row.lat, row.lon, heard.lat, heard.lon) <= SAME_PLACE_M


class Places(Protocol):
    """`tile_trackers.places.TilePlaces`: the saved places each hearing puts a Tile at."""

    async def heard(self, ctx: SessionContext, heard: Heard) -> object: ...

    async def box_silence(
        self,
        ctx: SessionContext,
        now: datetime,
        *,
        listening_since: datetime,
        heard: frozenset[str] = frozenset(),
    ) -> object: ...

    async def forget(self, ctx: SessionContext, keep: list[str] | None = None) -> None: ...


class SqlSightings:
    def __init__(self, maker: async_sessionmaker[AsyncSession], places: Places | None = None):
        self._maker = maker
        self._places = places

    async def record(self, ctx: SessionContext, heard: Heard) -> None:
        await self._store(ctx, heard)
        if self._places is None:
            return
        try:
            await self._places.heard(ctx, heard)
        except Exception as exc:  # noqa: BLE001 - a missed crossing must not lose the sighting
            log.warning("tile_places.heard_failed", error=repr(exc))

    async def box_silence(
        self,
        ctx: SessionContext,
        now: datetime,
        *,
        listening_since: datetime,
        heard: frozenset[str] = frozenset(),
    ) -> None:
        """A scan the box completed: its silence about a Tile it had at home now means
        something (TilePlaces.box_silence)."""
        if self._places is None:
            return
        try:
            await self._places.box_silence(ctx, now, listening_since=listening_since, heard=heard)
        except Exception as exc:  # noqa: BLE001 - the next scan looks again
            log.warning("tile_places.silence_failed", error=repr(exc))

    async def _store(self, ctx: SessionContext, heard: Heard) -> None:
        async with scoped_session(self._maker, ctx) as s:
            # FOR UPDATE locks nothing before a Tile's first row, so the box and the phone
            # hearing it at once would both open a visit; this serializes them per source.
            await s.execute(
                text("SELECT pg_advisory_xact_lock(hashtext('tile_sightings:' || :t || :s))"),
                {"t": heard.tile_uuid, "s": heard.source},
            )
            row = (
                await s.execute(
                    text(
                        "SELECT id, first_at, last_at, lat, lon FROM app.tile_sightings"
                        " WHERE tile_uuid = :t AND source = :s"
                        " ORDER BY last_at DESC LIMIT 1 FOR UPDATE"
                    ),
                    {"t": heard.tile_uuid, "s": heard.source},
                )
            ).first()
            if row is not None and same_visit(row, heard):
                await s.execute(
                    text(
                        "UPDATE app.tile_sightings SET"
                        " last_at = greatest(last_at, :at), heard = heard + 1,"
                        " last_rssi = coalesce(:r, last_rssi),"
                        " best_rssi = CASE WHEN :r IS NULL THEN best_rssi"
                        "   ELSE greatest(coalesce(best_rssi, -128), :r) END"
                        " WHERE id = :id"
                    ),
                    {"at": heard.at, "r": heard.rssi, "id": row.id},
                )
                return
            await s.execute(
                text(
                    "INSERT INTO app.tile_sightings (tile_uuid, source, lat, lon, accuracy_m,"
                    " place_name, first_at, last_at, best_rssi, last_rssi)"
                    " VALUES (:t, :s, :lat, :lon, :acc, :place, :at, :at, :r, :r)"
                ),
                {
                    "t": heard.tile_uuid,
                    "s": heard.source,
                    "lat": heard.lat,
                    "lon": heard.lon,
                    "acc": heard.accuracy_m,
                    "place": heard.place_name,
                    "at": heard.at,
                    "r": heard.rssi,
                },
            )

    async def recent(self, ctx: SessionContext, tile_uuids: list[str]) -> dict[str, list[Any]]:
        """Each Tile's newest visits, newest first, at most `RECENT` of them."""
        if not tile_uuids:
            return {}
        async with scoped_session(self._maker, ctx) as s:
            rows = (
                await s.execute(
                    text(
                        "SELECT * FROM (SELECT *, row_number() OVER"
                        " (PARTITION BY tile_uuid ORDER BY last_at DESC) AS n"
                        " FROM app.tile_sightings WHERE tile_uuid = ANY(:ids)) r"
                        " WHERE n <= :k ORDER BY tile_uuid, last_at DESC"
                    ),
                    {"ids": tile_uuids, "k": RECENT},
                )
            ).all()
        out: dict[str, list[Any]] = {}
        for r in rows:
            out.setdefault(r.tile_uuid, []).append(r)
        return out

    async def forget(self, ctx: SessionContext, keep: list[str] | None = None) -> None:
        """Every sighting but those of the Tiles in `keep`: a Tile no longer linked is no
        longer known to be the owner's, so its history goes on an unlink or a relink."""
        async with scoped_session(self._maker, ctx) as s:
            await s.execute(
                text("DELETE FROM app.tile_sightings WHERE NOT (tile_uuid = ANY(:keep))"),
                {"keep": keep or []},
            )
        if self._places is not None:
            await self._places.forget(ctx, keep)


class _Linked(Protocol):
    async def tile_trackers(self, ctx: SessionContext) -> list[dict[str, str]]: ...


class LinkedTiles:
    """The owner's linked Tiles beside their newest visits, for Jerv's Tile read
    (`agent/locationtools.py`): the same two reads the Location screen makes."""

    def __init__(self, store: _Linked, sightings: SqlSightings):
        self._store = store
        self._sightings = sightings

    async def whereabouts(self, ctx: SessionContext) -> list[tuple[str, list[Any]]]:
        rows = await self._store.tile_trackers(ctx)
        seen = await self._sightings.recent(ctx, [r["tile_uuid"] for r in rows])
        return [(r["name"], seen.get(r["tile_uuid"], [])) for r in rows]


def place_out(row: Any) -> dict[str, object]:
    return {
        "at": row.last_at.isoformat(),
        "first_at": row.first_at.isoformat(),
        "lat": row.lat,
        "lon": row.lon,
        "accuracy_m": row.accuracy_m,
        "by": row.source,
        "place_name": row.place_name,
    }


def signal_out(rows: list[Any], now: datetime) -> dict[str, object] | None:
    """The newest box or phone hearing, if it is recent enough to mean "near it now"."""
    for r in rows:
        if r.source in ("box", "phone") and now - r.last_at <= LIVE_FOR:
            return {"rssi": r.last_rssi, "at": r.last_at.isoformat(), "by": r.source}
    return None
