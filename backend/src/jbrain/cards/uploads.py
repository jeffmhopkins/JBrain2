"""Card uploads waiting to become a stack, and the sweep that frees the abandoned ones
(migration 0416, docs/plans/CARD_VALUES_PLAN.md W4).

A clip or photo lands in the blob store before its stack is made. Each upload is recorded
here, and the row holds the blob (`blob_refs`) until the sweep: a day later the row goes and
the blob is freed, unless a stack, or anything else, holds the same bytes by then.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.blob_refs import free_unreferenced, lock_blobs
from jbrain.db.session import SessionContext, scoped_session
from jbrain.storage import BlobStore

log = structlog.get_logger()

# Long enough for any upload that is going to become a stack, however slow the phone.
KEEP_FOR = timedelta(days=1)
SWEEP_INTERVAL_SECONDS = 60 * 60


async def record_upload(
    maker: async_sessionmaker[AsyncSession],
    ctx: SessionContext,
    blobs: BlobStore,
    sha256: str,
    media_type: str,
) -> bool:
    """Record an upload so the sweep can find it, under its blob lock. False when the bytes
    were freed between the put and here (a concurrent free of identical bytes): the caller
    asks for the upload again."""
    async with scoped_session(maker, ctx) as session:
        await lock_blobs(session, [sha256])
        if not await blobs.exists(sha256):
            return False
        # The same bytes uploaded again start their day again.
        await session.execute(
            text(
                "INSERT INTO app.card_uploads (sha256, media_type) VALUES (:sha, :type)"
                " ON CONFLICT (sha256) DO UPDATE SET created_at = now(),"
                " media_type = excluded.media_type"
            ),
            {"sha": sha256, "type": media_type},
        )
    return True


async def sweep_uploads(
    maker: async_sessionmaker[AsyncSession],
    ctx: SessionContext,
    blobs: BlobStore,
    *,
    older_than: timedelta = KEEP_FOR,
) -> list[str]:
    """Drop the upload rows older than `older_than` and free each blob nothing else holds;
    the digests freed. `ctx` must see every domain, as `blob_referenced` asks."""
    async with scoped_session(maker, ctx) as session:
        expired = (
            (
                await session.execute(
                    text(
                        "SELECT sha256 FROM app.card_uploads"
                        " WHERE created_at < now() - make_interval(secs => :secs)"
                    ),
                    {"secs": older_than.total_seconds()},
                )
            )
            .scalars()
            .all()
        )
        # The blob locks before the rows, the order an upload of the same bytes takes, so
        # the two wait on each other rather than deadlock. One uploaded again meanwhile has
        # a fresh row and is left.
        held = await lock_blobs(session, list(expired))
        rows = (
            await session.execute(
                text(
                    "DELETE FROM app.card_uploads WHERE sha256 = ANY(:shas)"
                    " AND created_at < now() - make_interval(secs => :secs)"
                    " RETURNING sha256"
                ),
                {"shas": list(held), "secs": older_than.total_seconds()},
            )
        ).all()
        return await free_unreferenced(session, blobs, [r.sha256 for r in rows])


async def card_upload_sweep_loop(
    maker: async_sessionmaker[AsyncSession],
    ctx: SessionContext,
    blobs: BlobStore,
    *,
    interval_seconds: int = SWEEP_INTERVAL_SECONDS,
) -> None:
    """Sweep forever. A failed sweep is logged and tried again next time; cancellation
    stops it."""
    while True:
        try:
            freed = await sweep_uploads(maker, ctx, blobs)
            if freed:
                log.info("cards.uploads_swept", freed=len(freed))
        except Exception:
            log.exception("cards.uploads_sweep_failed")
        await asyncio.sleep(interval_seconds)
