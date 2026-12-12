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
                {"roll": "5-", "text": "Dear.", "purchase": 200, "sale": 50},
                {"roll": "6-12", "text": "Fair.", "purchase": 100, "sale": 100},
                {"roll": "13+", "text": "Cheap.", "purchase": 50, "sale": 200},
            ],
        },
    ],
    "reference_tables": [
        {
            "id": "passage_rates",
            "name": "Passage",
            "rows": [
                {
                    "parsecs": 1,
                    "high": 9000,
                    "middle": 5000,
                    "basic": 2000,
                    "low": 500,
                    "freight": 800,
                },
                {
                    "parsecs": 2,
                    "high": 14000,
                    "middle": 8000,
                    "basic": 3000,
                    "low": 900,
                    "freight": 1300,
                },
            ],
        },
        {
            "id": "traffic_dms",
            "name": "Traffic DMs",
            "rows": [
                {
                    "id": "big_port",
                    "applies": ["passengers", "freight"],
                    "field": "starport",
                    "codes": ["A"],
                    "dm": 2,
                },
                {
                    "id": "crowded",
                    "applies": ["passengers"],
                    "field": "population",
                    "min": 8,
                    "dm": 3,
                },
                {"id": "dear_berth", "applies": ["high"], "dm": -4},
                {"id": "far", "applies": ["passengers", "freight"], "per_parsec": -1},
                {"id": "service", "applies": ["passengers"], "skill": "Steward"},
                {"id": "danger", "applies": ["passengers"], "zone": "amber", "dm": 1},
                {"id": "busy_mail", "applies": ["mail"], "freight_dm_min": 2, "dm": 1},
            ],
        },
        {
            "id": "freight_lots",
            "name": "Lots",
            "rows": [
                {"kind": "major", "tons": "1D x 10"},
                {"kind": "minor", "tons": "1D x 5"},
                {"kind": "incidental", "tons": "1D"},
            ],
        },
        {
            "id": "mail_rules",
            "name": "Mail",
            "rows": [{"target": 10, "containers": "1D", "tons": 5, "pay": 20000, "armed_dm": 2}],
        },
        {
            "id": "running_costs",
            "name": "Running",
            "rows": [
                {"id": "person", "monthly": 1000},
                {"id": "low_berth", "monthly": 100},
                {"id": "stateroom", "monthly": 500},
            ],
        },
        {
            "id": "crew_salaries",
            "name": "Salaries",
            "rows": [{"role": "Steward", "monthly": 2000}, {"role": "Pilot", "monthly": 6000}],
        },
    ],
    "trade": [
        {
            "id": "tools",
            "name": "Common Tools",
            "availability": ["All"],
            "tons": "2D x 10",
            "base_price": 1000,
            "purchase": {"In": 2},
            "sale": {"Ag": 3},
        },
        {
            "id": "grain",
            "name": "Grain",
            "availability": ["Ag"],
            "tons": "1D x 10",
            "base_price": 500,
            "purchase": {"Ag": 3},
            "sale": {"In": 2},
        },
        {"id": "note", "name": "A note on trade", "summary": "Not a good."},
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


def check(t: TravellerTable, seat: str = "s1", skill: str = "Broker") -> None:
    t.frame_scene("The port", "Looking for work.")
    t.call_for_check(seat, skill, "INT", "Average", "find passengers")


# ---------- the rules ----------


def test_trade_codes_follow_the_uwp() -> None:
    assert trade.trade_codes(FARM["uwp"]) == ["Ag", "Ni", "Ri"]
    assert trade.trade_codes(PORT["uwp"]) == ["Hi", "Ht", "In"]
    assert "As" in trade.trade_codes("X000000-0") and "Va" in trade.trade_codes("X000000-0")
    assert trade.trade_codes("B8A9300-8")[:1] == ["Fl"]
    assert trade.clean_codes("ag  Ni xx1 Ag") == ["Ag", "Ni", "Xx"]
    with pytest.raises(RuleError):
        trade.uwp_values("nonsense")
    with pytest.raises(RuleError, match="zone"):
        trade.zone_of("purple")


def test_fares_come_from_the_pack_and_refuse_what_it_lacks() -> None:
    assert trade.fares(rules(), 2)["high"] == 14000
    with pytest.raises(RuleError, match="no row for 3"):
        trade.fares(rules(), 3)
    with pytest.raises(RuleError, match="1 to 6"):
        trade.fares(rules(), 9)
    with pytest.raises(RuleError, match="no passage_rates"):
        trade.fares(p.parse_rules_pack(pack_text()), 1)
    with pytest.raises(RuleError, match="no trade goods"):
        trade.goods(p.parse_rules_pack(pack_text()))


def test_traffic_dms_read_worlds_zones_distance_and_skill() -> None:
    port, farm = trade.World.of(PORT), trade.World.of({**FARM, "zone": "amber"})
    got = trade.traffic_dms(rules(), "high", port, farm, 2, {"steward": 2})
    assert {(x.source, x.value) for x in got} == {
        ("big_port", 2),
        ("crowded", 3),
        ("dear_berth", -4),
        ("far", -1),
        ("service", 2),
    }
    # Zone reads the origin; a destination-only row would read the other end.
    assert ("danger", 1) in {
        (x.source, x.value) for x in trade.traffic_dms(rules(), "low", farm, port, 1)
    }
    assert trade.traffic_dms(rules(), "minor", farm, port, 1) == []
    assert trade.traffic_dms(rules(), "mail", farm, port, 1, freight_dm=3) == [DM("busy_mail", 1)]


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
            assert o["tons"] == 5 * o["containers"] and o["pay"] == 20000 * o["containers"]
        else:
            assert o["pay"] == o["tons"] * 800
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
    assert per_ton in (250, 500) and "Ag purchase +3" in words
    # Selling it to an industrial world: +2 sale DM.
    per_ton, words = trade.price(
        rules(), grain, port, DM("Broker", 6), random.Random(2), selling=True
    )
    assert per_ton in (500, 1000) and "In sale +2" in words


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
        "passengers": [{"id": "c4", "kind": "high", "count": 2, "to": "Forge", "fare": 9000}, "x"],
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
    got = business.cargo(t, {"action": "take", "offers": [o["id"] for o in offers], "why": "load"})
    assert got.startswith("Aboard:") and _offers(t) == []
    with pytest.raises(TableError, match="no offer"):
        business.cargo(t, {"action": "take", "offers": ["o1"], "why": "again"})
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
            {"id": "o1", "kind": "incidental", "tons": 2, "to": "Haybale", "pay": 10},
            {"id": "o2", "kind": "incidental", "tons": 2, "to": "Haybale", "pay": 10},
        ],
    )
    with pytest.raises(TableError, match="room for 1 t"):
        business.cargo(t, {"action": "take", "offers": ["o1", "o2"], "why": "load"})
    assert t.state["ship"]["hold"] == [] and len(_offers(t)) == 2
    with pytest.raises(TableError, match="trade buy"):
        market["offers"].append({"id": "o3", "kind": "goods", "tons": 1, "price": 1})
        business.cargo(t, {"action": "take", "offers": ["o3"], "why": "x"})


def test_low_passengers_need_free_low_berths() -> None:
    t = table(low_berths=1)
    business._market(t).update(
        world="Forge", offers=[{"id": "o1", "kind": "low", "count": 2, "to": "Haybale", "fare": 5}]
    )
    with pytest.raises(TableError, match="1 low berth"):
        business.cargo(t, {"action": "take", "offers": ["o1"], "why": "x"})


def test_buy_quote_and_sell_goods_through_the_account() -> None:
    t = table()
    got = business.speculate(t, {"action": "goods", "seat": "s1", "world": "Haybale", "why": "buy"})
    assert "Ag" in got and "Grain" in got
    with pytest.raises(TableError, match="this week"):
        business.speculate(t, {"action": "goods", "seat": "s1", "world": "Haybale", "why": "x"})
    grain = next(o for o in _offers(t) if o.get("good") == "grain")
    with pytest.raises(TableError, match="tons is"):
        business.speculate(t, {"action": "buy", "offer": grain["id"], "tons": 0, "why": "x"})
    before = t.state["ship"]["account"]
    business.speculate(t, {"action": "buy", "offer": grain["id"], "tons": 5, "why": "grain"})
    lot = t.state["ship"]["hold"][0]
    assert lot["tons"] == 5 and t.state["ship"]["account"] == before - lot["cost"]
    with pytest.raises(TableError, match="another world"):
        business.speculate(
            t, {"action": "quote", "seat": "s1", "world": "Haybale", "lot": lot["id"], "why": "x"}
        )
    with pytest.raises(TableError, match="quote"):
        business.speculate(t, {"action": "sell", "lot": lot["id"], "why": "x"})
    got = business.speculate(
        t, {"action": "quote", "seat": "s2", "world": "Forge", "lot": lot["id"], "why": "sell"}
    )
    assert "A buyer at Forge offers" in got
    with pytest.raises(TableError, match="already offered"):
        business.speculate(
            t, {"action": "quote", "seat": "s1", "world": "Forge", "lot": lot["id"], "why": "x"}
        )
    price = t.state["market"]["quotes"][f"forge|{lot['id']}"]["price"]
    mid = t.state["ship"]["account"]
    business.speculate(t, {"action": "sell", "lot": lot["id"], "tons": 2, "why": "some"})
    assert t.state["ship"]["account"] == mid + 2 * price and lot["tons"] == 3
    business.speculate(t, {"action": "sell", "lot": lot["id"], "why": "rest"})
    assert t.state["ship"]["hold"] == [] and t.state["ship"]["account"] == mid + 5 * price


def test_buying_refuses_more_than_the_account_holds() -> None:
    t = table()
    t.state["ship"]["account"] = 10
    business.speculate(t, {"action": "goods", "seat": "s1", "world": "Haybale", "why": "look"})
    with pytest.raises(TableError, match="account holds Cr10"):
        business.speculate(t, {"action": "buy", "offer": _offers(t)[0]["id"], "why": "x"})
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
    # Two Travellers, two hired, two middle passengers at 1000; three low at 100; 4 rooms at 500.
    bill = t.state["ship"]["last_month"]
    assert bill == {
        "payment": 30000,
        "maintenance": 2000,
        "life support": 6 * 1000 + 3 * 100 + 4 * 500,
        "crew salaries": 3500,
        "total": 30000 + 2000 + 8300 + 3500,
    }
    assert t.state["ship"]["account"] == 200_000 - bill["total"] and "Cr43,800" in got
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
    with pytest.raises(TableError, match="month, hire"):
        business.upkeep(t, {"action": "nap", "why": "x"})
    with pytest.raises(TableError, match="no lot"):
        business.speculate(t, {"action": "sell", "lot": "c9", "why": "x"})
    bare = copy.deepcopy(t.state)
    bare["ship"] = {"name": ""}
    t.state = bare
    with pytest.raises(TableError, match="no ship"):
        business.upkeep(t, {"action": "month", "why": "x"})


def test_the_referee_sees_the_hold_the_market_and_world_codes() -> None:
    t = table()
    business.speculate(t, {"action": "goods", "seat": "s1", "world": "Haybale", "why": "look"})
    offer = _offers(t)[0]
    business.speculate(t, {"action": "buy", "offer": offer["id"], "tons": 1, "why": "x"})
    business.upkeep(t, {"action": "hire", "name": "Ola", "role": "Steward", "why": "x"})
    sheet = ref.referee_sheet(
        t.state, kind="one_off", stage="", sessions=1, notes=[], brief=None, books=[], sections=[]
    )
    assert "Aboard: hold: [c1]" in sheet and "Ola (Steward, Cr2,000/mo)" in sheet
    assert "Offers: [o" in sheet and " at Haybale" in sheet
    assert "Haybale C566655-6 Ag Ni Ri" in sheet and "Forge A4729A9-C Hi Ht In" in sheet
    assert "cargo" in ref.REFEREE_TOOLS and "trade" in ref.REFEREE_TOOLS


# ---------- what the reviews found ----------


def test_a_quote_cannot_be_rerolled_by_quoting_elsewhere_in_between() -> None:
    t = table()
    t.see_world("Third", "B566655-6")
    business.speculate(t, {"action": "goods", "seat": "s1", "world": "Haybale", "why": "buy"})
    business.speculate(t, {"action": "buy", "offer": _offers(t)[0]["id"], "tons": 1, "why": "x"})
    lot = t.state["ship"]["hold"][0]["id"]
    quote = {"action": "quote", "seat": "s1", "lot": lot, "why": "sell"}
    business.speculate(t, {**quote, "world": "Forge"})
    business.speculate(t, {**quote, "world": "Third"})
    with pytest.raises(TableError, match="this week"):
        business.speculate(t, {**quote, "world": "Forge"})
    # Haybale's offers survive a quote at another world.
    assert _offers(t) and all(o["at"] == "Haybale" for o in _offers(t))
    t.pass_time(8, "days", "a week on")
    business.speculate(t, {**quote, "world": "Forge"})


def test_the_same_offer_twice_loads_once() -> None:
    t = table()
    business._market(t).update(
        world="Forge",
        offers=[
            {"id": "o1", "kind": "high", "count": 2, "to": "Haybale", "fare": 9, "at": "Forge"}
        ],
    )
    business.cargo(t, {"action": "take", "offers": ["o1", "O1"], "why": "load"})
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
