"""A description for the voice designer (Settings → Add a voice → Describe), written by the
language model: at random for *Surprise me*, or grown from the owner's few words for *Expand*.

VoiceDesign makes a voice from a description, and the owner rarely knows the words that steer
it (age, pitch, texture, pace). The model writes them; the owner edits the result and makes a
sample from it. It runs in the small slot like a chat's title, so it never costs a turn its
primed prefix. A failure is no description.
"""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Final

from jbrain import model_calls
from jbrain.audio.voice_clones import DESCRIPTION_MAX
from jbrain.llm import LlmRouter
from jbrain.llm.promptfile import load_prompt

TASK: Final = "voice.describe"
_PROMPT = load_prompt(Path(__file__).parent / "voice_describe.prompt")
# One short paragraph plus the model's thinking trace.
_MAX_TOKENS: Final = 1536
# Expand is offered on whatever the description box holds, so an idea takes what a
# description does.
IDEA_MAX: Final = DESCRIPTION_MAX
# A one-shot at a low effort answers alike each time; a random word to start from is what makes
# two Surprise me taps two different voices.
_SEEDS: Final = (
    "lighthouse",
    "campfire",
    "library",
    "harbor",
    "orchard",
    "train station",
    "radio",
    "mountain",
    "bakery",
    "observatory",
    "jazz club",
    "farmhouse",
    "museum",
    "rainstorm",
    "workshop",
    "desert",
    "garden",
    "ferry",
    "cathedral",
    "diner",
)


def brief(idea: str, seed: str) -> str:
    """What the model reads. Pure, for the tests."""
    return json.dumps({"idea": " ".join(idea.split())[:IDEA_MAX], "seed_word": seed})


def description_from(raw: str) -> str:
    """The model's answer as one clean line within the designer's limit; unreadable is ""."""
    try:
        got = json.loads(raw or "{}")
    except ValueError:
        return ""
    text = got.get("description") if isinstance(got, dict) else None
    if not isinstance(text, str):
        return ""
    # JSON decodes a lone half of an emoji, which no UTF-8 answer or feed can then carry.
    text = text.encode("utf-8", "replace").decode()
    return " ".join(text.split()).strip().strip("\"'“”")[:DESCRIPTION_MAX]


async def describe(router: LlmRouter, idea: str, *, seed: str | None = None) -> str:
    with model_calls.about(
        activity=model_calls.CHAT,
        kind="Voice",
        ref="voice:describe",
        purpose="Describing a voice",
    ):
        result = await router.complete(
            TASK,
            system=_PROMPT.render(),
            user_text=brief(idea, seed or random.choice(_SEEDS)),
            json_schema=_PROMPT.output_schema,
            max_tokens=_MAX_TOKENS,
        )
    return description_from(result.text or "")
