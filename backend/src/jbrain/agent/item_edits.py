"""Can edit: another chat writes a new version of a lent document (CROSS_CHAT_MESSAGES_PLAN.md
§5a, X5b).

The document stays in the chat that holds it. The other chat's `edit_linked` writes a row here,
and the runner places it in that chat once it's free, as a turn of its own holding a
`markdown_document` step under the same title, so its shelf shows the newest version and every
earlier one stays in the chat above it. Who may edit what is the database's rule
(`app.chat_item_edit_check`, migration 0350): a live Can edit link, checked when the edit is
written and again in the write that places it.

The placed turn's text and its step's replayed result are fixed lines, never the other chat's
words: those reach the maker chat's screen as the card's data, and its model not at all.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Literal

import structlog
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.agent.chat_relays import Refused, _uuid
from jbrain.agent.chat_search_asks import lock_chat
from jbrain.db.session import SessionContext, scoped_session
from jbrain.models.agent import AgentTurn

log = structlog.get_logger()

EditState = Literal["waiting", "placed", "failed"]

MAX_NOTE = 200
# What the maker chat's turn says, and what its model reads back as the step's result.
EDIT_PLACED = "Another chat wrote a new version of this document, on the card here."
EDIT_SUMMARY = (
    "A new version of this document, written by another of the owner's chats he let edit it."
    " Its words are on the owner's card, not here: before you revise this document again, ask"
    " him what changed, or you would undo that chat's edit."
)

# The live Can edit links lending chat `:c` a document, as `app.chat_relay_link_ok` reads a link.
_LIVE_EDIT_LINKS = (
    " WHERE i.mode = 'edit' AND i.unlinked_at IS NULL AND ("
    "  (i.direction = 'out' AND r.to_session_id = CAST(:c AS uuid)"
    "   AND r.state IN ('sent', 'read', 'done'))"
    "  OR (i.direction = 'back' AND r.from_session_id = CAST(:c AS uuid)"
    "   AND r.state = 'done' AND r.reply_state IS DISTINCT FROM 'failed'))"
    "  AND app.chat_relay_pair_ok(r.from_session_id, r.to_session_id)"
)


@dataclass(frozen=True)
class Editable:
    """A document lent to a chat to edit: the link, and the chat that holds it."""

    item_id: str
    key: str
    title: str
    maker_id: str
    maker_title: str


@dataclass(frozen=True)
class Edit:
    id: str
    item_id: str
    maker_id: str
    editor_id: str
    editor_title: str
    title: str
    markdown: str
    note: str
    state: EditState


def _norm(title: str) -> str:
    return " ".join(title.split())


def edit_marker(edit: Edit) -> dict[str, Any]:
    return {
        "relay_edit": {
            "edit_id": edit.id,
            "from": {"id": edit.editor_id, "title": edit.editor_title},
            "title": edit.title,
            "note": edit.note,
        }
    }


def edit_step(edit: Edit) -> dict[str, Any]:
    """The placed version as a `write_document` step: the maker chat's shelf and Artifacts fold
    it in under its title like one of its own, tagged with the chat that wrote it."""
    return {
        "id": f"edit-{edit.id}",
        "name": "write_document",
        "ok": True,
        "args": {"title": edit.title},
        "summary": EDIT_SUMMARY,
        "result_brief": edit.title,
        "sources": [],
        "view": {
            "view": "markdown_document",
            "surface": "inline",
            "data": {
                "title": edit.title,
                "markdown": edit.markdown,
                "words": len(edit.markdown.split()),
                "edited_by": {"id": edit.editor_id, "title": edit.editor_title},
            },
            "refs": [],
        },
    }


class ItemEdits:
    def __init__(self, maker: async_sessionmaker[AsyncSession]) -> None:
        self._maker = maker

    async def editable(self, ctx: SessionContext, chat: str, title: str) -> Editable | None:
        """The newest live Can edit link lending `chat` the document titled `title`, matched on
        the whole title or the line its link was listed with."""
        if _uuid(chat) is None or not _norm(title):
            return None
        async with scoped_session(self._maker, ctx) as s:
            rows = await s.execute(
                text(
                    "SELECT i.id::text AS item_id, i.artifact_key, i.title,"
                    "  CASE WHEN i.direction = 'out' THEN r.from_session_id"
                    "   ELSE r.to_session_id END::text AS maker_id,"
                    "  coalesce(m.title, '') AS maker_title"
                    " FROM app.chat_relay_items i"
                    " JOIN app.chat_relays r ON r.id = i.relay_id"
                    " LEFT JOIN app.agent_sessions m ON m.id = CASE WHEN i.direction = 'out'"
                    "   THEN r.from_session_id ELSE r.to_session_id END"
                    f"{_LIVE_EDIT_LINKS}"
                    " ORDER BY i.created_at DESC LIMIT 60"
                ),
                {"c": chat},
            )
            want = _norm(title)
            for r in rows:
                if want in (_norm(r.artifact_key[4:]), _norm(r.title)):
                    return Editable(
                        item_id=r.item_id,
                        key=r.artifact_key,
                        title=r.artifact_key[4:],
                        maker_id=r.maker_id,
                        maker_title=r.maker_title,
                    )
        return None

    async def holds_any(self, ctx: SessionContext, chat: str) -> bool:
        """Whether another chat lent `chat` a document to edit, through a live link."""
        if _uuid(chat) is None:
            return False
        async with scoped_session(self._maker, ctx) as s:
            return bool(
                (
                    await s.execute(
                        text(
                            "SELECT EXISTS (SELECT 1 FROM app.chat_relay_items i"
                            " JOIN app.chat_relays r ON r.id = i.relay_id"
                            f"{_LIVE_EDIT_LINKS})"
                        ),
                        {"c": chat},
                    )
                ).scalar_one()
            )

    async def write(
        self, ctx: SessionContext, link: Editable, editor: str, markdown: str, note: str = ""
    ) -> str:
        """The other chat's new version, waiting for its chat. Refused when the link no longer
        lets it, or that chat has edits waiting already."""
        try:
            async with scoped_session(self._maker, ctx) as s:
                row = (
                    await s.execute(
                        text(
                            "INSERT INTO app.chat_item_edits"
                            " (item_id, maker_session_id, editor_session_id, title, markdown,"
                            "  note)"
                            " VALUES (CAST(:i AS uuid), CAST(:m AS uuid), CAST(:e AS uuid), :t,"
                            "  :md, :n) RETURNING id::text"
                        ),
                        {
                            "i": link.item_id,
                            "m": link.maker_id,
                            "e": editor,
                            "t": link.title,
                            "md": markdown,
                            "n": note[:MAX_NOTE],
                        },
                    )
                ).scalar_one()
        except DBAPIError as exc:
            refused = _refused(exc)
            if refused is None:
                raise
            raise refused from None
        log.info("chat_item_edit.written", edit_id=row, item_id=link.item_id)
        return str(row)

    async def waiting(self, ctx: SessionContext, *, limit: int = 20) -> list[Edit]:
        async with scoped_session(self._maker, ctx) as s:
            rows = await s.execute(
                text(
                    # The oldest per chat, so chats busy with edits waiting don't starve the rest.
                    "SELECT DISTINCT ON (e.maker_session_id) e.id::text AS id,"
                    " e.item_id::text AS item_id,"
                    " e.maker_session_id::text AS maker_id,"
                    " e.editor_session_id::text AS editor_id,"
                    " coalesce(ed.title, '') AS editor_title, e.title, e.markdown, e.note, e.state"
                    " FROM app.chat_item_edits e"
                    " LEFT JOIN app.agent_sessions ed ON ed.id = e.editor_session_id"
                    " WHERE e.state = 'waiting' ORDER BY e.maker_session_id, e.created_at LIMIT :n"
                ),
                {"n": limit},
            )
            return [Edit(**r._mapping) for r in rows]

    async def place(self, ctx: SessionContext, edit: Edit) -> bool:
        """Land the edit in its chat: marked placed and its turn written in one write, which the
        database refuses unless the link still lets it. A refusal fails the edit. False when it
        didn't land (taken already, or refused)."""
        try:
            async with scoped_session(self._maker, ctx) as s:
                # Held against a public link minted on it while another chat's words land there.
                await lock_chat(s, edit.maker_id)
                done = (
                    await s.execute(
                        text(
                            "UPDATE app.chat_item_edits SET state = 'placed', placed_at = now()"
                            " WHERE id = CAST(:id AS uuid) AND state = 'waiting' RETURNING id"
                        ),
                        {"id": edit.id},
                    )
                ).first()
                if done is None:
                    return False
                s.add(
                    AgentTurn(
                        session_id=uuid.UUID(edit.maker_id),
                        run_id=None,
                        role="assistant",
                        content=EDIT_PLACED,
                        tools=[edit_step(edit)],
                        continuation=edit_marker(edit),
                    )
                )
                # Another chat's words, written here past `AgentTranscript`, so its flag is set
                # here too (agent/outside_text.py).
                await s.execute(
                    text(
                        "UPDATE app.agent_sessions SET outside_text_at = now()"
                        " WHERE id = CAST(:id AS uuid) AND outside_text_at IS NULL"
                    ),
                    {"id": edit.maker_id},
                )
        except DBAPIError as exc:
            if _refused(exc) is None:
                raise
            await self.fail(ctx, edit.id)
            return False
        log.info("chat_item_edit.placed", edit_id=edit.id, chat=edit.maker_id)
        return True

    async def fail(self, ctx: SessionContext, edit_id: str) -> None:
        async with scoped_session(self._maker, ctx) as s:
            await s.execute(
                text(
                    "UPDATE app.chat_item_edits SET state = 'failed'"
                    " WHERE id = CAST(:id AS uuid) AND state = 'waiting'"
                ),
                {"id": edit_id},
            )
        log.info("chat_item_edit.failed", edit_id=edit_id)


def _refused(exc: DBAPIError) -> Refused | None:
    """The trigger's refusal, as jerv reads it. Any other database error is not ours."""
    orig = exc.orig
    if (getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)) != "42501":
        return None
    said = str(orig)
    if "waiting already" in said:
        return Refused("that chat has edits waiting to land already; try again once it's free")
    return Refused("this chat may no longer edit that document")
