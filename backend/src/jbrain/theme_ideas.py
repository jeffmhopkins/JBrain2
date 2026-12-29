"""Suggested ideas for a theme's background pictures (DESIGN.md "Theming").

The language model gets the theme's accent colors by name, the idea being written and the
owner's earlier ideas, and writes three short picture ideas. It runs in the small slot, like
a chat's title, so it never costs a turn its primed prefix. A failure is no suggestions.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Final

import structlog

from jbrain import model_calls
from jbrain.llm import LlmRouter
from jbrain.llm.promptfile import load_prompt
from jbrain.theme_backgrounds import positive_idea
from jbrain.theme_series import color_name
from jbrain.theme_store import IDEA_MAX

log = structlog.get_logger(__name__)

TASK: Final = "theme.ideas"
_PROMPT = load_prompt(Path(__file__).parent / "theme_ideas.prompt")
# Three one-line ideas plus the model's thinking trace.
_MAX_TOKENS: Final = 2048
_ACCENTS: Final = ("steel", "green", "amber", "rose", "violet")
_EARLIER_MAX: Final = 8
IDEAS: Final = 3


def brief(colors: dict[str, str], draft: str, earlier: list[str]) -> str:
    """What the model reads. Pure, for the tests."""
    names = list(dict.fromkeys(color_name(colors[k])[0] for k in _ACCENTS if k in colors))
    ground = color_name(colors["bg"])[0] if "bg" in colors else ""
    kept = [e for e in dict.fromkeys(" ".join(i.split()) for i in earlier) if e][:_EARLIER_MAX]
    return json.dumps(
        {
            "theme_colors": names,
            "background": ground,
            "writing_now": " ".join(draft.split())[:IDEA_MAX],
            "earlier_ideas": kept,
        }
    )


def ideas_from(raw: str) -> list[str]:
    """The model's answer as clean one-line ideas; anything unreadable is none."""
    try:
        got = json.loads(raw or "{}")
    except ValueError:
        return []
    items = got.get("ideas") if isinstance(got, dict) else None
    if not isinstance(items, list):
        return []
    out: list[str] = []
    for item in items:
        # A "no …" the model slipped in would be drawn, so it comes off like the owner's own.
        text = positive_idea(" ".join(str(item).split()).strip().strip("\"'“”").rstrip("."))
        if text and text != positive_idea("") and text not in out:
            out.append(text[:IDEA_MAX])
    return out[:IDEAS]


async def suggest(
    router: LlmRouter, colors: dict[str, str], draft: str, earlier: list[str]
) -> list[str]:
    with model_calls.about(
        activity=model_calls.CHAT,
        kind="Theme",
        ref="theme:ideas",
        purpose="Suggesting background ideas",
    ):
        result = await router.complete(
            TASK,
            system=_PROMPT.render(),
            user_text=brief(colors, draft, earlier),
            json_schema=_PROMPT.output_schema,
            max_tokens=_MAX_TOKENS,
        )
    return ideas_from(result.text or "")
