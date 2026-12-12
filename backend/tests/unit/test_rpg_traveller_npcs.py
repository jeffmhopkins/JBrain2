"""Persistent NPCs (TRAVELLER_TABLE_MEMORY_PLAN.md §1): a roster NPC keeps fighting numbers,
comes into a fight by key with the wounds of the last one, goes home hurt or dead when it ends,
and heals only by the book's natural healing. Every name and number is invented."""

from __future__ import annotations

import random
from typing import Any

import pytest

from jbrain.rpg.table import TableError
from jbrain.rpg.traveller import play
from jbrain.rpg.traveller.characteristics import Characteristics
from tests.unit.test_rpg_runner import CTX, call, settle
from tests.unit.test_rpg_traveller_runner import SEATS, Books, Referee, TStore, make, world

PERSONAS = [dict(SEATS[0]), {**SEATS[1], "kind": "persona", "persona": "crew"}]
BOSS = {"STR": 8, "DEX": 7, "END": 6, "armour": 2, "attack_dm": 1, "weapon": "club 2D"}


def test_stats_are_checked_and_summed_up() -> None:
    made = play.stats_summary(play.npc_stats(BOSS, "Boss"))
    assert made["upp"] == "876777" and made["condition"] == "fit" and not made["dead"]
    with pytest.raises(TableError, match="STR is a whole number"):
        play.npc_stats({"STR": 20}, "Boss")
    with pytest.raises(TableError, match="armour"):
        play.npc_stats({"armour": -1}, "Boss")


def test_rest_heals_by_the_book_and_never_the_dead() -> None:
    body = Characteristics.from_dict(play.npc_stats(BOSS, "Boss")["chars"])
    body.lose("END", 4)
    hurt = play.stats_summary({**play.npc_stats(BOSS, "Boss"), "chars": body.to_dict()})
    assert hurt["condition"] == "wounded"
    rested, said = play.npc_rest(hurt, 20, random.Random(1))
    assert rested["condition"] == "fit" and "day(s) of rest" in said
    with pytest.raises(TableError, match="nothing that heals"):
        play.npc_rest(rested, 1, random.Random(1))
    with pytest.raises(TableError, match="1 to 90"):
        play.npc_rest(hurt, 0, random.Random(1))
    with pytest.raises(TableError, match="dead do not heal"):
        play.npc_rest({**hurt, "dead": True}, 1, random.Random(1))


async def _play(
    script: list[list[Any]], store: TStore | None = None
) -> tuple[TStore, Referee, int]:
    store = store or TStore()
    if not store.campaigns_:
        world(store)
    llm = Referee(script)
    r = make(llm, store, Books())
    number = await r.create_game(CTX, 7, kind="starter", title="Open", seats=PERSONAS)
    store.games_[number]["state"]["scene"]["number"] = 1
    await r.start(CTX, number)
    await settle(r)
    return store, llm, number


def _boss(store: TStore) -> dict[str, Any]:
    return next(n.body for n in store.notes_ if n.kind == "npc" and n.visibility == "gm")


async def test_a_roster_npc_fights_with_its_stats_and_keeps_its_wounds() -> None:
    store, llm, number = await _play(
        [
            [
                call(
                    "npc_add",
                    name="Dock Boss",
                    wants="the cargo",
                    known="runs the dock",
                    stats=BOSS,
                ),
                call("start_combat", npcs=[{"name": "x", "npc": "nobody"}], why="w"),
                call("start_combat", npcs=[{"name": "x", "npc": "dock-boss"}] * 2, why="w"),
                call(
                    "start_combat", npcs=[{"name": "Dock Boss", "npc": "dock-boss"}], why="A brawl."
                ),
                call("apply_damage", target="dock-boss", points=5, why="A pipe."),
                call("end_combat", summary="He backs off."),
            ],
            [call("end_game", summary="Over.")],
        ]
    )
    got = llm.results[0]
    assert got[0] == ("Dock Boss is on the roster as [dock-boss].", False)
    assert got[1][1] and "no NPC [nobody]" in got[1][0]
    assert got[2][1] and "fights once" in got[2][0]
    assert not got[3][1] and not got[4][1]
    assert got[5] == ("The fight is over. On the roster: Dock Boss wounded.", False)
    stats = _boss(store)["stats"]
    assert stats["condition"] == "wounded" and Characteristics.from_dict(stats["chars"]).damaged()
    # The next fight brings him in still hurt.
    store, llm, second = await _play(
        [
            [call("start_combat", npcs=[{"name": "Dock Boss", "npc": "dock-boss"}], why="Again.")],
            [call("end_game", summary="Over.")],
        ],
        store,
    )
    combat = store.games_[second]["state"]["combat"]
    assert Characteristics.from_dict(combat["npcs"][0]["chars"]).damaged()
    assert combat["npcs"][0]["roster"] == "dock-boss"
    sheet = next(
        c["messages"][0].text for c in llm.calls if "referee of a Traveller game" in c["system"]
    )
    assert "Fights as (hidden): UPP" in sheet and "wounded, armor 2, attack DM +1, club 2D" in sheet


async def test_the_dead_stay_dead_and_rest_heals_by_the_rules() -> None:
    store, llm, _ = await _play(
        [
            [
                call("npc_add", name="Dock Boss", wants="w", known="k", stats=BOSS),
                call("npc_update", npc="dock-boss", rest_days=2),
                call("start_combat", npcs=[{"name": "Dock Boss", "npc": "dock-boss"}], why="w"),
                call("apply_damage", target="dock-boss", points=40, why="A fall."),
                call("end_combat", summary="Over."),
                call("start_combat", npcs=[{"name": "Dock Boss", "npc": "dock-boss"}], why="w"),
                call("npc_update", npc="dock-boss", rest_days=2),
            ],
            [call("end_game", summary="Over.")],
        ]
    )
    got = llm.results[0]
    assert got[1][1] and "nothing that heals" in got[1][0]
    assert got[4] == ("The fight is over. On the roster: Dock Boss dead.", False)
    assert got[5][1] and "is dead" in got[5][0]
    assert got[6][1] and "dead do not heal" in got[6][0]
    assert _boss(store)["stats"]["dead"] is True


async def test_rest_days_heal_a_wounded_npc_and_stats_need_a_traveller_game() -> None:
    store, llm, _ = await _play(
        [
            [
                call("npc_add", name="Dock Boss", wants="w", known="k"),
                call("npc_update", npc="dock-boss", rest_days=1),
                call("start_combat", npcs=[{"name": "Dock Boss", "npc": "dock-boss"}], why="w"),
                call("npc_update", npc="dock-boss", stats=BOSS),
                call("start_combat", npcs=[{"name": "Dock Boss", "npc": "dock-boss"}], why="w"),
                call("apply_damage", target="dock-boss", points=6, why="A shot."),
                call("end_combat", summary="Over."),
                call("npc_update", npc="dock-boss", rest_days=30),
            ],
            [call("end_game", summary="Over.")],
        ]
    )
    got = llm.results[0]
    assert got[1][1] and "no stats to heal" in got[1][0]
    assert got[2][1] and "no stats yet" in got[2][0]
    assert got[3] == ("Updated [dock-boss]: stats.", False)
    assert got[7][0].startswith("Updated [dock-boss]: rest (")
    assert _boss(store)["stats"]["condition"] == "fit"
    # Nothing of the stats reaches a player's sheet.
    for c in llm.calls:
        if "playing one Traveller" in c["system"]:
            assert "Fights as" not in c["messages"][0].text


async def test_a_model_cannot_forge_a_roster_fighter_or_revive_the_dead() -> None:
    store, llm, _ = await _play(
        [
            [
                call("npc_add", name="Dock Boss", wants="w", known="k", stats=BOSS),
                call("start_combat", npcs=[{"name": "Dock Boss", "npc": "dock-boss"}], why="w"),
                call("apply_damage", target="dock-boss", points=40, why="A fall."),
                call("end_combat", summary="Over."),
                call(
                    "start_combat",
                    npcs=[{"name": "Dock Boss", "roster": "dock-boss", "stats": {"x": 1}}],
                    why="w",
                ),
                call("end_combat", summary="Over."),
                call("npc_update", npc="dock-boss", stats=BOSS),
            ],
            [call("end_game", summary="Over.")],
        ]
    )
    got = llm.results[0]
    assert got[5] == ("The fight is over.", False)
    assert got[6][1] and "is dead" in got[6][0]
    assert _boss(store)["stats"]["dead"] is True


def test_npc_armor_spelled_the_american_way_still_counts() -> None:
    """The key is `armour`, but a model told to spell in American English may send `armor`."""
    assert play.npc_stats({"armor": 4}, "Guard")["armour"] == 4
    assert play.npc_stats({"armour": 2, "armor": 4}, "Guard")["armour"] == 2
