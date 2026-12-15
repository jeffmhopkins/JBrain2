"""The Image launcher's writing help, as the Music launcher's: a render prompt or an edit
instruction drafted by the agent's model, fresh from random starting points, built on what the
owner has typed, or revised by the owner's own direction.

The prompts carry Black Forest Labs' own FLUX.2 [klein] guidance: klein has no prompt
upsampling and no negative prompt, so a prompt is subject-first prose that names the light,
the composition and one style, and an edit names its target, the change, and what stays. A
draft is only text for the form: the owner reads it, edits it, and renders what they keep.
"""

from __future__ import annotations

import random
from pathlib import Path
from typing import Final, Literal

from jbrain import model_calls
from jbrain.llm.promptfile import PromptFile, load_prompt
from jbrain.llm.slot_roles import SlotRole
from jbrain.llm.types import UserMessage
from jbrain.music.assist import AssistError, Conversant

_DIR = Path(__file__).parent
PROMPT_PROMPT: Final = load_prompt(_DIR / "prompt.prompt")
INSTRUCTION_PROMPT: Final = load_prompt(_DIR / "instruction.prompt")

Field = Literal["prompt", "instruction"]
Mode = Literal["random", "expand", "edit"]

# The chat's own model on the workshop slot with thinking off, as the Music drafts: the owner
# waits on the screen, and a prompt needs no deliberation.
_TASK = "agent.turn"
_ROLE = SlotRole.WORKSHOP
_EFFORT = "none"
_MAX_TOKENS = 1500
_TRIES = 2

# Room for the guide's 100-word ceiling with slack; a longer draft is cut at a sentence.
PROMPT_MAX: Final = 900
INSTRUCTION_MAX: Final = 500

_PURPOSE: Final = {
    PROMPT_PROMPT.name: "Drafting an image prompt",
    INSTRUCTION_PROMPT.name: "Drafting an image edit",
}

# The launcher's aspects (jbrain.image_gen.render._ASPECTS), said so a draft composes for its
# frame: a tall frame wants a standing subject, a wide one a vista.
_FRAMES: Final = {
    "square": "a square 1:1 frame",
    "portrait": "a 3:4 portrait frame",
    "landscape": "a 4:3 landscape frame",
    "tall": "a tall 9:16 frame",
    "wide": "a wide 16:9 frame",
}

# Random starting points, so Random never settles on one stock picture. Each list spans a part
# of the guide's order: subject, setting, style, light.
_SUBJECTS: Final = (
    "an old clockmaker at his bench", "a red fox in fresh snow", "a lighthouse on a sea stack",
    "a girl flying a homemade kite", "a vintage motorcycle", "a heron lifting off a pond",
    "a street-food cook mid-flip", "a lone astronaut", "a moss-covered stone giant",
    "a cat asleep on a stack of books", "a fishing boat coming home", "a glass greenhouse",
    "a jazz trio on a small stage", "a steam locomotive", "a beekeeper among her hives",
    "a tiny robot watering a plant", "a cliffside monastery", "a diner at the edge of a desert",
)  # fmt: skip
_SETTINGS: Final = (
    "a rainy neon-lit alley", "a misty pine forest", "a sunflower field", "a frozen lake",
    "a crowded night market", "an abandoned train station", "a coral reef", "a quiet library",
    "a windswept moor", "a rooftop garden above a city", "a salt flat", "an autumn orchard",
)  # fmt: skip
_STYLES: Final = (
    "documentary photograph on a 35mm lens", "cinematic still, anamorphic", "Kodak Portra 400",
    "gouache illustration", "isometric 3D render", "watercolor on rough paper",
    "1970s travel poster", "macro photograph", "charcoal sketch", "studio portrait, 85mm lens",
    "storybook ink and wash", "aerial drone photograph",
)  # fmt: skip
_LIGHTS: Final = (
    "golden hour from behind", "soft overcast light", "a single lantern", "blue hour",
    "hard noon sun", "moonlight and fog", "neon reflections", "dappled light through leaves",
    "candlelight", "a storm breaking", "first light through mist", "a low winter sun",
)  # fmt: skip
# Random for an edit can't see the picture, so its starting points are edits that suit any.
_EDITS: Final = (
    "turn the scene to night with warm window light",
    "restyle it as a watercolor painting",
    "change the season to deep winter with fresh snow",
    "make the light golden hour from the left",
    "restyle it as a 1970s film photograph with grain",
    "replace the sky with a dramatic storm",
    "turn it into a pencil sketch",
    "add soft morning fog",
    "recolor it in a teal and orange palette",
    "restyle it as a vintage travel poster",
)  # fmt: skip


def prompt_points(rng: random.Random) -> str:
    return (
        "Starting points, drawn at random so no two drafts look alike: "
        f"{rng.choice(_SUBJECTS)}, in {rng.choice(_SETTINGS)}, as a {rng.choice(_STYLES)}, "
        f"lit by {rng.choice(_LIGHTS)}. Build one picture from them."
    )


def edit_points(rng: random.Random) -> str:
    return f"A starting point, drawn at random: {rng.choice(_EDITS)}."


def _frame(aspect: str) -> str:
    frame = _FRAMES.get(aspect, _FRAMES["square"])
    return f"The picture is {frame}: compose for it."


def _references(count: int) -> str:
    if count <= 0:
        return "No reference images come with this edit: name nothing from one."
    # The edit graph chains the source first and each reference after it, so "the second
    # image" is the first reference (the ordinal phrasing of fal's klein multi-reference example).
    if count == 1:
        which = "The picture being edited is the first image and the reference is the second."
    else:
        which = (
            "The picture being edited is the first image and the references are the second "
            "and the third."
        )
    return (
        f"This edit carries {count} reference image(s) after the picture being edited. {which} "
        'Give each reference a clear role ("the jacket from the second image", "the color '
        'palette of the second image, applied to the background only") so the model borrows '
        "only what you name."
    )


def _asking(what: str, idea: str, change: str) -> str:
    """The plain ask; the owner's words rewritten in full as a better one; or their text
    revised by their own direction with the rest left as it was."""
    words = idea.strip()
    if words and change.strip():
        return (
            f"Here is my {what}. Revise it to make this change, and keep everything the change "
            "doesn't touch as it is. Answer with the whole revised text."
            f"\n\nThe change:\n{change.strip()}\n\nMy {what}:\n{words}"
        )
    if not words:
        return f"Write the {what}."
    return (
        f"Write the {what}, built on my idea below. Rewrite it in full as your answer: keep "
        "every subject, name, detail and phrase of mine, put it in the order and form the guide "
        "above asks for, and fill in what it leaves out. Don't just add to the end of my words."
        f"\n\nMy idea:\n{words}"
    )


def clean(text: str, cap: int) -> str:
    """Strip a fence, quotes or a `Prompt:` label a model wraps its answer in, and cut at a
    sentence within the cap."""
    words = text.strip()
    if words.startswith("```"):
        words = words.split("\n", 1)[1] if "\n" in words else ""
        words = words.rsplit("```", 1)[0].strip()
    for label in ("prompt:", "instruction:", "edit instruction:"):
        if words.lower().startswith(label):
            words = words[len(label) :].strip()
    # Only a whole-answer wrap: a prompt that opens and closes on quoted in-picture text
    # ("OPEN LATE" ... reads "BAR") holds more than two of that quote and keeps them.
    if len(words) >= 2 and words[0] == words[-1] in "\"'" and words.count(words[0]) == 2:
        words = words[1:-1].strip()
    if len(words) <= cap:
        return words
    cut = words[:cap]
    end = cut.rfind(". ")
    return (cut[: end + 1] if end > 0 else cut.rsplit(" ", 1)[0]).strip()


async def _ask(llm: Conversant, prompt: PromptFile, system: str, ask: str, cap: int) -> str:
    for _ in range(_TRIES):
        with model_calls.about(
            activity=model_calls.CHAT, kind="Image", purpose=_PURPOSE[prompt.name]
        ):
            result = await llm.converse(
                _TASK,
                system=system,
                messages=[UserMessage(text=ask)],
                max_tokens=_MAX_TOKENS,
                slot_role=_ROLE,
                effort_override=_EFFORT,
            )
        text = clean(str(getattr(result, "text", "") or ""), cap)
        if text:
            return text
    raise AssistError("The model wrote nothing; try again.")


async def draft_prompt(
    llm: Conversant,
    *,
    idea: str,
    aspect: str = "square",
    change: str = "",
    rng: random.Random | None = None,
) -> str:
    notes = "" if idea.strip() else prompt_points(rng or random.Random())
    system = PROMPT_PROMPT.render(notes=notes, frame=_frame(aspect), cap=PROMPT_MAX)
    return await _ask(llm, PROMPT_PROMPT, system, _asking("prompt", idea, change), PROMPT_MAX)


async def draft_instruction(
    llm: Conversant,
    *,
    idea: str,
    references: int = 0,
    change: str = "",
    rng: random.Random | None = None,
) -> str:
    notes = "" if idea.strip() else edit_points(rng or random.Random())
    system = INSTRUCTION_PROMPT.render(
        notes=notes, references=_references(references), cap=INSTRUCTION_MAX
    )
    return await _ask(
        llm,
        INSTRUCTION_PROMPT,
        system,
        _asking("edit instruction", idea, change),
        INSTRUCTION_MAX,
    )
