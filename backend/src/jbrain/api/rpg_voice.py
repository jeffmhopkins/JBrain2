"""Voiced play (`rpg/voice.py`): owner-only, under `/api/rpg`, with the same routes under
`/api/debug/rpg` for a debug token (owner rule 10: no terminal to check a voice).

- `GET /voices`: Vesper's voice, her NPC pools, and every roster character's voice.
- `PUT /voices`: any of those, each part replaced whole; the rest kept.
- `GET /games/{game}/voice?start=n`: whether the box can speak, the game's switch, and the
  lines from transcript index `n` on as parts to render, each in its speaker's voice. An NPC
  who speaks for the first time is given a voice here, for the rest of the campaign.
- `PUT /games/{game}/voice/on`: the game's switch.
- `GET /games/{game}/cast`: the campaign's NPCs, the voice each speaks in, and whose voices the
  box is making now. `PUT /games/{game}/cast/{key}`: one NPC's voice, kept for the campaign.

A voiced read also asks `rpg.voice_maker` to make a voice for each speaker in it who has none
of their own: Vesper until her voice is locked, a crew character with none chosen, an NPC on a
pool voice.

The audio itself comes from `GET /api/brain/tts`, which the PWA already calls for read-aloud.
"""

from collections.abc import Callable
from dataclasses import replace
from typing import Annotated, Any, cast

import structlog
from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from pydantic import BaseModel, Field, StrictBool

from jbrain import voice_sounds
from jbrain.api.deps import DebugDep, OwnerDep
from jbrain.audio import voice_clones as vc
from jbrain.db.session import SessionContext
from jbrain.rpg import voice
from jbrain.rpg.personas import table_label
from jbrain.rpg.store import SqlRpg
from jbrain.rpg.voice_maker import VESPER_IDEA, VoiceMaker, character_idea, npc_idea, wants

router = APIRouter(prefix="/rpg", tags=["rpg"])
debug_router = APIRouter(prefix="/debug/rpg")

_DEBUG_OWNER = SessionContext(principal_id="debug-console", principal_kind="owner")
Id = Annotated[int, Path(ge=1, le=2**63 - 1)]


class GmVoiceIO(BaseModel):
    voice: str
    pitch: float
    speed: float
    locked: bool = False


class GmVoiceOut(GmVoiceIO):
    idea: str = ""


class CastMemberOut(BaseModel):
    key: str
    name: str
    voice: str
    # One of the owner's voices: made for them, recorded, or picked.
    own: bool
    idea: str


class CastOut(BaseModel):
    npcs: list[CastMemberOut]
    # Whether the box can make voices (VoiceDesign and Base are installed).
    can_make: bool
    # The speakers whose voices are being made now ("npc:<campaign>:<key>", "gm:0:gm", ...).
    making: list[str]


class CastVoiceIn(BaseModel):
    voice: str


class CharacterVoiceOut(BaseModel):
    id: int
    name: str
    voice: str
    narration_pitch: float
    speaking_pitch: float
    # False while the character speaks in the voice picked for them by default.
    chosen: bool
    # Who they are, for the voice designer: Describe starts from it.
    idea: str = ""


class VoicesOut(BaseModel):
    gm: GmVoiceOut
    npc: dict[str, list[str]]
    characters: list[CharacterVoiceOut]


class VoicesIn(BaseModel):
    gm: dict[str, Any] | None = None
    npc: dict[str, Any] | None = None
    # By character id; null puts that character back on their default voice. Only roster
    # characters are kept, so the row never fills with ids nobody has.
    characters: dict[str, dict[str, Any] | None] | None = Field(default=None, max_length=200)


_log = structlog.get_logger(__name__)


class PartOut(BaseModel):
    who: str
    voice: str
    # The part's own pitch on top of its voice's own sound (Voice → the deck), and its speed
    # (the voice's own when the game sets none).
    pitch: float
    speed: float
    text: str
    chorus: bool = False
    robot: bool = False


async def _sounds(request: Request, ctx: SessionContext) -> dict[str, voice_sounds.VoiceSound]:
    """Each voice's own sound, or none when the store can't be read: a game still speaks."""
    store = getattr(request.app.state, "settings_store", None)
    if store is None:
        return {}
    try:
        return await voice_sounds.voice_sounds(store, ctx)
    except Exception as exc:  # noqa: BLE001 — the voices plain rather than a silent table
        _log.warning("rpg.voice_sound_unavailable", error=repr(exc))
        return {}


def _part_out(p: voice.Part, sounds: dict[str, voice_sounds.VoiceSound]) -> PartOut:
    sound = sounds.get(voice_sounds.sound_key(p.voice), voice_sounds.VoiceSound())
    top = voice_sounds.PITCH_MAX_ST
    return PartOut(
        who=p.who,
        voice=p.voice,
        pitch=max(-top, min(top, p.pitch + sound.pitch)),
        speed=p.speed if p.speed != 1.0 else sound.speed,
        text=p.text,
        chorus=sound.chorus,
        robot=sound.robot,
    )


class LineOut(BaseModel):
    at: int
    parts: list[PartOut]


class ScriptOut(BaseModel):
    available: bool
    on: bool
    # Where the next read starts: one past the last transcript line this read looked at.
    next: int
    lines: list[LineOut]


class SwitchIn(BaseModel):
    on: StrictBool


class SwitchOut(BaseModel):
    on: bool


def _store(request: Request) -> SqlRpg:
    store = getattr(request.app.state, "rpg", None)
    if store is None:
        raise HTTPException(503, "The game isn't available on this box.")
    return cast(SqlRpg, store)


def _can_speak(request: Request) -> bool:
    return bool(getattr(request.app.state, "brain_tts_base_url", ""))


async def _voices_out(store: SqlRpg, ctx: SessionContext, v: voice.Voices) -> VoicesOut:
    roster = await store.characters(ctx)
    chars = []
    for ch in roster:
        cv = v.for_character(ch.id)
        chars.append(
            CharacterVoiceOut(
                id=ch.id,
                name=ch.name,
                voice=cv.voice,
                narration_pitch=cv.narration_pitch,
                speaking_pitch=cv.speaking_pitch,
                chosen=ch.id in v.crew,
                idea=character_idea(ch.name, ch.story),
            )
        )
    return VoicesOut(
        gm=GmVoiceOut(
            voice=v.gm.voice,
            pitch=v.gm.pitch,
            speed=v.gm.speed,
            locked=v.gm.locked,
            idea=VESPER_IDEA,
        ),
        npc={g: list(v.pools[g]) for g in voice.GENDERS},
        characters=chars,
    )


def _merged(v: voice.Voices, body: VoicesIn, roster: set[int]) -> voice.Voices:
    gm = v.gm
    if body.gm is not None:
        # A part left out keeps what is stored: a sheet opened before the box made Vesper a
        # voice sends only the slider it moved, never the voice it read then.
        now = {"voice": v.gm.voice, "pitch": v.gm.pitch, "speed": v.gm.speed}
        got = voice.check_gm({**now, **body.gm})
        # Picking a voice locks it in; a pitch or speed alone leaves the lock as it was.
        said = body.gm.get("locked")
        locked = said if isinstance(said, bool) else v.gm.locked or got.voice != v.gm.voice
        gm = replace(got, locked=locked)
    pools = dict(v.pools)
    if body.npc is not None:
        for g, raw in body.npc.items():
            if g not in voice.GENDERS:
                raise voice.VoiceError("The NPC voices are female and male.")
            pools[g] = voice.check_pool(raw, g)
    crew = dict(v.crew)
    for k, raw in (body.characters or {}).items():
        cid = int(k) if k.isascii() and k.isdecimal() else 0
        if cid not in roster:
            raise voice.VoiceError(f"There is no character {k!r} on the roster.")
        if raw is None:
            crew.pop(cid, None)
        else:
            cur = v.for_character(cid)
            now = {
                "voice": cur.voice,
                "narration_pitch": cur.narration_pitch,
                "speaking_pitch": cur.speaking_pitch,
            }
            crew[cid] = voice.check_crew({**now, **raw} if isinstance(raw, dict) else raw)
    return voice.Voices(gm, pools, crew)


def _routes(r: APIRouter, who: Callable[..., SessionContext], debug: bool) -> None:
    def note(request: Request, text: str) -> None:
        if debug:
            request.state.debug_detail = f"rpg voice {text}"

    @r.get("/voices")
    async def get_voices(
        request: Request, ctx: Annotated[SessionContext, Depends(who)]
    ) -> VoicesOut:
        note(request, "read")
        store = _store(request)
        return await _voices_out(store, ctx, await store.voices(ctx))

    @r.put("/voices")
    async def set_voices(
        request: Request, ctx: Annotated[SessionContext, Depends(who)], body: VoicesIn
    ) -> VoicesOut:
        note(request, "set")
        store = _store(request)
        roster = {ch.id for ch in await store.characters(ctx)} if body.characters else set()
        # Checked on the stored row before the write, so a refusal never reaches the database.
        try:
            _merged(await store.voices(ctx), body, roster)
        except voice.VoiceError as exc:
            raise HTTPException(422, str(exc)) from None
        merged = await store.update_voices(ctx, lambda now: _merged(now, body, roster))
        return await _voices_out(store, ctx, merged)

    @r.get("/games/{game}/voice")
    async def game_script(
        request: Request,
        ctx: Annotated[SessionContext, Depends(who)],
        game: Id,
        start: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
    ) -> ScriptOut:
        note(request, f"script {game} from {start}")
        store = _store(request)
        row = await store.game(ctx, game)
        if row is None:
            raise HTTPException(404, "There is no such game.")
        transcript = row.transcript or []
        on = await store.game_voice_on(ctx, game)
        if start >= len(transcript):
            return ScriptOut(available=_can_speak(request), on=on, next=len(transcript), lines=[])
        gm_seat = next(
            (
                s
                for s in row.state.get("seats") or []
                if isinstance(s, dict) and s.get("seat") == "gm"
            ),
            {},
        )
        voices = await store.voices(ctx)
        crew = voice.crew_of(row.state)
        npcs = voice.npcs_of(await store.notes(ctx, row.campaign_id, "npc"))

        def build(assigned: dict[str, str]) -> voice.Script:
            return voice.script(
                transcript,
                start,
                voices=voices,
                gm_name=table_label(gm_seat.get("persona")),
                crew=crew,
                npcs=npcs,
                assigned=assigned,
            )

        made = build(await store.npc_voices(ctx, row.campaign_id))
        if made.new_npc_voices:
            kept = await store.add_npc_voices(ctx, row.campaign_id, made.new_npc_voices)
            # A read racing this one gave an NPC a voice first: theirs stands.
            if any(kept.get(k) != v for k, v in made.new_npc_voices.items()):
                made = build(kept)
        lines = made.lines
        if on and lines:
            await _want_voices(request, ctx, row.campaign_id, made, voices, gm_seat, crew, npcs)
        sounds = await _sounds(request, ctx) if lines else {}
        return ScriptOut(
            available=_can_speak(request),
            on=on,
            next=made.next,
            lines=[
                LineOut(at=ln.at, parts=[_part_out(p, sounds) for p in ln.parts]) for ln in lines
            ],
        )

    @r.get("/games/{game}/cast")
    async def game_cast(
        request: Request, ctx: Annotated[SessionContext, Depends(who)], game: Id
    ) -> CastOut:
        """The campaign's NPCs and the voice each speaks in, for the Cast sheet."""
        note(request, f"cast {game}")
        store = _store(request)
        row = await store.game(ctx, game)
        if row is None:
            raise HTTPException(404, "There is no such game.")
        notes = await store.notes(ctx, row.campaign_id, "npc")
        assigned = await store.npc_voices(ctx, row.campaign_id)
        bodies: dict[str, list[dict[str, Any]]] = {}
        for n in notes:
            if isinstance(n.body, dict) and n.body.get("npc"):
                bodies.setdefault(str(n.body["npc"]), []).append(n.body)
        maker = getattr(request.app.state, "rpg_voice_maker", None)
        made = maker if isinstance(maker, VoiceMaker) else None
        return CastOut(
            npcs=[
                CastMemberOut(
                    key=n.key,
                    name=n.name,
                    voice=assigned.get(n.key, ""),
                    own=vc.parse_clone_id(assigned.get(n.key, "")) is not None,
                    idea=npc_idea(n.name, n.gender, bodies.get(n.key, [])),
                )
                for n in voice.npcs_of(notes)
            ],
            can_make=made is not None and made.ready(),
            making=sorted(
                m
                for m in (made.making() if made else ())
                if m.startswith(f"npc:{row.campaign_id}:")
            ),
        )

    @r.put("/games/{game}/cast/{key}")
    async def set_cast_voice(
        request: Request,
        ctx: Annotated[SessionContext, Depends(who)],
        game: Id,
        key: Annotated[str, Path(min_length=1, max_length=80)],
        body: CastVoiceIn,
    ) -> CastMemberOut:
        """One NPC's voice, picked or made by the owner: it stands for the rest of the
        campaign."""
        note(request, f"cast {game} {key}")
        try:
            picked = voice.check_voice(body.voice)
        except voice.VoiceError as exc:
            raise HTTPException(422, str(exc)) from None
        store = _store(request)
        row = await store.game(ctx, game)
        if row is None:
            raise HTTPException(404, "There is no such game.")
        notes = await store.notes(ctx, row.campaign_id, "npc")
        npc = next((n for n in voice.npcs_of(notes) if n.key == key), None)
        if npc is None:
            raise HTTPException(404, "There is no such NPC in this campaign.")
        await store.set_npc_voice(ctx, row.campaign_id, key, picked, picked=True)
        bodies = [n.body for n in notes if isinstance(n.body, dict) and n.body.get("npc") == key]
        return CastMemberOut(
            key=key,
            name=npc.name,
            voice=picked,
            own=vc.parse_clone_id(picked) is not None,
            idea=npc_idea(npc.name, npc.gender, bodies),
        )

    @r.put("/games/{game}/voice/on")
    async def switch_voice(
        request: Request, ctx: Annotated[SessionContext, Depends(who)], game: Id, body: SwitchIn
    ) -> SwitchOut:
        note(request, f"switch {game} on={body.on}")
        if not await _store(request).set_game_voice(ctx, game, on=body.on):
            raise HTTPException(404, "There is no such game.")
        return SwitchOut(on=body.on)


async def _want_voices(
    request: Request,
    ctx: SessionContext,
    campaign: int,
    made: voice.Script,
    voices: voice.Voices,
    gm_seat: dict[str, Any],
    crew: list[voice.Crew],
    npcs: list[voice.Npc],
) -> None:
    """Ask for a voice to be made for each speaker in these lines who has none of their own."""
    maker = getattr(request.app.state, "rpg_voice_maker", None)
    if not isinstance(maker, VoiceMaker) or not maker.ready():
        return
    store = _store(request)
    stories = {
        ch.id: ch.story
        for ch in await store.characters(ctx)
        if any(c.character_id == ch.id for c in crew)
    }
    bodies: dict[str, list[dict[str, Any]]] = {}
    for n in await store.notes(ctx, campaign, "npc"):
        if isinstance(n.body, dict) and n.body.get("npc"):
            bodies.setdefault(str(n.body["npc"]), []).append(n.body)
    maker.want(
        ctx,
        wants(
            made.lines,
            voices=voices,
            gm_name=table_label(gm_seat.get("persona")),
            crew=crew,
            npcs=npcs,
            assigned=await store.npc_voices(ctx, campaign),
            stories=stories,
            npc_bodies=bodies,
            campaign=campaign,
            picked=await store.npc_picked(ctx, campaign),
        ),
    )


def _owner_ctx(owner: OwnerDep) -> SessionContext:
    return SessionContext(principal_id=owner.id, principal_kind="owner")


def _debug_ctx(_p: DebugDep) -> SessionContext:
    return _DEBUG_OWNER


_routes(router, _owner_ctx, debug=False)
_routes(debug_router, _debug_ctx, debug=True)
