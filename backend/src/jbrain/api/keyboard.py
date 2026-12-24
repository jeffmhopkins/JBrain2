"""The phone keyboard's AI presets (`keyboard/rewrite.py`): a field's text and a preset in, the
rewrite out. Owner-only; the phone keeps the original for Undo, so nothing is stored here."""

from __future__ import annotations

import asyncio
from typing import cast

import structlog
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from jbrain.api.deps import OwnerDep
from jbrain.keyboard import rewrite as kb
from jbrain.llm.router import LlmRouter

log = structlog.get_logger()

router = APIRouter(prefix="/keyboard", tags=["keyboard"])

# Under the phone's own 90 s wait, so the phone hears why rather than timing out itself.
TIMEOUT_S = 80.0


class RewriteIn(BaseModel):
    text: str = Field(min_length=1, max_length=kb.MAX_CHARS)
    preset: kb.Preset


class RewriteOut(BaseModel):
    text: str


@router.post("/rewrite")
async def rewrite(owner: OwnerDep, body: RewriteIn, request: Request) -> RewriteOut:
    if not body.text.strip():
        raise HTTPException(status_code=400, detail="nothing to rewrite")
    llm = cast(LlmRouter, request.app.state.llm_router)
    try:
        text = await asyncio.wait_for(kb.rewrite(llm, body.text, body.preset), TIMEOUT_S)
    except TimeoutError as exc:
        log.warning("keyboard.rewrite_timeout", preset=body.preset)
        raise HTTPException(status_code=504, detail="the model took too long") from exc
    except Exception as exc:  # noqa: BLE001 — any model fault reads the same to the phone
        log.warning("keyboard.rewrite_failed", preset=body.preset, error=repr(exc))
        raise HTTPException(status_code=502, detail="the model couldn't rewrite that") from exc
    return RewriteOut(text=text)
