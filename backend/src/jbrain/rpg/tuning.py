"""Live tuning of the RPG's voice: the GM, seat and ask-the-DM prompts, the table's length
caps and how hard each kind of call thinks, overridden at runtime from the debug console
(owner rule 10: iterating a prompt must not wait on an Update). Overrides live in one
owner-only `app.settings` row and apply to every game, the owner's included; an absent row,
or an absent key in it, means the shipped default.
Reading never fails a game: a row that does not parse, or a read that errors, is no override.
The debug routes write the whole row, so two edits at once keep the last.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Final

from jbrain.llm.promptfile import PromptFile
from jbrain.rpg.table import NARRATION_MAX, SPEECH_MAX

KEY: Final = "rpg_tuning"
PROMPTS: Final = (
    "gm",
    "player",
    "ask",
    "traveller_ask",
    "referee",
    "traveller",
    "table_talk",
)
# A prompt body is a few thousand characters; this bounds one pasted by mistake, not taste.
PROMPT_MAX: Final = 20000
PROMPT_MIN: Final = 40
CAPS: Final[dict[str, tuple[int, int, int]]] = {
    # name: (default, lowest, highest). Below the floor a line cannot hold one sentence.
    "narration_max": (NARRATION_MAX, 120, 4000),
    "speech_max": (SPEECH_MAX, 60, 4000),
}

# How hard each kind of call thinks. The box's engine defaults an agent turn to "high", and in
# the Death Station run (2026-12-11) the 36 GM calls that thought past 4k tokens were 56% of all
# decode time. A seat says one short move, so it barely needs to think; the GM keeps some.
EFFORTS: Final[dict[str, str]] = {"gm": "medium", "seat": "low", "ask": "low", "talk": "low"}
EFFORT_LEVELS: Final = ("none", "low", "medium", "high")


class TuningError(ValueError):
    """An override the routes refuse: an unknown name, or a value out of bounds."""


@dataclass(frozen=True)
class Tuning:
    prompts: dict[str, str]
    caps: dict[str, int]
    efforts: dict[str, str] = field(default_factory=dict)
    # Every game call's thinking kept in the transcript for the owner to read along (owner,
    # 2026-12-12: "I want to be able to follow along for tuning"). Off, none is kept.
    show_thinking: bool = False

    def system(self, name: str, default: PromptFile) -> str:
        return self.prompts.get(name) or default.render()

    def cap(self, name: str) -> int:
        return self.caps.get(name, CAPS[name][0])

    def effort(self, name: str) -> str:
        return self.efforts.get(name, EFFORTS[name])

    def to_dict(self) -> dict[str, Any]:
        return {
            "prompts": dict(self.prompts),
            "caps": dict(self.caps),
            "efforts": dict(self.efforts),
            "show_thinking": self.show_thinking,
        }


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


def check_effort(name: str, value: Any) -> str:
    if name not in EFFORTS:
        raise TuningError(f"No effort {name!r}; the efforts are {', '.join(EFFORTS)}.")
    if value not in EFFORT_LEVELS:
        raise TuningError(f"{name} is one of {', '.join(EFFORT_LEVELS)}.")
    return str(value)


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
    efforts: dict[str, str] = {}
    for name, value in _entries(raw, "efforts"):
        try:
            efforts[name] = check_effort(name, value)
        except TuningError:
            continue
    return Tuning(
        prompts=prompts,
        caps=caps,
        efforts=efforts,
        show_thinking=raw.get("show_thinking") is True,
    )


def _entries(raw: dict[str, Any], part: str) -> list[tuple[str, Any]]:
    got = raw.get(part)
    return list(got.items()) if isinstance(got, dict) else []
