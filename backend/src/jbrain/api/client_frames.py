"""How smoothly the owner's phone drew a streamed reply.

A slowdown while a reply streams happens on the phone, where nothing on the box can see it, and
a desktop browser with its CPU slowed is only a guess at one. So the PWA times its own frames
through each streamed turn and reports one summary when the turn ends. It is logged rather than
stored: `GET /api/debug/logs/api` reads it back (`client.stream_frames`), and a figure from
before the current build answers no question worth a table. Counts and times only, never the
chat's words.
"""

from __future__ import annotations

import structlog
from fastapi import APIRouter
from pydantic import BaseModel, Field

from jbrain.api.deps import OwnerDep

log = structlog.get_logger()

router = APIRouter(prefix="/client", tags=["client"])


class StreamFrames(BaseModel):
    # Turns in the chat, the reply included: the axis a slowdown grows along.
    turns: int = Field(ge=0, le=100_000)
    duration_ms: int = Field(ge=0, le=86_400_000)
    frames: int = Field(ge=0, le=100_000_000)
    p50_ms: float = Field(ge=0, le=86_400_000)
    p95_ms: float = Field(ge=0, le=86_400_000)
    max_ms: float = Field(ge=0, le=86_400_000)
    over_50ms: int = Field(ge=0, le=100_000_000)


@router.post("/stream-frames", status_code=204)
async def stream_frames(owner: OwnerDep, body: StreamFrames) -> None:
    log.info("client.stream_frames", **body.model_dump())
