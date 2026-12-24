"""Project a Place entity's `geofence` predicate into `app.place_geofence`.

The mirror is NOT a source of truth — it is a denormalized, PostGIS-queryable
view of the note-sourced `geofence` fact on a Place entity (notes are the sole
sources of truth, #7). After a note's facts settle (or a note is purged) this
re-derives every touched Place's CURRENT geofence from its active `geofence`
fact and upserts one row — or deletes the row when no live geofence remains. It
runs inside the caller's transaction on the owner-scoped session (the pipeline's
SYSTEM_CTX, or the owner deleting a note), so it is atomic with the graph write
and idempotent on re-analysis. Geometry is migration-owned, so writes go through
raw `ST_*` SQL; the ORM model carries only the scalar columns.
"""

import re
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from jbrain.models.analysis import Entity, Fact
from jbrain.models.location import PlaceGeofence

_GEOFENCE = "geofence"
_PLACE = "place"


def _geometry(
    value_json: Any,
) -> tuple[float | None, float | None, float | None, str | None] | None:
    """A `geofence` fact's value as (center_lat, center_lon, radius_m, polygon_wkt),
    or None when it carries no usable geometry. A polygon wins over a circle; the
    place_geofence CHECK requires exactly one of the two, so the unused half is None.

    Shape (schema `geofence`): {center:{latitude,longitude}, radiusMeters, polygon}."""
    if not isinstance(value_json, dict):
        return None
    polygon = value_json.get("polygon")
    if isinstance(polygon, str) and polygon.strip():
        return (None, None, None, polygon.strip())
    center = value_json.get("center")
    radius = value_json.get("radiusMeters")
    if isinstance(center, dict) and isinstance(radius, (int, float)):
        lat, lon = center.get("latitude"), center.get("longitude")
        if isinstance(lat, (int, float)) and isinstance(lon, (int, float)):
            return (float(lat), float(lon), float(radius), None)
    return None


_NUM = r"-?\d+(?:\.\d+)?"
# The two sentences a saved place's note is written in: the Location screen's (before and
# after 2026-12-24) and jerv's `save_place`. Read straight off the note, because the
# extractor turned these into loose `geofence.radius` / `coordinates` facts on the owner's
# box and the map got nothing (owner 2026-12-24); the note is the truth either way.
_PLACE_NOTE_PATTERNS = (
    re.compile(
        rf"^Place geofence:\s*(?P<name>.+?) is a circular geofence with a radius of"
        rf" (?P<r>{_NUM}) meters centered at latitude (?P<lat>{_NUM}),"
        rf" longitude (?P<lon>{_NUM})\."
    ),
    re.compile(
        rf"^(?P<name>.+?) is a saved place\W+a circular geofence centered at latitude"
        rf" (?P<lat>{_NUM}), longitude (?P<lon>{_NUM}), with a radius of (?P<r>{_NUM})"
        rf" meters\."
    ),
)
# A LIKE prefilter for the same notes, so SQL only hands back candidates worth parsing.
PLACE_NOTE_LIKE = "%circular geofence%"


def place_note_fence(body: str) -> tuple[str, float, float, float] | None:
    """(name, lat, lon, radius_m) from a saved-place note, or None when the note isn't
    one or its numbers can't be a fence."""
    text_ = body.strip()
    for pattern in _PLACE_NOTE_PATTERNS:
        m = pattern.match(text_)
        if m is None:
            continue
        lat, lon, radius = float(m["lat"]), float(m["lon"]), float(m["r"])
        if -90 <= lat <= 90 and -180 <= lon <= 180 and 0 < radius <= 100_000:
            return (m["name"].strip(), lat, lon, radius)
    return None


def _names_match(note_name: str, canonical: str) -> bool:
    # The extractor trims what the owner typed ("Hanger. X" became "Hanger"), so either
    # name holding the other counts; an unrelated place that a note merely touched doesn't.
    a, b = note_name.casefold().strip(" ."), canonical.casefold().strip(" .")
    return bool(a) and bool(b) and (a in b or b in a)


_PLACE_NOTES_SQL = text(
    "SELECT DISTINCT n.id, n.body, n.created_at FROM app.facts f"
    " JOIN app.notes n ON n.id = f.note_id"
    " WHERE f.entity_id = :eid AND f.status = 'active' AND n.deleted_at IS NULL"
    "   AND n.body LIKE :like"
    " ORDER BY n.created_at DESC"
)


async def _fence_from_place_note(
    session: AsyncSession, ent: Entity
) -> tuple[datetime, float, float, float] | None:
    """The newest saved-place note behind this Place, as (written_at, lat, lon, radius)."""
    rows = await session.execute(_PLACE_NOTES_SQL, {"eid": ent.id, "like": PLACE_NOTE_LIKE})
    for row in rows:
        fence = place_note_fence(row.body)
        if fence is not None and _names_match(fence[0], ent.canonical_name):
            return (row.created_at, fence[1], fence[2], fence[3])
    return None


async def project_place_geofences(session: AsyncSession, entity_ids: set[uuid.UUID]) -> None:
    """Re-derive and upsert (or remove) the geofence mirror for each Place entity.
    Non-place / already-deleted / fence-less entities are no-ops or deletions, so
    it is safe to pass the whole touched/purged set."""
    if not entity_ids:
        return
    ents = (
        await session.execute(
            select(Entity).where(Entity.id.in_(entity_ids), func.lower(Entity.kind) == _PLACE)
        )
    ).scalars()
    for ent in ents:
        await _project_one(session, ent)


async def _project_one(session: AsyncSession, ent: Entity) -> None:
    fact = (
        await session.execute(
            select(Fact)
            .where(
                Fact.entity_id == ent.id,
                Fact.predicate == _GEOFENCE,
                Fact.status == "active",
                Fact.valid_to.is_(None),  # the current geofence only
            )
            .order_by(Fact.valid_from.desc())
            .limit(1)
        )
    ).scalar_one_or_none()

    # One row per place: clear and re-derive (no unique constraint to upsert on,
    # and a place has at most one live geofence).
    await session.execute(delete(PlaceGeofence).where(PlaceGeofence.place_entity_id == ent.id))
    geom = _geometry(fact.value_json) if fact is not None else None
    noted = await _fence_from_place_note(session, ent)
    # The newer of the two says where the place is now: a re-saved place writes a new note.
    if noted is not None and (geom is None or fact is None or noted[0] >= fact.created_at):
        geom = (noted[1], noted[2], noted[3], None)
    if geom is None:
        return
    lat, lon, radius, polygon = geom
    base = {"eid": str(ent.id), "dom": ent.domain_code, "name": ent.canonical_name}
    if polygon is not None:
        await session.execute(
            text(
                "INSERT INTO app.place_geofence (place_entity_id, domain_code, name, polygon)"
                " VALUES (:eid, :dom, :name, ST_GeogFromText(:wkt))"
            ),
            {**base, "wkt": polygon},
        )
    else:
        await session.execute(
            text(
                "INSERT INTO app.place_geofence"
                " (place_entity_id, domain_code, name, center, radius_m)"
                " VALUES (:eid, :dom, :name,"
                " ST_SetSRID(ST_MakePoint(:lon, :lat), 4326)::geography, :radius)"
            ),
            {**base, "lat": lat, "lon": lon, "radius": radius},
        )
