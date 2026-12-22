"""Kept artifacts: what the owner tagged Keep outlives its chat on the Kept shelf
(docs/plans/CHAT_PANEL_TABS_PLAN.md W3, migration 0341).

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
from jbrain.models.agent import KeptArtifact

#: A recording's lines play from its manifest, which goes with the chat, so a narration can't
#: be kept until it has a home of its own. The panel offers Keep on the rest.
UNKEEPABLE_PREFIXES = ("narr:",)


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
    )


@dataclass(frozen=True)
class _Found:
    artifact: ChatArtifact
    view: dict[str, Any] | None = None
    upload: AttachmentInfo | None = None


def _find(turns: Sequence[TurnRecord], keys: set[str]) -> dict[str, _Found]:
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

    async def kept_count(self, owner_ctx: SessionContext, session_id: str) -> int:
        resolved = await self._labels.session_context(owner_ctx, session_id)
        if resolved is None:
            return 0
        labels = await self._labels.list(resolved[0], session_id)
        return sum(1 for lb in labels if lb.kept and can_keep(lb.key))

    async def save_from_chat(self, owner_ctx: SessionContext, session_id: str) -> list[str]:
        """Copy the chat's kept artifacts to the shelf before it is deleted; their new ids.
        A kept key the chat no longer shows (a dead label) is skipped. Raises if a copy can't
        be written, so the caller doesn't delete what it couldn't save."""
        resolved = await self._labels.session_context(owner_ctx, session_id)
        if resolved is None:
            return []
        ctx, domain = resolved
        labels = {lb.key: lb for lb in await self._labels.list(ctx, session_id) if lb.kept}
        labels = {k: v for k, v in labels.items() if can_keep(k)}
        if not labels:
            return []
        info = await self._sessions.get(owner_ctx, session_id)
        turns = await self._transcript.load(ctx, session_id)
        found = _find(turns, set(labels))
        missing = set(labels) - set(found)
        if missing:
            for member in await load_crew(self._sessions, self._transcript, ctx, session_id):
                for key, f in _find(member.turns, missing).items():
                    found.setdefault(key, f)
        rows: list[KeptArtifact] = []
        for key, f in found.items():
            lb = labels[key]
            upload = f.upload
            if upload is None and key.startswith("att:"):
                # A file jerv saved from the web: its card names the upload by id.
                upload = await self._attachments.get(ctx, key[4:])
            rows.append(
                KeptArtifact(
                    id=uuid.uuid4(),
                    domain_code=domain,
                    artifact_key=key,
                    kind=f.artifact.kind,
                    title=f.artifact.title,
                    name=lb.name,
                    note=lb.note,
                    role=lb.role,
                    chat_id=uuid.UUID(session_id),
                    chat_title=info.title if info else "",
                    view=f.view,
                    sha256=upload.sha256 if upload else None,
                    filename=upload.filename if upload else "",
                    media_type=upload.media_type if upload else "",
                    size_bytes=upload.size_bytes if upload else 0,
                )
            )
        rows = [r for r in rows if r.view is not None or r.sha256]
        async with scoped_session(self._maker, ctx) as session:
            session.add_all(rows)
        return [str(r.id) for r in rows]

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
