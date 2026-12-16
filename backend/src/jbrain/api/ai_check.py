"""`POST /ai-check/image`: the image viewer's "Is this AI?" check.

The PWA posts the bytes of the picture already open in its viewer (it fetched them to show
it, from a route the owner can read), and this forwards them to the on-box `aidetect`
sidecar and returns its verdict. Taking bytes rather than an id keeps one route for every
kind of picture the viewer shows (attachments, generated and fetched images, renders).

`OwnerDep` only. It reads and writes no table and stores nothing, so there is no RLS
surface; the sidecar keeps nothing it is shown either.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from jbrain.agent.aidetecttools import describe
from jbrain.api.deps import OwnerDep
from jbrain.vision import AiDetectClient, AiDetectError

router = APIRouter(prefix="/ai-check")

# The sidecar's own cap; checked here first so an oversized body never crosses the network.
MAX_IMAGE_BYTES = 40 * 1024 * 1024


class ModelScoreOut(BaseModel):
    name: str
    probability: float
    flagged: bool


class AiCheckOut(BaseModel):
    verdict: str
    models: list[ModelScoreOut]
    caveats: list[str]
    # The same sentence-per-line reading jerv's tool returns, so the two never word it apart.
    summary: str


async def _read_capped(request: Request) -> bytes | None:
    """The body, or None once it passes MAX_IMAGE_BYTES — counted as it arrives, because a
    chunked upload carries no Content-Length to check up front."""
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_IMAGE_BYTES:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


@router.post("/image")
async def check_image(_owner: OwnerDep, request: Request) -> AiCheckOut:
    client: AiDetectClient | None = getattr(request.app.state, "aidetect", None)
    if client is None or not client.configured:
        raise HTTPException(503, "The AI image checker isn't set up on this box.")
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > MAX_IMAGE_BYTES:
        raise HTTPException(413, "That image is too large to check.")
    data = await _read_capped(request)
    if data is None:
        raise HTTPException(413, "That image is too large to check.")
    if not data:
        raise HTTPException(400, "No image was sent.")
    media_type = request.headers.get("content-type") or "application/octet-stream"
    try:
        result = await client.detect_image(data, media_type)
    except AiDetectError as exc:
        raise HTTPException(exc.status if exc.refused else 503, exc.user_message) from exc
    return AiCheckOut(
        verdict=result.verdict,
        models=[
            ModelScoreOut(name=m.name, probability=m.probability, flagged=m.flagged)
            for m in result.models
        ],
        caveats=list(result.caveats),
        summary=describe(result),
    )
