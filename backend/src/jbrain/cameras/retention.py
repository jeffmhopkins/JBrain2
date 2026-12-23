"""Retention for what the cameras leave behind: motion events, the stills of dropped motion,
the camera log, the camera stills themselves (docs/plans/LAN_CAMERAS_PLAN.md W3b), and door
conversations with their recordings (DOOR_TALK_PLAN.md §8).

Each camera's detection settings say how long (`retention_days` for events and package
visits, `history_days` for its looks, moves and stills); a camera with no settings row, or
one since removed, gets the defaults. A dropped motion's still is kept one day, so a miss can
be checked, then unlinked from its event and deleted in the same pass. A camera still goes
once its camera's history time is up, unless an event or a package visit holds it, or the
owner kept it
(📌 Keep, or the Kept shelf). A still that only an old chat's turn still shows is not
spared: the chat shows it as gone, by design (LAN_CAMERAS_PLAN.md).

Rows go first and commit, and in that same transaction their blobs' digests are written to
a to-free list in app.settings; then each digest on the list is offered to `blob_refs`,
which unlinks only bytes nothing else holds, and the list is cleared of those it got to. A
pass that fails between the two leaves the digests on the list for the next pass, never a
file with no row to find it by.
"""

from __future__ import annotations

import asyncio
import json
import re

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain import blob_refs
from jbrain.cameras.motion_rules import DetectionSettings
from jbrain.cameras.motion_store import MotionSettingsStore
from jbrain.db.session import SessionContext, scoped_session
from jbrain.storage import BlobStore

log = structlog.get_logger(__name__)

DROPPED_STILL_DAYS = 1
# Hourly: the shortest window is a day.
SWEEP_INTERVAL_SECONDS = 60 * 60
# A box that was off a long while catches up over a few passes rather than one long one.
STILLS_PER_PASS = 500
# The digests whose rows are gone and whose files are not yet offered for unlinking.
TO_FREE_KEY = "camera_blobs_to_free"
_DIGEST = re.compile(r"[0-9a-f]{64}")

_PER_CAMERA = "(camera_id = :cid OR (CAST(:cid AS text) IS NULL AND NOT (camera_id = ANY(:known))))"

# A camera still nothing keeps: no event or package visit holds it, and the owner kept none.
_SPARED = """
          AND NOT EXISTS (SELECT 1 FROM app.camera_motion_events e WHERE e.image_id = g2.id)
          AND NOT EXISTS (SELECT 1 FROM app.camera_packages p
                          WHERE p.before_image_id = g2.id OR p.after_image_id = g2.id)
          AND NOT EXISTS (SELECT 1 FROM app.artifact_labels l
                          WHERE l.artifact_key = 'img:' || g2.id::text AND l.kept)
          AND NOT EXISTS (SELECT 1 FROM app.kept_artifacts k
                          WHERE strpos(k.view::text, g2.id::text) > 0)
"""

_STILLS = (
    """
    DELETE FROM app.generated_images g
    WHERE g.id IN (
        SELECT g2.id FROM app.generated_images g2
        WHERE g2.provenance = 'camera' AND g2.camera_id IS NOT NULL
          AND g2.created_at < now() - make_interval(days => :days)
          AND (g2.camera_id = :cid
               OR (CAST(:cid AS text) IS NULL AND NOT (g2.camera_id = ANY(:known))))
    """
    + _SPARED
    + """
        LIMIT :cap
    )
    RETURNING g.blob_sha256, g.source_sha256
"""
)

# The dropped stills this pass unlinked from their events, each gone in the same pass: the
# unlink is capped at `STILLS_PER_PASS` too, so none waits out its camera's history time.
_UNLINKED = (
    """
    DELETE FROM app.generated_images g
    WHERE g.id IN (
        SELECT g2.id FROM app.generated_images g2
        WHERE g2.provenance = 'camera' AND g2.id = ANY(CAST(:unlinked AS uuid[]))
    """
    + _SPARED
    + """
    )
    RETURNING g.blob_sha256, g.source_sha256
"""
)

_OWE = """
    INSERT INTO app.settings (key, value) VALUES (:key, CAST(:shas AS jsonb))
    ON CONFLICT (key) DO UPDATE SET value = (
        SELECT COALESCE(jsonb_agg(DISTINCT x), '[]'::jsonb)
        FROM jsonb_array_elements_text(
            CASE WHEN jsonb_typeof(app.settings.value) = 'array' THEN app.settings.value
                 ELSE '[]'::jsonb END || excluded.value
        ) x
    ), updated_at = now()
"""

_PAID = """
    UPDATE app.settings SET value = (
        SELECT COALESCE(jsonb_agg(x), '[]'::jsonb)
        FROM jsonb_array_elements_text(app.settings.value) x
        WHERE NOT (x = ANY(CAST(:shas AS text[])))
    ), updated_at = now()
    WHERE key = :key AND jsonb_typeof(app.settings.value) = 'array'
"""


async def sweep_cameras(
    maker: async_sessionmaker[AsyncSession],
    blobs: BlobStore,
    ctx: SessionContext,
    settings: MotionSettingsStore,
) -> dict[str, int]:
    """One pass; what it removed, by kind."""
    saved = await settings.all(ctx)
    per_camera: dict[str | None, DetectionSettings] = {k: v for k, v in saved.items()}
    known = [c for c in per_camera if c is not None]
    per_camera[None] = DetectionSettings()
    counts = {
        "events": 0,
        "packages": 0,
        "dropped_stills": 0,
        "activity": 0,
        "door_talks": 0,
        "stills": 0,
        "blobs": 0,
    }
    shas: set[str] = set()
    async with scoped_session(maker, ctx) as session:
        unlinked = (
            (
                await session.execute(
                    text(
                        "UPDATE app.camera_motion_events e SET image_id = NULL"
                        " FROM (SELECT id, image_id FROM app.camera_motion_events"
                        "  WHERE outcome = 'dropped' AND image_id IS NOT NULL"
                        "  AND created_at < now() - make_interval(days => :days)"
                        "  ORDER BY created_at LIMIT :cap) d"
                        " WHERE e.id = d.id RETURNING d.image_id::text"
                    ),
                    {"days": DROPPED_STILL_DAYS, "cap": STILLS_PER_PASS},
                )
            )
            .scalars()
            .all()
        )
        counts["dropped_stills"] = len(unlinked)
        if unlinked:
            rows = (await session.execute(text(_UNLINKED), {"unlinked": unlinked})).all()
            counts["stills"] += len(rows)
            shas |= {sha for row in rows for sha in row if sha}
        for cid, s in per_camera.items():
            params = {"cid": cid, "known": known}
            gone = await session.execute(
                text(
                    "DELETE FROM app.camera_motion_events WHERE "
                    + _PER_CAMERA
                    + " AND created_at < now() - make_interval(days => :days)"
                    " AND alert_state IS DISTINCT FROM 'running'"
                ),
                {**params, "days": s.retention_days},
            )
            counts["events"] += int(gone.rowcount)  # type: ignore[attr-defined]
            # A package visit goes with the events, once nothing is following it.
            gone = await session.execute(
                text(
                    "DELETE FROM app.camera_packages WHERE "
                    + _PER_CAMERA
                    + " AND created_at < now() - make_interval(days => :days)"
                    " AND (closed_at IS NOT NULL OR state NOT IN"
                    " ('visit', 'pending', 'running', 'left'))"
                ),
                {**params, "days": s.retention_days},
            )
            counts["packages"] += int(gone.rowcount)  # type: ignore[attr-defined]
            gone = await session.execute(
                text(
                    "DELETE FROM app.camera_activity WHERE "
                    + _PER_CAMERA
                    + " AND created_at < now() - make_interval(days => :days)"
                ),
                {**params, "days": s.history_days},
            )
            counts["activity"] += int(gone.rowcount)  # type: ignore[attr-defined]
            # A door conversation is kept as long as its camera's motion events, its
            # recording with it (DOOR_TALK_PLAN.md §8). A live one is never swept.
            talks = (
                await session.execute(
                    text(
                        "DELETE FROM app.door_talks WHERE "
                        + _PER_CAMERA
                        + " AND created_at < now() - make_interval(days => :days)"
                        " AND state = 'ended' RETURNING audio_sha256"
                    ),
                    {**params, "days": s.retention_days},
                )
            ).all()
            counts["door_talks"] += len(talks)
            shas |= {row.audio_sha256 for row in talks if row.audio_sha256}
        for cid, s in per_camera.items():
            rows = (
                await session.execute(
                    text(_STILLS),
                    {
                        "cid": cid,
                        "known": known,
                        "days": s.history_days,
                        "cap": STILLS_PER_PASS,
                    },
                )
            ).all()
            counts["stills"] += len(rows)
            shas |= {sha for row in rows for sha in row if sha}
        if shas:
            await session.execute(
                text(_OWE), {"key": TO_FREE_KEY, "shas": json.dumps(sorted(shas))}
            )
    counts["blobs"] = await _free_owed(maker, blobs, ctx)
    if any(counts.values()):
        log.info("camera.retention.swept", **counts)
    return counts


async def _free_owed(
    maker: async_sessionmaker[AsyncSession], blobs: BlobStore, ctx: SessionContext
) -> int:
    """Offer every owed digest to `blob_refs`, this pass's and any a failed pass left; the
    files unlinked. The list loses a digest only once its offer ran."""
    async with scoped_session(maker, ctx) as session:
        raw = (
            await session.execute(
                text("SELECT value::text FROM app.settings WHERE key = :key"),
                {"key": TO_FREE_KEY},
            )
        ).scalar_one_or_none()
    listed = json.loads(raw) if raw is not None else []
    # Only digests: anything else on the list could never be offered, and would stay.
    owed = sorted(
        {s for s in listed if isinstance(s, str) and _DIGEST.fullmatch(s)}
        if isinstance(listed, list)
        else set()
    )
    if not owed:
        return 0
    async with scoped_session(maker, ctx) as session:
        freed = await blob_refs.free_unreferenced(session, blobs, owed)
    async with scoped_session(maker, ctx) as session:
        await session.execute(text(_PAID), {"key": TO_FREE_KEY, "shas": owed})
    return len(freed)


async def camera_retention_loop(
    maker: async_sessionmaker[AsyncSession],
    blobs: BlobStore,
    ctx: SessionContext,
    settings: MotionSettingsStore,
    *,
    interval_seconds: int = SWEEP_INTERVAL_SECONDS,
) -> None:
    """Sweep forever. A failed pass is logged and the loop goes on, the way the voice-post
    sweep (`jpanel.sweep`) does."""
    while True:
        try:
            await sweep_cameras(maker, blobs, ctx, settings)
        except Exception:
            log.exception("camera.retention.failed")
        await asyncio.sleep(interval_seconds)
