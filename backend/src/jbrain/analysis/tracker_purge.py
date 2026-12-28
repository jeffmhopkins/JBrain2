"""Clearing the knowledge graph out of the food tracker's notes (FOOD_TRACKER_PLAN.md §3).

Until tracker notes went quiet, every logged meal and weigh-in was chunked, read by the
note conversation and integrated like any other note: facts, entity mentions, provisional
food entities, and sometimes a question in the owner's inbox. Ingest no longer does any of
that, but what it already did stays until this runs. It is never run for him: the owner
(or a debug-token holder he hands one to) triggers it, and it defaults to a DRY RUN that
only counts, because what it deletes is not re-derived by anything.

What goes, per tracker note: everything `purge_note_artifacts(keep_source=True)` deletes
(facts with their chain repair and review cards, temporal tokens, entity mentions, the
analysis row, agent episodes, and the provisional entities nothing else references), then
the note's chunks. What stays: the note row, its meal or weigh-in, its clarification
blocks, and its conversation, which is closed rather than erased so the transcript he may
have answered into is not destroyed by a cleanup.
"""

from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass
from typing import Any

import structlog
from sqlalchemy import delete, func, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.analysis.purge import purge_note_artifacts
from jbrain.db.session import SessionContext, scoped_session
from jbrain.models.note_conversation import LIVE_STATES, NoteConversation
from jbrain.models.notes import Chunk, not_tracker_sql

log = structlog.get_logger()

_TRACKER_NOTES = (
    f"SELECT n.id FROM app.notes n WHERE n.deleted_at IS NULL AND NOT {not_tracker_sql()}"
)

# One round trip for the whole report. The orphan count mirrors `_orphan_conditions`
# (analysis/purge.py) for an entity whose every mention and fact is a tracker note's:
# exactly the provisional food entities the per-note purge will delete on its way past.
_COUNTS_SQL = text(
    f"""
    WITH t AS ({_TRACKER_NOTES}),
    touched AS (
        SELECT m.entity_id AS id FROM app.entity_mentions m JOIN t ON t.id = m.note_id
        UNION SELECT f.entity_id FROM app.facts f JOIN t ON t.id = f.note_id
        UNION SELECT f.object_entity_id FROM app.facts f JOIN t ON t.id = f.note_id
              WHERE f.object_entity_id IS NOT NULL
    )
    SELECT
        (SELECT count(*) FROM t) AS notes,
        (SELECT count(*) FROM app.chunks c JOIN t ON t.id = c.note_id) AS chunks,
        (SELECT count(*) FROM app.facts f JOIN t ON t.id = f.note_id) AS facts,
        (SELECT count(*) FROM app.entity_mentions m JOIN t ON t.id = m.note_id) AS mentions,
        (SELECT count(*) FROM app.temporal_tokens k JOIN t ON t.id = k.note_id)
            AS temporal_tokens,
        (SELECT count(*) FROM app.note_analysis a JOIN t ON t.id = a.note_id) AS analyses,
        (SELECT count(DISTINCT r.episode_id) FROM app.agent_episode_refs r
          JOIN t ON t.id = r.note_id) AS episodes,
        (SELECT count(*) FROM app.note_conversations c JOIN t ON t.id = c.note_id
          WHERE c.state = ANY(:live)) AS open_conversations,
        (SELECT count(*) FROM app.entities e JOIN touched ON touched.id = e.id
          WHERE e.status = 'provisional' AND e.subject_id IS NULL
            AND NOT EXISTS (SELECT 1 FROM app.entity_mentions m
                            WHERE m.entity_id = e.id AND m.note_id NOT IN (SELECT id FROM t))
            AND NOT EXISTS (SELECT 1 FROM app.facts f
                            WHERE (f.entity_id = e.id OR f.object_entity_id = e.id)
                              AND f.note_id NOT IN (SELECT id FROM t))
            AND NOT EXISTS (SELECT 1 FROM app.entity_distinctions d
                            WHERE d.entity_a = e.id OR d.entity_b = e.id)
            AND NOT EXISTS (SELECT 1 FROM app.entities x WHERE x.merged_into_id = e.id)
        ) AS orphan_entities
    """
)

# A note with nothing left to clear is skipped, so a second apply is a cheap no-op.
_DIRTY_SQL = text(
    f"""
    SELECT n.id FROM ({_TRACKER_NOTES}) n
    WHERE EXISTS (SELECT 1 FROM app.chunks c WHERE c.note_id = n.id)
       OR EXISTS (SELECT 1 FROM app.facts f WHERE f.note_id = n.id)
       OR EXISTS (SELECT 1 FROM app.entity_mentions m WHERE m.note_id = n.id)
       OR EXISTS (SELECT 1 FROM app.temporal_tokens k WHERE k.note_id = n.id)
       OR EXISTS (SELECT 1 FROM app.note_analysis a WHERE a.note_id = n.id)
       OR EXISTS (SELECT 1 FROM app.agent_episode_refs r WHERE r.note_id = n.id)
       OR EXISTS (SELECT 1 FROM app.note_conversations c
                  WHERE c.note_id = n.id AND c.state = ANY(:live))
    ORDER BY n.id
    """
)


@dataclass(frozen=True)
class TrackerPurgeReport:
    """What the purge would clear (a dry run) or cleared before it ran (an apply)."""

    dry_run: bool
    notes: int
    chunks: int
    facts: int
    mentions: int
    temporal_tokens: int
    analyses: int
    # Agent memory episodes citing one of these notes; each goes WHOLE, as on a delete.
    episodes: int
    open_conversations: int
    orphan_entities: int
    # Tracker notes the apply actually purged; 0 on a dry run.
    purged_notes: int = 0

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


async def _counts(session: AsyncSession) -> dict[str, int]:
    row = (await session.execute(_COUNTS_SQL, {"live": list(LIVE_STATES)})).mappings().one()
    return {k: int(v) for k, v in row.items()}


async def _purge_one(session: AsyncSession, note_id: uuid.UUID) -> None:
    await purge_note_artifacts(session, note_id, keep_source=True)
    # Every row that cited these chunks belonged to the note and is gone above; the wiki's
    # citation rows cascade, and the facts' deletion already re-dirtied what they backed.
    await session.execute(delete(Chunk).where(Chunk.note_id == note_id))
    # Closed, not deleted: `failed` releases the note, and an explicit UPDATE (rather than
    # `set_state`) because leaving `waiting_on_owner` is the deliberate point here.
    await session.execute(
        update(NoteConversation)
        .where(
            NoteConversation.note_id == note_id,
            NoteConversation.state.in_(LIVE_STATES),
        )
        .values(state="failed", updated_at=func.now())
    )


async def purge_tracker_artifacts(
    maker: async_sessionmaker[AsyncSession], ctx: SessionContext, *, dry_run: bool = True
) -> TrackerPurgeReport:
    """Count, and unless `dry_run`, clear the graph artifacts of every tracker note.

    `ctx` must see every domain the artifacts live in (the owner, or SYSTEM_CTX): the
    extraction floor files a weigh-in's facts in `health`, and a narrower context would
    count and clear only part of them while reporting success. One transaction per note,
    like `backfill_deleted_note_artifacts`, so a failure leaves whole notes either side
    of it and a rerun picks up where it stopped."""
    async with scoped_session(maker, ctx) as session:
        counts = await _counts(session)
        dirty: list[uuid.UUID] = []
        if not dry_run:
            rows = await session.execute(_DIRTY_SQL, {"live": list(LIVE_STATES)})
            dirty = [uuid.UUID(str(r[0])) for r in rows]
    for note_id in dirty:
        async with scoped_session(maker, ctx) as session:
            await _purge_one(session, note_id)
    if not dry_run:
        log.info("tracker_purge.applied", purged_notes=len(dirty), **counts)
    return TrackerPurgeReport(dry_run=dry_run, purged_notes=len(dirty), **counts)
