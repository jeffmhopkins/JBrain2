"""The Coder agent's question to the owner (`jbrain_ask`, owner 2026-12-13): a question with
two to four options, one recommended, that the PWA shows as a card the owner answers with a
tap. The arguments are model-written, so they are checked here, once, for both sides: the
MCP route refuses a malformed call (the agent sees why and can ask again), and the ACP
translator re-checks the same input before it becomes a view, never trusting the route to
have seen it.
"""

from __future__ import annotations

from typing import Any, Final

MAX_QUESTION: Final = 600
MAX_LABEL: Final = 80
MAX_DESCRIPTION: Final = 240
MIN_OPTIONS: Final = 2
MAX_OPTIONS: Final = 4
VIEW: Final = "coder_ask"
ANSWER: Final = (
    "Your question is on the owner's screen. End your turn now and do no more work: their"
    " answer arrives as their next message."
)


class AskError(ValueError):
    """Why the arguments are not a question the owner can answer."""


def _text(value: object, cap: int, what: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise AskError(f"`{what}` must be non-empty text")
    text = " ".join(value.split())
    if len(text) > cap:
        raise AskError(f"`{what}` is over {cap} characters")
    return text


def parse_ask(raw: object) -> dict[str, Any]:
    """The checked question: `{question, options: [{label, description}], recommended}`."""
    if not isinstance(raw, dict):
        raise AskError("the arguments must be an object")
    question = _text(raw.get("question"), MAX_QUESTION, "question")
    options = raw.get("options")
    if not isinstance(options, list) or not MIN_OPTIONS <= len(options) <= MAX_OPTIONS:
        raise AskError(f"give {MIN_OPTIONS} to {MAX_OPTIONS} options")
    shaped: list[dict[str, str]] = []
    for option in options:
        if not isinstance(option, dict):
            raise AskError("each option must be an object with a `label`")
        label = _text(option.get("label"), MAX_LABEL, "label")
        if label.startswith("/"):
            # A tapped label is sent as the owner's prompt, and OpenCode runs a prompt that
            # starts with "/" as one of its commands: a tap must only ever answer.
            raise AskError("a label must not start with /")
        description = option.get("description")
        shaped.append(
            {
                "label": label,
                "description": ""
                if description in (None, "")
                else _text(description, MAX_DESCRIPTION, "description"),
            }
        )
    if len({o["label"].casefold() for o in shaped}) != len(shaped):
        raise AskError("the options' labels must differ")
    recommended = raw.get("recommended")
    if type(recommended) is not int or not 0 <= recommended < len(shaped):
        raise AskError("`recommended` must be the index of one of the options")
    return {"question": question, "options": shaped, "recommended": recommended}
