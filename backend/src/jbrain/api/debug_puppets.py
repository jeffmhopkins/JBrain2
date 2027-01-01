"""`/api/debug/puppets/*` — the puppet generator, measured from a debug token.

PUPPETS_PLAN.md §3 leaves the drawing model open until the box's models are tried on the same
prompts, and the owner has no terminal (CLAUDE.md #10). This draws one puppet on a chosen local
model the way the Puppets screen does, through the same one-at-a-time hold, and answers with
the rig, how long it took, and the model's thinking. Nothing is stored: a drawing that is
worth keeping is drawn again from the screen. A drawing takes minutes, past the tunnel's edge
limit, so it runs in the background and is polled.

`/mouth-check` runs the painted puppet's mouth check (`puppet_picture.mouth_read`) on
pictures the caller sends, with or without a reference picture of the shape, so whether a
reference helps the box's vision model is measured before any puppet is checked with one.

`/{id}/say` speaks a line as the owner's puppet does and answers with its mouth cues and
loudness, never its audio, so a mouth that won't move is read without the screen.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import io
import re
import time
import uuid
from typing import Any, cast

from fastapi import APIRouter, HTTPException, Request
from PIL import Image, UnidentifiedImageError
from pydantic import BaseModel, Field

from jbrain.api.debug_tts import _levels as levels_of
from jbrain.api.debug_tts import _owner_store
from jbrain.api.deps import DebugDep, SettingsDep
from jbrain.api.puppets import SAY_MAX, DrawJob, _model_spec, find, page_key, speaker_for
from jbrain.audio import voice_clones as vc
from jbrain.llm import LlmRouter
from jbrain.llm import live as live_parts
from jbrain.video import gesture_tags, puppet_gen, puppet_picture, puppets
from jbrain.video import narration as speech
from jbrain.video.puppet_gen import WORDS_MAX, DrawError, draw
from jbrain.video.puppet_store import PuppetRepo

router = APIRouter(prefix="/debug/puppets")
_KEPT = 12


class DrawProbeBody(BaseModel):
    words: str = Field(min_length=1, max_length=WORDS_MAX)
    # A local catalog id, as `debug-connect.sh llm` lists them; empty is the route's own pick.
    model: str | None = Field(default=None, max_length=100)
    seed: int | None = Field(default=None, ge=1, le=2_000_000_000)


class _Probe:
    def __init__(self, body: DrawProbeBody) -> None:
        self.id = uuid.uuid4().hex
        self.body = body
        self.job = DrawJob(id=self.id, words=body.words)
        self.started = time.monotonic()
        self.seconds: float | None = None
        self.rig = ""
        self.svg = ""
        self.name = ""
        self.voice = ""
        self.mouth: dict[str, Any] = {}

    def out(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "words": self.body.words,
            "model": self.body.model or "",
            "status": self.job.status,
            "error": self.job.error,
            "seconds": self.seconds
            if self.seconds is not None
            else round(time.monotonic() - self.started, 1),
            "thinking": self.job.thinking,
            "written": self.job.written,
            "name": self.name,
            "voice": self.voice,
            "mouth": self.mouth,
            "rig_bytes": len(self.rig.encode()),
            "rig": self.rig,
            "svg": self.svg,
        }


_PROBES: dict[str, _Probe] = {}
_TASKS: set[asyncio.Task[None]] = set()


@router.post("/draw", status_code=202)
async def start_draw(body: DrawProbeBody, request: Request, _p: DebugDep) -> dict[str, Any]:
    """Draw one puppet unsaved; poll `GET /draw/{id}`."""
    request.state.debug_detail = f"puppet draw on {body.model or 'its route'}"
    llm = getattr(request.app.state, "llm_router", None)
    if llm is None:
        raise HTTPException(status_code=409, detail="this box has no model router")
    if body.model and _model_spec(body.model) is None:
        raise HTTPException(status_code=422, detail=f"no local model {body.model!r}")
    if not puppet_gen.claim():
        raise HTTPException(status_code=409, detail="a puppet is already being drawn")
    probe = _Probe(body)
    _PROBES[probe.id] = probe
    while len(_PROBES) > _KEPT:
        del _PROBES[next(iter(_PROBES))]

    async def run() -> None:
        try:
            with live_parts.watching(probe.job.heard):
                drawn = await draw(
                    cast(LlmRouter, llm),
                    body.words,
                    model=_model_spec(body.model),
                    seed=body.seed,
                    claimed=True,
                )
            probe.rig, probe.name = drawn.rig, drawn.name
            probe.voice, probe.mouth = drawn.voice, dict(drawn.mouth)
            probe.svg = puppets.rig_for_page(drawn.rig, page_key("p" + probe.id[:14]))
            probe.job.status = "done"
        except DrawError as exc:
            probe.job.status, probe.job.error = "failed", str(exc)
        except Exception as exc:  # noqa: BLE001 - a probe that dies must not read as drawing
            probe.job.status, probe.job.error = "failed", f"{type(exc).__name__}: {exc}"
        finally:
            probe.seconds = round(time.monotonic() - probe.started, 1)
            puppet_gen.release()

    task = asyncio.create_task(run())
    _TASKS.add(task)
    task.add_done_callback(_TASKS.discard)
    return probe.out()


@router.get("/draw/{probe_id}")
async def draw_status(probe_id: str, _p: DebugDep) -> dict[str, Any]:
    probe = _PROBES.get(probe_id)
    if probe is None:
        raise HTTPException(status_code=404, detail="no such drawing (it may have aged out)")
    return probe.out()


# One picture of the check, as base64: a 512-pixel face is a few tens of KB.
_PICTURE_B64_MAX = 4_000_000
_PICTURE_PIXELS = 2048 * 2048


class MouthCheckBody(BaseModel):
    face: str = Field(min_length=1, max_length=_PICTURE_B64_MAX)
    other: str = Field(min_length=1, max_length=_PICTURE_B64_MAX)
    # A mouth shape (mm, ee, eh, ah, oh, oo, fv); none is a blink, checked as `SAME_ASK`.
    shape: str | None = Field(default=None, max_length=8)
    look: str = Field(default="clay", max_length=16)
    teeth: str | None = Field(default=None, max_length=_PICTURE_B64_MAX)
    reference: str | None = Field(default=None, max_length=_PICTURE_B64_MAX)
    # Another wording of the check to try; empty is the shipped one.
    ask: str | None = Field(default=None, max_length=4000)


def _picture(data: str, what: str) -> Image.Image:
    # The formats a puppet's pictures come in, and only those decoders: Pillow can open many
    # more, some through outside programs.
    try:
        img = Image.open(
            io.BytesIO(base64.b64decode(data, validate=True)), formats=["PNG", "JPEG", "WEBP"]
        )
    except Image.DecompressionBombError as exc:
        raise HTTPException(status_code=400, detail=f"the {what} picture is too big") from exc
    except (binascii.Error, UnidentifiedImageError, OSError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=f"the {what} picture can't be read") from exc
    if img.width * img.height > _PICTURE_PIXELS:
        raise HTTPException(status_code=400, detail=f"the {what} picture is too big")
    try:
        return img.convert("RGB")
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=f"the {what} picture can't be read") from exc


def _pictures(body: MouthCheckBody) -> list[Image.Image | None]:
    return [
        _picture(body.face, "face"),
        _picture(body.other, "other"),
        _picture(body.teeth, "teeth") if body.teeth else None,
        _picture(body.reference, "reference") if body.reference else None,
    ]


class _Check:
    def __init__(self) -> None:
        self.id = uuid.uuid4().hex
        self.status = "checking"
        self.started = time.monotonic()
        self.seconds: float | None = None
        self.changed: str | None = None
        self.text = ""
        self.error = ""

    def out(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "status": self.status,
            "seconds": self.seconds
            if self.seconds is not None
            else round(time.monotonic() - self.started, 1),
            "same": self.changed is None,
            "changed": self.changed,
            "text": self.text,
            "error": self.error,
        }


_CHECKS: dict[str, _Check] = {}
# One check at a time, and none while a puppet is painted: each is a call on the box's one
# local vision model, which the painting's own checks are waiting on.
_CHECKING = asyncio.Lock()


@router.post("/mouth-check", status_code=202)
async def start_mouth_check(body: MouthCheckBody, request: Request, _p: DebugDep) -> dict[str, Any]:
    """Run one mouth check on the box's vision model; poll `GET /mouth-check/{id}`. A custom
    `ask` is sent as it is, with the reference still attached last."""
    request.state.debug_detail = f"puppet mouth check {body.shape or 'blink'}"
    llm = getattr(request.app.state, "llm_router", None)
    if llm is None:
        raise HTTPException(status_code=409, detail="this box has no model router")
    look = puppet_picture.LOOKS_BY_NAME.get(body.look)
    if look is None:
        raise HTTPException(status_code=422, detail=f"no look {body.look!r}")
    if body.shape is not None and body.shape not in look.looks:
        raise HTTPException(status_code=422, detail=f"{body.look} has no mouth {body.shape!r}")
    if body.reference and body.shape is None:
        raise HTTPException(status_code=422, detail="a reference is for a mouth shape")
    if _CHECKING.locked() or puppet_gen.drawing():
        raise HTTPException(status_code=409, detail="the vision model is busy with a puppet")
    # Taken before the decode's await, so a second request meanwhile sees it held.
    await _CHECKING.acquire()
    try:
        face, other, teeth, reference = await asyncio.to_thread(_pictures, body)
    except BaseException:
        _CHECKING.release()
        raise
    assert face is not None and other is not None
    check = _Check()
    _CHECKS[check.id] = check
    while len(_CHECKS) > _KEPT:
        del _CHECKS[next(iter(_CHECKS))]

    async def run() -> None:
        try:
            check.changed, check.text = await puppet_picture.mouth_read(
                cast(LlmRouter, llm),
                face,
                other,
                local_only=True,
                shape=body.shape,
                teeth=teeth,
                look=look,
                reference=reference,
                ask=body.ask or None,
            )
            check.status = "done"
        except Exception as exc:  # noqa: BLE001 - a probe that dies must not read as checking
            check.status, check.error = "failed", f"{type(exc).__name__}: {exc}"
        finally:
            check.seconds = round(time.monotonic() - check.started, 1)
            _CHECKING.release()

    task = asyncio.create_task(run())
    _TASKS.add(task)
    task.add_done_callback(_TASKS.discard)
    return check.out()


@router.get("/mouth-check/{check_id}")
async def mouth_check_status(check_id: str, _p: DebugDep) -> dict[str, Any]:
    check = _CHECKS.get(check_id)
    if check is None:
        raise HTTPException(status_code=404, detail="no such check (it may have aged out)")
    return check.out()


class SayProbeBody(BaseModel):
    text: str = Field(min_length=1, max_length=SAY_MAX)


@router.post("/{puppet_id}/say")
async def say_probe(
    puppet_id: str, body: SayProbeBody, request: Request, settings: SettingsDep, _p: DebugDep
) -> dict[str, Any]:
    """What a line does to the owner's puppet, as its Say does it: the voice it spoke in, the
    mouth cues and how many of each shape, and how loud it was. Never the audio: a line in a
    cloned voice is that person saying it (owner, 2026-12-31: "no mouth movement, when though
    there are images for it")."""
    request.state.debug_detail = f"puppet say {puppet_id}"
    words = " ".join(body.text.split())
    if not gesture_tags.split(words).text:
        raise HTTPException(status_code=422, detail="say something for the puppet to say")
    if not settings.brain_tts_url:
        raise HTTPException(status_code=503, detail="this box has no speech service")
    ctx, store = await _owner_store(request)
    maker = request.app.state.session_maker
    puppet = await find(PuppetRepo(maker), ctx, puppet_id)
    if puppet is None:
        raise HTTPException(status_code=404, detail="no such puppet")
    # The voice too: a token speaking in a cloned voice is that person's words.
    request.state.debug_detail = f"puppet say {puppet_id} in {puppet.voice}"
    say = speaker_for(ctx, store, vc.VoiceCloneRepo(maker), settings.brain_tts_url)
    try:
        wav, duration, cues, moves = await say(puppet, words)
    except speech.NarrationError as e:
        raise HTTPException(status_code=502, detail=str(e)) from None
    shapes: dict[str, int] = {}
    for cue in cues or []:
        shapes[cue["value"]] = shapes.get(cue["value"], 0) + 1
    painted = sorted(m[len("mouth-") :] for m in re.findall(r'id="(mouth-[a-z]+)"', puppet.rig))
    return {
        "voice": puppet.voice,
        "duration_s": duration,
        "cues": cues,
        "gestures": moves,
        "shapes": shapes,
        "painted_mouths": painted,
        "levels": levels_of(wav),
    }
