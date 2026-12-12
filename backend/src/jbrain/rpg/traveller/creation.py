"""Character creation as the owner plays it (`docs/plans/TRAVELLER_PLAN.md` §4, T2).

A Traveller in the making is a roster character (`ruleset: traveller`) whose sheet holds the
rules pack it is made from and its `lifepath.Lifepath` as JSON, so creation can stop and pick
up again between requests and the finished character is the same row.

Every roll comes from one of two places, never from a client's numbers and never from a model:
the engine's RNG, or the owner's own picks (`engine.HiddenRoll`). A picked roll is bound to the
action it is for before any die is seen, and runs as soon as the last die is picked, so dice
cannot be shopped between actions or arguments. The boards stay on the sheet and `public`
strips them from anything a client is sent.
"""

from __future__ import annotations

import copy
import json
import random
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from jbrain.rpg.engine import RuleError
from jbrain.rpg.traveller import dice, training
from jbrain.rpg.traveller.careers import (
    ASSIGNMENT_TRAINING,
    Associate,
    Career,
    CharChange,
    Effect,
    Item,
    Rules,
    ShipShares,
    SkillGain,
    Target,
    Text,
    parse_entry,
)
from jbrain.rpg.traveller.characteristics import NAMES
from jbrain.rpg.traveller.characteristics import dm as char_dm
from jbrain.rpg.traveller.dice import whole
from jbrain.rpg.traveller.headlines import headlines
from jbrain.rpg.traveller.hints import WAR_DRAFT, event_hints, picker
from jbrain.rpg.traveller.lifepath import (
    BACKGROUND_SKILLS,
    CASH_ROLLS_MAX,
    PAROLE_DICE,
    Lifepath,
    Step,
    roll_ways,
)
from jbrain.rpg.traveller.lifepath import from_dict as path_from_dict
from jbrain.rpg.traveller.lifepath import to_dict as path_to_dict
from jbrain.rpg.traveller.pack import RulesPack, Skill
from jbrain.rpg.traveller.skills import WITH_SPECIALITIES, fold, label

SIDES: Final = 6
NAME_MAX: Final = 80
ARG_TEXT_MAX: Final = 120
LIST_MAX: Final = 12
ARGS_CHARS_MAX: Final = 2000

Args = Mapping[str, Any]


# ---------- the sheet ----------


def new_sheet(name: str, pack_id: str, rules: Rules) -> dict[str, Any]:
    clean = " ".join(name.split())[:NAME_MAX]
    if not clean:
        raise RuleError("A Traveller needs a name.")
    return {
        "name": clean,
        "pack": pack_id,
        "lifepath": path_to_dict(Lifepath(clean, rules)),
        "roll": None,
        "held": None,
    }


def load(sheet: Mapping[str, Any], rules: Rules) -> Lifepath:
    raw = sheet.get("lifepath")
    if not isinstance(raw, Mapping):
        raise RuleError("This character has no lifepath.")
    return path_from_dict(raw, rules)


def public(sheet: Mapping[str, Any]) -> dict[str, Any]:
    """The sheet as a client may see it: a pending roll shows how many dice it takes and the
    faces picked so far, never the boards that hide the rest."""
    out = {k: v for k, v in sheet.items() if k != "roll"}
    roll = sheet.get("roll")
    out["roll"] = _roll_view(roll) if isinstance(roll, Mapping) else None
    return out


def _roll_view(roll: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "action": roll.get("action"),
        "args": roll.get("args") or {},
        "dice": len(roll.get("boards") or ()),
        "sides": SIDES,
        "picked": list(roll.get("picked") or ()),
    }


# ---------- arguments, as JSON brings them ----------


def _text(args: Args, key: str) -> str:
    value = args.get(key)
    if not isinstance(value, str) or not value.strip() or len(value) > ARG_TEXT_MAX:
        raise RuleError(f"This step needs {key}.")
    return value.strip()


def _maybe_text(args: Args, key: str) -> str | None:
    return None if args.get(key) in (None, "") else _text(args, key)


def _about(args: Args) -> str | None:
    """A sentence or two in the player's words: longer than a name, capped by the lifepath."""
    value = args.get("about")
    if value is not None and not isinstance(value, str):
        raise RuleError("Describe them in words.")
    return value


def _words(args: Args) -> str | None:
    value = args.get("text")
    if value is not None and not isinstance(value, str):
        raise RuleError("Write the note in words.")
    return value


def _int(args: Args, key: str) -> int:
    if key not in args:
        raise RuleError(f"This step needs {key}.")
    return whole(args[key], key)


def _maybe_int(args: Args, key: str) -> int | None:
    return None if args.get(key) is None else _int(args, key)


def _list(args: Args, key: str) -> list[Any]:
    value = args.get(key, [])
    if not isinstance(value, list) or len(value) > LIST_MAX:
        raise RuleError(f"{key} is a list of at most {LIST_MAX}.")
    return value


def _texts(args: Args, key: str) -> list[str]:
    out = []
    for v in _list(args, key):
        if not isinstance(v, str) or not v.strip() or len(v) > ARG_TEXT_MAX:
            raise RuleError(f"{key} is a list of names.")
        out.append(v.strip())
    return out


def _ints(args: Args, key: str) -> list[int]:
    return [whole(v, key) for v in _list(args, key)]


def _order(args: Args) -> dict[str, int]:
    """Which rolled total (0 to 5, in the order thrown) goes to each characteristic."""
    raw = args.get("order")
    if not isinstance(raw, Mapping) or set(raw) != set(NAMES):
        raise RuleError(f"Give each of {', '.join(NAMES)} one of the six rolls.")
    return {str(k): whole(v, k) for k, v in raw.items()}


def _academy(args: Args) -> list[tuple[int, str | None]]:
    picks = []
    for p in _list(args, "picks"):
        if not isinstance(p, Mapping):
            raise RuleError("Each academy pick is a skill and, if it needs one, a specialty.")
        picks.append((_int(p, "index"), _maybe_text(p, "speciality")))
    return picks


def _adjust_args(args: Args) -> dict[str, Any]:
    raw = args.get("args", {})
    if not isinstance(raw, Mapping) or len(raw) > LIST_MAX:
        raise RuleError("An adjustment's details are a small object.")
    for k, v in raw.items():
        if k in ("kind", "step") or not isinstance(k, str):
            raise RuleError("An adjustment's details are named, and not by `kind` or `step`.")
        if not (v is None or isinstance(v, str | int | bool)):
            raise RuleError("An adjustment's details are names, numbers and yes or no.")
        if isinstance(v, str) and len(v) > ARG_TEXT_MAX:
            raise RuleError(f"{k} is too long.")
    return dict(raw)


# ---------- the actions ----------


@dataclass(frozen=True)
class Action:
    """What one player action does. `dice` says how many dice it needs now (0 for none),
    `run` does it with those faces, and `optional` marks the actions whose roll can be
    skipped by the rules (an automatic entry, an event's promotion): those are tried with no
    dice first, and the owner is asked to roll only if the rules want one."""

    run: Callable[[Lifepath, Args, list[int]], Any]
    dice: Callable[[Lifepath, Args], int] | None = None
    optional: bool = False

    def needs(self, path: Lifepath, args: Args) -> int:
        return 0 if self.dice is None else self.dice(path, args)


def _fixed(n: int) -> Callable[[Lifepath, Args], int]:
    return lambda _p, _a: n


def _one(faces: list[int]) -> int:
    return faces[0]


def _event_roll_dice(path: Lifepath, a: Args) -> int:
    held = next((p for p in path.pending if p["kind"] == "event"), None)
    if held is None or not held["rolls"]:
        raise RuleError("The event asks for no roll.")
    roll = held["rolls"][0]
    table = roll["table"]
    if table in ("mishap", WAR_DRAFT):
        return 1
    how = _maybe_text(a, "how") or roll_ways(roll)[0]
    size = dice.parse(path.rules.table(table).dice).faces_needed
    # A set row needs no dice; "the lowest of two" needs a table's dice twice over.
    if how == "result":
        return 0
    if how in ("lowest", "highest"):
        return size * int(roll.get(f"{how}_of", 1))
    return size


def _shares_dice(path: Lifepath, _a: Args) -> int:
    if not path.pending or path.pending[0]["kind"] != "shares":
        raise RuleError("No ship shares to roll.")
    return dice.parse(str(path.pending[0]["dice"])).faces_needed


ACTIONS: Final[Mapping[str, Action]] = {
    "roll_characteristics": Action(lambda p, a, f: p.roll_characteristics(f), _fixed(12)),
    "assign": Action(lambda p, a, f: p.assign(_order(a)).to_dict()),
    "background": Action(lambda p, a, f: p.background(_texts(a, "skills"))),
    "choose": Action(lambda p, a, f: p.choose(_int(a, "option"), _maybe_text(a, "speciality"))),
    "roll_shares": Action(lambda p, a, f: p.roll_shares(f), _shares_dice),
    "acknowledge": Action(lambda p, a, f: p.acknowledge()),
    "describe_associate": Action(lambda p, a, f: p.describe_associate(_int(a, "index"), _about(a))),
    "term_note": Action(lambda p, a, f: p.term_note(_int(a, "term"), _words(a))),
    "reopen_item": Action(lambda p, a, f: p.reopen_item(_int(a, "index"))),
    "pick_item": Action(
        lambda p, a, f: p.pick_item(
            _maybe_text(a, "gear"), _maybe_text(a, "skill"), _maybe_text(a, "speciality")
        )
    ),
    "enter_education": Action(
        lambda p, a, f: p.enter_education(_text(a, "education"), f, applies=_ints(a, "applies")),
        _fixed(2),
    ),
    "education_skills": Action(
        lambda p, a, f: p.education_skills(_text(a, "level_0"), _text(a, "level_1"))
    ),
    "education_event": Action(lambda p, a, f: p.education_event(f), _fixed(2)),
    "graduate": Action(lambda p, a, f: p.graduate(f), _fixed(2), optional=True),
    "qualify": Action(
        lambda p, a, f: p.qualify(
            _text(a, "career"),
            _text(a, "assignment"),
            f,
            applies=_ints(a, "applies"),
            characteristic=_maybe_text(a, "characteristic"),
        ),
        _fixed(2),
        optional=True,
    ),
    "draft": Action(lambda p, a, f: p.draft(_one(f)), _fixed(1)),
    "take_forced": Action(lambda p, a, f: p.take_forced(_text(a, "assignment"))),
    "continue_career": Action(lambda p, a, f: p.continue_career()),
    "roll_parole": Action(
        lambda p, a, f: p.roll_parole(f), _fixed(dice.parse(PAROLE_DICE).faces_needed)
    ),
    "basic_training": Action(
        lambda p, a, f: p.basic_training(_maybe_int(a, "pick"), _maybe_int(a, "option"))
    ),
    "early_commission": Action(lambda p, a, f: p.early_commission(f), _fixed(2), optional=True),
    "skip_early_commission": Action(lambda p, a, f: p.skip_early_commission()),
    "academy_skills": Action(lambda p, a, f: p.academy_skills(_academy(a))),
    "skill_roll": Action(lambda p, a, f: p.skill_roll(_text(a, "table"), _one(f)), _fixed(1)),
    "survival": Action(lambda p, a, f: p.survival(f, _maybe_text(a, "characteristic")), _fixed(2)),
    "mishap": Action(lambda p, a, f: p.mishap(_one(f)), _fixed(1)),
    "event": Action(lambda p, a, f: p.event(f), _fixed(2)),
    "event_roll": Action(lambda p, a, f: p.event_roll(f, _maybe_text(a, "how")), _event_roll_dice),
    "event_check": Action(
        lambda p, a, f: p.event_check(
            f,
            _int(a, "target"),
            characteristic=_maybe_text(a, "characteristic"),
            skill=_maybe_text(a, "skill"),
            step=_maybe_int(a, "step"),
        ),
        _fixed(2),
    ),
    "adjust": Action(
        lambda p, a, f: p.adjust(_text(a, "kind"), _maybe_int(a, "step"), **_adjust_args(a))
    ),
    "close_event": Action(lambda p, a, f: p.close_event()),
    "parole_roll": Action(
        lambda p, a, f: p.parole_roll(f, _text(a, "how"), _maybe_int(a, "step")), _fixed(1)
    ),
    "injury_roll": Action(
        lambda p, a, f: p.injury_roll(_text(a, "characteristic"), f, _maybe_int(a, "step")),
        _fixed(1),
    ),
    "commission": Action(lambda p, a, f: p.commission(f), _fixed(2), optional=True),
    "skip_commission": Action(lambda p, a, f: p.skip_commission()),
    "advancement": Action(
        lambda p, a, f: p.advancement(f, _maybe_text(a, "characteristic")),
        _fixed(2),
        optional=True,
    ),
    "age_roll": Action(lambda p, a, f: _ageing(p.age_roll(f)), _fixed(2)),
    "age_picks": Action(
        lambda p, a, f: p.age_picks(_texts(a, "by_two"), _texts(a, "by_one"), _texts(a, "mental"))
    ),
    # Paying for care is a roll; refusing it is death, with nothing to roll.
    "ageing_crisis": Action(
        lambda p, a, f: p.ageing_crisis(_one(f) if f else None),
        lambda _p, a: 1 if a.get("pay", True) is not False else 0,
    ),
    "stay": Action(lambda p, a, f: p.stay()),
    "leave": Action(lambda p, a, f: p.leave()),
    "muster_roll": Action(lambda p, a, f: p.muster_roll(_text(a, "column"), _one(f)), _fixed(1)),
    "finish": Action(lambda p, a, f: p.finish()),
    "medical_care": Action(lambda p, a, f: p.medical_care(_int(a, "injury"), f), _fixed(2)),
    "settle_debt": Action(lambda p, a, f: p.settle_debt()),
    "connection": Action(
        lambda p, a, f: p.connection(_text(a, "skill"), _text(a, "with_traveller"))
    ),
    "package_skill": Action(
        lambda p, a, f: p.package_skill(
            _text(a, "package"), _int(a, "index"), _maybe_text(a, "speciality")
        )
    ),
    # Training between adventures (`training.py`), on a finished Traveller.
    "train": Action(lambda p, a, f: p.train(_text(a, "skill"), _maybe_text(a, "speciality"))),
    "stop_training": Action(lambda p, a, f: p.stop_training()),
    "study": Action(lambda p, a, f: p.study(_int(a, "weeks"))),
    "study_check": Action(lambda p, a, f: p.study_check(f), _fixed(2)),
}


def _ageing(effect: Any) -> dict[str, int]:
    return {
        "physical_2": effect.physical_2,
        "physical_1": effect.physical_1,
        "mental_1": effect.mental_1,
    }


def _action(name: str) -> Action:
    found = ACTIONS.get(name)
    if found is None:
        raise RuleError(f"There is no creation step {name!r}.")
    return found


def _settle(path: Lifepath, sheet: dict[str, Any], result: Any, name: str) -> dict[str, Any]:
    sheet["lifepath"] = path_to_dict(path)
    sheet["roll"] = None
    held = sheet.get("held")
    # Held dice go only with the step they were for: any other step leaves them waiting.
    if isinstance(held, Mapping) and held.get("action") == name:
        sheet["held"] = None
    return {"result": result}


def _copy(path: Lifepath) -> Lifepath:
    return path_from_dict(path_to_dict(path), path.rules)


def _needs(path: Lifepath, action: Action, args: Args) -> int:
    """The dice the action takes now. An optional roll is tried without dice on a copy: if the
    rules skip it, none are needed."""
    if action.optional:
        try:
            action.run(_copy(path), args, [])
            return 0
        except RuleError:
            pass
    return action.needs(path, args)


def _passes(path: Lifepath, action: Action, args: Args, faces: list[int]) -> bool:
    try:
        action.run(_copy(path), args, faces)
    except RuleError:
        return False
    return True


def _trial_faces(count: int) -> list[list[int]]:
    """Each face on every die, then mixed pairs, so a step allowed only on an odd total or on
    unlike dice is still found allowed."""
    same = [[f] * count for f in range(1, SIDES + 1)]
    mixed = [
        [a if i % 2 == 0 else b for i in range(count)]
        for a in range(1, SIDES + 1)
        for b in range(1, SIDES + 1)
        if a != b
    ]
    return same + (mixed if count > 1 else [])


def _allowed(path: Lifepath, action: Action, args: Args, count: int) -> None:
    """Refuse, before any die is dealt, a step the rules refuse whatever the dice: a wrong
    step or bad arguments. Tried on copies with many faces, as some steps (a benefit row, a
    skill-table entry) are refused only for some."""
    last: RuleError | None = None
    for faces in _trial_faces(count):
        try:
            action.run(_copy(path), args, faces)
            return
        except RuleError as exc:
            last = exc
    if last is not None:
        raise last


def _run(
    path: Lifepath, sheet: dict[str, Any], name: str, args: Args, faces: list[int]
) -> dict[str, Any]:
    """Run a step on dice already seen. If anything refuses it, the faces stay held for this
    step: retried (with other arguments, if need be) it reads them again, so a refusal is never
    a second roll."""
    try:
        result = _action(name).run(path, args, faces)
    except Exception:
        sheet["roll"] = None
        sheet["held"] = {
            "action": name,
            "args": copy.deepcopy(dict(args)),
            "faces": list(faces),
        }
        raise
    out = _settle(path, sheet, result, name)
    out["dice"] = list(faces)
    return out


def _check_args(args: Args) -> None:
    if not isinstance(args, Mapping):
        raise RuleError("A step's arguments are an object.")
    try:
        size = len(json.dumps(args, ensure_ascii=False))
    except (TypeError, ValueError):
        raise RuleError("A step's arguments are plain JSON.") from None
    if size > ARGS_CHARS_MAX:
        raise RuleError("A step's arguments are too long.")


def act(
    sheet: dict[str, Any],
    rules: Rules,
    name: str,
    args: Args,
    *,
    own_dice: bool,
    rng: random.Random,
) -> dict[str, Any]:
    """Take a creation step. With the engine's dice it runs at once. With the owner's, a step
    that needs dice deals one hidden board per die, bound to this step and these arguments, and
    answers `{"roll": ...}`; `pick` runs it when the last die is picked. A step refused before
    its dice are seen changes nothing; one refused after keeps its faces (`_run`), and the
    caller saves the sheet."""
    if sheet.get("roll"):
        raise RuleError("Finish picking the dice already dealt first.")
    _check_args(args)
    action = _action(name)
    path = load(sheet, rules)
    held = sheet.get("held")
    if isinstance(held, Mapping) and held.get("action") == name:
        faces = [whole(f, "A held die") for f in held["faces"]]
        first = held.get("args") or {}
        if dict(args) != first and _passes(path, action, first, faces):
            # Other arguments only where the ones the dice were dealt for cannot work, so a
            # seen face is never moved to a better choice.
            raise RuleError("These dice were dealt for another choice of this step; take it.")
        return _run(path, sheet, name, args, faces)
    count = _needs(path, action, args)
    if count == 0:
        result = action.run(path, args, [])
        return {**_settle(path, sheet, result, name), "dice": []}
    _allowed(path, action, args, count)
    if not own_dice:
        return _run(path, sheet, name, args, list(dice.throw(count, rng)))
    sheet["roll"] = {
        "action": name,
        "args": copy.deepcopy(dict(args)),
        # Each board is a shuffle of the six faces: any section is a fair die.
        "boards": [_board(rng) for _ in range(count)],
        "picked": [],
    }
    return {"roll": _roll_view(sheet["roll"])}


def _board(rng: random.Random) -> list[int]:
    faces = list(range(1, SIDES + 1))
    rng.shuffle(faces)
    return faces


def pick(sheet: dict[str, Any], rules: Rules, section: int) -> dict[str, Any]:
    """Reveal the next die under the section the owner tapped; on the last, run the step the
    roll was dealt for. Every call changes the sheet, refused or not: the caller saves it."""
    roll = sheet.get("roll")
    if not isinstance(roll, Mapping):
        raise RuleError("There are no dice to pick.")
    boards: Sequence[Sequence[int]] = roll["boards"]
    picked: list[int] = list(roll["picked"])
    if not 0 <= whole(section, "The section") < SIDES:
        raise RuleError(f"Pick a section from 1 to {SIDES}.")
    board = [int(f) for f in boards[len(picked)]]
    picked.append(board[section])
    # The tapped board is shown whole once tapped, so the owner sees his die was one of six.
    shown = {"face": board[section], "faces": board, "done": len(picked) == len(boards)}
    if len(picked) < len(boards):
        sheet["roll"] = {**roll, "picked": picked}
        return {"roll": _roll_view(sheet["roll"]), **shown}
    out = _run(load(sheet, rules), sheet, str(roll["action"]), roll["args"], picked)
    return {**out, **shown}


def cancel(sheet: dict[str, Any]) -> None:
    """Take back dice dealt for a step, before any is picked."""
    roll = sheet.get("roll")
    if not isinstance(roll, Mapping):
        raise RuleError("There are no dice to take back.")
    if roll["picked"]:
        raise RuleError("A die is already showing; finish the roll.")
    sheet["roll"] = None


# ---------- what the screens show ----------

# The glossary entries (by id or name) each step's coach card opens. Ids a pack lacks are
# skipped, so a pack with other ids still works, only with fewer boxes.
STEP_TERMS: Final[Mapping[Step, tuple[str, ...]]] = {
    Step.CHARACTERISTICS: ("characteristics", "characteristic_dm", "upp"),
    Step.ASSIGN: ("characteristics", "characteristic_dm", "upp"),
    Step.BACKGROUND: ("background_skills", "skill_limits"),
    Step.TERM: (
        "term",
        "qualification",
        "pre_career_education",
        "draft",
        "drifter_fallback",
        "changing_assignments",
    ),
    Step.EDUCATION_SKILLS: ("pre_career_education", "university", "military_academy"),
    Step.EDUCATION_EVENT: ("education_events",),
    Step.GRADUATION: ("graduation_honours",),
    Step.BASIC_TRAINING: ("basic_training",),
    Step.ACADEMY_SKILLS: ("military_academy",),
    Step.EARLY_COMMISSION: ("commission",),
    Step.SKILL_ROLL: ("skill_limits", "jack_of_all_trades"),
    Step.SURVIVAL: ("survival", "mishap"),
    Step.MISHAP: ("mishap", "injury"),
    Step.EVENT: ("career_events", "life_events"),
    Step.COMMISSION: ("commission", "rank"),
    Step.ADVANCEMENT: ("advancement", "rank", "benefits_of_rank"),
    Step.AGEING: ("ageing", "ageing_crisis"),
    Step.TERM_END: ("term", "mustering_out"),
    Step.MUSTER: ("mustering_out", "cash_benefits", "other_benefits", "pensions", "ship_shares"),
    Step.DONE: ("connections_rule", "skill_package", "medical_debt", "training", "study_period"),
    Step.DEAD: ("ageing_crisis",),
}


# The sheet's own ⓘs, on every step: what the UPP, money and skill rows mean.
SHEET_TERMS: Final = (
    "upp",
    "characteristic_dm",
    "unskilled",
    "skill_limits",
    "pensions",
    "medical_care",
    "medical_debt",
    "ship_shares",
    # Associates turn up on many steps (events, mishaps, benefits): each opens its box.
    "contact",
    "ally",
    "rival",
    "enemy",
)


def _chance(need: int, *, natural_two_fails: bool = False) -> int:
    """The percent chance 2D meets `need`: what a newcomer can weigh a choice by. Where a
    natural 2 always fails (survival, p16), at best 35 in 36 succeed."""
    floor = 3 if natural_two_fails else 2
    ways = sum(1 for a in range(1, 7) for b in range(1, 7) if a + b >= max(need, floor))
    return round(100 * ways / 36)


def _odds(
    path: Lifepath,
    target: Target | None,
    extra: int = 0,
    *,
    natural_two_fails: bool = False,
) -> dict[str, Any] | None:
    """A roll as the screen states it: its characteristic (the better, for "X or Y"), the
    target, the DM this Traveller brings, and the chance before any event's DM."""
    if target is None or path.chars is None:
        return None
    chars = path.chars
    usable = [c for c in target.characteristics if c in chars.full]
    if not usable:
        return {"label": f"{' or '.join(target.characteristics)} {target.target}+", "chance": None}
    best = max(usable, key=chars.dm)
    dm = chars.dm(best) + extra
    return {
        "label": f"{' or '.join(target.characteristics)} {target.target}+",
        "characteristic": best,
        "dm": dm,
        "chance": _chance(target.target - dm, natural_two_fails=natural_two_fails),
    }


def _qualify_odds(
    path: Lifepath, career: Career, assignment: str | None = None
) -> dict[str, Any] | None:
    """Qualification as `Lifepath.qualify` reads it: barred in an aging crisis, automatic by
    a characteristic or an academy, otherwise the roll with every DM already known. The
    assignment matters where a university DM names one (p14: Citizen corporate)."""
    target = career.qualification
    if target is None or path.chars is None:
        return None
    label = f"{' or '.join(target.characteristics)} {target.target}+"
    if path.crisis:
        return {"label": label, "chance": 0}
    auto = career.automatic_at
    if (auto and path.chars.full[auto[0]] >= auto[1]) or path._academy_entry(career.id):
        return {"label": "automatic", "chance": 100}
    # A look at the odds must not mark an event's qualification DM as spent.
    spend = list(path._spend)
    dms = path._qualify_dms(career, assignment or career.assignments[0].id, ())
    path._spend = spend
    return _odds(path, target, sum(d.value for d in dms))


def _guide(path: Lifepath, rules: Rules, pack: RulesPack) -> dict[str, Any]:
    """The term step's choices explained: what each career and education is, the rolls it asks
    for and this Traveller's chance at each, from the pack's own summaries."""
    raw_careers = pack.sections.get("careers", {})
    raw_edu = pack.sections.get("education", {})
    careers = []
    for c in rules.careers.values():
        if c.optional:
            continue
        raw = raw_careers.get(c.id, {})
        raw_assign = {str(a.get("id")): a for a in raw.get("assignments") or ()}
        careers.append(
            {
                "id": c.id,
                "summary": str(raw.get("summary", "")),
                "pages": c.pages,
                "qualify": _qualify_odds(path, c),
                "qualify_dms": [d.text for d in c.qualification_dms]
                + (
                    [f"DM{c.previous_career_dm:+d} for every previous career"]
                    if c.previous_career_dm and path.careers
                    else []
                ),
                "military": c.military,
                "assignments": [
                    {
                        "id": a.id,
                        "summary": str(raw_assign.get(a.id, {}).get("summary", "")),
                        "qualify": _qualify_odds(path, c, a.id),
                        "survival": _odds(path, a.survival, natural_two_fails=True),
                        "advancement": _odds(path, a.advancement),
                    }
                    for a in c.assignments
                ],
            }
        )
    education = [
        {
            "id": e.id,
            "summary": str(raw_edu.get(e.id, {}).get("summary", "")),
            "entry": _odds(path, e.entry, sum(d.value for d in path.worded_dms(e.entry_dms))),
            "graduation": _odds(path, e.graduation),
        }
        for e in rules.education.values()
    ]
    return {"careers": careers, "education": education}


def _skill_term(skill: Skill) -> dict[str, Any]:
    specs = ", ".join(x.name for x in skill.specialities)
    summary = f"{skill.summary} Specialties: {specs}." if specs else skill.summary
    return {
        "id": skill.id,
        "term": skill.name,
        "kind": "skill",
        "summary": summary,
        "pages": skill.pages,
        # A screen picks a specialty from these instead of asking for one typed.
        "specialities": [x.name for x in skill.specialities],
        # What each specialty covers, for the ⓘ on its card.
        "speciality_info": {x.name: x.summary for x in skill.specialities if x.summary},
    }


# Pack sections whose entries are things a Traveller can own, by name.
_GEAR_SECTIONS: Final = ("weapons", "armour", "equipment", "vehicles")
# A ship's line: the handful of numbers a player asks first.
_SHIP_STATS: Final = (
    ("type_code", "{}"),
    ("hull_tons", "{} tons"),
    ("jump", "Jump-{}"),
    ("thrust", "Thrust {}"),
    ("cargo", "cargo {} tons"),
    ("staterooms", "{} staterooms"),
)
_GEAR_STATS: Final = (
    ("tl", "TL{}"),
    ("cost", "Cr{}"),
    ("damage", "damage {}"),
    ("range", "range {}"),
    ("protection", "protection {}"),
    ("skill", "uses {}"),
)


def _named(section: Mapping[str, Mapping[str, Any]], name: str) -> Mapping[str, Any] | None:
    key = fold(name)
    for entry in section.values():
        aka = entry.get("aka")
        # The loader checks a section entry's name, not its other keys: a stray `aka` is skipped.
        names = [entry.get("name"), entry.get("id"), *(aka if isinstance(aka, list) else ())]
        if any(isinstance(n, str) and fold(n) == key for n in names):
            return entry
    return None


def _line(entry: Mapping[str, Any], stats: Sequence[tuple[str, str]]) -> str:
    return ", ".join(
        form.format(entry[k]) for k, form in stats if entry.get(k) not in (None, "", 0)
    )


def item_term(pack: RulesPack, name: str) -> dict[str, Any] | None:
    """What an item on the sheet is, from whatever the pack says of it: the gear or ship it
    names (a benefit item may point at its ship, as "Scout Ship" at the Scout/Courier), its
    glossary entry, and what the mustering-out table says the benefit gives."""
    parts: list[str] = []
    pages = ""
    benefit = _named(pack.section("benefit_items"), name) or {}
    ship_id = benefit.get("spacecraft")
    ship = (
        pack.section("spacecraft").get(ship_id) if isinstance(ship_id, str) else None
    ) or _named(pack.section("spacecraft"), name)
    gear = next(
        (g for sec in _GEAR_SECTIONS if (g := _named(pack.section(sec), name)) is not None), None
    )
    glossary = pack.term(name)
    for found, stats in ((ship, _SHIP_STATS), (gear, _GEAR_STATS)):
        if found is None:
            continue
        summary = str(found.get("summary") or "").strip()
        line = _line(found, stats)
        # A ship the benefit points at by another name says which hull it is.
        other = fold(str(found.get("name", name))) != fold(name)
        head = f"{found.get('name')}: {line}." if other and line else ""
        parts += [p for p in (summary, head or (f"{line}." if line else "")) if p]
        pages = pages or str(found.get("pages") or "")
    # The book's own entry already says what the benefit gives; the table's words would
    # repeat it, so they stand in only where it is silent.
    told = False
    if not parts and glossary is not None:
        parts.append(glossary.summary)
        pages, told = glossary.pages, True
    if not parts and benefit.get("summary"):
        parts.append(str(benefit["summary"]))
        pages, told = pages or str(benefit.get("pages") or ""), True
    tables = [] if told else pack.section("reference_tables").values()
    for table in tables:
        rows = table.get("rows")
        if not isinstance(rows, list):
            continue
        row = next(
            (
                r
                for r in rows
                if isinstance(r, Mapping) and fold(str(r.get("benefit", ""))) == fold(name)
            ),
            None,
        )
        if row and row.get("text"):
            parts.append(f"As a benefit: {row['text']}")
            pages = pages or str(table.get("pages") or "")
            break
    if not parts:
        return None
    return {
        "id": f"item_{fold(name).replace(' ', '_')}",
        "term": name,
        "kind": "item",
        "summary": " ".join(parts),
        "pages": pages,
        "aka": [],
        "see": [],
    }


def item_terms(pack: RulesPack, items: Sequence[str]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for name in items:
        if name not in out and (term := item_term(pack, name)) is not None:
            out[name] = term
    return out


def _help(pack: RulesPack, names: Sequence[str]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    out = []
    for n in names:
        entry = pack.term(n)
        if entry is not None and entry.id not in seen:
            seen.add(entry.id)
            out.append(entry.to_dict())
    return out


def _options(path: Lifepath, rules: Rules) -> dict[str, Any]:
    """What the current step offers to pick from, so a screen never guesses an id."""
    step = path.step
    if step is Step.BACKGROUND:
        return {"count": path.background_count(), "skills": list(BACKGROUND_SKILLS)}
    if step is Step.TERM:
        return {
            "careers": [
                {
                    "id": c.id,
                    "name": c.name,
                    "assignments": [{"id": a.id, "name": a.name} for a in c.assignments],
                    "drafted_only": c.forced_only,
                }
                for c in rules.careers.values()
                if not c.optional
            ],
            "education": [{"id": e.id, "name": e.name} for e in rules.education.values()]
            if path._education_open()
            else [],
            "forced": path.forced_next,
        }
    if step is Step.SKILL_ROLL:
        career = path.careers[path.current or 0].career
        rows = rules.career(career).tables
        # What each table can give, so the pick isn't blind.
        return {"tables": path.tables(), "rows": {t: list(rows.get(t, ())) for t in path.tables()}}
    if step is Step.EDUCATION_SKILLS:
        listed = rules.education[path.education["id"]].skills
        return {
            "skills": list(listed),
            # Each listed skill as it can be taken: one with specialties is offered once per
            # specialty, since the level-0 skill also rises to 1 on graduation.
            "choices": [
                f"{base} ({spec})" if spec else base
                for text in listed
                for base in [text.replace("(any)", "").strip()]
                for spec in (_package_specialities(base, rules) or [None])
            ],
        }
    if step in (Step.BASIC_TRAINING, Step.ACADEMY_SKILLS):
        record = path.careers[path.current or 0]
        career = rules.career(record.career)
        own = record.assignment if career.id in ASSIGNMENT_TRAINING else "service_skills"
        table = own if step is Step.BASIC_TRAINING else "service_skills"
        rows = career.tables[table]
        return {
            "table": list(rows),
            # Each row's options as the engine parses them, so `option` indexes the same list
            # a screen shows (an "or" inside brackets is not a choice).
            # `skill` false marks an option basic training cannot train (a characteristic change).
            "choices": [
                [
                    {
                        "label": ", ".join(_effect_label(e) for e in opt),
                        "skill": any(isinstance(e, SkillGain) for e in opt),
                    }
                    for opt in _parsed(row, rules)
                ]
                for row in rows
            ],
            "every_skill": bool(path.term.get("first_ever")) and step is Step.BASIC_TRAINING,
        }
    if step is Step.MUSTER:
        return {
            "rolls": path.muster.get("rolls", 0),
            "cash_rolls_left": max(0, CASH_ROLLS_MAX - path.cash_rolls),
            "columns": ["cash", "benefits"],
        }
    if step is Step.DONE:
        return {
            "packages": {
                pid: [
                    {
                        "label": text,
                        "specialities": _package_specialities(text, rules),
                        "taken": f"{pid}:{i}" in path.package_skills,
                    }
                    for i, text in enumerate(entries)
                ]
                for pid, entries in rules.packages.items()
            }
        }
    return {}


def _package_specialities(text: str, rules: Rules) -> list[str] | None:
    """A package entry with no named specialty ("Pilot 1", "Pilot (any) 1") asks for one,
    as `Lifepath.package_skill` does; None when it needs none."""
    raw = text.strip()
    base = raw[:-1].strip() if raw[-1:].isdigit() else raw
    named = None
    if "(" in base and base.endswith(")"):
        base, named = base[:-1].split("(", 1)
        named = None if fold(named) == "any" else named.strip()
    skill = fold(base)
    if named or skill not in WITH_SPECIALITIES:
        return None
    return sorted(rules.specialities.get(skill, ()))


def _parsed(text: str, rules: Rules) -> tuple[tuple[Effect, ...], ...]:
    try:
        return parse_entry(text, items=rules.items).options
    except RuleError:
        return ((Text(text),),)


def _effect_label(e: Effect) -> str:
    if isinstance(e, SkillGain):
        name = label(e.skill, e.speciality if e.speciality not in (None, "any") else None)
        return name if e.level is None else f"{name} {e.level}"
    if isinstance(e, CharChange):
        floor = f" (at least {e.at_least})" if e.at_least is not None else ""
        return f"{e.characteristic} {e.change:+d}{floor}"
    if isinstance(e, ShipShares):
        return f"{e.dice or e.count} ship shares"
    if isinstance(e, Associate):
        return e.kind if e.count == 1 else f"{e.count} {e.kind}s"
    if isinstance(e, Item):
        return e.name
    if isinstance(e, Text):
        return e.text
    return str(e)


def _speciality_choices(e: Effect, rules: Rules) -> list[str] | None:
    """What a skill in an option asks to be specialized in: its listed choices, the pack's
    specialties, or [] for any name; None when it needs no specialty."""
    if not isinstance(e, SkillGain) or e.level == 0:
        return None
    if e.choices:
        return list(e.choices)
    if e.speciality == "any" or (e.speciality is None and e.skill in WITH_SPECIALITIES):
        return sorted(rules.specialities.get(e.skill, ()))
    return None


def _table_roll_view(roll: Mapping[str, Any], rules: Rules) -> dict[str, Any]:
    """A held table roll with the ways it may be taken, and the words of a set row, so the
    screen can offer "take result 2 (Severely injured)" beside "roll twice, keep the lower"."""
    out = {**roll, "ways": roll_ways(roll)}
    table = rules.tables.get(str(roll["table"]))
    # A pack reloaded without that row fails the roll when taken, not the whole view.
    row = table.row_or_none(int(roll["result"])) if "result" in roll and table else None
    if row is not None:
        out["result_text"] = row.text
    return out


def _pending(path: Lifepath, rules: Rules, skills: Mapping[str, str]) -> list[dict[str, Any]]:
    """The items holding the lifepath, with what a screen needs to settle each: a choice's
    options as words, and which of them asks for a specialty. An event the pack left in
    words carries what its sentences ask for as ready actions, so no one types an effect."""
    out = []
    have = dict(path.skills.base)
    for p in path.pending:
        item = dict(p)
        if p["kind"] == "event" and p.get("rolls"):
            item["rolls"] = [_table_roll_view(r, rules) for r in p["rolls"]]
        if p["kind"] == "event" and p.get("text"):
            # A sheet saved before `untyped` was kept: words count when nothing was typed.
            words = p.get("untyped")
            if words is None:
                typed = any("by_hand" not in a for a in p.get("applied") or ())
                words = [] if typed else [{"text": p["text"], "table": None}]
            item["hints"] = [
                h
                for w in words
                for h in _uncovered(
                    event_hints(
                        str(w["text"]),
                        rules,
                        skills,
                        have,
                        injury=w.get("table") == "injury",
                        # A mishap an event sends you to never ends the career by itself: the
                        # event says whether you stay.
                        career_moves=w.get("table") != "mishap",
                    ),
                    w.get("covered") or (),
                )
            ]
            item["done"] = [
                t for a in p.get("applied") or () if "by_hand" not in a and (t := _typed_label(a))
            ]
            for hint in item["hints"]:
                for a in hint["actions"]:
                    if a.get("action") == "event_check":
                        a["chance"] = _check_chance(path, a["args"])
            item.update(picker(item["hints"], rules, skills, path.skills))
            if any(a.get("pick") == "convert" for h in item["hints"] for a in h["actions"]):
                # "That Ally becomes an Enemy" names one the Traveller has: list them to pick.
                item["associates"] = [
                    {
                        "index": i,
                        "kind": a["kind"],
                        "note": a.get("note", ""),
                        "about": a.get("about", ""),
                    }  # fmt: skip
                    for i, a in enumerate(path.associates)
                ]
        if p["kind"] == "item":
            # A budget benefit: every piece of the pack's gear it may be, and on a repeat
            # the skills it may be instead.
            benefit = str(p["benefit"])
            pick = rules.item_picks.get(fold(benefit))
            item["budget"] = pick.budget if pick else None
            item["tl"] = pick.tl if pick else None
            item["gear"] = [g.to_dict() for g in rules.gear_for(benefit)]
            item["repeat_skills"] = (
                [
                    {
                        "skill": name,
                        "specialities": sorted(rules.specialities.get(fold(name), ())) or None,
                    }
                    for name in pick.repeat_skills
                ]
                if pick and path.repeats(benefit)
                else []
            )
        if p["kind"] == "choice":
            entry = parse_entry(p["entry"], items=rules.items)
            item["options"] = [
                {
                    "label": ", ".join(_effect_label(e) for e in option),
                    "specialities": next(
                        (
                            c
                            for c in (_speciality_choices(e, rules) for e in option)
                            if c is not None
                        ),
                        None,
                    ),
                }
                for option in entry.options
            ]
        out.append(item)
    return out


def _typed_label(e: Mapping[str, Any]) -> str | None:
    """A typed effect the engine applied, in words, so the screen says what already happened.
    None for a table roll, which the screen asks for as its own step."""
    kind = next((k for k in ("contact", "ally", "rival", "enemy") if k in e), None)
    if kind:
        n = e[kind]
        return (
            f"Gained {'a' if kind[0] not in 'ae' else 'an'} {kind.title()}"
            if n == 1
            else (f"Gained {n} {kind.title()}s")
        )
    if "dm_next" in e:
        return f"DM{int(e.get('value', 0)):+d} on your next {e['dm_next']} roll"
    if "ejected" in e:
        return "Leave this career" if e["ejected"] else "You stay in this career"
    if e.get("promotion") or e.get("promoted"):
        return "Promoted"
    if "lose_benefit" in e:
        n = e["lose_benefit"]
        if n == "all":
            return "Lost every Benefit roll from this career"
        return f"Lost {n} Benefit roll"
    if "parole_threshold" in e:
        return f"Parole threshold {int(e['parole_threshold']):+d}"
    if e.get("fail_graduation"):
        return "You will not graduate this term"
    if "characteristic" in e and "change" in e:
        return f"{e['characteristic']} {e['change']}"
    if "gain" in e:
        return f"Gained {e['gain']} {e.get('level', '')}".strip()
    if "next_career" in e:
        return f"Next term: {str(e['next_career']).title()}"
    return None


def _covers(e: Mapping[str, Any], action: Mapping[str, Any]) -> bool:
    """Whether a typed effect the engine applied is what this hint action would apply."""
    if action.get("action") != "adjust":
        return False
    raw = action.get("args") or {}
    kind, args = str(raw.get("kind", "")), raw.get("args") or {}
    if kind in ("contact", "ally", "rival", "enemy"):
        return kind in e
    if kind == "dm":
        return e.get("dm_next") == args.get("which")
    if kind in ("eject", "stay"):
        return "ejected" in e
    if kind == "promotion":
        return bool(e.get("promotion") or e.get("promoted"))
    if kind == "benefit_rolls":
        return "lose_benefit" in e and (args.get("all") or int(args.get("change", 0)) < 0)
    if kind == "characteristic":
        return "change" in e and str(e.get("characteristic", "")).upper() == str(
            args.get("characteristic", "")
        )
    if kind == "skill":
        return "gain" in e and fold(str(e["gain"])) == fold(str(args.get("skill", "")))
    if kind == "table":
        return e.get("roll") == args.get("table")
    if kind == "next_career":
        return e.get("next_career") == args.get("career")
    if kind == "parole":
        return "parole_threshold" in e
    return False


def _uncovered(
    hints: Sequence[Mapping[str, Any]], covered: Sequence[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """An event's steps less what the pack typed and the engine already applied: a step left
    with nothing to do is dropped, so the typed part is never offered a second time."""
    if not covered:
        return [dict(h) for h in hints]
    out = []
    for h in hints:
        actions = [a for a in h["actions"] if not any(_covers(e, a) for e in covered)]
        if actions:
            out.append({**h, "actions": actions})
    return out


def _check_chance(path: Lifepath, args: Mapping[str, Any]) -> int | None:
    """An event check's chance, with the DMs `Lifepath.event_check` adds, so a player picks
    the skill they're best at by its number. None for PSI before it is tested."""
    dm = 0
    if "characteristic" in args:
        char = str(args["characteristic"])
        if path.chars is None or (char == "PSI" and path.psi is None):
            return None
        dm = char_dm(path.psi or 0) if char == "PSI" else path.chars.dm(char)
    if "skill" in args:
        dm += path.skills.check_dm(str(args["skill"]))
    return _chance(int(args["target"]) - dm)


def _check(path: Lifepath, rules: Rules) -> dict[str, Any] | None:
    """The roll the step makes, shown before it is rolled: which characteristics, the target,
    and the DMs already known. These mirror the DMs each `Lifepath` roll applies, so the card
    never states a target the roll then reads differently; None when no roll will be made."""
    step = path.step
    chars = path.chars
    if chars is None:
        return None
    dms: list[tuple[str, int]] = []
    kind = step.value
    if step in (Step.SURVIVAL, Step.ADVANCEMENT, Step.COMMISSION, Step.EARLY_COMMISSION):
        record = path.careers[path.current or 0]
        career = rules.career(record.career)
        if step is Step.SURVIVAL:
            target = career.assignment(record.assignment).survival
            if record.survival_dm:
                dms.append(("for this career, from an event", record.survival_dm))
        elif step is Step.ADVANCEMENT:
            if path.term.get("promoted"):
                return None
            target = career.assignment(record.assignment).advancement
        elif step is Step.COMMISSION:
            if path.term.get("promoted"):
                return None
            target = career.commission
            if record.terms:
                dms.append(("terms after the first", -record.terms))
            if path.dms.get("advancement"):
                dms.append(("advancement DM from an event", path.dms["advancement"]))
        else:
            edu = path.education
            if edu.get("academy") and edu.get("honours"):
                return None
            target, kind = career.commission, ""
            if edu.get("academy") or edu.get("honours"):
                dms.append(("graduate", 2))
    elif step is Step.GRADUATION:
        if path.term.get("no_graduation"):
            return None
        edu = rules.education[path.education["id"]]
        target, kind = edu.graduation, ""
        if edu.academy_of:
            dms += [(f"{c} 8+", 1) for c in ("END", "SOC") if chars.full[c] >= 8]
    else:
        return None
    if target is None:
        return None
    if kind and path.dms.get(kind):
        dms.append((f"{kind} DM from an event", path.dms[kind]))
    return {
        "roll": step.value,
        "target": target.target,
        "characteristics": [
            {"name": c, "value": chars.current(c), "dm": chars.dm(c)}
            for c in target.characteristics
            if c in chars.full
        ],
        "dms": [{"label": what, "value": value} for what, value in dms],
    }


def view(sheet: Mapping[str, Any], rules: Rules, pack: RulesPack) -> dict[str, Any]:
    """Everything a creation screen shows: the Traveller so far, the step, what it offers,
    the coach card's glossary boxes and the roll log."""
    path = load(sheet, rules)
    data = path_to_dict(path)
    data["upp"] = path.chars.upp() if path.chars else None
    return {
        "name": path.name,
        "pack": sheet.get("pack"),
        "step": path.step.value,
        "lifepath": data,
        # What each term was, in a line, for the history's term cards.
        "term_heads": headlines(path.log, rules, path.terms),
        "options": _options(path, rules),
        "guide": _guide(path, rules, pack) if path.step is Step.TERM else None,
        "pending": _pending(path, rules, {fold(k.name): k.name for k in pack.skills}),
        "check": _check(path, rules),
        # Items still named only by their budget benefit ("Weapon"): each can be chosen.
        "unchosen_items": [
            i for i, n in enumerate(path.items) if fold(n) in rules.item_picks and rules.gear_for(n)
        ],
        "help": _help(pack, STEP_TERMS.get(path.step, ())),
        "glossary": _help(pack, SHEET_TERMS),
        # Each item on the sheet's own box, keyed by the name the sheet shows.
        "item_terms": item_terms(pack, path.items),
        # What each characteristic and skill is for, keyed as the sheet names them, so every one
        # a screen shows can open its own box.
        "characteristics": {
            c: e.to_dict()
            for c in NAMES
            if (e := pack.term(c)) is not None and e.kind == "characteristic"
        },
        "skills": {fold(k.name): _skill_term(k) for k in pack.skills},
        "roll": _roll_view(sheet["roll"]) if isinstance(sheet.get("roll"), Mapping) else None,
        # Faces already seen for a step the rules refused: that step reads them again.
        "held": sheet.get("held"),
        # A skill under study between adventures, with its period's check, or null.
        "training": training.view(path.training, path.chars, path.skills),
        # Which steps roll, so a screen offers the dice before it sends the step.
        "rolls": sorted(name for name, a in ACTIONS.items() if a.dice is not None),
    }
