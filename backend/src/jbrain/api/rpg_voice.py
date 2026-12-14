"""Voiced play (`rpg/voice.py`): owner-only, under `/api/rpg`, with the same routes under
`/api/debug/rpg` for a debug token (owner rule 10: no terminal to check a voice).

- `GET /voices`: Vesper's voice, her NPC pools, and every roster character's voice.
- `PUT /voices`: any of those, each part replaced whole; the rest kept.
- `GET /games/{game}/voice?start=n`: whether the box can speak, the game's switch, and the
  lines from transcript index `n` on as parts to render, each in its speaker's voice. An NPC
  who speaks for the first time is given a voice here, for the rest of the campaign.
- `PUT /games/{game}/voice/on`: the game's switch.

The audio itself comes from `GET /api/brain/tts`, which the PWA already calls for read-aloud.
"""

from collections.abc import Callable
from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from pydantic import BaseModel, Field, StrictBool

from jbrain.api.deps import DebugDep, OwnerDep
from jbrain.db.session import SessionContext
from jbrain.rpg import voice
from jbrain.rpg.personas import table_label
from jbrain.rpg.store import SqlRpg

router = APIRouter(prefix="/rpg", tags=["rpg"])
debug_router = APIRouter(prefix="/debug/rpg")

_DEBUG_OWNER = SessionContext(principal_id="debug-console", principal_kind="owner")
Id = Annotated[int, Path(ge=1, le=2**63 - 1)]


class GmVoiceIO(BaseModel):
    voice: str
    pitch: float
    speed: float


class CharacterVoiceOut(BaseModel):
    id: int
    name: str
    voice: str
    narration_pitch: float
    speaking_pitch: float
    # False while the character speaks in the voice picked for them by default.
    chosen: bool


class VoicesOut(BaseModel):
    gm: GmVoiceIO
    npc: dict[str, list[str]]
    characters: list[CharacterVoiceOut]


class VoicesIn(BaseModel):
    gm: dict[str, Any] | None = None
    npc: dict[str, Any] | None = None
    # By character id; null puts that character back on their default voice. Only roster
    # characters are kept, so the row never fills with ids nobody has.
    characters: dict[str, dict[str, Any] | None] | None = Field(default=None, max_length=200)


class PartOut(BaseModel):
    who: str
    voice: str
    pitch: float
    speed: float
    text: str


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
            )
        )
    return VoicesOut(
        gm=GmVoiceIO(voice=v.gm.voice, pitch=v.gm.pitch, speed=v.gm.speed),
        npc={g: list(v.pools[g]) for g in voice.GENDERS},
        characters=chars,
    )


def _merged(v: voice.Voices, body: VoicesIn, roster: set[int]) -> voice.Voices:
    gm = voice.check_gm(body.gm) if body.gm is not None else v.gm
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
            crew[cid] = voice.check_crew(raw)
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
        return ScriptOut(
            available=_can_speak(request),
            on=on,
            next=made.next,
            lines=[
                LineOut(
                    at=ln.at,
                    parts=[
                        PartOut(who=p.who, voice=p.voice, pitch=p.pitch, speed=p.speed, text=p.text)
                        for p in ln.parts
                    ],
                )
                for ln in lines
            ],
        )

    @r.put("/games/{game}/voice/on")
    async def switch_voice(
        request: Request, ctx: Annotated[SessionContext, Depends(who)], game: Id, body: SwitchIn
    ) -> SwitchOut:
        note(request, f"switch {game} on={body.on}")
        if not await _store(request).set_game_voice(ctx, game, on=body.on):
            raise HTTPException(404, "There is no such game.")
        return SwitchOut(on=body.on)


def _owner_ctx(owner: OwnerDep) -> SessionContext:
    return SessionContext(principal_id=owner.id, principal_kind="owner")


def _debug_ctx(_p: DebugDep) -> SessionContext:
    return _DEBUG_OWNER


_routes(router, _owner_ctx, debug=False)
_routes(debug_router, _debug_ctx, debug=True)
