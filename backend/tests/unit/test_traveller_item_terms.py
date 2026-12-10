"""Every item on a Traveller's sheet opens a box saying what it is, built from whatever the
pack says of it: its gear or ship entry, its glossary entry, the benefit table's words. The
pack is invented."""

from __future__ import annotations

from typing import Any

import yaml

from jbrain.rpg.traveller import creation as cr
from jbrain.rpg.traveller.pack import parse_rules_pack
from tests.unit.test_traveller_creation import pack_text


def _pack() -> Any:
    raw = yaml.safe_load(pack_text())
    raw["glossary"].append(
        {
            "id": "guild_card",
            "term": "Guild Card",
            "kind": "item",
            "summary": "Opens guild halls.",
            "pages": "9",
        }
    )
    raw["weapons"] = [
        {
            "id": "dart_pistol",
            "name": "Dart Pistol",
            "category": "slug",
            "tl": 7,
            "cost": 300,
            "damage": "2D",
            "range": 8,
            "pages": "40",
            "summary": "A quiet sidearm.",
        }
    ]
    raw["spacecraft"] = [
        {
            "id": "survey_skiff",
            "name": "Survey Skiff",
            "type_code": "Type-Q",
            "hull_tons": 80,
            "jump": 2,
            "thrust": 3,
            "cargo": 6,
            "pages": "70",
            "summary": "A small survey hull.",
        }
    ]
    raw["benefit_items"] = [
        {"id": "survey_ship", "name": "Survey Ship", "spacecraft": "survey_skiff"},
        {"id": "guild_card", "name": "Guild Card"},
    ]
    raw["reference_tables"] = [
        {"id": "benefits", "name": "Benefits", "pages": "12", "dice": "-", "rows": [
            {"roll": "-", "benefit": "Survey Ship", "text": "Use of a survey ship."},
            {"roll": "-", "benefit": "Guild Card", "text": "A guild card, again."},
            {"roll": "-", "benefit": "Lucky Coin", "text": "A coin that brings luck."},
        ]}
    ]  # fmt: skip
    return parse_rules_pack(yaml.safe_dump(raw))


def test_a_benefit_ship_shows_its_ship_and_what_the_benefit_gives() -> None:
    term = cr.item_term(_pack(), "Survey Ship")
    assert term is not None and term["term"] == "Survey Ship" and term["pages"] == "70"
    assert "A small survey hull." in term["summary"]
    assert "Survey Skiff: Type-Q, 80 tons, Jump-2, Thrust 3, cargo 6 tons." in term["summary"]
    assert "As a benefit: Use of a survey ship." in term["summary"]


def test_gear_shows_its_numbers() -> None:
    term = cr.item_term(_pack(), "dart pistol")
    assert term is not None
    assert term["summary"] == "A quiet sidearm. TL7, Cr300, damage 2D, range 8."


def test_a_glossary_entry_is_not_repeated_by_the_table() -> None:
    term = cr.item_term(_pack(), "Guild Card")
    assert term is not None and term["summary"] == "Opens guild halls." and term["pages"] == "9"


def test_only_the_tables_words_and_nothing_at_all() -> None:
    pack = _pack()
    coin = cr.item_term(pack, "Lucky Coin")
    assert coin is not None and coin["summary"] == "As a benefit: A coin that brings luck."
    assert cr.item_term(pack, "Mystery Box") is None
    terms = cr.item_terms(pack, ["Survey Ship", "Survey Ship", "Mystery Box", "Lucky Coin"])
    assert list(terms) == ["Survey Ship", "Lucky Coin"]


def test_odd_pack_entries_are_skipped_not_fatal() -> None:
    raw = yaml.safe_load(pack_text())
    raw["weapons"] = [{"id": "odd", "name": "Odd", "aka": 5, "summary": "Odd one."}]
    raw["reference_tables"] = [{"id": "t", "name": "T", "pages": "1", "rows": 5}]
    pack = parse_rules_pack(yaml.safe_dump(raw))
    assert cr.item_term(pack, "Lucky Coin") is None
    odd = cr.item_term(pack, "Odd")
    assert odd is not None and odd["summary"].startswith("Odd one.")
