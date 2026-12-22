"""The /api/settings surface — the first server-synced user settings — with
the store faked; the real store's SQL semantics are covered in
test_settings_pg."""

import asyncio
from collections.abc import Iterator
from typing import cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jbrain import transcribe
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
        assert anon.put("/api/settings", json={"image_analysis_mode": "ocr"}).status_code == 401


def test_get_settings_defaults_to_full_analysis(
    client: tuple[TestClient, FakeSettingsStore],
) -> None:
    c, _ = client
    # No row yet: the default is full analysis [decided]; timezone is unset (UTC);
    # LLM wall-display streaming is off (owner text stays off the display by default).
    assert c.get("/api/settings").json() == {
        "image_analysis_mode": "full",
        "owner_timezone": None,
        "owner_callsign": None,
        "minecraft_gamertag": None,
        "brain_llm_stream": False,
        "growbot_priority": True,
        "plans_auto_approve": False,
        "chat_retention_days": None,
        "chat_retention_action": "archive",
        "brain_read_aloud": False,
        "brain_answer_voice": "kokoro-af_heart",
        "brain_read_aloud_engine": "piper",
        "stt_engine": "parakeet",
        "brain_answer_speed": 1.0,
        "brain_answer_pitch": 0.0,
        "brain_answer_chorus": False,
        "brain_answer_robot": False,
        "local_llm_auto_update": True,
        "base_image_refresh": True,
        "local_llm_patch_restore_checkpoint": False,
        "llm_kv_prefix_budget_gb": 100,
        "llm_kv_conversation_cache": True,
        "llm_slot_idle_timeout_min": 720,
        "llm_compact_suggest_tokens": None,
        "llm_compact_force_tokens": None,
        "llm_kv_restore_gate": "awaiting_probe",
        "pronunciation_lexicon": {},
        "browse_loop": "fast",
    }


def test_put_settings_round_trips_the_mode(client: tuple[TestClient, FakeSettingsStore]) -> None:
    c, store = client
    resp = c.put("/api/settings", json={"image_analysis_mode": "ocr"})
    assert resp.status_code == 200
    assert resp.json() == {
        "image_analysis_mode": "ocr",
        "owner_timezone": None,
        "owner_callsign": None,
        "minecraft_gamertag": None,
        "brain_llm_stream": False,
        "growbot_priority": True,
        "plans_auto_approve": False,
        "chat_retention_days": None,
        "chat_retention_action": "archive",
        "brain_read_aloud": False,
        "brain_answer_voice": "kokoro-af_heart",
        "brain_read_aloud_engine": "piper",
        "stt_engine": "parakeet",
        "brain_answer_speed": 1.0,
        "brain_answer_pitch": 0.0,
        "brain_answer_chorus": False,
        "brain_answer_robot": False,
        "local_llm_auto_update": True,
        "base_image_refresh": True,
        "local_llm_patch_restore_checkpoint": False,
        "llm_kv_prefix_budget_gb": 100,
        "llm_kv_conversation_cache": True,
        "llm_slot_idle_timeout_min": 720,
        "llm_compact_suggest_tokens": None,
        "llm_compact_force_tokens": None,
        "llm_kv_restore_gate": "awaiting_probe",
        "pronunciation_lexicon": {},
        "browse_loop": "fast",
    }
    assert store.values["image_analysis_mode"] == "ocr"
    assert c.get("/api/settings").json() == {
        "image_analysis_mode": "ocr",
        "owner_timezone": None,
        "owner_callsign": None,
        "minecraft_gamertag": None,
        "brain_llm_stream": False,
        "growbot_priority": True,
        "plans_auto_approve": False,
        "chat_retention_days": None,
        "chat_retention_action": "archive",
        "brain_read_aloud": False,
        "brain_answer_voice": "kokoro-af_heart",
        "brain_read_aloud_engine": "piper",
        "stt_engine": "parakeet",
        "brain_answer_speed": 1.0,
        "brain_answer_pitch": 0.0,
        "brain_answer_chorus": False,
        "brain_answer_robot": False,
        "local_llm_auto_update": True,
        "base_image_refresh": True,
        "local_llm_patch_restore_checkpoint": False,
        "llm_kv_prefix_budget_gb": 100,
        "llm_kv_conversation_cache": True,
        "llm_slot_idle_timeout_min": 720,
        "llm_compact_suggest_tokens": None,
        "llm_compact_force_tokens": None,
        "llm_kv_restore_gate": "awaiting_probe",
        "pronunciation_lexicon": {},
        "browse_loop": "fast",
    }

    assert c.put("/api/settings", json={"image_analysis_mode": "full"}).json() == {
        "image_analysis_mode": "full",
        "owner_timezone": None,
        "owner_callsign": None,
        "minecraft_gamertag": None,
        "brain_llm_stream": False,
        "growbot_priority": True,
        "plans_auto_approve": False,
        "chat_retention_days": None,
        "chat_retention_action": "archive",
        "brain_read_aloud": False,
        "brain_answer_voice": "kokoro-af_heart",
        "brain_read_aloud_engine": "piper",
        "stt_engine": "parakeet",
        "brain_answer_speed": 1.0,
        "brain_answer_pitch": 0.0,
        "brain_answer_chorus": False,
        "brain_answer_robot": False,
        "local_llm_auto_update": True,
        "base_image_refresh": True,
        "local_llm_patch_restore_checkpoint": False,
        "llm_kv_prefix_budget_gb": 100,
        "llm_kv_conversation_cache": True,
        "llm_slot_idle_timeout_min": 720,
        "llm_compact_suggest_tokens": None,
        "llm_compact_force_tokens": None,
        "llm_kv_restore_gate": "awaiting_probe",
        "pronunciation_lexicon": {},
        "browse_loop": "fast",
    }


def test_put_settings_round_trips_the_timezone(
    client: tuple[TestClient, FakeSettingsStore],
) -> None:
    c, store = client
    resp = c.put("/api/settings", json={"owner_timezone": "America/New_York"})
    assert resp.status_code == 200
    assert resp.json() == {
        "image_analysis_mode": "full",
        "owner_timezone": "America/New_York",
        "owner_callsign": None,
        "minecraft_gamertag": None,
        "brain_llm_stream": False,
        "growbot_priority": True,
        "plans_auto_approve": False,
        "chat_retention_days": None,
        "chat_retention_action": "archive",
        "brain_read_aloud": False,
        "brain_answer_voice": "kokoro-af_heart",
        "brain_read_aloud_engine": "piper",
        "stt_engine": "parakeet",
        "brain_answer_speed": 1.0,
        "brain_answer_pitch": 0.0,
        "brain_answer_chorus": False,
        "brain_answer_robot": False,
        "local_llm_auto_update": True,
        "base_image_refresh": True,
        "local_llm_patch_restore_checkpoint": False,
        "llm_kv_prefix_budget_gb": 100,
        "llm_kv_conversation_cache": True,
        "llm_slot_idle_timeout_min": 720,
        "llm_compact_suggest_tokens": None,
        "llm_compact_force_tokens": None,
        "llm_kv_restore_gate": "awaiting_probe",
        "pronunciation_lexicon": {},
        "browse_loop": "fast",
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


def test_put_settings_round_trips_brain_read_aloud_and_pushes_flag(
    client: tuple[TestClient, FakeSettingsStore],
) -> None:
    c, store = client
    # The PUT also fire-and-forget pushes the flag to the wall so the voice panel shows/
    # hides on the toggle without a chat turn; capture those pushes.
    pushes: list[tuple[str, bool]] = []
    c.app.state.brain_flag_emit = lambda kind, on: pushes.append((kind, on))  # type: ignore[attr-defined]

    resp = c.put("/api/settings", json={"brain_read_aloud": True})
    assert resp.status_code == 200
    assert resp.json()["brain_read_aloud"] is True
    assert store.values["brain_read_aloud"] is True
    assert c.get("/api/settings").json()["brain_read_aloud"] is True
    assert pushes == [("read_aloud", True)]

    off = c.put("/api/settings", json={"brain_read_aloud": False})
    assert off.json()["brain_read_aloud"] is False
    assert pushes == [("read_aloud", True), ("read_aloud", False)]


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


def test_put_settings_round_trips_stt_engine_and_expires_the_route(
    client: tuple[TestClient, FakeSettingsStore],
) -> None:
    c, store = client
    reads: list[int] = []

    async def load() -> object:
        reads.append(1)
        return store.values.get("stt_engine", "parakeet")

    route = transcribe.SttRoute(load, "http://tts:8801/v1", ttl_s=3600)
    transcribe.install_stt_route(route)
    try:
        assert c.get("/api/settings").json()["stt_engine"] == "parakeet"
        assert asyncio.run(route.engine()) == "parakeet"
        resp = c.put("/api/settings", json={"stt_engine": "whisper"})
        assert resp.status_code == 200
        assert resp.json()["stt_engine"] == "whisper"
        assert store.values["stt_engine"] == "whisper"
        # The flip is seen on the next call despite the hour-long TTL.
        assert asyncio.run(route.engine()) == "whisper"
        assert len(reads) == 2
        assert c.put("/api/settings", json={"stt_engine": "vosk"}).status_code == 422
        assert store.values["stt_engine"] == "whisper"
    finally:
        transcribe.install_stt_route(None)


def test_picking_parakeet_unloads_whisper_and_survives_a_dead_gateway(
    client: tuple[TestClient, FakeSettingsStore], monkeypatch: pytest.MonkeyPatch
) -> None:
    from jbrain.api import settings as settings_api

    c, store = client
    unloaded: list[tuple[str, str]] = []
    fail = [False]
    loaded: set[str] = set()

    class FakeGateway:
        def __init__(self, url: str) -> None:
            self.url = url

        async def running(self) -> set[str]:
            return loaded

        async def unload(self, model: str) -> None:
            if fail[0]:
                raise RuntimeError("gateway down")
            unloaded.append((self.url, model))

    monkeypatch.setattr(settings_api, "LocalGatewayClient", FakeGateway)
    app_settings = cast(FastAPI, c.app).state.settings
    monkeypatch.setattr(app_settings, "whisper_url", "http://tts-stt:8080/v1")

    assert c.put("/api/settings", json={"stt_engine": "whisper"}).status_code == 200
    assert unloaded == []  # picking whisper leaves it to load on demand
    assert c.put("/api/settings", json={"stt_engine": "parakeet"}).status_code == 200
    assert unloaded == []  # nothing loaded, nothing to free
    loaded.add(app_settings.whisper_model)
    assert c.put("/api/settings", json={"stt_engine": "parakeet"}).status_code == 200
    assert unloaded == [("http://tts-stt:8080/v1", app_settings.whisper_model)]
    fail[0] = True
    resp = c.put("/api/settings", json={"stt_engine": "parakeet"})
    assert resp.status_code == 200 and store.values["stt_engine"] == "parakeet"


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
    assert c.put("/api/settings", json={"image_analysis_mode": "everything"}).status_code == 422
    assert c.put("/api/settings", json={"theme": "dark"}).status_code == 422
    assert store.values == {}  # nothing leaked into the store


def test_put_settings_with_empty_patch_changes_nothing(
    client: tuple[TestClient, FakeSettingsStore],
) -> None:
    c, store = client
    store.values["image_analysis_mode"] = "ocr"
    assert c.put("/api/settings", json={}).json() == {
        "image_analysis_mode": "ocr",
        "owner_timezone": None,
        "owner_callsign": None,
        "minecraft_gamertag": None,
        "brain_llm_stream": False,
        "growbot_priority": True,
        "plans_auto_approve": False,
        "chat_retention_days": None,
        "chat_retention_action": "archive",
        "brain_read_aloud": False,
        "brain_answer_voice": "kokoro-af_heart",
        "brain_read_aloud_engine": "piper",
        "stt_engine": "parakeet",
        "brain_answer_speed": 1.0,
        "brain_answer_pitch": 0.0,
        "brain_answer_chorus": False,
        "brain_answer_robot": False,
        "local_llm_auto_update": True,
        "base_image_refresh": True,
        "local_llm_patch_restore_checkpoint": False,
        "llm_kv_prefix_budget_gb": 100,
        "llm_kv_conversation_cache": True,
        "llm_slot_idle_timeout_min": 720,
        "llm_compact_suggest_tokens": None,
        "llm_compact_force_tokens": None,
        "llm_kv_restore_gate": "awaiting_probe",
        "pronunciation_lexicon": {},
        "browse_loop": "fast",
    }


def test_gateway_auto_update_defaults_on_and_can_be_turned_off(
    client: tuple[TestClient, FakeSettingsStore],
) -> None:
    """The switch governing whether an update loads a model into the GPU at all lived only
    in the box's `.env` — unreachable for an owner running it remotely with no terminal
    (CLAUDE.md #10). Default ON, because tracking llama.cpp master is what makes a
    freshly-released model work with no manual step."""
    c, _store = client

    assert c.get("/api/settings").json()["local_llm_auto_update"] is True

    patched = c.put("/api/settings", json={"local_llm_auto_update": False})

    assert patched.status_code == 200
    assert patched.json()["local_llm_auto_update"] is False
    assert c.get("/api/settings").json()["local_llm_auto_update"] is False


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


def test_gateway_patch_restore_defaults_off_and_can_be_turned_on(
    client: tuple[TestClient, FakeSettingsStore],
) -> None:
    """The Fast-Qwen-loads patch (patched llama-server → fast qwen MTP-hybrid disk restores)
    lived only in the box's `.env`, unreachable for a no-terminal owner (CLAUDE.md #10).
    Default OFF, because the patch is a ~20-30 min from-source rebuild the owner opts into."""
    c, _store = client

    assert c.get("/api/settings").json()["local_llm_patch_restore_checkpoint"] is False

    patched = c.put("/api/settings", json={"local_llm_patch_restore_checkpoint": True})

    assert patched.status_code == 200
    assert patched.json()["local_llm_patch_restore_checkpoint"] is True
    assert c.get("/api/settings").json()["local_llm_patch_restore_checkpoint"] is True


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


def test_the_prompt_cache_budget_and_conversation_toggle_round_trip_and_apply_live(
    client: tuple[TestClient, FakeSettingsStore],
) -> None:
    """The owner's two prompt-cache knobs (FLASH_NEXT_ENGINE_PLAN F4c): stored, bounded at the
    edge like the debug twin, and handed to the api's live store without a restart."""
    c, store = client

    class _Live:
        def __init__(self) -> None:
            self.applied: list[dict[str, object]] = []

        def configure(self, **kw: object) -> None:
            self.applied.append(kw)

        async def clear_conversations(self) -> int:
            self.applied.append({"cleared": True})
            return 0

    live = _Live()
    c.app.state.kv_prefix = live  # type: ignore[attr-defined]
    got = c.put(
        "/api/settings", json={"llm_kv_prefix_budget_gb": 60, "llm_kv_conversation_cache": False}
    ).json()
    assert got["llm_kv_prefix_budget_gb"] == 60 and got["llm_kv_conversation_cache"] is False
    assert store.values["llm_kv_prefix_budget_gb"] == 60
    assert store.values["llm_kv_conversation_cache"] is False
    # Off also deletes every saved conversation file.
    assert live.applied == [
        {"max_store_bytes": 60 * 1024**3},
        {"conversations": False},
        {"cleared": True},
    ]
    assert c.put("/api/settings", json={"llm_kv_prefix_budget_gb": 1}).status_code == 422
    assert c.put("/api/settings", json={"llm_kv_prefix_budget_gb": 501}).status_code == 422
    # The conversation-slot idle timeout (WARM_SLOT_POOL_PLAN §2): stored, applied live, bounded.
    live.applied.clear()
    got = c.put("/api/settings", json={"llm_slot_idle_timeout_min": 450}).json()
    assert got["llm_slot_idle_timeout_min"] == 450
    assert store.values["llm_slot_idle_timeout_min"] == 450
    assert live.applied == [{"idle_timeout_s": 450 * 60.0}]
    assert c.put("/api/settings", json={"llm_slot_idle_timeout_min": 359}).status_code == 422
    assert c.put("/api/settings", json={"llm_slot_idle_timeout_min": 1441}).status_code == 422


def test_put_settings_round_trips_the_browse_loop(
    client: tuple[TestClient, FakeSettingsStore],
) -> None:
    """The owner's no-terminal fallback from the fast browse loop to B1 (BROWSER_FAST_LOOP_PLAN
    L1): a Settings flip, read by the next browse run."""
    c, store = client
    assert c.get("/api/settings").json()["browse_loop"] == "fast"
    assert c.put("/api/settings", json={"browse_loop": "b1"}).json()["browse_loop"] == "b1"
    assert store.values["browse_loop"] == "b1"
    assert c.put("/api/settings", json={"browse_loop": "turbo"}).status_code == 422
    assert c.put("/api/settings", json={"browse_loop": "fast"}).json()["browse_loop"] == "fast"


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


def test_new_chats_are_kept_forever_until_the_owner_sets_a_default(
    client: tuple[TestClient, FakeSettingsStore],
) -> None:
    c, store = client
    got = c.get("/api/settings").json()
    assert (got["chat_retention_days"], got["chat_retention_action"]) == (None, "archive")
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
    for junk in ({"chat_retention_days": 14}, {"chat_retention_action": "shred"}):
        assert c.put("/api/settings", json=junk).status_code == 422
    # A bad stored row reads as forever, never as a policy.
    store.values["chat_retention_default"] = {"days": "30", "action": "shred"}
    got = c.get("/api/settings").json()
    assert (got["chat_retention_days"], got["chat_retention_action"]) == (None, "archive")
