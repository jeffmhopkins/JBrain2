"""The Image launcher's writing help: `POST /images/assist` drafts a render prompt or an edit
instruction with the agent's model, fresh, built on the owner's words, or revised by their own
direction, as the Music launcher's `/music/assist` does for a style and lyrics.

`OwnerDep` only. It reads and writes no table (a draft goes back to the form, never stored),
so there is no RLS surface; the model call goes through the LLM router (rule 1). Mounted
always, like `/music/assist`: drafting needs a model, not ComfyUI.
"""

from __future__ import annotations

from typing import Literal, cast

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from jbrain.api.deps import OwnerDep
from jbrain.image_gen import assist
from jbrain.llm.errors import LlmError
from jbrain.music.assist import AssistError, Conversant

router = APIRouter(prefix="/images")


class AssistIn(BaseModel):
    # prompt is the Generate tab's prompt; instruction is the Edit tab's edit instruction.
    field: Literal["prompt", "instruction"]
    # random drafts from scratch; expand builds on `text`; edit revises it by `change`.
    mode: Literal["random", "expand", "edit"]
    text: str = Field(default="", max_length=2000)
    change: str = Field(default="", max_length=600)
    # The Generate tab's frame, so a draft composes for it.
    aspect: str = Field(default="square", max_length=16)
    # How many reference images ride the edit, so the instruction gives each a role.
    references: int = Field(default=0, ge=0, le=2)


class AssistOut(BaseModel):
    text: str


@router.post("/assist")
async def assist_image(body: AssistIn, _owner: OwnerDep, request: Request) -> AssistOut:
    llm = getattr(request.app.state, "llm_router", None)
    if llm is None:
        raise HTTPException(503, "No model is available on this box.")
    convo = cast(Conversant, llm)
    idea = "" if body.mode == "random" else body.text
    change = body.change if body.mode == "edit" else ""
    what = "a prompt" if body.field == "prompt" else "an edit instruction"
    if body.mode != "random" and not idea.strip():
        raise HTTPException(400, f"Write {what} first.")
    if body.mode == "edit" and not change.strip():
        raise HTTPException(400, "Say what to change.")
    try:
        if body.field == "prompt":
            text = await assist.draft_prompt(convo, idea=idea, aspect=body.aspect, change=change)
        else:
            text = await assist.draft_instruction(
                convo, idea=idea, references=body.references, change=change
            )
    except AssistError as exc:
        raise HTTPException(502, str(exc)) from None
    except LlmError:
        raise HTTPException(503, "The model isn't answering; try again in a moment.") from None
    return AssistOut(text=text)
