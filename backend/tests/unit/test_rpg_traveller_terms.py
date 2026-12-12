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
        ("Engage the warp-drive and raise the force fields!", ["warp drive", "force field"]),
        ("She was beamed aboard; a phaser hums.", ["teleportation", "phaser"]),
        ("Shields up. Shields at 40 percent.", ["force field"]),
        ("They wake from cryosleep in the stasis pods.", ["cryosleep"]),
        ("A quantum computer and an ansible.", ["quantum technobabble", "faster-than-light radio"]),
        ("The jump drive spools; the low berths are cold.", []),
        ("A warpath, a hyperactive cat, a cloakroom.", []),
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


def test_a_flag_reaches_the_sheet_and_the_roll_log_and_clears() -> None:
    t = table()
    t.narrate("The freighter drops out of hyperspace beside the station.")
    assert t.state["table"]["off_book"] == ["hyperspace"]
    assert t.roll_log[-1]["flag"] == "off_book" and t.roll_log[-1]["terms"] == ["hyperspace"]
    sheet = ref._off_book(t.state)
    assert "TERM BOUND" in sheet and "hyperspace" in sheet
    t.narrate("The freighter comes out of jump a hundred diameters out.")
    assert "off_book" not in t.state["table"] and ref._off_book(t.state) == ""
    t.narrate("   ")
    assert "off_book" not in t.state["table"]
