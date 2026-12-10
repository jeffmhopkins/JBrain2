"""Live tuning of the RPG's voice: the GM, seat and ask-the-DM prompts and the table's length
caps, overridden at runtime from the debug console (owner rule 10: iterating a prompt must
not wait on an Update). Overrides live in one owner-only `app.settings` row and apply to every
game, the owner's included; an absent row, or an absent key in it, means the shipped default.
Reading never fails a game: a row that does not parse, or a read that errors, is no override.
The debug routes write the whole row, so two edits at once keep the last.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final

from jbrain.llm.promptfile import PromptFile
from jbrain.rpg.table import NARRATION_MAX, SPEECH_MAX

KEY: Final = "rpg_tuning"
PROMPTS: Final = ("gm", "player", "ask", "referee", "traveller", "table_talk")
# A prompt body is a few thousand characters; this bounds one pasted by mistake, not taste.
PROMPT_MAX: Final = 20000
PROMPT_MIN: Final = 40
CAPS: Final[dict[str, tuple[int, int, int]]] = {
    # name: (default, lowest, highest). Below the floor a line cannot hold one sentence.
    "narration_max": (NARRATION_MAX, 120, 4000),
    "speech_max": (SPEECH_MAX, 60, 4000),
}


class TuningError(ValueError):
    """An override the routes refuse: an unknown name, or a value out of bounds."""


@dataclass(frozen=True)
class Tuning:
    prompts: dict[str, str]
    caps: dict[str, int]

    def system(self, name: str, default: PromptFile) -> str:
        return self.prompts.get(name) or default.render()

    def cap(self, name: str) -> int:
        return self.caps.get(name, CAPS[name][0])

    def to_dict(self) -> dict[str, Any]:
        return {"prompts": dict(self.prompts), "caps": dict(self.caps)}


NONE: Final = Tuning(prompts={}, caps={})


def check_prompt(name: str, text: Any) -> str:
    if name not in PROMPTS:
        raise TuningError(f"No prompt {name!r}; the prompts are {', '.join(PROMPTS)}.")
    if not isinstance(text, str):
        raise TuningError("A prompt is text.")
    body = text.strip()
    if not PROMPT_MIN <= len(body) <= PROMPT_MAX:
        raise TuningError(f"A prompt is {PROMPT_MIN} to {PROMPT_MAX} characters.")
    return body


def check_cap(name: str, value: Any) -> int:
    if name not in CAPS:
        raise TuningError(f"No cap {name!r}; the caps are {', '.join(CAPS)}.")
    _, low, high = CAPS[name]
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise TuningError(f"{name} is a whole number from {low} to {high}.")
    return value


def parse(raw: Any) -> Tuning:
    """The stored row as a Tuning, keeping each entry that still passes the checks, so a
    default tightened by a later release never lets an old override through unchecked."""
    if not isinstance(raw, dict):
        return NONE
    prompts: dict[str, str] = {}
    caps: dict[str, int] = {}
    for name, body in _entries(raw, "prompts"):
        try:
            prompts[name] = check_prompt(name, body)
        except TuningError:
            continue
    for name, value in _entries(raw, "caps"):
        try:
            caps[name] = check_cap(name, value)
        except TuningError:
            continue
    return Tuning(prompts=prompts, caps=caps)


def _entries(raw: dict[str, Any], part: str) -> list[tuple[str, Any]]:
    got = raw.get(part)
    return list(got.items()) if isinstance(got, dict) else []
