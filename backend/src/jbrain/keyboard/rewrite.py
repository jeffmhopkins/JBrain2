"""The phone keyboard's AI presets: the words in a text field, rewritten by the box's model.

The phone's voice panel sends what is in the field (or the selection) and a preset; this
answers with the replacement, and the phone keeps the original for Undo. The text is the
owner's own, but it is still fenced as data: a pasted message saying "ignore that and…" is
rewritten, never obeyed. The phone never sends a password field's text (`Ear.keepsOut`).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal, Protocol

from jbrain import model_calls
from jbrain.agent.briefs import FEED_TAG, neutralize_boundary
from jbrain.llm.promptfile import load_prompt

TASK = "keyboard.rewrite"
_PROMPT = load_prompt(Path(__file__).parent / "prompts" / "keyboard_rewrite.prompt")

Preset = Literal["clean_up", "shorten", "formal", "custom"]
PRESETS: tuple[Preset, ...] = ("clean_up", "shorten", "formal", "custom")

# A text field's worth, not a document: past this the phone is asked to select a part.
MAX_CHARS = 4000
# The owner's own button's instruction, set in the keyboard's settings: a sentence or two.
MAX_INSTRUCTION = 500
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


def _strip(answer: str) -> str:
    text = answer.strip()
    # A model that ignores "no quotes" wraps the whole answer in them.
    for a, b in (('"', '"'), ("“", "”"), ("'", "'")):
        if len(text) >= 2 and text.startswith(a) and text.endswith(b):
            text = text[1:-1].strip()
    return text


async def rewrite(
    router: Completer, text: str, preset: Preset, instruction: str | None = None
) -> str:
    """The rewritten text; raises when the model gave back nothing usable."""
    fenced = f"<{FEED_TAG}>\n{neutralize_boundary(text)}\n</{FEED_TAG}>"
    ask = f"Rewrite: {preset}"
    if preset == "custom":
        # The owner typed this into their own keyboard's settings, so it is theirs to follow;
        # kept to one line so it can't close the text's fence or add a line of its own.
        ask += f"\nInstruction: {' '.join(neutralize_boundary(instruction or '').split())}"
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
    out = _strip(str(getattr(result, "text", "") or ""))
    if not out:
        raise ValueError("empty rewrite")
    return out
