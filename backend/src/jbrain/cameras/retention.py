"""Retention for what the cameras leave behind: motion events, the stills of dropped motion,
the camera log, and the camera stills themselves (docs/plans/LAN_CAMERAS_PLAN.md W3b).

Each camera's detection settings say how long (`retention_days` for events,
`history_days` for its looks, moves and stills); a camera with no settings row, or one
since removed, gets the defaults. A dropped motion's still is kept one day, so a miss can
be checked, then unlinked from its event. A camera still goes once its camera's history
time is up, unless an event still holds it or the owner kept it (📌 Keep, or the Kept
shelf). Rows go first and commit; then each blob is offered to `blob_refs`, which unlinks
only bytes nothing else holds.
"""

from __future__ import annotations

import asyncio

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

_PER_CAMERA = "(camera_id = :cid OR (CAST(:cid AS text) IS NULL AND NOT (camera_id = ANY(:known))))"

_STILLS = """
    DELETE FROM app.generated_images g
    WHERE g.id IN (
        SELECT g2.id FROM app.generated_images g2
        WHERE g2.provenance = 'camera' AND g2.camera_id IS NOT NULL
          AND (
            (g2.created_at < now() - make_interval(days => :days)
             AND (g2.camera_id = :cid
                  OR (CAST(:cid AS text) IS NULL AND NOT (g2.camera_id = ANY(:known)))))
            OR g2.id = ANY(CAST(:unlinked AS uuid[]))
          )
          AND NOT EXISTS (SELECT 1 FROM app.camera_motion_events e WHERE e.image_id = g2.id)
          AND NOT EXISTS (SELECT 1 FROM app.artifact_labels l
                          WHERE l.artifact_key = 'img:' || g2.id::text AND l.kept)
          AND NOT EXISTS (SELECT 1 FROM app.kept_artifacts k
                          WHERE strpos(k.view::text, g2.id::text) > 0)
        LIMIT :cap
    )
    RETURNING g.blob_sha256, g.source_sha256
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
    counts = {"events": 0, "dropped_stills": 0, "activity": 0, "stills": 0, "blobs": 0}
    shas: set[str] = set()
    async with scoped_session(maker, ctx) as session:
        unlinked = (
            (
                await session.execute(
                    text(
                        "UPDATE app.camera_motion_events e SET image_id = NULL"
                        " FROM (SELECT id, image_id FROM app.camera_motion_events"
                        "  WHERE outcome = 'dropped' AND image_id IS NOT NULL"
                        "  AND created_at < now() - make_interval(days => :days)) d"
                        " WHERE e.id = d.id RETURNING d.image_id::text"
                    ),
                    {"days": DROPPED_STILL_DAYS},
                )
            )
            .scalars()
            .all()
        )
        counts["dropped_stills"] = len(unlinked)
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
            gone = await session.execute(
                text(
                    "DELETE FROM app.camera_activity WHERE "
                    + _PER_CAMERA
                    + " AND created_at < now() - make_interval(days => :days)"
                ),
                {**params, "days": s.history_days},
            )
            counts["activity"] += int(gone.rowcount)  # type: ignore[attr-defined]
        for cid, s in per_camera.items():
            rows = (
                await session.execute(
                    text(_STILLS),
                    {
                        "cid": cid,
                        "known": known,
                        "days": s.history_days,
                        "unlinked": unlinked if cid is None else [],
                        "cap": STILLS_PER_PASS,
                    },
                )
            ).all()
            counts["stills"] += len(rows)
            shas |= {sha for row in rows for sha in row if sha}
    if shas:
        async with scoped_session(maker, ctx) as session:
            counts["blobs"] = len(await blob_refs.free_unreferenced(session, blobs, sorted(shas)))
    if any(counts.values()):
        log.info("camera.retention.swept", **counts)
    return counts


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
