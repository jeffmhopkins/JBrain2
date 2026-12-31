"""Voices made for the table (`rpg/voice_maker.py`): who needs one, what it is grown from, and
the make itself with the model, the designer and the stores faked."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

import pytest

from jbrain.db.session import SessionContext
from jbrain.rpg import voice_maker as vm
from jbrain.rpg.voice import Crew, CrewVoice, GmVoice, Line, Npc, Part, Voices, check_gm

OWNER = SessionContext(principal_id="o", principal_kind="owner")
CLONE = "0b9c2d4e-1111-4222-8333-444455556666"


def _line(*who: str) -> Line:
    return Line(at=0, parts=[Part(w, "v", 0.0, 1.0, "Hello.") for w in who])


def _wants(lines: list[Line], voices: Voices, assigned: dict[str, str]) -> list[vm.Want]:
    return vm.wants(
        lines,
        voices=voices,
        gm_name="Vesper",
        crew=[Crew("s1", "Rook", 4), Crew("s2", "Guest", None)],
        npcs=[Npc("ivo", "Ivo", "male"), Npc("sela", "Sela", "female")],
        assigned=assigned,
        stories={4: {"voice": "clipped, dry", "look": "tall, scarred"}},
        npc_bodies={"ivo": [{"known": "a dock boss", "look": "broad"}]},
        campaign=7,
    )


def test_whoever_speaks_with_no_voice_of_their_own_gets_one() -> None:
    got = _wants(
        [_line("Vesper", "Rook", "Guest", "Ivo")],
        Voices(),
        {"ivo": "kokoro-am_michael"},
    )
    assert [(w.kind, w.key) for w in got] == [("gm", "gm"), ("crew", "4"), ("npc", "ivo")]
    gm, rook, ivo = got
    assert gm.idea == vm.VESPER_IDEA
    assert "clipped, dry" in rook.idea and "tall, scarred" in rook.idea
    assert ivo.campaign == 7 and ivo.stand_in == "kokoro-am_michael"
    assert "a man" in ivo.idea and "a dock boss" in ivo.idea


def test_a_voice_the_owner_picked_or_one_already_made_is_left_alone() -> None:
    picked = Voices(
        gm=GmVoice("kokoro-af_nicole", locked=True), crew={4: CrewVoice("kokoro-am_adam")}
    )
    made = f"qwen3-clone-{CLONE}"
    # Ivo has his own voice, Sela is on one the owner picked off the pools, and nobody else spoke.
    assert (
        _wants(
            [_line("Vesper", "Rook", "Ivo", "Sela")], picked, {"ivo": made, "sela": "qwen3-serena"}
        )
        == []
    )
    unlocked = Voices(gm=GmVoice(made))
    assert _wants([_line("Vesper")], unlocked, {}) == []
    # An NPC the owner put on a pool voice keeps it.
    on_pool = {"ivo": "kokoro-am_michael"}
    assert (
        vm.wants(
            [_line("Ivo")],
            voices=Voices(gm=GmVoice(made)),
            gm_name="Vesper",
            crew=[],
            npcs=[Npc("ivo", "Ivo", "male")],
            assigned=on_pool,
            stories={},
            npc_bodies={},
            campaign=7,
            picked={"ivo"},
        )
        == []
    )
    # Silent speakers are not asked for.
    assert _wants([_line("Rook")], Voices(), {"ivo": "kokoro-am_michael"})[0].kind == "crew"


def test_a_saved_vesper_is_locked_unless_she_is_still_the_default() -> None:
    assert not check_gm({"voice": "kokoro-bf_emma"}).locked
    assert check_gm({"voice": "kokoro-af_nicole"}).locked
    assert not check_gm({"voice": "kokoro-af_nicole", "locked": False}).locked
    assert Voices(gm=GmVoice("kokoro-af_nicole", locked=True)).to_dict()["gm"]["locked"] is True


@dataclass
class _Clone:
    id: str


class _Clones:
    def __init__(self) -> None:
        self.added: list[tuple[str, str, bytes, float]] = []
        self.deleted: list[str] = []
        self.extra: list[Any] = []

    async def add(
        self, ctx: Any, name: str, transcript: str, audio: bytes, seconds: float
    ) -> _Clone:
        self.added.append((name, transcript, audio, seconds))
        return _Clone(CLONE)

    async def list(self, ctx: Any) -> list[Any]:
        return [SimpleNamespace(name=a[0]) for a in self.added] + self.extra

    async def delete(self, ctx: Any, clone_id: str) -> bool:
        self.deleted.append(clone_id)
        return True


class _Rpg:
    def __init__(self, voices: Voices, npc_ok: bool = True) -> None:
        self.voices = voices
        self.npc_ok = npc_ok
        self.npc: list[tuple[int, str, str, str | None]] = []

    async def update_voices(self, ctx: Any, change: Any) -> Voices:
        self.voices = change(self.voices)
        return self.voices

    async def set_npc_voice(
        self, ctx: Any, campaign: int, key: str, voice: str, *, replacing: str | None = None
    ) -> bool:
        self.npc.append((campaign, key, voice, replacing))
        return self.npc_ok


def _maker(
    monkeypatch: pytest.MonkeyPatch, rpg: _Rpg, clones: _Clones, *, description: str = "Low, warm."
) -> vm.VoiceMaker:
    async def describe(llm: Any, idea: str) -> str:
        return description

    async def design(base: str, words: str) -> tuple[bytes, float]:
        assert base == "http://tts" and words == description
        return b"RIFF", 12.5

    monkeypatch.setattr(vm.voice_describe, "describe", describe)
    monkeypatch.setattr(vm.vc, "design_sample", design)
    return vm.VoiceMaker(
        llm=Any,  # type: ignore[arg-type]
        clones=clones,  # type: ignore[arg-type]
        rpg=rpg,  # type: ignore[arg-type]
        tts_base="http://tts/",
        ready=lambda: True,
    )


async def _drain(maker: vm.VoiceMaker) -> None:
    for _ in range(100):
        if not maker.making():
            return
        await asyncio.sleep(0)
    raise AssertionError("the maker never finished")


async def test_a_made_voice_is_kept_and_given(monkeypatch: pytest.MonkeyPatch) -> None:
    rpg, clones = _Rpg(Voices()), _Clones()
    maker = _maker(monkeypatch, rpg, clones)
    maker.want(
        OWNER,
        [
            vm.Want("gm", "gm", "Vesper", vm.VESPER_IDEA),
            vm.Want("crew", "4", "Rook", "idea"),
            vm.Want("npc", "ivo", "Ivo", "idea", campaign=7, stand_in="kokoro-am_puck"),
        ],
    )
    # Asked again while being made: not made twice.
    maker.want(OWNER, [vm.Want("gm", "gm", "Vesper", vm.VESPER_IDEA)])
    await _drain(maker)
    voice = f"qwen3-clone-{CLONE}"
    assert [a[0] for a in clones.added] == ["Vesper (RPG)", "Rook (RPG)", "Ivo (RPG)"]
    assert clones.added[0][1] == vm.vc.DESIGN_SCRIPT
    assert rpg.voices.gm.voice == voice and rpg.voices.gm.locked
    assert rpg.voices.crew[4] == CrewVoice(voice)
    assert rpg.npc == [(7, "ivo", voice, "kokoro-am_puck")]
    assert clones.deleted == []


async def test_a_voice_the_owner_picked_meanwhile_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    rpg = _Rpg(
        Voices(gm=GmVoice("kokoro-af_nicole", locked=True), crew={4: CrewVoice("x")}), npc_ok=False
    )
    clones = _Clones()
    maker = _maker(monkeypatch, rpg, clones)
    maker.want(
        OWNER,
        [
            vm.Want("gm", "gm", "Vesper", "idea"),
            vm.Want("crew", "4", "Rook", "idea"),
            vm.Want("npc", "ivo", "Ivo", "idea", campaign=7, stand_in="kokoro-am_puck"),
        ],
    )
    await _drain(maker)
    assert rpg.voices.gm.voice == "kokoro-af_nicole" and rpg.voices.crew[4] == CrewVoice("x")
    # Each voice made too late is taken back out of the owner's list.
    assert clones.deleted == [CLONE, CLONE, CLONE]


async def test_a_voice_that_cannot_be_made_is_not_tried_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rpg, clones = _Rpg(Voices()), _Clones()
    maker = _maker(monkeypatch, rpg, clones, description="")
    want = vm.Want("gm", "gm", "Vesper", "idea")
    maker.want(OWNER, [want])
    await _drain(maker)
    maker.want(OWNER, [want])
    assert not maker.making() and clones.added == []


def test_nothing_is_asked_without_the_designer() -> None:
    maker = vm.VoiceMaker(
        llm=Any,  # type: ignore[arg-type]
        clones=_Clones(),  # type: ignore[arg-type]
        rpg=_Rpg(Voices()),  # type: ignore[arg-type]
        tts_base="http://tts",
        ready=lambda: False,
    )
    maker.want(OWNER, [vm.Want("gm", "gm", "Vesper", "idea")])
    assert not maker.making() and not maker.ready()


async def test_the_puppets_hold_is_waited_for_and_let_go(monkeypatch: pytest.MonkeyPatch) -> None:
    rpg, clones = _Rpg(Voices()), _Clones()
    maker = _maker(monkeypatch, rpg, clones)
    monkeypatch.setattr(vm, "_HOLD_POLL_S", 0.0)
    assert vm.puppet_gen.claim()
    maker.want(OWNER, [vm.Want("gm", "gm", "Vesper", "idea")])
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert clones.added == []
    vm.puppet_gen.release()
    await _drain(maker)
    assert len(clones.added) == 1 and vm.puppet_gen.claim()
    vm.puppet_gen.release()


async def test_a_made_voice_that_could_not_be_given_is_taken_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Broken(_Rpg):
        async def update_voices(self, ctx: Any, change: Any) -> Voices:
            raise RuntimeError("db down")

    rpg, clones = Broken(Voices()), _Clones()
    maker = _maker(monkeypatch, rpg, clones)
    maker.want(OWNER, [vm.Want("gm", "gm", "Vesper", "idea")])
    await _drain(maker)
    assert clones.deleted == [CLONE]


async def test_past_the_cap_no_more_voices_are_made(monkeypatch: pytest.MonkeyPatch) -> None:
    rpg, clones = _Rpg(Voices()), _Clones()
    clones.extra = [SimpleNamespace(name=f"NPC {i} (RPG)") for i in range(vm.MADE_MAX)]
    clones.extra.append(SimpleNamespace(name="Me"))
    maker = _maker(monkeypatch, rpg, clones)
    maker.want(OWNER, [vm.Want("gm", "gm", "Vesper", "idea")])
    await _drain(maker)
    assert clones.added == [] and rpg.voices.gm == GmVoice()
