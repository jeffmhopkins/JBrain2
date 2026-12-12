"""A roster character as a file and back: the JSON backup, its readable Markdown sheet, and
the import that makes a new character from the JSON (owner, 2026-12-10).

The JSON is the backup: the sheet and story whole, and the portrait's bytes, so a character
can leave the box and come back as it was. It carries the sheet as a client may see it
(`creation.public`): a Traveller part-made keeps the boards that hide the owner's next dice on
the box, and an import deals that step's dice afresh.

An import is text from outside the box, so nothing in it is trusted: every field is rebuilt
through the same code that made it (a Traveller's lifepath through its rules pack, a dice-pool
character through the engine, the story through the intake's caps, the portrait through the
image re-encoder), and a file that does not rebuild is refused with the reason. An import
always makes a new character; it never overwrites one.

The Markdown sheet is for reading, and is also what the Traveller rules persona reads when it
looks a character up.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
from collections.abc import Collection, Mapping
from datetime import UTC, datetime
from typing import Any, Final

from jbrain.rpg.engine import (
    ATTRIBUTE_OF,
    ATTRIBUTES,
    MAX_RATING,
    STRESS_MAX,
    TRAUMA_MAX,
    Character,
    RuleError,
)
from jbrain.rpg.intake import NAME_MAX, clean_story
from jbrain.rpg.setting import RULESETS
from jbrain.rpg.store import CharacterRow
from jbrain.rpg.traveller import inventory
from jbrain.rpg.traveller.careers import Rules
from jbrain.rpg.traveller.characteristics import NAMES
from jbrain.rpg.traveller.creation import ACTIONS, ARGS_CHARS_MAX, SIDES, public
from jbrain.rpg.traveller.lifepath import ASSOCIATE_KINDS, NOTE_MAX, Step
from jbrain.rpg.traveller.lifepath import from_dict as path_from_dict
from jbrain.rpg.traveller.lifepath import to_dict as path_to_dict
from jbrain.rpg.traveller.play import LOOK_MARK_MAX, body_of, condition, skill_list, skills_of

FORMAT: Final = "jbrain.rpg.character"
VERSION: Final = 1
# A whole export: the sheet and story are a few tens of KB, the portrait a 512 px WebP.
IMPORT_MAX_BYTES: Final = 4_000_000
_SKILL: Final = re.compile(r"^[A-Za-z][A-Za-z0-9 ()'/&-]{0,59}$")
# A term number as a JSON key: ASCII digits only, since `"²".isdigit()` holds and `int` refuses it.
_TERM_KEY: Final = re.compile(r"[0-9]{1,3}")
_STORY_LABELS: Final = {
    "look": "Current appearance",
    "drive": "Drive",
    "flaw": "Flaw",
    "voice": "Voice",
    "personality": "Personality",
    "history": "History",
}


class ImportError_(ValueError):
    """A file the import refuses, with what is wrong in words for the owner."""


# ---------- export ----------


def export_json(
    row: CharacterRow, portrait: bytes | None, *, now: datetime | None = None
) -> dict[str, Any]:
    sheet = public(row.sheet) if row.ruleset == "traveller" else dict(row.sheet)
    return {
        "format": FORMAT,
        "version": VERSION,
        "exported_at": (now or datetime.now(UTC)).isoformat(),
        "character": {
            "name": row.name,
            "ruleset": row.ruleset,
            "sheet": sheet,
            "story": dict(row.story),
            "portrait_webp": base64.b64encode(portrait).decode("ascii") if portrait else None,
        },
    }


def filename(row: CharacterRow, ext: str) -> str:
    """`dave-traveller.json`: the name kept to letters, digits and dashes, safe in a header."""
    stem = "".join(ch if ch.isascii() and ch.isalnum() else "-" for ch in row.name.lower())
    stem = "-".join(p for p in stem.split("-") if p)[:60] or "character"
    return f"{stem}-{row.ruleset}.{ext}"


def _story_md(story: Mapping[str, Any]) -> list[str]:
    out: list[str] = []
    for key, label in _STORY_LABELS.items():
        value = story.get(key)
        if isinstance(value, str) and value.strip():
            out += [f"## {label}", "", value.strip(), ""]
    return out


def markdown(row: CharacterRow, *, now: datetime | None = None) -> str:
    """The character as a readable sheet. Never raises on an odd sheet: what can't be read
    is said to be unreadable, and the rest still shows."""
    when = (now or datetime.now(UTC)).date().isoformat()
    if row.ruleset == "traveller":
        body = _traveller_md(row.sheet)
        rules = f"Traveller · rules pack `{row.sheet.get('pack')}`"
    else:
        body = _fitd_md(row.sheet)
        rules = f"Forged in the Dark · setting `{row.sheet.get('setting')}`"
    head = [f"# {row.name}", "", f"*{rules} · exported {when}*", ""]
    tail = _story_md(row.story)
    return "\n".join(head + body + tail).rstrip() + "\n"


def _fitd_md(sheet: Mapping[str, Any]) -> list[str]:
    try:
        c = Character.from_dict(dict(sheet))
    except (KeyError, TypeError, ValueError, RuleError):
        return ["(This sheet can't be read.)", ""]
    out = [f"**Playbook:** {c.playbook}", ""]
    if c.dead:
        out += ["**Dead.**", ""]
    out += ["## Actions", ""]
    for attribute in ATTRIBUTES:
        dots = ", ".join(
            f"{a} {c.actions.get(a, 0)}" for a, of in ATTRIBUTE_OF.items() if of == attribute
        )
        out.append(f"- **{attribute.capitalize()}:** {dots}")
    harm = "; ".join(f"level {lv}: {', '.join(h)}" for lv, h in sorted(c.harm.items()) if h)
    out += [
        "",
        f"**Stress:** {c.stress}/{STRESS_MAX} · **Trauma:** {', '.join(c.trauma) or 'none'}",
        f"**Harm:** {harm or 'none'}",
        f"**Abilities:** {', '.join(c.abilities) or 'none'}",
        "**Experience:** " + ", ".join(f"{k} {v}" for k, v in c.xp.items()),
        "",
    ]
    return out


def _count(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _injury(i: Mapping[str, Any]) -> str:
    what = i.get("text") or i.get("what")
    if what:
        return str(what)
    lost = f"{i.get('characteristic', '?')} -{i.get('points', '?')}"
    career = f" (in {_title(i.get('career')).lower()})" if i.get("career") else ""
    return f"Injured: {lost}{career}"


def _title(value: Any) -> str:
    return str(value or "").replace("_", " ").strip().capitalize()


def _log_line(e: Mapping[str, Any]) -> str:
    what = str(e.get("what") or "").strip()
    text = str(e.get("text") or e.get("entry") or e.get("result") or "").strip()
    if what in ("event", "mishap") and text:
        return f"{what.capitalize()}: {text}"
    if text:
        return f"{what.capitalize()}: {text}" if what else text
    extras = ", ".join(
        f"{k} {v}"
        for k, v in e.items()
        if k not in ("term", "what") and isinstance(v, str | int) and not isinstance(v, bool)
    )
    return f"{what.capitalize()}" + (f" ({extras})" if extras else "")


def _traveller_md(sheet: Mapping[str, Any]) -> list[str]:
    path = sheet.get("lifepath")
    if not isinstance(path, Mapping):
        return ["(This Traveller has no lifepath yet.)", ""]
    out: list[str] = []
    step = str(path.get("step") or "")
    if step not in ("done", "dead"):
        out += [f"*Still being made: the {step} step.*", ""]
    try:
        body = body_of(sheet) if path.get("chars") else None
    except (RuleError, KeyError, TypeError, ValueError, AttributeError):
        body = None
    if body is not None:
        out += [
            "## Characteristics",
            "",
            "| " + " | ".join(NAMES) + " |",
            "|" + "---|" * len(NAMES),
            "| " + " | ".join(f"{body.current(k)} ({body.dm(k):+d})" for k in NAMES) + " |",
            "",
        ]
        lost = {k: body.full[k] - body.current(k) for k in NAMES if body.current(k) != body.full[k]}
        hurt = f" · lost {', '.join(f'{k} {v}' for k, v in lost.items())}" if lost else ""
        state = condition(
            body, dead=bool(sheet.get("dead")) or step == "dead", awake=bool(sheet.get("awake"))
        )
        out += [f"**UPP** {body.upp()} · **Age** {path.get('age')} · {state}{hurt}", ""]
    try:
        skills = skill_list(skills_of(sheet))
    except (RuleError, KeyError, TypeError, ValueError, AttributeError):
        skills = []
    out += ["## Skills", ""]
    out += [f"- {name} {level}" for name, level in skills] or ["- none"]
    out.append("")
    careers = [c for c in path.get("careers") or [] if isinstance(c, Mapping)]
    if careers:
        out += ["## Careers", ""]
        for c in careers:
            terms = c.get("terms") or 0
            officer = c.get("officer_rank")
            rank = f"officer rank {officer}" if officer is not None else f"rank {c.get('rank', 0)}"
            done = ", mustered out" if c.get("mustered") else ""
            out.append(
                f"- {_title(c.get('career'))} ({_title(c.get('assignment')).lower()}):"
                f" {terms} term{'s' if terms != 1 else ''}, {rank}{done}"
            )
        out.append("")
    credits = path.get("credits")
    money = [f"Cr{credits:,}" if _count(credits) is not None else "Cr0"]
    for key, label in (("pension", "pension"), ("debt", "debt"), ("ship_shares", "ship shares")):
        value = _count(path.get(key))
        if value:
            money.append(f"{label} {value:,}")
    out += ["## Credits and gear", "", " · ".join(money), ""]
    out += [f"- {item}" for item in path.get("items") or []] or ["- none listed"]
    out.append("")
    associates = [a for a in path.get("associates") or [] if isinstance(a, Mapping)]
    if associates:
        out += ["## People", ""]
        for a in associates:
            about = f" {a['about']}" if a.get("about") else ""
            note = f": {a['note']}" if a.get("note") else ""
            out.append(f"- {_title(a.get('kind'))}{about}{note}")
        out.append("")
    injuries = [i for i in path.get("injuries") or [] if isinstance(i, Mapping)]
    if injuries:
        out += ["## Injuries", ""]
        out += [f"- {_injury(i)}" for i in injuries]
        out.append("")
    if sheet.get("marks"):
        out += ["## Marked in play", "", str(sheet["marks"]), ""]
    out += _gear_md(sheet)
    out += _terms_md(path)
    return out


_GEAR_VERBS: Final = {
    "start": "Started with",
    "gain": "Gained",
    "buy": "Bought",
    "lose": "Lost",
    "sell": "Sold",
    "note": "Noted",
}


def _gear_md(sheet: Mapping[str, Any]) -> list[str]:
    """The gear log, oldest first: what came and went, when, where and why."""
    try:
        log = inventory.log_of(sheet)
    except (TypeError, ValueError, AttributeError):
        return []
    if not log:
        return []
    out = ["## Gear log", ""]
    for e in log:
        when = str(e.get("at") or "")[:10] or "before play"
        qty = f"{e['qty']} × " if int(e.get("qty") or 1) > 1 and e.get("change") != "note" else ""
        money = f", Cr{e['cost']:,}" if isinstance(e.get("cost"), int) else ""
        why = f": {e['why']}" if e.get("why") else ""
        verb = _GEAR_VERBS.get(str(e.get("change")), str(e.get("change")))
        out.append(f"- {when} · {verb} {qty}{e.get('item')}{money}{why}")
    out.append("")
    return out


def _terms_md(path: Mapping[str, Any]) -> list[str]:
    log = [e for e in path.get("log") or [] if isinstance(e, Mapping)]
    notes = path.get("notes") if isinstance(path.get("notes"), Mapping) else {}
    by_term: dict[int, list[Mapping[str, Any]]] = {}
    for e in log:
        term = e.get("term")
        by_term.setdefault(term if isinstance(term, int) else 0, []).append(e)
    for key in notes or {}:
        if _TERM_KEY.fullmatch(str(key)):
            by_term.setdefault(int(key), [])
    if not by_term:
        return []
    terms = path.get("terms")
    lived = terms if isinstance(terms, int) else 0
    out = ["## Life, term by term", ""]
    for term in sorted(by_term):
        if term > lived:
            out += ["### After the last term", ""]
        else:
            out += [f"### Term {term} (age {18 + (term - 1) * 4} to {18 + term * 4})", ""]
        out += [f"- {_log_line(e)}" for e in by_term[term]]
        note = (notes or {}).get(str(term))
        if isinstance(note, str) and note.strip():
            out += ["", f"> {note.strip()}"]
        out.append("")
    return out


# ---------- import ----------

# A real sheet is a few tens of KB; a backup's sheet past this was not made on a box.
# The gear log alone may come near 160k (`inventory.LOG_MAX`).
SHEET_MAX_CHARS: Final = 400_000
_DEPTH_MAX: Final = 8
_TEXT_MAX: Final = 2_000
_ITEM_MAX: Final = 200
_LIST_MAX: Final = 500
_MONEY_MAX: Final = 10**10
_COUNTS: Final = {
    "age": (0, 200),
    "terms": (0, 40),
    "credits": (0, _MONEY_MAX),
    "debt": (0, _MONEY_MAX),
    "pension": (0, _MONEY_MAX),
    "ship_shares": (0, 10_000),
    "cash_rolls": (0, 10),
}
_FLAGS: Final = ("drafted", "crisis", "finishing", "between")
_SHORT_LISTS: Final = ("items", "connections", "package_skills")
_RECORD_LISTS: Final = ("associates", "injuries", "log", "pending")


def _plain(value: Any, where: str, depth: int = 0) -> None:
    """JSON that a sheet could hold: shallow, every string short."""
    if depth > _DEPTH_MAX:
        raise ImportError_(f"{where} is nested too deep.")
    if isinstance(value, str):
        if len(value) > _TEXT_MAX:
            raise ImportError_(f"{where} holds text longer than {_TEXT_MAX} characters.")
    elif isinstance(value, Mapping):
        if len(value) > _LIST_MAX:
            raise ImportError_(f"{where} has too many entries.")
        for k, v in value.items():
            if not isinstance(k, str) or len(k) > 100:
                raise ImportError_(f"{where} has a key that isn't a short name.")
            _plain(v, where, depth + 1)
    elif isinstance(value, list):
        if len(value) > _LIST_MAX * 4:
            raise ImportError_(f"{where} has too many entries.")
        for v in value:
            _plain(v, where, depth + 1)
    elif value is not None and not isinstance(value, bool | int | float):
        raise ImportError_(f"{where} holds something that isn't plain JSON.")


def check_lifepath(raw: Mapping[str, Any]) -> None:
    """The lifepath's own fields typed before the rules read it: `from_dict` takes its plain
    fields as they come, and the referee's prompts and the sheet read them as numbers, short
    lists and records."""
    _plain(raw, "The lifepath")
    for key, (low, high) in _COUNTS.items():
        value = raw.get(key, low)
        if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
            raise ImportError_(f"The lifepath's {key} must be a whole number {low} to {high}.")
    for key in _FLAGS:
        if not isinstance(raw.get(key, False), bool):
            raise ImportError_(f"The lifepath's {key} must be true or false.")
    for key in _SHORT_LISTS:
        value = raw.get(key, [])
        if not isinstance(value, list) or len(value) > _LIST_MAX:
            raise ImportError_(f"The lifepath's {key} must be a list.")
        if any(not isinstance(v, str) or not v.strip() or len(v) > _ITEM_MAX for v in value):
            raise ImportError_(f"Each of the lifepath's {key} is a name of {_ITEM_MAX} or fewer.")
    for key in _RECORD_LISTS:
        value = raw.get(key, [])
        if not isinstance(value, list) or any(not isinstance(v, Mapping) for v in value):
            raise ImportError_(f"The lifepath's {key} must be a list of records.")
    rolled = raw.get("rolled", [])
    if not isinstance(rolled, list) or any(
        not isinstance(v, int) or isinstance(v, bool) or not 0 <= v <= 30 for v in rolled
    ):
        raise ImportError_("The lifepath's rolled characteristics must be numbers.")
    notes = raw.get("notes", {})
    if not isinstance(notes, Mapping) or any(
        not _TERM_KEY.fullmatch(str(k)) or not isinstance(v, str) or len(v) > NOTE_MAX
        for k, v in notes.items()
    ):
        raise ImportError_(f"Each term's note is text of {NOTE_MAX} characters or fewer.")
    for a in raw.get("associates", []):
        if a.get("kind") not in ASSOCIATE_KINDS:
            raise ImportError_(f"An associate is one of: {', '.join(ASSOCIATE_KINDS)}.")
    for p in raw.get("pending", []):
        if not isinstance(p.get("kind"), str):
            raise ImportError_("A choice still to make has no kind.")
    careers = raw.get("careers", [])
    current = raw.get("current")
    if not isinstance(careers, list) or any(not isinstance(c, Mapping) for c in careers):
        raise ImportError_("The lifepath's careers must be a list of records.")
    if current is not None and (
        not isinstance(current, int) or isinstance(current, bool) or not 0 <= current < len(careers)
    ):
        raise ImportError_("The lifepath's current career isn't one of its careers.")
    skills = raw.get("skills") or {}
    if not isinstance(skills, Mapping) or any(
        not isinstance(skills.get(k) or {}, Mapping) for k in ("base", "specialities")
    ):
        raise ImportError_("The lifepath's skills must be records.")
    names = [*(skills.get("base") or {}), *(skills.get("specialities") or {})]
    names += [
        n for v in (skills.get("specialities") or {}).values() if isinstance(v, Mapping) for n in v
    ]
    if any(not _SKILL.match(str(n)) for n in names):
        raise ImportError_("A skill's name is a few plain words.")


def _held(raw: Any) -> dict[str, Any] | None:
    """Faces already seen for a step the rules refused: kept, so an import is never a re-roll."""
    if raw is None:
        return None
    if not isinstance(raw, Mapping) or raw.get("action") not in ACTIONS:
        raise ImportError_("The dice held for a step can't be read.")
    args, faces = raw.get("args") or {}, raw.get("faces")
    if not isinstance(args, Mapping) or len(json.dumps(args, default=str)) > ARGS_CHARS_MAX:
        raise ImportError_("The dice held for a step can't be read.")
    if (
        not isinstance(faces, list)
        or not 0 < len(faces) <= 24
        or any(not isinstance(f, int) or isinstance(f, bool) or not 1 <= f <= SIDES for f in faces)
    ):
        raise ImportError_("The dice held for a step can't be read.")
    return {"action": raw["action"], "args": dict(args), "faces": list(faces)}


def read_export(raw: Any) -> tuple[str, dict[str, Any], dict[str, Any], bytes | None]:
    """The file's envelope checked: (ruleset, its sheet, its story, its portrait's bytes). The
    sheet is still unchecked; `traveller_sheet` or `fitd_sheet` rebuilds it."""
    if not isinstance(raw, Mapping) or raw.get("format") != FORMAT:
        raise ImportError_("That isn't a character exported from JBrain.")
    if raw.get("version") != VERSION:
        raise ImportError_(f"This box reads version {VERSION} of the export, not that file's.")
    found = raw.get("character")
    if not isinstance(found, Mapping):
        raise ImportError_("The file has no character in it.")
    ruleset = found.get("ruleset")
    if ruleset not in RULESETS:
        raise ImportError_(f"A character plays by one of: {', '.join(RULESETS)}.")
    sheet = found.get("sheet")
    if not isinstance(sheet, Mapping):
        raise ImportError_("The character's sheet is missing.")
    try:
        story = clean_story(dict(found.get("story") or {}))
    except (RuleError, TypeError, ValueError) as exc:
        raise ImportError_(f"The story can't be read: {exc}") from None
    portrait = found.get("portrait_webp")
    data: bytes | None = None
    if portrait is not None:
        if not isinstance(portrait, str):
            raise ImportError_("The portrait isn't readable.")
        try:
            data = base64.b64decode(portrait, validate=True)
        except (binascii.Error, ValueError):
            raise ImportError_("The portrait isn't readable.") from None
    return str(ruleset), dict(sheet), story, data or None


def pack_of(sheet: Mapping[str, Any]) -> str:
    pack = sheet.get("pack")
    if not isinstance(pack, str) or not pack:
        raise ImportError_("A Traveller names the rules pack it was made with.")
    return pack


def traveller_sheet(sheet: Mapping[str, Any], rules: Rules) -> dict[str, Any]:
    """The lifepath typed and rebuilt through the pack's rules, and nothing else the file says
    kept but the dice held for a refused step, the referee's marks, whether they died in
    play, and whether they came round (`awake`) or had first aid for their wounds. A backup
    taken mid-roll is refused: its unseen dice never left the box."""
    path_raw = sheet.get("lifepath")
    if not isinstance(path_raw, Mapping):
        raise ImportError_("The Traveller has no lifepath.")
    if isinstance(sheet.get("roll"), Mapping):
        # Its unseen dice stayed on the box it came from; dealing new ones would be a re-roll.
        raise ImportError_(
            "This backup was taken while dice were dealt for a step. Finish that roll on the"
            " original and export it again."
        )
    if len(json.dumps(sheet, default=str)) > SHEET_MAX_CHARS:
        raise ImportError_("The sheet is far bigger than any character's.")
    check_lifepath(path_raw)
    try:
        path = path_from_dict(path_raw, rules)
        clean = path_to_dict(path)
    except (RuleError, KeyError, TypeError, ValueError) as exc:
        raise ImportError_(f"The lifepath doesn't fit this box's rules: {exc}") from None
    name = " ".join(str(path.name).split())[:NAME_MAX]
    if not name:
        raise ImportError_("The Traveller needs a name.")
    clean["name"] = name
    out: dict[str, Any] = {
        "name": name,
        "pack": pack_of(sheet),
        "lifepath": clean,
        "roll": None,
        "held": _held(sheet.get("held")),
    }
    marks = sheet.get("marks")
    if isinstance(marks, str) and marks.strip():
        out["marks"] = " ".join(marks.split())[:LOOK_MARK_MAX]
    log = inventory.clean(sheet.get("inventory"))
    if log:
        out["inventory"] = log
    if sheet.get("dead") is True:
        out["dead"] = True
    for flag in ("awake", "first_aid"):
        if sheet.get(flag) is True:
            out[flag] = True
    if path.step is Step.DEAD:
        out["dead"] = True
    return out


def fitd_sheet(sheet: Mapping[str, Any], settings: Collection[str]) -> dict[str, Any]:
    """A dice-pool character rebuilt through the engine, with the setting it was made in."""
    try:
        character = Character.from_dict(dict(sheet))
    except (RuleError, KeyError, TypeError, ValueError, AttributeError, OverflowError) as exc:
        raise ImportError_(f"The sheet doesn't read as a character: {exc}") from None
    name = " ".join(character.name.split())[:NAME_MAX]
    if not name:
        raise ImportError_("The character needs a name.")
    if len(json.dumps(dict(sheet), default=str)) > SHEET_MAX_CHARS:
        raise ImportError_("The sheet is far bigger than any character's.")
    words = [character.playbook, *character.abilities, *character.trauma]
    words += [h for hs in character.harm.values() for h in hs]
    if any(not w.strip() or len(w) > _ITEM_MAX for w in words) or len(words) > 60:
        raise ImportError_(
            f"A playbook, ability, trauma or harm is a name of {_ITEM_MAX} or fewer."
        )
    tracks = {*ATTRIBUTES, "playbook"}
    if set(character.xp) - tracks or any(
        not isinstance(v, int) or isinstance(v, bool) or not 0 <= v <= 8
        for v in character.xp.values()
    ):
        raise ImportError_("Experience is a number from 0 to 8 on each track.")
    if any(not 0 <= v <= MAX_RATING for v in character.actions.values()):
        raise ImportError_(f"An action has 0 to {MAX_RATING} dots.")
    if not 0 <= character.stress <= STRESS_MAX or len(character.trauma) > TRAUMA_MAX:
        raise ImportError_("The stress or trauma is past what the rules allow.")
    out = {**character.to_dict(), "name": name}
    setting = sheet.get("setting")
    if setting is not None:
        if setting not in settings:
            raise ImportError_(f"There is no setting called {setting!r} on this box.")
        out["setting"] = setting
    return out
