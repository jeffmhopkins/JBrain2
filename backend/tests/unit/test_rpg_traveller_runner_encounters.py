"""The referee's study, encounter and reaction tools through the runner: an encounter kept as
the referee's own note, a reaction in the transcript, and a study whose skill goes home with the
Traveller at the game's end. The model and stores are faked; all data is invented."""

from __future__ import annotations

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
from tests.unit.test_traveller_encounters import DOCK, REACTION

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
    tools = [t.name for t in llm.calls[0]["tools"]]
    assert {"study", "encounter", "reaction"} <= set(tools)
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
