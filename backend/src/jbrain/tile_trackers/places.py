"""Whether each of the owner's Tiles is at a saved place, and the crossings that make an
arrive/leave task about a Tile fire (docs/plans/TILE_TRACKERS_PLAN.md T6).

A Tile has no fixes of its own, only hearings, so its crossings are decided from those:
- a hearing with a place (the phone's fix) inside a saved place's fence is an arrival there,
  and one clearly outside it (past the same 50 m buffer the phone's fences use) a departure;
- the box hearing it puts it at home, the saved place named Home, which is where the box is;
- not being heard is a departure only from home, and only after `AWAY_AFTER` of a box that
  kept listening: the box hears home all the time, so its silence means something there.
  Anywhere else silence only means the phone walked away, and the Tile may well still be there.

A crossing is a `location.tile_transition` event, stamped `location` like the phone's own.
Only subject-less ("all devices") fences count: a fence pinned to one phone is that phone's.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.db.session import SessionContext, scoped_session
from jbrain.tile_trackers.sightings import Heard
from jbrain.workflow import events as wf_events

log = structlog.get_logger()

TILE_TRANSITION = "location.tile_transition"
EXIT_BUFFER_M = 50.0
ACCURACY_GATE_M = 100.0
# The box now listens all the time, so a Tile at home is heard every scan or so; the owner's
# faintest Tile, at -83 dBm, still went 15 to 27 minutes unheard by the old two-minute
# scans (2026-12-28), so this keeps a wide margin over a few missed scans.
AWAY_AFTER = timedelta(minutes=10)
# As the location screen and the dwell tools resolve "home" (api/locations.py `_HOME_NAMES`).
HOME_NAMES = ("home",)

Names = Callable[[SessionContext], Awaitable[dict[str, str]]]
Emit = Callable[..., Awaitable[object]]

_FENCES_AT_SQL = text(
    "WITH pt AS (SELECT ST_SetSRID(ST_MakePoint(:lon, :lat), 4326)::geography AS g)"
    " SELECT pg.id::text AS pgid, pg.place_entity_id::text AS eid,"
    "   CASE WHEN pg.polygon IS NOT NULL THEN ST_Covers(pg.polygon, pt.g)"
    "        ELSE ST_DWithin(pg.center, pt.g, pg.radius_m) END AS inside,"
    "   CASE WHEN pg.polygon IS NOT NULL THEN ST_DWithin(pg.polygon, pt.g, :buf)"
    "        ELSE ST_DWithin(pg.center, pt.g, pg.radius_m + :buf) END AS inside_buffered"
    " FROM app.place_geofence pg, pt WHERE pg.enabled AND pg.subject_id IS NULL"
)

_HOME_FENCES_SQL = text(
    "SELECT pg.id::text AS pgid, pg.place_entity_id::text AS eid,"
    "   true AS inside, true AS inside_buffered"
    " FROM app.place_geofence pg"
    " LEFT JOIN app.entities ent ON ent.id = pg.place_entity_id"
    " WHERE pg.enabled AND pg.subject_id IS NULL"
    "   AND lower(coalesce(nullif(pg.name, ''), ent.canonical_name)) = ANY(:homes)"
)

_UPSERT_SQL = text(
    "INSERT INTO app.tile_place_state (tile_uuid, place_geofence_id, state, last_in_at, since)"
    " VALUES (:t, CAST(:pg AS uuid), :state, :last_in, :at)"
    " ON CONFLICT (tile_uuid, place_geofence_id) DO UPDATE SET"
    "   state = EXCLUDED.state,"
    "   last_in_at = greatest(EXCLUDED.last_in_at, app.tile_place_state.last_in_at),"
    "   since = CASE WHEN app.tile_place_state.state = EXCLUDED.state"
    "     THEN app.tile_place_state.since ELSE EXCLUDED.since END"
)


@dataclass(frozen=True, slots=True)
class Spot:
    lat: float
    lon: float
    accuracy_m: float


async def home_spot(maker: async_sessionmaker[AsyncSession], ctx: SessionContext) -> Spot | None:
    """Where the box is, for placing what it hears: the saved place named Home, as a point
    with its size for accuracy. The box knows no location of its own, and Home is where it
    lives; with no Home saved its hearings stay unplaced ("Near the box")."""
    async with scoped_session(maker, ctx) as s:
        row = (
            await s.execute(
                text(
                    "SELECT ST_Y(c::geometry) AS lat, ST_X(c::geometry) AS lon, r AS radius"
                    " FROM (SELECT coalesce("
                    "     pg.center, ST_Centroid(pg.polygon::geometry)::geography) AS c,"
                    "   coalesce(pg.radius_m, 100) AS r"
                    "  FROM app.place_geofence pg"
                    "  LEFT JOIN app.entities ent ON ent.id = pg.place_entity_id"
                    "  WHERE pg.enabled AND pg.subject_id IS NULL"
                    "    AND lower(coalesce(nullif(pg.name, ''), ent.canonical_name)) = ANY(:homes)"
                    "  ORDER BY pg.updated_at DESC LIMIT 1) h"
                ),
                {"homes": list(HOME_NAMES)},
            )
        ).first()
    if row is None or row.lat is None:
        return None
    return Spot(lat=float(row.lat), lon=float(row.lon), accuracy_m=float(row.radius))


def crossing(prev: str | None, *, inside: bool, inside_buffered: bool) -> str | None:
    """'enter', 'exit' or None, from the Tile's last state at a fence and this hearing. A
    first hearing inside is an arrival (the owner wants to know it's there); a first one
    outside says nothing."""
    if inside and prev != "inside":
        return "enter"
    if not inside_buffered and prev == "inside":
        return "exit"
    return None


class TilePlaces:
    def __init__(
        self,
        maker: async_sessionmaker[AsyncSession],
        names: Names,
        *,
        emit: Emit = wf_events.emit_event,
    ):
        self._maker = maker
        self._names = names
        self._emit = emit

    async def heard(self, ctx: SessionContext, heard: Heard) -> list[dict[str, Any]]:
        """The crossings this hearing makes, emitted; [] when it places the Tile nowhere."""
        placed = heard.lat is not None and heard.lon is not None
        rough = heard.accuracy_m is not None and heard.accuracy_m > ACCURACY_GATE_M
        # The box's hearings mean Home whatever their point, and carry Home's point at Home's
        # size (home_spot), which the accuracy gate would refuse; that point still says which
        # other places the Tile is now outside of.
        if heard.source != "box" and (not placed or rough):
            return []
        out: list[dict[str, Any]] = []
        async with scoped_session(self._maker, ctx) as s:
            fences: dict[str, Any] = {}
            if placed:
                at_point = {"lat": heard.lat, "lon": heard.lon, "buf": EXIT_BUFFER_M}
                fences = {f.pgid: f for f in await s.execute(_FENCES_AT_SQL, at_point)}
            if heard.source == "box":
                homes = await s.execute(_HOME_FENCES_SQL, {"homes": list(HOME_NAMES)})
                fences.update({f.pgid: f for f in homes})
            states = await self._states(s, heard.tile_uuid)
            for f in fences.values():
                prev, since = states.get(f.pgid, (None, None))
                if since is not None and heard.at < since:
                    continue  # older than what the state already knows: a late backlog
                move = crossing(prev, inside=f.inside, inside_buffered=f.inside_buffered)
                if f.inside:
                    state = "inside"
                elif not f.inside_buffered or prev is None:
                    state = "outside"
                else:
                    continue  # within the buffer: no news, and no change
                await s.execute(
                    _UPSERT_SQL,
                    {
                        "t": heard.tile_uuid,
                        "pg": f.pgid,
                        "state": state,
                        "last_in": heard.at if f.inside else None,
                        "at": heard.at,
                    },
                )
                if move is not None:
                    out.append(self._payload(heard.tile_uuid, f.pgid, f.eid, move, heard.at))
        await self._announce(ctx, out)
        return out

    async def box_silence(
        self,
        ctx: SessionContext,
        now: datetime,
        *,
        listening_since: datetime,
        heard: frozenset[str] = frozenset(),
    ) -> list[dict[str, Any]]:
        """After a scan the box completed: each Tile it last had at home and hasn't heard for
        `AWAY_AFTER` of unbroken listening has left. `listening_since` is when the box's scans
        last resumed after a gap (a switch off, a restart, a busy radio), so silence while it
        wasn't listening never counts; a Tile this scan heard is never gone."""
        out: list[dict[str, Any]] = []
        async with scoped_session(self._maker, ctx) as s:
            homes = {
                r.pgid: r.eid
                for r in await s.execute(_HOME_FENCES_SQL, {"homes": list(HOME_NAMES)})
            }
            if not homes:
                return []
            gone = (
                await s.execute(
                    text(
                        "UPDATE app.tile_place_state SET state = 'outside', since = :now"
                        " WHERE state = 'inside'"
                        "   AND greatest(last_in_at, :since) < :cutoff"
                        "   AND place_geofence_id::text = ANY(:pgs)"
                        "   AND NOT (tile_uuid = ANY(:heard))"
                        " RETURNING tile_uuid, place_geofence_id::text AS pgid, last_in_at"
                    ),
                    {
                        "now": now,
                        "since": listening_since,
                        "cutoff": now - AWAY_AFTER,
                        "pgs": list(homes),
                        "heard": list(heard),
                    },
                )
            ).all()
            for g in gone:
                # Dated now, when the silence was judged: the last hearing is AWAY_AFTER old,
                # which would read as a stale crossing to the task that waits on it.
                out.append(self._payload(g.tile_uuid, g.pgid, homes[g.pgid], "exit", now))
        await self._announce(ctx, out)
        return out

    async def forget(self, ctx: SessionContext, keep: list[str] | None = None) -> None:
        async with scoped_session(self._maker, ctx) as s:
            await s.execute(
                text("DELETE FROM app.tile_place_state WHERE NOT (tile_uuid = ANY(:keep))"),
                {"keep": keep or []},
            )

    @staticmethod
    async def _states(s: AsyncSession, tile_uuid: str) -> dict[str, tuple[str, datetime]]:
        rows = await s.execute(
            text(
                "SELECT place_geofence_id::text AS pgid, state, since FROM app.tile_place_state"
                " WHERE tile_uuid = :t"
            ),
            {"t": tile_uuid},
        )
        return {r.pgid: (r.state, r.since) for r in rows}

    @staticmethod
    def _payload(tile: str, pgid: str, eid: str, move: str, at: datetime) -> dict[str, Any]:
        return {
            "tile_uuid": tile,
            "place_geofence_id": pgid,
            "place_entity_id": eid,
            "transition": move,
            "captured_at": at.isoformat(),
        }

    async def _announce(self, ctx: SessionContext, crossings: list[dict[str, Any]]) -> None:
        # After the state commits, as the phone's crossings are: the event under the system
        # context, owner-stamped, the Tile's name carried so a task can say what moved.
        if not crossings:
            return
        names = await self._names(ctx)
        for c in crossings:
            await self._emit(
                self._maker,
                wf_events.SYSTEM_CTX,
                type=TILE_TRANSITION,
                domain_code="location",
                payload={**c, "tile_name": names.get(c["tile_uuid"], "a Tile")},
                principal_id=None,
            )
            log.info("tile_places.crossing", transition=c["transition"])
