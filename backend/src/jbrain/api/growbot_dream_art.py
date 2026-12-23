"""The creature's dream pictures, for the GrowBot sidecar
(docs/archive/GROWBOT_UPSTREAM_CATCHUP_PLAN.md U2): whether the box paints, the paint itself
(growbot/dream_art.py), and the newest picture kept with the persona (the `growbot_dream_pic`
migration).

`POST /api/debug/growbot/dream-art` (a debug token, plan U4) paints a fixed four-beat dream
outside any creature's limits and answers its timings, to measure the painter on the box.

Each internal route is the sidecar's (`require_growbot`) and names the phone and persona from the
phone's session; each one but the painter's on/off answers only the phone holding that persona,
as the soul routes do.
A paint's refusals are codes the page's breaker reads: 503 `busy`, `no_room`, `off` or `cold`
is an honest "not now" it does not count; 504 `slow` and 500 `broken` are failures it does.
"""

from __future__ import annotations

import re
import time
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, model_validator

from jbrain.api.deps import DebugDep
from jbrain.api.growbot_personas import PhoneIn, _away, _phone_ok, _repo
from jbrain.api.internal_auth import require_growbot
from jbrain.db.session import SessionContext
from jbrain.growbot import dream_art
from jbrain.growbot.dream_art import Ask, DreamArt, Refused
from jbrain.image_gen.render import GEN_MODEL

internal_router = APIRouter(prefix="/growbot", dependencies=[Depends(require_growbot)])
debug_router = APIRouter(prefix="/debug/growbot")

_SYSTEM_OWNER = SessionContext(principal_kind="owner")
# The page's kept picture is already quantized and under 60,000 characters; the column's CHECK
# is the same 64 KB.
PIC_MAX = 65536
# The whole value, not a prefix: the page writes it into an <img> it builds as HTML.
_PNG_URL = re.compile(r"data:image/png;base64,[A-Za-z0-9+/]+={0,2}")
# A dream's own time (`scratch.lastDream.t`, ms) is at most a day ahead of the box's: a value
# far past it would pin the kept picture against every later dream's.
_AHEAD_MS = 86_400_000
_STATUS: dict[str, int] = {
    "busy": 503,
    "no_room": 503,
    "off": 503,
    "cold": 503,
    "slow": 504,
    "broken": 500,
}

Line = Annotated[str, Field(max_length=dream_art.LINE_MAX * 2)]


def _painter(request: Request) -> DreamArt:
    painter = getattr(request.app.state, "growbot_dream_art", None)
    return painter if isinstance(painter, DreamArt) else DreamArt(None)


class StateOut(BaseModel):
    on: bool


@internal_router.post("/dream-art/state")
async def dream_art_state(request: Request, body: PhoneIn) -> StateOut:
    """Whether this box paints dreams: the sidecar asks once a minute, and the page loads its
    stage (and offers the Settings row) only when it does."""
    if not _phone_ok(body):
        raise HTTPException(status_code=401, detail="unauthorized")
    return StateOut(on=_painter(request).on())


class PaintIn(PhoneIn):
    op: Literal["paint", "warm"] = "paint"
    beats: Annotated[list[Line], Field(max_length=dream_art.BEATS_MAX * 2)] = []
    picture: Line = ""
    narration: Annotated[list[Line], Field(max_length=dream_art.LINES_MAX * 2)] = []
    scene: Line = ""
    aspect: Annotated[str, Field(max_length=16)] = "1:1"
    # What is left of the stage's 30 s when the sidecar sent this (it counts its own queue).
    budget_s: float = Field(
        default=dream_art.BUDGET_MAX_S, ge=0, le=dream_art.BUDGET_LATER_MAX_S, allow_inf_nan=False
    )
    # The box's own paint of a dream it dreamt after a visit (plan U3): a longer deadline, which
    # a phone's paint, with a stage waiting on it, never gets.
    later: bool = False

    @model_validator(mode="after")
    def _budget(self) -> PaintIn:
        if not self.later and self.budget_s > dream_art.BUDGET_MAX_S:
            raise ValueError("a phone's paint has the stage's deadline")
        return self


class PaintOut(BaseModel):
    dataUrl: str  # noqa: N815 — the stage's own name
    model: str
    usage: dict[str, float]


@internal_router.post("/dream-art", response_model=None)
async def dream_art_paint(request: Request, body: PaintIn) -> PaintOut | JSONResponse:
    """One paint for the dream the phone is telling, or (`op: warm`) start loading the painter
    as the dream call goes out, answered 202 at once. Only the phone holding the persona."""
    if not _phone_ok(body):
        raise HTTPException(status_code=401, detail="unauthorized")
    repo = _repo(request)
    held = await repo.pull(_SYSTEM_OWNER, body.persona, body.phone, with_soul=False)
    if isinstance(held, str):
        raise _away(held)
    painter = _painter(request)
    if not painter.allow(body.persona.lower(), body.op):
        raise HTTPException(status_code=503, detail="busy")
    if body.op == "warm":
        got = painter.warm()
        if got != "started":
            raise HTTPException(status_code=503, detail=got)
        return JSONResponse(status_code=202, content={"warm": got})
    ask = Ask.of(
        beats=list(body.beats),
        picture=body.picture,
        narration=list(body.narration),
        scene=body.scene,
        aspect=body.aspect,
    )
    if ask.empty():
        raise HTTPException(status_code=400, detail="nothing to paint")
    prefs = await repo.phone_prefs(_SYSTEM_OWNER, body.persona, body.phone)
    if isinstance(prefs, str):
        raise _away(prefs)
    shown = prefs[1] or {}
    # Upstream's own switch (prompts.js gbTalkGrown): anything but "grownup" is kid talk.
    kid = shown.get("gb_talk") != "grownup"
    # Read first: the answer names the klein this paint runs on, the 4B or the 9B beside it.
    model = painter.model() or GEN_MODEL
    try:
        png = await painter.paint(
            ask, face=held.face, kid=kid, budget_s=body.budget_s, later=body.later
        )
    except Refused as exc:
        raise HTTPException(status_code=_STATUS[exc.why], detail=exc.why) from None
    return PaintOut(dataUrl=dream_art.data_url(png), model=model, usage={"cost": 0})


class PicIn(PhoneIn):
    ld: int = Field(ge=0, le=2**53)
    png: Annotated[str, Field(max_length=PIC_MAX)]


class PicOut(BaseModel):
    ld: int | None = None
    png: str | None = None


@internal_router.post("/dreampic")
async def keep_dream_pic(request: Request, body: PicIn) -> dict[str, bool]:
    """The picture the page kept for its newest dream (`ld`, the dream's own time), from the
    phone holding the persona. An older dream's never replaces a newer one's."""
    if not _phone_ok(body):
        raise HTTPException(status_code=401, detail="unauthorized")
    if not _PNG_URL.fullmatch(body.png):
        raise HTTPException(status_code=400, detail="a PNG data URL")
    if body.ld > time.time() * 1000 + _AHEAD_MS:
        raise HTTPException(status_code=400, detail="a dream from the future")
    got = await _repo(request).keep_dream_pic(
        _SYSTEM_OWNER, body.persona, body.phone, body.ld, body.png
    )
    if isinstance(got, str):
        raise _away(got)
    return {"kept": got}


@internal_router.post("/dreampic/get")
async def get_dream_pic(request: Request, body: PhoneIn) -> PicOut:
    """The kept picture for a boot that skipped the soul pull (a write was pending)."""
    if not _phone_ok(body):
        raise HTTPException(status_code=401, detail="unauthorized")
    got = await _repo(request).dream_pic(_SYSTEM_OWNER, body.persona, body.phone)
    if isinstance(got, str):
        raise _away(got)
    return PicOut() if got is None else PicOut(ld=got[0], png=got[1])


# A dream like the ones the stage asks for: four beats, the creature in one of them, so the
# grid's keeping (cells apart, one subject each) can be judged by eye on the returned picture.
_PROBE_BEATS = ["a big oak tree at dusk", "me on a hill", "a small orange cat", "a red kite"]


class ProbeIn(BaseModel):
    resolution: Literal["tiny", "small"] = dream_art.RESOLUTION
    beats: Annotated[list[Line], Field(min_length=1, max_length=dream_art.BEATS_MAX)] = _PROBE_BEATS
    face: Annotated[str, Field(max_length=32)] = "ember"
    kid: bool = True
    # Paints the same dream again straight after, so one call times a cold and a warm paint.
    twice: bool = True


class ProbeOut(BaseModel):
    resolution: str
    grid: bool
    seconds: list[float]
    dataUrl: str  # noqa: N815 — the stage's own name
    kb: int


@debug_router.post("/dream-art")
async def debug_dream_art(request: Request, body: ProbeIn, _p: DebugDep) -> ProbeOut:
    """Paint a fixed dream (or the beats given) and answer each paint's seconds: the first is
    cold when the painter wasn't loaded, the second warm. Outside any creature's limits, with
    the box's own paint's deadline; refused like a paint (503 busy, no_room, off or cold, 504
    slow)."""
    painter = _painter(request)
    ask = Ask.of(beats=list(body.beats), picture="", narration=[], scene="", aspect="9:16")
    if ask.empty():
        raise HTTPException(status_code=422, detail="nothing to paint")
    seconds: list[float] = []
    png = b""
    for _ in range(2 if body.twice else 1):
        start = time.monotonic()
        try:
            png = await painter.paint(
                ask,
                face=body.face,
                kid=body.kid,
                budget_s=dream_art.BUDGET_LATER_MAX_S,
                later=True,
                resolution=body.resolution,
            )
        except Refused as exc:
            raise HTTPException(status_code=_STATUS[exc.why], detail=exc.why) from None
        seconds.append(round(time.monotonic() - start, 2))
    url = dream_art.data_url(png)
    return ProbeOut(
        resolution=body.resolution, grid=ask.grid, seconds=seconds, dataUrl=url, kb=len(png) // 1024
    )
