"""The referee's study, encounter and reaction tools through the runner: an encounter kept as
the referee's own note, a reaction in the transcript, and a study whose skill goes home with the
Traveller at the game's end. The model and stores are faked; all data is invented."""

from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Any

import yaml

from jbrain.rpg.runner import RpgRunner
from jbrain.rpg.setting import parse_setting
from jbrain.rpg.traveller import pack as p
from tests.unit.test_rpg_runner import AT, CTX, call, settle
from tests.unit.test_rpg_traveller_pack import GOOD
from tests.unit.test_rpg_traveller_pack import text as pack_text
from tests.unit.test_rpg_traveller_runner import SETTING, Books, Referee, TStore, world
from tests.unit.test_traveller_encounters import DOCK, HELPERS, JOBS, REACTION, SIGHT, VOID

PACK = pack_text(careers=[], tables=[*GOOD["tables"], DOCK, REACTION])


@dataclass
class Rules:
    async def get(self, ctx: Any, pack_id: str) -> p.RulesPack | None:
        return p.parse_rules_pack(PACK) if pack_id == "starwright_rules" else None


async def test_the_referee_rolls_an_encounter_a_reaction_and_a_study() -> None:
    store = TStore()
    world(store)
    llm = Referee(
        [
            [
                call("encounter", table="dock", why="The crew waits."),
                call("encounter", table="dock_encounters", why="The crew waits."),
                call("reaction", npc="Clerk", toward="s1", why="They ask for berths."),
                call("study", seat="s1", skill="Star Reading", weeks=8, why="Charts in jump."),
                call("study", seat="s1", weeks="a lot", why="x"),
            ],
            [call("end_game", summary="Over.")],
        ]
    )
    r = RpgRunner(
        router=llm,
        store=store,  # type: ignore[arg-type]
        settings={"far_lanes": parse_setting(yaml.safe_dump(SETTING), private=True)},
        rules=lambda: Rules(),
        books=lambda: Books(),
        now=lambda: AT,
    )
    seats = [
        {"seat": "s1", "kind": "persona", "persona": "crew", "character_id": 1},
        {"seat": "s2", "kind": "persona", "persona": "crew", "character_id": 2},
    ]
    number = await r.create_game(CTX, 7, kind="starter", title="Open", seats=seats)
    store.games_[number]["state"]["scene"]["number"] = 1
    await r.start(CTX, number)
    await settle(r)
    # The AI crew's personalities are drafted first, before the referee's turn.
    first = next(c for c in llm.calls if "referee of a Traveller" in c["system"])
    assert {"study", "encounter", "reaction"} <= {t.name for t in first["tools"]}
    results = llm.results[0]
    assert results[0][1] and "dock_encounters (Dock Encounters)" in results[0][0]
    said, failed = results[1]
    assert not failed and said.startswith("Dock Encounters (p130), D66 [")
    assert "<book>" in said and "only you know it" in said
    note = next(n for n in store.notes_ if n.kind == "note")
    assert (
        note.visibility == "gm"
        and note.body["from_pack"]
        and note.body["text"].startswith("Random encounter, Dock")
    )
    logged = [n.body for n in store.notes_ if n.kind == "roll_log"]
    assert any(b.get("roll") == "encounter" for b in logged)
    assert results[2][0].startswith("[reaction] Clerk toward Ines (s1), Reaction Table")
    assert "starts studying star reading toward level 3" in results[3][0]
    assert "[check] Ines (s1), EDU" in results[3][0]
    assert results[4] == ("Weeks of study are a whole number from 1 to 52.", True)
    transcript = store.games_[number]["transcript"]
    assert any(e.get("roll") == "reaction" for e in transcript)
    assert not any(e.get("roll") == "encounter" for e in transcript)
    home = dict(store.saved_sheets)[1]["lifepath"]
    assert home["log"][-1]["what"] in ("training", "study check")
    assert home["training"] is None or home["training"]["skill"] == "star reading"
    # The study period's end took a save point mid-game, from the seat's live sheet.
    (studied,) = [s for s in store.snaps_ if s["kind"] == "training"]
    assert studied["character"] == 1 and studied["game_id"] == number
    assert studied["label"].startswith(("Trained star reading", "Study period"))
    assert studied["sheet"]["lifepath"]["log"][-1]["what"] in ("training", "study check")


class Scripted(random.Random):
    """The table's dice, in order, then 3s for anything else the game rolls."""

    def __init__(self, *faces: int) -> None:
        super().__init__(0)
        self.faces = list(faces)

    def randint(self, a: int, b: int) -> int:
        return self.faces.pop(0) if self.faces else 3


SPACE_PACK = pack_text(careers=[], tables=[*GOOD["tables"], VOID, HELPERS, JOBS, SIGHT])


@dataclass
class SpaceRules:
    async def get(self, ctx: Any, pack_id: str) -> p.RulesPack | None:
        return p.parse_rules_pack(SPACE_PACK) if pack_id == "starwright_rules" else None


async def test_the_daily_check_first_die_dm_must_respond_distance_and_a_chained_roll() -> None:
    store = TStore()
    world(store)
    highport = [{"source": "Highport", "value": 3}]
    llm = Referee(
        [
            [
                call("encounter", table="void_encounters", why="A day out.", daily_check=True),
                call(
                    "encounter",
                    table="void_encounters",
                    why="A day in.",
                    daily_check=True,
                    dms=highport,
                    distance=True,
                    distance_dms=[{"source": "Recon 2", "value": 2}],
                ),
                call("encounter", table="Random Targets", why="A job board."),
            ],
            [call("end_game", summary="Over.")],
        ]
    )
    dice = Scripted(5, 6, 6, 2, 4, 4, 2, 3, 4, 4)
    r = RpgRunner(
        router=llm,
        store=store,  # type: ignore[arg-type]
        settings={"far_lanes": parse_setting(yaml.safe_dump(SETTING), private=True)},
        rules=lambda: SpaceRules(),
        books=lambda: Books(),
        now=lambda: AT,
        rng=lambda: dice,
    )
    seats = [
        {"seat": "s1", "kind": "persona", "persona": "crew", "character_id": 1},
        {"seat": "s2", "kind": "persona", "persona": "crew", "character_id": 2},
    ]
    number = await r.create_game(CTX, 7, kind="starter", title="Open", seats=seats)
    store.games_[number]["state"]["scene"]["number"] = 1
    await r.start(CTX, number)
    await settle(r)
    results = llm.results[0]
    assert results[0] == (
        "Daily encounter check, 1D = 5: nothing met today (only a 6 meets something, p145).",
        False,
    )
    met, failed = results[1]
    assert not failed and met.startswith("Daily check 1D = 6: met. Void Encounters (p146), D66")
    assert "[6, 2] +3 (Highport) on the first die = 92: <book>A raider closes.</book>" in met
    assert "It cannot be ignored: the crew must respond" in met
    assert "First seen at: Encounter Distance (p79), 2D [4, 4] +2 (Recon 2) = 10" in met
    chained, _ = results[2]
    assert "<book>Roll on the Random Patron table</book>; then Random Patrons (p88)" in chained
    notes = [n.body["text"] for n in store.notes_ if n.kind == "note"]
    assert len(notes) == 2 and "must respond" in notes[0] and "first seen at" in notes[0]
