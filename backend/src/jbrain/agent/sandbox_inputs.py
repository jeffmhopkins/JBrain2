"""The chat's artifacts as files for `run_python` (owner, 2026-12-20: "allow it to have all
artifacts? Then they could do image and analysis and other things from any artifact link").

A ref is an artifact key as the Artifacts panel and `find_artifacts` write it (`img:<id>`,
`music:<id>`, `genvideo:<id>`, `narr:<manifest id>`, `att:<id>`), or a bare id (8 characters
are enough), tried as a picture, a track, a video, then an upload. Each comes back as the
stored bytes under a short name the snippet opens from `artifacts/`.

Every read runs under the owner's RLS session, and an upload under its chat's own read context
and only when it was uploaded into THIS chat, so a domain the chat cannot see stays out: what
reaches the sandbox is what the chat already holds. Bytes come through the `BlobStore`.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

from jbrain.agent.chat_images import id_prefix, sniff_image_media_type
from jbrain.db.session import scoped_session

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from jbrain.agent.attachments import TurnAttachmentRepo
    from jbrain.agent.loop import ToolContext
    from jbrain.models.images import GeneratedImageRepo
    from jbrain.models.music import GeneratedMusicRepo
    from jbrain.models.video import GeneratedVideoRepo, VideoAssetsRepo
    from jbrain.storage import BlobStore

# A ref's files: `(name under artifacts/, bytes)`, or why it can't be had.
Fetched = list[tuple[str, bytes]]
ArtifactFetch = Callable[["ToolContext", str], Awaitable[Fetched | str]]

_EXT = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/webp": "webp",
    "image/gif": "gif",
    "audio/mpeg": "mp3",
    "audio/flac": "flac",
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/ogg": "ogg",
    "audio/mp4": "m4a",
    "video/mp4": "mp4",
    "video/webm": "webm",
    "video/quicktime": "mov",
    "application/pdf": "pdf",
    "text/plain": "txt",
    "text/markdown": "md",
    "text/csv": "csv",
    "application/json": "json",
}
_KINDS = frozenset({"", "img", "music", "genvideo", "video", "narr", "att"})
_STEM = re.compile(r"[^A-Za-z0-9_-]+")


def _ext(media_type: str, filename: str = "") -> str:
    if media_type in _EXT:
        return _EXT[media_type]
    tail = filename.rsplit(".", 1)[-1] if "." in filename else ""
    return tail.lower() if re.fullmatch(r"[A-Za-z0-9]{1,8}", tail) else "bin"


def _stem(filename: str) -> str:
    """A filename's stem as the sandbox's names allow it, short enough to keep the id."""
    base = filename.rsplit(".", 1)[0] if "." in filename else filename
    return _STEM.sub("-", base).strip("-")[:32]


def artifact_inputs(
    *,
    maker: async_sessionmaker[AsyncSession],
    blobs: BlobStore,
    images: GeneratedImageRepo,
    music: GeneratedMusicRepo,
    videos: GeneratedVideoRepo,
    assets: VideoAssetsRepo,
    attachments: TurnAttachmentRepo,
) -> ArtifactFetch:
    async def fetch(ctx: ToolContext, ref: str) -> Fetched | str:
        kind, _, raw = ref.strip().rpartition(":")
        kind = kind.lower()
        prefix = id_prefix(raw)
        if kind not in _KINDS or prefix is None:
            return (
                f"artifacts: {ref!r} is not an artifact key or id (img:, music:, genvideo:,"
                " narr: or att: and an id, as find_artifacts lists them)."
            )
        whole = len(prefix) == 36
        try:
            async with scoped_session(maker, ctx.session) as session:
                if kind in ("", "img"):
                    row = await (
                        images.get(session, prefix)
                        if whole
                        else images.get_by_prefix(session, prefix)
                    )
                    if row is not None:
                        data = await blobs.get(row.blob_sha256)
                        ext = _ext(sniff_image_media_type(data) or "")
                        return [(f"img-{str(row.id)[:8]}.{ext}", data)]
                if kind in ("", "music"):
                    track = await (
                        music.get(session, prefix)
                        if whole
                        else music.get_by_prefix(session, prefix)
                    )
                    if track is not None:
                        data = await blobs.get(track.blob_sha256)
                        return [(f"music-{str(track.id)[:8]}.{_ext(track.media_type)}", data)]
                if kind in ("", "genvideo", "video"):
                    video = await (
                        videos.get(session, prefix)
                        if whole
                        else videos.get_by_prefix(session, prefix)
                    )
                    if video is not None:
                        if not video.blob_sha256:
                            return (
                                f"artifacts: video {ref} has no finished file yet ({video.status})."
                            )
                        data = await blobs.get(video.blob_sha256)
                        return [(f"video-{str(video.id)[:8]}.mp4", data)]
                if kind == "narr":
                    return await _narration(session, ref, prefix)
            if kind in ("", "att", "video"):
                found = await _upload(ctx, prefix)
                if found is not None:
                    return found
        except FileNotFoundError:
            return f"artifacts: {ref}'s file is missing from the box."
        return f"artifacts: no artifact {ref} in this chat; find_artifacts lists them."

    async def _narration(session: AsyncSession, ref: str, prefix: str) -> Fetched | str:
        if len(prefix) != 36:
            return f"artifacts: give narration by its whole key (narr:<manifest id>), not {ref!r}."
        row = await assets.get(session, uuid.UUID(prefix))
        lines = (row.manifest.get("narration") or []) if row is not None else []
        if not lines:
            return f"artifacts: no narration {ref}."
        tag = prefix[:8]
        return [(f"narr-{tag}-{line['name']}", await blobs.get(line["sha256"])) for line in lines]

    async def _upload(ctx: ToolContext, prefix: str) -> Fetched | None:
        sid = ctx.agent_session_id
        if sid is None:
            return None
        att_ctx = await attachments.session_read_context(ctx.session, sid)
        if att_ctx is None:
            return None
        if len(prefix) == 36:
            info = await attachments.get(att_ctx, prefix)
        else:
            info = await attachments.get_by_prefix(att_ctx, sid, prefix)
        # RLS scopes a read by domain, not by chat: another chat's file is a miss here.
        if info is None or info.session_id != sid:
            return None
        stem = _stem(info.filename)
        name = f"att-{info.id[:8]}" + (f"-{stem}" if stem else "")
        return [(f"{name}.{_ext(info.media_type, info.filename)}", await blobs.get(info.sha256))]

    return fetch
