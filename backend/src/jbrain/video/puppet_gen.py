"""Drawing a new puppet from the owner's words (PUPPETS_PLAN.md §3).

One call through the LLM adapter with `puppet_draw.prompt`, which carries the rig contract,
Tom and Scout as worked examples and the voice roster. Everything that comes back is
untrusted: the rig goes through the fence, the other fields through `checked_fields`. A
drawing the fence refuses is asked for once more with the fence's own sentence, and a second
refusal is the owner's answer.
"""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Final

import structlog

from jbrain import model_calls
from jbrain.llm import LlmRouter
from jbrain.llm.promptfile import load_prompt
from jbrain.video import puppets

log = structlog.get_logger(__name__)

TASK: Final = "puppet.draw"
_PROMPT = load_prompt(Path(__file__).parent / "puppet_draw.prompt")
# A rig is a few thousand tokens of SVG, plus the model's thinking.
_MAX_TOKENS: Final = 32_000
WORDS_MAX: Final = 1000

CONTRACT: Final = f"""The rig contract. The svg must:
- be one <svg> with a viewBox (about 520 wide by 600 tall suits the frame), no width or
  height, no background rectangle behind the character;
- have a group id="head" holding the whole face; the engine tilts it from its chin;
- inside the head, a <rect id="mouth"> marking where the mouth goes and how big (about 100
  wide by 60 tall at the rig's scale); draw no mouth of your own, the engine draws it there.
  Its vertical middle is where the closed lips rest, tucked just under any upper lip,
  mustache or visor edge; the jaw opens downward from there by up to the rect's height, so
  leave chin room below it;
- inside the head, eyes id="eye-l" and id="eye-r" (any shape or group), each blinked by
  squashing it about its center, with optional pupils id="pupil-l" and id="pupil-r" inside;
- optionally brows id="brow-l" and id="brow-r" in the head, and a group id="body" for the
  rest of the character below it;
- put no transform attribute on head, body, the eyes, pupils or brows (wrap the part in a <g>
  and transform that instead): the engine sets their transform as it moves them;
- use only shapes, paths, groups, text, linearGradient, radialGradient, clipPath, mask, use
  (pointing at an id in the rig), and filters built from feGaussianBlur, feOffset, feFlood,
  feComposite, feMerge, feColorMatrix, feBlend and feDropShadow; no style elements, scripts, images,
  links, animation or dashed strokes;
- reference only ids in the rig itself, never an outside address;
- stay under {puppets.MAX_ELEMENTS} drawn shapes and {puppets.MAX_RIG_BYTES // 1000} KB."""


class DrawError(ValueError):
    """No usable puppet came back; the message is a sentence for the owner."""


class DrawBusy(DrawError):
    """Another drawing holds the model; one runs at a time, from the screen or from jerv."""


# One drawing at a time across the screen's jobs and jerv's tool: each holds the box's model
# for minutes, and a second would only queue behind it on the GPU.
_drawing = False


def drawing() -> bool:
    return _drawing


def claim() -> bool:
    """Take the one drawing's hold; False when another holds it. A caller that claims hands
    `claimed=True` to `draw`, which lets the hold go when it ends."""
    global _drawing
    if _drawing:
        return False
    _drawing = True
    return True


def release() -> None:
    global _drawing
    _drawing = False


def brief(words: str, base: puppets.Puppet | None) -> str:
    """The user message. Pure, for the tests."""
    said = " ".join(words.split())[:WORDS_MAX]
    if base is None:
        return said
    return json.dumps({"start_from": {"name": base.name, "svg": base.rig}, "change": said})


def parse(raw: str, seed: int) -> puppets.Puppet:
    """The model's answer as a checked puppet, or RigError/DrawError with why."""
    try:
        got = json.loads(raw or "{}")
    except ValueError:
        raise DrawError("The answer was not the JSON asked for.") from None
    if not isinstance(got, dict) or not isinstance(got.get("svg"), str):
        raise DrawError("The answer had no svg.")
    rig = puppets.sanitize_rig(got["svg"])
    return puppets.Puppet(key="draft", rig=rig, seed=seed, **puppets.checked_fields(got))


async def draw(
    router: LlmRouter,
    words: str,
    *,
    base: puppets.Puppet | None = None,
    model: str | None = None,
    seed: int | None = None,
    claimed: bool = False,
) -> puppets.Puppet:
    """A new puppet from `words`, refining `base` if given, on `model` (a router spec; None
    is the task's own routing). `claimed` says the caller already holds the drawing's hold
    (`claim`); either way it is let go when the drawing ends."""
    # Claimed before the first await, so a caller arriving meanwhile sees it.
    if not claimed and not claim():
        raise DrawBusy("A puppet is already being drawn; try again once it is done.")
    try:
        if not words.strip():
            raise DrawError("Say what the puppet should look like.")
        return await _draw(router, words, base=base, model=model, seed=seed)
    finally:
        release()


async def _draw(
    router: LlmRouter,
    words: str,
    *,
    base: puppets.Puppet | None,
    model: str | None,
    seed: int | None,
) -> puppets.Puppet:
    seed = random.randrange(1, 2_000_000_000) if seed is None else seed
    system = _PROMPT.render(
        contract=CONTRACT,
        tom=puppets.builtins()["tom"].rig,
        scout=puppets.builtins()["scout"].rig,
        voices=", ".join(puppets.VOICES),
    )
    user = brief(words, base)
    last = ""
    for attempt in (1, 2):
        with model_calls.about(
            activity=model_calls.CHAT,
            kind="Puppet",
            ref="puppet:draw",
            purpose="Drawing a puppet",
        ):
            result = await router.complete(
                TASK,
                system=system,
                user_text=user if attempt == 1 else f"{user}\n\nThe last drawing failed: {last}",
                json_schema=_PROMPT.output_schema,
                max_tokens=_MAX_TOKENS,
                spec_override=model,
            )
        try:
            return parse(result.text or "", seed)
        except (puppets.RigError, DrawError) as e:
            last = str(e)
            log.info("puppet.draw_refused", attempt=attempt, why=last[:200])
    raise DrawError(f"The drawing failed twice. The last time: {last}")
