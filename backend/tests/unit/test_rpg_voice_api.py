"""The voiced-play routes (`api/rpg_voice.py`): owner-only, mirrored for a debug token, each
refusal its own status. A security path, so every route is tested for its scope check."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from jbrain.api import rpg_voice
from jbrain.api.deps import current_debug_principal, owner_only
from jbrain.auth.service import PrincipalInfo
from jbrain.db.session import SessionContext
from jbrain.rpg import voice
from jbrain.rpg.store import CharacterRow, GameRow

OWNER = PrincipalInfo(id="o1", kind="owner", label="owner")
DEBUG = PrincipalInfo(id="cap1", kind="capability_token", label="token")
AT = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
STATE = {
    "seats": [
        {"seat": "gm", "kind": "persona", "persona": "game_master"},
        {"seat": "s1", "kind": "owner", "character_id": 4, "sheet": {"name": "Rin Okafor"}},
    ]
}


def game() -> GameRow:
    return GameRow(
        3,
        7,
        "starter",
        "The Lantern job",
        "waiting",
        1,
        STATE,
        AT,
        [
            {"t": "narration", "seat": "gm", "text": 'Sela waits. "Pay up."'},
            {"t": "speech", "seat": "s1", "text": "I pay."},
        ],
    )


class Store:
    def __init__(self) -> None:
        self.seen: list[tuple[str, SessionContext]] = []
        self.saved = voice.Voices()
        self.on = False
        self.npc: dict[str, str] = {}
        # What a racing read wrote first, applied on the next add.
        self.race: dict[str, str] = {}
        self.picked: set[str] = set()

    async def characters(self, ctx: SessionContext) -> list[CharacterRow]:
        self.seen.append(("characters", ctx))
        return [CharacterRow(4, "Rin Okafor", {}, {}, None, AT)]

    async def voices(self, ctx: SessionContext) -> voice.Voices:
        self.seen.append(("voices", ctx))
        return self.saved

    async def update_voices(
        self, ctx: SessionContext, change: Callable[[voice.Voices], voice.Voices]
    ) -> voice.Voices:
        self.seen.append(("update_voices", ctx))
        self.saved = change(self.saved)
        return self.saved

    async def game(self, ctx: SessionContext, number: int) -> GameRow | None:
        self.seen.append(("game", ctx))
        return game() if number == 3 else None

    async def game_voice_on(self, ctx: SessionContext, number: int) -> bool:
        return self.on

    async def set_game_voice(self, ctx: SessionContext, number: int, *, on: bool) -> bool:
        self.seen.append(("switch", ctx))
        if number == 3:
            self.on = on
        return number == 3

    async def npc_voices(self, ctx: SessionContext, campaign: int) -> dict[str, str]:
        assert campaign == 7
        return dict(self.npc)

    async def add_npc_voices(
        self, ctx: SessionContext, campaign: int, new: dict[str, str]
    ) -> dict[str, str]:
        self.npc = {**new, **self.race, **self.npc}
        return dict(self.npc)

    async def set_npc_voice(
        self,
        ctx: SessionContext,
        campaign: int,
        key: str,
        voice: str,
        *,
        replacing: str | None = None,
        picked: bool = False,
    ) -> bool:
        self.seen.append(("set_npc_voice", ctx))
        self.npc[key] = voice
        if picked:
            self.picked.add(key)
        return True

    async def npc_picked(self, ctx: SessionContext, campaign: int) -> set[str]:
        return set(self.picked)

    async def notes(self, ctx: SessionContext, campaign: int, kind: str) -> list[Any]:
        return [
            SimpleNamespace(kind="npc", body={"npc": "sela", "name": "Sela", "voice": "female"})
        ]


def app_with(
    store: Store | None, *, owner: bool = True, debug: bool = True, tts: str = "x"
) -> FastAPI:
    app = FastAPI()
    app.include_router(rpg_voice.router, prefix="/api")
    app.include_router(rpg_voice.debug_router, prefix="/api")
    if store is not None:
        app.state.rpg = store
    app.state.brain_tts_base_url = tts

    def deny() -> PrincipalInfo:
        raise HTTPException(403, "no")

    app.dependency_overrides[owner_only] = (lambda: OWNER) if owner else deny
    app.dependency_overrides[current_debug_principal] = (lambda: DEBUG) if debug else deny
    return app


ROUTES: list[tuple[str, str, dict[str, Any] | None]] = [
    ("GET", "/voices", None),
    ("PUT", "/voices", {}),
    ("GET", "/games/3/voice", None),
    ("PUT", "/games/3/voice/on", {"on": True}),
    ("GET", "/games/3/cast", None),
    ("PUT", "/games/3/cast/sela", {"voice": "qwen3-serena"}),
]


@pytest.mark.parametrize(("method", "path", "body"), ROUTES)
def test_every_route_refuses_without_the_owner_or_a_debug_token(
    method: str, path: str, body: dict[str, Any] | None
) -> None:
    client = TestClient(app_with(Store(), owner=False, debug=False))
    assert client.request(method, f"/api/rpg{path}", json=body).status_code == 403
    assert client.request(method, f"/api/debug/rpg{path}", json=body).status_code == 403


@pytest.mark.parametrize(("method", "path", "body"), ROUTES)
def test_an_unwired_box_is_a_503(method: str, path: str, body: dict[str, Any] | None) -> None:
    client = TestClient(app_with(None))
    assert client.request(method, f"/api/rpg{path}", json=body).status_code == 503


def test_the_settings_read_lists_every_character_with_their_voice() -> None:
    store = Store()
    got = TestClient(app_with(store)).get("/api/rpg/voices").json()
    assert got["gm"] == {
        "voice": "kokoro-bf_emma",
        "pitch": 0.0,
        "speed": 1.0,
        "locked": False,
        "idea": rpg_voice.VESPER_IDEA,
    }
    assert got["npc"]["female"] == list(voice.DEFAULT_POOLS["female"])
    (rin,) = got["characters"]
    assert rin["id"] == 4 and not rin["chosen"] and rin["voice"].startswith("kokoro-")
    assert {ctx.principal_kind for _, ctx in store.seen} == {"owner"}
    debug = TestClient(app_with(store)).get("/api/debug/rpg/voices")
    assert debug.status_code == 200


def test_a_settings_write_replaces_only_the_parts_it_names() -> None:
    store = Store()
    client = TestClient(app_with(store))
    got = client.put(
        "/api/rpg/voices",
        json={
            "gm": {"voice": "kokoro-af_nicole", "pitch": -1, "speed": 0.9},
            "characters": {
                "4": {"voice": "kokoro-am_adam", "narration_pitch": -2, "speaking_pitch": 1}
            },
        },
    ).json()
    assert got["gm"]["voice"] == "kokoro-af_nicole"
    assert got["characters"][0]["chosen"] and got["characters"][0]["speaking_pitch"] == 1
    got = client.put("/api/rpg/voices", json={"npc": {"male": ["kokoro-am_puck"]}}).json()
    assert got["gm"]["voice"] == "kokoro-af_nicole" and got["npc"]["male"] == ["kokoro-am_puck"]
    # null puts a character back on the voice picked for them.
    got = client.put("/api/rpg/voices", json={"characters": {"4": None}}).json()
    assert not got["characters"][0]["chosen"]
    for bad in (
        {"gm": {"voice": "nope"}},
        {"npc": {"robot": ["kokoro-am_puck"]}},
        {"npc": {"male": []}},
        {"characters": {"x": {"voice": "kokoro-am_adam"}}},
        {"characters": {"9": {"voice": "kokoro-am_adam"}}},
        {"characters": {"-4": {"voice": "kokoro-am_adam"}}},
        {"characters": {str(n): None for n in range(201)}},
        {"characters": {"4": {"voice": "kokoro-am_adam", "speaking_pitch": 40}}},
    ):
        assert client.put("/api/rpg/voices", json=bad).status_code == 422
    assert store.saved.pools["male"] == ("kokoro-am_puck",)


def test_the_script_reads_each_line_in_its_speaker_s_voice_and_keeps_npc_voices() -> None:
    store = Store()
    client = TestClient(app_with(store))
    got = client.get("/api/rpg/games/3/voice").json()
    assert got["available"] and not got["on"] and got["next"] == 2
    (gm_line, rin_line) = got["lines"]
    assert [p["who"] for p in gm_line["parts"]] == ["Vesper", "Sela"]
    sela = gm_line["parts"][1]["voice"]
    assert store.npc == {"sela": sela} and sela in voice.DEFAULT_POOLS["female"]
    assert rin_line["at"] == 1 and rin_line["parts"][0]["who"] == "Rin Okafor"
    assert client.get("/api/rpg/games/3/voice?start=1").json()["lines"][0]["at"] == 1
    tail = client.get("/api/rpg/games/3/voice?start=9").json()
    assert tail["lines"] == [] and tail["next"] == 2
    assert client.get("/api/rpg/games/4/voice").status_code == 404
    assert client.get("/api/rpg/games/3/voice?start=-1").status_code == 422
    silent = TestClient(app_with(store, tts="")).get("/api/rpg/games/3/voice").json()
    assert not silent["available"]


def test_a_read_that_lost_the_race_uses_the_voice_given_first() -> None:
    store = Store()
    store.race = {"sela": "kokoro-af_river"}
    got = TestClient(app_with(store)).get("/api/rpg/games/3/voice").json()
    assert got["lines"][0]["parts"][1]["voice"] == "kokoro-af_river"


def test_the_switch_is_set_and_a_missing_game_is_a_404() -> None:
    store = Store()
    client = TestClient(app_with(store))
    assert client.put("/api/rpg/games/3/voice/on", json={"on": True}).json() == {"on": True}
    assert store.on
    assert client.put("/api/rpg/games/4/voice/on", json={"on": True}).status_code == 404
    assert client.put("/api/rpg/games/3/voice/on", json={"on": "yes"}).status_code == 422


def test_picking_vesper_s_voice_locks_it_and_a_pitch_alone_does_not() -> None:
    store = Store()
    client = TestClient(app_with(store))
    got = client.put("/api/rpg/voices", json={"gm": {"voice": "kokoro-bf_emma", "pitch": 2}})
    assert not got.json()["gm"]["locked"]
    got = client.put("/api/rpg/voices", json={"gm": {"voice": "qwen3-ryan", "pitch": 2}})
    assert got.json()["gm"]["locked"] and store.saved.gm.locked
    got = client.put("/api/rpg/voices", json={"gm": {"voice": "qwen3-ryan", "pitch": 1}})
    assert got.json()["gm"]["locked"]
    got = client.put("/api/rpg/voices", json={"gm": {"voice": "qwen3-ryan", "locked": False}})
    assert not got.json()["gm"]["locked"]


class Maker:
    def __init__(self) -> None:
        self.asked: list[tuple[SessionContext, list[Any]]] = []

    def ready(self) -> bool:
        return True

    def making(self) -> set[str]:
        return {"npc:7:sela"}

    def want(self, ctx: SessionContext, wants: list[Any]) -> None:
        self.asked.append((ctx, wants))


def _with_maker(store: Store, maker: Maker) -> FastAPI:
    app = app_with(store)
    app.state.rpg_voice_maker = maker
    return app


def test_a_voiced_read_asks_for_voices_for_whoever_has_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(rpg_voice, "VoiceMaker", Maker)
    store, maker = Store(), Maker()
    client = TestClient(_with_maker(store, maker))
    # Voice off: nothing is made.
    client.get("/api/rpg/games/3/voice")
    assert maker.asked == []
    store.on = True
    client.get("/api/rpg/games/3/voice")
    ((ctx, wants),) = maker.asked
    assert ctx.principal_kind == "owner"
    assert [(w.kind, w.key) for w in wants] == [("gm", "gm"), ("crew", "4"), ("npc", "sela")]
    # The tail of the transcript reads nothing and asks for nothing.
    client.get("/api/rpg/games/3/voice?start=9")
    assert len(maker.asked) == 1


def test_the_cast_lists_each_npc_and_keeps_a_voice_picked_for_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(rpg_voice, "VoiceMaker", Maker)
    store = Store()
    store.npc = {"sela": "kokoro-af_bella"}
    client = TestClient(_with_maker(store, Maker()))
    got = client.get("/api/rpg/games/3/cast").json()
    assert got["can_make"] and got["making"] == ["npc:7:sela"]
    (sela,) = got["npcs"]
    assert sela["key"] == "sela" and sela["voice"] == "kokoro-af_bella" and not sela["own"]
    assert "Sela" in sela["idea"] and "a woman" in sela["idea"]
    made = "qwen3-clone-0b9c2d4e-1111-4222-8333-444455556666"
    got = client.put("/api/rpg/games/3/cast/sela", json={"voice": made}).json()
    assert got["own"] and store.npc["sela"] == made and store.picked == {"sela"}
    assert client.put("/api/rpg/games/3/cast/nobody", json={"voice": made}).status_code == 404
    assert client.put("/api/rpg/games/9/cast/sela", json={"voice": made}).status_code == 404
    assert client.put("/api/rpg/games/3/cast/sela", json={"voice": "nope"}).status_code == 422
    assert client.get("/api/rpg/games/9/cast").status_code == 404
    # Without a voice maker, the sheet says the box can't make one.
    plain = TestClient(app_with(Store())).get("/api/debug/rpg/games/3/cast").json()
    assert not plain["can_make"] and plain["making"] == []


def test_a_pool_voice_the_owner_picks_on_the_cast_is_never_made_over(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(rpg_voice, "VoiceMaker", Maker)
    store, maker = Store(), Maker()
    store.on = True
    store.saved = voice.Voices(gm=voice.GmVoice("kokoro-bf_emma", locked=True))
    client = TestClient(_with_maker(store, maker))
    pool = voice.DEFAULT_POOLS["female"][0]
    client.put("/api/rpg/games/3/cast/sela", json={"voice": pool})
    client.get("/api/rpg/games/3/voice")
    ((_, wants),) = maker.asked
    assert "npc" not in {w.kind for w in wants}


def test_a_slider_moved_on_a_stale_sheet_keeps_the_voice_stored_now() -> None:
    made = "qwen3-clone-0b9c2d4e-1111-4222-8333-444455556666"
    store = Store()
    store.saved = voice.Voices(
        gm=voice.GmVoice(made, locked=True), crew={4: voice.CrewVoice(made, 1.0, 1.0)}
    )
    client = TestClient(app_with(store))
    got = client.put(
        "/api/rpg/voices",
        json={"gm": {"pitch": -2}, "characters": {"4": {"speaking_pitch": 3}}},
    ).json()
    assert got["gm"]["voice"] == made and got["gm"]["pitch"] == -2 and got["gm"]["locked"]
    assert store.saved.crew[4] == voice.CrewVoice(made, 1.0, 3.0)


def test_each_part_speaks_with_its_voice_s_own_sound_under_its_own_pitch() -> None:
    from tests.unit.fakes import FakeSettingsStore

    store = Store()
    app = app_with(store)
    gm = voice.Voices().gm.voice
    app.state.settings_store = FakeSettingsStore(
        values={"voice_sounds": {gm: {"pitch": 11.0, "speed": 1.3, "robot": True}}}
    )
    got = TestClient(app).get("/api/rpg/games/3/voice").json()
    vesper = got["lines"][0]["parts"][0]
    assert vesper["voice"] == gm and vesper["robot"] is True and vesper["chorus"] is False
    # The game's pitch rides on the voice's own, held to the box's range.
    assert vesper["pitch"] == min(12.0, voice.Voices().gm.pitch + 11.0)
    # A voice with no sound of its own reads as the game set it.
    sela = got["lines"][0]["parts"][1]
    assert sela["robot"] is False and sela["pitch"] == 0.0


def test_a_store_that_fails_leaves_the_table_plain_and_a_low_pitch_is_held() -> None:
    from tests.unit.fakes import FakeSettingsStore

    class _Broken(FakeSettingsStore):
        async def get(self, ctx: object, key: str, default: object = None) -> object:
            raise RuntimeError("db down")

    store = Store()
    app = app_with(store)
    app.state.settings_store = _Broken()
    vesper = TestClient(app).get("/api/rpg/games/3/voice").json()["lines"][0]["parts"][0]
    assert vesper["robot"] is False and vesper["pitch"] == voice.Voices().gm.pitch
    gm = voice.Voices().gm.voice
    app.state.settings_store = FakeSettingsStore(values={"voice_sounds": {gm: {"pitch": -12.0}}})
    vesper = TestClient(app).get("/api/rpg/games/3/voice").json()["lines"][0]["parts"][0]
    assert vesper["pitch"] == max(-12.0, voice.Voices().gm.pitch - 12.0)
