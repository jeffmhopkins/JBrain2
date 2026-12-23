"""A motion event's still, kept and read back as a camera image (`generated_images` with
`provenance='camera'` and its camera's id), the way jerv's `camera_look` keeps one, so the
gallery, the image tools and retention treat them alike."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.agent.chat_images import PROVENANCE_CAMERA, persist_chat_image
from jbrain.cameras.config import CameraConfig
from jbrain.cameras.motion import KeepStill
from jbrain.db.session import SessionContext, scoped_session
from jbrain.models.images import GeneratedImageRepo
from jbrain.storage import BlobStore


def camera_still_keeper(
    maker: async_sessionmaker[AsyncSession], blobs: BlobStore, repo: GeneratedImageRepo
) -> KeepStill:
    async def keep(ctx: SessionContext, camera: CameraConfig, frame: bytes) -> str | None:
        row = await persist_chat_image(
            maker,
            ctx,
            blobs,
            repo,
            data=frame,
            provenance=PROVENANCE_CAMERA,
            model="thingino",
            prompt=f"motion still from camera {camera.name}",
            camera_id=camera.id,
        )
        return str(row.id)

    return keep


def camera_still_loader(
    maker: async_sessionmaker[AsyncSession], blobs: BlobStore
) -> Callable[[SessionContext, str], Awaitable[bytes | None]]:
    async def load(ctx: SessionContext, image_id: str) -> bytes | None:
        async with scoped_session(maker, ctx) as session:
            row = await GeneratedImageRepo().get(session, image_id)
        return await blobs.get(row.blob_sha256) if row is not None else None

    return load
