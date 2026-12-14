"""The Music launcher's writing help (docs/plans/MUSIC_GEN_PLAN.md): `POST /music/assist`
drafts a style caption or lyrics with the agent's model, fresh or built on the owner's words,
and `POST /music/assist/frame` picks a tempo and key that suit them.

`OwnerDep` only. It reads and writes no table (a draft goes back to the form, never stored),
so there is no RLS surface; the model call goes through the LLM router (rule 1).
"""

from __future__ import annotations

from typing import Literal, cast

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from jbrain.api.deps import OwnerDep
from jbrain.llm.errors import LlmError
from jbrain.music import assist

router = APIRouter(prefix="/music")

# The launcher's time signatures, as beats in a bar for the length reckoning ("6" is 6/8, read
# as three beats as the screen's own auto length does).
_BEATS = {"2": 2, "3": 3, "4": 4, "6": 3}


class AssistIn(BaseModel):
    field: Literal["style", "lyrics"]
    # random drafts from scratch; expand builds on what the field holds now; edit revises it
    # by the owner's own direction in `change`, as the RPG portrait's Change something.
    mode: Literal["random", "expand", "edit"]
    change: str = Field(default="", max_length=600)
    style: str = Field(default="", max_length=2000)
    lyrics: str = Field(default="", max_length=4000)
    language: str = Field(default="en", max_length=16)
    # Null is the launcher's auto length: the lyrics set it.
    duration_s: float | None = Field(default=None, ge=10, le=600)
    bpm: int | None = Field(default=None, ge=30, le=300)
    timesignature: str = Field(default="4", max_length=2)


class AssistOut(BaseModel):
    text: str


@router.post("/assist")
async def assist_music(body: AssistIn, _owner: OwnerDep, request: Request) -> AssistOut:
    llm = getattr(request.app.state, "llm_router", None)
    if llm is None:
        raise HTTPException(503, "No model is available on this box.")
    convo = cast(assist.Conversant, llm)
    own = body.style if body.field == "style" else body.lyrics
    idea = "" if body.mode == "random" else own
    change = body.change if body.mode == "edit" else ""
    if body.mode != "random" and not idea.strip():
        raise HTTPException(400, f"Write a few words of {body.field} first.")
    if body.mode == "edit" and not change.strip():
        raise HTTPException(400, "Say what to change.")
    try:
        if body.field == "style":
            text = await assist.draft_style(convo, idea=idea, lyrics=body.lyrics, change=change)
        else:
            text = await assist.draft_lyrics(
                convo,
                idea=idea,
                style=body.style,
                language=body.language,
                duration_s=body.duration_s,
                bpm=body.bpm,
                beats=_BEATS.get(body.timesignature, 4),
                change=change,
            )
    except assist.AssistError as exc:
        raise HTTPException(502, str(exc)) from None
    except LlmError:
        raise HTTPException(503, "The model isn't answering; try again in a moment.") from None
    return AssistOut(text=text)


class FrameIn(BaseModel):
    style: str = Field(max_length=2000)
    lyrics: str = Field(default="", max_length=4000)


class FrameOut(BaseModel):
    bpm: int
    keyscale: str


@router.post("/assist/frame")
async def suggest_music_frame(body: FrameIn, _owner: OwnerDep, request: Request) -> FrameOut:
    """A tempo and key that suit the style and lyrics the owner has (owner, 2026-12-14)."""
    llm = getattr(request.app.state, "llm_router", None)
    if llm is None:
        raise HTTPException(503, "No model is available on this box.")
    if not body.style.strip() and not body.lyrics.strip():
        raise HTTPException(400, "Write a style or lyrics first.")
    try:
        bpm, keyscale = await assist.suggest_frame(
            cast(assist.Conversant, llm), style=body.style, lyrics=body.lyrics
        )
    except assist.AssistError as exc:
        raise HTTPException(502, str(exc)) from None
    except LlmError:
        raise HTTPException(503, "The model isn't answering; try again in a moment.") from None
    return FrameOut(bpm=bpm, keyscale=keyscale)
