"""The referee's term bound in code (TRAVELLER_PLAN.md §5): stock science fiction the rules do
not have is flagged on the referee's next sheet and in the roll log, unless the pack's glossary
names it, and a clean narration clears the flag. All data is invented (plan §1)."""

from __future__ import annotations

import pytest

from jbrain.rpg.traveller import pack as p
from jbrain.rpg.traveller import referee as ref
from jbrain.rpg.traveller import terms
from tests.unit.test_rpg_traveller_pack import GOOD
from tests.unit.test_rpg_traveller_pack import text as pack_text
from tests.unit.test_rpg_traveller_play import table


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("The ship drops out of hyperspace.", ["hyperspace"]),
        (
            "Engage the warp-drive and raise the deflector shields!",
            ["warp drive", "deflector shield"],
        ),
        ("She was beamed aboard; a phaser hums.", ["transporter", "phaser"]),
        ("Shields up. Shields at 40 percent.", ["deflector shield"]),
        ("They wake from cryosleep in the cryo-pods.", ["cryosleep"]),
        ("A cloaked ship slides past.", ["cloaking device"]),
        ("A quantum computer and an ansible.", ["quantum technobabble", "faster-than-light radio"]),
        ("The jump drive spools; the low berths are cold.", []),
        ("A warpath, a hyperactive cat, a cloakroom.", []),
        # The book's own words, and plain English.
        ("The psion teleports; a black globe, a force field, flickers; a stasis field holds.", []),
        ("She pulls her cloak tight, cloaked in shadow; floodlights beam down on the pad.", []),
        ("He holds the riot shield up. A car transporter rumbles past.", []),
    ],
)
def test_stock_terms_are_found(text: str, want: list[str]) -> None:
    assert terms.off_book(text, None) == want


def test_the_glossary_wins() -> None:
    glossary = [
        *GOOD["glossary"],
        {
            "id": "hyperdrive",
            "term": "Hyperdrive",
            "kind": "tech",
            "summary": "Ours.",
            "pages": "9",
        },
    ]
    rules = p.parse_rules_pack(pack_text(glossary=glossary))
    assert terms.off_book("The hyperdrive whines.", rules) == []
    assert terms.off_book("Into hyperspace.", rules) == ["hyperspace"]


def test_a_flag_reaches_the_sheet_and_the_roll_log_and_survives_the_turn() -> None:
    t = table()
    t.narrate("The freighter drops out of hyperspace beside the station.")
    # A clean line later in the same turn (a spotlight's ask) keeps the flag.
    t.narrate("Ines, what now?")
    t.narrate("Engage the warp drive.")
    assert t.state["table"]["off_book"] == ["hyperspace", "warp drive"]
    assert t.roll_log[-1]["flag"] == "off_book" and t.roll_log[-1]["terms"] == ["warp drive"]
    sheet = ref._off_book(t.state)
    assert "TERM BOUND" in sheet and "hyperspace, warp drive" in sheet
    t.state["table"].pop("off_book")
    assert ref._off_book(t.state) == ""


def test_only_words_that_reach_the_table_are_judged() -> None:
    t = table()
    assert t.narrate("   ") is None
    long = "The freighter drops out of hyperspace beside the station, lights blinking slowly."
    t.narrate(long)
    t.state["table"].pop("off_book")
    t.roll_log.clear()
    # The same long narration again is dropped, so it is not flagged twice.
    t.narrate(long)
    assert "off_book" not in t.state["table"] and not t.roll_log
