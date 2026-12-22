"""A deleted chat's pictures, tracks and videos go with it (CHAT_PANEL_TABS_PLAN.md W3b, archived).

Documents, reports, plans and uploads already cascade with their chat. The media it made have
rows of their own (`generated_images`, `generated_music`, `generated_videos`, keyed by
`agent_session_id` with no foreign key) that outlive it in the gallery, the Music library and
Videos. The Delete route and the retention sweep read `plan` while the chat still stands (its
labels and its crew go with it), delete the chat, then `apply` the plan.

Spared: anything tagged 📌 Keep, a track filed in the Music library, and anything another
chat's turns or the Kept shelf show. Only a chat deleted from now on is reaped: media left
over from chats deleted before this shipped are never swept up. Blobs are unlinked through
`blob_refs`, so bytes anything else holds stay.
"""

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain import blob_refs
from jbrain.agent.kept_artifacts import can_keep
from jbrain.db.session import SessionContext, scoped_session
from jbrain.jshare import store as jshare_store
from jbrain.storage import BlobStore

# The chat and its crew (children, and theirs: depth is capped at two).
_FAMILY = """
    WITH RECURSIVE fam AS (
        SELECT id FROM app.agent_sessions WHERE id = CAST(:sid AS uuid)
        UNION ALL
        SELECT s.id FROM app.agent_sessions s JOIN fam ON s.parent_session_id = fam.id
    )
"""

# Per table: the panel's key prefix, the columns holding its blobs, and what else spares a row.
_TABLES = (
    ("generated_images", "img:", ("blob_sha256", "source_sha256"), ""),
    ("generated_music", "music:", ("blob_sha256", "cover_sha256"), " AND NOT m.in_library"),
    (
        "generated_videos",
        "genvideo:",
        ("blob_sha256", "source_sha256", "poster_sha256", "html_sha256"),
        "",
    ),
)


@dataclass
class MediaPlan:
    """What a chat's delete takes with it: per table, each row's id and its blobs."""

    # Each blob list is in `_TABLES` column order, None where unset: the first is the row's own.
    rows: dict[str, list[tuple[str, list[str | None]]]] = field(default_factory=dict)
    # Videos still rendering, stopped before their rows go.
    rendering: list[str] = field(default_factory=list)
    # How many artifacts the delete moves to the Kept shelf, for the delete prompt.
    kept: int = 0

    def count(self, table: str) -> int:
        return len(self.rows.get(table, []))


class ChatMediaReaper:
    def __init__(
        self,
        maker: async_sessionmaker[AsyncSession],
        blobs: BlobStore,
        cancel: Callable[[uuid.UUID], Awaitable[None]] | None = None,
    ) -> None:
        self._maker = maker
        self._blobs = blobs
        # Stops a render still running, for the sweep, which has no request to find one by.
        self._cancel = cancel

    async def plan(self, ctx: SessionContext, session_id: str) -> MediaPlan:
        """The media the chat and its crew made that its delete would take. `ctx` must see
        every domain (the owner's), so another chat's showing of one is never missed."""
        out = MediaPlan()
        async with scoped_session(self._maker, ctx) as session:
            labels = (
                await session.execute(
                    text(
                        _FAMILY + "SELECT artifact_key, session_id = CAST(:sid AS uuid)"
                        " FROM app.artifact_labels"
                        " WHERE session_id IN (SELECT id FROM fam) AND kept"
                    ),
                    {"sid": session_id},
                )
            ).all()
            kept = {k for k, _ in labels}
            # The shelf copies the chat's own tags (`save_from_chat`), so the prompt counts those.
            out.kept = sum(1 for k, own in labels if own and can_keep(k))
            found: dict[str, list[tuple[str, list[str | None], str]]] = {}
            for table, prefix, shas, spare in _TABLES:
                status = ", m.status" if table == "generated_videos" else ", ''"
                blobs = ", ".join(f"m.{c}" for c in shas)
                rows = (
                    await session.execute(
                        text(
                            _FAMILY + f"SELECT m.id::text, ARRAY[{blobs}]{status}"
                            f" FROM app.{table} m"
                            " WHERE m.agent_session_id IN (SELECT id FROM fam)" + spare
                        ),
                        {"sid": session_id},
                    )
                ).all()
                found[table] = [(i, list(b), st) for i, b, st in rows if prefix + i not in kept]
            # One pass over the other chats' turns for every candidate at once.
            shown = await _shown_elsewhere(
                session, session_id, [i for rows in found.values() for i, _, _ in rows]
            )
            for table, rows in found.items():
                rows = [r for r in rows if r[0] not in shown]
                out.rows[table] = [(i, b) for i, b, _ in rows]
                out.rendering += [i for i, _, st in rows if st == "rendering"]
        return out

    async def apply(
        self,
        ctx: SessionContext,
        plan: MediaPlan,
        cancel: Callable[[uuid.UUID], Awaitable[None]] | None = None,
    ) -> int:
        """Delete the planned rows, unpublish their JShare links, and unlink each blob nothing
        else holds; the rows deleted. Run after the chat itself is gone."""
        cancel = cancel or self._cancel
        if cancel is not None:
            for vid in plan.rendering:
                await cancel(uuid.UUID(vid))
        deleted = 0
        shas: list[str] = []
        async with scoped_session(self._maker, ctx) as session:
            for table, _, _, _ in _TABLES:
                ids = [i for i, _ in plan.rows.get(table, [])]
                if not ids:
                    continue
                gone = (
                    await session.execute(
                        text(
                            f"DELETE FROM app.{table} WHERE id = ANY(CAST(:ids AS uuid[]))"
                            " RETURNING id"
                        ),
                        {"ids": ids},
                    )
                ).all()
                deleted += len(gone)
                shas += [s for _, b in plan.rows[table] for s in b if s]
        # A deleted song or video stops playing for whoever has its link, as a one-off delete does.
        for table, kind in (("generated_music", "audio"), ("generated_videos", "video")):
            for _, b in plan.rows.get(table, []):
                if b[0] and not await _still_held(self._maker, ctx, table, b[0]):
                    await jshare_store.delete_by_blob(self._maker, ctx, b[0], kind)
        if shas:
            async with scoped_session(self._maker, ctx) as session:
                await blob_refs.free_unreferenced(session, self._blobs, dict.fromkeys(shas))
        return deleted


async def _shown_elsewhere(session: AsyncSession, session_id: str, ids: list[str]) -> set[str]:
    """The ids another chat's turns, or the Kept shelf, still show: their cards name the id."""
    if not ids:
        return set()
    found = await session.execute(
        text(
            _FAMILY + "SELECT DISTINCT c FROM unnest(CAST(:ids AS text[])) c WHERE EXISTS ("
            " SELECT 1 FROM app.agent_turns t WHERE t.session_id NOT IN (SELECT id FROM fam)"
            " AND t.tools::text <> '[]' AND strpos(t.tools::text, c) > 0"
            ") OR EXISTS (SELECT 1 FROM app.kept_artifacts k WHERE strpos(k.view::text, c) > 0)"
        ),
        {"sid": session_id, "ids": ids},
    )
    return set(found.scalars())


async def _still_held(
    maker: async_sessionmaker[AsyncSession], ctx: SessionContext, table: str, sha: str
) -> bool:
    async with scoped_session(maker, ctx) as session:
        found = await session.execute(
            text(f"SELECT 1 FROM app.{table} WHERE blob_sha256 = :sha LIMIT 1"), {"sha": sha}
        )
        return found.first() is not None
