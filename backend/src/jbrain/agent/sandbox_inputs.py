"""The chat's artifacts as files for `run_python` (owner, 2026-12-20: "allow it to have all
artifacts? Then they could do image and analysis and other things from any artifact link").

A ref is an artifact key as the Artifacts panel and `find_artifacts` write it (`img:<id>`,
`music:<id>`, `genvideo:<id>`, `narr:<manifest id>`, `att:<id>`), or a bare id (8 characters
are enough), tried as a picture, a track, a video, then an upload. Each comes back as the
stored bytes under a short name the snippet opens from `artifacts/`, or, for `cast_to_tv`
(`artifact_files`), as where the blob store keeps it, so a long video is streamed to the TV
rather than held in memory.

A picture, track or video the box made is the owner's (those rows carry no domain) and is
found by id under the owner's RLS session, as `view_images` and `find_artifacts` find them;
narration only from this chat's own manifest; and an upload only under its chat's read context
and only when it was uploaded into THIS chat, so a domain the chat cannot see stays out. Each
kind is loaded only for a turn holding a tool that already works with that kind
(`KIND_TOOLS`). Sizes are checked before a blob is read. Bytes come through the `BlobStore`.
A crew member loads only within its crew's reach (`chat_images.crew_reach`).
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

from jbrain.agent.chat_images import (
    CREW_MISS,
    CrewReach,
    crew_reach,
    id_prefix,
    sniff_image_media_type,
)
from jbrain.agent.chat_relays import lent_by
from jbrain.db.session import scoped_session

if TYPE_CHECKING:
    from pathlib import Path

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from jbrain.agent.attachments import TurnAttachmentRepo
    from jbrain.agent.loop import ToolContext
    from jbrain.models.images import GeneratedImageRepo
    from jbrain.models.music import GeneratedMusicRepo
    from jbrain.models.video import GeneratedVideoRepo, VideoAssetsRepo
    from jbrain.storage import BlobStore

# A ref's files: `(name under artifacts/, bytes)`, or why it can't be had. The int is how many
# bytes the call has left: a ref bigger than that is refused before its blob is read.
Fetched = list[tuple[str, bytes]]
ArtifactFetch = Callable[["ToolContext", str, int], Awaitable[Fetched | str]]
# The same files left where the blob store keeps them, for a caller that streams a video too
# big to hold in memory (`cast_to_tv`); nothing is read.
Located = list[tuple[str, "Path"]]
ArtifactFiles = Callable[["ToolContext", str, int], Awaitable[Located | str]]
# Before either: each file's name and blob, sized against the limit.
_Found = list[tuple[str, str]]
_MB = 1024 * 1024

_IMAGE_TOOLS = frozenset({"view_images", "generate_image", "edit_image", "find_artifacts"})
_MUSIC_TOOLS = frozenset({"generate_music", "edit_music", "make_loop", "track_levels"})
_VIDEO_TOOLS = frozenset({"video_assets", "make_video", "check_video", "find_artifacts"})
# Which tools a turn must hold for each kind: the ones that already show or make it.
KIND_TOOLS = {
    "img": _IMAGE_TOOLS,
    "music": _MUSIC_TOOLS | {"find_artifacts"},
    "video": _VIDEO_TOOLS,
    "narr": _VIDEO_TOOLS,
    "att": frozenset({"find_artifacts", "name_artifact", "view_images", "video_assets"}),
}
ALL_KIND_TOOLS = frozenset().union(*KIND_TOOLS.values())


class _TooBig(Exception):
    def __init__(self, size: int, limit: int):
        super().__init__(size, limit)
        self.size, self.limit = size, limit

    def words(self, ref: str) -> str:
        # The limit is the caller's: what a run_python call has left, or what a cast takes.
        # Saying the true one keeps the model from repeating a wrong cap to the owner.
        size, limit = _amount(self.size, up=True), _amount(max(0, self.limit), up=False)
        return f"artifacts: {ref} is {size}, over the {limit} this call can take."


def _amount(n: int, *, up: bool) -> str:
    """A size in whole MB, rounded the way that never shows a file inside its cap."""
    if n < _MB:
        return f"{n} bytes"
    return f"{-(-n // _MB) if up else n // _MB} MB"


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


def upload_name(attachment_id: str, filename: str, media_type: str) -> str:
    """An upload's file name under artifacts/: its id's first 8 and its own name's stem, so two
    uploads named alike never collide. Shared with a widget's `files`."""
    stem = _stem(filename)
    name = f"att-{attachment_id[:8]}" + (f"-{stem}" if stem else "")
    return f"{name}.{_ext(media_type, filename)}"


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
    """A ref's files as bytes, each read only once the whole ref fits the limit."""
    find = _finder(maker, blobs, images, music, videos, assets, attachments)

    async def fetch(ctx: ToolContext, ref: str, limit: int) -> Fetched | str:
        found = await find(ctx, ref, limit)
        if isinstance(found, str):
            return found
        try:
            return [(name, await blobs.get(sha)) for name, sha in found]
        except FileNotFoundError:
            return f"artifacts: {ref}'s file is missing from the box."

    return fetch


def artifact_files(
    *,
    maker: async_sessionmaker[AsyncSession],
    blobs: BlobStore,
    images: GeneratedImageRepo,
    music: GeneratedMusicRepo,
    videos: GeneratedVideoRepo,
    assets: VideoAssetsRepo,
    attachments: TurnAttachmentRepo,
) -> ArtifactFiles:
    """A ref's files where the blob store keeps them, found and sized as `artifact_inputs`
    finds them, so a cast reaches exactly what run_python would."""
    find = _finder(maker, blobs, images, music, videos, assets, attachments)

    async def files(ctx: ToolContext, ref: str, limit: int) -> Located | str:
        found = await find(ctx, ref, limit)
        if isinstance(found, str):
            return found
        return [(name, blobs.path_for(sha)) for name, sha in found]

    return files


def _finder(
    maker: async_sessionmaker[AsyncSession],
    blobs: BlobStore,
    images: GeneratedImageRepo,
    music: GeneratedMusicRepo,
    videos: GeneratedVideoRepo,
    assets: VideoAssetsRepo,
    attachments: TurnAttachmentRepo,
) -> Callable[[ToolContext, str, int], Awaitable[_Found | str]]:
    async def check(sha: str, limit: int) -> int:
        try:
            size = blobs.path_for(sha).stat().st_size
        except OSError:
            raise FileNotFoundError(sha) from None
        if size > limit:
            raise _TooBig(size, limit)
        return size

    def head(sha: str) -> bytes:
        """Enough of a picture to name its format by its magic bytes."""
        with blobs.path_for(sha).open("rb") as f:
            return f.read(16)

    async def find(ctx: ToolContext, ref: str, limit: int) -> _Found | str:
        kind, _, raw = ref.strip().rpartition(":")
        kind = kind.lower()
        prefix = id_prefix(raw)
        if kind not in _KINDS or prefix is None:
            return (
                f"artifacts: {ref!r} is not an artifact key or id (img:, music:, genvideo:,"
                " narr: or att: and an id, as find_artifacts lists them)."
            )
        held = ctx.agent_tools

        def may(k: str) -> bool:
            return bool(KIND_TOOLS[k] & held)

        want = "video" if kind == "genvideo" else kind
        # `video:` is a made video or an uploaded one (the panel keys both so); `genvideo:` is
        # only the made one.
        if want and not (may(want) or (kind == "video" and may("att"))):
            return (
                f"artifacts: this assistant has no tool that works with {kind}: artifacts,"
                f" so it can't load {ref}."
            )
        whole = len(prefix) == 36
        if whole:
            try:
                uuid.UUID(prefix)
            except ValueError:
                return f"artifacts: {ref!r} is not an id."
        reach = crew_reach(ctx)
        if reach is not None:
            return await _crew_fetch(ctx, reach, kind, prefix, ref, limit)
        try:
            async with scoped_session(maker, ctx.session) as session:
                if kind in ("", "img") and may("img"):
                    row = await (
                        images.get(session, prefix)
                        if whole
                        else images.get_by_prefix(session, prefix)
                    )
                    if row is not None:
                        await check(row.blob_sha256, limit)
                        ext = _ext(sniff_image_media_type(head(row.blob_sha256)) or "")
                        return [(f"img-{str(row.id)[:8]}.{ext}", row.blob_sha256)]
                if kind in ("", "music") and may("music"):
                    track = await (
                        music.get(session, prefix)
                        if whole
                        else music.get_by_prefix(session, prefix)
                    )
                    if track is not None:
                        await check(track.blob_sha256, limit)
                        name = f"music-{str(track.id)[:8]}.{_ext(track.media_type)}"
                        return [(name, track.blob_sha256)]
                if kind in ("", "genvideo", "video") and may("video"):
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
                        await check(video.blob_sha256, limit)
                        return [(f"video-{str(video.id)[:8]}.mp4", video.blob_sha256)]
                if kind == "narr" and may("narr"):
                    return await _narration(ctx, session, ref, prefix, limit)
            if kind in ("", "att", "video") and may("att"):
                found = await _upload(ctx, prefix, limit)
                if found is not None:
                    return found
        except FileNotFoundError:
            return f"artifacts: {ref}'s file is missing from the box."
        except _TooBig as big:
            return big.words(ref)
        return f"artifacts: no artifact {ref} found; find_artifacts lists this chat's."

    async def _crew_fetch(
        ctx: ToolContext, reach: CrewReach, kind: str, prefix: str, ref: str, limit: int
    ) -> _Found | str:
        """A child's load, held to its crew's reach (BUILDER_AGENTS_PLAN.md §4.3): a picture
        or track the crew stored or jerv handed over, and an upload only by hand-over, read in
        jerv's chat where it was attached; a made video the crew made or jerv handed over; and
        narration only by hand-over, from jerv's chat's own recording."""
        if kind not in ("", "img", "att", "music", "genvideo", "video", "narr"):
            return (
                f"artifacts: a crew member loads only pictures (img:), tracks (music:), videos"
                f" (genvideo:), narration (narr:) and handed-over files (att:), not {ref}."
            )
        try:
            if kind in ("", "img") and reach.chat is not None:
                async with scoped_session(maker, ctx.session) as session:
                    row = await images.get_in_crew(
                        session, prefix, chat=reach.chat, granted=reach.images
                    )
                if row is not None:
                    await check(row.blob_sha256, limit)
                    ext = _ext(sniff_image_media_type(head(row.blob_sha256)) or "")
                    return [(f"img-{str(row.id)[:8]}.{ext}", row.blob_sha256)]
            held = ctx.agent_tools
            if kind in ("", "music") and reach.chat is not None and KIND_TOOLS["music"] & held:
                async with scoped_session(maker, ctx.session) as session:
                    track = await music.get_in_crew(
                        session, prefix, chat=reach.chat, granted=reach.music
                    )
                if track is not None:
                    await check(track.blob_sha256, limit)
                    name = f"music-{str(track.id)[:8]}.{_ext(track.media_type)}"
                    return [(name, track.blob_sha256)]
            # Each kind only for a role that holds a tool for it, as for tracks: a reviewer's
            # view_images must not open the turn's handed videos to its run_python.
            videos_held = bool(KIND_TOOLS["video"] & held)
            if kind in ("", "genvideo", "video") and reach.chat is not None and videos_held:
                async with scoped_session(maker, ctx.session) as session:
                    video = await videos.get_in_crew(
                        session, prefix, chat=reach.chat, granted=reach.videos
                    )
                if video is not None:
                    if not video.blob_sha256:
                        return f"artifacts: video {ref} has no finished file yet ({video.status})."
                    await check(video.blob_sha256, limit)
                    return [(f"video-{str(video.id)[:8]}.mp4", video.blob_sha256)]
            if kind == "narr" and reach.chat is not None and KIND_TOOLS["narr"] & held:
                whole = len(prefix) == 36
                if whole and uuid.UUID(prefix) in reach.narration:
                    async with scoped_session(maker, ctx.session) as session:
                        return await _narration(
                            ctx, session, ref, prefix, limit, chat=str(reach.chat)
                        )
            # A hand-over names the whole id, so a shortened one is no grant's.
            granted = len(prefix) == 36 and uuid.UUID(prefix) in reach.attachments
            if kind in ("", "att") and reach.chat is not None and granted:
                found = await _upload(ctx, prefix, limit, chat=str(reach.chat))
                if found is not None:
                    return found
        except FileNotFoundError:
            return f"artifacts: {ref}'s file is missing from the box."
        except _TooBig as big:
            return big.words(ref)
        return f"artifacts: {CREW_MISS}"

    async def _narration(
        ctx: ToolContext,
        session: AsyncSession,
        ref: str,
        prefix: str,
        limit: int,
        *,
        chat: str | None = None,
    ) -> _Found | str:
        if len(prefix) != 36:
            return f"artifacts: give narration by its whole key (narr:<manifest id>), not {ref!r}."
        row = await assets.get(session, uuid.UUID(prefix))
        # A crew member's handed narration is jerv's chat's recording, not its own.
        sid = chat or ctx.agent_session_id
        if row is None or sid is None or str(row.agent_session_id) != sid:
            return f"artifacts: no narration {ref} in this chat."
        lines = row.manifest.get("narration") or []
        if not lines:
            return f"artifacts: no narration {ref} in this chat."
        tag = prefix[:8]
        out: _Found = []
        for line in lines:
            limit -= await check(line["sha256"], limit)
            out.append((f"narr-{tag}-{line['name']}", line["sha256"]))
        return out

    async def _upload(
        ctx: ToolContext, prefix: str, limit: int, *, chat: str | None = None
    ) -> _Found | None:
        sid = chat or ctx.agent_session_id
        if sid is None:
            return None
        att_ctx = await attachments.session_read_context(ctx.session, sid)
        if att_ctx is None:
            return None
        if len(prefix) == 36:
            info = await attachments.get(att_ctx, prefix)
        else:
            info = await attachments.get_by_prefix(att_ctx, sid, prefix)
        # RLS scopes a read by domain, not by chat: another chat's file is a miss here, unless
        # it lent this one the file with a message (a live link, checked now). A crew member's
        # read never takes a lent file: it works from what jerv makes of it.
        if info is not None and info.session_id != sid:
            lent = (
                await lent_by(maker, ctx.session, sid, f"att:{info.id}", info.session_id)
                if chat is None and ctx.depth == 0
                else None
            )
            if lent is None or lent != info.session_id:
                info = None
        if info is None:
            return None
        await check(info.sha256, limit)
        return [(upload_name(info.id, info.filename, info.media_type), info.sha256)]

    return find
