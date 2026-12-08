"""The RPG's rules engine: every number moves through it, and illegal moves are refused."""

import random

import pytest

from jbrain.rpg import engine as e
from jbrain.rpg.engine import Effect, Outcome, Position, RuleError

PLAYBOOKS = ("Pilot", "Mechanic")


class Fixed(random.Random):
    """A die that rolls the faces it is given, in order."""

    def __init__(self, *faces: int) -> None:
        super().__init__(0)
        self.faces = list(faces)

    def randint(self, a: int, b: int) -> int:
        return self.faces.pop(0)


def rook(**dots: int) -> e.Character:
    base = {"fly": 2, "scan": 1, "sneak": 1, "fight": 1, "bargain": 1, "charm": 1}
    return e.new_character("Rook", "Pilot", {**base, **dots}, PLAYBOOKS)


def test_a_starting_character_spends_seven_dots_none_above_two() -> None:
    c = rook()
    assert c.rating("Fly") == 2 and c.rating("hack") == 0
    assert sum(c.actions.values()) == 7 and set(c.actions) == set(e.ACTIONS)
    assert e.attribute_rating(c, "prowess") == 3
    assert e.attribute_rating(c, "insight") == 1
    with pytest.raises(RuleError, match="7 action dots"):
        e.new_character("X", "Pilot", {"fly": 2}, PLAYBOOKS)
    with pytest.raises(RuleError, match="0 to 2"):
        e.new_character("X", "Pilot", {"fly": 3, "scan": 2, "hack": 2}, PLAYBOOKS)
    with pytest.raises(RuleError, match="not a playbook"):
        e.new_character("X", "Bard", {"fly": 2}, PLAYBOOKS)
    with pytest.raises(RuleError, match="needs a name"):
        e.new_character(" ", "Pilot", {"fly": 2}, PLAYBOOKS)
    with pytest.raises(RuleError, match="no action called"):
        e.new_character("X", "Pilot", {"dance": 2}, PLAYBOOKS)
    with pytest.raises(RuleError, match="given twice"):
        e.new_character("X", "Pilot", {"fly": 2, "Fly": 0}, PLAYBOOKS)
    with pytest.raises(RuleError, match="0 to 2"):
        e.new_character("X", "Pilot", {"fly": True}, PLAYBOOKS)
    with pytest.raises(RuleError, match="no attribute"):
        e.attribute_rating(c, "charisma")


def test_a_character_round_trips_through_its_dict() -> None:
    c = rook()
    c.stress, c.trauma, c.harm[2] = 4, ["cold"], ["cracked ribs"]
    c.xp["insight"], c.abilities = 3, ["Slipstream"]
    back = e.Character.from_dict(c.to_dict())
    assert back == c
    assert e.Character.from_dict(
        {"name": "N", "playbook": "Pilot", "actions": {"fly": 1}}
    ).harm == {1: [], 2: [], 3: []}


def test_the_dice_keep_the_highest_and_a_zero_pool_the_lowest() -> None:
    assert e.roll(3, Fixed(2, 5, 1)) == e.Dice((2, 5, 1), 5, False)
    zero = e.roll(0, Fixed(6, 6))
    assert zero.kept == 6 and zero.outcome is Outcome.SUCCESS and not zero.critical
    assert e.roll(-1, Fixed(3, 5)).kept == 3
    assert e.roll(2, Fixed(6, 6)).outcome is Outcome.CRITICAL
    assert e.roll(1, Fixed(4)).outcome is Outcome.PARTIAL
    assert e.roll(1, Fixed(3)).outcome is Outcome.BAD
    seeded = [e.roll(4, random.Random(7)).dice for _ in range(2)]
    assert all(1 <= d <= 6 for dice in seeded for d in dice)


def test_position_and_effect_are_named_and_tradeable() -> None:
    assert e.position(" Risky ") is Position.RISKY
    assert e.effect("great") is Effect.GREAT
    with pytest.raises(RuleError):
        e.position("safe")
    with pytest.raises(RuleError):
        e.effect("zero")
    with pytest.raises(RuleError):
        e.effect("huge")
    assert e.trade_for_effect(Position.RISKY, Effect.STANDARD) == (Position.DESPERATE, Effect.GREAT)
    assert e.trade_for_position(Position.RISKY, Effect.STANDARD) == (
        Position.CONTROLLED,
        Effect.LIMITED,
    )
    with pytest.raises(RuleError):
        e.trade_for_effect(Position.DESPERATE, Effect.STANDARD)
    with pytest.raises(RuleError):
        e.trade_for_position(Position.CONTROLLED, Effect.GREAT)


def test_an_action_roll_pays_its_costs_and_builds_its_pool() -> None:
    c, sable = rook(), rook()
    r = e.action_roll(
        c, "fly", Position.RISKY, Effect.STANDARD, Fixed(5, 2, 1, 1), push=True, helper=sable
    )
    assert r.pool == 4 and r.stress_paid == 2 and c.stress == 2 and sable.stress == 1
    assert r.outcome is Outcome.PARTIAL and r.max_severity == 2
    assert r.to_dict()["dice"] == [5, 2, 1, 1]
    assert r.to_dict()["outcome"] == "partial" and r.to_dict()["helped"]
    ok = e.action_roll(c, "fly", Position.DESPERATE, Effect.GREAT, Fixed(6, 1, 1), bargain=True)
    assert ok.pool == 3 and ok.max_severity == 0 and not ok.pushed
    with pytest.raises(RuleError, match="not both"):
        e.action_roll(c, "fly", Position.RISKY, Effect.STANDARD, Fixed(), push=True, bargain=True)
    with pytest.raises(RuleError, match="another crew member"):
        e.action_roll(c, "fly", Position.RISKY, Effect.STANDARD, Fixed(), helper=c)


def test_pushing_into_the_last_box_marks_a_trauma() -> None:
    c, helper = rook(), rook()
    c.stress, helper.stress = 7, 8
    r = e.action_roll(
        c, "fly", Position.RISKY, Effect.STANDARD, Fixed(1, 1, 1, 1), push=True, helper=helper
    )
    assert r.trauma_marked and c.stress == 0 and c.trauma == ["shaken"]
    assert helper.stress == 0 and helper.trauma == ["shaken"]
    assert r.to_dict()["trauma_marked"]


def test_the_owner_picks_hidden_faces_and_every_face_stays_fair() -> None:
    c = rook()
    pool = e.pool_for(c, "fly", push=True)
    assert pool == 3
    hidden = e.hidden_roll(pool, random.Random(3))
    assert all(sorted(b) == [1, 2, 3, 4, 5, 6] for b in hidden.boards)
    with pytest.raises(RuleError, match="Pick every die"):
        hidden.result()
    faces = [hidden.pick(0), hidden.pick(5), hidden.pick(2)]
    assert faces == [hidden.boards[0][0], hidden.boards[1][5], hidden.boards[2][2]]
    with pytest.raises(RuleError, match="Every die"):
        hidden.pick(0)
    dice = hidden.result()
    assert dice.kept == max(faces) and hidden.done
    r = e.action_roll(c, "fly", Position.RISKY, Effect.STANDARD, Fixed(), push=True, picked=dice)
    assert r.dice is dice
    with pytest.raises(RuleError, match="do not match"):
        e.action_roll(c, "fly", Position.RISKY, Effect.STANDARD, Fixed(), picked=dice)
    with pytest.raises(RuleError, match="from 1 to 6"):
        e.hidden_roll(1, random.Random(1)).pick(6)
    zero = e.hidden_roll(0, random.Random(1), sides=12)
    zero.pick(0)
    zero.pick(11)
    assert zero.result().zero_pool and zero.result().kept == min(zero.picked)
    with pytest.raises(RuleError, match="two sides"):
        e.hidden_roll(1, random.Random(1), sides=1)
    # Whichever section is picked, each face comes up as often as any other.
    counts = dict.fromkeys(range(1, 7), 0)
    rng = random.Random(11)
    for _ in range(6000):
        counts[e.hidden_roll(1, rng).pick(0)] += 1
    assert all(900 < n < 1100 for n in counts.values())


def test_harm_shapes_the_roll() -> None:
    c = rook()
    c.harm[1] = ["bruised"]
    r = e.action_roll(c, "fly", Position.RISKY, Effect.STANDARD, Fixed(4, 4))
    assert r.effect is Effect.LIMITED
    c.harm[2] = ["shot"]
    assert e.action_roll(c, "fly", Position.RISKY, Effect.STANDARD, Fixed(4)).pool == 1
    c.harm[3] = ["bleeding out"]
    with pytest.raises(RuleError, match="without help"):
        e.action_roll(c, "fly", Position.RISKY, Effect.STANDARD, Fixed())
    assert e.action_roll(
        c, "fly", Position.RISKY, Effect.STANDARD, Fixed(3, 3), helper=rook()
    ).helped


def test_a_character_out_of_play_cannot_roll_or_resist() -> None:
    c = rook()
    c.dead = True
    with pytest.raises(RuleError, match="out of play"):
        e.action_roll(c, "fly", Position.RISKY, Effect.STANDARD, Fixed())
    with pytest.raises(RuleError, match="out of play"):
        e.resist(c, "prowess", Fixed())
    c.dead, c.trauma = False, ["a", "b", "c", "d"]
    assert c.retired and c.out


def test_the_engagement_roll_sets_the_opening_position() -> None:
    assert e.engagement_roll(1, Fixed(6, 2))[1] is Position.CONTROLLED
    assert e.engagement_roll(0, Fixed(5))[1] is Position.RISKY
    assert e.engagement_roll(-1, Fixed(2, 6))[1] is Position.DESPERATE
    with pytest.raises(RuleError):
        e.engagement_roll(3, Fixed())


def test_consequences_are_capped_by_position() -> None:
    c = rook()
    assert e.inflict_harm(c, 2, "cracked ribs", e.SEVERITY_CAP[Position.RISKY]) == 2
    with pytest.raises(RuleError, match="at most 1"):
        e.inflict_harm(c, 2, "worse", e.SEVERITY_CAP[Position.CONTROLLED])
    with pytest.raises(RuleError, match="at least 1"):
        e.inflict_harm(c, 0, "nothing", 3)
    with pytest.raises(RuleError, match="description"):
        e.inflict_harm(c, 1, " ", 3)


def test_full_harm_levels_spill_upward_and_past_three_kill() -> None:
    c = rook()
    assert [e.inflict_harm(c, 1, f"h{i}", 3) for i in range(3)] == [1, 1, 2]
    assert e.inflict_harm(c, 3, "severe", 3) == 3
    assert e.inflict_harm(c, 3, "fatal", 3) == 4 and c.dead
    with pytest.raises(RuleError, match="already dead"):
        e.inflict_harm(c, 1, "more", 3)


def test_healing_steps_every_harm_down() -> None:
    c = rook()
    c.harm = {1: ["a"], 2: ["b", "c"], 3: ["d"]}
    e.heal(c)
    assert c.harm == {1: ["b", "c"], 2: ["d"], 3: []}


def test_resistance_costs_six_minus_the_best_die_and_a_crit_clears_one() -> None:
    c = rook()
    c.stress = 3
    r = e.resist(c, "prowess", Fixed(2, 4, 1))
    assert (r.stress, c.stress, r.new_trauma) == (2, 5, False)
    crit = e.resist(c, "prowess", Fixed(6, 6, 1))
    assert crit.stress == -1 and c.stress == 4
    c.stress = 0
    e.resist(c, "insight", Fixed(6))
    assert c.stress == 0


def test_overflowing_stress_marks_a_trauma_and_clears_the_track() -> None:
    c = rook()
    c.stress = 8
    r = e.resist(c, "insight", Fixed(1), trauma="reckless")
    assert r.new_trauma and c.stress == 0 and c.trauma == ["reckless"]
    c.stress = 9
    e.resist(c, "insight", Fixed(2))
    assert c.trauma == ["reckless", "shaken"]


def test_clocks_fill_within_their_cap_and_never_overfill() -> None:
    clock = e.new_clock("Corvex patrol", 6)
    assert e.tick(clock, 2, cap=2) == 2
    with pytest.raises(RuleError, match="at most 1"):
        e.tick(clock, 2, cap=1)
    assert e.tick(clock, 9) == 4 and clock.complete
    with pytest.raises(RuleError, match="already full"):
        e.tick(clock, 1)
    assert e.tick(e.new_clock("x", 4), 0) == 0
    with pytest.raises(RuleError, match="backwards"):
        e.tick(e.new_clock("x", 4), -1)
    with pytest.raises(RuleError, match="4, 6, 8 or 12"):
        e.new_clock("x", 5)
    with pytest.raises(RuleError, match="name"):
        e.new_clock(" ", 4)
    assert e.new_clock("arc", 12).segments == 12
    assert e.Clock.from_dict(clock.to_dict()) == clock


def test_progress_scales_by_result_and_effect() -> None:
    assert e.progress_ticks(e.Dice((6, 6), 6, False)) == 5
    assert e.progress_ticks(e.Dice((6,), 6, False), Effect.GREAT) == 4
    assert e.progress_ticks(e.Dice((4,), 4, False), Effect.LIMITED) == 1
    assert e.progress_ticks(e.Dice((1,), 1, False)) == 1
    assert e.progress_ticks(e.Dice((6,), 6, False), Effect.ZERO) == 0


def test_a_vice_clears_stress_from_the_lowest_attribute_and_can_overindulge() -> None:
    c = rook()
    c.stress = 5
    dice, cleared, over = e.indulge_vice(c, Fixed(3))
    assert (dice.kept, cleared, over, c.stress) == (3, 3, False, 2)
    _, cleared, over = e.indulge_vice(c, Fixed(5))
    assert (cleared, over, c.stress) == (2, True, 0)
    assert e.Downtime("reduce_heat") is e.Downtime.REDUCE_HEAT


def test_experience_buys_dots_and_abilities() -> None:
    c = rook()
    with pytest.raises(RuleError, match="not full"):
        e.advance_action(c, "hack")
    assert not e.train(c, "insight")
    assert e.mark_xp(c, "insight", 9)
    e.advance_action(c, "hack")
    assert c.rating("hack") == 1 and c.xp["insight"] == 0
    c.actions["fly"], c.xp["prowess"] = 3, 6
    with pytest.raises(RuleError, match="already at 3"):
        e.advance_action(c, "fly")
    with pytest.raises(RuleError, match="not full"):
        e.advance_playbook(c, "Slipstream", ("Slipstream",))
    e.mark_xp(c, "playbook", 8)
    with pytest.raises(RuleError, match="not an ability"):
        e.advance_playbook(c, "Teleport", ("Slipstream",))
    e.advance_playbook(c, "Slipstream", ("Slipstream",))
    assert c.abilities == ["Slipstream"] and c.xp["playbook"] == 0
    e.mark_xp(c, "playbook", 8)
    with pytest.raises(RuleError, match="already has"):
        e.advance_playbook(c, "Slipstream", ("Slipstream",))
    with pytest.raises(RuleError, match="insight, prowess"):
        e.mark_xp(c, "luck")
    with pytest.raises(RuleError, match="at least 1"):
        e.mark_xp(c, "insight", 0)


def test_the_ship_keeps_credits_and_heat_honest() -> None:
    ship = e.new_ship("The Magpie", {"drive": 2, "comms": 1, "weapons": 1})
    assert ship.hull.segments == 6 and ship.credits == 0
    with pytest.raises(RuleError, match="drive, comms and weapons"):
        e.new_ship("x", {"drive": 4, "comms": 1, "weapons": 1})
    e.gain(ship, 14)
    e.spend(ship, 4)
    assert ship.credits == 10
    with pytest.raises(RuleError, match="has 10 credits"):
        e.spend(ship, 11)
    with pytest.raises(RuleError):
        e.spend(ship, 0)
    with pytest.raises(RuleError):
        e.gain(ship, 0)
    e.add_heat(ship, 12)
    assert ship.heat == e.HEAT_MAX
    with pytest.raises(RuleError):
        e.add_heat(ship, 0)
    assert e.reduce_heat(ship, e.Dice((6,), 6, False)) == 3 and ship.heat == 6
    assert e.Ship.from_dict(ship.to_dict()) == ship


def test_the_credit_names_the_srd_and_its_license() -> None:
    assert "One Seven Design" in e.CREDIT and "Attribution 3.0" in e.CREDIT


def test_the_owner_picks_his_own_resistance_and_vice_dice() -> None:
    rook = e.new_character(
        "Rook", "Pilot", {"fly": 2, "scan": 2, "sneak": 2, "charm": 1}, ("Pilot",)
    )
    rook.stress = 4
    # Prowess (fly, sneak) and insight (scan) and resolve (charm): ratings 2, 1, 1.
    picked = e.hidden_roll(2, random.Random(1))
    for board in picked.boards:
        picked.pick(board.index(5))
    got = e.resist(rook, "prowess", random.Random(0), picked=picked)
    assert got.dice.dice == (5, 5) and got.stress == 1 and rook.stress == 5
    wrong = e.hidden_roll(3, random.Random(1))
    for _board in wrong.boards:
        wrong.pick(0)
    with pytest.raises(RuleError, match="pool of 2"):
        e.resist(rook, "prowess", random.Random(0), picked=wrong)
    vice = e.hidden_roll(1, random.Random(2))
    vice.pick(vice.boards[0].index(3))
    dice, cleared, over = e.indulge_vice(rook, random.Random(0), picked=vice)
    assert dice.kept == 3 and cleared == 3 and not over and rook.stress == 2
