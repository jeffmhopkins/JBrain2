"""User-settings endpoints over app.settings (migration 0012) — the first
server-synced preferences. The response is one extensible object; PUT takes a
partial body and rejects unknown keys/values at validation, so a typo can
never write an unreadable setting. Owner-only is implicit pre-P7 (only the
owner holds a session), and the store's RLS enforces it regardless.
"""

import asyncio
from typing import Annotated, Literal, cast

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from jbrain import box_events
from jbrain.api.deps import PrincipalDep, owner_only
from jbrain.api.notes import ctx_for
from jbrain.llm import local_catalog
from jbrain.llm.local_gateway import LocalGatewayClient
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
    BROWSE_LOOP_DEFAULT,
    BROWSE_LOOP_KEY,
    CHAT_RETENTION_DEFAULT_KEY,
    GROWBOT_PRIORITY_KEY,
    IMAGE_ANALYSIS_KEY,
    LLM_COMPACT_FORCE_TOKENS_KEY,
    LLM_COMPACT_LEVEL_MAX,
    LLM_COMPACT_LEVEL_MIN,
    LLM_COMPACT_SUGGEST_TOKENS_KEY,
    LLM_KV_CONVERSATION_CACHE_DEFAULT,
    LLM_KV_PREFIX_BUDGET_GB_DEFAULT,
    LLM_KV_PREFIX_BUDGET_GB_MAX,
    LLM_KV_PREFIX_BUDGET_GB_MIN,
    LLM_SLOT_IDLE_TIMEOUT_MIN_DEFAULT,
    LLM_SLOT_IDLE_TIMEOUT_MIN_MAX,
    LLM_SLOT_IDLE_TIMEOUT_MIN_MIN,
    LOCAL_LLM_AUTO_UPDATE_DEFAULT,
    LOCAL_LLM_AUTO_UPDATE_KEY,
    LOCAL_LLM_PATCH_RESTORE_CHECKPOINT_DEFAULT,
    LOCAL_LLM_PATCH_RESTORE_CHECKPOINT_KEY,
    MINECRAFT_GAMERTAG_KEY,
    OWNER_CALLSIGN_KEY,
    OWNER_TIMEZONE_KEY,
    PLANS_AUTO_APPROVE_KEY,
    STT_ENGINE_KEY,
    SqlSettingsStore,
    is_valid_timezone,
)
from jbrain.transcribe import invalidate_stt_route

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


class SettingsOut(BaseModel):
    image_analysis_mode: Literal["full", "ocr"]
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
    # (CHAT_RETENTION_DEFAULT_KEY).
    chat_retention_days: int | None = None
    chat_retention_action: Literal["archive", "delete"] = "archive"
    # Read the streamed wall-display turns aloud (piper TTS on the box). OFF by
    # default — the runtime companion to brain_llm_stream (BRAIN_READ_ALOUD_KEY),
    # same localhost-bound / box-monitor-only caveat.
    brain_read_aloud: bool = False
    # The Kokoro voice id the read-aloud speaks answers in (BRAIN_ANSWER_VOICE_KEY) — the
    # PWA renders its per-turn read-aloud on the box in this voice, and its Settings picker
    # writes it. Defaults to af_heart.
    brain_answer_voice: str = BRAIN_ANSWER_VOICE_DEFAULT
    # Which engine the PWA read-aloud renders with — "piper" (a legacy marker meaning on-box
    # Kokoro, with a device-native fallback) or "native" (the browser's own voice). Defaults to
    # on-box.
    brain_read_aloud_engine: Literal["piper", "native"] = "piper"
    stt_engine: Literal["parakeet", "whisper"] = "parakeet"
    # Read-aloud voice effects (applied to the PWA read-aloud AND the wall display). speed is
    # Kokoro's native rate; pitch (semitones) + chorus are post-render ffmpeg effects on the box.
    # Defaults are no-ops (1.0× / 0 st / off).
    brain_answer_speed: float = BRAIN_ANSWER_SPEED_DEFAULT
    brain_answer_pitch: float = BRAIN_ANSWER_PITCH_DEFAULT
    brain_answer_chorus: bool = BRAIN_ANSWER_CHORUS_DEFAULT
    brain_answer_robot: bool = BRAIN_ANSWER_ROBOT_DEFAULT
    # Whether an update rebuilds the model gateway onto the newest llama.cpp and smoke-tests
    # it by loading a model. ON by default; surfaced here because it lived only in `.env`,
    # which the owner has no terminal to reach.
    local_llm_auto_update: bool = LOCAL_LLM_AUTO_UPDATE_DEFAULT
    # Whether an update rebuilds our images on fresh base images about once a week.
    base_image_refresh: bool = BASE_IMAGE_REFRESH_DEFAULT
    # Whether an update rebuilds the gateway with the patched llama-server (fast qwen
    # MTP-hybrid loads). OFF by default; surfaced here because it lived only in `.env`,
    # which the owner has no terminal to reach.
    local_llm_patch_restore_checkpoint: bool = LOCAL_LLM_PATCH_RESTORE_CHECKPOINT_DEFAULT
    # The prompt cache's disk allowance in GiB (role prefixes and conversation files), and
    # whether chat conversations are saved and restored around the Flash-Next interactive slot
    # (FLASH_NEXT_ENGINE_PLAN F4c). Both apply live.
    llm_kv_prefix_budget_gb: int = LLM_KV_PREFIX_BUDGET_GB_DEFAULT
    llm_kv_conversation_cache: bool = LLM_KV_CONVERSATION_CACHE_DEFAULT
    # How long a pooled engine's conversation slot may idle before it is saved and freed, in
    # minutes (WARM_SLOT_POOL_PLAN §2). Applies live.
    llm_slot_idle_timeout_min: int = LLM_SLOT_IDLE_TIMEOUT_MIN_DEFAULT
    # The owner's own chat compaction levels in tokens; None is the window's default. Set from
    # the Context sheet, read by every jerv turn.
    llm_compact_suggest_tokens: int | None = None
    llm_compact_force_tokens: int | None = None
    # Read-only: Flash-Next's restore gate — whether disk restores (role prefixes and
    # conversations) are allowed yet: `awaiting_probe` until the debug slot probe passes against
    # the running server, `failed` when it did not. None without a gated model or a store.
    llm_kv_restore_gate: Literal["awaiting_probe", "passed", "failed"] | None = None
    # The owner's read-aloud respelling map {word: "say it like"} — applied as a whole-word text
    # substitution before a clip is rendered (jbrain.api.brain). Empty by default.
    pronunciation_lexicon: dict[str, str] = {}
    # Which loop the browse sub-agent runs: the fast loop, or the B1 loop kept as its fallback
    # (BROWSER_FAST_LOOP_PLAN L1). Read per run — a flip applies to the next browse.
    browse_loop: Literal["fast", "b1"] = BROWSE_LOOP_DEFAULT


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

    image_analysis_mode: Literal["full", "ocr"] | None = None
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
    brain_read_aloud_engine: Literal["piper", "native"] | None = None
    stt_engine: Literal["parakeet", "whisper"] | None = None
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
    local_llm_auto_update: bool | None = None
    base_image_refresh: bool | None = None
    local_llm_patch_restore_checkpoint: bool | None = None
    llm_kv_prefix_budget_gb: (
        Annotated[int, Field(ge=LLM_KV_PREFIX_BUDGET_GB_MIN, le=LLM_KV_PREFIX_BUDGET_GB_MAX)] | None
    ) = None
    llm_kv_conversation_cache: bool | None = None
    llm_slot_idle_timeout_min: (
        Annotated[int, Field(ge=LLM_SLOT_IDLE_TIMEOUT_MIN_MIN, le=LLM_SLOT_IDLE_TIMEOUT_MIN_MAX)]
        | None
    ) = None
    llm_compact_suggest_tokens: CompactLevel | None = None
    llm_compact_force_tokens: CompactLevel | None = None
    # The full respelling map to store (replace semantics). The store sanitizes/bounds it; the
    # Field caps the raw payload so a client can't post an unbounded body.
    pronunciation_lexicon: Annotated[dict[str, str], Field(max_length=200)] | None = None
    browse_loop: Literal["fast", "b1"] | None = None


async def _restore_gate(kv_prefix: object) -> Literal["awaiting_probe", "passed", "failed"] | None:
    """The gated model's restore gate (Flash-Next is the only one), read best-effort."""
    if kv_prefix is None:
        return None
    for model in local_catalog.CATALOG:
        if not model.kv_restore_needs_patch:
            continue
        try:
            cached = kv_prefix.gate_states().get(model.served_model)  # type: ignore[attr-defined]
            if cached is not None:
                return cached
            # Bounded: the read may reach the engine's `/props`, and a status line must never
            # hold up the settings screen.
            async with asyncio.timeout(2.0):
                return await kv_prefix.restore_gate(model.served_model)  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001 — a status line never fails the settings read
            return None
    return None


async def _read(ctx, store: SqlSettingsStore, kv_prefix: object = None) -> SettingsOut:
    compact = await store.llm_compact_override(ctx)
    retention = await store.chat_retention_default(ctx)
    return SettingsOut(
        image_analysis_mode=await store.image_analysis_mode(ctx),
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
        brain_read_aloud_engine=await store.brain_read_aloud_engine(ctx),
        stt_engine=await store.stt_engine(ctx),
        brain_answer_speed=await store.brain_answer_speed(ctx),
        brain_answer_pitch=await store.brain_answer_pitch(ctx),
        brain_answer_chorus=await store.brain_answer_chorus(ctx),
        brain_answer_robot=await store.brain_answer_robot(ctx),
        local_llm_auto_update=await store.local_llm_auto_update(ctx),
        base_image_refresh=await store.base_image_refresh(ctx),
        local_llm_patch_restore_checkpoint=await store.local_llm_patch_restore_checkpoint(ctx),
        llm_kv_prefix_budget_gb=await store.llm_kv_prefix_budget_gb(ctx),
        llm_kv_conversation_cache=await store.llm_kv_conversation_cache(ctx),
        llm_slot_idle_timeout_min=await store.llm_slot_idle_timeout_min(ctx),
        llm_compact_suggest_tokens=compact.suggest,
        llm_compact_force_tokens=compact.force,
        llm_kv_restore_gate=await _restore_gate(kv_prefix),
        pronunciation_lexicon=await store.pronunciation_lexicon(ctx),
        browse_loop=cast(Literal["fast", "b1"], await store.browse_loop(ctx)),
    )


_log = structlog.get_logger()

# How long a flip to Parakeet waits on whisper's gateway before answering the owner anyway.
_WHISPER_UNLOAD_TIMEOUT_S = 10.0


async def _unload_whisper(request: Request) -> None:
    """Free whisper the moment the owner picks Parakeet, rather than leaving a loaded whisper
    to its 5-minute idle unload. Best effort: an unreachable or unprovisioned gateway changes
    nothing, and the setting is already saved. A whisper transcription still running at that
    moment is cut off; its caller fails that one clip as it would on any gateway error."""
    settings = getattr(request.app.state, "settings", None)
    whisper_url = getattr(settings, "whisper_url", "")
    if settings is None or not whisper_url:
        return
    # Unload only: the whisper gateway is exempt from the load guard's gpu_probe.
    gateway = LocalGatewayClient(whisper_url)

    async def unload_if_loaded() -> None:
        # Only a loaded whisper is unloaded, so a flip with nothing to free writes no
        # "whisper unloaded" row to the vitals screen.
        if settings.whisper_model not in await gateway.running():
            return
        with box_events.because("speech-to-text switched to Parakeet"):
            await gateway.unload(settings.whisper_model)

    try:
        await asyncio.wait_for(unload_if_loaded(), timeout=_WHISPER_UNLOAD_TIMEOUT_S)
    except Exception as exc:  # noqa: BLE001 — never fail the settings save over it
        _log.info("settings.whisper_unload_failed", error=str(exc))


@router.get("/settings")
async def read_settings(
    request: Request, principal: PrincipalDep, store: SettingsStoreDep
) -> SettingsOut:
    return await _read(ctx_for(principal), store, getattr(request.app.state, "kv_prefix", None))


@router.put("/settings")
async def update_settings(
    body: SettingsPatch, request: Request, principal: PrincipalDep, store: SettingsStoreDep
) -> SettingsOut:
    ctx = ctx_for(principal)
    if body.image_analysis_mode is not None:
        await store.upsert(ctx, IMAGE_ANALYSIS_KEY, body.image_analysis_mode)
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
    if body.browse_loop is not None:
        await store.upsert(ctx, BROWSE_LOOP_KEY, body.browse_loop)
    if body.brain_read_aloud is not None:
        await store.upsert(ctx, BRAIN_READ_ALOUD_KEY, body.brain_read_aloud)
        # Push the read-aloud flag to the wall now so the voice panel shows/hides on the
        # toggle without waiting for the next chat turn (which re-syncs it anyway). Best-
        # effort display config, never owner text — a hiccup must not fail the save.
        flag_emit = getattr(request.app.state, "brain_flag_emit", None)
        if flag_emit is not None:
            flag_emit("read_aloud", body.brain_read_aloud)
    if body.brain_answer_voice is not None:
        # A blank id would read back as the default anyway — reject it rather than store
        # a value that silently means "unset".
        voice = body.brain_answer_voice.strip()
        if not voice:
            raise HTTPException(status_code=422, detail="empty voice")
        await store.upsert(ctx, BRAIN_ANSWER_VOICE_KEY, voice)
    if body.brain_read_aloud_engine is not None:
        await store.upsert(ctx, BRAIN_READ_ALOUD_ENGINE_KEY, body.brain_read_aloud_engine)
    if body.stt_engine is not None:
        await store.upsert(ctx, STT_ENGINE_KEY, body.stt_engine)
        # This process sees the flip on its next transcription; the worker by TTL expiry.
        invalidate_stt_route()
        if body.stt_engine == "parakeet":
            await _unload_whisper(request)
    # Voice effects: store, then push to the wall (best-effort, like read_aloud) so the on-box
    # display reads at the chosen speed/pitch/chorus live, without waiting for a redeploy.
    value_emit = getattr(request.app.state, "brain_value_emit", None)
    if body.brain_answer_speed is not None:
        await store.upsert(ctx, BRAIN_ANSWER_SPEED_KEY, body.brain_answer_speed)
        if value_emit is not None:
            value_emit("answer_speed", body.brain_answer_speed)
    if body.brain_answer_pitch is not None:
        await store.upsert(ctx, BRAIN_ANSWER_PITCH_KEY, body.brain_answer_pitch)
        if value_emit is not None:
            value_emit("answer_pitch", body.brain_answer_pitch)
    if body.brain_answer_chorus is not None:
        await store.upsert(ctx, BRAIN_ANSWER_CHORUS_KEY, body.brain_answer_chorus)
        if value_emit is not None:
            value_emit("answer_chorus", body.brain_answer_chorus)
    if body.brain_answer_robot is not None:
        await store.upsert(ctx, BRAIN_ANSWER_ROBOT_KEY, body.brain_answer_robot)
        if value_emit is not None:
            value_emit("answer_robot", body.brain_answer_robot)
    if body.local_llm_auto_update is not None:
        await store.upsert(ctx, LOCAL_LLM_AUTO_UPDATE_KEY, body.local_llm_auto_update)
    if body.base_image_refresh is not None:
        await store.upsert(ctx, BASE_IMAGE_REFRESH_KEY, body.base_image_refresh)
    if body.local_llm_patch_restore_checkpoint is not None:
        await store.upsert(
            ctx,
            LOCAL_LLM_PATCH_RESTORE_CHECKPOINT_KEY,
            body.local_llm_patch_restore_checkpoint,
        )
    # The prompt cache's knobs are stored, then handed to the api's live store — the
    # only one (the worker wires none) — so none waits for a restart.
    kv_prefix = getattr(request.app.state, "kv_prefix", None)
    if body.llm_kv_prefix_budget_gb is not None:
        await store.set_llm_kv_prefix_budget_gb(ctx, body.llm_kv_prefix_budget_gb)
        if kv_prefix is not None:
            kv_prefix.configure(max_store_bytes=body.llm_kv_prefix_budget_gb * 1024**3)
    if body.llm_kv_conversation_cache is not None:
        await store.set_llm_kv_conversation_cache(ctx, body.llm_kv_conversation_cache)
        if kv_prefix is not None:
            kv_prefix.configure(conversations=body.llm_kv_conversation_cache)
            if not body.llm_kv_conversation_cache:
                # Off means off the disk too: every saved conversation goes.
                await kv_prefix.clear_conversations()
    if body.llm_slot_idle_timeout_min is not None:
        await store.set_llm_slot_idle_timeout_min(ctx, body.llm_slot_idle_timeout_min)
        if kv_prefix is not None:
            kv_prefix.configure(idle_timeout_s=body.llm_slot_idle_timeout_min * 60.0)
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
    return await _read(ctx, store, kv_prefix)
