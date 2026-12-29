"""Public share links for library widgets: mint / list / revoke (owner) + resolve, read and
redraw (public). WIDGETS_PLAN.md, "Share links".

The single writer + reader for `app.widget_share_links` (0429). A link targets ONE library
item; the owner mints it (secret shown once, only its SHA-256 stored), lists and revokes it
under the owner context. A visitor's token resolves under the empty-pin share context, then
the item is read PINNED to the link id (`widget_share_context(link_id)`) so
`widget_library_share` admits exactly that item and nothing else.

Only a `general` item is shared: an item saved from a health, finance or location chat may
draw that chat's files into its picture, and a stranger's link is no place for them.

A visitor's open redraws the picture (owner, 2026-12-29: "Redraw on open"), at most once every
`REDRAW_FLOOR` per item whoever asks, so a countdown is current without letting a link become a
way to make the box fetch on demand. The run is the library page's own Refresh: the sources and
files the owner approved, its inputs' defaults, no LLM turn. It runs under the minting owner
narrowed to `general`, the only write a visitor causes, and the visitor never sees its error,
which can quote what the code read.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Final

import structlog
from sqlalchemy import text

from jbrain.agent.widgets import WidgetBusy
from jbrain.auth import keys
from jbrain.db.session import (
    SessionContext,
    narrowed_context,
    scoped_session,
    widget_share_context,
)
from jbrain.queue import SYSTEM_CTX

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from jbrain.agent.widgetlibrary import LibraryItem, WidgetLibrary
    from jbrain.agent.widgettools import WidgetRunner

log = structlog.get_logger()

SHAREABLE_DOMAIN: Final = "general"
REDRAW_FLOOR: Final = timedelta(minutes=2)

_FIELDS = "id, item_id, principal_id, created_at, revoked_at, last_viewed_at, view_count"


class ShareRefused(Exception):
    """The item can't be shared; the message says why, in the owner's words."""


@dataclass(frozen=True)
class ShareLink:
    """One widget share link: its item and usage, never the secret."""

    id: str
    item_id: str
    principal_id: str
    created_at: datetime
    revoked_at: datetime | None
    last_viewed_at: datetime | None
    view_count: int


def _row(row: Any) -> ShareLink:
    return ShareLink(
        id=str(row.id),
        item_id=str(row.item_id),
        principal_id=str(row.principal_id),
        created_at=row.created_at,
        revoked_at=row.revoked_at,
        last_viewed_at=row.last_viewed_at,
        view_count=int(row.view_count or 0),
    )


async def mint_share(
    maker: async_sessionmaker[AsyncSession], ctx: SessionContext, item: LibraryItem
) -> tuple[str, ShareLink]:
    """Mint a link for `item` (read by the caller under the owner's context); the bearer
    secret is returned exactly once. ShareRefused for a firewalled item."""
    if item.domain_code != SHAREABLE_DOMAIN:
        raise ShareRefused(
            f"It was saved from a {item.domain_code} chat, so it can't be shared outside the box."
        )
    secret = keys.generate_capability_key()
    async with scoped_session(maker, ctx) as session:
        row = (
            await session.execute(
                text(
                    "INSERT INTO app.widget_share_links (token_hash, item_id, principal_id)"
                    " VALUES (:h, cast(:item AS uuid), cast(:pid AS uuid))"
                    f" RETURNING {_FIELDS}"
                ),
                {"h": keys.hash_token(secret), "item": item.id, "pid": ctx.principal_id},
            )
        ).one()
    link = _row(row)
    log.info("widget_share_mint", share_id=link.id)
    return secret, link


async def list_shares(
    maker: async_sessionmaker[AsyncSession], ctx: SessionContext, item_id: str | None = None
) -> list[ShareLink]:
    """The owner's live (unrevoked) links, newest first; one item's when `item_id` is given."""
    where = "revoked_at IS NULL"
    params: dict[str, Any] = {}
    if item_id is not None:
        try:
            uuid.UUID(item_id)
        except ValueError:
            return []
        where += " AND item_id = cast(:item AS uuid)"
        params["item"] = item_id
    async with scoped_session(maker, ctx) as session:
        rows = (
            await session.execute(
                text(
                    f"SELECT {_FIELDS} FROM app.widget_share_links"
                    f" WHERE {where} ORDER BY created_at DESC, id"
                ),
                params,
            )
        ).all()
    return [_row(r) for r in rows]


async def revoke_share(
    maker: async_sessionmaker[AsyncSession], ctx: SessionContext, share_id: str
) -> bool:
    """Revoke a link (owner). True when a live link was revoked; a non-uuid, unknown or
    already-revoked id is a clean False. The visitor's next read fails closed."""
    try:
        uuid.UUID(share_id)
    except ValueError:
        return False
    async with scoped_session(maker, ctx) as session:
        row = (
            await session.execute(
                text(
                    "UPDATE app.widget_share_links SET revoked_at = now()"
                    " WHERE id = cast(:id AS uuid) AND revoked_at IS NULL RETURNING id"
                ),
                {"id": share_id},
            )
        ).first()
    if row is not None:
        log.info("widget_share_revoke", share_id=share_id)
    return row is not None


async def resolve_share(
    maker: async_sessionmaker[AsyncSession], token: str, *, count_view: bool = False
) -> ShareLink | None:
    """A bearer token's live link, or None (empty/unknown/revoked). `count_view` bumps the
    open counter, under the system context since the visitor can't write: only the page's
    first read counts, not its picture or redraw."""
    token = (token or "").strip()
    if not token:
        return None
    async with scoped_session(maker, widget_share_context()) as session:
        row = (
            await session.execute(
                text(
                    f"SELECT {_FIELDS} FROM app.widget_share_links"
                    " WHERE token_hash = :h AND revoked_at IS NULL"
                ),
                {"h": keys.hash_token(token)},
            )
        ).first()
    if row is None:
        return None
    link = _row(row)
    if count_view:
        async with scoped_session(maker, SYSTEM_CTX) as session:
            await session.execute(
                text(
                    "UPDATE app.widget_share_links"
                    " SET view_count = view_count + 1, last_viewed_at = now() WHERE id = :id"
                ),
                {"id": link.id},
            )
    return link


async def shared_item(library: WidgetLibrary, link: ShareLink) -> LibraryItem | None:
    """The item a link shows, read pinned to the link so RLS admits that one item only."""
    return await library.repo.get(widget_share_context(link.id), link.item_id)


async def shared_picture(library: WidgetLibrary, link: ShareLink) -> bytes | None:
    return await library.preview(widget_share_context(link.id), link.item_id)


# The last redraw a visitor started, per item, failed ones included: a widget whose run keeps
# failing keeps no new `preview_at`, and must not rerun on every open.
_tried: dict[str, datetime] = {}


def _due(item: LibraryItem, now: datetime) -> bool:
    last = max(
        (t for t in (item.preview_at, _tried.get(item.id)) if t is not None),
        default=None,
    )
    return last is None or now - last >= REDRAW_FLOOR


async def redraw(
    library: WidgetLibrary,
    runner: WidgetRunner,
    link: ShareLink,
    *,
    now: datetime | None = None,
) -> LibraryItem | None:
    """Redraw the shared item's picture when it is older than `REDRAW_FLOOR`, and return the
    item as it now stands (None when the link no longer reads one). A run already going, a
    failed run or a fresh picture all return the item as it is."""
    item = await shared_item(library, link)
    if item is None:
        return None
    at = now or datetime.now(UTC)
    if not _due(item, at):
        return item
    _tried[item.id] = at
    owner = narrowed_context(link.principal_id, SHAREABLE_DOMAIN)
    try:
        kept, error = await library.refresh(owner, item.id, runner)
    except WidgetBusy:
        return item
    except LookupError:
        return None
    if error is not None:
        log.info("widget_share_redraw_failed", share_id=link.id)
    return kept


def forget_tries() -> None:
    """For tests: the redraw floor's memory of failed runs starts empty."""
    _tried.clear()
