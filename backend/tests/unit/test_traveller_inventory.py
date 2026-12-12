"""A Traveller's gear as a history (owner, 2026-12-12): every gain, buy, sale and loss is a log
entry and what they carry is read from it; creation's own changes are squared into it; the shop
sells the pack's gear at its prices and up to a trip's tech level; the referee records gear and
opens a shopping trip in play. All data is invented."""

from __future__ import annotations

import copy
from datetime import UTC, datetime
from typing import Any

import pytest

from jbrain.rpg.engine import RuleError
from jbrain.rpg.export import markdown, traveller_sheet
from jbrain.rpg.store import CharacterRow
from jbrain.rpg.table import TableError
from jbrain.rpg.traveller import inventory as inv
from jbrain.rpg.traveller import pack as p
from jbrain.rpg.traveller import referee as ref
from tests.unit.test_rpg_traveller_pack import text as pack_text
from tests.unit.test_rpg_traveller_play import table, traveller

AT = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
GEAR: dict[str, Any] = {
    "weapons": [
        {"id": "dart_pistol", "name": "Dart Pistol", "category": "slug", "tl": 7, "cost": 300,
         "damage": "2D", "kg": 1, "pages": "40", "summary": "A quiet sidearm."},
        {"id": "arc_lance", "name": "Arc Lance", "category": "energy", "tl": 13, "cost": 9000,
         "damage": "4D", "pages": "41"},
        {"id": "unpriced", "name": "Unpriced Relic", "category": "slug"},
    ],
    "equipment": [
        {"id": "vacc_suit", "name": "Vacc Suit", "category": "survival", "tl": 8, "cost": 1000,
         "kg": 8, "pages": "50"},
    ],
}  # fmt: skip


def pack() -> p.RulesPack:
    return p.parse_rules_pack(pack_text(**GEAR))


def sheet(credits: int = 1000) -> dict[str, Any]:
    return traveller("Ines", credits=credits)


# ---------- the log ----------


def test_creation_items_become_the_first_entries() -> None:
    s = sheet()
    log = inv.log_of(s)
    assert [(e["change"], e["item"], e["qty"], e["where"]) for e in log] == [
        ("start", "Vacc suit", 1, "creation")
    ]
    assert inv.view(s)["held"] == [
        {"name": "Vacc suit", "qty": 1, "gear": None, "note": "From their career"}
    ]


def test_gain_lose_and_the_items_list_follows_the_log() -> None:
    s = sheet()
    inv.record(s, "gain", "Med kit", why="Found in the wreck", where="play", at=AT, qty=2)
    inv.record(s, "lose", "med KIT", why="Used on Tolle", where="play", at=AT)
    assert s["lifepath"]["items"] == ["Vacc suit", "Med kit"]
    assert [e["change"] for e in s["inventory"]] == ["start", "gain", "lose"]
    assert s["inventory"][-1]["item"] == "Med kit"
    with pytest.raises(RuleError, match="carries 1 of Med kit, not 3"):
        inv.record(s, "lose", "Med kit", why="x", where="play", at=AT, qty=3)
    with pytest.raises(RuleError, match="carries 0"):
        inv.record(s, "lose", "Laser", why="x", where="play", at=AT)
    with pytest.raises(RuleError, match="Say why"):
        inv.record(s, "gain", "Rope", why="  ", where="play", at=AT)
    with pytest.raises(RuleError, match="Name the item"):
        inv.record(s, "gain", " ", why="x", where="play", at=AT)
    with pytest.raises(RuleError, match="change is"):
        inv.record(s, "start", "Rope", why="x", where="play", at=AT)
    with pytest.raises(RuleError, match="where is"):
        inv.record(s, "gain", "Rope", why="x", where="moon", at=AT)
    with pytest.raises(RuleError, match="qty"):
        inv.record(s, "gain", "Rope", why="x", where="play", at=AT, qty=0)
    with pytest.raises(RuleError, match="no Traveller sheet"):
        inv.record({"name": "X"}, "gain", "Rope", why="x", where="play", at=AT)


def test_a_note_is_a_comment_on_what_they_carry() -> None:
    s = sheet()
    inv.record(s, "gain", "Gold Ring", why="From Jeff, for a job well done", where="sheet", at=AT)
    assert inv.view(s)["held"][1]["note"] == "From Jeff, for a job well done"
    inv.record(s, "note", "gold ring", why="Engraved: to Ines", where="sheet", at=AT)
    held = inv.view(s)["held"]
    assert held[1]["note"] == "Engraved: to Ines" and held[1]["qty"] == 1
    inv.record(s, "note", "Gold Ring", why="", where="sheet", at=AT)
    assert inv.view(s)["held"][1]["note"] == ""
    with pytest.raises(RuleError, match="carries no Rope"):
        inv.record(s, "note", "Rope", why="x", where="sheet", at=AT)


def test_creation_changes_after_the_log_began_are_squared() -> None:
    s = sheet()
    inv.record(s, "gain", "Rope", why="x", where="sheet", at=AT)
    # A budget benefit chosen in creation after the log began: "Vacc suit" became a pistol.
    s["lifepath"]["items"] = ["Dart Pistol", "Rope"]
    log = inv.log_of(s)
    assert [(e["change"], e["item"]) for e in log[-2:]] == [
        ("start", "Dart Pistol"),
        ("lose", "Vacc suit"),
    ]
    assert [r["name"] for r in inv.held(log)] == ["Rope", "Dart Pistol"]


def test_buy_and_sell_move_credits() -> None:
    s = sheet()
    entry = inv.record(s, "buy", "Rope", why="x", where="shop", at=AT, cost=150)
    assert entry["credits"] == 850 and s["lifepath"]["credits"] == 850
    with pytest.raises(RuleError, match="only Cr850"):
        inv.record(s, "buy", "Boat", why="x", where="shop", at=AT, cost=851)
    inv.record(s, "sell", "Rope", why="x", where="shop", at=AT, cost=50)
    assert s["lifepath"]["credits"] == 900
    with pytest.raises(RuleError, match="cost"):
        inv.record(s, "buy", "Boat", why="x", where="shop", at=AT, cost=None)


def test_a_full_log_is_condensed_not_refused() -> None:
    s = sheet()
    s["inventory"] = [
        {"change": "gain", "item": f"Pebble {i % 50}", "qty": 1, "why": f"found {i % 50}"}
        for i in range(inv.LOG_MAX)
    ]
    s["lifepath"]["items"] = [f"Pebble {i % 50}" for i in range(inv.LOG_MAX)] + ["Vacc suit"]
    inv.record(s, "lose", "Pebble 1", why="x", where="sheet", at=AT)
    log = s["inventory"]
    assert len(log) <= inv.LOG_MAX
    # What the older entries left them with, then the newest as they were.
    assert log[0]["change"] == "start" and log[0]["why"] == "found 0" and log[0]["at"] is None
    assert log[-1]["change"] == "lose" and log[-1]["item"] == "Pebble 1"
    assert len(s["lifepath"]["items"]) == inv.LOG_MAX
    assert s["lifepath"]["items"].count("Pebble 1") == 3


def test_so_many_different_things_and_no_more() -> None:
    s = sheet()
    for i in range(inv.KINDS_MAX - 1):
        inv.record(s, "gain", f"Thing {i}", why="x", where="sheet", at=AT)
    with pytest.raises(RuleError, match="different things"):
        inv.record(s, "gain", "One more", why="x", where="sheet", at=AT)
    inv.record(s, "gain", "Thing 0", why="x", where="sheet", at=AT)


def test_a_full_log_and_a_full_pack_fit_an_export() -> None:
    import json

    from jbrain.rpg.export import SHEET_MAX_CHARS

    s = sheet()
    long = {"item": "x" * inv.ITEM_MAX, "why": "y" * inv.WHY_MAX, "place": "z" * inv.PLACE_MAX,
            "gear": "g" * 80, "at": AT.isoformat(), "cost": 999_999_999, "credits": 999_999_999,
            "qty": 999, "where": "shop", "change": "buy"}  # fmt: skip
    s["inventory"] = [dict(long) for _ in range(inv.LOG_MAX)]
    s["lifepath"]["items"] = ["Rope"] * inv.UNITS_MAX
    assert len(json.dumps(s)) < SHEET_MAX_CHARS * 0.6


def test_they_carry_at_most_so_many_things() -> None:
    s = sheet()
    inv.record(s, "gain", "Round", why="x", where="sheet", at=AT, qty=inv.UNITS_MAX - 1)
    with pytest.raises(RuleError, match="at most"):
        inv.record(s, "gain", "Round", why="x", where="sheet", at=AT, qty=1)
    inv.record(s, "lose", "Round", why="x", where="sheet", at=AT, qty=1)
    inv.record(s, "gain", "Knife", why="x", where="sheet", at=AT)


def test_a_new_one_has_its_own_comment_and_credits_never_shrink_on_a_sale() -> None:
    s = sheet()
    inv.record(s, "gain", "Ring", why="From Quorra", where="sheet", at=AT)
    inv.record(s, "note", "Ring", why="Engraved", where="sheet", at=AT)
    inv.record(s, "lose", "Ring", why="Pawned", where="sheet", at=AT)
    inv.record(s, "gain", "Ring", why="From Tamsin", where="sheet", at=AT)
    assert inv.view(s)["held"][-1]["note"] == "From Tamsin"
    s["lifepath"]["credits"] = 5_000_000_000
    inv.record(s, "sell", "Ring", why="x", where="shop", at=AT, cost=10)
    assert s["lifepath"]["credits"] == 5_000_000_000
    s["lifepath"]["credits"] = "lots"
    with pytest.raises(RuleError, match="credits can't be read"):
        inv.record(s, "gain", "Rope", why="x", where="sheet", at=AT)


def test_text_is_one_safe_line() -> None:
    s = sheet()
    e = inv.record(s, "gain", "<b>Knife</b>\n", why="a\nb <i>", where="play", at=AT, place="Port")
    assert e["item"] == "‹b›Knife‹/b›" and e["why"] == "a b ‹i›" and e["place"] == "Port"


# ---------- the shop ----------


def test_the_shelves_are_the_packs_priced_gear() -> None:
    rows = inv.shelf(pack())
    assert [r["name"] for r in rows] == ["Vacc Suit", "Arc Lance", "Dart Pistol"]
    dart = rows[2]
    assert dart["cost"] == 300 and dart["tl"] == 7 and dart["category"] == "slug"
    assert dart["stats"]["kg"] == 1 and dart["pages"] == "40"
    assert [r["name"] for r in inv.shelf(pack(), tl=8)] == ["Vacc Suit", "Dart Pistol"]
    # Kept with the pack until another replaces it.
    same = pack()
    assert inv.catalogue(same) is inv.catalogue(same)


def test_buying_and_selling_at_list_price() -> None:
    s, rules = sheet(credits=2000), pack()
    entry = inv.trade(s, rules, "buy", "weapons:dart_pistol", 2, where="shop", at=AT)
    assert entry["cost"] == 600 and entry["gear"] == "weapons:dart_pistol"
    assert s["lifepath"]["credits"] == 1400 and s["lifepath"]["items"].count("Dart Pistol") == 2
    with pytest.raises(RuleError, match="TL13; this shop sells up to TL8"):
        inv.trade(s, rules, "buy", "weapons:arc_lance", 1, where="shop", at=AT, tl=8)
    sold = inv.trade(s, rules, "sell", "Dart Pistol", 1, where="shop", at=AT)
    assert sold["cost"] == 150 and s["lifepath"]["credits"] == 1550
    with pytest.raises(RuleError, match="doesn.t deal in Old Coat"):
        inv.trade(s, rules, "sell", "Old Coat", 1, where="shop", at=AT)
    with pytest.raises(RuleError, match="no such item"):
        inv.trade(s, rules, "buy", "weapons:nothing", 1, where="shop", at=AT)
    with pytest.raises(RuleError, match="buys and sells"):
        inv.trade(s, rules, "gain", "weapons:dart_pistol", 1, where="shop", at=AT)


def test_an_imported_log_keeps_only_its_known_shapes() -> None:
    raw = [
        {"change": "buy", "item": "Rope", "qty": 2, "where": "shop", "why": "x", "cost": 10,
         "credits": 5, "at": "2026-12-12T09:00:00+00:00", "gear": "equipment:rope", "evil": 1},
        {"change": "explode", "item": "Rope", "qty": 1},
        {"change": "gain", "item": "", "qty": 1},
        {"change": "gain", "item": "Rope", "qty": True},
        {"change": "gain", "item": "Rope", "qty": 0},
        {"change": "gain", "item": "Rope", "qty": 1, "where": "space", "cost": -4},
        "nonsense",
    ]  # fmt: skip
    got = inv.clean(raw)
    assert len(got) == 2 and "evil" not in got[0] and got[0]["gear"] == "equipment:rope"
    assert got[1]["where"] == "creation" and "cost" not in got[1] and got[1]["at"] is None
    assert inv.clean("x") == []


def test_export_keeps_and_prints_the_log() -> None:
    from jbrain.rpg.traveller import creation as cr
    from tests.unit.test_traveller_creation import RULES

    made = cr.new_sheet("Ash", "invented_rules", RULES)
    inv.record(made, "gain", "Gold Ring", why="From Jeff", where="sheet", at=AT)
    rules = RULES
    back = traveller_sheet(made, rules)
    assert back["inventory"][-1]["item"] == "Gold Ring"
    row = CharacterRow(1, made["name"], made, {}, None, AT, "traveller")
    text = markdown(row, now=AT)
    assert "## Gear log" in text and "2026-12-12 · Gained Gold Ring: From Jeff" in text


# ---------- play ----------


def test_the_referee_records_gear_as_it_happens() -> None:
    t = table()
    t.rules = pack()
    said = t.gear("s1", "gain", "Rope", "Found in the hold", qty=2)
    assert said == "Ines: gains 2 × Rope."
    change = t.transcript[-1]
    assert change["kind"] == "gear" and change["detail"]["item"] == "Rope"
    assert t.gear("s1", "buy", "Dart Pistol", "At the port") == (
        "Ines: buys Dart Pistol for Cr300, leaving Cr700."
    )
    assert t.gear("s1", "sell", "dart pistol", "Spare cash").endswith("for Cr150, leaving Cr850.")
    assert t.gear("s1", "buy", "Tea", "A treat", cost=5).endswith("leaving Cr845.")
    assert "noted: Smells odd" in t.gear("s1", "note", "Rope", "Smells odd")
    with pytest.raises(TableError, match="Give the cost"):
        t.gear("s1", "buy", "Mystery Box", "Curious")
    # Named by the pack's id: the sheet keeps its name, the log the id.
    t.gear("s1", "gain", "weapons:dart_pistol", "Issued")
    got = t.seat("s1")["sheet"]["inventory"][-1]
    assert got["item"] == "Dart Pistol" and got["gear"] == "weapons:dart_pistol"
    assert "Dart Pistol" in t.seat("s1")["sheet"]["lifepath"]["items"]
    with pytest.raises(TableError, match="carries 0"):
        t.gear("s1", "lose", "Laser", "Dropped")
    entry = t.seat("s1")["sheet"]["inventory"][-1]
    assert entry["where"] == "play" and entry["at"] == "2026-12-10T12:00:00+00:00"


def test_a_shopping_trip_opens_sells_up_to_its_tl_and_closes() -> None:
    t = table()
    t.rules = pack()
    with pytest.raises(TableError, match="No shop is open"):
        t.shop("s2", "buy", "weapons:dart_pistol", 1)
    assert t.close_shop() == "No shop is open."
    with pytest.raises(TableError, match="tech level"):
        t.open_shop(40, "Port")
    with pytest.raises(TableError, match="where"):
        t.open_shop(8, " ")
    assert "up to TL8" in t.open_shop(8, "Highport concourse", "Restock")
    assert t.state["shop"]["tl"] == 8
    sheet_text = ref.referee_sheet(
        t.state, kind="adventure", stage="early", sessions=1, notes=[], brief=None, books=[],
        sections=[],
    )  # fmt: skip
    assert "the shop at Highport concourse is open, up to TL8" in sheet_text
    got = t.shop("s2", "buy", "weapons:dart_pistol", 1)
    assert got["place"] == "Highport concourse" and got["credits"] == 700
    assert t.transcript[-1]["kind"] == "gear" and t.transcript[-1]["seat"] == "s2"
    with pytest.raises(TableError, match="up to TL8"):
        t.shop("s2", "buy", "weapons:arc_lance", 1)
    # A gear change while the trip is open says where it happened.
    t.gear("s1", "gain", "Map", "Free at the desk")
    assert t.seat("s1")["sheet"]["inventory"][-1]["place"] == "Highport concourse"
    t.seat("s2")["sheet"]["dead"] = True
    with pytest.raises(TableError, match="is dead"):
        t.shop("s2", "buy", "weapons:dart_pistol", 1)
    with pytest.raises(TableError, match="is dead"):
        t.gear("s2", "gain", "Map", "x")
    assert "loses Dart Pistol" in t.gear("s2", "lose", "Dart Pistol", "Taken by the crew")
    t.rules = None
    with pytest.raises(TableError, match="rules pack"):
        t.shop("s1", "buy", "weapons:dart_pistol", 1)
    assert t.close_shop() == "The shop is closed." and t.state["shop"] is None
    assert "Shopping" not in ref.referee_sheet(
        t.state, kind="adventure", stage="early", sessions=1, notes=[], brief=None, books=[],
        sections=[],
    )  # fmt: skip


def test_a_table_without_a_pack_needs_a_cost() -> None:
    t = table()
    t.rules = None
    with pytest.raises(TableError, match="Give the cost"):
        t.gear("s1", "buy", "Dart Pistol", "x")
    before = copy.deepcopy(t.seat("s1")["sheet"])
    with pytest.raises(TableError):
        t.gear("s1", "lose", "Nothing", "x")
    assert t.seat("s1")["sheet"] == before
