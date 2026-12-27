"""Kept artifacts: what the owner tagged Keep outlives its chat on the Kept shelf
(docs/archive/CHAT_PANEL_TABS_PLAN.md W3, migration 0343).

Deleting a chat deletes its artifacts (Jeff, 2026-12-22), so a kept one is copied out first:
the card the chat showed it with, its label, and for an upload or a saved file the blob,
since the file's own row goes with the chat. Pictures, tracks and videos keep their own rows
(`generated_*` have no tie to the chat that cascades), so their card still opens them.

The copy runs in the delete's own path, before the chat is removed, under the chat's own read
context (the label's), so a kept file from a medical chat is stamped and read as medical.
Nothing here knows where the shelf is drawn.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.agent.artifact_labels import (
    ArtifactLabelRepo,
    ChatArtifact,
    _from_upload,
    _from_view,
    load_crew,
)
from jbrain.agent.attachments import AttachmentInfo, TurnAttachmentRepo
from jbrain.agent.session import AgentSessionRepo
from jbrain.agent.transcript_store import AgentTranscript, TurnRecord
from jbrain.db.session import SessionContext, scoped_session
from jbrain.models.agent import ArtifactLabel, KeptArtifact

#: What can't outlive its chat yet, so the panel doesn't offer Keep: a narration plays from the
#: chat's manifest, a plan card is a live view of the chat's plan row, a crop set reads its
#: source picture through the chat, and a widget's item is a live view of the chat's widget row.
#: All four go with the chat.
UNKEEPABLE_PREFIXES = ("narr:", "plan:", "crops:", "widget:")


def can_keep(key: str) -> bool:
    return not key.startswith(UNKEEPABLE_PREFIXES)


@dataclass(frozen=True)
class Kept:
    id: str
    key: str
    kind: str
    title: str
    name: str
    note: str
    role: str
    chat_title: str
    view: dict[str, Any] | None
    filename: str
    media_type: str
    size_bytes: int
    kept_at: datetime
    sha256: str | None = None
    domain_code: str = ""


def _kept(r: KeptArtifact) -> Kept:
    return Kept(
        id=str(r.id),
        key=r.artifact_key,
        kind=r.kind,
        title=r.title,
        name=r.name,
        note=r.note,
        role=r.role,
        chat_title=r.chat_title,
        view=r.view,
        filename=r.filename,
        media_type=r.media_type,
        size_bytes=int(r.size_bytes or 0),
        kept_at=r.kept_at,
        sha256=r.sha256,
        domain_code=r.domain_code,
    )


@dataclass(frozen=True)
class _Found:
    artifact: ChatArtifact
    view: dict[str, Any] | None = None
    upload: AttachmentInfo | None = None


def find_shown(turns: Sequence[TurnRecord], keys: set[str]) -> dict[str, _Found]:
    """The newest card for each key, as the shelf shows it, and an upload's file."""
    out: dict[str, _Found] = {}
    for turn in reversed(turns):
        for step in reversed(turn.tools):
            view = step.get("view") if isinstance(step, dict) else None
            if not isinstance(view, dict):
                continue
            a = _from_view(view)
            if a is not None and a.key in keys and a.key not in out:
                out[a.key] = _Found(a, view=view)
        for att in reversed(turn.attachments):
            a = _from_upload(att)
            if a.key in keys and a.key not in out:
                out[a.key] = _Found(a, upload=att)
    return out


class KeptArtifactRepo:
    def __init__(
        self,
        maker: async_sessionmaker[AsyncSession],
        sessions: AgentSessionRepo,
        labels: ArtifactLabelRepo,
        transcript: AgentTranscript,
        attachments: TurnAttachmentRepo,
    ) -> None:
        self._maker = maker
        self._sessions = sessions
        self._labels = labels
        self._transcript = transcript
        self._attachments = attachments

    async def save_from_chat(self, owner_ctx: SessionContext, session_id: str) -> list[str]:
        """Copy the chat's kept artifacts to the shelf before it is deleted; the new ids. A kept
        key the chat no longer shows (a dead label) is skipped, and one already copied (a
        delete retried) isn't copied again. Raises if a copy can't be written, so the caller
        doesn't delete what it couldn't save."""
        resolved = await self._labels.session_context(owner_ctx, session_id)
        if resolved is None:
            return []
        ctx, _ = resolved
        sid = uuid.UUID(session_id)
        async with scoped_session(self._maker, ctx) as session:
            tagged = (
                (
                    await session.execute(
                        select(ArtifactLabel).where(
                            ArtifactLabel.session_id == sid, ArtifactLabel.kept.is_(True)
                        )
                    )
                )
                .scalars()
                .all()
            )
        labels = {lb.artifact_key: lb for lb in tagged if can_keep(lb.artifact_key)}
        if not labels:
            return []
        info = await self._sessions.get(owner_ctx, session_id)
        turns = await self._transcript.load(ctx, session_id)
        found = find_shown(turns, set(labels))
        # A file the chat's crew handled counts as the chat's; no other chat's does.
        chats = {session_id}
        missing = set(labels) - set(found)
        for member in await load_crew(self._sessions, self._transcript, ctx, session_id):
            chats.add(member.session_id)
            for key, f in find_shown(member.turns, missing).items():
                found.setdefault(key, f)
        rows: list[dict[str, Any]] = []
        for key, f in found.items():
            lb = labels[key]
            upload = f.upload or await self._file_of(ctx, key, f.view, chats)
            if key.startswith("att:") and upload is None:
                continue  # a saved file is nothing without its file, and not another chat's
            rows.append(
                {
                    "id": uuid.uuid4(),
                    # The thing's own domain, never the chat's as re-scoped since. A card's
                    # turn carries no domain (turns are owner-only), so it takes its label's,
                    # stamped like every artifact of the chat (`artifact_domain`).
                    "domain_code": upload.domain_code if upload else lb.domain_code,
                    "artifact_key": key,
                    "kind": f.artifact.kind,
                    "title": f.artifact.title,
                    "name": lb.name,
                    "note": lb.note,
                    "role": lb.role,
                    "chat_id": sid,
                    "chat_title": info.title if info else "",
                    # A saved file is shown from the shelf's own copy: its card would read
                    # the chat's attachment, which goes with the chat. A video's analysis
                    # is what was kept, so it stays and plays the shelf's copy.
                    "view": None if upload and not key.startswith("video:") else f.view,
                    "sha256": upload.sha256 if upload else None,
                    "filename": upload.filename if upload else "",
                    "media_type": upload.media_type if upload else "",
                    "size_bytes": upload.size_bytes if upload else 0,
                }
            )
        rows = [r for r in rows if r["view"] is not None or r["sha256"]]
        if not rows:
            return []
        async with scoped_session(self._maker, ctx) as session:
            made = await session.execute(
                insert(KeptArtifact)
                .values(rows)
                .on_conflict_do_nothing(index_elements=["chat_id", "artifact_key"])
                .returning(KeptArtifact.id)
            )
            return [str(i) for i in made.scalars().all()]

    async def _file_of(
        self, ctx: SessionContext, key: str, view: dict[str, Any] | None, chats: set[str]
    ) -> AttachmentInfo | None:
        """The upload behind a card that shows one: a file saved from the web (`att:`) or an
        uploaded video's analysis (`video:`). Only this chat's or its crew's files."""
        data = view.get("data") if isinstance(view, dict) else None
        aid = ""
        if key.startswith("att:"):
            aid = key[4:]
        elif key.startswith("video:") and isinstance(data, dict):
            raw = data.get("attachment_id")
            aid = raw if isinstance(raw, str) else ""
        if not aid:
            return None
        try:
            found = await self._attachments.get(ctx, aid)
        except ValueError:
            return None
        return found if found and found.session_id in chats else None

    async def list(self, ctx: SessionContext) -> list[Kept]:
        async with scoped_session(self._maker, ctx) as session:
            rows = (
                (await session.execute(select(KeptArtifact).order_by(KeptArtifact.kept_at.desc())))
                .scalars()
                .all()
            )
        return [_kept(r) for r in rows]

    async def get(self, ctx: SessionContext, kept_id: str) -> Kept | None:
        async with scoped_session(self._maker, ctx) as session:
            row = await session.get(KeptArtifact, uuid.UUID(kept_id))
        return _kept(row) if row else None

    async def remove(self, ctx: SessionContext, ids: Sequence[str]) -> None:
        """Take things off the shelf (the owner's Remove, or a delete that didn't happen)."""
        if not ids:
            return
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                delete(KeptArtifact).where(KeptArtifact.id.in_([uuid.UUID(i) for i in ids]))
            )
