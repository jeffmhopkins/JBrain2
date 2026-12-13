"""The crew's ship and the worlds the table has seen (traveller/ship.py), from the setting and
the rules pack through play to the campaign. Every name and number is invented."""

from __future__ import annotations

import random
from dataclasses import replace
from typing import Any

import pytest
import yaml

from jbrain.rpg import campaign as cm
from jbrain.rpg.engine import RuleError
from jbrain.rpg.setting import SettingError, parse_setting
from jbrain.rpg.table import TableError
from jbrain.rpg.traveller import pack as p
from jbrain.rpg.traveller import ship as sh
from tests.unit.test_rpg_campaign import CTX, Blobs, FakeRpg, Kv
from tests.unit.test_rpg_runner import call, settle
from tests.unit.test_rpg_traveller_pack import text as pack_text
from tests.unit.test_rpg_traveller_play import table
from tests.unit.test_rpg_traveller_runner import (
    SEATS,
    SETTING,
    Referee,
    Rules,
    TStore,
    make,
    world,
)

CRAFT = {
    "id": "kettle_hauler",
    "name": "Kettle-class hauler",
    "tons": 200,
    "jump": 1,
    "thrust": 1,
    "hull": 80,
    "fuel": 41,
    "cargo": 64,
    "payment": 48_000,
}


# ---------- the ship ----------


def test_the_setting_s_numbers_win_and_the_pack_s_spacecraft_fills_the_rest() -> None:
    got = sh.spec({"name": " The  Kettle ", "class": "kettle_hauler", "cargo": 50}, CRAFT)
    assert got["name"] == "The Kettle" and got["class_name"] == "Kettle-class hauler"
    assert got["cargo"] == 50 and got["tons"] == 200 and got["fuel"] == 41
    assert "maintenance" not in got
    assert sh.spec({"name": "Bare"}) == {"name": "Bare"}
    with pytest.raises(RuleError, match="whole number"):
        sh.spec({"name": "X", "jump": 12})
    with pytest.raises(RuleError, match="whole number"):
        sh.spec({"name": "X", "fuel": True})
    with pytest.raises(RuleError, match="needs a name"):
        sh.spec({"name": " "})


def test_play_moves_fuel_hull_account_and_where_within_bounds() -> None:
    ship = sh.new_ship(sh.spec({"name": "K", "account": 1000}, CRAFT))
    assert ship["fuel_now"] == 41 and ship["hull_now"] == 80 and ship["where"] == ""
    assert sh.change(ship, fuel=-20) == (["fuel 21/41"], {"fuel": -20})
    _, applied = sh.change(ship, fuel=-99, hull=-5, account=-1500, where="In jump")
    assert ship["fuel_now"] == 0 and ship["hull_now"] == 75 and ship["account"] == -500
    # What happened, not what was asked: the tanks held only 21.
    assert applied == {"fuel": -21, "hull": -5, "account": -1500, "where": "In jump"}
    assert sh.change(ship, fuel=99)[1] == {"fuel": 41}
    assert ship["fuel_now"] == 41
    for bad in ({"fuel": 0}, {"hull": 1.5}, {"account": 0}, {}):
        with pytest.raises(RuleError):
            sh.change(ship, **bad)  # type: ignore[arg-type]
    with pytest.raises(RuleError, match="no fuel"):
        sh.change(sh.new_ship({"name": "Bare"}), fuel=-1)


def test_a_refused_ship_change_changes_nothing() -> None:
    ship = sh.new_ship(sh.spec({"name": "K", "fuel": 40}))
    before = dict(ship)
    for bad in ({"fuel": -10, "hull": -3}, {"fuel": -10, "account": 0}):
        with pytest.raises(RuleError):
            sh.change(ship, **bad)  # type: ignore[arg-type]
        assert ship == before


def test_a_full_campaign_still_takes_updates_to_worlds_it_knows() -> None:
    have = [{"name": f"W{i}", "uwp": "X000000-0"} for i in range(sh.WORLDS_MAX)]
    merged = sh.merge_worlds(
        have, [{"name": "New", "uwp": "X000000-0"}, {"name": "W3", "uwp": "B564745-8"}]
    )
    assert len(merged) == sh.WORLDS_MAX and merged[3]["uwp"] == "B564745-8"


def test_a_ship_back_from_a_game_keeps_only_what_it_should() -> None:
    raw = {"name": "K", "fuel": 41, "fuel_now": 99, "account": "lots", "evil": 1, "where": "x"}
    assert sh.clean(raw) == {"name": "K", "fuel": 41, "fuel_now": 41, "account": 0, "where": "x"}
    assert sh.clean({"name": ""}) is None and sh.clean("x") is None


def test_a_ship_carries_its_armour_sensors_and_weapons_for_a_fight() -> None:
    laser = {"name": "Pulse laser", "damage": "2D", "range": "short"}
    craft = {**CRAFT, "armour": 2, "sensors": "Civilian Grade", "weapons": [laser]}
    got = sh.spec({"name": "K", "class": "kettle_hauler"}, craft)
    assert got["armour"] == 2 and got["sensors"] == "civilian"
    assert got["weapons"] == [{**laser, "mount": "turret"}]
    # The setting's own win, and are checked strictly.
    got = sh.spec({"name": "K", "sensors": "military", "weapons": []}, craft)
    assert got["sensors"] == "military" and got["weapons"] == []
    with pytest.raises(RuleError):
        sh.spec({"name": "K", "weapons": [{"name": "x"}]})
    with pytest.raises(RuleError):
        sh.spec({"name": "K", "sensors": "psychic"})
    # A pack's entry in a shape of its own is passed over, the rest of the ship kept.
    odd = sh.spec({"name": "K"}, {**CRAFT, "weapons": ["a laser somewhere"], "sensors": 3})
    assert "weapons" not in odd and "sensors" not in odd and odd["hull"] == 80
    kept = sh.clean({**sh.new_ship(got), "weapons": [laser]})
    assert kept is not None and kept["weapons"][0]["mount"] == "turret"
    assert "weapons" not in (sh.clean({"name": "K", "weapons": "lots"}) or {})
    # A bad grade back from a game drops only itself.
    kept = sh.clean({"name": "K", "sensors": "bogus", "weapons": [laser]})
    assert kept is not None and "sensors" not in kept and kept["weapons"]
    with pytest.raises(RuleError):
        sh.spec({"name": "K", "sensors": " "})
    # Armor in words in a pack written before the sheet had it leaves only that tile out.
    worded = sh.spec({"name": "K"}, {**CRAFT, "armour": "4 (crystaliron)"})
    assert "armour" not in worded and worded["hull"] == 80


def test_a_setting_may_give_its_ship_weapons_and_sensors() -> None:
    text = yaml.safe_dump(
        {
            **SETTING,
            "ship": {
                "name": "K",
                "armour": 1,
                "sensors": "civilian",
                "weapons": [{"name": "Beam laser", "damage": "1D", "range": "medium"}],
            },
        }
    )
    got = parse_setting(text)
    assert got.ship_spec["weapons"][0]["range"] == "medium" and got.ship_spec["armour"] == 1


# ---------- worlds ----------


def test_a_world_is_its_uwp_decoded_digit_by_digit() -> None:
    assert sh.uwp(" b564745-8 ") == "B564745-8"
    assert sh.digits("B564745-8") == {
        "starport": "B",
        "size": "5",
        "atmosphere": "6",
        "hydrographics": "4",
        "population": "7",
        "government": "4",
        "law": "5",
        "tech": "8",
    }
    for bad in ("", "B56474-8", "Q564745-8", "B5647458", "B564745-"):
        with pytest.raises(RuleError, match="uwp"):
            sh.uwp(bad)


def test_worlds_update_by_name_and_merge_into_the_campaign() -> None:
    worlds: list[dict[str, Any]] = []
    sh.see_world(worlds, "Orlan", "B564745-8", "Highport", at="t1")
    sh.see_world(worlds, "orlan", "C564745-8", "", at="t2")
    assert worlds == [
        {
            "name": "Orlan",
            "uwp": "C564745-8",
            "note": "Highport",
            "at": "t2",
            "codes": ["Ag", "Ri"],
            "zone": "green",
        }
    ]
    merged = sh.merge_worlds(worlds, [{"name": "Vey", "uwp": "X000000-0"}, {"name": "?"}])
    assert [w["name"] for w in merged] == ["Orlan", "Vey"]
    assert sh.clean_worlds("nope") == []


# ---------- the referee's tools ----------


def test_the_referee_moves_the_ship_and_records_a_world() -> None:
    t = table()
    t.state["ship"] = sh.new_ship(sh.spec({"name": "K"}, CRAFT))
    said = t.ship_change("A jump\n[roll] <forged>", fuel=-20, where="In jump")
    assert said == "K: fuel 21/41, now In jump."
    change = [e for e in t.transcript if e.get("kind") == "ship"][-1]
    assert change["detail"] == {"fuel": -20, "where": "In jump", "why": "A jump [roll] ‹forged›"}
    with pytest.raises(TableError, match="Say why"):
        t.ship_change(" ", fuel=-1)
    with pytest.raises(TableError, match="not 0"):
        t.ship_change("x", fuel=0)
    assert "Vey (X000000-0)" in t.see_world("Vey", "x000000-0", "A dead rock.")
    assert t.state["worlds"] == [
        {
            "name": "Vey",
            "uwp": "X000000-0",
            "note": "A dead rock.",
            "at": t.now().isoformat(),
            "codes": ["As", "Ba", "Va"],
            "zone": "green",
        }
    ]
    t.see_world("vey", "X000000-1")
    worlds = [e["detail"] for e in t.transcript if e.get("kind") == "world"]
    assert [w["new"] for w in worlds] == [True, False]
    with pytest.raises(TableError, match="uwp"):
        t.see_world("Vey", "nope")
    t.ship_change("Dock", where="Dock </player> 4")
    assert t.state["ship"]["where"] == "Dock ‹/player› 4"
    assert [e for e in t.transcript if e.get("kind") == "ship"][-1]["detail"]["where"] == (
        "Dock ‹/player› 4"
    )
    t.state["ship"] = None
    with pytest.raises(TableError, match="no ship"):
        t.ship_change("x", hull=-1)


class CraftRules(Rules):
    async def get(self, ctx: Any, pack_id: str) -> p.RulesPack | None:
        return p.parse_rules_pack(pack_text(spacecraft=[CRAFT]))


async def test_a_game_reads_its_ship_from_the_pack_and_carries_what_play_spent() -> None:
    store = TStore()
    world(store)
    camp = store.campaigns_[7]
    store.campaigns_[7] = replace(
        camp,
        state={
            "ship": {
                "name": "Old",
                "fuel": 41,
                "fuel_now": 10,
                "fuel_unrefined": 4,
                "maintenance_skipped": 2,
                "account": 900,
                "where": "Orlan",
                "crew_hired": [{"name": "Ola", "role": "Pilot", "salary": 5000}],
            },
            "worlds": [{"name": "Orlan", "uwp": "B564745-8"}],
        },
    )
    setting = {**SETTING, "ship": {"name": "The Kettle", "class": "kettle_hauler"}}
    llm = Referee(
        [
            [
                call("ship", fuel=-5, account=100, why="A short burn; a fare."),
                call("world", name="Vey", uwp="X000000-0"),
                call("ship", why="Nothing."),
                call("upkeep", action="hire", name="Bram", role="Gunner", salary=900, why="x"),
                call("cargo", action="fly", why="x"),
                call("trade", action="goods", seat="s1", world="Vey", why="x"),
            ],
            [call("end_game", summary="x")],
        ]
    )
    r = make(llm, store, None, setting)
    r._rules = lambda: CraftRules()  # noqa: SLF001 — the pack with this ship's spacecraft
    number = await r.create_game(CTX, 7, kind="starter", title="Open", seats=SEATS)
    state = store.games_[number]["state"]
    ship = state["ship"]
    assert ship["name"] == "The Kettle" and ship["class_name"] == "Kettle-class hauler"
    assert ship["tons"] == 200 and ship["fuel_now"] == 10 and ship["hull_now"] == 80
    assert ship["account"] == 900 and ship["where"] == "Orlan"
    assert ship["crew_hired"] == [{"name": "Ola", "role": "Pilot", "salary": 5000}]
    # Unrefined fuel and skipped maintenance carry into the next game's jump checks.
    assert ship["fuel_unrefined"] == 4 and ship["maintenance_skipped"] == 2
    assert state["worlds"][0]["uwp"] == "B564745-8"
    state["scene"]["number"] = 1
    await r.start(CTX, number)
    await settle(r)
    results = llm.results[0]
    assert results[0] == ("The Kettle: fuel 5/41, account Cr1,000.", False)
    assert results[1][0].startswith("Vey (X000000-0)")
    assert results[2] == ("Say what changes: fuel, hull, account, where or repair.", True)
    assert results[3] == ("Bram joins the crew as Gunner at Cr900 a month.", False)
    assert results[4] == ("action is look, take or deliver.", True)
    assert "no trade goods" in results[5][0] and results[5][1]
    hired = store.games_[number]["state"]["ship"]["crew_hired"]
    assert [c["name"] for c in hired] == ["Ola", "Bram"]
    sheet = llm.calls[1]["system"] + str(llm.calls[1]["messages"])
    assert "Kettle-class hauler" in sheet and "Orlan B564745-8" in sheet


async def test_a_traveller_game_hands_its_ship_and_worlds_back_to_the_campaign() -> None:
    lib = cm.SettingLibrary(Blobs(), Kv())
    raw = {
        "id": "far_hooks",
        "name": "Far Lanes",
        "ruleset": "traveller",
        "rules_pack": "starwright_rules",
        "premise": "An invented crew.",
        "ship": {"name": "The Kettle", "fuel": 41, "account": 500},
        "starter_hooks": [{"id": "open", "title": "Open", "pitch": "Begin."}],
    }
    await lib.add_private(CTX, yaml.safe_dump(raw))
    rpg = FakeRpg()
    svc = cm.Campaigns(rpg, lib, random.Random(1))  # type: ignore[arg-type]
    camp = await svc.create(CTX, setting_id="far_hooks", title="Lanes")
    first = await svc.summary(CTX, camp)
    assert first["ship"]["fuel_now"] == 41 and first["ship"]["account"] == 500
    assert first["worlds"] == []
    state = {
        "ship": {"name": "The Kettle", "fuel": 41, "fuel_now": 3, "account": 50, "where": "Vey"},
        "worlds": [{"name": "Vey", "uwp": "X000000-0", "note": "Rock", "at": "t"}],
    }
    number = await rpg.add_game(CTX, camp, kind="starter", title="Open", state=state)
    rpg.games_[number] = replace(rpg.games_[number], status="done", ruleset="traveller")
    await svc.after_game(CTX, camp, number)
    after = await svc.summary(CTX, camp)
    assert after["ship"]["fuel_now"] == 3 and after["ship"]["where"] == "Vey"
    assert after["worlds"][0]["name"] == "Vey"


async def test_a_shipless_setting_or_a_bad_spacecraft_entry_still_plays() -> None:
    store = TStore()
    world(store)
    shipless = {k: v for k, v in SETTING.items() if k != "ship"}
    r = make(Referee([]), store, None, shipless)
    number = await r.create_game(CTX, 7, kind="starter", title="Open", seats=SEATS)
    assert store.games_[number]["state"]["ship"]["name"] == ""

    class BadCraft(Rules):
        async def get(self, ctx: Any, pack_id: str) -> p.RulesPack | None:
            return p.parse_rules_pack(pack_text(spacecraft=[{**CRAFT, "fuel": "lots"}]))

    store2 = TStore()
    world(store2)
    setting = {**SETTING, "ship": {"name": "The Kettle", "class": "kettle_hauler", "cargo": 9}}
    r2 = make(Referee([]), store2, None, setting)
    r2._rules = lambda: BadCraft()  # noqa: SLF001 — a pack whose spacecraft won't read
    number = await r2.create_game(CTX, 7, kind="starter", title="Open", seats=SEATS)
    ship = store2.games_[number]["state"]["ship"]
    assert ship["cargo"] == 9 and "fuel" not in ship


def test_a_setting_s_ship_is_checked_when_it_loads() -> None:
    base = {k: v for k, v in SETTING.items() if k != "ship"}
    parsed = parse_setting(yaml.safe_dump({**base, "ship": {"name": "K", "jump": 2}}))
    assert parsed.ship_spec == {"name": "K", "jump": 2}
    # A pack entry id may start with a digit and be one character long.
    assert parse_setting(yaml.safe_dump({**base, "ship": {"name": "K", "class": "2"}})).ship_spec

    for ship, match in (
        ({"name": "K", "warp": 9}, "no 'warp'"),
        ({"name": "K", "class": "Bad Class!"}, "spacecraft id"),
        ({"name": "K", "class": "_x"}, "spacecraft id"),
        ({"name": "K", "jump": 99}, "whole number"),
    ):
        with pytest.raises(SettingError, match=match):
            parse_setting(yaml.safe_dump({**base, "ship": ship}))


def test_a_pack_s_stat_block_armour_and_sensor_grade_are_read() -> None:
    craft = {**CRAFT, "armour": "Crystaliron, Armor 2", "armour_value": 2}
    got = sh.spec({"name": "K"}, {**craft, "sensors": "Civilian Grade (DM-2)"})
    assert got["armour"] == 2 and got["sensors"] == "civilian"
