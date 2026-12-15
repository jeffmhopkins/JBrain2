"""The table: every change to a game goes through the engine and the pending decision, so a
model or the owner can only choose, never write a number (SCIFI_RPG_PLAN §4, §11)."""

from __future__ import annotations

import copy
import random
from datetime import UTC, datetime
from typing import Any

import pytest

from jbrain.rpg.engine import new_character, new_ship
from jbrain.rpg.sheet import transcript_text
from jbrain.rpg.table import (
    NARRATION_MAX,
    StalePendingError,
    Table,
    TableError,
    new_state,
    taken_back,
    tidy,
)

AT = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)


def sheet(name: str, playbook: str, actions: dict[str, int]) -> dict[str, Any]:
    return new_character(name, playbook, actions, (playbook,)).to_dict()


def seats(s1: str = "owner", s2: str = "persona") -> list[dict[str, Any]]:
    return [
        {"seat": "gm", "kind": "persona", "persona": "jerv"},
        {
            "seat": "s1",
            "kind": s1,
            "character_id": 1,
            "sheet": sheet("Rook", "Pilot", {"fly": 2, "scan": 2, "sneak": 2, "charm": 1}),
            **({"persona": "crew"} if s1 == "persona" else {}),
        },
        {
            "seat": "s2",
            "kind": s2,
            "character_id": 2,
            "sheet": sheet("Vex", "Muscle", {"fight": 2, "wreck": 2, "lead": 2, "sense": 1}),
            **({"persona": "crew"} if s2 == "persona" else {}),
        },
        {"seat": "s3", "kind": "empty"},
        {"seat": "s4", "kind": "empty"},
    ]


def table(seed: int = 1, **kw: str) -> Table:
    state = new_state(
        title="The Lantern job",
        seats=seats(**kw),
        ship=new_ship("The Magpie", {"drive": 2, "comms": 1, "weapons": 1}).to_dict(),
        clocks=[],
        now=AT,
    )
    return Table(state, [], rng=random.Random(seed), now=lambda: AT)


def rolled(t: Table, seat: str, outcome: str, **choose: Any) -> dict[str, Any]:
    """Roll for `seat` with seeds until the engine gives `outcome`."""
    for seed in range(500):
        trial = Table(copy.deepcopy(t.state), list(t.transcript), rng=random.Random(seed))
        trial.choose(seat, None, **choose)
        if trial.state["table"]["open_roll"]["outcome"] == outcome:
            t.rng = random.Random(seed)
            t.choose(seat, None, **choose)
            return t.state["table"]["open_roll"]
    raise AssertionError(f"no seed rolls {outcome}")


def test_a_new_state_has_every_contract_key() -> None:
    t = table()
    for key in ("version", "scene", "spotlight", "seats", "clocks", "ship", "pending", "queued"):
        assert key in t.state
    assert t.state["budget"]["turn_cap"] == 120 and t.state["pending"] is None
    assert t.actor() == ("gm", None)
    assert [s["seat"] for s in t.crew()] == ["s1", "s2"]


def test_the_spotlight_waits_on_a_seat_and_moves_round_the_crew() -> None:
    t = table()
    t.frame_scene("Dock nine", "The airlock hisses.")
    assert t.transcript[0]["t"] == "scene" and t.state["scene"]["number"] == 1
    assert "Vex" in t.spotlight("s2", "The door is jammed.")
    assert t.actor() == ("persona", "s2")
    assert t.next_in_round() == "s1"
    pending_id = t.state["pending"]["id"]
    with pytest.raises(StalePendingError):
        t.move("s2", "I kick it", "stale")
    with pytest.raises(StalePendingError):
        t.move("s1", "I fly", pending_id)
    with pytest.raises(TableError, match="Say what"):
        t.move("s2", "  ", pending_id)
    t.move("s2", "I kick it.", pending_id)
    assert t.transcript[-1] == {
        "t": "speech",
        "seat": "s2",
        "text": "I kick it.",
        "at": AT.isoformat(),
    }
    assert t.actor() == ("gm", None)
    with pytest.raises(TableError, match="not a filled crew seat"):
        t.spotlight("s3")
    with pytest.raises(TableError, match="no seat"):
        t.spotlight("s9")
    with pytest.raises(TableError, match="title"):
        t.frame_scene(" ", "x")


def test_a_roll_is_checked_then_rolled_by_the_engine_for_a_persona() -> None:
    t = table()
    with pytest.raises(TableError, match="no action"):
        t.call_for_roll("s2", "dance", "risky", "standard", "why")
    with pytest.raises(TableError, match="Position"):
        t.call_for_roll("s2", "wreck", "awful", "standard", "why")
    with pytest.raises(TableError, match="Say why"):
        t.call_for_roll("s2", "wreck", "risky", "standard", " ")
    t.call_for_roll("s2", "wreck", "risky", "standard", "a heavy door", bargain="noise")
    pending = t.state["pending"]
    assert pending["options"]["trade"] == ["effect", "position"]
    assert pending["options"]["help_offers"] == ["s1"] and pending["options"]["bargain"] == "noise"
    with pytest.raises(TableError, match="not both"):
        t.choose("s2", None, push=True, bargain=True)
    with pytest.raises(TableError, match="Trade"):
        t.choose("s2", None, trade="sideways")
    with pytest.raises(TableError, match="helper"):
        t.choose("s2", None, help_from="s2")
    assert t.choose("s2", None, push=True, trade="effect") == "rolled"
    roll = next(e for e in reversed(t.transcript) if e["t"] == "roll")
    assert roll["picked_by"] == "engine" and roll["pushed"]
    assert roll["position"] == "desperate" and roll["effect"] == "great"
    assert t.character("s2").stress == 2
    # A desperate roll marks experience on its attribute; the engine's roll is logged.
    assert t.character("s2").xp["prowess"] == 1
    assert t.roll_log and t.roll_log[0]["action"] == "wreck"
    assert t.state["pending"] is None


def test_no_bargain_without_an_offer_and_no_trade_off_the_end() -> None:
    t = table()
    t.call_for_roll("s2", "wreck", "desperate", "great", "why")
    assert t.state["pending"]["options"]["trade"] == ["position"]
    with pytest.raises(TableError, match="no bargain"):
        t.choose("s2", None, bargain=True)
    with pytest.raises(TableError, match="no worse position"):
        t.choose("s2", None, trade="effect")


def test_consequences_are_capped_by_the_roll_and_resisting_lessens_them() -> None:
    t = table()
    with pytest.raises(TableError, match="No roll is open"):
        t.inflict_harm("s2", 1, "cut")
    t.create_clock("Patrol", 6)
    t.call_for_roll("s2", "fight", "risky", "standard", "a guard")
    opened = rolled(t, "s2", "bad")
    assert opened["cap"] == 2
    with pytest.raises(TableError, match="allows 2 more"):
        t.inflict_harm("s2", 3, "shot")
    with pytest.raises(TableError, match="description"):
        t.inflict_harm("s2", 1, " ")
    with pytest.raises(TableError, match="attribute"):
        t.inflict_harm("s2", 1, "cut", "luck")
    t.tick_clock("c1", 1, "consequence")
    assert t.state["clocks"][0]["filled"] == 1
    assert "may resist" in t.inflict_harm("s2", 1, "split lip")
    assert t.state["pending"]["roll"] == "resist" and t.actor() == ("persona", "s2")
    assert t.resist_choice("s2", None, False) == "applied"
    assert t.character("s2").harm[1] == ["split lip"]
    with pytest.raises(TableError, match="allows 0 more"):
        t.tick_clock("c1", 1, "consequence")


def test_a_roll_that_cost_nothing_is_refused_once_before_moving_on() -> None:
    t = table()
    t.create_clock("Patrol", 6)
    t.call_for_roll("s2", "fight", "risky", "standard", "a guard")
    rolled(t, "s2", "bad")
    with pytest.raises(TableError, match="came up bad and has cost nothing"):
        t.spotlight("s1")
    assert t.state["pending"] is None
    # Told once, the GM may move on: the story can pay a cost no tool names.
    assert "Wait for their move" in t.spotlight("s1")
    t.move("s1", "I cover the door.")
    t.call_for_roll("s2", "fight", "risky", "standard", "a second guard")
    rolled(t, "s2", "partial")
    t.tick_clock("c1", 1, "consequence")
    assert "is asked to roll" in t.call_for_roll("s2", "fight", "risky", "standard", "a third")
    rolled(t, "s2", "bad")
    # The runner's own fallback hand-off is never refused.
    assert "Wait for their move" in t.spotlight("s1", unpaid=True)
    t.move("s1", "I run.")
    t.create_clock("The vault", 6, "goal")
    t.call_for_roll("s2", "fight", "risky", "standard", "the last guard")
    rolled(t, "s2", "success")
    with pytest.raises(TableError, match=r"moved a goal on \(c2 The vault\)") as told:
        t.spotlight("s1")
    assert "cost nothing" not in str(told.value)
    assert "The vault: " in t.tick_clock("c2", 1, "progress")
    t.spotlight("s1")


def test_resisting_takes_a_level_off_and_costs_stress() -> None:
    t = table(seed=4)
    t.call_for_roll("s2", "fight", "desperate", "standard", "a mob")
    rolled(t, "s2", "bad")
    t.inflict_harm("s2", 2, "broken arm", "prowess")
    assert t.resist_choice("s2", None, True) == "rolled"
    resist = next(e for e in t.transcript if e.get("roll") == "resist")
    assert resist["picked_by"] == "engine"
    harm = t.character("s2").harm
    assert harm[2] == [] and (harm[1] == ["broken arm"] or resist["outcome"] == "critical")
    # The screen is told the real change: from 0, a critical clears nothing.
    paid = next(
        e for e in t.transcript if e["t"] == "change" and e["detail"].get("why") == "resist"
    )
    assert paid["detail"]["by"] == t.character("s2").stress


def test_progress_ticks_once_and_only_as_far_as_the_roll_earned() -> None:
    t = table()
    t.create_clock("Hack the vault", 8, "goal")
    with pytest.raises(TableError, match="Progress comes"):
        t.tick_clock("c1", 1, "progress")
    t.call_for_roll("s2", "wreck", "risky", "standard", "vault door")
    opened = rolled(t, "s2", "success")
    assert opened["progress"] == 3 and opened["cap"] == 0
    with pytest.raises(TableError, match="at most 3"):
        t.tick_clock("c1", 4, "progress")
    assert t.tick_clock("c1", 3, "progress") == "Hack the vault: 3/8."
    with pytest.raises(TableError, match="once per roll"):
        t.tick_clock("c1", 1, "progress")
    with pytest.raises(TableError, match="consequence or"):
        t.tick_clock("c1", 1, "luck")
    with pytest.raises(TableError, match="no clock"):
        t.tick_clock("c9", 1, "progress")


def test_the_hull_is_a_clock_and_a_full_clock_takes_no_more() -> None:
    t = table()
    t.create_clock("Tiny", 4)
    t.state["clocks"][0]["filled"] = 4
    t.call_for_roll("s2", "fly", "desperate", "standard", "a rock")
    rolled(t, "s2", "bad")
    with pytest.raises(TableError, match="already full"):
        t.tick_clock("c1", 1, "consequence")
    with pytest.raises(TableError, match="at least one"):
        t.tick_clock("hull", 0, "consequence")
    assert t.tick_clock("hull", 2, "consequence") == "Hull: 2/6."
    assert t.state["ship"]["hull"]["filled"] == 2


def test_an_edge_worsens_the_next_roll() -> None:
    t = table()
    t.call_for_roll("s2", "fight", "risky", "standard", "a guard")
    rolled(t, "s2", "bad")
    with pytest.raises(TableError, match="position or effect"):
        t.edge("s2", "luck")
    t.edge("s2", "position")
    t.edge("s2", "effect")
    t.call_for_roll("s2", "fight", "risky", "standard", "again")
    assert t.state["pending"]["position"] == "desperate"
    assert t.state["pending"]["effect"] == "limited"


def test_the_owner_picks_his_own_dice() -> None:
    t = table()
    t.call_for_roll("s1", "fly", "risky", "standard", "asteroids")
    assert t.actor() == ("owner", "s1")
    pending_id = t.state["pending"]["id"]
    assert t.choose("s1", pending_id, help_from="s2") == "pick"
    pending = t.state["pending"]
    assert pending["stage"] == "pick" and pending["pool"] == 3 and pending["picks"] == 3
    hidden = t.deal()
    assert len(hidden.boards) == 3 and sorted(hidden.boards[0]) == [1, 2, 3, 4, 5, 6]
    for _ in hidden.boards:
        hidden.pick(hidden.boards[len(hidden.picked)].index(6))
    t.finish_pick(hidden)
    roll = next(e for e in reversed(t.transcript) if e["t"] == "roll")
    assert roll["picked_by"] == "owner" and roll["outcome"] == "critical" and roll["helped"]
    assert t.character("s2").stress == 1
    # The owner's own dice are not the engine's, so nothing goes to the roll log.
    assert t.roll_log == []
    with pytest.raises(StalePendingError):
        t.finish_pick(hidden)
    with pytest.raises(StalePendingError):
        t.deal()


def test_the_owner_resists_with_his_own_dice() -> None:
    t = table()
    t.call_for_roll("s1", "fly", "risky", "standard", "asteroids")
    t.choose("s1", None)
    hidden = t.deal()
    for _ in hidden.boards:
        hidden.pick(hidden.boards[len(hidden.picked)].index(1))
    t.finish_pick(hidden)
    t.inflict_harm("s1", 2, "whiplash", "insight")
    pending_id = t.state["pending"]["id"]
    assert t.resist_choice("s1", pending_id, True) == "pick"
    assert t.state["pending"]["pool"] == 1
    hidden = t.deal()
    hidden.pick(hidden.boards[0].index(6))
    t.finish_pick(hidden)
    assert t.character("s1").harm[1] == ["whiplash"]
    assert t.character("s1").stress == 0
    paid = next(
        e for e in t.transcript if e["t"] == "change" and e["detail"].get("why") == "resist"
    )
    assert paid["detail"]["by"] == 0


def test_a_persona_asking_the_owner_for_help_waits_on_him() -> None:
    t = table()
    t.call_for_roll("s2", "fight", "risky", "standard", "the guard")
    assert t.choose("s2", None, help_from="s1") == "help"
    assert t.actor() == ("owner", "s1") and t.state["pending"]["type"] == "help"
    help_id = t.state["pending"]["id"]
    with pytest.raises(StalePendingError):
        t.answer_help("s1", "stale", True)
    assert t.answer_help("s1", help_id, True) == "rolled"
    roll = next(e for e in reversed(t.transcript) if e["t"] == "roll")
    assert roll["helped"] and t.character("s1").stress == 1


def test_a_refused_helper_leaves_a_badly_hurt_character_unable_to_act() -> None:
    t = table()
    t.seat("s2")["sheet"]["harm"] = {"1": [], "2": [], "3": ["shattered leg"]}
    t.call_for_roll("s2", "fight", "risky", "standard", "the guard")
    with pytest.raises(TableError, match="without help"):
        t.choose("s2", None)
    t.choose("s2", None, help_from="s1")
    assert t.answer_help("s1", None, False) == "refused"
    assert t.state["pending"] is None


def test_purse_xp_engagement_and_the_ends() -> None:
    t = table()
    assert t.purse("gain", 5) == "The crew has 5 credits and 0 heat."
    with pytest.raises(TableError, match="credits"):
        t.purse("spend", 9)
    t.purse("heat", 2)
    with pytest.raises(TableError, match="Gain or spend"):
        t.purse("steal", 1)
    assert "marks resolve" in t.mark_xp("s1", "resolve")
    with pytest.raises(TableError, match="Experience"):
        t.mark_xp("s1", "luck")
    assert "Engagement" in t.engagement(1, "a good plan")
    assert t.transcript[-1]["roll"] == "engagement" and t.roll_log
    with pytest.raises(TableError, match="modifier"):
        t.engagement(5, "x")
    with pytest.raises(TableError, match="summary"):
        t.end_scene(" ")
    t.end_scene("They got in.")
    assert t.state["scene"]["summary_so_far"] == "They got in."
    with pytest.raises(TableError, match="summary"):
        t.end_game("")
    t.end_game("They got rich.")
    assert t.ended == "They got rich." and t.transcript[-1]["t"] == "end"


def test_clocks_are_checked_and_capped() -> None:
    t = table()
    with pytest.raises(TableError, match="4, 6, 8 or 12"):
        t.create_clock("x", 5)
    for i in range(12):
        t.create_clock(f"c{i}", 4)
    assert len({c["id"] for c in t.state["clocks"]}) == 12
    with pytest.raises(TableError, match="twelve"):
        t.create_clock("one more", 4)


def test_harm_past_level_three_kills_and_the_dead_take_no_spotlight() -> None:
    t = table()
    t.seat("s2")["sheet"]["harm"] = {"1": [], "2": [], "3": ["burned"]}
    t.call_for_roll("s1", "fly", "desperate", "standard", "the reactor")
    t.choose("s1", None)
    hidden = t.deal()
    for _ in hidden.boards:
        hidden.pick(hidden.boards[len(hidden.picked)].index(1))
    t.finish_pick(hidden)
    t.inflict_harm("s2", 3, "reactor blast")
    t.resist_choice("s2", None, False)
    assert t.character("s2").dead
    with pytest.raises(TableError, match="out of play"):
        t.spotlight("s2")
    with pytest.raises(TableError, match="already dead"):
        t.inflict_harm("s2", 1, "more")
    assert t.next_in_round() == "s1"


def test_a_seat_can_be_taken_and_handed_back() -> None:
    t = table(s1="persona")
    t.take("s1")
    assert t.seat("s1")["kind"] == "owner" and "persona" not in t.seat("s1")
    with pytest.raises(TableError, match="already hold"):
        t.take("s1")
    t.hand("s1", "jerv")
    assert t.seat("s1") | {} == {**t.seat("s1"), "kind": "persona", "persona": "jerv"}
    with pytest.raises(TableError):
        t.take("s3")


def test_threats_fill_as_consequences_and_goals_as_progress() -> None:
    t = table()
    t.create_clock("Patrol", 6)
    t.create_clock("The vault", 8, "goal")
    assert t.state["clocks"][1]["kind"] == "goal"
    with pytest.raises(TableError, match="threat closing in"):
        t.create_clock("x", 4, "mood")
    t.call_for_roll("s2", "wreck", "risky", "standard", "door")
    rolled(t, "s2", "partial")
    with pytest.raises(TableError, match="fills only as a consequence"):
        t.tick_clock("c1", 1, "progress")
    with pytest.raises(TableError, match="a threat"):
        t.tick_clock("hull", 1, "progress")
    with pytest.raises(TableError, match="fills only as progress"):
        t.tick_clock("c2", 1, "consequence")
    t.tick_clock("c2", 2, "progress")
    t.tick_clock("c1", 1, "consequence")
    # A clock from the campaign with no kind takes either.
    t.state["clocks"].append({"id": "t1", "name": "Thread", "segments": 12, "filled": 0})
    t.tick_clock("t1", 1, "consequence")


def test_a_taken_bargain_is_kept_for_the_gm_and_push_is_always_offered() -> None:
    t = table()
    t.seat("s2")["sheet"]["stress"] = 8
    t.call_for_roll("s2", "wreck", "risky", "standard", "door", bargain="you lose the cargo")
    assert t.state["pending"]["options"]["push"] is True
    t.choose("s2", None, bargain=True)
    roll = next(e for e in reversed(t.transcript) if e["t"] == "roll")
    assert roll["bargain_offer"] == "you lose the cargo"
    assert t.state["table"]["open_roll"]["bargain"] == "you lose the cargo"


def test_no_roll_for_the_badly_hurt_with_nobody_left_to_help() -> None:
    t = table()
    t.seat("s1")["sheet"]["dead"] = True
    t.seat("s2")["sheet"]["harm"] = {"1": [], "2": [], "3": ["shattered leg"]}
    with pytest.raises(TableError, match="nobody is left"):
        t.call_for_roll("s2", "fight", "risky", "standard", "x")


def test_a_seat_cannot_change_hands_mid_pick() -> None:
    t = table(s1="owner")
    t.call_for_roll("s1", "fly", "risky", "standard", "rocks")
    t.choose("s1", None)
    with pytest.raises(StalePendingError, match="Finish picking"):
        t.hand("s1", "jerv")
    t.seat("s1")["kind"] = "persona"
    with pytest.raises(StalePendingError, match="Finish picking"):
        t.take("s1")


def test_a_game_saved_after_its_end_stays_ended() -> None:
    t = table()
    t.end_game("Over.")
    again = Table(t.state, t.transcript)
    assert again.ended == "Over."


def test_model_lines_read_like_a_table_not_a_novel() -> None:
    assert tidy('**declare** I slip past. "Ten seconds."', 360) == 'I slip past. "Ten seconds."'
    assert tidy("declare: I run.", 360) == "I run."
    assert tidy("Declared dead, the ship drifts.", 360) == "Declared dead, the ship drifts."
    assert tidy("Declare war on the Synod!", 360) == "Declare war on the Synod!"
    assert tidy("Spotlights sweep the dock.", 360) == "Spotlights sweep the dock."
    assert tidy("I run. Then I hide.", 12) == "I run."
    assert tidy('He says "go." I wait for it.', 13) == 'He says "go."'
    assert tidy("## The vault\n`DELIVERY` waits.", 360) == "The vault\nDELIVERY waits."
    long = "I pull the panel. " + "Then I talk about it at length, " * 30
    assert tidy(long, 120) == "I pull the panel."
    assert tidy('I nod. "Go now." And then I keep on going for a while here', 22) == (
        'I nod. "Go now."'
    )
    assert tidy("word " * 40, 20).endswith("…") and len(tidy("word " * 40, 20)) <= 21
    t = table()
    t.narrate("**Dust** drifts. " + "The hull groans on and on, " * 60)
    said = t.transcript[-1]["text"]
    assert said == "Dust drifts." and len(said) <= NARRATION_MAX


def test_the_owner_talks_on_his_turn_without_ending_it() -> None:
    t = table()
    t.spotlight("s1", "Rook, the guard's waiting.")
    pending = t.state["pending"]["id"]
    with pytest.raises(StalePendingError):
        t.say("s2", "Hey.", pending)
    with pytest.raises(TableError, match="Say something"):
        t.say("s1", " ", pending)
    t.say("s1", "“Evening, officer.”", pending)
    assert t.transcript[-1]["t"] == "speech" and t.transcript[-1]["said"] is True
    assert t.state["pending"]["id"] == pending
    t.move("s1", "I hand over the forged pass.", pending)
    assert t.state["pending"] is None


def test_a_handoff_already_asked_by_name_is_not_asked_twice() -> None:
    # The ask joins the narration before it (one GM speech), so it closes that entry.
    t = table()
    t.narrate("The seal's going. Rook, hold it or run?")
    t.spotlight("s1", "Rook, the seal's going. Hold it or run?")
    assert t.transcript[-1]["text"] == "The seal's going. Rook, hold it or run?"
    # A question to someone else, or no question, still gets the ask.
    t.move("s1", "I hold it.", t.state["pending"]["id"])
    t.narrate("The seal holds. Rook, are you hurt?")
    t.spotlight("s2", "Vex, the door behind you opens.")
    assert t.transcript[-1]["text"].endswith("Vex, the door behind you opens.")
    t.move("s2", "I turn.", t.state["pending"]["id"])
    t.narrate("A drone drifts in.")
    t.spotlight("s1", "Rook, it sees you. Run?")
    assert t.transcript[-1]["text"].endswith("Rook, it sees you. Run?")
    # Only the closing question to that name, whole: one put to Vex, or a name that merely
    # contains it, still leaves Rook's ask to be asked.
    t.move("s1", "I run.", t.state["pending"]["id"])
    t.narrate("Rook covers Vex. Vex, what do you do?")
    t.spotlight("s1", "Rook, and you?")
    assert t.transcript[-1]["text"].endswith("Rook, and you?")
    t.move("s1", "I wait.", t.state["pending"]["id"])
    t.narrate("The Rookery hums. Who goes?")
    t.spotlight("s1", "Rook, you go.")
    assert t.transcript[-1]["text"].endswith("Rook, you go.")
    # The name opening one of the closing sentences is the handoff: game 6
    # doubled "Dave, the crystal's warm ... Push it in blind, or make him talk?"
    t.move("s1", "I go.", t.state["pending"]["id"])
    t.narrate("Rook, the crystal's warm. Push it in blind, or make him talk first?")
    t.spotlight("s1", "Rook, push it in or make him talk?")
    assert "push it in or" not in t.transcript[-1]["text"]
    # Nor does the rest of the crew named after it: Scene 5 asked Mesa "Mesa, ... your pistol
    # and Dave's snub both up: do you answer her?" and then asked her again.
    t.move("s1", "I push.", t.state["pending"]["id"])
    t.narrate("The humming stops. Rook, your pistol and Vex's snub both up: answer her?")
    t.spotlight("s1", "Rook, do you answer her?")
    assert "do you answer her" not in t.transcript[-1]["text"]
    # But not when someone else is spoken to after, or named last in a closing statement.
    for told in (
        "Rook, you're through. Vex, the turret swings your way: fire or duck?",
        "Rook, your shot lands clean. Vex drops behind the crate.",
        "Rook, nice shot. What does Vex do?",
        "Rook, the drone fires. Vex, Rook's hit: drag him or shoot back?",
    ):
        t.move("s1", "I go on.", t.state["pending"]["id"])
        t.narrate(told)
        t.spotlight("s1", "Rook, what now?")
        assert t.transcript[-1]["text"].endswith("Rook, what now?"), told


def test_a_framed_scene_tells_the_gm_not_to_say_it_again() -> None:
    # The model narrated the framing again on its next line ("The humming stops mid-tune"
    # twice in a row).
    t = table()
    said = t.frame_scene("Breakfast", "The mess hall hums.")
    assert "Breakfast" in said and "never say it again" in said


def test_changes_carry_what_the_screen_shows() -> None:
    t = table(seed=4)
    t.create_clock("Hack the vault", 8, "goal")
    assert t.transcript[-1]["detail"] == {"clock": "c1", "name": "Hack the vault", "filled": 0}
    t.call_for_roll("s2", "wreck", "risky", "standard", "vault door")
    rolled(t, "s2", "success")
    t.tick_clock("c1", 2, "progress")
    assert t.transcript[-1]["detail"] == {
        "clock": "c1",
        "name": "Hack the vault",
        "ticks": 2,
        "filled": 2,
    }
    t.call_for_roll("s2", "fight", "desperate", "standard", "a mob")
    rolled(t, "s2", "bad")
    t.inflict_harm("s2", 2, "broken arm", "prowess")
    t.resist_choice("s2", None, True)
    stress = next(e for e in reversed(t.transcript) if e.get("kind") == "stress")
    assert stress["detail"]["why"] == "resist" and "by" in stress["detail"]


def test_a_goal_is_never_so_small_one_roll_ends_it() -> None:
    t = table()
    with pytest.raises(TableError, match="at least 6"):
        t.create_clock("Clear the gate", 4, "goal")
    assert "a threat of 4" in t.create_clock("Patrol", 4, "threat")
    assert "a goal of 6" in t.create_clock("Clear the gate", 6, "goal")


def test_a_handoff_told_rather_than_asked_is_not_asked_again() -> None:
    t = table()
    t.narrate("The ring turns.\nNow, Rook, you fly the Magpie. Tell me about your character.")
    t.spotlight("s1", "Rook, introduce yourself.")
    assert "introduce yourself" not in t.transcript[-1]["text"]
    t.move("s1", "I am Rook.", t.state["pending"]["id"])
    t.narrate("Nice. Rook \u2014 you're the pilot. Introduce yourself: looks and bearing.")
    t.spotlight("s1", "Rook, introduce yourself.")
    assert "introduce yourself." not in t.transcript[-1]["text"]
    t.move("s1", "I am Rook.", t.state["pending"]["id"])
    t.narrate(
        "Rook \u2014 courier runs, vacc suit training.\n\n"
        "And now, Rook \u2014 same question. Who are you, and why here?"
    )
    t.spotlight("s1", "Rook, same question: who are you?")
    assert "who are you" not in t.transcript[-1]["text"]
    t.move("s1", "I am Rook.", t.state["pending"]["id"])
    t.narrate("Vex, noted.\nRook, your turn. Ex-navy, two sidearms. Who are you, and why here?")
    t.spotlight("s1", "Rook, introduce yourself.")
    assert "introduce yourself" not in t.transcript[-1]["text"]
    t.move("s1", "I shoot.", t.state["pending"]["id"])
    t.narrate("Rook, your round takes the guard. He drops behind the crates. The hall goes quiet.")
    t.spotlight("s1", "Rook, he's down. Push on or search him?")
    assert t.transcript[-1]["text"].endswith("Rook, he's down. Push on or search him?")
    # Telling what Rook did is not speaking to him, and a question someone else asks or a
    # name in passing is not a handoff: he still gets the ask.
    for told in (
        "Rook cuts the seal. The vault is dark. Did the drone see?",
        "Rook cuts the seal. The broker frowns: 'Where is the rest?'",
        "Behind Rook, the hatch seals. The guard waves.",
        "The guard turns to Rook, hand on her pistol.",
        "Vex fires. And Rook, ducking low, reaches the door. What now?",
        "The hull groans. Finally Rook, exhausted, slumps. Does the ship hold?",
        "Then Rook Vance, the pilot, banks hard. The ship shakes.",
    ):
        t.move("s1", "I go on.", t.state["pending"]["id"])
        t.narrate(told)
        t.spotlight("s1", "Rook, what now?")
        assert t.transcript[-1]["text"].endswith("Rook, what now?"), told

    t.move("s1", "I wave.", t.state["pending"]["id"])
    t.narrate("Rook waves from the hatch.")
    t.spotlight("s1", "Rook, the guard waves back. Go in?")
    assert t.transcript[-1]["text"].endswith("Rook, the guard waves back. Go in?")


def test_back_to_back_gm_lines_are_one_speech_until_saved() -> None:
    t = table()
    t.frame_scene("Breakfast", "The mess hall hums.")
    t.narrate("A Bwap asks for volunteers.")
    said = [e for e in t.transcript if e["t"] == "narration"]
    assert [e["text"] for e in said] == ["The mess hall hums.\n\nA Bwap asks for volunteers."]
    # What was saved and streamed is never rewritten: the next line is its own entry.
    t.sealed = len(t.transcript)
    before = len(t.transcript)
    t.narrate("He waits.")
    assert t.transcript[-1]["text"] == "He waits." and len(t.transcript) == before + 1
    # The model's thinking between two of its lines, when shown, never splits them.
    t.thought("gm", "gm", "Then the wait.", "medium")
    t.narrate("He waits.")
    assert (
        t.transcript[-2]["text"] == "He waits.\n\nHe waits." and t.transcript[-1]["t"] == "thought"
    )
    t.thought("gm", "gm", "x" * 20_000, "medium")
    assert len(t.transcript[-1]["text"]) == 12_001 and t.transcript[-1]["text"].startswith("…")
    del t.transcript[-3:]
    t.narrate("He waits.")
    # Past twice the cap a line starts its own entry, so no entry outgrows a transcript window.
    t.narration_max = 4
    t.narrate("Wait")
    assert len(t.transcript) == before + 2


def test_the_gm_takes_back_its_last_words_but_never_the_dice() -> None:
    t = table()
    t.frame_scene("Dock nine", "The airlock hisses.")
    t.spotlight("s1", "Rook, the door?")
    t.move("s1", "I swing at the guard.", t.state["pending"]["id"])
    t.sealed = len(t.transcript)
    t.narrate("Vex catches your arm before the blow lands.")
    # The GM's thinking between its words is passed over, never taken back or left standing.
    t.thought("gm", "gm", "Vex should react.", "medium")
    t.spotlight("s1", "Rook, what now?")
    t.sealed = len(t.transcript)
    t.talk("s1", "wait, that skipped my swing", "gm")
    with pytest.raises(StalePendingError, match="your move"):
        t.take_back("s2", "skipped the swing")
    with pytest.raises(TableError, match="what was wrong"):
        t.take_back("s1", "  ")
    # Thinking in between never splits the GM's words: the ask joins them, and both come back.
    words = [i for i, e in enumerate(t.transcript) if "Vex catches" in str(e.get("text"))]
    assert "Rook, what now?" in t.transcript[words[0]]["text"]
    assert t.take_back("s1", "I resolved Vex instead of your swing.") == words
    assert t.transcript[-1]["t"] == "retract" and t.transcript[-1]["of"] == words
    assert t.pending is None and t.actor() == ("gm", None) and "s1" in t.state["table"]["round"]
    assert taken_back(t.transcript) == set(words)
    text = transcript_text(t.state, t.transcript, 10_000)
    assert "Vex catches your arm" not in text and "I swing at the guard" in text
    assert "took back what it last said, at the player's word: I resolved Vex" in text
    # What stands last is what was said before the struck words, never them or the retract.
    assert t.last_live() == t.transcript[-2] and t.transcript[-2]["t"] == "talk"
    assert "Vex should react" not in text
    t.narrate("Your fist cracks into the guard's jaw.")
    t.spotlight("s1", "Rook, what now?")
    # A second take-back reaches only words said since the first.
    redo = len(t.transcript) - 1
    assert t.take_back("s1", "Wrong again.") == [redo]
    # A roll is not words: it stands, and nothing after it but words comes back.
    t.spotlight("s2", "Vex?")
    t.move("s2", "I shove him.", t.state["pending"]["id"])
    t.call_for_roll("s1", "fight", "risky", "standard", "Rook hits")
    with pytest.raises(StalePendingError):
        t.take_back("s1", "no")


def test_nothing_comes_back_when_the_gm_s_last_move_was_not_words() -> None:
    t = table()
    t.frame_scene("Dock nine", "")
    t.spotlight("s1", "")
    with pytest.raises(TableError, match="not words"):
        t.take_back("s1", "The scene was wrong.")


def test_the_room_the_crew_is_in_is_never_framed_again() -> None:
    t = table()
    t.frame_scene("Bay Two", "The bay is dark.")
    with pytest.raises(TableError, match="already in 'bay two'"):
        t.frame_scene("bay two", "The bay is dark again.")
    assert t.state["scene"]["number"] == 1
    assert "Scene 2" in t.frame_scene("Reception", "One light over the desk.")
    # Once the scene is closed, the same place after a jump in time is a new scene.
    t.end_scene("They wait.")
    assert "Scene 3" in t.frame_scene("Reception", "Two hours later.")
    # The first scene may share the game's own title.
    fresh = table()
    fresh.state["scene"]["title"] = "The Lantern job"
    assert "Scene 1" in fresh.frame_scene("The Lantern job", "Dock nine.")


def test_narration_keeps_the_model_s_own_notes_and_repeats_off_the_table() -> None:
    t = table()
    t.narrate(
        "I'll read the adventure sections covering the top level before I narrate Nova's move."
        "\n\nThe pinnace's hatch is cold.\nplaceholder"
    )
    assert t.transcript[-1]["text"] == "The pinnace's hatch is cold."
    # Only the planning sentence goes; the narration after it on the line stays.
    t.sealed = len(t.transcript)
    t.narrate("I'll check the rules for zero-G. Nova pushes off the bulkhead.")
    assert t.transcript[-1]["text"] == "Nova pushes off the bulkhead."
    # A note to itself about the book goes with what led up to it.
    t.sealed = len(t.transcript)
    t.narrate(
        "That's a map. The room detail is elsewhere — let me pull the section that describes"
        " the ring's rooms.\n\nNova's eye finds nothing but black glass."
    )
    assert t.transcript[-1]["text"] == "Nova's eye finds nothing but black glass."
    t.sealed = len(t.transcript)
    t.narrate("Now I check the book's notes on her. Nova shrugs.")
    assert t.transcript[-1]["text"] == "Nova shrugs."
    t.sealed = len(t.transcript)
    said = 'Tate says, "Let me read the book of lading first."'
    t.narrate(said)
    assert t.transcript[-1]["text"] == said, "someone's quoted words stay whole"
    t.sealed = len(t.transcript)
    single = "Haris leans back. 'Let me check my notes,' he says. 'Your section is empty.'"
    t.narrate(single)
    assert t.transcript[-1]["text"] == single, "single quotes are someone's words too"
    # Typographic apostrophes are not quotes; plain narration before a note stays.
    t.sealed = len(t.transcript)
    t.narrate("That’s a map. Let me pull the section on the ring’s rooms. Rain hammers the hull.")
    assert t.transcript[-1]["text"] == "Rain hammers the hull."
    t.sealed = len(t.transcript)
    t.narrate("Dr. Vey nods. I'll check the book's notes on him. Nova waits.")
    assert t.transcript[-1]["text"] == "Dr. Vey nods. Nova waits."
    t.sealed = len(t.transcript)
    t.narrate("Right behind you, the door opens. Let me check my notes. Rain.")
    assert t.transcript[-1]["text"] == "Right behind you, the door opens. Rain."
    # A long sentence before the note is narration, and stays; only the note goes.
    t.sealed = len(t.transcript)
    t.narrate(
        "The corridor bends past three sealed hatches, each scorched around its frame."
        " I'll check the adventure's section on the ring. The lights die."
    )
    assert t.transcript[-1]["text"] == (
        "The corridor bends past three sealed hatches, each scorched around its frame."
        " The lights die."
    )
    n = len(t.transcript)
    t.narrate("placeholder")
    assert len(t.transcript) == n
    log = "The power log lists this terminal, the bridge boards and the main laboratory's computer."
    t.sealed = len(t.transcript)
    t.narrate(log)
    t.purse("gain", 1)
    t.sealed = len(t.transcript)
    t.narrate(log)
    assert [e.get("text") for e in t.transcript].count(log) == 1
    # A short handoff may come again.
    t.narrate("Rook, what now?")
    t.sealed = len(t.transcript)
    t.narrate("Rook, what now?")
    assert t.transcript[-1]["text"] == "Rook, what now?" and t.transcript[-2]["t"] == "narration"
