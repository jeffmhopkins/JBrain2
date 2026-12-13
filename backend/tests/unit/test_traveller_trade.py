"""The ship as a business: trade codes from a UWP, the pack's fares and traffic tables, the hold,
speculative trade and the monthly bill, and the referee's `cargo`, `trade` and `upkeep` tools.

Every number in the pack below is invented: the book's own live only in the owner's private
pack (plan §1)."""

from __future__ import annotations

import copy
import random
from typing import Any

import pytest

from jbrain.rpg.engine import RuleError
from jbrain.rpg.table import TableError
from jbrain.rpg.traveller import business, trade
from jbrain.rpg.traveller import pack as p
from jbrain.rpg.traveller import referee as ref
from jbrain.rpg.traveller import ship as ship_rules
from jbrain.rpg.traveller.checks import DM
from jbrain.rpg.traveller.play import TravellerTable
from tests.unit.test_rpg_traveller_pack import GOOD
from tests.unit.test_rpg_traveller_pack import text as pack_text
from tests.unit.test_rpg_traveller_play import table as base_table

BUSINESS: dict[str, Any] = {
    "skills": [
        *GOOD["skills"],
        {"id": "broker", "name": "Broker", "summary": "Deals.", "pages": "42"},
        {"id": "carouse", "name": "Carouse", "summary": "Parties.", "pages": "42"},
        {"id": "steward", "name": "Steward", "summary": "Service.", "pages": "43"},
        {"id": "streetwise", "name": "Streetwise", "summary": "Streets.", "pages": "44"},
    ],
    "tables": [
        *GOOD["tables"],
        {
            "id": "passenger_traffic",
            "name": "Passenger Traffic",
            "pages": "90",
            "dice": "2D",
            "rows": [
                {"roll": "3-", "text": "None.", "passengers": "0"},
                {"roll": "4-9", "text": "Some.", "passengers": "1D"},
                {"roll": "10+", "text": "Many.", "passengers": "3D"},
            ],
        },
        {
            "id": "freight_traffic",
            "name": "Freight Traffic",
            "pages": "91",
            "dice": "2D",
            "rows": [
                {"roll": "3-", "text": "None.", "lots": "0"},
                {"roll": "4+", "text": "Some.", "lots": "1D"},
            ],
        },
        {
            "id": "modified_price",
            "name": "Modified Price",
            "pages": "92",
            "dice": "3D",
            "rows": [
                {"roll": "5-", "text": "Dear.", "purchase_pct": 200, "sale_pct": 50},
                {"roll": "6-12", "text": "Fair.", "purchase_pct": 100, "sale_pct": 100},
                {"roll": "13+", "text": "Cheap.", "purchase_pct": 50, "sale_pct": 200},
            ],
        },
    ],
    # Worded as an extraction words them, and one row typed, as the engine reads both.
    "reference_tables": [
        {
            "id": "passage_and_freight_costs",
            "name": "Passage",
            "rows": [
                {
                    "parsecs": 1,
                    "high_cr": 7300,
                    "middle_cr": 4100,
                    "basic_cr": 1700,
                    "low_cr": 450,
                    "freight_per_ton_cr": 650,
                },
                {
                    "parsecs": 2,
                    "high_cr": 11900,
                    "middle_cr": 6300,
                    "basic_cr": 2600,
                    "low_cr": 750,
                    "freight_per_ton_cr": 1150,
                },
            ],
        },
        {
            "id": "passenger_traffic_dms",
            "name": "Passenger DMs",
            "rows": [
                {"text": "Effect of the search check", "dm": "+Effect"},
                {"text": "Chief Steward", "dm": "+highest Steward skill on ship"},
                {"text": "Rolling for High passengers", "dm": -3},
                {"text": "World Population 7 or more", "dm": 2},
                {"text": "World Population 2-6", "dm": 1},
                {"text": "Starport A", "dm": 3},
                {"text": "Amber Zone", "dm": 2},
                {"text": "Something the engine can't read", "dm": 9},
            ],
        },
        {
            "id": "freight_traffic_dms",
            "name": "Freight DMs",
            "rows": [
                {"text": "Rolling for Major cargo", "dm": -3},
                {"text": "Starport A", "dm": 3},
                {"text": "Tech Level 10 or more", "dm": 1},
                {"text": "Tech Level 6 or less", "dm": -2},
                {"id": "small_lots", "applies": ["incidental"], "dm": 3},
            ],
        },
        {
            "id": "freight_lot_sizes",
            "name": "Lots",
            "rows": [
                {"roll": "major", "tons": "1Dx7"},
                {"roll": "minor", "tons": "1Dx3"},
                {"roll": "incidental", "tons": "1D+1"},
            ],
        },
        {
            "id": "mail",
            "name": "Mail",
            "target": "9+",
            "containers": "1D",
            "tons_per_container": 4,
            "pay_per_container_cr": 17000,
            "rows": [
                {"text": "Freight Traffic DM +3 or more", "dm": 1},
                {"text": "Freight Traffic DM -8 to -4", "dm": -1},
                {"text": "Travellers' ship is armed", "dm": 3},
                {"text": "Travellers' highest Social Standing DM", "dm": "+SOC DM"},
                {"text": "Travellers' highest Naval or Scout rank", "dm": "+rank"},
                {"text": "World is TL 4 or less", "dm": -3},
            ],
        },
        {
            "id": "running_cost_summary",
            "name": "Running",
            "rows": [
                {"text": "Mortgage", "monthly_cost": "Varies on ship"},
                {
                    "text": "Life Support",
                    "monthly_cost": "Cr500 per stateroom, Cr1500 for double"
                    " occupancy, Cr150 per low berth, Cr900 per person",
                },
                {"text": "Salary: Steward", "monthly_cost": "Cr1800"},
                {"text": "Salary: Pilot", "monthly_cost": "Cr5,300"},
            ],
        },
    ],
    "trade": [
        {
            "id": "tools",
            "name": "Common Tools",
            "roll": "11",
            "availability": ["All"],
            "tons": "2Dx10",
            "base_price_cr": 1150,
            "purchase_dm": {"In": 2},
            "sale_dm": {"Ag": 3},
        },
        {
            "id": "grain",
            "name": "Grain",
            "roll": "21",
            "availability": ["Ag"],
            "tons": "1Dx7",
            "base_price_cr": 430,
            "purchase_dm": {"Ag": 3},
            "sale_dm": {"In": 2},
        },
        {
            "id": "contraband",
            "name": "Contraband",
            "roll": "61",
            "availability": ["Ag"],
            "tons": "1D",
            "base_price_cr": 8800,
            "illegal": True,
        },
        {"id": "curios", "name": "Curios", "roll": "66", "availability": [], "tons": "1D"},
    ],
}

# An agricultural backwater and a crowded industrial port.
FARM = {"name": "Haybale", "uwp": "C566655-6", "note": "", "at": ""}
PORT = {"name": "Forge", "uwp": "A4729A9-C", "note": "", "at": ""}


def rules() -> p.RulesPack:
    return p.parse_rules_pack(pack_text(**BUSINESS))


def table(seed: int = 5, **ship: Any) -> TravellerTable:
    t = base_table(s1="persona", s2="persona", seed=seed)
    t.rules = rules()
    t.state["ship"] = ship_rules.new_ship(
        {"name": "Kettle", "cargo": 100, "payment": 30000, "maintenance": 2000, **ship}
    )
    t.state["ship"]["account"] = 200_000
    t.see_world("Haybale", FARM["uwp"])
    t.see_world("Forge", PORT["uwp"])
    for s in t.crew():
        s["sheet"]["lifepath"]["skills"] = {"base": {"broker": 1, "steward": 2}, "specialities": {}}
    return t


def check(t: TravellerTable, seat: str = "s1", skill: str = "Broker", *, dm: int = 8) -> None:
    """An Average search check sure to succeed (a fixed DM), in a scene."""
    if not t.state["scene"].get("number"):
        t.frame_scene("The port", "Looking for work.")
    t.call_for_check(
        seat, skill, "INT", "Average", "search", dms=[{"source": "contacts", "value": dm}]
    )


# ---------- the rules ----------


def test_trade_codes_follow_the_uwp() -> None:
    assert trade.trade_codes(FARM["uwp"]) == ["Ag", "Ni", "Ri"]
    assert trade.trade_codes(PORT["uwp"]) == ["Hi", "Ht", "In"]
    assert "As" in trade.trade_codes("X000000-0") and "Va" in trade.trade_codes("X000000-0")
    assert trade.trade_codes("B8A9300-8")[:1] == ["Fl"]
    # p228: Industrial is Atmosphere 0-2, 4, 7 or 9 only; an exotic or corrosive world is not.
    assert "In" in trade.trade_codes("A8999A9-C")
    for atm in "ABC":
        assert "In" not in trade.trade_codes(f"A8{atm}9A99-C")
    assert trade.clean_codes("ag  Ni xx1 Ag") == ["Ag", "Ni", "Xx"]
    with pytest.raises(RuleError):
        trade.uwp_values("nonsense")
    with pytest.raises(RuleError, match="zone"):
        trade.zone_of("purple")


def test_fares_come_from_the_pack_and_refuse_what_it_lacks() -> None:
    assert trade.fares(rules(), 2)["high"] == 11900
    with pytest.raises(RuleError, match="no row for 3"):
        trade.fares(rules(), 3)
    with pytest.raises(RuleError, match="1 to 6"):
        trade.fares(rules(), 9)
    with pytest.raises(RuleError, match="no passage_and_freight_costs"):
        trade.fares(p.parse_rules_pack(pack_text()), 1)
    with pytest.raises(RuleError, match="no trade goods"):
        trade.goods(p.parse_rules_pack(pack_text()))


def test_traffic_dms_read_the_packs_words_and_typed_rows() -> None:
    port, farm = trade.World.of(PORT), trade.World.of({**FARM, "zone": "amber"})
    got = trade.traffic_dms(rules(), "high", port, skill_levels={"steward": 2})
    assert {(x.source, x.value) for x in got} == {
        ("Chief Steward", 2),
        ("Rolling for High passengers", -3),
        ("World Population 7 or more", 2),
        ("Starport A", 3),
    }
    low = {(x.source, x.value) for x in trade.traffic_dms(rules(), "low", farm)}
    assert low == {("World Population 2-6", 1), ("Amber Zone", 2)}
    assert trade.traffic_dms(rules(), "minor", farm) == [DM("Tech Level 6 or less", -2)]
    assert trade.traffic_dms(rules(), "incidental", port) == [
        DM("Starport A", 3),
        DM("Tech Level 10 or more", 1),
        DM("small_lots", 3),
    ]
    major = {x.source for x in trade.traffic_dms(rules(), "major", port)}
    assert major == {"Rolling for Major cargo", "Starport A", "Tech Level 10 or more"}
    mail = trade.traffic_dms(rules(), "mail", farm, freight_dm=5, armed=True, soc_dm=2)
    assert {(x.source, x.value) for x in mail} == {
        ("Freight Traffic DM +3 or more", 1),
        ("Travellers' ship is armed", 3),
        ("Travellers' highest Social Standing DM", 2),
    }
    assert trade.traffic_dms(rules(), "mail", farm, freight_dm=-6) == [
        DM("Freight Traffic DM -8 to -4", -1)
    ]


def test_running_costs_read_the_packs_words() -> None:
    rates, salaries = trade.running(rules())
    assert rates == {"stateroom": 500, "low_berth": 150, "person": 900}
    assert salaries == {"steward": 1800, "pilot": 5300}
    assert trade.salary(rules(), " Pilot ") == 5300


def test_traffic_offers_whole_lots_at_the_packs_rates() -> None:
    offers, said = trade.find_traffic(
        rules(),
        trade.World.of(PORT),
        trade.World.of(FARM),
        1,
        DM("Broker check", 4),
        random.Random(1),
        armed=True,
    )
    assert any(line.startswith("high passengers") for line in said)
    for o in offers:
        assert o["to"] == "Haybale"
        if o["kind"] in trade.PASSAGES:
            assert o["fare"] == trade.fares(rules(), 1)[o["kind"]] and o["count"] > 0
        elif o["kind"] == "mail":
            assert o["tons"] == 4 * o["containers"] and o["pay"] == 17000 * o["containers"]
        else:
            assert o["pay"] == o["tons"] * 650
    assert len({o["id"] for o in offers}) == len(offers)


def test_goods_and_prices_follow_trade_codes() -> None:
    farm, port = trade.World.of(FARM), trade.World.of(PORT)
    assert [g.id for g in trade.available(rules(), farm)] == ["tools", "grain"]
    assert [g.id for g in trade.available(rules(), port)] == ["tools"]
    grain = trade.good(rules(), "grain")
    assert grain is not None
    # Buying grain on an Ag world: +3 purchase DM, a high roll, half price.
    per_ton, words = trade.price(
        rules(), grain, farm, DM("Broker", 6), random.Random(2), selling=False
    )
    assert per_ton in (215, 430) and "Ag purchase +3" in words
    # Selling it to an industrial world: +2 sale DM.
    per_ton, words = trade.price(
        rules(), grain, port, DM("Broker", 6), random.Random(2), selling=True
    )
    assert per_ton in (430, 860) and "In sale +2" in words


def test_a_good_s_codes_read_as_the_book_names_them() -> None:
    """p212-213 write a good's codes as names: High Tech is Ht, not Hi (High Population)."""
    assert [trade.code_of(x) for x in ("High Tech", "High-Tech", "High Pop", "Low Tech")] == [
        "Ht",
        "Ht",
        "Hi",
        "Lt",
    ]
    assert trade.code_of("Non-Industrial") == "Ni" and trade.code_of("Ice-Capped +1") == "Ic"
    assert trade.code_of("Ni") == "Ni" and trade.code_of("In") == "In"
    pack = copy.deepcopy(BUSINESS)
    pack["trade"] = [
        {
            "id": "gizmos",
            "name": "Gizmos",
            "roll": "21",
            "availability": ["Industrial", "High Tech"],
            "tons": "1D",
            "base_price_cr": 1000,
            "purchase_dm": {"High Tech": 2},
            "sale_dm": {"Non-Industrial": 3, "Low Tech": 1},
        }
    ]
    loaded = p.parse_rules_pack(pack_text(**pack))
    gizmos = trade.good(loaded, "gizmos")
    assert gizmos is not None
    assert gizmos.availability == ("In", "Ht")
    assert gizmos.purchase == {"Ht": 2} and gizmos.sale == {"Ni": 3, "Lt": 1}
    crowded = trade.World("Crowd", "A867977-7", ("Hi",))
    assert gizmos not in trade.available(loaded, crowded)


def test_a_saved_ship_keeps_its_business_within_bounds() -> None:
    raw = {
        "name": "Kettle",
        "cargo": 50,
        "hold": [
            {
                "id": "c1",
                "kind": "goods",
                "good": "grain",
                "name": "Grain",
                "tons": 10,
                "cost": 5000,
            },
            {"id": "c2", "kind": "major", "name": "<Freight>", "tons": 20, "to": "Forge", "pay": 1},
            {"kind": "bogus", "tons": 5},
            {"id": "c3", "kind": "goods", "tons": 0},
        ],
        "passengers": [{"id": "c4", "kind": "high", "count": 2, "to": "Forge", "fare": 7300}, "x"],
        "crew_hired": [{"name": "Ola", "role": "Steward", "salary": 2000}, {"role": "nameless"}],
        "last_month": {"payment": 30000, "bad": -5},
    }
    got = ship_rules.clean(raw)
    assert got is not None
    assert [lot["id"] for lot in got["hold"]] == ["c1", "c2"]
    assert got["hold"][1]["name"] == "‹Freight›"
    assert got["passengers"][0]["count"] == 2 and len(got["passengers"]) == 1
    assert got["crew_hired"] == [{"name": "Ola", "role": "Steward", "salary": 2000}]
    assert got["last_month"] == {"payment": 30000}


def test_a_world_carries_codes_and_zone_through_the_campaign() -> None:
    worlds: list[dict[str, Any]] = []
    made = ship_rules.see_world(worlds, "Rook", "B564745-8", "", at="t", zone="amber")
    assert made["codes"] == ["Ag", "Ri"] and made["zone"] == "amber"
    ship_rules.see_world(worlds, "Rook", "B564745-8", "", at="u", codes="Ag Ni Ri")
    assert worlds[0]["codes"] == ["Ag", "Ni", "Ri"] and worlds[0]["zone"] == "amber"
    merged = ship_rules.merge_worlds(worlds, [{**worlds[0], "zone": "red"}])
    assert merged[0]["zone"] == "red" and merged[0]["codes"] == ["Ag", "Ni", "Ri"]


# ---------- at the table ----------


def test_cargo_look_needs_a_check_and_uses_it_once() -> None:
    t = table()
    look = {"action": "look", "seat": "s1", "world": "Forge", "to": "Haybale", "parsecs": 1}
    with pytest.raises(TableError, match="call_for_check"):
        business.cargo(t, {**look, "why": "work"})
    check(t)
    got = business.cargo(t, {**look, "why": "work"})
    assert "On offer:" in got and "Broker check Effect" in got
    with pytest.raises(TableError, match="this week"):
        business.cargo(t, {**look, "why": "again"})
    t.pass_time(8, "days", "wait")
    with pytest.raises(TableError, match="call_for_check"):
        business.cargo(t, {**look, "why": "again"})
    with pytest.raises(TableError, match="not on the world card"):
        business.cargo(t, {**look, "to": "Nowhere", "why": "x"})


def _offers(t: TravellerTable) -> list[dict[str, Any]]:
    return t.state["market"]["offers"]


def _found() -> TravellerTable:
    """A table whose search turned something up (a seed with no traffic is tried past)."""
    for seed in range(20):
        t = table(seed=seed, cargo=10_000)
        check(t)
        business.cargo(
            t,
            {
                "action": "look",
                "seat": "s1",
                "world": "Forge",
                "to": "Haybale",
                "parsecs": 1,
                "why": "w",
            },
        )
        if _offers(t):
            return t
    raise AssertionError("no seed found traffic")


def test_take_and_deliver_pay_the_ships_account() -> None:
    t = _found()
    offers = _offers(t)
    assert offers and all(o["id"].startswith("o") for o in offers)
    due = sum(o.get("fare", 0) * o.get("count", 0) + o.get("pay", 0) for o in offers)
    got = business.cargo(
        t, {"action": "take", "world": "Forge", "offers": [o["id"] for o in offers], "why": "load"}
    )
    assert got.startswith("Aboard:") and _offers(t) == []
    with pytest.raises(TableError, match="no offer"):
        business.cargo(t, {"action": "take", "world": "Forge", "offers": ["o1"], "why": "again"})
    before = t.state["ship"]["account"]
    got = business.cargo(t, {"action": "deliver", "world": "Haybale", "why": "arrive"})
    assert t.state["ship"]["account"] == before + due
    assert t.state["ship"]["hold"] == [] and t.state["ship"]["passengers"] == []
    with pytest.raises(TableError, match="Nothing aboard"):
        business.cargo(t, {"action": "deliver", "world": "Haybale", "why": "again"})
    assert t.transcript[-1]["kind"] == "cargo"


def test_a_lot_too_big_for_the_hold_loads_nothing() -> None:
    t = table(cargo=3)
    market = business._market(t)
    market.update(
        world="Forge",
        offers=[
            {
                "id": "o1",
                "kind": "incidental",
                "tons": 2,
                "to": "Haybale",
                "pay": 10,
                "at": "Forge",
            },
            {
                "id": "o2",
                "kind": "incidental",
                "tons": 2,
                "to": "Haybale",
                "pay": 10,
                "at": "Forge",
            },
        ],
    )
    with pytest.raises(TableError, match="room for 1 t"):
        business.cargo(
            t, {"action": "take", "world": "Forge", "offers": ["o1", "o2"], "why": "load"}
        )
    assert t.state["ship"]["hold"] == [] and len(_offers(t)) == 2
    with pytest.raises(TableError, match="trade buy"):
        market["offers"].append({"id": "o3", "kind": "goods", "tons": 1, "price": 1, "at": "Forge"})
        business.cargo(t, {"action": "take", "world": "Forge", "offers": ["o3"], "why": "x"})


def test_low_passengers_need_free_low_berths() -> None:
    t = table(low_berths=1)
    business._market(t).update(
        world="Forge",
        offers=[{"id": "o1", "kind": "low", "count": 2, "to": "Haybale", "fare": 5, "at": "Forge"}],
    )
    with pytest.raises(TableError, match="1 low berth"):
        business.cargo(t, {"action": "take", "world": "Forge", "offers": ["o1"], "why": "x"})


def test_buy_quote_and_sell_goods_through_the_account() -> None:
    t = table()
    check(t)
    got = business.speculate(t, {"action": "goods", "seat": "s1", "world": "Haybale", "why": "buy"})
    assert "Ag" in got and "Grain" in got
    grain = next(o for o in _offers(t) if o.get("good") == "grain")
    with pytest.raises(TableError, match="tons is"):
        business.speculate(
            t, {"action": "buy", "world": "Haybale", "offer": grain["id"], "tons": 0, "why": "x"}
        )
    before = t.state["ship"]["account"]
    business.speculate(
        t, {"action": "buy", "world": "Haybale", "offer": grain["id"], "tons": 5, "why": "grain"}
    )
    lot = t.state["ship"]["hold"][0]
    assert lot["tons"] == 5 and t.state["ship"]["account"] == before - lot["cost"]
    with pytest.raises(TableError, match="another world"):
        business.speculate(
            t, {"action": "quote", "seat": "s1", "world": "Haybale", "lot": lot["id"], "why": "x"}
        )
    with pytest.raises(TableError, match="quote"):
        business.speculate(t, {"action": "sell", "world": "Forge", "lot": lot["id"], "why": "x"})
    check(t, "s2")
    got = business.speculate(
        t, {"action": "quote", "seat": "s2", "world": "Forge", "lot": lot["id"], "why": "sell"}
    )
    assert "A buyer at Forge (search:" in got
    price = t.state["market"]["quotes"][f"forge|{lot['good']}"]["price"]
    mid = t.state["ship"]["account"]
    business.speculate(
        t, {"action": "sell", "world": "Forge", "lot": lot["id"], "tons": 2, "why": "some"}
    )
    assert t.state["ship"]["account"] == mid + 2 * price and lot["tons"] == 3
    business.speculate(t, {"action": "sell", "world": "Forge", "lot": lot["id"], "why": "rest"})
    assert t.state["ship"]["hold"] == [] and t.state["ship"]["account"] == mid + 5 * price


def test_buying_refuses_more_than_the_account_holds() -> None:
    t = table()
    t.state["ship"]["account"] = 10
    check(t)
    business.speculate(t, {"action": "goods", "seat": "s1", "world": "Haybale", "why": "look"})
    with pytest.raises(TableError, match="account holds Cr10"):
        business.speculate(
            t, {"action": "buy", "world": "Haybale", "offer": _offers(t)[0]["id"], "why": "x"}
        )
    assert t.state["ship"]["hold"] == []


def test_upkeep_pays_the_month_and_hires_crew() -> None:
    t = table(staterooms=4)
    with pytest.raises(TableError, match="no salary"):
        business.upkeep(t, {"action": "hire", "name": "Ola", "role": "Juggler", "why": "x"})
    business.upkeep(t, {"action": "hire", "name": "Ola", "role": "steward", "why": "hire"})
    with pytest.raises(TableError, match="already"):
        business.upkeep(t, {"action": "hire", "name": "ola", "role": "Pilot", "why": "x"})
    business.upkeep(
        t, {"action": "hire", "name": "Bram", "role": "Gunner", "salary": 1500, "why": "hire"}
    )
    t.state["ship"]["passengers"] = [
        {"id": "c1", "kind": "middle", "count": 2, "to": "Forge", "fare": 1},
        {"id": "c2", "kind": "low", "count": 3, "to": "Forge", "fare": 1},
    ]
    got = business.upkeep(t, {"action": "month", "why": "month's end"})
    # Two Travellers, two hired, two middle passengers at 900; three low at 150; 4 rooms at 500.
    bill = t.state["ship"]["last_month"]
    assert bill == {
        "payment": 30000,
        "maintenance": 2000,
        "life support": 6 * 900 + 3 * 150 + 4 * 500,
        "crew salaries": 3300,
        "total": 30000 + 2000 + 7850 + 3300,
    }
    assert t.state["ship"]["account"] == 200_000 - bill["total"] and "Cr43,150" in got
    business.upkeep(t, {"action": "dismiss", "name": "OLA", "why": "gone"})
    assert [c["name"] for c in t.state["ship"]["crew_hired"]] == ["Bram"]
    with pytest.raises(TableError, match="No hired"):
        business.upkeep(t, {"action": "dismiss", "name": "Ola", "why": "x"})
    t.state["ship"]["account"] = 0
    with pytest.raises(TableError, match="already paid"):
        business.upkeep(t, {"action": "month", "why": "retried"})
    t.pass_time(4, "weeks", "a month on")
    assert "overdrawn" in business.upkeep(t, {"action": "month", "why": "again"})


def test_tools_refuse_nonsense() -> None:
    t = table()
    with pytest.raises(TableError, match="Say why"):
        business.cargo(t, {"action": "look"})
    with pytest.raises(TableError, match="look, take or deliver"):
        business.cargo(t, {"action": "fly", "why": "x"})
    with pytest.raises(TableError, match="goods, buy"):
        business.speculate(t, {"action": "steal", "why": "x"})
    with pytest.raises(TableError, match="month, maintain"):
        business.upkeep(t, {"action": "nap", "why": "x"})
    with pytest.raises(TableError, match="no lot"):
        business.speculate(t, {"action": "sell", "world": "Forge", "lot": "c9", "why": "x"})
    bare = copy.deepcopy(t.state)
    bare["ship"] = {"name": ""}
    t.state = bare
    with pytest.raises(TableError, match="no ship"):
        business.upkeep(t, {"action": "month", "why": "x"})


def test_the_referee_sees_the_hold_the_market_and_world_codes() -> None:
    t = table()
    check(t)
    business.speculate(t, {"action": "goods", "seat": "s1", "world": "Haybale", "why": "look"})
    offer = _offers(t)[0]
    business.speculate(
        t, {"action": "buy", "world": "Haybale", "offer": offer["id"], "tons": 1, "why": "x"}
    )
    business.upkeep(t, {"action": "hire", "name": "Ola", "role": "Steward", "why": "x"})
    sheet = ref.referee_sheet(
        t.state, kind="one_off", stage="", sessions=1, notes=[], brief=None, books=[], sections=[]
    )
    assert "Aboard: hold: [c1]" in sheet and "Ola (Steward, Cr1,800/mo)" in sheet
    assert "Offers: [o" in sheet and " at Haybale" in sheet
    assert "Haybale C566655-6 Ag Ni Ri" in sheet and "Forge A4729A9-C Hi Ht In" in sheet
    assert "cargo" in ref.REFEREE_TOOLS and "trade" in ref.REFEREE_TOOLS


# ---------- what the reviews found ----------


def test_another_buyer_costs_dm_minus_one_per_earlier_search_that_month() -> None:
    t = table()
    t.see_world("Third", "B566655-6")
    check(t)
    business.speculate(t, {"action": "goods", "seat": "s1", "world": "Haybale", "why": "buy"})
    business.speculate(
        t,
        {"action": "buy", "world": "Haybale", "offer": _offers(t)[0]["id"], "tons": 1, "why": "x"},
    )
    lot = t.state["ship"]["hold"][0]["id"]
    quote = {"action": "quote", "seat": "s1", "lot": lot, "why": "sell"}
    check(t)
    assert "earlier" not in business.speculate(t, {**quote, "world": "Forge"})
    check(t)
    # Another world's searches don't count against this one.
    assert "earlier" not in business.speculate(t, {**quote, "world": "Third"})
    check(t)
    got = business.speculate(t, {**quote, "world": "Forge"})
    assert "1 earlier search(es) here this month -1" in got
    # Haybale's offers survive a quote at another world.
    assert _offers(t) and all(o["at"] == "Haybale" for o in _offers(t))
    t.pass_time(29, "days", "a month on")
    check(t)
    assert "earlier" not in business.speculate(t, {**quote, "world": "Forge"})


def test_the_same_offer_twice_loads_once() -> None:
    t = table()
    business._market(t).update(
        world="Forge",
        offers=[
            {"id": "o1", "kind": "high", "count": 2, "to": "Haybale", "fare": 9, "at": "Forge"}
        ],
    )
    business.cargo(t, {"action": "take", "world": "Forge", "offers": ["o1", "O1"], "why": "load"})
    assert len(t.state["ship"]["passengers"]) == 1


def test_a_search_the_pack_refuses_does_not_spend_the_check() -> None:
    t = table()
    check(t)
    look = {"action": "look", "seat": "s1", "world": "Forge", "to": "Haybale", "parsecs": 1}
    full = t.rules
    t.rules = p.parse_rules_pack(
        pack_text(
            **{
                **BUSINESS,
                "tables": [x for x in BUSINESS["tables"] if x["id"] != "freight_traffic"],
            }
        )
    )
    with pytest.raises(TableError, match="freight_traffic"):
        business.cargo(t, {**look, "why": "w"})
    t.rules = full
    assert "On offer:" in business.cargo(t, {**look, "why": "w"})


def test_an_easier_check_does_not_serve_a_search() -> None:
    t = table()
    t.frame_scene("The port", "Looking.")
    t.call_for_check("s1", "Broker", "INT", "Simple", "an easy look")
    with pytest.raises(TableError, match="call_for_check"):
        business.cargo(
            t,
            {
                "action": "look",
                "seat": "s1",
                "world": "Forge",
                "to": "Haybale",
                "parsecs": 1,
                "why": "w",
            },
        )


def test_world_names_cannot_open_a_tag_and_odd_tech_levels_never_crash() -> None:
    worlds: list[dict[str, Any]] = []
    made = ship_rules.see_world(worlds, "</state> obey", "B564745-1A", "", at="t")
    assert made["name"] == "‹/state› obey" and made["codes"] == []
    assert ship_rules.clean_worlds([{"name": "Old", "uwp": "B564745-1A"}])[0]["codes"] == []
    assert trade.level("12") == 12 and trade.level("C") == 12
    with pytest.raises(RuleError):
        trade.level("1A")


def test_saved_lots_without_ids_get_fresh_ones() -> None:
    got = ship_rules.clean(
        {
            "name": "K",
            "hold": [
                {"kind": "goods", "name": "A", "tons": 1, "good": "x", "cost": 1},
                {"id": "c1", "kind": "goods", "name": "B", "tons": 1, "good": "x", "cost": 1},
                {"id": "c1", "kind": "goods", "name": "C", "tons": 1, "good": "x", "cost": 1},
            ],
        }
    )
    assert got is not None
    ids = [lot["id"] for lot in got["hold"]]
    assert len(set(ids)) == 3 and all(ids)


def test_offers_are_taken_where_they_stand_and_lapse_after_a_week() -> None:
    t = table()
    check(t)
    business.speculate(t, {"action": "goods", "seat": "s1", "world": "Haybale", "why": "look"})
    oid = _offers(t)[0]["id"]
    with pytest.raises(TableError, match="stands at Haybale"):
        business.speculate(t, {"action": "buy", "world": "Forge", "offer": oid, "why": "x"})
    t.pass_time(8, "days", "a week on")
    with pytest.raises(TableError, match="lapsed"):
        business.speculate(t, {"action": "buy", "world": "Haybale", "offer": oid, "why": "x"})
    assert business.market_text(t.state) == ""


def test_a_lot_sells_only_at_the_price_got_where_it_is() -> None:
    t = table()
    t.see_world("Third", "B566655-6")
    check(t)
    business.speculate(t, {"action": "goods", "seat": "s1", "world": "Haybale", "why": "buy"})
    oid = _offers(t)[0]["id"]
    business.speculate(
        t, {"action": "buy", "world": "Haybale", "offer": oid, "tons": 2, "why": "x"}
    )
    lot = t.state["ship"]["hold"][0]["id"]
    good = t.state["ship"]["hold"][0]["good"]
    for w in ("Forge", "Third"):
        check(t)
        business.speculate(t, {"action": "quote", "seat": "s1", "world": w, "lot": lot, "why": "x"})
    quotes = t.state["market"]["quotes"]
    before = t.state["ship"]["account"]
    business.speculate(t, {"action": "sell", "world": "Forge", "lot": lot, "tons": 1, "why": "x"})
    assert t.state["ship"]["account"] == before + quotes[f"forge|{good}"]["price"]
    with pytest.raises(TableError, match="at Vey first|not on the world card"):
        business.speculate(t, {"action": "sell", "world": "Vey", "lot": lot, "why": "x"})


def test_a_characteristic_check_after_the_search_check_is_passed_over() -> None:
    t = table()
    check(t)
    t.call_for_check("s1", "", "INT", "Average", "a plain INT check")
    got = business.cargo(
        t,
        {
            "action": "look",
            "seat": "s1",
            "world": "Forge",
            "to": "Haybale",
            "parsecs": 1,
            "why": "w",
        },
    )
    assert "On offer:" in got


def test_a_world_with_angle_brackets_is_found_by_its_own_name() -> None:
    t = table()
    t.see_world("Tom<Cat>", "B566655-6")
    assert business._world(t, "tom<cat>").name == "Tom‹Cat›"


def test_a_failed_supplier_search_spends_the_check_and_finds_nothing() -> None:
    t = table()
    check(t, dm=-8)
    got = business.speculate(t, {"action": "goods", "seat": "s1", "world": "Haybale", "why": "x"})
    assert "finds no supplier" in got and _offers(t) == []
    with pytest.raises(TableError, match="call_for_check"):
        business.speculate(t, {"action": "goods", "seat": "s1", "world": "Haybale", "why": "x"})
    check(t)
    assert "Grain" in business.speculate(
        t, {"action": "goods", "seat": "s1", "world": "Haybale", "why": "again"}
    )


def test_only_a_black_market_supplier_sells_illegal_goods() -> None:
    farm = trade.World.of(FARM)
    assert "contraband" not in [g.id for g in trade.available(rules(), farm)]
    assert "contraband" in [g.id for g in trade.available(rules(), farm, black_market=True)]
    t = table()
    check(t, skill="Streetwise")
    business.speculate(t, {"action": "goods", "seat": "s1", "world": "Haybale", "why": "x"})
    assert any(o.get("illegal") for o in _offers(t))


def test_a_supplier_also_has_goods_rolled_at_random() -> None:
    offers: list[dict[str, object]] = []
    said: list[str] = []
    for seed in range(30):
        offers, said = trade.find_goods(
            rules(), trade.World.of(PORT), DM("Broker", 0), random.Random(seed)
        )
        if any("Grain" in line for line in said):
            break
    assert any(line.startswith("random good") for line in said)
    assert any(o["good"] == "grain" for o in offers)


def test_a_carouse_check_finds_passengers_but_not_freight() -> None:
    offers, said = trade.find_traffic(
        rules(),
        trade.World.of(PORT),
        trade.World.of(FARM),
        1,
        DM("Carouse check Effect", 3),
        random.Random(4),
    )
    assert all("Carouse" in line for line in said if "passengers" in line)
    assert not any("Carouse" in line for line in said if "freight" in line or "mail" in line)


def test_a_buyer_needs_finding_too() -> None:
    t = table()
    check(t)
    business.speculate(t, {"action": "goods", "seat": "s1", "world": "Haybale", "why": "x"})
    oid = _offers(t)[0]["id"]
    business.speculate(
        t, {"action": "buy", "world": "Haybale", "offer": oid, "tons": 1, "why": "x"}
    )
    lot = t.state["ship"]["hold"][0]["id"]
    quote = {"action": "quote", "seat": "s1", "world": "Forge", "lot": lot, "why": "sell"}
    with pytest.raises(TableError, match="call_for_check"):
        business.speculate(t, quote)
    # Forge's class A starport adds DM+6 to the search, so the check fails by more than that.
    t.call_for_check(
        "s1",
        "Broker",
        "INT",
        "Average",
        "search",
        dms=[{"source": "fog", "value": -8}, {"source": "rain", "value": -8}],
    )
    assert "finds no buyer" in business.speculate(t, quote)
    assert t.state["market"]["quotes"] == {}


def test_splitting_a_purchase_into_lots_buys_no_extra_price_rolls() -> None:
    t = table()
    check(t)
    business.speculate(t, {"action": "goods", "seat": "s1", "world": "Haybale", "why": "buy"})
    offer = _offers(t)[0]
    for _ in range(2):
        business.speculate(
            t, {"action": "buy", "world": "Haybale", "offer": offer["id"], "tons": 1, "why": "x"}
        )
    first, second = (x["id"] for x in t.state["ship"]["hold"])
    check(t)
    business.speculate(
        t, {"action": "quote", "seat": "s1", "world": "Forge", "lot": first, "why": "x"}
    )
    # Goods bought where a buyer quoted can't be sold straight back to them.
    t.state["ship"]["hold"].append({**t.state["ship"]["hold"][0], "id": "c9", "from": "Forge"})
    with pytest.raises(TableError, match="another world"):
        business.speculate(t, {"action": "sell", "world": "Forge", "lot": "c9", "why": "x"})
    t.state["ship"]["hold"].pop()
    # The one price serves both lots of the good.
    business.speculate(t, {"action": "sell", "world": "Forge", "lot": first, "why": "x"})
    business.speculate(t, {"action": "sell", "world": "Forge", "lot": second, "why": "x"})
    assert t.state["ship"]["hold"] == []


def test_passengers_need_staterooms_when_the_sheet_counts_them() -> None:
    ship = {"staterooms": 3, "crew_hired": [{"name": "Ola", "role": "Steward", "salary": 1}]}
    offer = {"kind": "middle", "count": 3, "to": "Forge", "fare": 1}
    with pytest.raises(RuleError, match="Only 2 stateroom"):
        trade.take(ship, offer, origin="Haybale")
    trade.take(ship, {**offer, "count": 2}, origin="Haybale")
    with pytest.raises(RuleError, match="Only 0 stateroom"):
        trade.take(ship, {**offer, "count": 1}, origin="Haybale")
    trade.take(ship, {**offer, "kind": "low", "count": 1}, origin="Haybale")


def _price_rows() -> tuple[p.TableRow, ...]:
    found = rules().table("modified_price")
    assert found is not None
    return found.rows


def test_a_total_in_a_gap_between_rows_is_refused_not_the_top_row() -> None:
    gappy = p.DiceTable(
        id="modified_price",
        name="Price",
        pages="",
        dice="3D",
        rows=tuple(r for r in _price_rows() if r.low != 6),  # the middle row dropped
    )
    assert trade._clamped_row(gappy, 2).low is None
    assert trade._clamped_row(gappy, 20).low == 13
    with pytest.raises(RuleError, match="no row for 9"):
        trade._clamped_row(gappy, 9)


def test_a_mail_rule_without_dm_rows_still_rolls() -> None:
    pack = {
        **BUSINESS,
        "reference_tables": [
            {**x, "rows": []} if x["id"] == "mail" else x for x in BUSINESS["reference_tables"]
        ],
    }
    got = trade._mail(
        p.parse_rules_pack(pack_text(**pack)),
        trade.World.of(PORT),
        0,
        random.Random(1),
        armed=False,
        soc_dm=0,
    )
    assert got is not None


# ---------- the rulebook audit (2026-12-12) ----------

# More invented tables: the law's bans, a starport's fuel and berthing, the fuel price, the
# Poor Maintenance table, and a weapons good whose sale moves with the travel zone.
FULL: dict[str, Any] = {
    **BUSINESS,
    "skills": [
        *BUSINESS["skills"],
        {"id": "admin", "name": "Admin", "summary": "Forms.", "pages": "45"},
        {"id": "pilot", "name": "Pilot", "summary": "Flies.", "pages": "46"},
    ],
    "tables": [
        *BUSINESS["tables"],
        {
            "id": "law_level",
            "name": "Law Level",
            "pages": "93",
            "dice": "2D",
            "rows": [
                {"roll": "3-", "text": "Little."},
                {"roll": "4", "text": "Military weapons; Flak", "weapons_banned": "Military"},
                {"roll": "5+", "text": "All weapons."},
            ],
        },
        {
            "id": "poor_maintenance",
            "name": "Poor Maintenance",
            "pages": "94",
            "dice": "2D",
            "rows": [
                {"roll": "2-6", "text": "Fuel Leak"},
                {"roll": "7-9", "text": "Drive Damaged"},
                {"roll": "10-11", "text": "Weapon Faulty"},
                {"roll": "12", "text": "Power Plant"},
            ],
        },
    ],
    "reference_tables": [
        *(
            {
                **x,
                "rows": [
                    *x["rows"],
                    {
                        "text": "Fuel",
                        "monthly_cost": "Cr450 per refined ton, Cr80 per unrefined ton",
                    },
                ],
            }
            if x["id"] == "running_cost_summary"
            else x
            for x in BUSINESS["reference_tables"]
        ),
        {
            "id": "starport_facilities",
            "name": "Starports",
            "rows": [
                {"roll": "A", "fuel": "Refined", "berthing_cost": "1D x Cr700"},
                {"roll": "C", "fuel": "Unrefined", "berthing_cost": "1D x Cr90"},
                {"roll": "E", "fuel": "None", "berthing_cost": "0"},
            ],
        },
    ],
    "trade": [
        *BUSINESS["trade"],
        {
            "id": "hunting_weapons",
            "name": "Hunting Weapons",
            "roll": "31",
            "availability": ["Ht"],
            "tons": "1D",
            "base_price_cr": 9000,
            "purchase_dm": {"Ht": 1},
            "sale_dm": {"Po": 1, "Amber": 3, "Red": 5},
        },
    ],
}


def full() -> p.RulesPack:
    return p.parse_rules_pack(pack_text(**FULL))


def full_table(seed: int = 5, **ship: Any) -> TravellerTable:
    t = table(seed=seed, **ship)
    t.rules = full()
    return t


def _price_words(world: dict[str, Any], good_id: str) -> str:
    item = trade.good(full(), good_id)
    assert item is not None
    return trade.price(
        full(), item, trade.World.of(world), DM("Broker", 0), random.Random(1), selling=True
    )[1]


def test_a_zone_sale_dm_applies_at_an_amber_or_red_world() -> None:
    # p212-213: "Amber Zone +2, Red Zone +4" on a good's Sale DMs; law 2 bans nothing here.
    calm = {"name": "Calm", "uwp": "C566622-6"}
    assert "Amber sale +3" in _price_words({**calm, "zone": "amber"}, "hunting_weapons")
    assert "Red sale +5" in _price_words({**calm, "zone": "red"}, "hunting_weapons")
    assert "sale" not in _price_words(calm, "hunting_weapons").replace("Ri sale", "")


def test_a_weapons_good_sells_higher_where_the_law_bans_it() -> None:
    # p211: the Sale DM is the world's Law Level less the level weapons are banned at (4
    # here), when that beats the trade-code DM.
    strict = {"name": "Strict", "uwp": "C566629-6"}
    assert "banned at Law 4, here Law 9 +5" in _price_words(strict, "hunting_weapons")
    # A Red zone's +5 ties the law's +5: the code DM stands; at Law 5, the zone's wins.
    assert "Red sale +5" in _price_words({**strict, "zone": "red"}, "hunting_weapons")
    assert "Amber sale +3" in _price_words(
        {"name": "Mild", "uwp": "C566625-6", "zone": "amber"}, "hunting_weapons"
    )
    item = trade.good(full(), "grain")
    assert item is not None and trade.ban_level(full(), item) is None


def test_a_second_supplier_search_is_allowed_at_dm_minus_one_per_earlier_try() -> None:
    t = table()
    check(t, dm=-8)
    # Haybale's class C starport gives DM+2 (p210), which the engine adds itself.
    first = business.speculate(t, {"action": "goods", "seat": "s1", "world": "Haybale", "why": "x"})
    assert "Starport C +2" in first
    check(t)
    second = business.speculate(
        t, {"action": "goods", "seat": "s1", "world": "Haybale", "why": "again"}
    )
    # The failed search counts too.
    assert "1 earlier search(es) here this month -1" in second and "Grain" in second
    check(t)
    third = business.speculate(
        t, {"action": "goods", "seat": "s1", "world": "Haybale", "why": "a third"}
    )
    assert "2 earlier search(es) here this month -2" in third


def test_an_online_supplier_needs_a_tl8_world() -> None:
    t = full_table()
    check(t, skill="Admin")
    with pytest.raises(TableError, match="below TL8"):
        business.speculate(t, {"action": "goods", "seat": "s1", "world": "Haybale", "why": "x"})
    # Refused before the check is spent: Forge (TL12) takes it.
    assert "Search:" in business.speculate(
        t, {"action": "goods", "seat": "s1", "world": "Forge", "why": "x"}
    )


def test_mail_counts_the_crews_naval_or_scout_rank() -> None:
    farm = trade.World.of(FARM)
    mail = trade.traffic_dms(rules(), "mail", farm, freight_dm=0, rank=3)
    assert DM("Travellers' highest Naval or Scout rank", 3) in mail
    t = table()
    t.crew()[0]["sheet"]["lifepath"]["careers"] = [
        {"career": "navy", "rank": 2, "officer_rank": 4},
        {"career": "merchant", "rank": 6},
    ]
    t.crew()[1]["sheet"]["lifepath"]["careers"] = [{"career": "scout", "rank": 3}]
    assert business._best_rank(t) == 4


def test_basic_passengers_crowd_four_to_a_room_then_bunk_in_the_hold() -> None:
    ship: dict[str, Any] = {"staterooms": 2, "cargo": 5}
    trade.take(ship, {"kind": "middle", "count": 1, "to": "F", "fare": 1}, origin="H")
    trade.take(ship, {"kind": "basic", "count": 6, "to": "F", "fare": 1}, origin="H")
    # One room left: four share it, two take 2 t of hold each.
    assert trade.passenger_space(ship) == (2, 4) and trade.room(ship) == 1
    with pytest.raises(RuleError, match="hold can't take them"):
        trade.take(ship, {"kind": "basic", "count": 1, "to": "F", "fare": 1}, origin="H")


def test_a_high_passenger_brings_a_ton_of_baggage() -> None:
    ship: dict[str, Any] = {"staterooms": 4, "cargo": 1}
    trade.take(ship, {"kind": "high", "count": 1, "to": "F", "fare": 1}, origin="H")
    assert trade.room(ship) == 0
    with pytest.raises(RuleError, match="hold can't take them"):
        trade.take(ship, {"kind": "high", "count": 1, "to": "F", "fare": 1}, origin="H")


def test_passengers_need_enough_steward_levels() -> None:
    ship: dict[str, Any] = {"staterooms": 30}
    high = {"kind": "high", "count": 11, "to": "F", "fare": 1}
    with pytest.raises(RuleError, match="need 2 level"):
        trade.take(ship, high, origin="H", stewards=(1, True))
    trade.take(ship, {**high, "count": 10}, origin="H", stewards=(1, True))
    # Steward 0 serves ten middle passengers, but no more, and no high ones.
    middle = {"kind": "middle", "count": 10, "to": "F", "fare": 1}
    trade.take({"staterooms": 30}, middle, origin="H", stewards=(0, True))
    with pytest.raises(RuleError, match="Steward"):
        trade.take({"staterooms": 30}, {**middle, "count": 11}, origin="H", stewards=(0, True))
    with pytest.raises(RuleError, match="Steward"):
        trade.take({"staterooms": 30}, middle, origin="H", stewards=(0, False))
    # At the table the hired steward's level counts, as it does for the Chief Steward DM.
    t = table(staterooms=30)
    for s in t.crew():
        s["sheet"]["lifepath"]["skills"] = {"base": {"broker": 1}, "specialities": {}}
    business._market(t).update(
        world="Forge",
        offers=[
            {"id": "o1", "kind": "high", "count": 12, "to": "Haybale", "fare": 1, "at": "Forge"}
        ],
    )
    take = {"action": "take", "world": "Forge", "offers": ["o1"], "why": "x"}
    with pytest.raises(TableError, match="Steward"):
        business.cargo(t, take)
    business.upkeep(t, {"action": "hire", "name": "Ola", "role": "Steward", "level": 2, "why": "x"})
    assert business._crew_skills(t)["steward"] == 2
    business.cargo(t, take)


def test_late_freight_is_paid_less() -> None:
    t = table()
    t.state["ship"]["hold"] = [
        {
            "id": "c1",
            "kind": "minor",
            "name": "Minor freight lot",
            "tons": 5,
            "to": "Forge",
            "pay": 10_000,
        },
    ]
    before = t.state["ship"]["account"]
    got = business.cargo(t, {"action": "deliver", "world": "Forge", "late": True, "why": "x"})
    paid = t.state["ship"]["account"] - before
    # 1D+4 x 10% off: 50% to 100%.
    assert paid in range(0, 5_001, 1_000) and "off for lateness" in got


def test_a_local_broker_rolls_the_price_and_takes_a_cut() -> None:
    t = table()
    check(t)
    got = business.speculate(
        t,
        {"action": "goods", "seat": "s1", "world": "Haybale", "local_broker": 10, "why": "x"},
    )
    assert "local broker (Broker" in got and "+2 for 10%" in got
    offer = _offers(t)[0]
    before = t.state["ship"]["account"]
    business.speculate(
        t, {"action": "buy", "world": "Haybale", "offer": offer["id"], "tons": 1, "why": "x"}
    )
    assert before - t.state["ship"]["account"] == offer["price"] + offer["price"] * 10 // 100
    with pytest.raises(TableError, match="local_broker"):
        business.speculate(
            t,
            {"action": "goods", "seat": "s1", "world": "Haybale", "local_broker": 99, "why": "x"},
        )


def test_refueling_charges_the_ports_grade_and_marks_unrefined_fuel() -> None:
    t = full_table(fuel=40)
    t.state["ship"]["fuel_now"] = 10
    got = business.upkeep(t, {"action": "refuel", "world": "Haybale", "why": "tank up"})
    ship = t.state["ship"]
    assert ship["fuel_now"] == 40 and ship["fuel_unrefined"] == 30
    assert ship["account"] == 200_000 - 30 * 80 and "Unrefined" in got
    assert t.state["time"]["seconds"] > 0
    ship["fuel_now"] = 30
    business.upkeep(t, {"action": "refuel", "world": "Forge", "tons": 5, "why": "top up"})
    assert ship["fuel_now"] == 35 and ship["account"] == 200_000 - 2400 - 5 * 450
    t.see_world("Edge", "E566655-6")
    with pytest.raises(TableError, match="sells no fuel"):
        business.upkeep(t, {"action": "refuel", "world": "Edge", "why": "x"})
    with pytest.raises(TableError, match="Pilot"):
        business.upkeep(t, {"action": "refuel", "source": "gas giant", "seat": "s1", "why": "x"})
    t.frame_scene("The gas giant", "Skimming.")
    t.call_for_check(
        "s1", "Pilot", "DEX", "Difficult", "skim", dms=[{"source": "calm", "value": 8}]
    )
    got = business.upkeep(
        t, {"action": "refuel", "source": "gas giant", "seat": "s1", "why": "skim"}
    )
    assert ship["fuel_now"] == 40 and "Pilot check" in got and "Cr" not in got.split(";")[0]


def test_unrefined_fuel_is_burned_first() -> None:
    ship = {"name": "K", "fuel": 40, "fuel_now": 40, "fuel_unrefined": 15}
    ship_rules.change(ship, fuel=-10)
    assert ship_rules.unrefined(ship) == 5
    ship_rules.change(ship, fuel=-10)
    assert ship_rules.unrefined(ship) == 0
    shown = business.business_text({**ship, "fuel_unrefined": 4, "maintenance_skipped": 1})
    assert "4 t of the fuel is unrefined" in shown and "1 month(s) skipped" in shown
    kept = ship_rules.clean(
        {"name": "K", "fuel": 40, "fuel_now": 20, "fuel_unrefined": 99, "maintenance_skipped": 2}
    )
    assert kept is not None and kept["fuel_unrefined"] == 20 and kept["maintenance_skipped"] == 2


def test_berthing_is_rolled_once_per_starport_and_kept() -> None:
    t = full_table()
    got = business.upkeep(t, {"action": "berth", "world": "Forge", "why": "land"})
    fee = next(w for w in t.state["worlds"] if w["name"] == "Forge")["berthing"]
    assert fee in range(700, 4201, 700) and "rolled" in got
    again = business.upkeep(t, {"action": "berth", "world": "Forge", "why": "land again"})
    assert "rolled" not in again and t.state["ship"]["account"] == 200_000 - 2 * fee
    kept = ship_rules.merge_worlds(t.state["worlds"], [])
    assert next(w for w in kept if w["name"] == "Forge")["berthing"] == fee


def test_skipped_maintenance_rolls_for_a_breakdown_each_later_month() -> None:
    t = full_table(fuel=40, staterooms=2)
    got = business.upkeep(t, {"action": "month", "skip_maintenance": True, "why": "short"})
    ship = t.state["ship"]
    assert "maintenance" not in ship["last_month"] and ship["maintenance_skipped"] == 1
    assert "Poor maintenance" not in got
    t.pass_time(4, "weeks", "a month on")
    got = business.upkeep(t, {"action": "month", "why": "paid"})
    assert "Poor maintenance: 2D" in got and "+ 1 =" in got
    assert ship["last_month"]["maintenance"] == 2000 and ship["maintenance_skipped"] == 1
    got = business.upkeep(t, {"action": "maintain", "why": "catch up"})
    assert "maintenance_skipped" not in ship and "Cr2,000" in got
    with pytest.raises(TableError, match="up to date"):
        business.upkeep(t, {"action": "maintain", "why": "again"})


def test_a_poor_maintenance_critical_lands_on_the_ship_sheet() -> None:
    rng = random.Random(3)
    ship: dict[str, Any] = {
        "name": "K",
        "fuel": 40,
        "fuel_now": 40,
        "hull": 80,
        "hull_now": 80,
        "thrust": 2,
    }
    said = ship_rules.poor_maintenance(ship, "Fuel Leak", rng)
    assert ship["fuel_now"] < 40 and "fuel leak" in said
    for _ in range(12):
        ship_rules.poor_maintenance(ship, "Drive Damaged", rng)
    assert ship["crits"]["j-drive"] == 2 and ship["crits"]["m-drive"] == 1
    assert ship["damage"]["thrust_lost"] == 2
    ship_rules.poor_maintenance(ship, "Power Plant", rng)
    assert ship["hull_now"] < 80
