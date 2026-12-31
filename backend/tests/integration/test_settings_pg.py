"""Migration 0012 against real Postgres: app.settings RLS isolation
(CLAUDE.md rule 3 — owner-only, the llm_usage pattern) and the settings
store's default / upsert semantics."""

from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from jbrain.db.session import SessionContext, scoped_session
from jbrain.settings_store import SqlSettingsStore
from tests.conftest import docker_available
from tests.integration.test_rls import OWNER, UNSCOPED, database_url  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

# Even a fully domain-scoped token is not the owner: settings stay invisible.
ALL_DOMAINS = SessionContext(
    principal_kind="capability_token",
    domain_scopes=("general", "health", "finance", "location"),
)


@pytest.fixture
async def maker(database_url: str) -> AsyncIterator[async_sessionmaker[AsyncSession]]:  # noqa: F811
    engine: AsyncEngine = create_async_engine(database_url, poolclass=NullPool)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


async def test_settings_are_owner_only(maker: async_sessionmaker[AsyncSession]) -> None:
    """Rule 3: only the owner kind reads or writes app.settings."""
    # A probe key of its own: the module-scoped database is shared with the
    # round-trip test below.
    store = SqlSettingsStore(maker)
    await store.upsert(OWNER, "rls_probe", "secret")

    async def visible(ctx: SessionContext) -> int:
        async with scoped_session(maker, ctx) as s:
            return (
                await s.execute(text("SELECT count(*) FROM app.settings WHERE key = 'rls_probe'"))
            ).scalar_one()

    assert await visible(OWNER) == 1
    assert await visible(UNSCOPED) == 0
    assert await visible(ALL_DOMAINS) == 0

    with pytest.raises(ProgrammingError):
        async with scoped_session(maker, UNSCOPED) as s:
            await s.execute(
                text("INSERT INTO app.settings (key, value) VALUES ('forged', '\"x\"'::jsonb)")
            )


async def test_store_defaults_and_upsert_round_trip(
    maker: async_sessionmaker[AsyncSession],
) -> None:
    store = SqlSettingsStore(maker)
    # An absent row reads as the caller's default — the table is never seeded.
    assert await store.get(OWNER, "some_setting", "dflt") == "dflt"

    await store.upsert(OWNER, "some_setting", "a")
    assert await store.get(OWNER, "some_setting") == "a"
    # Upsert means flipping back is an update, not a duplicate-key error.
    await store.upsert(OWNER, "some_setting", "b")
    assert await store.get(OWNER, "some_setting") == "b"


async def test_free_ram_fraction_round_trips_and_sanitizes(
    maker: async_sessionmaker[AsyncSession],
) -> None:
    from jbrain.settings_store import LLM_LOCAL_FREE_RAM_FRACTION_KEY

    store = SqlSettingsStore(maker)
    # Absent → None (the caller falls back to the config default floor).
    assert await store.llm_local_free_ram_fraction(OWNER) is None

    # A valid fraction round-trips.
    assert await store.set_llm_local_free_ram_fraction(OWNER, 0.2) == 0.2
    assert await store.llm_local_free_ram_fraction(OWNER) == 0.2

    # Clearing (None) reverts to the config default (stored as null, read as None).
    assert await store.set_llm_local_free_ram_fraction(OWNER, None) is None
    assert await store.llm_local_free_ram_fraction(OWNER) is None

    # Junk in the row never reads as a floor — out of (0, 1), a bool, or a non-number all
    # fall back to None rather than budgeting the box off a bad value.
    for junk in (1.5, 0.0, 1.0, True, "lots"):
        await store.upsert(OWNER, LLM_LOCAL_FREE_RAM_FRACTION_KEY, junk)
        assert await store.llm_local_free_ram_fraction(OWNER) is None, junk


async def test_brain_llm_stream_defaults_off_and_round_trips(
    maker: async_sessionmaker[AsyncSession],
) -> None:
    from jbrain.settings_store import BRAIN_LLM_STREAM_KEY

    store = SqlSettingsStore(maker)
    # Absent → off: owner text never rides the unauthenticated display by default.
    assert await store.brain_llm_stream(OWNER) is False

    await store.upsert(OWNER, BRAIN_LLM_STREAM_KEY, True)
    assert await store.brain_llm_stream(OWNER) is True

    # Any non-true stored value reads as off (fail-closed — junk never enables it).
    await store.upsert(OWNER, BRAIN_LLM_STREAM_KEY, "on")
    assert await store.brain_llm_stream(OWNER) is False
    await store.upsert(OWNER, BRAIN_LLM_STREAM_KEY, False)
    assert await store.brain_llm_stream(OWNER) is False


async def test_brain_read_aloud_defaults_off_and_round_trips(
    maker: async_sessionmaker[AsyncSession],
) -> None:
    from jbrain.settings_store import BRAIN_READ_ALOUD_KEY

    store = SqlSettingsStore(maker)
    # Absent → off: the wall shows no voice panel until the owner opts in.
    assert await store.brain_read_aloud(OWNER) is False

    await store.upsert(OWNER, BRAIN_READ_ALOUD_KEY, True)
    assert await store.brain_read_aloud(OWNER) is True

    # Any non-true stored value reads as off (fail-closed).
    await store.upsert(OWNER, BRAIN_READ_ALOUD_KEY, "on")
    assert await store.brain_read_aloud(OWNER) is False
    await store.upsert(OWNER, BRAIN_READ_ALOUD_KEY, False)
    assert await store.brain_read_aloud(OWNER) is False


async def test_tavily_settings_default_on_keyless_and_round_trip(
    maker: async_sessionmaker[AsyncSession],
) -> None:
    from jbrain.settings_store import TAVILY_ENABLED_KEY

    store = SqlSettingsStore(maker)
    # Absent → enabled ON (single-owner box ships it on) but keyless (inert until a key is set).
    assert await store.tavily_enabled(OWNER) is True
    assert await store.tavily_api_key(OWNER) == ""

    # The toggle round-trips; any non-true stored value reads as off (fail-closed).
    await store.set_tavily_enabled(OWNER, False)
    assert await store.tavily_enabled(OWNER) is False
    await store.set_tavily_enabled(OWNER, True)
    assert await store.tavily_enabled(OWNER) is True
    await store.upsert(OWNER, TAVILY_ENABLED_KEY, "on")
    assert await store.tavily_enabled(OWNER) is False

    # The key round-trips; clearing reverts to "" (the caller then uses the env fallback); a
    # non-string store reads as unset rather than as a key.
    await store.set_tavily_api_key(OWNER, "tvly-secret")
    assert await store.tavily_api_key(OWNER) == "tvly-secret"
    await store.set_tavily_api_key(OWNER, "")
    assert await store.tavily_api_key(OWNER) == ""
    from jbrain.settings_store import TAVILY_API_KEY_KEY

    await store.upsert(OWNER, TAVILY_API_KEY_KEY, 123)
    assert await store.tavily_api_key(OWNER) == ""

    # The health record round-trips as the raw dict the tracker wrote (parsed by its reader).
    assert await store.tavily_health(OWNER) is None
    record = {
        "state": "quota",
        "since": "2026-10-03T15:00:00+00:00",
        "detail": "d",
        "leg": "search",
    }
    await store.set_tavily_health(OWNER, record)
    assert await store.tavily_health(OWNER) == record


async def test_tavily_settings_are_owner_only(
    maker: async_sessionmaker[AsyncSession],
) -> None:
    # The Tavily key/toggle ride the owner-RLS app.settings table: a write by the owner is
    # invisible to a non-owner session, and the reads fall back to their defaults there.
    store = SqlSettingsStore(maker)
    await store.set_tavily_api_key(OWNER, "tvly-secret")
    await store.set_tavily_enabled(OWNER, False)
    assert await store.tavily_api_key(UNSCOPED) == ""
    assert await store.tavily_enabled(UNSCOPED) is True  # non-owner sees the default, not the row


async def test_brave_settings_defaults_and_round_trip(
    maker: async_sessionmaker[AsyncSession],
) -> None:
    from jbrain.settings_store import BRAVE_API_KEY_KEY, BRAVE_BUDGET_KEY, BRAVE_ENABLED_KEY

    store = SqlSettingsStore(maker)
    # Absent → enabled but keyless (inert), the 900-query budget, no usage, no error.
    assert await store.brave_enabled(OWNER) is True
    assert await store.brave_api_key(OWNER) == ""
    assert await store.brave_monthly_budget(OWNER) == 900
    assert await store.brave_usage(OWNER) is None
    assert await store.brave_last_error(OWNER) is None

    await store.set_brave_enabled(OWNER, False)
    assert await store.brave_enabled(OWNER) is False
    await store.upsert(OWNER, BRAVE_ENABLED_KEY, "on")
    assert await store.brave_enabled(OWNER) is False

    await store.set_brave_api_key(OWNER, "brv-secret")
    assert await store.brave_api_key(OWNER) == "brv-secret"
    await store.upsert(OWNER, BRAVE_API_KEY_KEY, 123)
    assert await store.brave_api_key(OWNER) == ""

    await store.set_brave_monthly_budget(OWNER, 250)
    assert await store.brave_monthly_budget(OWNER) == 250
    # Junk or out-of-range never reads as "unlimited": it reads as the default.
    for junk in (0, -5, 10**9, "lots", True):
        await store.upsert(OWNER, BRAVE_BUDGET_KEY, junk)
        assert await store.brave_monthly_budget(OWNER) == 900

    await store.set_brave_usage(OWNER, {"month": "2026-10", "count": 7})
    assert await store.brave_usage(OWNER) == {"month": "2026-10", "count": 7}
    record = {"detail": "Brave rejected the API key (HTTP 401)", "at": "2026-10-04T12:00:00"}
    await store.set_brave_last_error(OWNER, record)
    assert await store.brave_last_error(OWNER) == record


async def test_brave_settings_are_owner_only(
    maker: async_sessionmaker[AsyncSession],
) -> None:
    # The Brave key, toggle, budget and usage ride the owner-RLS app.settings table: a non-owner
    # session sees none of the owner's rows and reads the defaults.
    store = SqlSettingsStore(maker)
    await store.set_brave_api_key(OWNER, "brv-secret")
    await store.set_brave_enabled(OWNER, False)
    await store.set_brave_monthly_budget(OWNER, 10)
    await store.set_brave_usage(OWNER, {"month": "2026-10", "count": 3})
    assert await store.brave_api_key(UNSCOPED) == ""
    assert await store.brave_enabled(UNSCOPED) is True
    assert await store.brave_monthly_budget(UNSCOPED) == 900
    assert await store.brave_usage(UNSCOPED) is None
    assert await store.brave_api_key(ALL_DOMAINS) == ""


async def test_brain_answer_voice_defaults_to_amy_and_round_trips(
    maker: async_sessionmaker[AsyncSession],
) -> None:
    from jbrain.settings_store import BRAIN_ANSWER_VOICE_KEY

    store = SqlSettingsStore(maker)
    # Absent → Amy, so read-aloud always has a valid voice.
    assert await store.brain_answer_voice(OWNER) == "kokoro-af_heart"

    await store.upsert(OWNER, BRAIN_ANSWER_VOICE_KEY, "kokoro-am_michael")
    assert await store.brain_answer_voice(OWNER) == "kokoro-am_michael"

    # A non-string / empty stored value reads back as the default.
    await store.upsert(OWNER, BRAIN_ANSWER_VOICE_KEY, "")
    assert await store.brain_answer_voice(OWNER) == "kokoro-af_heart"
    await store.upsert(OWNER, BRAIN_ANSWER_VOICE_KEY, 5)
    assert await store.brain_answer_voice(OWNER) == "kokoro-af_heart"


async def test_brain_read_aloud_engine_defaults_piper_and_round_trips(
    maker: async_sessionmaker[AsyncSession],
) -> None:
    from jbrain.settings_store import BRAIN_READ_ALOUD_ENGINE_KEY

    store = SqlSettingsStore(maker)
    # Absent → piper (on-box, native fallback).
    assert await store.brain_read_aloud_engine(OWNER) == "piper"

    await store.upsert(OWNER, BRAIN_READ_ALOUD_ENGINE_KEY, "native")
    assert await store.brain_read_aloud_engine(OWNER) == "native"

    # An unrecognized value reads back as the default.
    await store.upsert(OWNER, BRAIN_READ_ALOUD_ENGINE_KEY, "robot")
    assert await store.brain_read_aloud_engine(OWNER) == "piper"


async def test_brain_voice_effects_default_to_no_ops_and_clamp_on_read(
    maker: async_sessionmaker[AsyncSession],
) -> None:
    from jbrain.settings_store import (
        BRAIN_ANSWER_CHORUS_KEY,
        BRAIN_ANSWER_PITCH_KEY,
        BRAIN_ANSWER_ROBOT_KEY,
        BRAIN_ANSWER_SPEED_KEY,
    )

    store = SqlSettingsStore(maker)
    # Absent → no-ops (1.0× / 0 st / off), so an untouched box is unchanged.
    assert await store.brain_answer_speed(OWNER) == 1.0
    assert await store.brain_answer_pitch(OWNER) == 0.0
    assert await store.brain_answer_chorus(OWNER) is False
    assert await store.brain_answer_robot(OWNER) is False

    await store.upsert(OWNER, BRAIN_ANSWER_SPEED_KEY, 1.25)
    await store.upsert(OWNER, BRAIN_ANSWER_PITCH_KEY, -3.0)
    await store.upsert(OWNER, BRAIN_ANSWER_CHORUS_KEY, True)
    await store.upsert(OWNER, BRAIN_ANSWER_ROBOT_KEY, True)
    assert await store.brain_answer_speed(OWNER) == 1.25
    assert await store.brain_answer_pitch(OWNER) == -3.0
    assert await store.brain_answer_chorus(OWNER) is True
    assert await store.brain_answer_robot(OWNER) is True

    # An out-of-range or non-numeric stored value is clamped / defaulted on read.
    await store.upsert(OWNER, BRAIN_ANSWER_SPEED_KEY, 9.0)
    assert await store.brain_answer_speed(OWNER) == 2.0
    await store.upsert(OWNER, BRAIN_ANSWER_PITCH_KEY, -99.0)
    assert await store.brain_answer_pitch(OWNER) == -12.0
    await store.upsert(OWNER, BRAIN_ANSWER_SPEED_KEY, "fast")
    assert await store.brain_answer_speed(OWNER) == 1.0


async def test_pronunciation_lexicon_round_trips_and_sanitizes(
    maker: async_sessionmaker[AsyncSession],
) -> None:
    store = SqlSettingsStore(maker)
    # Absent → empty map (today's behavior).
    assert await store.pronunciation_lexicon(OWNER) == {}

    stored = await store.set_pronunciation_lexicon(
        OWNER, {"Titusville": "Tight us ville", "  ": "x", "y": "  ", "ok": "okay"}
    )
    # Blank word / blank respelling are dropped; the good entries persist and read back.
    assert stored == {"Titusville": "Tight us ville", "ok": "okay"}
    assert await store.pronunciation_lexicon(OWNER) == {
        "Titusville": "Tight us ville",
        "ok": "okay",
    }

    # A junk stored value reads back as empty rather than crashing a render.
    from jbrain.settings_store import PRONUNCIATION_LEXICON_KEY

    await store.upsert(OWNER, PRONUNCIATION_LEXICON_KEY, "not a dict")
    assert await store.pronunciation_lexicon(OWNER) == {}


async def test_each_voice_sound_round_trips_through_the_real_store(
    maker: async_sessionmaker[AsyncSession],
) -> None:
    from jbrain import voice_sounds as vs

    store = SqlSettingsStore(maker)
    # The database is shared with the read-aloud tests above, so start from the default sound.
    for key, value in (
        ("brain_answer_voice", "kokoro-af_heart"),
        ("brain_answer_speed", 1.0),
        ("brain_answer_pitch", 0.0),
        ("brain_answer_chorus", False),
        ("brain_answer_robot", False),
        (vs.VOICE_SOUNDS_KEY, {}),
    ):
        await store.upsert(OWNER, key, value)
    assert await vs.voice_sounds(store, OWNER) == {}
    await vs.save(store, OWNER, {"qwen3-ryan": vs.VoiceSound(pitch=2.5, robot=True)})
    assert await vs.sound_of(store, OWNER, "qwen3-npu-ryan") == vs.VoiceSound(pitch=2.5, robot=True)
    # The reading voice carries read-aloud's live sound.
    await store.upsert(OWNER, "brain_answer_speed", 1.2)
    assert (await vs.voice_sounds(store, OWNER))["kokoro-af_heart"].speed == 1.2


async def test_owner_timezone_round_trip_and_rejects_unknown_zones(
    maker: async_sessionmaker[AsyncSession],
) -> None:
    from jbrain.settings_store import OWNER_TIMEZONE_KEY

    store = SqlSettingsStore(maker)
    # Absent → None (callers fall back to UTC).
    assert await store.owner_timezone(OWNER) is None

    await store.upsert(OWNER, OWNER_TIMEZONE_KEY, "America/New_York")
    assert await store.owner_timezone(OWNER) == "America/New_York"

    # A stored value that isn't a known IANA zone reads as unset, never trusted.
    await store.upsert(OWNER, OWNER_TIMEZONE_KEY, "Mars/Olympus")
    assert await store.get(OWNER, OWNER_TIMEZONE_KEY) == "Mars/Olympus"
    assert await store.owner_timezone(OWNER) is None


async def test_llm_task_overrides_round_trip_and_sanitizes(
    maker: async_sessionmaker[AsyncSession],
) -> None:
    from jbrain.settings_store import LLM_TASK_OVERRIDES_KEY

    store = SqlSettingsStore(maker)
    # Absent → empty (the router then uses static config).
    assert await store.llm_task_overrides(OWNER) == {}

    await store.upsert(
        OWNER,
        LLM_TASK_OVERRIDES_KEY,
        {
            "agent.turn": {"spec": "local:test-model", "reasoning_effort": "high"},
            "note.extract": {"spec": "anthropic:claude-sonnet-4-6"},
            # Malformed entries must be dropped on read, never crash a call.
            "bad.effort": {"reasoning_effort": "extreme"},
            "junk": "not-a-dict",
        },
    )
    overrides = await store.llm_task_overrides(OWNER)
    assert overrides["agent.turn"] == {"spec": "local:test-model", "reasoning_effort": "high"}
    # A pick of a removed cloud provider is dropped on read, so the router never sees it.
    assert "note.extract" not in overrides
    assert "bad.effort" not in overrides and "junk" not in overrides


async def test_llm_local_context_windows_round_trip_and_sanitizes(
    maker: async_sessionmaker[AsyncSession],
) -> None:
    from jbrain.settings_store import LLM_LOCAL_CONTEXT_WINDOWS_KEY

    store = SqlSettingsStore(maker)
    assert await store.llm_local_context_windows(OWNER) == {}

    # set/clear round-trips through the single row.
    await store.set_llm_local_context_window(OWNER, model_id="gpt-oss-120b", window=65536)
    assert await store.llm_local_context_windows(OWNER) == {"gpt-oss-120b": 65536}
    await store.set_llm_local_context_window(OWNER, model_id="gpt-oss-120b", window=None)
    assert await store.llm_local_context_windows(OWNER) == {}

    # A junk value (non-positive, bool, non-int, non-dict store) never reads as a window.
    await store.upsert(
        OWNER,
        LLM_LOCAL_CONTEXT_WINDOWS_KEY,
        {"gpt-oss-120b": 0, "qwen3-vl-30b": True, "x": "lots", "ok": 16384},
    )
    assert await store.llm_local_context_windows(OWNER) == {"ok": 16384}


async def test_llm_local_parallel_slots_round_trip_and_sanitizes(
    maker: async_sessionmaker[AsyncSession],
) -> None:
    from jbrain.settings_store import LLM_LOCAL_PARALLEL_SLOTS_KEY

    store = SqlSettingsStore(maker)
    assert await store.llm_local_parallel_slots(OWNER) == {}

    # set 2 / clear round-trips; 1 (the single-slot default) is stored as an absence.
    await store.set_llm_local_parallel_slots(OWNER, model_id="gpt-oss-120b", slots=2)
    assert await store.llm_local_parallel_slots(OWNER) == {"gpt-oss-120b": 2}
    await store.set_llm_local_parallel_slots(OWNER, model_id="gpt-oss-120b", slots=1)
    assert await store.llm_local_parallel_slots(OWNER) == {}

    # A model served wider by default (Flash-Next's four) records 1 EXPLICITLY — an absence
    # would read back as its four — and clears only at its own default.
    flash = "qwen3.8-flash-next"
    await store.set_llm_local_parallel_slots(OWNER, model_id=flash, slots=1, default=4)
    assert await store.llm_local_parallel_slots(OWNER) == {flash: 1}
    await store.set_llm_local_parallel_slots(OWNER, model_id=flash, slots=4, default=4)
    assert await store.llm_local_parallel_slots(OWNER) == {}

    # Only positive ints survive: bools, non-ints, zero and a non-dict store read as no override.
    await store.upsert(
        OWNER,
        LLM_LOCAL_PARALLEL_SLOTS_KEY,
        {"a": 1, "b": True, "c": "two", "z": 0, "gpt-oss-120b": 2},
    )
    assert await store.llm_local_parallel_slots(OWNER) == {"a": 1, "gpt-oss-120b": 2}


async def test_llm_local_unavailable_round_trip_and_dedups(
    maker: async_sessionmaker[AsyncSession],
) -> None:
    from jbrain.settings_store import LLM_LOCAL_UNAVAILABLE_KEY

    store = SqlSettingsStore(maker)
    assert await store.llm_local_unavailable(OWNER) == []

    await store.set_llm_local_unavailable(OWNER, ["gpt-oss-120b", "qwen3-vl-30b", "gpt-oss-120b"])
    assert await store.llm_local_unavailable(OWNER) == ["gpt-oss-120b", "qwen3-vl-30b"]

    # Non-list / non-string entries are dropped on read.
    await store.upsert(OWNER, LLM_LOCAL_UNAVAILABLE_KEY, ["a", 5, "a", None, "b"])
    assert await store.llm_local_unavailable(OWNER) == ["a", "b"]


async def test_llm_local_provision_requested_round_trip_and_dedups(
    maker: async_sessionmaker[AsyncSession],
) -> None:
    from jbrain.settings_store import LLM_LOCAL_PROVISION_REQUESTED_KEY

    store = SqlSettingsStore(maker)
    assert await store.llm_local_provision_requested(OWNER) == []

    await store.set_llm_local_provision_requested(
        OWNER, ["nemotron-3.5-lightning-30b", "nemotron-3.5-lightning-30b"]
    )
    assert await store.llm_local_provision_requested(OWNER) == ["nemotron-3.5-lightning-30b"]

    # Non-list / non-string entries are dropped on read.
    await store.upsert(OWNER, LLM_LOCAL_PROVISION_REQUESTED_KEY, ["a", 5, "a", None, "b"])
    assert await store.llm_local_provision_requested(OWNER) == ["a", "b"]

    # Clearing empties the queue (what the update one-shot does post-provision).
    await store.set_llm_local_provision_requested(OWNER, [])
    assert await store.llm_local_provision_requested(OWNER) == []


async def test_llm_local_remove_requested_round_trip_and_dedups(
    maker: async_sessionmaker[AsyncSession],
) -> None:
    from jbrain.settings_store import LLM_LOCAL_REMOVE_REQUESTED_KEY

    store = SqlSettingsStore(maker)
    assert await store.llm_local_remove_requested(OWNER) == []

    await store.set_llm_local_remove_requested(OWNER, ["gpt-oss-120b", "gpt-oss-120b"])
    assert await store.llm_local_remove_requested(OWNER) == ["gpt-oss-120b"]

    # Non-list / non-string entries are dropped on read.
    await store.upsert(OWNER, LLM_LOCAL_REMOVE_REQUESTED_KEY, ["a", 5, "a", None, "b"])
    assert await store.llm_local_remove_requested(OWNER) == ["a", "b"]

    # Clearing empties the queue (what the update one-shot does post-uninstall).
    await store.set_llm_local_remove_requested(OWNER, [])
    assert await store.llm_local_remove_requested(OWNER) == []


async def test_llm_local_engine_reads_and_writes_gufo_only(
    maker: async_sessionmaker[AsyncSession],
) -> None:
    from jbrain.settings_store import LLM_LOCAL_ENGINE_KEY

    store = SqlSettingsStore(maker)
    assert await store.llm_local_engine(OWNER) == "gufo"
    assert await store.set_llm_local_engine(OWNER, "gufo") == "gufo"
    # A retired engine is written as gufo (owner, 2026-12-21, Gufo-only) ...
    assert await store.set_llm_local_engine(OWNER, "flash-next") == "gufo"  # type: ignore[arg-type]
    assert await store.get(OWNER, LLM_LOCAL_ENGINE_KEY, None) == "gufo"
    # ... and one a box stored before the cut, or anything malformed, reads as gufo.
    for stale in ("standard", "flash-next", "gpt-9"):
        await store.upsert(OWNER, LLM_LOCAL_ENGINE_KEY, stale)
        assert await store.llm_local_engine(OWNER) == "gufo"


async def test_llm_local_engine_effective_is_its_own_key_and_gufo_only(
    maker: async_sessionmaker[AsyncSession],
) -> None:
    from jbrain.settings_store import LLM_LOCAL_ENGINE_EFFECTIVE_KEY, LLM_LOCAL_ENGINE_KEY

    store = SqlSettingsStore(maker)
    # The database is shared across this module's tests, so the desired key is pinned to a
    # marker here rather than assumed absent: the effective write must leave it as it was.
    await store.upsert(OWNER, LLM_LOCAL_ENGINE_KEY, "desired-marker")
    assert await store.llm_local_engine_effective(OWNER) == "gufo"
    # An older update script recording the standard gateway records gufo.
    assert await store.set_llm_local_engine_effective(OWNER, "standard") == "gufo"  # type: ignore[arg-type]
    assert await store.get(OWNER, LLM_LOCAL_ENGINE_EFFECTIVE_KEY, None) == "gufo"
    assert await store.get(OWNER, LLM_LOCAL_ENGINE_KEY, None) == "desired-marker"
    for stale in ("standard", "flash-next", "gpt-9"):
        await store.upsert(OWNER, LLM_LOCAL_ENGINE_EFFECTIVE_KEY, stale)
        assert await store.llm_local_engine_effective(OWNER) == "gufo"


async def test_llm_local_settings_are_owner_only(
    maker: async_sessionmaker[AsyncSession],
) -> None:
    # The new keys ride the owner-RLS app.settings table: a window/queue write by the
    # owner is invisible to a non-owner session.
    store = SqlSettingsStore(maker)
    await store.set_llm_local_context_window(OWNER, model_id="gpt-oss-120b", window=65536)
    await store.set_llm_local_unavailable(OWNER, ["gpt-oss-120b"])
    await store.set_llm_local_provision_requested(OWNER, ["nemotron-3.5-lightning-30b"])
    await store.set_llm_local_remove_requested(OWNER, ["gpt-oss-120b"])
    assert await store.llm_local_context_windows(UNSCOPED) == {}
    assert await store.llm_local_unavailable(UNSCOPED) == []
    assert await store.llm_local_provision_requested(UNSCOPED) == []
    assert await store.llm_local_remove_requested(UNSCOPED) == []


async def test_sdr_radio_gain_and_upconverter_round_trip_and_sanitize(
    maker: async_sessionmaker[AsyncSession],
) -> None:
    """The two per-radio tuning fields, through real jsonb.

    They live on the EXISTING `sdr_radios` entry beside name/description/role — no new
    table, no migration — so what this proves is that the whole entry survives a write
    and comes back sanitized, including a value an OLDER build wrote before the fields
    were bounded."""
    from jbrain.sdr.roles import GENERAL, Radio
    from jbrain.settings_store import SDR_RADIOS_KEY

    wire = "77192819"
    store = SqlSettingsStore(maker)
    assert await store.sdr_radios(OWNER) == {}

    await store.set_sdr_radio(
        OWNER,
        wire,
        name="Long wire",
        description="9:1 unun, inline LNA",
        role=GENERAL,
        gain="20",
        upconverter_hz=125_000_000,
    )
    stored = await store.sdr_radios(OWNER)
    assert stored[wire] == Radio(
        wire, "Long wire", "9:1 unun, inline LNA", GENERAL, "20", 125_000_000
    )

    # Written straight past the setter, as a build that did not know these fields would
    # have left them. A junk gain reads as UNSET rather than reaching `-g`, and a junk
    # offset as NO converter rather than mis-tuning the radio — while the name, the
    # description and the role are untouched by either.
    await store.upsert(
        OWNER,
        SDR_RADIOS_KEY,
        {
            wire: {
                "name": "Long wire",
                "description": "9:1 unun, inline LNA",
                "role": GENERAL,
                "gain": "25",
                "upconverter_hz": "125000000",
            }
        },
    )
    degraded = await store.sdr_radios(OWNER)
    assert degraded[wire] == Radio(wire, "Long wire", "9:1 unun, inline LNA", GENERAL, "", 0)

    # And clearing them is a real edit, not an absence: saving the card with the
    # converter switched off has to put the radio back on its antenna.
    await store.set_sdr_radio(OWNER, wire, name="Long wire", description="", role=GENERAL)
    assert await store.sdr_radios(OWNER) == {wire: Radio(wire, "Long wire", "", GENERAL)}


async def test_a_talking_creature_holds_the_worker_until_it_lapses_or_is_turned_off(
    maker: async_sessionmaker[AsyncSession],
) -> None:
    from jbrain.settings_store import GROWBOT_AWAKE_S, GROWBOT_AWAKE_UNTIL_KEY, GROWBOT_PRIORITY_KEY

    store = SqlSettingsStore(maker)
    assert await store.growbot_priority(OWNER) is True
    assert await store.growbot_awake(OWNER) is False  # never stamped
    await store.mark_growbot_awake(OWNER, now=1000.0)
    assert await store.growbot_awake(OWNER, now=1000.0 + GROWBOT_AWAKE_S - 1) is True
    assert await store.growbot_awake(OWNER, now=1000.0 + GROWBOT_AWAKE_S + 1) is False
    # The owner's switch wins over a fresh stamp.
    await store.upsert(OWNER, GROWBOT_PRIORITY_KEY, False)
    assert await store.growbot_awake(OWNER, now=1001.0) is False
    await store.upsert(OWNER, GROWBOT_PRIORITY_KEY, True)
    # A junk stamp never holds the worker.
    for junk in ("soon", True, None):
        await store.upsert(OWNER, GROWBOT_AWAKE_UNTIL_KEY, junk)
        assert await store.growbot_awake(OWNER, now=0.0) is False


async def test_a_talk_on_the_watch_holds_the_worker_until_it_ends_or_lapses(
    maker: async_sessionmaker[AsyncSession],
) -> None:
    from jbrain.settings_store import VOICE_AWAKE_S, VOICE_AWAKE_UNTIL_KEY

    store = SqlSettingsStore(maker)
    assert await store.voice_awake(OWNER) is False  # never stamped
    await store.mark_voice_awake(OWNER, now=1000.0)
    assert await store.voice_awake(OWNER, now=1000.0 + VOICE_AWAKE_S - 1) is True
    assert await store.voice_awake(OWNER, now=1000.0 + VOICE_AWAKE_S + 1) is False
    await store.mark_voice_awake(OWNER, now=1000.0, awake=False)
    assert await store.voice_awake(OWNER, now=1000.0) is False
    for junk in ("soon", True, None):
        await store.upsert(OWNER, VOICE_AWAKE_UNTIL_KEY, junk)
        assert await store.voice_awake(OWNER, now=0.0) is False


async def test_the_owners_compaction_levels_round_trip_and_junk_keeps_the_default(
    maker: async_sessionmaker[AsyncSession],
) -> None:
    from jbrain.agent.compact_override import CompactOverride
    from jbrain.settings_store import LLM_COMPACT_FORCE_TOKENS_KEY, LLM_COMPACT_SUGGEST_TOKENS_KEY

    store = SqlSettingsStore(maker)
    assert await store.llm_compact_override(OWNER) == CompactOverride()
    await store.set_llm_compact_level(OWNER, LLM_COMPACT_FORCE_TOKENS_KEY, 300 * 1024)
    await store.set_llm_compact_level(OWNER, LLM_COMPACT_SUGGEST_TOKENS_KEY, 256 * 1024)
    assert await store.llm_compact_override(OWNER) == CompactOverride(256 * 1024, 300 * 1024)
    # 0 is the sheet's "default"; junk reads the same, since it sizes when a chat compacts.
    await store.set_llm_compact_level(OWNER, LLM_COMPACT_SUGGEST_TOKENS_KEY, 0)
    await store.upsert(OWNER, LLM_COMPACT_FORCE_TOKENS_KEY, True)
    assert await store.llm_compact_override(OWNER) == CompactOverride()


async def test_music_model_switches_round_trip_and_two_at_once_both_land(
    maker: async_sessionmaker[AsyncSession],
) -> None:
    """The owner's per-model switches (`gen_models_off`): one statement each, so two rows
    flipped at the same moment both stick, and junk starts over from none off."""
    import asyncio

    from jbrain.settings_store import GEN_MODELS_OFF_KEY

    store = SqlSettingsStore(maker)
    assert await store.gen_models_off(OWNER) == frozenset()
    # The first switch inserts the row.
    assert await store.set_gen_model_off(OWNER, "yue2-3b", True) == {"yue2-3b"}
    # Off twice is still one entry; back on removes only that one.
    assert await store.set_gen_model_off(OWNER, "yue2-3b", True) == {"yue2-3b"}
    await asyncio.gather(
        *(
            store.set_gen_model_off(OWNER, m, True)
            for m in ("ace-step-1.5-turbo", "ace-step-1.5-xl-turbo")
        )
    )
    assert await store.gen_models_off(OWNER) == {
        "yue2-3b",
        "ace-step-1.5-turbo",
        "ace-step-1.5-xl-turbo",
    }
    await asyncio.gather(
        store.set_gen_model_off(OWNER, "yue2-3b", False),
        store.set_gen_model_off(OWNER, "ace-step-1.5-turbo", False),
    )
    assert await store.gen_models_off(OWNER) == {"ace-step-1.5-xl-turbo"}
    assert await store.get(OWNER, GEN_MODELS_OFF_KEY) == ["ace-step-1.5-xl-turbo"]
    # A stored value that isn't a list reads as none off, and the next switch replaces it.
    await store.upsert(OWNER, GEN_MODELS_OFF_KEY, {"yue2-3b": True})
    assert await store.gen_models_off(OWNER) == frozenset()
    assert await store.set_gen_model_off(OWNER, "yue2-3b", True) == {"yue2-3b"}
    await store.set_gen_model_off(OWNER, "yue2-3b", False)
    assert await store.get(OWNER, GEN_MODELS_OFF_KEY) == []
