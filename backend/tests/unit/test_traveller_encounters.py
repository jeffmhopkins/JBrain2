"""Random encounters and NPC reactions from the rules pack's own tables (`encounters.py`): which
tables count, the referee's rolls on the engine's dice, an encounter kept to the referee and a
reaction made in the open, and a pack with no reaction table sending the referee to a check.
All data is invented (TRAVELLER_PLAN.md §1)."""

from __future__ import annotations

import random
from typing import Any

import pytest

from jbrain.rpg.engine import RuleError
from jbrain.rpg.sheet import entry_line
from jbrain.rpg.table import TableError
from jbrain.rpg.traveller import encounters, play
from jbrain.rpg.traveller import pack as p
from jbrain.rpg.traveller.checks import DM
from tests.unit.test_rpg_traveller_pack import GOOD
from tests.unit.test_rpg_traveller_pack import text as pack_text
from tests.unit.test_rpg_traveller_play import table

DOCK = {
    "id": "dock_encounters",
    "name": "Dock Encounters",
    "pages": "130",
    "dice": "D66",
    "rows": [
        {"roll": "11-36", "text": "A tired customs clerk."},
        {"roll": "41-66", "text": "A crate falls from a lifter."},
    ],
}
WILDS = {
    "id": "wilds",
    "name": "Wilds",
    "pages": "131",
    "dice": "1D",
    "use": "encounter",
    "rows": [{"roll": "1-3", "text": "Grazers."}, {"roll": "4-6", "text": "A storm."}],
}
REACTION = {
    "id": "reaction",
    "name": "Reaction Table",
    "pages": "132",
    "dice": "2D",
    "rows": [
        {"roll": "2-4", "text": "Hostile."},
        {"roll": "5-8", "text": "Wary."},
        {"roll": "9-12", "text": "Friendly."},
    ],
}


def pack(*tables: dict[str, Any]) -> p.RulesPack:
    return p.parse_rules_pack(pack_text(tables=[*GOOD["tables"], *tables]))


# ---------- which tables ----------


def test_marked_tables_win_and_a_plain_pack_reads_them_by_name() -> None:
    plain = pack(DOCK, REACTION)
    assert [t.id for t in plain.encounter_tables()] == ["dock_encounters"]
    assert plain.reaction_table().id == "reaction"  # type: ignore[union-attr]
    marked = pack(DOCK, WILDS, {**REACTION, "id": "moods", "name": "Moods", "use": "reaction"})
    assert [t.id for t in marked.encounter_tables()] == ["wilds"]
    assert marked.reaction_table().id == "moods"  # type: ignore[union-attr]
    assert pack().encounter_tables() == [] and pack().reaction_table() is None
    # A table about encounters is not one of them.
    distance = {**WILDS, "id": "encounter_distance", "name": "Encounter Distance"}
    del distance["use"]
    assert pack(distance).encounter_tables() == []
    # A table another use claims is never read by name.
    claimed = pack({**DOCK, "use": "reaction"})
    assert claimed.encounter_tables() == [] and claimed.reaction_table().id == "dock_encounters"  # type: ignore[union-attr]


def test_a_use_the_engine_does_not_know_is_refused_at_load() -> None:
    with pytest.raises(
        p.RulesPackError, match="`use` is one of encounter, reaction, generator, distance"
    ):
        pack({**WILDS, "use": "weather"})


# ---------- rolling ----------


def test_a_d66_table_reads_tens_and_units() -> None:
    got = encounters.roll_on(pack(DOCK).table("dock_encounters"), [4, 2])  # type: ignore[arg-type]
    assert got == {
        "table": "dock_encounters",
        "table_name": "Dock Encounters",
        "pages": "130",
        "expr": "D66",
        "dice": [4, 2],
        "natural": 42,
        "dms": [],
        "total": 42,
        "row": "41-66",
        "result": "A crate falls from a lifter.",
    }


def test_dms_past_a_closed_table_read_its_nearest_row() -> None:
    reaction = pack(REACTION).table("reaction")
    assert reaction is not None
    high = encounters.roll_on(reaction, [6, 6], [DM("saved her brother", 3)])
    assert (high["total"], high["result"]) == (15, "Friendly.")
    low = encounters.roll_on(reaction, [1, 1], [DM("shot at her", -4)])
    assert (low["total"], low["result"]) == (-2, "Hostile.")
    gap = pack({**REACTION, "rows": [{"roll": "2-4", "text": "a"}, {"roll": "9-12", "text": "b"}]})
    hole = encounters.roll_on(gap.table("reaction"), [3, 3])  # type: ignore[arg-type]
    assert hole["row"] is None and hole["result"] is None


def test_a_table_play_cannot_roll_is_said_plainly() -> None:
    odd = pack({**WILDS, "dice": "2D-7+Size"})
    with pytest.raises(RuleError, match="play can't roll"):
        encounters.throw(odd.table("wilds"), random.Random(1))  # type: ignore[arg-type]


def test_a_table_is_found_by_id_or_name_and_a_miss_lists_them() -> None:
    both = pack(DOCK, WILDS, {**WILDS, "id": "seas", "name": "Seas"})
    assert encounters.encounter_table(both, "WILDS").id == "wilds"
    with pytest.raises(
        RuleError, match=r"Name the table. The encounter tables are: wilds \(Wilds\); seas"
    ):
        encounters.encounter_table(both, "")
    with pytest.raises(RuleError, match="no encounter table 'moon'"):
        encounters.encounter_table(both, "moon")
    assert encounters.encounter_table(pack(DOCK), "").id == "dock_encounters"
    assert encounters.encounter_table(pack(DOCK), "dock encounters").id == "dock_encounters"
    with pytest.raises(RuleError, match="no random encounter tables"):
        encounters.encounter_table(pack(), "dock")
    with pytest.raises(RuleError, match="no roll for how a person reacts: that is your call"):
        encounters.reaction_table(pack())


# ---------- at the table ----------


def test_an_encounter_is_the_referee_s_alone() -> None:
    t = table()
    t.rules = pack(DOCK)
    before = len(t.transcript)
    got = t.encounter("dock_encounters", "They wait by the lock.")
    assert len(t.transcript) == before
    assert got["result"] in ("A tired customs clerk.", "A crate falls from a lifter.")
    assert got["why"] == "They wait by the lock."
    assert t.roll_log[-1]["roll"] == "encounter"
    with pytest.raises(TableError, match="no encounter table"):
        t.encounter("moon", "x")
    t.rules = None
    with pytest.raises(TableError, match="rules pack"):
        t.encounter("dock_encounters", "x")


def test_a_reaction_is_rolled_in_the_open_with_the_referee_s_dms() -> None:
    t = table(seed=2)
    t.rules = pack(REACTION)
    said = t.reaction(
        "Dock boss",
        "The crew walks in unannounced.",
        toward="s2",
        dms=[{"source": "a friend's word", "value": 2}],
    )
    entry = t.transcript[-1]
    assert entry["roll"] == "reaction" and entry["npc"] == "Dock boss" and entry["seat"] == "s2"
    assert entry["dms"] == [{"source": "a friend's word", "value": 2}]
    assert entry["total"] == sum(entry["dice"]) + 2
    assert said.startswith("[reaction] Dock boss toward Tolle (s2), Reaction Table: 2D dice")
    assert said.endswith(f": {entry['result']}")
    assert entry_line(t.state, entry) == said
    assert t.roll_log[-1]["npc"] == "Dock boss"
    alone = t.reaction("Clerk", "A question.")
    assert alone.startswith("[reaction] Clerk, Reaction Table")


def test_a_reaction_is_refused_without_its_parts_or_a_table() -> None:
    t = table()
    t.rules = pack(REACTION)
    with pytest.raises(TableError, match="Name the person"):
        t.reaction(" ", "x")
    with pytest.raises(TableError, match="Say what they are reacting to"):
        t.reaction("Clerk", "")
    with pytest.raises(TableError):
        t.reaction("Clerk", "x", toward="s9")
    with pytest.raises(TableError, match="at most 4"):
        t.reaction("Clerk", "x", dms=[{"source": str(i), "value": 1} for i in range(5)])
    t.rules = pack()
    with pytest.raises(TableError, match="your call as referee.*use call_for_check"):
        t.reaction("Clerk", "x")
    t.rules = None
    with pytest.raises(TableError, match="rules pack"):
        t.reaction("Clerk", "x")


def test_the_study_line_says_what_a_landed_check_did() -> None:
    base = {"skill": "admin", "level": 2, "weeks": 0, "needed": 2}
    won = {"kind": "training", "detail": {**base, "periods": 1, "period": "won", "raised": False}}
    assert play._study_words("Ines", won) == "Period won: 1 of 2 toward admin 2."
    lost = {"kind": "training", "detail": {**base, "periods": 0, "period": "lost"}}
    assert play._study_words("Ines", lost) == "Nothing learned this period; 0 of 2 won."
    full = {"kind": "training", "detail": {**base, "periods": 2, "period": "won"}}
    assert "no room" in play._study_words("Ines", full)
    assert play._study_words("Ines", {"kind": "credits", "detail": {}}) == ""


# ---------- the book's own encounter rules (audit F1, F2, F7-F10) ----------

# An invented space table shaped like the book's: rows below 11 and above 66 that only a
# first-die DM reaches, some the crew must respond to.
VOID = {
    "id": "void_encounters",
    "name": "Void Encounters",
    "pages": "146",
    "dice": "D66",
    "rows": [
        {"roll": "01-06", "text": "A drifting hulk.", "must_respond": False},
        {"roll": "11-66", "text": "A survey buoy.", "must_respond": False},
        {"roll": "71-96", "text": "A raider closes.", "must_respond": True},
    ],
}
HELPERS = {
    "id": "random_helpers",
    "name": "Random Patrons",
    "pages": "88",
    "dice": "D66",
    "rows": [{"roll": "11-66", "text": "A nervous broker."}],
}
JOBS = {
    "id": "jobs",
    "name": "Random Targets",
    "pages": "88",
    "dice": "D66",
    "rows": [
        {"roll": "11-36", "text": "Roll on the Random Patron table"},
        {"roll": "41-66", "text": "A cargo of seeds."},
    ],
}
SIGHT = {
    "id": "sighting",
    "name": "Encounter Distance",
    "pages": "79",
    "dice": "2D",
    "rows": [
        {"roll": "2-", "text": "Close"},
        {"roll": "3-9", "text": "Long"},
        {"roll": "10+", "text": "Distant"},
    ],
}


class Faces(random.Random):
    """Dice that land as the test says, in order."""

    def __init__(self, *faces: int) -> None:
        super().__init__(0)
        self.faces = list(faces)

    def randint(self, a: int, b: int) -> int:
        return self.faces.pop(0)


def test_a_d66_dm_moves_the_first_die_only() -> None:
    void = pack(VOID).table("void_encounters")
    assert void is not None
    high = encounters.roll_on(void, [6, 2], [DM("Highport", 3)])
    assert (high["natural"], high["total"], high["result"]) == (62, 92, "A raider closes.")
    assert high["dms_on"] == "first die" and high["must_respond"] is True
    low = encounters.roll_on(void, [1, 4], [DM("Wild Space", -1)])
    assert (low["total"], low["result"], low["must_respond"]) == (4, "A drifting hulk.", False)
    # Past every row reads as nothing met, never as the nearest row.
    empty = encounters.roll_on(void, [2, 5], [DM("Empty Space", -4)])
    assert empty["row"] is None and empty["result"] is None
    assert (
        encounters.roll_on(pack(DOCK).table("dock_encounters"), [6, 6], [DM("x", 1)])[  # type: ignore[arg-type]
            "result"
        ]
        is None
    )


def test_the_daily_space_check_meets_something_on_a_6_only() -> None:
    t = table()
    t.rules = pack(VOID)
    t.rng = Faces(5)
    missed = t.encounter("void_encounters", "A day in the belt.", daily_check=True)
    assert missed["met"] is False and missed["daily_check"] == 5 and "result" not in missed
    t.rng = Faces(6, 6, 2)
    met = t.encounter(
        "void_encounters",
        "A day near the highport.",
        daily_check=True,
        dms=[{"source": "Highport", "value": 3}],
    )
    assert met["met"] and met["daily_check"] == 6 and met["total"] == 92
    assert met["must_respond"] is True
    with pytest.raises(TableError, match="at most 4"):
        t.encounter("void_encounters", "x", dms=[{"source": str(i), "value": 1} for i in range(5)])


def test_quick_generator_tables_roll_through_encounter_and_follow_roll_on_rows() -> None:
    both = pack(DOCK, HELPERS, JOBS)
    assert [t.id for t in both.generator_tables()] == ["random_helpers", "jobs"]
    assert [t.id for t in encounters.rollable_tables(both)] == [
        "dock_encounters",
        "random_helpers",
        "jobs",
    ]
    marked = pack({**DOCK, "id": "contacts", "name": "Contacts", "use": "generator"}, HELPERS)
    assert [t.id for t in marked.generator_tables()] == ["contacts"]
    t = table()
    t.rules = both
    t.rng = Faces(2, 3, 4, 4)
    got = t.encounter("random targets", "A job board.")
    assert got["result"] == "Roll on the Random Patron table"
    (then,) = got["then"]
    assert (then["table"], then["dice"], then["result"]) == (
        "random_helpers",
        [4, 4],
        "A nervous broker.",
    )
    t.rng = Faces(5, 1)
    assert "then" not in t.encounter("jobs", "Another.")


def test_encounter_distance_is_rolled_with_its_dms_when_asked() -> None:
    t = table()
    t.rules = pack(DOCK, SIGHT)
    assert t.rules.distance_table().id == "sighting"  # type: ignore[union-attr]
    t.rng = Faces(1, 1, 4, 4)
    got = t.encounter(
        "dock_encounters", "x", distance=True, distance_dms=[{"source": "Recon 2", "value": 2}]
    )
    assert (got["distance"]["total"], got["distance"]["result"]) == (10, "Distant")
    t.rng = Faces(1, 1)
    assert "distance" not in t.encounter("dock_encounters", "x")
    t.rules = pack(DOCK)
    t.rng = Faces()
    with pytest.raises(TableError, match="no Encounter Distance table"):
        t.encounter("dock_encounters", "x", distance=True)
