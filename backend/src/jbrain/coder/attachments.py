"""The files the owner attaches in a Coder chat (CODER_SESSIONS_PLAN, "Attachments").

They are uploaded like any chat attachment (`POST /api/sessions/{id}/attachments`, which
for a Coder chat takes any type up to `UPLOAD_MAX_BYTES`), then, when the turn is sure
to start, each is written into the sandbox's `~/uploads` through the session's gateway
and relay. The agent is told where they are in a note after the owner's words; the
recorded message keeps only those words, with the files bound to it as its attachments,
so the chat shows them as chips the way a jerv chat does.

Every file is read under the session's narrowed firewall (`TurnAttachmentRepo.get`), and
must also have been uploaded into this chat and not yet be bound to a message: RLS scopes
by domain, not by chat, so a `general` file from another chat would otherwise reach this
sandbox and be moved off the message it belongs to.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Final

from jbrain.agent.attachment_content import MAX_ATTACHMENTS_PER_TURN
from jbrain.agent.attachments import AttachmentInfo, TurnAttachmentRepo
from jbrain.coder.sessions import CoderDeps, CoderRefused, SandboxRow, upload_file
from jbrain.db.session import SessionContext
from jbrain.storage import BlobStore

NOTE_HEAD: Final = "The owner attached these files; they are in the sandbox at:"


def _size(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.0f} KB"
    return f"{n / (1024 * 1024):.1f} MB"


def note(placed: Sequence[tuple[str, AttachmentInfo]]) -> str:
    """The lines the prompt gains: each path with its type and size."""
    lines = [f"- {path} ({info.media_type}, {_size(info.size_bytes)})" for path, info in placed]
    return "\n\n" + "\n".join([NOTE_HEAD, *lines])


@dataclass
class CoderAttachments:
    """One turn's files: resolved before the turn is claimed, so an unknown id is refused
    before anything is sent, and uploaded by the runner once the turn will start."""

    deps: CoderDeps
    repo: TurnAttachmentRepo
    blobs: BlobStore
    ctx: SessionContext
    infos: list[AttachmentInfo]
    placed: list[tuple[str, AttachmentInfo]] = field(default_factory=list)

    @classmethod
    async def resolve(
        cls,
        deps: CoderDeps,
        repo: TurnAttachmentRepo,
        blobs: BlobStore,
        ctx: SessionContext,
        session_id: str,
        ids: Sequence[str],
    ) -> CoderAttachments:
        if len(ids) > MAX_ATTACHMENTS_PER_TURN:
            raise CoderRefused(400, f"at most {MAX_ATTACHMENTS_PER_TURN} files per message")
        infos: list[AttachmentInfo] = []
        for attachment_id in dict.fromkeys(ids):
            try:
                uuid.UUID(attachment_id)
            except ValueError:
                raise CoderRefused(404, "an attached file is not in this chat") from None
            info = await repo.get(ctx, attachment_id)
            if info is None or info.session_id != session_id or info.turn_id is not None:
                raise CoderRefused(404, "an attached file is not in this chat")
            infos.append(info)
        return cls(deps, repo, blobs, ctx, infos)

    async def upload(self, row: SandboxRow) -> str:
        """Each file into the sandbox, in order; the prompt's note. A file that does not
        arrive refuses the whole turn, so the agent never reads a list naming a file
        that is not there."""
        for info in self.infos:
            try:
                data = await self.blobs.get(info.sha256)
            except OSError:
                raise CoderRefused(410, f"{info.filename} is no longer stored") from None
            path = await upload_file(self.deps, row, info.filename, data)
            self.placed.append((path, info))
        return note(self.placed) if self.placed else ""

    async def bind(self, turn_id: str) -> None:
        await self.repo.bind_to_turn(self.ctx, [i.id for i in self.infos], turn_id)
