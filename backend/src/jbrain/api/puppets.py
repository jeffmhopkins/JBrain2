"""`/api/puppets`: the Puppets screen's backend (docs/plans/PUPPETS_PLAN.md §4, P2).

List the puppets (Tinker Tom and Scout first, locked, then the owner's kept ones and, when
asked, the day's drafts), draw a new one from words, keep, rename or delete one, and speak a
line in a puppet's voice with its mouth cues, so the screen can play the puppet saying it.
The screen only ever sends a puppet's id back, never a rig. All owner-only.

A drawing takes minutes on the box's own model, longer than a request may stay open through
the tunnel, so Generate starts a job and the screen polls it. One drawing runs at a time: a
double tap must not queue a second long GPU call. Jobs live in the process; a restart drops
one mid-drawing, and the screen says so when its poll 404s.
"""

from __future__ import annotations

import asyncio
import base64
import functools
import json
import re
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Annotated, Any, Literal, cast

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from jbrain import voice_describe, voice_sounds
from jbrain.api.brain import ClonesDep, qwen_installed, voice_roster
from jbrain.api.deps import PrincipalDep, SettingsDep, owner_only
from jbrain.api.notes import SessionMakerDep, ctx_for
from jbrain.api.panel_agent import Voice
from jbrain.audio import voice_clones as vc
from jbrain.auth.service import PrincipalInfo
from jbrain.config import Settings
from jbrain.db.session import SessionContext
from jbrain.image_gen.render import (
    ImageRenderService,
    ModelNotInstalledError,
    NoRoomError,
    RenderValidationError,
)
from jbrain.llm import LlmRouter, local_catalog
from jbrain.llm import live as live_parts
from jbrain.llm.types import ReasoningChunk, StreamPart, TextChunk
from jbrain.video import (
    gesture_tags,
    puppet_body,
    puppet_gen,
    puppet_picture,
    puppet_store,
    puppets,
)
from jbrain.video import narration as speech
from jbrain.video.puppet_gen import WORDS_MAX, DrawError, draw
from jbrain.video.puppet_store import PuppetLimit, PuppetRepo, StoredPuppet

log = structlog.get_logger(__name__)
router = APIRouter(prefix="/puppets", dependencies=[Depends(owner_only)])

SAY_MAX = 300
JOBS_KEPT = 20
# (wav, its length in seconds, mouth cues or None, scripted arm gestures or None) for a line in
# a puppet's voice.
Said = tuple[bytes, float, list[dict[str, Any]] | None, list[dict[str, Any]] | None]
Say = Callable[[puppets.Puppet, str], Awaitable[Said]]


def _repo(maker: SessionMakerDep) -> PuppetRepo:
    return PuppetRepo(maker)


RepoDep = Annotated[PuppetRepo, Depends(_repo)]


async def puppet_params(store: Any, ctx: SessionContext, puppet: puppets.Puppet) -> dict[str, str]:
    """The `/tts` query a puppet speaks with: its voice, that voice's own sound (Voice → the
    deck), and the puppet's own speed over the voice's when it has one."""
    sound = voice_sounds.VoiceSound()
    if store is not None:
        try:
            sound = await voice_sounds.sound_of(store, ctx, puppet.voice)
        except Exception as exc:  # noqa: BLE001 — a settings blip is the voice plain, not silence
            log.warning("puppets.voice_sound_unavailable", error=repr(exc))
    if puppet.speed != 1.0:
        sound = replace(sound, speed=puppet.speed)
    return {"voice": puppet.voice, **sound.params()}


def puppet_speaker(
    request: Request, settings: SettingsDep, clones: ClonesDep, principal: PrincipalDep
) -> Say | None:
    """A line in a puppet's own voice on the box's speech service (Kokoro, a Qwen3 speaker, or
    one of the owner's cloned voices), with that voice's own sound and Rhubarb's cues; None when
    the box has no speech service. A dependency, so a test swaps in a fake."""
    if not settings.brain_tts_url:
        return None
    store = getattr(request.app.state, "settings_store", None)
    return speaker_for(ctx_for(principal), store, clones, settings.brain_tts_url)


def speaker_for(ctx: SessionContext, store: Any, clones: vc.VoiceCloneRepo, tts_url: str) -> Say:
    """How the owner's puppets speak a line: the screen's Say, and the debug read of what a
    line's mouth does (`/api/debug/puppets/{id}/say`), so both hear the same thing."""

    async def say(puppet: puppets.Puppet, words: str) -> Said:
        params = await puppet_params(store, ctx, puppet)
        clips = await speech.synthesize(
            [words],
            voice=Voice(params=params, lexicon={}),
            tts_url=tts_url,
            reference=await clones.reference_for(ctx, puppet.voice),
        )
        clip = clips[0]
        return clip.wav, clip.duration_s, clip.mouth, clip.gestures

    return say


SayDep = Annotated[Say | None, Depends(puppet_speaker)]


def page_key(puppet_id: str) -> str:
    """The key a puppet's parts are prefixed with on the screen, unique per puppet, so a
    preview and its thumbnail in the strip never share an id or a clip."""
    return puppet_id if puppet_id in puppets.builtins() else "p" + puppet_id.replace("-", "")[:14]


@functools.lru_cache(maxsize=64)
def _on_page(rig: str, key: str) -> str:
    """The rig fenced for the screen, or "" when a rule added since it was saved refuses it:
    one old rig must not take the whole list down. Cached, because every list re-sends each
    rig twice and the fence walks the whole tree."""
    try:
        return puppets.rig_for_page(rig, key)
    except puppets.RigError:
        return ""


def _out(
    puppet: puppets.Puppet, *, prompt: str = "", kept: bool = True, change_of: str | None = None
) -> dict[str, Any]:
    key = page_key(puppet.key)
    return {
        "id": puppet.key,
        "name": puppet.name,
        "prompt": prompt,
        "rig": puppet.rig,
        # Fenced again and ready to inline as the screen draws it: jb_puppet.js finds its
        # parts by `key`.
        "key": key,
        "svg": _on_page(puppet.rig, key),
        # The same puppet under a key of its own for the Saved strip, which sits on the
        # screen beside the preview: shared ids would hand the preview's mouth to a thumbnail.
        "thumb": _on_page(puppet.rig, key + "t"),
        "mouth": puppet.mouth,
        "motion": puppet.motion,
        "voice": puppet.voice,
        "speed": puppet.speed,
        "seed": puppet.seed,
        "kept": kept,
        "locked": puppet.locked,
        # The puppet this is a change to, not saved yet: the screen shows that puppet Modified.
        "change_of": change_of,
    }


def _stored(p: StoredPuppet) -> dict[str, Any]:
    return _out(p.puppet, prompt=p.prompt, kept=p.kept, change_of=p.parent)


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


async def _voices(
    request: Request, settings: Settings, clones: vc.VoiceCloneRepo, principal: PrincipalInfo
) -> dict[str, Any]:
    """The voices a puppet can take, as Settings' read-aloud picker lists them: Kokoro's, then
    Qwen3's and the owner's own while Qwen3-TTS is installed, with `names` labeling the owner's.
    Kokoro's roster alone when the speech service can't be asked."""
    try:
        roster = await voice_roster(request, settings, clones, principal)
    except HTTPException:
        return {"voices": list(puppets.VOICES), "names": {}}
    listed = roster.get("voices")
    voices = (
        [v for v in listed if isinstance(v, str) and puppets.voice_ok(v)]
        if isinstance(listed, list)
        else []
    )
    names = roster.get("names")
    return {
        "voices": voices or list(puppets.VOICES),
        "names": {k: v for k, v in names.items() if k in voices} if isinstance(names, dict) else {},
    }


@router.get("")
async def list_puppets(
    principal: PrincipalDep,
    repo: RepoDep,
    request: Request,
    settings: SettingsDep,
    clones: ClonesDep,
    drafts: bool = False,
) -> dict[str, Any]:
    mine = await repo.list(ctx_for(principal), drafts=drafts)
    return {
        "puppets": [_out(p) for p in puppets.builtins().values()] + [_stored(p) for p in mine],
        **(await _voices(request, settings, clones, principal)),
    }


# Before `/{puppet_id}`: routes match in the order they are declared, and "jobs" would be
# taken for a puppet's id.
@router.get("/jobs")
async def list_jobs(request: Request) -> dict[str, Any]:
    """The last drawings since the box started, newest first, each with its thinking and why
    it failed, so a try the screen was not open for can still be read (and resumed while it
    runs). Kept in memory: a restart forgets them, and a done drawing is in the list as a
    draft anyway."""
    return {"jobs": [j.out(brief=True) for j in reversed(_jobs(request).values())]}


@router.get("/jobs/{job_id}")
async def get_job(job_id: str, request: Request) -> dict[str, Any]:
    job = _jobs(request).get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="no such drawing; the box may have restarted")
    return job.out()


def _sse(event: dict[str, Any]) -> bytes:
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n".encode()


async def live_events(job: DrawJob) -> AsyncIterator[bytes]:
    """A `snapshot` of the thinking so far, each piece as the model writes it, then `end`."""
    # Watched before the snapshot, with no await between, so no piece falls in the gap.
    queue = job.watch()
    try:
        yield _sse(
            {
                "type": "snapshot",
                "thinking": job.thinking,
                "written": job.written,
                "picture": job.picture,
                "description": job.description,
                "progress": job.progress,
            }
        )
        loop = asyncio.get_running_loop()
        quiet = loop.time()
        # Read to the end mark, not to the status: the pieces the model wrote last are still
        # queued when the drawing is marked done. The tick catches a drawing that ended with
        # no mark (the debug probe's).
        while True:
            try:
                piece = await asyncio.wait_for(queue.get(), timeout=LIVE_TICK_S)
            except TimeoutError:
                if job.status != "drawing":
                    break
                # Dropped for falling behind: no end, so the screen reconnects to a snapshot
                # rather than watching keepalives on a queue nothing feeds.
                if queue not in job.watchers:
                    return
                if loop.time() - quiet >= LIVE_KEEPALIVE_S:
                    yield b": keepalive\n\n"
                    quiet = loop.time()
                continue
            if piece is None:
                break
            yield _sse(piece)
            quiet = loop.time()
        yield _sse({"type": "end", "status": job.status})
    finally:
        job.unwatch(queue)


@router.get("/jobs/{job_id}/live")
async def job_live(job_id: str, request: Request) -> StreamingResponse:
    """The drawing's thinking as the model writes it, piece by piece, as the chat's reasoning
    streams (owner, 2026-12-30: "Reasoning traces need real streaming"); the poll still
    carries the result."""
    job = _jobs(request).get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="no such drawing; the box may have restarted")
    return StreamingResponse(
        live_events(job),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


class UpdateBody(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=puppets.NAME_MAX)
    kept: bool | None = None
    # One of the voices the list carries (`voices`); an id outside it would speak in the speech
    # service's default voice instead, so it is refused rather than kept.
    voice: str | None = Field(default=None, max_length=64)
    # Save as new: a change to a puppet becomes a puppet of its own.
    detach: bool = False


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
    # Empty only beside a photo, which then says who it is.
    words: str = Field(default="", max_length=WORDS_MAX)
    # A puppet to refine ("same, but taller and green"), by id.
    start_from: str | None = Field(default=None, max_length=64)
    # A model to draw on instead of the task's own route, by its catalog id: how the models
    # are compared. An unknown id is dropped, never routed, as the chat's model pick is.
    model: str | None = Field(default=None, max_length=100)
    # drawing: the language model writes the rig. picture: the image model paints the face in
    # clay, with its blink and mouth shapes (PUPPETS_PLAN P4); felt: the same as a foam-and-
    # fleece hand puppet with a hinged mouth; cartoon: as a flat 2D animated cartoon; comic: as
    # an inked comic-book hero.
    mode: Literal["drawing", "picture", "felt", "cartoon", "comic"] = "drawing"
    # A photo to make the painted puppet from, as base64 (12 MB of picture at most).
    photo: str | None = Field(default=None, max_length=17_000_000)

    # Changing a painted puppet (`start_from`) in the Edit tab: repaint only this mouth, with
    # the words as its change, or move the mouth to this box (x1, y1, x2, y2 in the
    # picture's 512 pixels) and repaint every mouth there.
    mouth: str | None = Field(default=None, max_length=8)
    area: tuple[int, int, int, int] | None = None
    # head: the face alone. waist: painted from the waist up with arms that gesture
    # (PUPPET_GESTURES_PLAN.md); with `start_from` and no words, a head-only puppet given arms.
    framing: Literal["head", "waist"] = "head"

    @property
    def painted(self) -> bool:
        return self.mode != "drawing"


# The tail of the thinking a poll carries: the latest is what the owner is watching, and the
# whole trace of a long drawing is more than a poll every second and a half should resend.
THINKING_MAX = 6000
# The live feed's pulse: how often it rechecks a drawing that has gone quiet, and how long
# the line may stay silent before a keepalive, so a proxy doesn't drop it mid-thought.
LIVE_TICK_S = 1.0
LIVE_KEEPALIVE_S = 10.0
# A watcher's backlog past this is a phone that stopped reading: it is dropped, not grown.
LIVE_BACKLOG = 4096
# A canceled render answers within a ComfyUI interrupt's round trip; past this, Stop answers
# anyway and the job reads "stopped" once it lets go.
STOP_WAIT_S = 10.0


@dataclass
class DrawJob:
    id: str
    words: str
    status: str = "drawing"  # drawing, done, failed or stopped
    puppet: dict[str, Any] | None = None
    error: str = ""
    # The puppet a change redraws, so a screen that picks the drawing back up can try the
    # same change again rather than drawing the change's words as a puppet of their own.
    start_from: str = ""
    # The model's thinking as it streams, and how much of the drawing it has written, so the
    # screen shows the work instead of a spinner for minutes (owner, 2026-12-30: Generate
    # "doesn't give me the reasoning stream behind it").
    thinking: str = ""
    written: int = 0
    # The picture the painter is on now, a data URL, so a screen that joins late shows it too.
    picture: str = ""
    # A painting's pictures painted of those it expects, and the picture being painted's step
    # of its steps, for the screen's two bars; None for a drawing, which paints none.
    progress: dict[str, int] | None = None
    # "draw" for a puppet, "describe" for a voice description, "voice" for a designed voice.
    kind: str = "draw"
    # A described voice as the model writes it, decoded from its JSON answer as it streams.
    description: str = ""
    raw: str = field(default="", repr=False)
    started: float = field(default_factory=time.time)
    ended: float | None = None
    task: asyncio.Task[None] | None = field(default=None, repr=False)
    # The screens watching live: each gets every piece as the model writes it, then None.
    watchers: list[asyncio.Queue[dict[str, Any] | None]] = field(default_factory=list, repr=False)

    def watch(self) -> asyncio.Queue[dict[str, Any] | None]:
        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue(LIVE_BACKLOG)
        self.watchers.append(queue)
        return queue

    def unwatch(self, queue: asyncio.Queue[dict[str, Any] | None]) -> None:
        if queue in self.watchers:
            self.watchers.remove(queue)

    def _tell(self, piece: dict[str, Any] | None) -> None:
        for queue in list(self.watchers):
            try:
                queue.put_nowait(piece)
            except asyncio.QueueFull:
                self.watchers.remove(queue)

    def close(self) -> None:
        """The drawing ended: every live watcher gets its end."""
        self._tell(None)

    def out(self, *, brief: bool = False) -> dict[str, Any]:
        # The list names a drawing's puppet; the rig, twice fenced, is the single job's to send.
        puppet = (
            {"id": self.puppet["id"], "name": self.puppet["name"]}
            if brief and self.puppet
            else self.puppet
        )
        return {
            "job_id": self.id,
            "words": self.words,
            "status": self.status,
            "puppet": puppet,
            "error": self.error,
            "start_from": self.start_from,
            "thinking": self.thinking,
            "written": self.written,
            "kind": self.kind,
            "description": self.description,
            "progress": self.progress,
            "started_at": datetime.fromtimestamp(self.started, UTC).isoformat(),
            "seconds": round((self.ended or time.time()) - self.started, 1),
        }

    async def say(self, text: str) -> None:
        """A step of a painting, streamed as its thinking: what it is doing now."""
        merged = self.thinking + text
        self.thinking = merged if len(merged) <= THINKING_MAX else "…" + merged[-THINKING_MAX:]
        self._tell({"type": "thinking", "text": text})

    def painted(self, done: int, total: int, step: int, steps: int) -> None:
        """How far a painting is, sent live: the image model's every step reaches it."""
        self.progress = {"done": done, "total": total, "step": step, "steps": steps}
        self._tell({"type": "progress", **self.progress})

    async def show(self, jpeg: bytes) -> None:
        """A picture as it is painted, sent live; only the newest is kept."""
        self.picture = "data:image/jpeg;base64," + base64.b64encode(jpeg).decode()
        self._tell({"type": "picture", "picture": self.picture})

    async def heard(self, part: StreamPart) -> None:
        if isinstance(part, ReasoningChunk) and part.text:
            text = self.thinking + part.text
            self.thinking = text if len(text) <= THINKING_MAX else "…" + text[-THINKING_MAX:]
            self._tell({"type": "thinking", "text": part.text})
        elif isinstance(part, TextChunk) and part.text:
            self.written += len(part.text)
            self._tell({"type": "written", "written": self.written})
            if self.kind == "describe":
                self.raw += part.text
                said = partial_description(self.raw)
                if said.startswith(self.description):
                    if len(said) > len(self.description):
                        self._tell({"type": "description", "text": said[len(self.description) :]})
                else:
                    # A second answer started over: the screen is told to start over with it.
                    self._tell({"type": "description", "text": said, "reset": True})
                self.description = said


_DESCRIPTION_KEY = re.compile(r'"description"\s*:\s*"')
_ESCAPES = {"n": " ", "t": " ", "r": " ", '"': '"', "\\": "\\", "/": "/", "b": "", "f": ""}


def partial_description(raw: str) -> str:
    """The `description` string of a JSON answer still being written, decoded as far as it
    goes, so the screen shows the voice being described word by word rather than raw JSON.
    The last answer's: the router asks again when a first answer doesn't parse, and both reach
    the same feed."""
    keys = list(_DESCRIPTION_KEY.finditer(raw))
    if not keys:
        return ""
    out: list[str] = []
    i = keys[-1].end()
    while i < len(raw) and len(out) < vc.DESCRIPTION_MAX:
        c = raw[i]
        if c == '"':
            break
        if c != "\\":
            out.append(c)
            i += 1
            continue
        if i + 1 >= len(raw):
            break
        if raw[i + 1] != "u":
            out.append(_ESCAPES.get(raw[i + 1], raw[i + 1]))
            i += 2
            continue
        code = _hex4(raw, i + 2)
        if code is None:
            break
        if 0xD800 <= code < 0xDC00:
            # Half of an emoji: wait for its other half, since a lone half can't be sent as
            # UTF-8 and would break the feed and the poll alike.
            if i + 12 > len(raw):
                break
            low = _hex4(raw, i + 8) if raw[i + 6 : i + 8] == "\\u" else None
            if low is not None and 0xDC00 <= low < 0xE000:
                out.append(chr(0x10000 + ((code - 0xD800) << 10) + (low - 0xDC00)))
                i += 12
                continue
            out.append("\ufffd")
        elif 0xDC00 <= code < 0xE000:
            out.append("\ufffd")
        else:
            out.append(chr(code))
        i += 6
    return "".join(out)


_HEX = frozenset("0123456789abcdefABCDEF")


def _hex4(raw: str, at: int) -> int | None:
    """The four hex digits of a `\\u` escape at `at`; None while they aren't all written."""
    digits = raw[at : at + 4]
    if len(digits) < 4:
        return None
    # int() would also take a sign, a space or an underscore, and chr() refuses what it gives.
    return int(digits, 16) if all(c in _HEX for c in digits) else 0xFFFD


def _jobs(request: Request) -> dict[str, DrawJob]:
    jobs = getattr(request.app.state, "puppet_jobs", None)
    if jobs is None:
        jobs = request.app.state.puppet_jobs = {}
    return jobs


def _model_spec(model_id: str | None) -> str | None:
    entry = local_catalog.get(model_id) if model_id else None
    return entry.spec if entry is not None else None


@router.post("/generate", status_code=202)
async def generate(
    body: GenerateBody,
    request: Request,
    principal: PrincipalDep,
    repo: RepoDep,
    settings: SettingsDep,
    clones: ClonesDep,
) -> dict[str, Any]:
    """Start drawing a puppet; poll `GET /puppets/jobs/{job_id}` for the draft."""
    ctx = ctx_for(principal)
    jobs = _jobs(request)
    # The one drawing's hold, shared with jerv's generate_puppet, claimed before the first
    # await so a second tap arriving meanwhile sees it; the drawing lets it go.
    render = cast("ImageRenderService | None", getattr(request.app.state, "image_render", None))
    if (body.mouth is not None or body.area is not None) and not body.start_from:
        raise HTTPException(status_code=422, detail="a mouth is changed on a puppet")
    reshaped = body.mouth is not None or body.area is not None
    # One mouth repainted in a moved box would sit apart from the rest; a drawing has neither.
    if body.mouth is not None and body.area is not None:
        raise HTTPException(status_code=422, detail="repaint one mouth or move the mouth, not both")
    if reshaped and not body.painted:
        raise HTTPException(status_code=422, detail="only a painted puppet's mouth is repainted")
    waist = body.framing == "waist"
    arms = waist and bool(body.start_from)
    if arms and body.words.strip():
        raise HTTPException(status_code=422, detail="a puppet is given arms with no words")
    if not body.words.strip() and body.photo is None and not reshaped and not arms:
        raise HTTPException(status_code=422, detail="say what the puppet should look like")
    if body.photo is not None and not body.painted:
        raise HTTPException(
            status_code=422, detail="a photo is painted: pick Clay, Felt, Cartoon or Comic"
        )
    if waist and not body.painted:
        raise HTTPException(status_code=422, detail="a waist-up puppet is painted")
    if waist and (body.photo is not None or reshaped):
        raise HTTPException(
            status_code=422, detail="paint the puppet's face first, then give it arms"
        )
    photo = None
    if body.photo is not None:
        try:
            photo = base64.b64decode(body.photo, validate=True)
        except ValueError:
            raise HTTPException(status_code=422, detail="the photo isn't base64") from None
    if body.painted:
        if body.start_from and body.photo is not None:
            raise HTTPException(status_code=422, detail="a painted puppet is changed in words")
        if render is None:
            raise HTTPException(status_code=409, detail="this box has no image model running")
    if not puppet_gen.claim():
        raise HTTPException(status_code=409, detail="a puppet is already being drawn")
    job = DrawJob(id=uuid.uuid4().hex, words=body.words, start_from=body.start_from or "")
    for old in list(jobs)[: max(0, len(jobs) - JOBS_KEPT + 1)]:
        del jobs[old]
    jobs[job.id] = job
    try:
        base = None
        if body.start_from:
            base = await find(repo, ctx, body.start_from)
            if base is None:
                raise HTTPException(status_code=404, detail="no such puppet to start from")
            # The language model can't redraw pictures, nor the image model a drawing.
            if "<image" in base.rig and not body.painted:
                raise HTTPException(
                    status_code=422, detail="a painted puppet is changed by painting"
                )
            if "<image" not in base.rig and body.painted:
                raise HTTPException(status_code=422, detail="a drawing is changed by drawing")
        # Checked before the model spends minutes on a drawing that could not be saved.
        if await repo.count(ctx) >= puppet_store.MAX_PUPPETS:
            raise HTTPException(status_code=409, detail=PuppetLimit.sentence())
    except BaseException:
        jobs.pop(job.id, None)
        puppet_gen.release()
        raise
    llm = cast(LlmRouter, request.app.state.llm_router)

    # The high-def image model when the box can run it (`puppet_picture.OnHd`).
    painter = puppet_picture.OnHd(render, job.painted) if render is not None else None

    async def run() -> None:
        entered = False
        spec = _model_spec(body.model)
        try:
            if body.painted:
                assert painter is not None  # refused above
                try:
                    tts = settings.brain_tts_url
                    cutout = puppet_picture.cutout_fetcher(tts) if tts else None
                    if base is not None and arms:
                        rig = await puppet_body.add_arms(
                            painter, llm, base.rig, say=job.say, show=job.show, cutout=cutout
                        )
                        drawn = replace(
                            base,
                            key="painted",
                            rig=rig,
                            locked=False,
                            motion=dict(puppet_body.BODY_MOTION),
                        )
                    elif waist:
                        drawn = await puppet_body.paint(
                            painter,
                            llm,
                            body.words,
                            say=job.say,
                            show=job.show,
                            look=puppet_picture.LOOKS_BY_NAME.get(body.mode, puppet_picture.CLAY),
                            cutout=cutout,
                        )
                    elif base is not None:
                        a = body.area
                        rig = await puppet_picture.repaint(
                            painter,
                            llm,
                            base.rig,
                            body.words,
                            say=job.say,
                            show=job.show,
                            mouth=body.mouth,
                            area=puppet_picture.Box(*a) if a is not None else None,
                            cutout=cutout,
                        )
                        drawn = replace(base, key="painted", rig=rig, locked=False)
                    else:
                        drawn = await puppet_picture.paint(
                            painter,
                            llm,
                            body.words,
                            say=job.say,
                            show=job.show,
                            look=puppet_picture.LOOKS_BY_NAME.get(body.mode, puppet_picture.CLAY),
                            photo=photo,
                            cutout=cutout,
                        )
                finally:
                    # paint is not draw: nothing lets the hold go for it but this.
                    puppet_gen.release()
                    entered = True
            else:
                with live_parts.watching(job.heard):
                    entered = True
                    drawn = await draw(llm, body.words, base=base, model=spec, claimed=True)
            if base is None and drawn.voice.startswith("kokoro-"):
                # A voice is a nicety; a puppet painted for minutes is never lost to one.
                try:
                    roster = (await _voices(request, settings, clones, principal))["voices"]
                except Exception as e:  # noqa: BLE001 - any fault keeps the Kokoro voice
                    log.info("puppets.qwen_roster_failed", error=type(e).__name__)
                    roster = []
                if qwen := puppets.qwen_voice(drawn.voice, drawn.seed, roster):
                    drawn = replace(drawn, voice=qwen)
            # A change is the puppet modified, saved over it or as a new one later.
            job.puppet = _stored(
                await repo.add_draft(ctx, drawn, body.words, change_of=body.start_from or None)
            )
            job.status = "done"
        except (NoRoomError, ModelNotInstalledError, RenderValidationError) as e:
            job.status, job.error = "failed", f"The image model can't paint right now: {e}"
            log.info("puppets.paint_refused", why=job.error[:300])
        except (DrawError, PuppetLimit, puppet_picture.PaintError) as e:
            job.status, job.error = "failed", str(e)
            log.info("puppets.generate_refused", why=job.error[:300])
        except Exception as e:  # noqa: BLE001 - the router's typed refusals and faults alike
            log.warning("puppets.generate_failed", error=type(e).__name__)
            job.status, job.error = "failed", "The model could not draw it; try again."
        except asyncio.CancelledError:
            # Stop, or the box shutting down. The canceled render interrupts ComfyUI itself, so
            # the GPU is free for the next one.
            job.status = "stopped"
            raise
        finally:
            job.ended = time.time()
            job.close()
            # draw lets the hold go itself once entered; releasing again after the save's
            # await could free a hold another drawing took meanwhile.
            if not entered:
                puppet_gen.release()

    def never_ran(task: asyncio.Task[None]) -> None:
        # Canceled before its first step, `run` never reached its `finally`: the hold claimed
        # above would stay taken and every later Generate refused until a restart.
        if task.cancelled() and job.status == "drawing":
            job.status, job.ended = "stopped", time.time()
            job.close()
            puppet_gen.release()

    job.task = asyncio.create_task(run())
    job.task.add_done_callback(never_ran)
    return job.out()


@router.post("/jobs/{job_id}/stop")
async def stop_job(job_id: str, request: Request) -> dict[str, Any]:
    """Stop a drawing on the box, not just stop watching it (owner, 2026-12-31: "we need a stop
    button too in the puppets"): its model call or render is canceled, and nothing is saved."""
    job = _jobs(request).get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="no such drawing; the box may have restarted")
    task = job.task
    if job.status == "drawing" and task is not None and not task.done():
        task.cancel()
        # Waited for, so the answer says "stopped" and the next Generate finds the hold free;
        # `wait` never raises the task's cancel, so a cancel of this request still lands.
        await asyncio.wait({task}, timeout=STOP_WAIT_S)
    return job.out()


@router.patch("/{puppet_id}")
async def update_puppet(
    puppet_id: str,
    body: UpdateBody,
    principal: PrincipalDep,
    repo: RepoDep,
    request: Request,
    settings: SettingsDep,
    clones: ClonesDep,
) -> dict[str, Any]:
    # Held to the voices the box lists now: a Qwen3 speaker whose model is gone, or a clone
    # that is not the owner's, would speak in Kokoro's default voice instead.
    if body.voice is not None and (
        not puppets.voice_ok(body.voice)
        or body.voice not in (await _voices(request, settings, clones, principal))["voices"]
    ):
        raise HTTPException(status_code=422, detail="no such voice")
    stored = await repo.update(
        ctx_for(principal),
        _owned(puppet_id),
        name=body.name,
        kept=body.kept,
        voice=body.voice,
        detach=body.detach,
    )
    if stored is None:
        raise HTTPException(status_code=404, detail="no such puppet")
    return _stored(stored)


@router.post("/{puppet_id}/save")
async def save_change(puppet_id: str, principal: PrincipalDep, repo: RepoDep) -> dict[str, Any]:
    """Save a change over the puppet it changes, which keeps its id: a video made with the
    puppet is made again with the saved look. The answer is that puppet."""
    saved = await repo.save_over(ctx_for(principal), _owned(puppet_id))
    if saved is None:
        raise HTTPException(status_code=404, detail="no such change to save")
    return _stored(saved)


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
    words = " ".join(body.text.split())
    if not gesture_tags.split(words).text:
        raise HTTPException(status_code=422, detail="say something for the puppet to say")
    if say is None:
        raise HTTPException(status_code=503, detail="this box has no speech service")
    puppet = await find(repo, ctx_for(principal), puppet_id)
    if puppet is None:
        raise HTTPException(status_code=404, detail="no such puppet")
    try:
        wav, duration, cues, moves = await say(puppet, words)
    except speech.NarrationError as e:
        raise HTTPException(status_code=502, detail=str(e)) from None
    return {
        "audio": base64.b64encode(wav).decode("ascii"),
        "media_type": "audio/wav",
        "duration_s": duration,
        "cues": cues or [],
        "gestures": moves or [],
    }


# ---- a voice made for a puppet --------------------------------------------------------------
# The owner picks a voice from the list, or has one made for the puppet (owner, 2026-12-31: "an
# option to auto-generate a voice ... it should make a description that matches the puppet"):
# the language model describes a voice that fits the puppet, streamed as it writes, the owner
# edits it, and VoiceDesign makes it, saved as one of the owner's voices and given to the
# puppet. Each is a job like a drawing, holding the same one-at-a-time hold, so the painter
# and the voice models never load over each other, and saying each step as it starts.


class VoiceDescribeBody(BaseModel):
    #: Words of the owner's own to steer it; empty, the puppet's name and look are the idea.
    idea: str = Field(default="", max_length=voice_describe.IDEA_MAX)


class VoiceDesignBody(BaseModel):
    description: str = Field(min_length=1, max_length=vc.DESCRIPTION_MAX)


def puppet_idea(puppet: puppets.Puppet, prompt: str, idea: str) -> str:
    """What the voice is grown from: the owner's words when given, else who the puppet is."""
    if idea.strip():
        return idea
    who = prompt if prompt and prompt != puppet.name else ""
    return " ".join(f"The voice of a puppet named {puppet.name}. {who}".split())[
        : voice_describe.IDEA_MAX
    ]


def _voice_job(request: Request, kind: str, words: str, puppet_id: str) -> DrawJob:
    if not puppet_gen.claim():
        raise HTTPException(status_code=409, detail="the box is already making a puppet or a voice")
    jobs = _jobs(request)
    job = DrawJob(id=uuid.uuid4().hex, words=words, start_from=puppet_id, kind=kind)
    for old in list(jobs)[: max(0, len(jobs) - JOBS_KEPT + 1)]:
        del jobs[old]
    jobs[job.id] = job
    return job


def _start(job: DrawJob, work: Callable[[], Awaitable[None]]) -> dict[str, Any]:
    async def run() -> None:
        try:
            await work()
            job.status = "done"
        except HTTPException as e:
            job.status, job.error = "failed", str(e.detail)
        except vc.DesignFailed as e:
            job.status, job.error = "failed", f"The voice designer couldn't make it: {e}"
        except Exception as e:  # noqa: BLE001 - the router's typed refusals and faults alike
            log.warning("puppets.voice_failed", kind=job.kind, error=type(e).__name__)
            job.status, job.error = "failed", "That didn't work; try again."
        except asyncio.CancelledError:
            job.status = "stopped"
            raise
        finally:
            job.ended = time.time()
            job.close()
            puppet_gen.release()

    def never_ran(task: asyncio.Task[None]) -> None:
        if task.cancelled() and job.status == "drawing":
            job.status, job.ended = "stopped", time.time()
            job.close()
            puppet_gen.release()

    job.task = asyncio.create_task(run())
    job.task.add_done_callback(never_ran)
    return job.out()


async def _owned_stored(repo: PuppetRepo, ctx: SessionContext, puppet_id: str) -> StoredPuppet:
    stored = await repo.get(ctx, _owned(puppet_id))
    if stored is None:
        raise HTTPException(status_code=404, detail="no such puppet")
    return stored


@router.post("/{puppet_id}/voice/describe", status_code=202)
async def describe_voice(
    puppet_id: str,
    body: VoiceDescribeBody,
    request: Request,
    principal: PrincipalDep,
    repo: RepoDep,
) -> dict[str, Any]:
    """Start describing a voice that fits the puppet; its words stream on the job's live feed
    (`description` events), its thinking too, and the job ends with the whole description."""
    stored = await _owned_stored(repo, ctx_for(principal), puppet_id)
    llm = cast(LlmRouter, request.app.state.llm_router)
    job = _voice_job(request, "describe", f"a voice for {stored.puppet.name}", puppet_id)

    async def work() -> None:
        prompt = stored.prompt
        # A puppet painted from a photo with no words has only "Photo puppet" to go on, kept as
        # its words through a rename, and a voice grown from that fits nobody (owner,
        # 2026-12-31: "a description that matches the puppet"), so its face is read for who
        # it shows.
        wordless = prompt in ("", stored.puppet.name, puppet_picture.PHOTO_NAME)
        if not body.idea.strip() and wordless and "<image" in stored.puppet.rig:
            await job.say("Looking at who it is…\n")
            try:
                prompt = await puppet_picture.who_painted(llm, stored.puppet.rig, local_only=True)
            except Exception as e:  # noqa: BLE001 - a read is a nicety; the voice is still grown
                log.info("puppets.who_unread", error=type(e).__name__)
                prompt = ""
        idea = puppet_idea(stored.puppet, prompt, body.idea)
        await job.say("Describing a voice that fits it…\n")
        with live_parts.watching(job.heard):
            text = await voice_describe.describe(llm, idea)
        if not text:
            raise HTTPException(status_code=503, detail="Couldn't think of a voice right now.")
        job.description = text

    return _start(job, work)


@router.post("/{puppet_id}/voice/design", status_code=202)
async def design_voice(
    puppet_id: str,
    body: VoiceDesignBody,
    request: Request,
    principal: PrincipalDep,
    repo: RepoDep,
    settings: SettingsDep,
    clones: ClonesDep,
) -> dict[str, Any]:
    """Make the described voice with VoiceDesign, save it as one of the owner's voices named for
    the puppet, and give it to the puppet; the job's `puppet` is the puppet with its new voice."""
    ctx = ctx_for(principal)
    stored = await _owned_stored(repo, ctx, puppet_id)
    words = body.description.strip()
    if not words:
        raise HTTPException(status_code=422, detail="describe the voice")
    # Base speaks the sample once it is kept, so a design without it makes a voice nothing says.
    if not (
        qwen_installed(settings, "qwen3-tts-1.7b-design")
        and qwen_installed(settings, "qwen3-tts-1.7b-base")
    ):
        raise HTTPException(status_code=503, detail="the voice designer is not installed")
    base = (settings.brain_tts_url or "").rstrip("/")
    if not base:
        raise HTTPException(status_code=503, detail="this box has no speech service")
    job = _voice_job(request, "voice", words, puppet_id)
    name = stored.puppet.name

    async def work() -> None:
        await job.say("Making the voice: the voice designer loads first, so this takes a bit…\n")
        # A Stop here drops the request, but the speech service finishes the sample it began,
        # so the hold frees before its GPU does. Accepted: the window is the rest of one sample
        # of a few seconds (DESIGN_TIMEOUT_S at most).
        audio, seconds = await vc.design_sample(base, words)
        await job.say(f"Saving it as {name}'s voice…\n")
        clone = await clones.add(ctx, name, vc.DESIGN_SCRIPT, audio, seconds)
        given = None
        try:
            given = await repo.update(ctx, puppet_id, voice=vc.clone_ids(clone.id)[0])
        finally:
            # A voice no puppet has (deleted meanwhile, or stopped here) isn't left in the list.
            if given is None:
                await asyncio.shield(clones.delete(ctx, clone.id))
        if given is None:
            raise HTTPException(status_code=404, detail="the puppet was deleted meanwhile")
        job.puppet = _stored(given)

    return _start(job, work)
