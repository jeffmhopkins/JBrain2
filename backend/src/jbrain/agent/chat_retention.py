"""A chat's retention, applied: archive or delete the chats whose time ran out.

The owner sets it per chat in the chat panel's Settings tab, or a default for new chats in
Settings (docs/archive/CHAT_PANEL_TABS_PLAN.md W2). Every chat starts forever, so this sweep acts
only on a policy he chose. Time counts from the chat's last message (`last_active_at`), so a
chat he keeps using never runs out.

A delete removes the same row the Chats rail's Delete does, so the same rows cascade, and then
forgets the chat's saved prompt cache on the SSD as the route does: a swept chat leaves no more
behind than one he deleted by hand. Each chat is checked again in the statement that acts on it.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

import structlog

from jbrain.agent.chat_media import ChatMediaReaper
from jbrain.agent.kept_artifacts import KeptArtifactRepo
from jbrain.agent.session import AgentSessionRepo
from jbrain.db.session import SessionContext

log = structlog.get_logger(__name__)

#: Hourly: the shortest policy is a week, so an hour late is nothing, and a box that was off
#: catches up within the hour it comes back.
SWEEP_INTERVAL_SECONDS = 60 * 60


async def sweep_chat_retention(
    repo: AgentSessionRepo,
    ctx: SessionContext,
    forget: Callable[[str], Awaitable[None]] | None = None,
    kept: KeptArtifactRepo | None = None,
    media: ChatMediaReaper | None = None,
) -> tuple[int, int]:
    """Archive or delete every chat past its retention. Returns `(archived, deleted)`. One chat
    that fails is logged and the rest still go. A chat to delete has its kept artifacts saved
    to the Kept shelf first, as the Delete route does, and a delete that didn't happen (he kept
    the chat meanwhile) takes them off again. The pictures, tracks and videos it made go after
    it (`chat_media`)."""
    archived = deleted = 0
    for session_id, action in await repo.lapsed(ctx):
        try:
            saved = (
                await kept.save_from_chat(ctx, session_id)
                if kept is not None and action == "delete"
                else []
            )
            plan = (
                await media.plan(ctx, session_id)
                if media is not None and action == "delete"
                else None
            )
            # Checked again as it acts: the owner may have kept it since the read.
            done: str | None = None
            try:
                done = await repo.apply_lapsed(ctx, session_id)
            finally:
                # The chat stayed (kept since, or the delete failed): its copies would be
                # strays. A chat already gone (deleted by hand meanwhile) keeps them.
                if (
                    saved
                    and done != "delete"
                    and kept is not None
                    and await repo.get(ctx, session_id) is not None
                ):
                    await kept.remove(ctx, saved)
            if done == "delete":
                deleted += 1
                if plan is not None and media is not None:
                    try:
                        await media.apply(ctx, plan)
                    except Exception:
                        # The chat is gone: its cache must still be forgotten below.
                        log.exception("chat_media.apply_failed", session_id=session_id)
                if forget is not None:
                    await forget(session_id)
            elif done == "archive":
                archived += 1
        except Exception:
            log.exception("chat_retention.failed", session_id=session_id, action=action)
    if archived or deleted:
        log.info("chat_retention.swept", archived=archived, deleted=deleted)
    return (archived, deleted)


async def chat_retention_loop(
    repo: AgentSessionRepo,
    ctx: SessionContext,
    forget: Callable[[str], Awaitable[None]] | None = None,
    kept: KeptArtifactRepo | None = None,
    media: ChatMediaReaper | None = None,
    *,
    interval_seconds: int = SWEEP_INTERVAL_SECONDS,
) -> None:
    """Sweep forever. A failed pass is logged and the loop goes on; cancellation stops it."""
    while True:
        try:
            await sweep_chat_retention(repo, ctx, forget, kept, media)
        except Exception:
            log.exception("chat_retention.sweep_failed")
        await asyncio.sleep(interval_seconds)
