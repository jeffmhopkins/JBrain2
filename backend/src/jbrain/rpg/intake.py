"""Making and editing a roster character (plan §3a).

A build, whether Jerv proposed it in the intake or the owner typed it, becomes a character
only through `check_build`, which holds it to the creation rules: a playbook the setting has,
the engine's seven action dots, one of that playbook's special abilities to start, and a story
of short plain fields. `edit_character` lets the owner change a saved one: the story and the
name always, the build only while the character has not grown past it in play, since dots and
abilities earned in play move through advancement, not this.
"""

from __future__ import annotations

from typing import Any, Final

from jbrain.rpg.engine import RuleError, new_character
from jbrain.rpg.setting import Setting

NAME_MAX: Final = 80
# What a character is besides its numbers. Short on purpose: every field goes on the state
# sheet of every turn the character is in.
STORY_FIELDS: Final[dict[str, int]] = {
    "look": 400,
    "drive": 300,
    "flaw": 300,
    "voice": 300,
    "history": 1500,
}
BUILD_KEYS: Final = frozenset({"name", "playbook", "actions", "ability"})


def _pick(options: tuple[str, ...], value: Any, what: str) -> str:
    wanted = str(value or "").strip().lower()
    for option in options:
        if option.lower() == wanted:
            return option
    raise RuleError(f"{value!r} is not a {what} here. Pick one of: " + ", ".join(options) + ".")


def _name(value: Any) -> str:
    name = " ".join(str(value or "").split())
    if not name:
        raise RuleError("A character needs a name.")
    if len(name) > NAME_MAX:
        raise RuleError(f"A name can be {NAME_MAX} characters at most.")
    return name


def clean_story(raw: Any) -> dict[str, str]:
    """The story fields, trimmed and capped; anything else is dropped."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise RuleError("A story is a set of named fields: " + ", ".join(STORY_FIELDS) + ".")
    story: dict[str, str] = {}
    for key, cap in STORY_FIELDS.items():
        value = raw.get(key)
        if value is None:
            continue
        if not isinstance(value, str):
            raise RuleError(f"The {key} must be text.")
        text = value.strip()
        if len(text) > cap:
            raise RuleError(f"The {key} can be {cap} characters at most.")
        if text:
            story[key] = text
    return story


def check_build(setting: Setting, raw: dict[str, Any]) -> tuple[dict[str, Any], dict[str, str]]:
    """A proposed build as a starting sheet and its story, or `RuleError` saying what to fix.

    `raw` holds `name`, `playbook`, `actions`, `ability` and the story fields at the top
    level, the shape the intake proposes and the owner edits."""
    playbook = _pick(setting.playbook_names, raw.get("playbook"), "playbook")
    actions = raw.get("actions")
    if not isinstance(actions, dict):
        raise RuleError("A build needs its action dots, as a mapping of action to dots.")
    character = new_character(_name(raw.get("name")), playbook, actions, setting.playbook_names)
    ability = _pick(setting.playbook(playbook).abilities, raw.get("ability"), "special ability")
    sheet = {**character.to_dict(), "abilities": [ability], "setting": setting.id}
    return sheet, clean_story(raw)


def build_of(sheet: dict[str, Any]) -> dict[str, Any]:
    """A saved sheet's build in the shape `check_build` takes."""
    abilities = sheet.get("abilities") or []
    return {
        "name": sheet.get("name"),
        "playbook": sheet.get("playbook"),
        "actions": dict(sheet.get("actions") or {}),
        "ability": abilities[0] if abilities else None,
    }


def _still_starting(setting: Setting, sheet: dict[str, Any]) -> bool:
    if len(sheet.get("abilities") or []) > 1:
        return False
    try:
        check_build(setting, build_of(sheet))
    except RuleError:
        return False
    return True


def edit_character(
    setting: Setting | None,
    sheet: dict[str, Any],
    story: dict[str, Any],
    *,
    build: dict[str, Any] | None,
    new_story: dict[str, Any] | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The saved sheet and story with the owner's edits, or `RuleError`.

    Only the build keys change on the sheet; stress, harm, trauma and experience are the
    engine's, moved in play. A story edit replaces the fields it names and keeps the rest.
    `setting` is None when the character's pack is not on this box: then only the name and
    story, which never consult it, can change."""
    out_sheet = dict(sheet)
    if build:
        unknown = set(build) - BUILD_KEYS
        if unknown:
            raise RuleError("Only the name, playbook, actions and ability can be edited here.")
        if set(build) - {"name"}:
            if setting is None:
                raise RuleError(
                    "This character's setting isn't on this box, so its build is fixed."
                )
            if not _still_starting(setting, sheet):
                raise RuleError(
                    "This character has grown in play: its dots and abilities change through"
                    " advancement now. The name and story can still be edited."
                )
            checked, _ = check_build(setting, {**build_of(sheet), **build})
            for key in ("name", "playbook", "actions", "abilities"):
                out_sheet[key] = checked[key]
        else:
            out_sheet["name"] = _name(build["name"])
    out_story = dict(story)
    if new_story is not None:
        out_story.update(clean_story(new_story))
        for key, value in new_story.items():
            if key in STORY_FIELDS and isinstance(value, str) and not value.strip():
                out_story.pop(key, None)
    return out_sheet, out_story
