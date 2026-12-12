"""A Traveller's written history: the player's notes on each term, and the model's draft made
from them and the lifepath, offered only once creation is done. The model is faked; the rules
are invented (`test_traveller_lifepath`)."""

from __future__ import annotations

import asyncio
import random
from types import SimpleNamespace
from typing import Any

import pytest

from jbrain.rpg.engine import RuleError
from jbrain.rpg.traveller import backstory, looks
from jbrain.rpg.traveller import creation as cr
from jbrain.rpg.traveller.lifepath import NOTE_MAX, Lifepath, Step, from_dict, to_dict
from tests.unit.test_traveller_creation import RULES as CR_RULES
from tests.unit.test_traveller_creation import Dice
from tests.unit.test_traveller_lifepath import RULES, navy_term, start


class Llm:
    def __init__(self, reply: str = "Ash flew for the Navy.", *more: str) -> None:
        self.replies = [reply, *more]
        self.calls: list[dict[str, Any]] = []

    async def converse(self, task: str, **kw: Any) -> Any:
        self.calls.append({"task": task, **kw})
        # The last reply repeats, so one reply answers every ask.
        return SimpleNamespace(text=self.replies[min(len(self.calls), len(self.replies)) - 1])


def _served() -> Lifepath:
    path = start()
    path.qualify("navy", "long_haul", [4, 4])
    path.basic_training()
    navy_term(path, advancement=(4, 4))
    return path


def test_a_term_note_is_kept_changed_and_taken_away() -> None:
    path = _served()
    path.term_note(1, "  Met Quorra on the long haul out to the rim.  ")
    assert path.notes == {"1": "Met Quorra on the long haul out to the rim."}
    kept = from_dict(to_dict(path), RULES)
    assert kept.notes == path.notes
    path.term_note(1, "")
    assert path.notes == {}
    path.term_note(1, None)
    assert path.notes == {}


@pytest.mark.parametrize("term", [0, 3, -1])
def test_a_note_is_only_for_a_term_lived(term: int) -> None:
    path = _served()
    with pytest.raises(RuleError):
        path.term_note(term, "Something happened.")


def test_a_finished_life_has_no_term_under_way() -> None:
    path = _served()
    path.step = Step.DONE
    with pytest.raises(RuleError):
        path.term_note(path.terms + 1, "A term that never was.")


def test_a_note_too_long_is_refused() -> None:
    path = _served()
    with pytest.raises(RuleError):
        path.term_note(1, "x" * (NOTE_MAX + 1))


def test_an_old_lifepath_without_notes_reads() -> None:
    data = to_dict(_served())
    del data["notes"]
    assert from_dict(data, RULES).notes == {}


def test_the_note_action_takes_words_only() -> None:
    sheet = cr.new_sheet("Ash", "invented_rules", CR_RULES)
    cr.act(
        sheet,
        CR_RULES,
        "term_note",
        {"term": 1, "text": "Grew up on a station."},
        own_dice=False,
        rng=Dice(),
    )
    assert sheet["lifepath"]["notes"] == {"1": "Grew up on a station."}
    with pytest.raises(RuleError):
        cr.act(sheet, CR_RULES, "term_note", {"term": 1, "text": 5}, own_dice=False, rng=Dice())


def test_the_facts_name_careers_associates_and_each_term() -> None:
    path = _served()
    path.associates.append({"kind": "ally", "note": "a rescue", "about": "Tamsin, a medic."})
    path.term_note(1, "Learned to fly.")
    told = backstory.facts(path)
    assert "Career: Spacers, " in told and "Term 1:" in told
    assert "Ally (from a rescue): Tamsin, a medic." in told
    assert "faces" not in told
    assert backstory.notes(path) == "Term 1: Learned to fly."
    assert backstory.notes(start()) == "(none)"


def test_a_draft_waits_for_a_finished_traveller() -> None:
    llm = Llm()
    with pytest.raises(RuleError):
        asyncio.run(backstory.draft(llm, _served()))
    assert llm.calls == []


def test_a_draft_reads_the_notes_and_the_record_through_the_adapter() -> None:
    path = _served()
    path.term_note(1, "Took the blame for a wreck.")
    path.step = Step.DONE
    llm = Llm("  Ash served a term on the long haul.  ")
    assert asyncio.run(backstory.draft(llm, path)) == "Ash served a term on the long haul."
    call = llm.calls[0]
    assert "Took the blame for a wreck." in call["system"] and path.name in call["system"]
    assert call["max_tokens"] and call["slot_role"] is not None


def test_a_long_draft_is_cut_at_a_sentence_and_an_empty_one_refused() -> None:
    path = _served()
    path.step = Step.DONE
    long = ("A sentence about the Navy. " * 80).strip()
    cut = asyncio.run(backstory.draft(Llm(long), path))
    assert len(cut) <= backstory.HISTORY_MAX and cut.endswith(".")
    unbroken = "x" * (backstory.HISTORY_MAX + 50)
    assert len(asyncio.run(backstory.draft(Llm(unbroken), path))) <= backstory.HISTORY_MAX
    with pytest.raises(RuleError):
        asyncio.run(backstory.draft(Llm("   "), path))


def test_a_term_note_draft_reads_the_life_so_far_the_other_notes_and_the_history() -> None:
    path = _served()
    path.term_note(1, "Signed on to escape the family farm.")
    llm = Llm("  The long haul was hard.  ")
    told = asyncio.run(backstory.draft_term(llm, path, 1, "Ash grew up poor."))
    assert told == "The long haul was hard."
    system = llm.calls[0]["system"]
    assert "Write about term 1." in system and "Signed on to escape" in system
    assert "Ash grew up poor." in system and "Career: Spacers, " in system


@pytest.mark.parametrize("term", [0, 2])
def test_a_term_note_draft_is_only_for_a_term_lived(term: int) -> None:
    llm = Llm()
    with pytest.raises(RuleError):
        asyncio.run(backstory.draft_term(llm, _served(), term, None))
    assert llm.calls == []


def test_a_term_note_draft_fits_the_note() -> None:
    long = ("Another hard day on the long haul. " * 60).strip()
    told = asyncio.run(backstory.draft_term(Llm(long), _served(), 1, None))
    assert len(told) <= NOTE_MAX and told.endswith(".")


def test_an_appearance_draft_reads_the_record_notes_and_history() -> None:
    path = _served()
    path.term_note(1, "Lost an eye in the wreck.")
    llm = Llm("A lean spacer with an eyepatch.")
    assert asyncio.run(backstory.draft_look(llm, path, None)) == "A lean spacer with an eyepatch."
    system = llm.calls[0]["system"]
    assert "Lost an eye" in system and "(none yet)" in system and "UPP" in system
    # More than build and scars: a reader can picture them walking in.
    assert all(w in system for w in ("hair", "face and eyes", "what they wear and carry"))
    long = "A tall spacer. " * 60
    assert len(asyncio.run(backstory.draft_look(Llm(long), path, "Born rich."))) <= (
        backstory.LOOK_MAX
    )


def test_an_appearance_draft_waits_for_characteristics() -> None:
    llm = Llm()
    with pytest.raises(RuleError):
        asyncio.run(backstory.draft_look(llm, Lifepath("Ash", RULES), None))
    assert llm.calls == []


def test_an_empty_answer_is_asked_for_once_more() -> None:
    path = _served()
    llm = Llm("", "Lean and weathered.")
    assert asyncio.run(backstory.draft_look(llm, path, None)) == "Lean and weathered."
    assert len(llm.calls) == 2 and llm.calls[0]["max_tokens"] >= 4000
    assert llm.calls[0]["effort_override"] == "none"
    blank = Llm("", "  ")
    with pytest.raises(RuleError):
        asyncio.run(backstory.draft_look(blank, path, None))
    assert len(blank.calls) == 2


def test_an_idea_is_rewritten_in_full_and_no_idea_asks_plainly() -> None:
    path = _served()
    llm = Llm("Ash, a lean spacer with a cybernetic eye, keeps to the shadows.")
    asyncio.run(backstory.draft_look(llm, path, None, "  cyber eye, quiet  "))
    ask = llm.calls[0]["messages"][0].text
    assert "cyber eye, quiet" in ask and "Rewrite it in full" in ask
    asyncio.run(backstory.draft_term(llm, path, 1, None, ""))
    assert llm.calls[1]["messages"][0].text == "Write the note on term 1."
    path.step = Step.DONE
    asyncio.run(backstory.draft(llm, path, "Grew up poor."))
    assert "Grew up poor." in llm.calls[2]["messages"][0].text


def test_an_associate_is_drafted_from_the_event_that_brought_them() -> None:
    path = _served()
    path.log.append({"what": "event", "roll": 8, "text": "You pull a pilot from a wreck."})
    path.associates.append({"kind": "ally", "note": "Navy event 8"})
    # A later event with the same roll is not theirs once entries carry their source.
    path.log.append(
        {"what": "event", "roll": 8, "text": "A quiet posting.", "source": "Army event 8"}
    )
    llm = Llm("Tamsin Vey, a salvage pilot: owes Ash her life.")
    told = asyncio.run(backstory.draft_associate(llm, path, len(path.associates) - 1, None))
    assert told == "Tamsin Vey, a salvage pilot: owes Ash her life."
    system = llm.calls[0]["system"]
    assert "pull a pilot from a wreck" in system and "new Ally" in system
    assert "at real cost" in system
    long = "A wiry old smuggler with debts. " * 40
    assert len(asyncio.run(backstory.draft_associate(Llm(long), path, 0, None, "a smuggler"))) <= (
        backstory.ABOUT_MAX
    )


def test_an_open_event_is_the_associates_origin() -> None:
    path = _served()
    path.pending.append({"kind": "event", "source": "Navy event 5", "text": "A duel of wits."})
    path.associates.append({"kind": "rival", "note": "Navy event 5"})
    llm = Llm("Quorra Dask, a rival officer: never forgave the loss.")
    asyncio.run(backstory.draft_associate(llm, path, len(path.associates) - 1, None))
    assert "A duel of wits." in llm.calls[0]["system"]


def test_an_associate_draft_needs_an_associate() -> None:
    llm = Llm()
    path = _served()
    with pytest.raises(RuleError):
        asyncio.run(backstory.draft_associate(llm, path, len(path.associates), None))
    assert llm.calls == []


def test_an_associate_finds_its_own_logged_event_among_same_rolls() -> None:
    path = _served()
    path.log += [
        {"what": "event", "text": "Rescued a stranded crew.", "source": "life events 8"},
        {"what": "event", "roll": 8, "text": "A dull term.", "source": "Navy event 8"},
    ]
    path.associates.append({"kind": "contact", "note": "life events 8"})
    llm = Llm("Quorra Lane, a freighter mate: remembers the rescue.")
    asyncio.run(backstory.draft_associate(llm, path, len(path.associates) - 1, None))
    system = llm.calls[0]["system"]
    assert "Rescued a stranded crew." in system and "A dull term." not in system.split("What")[0]


def test_a_term_note_drafted_before_stay_or_leave_is_told_the_choice_is_open() -> None:
    path = _served()
    llm = Llm()
    asyncio.run(backstory.draft_term(llm, path, 1, None))
    assert "still under way" in llm.calls[0]["system"]
    path.skill_roll("personal_development", 1)
    assert path.step is Step.TERM_END
    llm = Llm()
    asyncio.run(backstory.draft_term(llm, path, 1, None))
    system = llm.calls[0]["system"]
    assert "not yet decided" in system and "don't say they left" in system
    assert "only the entries after it" in system  # an event's branches aren't facts
    path.term["must_stay"] = True
    asyncio.run(backstory.draft_term(llm, path, 1, None))
    assert "keep them in the career" in llm.calls[1]["system"]
    path.stay()
    asyncio.run(backstory.draft_term(llm, path, 2, None))
    assert "hasn't begun" in llm.calls[2]["system"]
    asyncio.run(backstory.draft_term(llm, path, 1, None))
    assert "they stayed on in the career" in llm.calls[3]["system"]
    path.continue_career()
    asyncio.run(backstory.draft_term(llm, path, 2, None))
    assert "still under way" in llm.calls[4]["system"]


def test_a_term_note_drafted_after_leaving_reads_what_came_after() -> None:
    path = _served()
    path.skill_roll("personal_development", 1)
    path.leave()
    llm = Llm()
    asyncio.run(backstory.draft_term(llm, path, 1, None))
    system = llm.calls[0]["system"]
    assert "Term 1 is over; the record says" in system and "left Spacers" in system


def test_an_adjustment_tells_the_model_what_changed() -> None:
    line = backstory._entry(
        {"term": 1, "what": "adjusted", "kind": "lose_benefit", "args": {"count": 1}}
    )
    assert line == "adjusted (kind: lose_benefit; args: count=1)"


def test_each_appearance_draft_starts_from_a_fresh_random_look() -> None:
    path = _served()
    llm = Llm()
    asyncio.run(backstory.draft_look(llm, path, None, rng=random.Random(1)))
    asyncio.run(backstory.draft_look(llm, path, None, rng=random.Random(2)))
    first, second = (c["system"] for c in llm.calls)
    assert "drawn at random" in first and "- hair colour: " in first and "- clothes: " in first
    assert first != second  # two Travellers, two looks
    assert "stock look" in first


def test_a_look_draws_one_point_from_every_pool_and_repeats_for_a_seed() -> None:
    drawn = looks.starting_points(random.Random(7))
    assert drawn == looks.starting_points(random.Random(7))
    assert [line.split(":")[0] for line in drawn.splitlines()] == [
        f"- {name}" for name in looks._POOLS
    ]
