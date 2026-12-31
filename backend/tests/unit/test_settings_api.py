"""The /api/settings surface — the first server-synced user settings — with
the store faked; the real store's SQL semantics are covered in
test_settings_pg."""

import asyncio
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from jbrain.auth import service as auth_service
from jbrain.config import Settings
from jbrain.main import create_app
from tests.unit.fakes import FakeAuthRepo, FakeSettingsStore


@pytest.fixture
def client() -> Iterator[tuple[TestClient, FakeSettingsStore]]:
    app = create_app(
        Settings(secure_cookies=False, database_url="postgresql+asyncpg://nobody@localhost:1/none")
    )
    auth_repo = FakeAuthRepo()
    store = FakeSettingsStore()
    with TestClient(app) as test_client:
        app.state.auth_repo = auth_repo
        app.state.settings_store = store
        key = asyncio.run(auth_service.rotate_owner_key(auth_repo))
        assert (
            test_client.post(
                "/api/auth/session", json={"owner_key": key, "device_label": "t"}
            ).status_code
            == 204
        )
        yield test_client, store


def test_settings_require_auth() -> None:
    app = create_app(
        Settings(secure_cookies=False, database_url="postgresql+asyncpg://nobody@localhost:1/none")
    )
    with TestClient(app) as anon:
        app.state.auth_repo = FakeAuthRepo()
        assert anon.get("/api/settings").status_code == 401
        assert anon.put("/api/settings", json={"owner_timezone": "UTC"}).status_code == 401


def test_get_settings_defaults(
    client: tuple[TestClient, FakeSettingsStore],
) -> None:
    c, _ = client
    # No row yet: timezone is unset (UTC);
    # LLM wall-display streaming is off (owner text stays off the display by default).
    assert c.get("/api/settings").json() == {
        "owner_timezone": None,
        "owner_callsign": None,
        "minecraft_gamertag": None,
        "brain_llm_stream": False,
        "growbot_priority": True,
        "plans_auto_approve": False,
        "chat_retention_days": 90,
        "chat_retention_action": "archive",
        "brain_read_aloud": False,
        "brain_answer_voice": "kokoro-af_heart",
        "video_narrator_voice": "",
        "brain_read_aloud_engine": "piper",
        "brain_answer_speed": 1.0,
        "brain_answer_pitch": 0.0,
        "brain_answer_chorus": False,
        "brain_answer_robot": False,
        "base_image_refresh": True,
        "llm_compact_suggest_tokens": None,
        "llm_compact_force_tokens": None,
        "pronunciation_lexicon": {},
        "voice_sounds": {},
    }


def test_the_cut_settings_are_gone_and_a_stored_value_is_ignored(
    client: tuple[TestClient, FakeSettingsStore],
) -> None:
    """Settings sweep W3 cut Image analysis's text-only mode and the browse loop's Classic
    fallback: a PUT of either is an unknown key, and a value a box saved before is never
    read back."""
    c, store = client
    store.values["image_analysis_mode"] = "ocr"
    store.values["browse_loop"] = "b1"
    got = c.get("/api/settings").json()
    assert "image_analysis_mode" not in got and "browse_loop" not in got
    assert c.put("/api/settings", json={"image_analysis_mode": "full"}).status_code == 422
    assert c.put("/api/settings", json={"browse_loop": "fast"}).status_code == 422


def test_put_settings_round_trips_the_timezone(
    client: tuple[TestClient, FakeSettingsStore],
) -> None:
    c, store = client
    resp = c.put("/api/settings", json={"owner_timezone": "America/New_York"})
    assert resp.status_code == 200
    assert resp.json() == {
        "owner_timezone": "America/New_York",
        "owner_callsign": None,
        "minecraft_gamertag": None,
        "brain_llm_stream": False,
        "growbot_priority": True,
        "plans_auto_approve": False,
        "chat_retention_days": 90,
        "chat_retention_action": "archive",
        "brain_read_aloud": False,
        "brain_answer_voice": "kokoro-af_heart",
        "video_narrator_voice": "",
        "brain_read_aloud_engine": "piper",
        "brain_answer_speed": 1.0,
        "brain_answer_pitch": 0.0,
        "brain_answer_chorus": False,
        "brain_answer_robot": False,
        "base_image_refresh": True,
        "llm_compact_suggest_tokens": None,
        "llm_compact_force_tokens": None,
        "pronunciation_lexicon": {},
        "voice_sounds": {},
    }
    assert store.values["owner_timezone"] == "America/New_York"


def test_put_settings_round_trips_brain_llm_stream(
    client: tuple[TestClient, FakeSettingsStore],
) -> None:
    c, store = client
    # Off by default; an explicit enable persists and round-trips true, then off again.
    resp = c.put("/api/settings", json={"brain_llm_stream": True})
    assert resp.status_code == 200
    assert resp.json()["brain_llm_stream"] is True
    assert store.values["brain_llm_stream"] is True
    assert c.get("/api/settings").json()["brain_llm_stream"] is True
    off = c.put("/api/settings", json={"brain_llm_stream": False})
    assert off.json()["brain_llm_stream"] is False


def test_put_settings_rejects_non_bool_brain_llm_stream(
    client: tuple[TestClient, FakeSettingsStore],
) -> None:
    c, store = client
    # A non-boolean that pydantic can't coerce to a bool is a 422 — a junk value must
    # never land as an enable (the display carries owner text only on a real `true`).
    assert c.put("/api/settings", json={"brain_llm_stream": "maybe"}).status_code == 422
    assert c.put("/api/settings", json={"brain_llm_stream": [1]}).status_code == 422
    assert "brain_llm_stream" not in store.values


def test_put_settings_round_trips_brain_read_aloud_and_never_pushes_flag(
    client: tuple[TestClient, FakeSettingsStore],
) -> None:
    c, store = client
    # The retired global switch is stored for an older client but never reaches the wall: the
    # wall's flag is each chat's own (migration 0441).
    pushes: list[tuple[str, bool]] = []
    c.app.state.brain_flag_emit = lambda kind, on: pushes.append((kind, on))  # type: ignore[attr-defined]

    resp = c.put("/api/settings", json={"brain_read_aloud": True})
    assert resp.status_code == 200
    assert resp.json()["brain_read_aloud"] is True
    assert store.values["brain_read_aloud"] is True
    assert c.get("/api/settings").json()["brain_read_aloud"] is True
    assert pushes == []

    off = c.put("/api/settings", json={"brain_read_aloud": False})
    assert off.json()["brain_read_aloud"] is False
    assert pushes == []


def test_put_settings_rejects_non_bool_brain_read_aloud(
    client: tuple[TestClient, FakeSettingsStore],
) -> None:
    c, store = client
    assert c.put("/api/settings", json={"brain_read_aloud": "maybe"}).status_code == 422
    assert c.put("/api/settings", json={"brain_read_aloud": [1]}).status_code == 422
    assert "brain_read_aloud" not in store.values


def test_put_settings_round_trips_brain_answer_voice(
    client: tuple[TestClient, FakeSettingsStore],
) -> None:
    c, store = client
    # Defaults to Amy; a chosen voice id (incl. a multi-speaker "#speaker" entry) persists
    # and round-trips — this is the voice the PWA read-aloud renders answers in.
    assert c.get("/api/settings").json()["brain_answer_voice"] == "kokoro-af_heart"
    resp = c.put("/api/settings", json={"brain_answer_voice": "kokoro-am_michael"})
    assert resp.status_code == 200
    assert resp.json()["brain_answer_voice"] == "kokoro-am_michael"
    assert store.values["brain_answer_voice"] == "kokoro-am_michael"
    assert c.get("/api/settings").json()["brain_answer_voice"] == "kokoro-am_michael"


def test_a_video_narrator_is_its_own_voice_and_blank_follows_read_aloud(
    client: tuple[TestClient, FakeSettingsStore],
) -> None:
    c, store = client
    assert c.get("/api/settings").json()["video_narrator_voice"] == ""
    resp = c.put("/api/settings", json={"video_narrator_voice": " qwen3-ryan "})
    assert resp.json()["video_narrator_voice"] == "qwen3-ryan"
    assert store.values["video_narrator_voice"] == "qwen3-ryan"
    assert (
        c.put("/api/settings", json={"video_narrator_voice": ""}).json()["video_narrator_voice"]
        == ""
    )
    assert c.put("/api/settings", json={"video_narrator_voice": "x" * 200}).status_code == 422
    assert c.put("/api/settings", json={"video_narrator_voice": "nobody"}).status_code == 422


def test_put_settings_rejects_blank_brain_answer_voice(
    client: tuple[TestClient, FakeSettingsStore],
) -> None:
    c, store = client
    # A blank id would read back as the default (i.e. "unset"), so it's rejected rather
    # than stored; an over-long id is a 422 at validation.
    assert c.put("/api/settings", json={"brain_answer_voice": "   "}).status_code == 422
    assert c.put("/api/settings", json={"brain_answer_voice": "x" * 200}).status_code == 422
    assert "brain_answer_voice" not in store.values


def test_put_settings_round_trips_read_aloud_engine(
    client: tuple[TestClient, FakeSettingsStore],
) -> None:
    c, store = client
    # Defaults to piper (on-box, native fallback); the owner can switch to the device's
    # native voice and back.
    assert c.get("/api/settings").json()["brain_read_aloud_engine"] == "piper"
    resp = c.put("/api/settings", json={"brain_read_aloud_engine": "native"})
    assert resp.status_code == 200
    assert resp.json()["brain_read_aloud_engine"] == "native"
    assert store.values["brain_read_aloud_engine"] == "native"
    back = c.put("/api/settings", json={"brain_read_aloud_engine": "piper"})
    assert back.json()["brain_read_aloud_engine"] == "piper"


def test_the_retired_stt_switch_is_refused(client: tuple[TestClient, FakeSettingsStore]) -> None:
    """Parakeet is the only engine, so there is nothing to pick."""
    c, _ = client
    assert "stt_engine" not in c.get("/api/settings").json()
    assert c.put("/api/settings", json={"stt_engine": "whisper"}).status_code == 422


def test_put_settings_round_trips_pronunciation_lexicon(
    client: tuple[TestClient, FakeSettingsStore],
) -> None:
    c, store = client
    # Empty by default; a respelling map round-trips, and a blank word/say is dropped on store.
    assert c.get("/api/settings").json()["pronunciation_lexicon"] == {}
    resp = c.put(
        "/api/settings",
        json={"pronunciation_lexicon": {"Titusville": "Tight us ville", "  ": "x", "y": "  "}},
    )
    assert resp.status_code == 200
    assert resp.json()["pronunciation_lexicon"] == {"Titusville": "Tight us ville"}
    assert store.values["pronunciation_lexicon"] == {"Titusville": "Tight us ville"}
    # Replace semantics: an empty map clears it.
    assert (
        c.put("/api/settings", json={"pronunciation_lexicon": {}}).json()["pronunciation_lexicon"]
        == {}
    )


def test_put_settings_round_trips_voice_effects_and_pushes_them_to_the_wall(
    client: tuple[TestClient, FakeSettingsStore],
) -> None:
    c, store = client
    # Defaults are no-ops so an untouched box is unchanged.
    got = c.get("/api/settings").json()
    assert got["brain_answer_speed"] == 1.0
    assert got["brain_answer_pitch"] == 0.0
    assert got["brain_answer_chorus"] is False
    assert got["brain_answer_robot"] is False
    # The PUT also fire-and-forget pushes each effect to the wall so the display reads at the
    # chosen speed/pitch/chorus/robot live (no redeploy); capture those value pushes.
    pushes: list[tuple[str, float | bool]] = []
    c.app.state.brain_value_emit = lambda kind, value: pushes.append((kind, value))  # type: ignore[attr-defined]

    resp = c.put(
        "/api/settings",
        json={
            "brain_answer_speed": 1.25,
            "brain_answer_pitch": -3.0,
            "brain_answer_chorus": True,
            "brain_answer_robot": True,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["brain_answer_speed"] == 1.25
    assert body["brain_answer_pitch"] == -3.0
    assert body["brain_answer_chorus"] is True
    assert body["brain_answer_robot"] is True
    assert store.values["brain_answer_speed"] == 1.25
    assert pushes == [
        ("answer_speed", 1.25),
        ("answer_pitch", -3.0),
        ("answer_chorus", True),
        ("answer_robot", True),
    ]


def test_put_settings_rejects_out_of_range_speed_and_pitch(
    client: tuple[TestClient, FakeSettingsStore],
) -> None:
    c, store = client
    # Bounds are enforced at the edge (422), not silently clamped, so a junk value never lands.
    assert c.put("/api/settings", json={"brain_answer_speed": 3.0}).status_code == 422
    assert c.put("/api/settings", json={"brain_answer_speed": 0.1}).status_code == 422
    assert c.put("/api/settings", json={"brain_answer_pitch": 20.0}).status_code == 422
    assert c.put("/api/settings", json={"brain_answer_pitch": -99.0}).status_code == 422
    assert "brain_answer_speed" not in store.values
    assert "brain_answer_pitch" not in store.values


def test_put_settings_rejects_unknown_read_aloud_engine(
    client: tuple[TestClient, FakeSettingsStore],
) -> None:
    c, store = client
    assert c.put("/api/settings", json={"brain_read_aloud_engine": "robot"}).status_code == 422
    assert "brain_read_aloud_engine" not in store.values


def test_put_settings_rejects_an_unknown_timezone(
    client: tuple[TestClient, FakeSettingsStore],
) -> None:
    c, store = client
    assert c.put("/api/settings", json={"owner_timezone": "Mars/Olympus"}).status_code == 422
    assert "owner_timezone" not in store.values  # a bad zone never lands


def test_put_settings_rejects_unknown_keys_and_values(
    client: tuple[TestClient, FakeSettingsStore],
) -> None:
    c, store = client
    assert c.put("/api/settings", json={"brain_read_aloud_engine": "loud"}).status_code == 422
    assert c.put("/api/settings", json={"theme": "dark"}).status_code == 422
    assert store.values == {}  # nothing leaked into the store


def test_put_settings_with_empty_patch_changes_nothing(
    client: tuple[TestClient, FakeSettingsStore],
) -> None:
    c, store = client
    store.values["owner_timezone"] = "UTC"
    assert c.put("/api/settings", json={}).json() == {
        "owner_timezone": "UTC",
        "owner_callsign": None,
        "minecraft_gamertag": None,
        "brain_llm_stream": False,
        "growbot_priority": True,
        "plans_auto_approve": False,
        "chat_retention_days": 90,
        "chat_retention_action": "archive",
        "brain_read_aloud": False,
        "brain_answer_voice": "kokoro-af_heart",
        "video_narrator_voice": "",
        "brain_read_aloud_engine": "piper",
        "brain_answer_speed": 1.0,
        "brain_answer_pitch": 0.0,
        "brain_answer_chorus": False,
        "brain_answer_robot": False,
        "base_image_refresh": True,
        "llm_compact_suggest_tokens": None,
        "llm_compact_force_tokens": None,
        "pronunciation_lexicon": {},
        "voice_sounds": {},
    }


def test_base_image_refresh_defaults_on_and_can_be_turned_off(
    client: tuple[TestClient, FakeSettingsStore],
) -> None:
    """The weekly rebuild on fresh base images is how OS security fixes reach the box, so
    it defaults ON; the owner's off switch is this setting, never `.env` (CLAUDE.md #10)."""
    c, _store = client

    assert c.get("/api/settings").json()["base_image_refresh"] is True

    patched = c.put("/api/settings", json={"base_image_refresh": False})

    assert patched.status_code == 200
    assert patched.json()["base_image_refresh"] is False
    assert c.get("/api/settings").json()["base_image_refresh"] is False


def test_the_llama_cpp_settings_are_gone_with_their_engine(
    client: tuple[TestClient, FakeSettingsStore],
) -> None:
    """Gufo is the only engine: the llama.cpp auto-update and restore patch, the disk prompt
    cache's budget and conversation toggle, the slot idle timeout and the restore gate went
    with it, so the screen neither shows nor stores them."""
    c, store = client
    gone = {
        "local_llm_auto_update",
        "local_llm_patch_restore_checkpoint",
        "llm_kv_prefix_budget_gb",
        "llm_kv_conversation_cache",
        "llm_slot_idle_timeout_min",
        "llm_kv_restore_gate",
    }
    assert not gone & c.get("/api/settings").json().keys()
    c.put("/api/settings", json={"llm_kv_prefix_budget_gb": 60})
    assert "llm_kv_prefix_budget_gb" not in store.values


def test_a_callsign_is_stored_upper_cased(client: tuple[TestClient, FakeSettingsStore]) -> None:
    c, store = client

    out = c.put("/api/settings", json={"owner_callsign": " ke8xyz-9 "})

    # Upper case is how it travels on the air; storing it as typed would make every
    # later comparison a case-folding question. It lives here rather than on the Radio
    # screen because it is the owner's identity, not a property of the radio.
    assert out.status_code == 200
    assert out.json()["owner_callsign"] == "KE8XYZ-9"


def test_an_empty_callsign_clears_it(client: tuple[TestClient, FakeSettingsStore]) -> None:
    c, _ = client
    c.put("/api/settings", json={"owner_callsign": "KE8XYZ"})

    out = c.put("/api/settings", json={"owner_callsign": ""})

    # Unset is a real state with a real consequence: "my traffic" becomes uncomputable
    # and the radio screen has to say so rather than quietly matching nothing.
    assert out.json()["owner_callsign"] is None


@pytest.mark.parametrize("bad", ["KE8 XYZ", "KE8XYZ!", "KE8XYZ\u00e9", "X" * 17])
def test_a_mangled_callsign_is_refused_not_cleaned(
    client: tuple[TestClient, FakeSettingsStore], bad: str
) -> None:
    c, _ = client

    # Refused rather than stripped: a callsign that quietly lost a character filters for
    # a station that does not exist, and an empty heard log reads as a deaf radio.
    assert c.put("/api/settings", json={"owner_callsign": bad}).status_code == 422


def test_the_minecraft_gamertag_is_stored_cleared_and_checked(client) -> None:
    """The owner's gamertag starts every Minecraft_Dave chat (MINECRAFT_BEDROCK_PLAN.md
    §P1), so a value that can't be a gamertag is refused, not quietly altered."""
    c, _store = client
    out = c.put("/api/settings", json={"minecraft_gamertag": "  Steve  42 "})
    assert out.status_code == 200 and out.json()["minecraft_gamertag"] == "Steve 42"
    assert c.put("/api/settings", json={"minecraft_gamertag": "x; drop"}).status_code == 422
    assert c.get("/api/settings").json()["minecraft_gamertag"] == "Steve 42"
    assert (
        c.put("/api/settings", json={"minecraft_gamertag": ""}).json()["minecraft_gamertag"] is None
    )


def test_put_settings_round_trips_growbot_priority(
    client: tuple[TestClient, FakeSettingsStore],
) -> None:
    c, store = client
    # On by default: a talking creature pauses background model work until turned off.
    assert c.get("/api/settings").json()["growbot_priority"] is True
    resp = c.put("/api/settings", json={"growbot_priority": False})
    assert resp.status_code == 200 and resp.json()["growbot_priority"] is False
    assert store.values["growbot_priority"] is False
    assert c.put("/api/settings", json={"growbot_priority": True}).json()["growbot_priority"]


def test_the_compaction_levels_take_a_level_or_0_and_nothing_between(
    client: tuple[TestClient, FakeSettingsStore],
) -> None:
    c, store = client
    resp = c.put("/api/settings", json={"llm_compact_force_tokens": 300 * 1024})
    assert resp.status_code == 200
    assert resp.json()["llm_compact_force_tokens"] == 300 * 1024
    assert resp.json()["llm_compact_suggest_tokens"] is None
    # 0 is "back to the window's default".
    resp = c.put("/api/settings", json={"llm_compact_force_tokens": 0})
    assert resp.json()["llm_compact_force_tokens"] is None
    for junk in (1, 64 * 1024, 8 * 1024 * 1024, -5):
        resp = c.put("/api/settings", json={"llm_compact_suggest_tokens": junk})
        assert resp.status_code == 422
    assert store.values.get("llm_compact_suggest_tokens") is None


def test_plans_auto_approve_defaults_off_and_round_trips(
    client: tuple[TestClient, FakeSettingsStore],
) -> None:
    c, store = client
    assert c.get("/api/settings").json()["plans_auto_approve"] is False
    resp = c.put("/api/settings", json={"plans_auto_approve": True})
    assert resp.status_code == 200 and resp.json()["plans_auto_approve"] is True
    assert store.values["plans_auto_approve"] is True
    assert c.put("/api/settings", json={"plans_auto_approve": "banana"}).status_code == 422


def test_new_chats_are_archived_after_90_days_until_the_owner_sets_a_default(
    client: tuple[TestClient, FakeSettingsStore],
) -> None:
    c, store = client
    got = c.get("/api/settings").json()
    assert (got["chat_retention_days"], got["chat_retention_action"]) == (90, "archive")
    resp = c.put("/api/settings", json={"chat_retention_days": 30})
    assert resp.status_code == 200
    assert store.values["chat_retention_default"] == {"days": 30, "action": "archive"}
    # The action alone keeps the days; null days is forever again and keeps the action.
    c.put("/api/settings", json={"chat_retention_action": "delete"})
    assert store.values["chat_retention_default"] == {"days": 30, "action": "delete"}
    # Forever forgets the Delete, so a later limit starts from Archive.
    resp = c.put("/api/settings", json={"chat_retention_days": None})
    assert (resp.json()["chat_retention_days"], resp.json()["chat_retention_action"]) == (
        None,
        "archive",
    )
    # His Forever is stored, so it outlasts the 90-day default.
    assert store.values["chat_retention_default"] == {"days": None, "action": "archive"}
    assert c.get("/api/settings").json()["chat_retention_days"] is None
    for junk in ({"chat_retention_days": 14}, {"chat_retention_action": "shred"}):
        assert c.put("/api/settings", json=junk).status_code == 422
    # A bad stored row reads as forever, never as a policy.
    store.values["chat_retention_default"] = {"days": "30", "action": "shred"}
    got = c.get("/api/settings").json()
    assert (got["chat_retention_days"], got["chat_retention_action"]) == (None, "archive")


def test_each_voice_keeps_its_own_sound_and_the_reading_voice_drives_read_aloud(
    client: tuple[TestClient, FakeSettingsStore],
) -> None:
    c, store = client
    pushes: list[tuple[str, float | bool]] = []
    c.app.state.brain_value_emit = lambda kind, value: pushes.append((kind, value))  # type: ignore[attr-defined]
    # A box that set one global sound before voices had their own: it is the reading voice's.
    store.values["brain_answer_voice"] = "kokoro-bm_lewis"
    store.values["brain_answer_speed"] = 1.15
    store.values["brain_answer_pitch"] = -2.0
    got = c.get("/api/settings").json()
    assert got["voice_sounds"] == {
        "kokoro-bm_lewis": {"speed": 1.15, "pitch": -2.0, "chorus": False, "robot": False}
    }

    # Tuning another voice leaves read-aloud alone.
    body = c.put(
        "/api/settings",
        json={"voice_sounds": {"qwen3-npu-ryan": {"pitch": 3.0, "robot": True}}},
    ).json()
    assert body["voice_sounds"]["qwen3-ryan"] == {
        "speed": 1.0,
        "pitch": 3.0,
        "chorus": False,
        "robot": True,
    }
    assert body["brain_answer_pitch"] == -2.0
    assert pushes == []

    # Switching to it brings its sound to read-aloud and the wall; Lewis keeps his.
    body = c.put("/api/settings", json={"brain_answer_voice": "qwen3-ryan"}).json()
    assert (body["brain_answer_speed"], body["brain_answer_pitch"]) == (1.0, 3.0)
    assert body["brain_answer_robot"] is True
    assert body["voice_sounds"]["kokoro-bm_lewis"]["speed"] == 1.15
    assert pushes == [("answer_speed", 1.0), ("answer_pitch", 3.0), ("answer_robot", True)]

    # Server settings' sliders tune the reading voice.
    c.put("/api/settings", json={"brain_answer_chorus": True})
    assert c.get("/api/settings").json()["voice_sounds"]["qwen3-ryan"]["chorus"] is True

    # A reset of the reading voice puts read-aloud back to the default sound.
    pushes.clear()
    body = c.put("/api/settings", json={"voice_sounds": {"qwen3-ryan": None}}).json()
    assert "qwen3-ryan" not in body["voice_sounds"]
    assert body["brain_answer_pitch"] == 0.0 and body["brain_answer_robot"] is False
    assert ("answer_pitch", 0.0) in pushes

    # Back to Lewis: his sound returns.
    body = c.put("/api/settings", json={"brain_answer_voice": "kokoro-bm_lewis"}).json()
    assert body["brain_answer_speed"] == 1.15


def test_the_phone_voice_has_a_sound_of_its_own(
    client: tuple[TestClient, FakeSettingsStore],
) -> None:
    c, _ = client
    c.put("/api/settings", json={"voice_sounds": {"native": {"speed": 1.4}}})
    assert c.get("/api/settings").json()["brain_answer_speed"] == 1.0
    body = c.put("/api/settings", json={"brain_read_aloud_engine": "native"}).json()
    assert body["brain_answer_speed"] == 1.4
    body = c.put("/api/settings", json={"brain_read_aloud_engine": "piper"}).json()
    assert body["brain_answer_speed"] == 1.0


def test_a_voice_sound_is_bounded_and_keyed_by_a_voice_id(
    client: tuple[TestClient, FakeSettingsStore],
) -> None:
    c, store = client
    bad = [
        {"voice_sounds": {"kokoro-af_heart": {"speed": 3.0}}},
        {"voice_sounds": {"kokoro-af_heart": {"pitch": -13}}},
        {"voice_sounds": {"kokoro-af_heart": {"echo": True}}},
        {"voice_sounds": {"../etc": {"pitch": 1}}},
        {"voice_sounds": {"": {"pitch": 1}}},
    ]
    for patch in bad:
        assert c.put("/api/settings", json=patch).status_code == 422, patch
    assert "voice_sounds" not in store.values


def test_an_old_global_sound_survives_the_first_voice_switch(
    client: tuple[TestClient, FakeSettingsStore],
) -> None:
    c, store = client
    store.values["brain_answer_voice"] = "kokoro-bm_lewis"
    store.values["brain_answer_speed"] = 1.15
    body = c.put("/api/settings", json={"brain_answer_voice": "kokoro-af_heart"}).json()
    assert body["brain_answer_speed"] == 1.0
    body = c.put("/api/settings", json={"brain_answer_voice": "kokoro-bm_lewis"}).json()
    assert body["brain_answer_speed"] == 1.15
    # And over the phone's voice.
    c.put("/api/settings", json={"brain_read_aloud_engine": "native"})
    body = c.put("/api/settings", json={"brain_read_aloud_engine": "piper"}).json()
    assert body["brain_answer_speed"] == 1.15


def test_a_refused_voice_sound_writes_nothing(
    client: tuple[TestClient, FakeSettingsStore],
) -> None:
    c, store = client
    resp = c.put(
        "/api/settings",
        json={"brain_answer_voice": "qwen3-ryan", "voice_sounds": {"Bad Id": {"pitch": 1}}},
    )
    assert resp.status_code == 422
    assert "brain_answer_voice" not in store.values
