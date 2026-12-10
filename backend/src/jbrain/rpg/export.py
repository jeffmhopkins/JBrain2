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
from collections.abc import Mapping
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
from jbrain.rpg.traveller.careers import Rules
from jbrain.rpg.traveller.characteristics import NAMES
from jbrain.rpg.traveller.creation import public
from jbrain.rpg.traveller.lifepath import Step
from jbrain.rpg.traveller.lifepath import from_dict as path_from_dict
from jbrain.rpg.traveller.lifepath import to_dict as path_to_dict
from jbrain.rpg.traveller.play import LOOK_MARK_MAX, body_of, condition, skill_list, skills_of

FORMAT: Final = "jbrain.rpg.character"
VERSION: Final = 1
# A whole export: the sheet and story are a few tens of KB, the portrait a 512 px WebP.
IMPORT_MAX_BYTES: Final = 4_000_000
SETTING_MAX: Final = 64
_STORY_LABELS: Final = {
    "look": "Current appearance",
    "drive": "Drive",
    "flaw": "Flaw",
    "voice": "Voice",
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
        body = body_of(sheet)
    except (RuleError, KeyError, TypeError, ValueError):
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
        state = condition(body, dead=bool(sheet.get("dead")) or step == "dead")
        out += [f"**UPP** {body.upp()} · **Age** {path.get('age')} · {state}{hurt}", ""]
    try:
        skills = skill_list(skills_of(sheet))
    except (RuleError, KeyError, TypeError, ValueError):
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
    money = [f"Cr{int(path.get('credits') or 0):,}"]
    for key, label in (("pension", "pension"), ("debt", "debt"), ("ship_shares", "ship shares")):
        value = path.get(key)
        if isinstance(value, int) and not isinstance(value, bool) and value:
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
        out += [f"- {i.get('text') or i.get('what') or i}" for i in injuries]
        out.append("")
    if sheet.get("marks"):
        out += ["## Marked in play", "", str(sheet["marks"]), ""]
    out += _terms_md(path)
    return out


def _terms_md(path: Mapping[str, Any]) -> list[str]:
    log = [e for e in path.get("log") or [] if isinstance(e, Mapping)]
    notes = path.get("notes") if isinstance(path.get("notes"), Mapping) else {}
    by_term: dict[int, list[Mapping[str, Any]]] = {}
    for e in log:
        term = e.get("term")
        by_term.setdefault(term if isinstance(term, int) else 0, []).append(e)
    for key in notes or {}:
        if str(key).isdigit():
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
    """The lifepath rebuilt through the pack's rules, and nothing else the file says kept but
    the referee's marks and whether they died in play. A pending roll is dropped: its dice
    were never in the file, so that step deals new ones."""
    path_raw = sheet.get("lifepath")
    if not isinstance(path_raw, Mapping):
        raise ImportError_("The Traveller has no lifepath.")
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
        "held": None,
    }
    marks = sheet.get("marks")
    if isinstance(marks, str) and marks.strip():
        out["marks"] = " ".join(marks.split())[:LOOK_MARK_MAX]
    if sheet.get("dead") is True:
        out["dead"] = True
    if path.step is Step.DEAD:
        out["dead"] = True
    return out


def fitd_sheet(sheet: Mapping[str, Any]) -> dict[str, Any]:
    """A dice-pool character rebuilt through the engine, with the setting it was made in."""
    try:
        character = Character.from_dict(dict(sheet))
    except (RuleError, KeyError, TypeError, ValueError, AttributeError) as exc:
        raise ImportError_(f"The sheet doesn't read as a character: {exc}") from None
    name = " ".join(character.name.split())[:NAME_MAX]
    if not name:
        raise ImportError_("The character needs a name.")
    if any(not 0 <= v <= MAX_RATING for v in character.actions.values()):
        raise ImportError_(f"An action has 0 to {MAX_RATING} dots.")
    if not 0 <= character.stress <= STRESS_MAX or len(character.trauma) > TRAUMA_MAX:
        raise ImportError_("The stress or trauma is past what the rules allow.")
    out = {**character.to_dict(), "name": name}
    setting = sheet.get("setting")
    if isinstance(setting, str) and 0 < len(setting) <= SETTING_MAX:
        out["setting"] = setting
    return out
