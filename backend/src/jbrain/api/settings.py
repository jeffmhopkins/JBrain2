"""User-settings endpoints over app.settings (migration 0012) — the first
server-synced preferences. The response is one extensible object; PUT takes a
partial body and rejects unknown keys/values at validation, so a typo can
never write an unreadable setting. Owner-only is implicit pre-P7 (only the
owner holds a session), and the store's RLS enforces it regardless.
"""

from typing import Annotated, Literal, cast

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from jbrain.api.deps import PrincipalDep, owner_only
from jbrain.api.notes import ctx_for
from jbrain.db.session import SessionContext
from jbrain.minecraft.sessions import check_gamertag
from jbrain.settings_store import (
    BASE_IMAGE_REFRESH_DEFAULT,
    BASE_IMAGE_REFRESH_KEY,
    BRAIN_ANSWER_CHORUS_DEFAULT,
    BRAIN_ANSWER_CHORUS_KEY,
    BRAIN_ANSWER_PITCH_DEFAULT,
    BRAIN_ANSWER_PITCH_KEY,
    BRAIN_ANSWER_PITCH_MAX_ST,
    BRAIN_ANSWER_ROBOT_DEFAULT,
    BRAIN_ANSWER_ROBOT_KEY,
    BRAIN_ANSWER_SPEED_DEFAULT,
    BRAIN_ANSWER_SPEED_KEY,
    BRAIN_ANSWER_SPEED_MAX,
    BRAIN_ANSWER_SPEED_MIN,
    BRAIN_ANSWER_VOICE_DEFAULT,
    BRAIN_ANSWER_VOICE_KEY,
    BRAIN_LLM_STREAM_KEY,
    BRAIN_READ_ALOUD_ENGINE_KEY,
    BRAIN_READ_ALOUD_KEY,
    CHAT_RETENTION_DEFAULT_KEY,
    GROWBOT_PRIORITY_KEY,
    LLM_COMPACT_FORCE_TOKENS_KEY,
    LLM_COMPACT_LEVEL_MAX,
    LLM_COMPACT_LEVEL_MIN,
    LLM_COMPACT_SUGGEST_TOKENS_KEY,
    MINECRAFT_GAMERTAG_KEY,
    OWNER_CALLSIGN_KEY,
    OWNER_TIMEZONE_KEY,
    PLANS_AUTO_APPROVE_KEY,
    VIDEO_NARRATOR_VOICE_KEY,
    SqlSettingsStore,
    is_valid_timezone,
)
from jbrain.video import puppets
from jbrain.voice_sounds import (
    NATIVE_KEY,
    VoiceSound,
    current_key,
    live_sound,
    sound_key,
    stored_sounds,
    valid_voice_key,
    voice_sounds,
)
from jbrain.voice_sounds import save as save_voice_sounds

# Owner-only at the router, so a route added here cannot admit a member, share or intake
# cookie by being written against bare PrincipalDep (tests/unit/test_route_auth_matrix.py).
router = APIRouter(dependencies=[Depends(owner_only)])


def get_settings_store(request: Request) -> SqlSettingsStore:
    return cast(SqlSettingsStore, request.app.state.settings_store)


SettingsStoreDep = Annotated[SqlSettingsStore, Depends(get_settings_store)]


def _compact_level(tokens: int) -> int:
    # 0 puts the window's default back; anything else must be a level the replay can use.
    if tokens != 0 and not LLM_COMPACT_LEVEL_MIN <= tokens <= LLM_COMPACT_LEVEL_MAX:
        raise ValueError(
            f"a compaction level is 0 or {LLM_COMPACT_LEVEL_MIN}..{LLM_COMPACT_LEVEL_MAX} tokens"
        )
    return tokens


CompactLevel = Annotated[int, AfterValidator(_compact_level)]


class VoiceSoundIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    speed: Annotated[float, Field(ge=BRAIN_ANSWER_SPEED_MIN, le=BRAIN_ANSWER_SPEED_MAX)] = 1.0
    pitch: Annotated[float, Field(ge=-BRAIN_ANSWER_PITCH_MAX_ST, le=BRAIN_ANSWER_PITCH_MAX_ST)] = (
        0.0
    )
    chorus: bool = False
    robot: bool = False


class SettingsOut(BaseModel):
    # The owner's IANA display timezone, or null when unset (server times = UTC).
    owner_timezone: str | None = None
    owner_callsign: str | None = None
    minecraft_gamertag: str | None = None
    # Stream real prompt/answer text to the on-box wall display (:8800). OFF by
    # default — see BRAIN_LLM_STREAM_KEY: it puts owner text on the unauthenticated
    # display, so only enable it for a localhost-bound / box-monitor-only display.
    brain_llm_stream: bool = False
    # A talking GrowBot creature pauses the worker's background model work (GROWBOT_PRIORITY_KEY).
    growbot_priority: bool = True
    # Jerv's plans approve themselves as they are saved (PLANS_AUTO_APPROVE_KEY).
    plans_auto_approve: bool = False
    # How long a new chat is kept after its last message (null: forever), and what then
    # (CHAT_RETENTION_DEFAULT_KEY; 90 days then archive until the owner picks).
    chat_retention_days: int | None = None
    chat_retention_action: Literal["archive", "delete"] = "archive"
    # The retired global Read answers aloud: each chat has its own now (migration 0441), which
    # took this value. Kept for older clients; nothing in the PWA shows it.
    brain_read_aloud: bool = False
    # The Kokoro voice id the read-aloud speaks answers in (BRAIN_ANSWER_VOICE_KEY) — the
    # PWA renders its per-turn read-aloud on the box in this voice, and its Settings picker
    # writes it. Defaults to af_heart.
    brain_answer_voice: str = BRAIN_ANSWER_VOICE_DEFAULT
    # The voice a video's narration speaks in (VIDEO_NARRATOR_VOICE_KEY); "" follows
    # brain_answer_voice.
    video_narrator_voice: str = ""
    # Which engine the PWA read-aloud renders with — "piper" (a legacy marker meaning on-box
    # Kokoro, with a device-native fallback) or "native" (the browser's own voice). Defaults to
    # on-box.
    brain_read_aloud_engine: Literal["piper", "native"] = "piper"
    # Read-aloud voice effects (applied to the PWA read-aloud AND the wall display). speed is
    # Kokoro's native rate; pitch (semitones) + chorus are post-render ffmpeg effects on the box.
    # Defaults are no-ops (1.0× / 0 st / off).
    brain_answer_speed: float = BRAIN_ANSWER_SPEED_DEFAULT
    brain_answer_pitch: float = BRAIN_ANSWER_PITCH_DEFAULT
    brain_answer_chorus: bool = BRAIN_ANSWER_CHORUS_DEFAULT
    brain_answer_robot: bool = BRAIN_ANSWER_ROBOT_DEFAULT
    # Whether an update rebuilds our images on fresh base images about once a week.
    base_image_refresh: bool = BASE_IMAGE_REFRESH_DEFAULT
    # The owner's own chat compaction levels in tokens; None is the window's default. Set from
    # Server settings → Engine & models, read by every jerv turn.
    llm_compact_suggest_tokens: int | None = None
    llm_compact_force_tokens: int | None = None
    # The owner's read-aloud respelling map {word: "say it like"} — applied as a whole-word text
    # substitution before a clip is rendered (jbrain.api.brain). Empty by default.
    pronunciation_lexicon: dict[str, str] = {}
    # Each voice's own sound by voice id ("native" for the phone's voice); a voice not listed
    # speaks with the default sound. The voice reading to you matches brain_answer_* above.
    voice_sounds: dict[str, VoiceSoundIn] = {}


# A callsign is letters, digits and an optional -SSID, upper-cased because that is how it
# travels on the air. Bounded at 16 to match the width the AX.25 decoder already caps at.
_CALLSIGN_MAX = 16


def _clean_callsign(raw: str) -> str | None:
    """What gets stored, or None to clear."""
    call = raw.strip().upper()
    if not call:
        return None
    if len(call) > _CALLSIGN_MAX or not call.isascii():
        raise HTTPException(status_code=422, detail="that is not a callsign")
    if not all(ch.isalnum() or ch == "-" for ch in call):
        raise HTTPException(
            status_code=422, detail="a callsign is letters, digits and an optional -SSID"
        )
    return call


class SettingsPatch(BaseModel):
    # Unknown keys are a client bug, not a forward-compat case: reject them.
    model_config = ConfigDict(extra="forbid")

    owner_timezone: str | None = None
    owner_callsign: str | None = None
    minecraft_gamertag: str | None = None
    brain_llm_stream: bool | None = None
    growbot_priority: bool | None = None
    plans_auto_approve: bool | None = None
    # Null is forever, so the days count as given whenever they are in the body.
    chat_retention_days: Literal[7, 30, 90, 365] | None = None
    chat_retention_action: Literal["archive", "delete"] | None = None
    brain_read_aloud: bool | None = None
    # A voice id from the live installed picker; bounded so a junk value can't bloat the
    # row. Empty/blank is rejected below rather than stored (it would read as the default).
    brain_answer_voice: Annotated[str, Field(max_length=128)] | None = None
    # A voice id from the live picker, or "" to follow read-aloud's again.
    video_narrator_voice: Annotated[str, Field(max_length=128)] | None = None
    brain_read_aloud_engine: Literal["piper", "native"] | None = None
    # Voice effects — bounded to the box's ranges at the edge so a junk value is a 422, not a
    # clamp-on-read surprise. Speed 0.5–2.0×, pitch ±12 semitones, chorus on/off.
    brain_answer_speed: (
        Annotated[float, Field(ge=BRAIN_ANSWER_SPEED_MIN, le=BRAIN_ANSWER_SPEED_MAX)] | None
    ) = None
    brain_answer_pitch: (
        Annotated[float, Field(ge=-BRAIN_ANSWER_PITCH_MAX_ST, le=BRAIN_ANSWER_PITCH_MAX_ST)] | None
    ) = None
    brain_answer_chorus: bool | None = None
    brain_answer_robot: bool | None = None
    base_image_refresh: bool | None = None
    llm_compact_suggest_tokens: CompactLevel | None = None
    llm_compact_force_tokens: CompactLevel | None = None
    # The full respelling map to store (replace semantics). The store sanitizes/bounds it; the
    # Field caps the raw payload so a client can't post an unbounded body.
    pronunciation_lexicon: Annotated[dict[str, str], Field(max_length=200)] | None = None
    # Voices whose sound changes, merged into the stored map: a sound sets it, null resets that
    # voice to the default sound. Keyed by voice id, "native" for the phone's own voice.
    voice_sounds: Annotated[dict[str, VoiceSoundIn | None], Field(max_length=50)] | None = None


async def _read(ctx, store: SqlSettingsStore) -> SettingsOut:
    compact = await store.llm_compact_override(ctx)
    retention = await store.chat_retention_default(ctx)
    return SettingsOut(
        owner_timezone=await store.owner_timezone(ctx),
        owner_callsign=await store.owner_callsign(ctx),
        minecraft_gamertag=await store.minecraft_gamertag(ctx),
        brain_llm_stream=await store.brain_llm_stream(ctx),
        growbot_priority=await store.growbot_priority(ctx),
        plans_auto_approve=await store.plans_auto_approve(ctx),
        chat_retention_days=retention[0],
        chat_retention_action=cast(Literal["archive", "delete"], retention[1]),
        brain_read_aloud=await store.brain_read_aloud(ctx),
        brain_answer_voice=await store.brain_answer_voice(ctx),
        video_narrator_voice=await store.video_narrator_voice(ctx),
        brain_read_aloud_engine=await store.brain_read_aloud_engine(ctx),
        brain_answer_speed=await store.brain_answer_speed(ctx),
        brain_answer_pitch=await store.brain_answer_pitch(ctx),
        brain_answer_chorus=await store.brain_answer_chorus(ctx),
        brain_answer_robot=await store.brain_answer_robot(ctx),
        base_image_refresh=await store.base_image_refresh(ctx),
        llm_compact_suggest_tokens=compact.suggest,
        llm_compact_force_tokens=compact.force,
        pronunciation_lexicon=await store.pronunciation_lexicon(ctx),
        voice_sounds={
            k: VoiceSoundIn(**v.as_json()) for k, v in (await voice_sounds(store, ctx)).items()
        },
    )


_log = structlog.get_logger()


@router.get("/settings")
async def read_settings(
    request: Request, principal: PrincipalDep, store: SettingsStoreDep
) -> SettingsOut:
    return await _read(ctx_for(principal), store)


async def apply_read_aloud(
    ctx: SessionContext, body: SettingsPatch, request: Request, store: SqlSettingsStore
) -> None:
    """Store the read-aloud fields `body` names and push the wall's live copies. Shared with
    the debug voice controls (`debug_tts`), so a voice switched there behaves as Settings'."""
    # Every voice id is checked before anything is written: a refused one must not leave a
    # switched voice with the old voice's sound.
    for raw in body.voice_sounds or {}:
        if raw.strip() != NATIVE_KEY and not valid_voice_key(raw.strip()):
            raise HTTPException(status_code=422, detail="not a voice")
    # Read ahead of the voice change: the voice that stops reading keeps the sound it had.
    before = await voice_sounds(store, ctx)
    if body.brain_read_aloud is not None:
        # The retired global switch, stored for an older client and nothing else: the wall's
        # flag is each chat's own now (migration 0441), so this never pushes it over theirs.
        await store.upsert(ctx, BRAIN_READ_ALOUD_KEY, body.brain_read_aloud)
    if body.brain_answer_voice is not None:
        # A blank id would read back as the default anyway — reject it rather than store
        # a value that silently means "unset".
        voice = body.brain_answer_voice.strip()
        if not voice:
            raise HTTPException(status_code=422, detail="empty voice")
        await store.upsert(ctx, BRAIN_ANSWER_VOICE_KEY, voice)
    if body.video_narrator_voice is not None:
        narrator = body.video_narrator_voice.strip()
        # Checked as a voice id at the save, so a junk one is a 422 here rather than a
        # narration that fails later.
        if narrator and not puppets.voice_ok(narrator):
            raise HTTPException(status_code=422, detail="not a voice")
        await store.upsert(ctx, VIDEO_NARRATOR_VOICE_KEY, narrator)
    if body.brain_read_aloud_engine is not None:
        await store.upsert(ctx, BRAIN_READ_ALOUD_ENGINE_KEY, body.brain_read_aloud_engine)
    await _apply_sounds(ctx, body, request, store, before)


async def _apply_sounds(
    ctx: SessionContext,
    body: SettingsPatch,
    request: Request,
    store: SqlSettingsStore,
    before: dict[str, VoiceSound],
) -> None:
    """Change voices' sounds, then make the live brain_answer_* keys the sound of whichever voice
    reads to you now, pushing each change to the wall so it reads with it at once. `before` is
    every voice's sound as it was ahead of this patch, the old reading voice's included."""
    sounds = dict(before)
    key = await current_key(store, ctx)
    legacy = {
        "speed": body.brain_answer_speed,
        "pitch": body.brain_answer_pitch,
        "chorus": body.brain_answer_chorus,
        "robot": body.brain_answer_robot,
    }
    given = {k: v for k, v in legacy.items() if v is not None}
    if given:
        # An older client, or Server settings, tunes "read-aloud": that is the reading voice,
        # the one this same patch switched to if it switched.
        sounds[key] = VoiceSound(**{**sounds.get(key, VoiceSound()).as_json(), **given})
    for raw, sound in (body.voice_sounds or {}).items():
        voice = raw.strip()
        if sound is None:
            sounds.pop(sound_key(voice), None)
        else:
            sounds[sound_key(voice)] = VoiceSound(**sound.model_dump())
    # Against what is stored, not `before`: a sound that lived only in the brain_answer_* keys
    # (a box from before this map) must be saved before those keys take the next voice's.
    if {k: v for k, v in sounds.items() if not v.is_default()} != await stored_sounds(store, ctx):
        await save_voice_sounds(store, ctx, sounds)
    was = await live_sound(store, ctx)
    now = sounds.get(key, VoiceSound())
    value_emit = getattr(request.app.state, "brain_value_emit", None)
    for name, setting, emit in (
        ("speed", BRAIN_ANSWER_SPEED_KEY, "answer_speed"),
        ("pitch", BRAIN_ANSWER_PITCH_KEY, "answer_pitch"),
        ("chorus", BRAIN_ANSWER_CHORUS_KEY, "answer_chorus"),
        ("robot", BRAIN_ANSWER_ROBOT_KEY, "answer_robot"),
    ):
        value = getattr(now, name)
        if value == getattr(was, name) and name not in given:
            continue
        await store.upsert(ctx, setting, value)
        if value_emit is not None:
            value_emit(emit, value)


@router.put("/settings")
async def update_settings(
    body: SettingsPatch, request: Request, principal: PrincipalDep, store: SettingsStoreDep
) -> SettingsOut:
    ctx = ctx_for(principal)
    if body.owner_timezone is not None:
        # Reject an unknown zone rather than store a value that reads as unset.
        if not is_valid_timezone(body.owner_timezone):
            raise HTTPException(status_code=422, detail="unknown timezone")
        await store.upsert(ctx, OWNER_TIMEZONE_KEY, body.owner_timezone)
    if body.owner_callsign is not None:
        # Refused rather than cleaned: a callsign that quietly lost a character filters
        # for a station that does not exist, and an empty heard log reads as a deaf
        # radio rather than as a typo. Empty clears it, which is a real state — "my
        # traffic" is then uncomputable and the radio screen says so.
        await store.upsert(ctx, OWNER_CALLSIGN_KEY, _clean_callsign(body.owner_callsign) or "")
    if body.minecraft_gamertag is not None:
        # Refused rather than cleaned, like the callsign: a quietly altered gamertag would
        # bind every new Minecraft_Dave chat to a player who doesn't exist. Empty clears it.
        tag = " ".join(body.minecraft_gamertag.split())
        if tag and check_gamertag(tag) is None:
            raise HTTPException(status_code=422, detail="that is not a gamertag")
        await store.upsert(ctx, MINECRAFT_GAMERTAG_KEY, tag)
    if body.brain_llm_stream is not None:
        await store.upsert(ctx, BRAIN_LLM_STREAM_KEY, body.brain_llm_stream)
    if body.growbot_priority is not None:
        await store.upsert(ctx, GROWBOT_PRIORITY_KEY, body.growbot_priority)
    if body.plans_auto_approve is not None:
        await store.upsert(ctx, PLANS_AUTO_APPROVE_KEY, body.plans_auto_approve)
    if "chat_retention_days" in body.model_fields_set or body.chat_retention_action is not None:
        days, action = await store.chat_retention_default(ctx)
        if "chat_retention_days" in body.model_fields_set:
            days = body.chat_retention_days
        await store.upsert(
            ctx,
            CHAT_RETENTION_DEFAULT_KEY,
            {"days": days, "action": body.chat_retention_action or (action if days else "archive")},
        )
    await apply_read_aloud(ctx, body, request, store)
    if body.base_image_refresh is not None:
        await store.upsert(ctx, BASE_IMAGE_REFRESH_KEY, body.base_image_refresh)
    if body.llm_compact_suggest_tokens is not None:
        await store.set_llm_compact_level(
            ctx, LLM_COMPACT_SUGGEST_TOKENS_KEY, body.llm_compact_suggest_tokens
        )
    if body.llm_compact_force_tokens is not None:
        await store.set_llm_compact_level(
            ctx, LLM_COMPACT_FORCE_TOKENS_KEY, body.llm_compact_force_tokens
        )
    if body.pronunciation_lexicon is not None:
        # Replace semantics; the store sanitizes + bounds it, so a junk entry is dropped rather
        # than stored (an empty map clears the lexicon).
        await store.set_pronunciation_lexicon(ctx, body.pronunciation_lexicon)
    return await _read(ctx, store)
