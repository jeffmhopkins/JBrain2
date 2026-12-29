"""`/api/puppets`: the Puppets screen's backend (docs/plans/PUPPETS_PLAN.md §4, P2).

List the puppets (Tinker Tom and Scout first, locked, then the owner's kept ones and, when
asked, the day's drafts), draw a new one from words, keep, rename or delete one, and speak a
line in a puppet's voice with its mouth cues, so the screen can play the puppet saying it.
The screen only ever sends a puppet's id back, never a rig. All owner-only.
"""

from __future__ import annotations

import base64
import uuid
from collections.abc import Awaitable, Callable
from typing import Annotated, Any, cast

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from jbrain.api.deps import PrincipalDep, SettingsDep, owner_only
from jbrain.api.notes import SessionMakerDep, ctx_for
from jbrain.api.panel_agent import Voice
from jbrain.db.session import SessionContext
from jbrain.llm import LlmRouter
from jbrain.video import narration as speech
from jbrain.video import puppets
from jbrain.video.puppet_gen import WORDS_MAX, DrawError, draw
from jbrain.video.puppet_store import PuppetLimit, PuppetRepo, StoredPuppet

log = structlog.get_logger(__name__)
router = APIRouter(prefix="/puppets", dependencies=[Depends(owner_only)])

SAY_MAX = 300
# (wav, its length in seconds, mouth cues or None) for a line in a puppet's voice.
Said = tuple[bytes, float, list[dict[str, Any]] | None]
Say = Callable[[puppets.Puppet, str], Awaitable[Said]]


def _repo(maker: SessionMakerDep) -> PuppetRepo:
    return PuppetRepo(maker)


RepoDep = Annotated[PuppetRepo, Depends(_repo)]


def puppet_speaker(settings: SettingsDep) -> Say | None:
    """A line in a puppet's own voice on the box's Kokoro, with Rhubarb's cues; None when
    the box has no speech service. A dependency, so a test swaps in a fake."""
    if not settings.brain_tts_url:
        return None

    async def say(puppet: puppets.Puppet, words: str) -> Said:
        params = {"voice": puppet.voice}
        if puppet.speed != 1.0:
            params["speed"] = str(puppet.speed)
        clips = await speech.synthesize(
            [words], voice=Voice(params=params, lexicon={}), tts_url=settings.brain_tts_url
        )
        return clips[0].wav, clips[0].duration_s, clips[0].mouth

    return say


SayDep = Annotated[Say | None, Depends(puppet_speaker)]


def _out(puppet: puppets.Puppet, *, prompt: str = "", kept: bool = True) -> dict[str, Any]:
    return {
        "id": puppet.key,
        "name": puppet.name,
        "prompt": prompt,
        "rig": puppet.rig,
        "mouth": puppet.mouth,
        "motion": puppet.motion,
        "voice": puppet.voice,
        "speed": puppet.speed,
        "seed": puppet.seed,
        "kept": kept,
        "locked": puppet.locked,
    }


def _stored(p: StoredPuppet) -> dict[str, Any]:
    return _out(p.puppet, prompt=p.prompt, kept=p.kept)


async def find(repo: PuppetRepo, ctx: SessionContext, puppet_id: str) -> puppets.Puppet | None:
    """A built-in by its key, or the owner's puppet by its id; None for neither."""
    built = puppets.builtins().get(puppet_id)
    if built is not None:
        return built
    if not _is_uuid(puppet_id):
        return None
    stored = await repo.get(ctx, puppet_id)
    return stored.puppet if stored is not None else None


def _is_uuid(value: str) -> bool:
    try:
        uuid.UUID(value)
    except ValueError:
        return False
    return True


def _owned(puppet_id: str) -> str:
    if puppet_id in puppets.builtins():
        raise HTTPException(status_code=409, detail="Tinker Tom and Scout are locked")
    if not _is_uuid(puppet_id):
        raise HTTPException(status_code=404, detail="no such puppet")
    return puppet_id


@router.get("")
async def list_puppets(
    principal: PrincipalDep, repo: RepoDep, drafts: bool = False
) -> dict[str, Any]:
    mine = await repo.list(ctx_for(principal), drafts=drafts)
    return {
        "puppets": [_out(p) for p in puppets.builtins().values()] + [_stored(p) for p in mine],
        "voices": list(puppets.VOICES),
    }


@router.get("/{puppet_id}")
async def get_puppet(puppet_id: str, principal: PrincipalDep, repo: RepoDep) -> dict[str, Any]:
    built = puppets.builtins().get(puppet_id)
    if built is not None:
        return _out(built)
    stored = await repo.get(ctx_for(principal), _owned(puppet_id))
    if stored is None:
        raise HTTPException(status_code=404, detail="no such puppet")
    return _stored(stored)


class GenerateBody(BaseModel):
    words: str = Field(min_length=1, max_length=WORDS_MAX)
    # A puppet to refine ("same, but taller and green"), by id.
    start_from: str | None = Field(default=None, max_length=64)
    # A router spec to draw on instead of the task's own route: how the models are compared.
    model: str | None = Field(default=None, max_length=200)


@router.post("/generate", status_code=201)
async def generate(
    body: GenerateBody, request: Request, principal: PrincipalDep, repo: RepoDep
) -> dict[str, Any]:
    ctx = ctx_for(principal)
    base = None
    if body.start_from:
        base = await find(repo, ctx, body.start_from)
        if base is None:
            raise HTTPException(status_code=404, detail="no such puppet to start from")
    llm = cast(LlmRouter, request.app.state.llm_router)
    try:
        drawn = await draw(llm, body.words, base=base, model=body.model)
    except DrawError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    except Exception as e:  # noqa: BLE001 - the router's typed refusals and faults alike
        log.warning("puppets.generate_failed", error=type(e).__name__)
        raise HTTPException(status_code=502, detail="the model could not draw it") from None
    try:
        saved = await repo.add_draft(ctx, drawn, body.words)
    except PuppetLimit as e:
        raise HTTPException(status_code=409, detail=str(e)) from None
    return _stored(saved)


class UpdateBody(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=puppets.NAME_MAX)
    kept: bool | None = None


@router.patch("/{puppet_id}")
async def update_puppet(
    puppet_id: str, body: UpdateBody, principal: PrincipalDep, repo: RepoDep
) -> dict[str, Any]:
    stored = await repo.update(
        ctx_for(principal), _owned(puppet_id), name=body.name, kept=body.kept
    )
    if stored is None:
        raise HTTPException(status_code=404, detail="no such puppet")
    return _stored(stored)


@router.delete("/{puppet_id}", status_code=204)
async def delete_puppet(puppet_id: str, principal: PrincipalDep, repo: RepoDep) -> Response:
    if not await repo.delete(ctx_for(principal), _owned(puppet_id)):
        raise HTTPException(status_code=404, detail="no such puppet")
    return Response(status_code=204)


class SayBody(BaseModel):
    text: str = Field(min_length=1, max_length=SAY_MAX)


@router.post("/{puppet_id}/say")
async def say_line(
    puppet_id: str, body: SayBody, principal: PrincipalDep, repo: RepoDep, say: SayDep
) -> dict[str, Any]:
    """The line spoken in the puppet's voice, as a WAV with its mouth cues, for the screen to
    play with the puppet talking. A line without cues still plays; the puppet babbles."""
    if say is None:
        raise HTTPException(status_code=503, detail="this box has no speech service")
    puppet = await find(repo, ctx_for(principal), puppet_id)
    if puppet is None:
        raise HTTPException(status_code=404, detail="no such puppet")
    try:
        wav, duration, cues = await say(puppet, " ".join(body.text.split()))
    except speech.NarrationError as e:
        raise HTTPException(status_code=502, detail=str(e)) from None
    return {
        "audio": base64.b64encode(wav).decode("ascii"),
        "media_type": "audio/wav",
        "duration_s": duration,
        "cues": cues or [],
    }
