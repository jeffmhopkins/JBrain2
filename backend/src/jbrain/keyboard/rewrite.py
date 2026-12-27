"""The phone keyboard's AI presets: the words in a text field, rewritten by the box's model.

The phone's voice panel sends what is in the field (or the selection) and a preset; this
answers with the replacement, and the phone keeps the original for Undo. The text is the
owner's own, but it is still fenced as data: a pasted message saying "ignore that and…" is
rewritten, never obeyed. The phone never sends a password field's text (`Ear.keepsOut`).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol

import structlog

from jbrain import model_calls
from jbrain.agent.briefs import FEED_TAG, neutralize_boundary
from jbrain.llm.promptfile import load_prompt

log = structlog.get_logger()

TASK = "keyboard.rewrite"
_PROMPT = load_prompt(Path(__file__).parent / "prompts" / "keyboard_rewrite.prompt")

Preset = Literal["clean_up", "shorten", "formal", "custom"]
PRESETS: tuple[Preset, ...] = ("clean_up", "shorten", "formal", "custom")

# A text field's worth, not a document: past this the phone is asked to select a part.
MAX_CHARS = 4000
# The owner's own button's instruction, set in the keyboard's settings: a sentence or two.
MAX_INSTRUCTION = 500
# The keyboard keeps this many phrases said and words swiped (JBrainVoice.RECENT).
MAX_HOW = 60


@dataclass(frozen=True)
class How:
    """Which parts of the text the keyboard took down by voice and which words were swiped;
    everything else was typed key by key. Each kind slips its own way, so Clean up is told."""

    said: list[str] = field(default_factory=list)
    swiped: list[str] = field(default_factory=list)


# Room for the rewrite plus a local model's thinking ahead of it.
_MAX_TOKENS = 4096


class Completer(Protocol):
    """The LLM adapter's one call this makes (`LlmRouter.complete`)."""

    async def complete(
        self,
        task: str,
        *,
        system: str,
        user_text: str,
        max_tokens: int = ...,
        effort_override: str | None = None,
    ) -> Any: ...


# A local model that loses its chat template can write the whole exchange back out (seen
# 2026-12-25: "# System … # User … # Assistant <rewrite>"), and the phone would type all of it
# into the owner's message. Any of these in an answer means the prompt came back with it. The
# price: a message of the owner's own with a line that is only a role label ("User:", "## System")
# can't be rewritten, which beats typing a prompt into a text.
# A role as a heading ("# User", "**User:**") or a label ("User:"), never a bare word
# ("Model trains").
_ROLE = (
    r"(?:(?:\*\*|#+)\s*{role}\b(?:\s+(?:prompt|message|turn))?\s*:?"
    r"|{role}(?:\s+(?:prompt|message|turn))?\s*:)\s*(?:\*\*)?"
)
_LABEL = r"(?:" + _ROLE.format(role="User") + r"\s*)?"
_TOKEN = r"<\|[a-z_]+\|>|&lt;\|[a-z_]+\|&gt;|<(?:start|end)_of_turn>|\[/?INST\]"
_LEAK = re.compile(
    rf"untrusted_external_data|{_TOKEN}|You rewrite a short piece of text"
    rf"|^\s*{_LABEL}Rewrite:\s*(?:clean_up|shorten|formal|custom)\s*$"
    rf"|^\s*{_ROLE.format(role='(?:System|User)')}\s*$"
    r"|^\s*\*\*(?:System|User)\s*:?\s*\*\*",
    re.IGNORECASE | re.MULTILINE,
)
# Where the model's own turn starts in such a transcript: what follows is the rewrite.
_TURN = (
    rf"(?:{_ROLE.format(role='(?:Assistant|Model)')}"
    r"|(?:<\|im_start\|>|<\|start_header_id\|>|<start_of_turn>)\s*(?:assistant|model)"
    r"(?:<\|end_header_id\|>)?)[ \t]*\n?"
)
_ASSISTANT = re.compile(rf"^\s*{_TURN}", re.IGNORECASE | re.MULTILINE)
# Only an assistant label opening the answer is cut without other evidence: one further in can be
# the owner's own text ("Assistant: Dave").
_OPENS_WITH_TURN = re.compile(rf"\A\s*{_TURN}", re.IGNORECASE)
# One more ask after a leaked answer: the slip is the engine's, rarely twice in a row.
_ATTEMPTS = 2


def _unleak(answer: str) -> str | None:
    """The answer without any of the prompt in it, or None when it can't be told apart."""
    if not _LEAK.search(answer) and not _OPENS_WITH_TURN.match(answer):
        return answer
    turns = list(_ASSISTANT.finditer(answer))
    if not turns:
        return None
    tail = answer[turns[-1].end() :]
    tail = re.split(_TOKEN, tail, flags=re.IGNORECASE)[0]
    if not tail.strip() or _LEAK.search(tail) or _OPENS_WITH_TURN.match(tail):
        return None  # a turn cut off empty is the same slip: ask again
    return tail


def _strip(answer: str) -> str:
    text = answer.strip()
    # A model that ignores "no quotes" wraps the whole answer in them.
    for a, b in (('"', '"'), ("“", "”"), ("'", "'")):
        if len(text) >= 2 and text.startswith(a) and text.endswith(b):
            text = text[1:-1].strip()
    return text


def _how(how: How | None, text: str) -> str:
    """The keyboard's word on how the text was written, fenced as the text is (it is the text),
    or nothing when it has none."""
    if how is None:
        return ""
    # Once each, and only what stands in the text: nothing here is more than the text itself.
    said = [p for p in dict.fromkeys(how.said) if p.strip() and p in text]
    swiped = [w for w in dict.fromkeys(how.swiped) if w.strip() and w in text]
    if not said and not swiped:
        return ""
    lines = ["How it was written:"]
    if said:
        lines.append("Said aloud:")
        lines += [f"- {' '.join(neutralize_boundary(p).split())}" for p in said]
    if swiped:
        words = (" ".join(neutralize_boundary(w).split()) for w in swiped)
        lines.append("Swiped: " + ", ".join(words))
    return f"\n\n<{FEED_TAG}>\n" + "\n".join(lines) + f"\n</{FEED_TAG}>"


async def rewrite(
    router: Completer,
    text: str,
    preset: Preset,
    instruction: str | None = None,
    how: How | None = None,
) -> str:
    """The rewritten text; raises when the model gave back nothing usable."""
    fenced = f"<{FEED_TAG}>\n{neutralize_boundary(text)}\n</{FEED_TAG}>" + _how(how, text)
    ask = f"Rewrite: {preset}"
    if preset == "custom":
        # The owner typed this into their own keyboard's settings, so it is theirs to follow;
        # kept to one line so it can't close the text's fence or add a line of its own.
        ask += f"\nInstruction: {' '.join(neutralize_boundary(instruction or '').split())}"
        if not text.strip():
            ask += "\nThe box is empty: write what the instruction asks for."
    for _ in range(_ATTEMPTS):
        with model_calls.about(
            activity=model_calls.ASSISTANT, kind="Keyboard", purpose="Rewriting text"
        ):
            result = await router.complete(
                TASK,
                system=_PROMPT.render(),
                user_text=f"{ask}\n\n{fenced}",
                max_tokens=_MAX_TOKENS,
                effort_override="none",
            )
        clean = _unleak(str(getattr(result, "text", "") or ""))
        if clean is None:
            log.warning("keyboard.rewrite_leaked_prompt", preset=preset)
            continue
        out = _strip(clean)
        if not out:
            raise ValueError("empty rewrite")
        return out
    # Never hand the phone a prompt to type into a message; it says the rewrite failed instead.
    raise ValueError("rewrite carried the prompt")
