"""Each term of a Traveller's history in a line, and leaving and mustering out kept with the
term they close, for lives logged before and after the engine marked the gap. Invented
rules only (`test_traveller_lifepath`)."""

from __future__ import annotations

import copy

from jbrain.rpg.traveller.headlines import headlines, regroup_legacy
from jbrain.rpg.traveller.lifepath import Step, from_dict, to_dict
from tests.unit.test_traveller_lifepath import RULES, navy_term, start


def _two_careers():
    path = start()
    path.qualify("navy", "long_haul", [4, 4])
    path.basic_training()
    navy_term(path, advancement=(1, 1))
    path.leave()
    for _ in range(path.muster["rolls"]):
        path.muster_roll("cash", 1)
    path.qualify("scout", "courier", [4, 4])
    return path


def test_leaving_and_mustering_out_stay_with_the_term_they_close() -> None:
    path = _two_careers()
    by_what = {e["what"]: e["term"] for e in path.log}
    assert by_what["left Spacers"] == 1 and by_what["cash"] == 1
    assert by_what["Scout qualification"] == 2 and by_what["entered Scout"] == 2


def test_after_the_last_term_is_after_it() -> None:
    path = start()
    path.qualify("navy", "long_haul", [4, 4])
    path.basic_training()
    navy_term(path, advancement=(1, 1))
    path.leave()
    while path.step is Step.MUSTER:
        path.muster_roll("cash", 1)
    assert path.log[-1]["term"] == 1  # mustering out closes term 1
    path.finish()
    assert path.step is Step.DONE
    path._note("connection")  # what a finished life adds is after its last term
    assert path.log[-1]["term"] == 2


def test_a_life_saved_before_the_gap_was_kept_is_regrouped_on_load() -> None:
    path = _two_careers()
    old = to_dict(path)
    del old["between"]
    for e in old["log"]:
        # The old engine numbered everything after a term's end as the next term.
        if e["term"] == 1 and e["what"] in ("left Spacers", "cash"):
            e["term"] = 2
    loaded = from_dict(old, RULES)
    assert [e["term"] for e in loaded.log] == [e["term"] for e in path.log]
    assert loaded.between is False


def test_a_legacy_life_mid_muster_carries_on_in_the_closed_term() -> None:
    log = [
        {"term": 1, "what": "survival", "outcome": "success"},
        {"term": 2, "what": "left Spacers"},
        {"term": 2, "what": "cash"},
    ]
    assert regroup_legacy(log) is True
    assert [e["term"] for e in log] == [1, 1, 1]
    after = [{"term": 2, "what": "left Spacers"}, {"term": 2, "what": "medical care"}]
    assert regroup_legacy(after) is False and [e["term"] for e in after] == [1, 2]


def test_each_term_reads_as_a_line() -> None:
    path = _two_careers()
    heads = headlines(path.log, RULES, path.terms)
    assert heads["1"] == "Joined the Spacers (Long haul). Left the Spacers."
    log = copy.deepcopy(path.log) + [
        {"term": 2, "what": "commission", "outcome": "success"},
        {"term": 2, "what": "advancement", "outcome": "marginal success"},
        {"term": 3, "what": "mishap"},
        {"term": 3, "what": "injury"},
        {"term": 3, "what": "left Scout"},
        {"term": 4, "what": "Uni entry", "outcome": "success"},
        {"term": 4, "what": "Uni graduation", "outcome": "failure"},
        {"term": 5, "what": "Navy qualification", "outcome": "failure"},
        {"term": 5, "what": "drafted"},
        {"term": 5, "what": "entered Marine", "assignment": "star_marine"},
        {"term": 6, "what": "mishap"},
        {"term": 9, "what": "connection"},
    ]
    heads = headlines(log, RULES, 6)
    assert heads["2"].startswith("Joined the Scout (") and heads["2"].endswith(
        "Commissioned, promoted."
    )
    assert heads["3"] == "Another term in the Scout. Injured, left the Scout after a mishap."
    assert heads["4"] == "Studied at Uni. Did not graduate."
    assert heads["5"] == ("Drafted into the Marine (Star Marine). Turned down by the Navy.")
    assert heads["6"] == "Another term in the Marine. A mishap."
    assert "9" not in heads


def test_a_legacy_run_stops_at_a_career_entered_without_a_roll() -> None:
    log = [
        {"term": 1, "what": "survival", "outcome": "success"},
        {"term": 2, "what": "left Army"},
        {"term": 2, "what": "cash"},
        {"term": 2, "what": "entered Drifter", "assignment": "wanderer"},
        {"term": 2, "what": "survival", "outcome": "success"},
        {"term": 3, "what": "left Drifter"},
        {"term": 3, "what": "entered Prisoner", "assignment": "inmate"},
    ]
    assert regroup_legacy(log) is False
    assert [e["term"] for e in log] == [1, 1, 1, 2, 2, 2, 3]


def test_a_school_that_refused_entry_stays_in_the_line() -> None:
    log = [
        {"term": 1, "what": "Uni entry", "outcome": "failure"},
        {"term": 1, "what": "entered Marine", "assignment": "star_marine"},
        {"term": 2, "what": "did not graduate this term"},
    ]
    heads = headlines(log, RULES, 2)
    assert heads["1"] == "Joined the Marine (Star Marine). Turned down by Uni."
