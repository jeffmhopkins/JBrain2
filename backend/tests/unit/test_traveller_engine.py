"""The Traveller engine against hand-worked examples of each rule, with invented characters."""

import random

import pytest

from jbrain.rpg.engine import RuleError
from jbrain.rpg.traveller import aging, combat, dice, healing
from jbrain.rpg.traveller.characteristics import Characteristics, dm, ehex
from jbrain.rpg.traveller.checks import (
    DM,
    Difficulty,
    Outcome,
    check,
    dice_needed,
    difficulty,
    duration_seconds,
    harder,
    hurry,
    opposed,
    outcome,
    task_chain_dm,
    timeframe,
)
from jbrain.rpg.traveller.skills import Skills, armour_skill_dm, split


def body(**over: int) -> Characteristics:
    base = {"STR": 7, "DEX": 9, "END": 8, "INT": 10, "EDU": 6, "SOC": 5}
    return Characteristics.of({**base, **over})


# ---------- dice ----------


@pytest.mark.parametrize(
    ("text", "faces", "total"),
    [
        ("2D", (3, 4), 7),
        ("3D+2", (1, 1, 1), 5),
        ("1D-1", (1,), 0),
        ("2D x 1000", (6, 6), 12_000),
        ("2D×1,000", (1, 2), 3_000),
        ("D", (4,), 4),
        ("3DD", (2, 2, 2), 60),
        ("D3", (5,), 3),
        ("2D3", (1, 4), 3),
        ("D66", (3, 5), 35),
    ],
)
def test_dice_expressions_read_as_the_book_writes_them(text, faces, total) -> None:
    assert dice.read(text, faces).total == total


@pytest.mark.parametrize("bad", ["", "2X", "0D", "21D", "D7", "2D x 0", "2D+"])
def test_bad_dice_expressions_are_refused(bad) -> None:
    with pytest.raises(RuleError):
        dice.parse(bad)


def test_dice_need_the_right_number_of_honest_faces() -> None:
    with pytest.raises(RuleError):
        dice.read("2D", (3,))
    with pytest.raises(RuleError):
        dice.read("1D", (7,))


def test_a_seeded_roll_replays_and_prints_its_expression() -> None:
    a = dice.roll("3D+2", random.Random(5))
    b = dice.roll(dice.parse("3D+2"), random.Random(5))
    assert a == b and a.expr == "3D+2" and len(a.dice) == 3
    assert str(dice.parse("2DD-1 x 10")) == "2DD-1 x 10"
    assert str(dice.parse("d66")) == "D66"


# ---------- characteristics ----------


@pytest.mark.parametrize(
    ("value", "mod"),
    [
        (0, -3),
        (1, -2),
        (2, -2),
        (3, -1),
        (5, -1),
        (6, 0),
        (8, 0),
        (9, 1),
        (11, 1),
        (12, 2),
        (14, 2),
        (15, 3),
        (20, 3),
    ],
)
def test_characteristic_dm_bands(value, mod) -> None:
    assert dm(value) == mod


def test_damage_lowers_the_dm_until_healed_and_shows_in_the_upp() -> None:
    b = body(DEX=10, SOC=11)
    assert b.upp() == "7A8A6B"
    b.lose("DEX", 2)
    assert b.current("DEX") == 8 and b.dm("DEX") == 0 and b.damaged() == ("DEX",)
    assert b.restore("DEX", 5) == 2 and b.dm("DEX") == 1 and not b.damaged()


def test_characteristics_validate_and_round_trip() -> None:
    with pytest.raises(RuleError):
        Characteristics.of({"STR": 7})
    with pytest.raises(RuleError):
        body(STR=16)
    with pytest.raises(RuleError):
        body().lose("CHA", 1)
    with pytest.raises(RuleError):
        dm(-1)
    with pytest.raises(RuleError):
        ehex(40)
    b = body()
    b.lose("end", 3)
    again = Characteristics.from_dict(b.to_dict())
    assert again.full == b.full and again.lost == {"END": 3}
    assert ehex(18) == "J"  # I is skipped


def test_permanent_reduction_never_leaves_more_damage_than_the_value() -> None:
    b = body(STR=3)
    b.lose("STR", 3)
    assert b.reduce("STR", 2) == 2
    assert b.full["STR"] == 1 and b.current("STR") == 0


# ---------- skills ----------


def test_skill_levels_specialities_and_the_unskilled_penalty() -> None:
    s = Skills()
    s.set("Engineer", 0)
    s.set("Engineer (power plant)", 2)
    s.set("Admin", 1)
    assert s.check_dm("Engineer (power plant)") == 2
    assert s.check_dm("Engineer (jump drive)") == 0
    assert s.check_dm("engineer") == 0
    assert s.check_dm("Stealth") == -3
    assert split("Electronics (any)") == ("electronics", None)


def test_holding_one_speciality_gives_level_zero_in_the_rest() -> None:
    s = Skills()
    s.set("Gun Combat (slug)", 1)
    assert s.level("Gun Combat (energy)") == 0


def test_a_profession_speciality_gives_no_other_at_level_zero() -> None:
    # p68: each Profession specialty is learned on its own; only Profession 0 is general.
    s = Skills()
    s.set("Profession (belter)", 1)
    assert s.level("Profession (hydroponics)") is None
    assert s.check_dm("Profession (hydroponics)") == -3
    assert s.level("Profession") is None and s.level("Profession (belter)") == 1
    s.set("Profession", 0)
    assert s.check_dm("Profession (hydroponics)") == 0


@pytest.mark.parametrize(("joat", "mod"), [(0, -3), (1, -2), (2, -1), (3, 0), (5, 0)])
def test_jack_of_all_trades_cuts_the_unskilled_penalty(joat, mod) -> None:
    s = Skills()
    s.set("Jack-of-all-Trades", joat)
    assert s.check_dm("Navigation") == mod


def test_a_skill_with_specialities_needs_one_from_level_one() -> None:
    s = Skills()
    with pytest.raises(RuleError):
        s.set("Engineer", 1, has_specialities=True)
    with pytest.raises(RuleError):
        s.raise_by_one("Engineer", has_specialities=True)
    assert s.raise_by_one("Engineer (jump drive)", has_specialities=True) == 1
    assert s.raise_by_one("Engineer (jump drive)", has_specialities=True) == 2
    assert s.raise_by_one("Admin") == 1 and s.raise_by_one("Admin") == 2
    with pytest.raises(RuleError):
        s.set("Admin", 7)
    with pytest.raises(RuleError):
        split("()")


def test_skills_round_trip() -> None:
    s = Skills()
    s.set("Medic", 1)
    s.set("Electronics (sensors)", 2)
    again = Skills.from_dict(s.to_dict())
    assert again.to_dict() == s.to_dict()
    with pytest.raises(RuleError):
        Skills.from_dict({"base": {"Medic": "1"}})
    with pytest.raises(RuleError):
        Skills.from_dict({"specialities": {"Electronics": 2}})  # type: ignore[dict-item]


def test_armour_that_needs_a_skill() -> None:
    s = Skills()
    s.set("Vacc Suit", 0)
    assert armour_skill_dm(2, s, "Vacc Suit") == -2
    assert armour_skill_dm(0, s, "Vacc Suit") == 0
    assert armour_skill_dm(1, Skills(), "Vacc Suit") == -3
    joat = Skills()
    joat.set("Jack-of-all-Trades", 2)
    assert armour_skill_dm(1, joat, "Vacc Suit") == -1


# ---------- checks ----------


def test_an_average_check_succeeds_on_eight() -> None:
    c = check((4, 3), [DM("DEX", 1)])
    assert c.total == 8 and c.effect == 0 and c.succeeded
    assert c.outcome is Outcome.MARGINAL_SUCCESS
    assert c.to_dict()["dms"] == [{"source": "DEX", "value": 1}]


@pytest.mark.parametrize(
    ("effect", "band"),
    [
        (-7, Outcome.EXCEPTIONAL_FAILURE),
        (-6, Outcome.EXCEPTIONAL_FAILURE),
        (-5, Outcome.FAILURE),
        (-2, Outcome.FAILURE),
        (-1, Outcome.MARGINAL_FAILURE),
        (0, Outcome.MARGINAL_SUCCESS),
        (1, Outcome.SUCCESS),
        (5, Outcome.SUCCESS),
        (6, Outcome.EXCEPTIONAL_SUCCESS),
    ],
)
def test_effect_bands(effect, band) -> None:
    assert outcome(effect) is band


def test_boon_keeps_the_best_two_and_bane_the_worst() -> None:
    assert check((1, 6, 5), boon=True).kept == (5, 6)
    assert check((1, 6, 5), bane=True).kept == (1, 5)
    assert check((2, 3), boon=True, bane=True).kept == (2, 3)
    assert dice_needed(boon=True) == 3 and dice_needed(boon=True, bane=True) == 2
    with pytest.raises(RuleError):
        check((2, 3), boon=True)


def test_difficulties_and_multiple_tasks() -> None:
    assert [int(x) for x in Difficulty] == [2, 4, 6, 8, 10, 12, 14, 16]
    assert difficulty("very difficult") is Difficulty.VERY_DIFFICULT
    assert difficulty(10) is Difficulty.DIFFICULT
    assert harder(Difficulty.AVERAGE, 2) is Difficulty.VERY_DIFFICULT
    assert harder(Difficulty.FORMIDABLE, 5) is Difficulty.IMPOSSIBLE
    assert Difficulty.VERY_DIFFICULT.label == "Very Difficult"
    with pytest.raises(RuleError):
        difficulty("tricky")
    with pytest.raises(RuleError):
        difficulty(9)
    assert check((6, 6), target=Difficulty.IMPOSSIBLE).effect == -4


def test_opposed_checks_compare_effect() -> None:
    a = check((5, 5), [DM("skill", 1)])
    b = check((6, 5))
    assert opposed(a, b) == 0 and opposed(check((6, 6)), b) == 1 and opposed(b, a) == 0
    assert opposed(check((1, 1)), b) == -1


@pytest.mark.parametrize(
    ("effect", "mod"),
    [(-9, -3), (-6, -3), (-5, -2), (-2, -2), (-1, -1), (0, 0), (1, 1), (5, 1), (6, 2)],
)
def test_task_chain(effect, mod) -> None:
    assert task_chain_dm(effect) == mod


def test_going_faster_or_slower_moves_the_timeframe_and_the_dm() -> None:
    base = timeframe("1D hours")
    frame, mod = hurry(base, 1)
    assert frame.label == "1D x 10 minutes" and mod == DM("working 1 level(s) faster", -2)
    frame, mod = hurry(base, -2)
    assert frame.label == "1D x 10 hours" and mod is not None and mod.value == 4
    assert hurry(base, 0)[1] is None
    assert duration_seconds(frame, 3) == 30 * 3600
    with pytest.raises(RuleError):
        hurry(0, 1)
    with pytest.raises(RuleError):
        hurry(99, 0)
    with pytest.raises(RuleError):
        timeframe("a fortnight")


# ---------- combat ----------


def test_initiative_order_ties_to_dex_then_simultaneous() -> None:
    order = combat.turn_order(
        [
            combat.Combatant("a", 2, 7),
            combat.Combatant("b", 4, 5),
            combat.Combatant("c", 2, 9),
            combat.Combatant("d", 2, 7),
        ]
    )
    assert order == [["b"], ["c"], ["a", "d"]]
    assert combat.initiative_dms(ambush="ambusher", tactics_effect=2) == (
        DM("ambush", 6),
        DM("Tactics", 2),
    )
    assert combat.initiative_dms(ambush="ambushed")[0].value == -6
    with pytest.raises(RuleError):
        combat.initiative_dms(ambush="surprised")


@pytest.mark.parametrize(
    ("distance", "band"),
    [
        (10, combat.Range.SHORT),
        (50, combat.Range.NORMAL),
        (90, combat.Range.LONG),
        (99.5, combat.Range.LONG),
        # p73: Long is "less than twice" the Range and Extreme "less than four times".
        (100, combat.Range.EXTREME),
        (161, combat.Range.EXTREME),
        (199, combat.Range.EXTREME),
        (200, combat.Range.OUT_OF_RANGE),
    ],
)
def test_pistol_ranges(distance, band) -> None:
    assert combat.weapon_range(50, distance) is band


def test_long_shots_need_a_scope_and_aim_past_a_hundred_metres() -> None:
    assert combat.weapon_range(500, 120) is combat.Range.EXTREME
    assert combat.weapon_range(500, 120, scope=True) is combat.Range.EXTREME
    assert combat.weapon_range(500, 120, scope=True, aimed=True) is combat.Range.SHORT
    assert combat.weapon_range(500, 250, under_stress=False) is combat.Range.NORMAL
    assert combat.weapon_range(None, 1.5) is combat.Range.CLOSE_COMBAT
    assert combat.weapon_range(None, 3) is combat.Range.OUT_OF_RANGE
    with pytest.raises(RuleError):
        combat.weapon_range(0, 1)
    with pytest.raises(RuleError):
        combat.weapon_range(10, -1)


def test_encounter_bands() -> None:
    assert [combat.encounter_band(x) for x in (5, 6, 50, 251, 5000, 5001)] == [
        "Close",
        "Short",
        "Medium",
        "Very Long",
        "Distant",
        "Very Distant",
    ]


def test_attack_modifiers() -> None:
    assert combat.aim_dm(8, laser_sight=True) == DM("aiming", 7)
    assert combat.aim_dm(2, auto_fire=True) is None
    assert combat.aim_dm(0) is None
    with pytest.raises(RuleError):
        combat.aim_dm(-1)
    assert combat.fast_target_dm(25) == DM("fast-moving target", -2)
    assert combat.fast_target_dm(9) is None
    assert combat.dodge_dm(12, 1).value == -2
    assert combat.dodge_dm(5, None).value == 0
    assert combat.parry_dm(2).value == -2
    assert combat.dive_dm(True).value == -2 and combat.dive_dm(False).value == -1
    assert combat.bulky_dm(9) is None
    assert combat.bulky_dm(5) == DM("bulky weapon", -2)
    assert combat.bulky_dm(10, very_bulky=True) == DM("very bulky weapon", -1)
    assert combat.smart_dm(14, 12).value == 2 and combat.smart_dm(9, 12).value == 1
    assert combat.smart_dm(20, 7).value == 6
    assert combat.reactions_dm(2) == DM("reactions taken", -2) and combat.reactions_dm(0) is None


def test_auto_fire_modes() -> None:
    assert combat.fire(combat.FireMode.SINGLE) == combat.Fire(1, 1, 0)
    assert combat.fire(combat.FireMode.BURST, 3) == combat.Fire(1, 3, 3)
    assert combat.fire(combat.FireMode.FULL_AUTO, 3) == combat.Fire(3, 9, 0)
    with pytest.raises(RuleError):
        combat.fire(combat.FireMode.BURST, 0)


def test_damage_adds_effect_str_in_melee_and_bursts() -> None:
    hit = check((6, 4), [DM("skill", 1)])  # effect 3
    dmg = combat.damage("3D", (2, 3, 4), hit, burst=2)
    assert dmg.total == 9 + 3 + 2
    melee = combat.damage("1D+2", (4,), hit, melee_str=12)
    assert melee.total == 6 + 3 + 2
    big = combat.damage("2DD", (3, 3), hit)
    assert big.total == 60 and big.bonuses == ()
    with pytest.raises(RuleError):
        combat.damage("2D", (1, 1), check((1, 1)))


def test_armour_ap_cover_and_the_exceptional_hit() -> None:
    assert combat.after_armour(10, 6) == 4
    assert combat.after_armour(10, 6, ap=4) == 8
    assert combat.after_armour(3, 6, ap=10) == 3
    assert combat.after_armour(3, 8) == 0
    assert combat.after_armour(3, 8, effect=6) == 1
    assert combat.cover_armour(["Vegetation", "stone wall"]) == 8
    assert combat.cover_armour([]) == 0
    with pytest.raises(RuleError):
        combat.cover_armour(["a cushion"])


def test_wounds_go_end_then_the_chosen_then_the_other() -> None:
    b = body(STR=7, DEX=9, END=8)
    w = combat.wound(b, 10, second="DEX")
    assert w.taken == {"END": 8, "DEX": 2} and not w.unconscious and not w.dead
    w = combat.wound(b, 9, second="DEX")
    assert w.taken == {"DEX": 7, "STR": 2} and w.unconscious and not w.dead
    w = combat.wound(b, 50)
    assert w.dead and b.current("STR") == 0
    with pytest.raises(RuleError):
        combat.wound(b, 1, second="END")


def test_stun_only_touches_end_and_counts_rounds_out() -> None:
    b = body(END=5)
    w = combat.stun(b, 8)
    assert w.taken == {"END": 5} and w.stunned_rounds == 3 and not w.unconscious
    assert combat.stun(body(), 0).taken == {}


def test_grapple_damage() -> None:
    assert combat.grapple_damage(3) == 5 and combat.grapple_damage(-4) == 0


# ---------- healing ----------


def test_first_aid_restores_effect_as_the_player_chooses() -> None:
    b = body()
    combat.wound(b, 11)  # END 8, STR 3
    assert healing.first_aid(b, check((6, 5)), {"STR": 3}) == {"STR": 3}
    assert b.lost == {"END": 8}
    with pytest.raises(RuleError):
        healing.first_aid(b, check((6, 5)), {"STR": 3})
    with pytest.raises(RuleError):
        healing.first_aid(b, check((6, 5)), {"INT": 3})
    assert healing.first_aid(b, check((1, 1)), {}) == {}


def test_surgery_is_for_all_three_and_failure_costs_more() -> None:
    b = body()
    combat.wound(b, 8 + 3)
    b.lose("DEX", 2)
    assert healing.needs_surgery(b) and not healing.can_have_medical_care(b)
    assert healing.surgery(b, check((1, 2)), {"END": 0, "STR": 4, "DEX": 4}) == {
        "STR": -4,
        "DEX": -4,
    }  # effect -5, loses 3 + 5
    with pytest.raises(RuleError):
        healing.surgery(b, check((1, 2)), {"STR": 1})
    assert healing.surgery(b, check((6, 4)), {"END": 2}) == {"END": 2}


@pytest.mark.parametrize(("tl", "dm"), [(8, 0), (9, 0), (10, 1), (11, 1), (12, 2), (14, 3)])
def test_a_medikit_helps_first_aid_from_tl10(tl: int, dm: int) -> None:
    assert healing.medikit_dm(tl) == dm


def test_implants_ahead_of_the_facility_and_what_a_hospital_bills() -> None:
    assert healing.augment_dm(10, 13) == -3
    assert healing.augment_dm(12, 11) == 0
    assert healing.surgery_cost(4, 9) == 4 * 50 * 9
    assert healing.care_cost(30, 10) == 1000 and healing.care_cost(3, 10) == 100
    # p5: a division rounds down, so a TL8 day (Cr26.67) and two (Cr53.33) are Cr26 and Cr53.
    assert healing.care_cost(1, 8) == 26 and healing.care_cost(2, 8) == 53


def test_medical_care_and_natural_healing() -> None:
    b = body(END=9)
    b.lose("END", 5)
    b.lose("DEX", 1)
    assert healing.medical_care_points(1, 2) == 6
    healed = healing.medical_care_day(b, 2)  # END now 4 is DM-1, so 3 - 1 + 2 = 4 points
    assert healed == {"END": 3, "DEX": 1} and b.lost == {"END": 2}
    assert healing.natural_healing_day(b, 6) == {"END": 2}  # 6 + END DM, capped at the hurt
    with pytest.raises(RuleError):
        healing.medical_care_day(body(), 1)
    with pytest.raises(RuleError):
        healing.natural_healing_day(_hurt(), None)


def _hurt() -> Characteristics:
    b = body()
    b.lose("END", 2)
    return b


def test_natural_healing_when_surgery_is_needed_can_worsen() -> None:
    b = body(STR=4, DEX=4, END=4)
    for k in ("STR", "DEX", "END"):
        b.lose(k, 2)
    assert b.dm("END") == -2
    change = healing.natural_healing_day(b, None)
    assert sum(change.values()) == -2
    good = body(STR=12, DEX=12, END=12)
    for k in ("STR", "DEX", "END"):
        good.lose(k, 1)
    assert sum(healing.natural_healing_day(good, None).values()) == 1  # END 11 is DM+1


def test_even_sharing_and_mental_healing_and_waking() -> None:
    b = body()
    b.lose("END", 3)
    b.lose("STR", 1)
    assert healing.even(b, 3) == {"END": 2, "STR": 1}
    assert healing.even(b, 2) == {"END": 1, "STR": 1}
    assert healing.even(b, 10) == {"END": 3, "STR": 1}
    b.lose("INT", 2)
    assert healing.mental_healing_day(b) == {"INT": 1}
    assert healing.waking_dm(2) == DM("earlier tries to wake", 2) and healing.waking_dm(0) is None


# ---------- aging and pensions ----------


@pytest.mark.parametrize(
    ("result", "effect"),
    [
        (-9, aging.Ageing(3, 0, 1)),
        (-4, aging.Ageing(2, 1, 0)),
        (-3, aging.Ageing(1, 2, 0)),
        (0, aging.Ageing(0, 1, 0)),
        (1, aging.NO_EFFECT),
    ],
)
def test_ageing_table(result, effect) -> None:
    assert aging.ageing(result) == effect


def test_ageing_starts_in_the_fourth_term_and_anagathics_offset_it() -> None:
    assert not aging.ages(3) and aging.ages(4)
    assert aging.ageing_dms(5, 2) == (DM("terms served", -5), DM("terms on anagathics", 2))
    assert aging.ageing_dms(4) == (DM("terms served", -4),)


def test_applying_ageing_and_a_crisis() -> None:
    b = body(STR=2)
    crisis = aging.apply_ageing(b, aging.Ageing(1, 2, 0), by_two=["STR"], by_one=["DEX", "END"])
    assert crisis and b.full["STR"] == 0 and b.full["DEX"] == 8
    assert aging.survive_crisis(b, ["STR", "DEX", "END"]) == 1 and b.full["STR"] == 1
    assert aging.crisis_cost(4) == 40_000
    with pytest.raises(RuleError):
        aging.crisis_cost(0)
    with pytest.raises(RuleError):
        aging.apply_ageing(b, aging.Ageing(0, 2, 0), by_one=["DEX", "DEX"])
    with pytest.raises(RuleError):
        aging.apply_ageing(b, aging.Ageing(0, 1, 0), by_one=[])
    with pytest.raises(RuleError):
        aging.apply_ageing(b, aging.Ageing(3, 0, 1), by_two=PHYS, mental=["SOC"])
    assert not aging.apply_ageing(body(), aging.Ageing(3, 0, 1), by_two=PHYS, mental=["EDU"])


PHYS = ["STR", "DEX", "END"]


@pytest.mark.parametrize(("terms", "pay"), [(4, 0), (5, 10_000), (8, 16_000), (10, 20_000)])
def test_pensions(terms, pay) -> None:
    assert aging.pension(terms) == pay
    assert aging.pension(terms, eligible=False) == 0


# ---------- review hardening ----------


def test_names_fold_case_full_names_and_duplicates() -> None:
    b = Characteristics.of(
        {"strength": 7, "Dex": 9, "END": 8, "int": 10, "Education": 6, "social standing": 5}
    )
    assert b.upp() == "798A65"
    with pytest.raises(RuleError):
        Characteristics.of({"STR": 7, "str": 3, "DEX": 1, "END": 1, "INT": 1, "EDU": 1, "SOC": 1})
    with pytest.raises(RuleError):
        body().current("Strawberry")
    w = combat.wound(body(END=2), 4, second="dex")
    assert w.taken == {"END": 2, "DEX": 2}


@pytest.mark.parametrize("bad", ["7", 7.0, True, None])
def test_json_shaped_values_are_refused_not_coerced(bad) -> None:
    with pytest.raises(RuleError):
        Characteristics.of({"STR": bad, "DEX": 1, "END": 1, "INT": 1, "EDU": 1, "SOC": 1})
    with pytest.raises(RuleError):
        dice.read("1D", (bad,))


def test_saved_data_is_checked() -> None:
    with pytest.raises(RuleError):
        Characteristics.from_dict({"full": [1]})
    good = body().to_dict()
    with pytest.raises(RuleError):
        Characteristics.from_dict({**good, "lost": {"STR": 9}})
    with pytest.raises(RuleError):
        Characteristics.from_dict({**good, "lost": {"END": 1}, "stunned": 2})
    with pytest.raises(RuleError):
        Skills.from_dict({"base": [1]})
    with pytest.raises(RuleError):
        dice.parse("2D x ,")
    assert dice.read("2D6", (3, 4)).total == 7
    with pytest.raises(RuleError):
        combat.encounter_band(-5)


def test_skill_names_fold_hyphens_and_spacing() -> None:
    s = Skills()
    s.set("Jack of all Trades", 2)
    assert s.check_dm("Recon") == -1
    s.set("Gun  Combat (Slug)", 1)
    assert s.level("gun combat (slug)") == 1


def test_skills_know_which_need_a_speciality() -> None:
    s = Skills()
    with pytest.raises(RuleError):
        s.set("Pilot", 2)
    with pytest.raises(RuleError):
        s.raise_by_one("Engineer")
    s.set("Pilot", 0)
    assert s.raise_by_one("Pilot (spacecraft)") == 1
    assert s.raise_by_one("Streetwise") == 1


def test_setting_a_speciality_to_zero_drops_it() -> None:
    s = Skills()
    s.set("Engineer (power plant)", 2)
    s.set("Engineer (power plant)", 0)
    assert s.level("Engineer (power plant)") == 0 and s.specialities == {}
    assert s.base == {"engineer": 0}


def test_fire_mode_from_a_tool_string() -> None:
    assert combat.fire("burst", 3) == combat.Fire(1, 3, 3)
    assert combat.fire("Single") == combat.Fire(1, 1, 0)
    with pytest.raises(RuleError):
        combat.fire("spray", 3)


def test_range_and_target_dms() -> None:
    assert combat.range_dm(combat.Range.SHORT) == DM("short range", 1)
    assert combat.range_dm(combat.Range.NORMAL) is None
    assert combat.range_dm(combat.Range.CLOSE_COMBAT) is None
    assert combat.range_dm(combat.Range.EXTREME).value == -4  # type: ignore[union-attr]
    with pytest.raises(RuleError):
        combat.range_dm(combat.Range.OUT_OF_RANGE)
    assert combat.weapon_range(50, 12.5) is combat.Range.SHORT
    assert combat.weapon_range(50, 50) is combat.Range.NORMAL
    assert combat.cover_dm().value == -2 and combat.prone_dm().value == -1
    assert combat.dual_weapons_dm().value == -2 and combat.break_away_dm().value == 2
    assert combat.dodge_dm(5, 2).value == -2 and combat.dodge_dm(1, None).value == 0


def test_stun_is_not_a_wound_and_rest_clears_it() -> None:
    b = body(END=6)
    combat.stun(b, 4)
    assert b.current("END") == 2 and b.damaged() == () and b.wounded("END") == 0
    combat.wound(b, 1)
    assert b.damaged() == ("END",) and b.restore("END", 5) == 1
    assert b.recover_stun() == 4 and b.current("END") == 6
    again = Characteristics.from_dict(b.to_dict())
    assert again.stunned == 0
    with pytest.raises(RuleError):
        b.lose("STR", 1, stun=True)


def test_surgery_checks_the_split_before_touching_the_patient() -> None:
    b = body(STR=4)
    for k in ("STR", "DEX", "END"):
        b.lose(k, 1)
    before = b.to_dict()
    with pytest.raises(RuleError):
        healing.surgery(b, check((3, 4)), {"STR": 6, "DEX": -2})  # effect -1, loses 4
    with pytest.raises(RuleError):
        healing.surgery(b, check((3, 4)), {"STR": 4})  # STR has only 3 left
    assert b.to_dict() == before
    assert healing.surgery(b, check((3, 4)), {"str": 2, "dex": 2}) == {"STR": -2, "DEX": -2}
    with pytest.raises(RuleError):
        healing.surgery(_hurt(), check((6, 6)), {"END": 2})


def test_ageing_crisis_only_counts_what_ageing_lowered() -> None:
    b = body(SOC=0)
    assert not aging.apply_ageing(b, aging.NO_EFFECT)
    assert aging.survive_crisis(b, []) == 0 and b.full["SOC"] == 0
    assert not aging.apply_ageing(b, aging.Ageing(0, 1, 0), by_one=["dex"])
    assert b.full["DEX"] == 8


def test_difficulty_from_a_numeric_string() -> None:
    assert difficulty("10") is Difficulty.DIFFICULT


def test_stun_never_kills_and_reduction_keeps_wounds() -> None:
    b = body(STR=7, DEX=7, END=7)
    combat.stun(b, 7)
    w = combat.wound(b, 14)
    assert w.unconscious and not w.dead
    b = body(END=7)
    combat.stun(b, 5)
    b.lose("END", 2)
    b.reduce("END", 3)
    assert b.full["END"] == 4 and b.wounded("END") == 2 and b.stunned == 2


def test_more_tool_strings_and_strict_faces() -> None:
    assert combat.range_dm("short") == DM("short range", 1)
    with pytest.raises(RuleError):
        combat.range_dm("out of range")
    with pytest.raises(RuleError):
        combat.range_dm("miles")
    assert combat.fire("full-auto", 2) == combat.Fire(2, 6, 0)
    with pytest.raises(RuleError):
        combat.fire("burst", True)  # type: ignore[arg-type]
    with pytest.raises(RuleError):
        difficulty("²")
    with pytest.raises(RuleError):
        aging.crisis_cost(2.5)  # type: ignore[arg-type]
    with pytest.raises(RuleError):
        healing.natural_healing_day(_hurt(), True)


def test_a_pack_split_skill_survives_a_save() -> None:
    s = Skills()
    s.set("Pilot", 1, has_specialities=False)
    assert Skills.from_dict(s.to_dict()).level("Pilot") == 1
