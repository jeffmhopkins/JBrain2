"""Read an event the pack left in words and offer each thing it says as a ready action.

A career event that the rules pack typed is applied by the engine. One it left in words ("Roll
EDU 8+ to increase any one skill you already have by one level") used to leave the player a
blank form. This reads the words, sentence by sentence, and offers each step they name as an
action the creation routes already take: a check (`event_check`), an adjustment (`adjust`), or
a pick from the player's own skills. The player still follows the text; nothing here decides
which branch of an "if" applies.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from jbrain.rpg.traveller.careers import Rules
from jbrain.rpg.traveller.characteristics import NAMES
from jbrain.rpg.traveller.skills import WITH_SPECIALITIES, Skills, fold

_ASSOCIATES = {
    "contact": "contact",
    "contacts": "contact",
    "ally": "ally",
    "allies": "ally",
    "rival": "rival",
    "rivals": "rival",
    "enemy": "enemy",
    "enemies": "enemy",
}
_DM_KINDS = ("qualification", "advancement", "commission", "benefit", "survival")
SENTENCE_MAX = 1000
_TARGET = re.compile(r"(\d+)\+")
_SKILL_LEVEL = re.compile(r"([A-Z][\w\-]*(?: [A-Za-z][\w\-]*)*(?: \([^)]*\))?) (\d)(?!\d|\+)")
_SENTENCE = re.compile(r"(?<=[.!?])\s+")
_BARE_ROLL = re.compile(r"\broll (?:2d|two dice)\b", re.I)
_IF_ROLL = re.compile(
    r"^(?:if you roll|if the roll is|on an?)\s+(\d+)(?:\s*(?:[-–]|or)\s*(\d+))?"
    r"(\+| or (?:less|lower)| or (?:more|higher))?",
    re.I,
)
# p15 education event 11: "flee and join the Drifter career next term or be drafted (roll 1D:
# 1-3 Army, 4-5 Marine, 6 Navy)". The engine rolls that list as this table.
WAR_DRAFT = "war_draft"
_WAR = re.compile(
    r"\bflee and join the (\w+) career next term or be drafted \(roll 1d:\s*([^)]*)\)", re.I
)
_WAR_ROW = re.compile(r"(\d)(?:\s*-\s*(\d))?\s+([a-z]+)", re.I)
_WAR_ESCAPE = re.compile(r"\bif you roll (STR|DEX|END|INT|EDU|SOC) (\d+)\+", re.I)
_EITHER_WAY = re.compile(r"^(?:in either case|either way|regardless|in any case|whatever)\b", re.I)


def war_draft_careers(text: str) -> dict[int, str] | None:
    """The 1D list of a "flee or be drafted" event, each face to a career id ("marine"), or
    None when the words have no such list or it leaves a face out."""
    m = _WAR.search(" ".join(text.split()))
    if not m:
        return None
    out: dict[int, str] = {}
    for row in _WAR_ROW.finditer(m.group(2)):
        low, high = int(row.group(1)), int(row.group(2) or row.group(1))
        out.update({face: row.group(3).lower() for face in range(low, high + 1)})
    return out if sorted(out) == list(range(1, 7)) else None


def _war_hints(text: str) -> list[dict[str, Any]] | None:
    """The war event as two steps, in the order they are played: first the roll that avoids
    the draft (written last), then, on a failure, fleeing or the draft's own die."""
    m = _WAR.search(" ".join(text.split()))
    if not m or war_draft_careers(text) is None:
        return None
    flee = m.group(1).lower()
    steps: list[dict[str, Any]] = []
    escape = _WAR_ESCAPE.search(text)
    if escape:
        char, target = escape.group(1).upper(), int(escape.group(2))
        steps.append(
            {
                "sentence": f"Roll {char} {target}+ to have strings pulled: you avoid the draft "
                "and may attempt graduation normally.",
                "actions": [
                    {
                        "label": f"Roll {char} {target}+",
                        "action": "event_check",
                        "args": {"target": target, "characteristic": char},
                        "dice": True,
                    }
                ],
                "when": None,
            }
        )
    steps.append(
        {
            "sentence": f"You can either flee and join the {flee.title()} career next term or be "
            f"drafted (roll 1D: {m.group(2).strip()}). Either way, you do not graduate.",
            "actions": [
                {
                    "label": f"Flee: {flee.title()} next term",
                    "action": "adjust",
                    "args": {"kind": "next_career", "args": {"career": flee}},
                },
                {
                    "label": "Be drafted: roll 1D",
                    "action": "adjust",
                    "args": {"kind": "table", "args": {"table": WAR_DRAFT}},
                },
            ],
            "when": "failure" if escape else None,
        }
    )
    return steps


def _bare_bound(m: re.Match[str]) -> tuple[int, bool] | None:
    """'If you roll 2', '2 or less', '8+', '2-6', '10-12': the bound and whether a roll at or
    above it counts. A bare middle number ('If you roll 7') is no bound and gets no roll."""
    low, high, tail = int(m.group(1)), m.group(2), (m.group(3) or "").lower()
    if high is not None:
        top = int(high)
        return (top, False) if low <= 2 else (low, True) if top >= 12 else None
    if tail == "+" or "more" in tail or "higher" in tail:
        return low, True
    if "less" in tail or "lower" in tail:
        return low, False
    return (2, False) if low == 2 else (12, True) if low == 12 else None


# "Roll EDU 8+ to avoid injury; if you succeed, gain ...": a clause after a semicolon that
# names a result is its own step, so it applies only on that result.
_CLAUSE = re.compile(
    r";\s*(?=(?:if you succeed|if successful|if you are successful|on a success|if you fail"
    r"|if you do not succeed|if unsuccessful|on a failure)\b)",
    re.I,
)
# A check made "to avoid injury": failing it means a roll on the Injury table.
_AVOID_INJURY = re.compile(r"\bto avoid (?:an? |being )?injur(?:y|ies|ed)\b", re.I)
_INJURED = re.compile(r"\binjur(?:y|ies|ed)\b", re.I)


def _sentences(text: str) -> list[str]:
    out: list[str] = []
    for sentence in _SENTENCE.split(" ".join(text.split())):
        parts = [p.strip() for p in _CLAUSE.split(sentence) if p.strip()]
        # Only a check ("Roll EDU 8+") has a result for the clause to follow.
        if len(parts) > 1 and not _TARGET.search(parts[0]):
            parts = [sentence.strip()]
        out.extend(p[0].upper() + p[1:] for p in parts)
    return out


def _base(name: str) -> tuple[str, str | None]:
    if "(" in name and name.endswith(")"):
        base, spec = name[:-1].split("(", 1)
        spec = spec.strip()
        return base.strip(), None if fold(spec) in ("any", "") or " or " in spec else spec
    return name.strip(), None


def _skill_action(
    name: str, level: int | None, rules: Rules, skills: Mapping[str, str], have: int | None
) -> dict[str, Any] | None:
    """A skill the words name, as an `adjust`. No level raises it by one (or to 1), as the
    engine's `gain` reads it; a specialty left open comes back as the list to pick from."""
    base, spec = _base(name)
    key = fold(base)
    if key not in skills:
        return None
    shown = f"{skills[key]} ({spec})" if spec else skills[key]
    needs = (
        sorted(rules.specialities.get(key, ())) if key in WITH_SPECIALITIES and not spec else None
    )
    if level is None and needs:
        # A specialty rises, not the skill: which one, and to what, is picked next.
        label = f"Raise a {shown} specialty by one level"
    elif level is None:
        label = f"Raise {shown} to {1 if have is None else have + 1}"
    else:
        label = f"Gain {shown} {level}"
    args: dict[str, Any] = {"skill": shown}
    if level is not None:
        args["level"] = level
    return {
        "label": label,
        "action": "adjust",
        "args": {"kind": "skill", "args": args},
        "specialities": needs,
    }


def _checks(sentence: str, skills: Mapping[str, str]) -> list[dict[str, Any]]:
    """'Roll Investigate 8+ or Streetwise 8+', 'Roll Art or Investigate 8+', 'throw END 8+'.
    Each target reads the names written since the last target, back to the verb."""
    verb = re.search(r"\b(roll|throw|make)\b", sentence, re.I)
    if not verb:
        return []
    out: list[dict[str, Any]] = []
    start = verb.end()
    for m in _TARGET.finditer(sentence, start):
        target = int(m.group(1))
        span = sentence[start : m.start()]
        start = m.end()
        for raw in re.split(r",|\bor\b|\beither\b|\band\b", span):
            # "... or treat with them and roll Persuade 10+": a second verb before its name.
            name = re.sub(r"^(?:roll|throw|make)\s+", "", raw.strip(" .:;"), flags=re.I)
            if not name:
                continue
            upper = name.upper()
            if upper in NAMES or upper == "PSI":
                out.append(
                    {
                        "label": f"Roll {upper} {target}+",
                        "action": "event_check",
                        "args": {"target": target, "characteristic": upper},
                        "dice": True,
                    }
                )
                continue
            base, spec = _base(name)
            if fold(base) in skills:
                shown = skills[fold(base)] + (f" ({spec})" if spec else "")
                out.append(
                    {
                        "label": f"Roll {shown} {target}+",
                        "action": "event_check",
                        # The specialty stays: a check reads its own level, not the base.
                        "args": {"target": target, "skill": shown},
                        "dice": True,
                    }
                )
    return out


def _gains(
    sentence: str, rules: Rules, skills: Mapping[str, str], have: Mapping[str, int]
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    low = sentence.lower()
    # "Gain one of Drive 1, Flyer 1 ..." and "Gain Gambler 1 or Deception 1".
    if re.search(r"\bgain\b", low):
        for m in _SKILL_LEVEL.finditer(sentence):
            # The match can start at "Gain either": drop words from the front until a skill.
            words = m.group(1).split(" ")
            for i in range(len(words)):
                action = _skill_action(" ".join(words[i:]), int(m.group(2)), rules, skills, None)
                if action:
                    out.append(action)
                    break
    # "Increase Mechanic, Drive ... or Engineer by one level", "one level in Gun Combat or
    # Leadership", "increase one of these skills by one level: Deception, Tactics".
    listed = bool(out)
    raise_words = re.search(r"\b(increase|(?:one|a) level (?:in|of))\b", low) or (
        not listed and re.search(r"\bgain one of\b", low)
    )
    if raise_words and "already have" not in low and "of your choice" not in low:
        for name in re.split(r",\s*|\s+or\s+|\s+and\s+|:\s*", sentence):
            name = re.sub(
                r"^.*?\b(?:increase|level (?:in|of)|skills by one level|gain one of)\s+",
                "",
                name,
                flags=re.I,
            )
            name = re.sub(r"\s+by one level.*$", "", name, flags=re.I).strip(" .")
            base, _ = _base(name)
            if fold(base) in skills and fold(base) not in ("one",):
                action = _skill_action(name, None, rules, skills, have.get(fold(base)))
                if action and action not in out:
                    out.append(action)
    if re.search(r"(skill|skills) (?:that |which )?you already have|any skill you have", low):
        out.append({"label": "Raise one of your skills by one level", "pick": "own_skill"})
    elif re.search(r"any (?:one )?skill (?:of your choice|except)|any skill of your choice", low):
        level = 1 if "level 1" in low else 0 if "level 0" in low else None
        out.append(
            {
                "label": "Choose any skill"
                + (" (+1 level)" if level is None else f" at level {level}"),
                "pick": "any_skill",
                "level": level,
            }
        )
    return out


def _associates(sentence: str) -> list[dict[str, Any]]:
    """The book capitalizes an associate it means as one ("gain an Enemy"); only those named
    after what grants them count, so "one of your Contacts betrays you" adds no Contact."""
    out = []
    kinds = [
        (m.start(), _ASSOCIATES[m.group(1).lower()])
        for m in re.finditer(r"\b(Contacts?|Ally|Allies|Rivals?|Enemy|Enemies)\b", sentence)
    ]
    # "That Contact or Ally becomes a Rival or Enemy" turns one the Traveller has; it adds none.
    turn = re.search(r"\b(becomes?|turns? into)\b", sentence, re.I)
    # "Gain a Contact, who becomes an Ally" grants first: that one is read as a grant.
    granted = re.search(r"\bgains?\b", sentence[: turn.start()], re.I) if turn else None
    if granted and turn:
        # One associate, gained as what they are now; what they may become is the story's.
        kinds = [(at, k) for at, k in kinds if granted.start() < at < turn.start()][:1]
    if turn and not granted:
        before = list(dict.fromkeys(k for at, k in kinds if at < turn.start()))
        after = list(dict.fromkeys(k for at, k in kinds if at > turn.start()))
        if before and after:
            names = " or ".join(k.title() for k in before)
            into = " or ".join(k.title() for k in after)
            article = "an" if after[0][0] in "ae" else "a"
            label = f"Turn your {names} into {article} {into}"
            return [{"label": label, "pick": "convert", "from": before, "to": after}]
    grant = re.search(r"\b(gain|gains|becomes?|as an?|or an?)\b", sentence, re.I)
    if not grant:
        return out
    for at, kind in kinds:
        if at < grant.start():
            continue
        label = f"Add {'an' if kind[0] in 'ae' else 'a'} {kind.title()}"
        action = {"label": label, "action": "adjust", "args": {"kind": kind, "args": {}}}
        if action not in out:
            out.append(action)
    return out


def _numbers(sentence: str, injury: bool = False) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    low = sentence.lower()
    for m in re.finditer(
        r"dm\s*([+-]\d+)\s+to\s+(?:\w+\s+){0,4}?(" + "|".join(_DM_KINDS) + ")", low
    ):
        value, which = int(m.group(1)), m.group(2)
        if which == "survival" and re.search(r"\bto all\b", m.group(0)):
            # p55 "DM+1 to all Survival rolls in this career": kept, not spent on one roll.
            out.append(
                {
                    "label": f"DM{value:+d} on every Survival roll in this career",
                    "action": "adjust",
                    "args": {"kind": "dm", "args": {"which": which, "value": value,
                                                    "lasting": True}},
                }
            )  # fmt: skip
            continue
        out.append(
            {
                "label": f"DM{value:+d} on your next {which.title()} roll",
                "action": "adjust",
                "args": {"kind": "dm", "args": {"which": which, "value": value}},
            }
        )
    if re.search(r"extra benefit roll|keep (?:the|your) benefit roll|retain this term's benefit"
                 r"|take a benefit roll for this term", low):  # fmt: skip
        out.append(
            {"label": "One more Benefit roll", "action": "adjust",
             "args": {"kind": "benefit_rolls", "args": {"change": 1}}}
        )  # fmt: skip
    if re.search(r"lose all benefit(?:s| rolls?)\b", low):
        out.append(
            {"label": "Lose every Benefit roll from this career", "action": "adjust",
             "args": {"kind": "benefit_rolls", "args": {"all": True}}}
        )  # fmt: skip
    elif re.search(r"lose (?:one|a) benefit roll", low):
        out.append(
            {"label": "One Benefit roll fewer", "action": "adjust",
             "args": {"kind": "benefit_rolls", "args": {"change": -1}}}
        )  # fmt: skip
    for m in re.finditer(
        r"(gain|lose|reduce your|increase your|reduce|raise)\s+(?:one\s+|your\s+)?"
        r"((?:str|dex|end|int|edu|soc)(?:(?:\s*,\s*|\s+or\s+)(?:str|dex|end|int|edu|soc))*)\b"
        r"(?!\s+by\s+\d+d)(?:\s+by\s+(\d)(?![d\d]))?",
        low,
    ):
        sign = -1 if m.group(1).startswith(("lose", "reduce")) else 1
        size = int(m.group(3) or 1)
        hurt = {"injury": True} if injury and sign < 0 else {}
        # "Reduce STR, DEX or END by 1" (p35): one of a list.
        for c in re.split(r"\s*,\s*|\s+or\s+", m.group(2)):
            out.append(
                {
                    "label": f"{c.upper()} {sign * size:+d}",
                    "action": "adjust",
                    "args": {"kind": "characteristic",
                             "args": {"characteristic": c.upper(), "change": sign * size, **hurt}},
                }
            )  # fmt: skip
    for m in re.finditer(r"([+-]\d) (str|dex|end|int|edu|soc)\b", low):
        change = int(m.group(1))
        out.append(
            {
                "label": f"{m.group(2).upper()} {change:+d}",
                "action": "adjust",
                "args": {"kind": "characteristic",
                         "args": {"characteristic": m.group(2).upper(), "change": change}},
            }
        )  # fmt: skip
    return out


# "Roll twice on the Injury Table and take the lower result": one roll that keeps the worse.
_TWICE_LOWER = re.compile(r"\btwice\b.*\b(?:take|taking|keep|keeping) the lower\b", re.I)
_TWICE_HIGHER = re.compile(r"\btwice\b.*\b(?:take|taking|keep|keeping) the higher\b", re.I)
_SAME_AS = re.compile(r"same as (?:a )?result of (\d+)\b")
_FOR_OTHERS = re.compile(r"\s*for (?:them|him|her|that person|each of them)\b")


def _tables(sentence: str, rules: Rules) -> list[dict[str, Any]]:
    out = []
    low = sentence.lower()
    if "mishap table" in low:
        # The career's own mishaps: the engine rolls them as the "mishap" table.
        out.append(
            {"label": "Roll on the Mishap table", "action": "adjust",
             "args": {"kind": "table", "args": {"table": "mishap"}}}
        )  # fmt: skip
    for m in re.finditer(r"on the ([a-z][a-z ]+?) table", low):
        table = "_".join(m.group(1).split())
        after = low[m.end() :]
        # "Roll on the Injury Table for them": someone else is hurt, not this Traveller.
        if table not in rules.tables or table == "draft" or _FOR_OTHERS.match(after):
            continue
        args: dict[str, Any] = {"table": table}
        label = f"Roll on the {m.group(1).title()} table"
        # The words around this table only: a sentence may name two tables.
        near = low[max(0, m.start() - 40) : m.end() + 40]
        same = _SAME_AS.search(low[max(0, m.start() - 40) : m.end()])
        if same and rules.tables[table].row_or_none(int(same.group(1))) is not None:
            # "The same as a result of 2 on the Injury Table": that row, not a roll.
            args["or_result"] = int(same.group(1))
            label = f"Take result {same.group(1)} on the {m.group(1).title()} table"
        elif _TWICE_LOWER.search(near):
            args["lowest_of"] = 2
            label = f"Roll twice on the {m.group(1).title()} table, keep the lower"
        elif _TWICE_HIGHER.search(near):
            args["highest_of"] = 2
            label = f"Roll twice on the {m.group(1).title()} table, keep the higher"
        out.append({"label": label, "action": "adjust", "args": {"kind": "table", "args": args}})
    return out


def _career(sentence: str, rules: Rules) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    low = sentence.lower()
    if re.search(r"not ejected", low):
        pass  # Staying is what happens anyway; offering it only reads as a choice.
    elif re.search(r"may (?:stay|continue)|you do not have to leave", low):
        out.append({"label": "Stay in this career", "action": "adjust",
                    "args": {"kind": "stay", "args": {}}})  # fmt: skip
    elif re.search(r"ejected|leave (?:this|the) career|ending your career|job is gone|must leave",
                   low):  # fmt: skip
        out.append({"label": "Leave this career", "action": "adjust",
                    "args": {"kind": "eject", "args": {}}})  # fmt: skip
    for m in re.finditer(r"take the (\w+) career (?:in|for) your next term", low):
        if m.group(1) in rules.careers:
            out.append(
                {"label": f"Next term: {m.group(1).title()}", "action": "adjust",
                 "args": {"kind": "next_career", "args": {"career": m.group(1)}}}
            )  # fmt: skip
    if "automatically promoted" in low:
        out.append({"label": "Promotion", "action": "adjust",
                    "args": {"kind": "promotion", "args": {}}})  # fmt: skip
    for m in re.finditer(
        r"(raise|increase|reduce) (?:your )?parole threshold by ([+-]?\d)(?![d\d])", low
    ):
        size = abs(int(m.group(2)))
        change = -size if m.group(1) == "reduce" else size
        out.append({"label": f"Parole threshold {change:+d}", "action": "adjust",
                    "args": {"kind": "parole", "args": {"change": change}}})  # fmt: skip
    # p55: the lawyer's "reduce your Parole Threshold by 1D", a transfer's "Re-roll" of it.
    if re.search(r"reduce (?:your )?parole threshold by 1d\b", low):
        out.append({"label": "Parole threshold -1D", "action": "parole_roll",
                    "args": {"how": "reduce"}, "dice": True})  # fmt: skip
    if re.search(r"re-?roll (?:your )?parole threshold", low):
        out.append({"label": "Re-roll the parole threshold (1D+4)", "action": "parole_roll",
                    "args": {"how": "reroll"}, "dice": True})  # fmt: skip
    return out


def event_hints(
    text: str,
    rules: Rules,
    skills: Mapping[str, str],
    have: Mapping[str, int],
    *,
    injury: bool = False,
    career_moves: bool = True,
) -> list[dict[str, Any]]:
    """Each sentence of an event that names something to do, with those things as actions.
    `skills` is every skill the pack names (folded to display name); `have` is the
    Traveller's own (folded name to level), for the 'raise X to N' labels. `injury` marks
    a characteristic lost as an injury (medical care can restore it); `career_moves` off
    drops 'leave/stay' for words that cannot decide it."""
    war = _war_hints(text)
    if war is not None:
        return war
    out = []
    sentences = [sentence[:SENTENCE_MAX] for sentence in _sentences(text)]
    # "In addition, roll 2D. If you roll 2, ...": a bare roll the next sentence reads.
    bare: dict[int, tuple[dict[str, Any], str]] = {}
    for i, (sentence, after) in enumerate(zip(sentences, sentences[1:], strict=False)):
        if _BARE_ROLL.search(sentence) and not _TARGET.search(sentence):
            m = _IF_ROLL.match(after)
            bound = _bare_bound(m) if m else None
            if bound:
                n, more = bound
                check = {
                    "label": f"Roll 2D: {n} or {'more' if more else 'less'} counts",
                    "action": "event_check",
                    "args": {"target": n if more else n + 1},
                    "dice": True,
                }
                bare[i] = (check, "success" if more else "failure")
    carry: str | None = None
    # Where an injury step was added for "to avoid injury": dropped again if a failure
    # sentence spells out the injury itself, so the Traveller is never hurt twice.
    pending_injury: int | None = None
    for i, sentence in enumerate(sentences):
        # A pack sentence is short; a cap keeps a pathological one from stalling every view.
        actions: list[dict[str, Any]] = []
        found_all = [
            _checks(sentence, skills),
            _gains(sentence, rules, skills, have),
            _associates(sentence),
            _numbers(sentence, injury),
            _tables(sentence, rules),
            _physical(sentence),
        ]
        if career_moves:
            found_all.append(_career(sentence, rules))
        if i in bare:
            found_all.insert(0, [bare[i][0]])
        for found in found_all:
            actions.extend(a for a in found if a not in actions)
        when = _when(sentence)
        if i - 1 in bare:
            when = bare[i - 1][1]
        if not actions:
            # "If successful, you become a leading figure. Gain one Ally...": the condition
            # stands alone and governs the sentence that names the reward.
            carry = when
            continue
        checks = any(a.get("action") == "event_check" for a in actions)
        if when is None and not checks and not _EITHER_WAY.match(sentence):
            when = carry
        carry = None
        if pending_injury is not None and (when == "failure" or checks):
            # Only a failure that names the injury itself replaces the added step: "If you
            # fail, gain an Enemy" is a further penalty, and the roll still hurts.
            if when == "failure" and _INJURED.search(sentence):
                del out[pending_injury]
            pending_injury = None
        out.append({"sentence": sentence, "actions": actions, "when": when})
        if checks and _AVOID_INJURY.search(sentence) and "injury" in rules.tables:
            pending_injury = len(out)
            out.append(
                {
                    "sentence": "If you fail, you are injured: roll on the Injury table.",
                    "actions": [
                        {
                            "label": "Roll on the Injury table",
                            "action": "adjust",
                            "args": {"kind": "table", "args": {"table": "injury"}},
                        }
                    ],
                    "when": "failure",
                }
            )
    return out


_SUCCEED = re.compile(
    r"^(?:if you succeed|succeed|if successful|if you are successful|on a success)\b"
)
_FAIL = re.compile(r"^(?:if you fail|fail|if you do not succeed|if unsuccessful|on a failure)\b")


def _when(sentence: str) -> str | None:
    """'If you succeed, ...' or 'If you fail, ...': the step that follows a check applies only
    on that result, so a screen can skip it on the other."""
    low = sentence.lower()
    if _SUCCEED.match(low):
        return "success"
    if _FAIL.match(low):
        return "failure"
    return None


def _physical(sentence: str) -> list[dict[str, Any]]:
    """'reduce one physical characteristic by 1D' (rolled once one is named), and 'reduce any
    physical characteristic by 2' or 'two other physical characteristics by 2' (picked)."""
    low = sentence.lower()
    out: list[dict[str, Any]] = []
    for m in re.finditer(r"(one|any|two other|another) physical characteristics? by (1d|\d)", low):
        count = 2 if m.group(1) == "two other" else 1
        if m.group(2) == "1d":
            out.append({"label": "Lose 1D from STR, DEX or END", "pick": "injury_dice"})
            continue
        size = int(m.group(2))
        out.extend(
            {
                "label": f"{c} -{size}",
                "action": "adjust",
                "args": {"kind": "characteristic",
                         "args": {"characteristic": c, "change": -size, "injury": True}},
                "count": count,
            }
            for c in ("STR", "DEX", "END")
        )  # fmt: skip
    return out


def picker(
    hints: Sequence[Mapping[str, Any]], rules: Rules, skills: Mapping[str, str], held: Skills
) -> dict[str, Any]:
    """What an 'any skill you already have' or 'any skill of your choice' hint picks from:
    the Traveller's own skills with what each becomes, and every skill with its specialties."""
    picks = {a.get("pick") for h in hints for a in h["actions"]}
    out: dict[str, Any] = {}
    if "own_skill" in picks:
        own: list[dict[str, Any]] = []
        for key in sorted(set(held.base) | set(held.specialities)):
            name = skills.get(key, key.title())
            specs = held.specialities.get(key, {})
            if key in WITH_SPECIALITIES:
                # A specialty is what rises; one not yet held starts at 1.
                for spec, lvl in sorted(specs.items()):
                    shown = f"{name} ({spec.title()})"
                    own.append({"label": f"{shown} {lvl} → {lvl + 1}", "skill": shown,
                                "specialities": None})  # fmt: skip
                others = sorted(rules.specialities.get(key, frozenset()) - set(specs))
                if others:
                    own.append({"label": f"{name}: a new specialty at 1", "skill": name,
                                "specialities": others})  # fmt: skip
            else:
                lvl = held.base[key]
                own.append({"label": f"{name} {lvl} → {lvl + 1}", "skill": name,
                            "specialities": None})  # fmt: skip
        out["own_skills"] = own
    if "any_skill" in picks:
        out["any_skills"] = [
            {
                "skill": name,
                "specialities": sorted(rules.specialities.get(key, ()))
                if key in WITH_SPECIALITIES
                else None,
            }
            for key, name in sorted(skills.items(), key=lambda kv: kv[1])
        ]
    return out
