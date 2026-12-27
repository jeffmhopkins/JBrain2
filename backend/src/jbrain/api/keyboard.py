"""The phone keyboard's AI presets (`keyboard/rewrite.py`): a field's text and a preset in, the
rewrite out. Owner-only; the phone keeps the original for Undo, so nothing is stored here."""

from __future__ import annotations

import asyncio
from typing import Annotated, cast

import structlog
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, model_validator

from jbrain.api.deps import OwnerDep
from jbrain.keyboard import rewrite as kb
from jbrain.llm.router import LlmRouter

log = structlog.get_logger()

router = APIRouter(prefix="/keyboard", tags=["keyboard"])

# Under the phone's own 90 s wait, so the phone hears why rather than timing out itself.
TIMEOUT_S = 80.0


# Each piece is a part of the text, so no longer than it.
_Piece = Annotated[str, Field(max_length=kb.MAX_CHARS)]


class HowIn(BaseModel):
    """How the keyboard says the text was written; the rest was typed key by key."""

    said: list[_Piece] = Field(default_factory=list, max_length=kb.MAX_HOW)
    swiped: list[_Piece] = Field(default_factory=list, max_length=kb.MAX_HOW)


class RewriteIn(BaseModel):
    # Empty only for an ask that writes into an empty box (a custom rewrite).
    text: str = Field(max_length=kb.MAX_CHARS)
    preset: kb.Preset
    # Only for "custom": what the owner's own button does.
    instruction: str | None = Field(default=None, max_length=kb.MAX_INSTRUCTION)
    how: HowIn | None = None

    @model_validator(mode="after")
    def _custom_needs_instruction(self) -> RewriteIn:
        if self.preset == "custom" and not (self.instruction or "").strip():
            raise ValueError("a custom rewrite needs an instruction")
        return self


class RewriteOut(BaseModel):
    text: str


@router.post("/rewrite")
async def rewrite(owner: OwnerDep, body: RewriteIn, request: Request) -> RewriteOut:
    if not body.text.strip() and body.preset != "custom":
        raise HTTPException(status_code=400, detail="nothing to rewrite")
    how = kb.How(said=body.how.said, swiped=body.how.swiped) if body.how else None
    llm = cast(LlmRouter, request.app.state.llm_router)
    try:
        text = await asyncio.wait_for(
            kb.rewrite(llm, body.text, body.preset, body.instruction, how), TIMEOUT_S
        )
    except TimeoutError as exc:
        log.warning("keyboard.rewrite_timeout", preset=body.preset)
        raise HTTPException(status_code=504, detail="the model took too long") from exc
    except Exception as exc:  # noqa: BLE001 — any model fault reads the same to the phone
        log.warning("keyboard.rewrite_failed", preset=body.preset, error=repr(exc))
        raise HTTPException(status_code=502, detail="the model couldn't rewrite that") from exc
    return RewriteOut(text=text)
