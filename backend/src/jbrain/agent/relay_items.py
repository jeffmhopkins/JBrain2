"""What a message between chats links (docs/archive/CROSS_CHAT_MESSAGES_PLAN.md §5a, X5a).

An artifact never moves or copies between chats: it stays on the shelf of the chat that made it,
and the other chat gets a link (`app.chat_relay_items`). Going out, jerv names the things with
the message (`message_chat`'s `items`), and only the sending chat's own shelf can lend: what it
or its crew made, or the owner uploaded there, never what it was itself lent. Coming back, what
the reading turn made is linked to the chat that asked, with the reply.

Read only, the other chat may look, quote and build from it, and anything it makes is its own.
Can edit (X5b) is for a document alone, the one kind that keeps every version: the other chat
may also write a new version, which lands in the chat that holds it (`item_edits`).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.agent.artifact_labels import (
    ArtifactLabelRepo,
    ChatArtifact,
    chat_artifacts,
    crew_artifacts,
    load_crew,
)
from jbrain.agent.attachments import TurnAttachmentRepo
from jbrain.agent.chat_relays import MAX_ITEMS, ItemIn, ItemKind
from jbrain.agent.session import AgentSessionRepo
from jbrain.agent.transcript_store import AgentTranscript, TurnRecord
from jbrain.db.session import SessionContext, scoped_session

# The keys a link can carry: a thing with its own id, or a document or report the maker chat
# shows. A plan, a crop set or a video's analysis stays where it is.
LINKABLE = ("img:", "music:", "narr:", "genvideo:", "doc:", "report:", "att:")
_KINDS: dict[str, ItemKind] = {
    "image": "image",
    "audio": "audio",
    "video": "video",
    "document": "document",
    "report": "report",
    "file": "file",
}
# How much of a lent document or report the other chat reads with the message.
CONTENT_CHARS = 8000
WHY_CHARS = 200


def linkable(a: ChatArtifact) -> bool:
    return a.key.startswith(LINKABLE) and a.kind in _KINDS


def editable(a: ChatArtifact) -> bool:
    """Whether a thing may go Can edit: a document, whose every version its chat keeps."""
    return a.kind == "document" and a.key.startswith("doc:")


def _as_item(a: ChatArtifact, why: str = "", *, edit: bool = False) -> ItemIn:
    return ItemIn(
        key=a.key,
        title=a.title,
        kind=_KINDS[a.kind],
        why=why[:WHY_CHARS],
        mode="edit" if edit and editable(a) else "read",
    )


async def shelf(
    maker: async_sessionmaker[AsyncSession], ctx: SessionContext, chat: str
) -> list[ChatArtifact]:
    """The chat's own shelf as its panel shows it: its things and its crew's."""
    sessions = AgentSessionRepo(maker)
    resolved = await ArtifactLabelRepo(maker, sessions).session_context(ctx, chat)
    if resolved is None:
        return []
    read_ctx, _domain = resolved
    # With the chat's uploads, which the shelf lists beside what was made.
    transcript = AgentTranscript(maker, attachments=TurnAttachmentRepo(maker, sessions))
    own = chat_artifacts(await transcript.load(read_ctx, chat))
    crew = await load_crew(sessions, transcript, read_ctx, chat)
    return crew_artifacts(own, crew)


def pick(asked: object, on_shelf: Sequence[ChatArtifact]) -> tuple[list[ItemIn], list[str]]:
    """The things a `message_chat` call names, held to this chat's shelf: (items, notes on any
    left out or changed), so the call can say what went."""
    if not isinstance(asked, list):
        return [], ([] if asked in (None, "") else ["`items` is a list of {key, mode, why}."])
    by_key = {a.key: a for a in on_shelf}
    items: list[ItemIn] = []
    notes: list[str] = []
    for raw in asked[: MAX_ITEMS * 2]:
        entry: Mapping[str, Any] = raw if isinstance(raw, Mapping) else {"key": raw}
        key = str(entry.get("key") or "").strip()
        found = by_key.get(key)
        if found is None or not linkable(found):
            notes.append(
                f"{key or 'an item'} is not on this chat's shelf, or can't be linked; it stays."
            )
            continue
        if any(i.key == key for i in items):
            continue
        if found.by and (found.kind in ("document", "report") or key.startswith("att:")):
            # A helper's document or file lives in its own session, which the other chat's
            # readers don't reach; an image, track or video opens by its id from anywhere.
            notes.append(f"{found.title} was made by a helper here and can't be linked yet.")
            continue
        if len(items) >= MAX_ITEMS:
            notes.append(f"Only {MAX_ITEMS} things go with one message; {key} stays.")
            continue
        edit = str(entry.get("mode") or "read").strip().lower() == "edit"
        if edit and not editable(found):
            notes.append(
                f"{found.title} goes read only: only a document can be edited from another chat,"
                " since it keeps every version."
            )
        items.append(_as_item(found, str(entry.get("why") or ""), edit=edit))
    return items, notes


def needs_card(items: Sequence[ItemIn], on_shelf: Sequence[ChatArtifact]) -> bool:
    """Whether any is the owner's own upload, or goes Can edit: both always need his card."""
    uploads = {a.key for a in on_shelf if a.origin == "upload"}
    return any(i.key in uploads or i.mode == "edit" for i in items)


async def _newest(
    maker: async_sessionmaker[AsyncSession], ctx: SessionContext, chat: str, key: str
) -> dict[str, Any] | None:
    """The view data of the newest version of a document or report the chat shows."""
    if not key.startswith(("doc:", "report:")):
        return None
    sessions = AgentSessionRepo(maker)
    resolved = await ArtifactLabelRepo(maker, sessions).session_context(ctx, chat)
    if resolved is None:
        return None
    turns = await AgentTranscript(maker).load(resolved[0], chat)
    for turn in reversed(turns):
        for step in reversed(turn.tools):
            view = step.get("view") if isinstance(step, dict) else None
            if not isinstance(view, dict):
                continue
            made = chat_artifacts([TurnRecord(role="assistant", content="", tools=[step])])
            if made and made[0].key == key:
                data = view.get("data")
                return data if isinstance(data, dict) else {}
    return None


def _by_another_chat(data: Mapping[str, Any]) -> bool:
    return data.get("edited_by") is not None


async def content(
    maker: async_sessionmaker[AsyncSession], ctx: SessionContext, chat: str, key: str
) -> str | None:
    """A lent document's or report's words as the maker chat shows them now; None for any other
    kind, one no longer there, or a version another chat wrote (X5b): those words are that
    chat's, and passing them on would be a second hop."""
    data = await _newest(maker, ctx, chat, key)
    if data is None or _by_another_chat(data):
        return None
    body = data.get("markdown") or data.get("report_md") or ""
    return str(body)[:CONTENT_CHARS] if body else None


async def written_elsewhere(
    maker: async_sessionmaker[AsyncSession], ctx: SessionContext, chat: str, key: str
) -> bool:
    """Whether the newest version of this chat's document was written by another chat, so it
    is not this chat's to lend on."""
    data = await _newest(maker, ctx, chat, key)
    return data is not None and _by_another_chat(data)


async def made_by_run(
    maker: async_sessionmaker[AsyncSession],
    ctx: SessionContext,
    chat: str,
    run_id: str,
    *,
    edit: bool = True,
) -> list[ItemIn]:
    """What one run made in a chat, to link back with its reply: never an upload, never a
    thing it was lent (the database refuses that one). A document goes Can edit, as it was made
    for the chat that asked, when the owner OK'd the message on its card (`edit`)."""
    async with scoped_session(maker, ctx) as s:
        rows = await s.execute(
            text(
                "SELECT tools FROM app.agent_turns WHERE session_id = CAST(:c AS uuid)"
                " AND run_id = CAST(:r AS uuid) AND role = 'assistant' ORDER BY seq"
            ),
            {"c": chat, "r": run_id},
        )
        turns = [TurnRecord(role="assistant", content="", tools=list(r.tools or [])) for r in rows]
    made = [a for a in chat_artifacts(turns) if a.origin != "upload" and linkable(a)]
    return [_as_item(a, edit=edit) for a in made[:MAX_ITEMS]]
